"""`sara show` and `sara hide`: the launcher with fake cameras (which process a command goes to), the running camera's
stream as a file (showing.py) with made-up cameras, a window's decoder on a real camera process, and the keys that
are the camera's own.  The windows themselves were tried on real displays; here none is opened."""
import json
import os
import queue
import subprocess
import sys
import threading
import time

import pytest

from sara import cams
from sara import showing
from sara import util
from test_cams_launcher import home, posix_only, run, wait_gone            # noqa: F401  (home: a fixture)
from test_recent import H, W, camera

HEADLESS = ("--headless", "--recent", "30s")


def windows_of(folder):
    try:
        return json.loads((folder / "windows.json").read_text())
    except FileNotFoundError:
        return {}


@pytest.fixture
def world(home):                                                            # noqa: F811
    yield home
    for e in windows_of(home).values():
        try:
            os.kill(e["pid"], 9)
        except OSError:
            pass


# ---------------------------------------------------------------- the launcher

@posix_only
def test_show_opens_a_window_process_and_hide_ends_it_while_the_camera_runs_on(world, capsys):
    assert run(world, "start", "a", "b", *HEADLESS) == 0
    cameras = cams.read_pids()
    assert set(cameras) == {"a", "b"}
    capsys.readouterr()
    assert run(world, "show") == 0
    assert "a: window open" in capsys.readouterr().out
    shown = windows_of(world)
    assert set(shown) == {"a", "b"} and cams.read_pids() == cameras          # the cameras' record is as it was
    line = cams.cmdline(shown["a"]["pid"])
    assert "--show" in line and "--camera a" in line and "S3cretA" not in line and "ijkl" not in line
    assert shown["a"]["control"] != cameras["a"]["control"]
    assert (world / "logs" / "a.window.log").exists()

    assert run(world, "show", "a") == 0                                      # there already: no second one
    assert "in front" in capsys.readouterr().out and windows_of(world) == shown
    run(world, "status")
    assert capsys.readouterr().out.count("window open (`sara show`)") == 2

    assert run(world, "hide", "a") == 0
    assert "the camera runs on" in capsys.readouterr().out
    assert wait_gone(shown["a"]["pid"]) and set(windows_of(world)) == {"b"}
    assert run(world, "hide", "a") == 0
    assert "a: no window is open" in capsys.readouterr().out
    assert run(world, "hide") == 0 and wait_gone(shown["b"]["pid"])
    assert run(world, "hide") == 0
    assert "no camera window is open" in capsys.readouterr().out.splitlines()[-1]
    assert all(cams.alive(e["pid"]) for e in cameras.values())


@posix_only
def test_toggle_hides_when_one_is_on_the_screen_and_shows_when_none_is(world, capsys):
    assert run(world, "start", "a", "b", *HEADLESS) == 0
    assert run(world, "show", "a") == 0
    assert run(world, "show", "--toggle") == 0                               # one of the two is there: all go
    assert windows_of(world) == {}
    assert run(world, "show", "--toggle") == 0
    assert set(windows_of(world)) == {"a", "b"}


@posix_only
def test_stop_ends_the_window_too_and_restart_leaves_it(world, capsys):
    assert run(world, "start", "a", "b", *HEADLESS) == 0
    assert run(world, "show") == 0
    shown = windows_of(world)
    assert run(world, "restart", "a", *HEADLESS) == 0
    assert cams.alive(shown["a"]["pid"]) and windows_of(world) == shown
    assert run(world, "stop", "a") == 0
    assert wait_gone(shown["a"]["pid"]) and set(windows_of(world)) == {"b"}
    assert run(world, "stop") == 0
    assert wait_gone(shown["b"]["pid"]) and windows_of(world) == {} and cams.read_pids() == {}


@posix_only
def test_show_starts_no_camera(world, capsys):
    assert run(world, "show") == 1
    assert "no camera runs" in capsys.readouterr().out
    assert run(world, "start", "a", *HEADLESS) == 0
    assert run(world, "show", "b") == 1
    assert "`sara start b` starts it with its window" in capsys.readouterr().out
    assert set(cams.read_pids()) == {"a"} and windows_of(world) == {}
    assert run(world, "start", "a") == 0                                     # and `start` names `show`
    assert "`sara show a` opens a window on it" in capsys.readouterr().out


