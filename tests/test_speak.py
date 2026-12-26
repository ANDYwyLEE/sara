"""sara.speak against a made-up camera (a local RTSP server with ONVIF's audio back channel): what is asked, that the sound
arrives whole and at its own speed, and what is said where there is no way to a loudspeaker."""
import hashlib
import json
import math
import re
import socket
import struct
import threading
import time
import wave

import av
import pytest

from sara import auth
from sara import speak
from test_cams_launcher import home, run                                   # noqa: F401  (home: a fixture)

PICTURE = "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=control:trackID=1\r\na=recvonly\r\n"
MICROPHONE = "m=audio 0 RTP/AVP 8\r\na=rtpmap:8 PCMA/8000\r\na=control:trackID=2\r\na=recvonly\r\n"
SPEAKER = "m=audio 0 RTP/AVP {n}\r\n{map}a=control:trackID=3\r\na=sendonly\r\n"


class Cam:
    """An RTSP server of one stream, /live.  speaker: the media block of its loudspeaker, "" for none."""
    def __init__(self, speaker=SPEAKER.format(n=8, map="a=rtpmap:8 PCMA/8000\r\n"), qop=True, hangs_up=False, setup=200, stale=False,
                 content_base=True, stops_after=None):
        self.__dict__.update(speaker=speaker, qop=qop, hangs_up=hangs_up, setup=setup, stale=stale, content_base=content_base,
                             stops_after=stops_after)
        self.asked, self.rtp, self.when, self.refused, self.nonce, self.counts = [], [], [], 0, "n0", []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def url(self, user="cam", pwd="se%40cret"):
        return f"rtsp://{user}:{pwd}@127.0.0.1:{self.port}/live?channel=1"

    def _accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _let_in(self, method, url, line):
        f = {k: a or b for k, a, b in re.findall(r'(\w+)=(?:"([^"]*)"|([^,\s]+))', line or "")}

        def h(text):
            return hashlib.md5(text.encode()).hexdigest()
        a1, a2 = h("cam:Cam:se@cret"), h(f"{method}:{f.get('uri')}")
        good = h(f"{a1}:{self.nonce}:{f.get('nc')}:{f.get('cnonce')}:auth:{a2}" if self.qop else f"{a1}:{self.nonce}:{a2}")
        self.counts += [f.get("nc")]
        return f.get("response") == good and f.get("uri") == url

    def _serve(self, c):
        data = b""
        try:
            with c:
                while True:
                    while len(data) < 4:
                        data += self._read(c)
                    if data[:1] == b"$":
                        size = 4 + struct.unpack("!H", data[2:4])[0]
                        while len(data) < size:
                            data += self._read(c)
                        self.rtp.append(data[4:size])
                        self.when.append(time.monotonic())
                        data = data[size:]
                        if self.stops_after and len(self.rtp) >= self.stops_after:
                            return
                        continue
                    while b"\r\n\r\n" not in data:
                        data += self._read(c)
                    head, _, data = data.partition(b"\r\n\r\n")
                    lines = head.decode().split("\r\n")
                    method, url, _ = lines[0].split()
                    h = {k.lower(): v.strip() for k, _, v in (x.partition(":") for x in lines[1:])}
                    if self._answer(c, method, url, h):
                        return
        except OSError:
            pass

    @staticmethod
    def _read(c):
        got = c.recv(4096)
        if not got:
            raise OSError
        return got

    def _answer(self, c, method, url, h):
        def say(status, *more, body=""):
            c.sendall("\r\n".join([f"RTSP/1.0 {status}", f"CSeq: {h['cseq']}", *more, f"Content-Length: {len(body)}", "", body]).encode())
        if self.stale and method == "SETUP" and self.nonce == "n0":
            self.nonce = "n1"
        if not self._let_in(method, url, h.get("authorization")):
            self.refused += "authorization" in h
            say("401 Unauthorized", f'WWW-Authenticate: Digest realm="Cam", nonce="{self.nonce}"' + (', qop="auth"' if self.qop else ""))
            return self.hangs_up
        self.asked.append((method, url.partition(str(self.port))[2], h))
        if method == "DESCRIBE":
            way = self.speaker if h.get("require") == speak.BACK_CHANNEL else ""
            say("200 OK", *([f"Content-Base: {url}/"] if self.content_base else []), body="v=0\r\ns=x\r\na=control:*\r\n" + PICTURE + MICROPHONE + way)
        elif method == "SETUP":
            say(f"{self.setup} X", "Session: 77;timeout=60", "Transport: RTP/AVP/TCP;unicast;interleaved=4-5")
        else:
            c.sendall(b"$\x05" + struct.pack("!H", 8) + bytes(8))           # a report between the answers
            say("200 OK", "Session: 77")


