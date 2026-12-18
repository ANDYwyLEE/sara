"""`sara look ID` of a camera that does not run (camsource.py, cams._from_source): the launcher connects to the
camera's source itself, reads to its first key picture, makes the still with recent.look_kept and disconnects.
Every source here is a file the test makes or a socket of its own on 127.0.0.1."""
import io
import json
import os
import socket
import threading
import time
from fractions import Fraction

import av
import numpy as np
import pytest

from sara import camsource
from sara import cams
from sara.recent import LookError

SECRET = "s3cret-Pa55"


# ---------------------------------------------------------------- what is taken from cameras.ini

def test_only_the_source_and_the_input_side_of_ffmpeg_are_taken():
    """A camera that records, streams and writes events: of its options the source and its --ffmpeg alone."""
    cam = cams.Camera("gate", {"url": f"rtsp://admin:{SECRET}@127.0.0.1:1/live",
                               "opts": f"-r -e libx264 --accel cuda -t rtmp://127.0.0.1:1/{SECRET} --events "
                                       f"--ffmpeg \"-rtsp_transport udp -b:v 4M\" --recent 2m"})
    url, ffmpeg = camsource.source_of(cams.camera_args(cam, {"opts": "--headless -l DEBUG"}))
    assert url == f"rtsp://admin:{SECRET}@127.0.0.1:1/live" and ffmpeg.strip() == "-rtsp_transport udp -b:v 4M"
    file, fmt, options, device, short = camsource.open_plan(url, ffmpeg)
    assert options["rtsp_transport"] == "udp"                       # the camera's own --ffmpeg, as its reader has it
    assert "b" not in options and "b:v" not in options              # an encoder's option goes nowhere here
    assert short and not device and fmt is None
    # [defaults] opts come first, the camera's own after them (the last value counts, as in the camera's process)
    cam = cams.Camera("yard", {"url": "rtsp://127.0.0.1:1/a", "opts": "--ffmpeg \"-probesize 99\""})
    assert camsource.source_of(cams.camera_args(cam, {"opts": "--ffmpeg \"-probesize 5\""}))[1].strip() == \
        "-probesize 99"
    with pytest.raises(ValueError):
        camsource.source_of(cams.camera_args(cams.Camera("bad", {"url": "rtsp://x/", "opts": "-f"}), {}))


def test_rtsp_is_opened_with_short_probing_and_its_own_ffmpeg_wins():
    _, _, options, _, short = camsource.open_plan("rtsp://127.0.0.1/live")
    assert short and {k: options[k] for k in camsource.SHORT_PROBE} == camsource.SHORT_PROBE
    assert options["rtsp_transport"] == "tcp"
    assert camsource.open_plan("RTSPS://127.0.0.1/live")[4]
    _, _, options, _, short = camsource.open_plan("rtsp://127.0.0.1/live", "-probesize 5000000 -analyzeduration 2M")
    assert short and options["probesize"] == "5000000" and options["analyzeduration"] == "2M"
    assert options["fpsprobesize"] == "0"
    _, _, options, _, short = camsource.open_plan("rtsp://127.0.0.1/live", short=False)
    assert not short and not set(camsource.SHORT_PROBE) & set(options)
    for src, ffmpeg in (("http://127.0.0.1/video.mjpg", ""), ("/videos/a.mp4", ""), ("rtsp://127.0.0.1/x", "-f mjpeg -i"),
                        ("srt://127.0.0.1:9000", "")):
        _, fmt, options, _, short = camsource.open_plan(src, ffmpeg)
        assert not short and not set(camsource.SHORT_PROBE) & set(options), src
    assert camsource.open_plan("rtsp://127.0.0.1/x", "-f mjpeg -i")[1] == "mjpeg"
    if camsource.LINUX:
        assert camsource.open_plan("0")[1:4:2] == ("v4l2", True)


# ---------------------------------------------------------------- a source the test makes