@posix_only
def test_a_camera_on_standby_is_shown_only_by_name(world, capsys):
    assert run(world, "start", "a", "b", *HEADLESS) == 0
    pids = cams.read_pids()
    pids["b"]["mode"] = cams.STANDBY
    cams.write_pids(pids)
    assert run(world, "show") == 0
    assert "on standby, shown only by name: b" in capsys.readouterr().out and set(windows_of(world)) == {"a"}
    assert run(world, "show", "b") == 0 and set(windows_of(world)) == {"a", "b"}


@posix_only
def test_the_window_of_a_camera_started_with_one_is_hidden_and_shown_in_its_process(world, capsys, monkeypatch):
    assert run(world, "start", "a") == 0
    asked, answer = [], {"ok": True}
    real = cams.control

    def control(address, request, timeout=3.0):
        if request["cmd"] in ("hide", "show"):
            asked.append((address, request["cmd"]))
            return answer
        return real(address, request, timeout)

    monkeypatch.setattr(cams, "control", control)
    mine = cams.read_pids()["a"]["control"]
    assert run(world, "hide") == 0 and run(world, "show") == 0
    assert asked == [(mine, "hide"), (mine, "show")] and windows_of(world) == {}
    capsys.readouterr()
    answer = {"ok": False, "error": "unknown_command"}
    assert run(world, "hide", "a") == 1
    assert "older Sara" in capsys.readouterr().out


@posix_only
def test_commands_about_windows_go_to_the_window_and_the_rest_to_the_camera(world):
    assert run(world, "start", "a", "b", *HEADLESS) == 0
    assert run(world, "show", "a") == 0
    cameras, shown = cams.read_pids(), windows_of(world)
    entries = cams.with_windows(cameras)
    assert entries["a"]["control"] == shown["a"]["control"] and entries["a"]["mode"] == "window"
    assert entries["b"] == cameras["b"]
    # a window whose camera has ended is nobody's place, and a window that has gone is no window
    assert cams.with_windows({"b": cameras["b"]}) == {"b": cameras["b"]}
    os.kill(shown["a"]["pid"], 9)
    assert wait_gone(shown["a"]["pid"]) and cams.with_windows(cameras) == cameras


@posix_only
def test_a_process_id_that_a_camera_has_now_is_no_window(world):
    """After a reboot the record of windows names processes that are others' now: hide must not end a camera."""
    assert run(world, "start", "a", *HEADLESS) == 0
    camera_ = cams.read_pids()["a"]
    cams.write_pids({"a": {"pid": camera_["pid"], "started": 1, "control": "/nowhere"}}, cams.shown_path())
    assert cams.read_shown() == {} and run(world, "hide", "a") == 0
    assert cams.alive(camera_["pid"])


def test_a_damaged_record_of_windows_is_no_window(world):
    for text in ("", "[]", '{"a": 1}', '{"a": {"pid": "x"}}'):
        (world / "windows.json").write_text(text)
        assert cams.read_shown() == {}
    (world / "windows.json").unlink()


@posix_only
@pytest.mark.parametrize("why", ["none", "refuses"])
def test_without_a_display_nothing_opens_and_the_camera_runs_on(world, capsys, monkeypatch, why):
    assert run(world, "start", "a", "b", *HEADLESS) == 0
    if why == "none":
        monkeypatch.setattr(cams, "no_display", lambda env: True)
    else:
        monkeypatch.setattr(cams, "display_refuses", lambda env: "the display :99 cannot be opened: nobody there")
    capsys.readouterr()
    assert run(world, "show") == 1
    out = capsys.readouterr().out
    assert out.count("the camera runs on") == 2 and windows_of(world) == {}
    assert ("DISPLAY=:0 sara show ID" in out) if why == "none" else (out.count("nobody there") == 1)
    assert run(world, "hide") == 0                                           # that needs none
    assert all(cams.alive(e["pid"]) for e in cams.read_pids().values())


