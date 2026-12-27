"""`sara standby ID` (standby.py): a camera process that holds no connection to its camera, connects when a picture
is asked of it, stays connected while it is used and disconnects when it is not.  The shared state with a made-up
clock, the reader thread on files the tests make, the control channel, the launcher with a fake camera, and one real
camera process.  Every source is a file of the test's own or a port on 127.0.0.1 that nothing listens on."""
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

import av
import numpy as np
import pytest

from sara import cams
from sara import standby
from sara.recent import LookError, Recent

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET = "s3cret-Pa55"
posix_only = pytest.mark.skipif(os.name == "nt", reason="the fake camera serves a Unix socket")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _video(path, size=(320, 240), seconds=2, fps=10, gop=10):
    """A small H.264 file (the left half red, the right half blue)."""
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


def _closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------- the shared state, with a made-up clock

def test_a_request_wakes_it_and_is_answered_by_the_connection_s_first_key_picture():
    clock = Clock()
    sb = standby.Standby("gate", idle_s=60, clock=clock)
    assert not sb.connected() and sb.state()["connected"] is False
    gen, made = sb.wake()
    assert (gen, made) == (1, True)
    assert sb.wait_wake()                                   # the reader thread is let go: a connection is asked for
    assert sb.begin() == 1
    assert sb.wake() == (1, True)                           # a second request while it connects waits for the same
    assert sb.opened(1, "h264", 1920, 1080, None)           # no facts were learned: learned from this connection
    got = []
    t = threading.Thread(target=lambda: got.append(sb.wait_key(1, limit=5)))
    t.start()
    time.sleep(0.1)
    assert t.is_alive()                                     # no key picture yet
    sb.key()
    t.join(2)
    assert got == [None] and sb.connected()
    assert sb.wake() == (1, False)                          # from memory at once now
    for _ in range(3):
        sb.done()
    assert sb.state()["connected"] and sb.state()["connections"] == 1


def test_the_idle_time_counts_from_the_last_use_and_an_open_stream_is_use():
    clock = Clock()
    sb = standby.Standby("gate", idle_s=60, clock=clock)
    sb.wake(); sb.wait_wake(); sb.begin(); sb.opened(1, "h264", 640, 360, None); sb.key()
    assert not sb.idle()                                    # busy: a request is being answered
    clock.t += 1000
    assert not sb.idle()
    sb.done()                                               # answered: the idle time counts from here
    clock.t += 59
    assert not sb.idle()
    assert not sb.idle(readers=1)                           # a stream is open: use, and the time of last use
    clock.t += 59
    assert not sb.idle()
    clock.t += 2
    assert sb.idle()
    gen, made = sb.wake()                                   # a still in that moment: from memory, and use again
    assert (gen, made) == (1, False) and not sb.idle()
    sb.done()
    sb.settle()
    sb.ended(1, "unused for 60 s")
    assert not sb.connected() and sb.state()["connected"] is False
    assert sb.wake() == (2, True)                           # the next request makes a new connection
    sb.done()


def test_a_connection_that_cannot_be_made_or_ends_before_a_key_picture_is_said_to_whoever_waits():
    sb = standby.Standby("gate", idle_s=60)
    gen, _ = sb.wake(); sb.wait_wake(); sb.begin()
    sb.failed(gen, "gate refuses the connection: nothing takes it at the port of its address (Connection refused).")
    with pytest.raises(LookError) as e:
        sb.wait_key(gen, limit=1)
    assert e.value.code == "failed" and "refuses the connection" in str(e.value)
    sb.done()
    gen, _ = sb.wake(); sb.wait_wake(); sb.begin(); sb.opened(gen, "h264", 640, 360, None)
    sb.ended(gen, "the stream ended")
    with pytest.raises(LookError) as e:
        sb.wait_key(gen, limit=1)
    assert e.value.code == "failed" and "ended before its first key picture (the stream ended)" in str(e.value)
    sb.done()
    gen, _ = sb.wake(); sb.wait_wake(); sb.begin(); sb.opened(gen, "h264", 640, 360, None)
    t0 = time.monotonic()
    with pytest.raises(LookError) as e:
        sb.wait_key(gen, limit=0.3)
    assert e.value.code == "timeout" and "no key picture came from gate in 0 s" in str(e.value)
    assert time.monotonic() - t0 < 2
    sb.stop()
    with pytest.raises(LookError) as e:
        sb.wait_key(gen, limit=5)
    assert "was stopped" in str(e.value)
    assert sb.wait_wake() is False