def _video(path, size=(320, 240), seconds=2, fps=10, gop=10):
    """A small H.264 file: the left half red, the right half blue."""
    with av.open(str(path), "w") as c:
        s = c.add_stream("libx264", rate=fps)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = size[0], size[1], "yuv420p"
        s.codec_context.gop_size = gop
        s.codec_context.options = {"bf": "0", "preset": "ultrafast", "threads": "1"}
        img = np.zeros((size[1], size[0], 3), np.uint8)
        img[:, :size[0] // 2] = (220, 30, 30)
        img[:, size[0] // 2:] = (30, 30, 220)
        for i in range(seconds * fps):
            f = av.VideoFrame.from_ndarray(img, format="rgb24").reformat(format="yuv420p")
            f.pts = i
            for p in s.encode(f):
                c.mux(p)
        for p in s.encode():
            c.mux(p)
    return str(path)


def _decode_jpeg(path):
    with av.open(path) as c:
        return next(c.decode(video=0)).to_ndarray(format="rgb24")


@pytest.fixture
def launcher(tmp_path, monkeypatch):
    """`sara look ...` of the launcher, in this process, against a cameras.ini of the test: (run, folder).  No
    camera runs; a process that would be started fails the test."""
    import subprocess
    run_dir = tmp_path / "run"
    run_dir.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run_dir))
    monkeypatch.setattr(cams, "runtime_dir", lambda: str(run_dir / "sara"))
    monkeypatch.setattr(cams, "read_pids", lambda: {})
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("a process was started"))

    def run(ini_text, *words, capsys=None):
        ini = tmp_path / "cameras.ini"
        ini.write_text(ini_text)
        os.chmod(ini, 0o600)
        return cams.main(["-c", str(ini), "look", *words])
    return run, tmp_path


def test_a_still_of_a_camera_that_does_not_run(launcher, capsys):
    run, folder = launcher
    src = _video(folder / "cam.mp4")
    videos = folder / "videos"
    ini = (f"[defaults]\nopts = --headless\n[cam]\nurl = {src}\n"
           f"opts = -r -e libx264 --recording-dir {videos} -t rtmp://127.0.0.1:1/{SECRET} --events-dir {folder / 'ev'}\n")
    out = str(folder / "one.jpg")
    t0 = time.time()
    assert run(ini, "cam", "-o", out, "--json") == 0
    r = json.loads(capsys.readouterr().out)
    assert r["ok"] and r["source"] == "camera" and r["path"] == out and r["decoded"] == 1
    assert (r["width"], r["height"], r["source_width"], r["source_height"]) == (320, 240, 320, 240)
    assert r["notes"] == ["cam is not running: connected for this still"] and r["columns"] == 1
    assert t0 - 1 <= r["stills"][0]["t"] <= time.time() and r["age_seconds"] >= 0 and r["ms"] >= 0
    assert r["bytes"] == os.path.getsize(out)
    rgb = _decode_jpeg(out)
    assert rgb.shape == (240, 320, 3)
    assert rgb[120, 60, 0] > 150 and rgb[120, 60, 2] < 100 and rgb[120, 260, 2] > 150 and rgb[120, 260, 0] < 100
    assert not videos.exists() and not (folder / "ev").exists()   # nothing recorded, no events written

    # --zoom and --width: the right half, 100 wide, cut out of the camera's pixels
    assert run(ini, "cam", "-o", out, "--json", "--zoom", "0.5,0,0.5,1", "--width", "100") == 0
    r = json.loads(capsys.readouterr().out)
    assert (r["width"], r["height"], r["region"]) == (100, 150, "0.5,0,0.5,1")
    rgb = _decode_jpeg(out)
    assert rgb.shape == (150, 100, 3) and rgb[:, :, 2].mean() > 150 and rgb[:, :, 0].mean() < 100

    # the line for a person
    assert run(ini, "cam", "-o", out) == 0
    text = capsys.readouterr().out
    assert text.startswith("cam  ") and "320x240" in text and "! cam is not running: connected for this still" in text


