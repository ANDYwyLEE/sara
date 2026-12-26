"""sara.speak - a sound file through the loudspeaker of a camera: `sara speak`.

ONVIF's way for it (Profile T, the "audio back channel") is RTSP: a DESCRIBE that requires the back channel is answered
with one more audio track, marked `sendonly`; a session with that track alone is set up beside the ones that bring the
picture, and the sound goes to the camera as RTP over the same connection, at the speed it is spoken.
"""
import os
import re
import secrets
import socket
import struct
import time
from collections import namedtuple
from urllib.parse import urlsplit

import av

from . import auth, camfind, onvif

BACK_CHANNEL = "www.onvif.org/ver20/backchannel"
ANSWER_S = 6.0          # a camera is waited for this long
PACKET_S = 0.02
AHEAD_S = 0.2           # the sound is this much ahead of the clock, for a network that stumbles
END_S = 0.5             # what the camera still has to play when the last of it is sent
MAX_S = 60.0            # the longest sound (a session that is not kept alive ends after as long)
CODECS = {"PCMU": ("pcm_mulaw", b"\xff"), "PCMA": ("pcm_alaw", b"\xd5")}       # G.711 is ONVIF's for this; and its silence
FIXED = {"0": ("PCMU", 8000), "8": ("PCMA", 8000)}                              # payload numbers that need no rtpmap

Track = namedtuple("Track", "url payload codec rate")


class SpeakError(Exception):
    """Why no sound went to the camera, in words for its owner.  error: the same in one word, for a program."""
    def __init__(self, text, error="speak_failed"):
        super().__init__(text)
        self.error = error


def back_track(sdp, base):
    """The track of a stream's description that runs towards the camera, in a codec that is spoken here; None: there is none."""
    for part in re.split(r"\r?\n(?=m=)", sdp)[1:]:
        m = re.match(r"m=audio\s+\d+\s+\S+\s+([\d ]+)", part)
        if not m or not re.search(r"^a=sendonly\s*$", part, re.M):
            continue
        named = {n: (codec.upper(), int(rate)) for n, codec, rate in
                 re.findall(r"^a=rtpmap:(\d+)\s+([^/\s]+)/(\d+)(?:/1)?\s*$", part, re.M)}
        for payload in m[1].split():
            codec, rate = named.get(payload) or FIXED.get(payload) or (None, 0)
            if codec in CODECS and 8000 <= rate <= 48000:
                control = re.search(r"^a=control:(\S+)", part, re.M)
                control = control[1] if control else ""
                url = control if control.lower().startswith("rtsp://") else f"{base.rstrip('/')}/{control}" if control else base
                return Track(url, int(payload), codec, rate)
    return None


def sound(path, codec, rate):
    """A sound file (anything FFmpeg reads, a video's sound too) as the bytes of that codec, one per sample."""
    if not os.path.isfile(path):
        raise SpeakError(f"no such file: {path}", "bad_sound")
    out, most = bytearray(), int(MAX_S * rate)
    try:
        with av.open(path) as f:
            if not f.streams.audio:
                raise SpeakError(f"no sound in {path}", "bad_sound")
            to = av.AudioResampler(format="s16", layout="mono", rate=rate)
            coder = av.CodecContext.create(CODECS[codec][0], "w")
            coder.sample_rate, coder.layout, coder.format = rate, "mono", "s16"

            def take(frame):
                for part in to.resample(frame):
                    part.pts = None
                    for packet in coder.encode(part):
                        out.extend(bytes(packet))
            for frame in f.decode(f.streams.audio[0]):
                take(frame)
                if len(out) > most:
                    raise SpeakError(f"{path} is longer than {MAX_S:g} s", "bad_sound")
            take(None)
    except av.error.FFmpegError as e:
        raise SpeakError(f"{path} cannot be read as a sound: {e.strerror or type(e).__name__}", "bad_sound") from None
    if not out:
        raise SpeakError(f"no sound in {path}", "bad_sound")
    return bytes(out)


