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
