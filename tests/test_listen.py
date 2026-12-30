"""sara.listen: the samples of a camera's sound on standard output (a sound file stands for the camera), and what is said where
there are none."""
import io
import json
import math
import os
import struct
import sys
import types
import wave

import av
import pytest

from sara import listen
from test_cams_launcher import home, run                                   # noqa: F401  (home: a fixture)


@pytest.fixture
def tone(tmp_path):
    p = tmp_path / "mic.wav"
    with wave.open(str(p), "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", ""))
        w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(i / 3))) for i in range(8000)))
    return p


class Out(io.BytesIO):
    """A standard output for bytes.  most: its reader goes after that many."""
    def __init__(self, tty=False, most=None):
        super().__init__()
        self.tty, self.most = tty, most

    def isatty(self):
        return self.tty

    def write(self, b):
        if self.most is not None and self.tell() >= self.most:
            raise BrokenPipeError
        return super().write(b)


def listening(home, monkeypatch, *tokens, **kw):                            # noqa: F811
    out = Out(**kw)
    monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(buffer=out, write=lambda s: 0, flush=lambda: None, fileno=lambda: -1))
    monkeypatch.setattr(os, "dup2", lambda *a: None)
    return run(home, "listen", *tokens), out.getvalue()


def test_the_samples(home, tone, monkeypatch, capsys):                      # noqa: F811
    (home / "cameras.ini").write_text(f"[yard]\nurl = {tone}\n", encoding="utf-8")
    code, sound = listening(home, monkeypatch, "yard", "--json")
    first, last = [json.loads(x) for x in capsys.readouterr().err.splitlines()]
    assert first == {"ok": True, "format": "s16le", "channels": 1, "rate": 16000, "camera": "yard"}
    assert code == 1 and last["error"] == "ended"                           # (a camera's sound has no end: this one was cut)
    values = struct.unpack(f"<{len(sound) // 2}h", sound)
    assert abs(len(values) - 16000) < 100 and 8000 < max(values) < 10000


def test_a_reader_that_goes_is_the_end(home, tone, monkeypatch, capsys):    # noqa: F811
    (home / "cameras.ini").write_text(f"[yard]\nurl = {tone}\n", encoding="utf-8")
    code, sound = listening(home, monkeypatch, "yard", most=4000)
    assert code == 0 and 4000 <= len(sound) < 20000 and capsys.readouterr().err == ""


@pytest.mark.parametrize("tokens,error", [(["gone"], "unknown_camera"), (["yard", "x"], "bad_request"), (["--loud"], "bad_request"),
                                          (["yard"], "listen_failed")])
def test_why_there_is_no_sound(home, monkeypatch, capsys, tokens, error):   # noqa: F811
    (home / "cameras.ini").write_text("[yard]\nurl = rtsp://me:se%40cret@127.0.0.1:9/live\n", encoding="utf-8")
    code, sound = listening(home, monkeypatch, *tokens, "--json")
    err = capsys.readouterr().err
    assert code == 1 and sound == b"" and json.loads(err)["error"] == error and "cret" not in err


def test_not_to_a_terminal(home, tone, monkeypatch, capsys):                # noqa: F811
    (home / "cameras.ini").write_text(f"[yard]\nurl = {tone}\n", encoding="utf-8")
    assert listening(home, monkeypatch, "yard", tty=True) == (1, b"") and "not a terminal" in capsys.readouterr().err


def test_an_rtsp_camera_is_asked_for_its_sound_alone(tone, monkeypatch):
    asked, real = {}, av.open
    monkeypatch.setattr(av, "open", lambda url, **kw: asked.update(kw, url=url) or real(str(tone)))
    assert b"".join(listen.samples("rtsp://me:x@cam/live"))
    assert asked["options"]["allowed_media_types"] == "audio" and asked["timeout"] == (listen.ANSWER_S, listen.QUIET_S)


@pytest.fixture
def both(tmp_path):
    """Two seconds of a picture with sound."""
    p = tmp_path / "both.mkv"
    with av.open(str(p), "w") as f:
        v, a = f.add_stream("mpeg4", rate=5), f.add_stream("pcm_s16le", rate=8000, layout="mono")
        v.width, v.height, v.pix_fmt = 64, 48, "yuv420p"
        for i in range(10):
            f.mux(v.encode(av.VideoFrame(64, 48, "yuv420p")))
            sound = av.AudioFrame("s16", "mono", 1600)
            sound.rate, sound.pts = 8000, i * 1600
            sound.planes[0].update(struct.pack("<1600h", *[1000] * 1600))
            f.mux(a.encode(sound))
        f.mux(v.encode())
    return p


def camera(monkeypatch, alone, both, asked):
    """av.open for a camera that sends its sound with the picture only.  alone: what the question for the sound alone meets."""
    real = av.open

    def answer(url, options=None, **kw):
        asked.append(options)
        return alone(real) if "allowed_media_types" in options else real(str(both))
    monkeypatch.setattr(av, "open", answer)


class Mute:
    """A connection that announces a sound and brings none."""
    def __init__(self, f):
        self.f, self.streams = f, f.streams

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()

    def demux(self):
        raise av.error.ExitError(1414092869, "Immediate exit requested")


@pytest.mark.parametrize("slow", [False, True])
def test_a_camera_that_sends_its_sound_with_the_picture_only(tone, both, monkeypatch, slow):
    """slow: FFmpeg waited for the first packet while it opened the stream; else the wait for one ends without any."""
    asked, there, clock = [], [], [0.0]
    monkeypatch.setattr(listen, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))

    def alone(real):
        clock[0] += listen.ANSWER_S + 2 if slow else 1
        return Mute(real(str(tone)))
    camera(monkeypatch, alone, both, asked)
    sound = b"".join(listen.samples("rtsp://me:x@cam/live", lambda: there.append(1)))
    assert abs(len(sound) // 2 - 32000) < 100 and there == [1]
    assert asked == [{"rtsp_transport": "tcp", "allowed_media_types": "audio"}, {"rtsp_transport": "tcp"}]


def test_a_picture_that_goes_on_without_the_sound_is_the_end(tone, both, monkeypatch):
    clock = [0.0]

    def later():
        clock[0] += listen.QUIET_S / 2 + 1
        return clock[0]
    monkeypatch.setattr(listen, "time", types.SimpleNamespace(monotonic=later))
    p = both.with_name("late.mkv")
    with av.open(str(p), "w") as f:
        v = f.add_stream("mpeg4", rate=5)
        f.add_stream("pcm_s16le", rate=8000, layout="mono")
        v.width, v.height, v.pix_fmt = 64, 48, "yuv420p"
        for _ in range(10):
            f.mux(v.encode(av.VideoFrame(64, 48, "yuv420p")))
        f.mux(v.encode())
    camera(monkeypatch, lambda real: Mute(real(str(tone))), p, [])
    there = []
    with pytest.raises(listen.ListenError, match="its picture and no sound"):
        list(listen.samples("rtsp://me:x@cam/live", lambda: there.append(1)))
    assert there == []                                                      # (nothing is said to be there that is not)


def test_a_camera_without_a_microphone(tmp_path):
    p = tmp_path / "silent.mkv"
    with av.open(str(p), "w") as f:
        s = f.add_stream("mpeg4", rate=5)
        s.width, s.height, s.pix_fmt = 64, 48, "yuv420p"
        f.mux(s.encode(av.VideoFrame(64, 48, "yuv420p")))
        f.mux(s.encode())
    with pytest.raises(listen.ListenError, match="no sound") as e:
        next(listen.samples(str(p)))
    assert e.value.error == "no_sound"