@pytest.fixture
def cam(monkeypatch):
    made = []
    monkeypatch.setattr(auth, "find_stream", lambda *a, **k: None)
    monkeypatch.setattr(speak, "END_S", 0.0)

    def make(**k):
        made.append(Cam(**k))
        return made[-1]
    yield make
    for c in made:
        c.sock.close()


@pytest.fixture
def tone(tmp_path):
    def make(seconds=0.5, rate=22050, channels=2):
        path = str(tmp_path / f"tone{seconds}.wav")
        with wave.open(path, "wb") as w:
            w.setparams((channels, 2, rate, 0, "NONE", ""))
            w.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / rate))) * channels
                                   for i in range(int(seconds * rate))))
        return path
    return make


def heard(cam, codec="pcm_alaw", rate=8000):
    d = av.CodecContext.create(codec, "r")
    d.sample_rate, d.layout, d.format = rate, "mono", "s16"
    data = b"".join(p[12:] for p in cam.rtp)
    return [x for f in d.decode(av.Packet(data)) for x in f.to_ndarray().flatten().tolist()]


def pitch(samples, rate=8000):
    return sum(a < 0 <= b for a, b in zip(samples, samples[1:])) * rate / len(samples)


def test_sound_arrives_whole_and_at_its_speed(cam, tone):
    c = cam()
    out, words = speak.run(c.url(), None, tone(1.0))
    assert out == {"codec": "PCMA", "rate": 8000, "seconds": 1.0} and words == "1.0 s of sound sent to its loudspeaker"
    assert [(m, u) for m, u, _ in c.asked] == [
        ("DESCRIBE", "/live?channel=1"), ("SETUP", "/live?channel=1/trackID=3"), ("PLAY", "/live?channel=1/"), ("TEARDOWN", "/live?channel=1/")]
    assert all(h.get("require") == speak.BACK_CHANNEL for _, _, h in c.asked) and c.asked[2][2]["session"] == "77"
    assert "interleaved" in c.asked[1][2]["transport"]
    s = heard(c)
    assert 8000 <= len(s) < 8000 + 160 and abs(pitch(s) - 440) < 8 and max(s) > 11000
    seen = [struct.unpack("!BBHII", p[:12]) for p in c.rtp]
    assert {(a, b & 0x7F, e) for a, b, _, _, e in seen} == {(0x80, 8, seen[0][4])} and [b >> 7 for _, b, *_ in seen] == [1] + [0] * (len(seen) - 1)
    assert all((b[2] - a[2]) % 65536 == 1 and (b[3] - a[3]) % (1 << 32) == 160 for a, b in zip(seen, seen[1:]))
    assert 0.6 < c.when[-1] - c.when[0] < 1.3                                # (a second, less what is sent ahead)


def test_only_asked_nothing_is_opened(cam):
    c = cam()
    out, words = speak.run(c.url())
    assert out == {"codec": "PCMA", "rate": 8000} and "can be spoken through" in words
    assert [m for m, _, _ in c.asked] == ["DESCRIBE"] and not c.rtp


@pytest.mark.parametrize("kind", [dict(qop=False), dict(hangs_up=True), dict(stale=True), dict(content_base=False)])
def test_servers_that_differ(cam, tone, kind):
    c = cam(**kind)
    assert speak.run(c.url(), None, tone(0.1))[0]["seconds"] == 0.1 and len(c.rtp) == 5
    assert c.refused == (1 if kind.get("stale") else 0)
    if not kind:
        assert c.counts == [None, "00000001", "00000002", "00000003", "00000004"]


@pytest.mark.parametrize("block,codec,rate,payload", [
    (SPEAKER.format(n=0, map=""), "pcm_mulaw", 8000, 0),
    (SPEAKER.format(n="98 97 8", map="a=rtpmap:98 G726-32/8000\r\na=rtpmap:97 PCMU/16000\r\na=rtpmap:8 PCMA/8000\r\n"), "pcm_mulaw", 16000, 97)])
def test_the_first_codec_it_can_speak(cam, tone, block, codec, rate, payload):
    c = cam(speaker=block)
    out, _ = speak.run(c.url(), None, tone(0.5))
    s = heard(c, codec, rate)
    assert out["rate"] == rate and abs(pitch(s, rate) - 440) < 10 and c.rtp[1][1] == payload