def test_the_facts_are_kept_and_learned_again_where_the_video_changed():
    sb = standby.Standby("gate", idle_s=60)
    sb.learned({"codec": "h264", "width": 1920, "height": 1080, "fps": 10, "audio": "pcm_mulaw 8000 Hz mono"}, 3.2)
    assert sb.state()["learning"] == {"state": "learned", "message": None, "seconds": 3.2}
    assert standby.facts_text(sb.facts) == "h264 1920x1080 10 fps, sound pcm_mulaw 8000 Hz mono"
    assert not sb.opened(1, "h264", 1920, 1080, "pcm_mulaw 8000 Hz mono")       # fits: short probing and the facts
    assert sb.facts["fps"] == 10 and not sb.relearn
    sb.ended(1, "x")
    assert sb.opened(2, "hevc", 2560, 1440, None)                                # another codec and size
    assert sb.facts == {"codec": "hevc", "width": 2560, "height": 1440, "fps": None, "audio": None}
    for i in range(int(standby.FPS_COUNT_S * 15) + 2):                          # 15 pictures a second, by timestamps
        sb.picture(100.0 + i / 15)
    assert sb.facts["fps"] == 15 and not sb.relearn
    sb.learn_failed("gate does not answer at its address in 5 s (switched off, or not on this network?).", 5.0)
    assert sb.state()["learning"]["state"] == "failed"
    assert standby.facts_text(None) == "nothing known yet"


def test_the_idle_time_from_the_environment(monkeypatch, caplog):
    assert standby.idle_seconds({}) == standby.STANDBY_IDLE_S == 60.0
    assert standby.idle_seconds({"SARA_STANDBY_IDLE_S": "5"}) == 5.0
    assert standby.idle_seconds({"SARA_STANDBY_IDLE_S": "0.1"}) == 1.0
    with caplog.at_level(logging.WARNING):
        assert standby.idle_seconds({"SARA_STANDBY_IDLE_S": "soon"}) == 60.0
    assert "SARA_STANDBY_IDLE_S='soon' is not a number" in caplog.text


def test_ffmpeg_s_lines_of_a_short_open_are_debug_lines_on_that_thread_alone():
    """"Missing reference picture" from FFmpeg's analysis inside a short-probed open, and "not enough frames to
    estimate rate": DEBUG while this thread opens; the same line elsewhere stays what it is."""
    from sara import logsync
    f = logsync.AVNoiseFilter()

    def rec(msg, level=logging.ERROR):
        return logging.LogRecord("libav.h264", level, __file__, 1, msg, (), None)

    logging.getLogger().setLevel(logging.INFO)
    with logsync.short_open():
        r = rec("Missing reference picture, default is 2")
        assert f.filter(r) is False and r.levelno == logging.DEBUG
        r = rec("Stream #0: not enough frames to estimate rate; consider increasing probesize", logging.WARNING)
        assert f.filter(r) is False and r.levelno == logging.DEBUG
        r = rec("Invalid data found when processing input")
        assert f.filter(r) is True and r.levelno == logging.ERROR                 # anything else stays
        other = []
        th = threading.Thread(target=lambda: other.append(rec("Missing reference picture, default is 2")))
        th.start(); th.join()
        assert f.filter(other[0]) is True and other[0].levelno == logging.ERROR   # another thread's decoder
    r = rec("Missing reference picture, default is 2")
    assert f.filter(r) is True and r.levelno == logging.ERROR


# ---------------------------------------------------------------- the reader thread (videoworker), on files

@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication([])


def _worker(url, sb):
    from sara.videoworker import VideoWorker
    w = VideoWorker(url, 30, False, None, True, "", recent=sb.idle_s, standby=sb)
    w.kept_only = True
    w.clock.sleep = lambda ms: None
    return w


