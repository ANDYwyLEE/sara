"""examples/detector: the example of a detector beside Sara, run as a user runs it, against a `sara` that is the real
launcher (cams.main) with the made-up cameras of api_world, each call in a process of its own.  The world's gate
shows a still scene with a mark that moves 25 pixels a picture; its streams end with the reasons a test gives."""
import json
import os
import signal
import stat
import subprocess
import sys
import time

import pytest

import api_world

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DETECTOR = os.path.join(ROOT, "examples", "detector", "detector.py")

FAKE = '''#!{python}
"""`sara` of the made-up cameras: every call a world of its own (the world's clock stands still), the calls written
down with what they printed; the n-th stream ends with the n-th reason of FAKE_SARA_ENDS."""
import contextlib, io, json, os, sys
sys.path[:0] = [{root!r}, {tests!r}]
import api_world
from sara import cams
from sara import relay
here = os.environ["FAKE_SARA_DIR"]
log = os.path.join(here, "calls")
calls = [json.loads(x) for x in open(log)] if os.path.exists(log) else []
streams = sum(c["args"][0] == "stream" for c in calls)
ends = json.loads(os.environ.get("FAKE_SARA_ENDS") or "[]")
reason = ends[streams] if streams < len(ends) else "stopped"
world = os.path.join(here, f"world{{len(calls)}}-{{os.getpid()}}")
os.makedirs(world)
w = api_world.World(world)
w.stop_streams = not os.environ.get("FAKE_SARA_OPEN")       # (open: the camera goes on sending nothing new)
end_all = relay.Relay.end_all
relay.Relay.end_all = lambda self, code, message, wait=0.0: end_all(self, reason, f"the test ends it: {{reason}}", wait)
if sys.argv[1] == "stream":
    open(os.path.join(here, "streaming"), "w").close()
out, err = io.StringIO(), io.StringIO()
saved = sys.stdout, sys.stderr
class Both(io.TextIOBase):          # what it prints goes where it goes, and into the log
    def __init__(self, real, copy): self.real, self.copy, self.buffer = real, copy, real.buffer
    def write(self, s): self.copy.write(s); return self.real.write(s)
    def flush(self): self.real.flush()
    def fileno(self): return self.real.fileno()
    def isatty(self): return False
sys.stdout, sys.stderr = Both(sys.stdout, out), Both(sys.stderr, err)
with w.patched():
    code = cams.main(["-c", w.ini] + sys.argv[1:])
sys.stdout, sys.stderr = saved
with open(log, "a") as f:
    f.write(json.dumps({{"args": sys.argv[1:], "out": out.getvalue(), "err": err.getvalue(), "exit": code}}) + "\\n")
sys.exit(code)
'''


@pytest.fixture
def sara(tmp_path):
    """The `--sara` command (Windows: Python and the script, which it cannot start by itself)."""
    fake = tmp_path / "sara"
    fake.write_text(FAKE.format(python=sys.executable, root=ROOT, tests=os.path.join(ROOT, "tests")))
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    return f'"{sys.executable}" "{fake}"' if os.name == "nt" else str(fake)