def test_the_rule_of_when_it_connects(launcher, capsys, monkeypatch):
    """Named, in cameras.ini, not running, a still of now: connected to.  Without ids, with --at or --from, over
    HTTP: not."""
    run, folder = launcher
    asked = []
    real = camsource.still
    monkeypatch.setattr(camsource, "still", lambda *a, **k: asked.append(a[0]) or real(*a, **k))
    ini = f"[cam]\nurl = {_video(folder / 'cam.mp4')}\n"
    assert run(ini, "--json") == 1 and json.loads(capsys.readouterr().out)["error"] == "not_running"
    for words in (("--at", "-10s"), ("--from", "-1m")):
        # a moment of a camera that does not run and has no recordings: the call that works is a still of now
        assert run(ini, "cam", "--json", *words) == 1
        r = json.loads(capsys.readouterr().out)
        assert (r["error"], r["hint"]) == ("not_running", "sara look cam"), words
        assert r["message"] == ("cam is not running and has no recordings: nothing holds its past; a still of now "
                                "connects to it.")
    replies = []
    monkeypatch.setattr(cams.DOOR, "emit", lambda cmd, reply: replies.append(reply), raising=False)
    assert run(ini, "cam", "--json") == 1
    assert replies[0]["error"] == "not_running" and "`sara look cam` on Sara's computer" in replies[0]["message"]
    assert run(ini, "cam", "--json", "--at", "-10s") == 1                      # over HTTP: no still of now there
    assert (replies[1]["error"], replies[1]["hint"]) == ("not_running", "sara cameras")
    assert replies[1]["message"] == "cam is not running (its owner starts it)."
    monkeypatch.setattr(cams.DOOR, "emit", None)
    assert asked == []
    assert run(ini, "cam", "--json") == 0 and asked == ["cam"]
    capsys.readouterr()


def test_several_ids_side_by_side(launcher, capsys):
    run, folder = launcher
    ini = "".join(f"[c{i}]\nurl = {_video(folder / f'c{i}.mp4')}\n" for i in range(3))
    assert run(ini, "c0", "c1", "c2", "--json", "--dir", str(folder / "out")) == 0
    got = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r["camera"] for r in got] == ["c0", "c1", "c2"] and all(r["source"] == "camera" for r in got)
    assert len(os.listdir(folder / "out")) == 3


# ---------------------------------------------------------------- the second attempt