def test_show_and_hide_take_no_camera_options(world):
    for line in (("show", "a", "-r"), ("hide", "a", "--toggle"), ("hide", "--layout", "x")):
        with pytest.raises(SystemExit) as e:
            run(world, *line)
        assert "no camera options" in str(e.value)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="X displays")
def test_a_display_that_does_not_answer_is_said_and_others_are_left_to_qt(monkeypatch):
    env = {"DISPLAY": ":7654", "XAUTHORITY": "/nowhere"}
    monkeypatch.setenv("XAUTHORITY", "/nowhere")
    why = util.display_refuses(env)
    if why is None:
        import ctypes
        with pytest.raises(OSError):
            ctypes.CDLL("libxcb.so.1")                                       # the only reason to say nothing
    else:
        assert ":7654 cannot be opened" in why and "install" not in why
    assert util.display_refuses({}) is None
    assert util.display_refuses({**env, "QT_QPA_PLATFORM": "offscreen"}) is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Wayland displays")
def test_a_wayland_session_that_is_gone_is_said_too(tmp_path):
    import socket
    env = {"WAYLAND_DISPLAY": "wayland-9", "XDG_RUNTIME_DIR": str(tmp_path)}
    assert "wayland-9 cannot be opened" in util.display_refuses(env)
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(str(tmp_path / "wayland-9"))
        s.listen(1)
        assert util.display_refuses(env) is None
    assert "wayland-9 cannot be opened" in util.display_refuses(env)         # its socket file is left behind
    assert util.display_refuses({**env, "QT_QPA_PLATFORM": "offscreen"}) is None


# ---------------------------------------------------------------- the running camera's stream as a file

class Camera:
    """A camera's control channel as Stream sees it: a reply, then pieces from a queue ((kind, body), None = cut)."""

    def __init__(self, monkeypatch, reply=None, status=None):
        self.q, self.status = queue.Queue(), status or {"ok": True, "playing": True, "fps": 12.5}
        self.closed = threading.Event()
        reply = reply or {"ok": True}
        monkeypatch.setattr(cams, "control_stream", lambda a, r: (reply, self if reply["ok"] else None))
        monkeypatch.setattr(cams, "control", lambda a, r, timeout=3.0: self.status)
        from sara import relay
        monkeypatch.setattr(relay, "read_pieces", lambda f: iter(self.q.get, None))
        self.said, self.on = [], True
        self.stream = showing.Shown("a").open({"control": "x"}, lambda: self.on, self.said.append)

    def close(self):
        self.closed.set()


def test_the_pieces_are_read_in_order_in_any_size_and_the_end_says_why(monkeypatch):
    c = Camera(monkeypatch)
    for item in (("D", b"abcdef"), ("D", b"ghi"), ("E", {"ended": "changed", "message": "other video"}), None):
        c.q.put(item)
    s = c.stream
    assert s.shown.rate == 12.5
    assert [s.read(4), s.read(4), s.read(4), s.read(4)] == [b"abcd", b"ef", b"ghi", b""]
    assert s.why == ("changed", "other video") and s.read(4) == b"" and c.closed.wait(2)


def test_a_silent_camera_is_asked_why_and_a_window_that_closes_waits_for_nothing(monkeypatch):
    monkeypatch.setattr(showing, "TELL_AFTER_S", 0.3)
    monkeypatch.setattr(showing, "TELL_EVERY_S", 0.2)
    c = Camera(monkeypatch, status={"ok": True, "playing": False, "status": "Unreachable:\n10.0.0.9:554"})
    threading.Timer(1.0, lambda: setattr(c, "on", False)).start()
    t0 = time.monotonic()
    assert c.stream.read(10) == b"" and time.monotonic() - t0 < 1.0 + 4 * showing.LOOK_UP_S
    assert c.said and set(c.said) == {"Unreachable:\n10.0.0.9:554"}
    c.stream.close()
    c.q.put(None)