@pytest.mark.parametrize("block", ["", SPEAKER.format(n=98, map="a=rtpmap:98 G726-32/8000\r\n")])
def test_no_way_to_a_loudspeaker(cam, tone, block):
    c = cam(speaker=block)
    with pytest.raises(speak.SpeakError, match="no way to a loudspeaker") as e:
        speak.run(c.url(), None, tone())
    assert e.value.error == "no_loudspeaker" and [m for m, _, _ in c.asked] == ["DESCRIBE"]


def test_the_address_of_its_onvif_is_asked_next(cam, tone, monkeypatch):
    without, with_it, seen = cam(speaker=""), cam(), []
    monkeypatch.setattr(auth, "find_stream", lambda *a, **k: seen.append(a) or with_it.url())
    speak.run(without.url(), None, tone(0.1))
    assert len(with_it.rtp) == 5 and not without.rtp and seen == [("onvif", "cam", "se@cret", "127.0.0.1", None)]


def test_a_wrong_login_is_tried_once(cam, tone):
    c = cam()
    with pytest.raises(speak.SpeakError, match="refuses the login") as e:
        speak.run(c.url(pwd="wrong"), None, tone())
    assert e.value.error == "speak_refused" and c.refused == 1


def test_the_onvif_lines_login_is_taken(cam, tone):
    c = cam()
    speak.run(c.url("viewer", "x"), "onvif://cam:se%40cret@127.0.0.1", tone(0.1))
    assert len(c.rtp) == 5 and not c.refused


def test_busy_loudspeaker_and_a_line_that_breaks(cam, tone):
    with pytest.raises(speak.SpeakError, match="SETUP: 453, is somebody else speaking"):
        speak.run(cam(setup=453).url(), None, tone())
    with pytest.raises(speak.SpeakError, match="ended the connection after"):
        speak.run(cam(stops_after=5).url(), None, tone(1.5))


def test_what_is_no_sound(cam, tone, tmp_path, monkeypatch):
    c, no = cam(), tmp_path / "no.wav"
    with pytest.raises(speak.SpeakError, match="no such file") as e:
        speak.run(c.url(), None, str(no))
    assert e.value.error == "bad_sound" and not c.asked                      # (the camera is not asked for it)
    no.write_bytes(b"this is no sound at all" * 50)
    with pytest.raises(speak.SpeakError, match="cannot be read as a sound"):
        speak.run(c.url(), None, str(no))
    monkeypatch.setattr(speak, "MAX_S", 0.3)
    with pytest.raises(speak.SpeakError, match="longer than 0.3 s"):
        speak.run(c.url(), None, tone(0.5))
    assert not c.rtp and "SETUP" not in [m for m, _, _ in c.asked]


def test_nobody_there_and_no_rtsp():
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    with pytest.raises(speak.SpeakError, match="did not answer"):
        speak.run(f"rtsp://a:b@127.0.0.1:{port}/x")
    with pytest.raises(speak.SpeakError, match="not one of RTSP"):
        speak.run("http://a:b@127.0.0.1/x")


def test_the_command(home, cam, tone, capsys):                              # noqa: F811
    c = cam()
    (home / "cameras.ini").write_text(f"[yard]\nurl = {c.url()}\n", encoding="utf-8")
    assert run(home, "speak", "yard", tone(0.1), "--json") == 0 and len(c.rtp) == 5
    assert json.loads(capsys.readouterr().out) == {"ok": True, "camera": "yard", "codec": "PCMA", "rate": 8000, "seconds": 0.1}
    assert run(home, "speak", "yard") == 0
    assert capsys.readouterr().out == "yard: its loudspeaker can be spoken through (PCMA, 8000 Hz)\n"
    for tokens, error in ((["gone"], "unknown_camera"), ([], "bad_request"), (["yard", "a", "b"], "bad_request"),
                          (["yard", "--loud"], "bad_request"), (["yard", "no.wav"], "bad_sound")):
        assert run(home, "speak", *tokens, "--json") == 1
        assert json.loads(capsys.readouterr().out)["error"] == error
    c.speaker = ""
    assert run(home, "speak", "yard") == 1
    out, err = capsys.readouterr()
    assert err.startswith("yard: the camera offers no way") and "cret" not in out + err
    assert run(home, "speak", "-h") == 0 and "sara speak ID FILE" in capsys.readouterr().out