def test_short_probing_that_gives_nothing_is_tried_once_more_with_normal_probing(tmp_path, monkeypatch):
    src = _video(tmp_path / "cam.mp4")
    opened = []

    def open_input(file, fmt, options, timeout):
        opened.append(dict(options))
        if options.get("probesize") == "32":
            raise av.error.InvalidDataError(1094995529, "Invalid data found when processing input", file)
        return av.open(src)

    monkeypatch.setattr(camsource, "open_input", open_input)
    monkeypatch.setattr(camsource, "probe", lambda file, budget: (None, None))
    data, info, stages = camsource.still("cam", f"rtsp://u:{SECRET}@127.0.0.1:1/live")
    assert len(opened) == 2 and opened[0]["probesize"] == "32" and "probesize" not in opened[1]
    assert opened[1]["rtsp_transport"] == "tcp" and info["decoded"] == 1 and "again" in stages
    assert [k for k in ("start", "again", "opened", "first_packet", "key", "decoded", "jpeg") if k in stages] == \
        sorted(stages, key=stages.get)

    # a key picture that gives no picture the short way: the same
    from sara import recent
    real, calls = recent.look_kept, []

    def look_kept(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise LookError("the decoder made no picture of what is in memory")
        return real(*a, **k)

    opened.clear()
    monkeypatch.setattr(camsource, "open_input", lambda *a: opened.append(a[2]) or av.open(src))
    monkeypatch.setattr(recent, "look_kept", look_kept)
    camsource.still("cam", "rtsp://127.0.0.1:1/live")
    assert len(opened) == 2 and len(calls) == 2 and "probesize" not in opened[1]

    # a refusal is not tried again: the camera's answer would be the same
    opened.clear()

    def refuses(file, fmt, options, timeout):
        opened.append(1)
        raise av.error.HTTPUnauthorizedError(-825242872, "Server returned 401 Unauthorized (authorization failed)")

    monkeypatch.setattr(camsource, "open_input", refuses)
    with pytest.raises(LookError) as e:
        camsource.still("cam", "rtsp://127.0.0.1:1/live")
    assert opened == [1] and e.value.code == "failed" and "401" in str(e.value)


# ---------------------------------------------------------------- errors and their words

class _RTSP:
    """An RTSP server of the test on 127.0.0.1: OPTIONS answered, DESCRIBE with `status` (or no answer)."""
    def __init__(self, status=None):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.status, self.seen = status, []
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.talk, args=(conn,), daemon=True).start()

    def talk(self, conn):
        f = conn.makefile("rb")
        try:
            while True:
                lines = []
                while True:
                    line = f.readline()
                    if not line:
                        return
                    if not line.strip():
                        break
                    lines.append(line.decode("latin-1").strip())
                self.seen.append(lines[0])
                if self.status is None:
                    continue                                    # takes the connection, answers nothing
                cseq = next((x.split(":", 1)[1].strip() for x in lines if x.lower().startswith("cseq")), "1")
                if lines[0].startswith("OPTIONS"):
                    reply = f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nPublic: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n\r\n"
                else:
                    reply = f"RTSP/1.0 {self.status}\r\nCSeq: {cseq}\r\n"
                    if self.status.startswith("401"):
                        reply += 'WWW-Authenticate: Basic realm="cam"\r\n'
                    reply += "\r\n"
                conn.sendall(reply.encode())
        except OSError:
            pass
        finally:
            conn.close()

    def close(self):
        self.sock.close()


def _fails(url, code, *words, **kw):
    with pytest.raises(LookError) as e:
        camsource.still("cam", url, **kw)
    text = str(e.value)
    assert e.value.code == code and all(w in text for w in words), text
    assert SECRET not in text and "127.0.0.1" not in text and "rtsp" not in text, text
    return text