def test_it_learns_the_facts_at_its_start_and_disconnects(qapp, tmp_path):
    src = _video(tmp_path / "cam.mp4", size=(320, 240), fps=10)
    sb = standby.Standby("cam", idle_s=60)
    w = _worker(src, sb)
    assert w.activity is None and w.key_pictures is None        # no events, no motion on standby
    w._standby_learn()
    assert sb.learning["state"] == "learned"
    assert sb.facts == {"codec": "h264", "width": 320, "height": 240, "fps": 10, "audio": None}
    assert (w.width(), w.height(), w.fps, w.codec_name) == (320, 240, 10, "h264")
    assert w.recent.held()["from"] is None                      # nothing is kept: it disconnected


def test_a_camera_that_cannot_be_reached_at_its_start_is_said_without_its_address(qapp):
    port = _closed_port()
    sb = standby.Standby("gate", idle_s=60)
    w = _worker(f"rtsp://admin:{SECRET}@127.0.0.1:{port}/live", sb)
    w._standby_learn()
    assert sb.learning["state"] == "failed" and sb.facts is None
    message = sb.learning["message"]
    assert message.startswith("gate refuses the connection: nothing takes it at the port of its address")
    assert SECRET not in message and "127.0.0.1" not in message and str(port) not in message
    # woken, it says the same to whoever asked, and waits on
    gen, made = sb.wake()
    assert sb.wait_wake()
    w._standby_session()
    with pytest.raises(LookError) as e:
        sb.wait_key(gen, limit=1)
    assert e.value.code == "failed" and "refuses the connection" in str(e.value) and SECRET not in str(e.value)
    sb.done()


def test_a_wake_connects_answers_and_memory_is_emptied_when_it_disconnects(qapp, tmp_path):
    """The idle disconnect with a made-up clock that goes on a second at every look at it: after idle_s of them the
    connection is closed cleanly and memory is emptied; a request that waited got its key picture first."""
    src = _video(tmp_path / "cam.mp4", size=(320, 240), seconds=20, fps=10)
    clock = Clock()
    sb = standby.Standby("cam", idle_s=5, clock=clock)
    w = _worker(src, sb)
    w._standby_learn()
    gen, made = sb.wake()
    assert made and sb.wait_wake()
    looks = []

    def ask():
        sb.wait_key(gen, limit=10)
        looks.append(w.recent.look())
        sb.done()

    t = threading.Thread(target=ask)
    t.start()
    real_idle = sb.idle

    def idle(readers=0, now=None):
        end = time.monotonic() + 5
        while not looks and time.monotonic() < end:     # (a file is read at once: the camera's own pace, here)
            time.sleep(0.01)
        clock.t += 1.0
        return real_idle(readers, now)

    sb.idle = idle
    w._standby_session()
    t.join(5)
    data, info = looks[0]
    assert data[:2] == b"\xff\xd8" and info["source_width"] == 320
    assert w._standby_end == "unused for 5 s"
    assert w.recent.held() == {"from": None, "to": None, "seconds": 0.0, "bytes": 0}     # emptied
    assert not sb.connected() and sb.state()["connected"] is False
    assert w.last_frame_time == 0.0


def test_the_facts_are_learned_again_from_a_connection_whose_video_changed(qapp, tmp_path):
    first = _video(tmp_path / "a.mp4", size=(320, 240), fps=10)
    second = _video(tmp_path / "b.mp4", size=(352, 288), seconds=6, fps=15, gop=15)
    sb = standby.Standby("cam", idle_s=600)
    w = _worker(first, sb)
    w._standby_learn()
    assert sb.facts["width"] == 320 and sb.facts["fps"] == 10
    w.url = second                              # the camera now sends another size at another rate
    gen, _ = sb.wake(); sb.done()
    assert sb.wait_wake()
    w._standby_session()
    assert (sb.facts["width"], sb.facts["height"], sb.facts["fps"]) == (352, 288, 15)
    assert (w.width(), w.height()) == (352, 288)


# ---------------------------------------------------------------- the control channel

pytest.importorskip("PySide6.QtNetwork")


@pytest.fixture
def address(tmp_path, monkeypatch):
    if os.name == "nt":
        import uuid
        yield f"sara-test-{uuid.uuid4().hex[:8]}"       # (a pipe's name; `yield`: this is a generator, as below)
        return
    run = tempfile.mkdtemp(prefix="sb", dir="/tmp")
    monkeypatch.setenv("XDG_RUNTIME_DIR", run)
    yield cams.control_address("cam1")
    shutil.rmtree(run, ignore_errors=True)