def test_video_after_a_long_silence_is_begun_anew(monkeypatch):
    monkeypatch.setattr(showing, "SILENT_S", 0.3)
    c = Camera(monkeypatch)
    c.q.put(("D", b"one"))
    assert c.stream.read(10) == b"one"
    time.sleep(0.5)
    c.q.put(("D", b"two"))
    assert c.stream.read(10) == b"" and c.stream.why[0] == "silent"
    c.q.put(None)


def test_a_camera_whose_readers_are_taken_says_so_over_the_window(monkeypatch):
    c = Camera(monkeypatch, reply={"ok": False, "error": "busy", "message": "four programs read it already"})
    assert c.stream is None and c.said == ["four programs read it already"]


# ---------------------------------------------------------------- R and T: the camera's recording and stream

def test_the_window_s_switches_ask_the_camera_and_show_what_it_says(monkeypatch):
    """A press is a command with the state wanted; the icons follow the camera's own word; a camera that was
    restarted is found again by its record; what it refuses is said; the window's end switches nothing."""
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    asked, camera_ = [], {"at": "one", "record": "off", "stream": "n/a", "refuse": None}

    def control(address, request, timeout=3.0):
        if address != camera_["at"]:
            return None
        if request["cmd"] == "status":
            return {"ok": True, "record": camera_["record"], "stream": camera_["stream"]}
        asked.append((request["what"], request["on"]))
        if camera_["refuse"]:
            return camera_["refuse"]
        camera_[request["what"]] = "on" if request["on"] else "off"
        return {"ok": True}

    monkeypatch.setattr(cams, "control", control)
    monkeypatch.setattr(showing, "LOOK_S", 0.05)
    shown = showing.Shown("a")
    monkeypatch.setattr(shown, "entry", lambda: {"control": camera_["at"]})
    s, said = showing.Switches(shown, queue.Queue()), []
    s.told.connect(said.append, Qt.DirectConnection)

    def until(what, seconds=5):
        end = time.monotonic() + seconds
        while not what() and time.monotonic() < end:
            time.sleep(0.01)
        return what()

    s.start()
    try:
        assert s.recorder.is_off() and s.streamer.target_url is None         # no target: no icon for it
        s.recorder.on()
        assert until(s.recorder.is_on) and asked == [("record", True)]
        camera_["record"], camera_["stream"] = "off", "waiting"               # changed by somebody else
        assert until(s.recorder.is_off) and until(s.streamer.is_on) and s.streamer.target_url == ""
        camera_["at"] = "two"                                                 # restarted: another address
        s.streamer.off()
        assert until(s.streamer.is_off) and asked[-1] == ("stream", False)
        camera_["refuse"] = {"ok": False, "error": "unknown_command"}
        s.recorder.on()
        assert until(lambda: said) and "`sara restart a`" in said[0]
        camera_["refuse"] = {"ok": False, "error": "failed", "message": "a has no picture yet"}
        s.recorder.on()
        assert until(lambda: len(said) == 2) and said[1] == "a has no picture yet" and s.recorder.is_off()
        n = len(asked)
        s.recorder.close(); s.streamer.close()
    finally:
        s.stop()
    time.sleep(0.2)
    assert len(asked) == n


# ---------------------------------------------------------------- A: the camera's sound

class Heard:
    """Both ends of the sound: relay.Sound as the camera has it, showing.Sound as the window has it, a socket pair
    for each time the window asks."""

    def __init__(self, monkeypatch, refused=None):
        import socket
        from sara import relay
        self.camera, self.refused, self.asked, self.no = relay.Sound(), refused, 0, []
        self.q = queue.Queue(maxsize=10)

        def control_stream(address, request, timeout=0):
            assert request == {"cmd": "sound"}
            self.asked += 1
            mine, theirs = socket.socketpair()
            threading.Thread(target=self._serve, args=(theirs,), daemon=True).start()
            f = mine.makefile("rb")
            reply = json.loads(f.readline())
            return reply, cams._Owned(f, mine) if reply["ok"] else None

        monkeypatch.setattr(cams, "control_stream", control_stream)
        monkeypatch.setattr(showing, "LOOK_S", 0.05)
        shown = showing.Shown("a")
        monkeypatch.setattr(shown, "entry", lambda: {"control": "x"})
        self.window = showing.Sound(shown, self.q, self.no.append)

    def _serve(self, sock):
        self.camera.serve(sock, self.refused)
        sock.close()

    def listeners(self, n, seconds=5):
        end = time.monotonic() + seconds
        while len(self.camera.listeners) != n and time.monotonic() < end:
            time.sleep(0.01)
        return len(self.camera.listeners) == n