class Line:
    """One RTSP connection to a camera's loudspeaker."""
    def __init__(self, url):
        """url: rtsp:// with the login in it.  Asks whether there is a way; `track` is None where there is none."""
        p = urlsplit(url)
        self.url = camfind._without_credentials(url)
        self.at = (p.hostname, p.port or 554)
        self.user, self.pwd = auth.unquote(p.username or ""), auth.unquote(p.password or "")
        self.seq, self.asked, self.challenge, self.let_in, self.session = 0, 0, None, False, None
        self.sock, self.data = None, b""
        self._connect()
        try:
            status, headers, sdp = self._ask("DESCRIBE", self.url, "Accept: application/sdp")
            if status in (401, 403):
                raise SpeakError("the camera refuses the login", "speak_refused")
            base = (headers.get("content-base") or headers.get("content-location") or [""])[0]
            self.whole = base if base.lower().startswith("rtsp://") else self.url
            self.track = back_track(sdp, self.whole) if status == 200 else None
        except BaseException:
            self.close()
            raise

    def _connect(self):
        try:
            self.sock, self.data = socket.create_connection(self.at, ANSWER_S), b""
        except OSError as e:
            raise SpeakError(f"the camera did not answer ({e.strerror or 'no connection'})") from None
        self.sock.settimeout(ANSWER_S)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def close(self):
        sock, self.sock = self.sock, None
        if sock is None:
            return
        try:
            if self.session:
                self.sock = sock
                self._ask("TEARDOWN", self.whole)
        except (SpeakError, OSError):
            pass
        finally:
            self.sock = None
            sock.close()

    def _ask(self, method, url, *more):
        """(status, headers, body) of a question, with the login once the camera has asked for it."""
        for last in (False, False, True):
            try:
                status, headers, body = self._once(method, url, more)
            except OSError:
                if last or method != "DESCRIBE" or not self.challenge:
                    raise SpeakError(f"the camera did not answer ({method})") from None
                self.sock.close()                       # (a server that closes after its 401)
                self._connect()
                continue
            told = headers.get("www-authenticate")
            # (a login that was refused is not tried again, cameras lock themselves; one that was good may need a new nonce)
            if status != 401 or last or not told or not (self.user or self.pwd) or (self.challenge and not self.let_in):
                break
            self.challenge, self.asked = told, 0
        self.let_in = self.let_in or status == 200
        return status, headers, body

    def _once(self, method, url, more):
        self.seq += 1
        lines = [f"{method} {url} RTSP/1.0", f"CSeq: {self.seq}", "User-Agent: Sara", f"Require: {BACK_CHANNEL}", *more]
        lines += [f"Session: {self.session}"] if self.session else []
        if self.challenge:
            self.asked += 1
            login = camfind._authorization(method, url, self.user, self.pwd, self.challenge, self.asked)
            lines += [f"Authorization: {login}"] if login else []
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"))
        return self._answer()

    def _more(self):
        chunk = self.sock.recv(4096)
        if not chunk:
            raise OSError("closed")
        self.data += chunk

    def _answer(self):
        """The next answer; what the camera sends in between (RTP and its reports, `$`) is passed over."""
        while True:
            while len(self.data) < 4:
                self._more()
            if self.data[:1] != b"$":
                break
            size = 4 + struct.unpack("!H", self.data[2:4])[0]
            while len(self.data) < size:
                self._more()
            self.data = self.data[size:]
        while b"\r\n\r\n" not in self.data:
            if len(self.data) > 65536:
                raise OSError("no RTSP answer")
            self._more()
        head, _, self.data = self.data.partition(b"\r\n\r\n")
        lines, headers = head.decode("latin-1").split("\r\n"), {}
        m = re.match(r"RTSP/1\.\d\s+(\d{3})", lines[0])
        if not m:
            raise OSError("no RTSP answer")
        for line in lines[1:]:
            k, sep, v = line.partition(":")
            if sep:
                headers.setdefault(k.strip().lower(), []).append(v.strip())
        size = (headers.get("content-length") or ["0"])[0]
        size = min(int(size), 65536) if size.isdigit() else 0
        while len(self.data) < size:
            self._more()
        body, self.data = self.data[:size], self.data[size:]
        return int(m[1]), headers, body.decode("utf-8", "replace")

    def play(self, data):
        """The bytes of sound(), at the speed they are spoken; returns when the camera has had time to play them."""
        t = self.track
        status, headers, _ = self._ask("SETUP", t.url, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1")
        if status != 200:
            raise SpeakError(f"the camera did not open its loudspeaker (SETUP: {status}"
                             f"{', is somebody else speaking?' if status in (453, 455, 503) else ''})",
                             "speak_refused" if status in (401, 403) else "speak_failed")
        self.session = (headers.get("session") or [""])[0].partition(";")[0].strip() or None
        channel = re.search(r"interleaved=(\d+)", (headers.get("transport") or [""])[0])
        channel = int(channel[1]) & 0xFF if channel else 0
        status, _, _ = self._ask("PLAY", self.whole, "Range: npt=0.000-")
        if status != 200:
            raise SpeakError(f"the camera did not open its loudspeaker (PLAY: {status})",
                             "speak_refused" if status in (401, 403) else "speak_failed")
        size, silence = int(t.rate * PACKET_S), CODECS[t.codec][1]
        number, stamp, ssrc = secrets.randbelow(1 << 15), secrets.randbits(31), secrets.randbits(32)
        start = time.monotonic()
        for i in range(0, len(data), size):
            early = start + i / t.rate - AHEAD_S - time.monotonic()
            if early > 0:
                time.sleep(early)
            rtp = struct.pack("!BBHII", 0x80, t.payload | (0x80 if i == 0 else 0), number & 0xFFFF, stamp & 0xFFFFFFFF, ssrc)
            rtp += data[i:i + size].ljust(size, silence)
            try:
                self.sock.sendall(struct.pack("!cBH", b"$", channel, len(rtp)) + rtp)
            except OSError:
                raise SpeakError(f"the camera ended the connection after {i / t.rate:.1f} s of the sound") from None
            number, stamp = number + 1, stamp + size
        time.sleep(max(0.0, start + len(data) / t.rate - time.monotonic()) + END_S)


def line(url, onvif_url=None):
    """The Line to a camera's loudspeaker, over its own `url` or the address its ONVIF names; SpeakError where there is no way.
    onvif_url: its `onvif` line in cameras.ini, whose login may more."""
    own = auth.resolve_input_uri(url, quiet=True)
    if not own or not own.lower().startswith("rtsp://"):
        raise SpeakError("its stream is not one of RTSP (rtsp://), which is the way to a loudspeaker" if own else
                         "the camera gave no address for its stream")
    try:
        host, port, user, pwd = onvif.address(url, onvif_url)[:4]
    except onvif.OnvifError as e:
        raise SpeakError(str(e)) from None
    if onvif_url:
        own = auth._with_credentials(camfind._without_credentials(own), user, pwd)
    way = Line(own)
    if way.track:
        return way
    way.close()
    other = auth.find_stream("onvif", user, pwd, host, port)        # (some makers have the back channel at that address alone)
    if other and camfind._without_credentials(other) != camfind._without_credentials(own) and other.lower().startswith("rtsp://"):
        way = Line(other)
        if way.track:
            return way
        way.close()
    raise SpeakError("the camera offers no way to a loudspeaker (its stream has no ONVIF audio back channel); one that speaks in "
                     "its maker's app alone cannot be reached", "no_loudspeaker")


HELP = f"""\
sara speak ID FILE        the sound of FILE (WAV, MP3, a video: what FFmpeg reads, at most {MAX_S:g} s) through the camera's
                          loudspeaker
sara speak ID             whether the camera has a way to its loudspeaker; nothing is heard
  --json                  the answer for a program

The way is ONVIF's audio back channel, in the camera's own stream, with the login of its `url` or of its `onvif` line in
cameras.ini. A loudspeaker that is only reached with its maker's app is not reached here. The camera need not run in Sara,
and its picture runs on. How loud it is, is a setting of the camera."""


def run(url, onvif_url=None, path=None):
    """`sara speak ID [FILE]`: (the answer as a dict, the same in words)."""
    if path and not os.path.isfile(path):
        raise SpeakError(f"no such file: {path}", "bad_sound")
    way = line(url, onvif_url)
    try:
        t, out = way.track, {"codec": way.track.codec, "rate": way.track.rate}
        if path is None:
            return out, f"its loudspeaker can be spoken through ({t.codec}, {t.rate} Hz)"
        data = sound(path, t.codec, t.rate)
        way.play(data)
        return {**out, "seconds": round(len(data) / t.rate, 1)}, f"{len(data) / t.rate:.1f} s of sound sent to its loudspeaker"
    finally:
        way.close()