class _Conn:
    codec, sends, width, height, extradata, cam = "h264", "h264", 320, 240, b"", None


def _core(sb):
    rec = Recent(sb.idle_s)
    worker = type("W", (), {"last_frame_time": 0.0, "recent": rec, "activity": None, "audio_codec": None})()
    return type("Core", (), {"display_name": "cam1", "camera_name": "cam1", "last_status": "On standby:\nnot connected",
                             "vid_worker": worker, "standby": sb, "width": lambda self: 0,
                             "height": lambda self: 0})()


def _packets(path):
    with av.open(path) as c:
        s = c.streams.video[0]
        return [(bytes(p), p.is_keyframe) for p in c.demux(s) if p.size], s.codec_context.extradata


def _ask(app, server, requests, during=None):
    """Requests from threads of their own (all at once), while the Qt loop serves them; `during` runs meanwhile."""
    from PySide6.QtCore import QTimer
    replies = [None] * len(requests)

    def client(i, req, delay):
        time.sleep(delay)
        replies[i] = cams.control(server.address, req, timeout=20)

    def go():
        threads = [threading.Thread(target=client, args=(i, r, d), daemon=True) for i, (r, d) in enumerate(requests)]
        for t in threads:
            t.start()
        if during:
            threading.Thread(target=during, daemon=True).start()

        def end():
            for t in threads:
                t.join()
            QTimer.singleShot(0, app.quit)
        threading.Thread(target=end, daemon=True).start()

    QTimer.singleShot(0, go)
    QTimer.singleShot(15000, app.quit)                  # never hang the suite
    app.exec()
    return replies


def test_status_events_and_a_moment_do_not_wake_it_a_still_does(qapp, address, tmp_path):
    from sara.control import ControlServer
    sb = standby.Standby("cam1", idle_s=60)
    sb.learned({"codec": "h264", "width": 320, "height": 240, "fps": 10, "audio": None}, 1.0)
    core = _core(sb)
    server = ControlServer(address, "cam1", core, None, lambda: None)
    assert server.listen()
    try:
        status, events, samples, at, clip = _ask(qapp, server, [
            ({"cmd": "status"}, 0), ({"cmd": "events", "from": 0}, 0), ({"cmd": "samples", "from": 0}, 0),
            ({"cmd": "look", "path": str(tmp_path / "a.jpg"), "at": time.time() - 30}, 0),
            ({"cmd": "clip", "path": str(tmp_path / "c.mp4"), "from": time.time() - 5}, 0.5)])
    finally:
        server.close()
    assert status["ok"] and status["standby"]["connected"] is False and status["playing"] is False
    assert status["held"] is None and status["video"] == "320x240" and status["video_codec"] == "h264"
    assert status["fps"] == 10 and status["standby"]["learning"]["state"] == "learned"
    assert events["error"] == samples["error"] == "not_recorded" and "on standby" in events["message"]
    assert at["error"] == "not_held" and "memory holds nothing before its next connection" in at["message"]
    assert clip["error"] == "not_held" and "the connection this request has begun" in clip["message"]
    assert sb._wanted                                         # the clip woke it; status, events and --at did not
    assert sb.busy == 0