def test_the_camera_s_sound_comes_while_a_is_on_and_again_after_a_restart(monkeypatch):
    h = Heard(monkeypatch)
    h.camera.hand(b"nobody listens", 8000, 1)
    h.window.set_audio_on(True)
    assert h.listeners(1)
    h.camera.hand(b"\1\0" * 160, 8000, 1)
    h.camera.hand(b"\2\0" * 320, 48000, 2)
    assert h.q.get(timeout=5) == (b"\1\0" * 160, 8000, 1) and h.q.get(timeout=5) == (b"\2\0" * 320, 48000, 2)
    old, h.camera = h.camera, type(h.camera)()                              # the camera ends, another process comes
    old.closed = True
    assert h.listeners(1) and h.asked == 2
    h.camera.hand(b"\3\0", 8000, 1)
    assert h.q.get(timeout=5) == (b"\3\0", 8000, 1)
    h.window.set_audio_on(False)
    assert h.listeners(0)                                                   # off: nothing is decoded for it any more
    h.camera.hand(b"\4\0", 8000, 1)
    time.sleep(0.2)
    assert h.q.empty() and h.asked == 2 and not h.no


def test_a_camera_without_sound_says_so_once(monkeypatch):
    h = Heard(monkeypatch, refused={"ok": False, "error": "failed", "message": "a sends no sound"})
    h.window.set_audio_on(True)
    end = time.monotonic() + 5
    while not h.no and time.monotonic() < end:
        time.sleep(0.01)
    time.sleep(0.2)
    assert [r["message"] for r in h.no] == ["a sends no sound"] and h.asked == 1


def test_a_listener_that_stops_reading_costs_the_camera_two_seconds_of_sound(monkeypatch):
    from sara import relay
    h = Heard(monkeypatch)
    q, wake = relay.deque(maxlen=relay.SOUND_WAITS), threading.Event()
    h.camera.listeners.append((q, wake))
    t0 = time.monotonic()
    for i in range(5000):
        h.camera.hand(b"\0\0" * 160, 8000, 1)
    assert time.monotonic() - t0 < 1.0 and len(q) == relay.SOUND_WAITS


# ---------------------------------------------------------------- the window's decoder on a real camera process