def run(sara, tmp_path, *args, ends=(), open_=False, **kw):
    env = dict(os.environ, FAKE_SARA_DIR=str(tmp_path), FAKE_SARA_ENDS=json.dumps(list(ends)),
               QT_QPA_PLATFORM="offscreen")
    if open_:
        env["FAKE_SARA_OPEN"] = "1"
    if os.name == "nt":                         # (a group of its own: Ctrl-Break reaches it and its children alone)
        kw.setdefault("creationflags", subprocess.CREATE_NEW_PROCESS_GROUP)
    return subprocess.Popen([sys.executable, DETECTOR, *args, "--sara", sara], env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


def calls(tmp_path):
    return [json.loads(x) for x in (tmp_path / "calls").read_text().splitlines()]


def mark_at(t):
    """Where the world's moving mark is in the picture of moment t: (left, top, right, bottom) in pixels."""
    i = round((t - 0.04 - (api_world.NOW - api_world.HELD_S)) * api_world.FPS) % api_world.GOP
    x = 40 + i * 25
    return x, 230, x + 30, 290


def holds(region, box, slack=4):
    """A region (rx,ry,rw,rh) holds a box of pixels, give or take `slack` pixels (the stand-in looks at every
    fourth pixel of the world's 640x360)."""
    w, h = api_world.SIZE
    rx, ry, rw, rh = (float(v) for v in region.split(","))
    left, top, right, bottom = box
    return (rx * w <= left + slack and ry * h <= top + slack and (rx + rw) * w >= right - slack
            and (ry + rh) * h >= bottom - slack)


def test_the_example_notes_the_moving_mark_reopens_after_each_end_and_gives_up_when_the_camera_stops(sara, tmp_path):
    """One note per stream (the mark moves all through its 20 pictures: one thing, ended with the stream), its
    region around the mark in the picture of its moment, written by the real `sara note` (in a thread of the
    example's own, beside its next stream).  After `fell_behind` it
    asks again from its last picture and looks at none twice (memory begins that stream at a key picture it has
    seen); after `changed` again from now; `stopped` ends it with exit 1."""
    p = run(sara, tmp_path, "gate", ends=["fell_behind", "changed", "stopped"])
    out, err = p.communicate(timeout=120)
    assert p.returncode == 1, err
    got = calls(tmp_path)
    assert sorted(c["args"][0] for c in got) == ["cameras", "note", "note", "stream", "stream", "stream"], err
    streams = [c for c in got if c["args"][0] == "stream"]
    ended = [json.loads(c["err"].splitlines()[-1]) for c in streams]
    assert [e["ended"] for e in ended] == ["fell_behind", "changed", "stopped"]
    assert streams[0]["args"] == ["stream", "gate", "--json"] and streams[2]["args"] == ["stream", "gate", "--json"]
    assert streams[1]["args"][:4] == ["stream", "gate", "--json", "--from"]
    assert abs(float(streams[1]["args"][4]) - ended[0]["to"]["t"]) < 0.0015        # its last picture's moment
    for c in (x for x in got if x["args"][0] == "note"):
        assert c["exit"] == 0
        note = json.loads(c["out"])["note"]
        assert note["kind"] == "change" and note["by"] == "example-detector" and note["text"] == "something changed"
        assert holds(note["region"], mark_at(note["t"])), (note, mark_at(note["t"]))
        assert note["data"]["pictures"] == 9 and note["data"]["from"] <= note["t"] <= note["data"]["to"]
    assert len(out.splitlines()) == 2 and "the stream ended: stopped" in err


def test_sigterm_ends_its_stream_writes_what_it_saw_and_exits_0(sara, tmp_path):
    """SIGTERM (and SIGINT) end the example as its user means it: its `sara stream` ends with `closed` and exit 0,
    the thing it was watching is noted, and it exits 0 with nothing on standard error but its own lines."""
    p = run(sara, tmp_path, "gate", open_=True)
    try:
        deadline = time.time() + 60
        while not (tmp_path / "streaming").exists() and time.time() < deadline:
            time.sleep(0.1)
        time.sleep(3)                           # (the stream's 20 pictures are read; the camera sends no more)
        p.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)   # (Windows: Ctrl-Break)
        out, err = p.communicate(timeout=60)
    finally:
        if p.poll() is None:
            p.kill()
    assert p.returncode == 0, err
    got = calls(tmp_path)
    assert [c["args"][0] for c in got] == ["cameras", "stream", "note"], err
    last = json.loads(got[1]["err"].splitlines()[-1])
    assert got[1]["exit"] == 0 and last["ended"] == "closed" and last["pictures"] == 20
    assert holds(json.loads(got[2]["out"])["note"]["region"], mark_at(json.loads(got[2]["out"])["note"]["t"]))
    assert "Traceback" not in err and len(out.splitlines()) == 1


def test_a_camera_without_event_files_is_told_before_anything_is_watched(sara, tmp_path):
    """Notes go into the camera's event files: the world's yard writes none, so the example says what its owner
    switches on and exits 1 before it opens a stream (with --dry it would watch and print)."""
    p = run(sara, tmp_path, "yard")
    out, err = p.communicate(timeout=60)
    assert p.returncode == 1 and "--events" in err and out == ""
    assert [c["args"][0] for c in calls(tmp_path)] == ["cameras"]


def test_dry_prints_the_notes_it_would_write_and_writes_none(sara, tmp_path):
    p = run(sara, tmp_path, "gate", "--dry")
    out, err = p.communicate(timeout=60)
    assert p.returncode == 1, err                                   # (the stream ends: the camera was stopped)
    assert [c["args"][0] for c in calls(tmp_path)] == ["stream"]
    assert len(out.splitlines()) == 1 and " note gate --kind change --by example-detector --at " in out