def test_a_still_waits_for_the_key_picture_while_the_channel_answers_and_stop_works(qapp, address, tmp_path):
    from sara.control import ControlServer
    src = _video(tmp_path / "cam.mp4")
    packets, extradata = _packets(src)
    sb = standby.Standby("cam1", idle_s=60)
    core = _core(sb)
    quits = []
    server = ControlServer(address, "cam1", core, None, lambda: quits.append(time.monotonic()))
    assert server.listen()
    t_status = []

    def reader():
        """The reader thread's part: woken, connected, the packets; the key picture comes 0.5 s late."""
        assert sb.wait_wake()
        gen = sb.begin()
        sb.opened(gen, "h264", 320, 240, None)
        conn = _Conn()
        conn.extradata = extradata
        core.vid_worker.recent._conn = conn
        t0 = time.monotonic()
        st = cams.control(server.address, {"cmd": "status"}, timeout=3)  # answered while the still waits
        t_status.append((time.monotonic() - t0, st))
        time.sleep(0.5)
        for data, key in packets[:5]:
            core.vid_worker.recent.add(data, key)
            if key:
                sb.key()

    try:
        (look,) = _ask(qapp, server, [({"cmd": "look", "path": str(tmp_path / "s.jpg")}, 0)], during=reader)
        assert look["ok"], look
        assert look["source"] == "camera" and "cam1 was on standby: connected for this still" in look["notes"]
        assert look["source_width"] == 320 and os.path.getsize(tmp_path / "s.jpg") == look["bytes"]
        took, st = t_status[0]
        assert st["ok"] and took < 1.0 and st["standby"]["connected"]
        again, = _ask(qapp, server, [({"cmd": "look", "path": str(tmp_path / "s2.jpg")}, 0)])
        assert again["ok"] and "source" not in again and again["notes"] == []      # memory: the launcher says so
        # a still waited for in vain: `stop` is answered at once, and the still is told why
        sb.ended(1, "lost")
        look, stop = _ask(qapp, server, [({"cmd": "look", "path": str(tmp_path / "s3.jpg")}, 0),
                                         ({"cmd": "stop"}, 0.5)])
        assert stop == {"ok": True} and look["ok"] is False and look["error"] == "failed"
        assert "was stopped while it connected" in look["message"]
        assert quits
    finally:
        server.close()


# ---------------------------------------------------------------- the launcher, with a fake camera

FAKE_SARA = r'''
import json, os, signal, socket, sys, threading, time
argv = sys.argv[1:]
addr = argv[argv.index("--control") + 1]
print("fake sara", " ".join(argv), flush=True)
stop = threading.Event()
signal.signal(signal.SIGINT, lambda *a: stop.set())
os.makedirs(os.path.dirname(addr), exist_ok=True)
srv = socket.socket(socket.AF_UNIX); srv.bind(addr); srv.listen(); srv.settimeout(0.1)
on_standby = "--standby" in argv
state = os.environ.get("FAKE_STANDBY", "learned")
started = time.time()
while not stop.is_set():
    try:
        c, _ = srv.accept()
    except socket.timeout:
        continue
    req = json.loads(c.makefile().readline())
    reply = {"ok": True, "video": "640x360", "record": "on", "stream": "n/a", "status": "", "playing": True}
    if on_standby:
        learning = {"state": "learning", "message": None, "seconds": None}
        if time.time() - started > 0.3:
            learning = ({"state": "learned", "message": None, "seconds": 0.3} if state == "learned" else
                        {"state": "failed", "seconds": 0.3, "message": "cam refuses the connection: nothing takes "
                                                                       "it at the port of its address (Connection refused)."})
        facts = {"codec": "h264", "width": 640, "height": 360, "fps": 10, "audio": None} if state == "learned" else None
        reply = {"ok": True, "video": "640x360" if facts else None, "record": "n/a", "stream": "n/a",
                 "status": "On standby:\nnot connected", "playing": False, "held": None, "video_codec": "h264",
                 "fps": 10, "standby": {"connected": False, "connections": 0, "facts": facts, "learning": learning,
                                        "idle_seconds": 60.0, "unused_seconds": 1.0}}
    if req["cmd"] == "stop":
        reply = {"ok": True}; stop.set()
    if req["cmd"] == "look":
        reply = {"ok": True, "path": req["path"], "bytes": 3, "source": "camera", "width": 64, "height": 36,
                 "stills": [], "columns": 1, "source_width": 640, "source_height": 360, "region": "0,0,1,1",
                 "age_seconds": 0.0, "decoded": 1, "ms": 900, "notes": ["cam was on standby: connected for this still"]}
        open(req["path"], "wb").write(b"jpg")
    c.sendall((json.dumps(reply) + "\n").encode()); c.close()
print("fake sara: bye", flush=True)
'''