def test_a_window_shows_a_running_camera_through_its_restart_and_closes_when_it_is_gone(tmp_path, monkeypatch):
    """The core of a window (saracore with `shown`) beside a camera process without one: pictures come, the camera
    ends and is said to have stopped, runs again and is shown again, ends for good and the window is told to close."""
    pytest.importorskip("PySide6.QtNetwork")
    from PySide6.QtCore import Qt
    from sara import videoworker
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(cams, "PIDS", str(tmp_path / "pids.json"))
    monkeypatch.setattr(videoworker, "SHOWN_GONE_S", 6.0)
    src, root = camera(tmp_path, n=256), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def start():
        address = cams.control_address("shown")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=os.path.join(root, "src"))
        with open(tmp_path / "camera.log", "ab") as log:
            p = subprocess.Popen([sys.executable, "-u", "-m", "sara.camera", "--headless", "--recent", "30s", "-i", src,
                                  "-n", "shown", "--recording-dir", str(tmp_path / "rec"), "--control", address], cwd=tmp_path, env=env, stdout=log, stderr=log)
        cams.write_pids({"shown": {"pid": p.pid, "mode": "headless", "control": address}})
        return p

    said, ended = [], []
    w = videoworker.VideoWorker("rtsp://127.0.0.1:9/never-opened", 30, False, None, False, None, recent=60,
                                shown=showing.Shown("shown"))
    frames = w.frame_q
    w.stat_sig.connect(said.append, Qt.DirectConnection)
    w.exit_sig.connect(lambda: ended.append(time.monotonic()), Qt.DirectConnection)

    def wait(what, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if what():
                return True
            time.sleep(0.05)
        return False

    p = start()
    w.start()
    try:
        log = lambda: (tmp_path / "camera.log").read_text(errors="replace")[-2000:]        # noqa: E731
        assert wait(lambda: frames, 40), (said, log())
        assert w.shown.rate is None or 20 <= w.shown.rate <= 30             # (the test's camera sends 25 a second)
        assert (w.width(), w.height()) == (W, H) and w.recent is None and w.activity is None
        ask = lambda **r: cams.control(cams.read_pids()["shown"]["control"], r, timeout=20)      # noqa: E731
        assert ask(cmd="switch", what="record", on=True) == {"ok": True, "state": "on"}, log()
        assert wait(lambda: any((tmp_path / "rec").rglob("*.mp4")), 20), log()  # (it decoded nothing until now)
        time.sleep(1.0)
        assert ask(cmd="switch", what="record", on=False) == {"ok": True, "state": "off"}, log()
        assert ask(cmd="switch", what="stream", on=True)["error"] == "failed"   # it has no -t
        reply, f = cams.control_stream(cams.read_pids()["shown"]["control"], {"cmd": "sound"}, timeout=10)
        assert f is None and reply["error"] == "failed" and "shown sends no sound" in reply["message"]
        import av
        with av.open(str(next((tmp_path / "rec").rglob("*.mp4")))) as f:
            assert sum(1 for _ in f.decode(video=0)) > 5
        p.kill(); p.wait()
        assert wait(lambda: "The camera has stopped" in said, 10), said
        frames.clear()
        p = start()
        assert wait(lambda: frames, 40), (said, log())
        p.kill(); p.wait()
        assert wait(lambda: ended, 20), said
        assert w.wait(5000) and not any("rtsp" in text for text in said)     # the address was never asked
    finally:
        w.stop()
        w.wait(5000)
        if p.poll() is None:
            p.kill()


def test_the_sound_of_a_running_camera_reaches_a_window(tmp_path, monkeypatch):
    """Both ends over the system's own channel (a socket, on Windows a named pipe): samples while A is on, and
    nobody left listening in the camera when it is off."""
    pytest.importorskip("PySide6.QtNetwork")
    import numpy as np
    from test_activity import camera_with_sound
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(cams, "PIDS", str(tmp_path / "pids.json"))
    root, address = os.path.dirname(os.path.dirname(os.path.abspath(__file__))), cams.control_address("heard")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=os.path.join(root, "src"))
    with open(tmp_path / "camera.log", "ab") as log:
        p = subprocess.Popen([sys.executable, "-u", "-m", "sara.camera", "--headless", "--recent", "30s", "-i",
                              camera_with_sound(tmp_path, 20), "-n", "heard", "--control", address], cwd=tmp_path, env=env,
                             stdout=log, stderr=log)
    cams.write_pids({"heard": {"pid": p.pid, "mode": "headless", "control": address}})
    q, no = queue.Queue(maxsize=10), []
    s = showing.Sound(showing.Shown("heard"), q, no.append)
    try:
        s.set_audio_on(True)                                                 # (it may not have its connection yet)
        said = (tmp_path / "camera.log").read_text
        pcm, rate, channels = q.get(timeout=40)
        loud = [np.abs(np.frombuffer(q.get(timeout=10)[0], np.int16)).max() for _ in range(5)]
        assert rate >= 8000 and channels in (1, 2) and len(pcm) % (2 * channels) == 0, said()
        assert not no and max(loud) > 0
        s.set_audio_on(False)
        time.sleep(1.5)
        while not q.empty():
            q.get_nowait()
        time.sleep(0.5)
        assert q.empty()
    finally:
        s.set_audio_on(False)
        p.kill()
        p.wait()