def test_the_words_of_a_camera_that_cannot_be_reached_or_refuses(monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    closed = s.getsockname()[1]
    s.close()
    t0 = time.monotonic()
    _fails(f"rtsp://admin:{SECRET}@127.0.0.1:{closed}/live", "failed", "cam refuses the connection")
    # at the refusal: the probe, not an open that waits its 5 s.  (Windows says that a port refuses only after it
    # has tried it for 2 s: measured 2.02 s on a PC with Windows 11, 0.2 s for the whole command on Linux.)
    assert time.monotonic() - t0 < (4 if os.name == "nt" else 2)
    for status, words in (("401 Unauthorized", ("user name and password", "401")),
                          ("404 Not Found", ("no stream at the path", "404")),
                          ("400 Bad Request", ("refuses the request", "400"))):
        server = _RTSP(status)
        try:
            _fails(f"rtsp://admin:{SECRET}@127.0.0.1:{server.port}/live", "failed", *words)
            assert server.seen and server.seen[0].startswith("OPTIONS")
        finally:
            server.close()
    monkeypatch.setenv("SARA_TIMEOUT", "1000000")
    server = _RTSP(None)
    try:
        t0 = time.monotonic()
        _fails(f"rtsp://admin:{SECRET}@127.0.0.1:{server.port}/live", "failed", "did not answer in 1 s")
        assert time.monotonic() - t0 < 4
    finally:
        server.close()


class _Endless:
    """A source that sends pictures and never a key picture: a real stream's demuxer, its key picture left out."""
    def __init__(self, path, endless=True):
        self.c, self.endless = av.open(path), endless
        self.streams = self.c.streams
        self.packets = [bytes(p) for p in self.c.demux(video=0) if p.size and not p.is_keyframe]

    def demux(self, stream):
        while True:
            for data in self.packets:
                time.sleep(0.02)
                yield av.Packet(data)
            if not self.endless:
                return

    def close(self):
        self.c.close()


def test_no_key_picture_in_time_and_no_video(tmp_path, monkeypatch):
    src = _video(tmp_path / "cam.mp4")
    monkeypatch.setattr(camsource, "probe", lambda file, budget: (None, None))
    monkeypatch.setenv("SARA_TIMEOUT", "1000000")
    monkeypatch.setattr(camsource, "open_input", lambda *a: _Endless(src))
    t0 = time.monotonic()
    text = _fails(f"rtsp://u:{SECRET}@127.0.0.1:1/x", "timeout", "no key picture came from cam in", limit=2.5)
    assert 1.2 < time.monotonic() - t0 < 3.0 and "longer key picture interval" in text

    # a source that ends before a key picture, and one without video
    monkeypatch.setattr(camsource, "open_input", lambda *a: _Endless(src, endless=False))
    _fails("rtsp://127.0.0.1:1/x", "no_pictures", "cam's source ended without a key picture")
    wav = tmp_path / "sound.wav"
    with av.open(str(wav), "w") as c:
        s = c.add_stream("pcm_s16le", rate=8000)
        s.codec_context.layout = "mono"
        f = av.AudioFrame.from_ndarray(np.zeros((1, 800), np.int16), format="s16", layout="mono")
        f.sample_rate, f.pts, f.time_base = 8000, 0, Fraction(1, 8000)
        for p in s.encode(f):
            c.mux(p)
        for p in s.encode():
            c.mux(p)
    monkeypatch.setattr(camsource, "open_input", lambda *a: av.open(str(wav)))
    _fails(f"rtsp://u:{SECRET}@127.0.0.1:1/x", "no_pictures", "cam's source has no video")


def test_the_launcher_says_it_without_the_address(launcher, capsys):
    """Every failure through the launcher: on the line for a person and in JSON, never the address or password."""
    run, folder = launcher
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    closed = s.getsockname()[1]
    s.close()
    server = _RTSP("401 Unauthorized")
    ini = (f"[a]\nurl = rtsp://admin:{SECRET}@127.0.0.1:{closed}/live\n"
           f"[b]\nurl = rtsp://admin:{SECRET}@127.0.0.1:{server.port}/{SECRET}\n"
           f"[c]\nurl = rtsp://admin:se/{SECRET}@127.0.0.1:{server.port}/live\n"
           f"[d]\nurl = {folder / 'nothing-here.mp4'}\n")
    try:
        assert run(ini, "a", "b", "c", "d", "--json") == 1
        out = capsys.readouterr().out
        got = {r["camera"]: r for r in map(json.loads, out.splitlines())}
        assert run(ini, "a", "b", "c", "d") == 1
        out += capsys.readouterr().out
    finally:
        server.close()
    assert {k: r["error"] for k, r in got.items()} == {"a": "failed", "b": "failed", "c": "failed", "d": "failed"}
    assert "refuses the connection" in got["a"]["message"] and "401" in got["b"]["message"]
    assert SECRET not in out and "127.0.0.1" not in out and "rtsp:" not in out, out


def test_a_brand_shortcut_is_resolved_as_the_camera_s_reader_resolves_it(tmp_path, monkeypatch):
    from sara import auth
    src = _video(tmp_path / "cam.mp4")
    asked = []
    monkeypatch.setattr(auth, "resolve_input_uri", lambda uri, **kw: asked.append(uri) or src)
    data, info, _ = camsource.still("cam", f"onvif://admin:{SECRET}@127.0.0.1")
    assert asked == [f"onvif://admin:{SECRET}@127.0.0.1"] and info["source_width"] == 320
    monkeypatch.setattr(auth, "resolve_input_uri", lambda uri, **kw: None)
    monkeypatch.setattr(auth, "last_failure", lambda: f"ONVIF: no answer from rtsp://admin:{SECRET}@127.0.0.1")
    text = _fails(f"onvif://admin:{SECRET}@127.0.0.1", "failed", "cam's address could not be found")
    assert "ONVIF: no answer" in text