INI = """\
[defaults]
python = PYTHON_EXE
stagger = 0
opts = -l ERROR

[a]
url = rtsp://admin:SECRET@127.0.0.1:1/s
opts = -r -e libx264 --accel cuda -t rtmp://127.0.0.1:1/live2/SECRET --events --recent 2m

[b]
url = rtsp://127.0.0.1:1/b
""".replace("PYTHON_EXE", sys.executable).replace("SECRET", SECRET)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A launcher folder of its own: fake sara.py, cameras.ini, pid file, logs, sockets (test_cams_launcher's)."""
    (tmp_path / "sara.py").write_text(FAKE_SARA)
    monkeypatch.setattr(cams, "CAMERA", [str(tmp_path / "sara.py")])
    ini = tmp_path / "cameras.ini"
    ini.write_text(INI)
    os.chmod(ini, 0o600)
    for name, value in (("HERE", tmp_path), ("DATA", tmp_path), ("INI", ini), ("PIDS", tmp_path / ".sara-pids.json"),
                        ("PIDS_LOCK", tmp_path / ".sara-pids.lock"), ("LOGDIR", tmp_path / "logs"),
                        ("LAYOUTS", tmp_path / "layouts")):
        monkeypatch.setattr(cams, name, str(value))
    runtime = tempfile.mkdtemp(prefix="sr", dir="/tmp") if os.name != "nt" else str(tmp_path / "run")
    monkeypatch.setenv("XDG_RUNTIME_DIR", runtime)
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setattr(cams, "EARLY_EXIT_GRACE", 0.3)
    monkeypatch.setattr(cams, "STANDBY_LEARN_S", 5.0)
    yield tmp_path
    for e in cams.read_pids().values():
        try:
            os.kill(e["pid"], 9)
        except OSError:
            pass
    shutil.rmtree(runtime, ignore_errors=True)


def run(home, *argv):
    return cams.main(["-c", str(home / "cameras.ini"), *argv])


def test_standby_needs_ids_and_takes_no_camera_options(home):
    with pytest.raises(SystemExit) as e:
        run(home, "standby")
    assert "standby needs the ids of the cameras" in str(e.value) and "never means every camera" in str(e.value)
    for opts in (["-r"], ["--recent", "5m"], ["-t", "rtmp://127.0.0.1:1/x"], ["--accel", "cuda"]):
        with pytest.raises(SystemExit) as e:
            run(home, "standby", "a", *opts)
        assert "standby takes camera ids and no camera options" in str(e.value)
        assert "records, streams, encodes and decodes nothing" in str(e.value) and "uses no GPU" in str(e.value)
    assert not cams.read_pids()


@posix_only
def test_standby_starts_the_camera_in_its_mode_and_says_what_it_learned(home, capsys):
    assert run(home, "standby", "a") == 0
    out = capsys.readouterr().out
    assert "a: on standby (pid " in out and "h264 640x360 10 fps, no sound; learned in 0.3 s, disconnected" in out
    assert out.rstrip().endswith("1 on standby") and SECRET not in out
    entry = cams.read_pids()["a"]
    assert entry["mode"] == "standby" and entry["gpu"] is None
    argv = cams.cmdline(entry["pid"])
    assert "--standby" in argv and SECRET not in " ".join(argv)        # its options it reads from cameras.ini itself
    assert run(home, "standby", "a") == 0 and "a: already running" in capsys.readouterr().out
    # sara cameras: running, not playing, standby, nothing held; and its line
    assert run(home, "cameras", "a", "--json") == 0
    r = json.loads(capsys.readouterr().out)
    assert (r["running"], r["playing"], r["standby"], r["held"]) == (True, False, True, None)
    assert r["started"]["t"] == entry["started"] and time.time() - 60 < entry["started"] <= time.time()  # (a process)
    assert (r["width"], r["height"], r["video_codec"], r["fps"]) == (640, 360, "h264", 10)
    assert run(home, "cameras", "a") == 0
    line = capsys.readouterr().out
    assert line.startswith("a  running  640x360 h264 10 fps  standby, not connected") and "no picture" not in line
    run(home, "status")
    out = capsys.readouterr().out
    assert "standby" in out and "standby, not connected; h264 640x360 10 fps, no sound; 0 connections" in out
    assert SECRET not in out
    # a note: as for any camera without event files, though its opts say --events
    assert run(home, "note", "a", "--kind", "plate", "--by", "test", "--text", "x", "--json") == 1
    r = json.loads(capsys.readouterr().out)
    assert r["error"] == "not_recorded" and "on standby" in r["message"]
    # a still: what the camera says of its source stays (camera: connected for this still)
    assert run(home, "look", "a", "-o", str(home / "a.jpg"), "--json") == 0
    r = json.loads(capsys.readouterr().out)
    assert r["source"] == "camera" and r["notes"] == ["cam was on standby: connected for this still"]
    run(home, "stop")
    assert "a: stopping" in capsys.readouterr().out and not cams.read_pids()


@posix_only
def test_a_camera_that_cannot_be_reached_at_its_start_is_said_at_once(home, capsys):
    (home / "cameras.ini").write_text(INI + "\n[env]\nFAKE_STANDBY = failed\n")
    assert run(home, "standby", "b") == 1
    out = capsys.readouterr().out
    assert "b: on standby (pid " in out and "could not be reached at its start: cam refuses the connection" in out
    assert "It waits, and is connected to when a picture is asked of it." in out
    assert out.rstrip().endswith("1 on standby, 1 not reached")
    assert cams.read_pids()["b"]["mode"] == "standby"                  # it waits all the same
    run(home, "stop", "b")


@posix_only
def test_start_takes_a_camera_on_standby_over_and_restart_keeps_it_on_standby(home, capsys):
    assert run(home, "standby", "b") == 0
    first = cams.read_pids()["b"]["pid"]
    assert run(home, "restart", "b") == 0
    out = capsys.readouterr().out
    entry = cams.read_pids()["b"]
    assert entry["mode"] == "standby" and entry["pid"] != first and "b: on standby" in out
    assert "--standby" in cams.cmdline(entry["pid"])
    assert run(home, "start", "b") == 0
    out = capsys.readouterr().out
    assert f"b: stopping (pid {entry['pid']})" in out and "b: starting (pid" in out
    started = cams.read_pids()["b"]
    assert started["mode"] == "window" and "--standby" not in cams.cmdline(started["pid"])
    run(home, "stop")
    assert not cams.read_pids()


# ---------------------------------------------------------------- one real camera process on standby

@pytest.mark.skipif(os.name == "nt", reason="the control channel's address is a Unix socket here")
def test_a_real_camera_on_standby_records_streams_and_writes_nothing(tmp_path):
    """A camera whose opts record, encode, stream, write events and name a GPU: on standby it does none of it.  Its
    still comes from a connection made for it, with the note; then it disconnects (the file ends)."""
    src = _video(tmp_path / "cam.mp4", size=(320, 240), seconds=3, fps=10)
    ini = tmp_path / "cameras.ini"
    ini.write_text(f"[defaults]\nopts = --headless -l INFO\n[cam]\nurl = {src}\n"
                   f"opts = -r -e libx264 --accel cuda -t {tmp_path / 'stream.mkv'} --events-dir {tmp_path / 'ev'} "
                   f"--recording-dir {tmp_path / 'videos'} --snapshot-dir {tmp_path / 'snaps'} --recent 2m "
                   f"--motion-ignore 0.75,0,0.25,0.1111 --motion-area 0,0.5,1,0.5\n")
    os.chmod(ini, 0o600)
    run_dir = tempfile.mkdtemp(prefix="sb", dir="/tmp")
    address = os.path.join(run_dir, "sara", "cam.sock")
    env = dict(os.environ, XDG_RUNTIME_DIR=run_dir, QT_QPA_PLATFORM="offscreen", PYTHONPATH=ROOT)
    log = tmp_path / "cam.log"
    with open(log, "wb") as f:
        p = subprocess.Popen([sys.executable, "-u", "-m", "sara.camera", "--camera", "cam", "--config",
                              str(ini), "--control", address, "--standby"], cwd=tmp_path, env=env, stdout=f,
                             stderr=subprocess.STDOUT, start_new_session=True)
    try:
        st, t0 = None, time.time()
        while time.time() - t0 < 30:
            st = cams.control(address, {"cmd": "status"}, timeout=1)
            if st and (st.get("standby") or {}).get("learning", {}).get("state") == "learned":
                break
            assert p.poll() is None, log.read_text()
            time.sleep(0.1)
        assert st["standby"]["facts"]["width"] == 320 and st["record"] == "off" and st["stream"] == "n/a"   # (no target)
        assert "motion_area" not in st and "motion_ignore" not in st      # (`sara cameras`: null) no key pictures
        look = cams.control(address, {"cmd": "look", "path": str(tmp_path / "s.jpg"), "width": 160}, timeout=30)
        assert look["ok"], look
        assert look["source"] == "camera" and look["width"] == 160 and look["decoded"] >= 1
        assert "cam was on standby: connected for this still" in look["notes"]
        with av.open(str(tmp_path / "s.jpg")) as c:
            assert next(c.decode(video=0)).width == 160
        t0 = time.time()
        while time.time() - t0 < 10:                          # the file ends: the connection with it
            st = cams.control(address, {"cmd": "status"}, timeout=1)
            if not st["standby"]["connected"]:
                break
            time.sleep(0.1)
        assert st["held"] is None and st["playing"] is False
        assert cams.control(address, {"cmd": "stop"}) == {"ok": True}
        p.wait(20)
    finally:
        if p.poll() is None:
            p.kill()
        shutil.rmtree(run_dir, ignore_errors=True)
    text = log.read_text(errors="replace")
    assert p.returncode == 0, text
    assert not (tmp_path / "stream.mkv").exists() and not (tmp_path / "ev").exists()
    assert not (tmp_path / "videos").exists() or not any(os.scandir(tmp_path / "videos" / "cam")
                                                         if (tmp_path / "videos" / "cam").exists() else [])
    assert "[Standby]" in text and " - ERROR - " not in text, text
    assert "Missing reference" not in text and "estimate rate" not in text, text
    assert "AVRecorder" not in text and "AVStreamer" not in text, text
    assert "motion" not in "".join(l for l in text.splitlines() if " - DEBUG - " not in l and "Input Arguments" not in l)
    assert text.count("--motion-area and --motion-ignore do nothing on standby") == 0   # (a DEBUG line; -l INFO)


def test_a_bad_region_in_its_opts_stops_standby_with_the_words_it_stops_start_with(tmp_path):
    """sara.py checks --motion-area and --motion-ignore before it is on standby: the same words, the same exit."""
    src = _video(tmp_path / "cam.mp4", size=(320, 240), seconds=1, fps=10)
    ini = tmp_path / "cameras.ini"
    ini.write_text(f"[defaults]\nopts = --headless -l INFO\n[cam]\nurl = {src}\nopts = --recent 1m "
                   f"--motion-ignore 2,0,0.5,0.5\n")
    os.chmod(ini, 0o600)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=ROOT)
    said = []
    for extra in (["--standby"], []):
        p = subprocess.run([sys.executable, "-m", "sara.camera", "--camera", "cam", "--config", str(ini),
                            *extra], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
        said.append((p.returncode, p.stdout.strip().splitlines()[-1]))
    assert said[0] == said[1] and said[0][0] != 0, said
    assert "--motion-ignore '2,0,0.5,0.5'" in said[0][1] and "outside 0..1" in said[0][1], said


def test_a_moment_before_its_connection_says_the_connection_was_made_then_not_the_camera_started(tmp_path):
    """not_held of a connected camera on standby: its memory begins at its connection; any other camera's words
    stay those of a camera started then (a look and a clip alike)."""
    from sara import recent
    src = _video(tmp_path / "cam.mp4", size=(320, 240), seconds=4, fps=10)
    t0 = time.time() - 4.0

    def filled(on_standby):
        r = Recent(60)
        r.standby = on_standby
        with av.open(src) as c:
            vs = c.streams.video[0]
            r.begin(vs)
            for i, p in enumerate(q for q in c.demux(vs) if q.size):
                r.add(bytes(p), p.is_keyframe, t=t0 + i * 0.1)
        return r

    for on_standby, words in ((True, "its connection was made then"), (False, "the camera was started then")):
        r = filled(on_standby)
        with pytest.raises(LookError) as look:
            r.look(at=t0 - 60)
        with pytest.raises(LookError) as clip:
            r.clip(str(tmp_path / "c.mp4"), t0 - 70, t0 - 60)
        for e in (look.value, clip.value):
            assert e.code == "not_held" and words in str(e), str(e)
            assert ("started" in str(e)) is (not on_standby), str(e)
    assert "at most its idle time" in recent.memory_more(0.0, 55.0, 60.0, True)
    assert recent.memory_more(0.0, 55.0, 60.0) == "a longer --recent, its owner's option, keeps more"
