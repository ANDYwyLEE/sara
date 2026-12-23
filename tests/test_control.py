"""The control channel: control.py serving, cams.control() asking (a Unix socket, a named pipe on Windows)."""
import os
import threading
import time
import uuid

import pytest

pytest.importorskip("PySide6.QtNetwork")
from PySide6.QtCore import QTimer                     # noqa: E402
from PySide6.QtGui import QGuiApplication               # noqa: E402

from sara import cams                                             # noqa: E402
from sara.control import ControlServer                      # noqa: E402


class Player:
    def __init__(self, state): self._state = state
    def available(self): return True
    def state(self): return self._state
    def is_on(self): return self._state == "on"


class Worker:
    last_frame_time = 0.0


class Core:
    display_name = "Front door"
    camera_name = "Front_door"
    last_status = "Unreachable:\n10.0.0.9:554"
    vid_worker = Worker()
    recorder, streamer, audio = Player("on"), Player("waiting"), Player("off")
    def width(self): return 1920
    def height(self): return 1080


class View:
    placed = None
    curr_txt = "Unreachable:\n10.0.0.9:554"
    def place(self, geometry, zoom, fullscreen=None, screen=None, front=False):
        View.placed = (geometry, zoom, fullscreen, screen, front)
        return ["it was fullscreen: it left fullscreen for the move"] if fullscreen == "off" else []
    def window_state(self):
        return {"geometry": "10,20,640,360", "shown": "10,20,640,360", "zoom": "0,0,1,1", "state": "normal",
                "video": [1920, 1080]}
    def screens(self):
        return [{"screen": 1, "name": "DP-1", "primary": True, "x": 0, "y": 0, "width": 1920, "height": 1080,
                 "area": "0,0,1920,1040", "scale": 1.0}]
    def geometry(self):
        from PySide6.QtCore import QRect
        return QRect(10, 20, 640, 360)
    def is_fullscreen(self): return False


@pytest.fixture
def app():
    # a Gui application, as other tests in this session paint text (a core one would abort them)
    return QGuiApplication.instance() or QGuiApplication([])


@pytest.fixture
def address(tmp_path, monkeypatch):
    if os.name == "nt":
        return f"sara-test-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    return cams.control_address("cam1")


def ask_all(app, server, requests):
    """Send requests one by one from a thread while the Qt loop serves them."""
    replies = []

    def client():
        for r in requests:
            replies.append(cams.control(server.address, r))
        QTimer.singleShot(0, app.quit)

    QTimer.singleShot(0, lambda: threading.Thread(target=client, daemon=True).start())
    QTimer.singleShot(10000, app.quit)                  # never hang the suite
    app.exec()
    return replies


def test_status_place_stop_and_errors(app, address):
    quits = []
    view = View()
    srv = ControlServer(address, "cam1", Core(), view, lambda: quits.append(1))
    assert srv.listen()
    try:
        status, place, full, window, screens, bad, stop = ask_all(app, srv, [
            {"cmd": "status"}, {"cmd": "place", "geometry": "10,20,640,360", "zoom": "0,0,1,1"},
            {"cmd": "place", "fullscreen": "off", "front": True}, {"cmd": "window"}, {"cmd": "screens"},
            {"cmd": "dance"}, {"cmd": "stop"}])
    finally:
        srv.close()
    assert status["ok"], status
    assert status["camera"] == "cam1" and status["video"] == "1920x1080" and status["geometry"] == "10,20,640,360"
    assert (status["record"], status["stream"], status["audio"]) == ("on", "waiting", "off")
    assert status["status"].startswith("Unreachable")          # no frame yet: the overlay text counts
    assert place == {"ok": True, "notes": []}
    assert full == {"ok": True, "notes": ["it was fullscreen: it left fullscreen for the move"]}
    assert View.placed == (None, None, "off", None, True)
    assert window == {"ok": True, **View().window_state()} and screens["screens"][0]["area"] == "0,0,1920,1040"
    assert bad["ok"] is False and bad["error"] == "unknown_command" and "dance" in bad["message"]
    assert stop == {"ok": True}
    app.processEvents(); time.sleep(0.05); app.processEvents()
    assert quits == [1]


def test_status_line_and_no_server(address):
    assert cams.control(address, {"cmd": "status"}) is None       # nothing listening
    assert cams.control(None, {"cmd": "status"}) is None
    line = cams.live_state({"ok": True, "video": "1920x1080", "record": "on", "stream": "waiting",
                            "status": ""})
    assert line == "video 1920x1080, record on, stream waiting"
    assert cams.live_state({"ok": True, "video": None, "record": "off", "stream": "n/a",
                            "status": "Unreachable:\n10.0.0.9:554"}) == "no video yet, Unreachable: 10.0.0.9:554"


def test_status_carries_what_runs_in_place_of_what_was_asked_for(app, address):
    """--accel that is not in use and an encoder that is not the one named: under the camera in
    `sara status`, whatever its -l (the log's lines about them are warnings)."""
    class Core2(Core):
        vid_worker = type("W", (), {"last_frame_time": 0.0, "accel_note": lambda self:
                                    "--accel v4l2m2m is not in use (h264_v4l2m2m has not answered for 5 s): decoded on the CPU"})()
        recorder = type("R", (Player,), {"encoder_note": lambda self: "libx264 on the CPU in place of -e h264_v4l2m2m"})("on")
        streamer = type("S", (Player,), {"encoder_note": lambda self: None})("off")

    server = ControlServer(address, "cam1", Core2(), None, lambda: None)
    try:
        st = server.status()
        assert st["notes"] == ["--accel v4l2m2m is not in use (h264_v4l2m2m has not answered for 5 s): decoded on the CPU",
                               "recording with libx264 on the CPU in place of -e h264_v4l2m2m"]
        assert cams.status_notes(dict(st, ok=True)) == st["notes"]
        assert ControlServer.status(type("X", (), {"core": Core(), "view": None, "camera_id": "c", "started": 0.0,
                                                   "_notes": ControlServer._notes})())["notes"] == []   # nothing to say
    finally:
        server.server.close()
    assert cams.status_notes(None) == [] and cams.status_notes({"ok": True}) == []
    assert cams.status_notes({"ok": True, "notes": ["a\n  b", ""]}) == ["a b"]


def test_second_instance_does_not_steal_the_channel(app, address):
    first = ControlServer(address, "cam1", Core(), None, lambda: None)
    assert first.listen()
    try:
        second = ControlServer(address, "cam1", Core(), None, lambda: None)
        assert not second.listen()
        (status,) = ask_all(app, first, [{"cmd": "status"}])
        assert status["ok"] and status["window"] is False
    finally:
        first.close()


def test_drop_of_a_socket_already_deleted(app):
    """On Windows a pipe connection still open at exit is destroyed with the server, and its destructor
    emits disconnected: _drop then met a deleted QLocalSocket and logged an uncaught RuntimeError after
    "Sara exited gracefully" (seen in every window's log on a Windows runner)."""
    import shiboken6
    from PySide6.QtNetwork import QLocalSocket
    srv = ControlServer("sara-test-unused", "cam1", Core(), None, lambda: None)
    s = QLocalSocket()
    srv._buffers[s] = b""
    shiboken6.delete(s)
    srv._drop(s)
    assert s not in srv._buffers


@pytest.mark.skipif(not os.path.exists("/proc/self/status"), reason="reads the process's memory from /proc")
def test_an_answered_request_leaves_nothing_behind(app, address):
    """A window of `sara show` asks its camera once a second for as long as it is open: the camera's process does not
    grow by it (a socket that Qt had made itself left 1 kB per connection)."""
    import socket
    def memory():
        with open("/proc/self/status") as f:
            return next(int(line.split()[1]) for line in f if line.startswith("RssAnon"))
    server = ControlServer(address, "front", Core(), View(), lambda: None)
    assert server.listen()
    seen, done = [], threading.Event()
    def ask():
        try:
            for i in range(4000):
                with socket.socket(socket.AF_UNIX) as s:
                    s.settimeout(10)
                    s.connect(address)
                    s.sendall(b'{"cmd": "nothing"}\n')
                    while s.recv(65536):
                        pass
                if i in (999, 3999):
                    seen.append(memory())
        finally:
            done.set()
    threading.Thread(target=ask, daemon=True).start()
    deadline = time.monotonic() + 60
    while not done.is_set() and time.monotonic() < deadline:
        app.processEvents()
    server.close()
    assert len(seen) == 2 and (seen[1] - seen[0]) / 3000 < 0.4, seen       # kB each
    assert not server._buffers


@pytest.mark.skipif(os.name == "nt", reason="a named pipe needs no directory")
def test_a_runtime_directory_of_another_user_does_not_end_the_camera(app, tmp_path, monkeypatch, caplog):
    """`su`, `sudo -u` and `runuser` keep XDG_RUNTIME_DIR, another user's /run/user/N: the camera died at
    start on PermissionError when it made its socket there (seen as root's directory under WSL)."""
    import logging
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "not-there"))
    a = cams.control_address("cam1")                      # the launcher looks elsewhere ...
    assert not a.startswith(str(tmp_path)) and f"sara-{os.getuid()}" in a
    blocker = tmp_path / "file"
    blocker.write_text("")                                # ... and a camera that cannot make the directory runs on
    s = ControlServer(str(blocker / "sara" / "cam1.sock"), "cam1", Core(), View(), lambda: None)
    with caplog.at_level(logging.WARNING):
        assert s.listen() is False
    assert "no control channel" in caplog.text


# ---------------------------------------------------------------- sara look

def kept(tmp_path, seconds=60.0):
    """A camera's memory with a second of pictures in it (recent.py)."""
    import av
    from sara.recent import Recent
    from test_recent import camera
    r = Recent(seconds)
    with av.open(camera(tmp_path, n=25)) as c:
        vs = c.streams.video[0]
        r.begin(vs)
        for p in c.demux(vs):
            if p.dts is not None:
                r.take(p)
    return r


def test_a_still_is_made_while_the_camera_goes_on(app, address, tmp_path):
    """`look` is answered from a thread of its own (decoding takes a while, and the window must not stand
    still for it), and the reply is written on the thread the connection lives on."""
    class Core2(Core):
        vid_worker = type("W", (), {"last_frame_time": 0.0, "recent": kept(tmp_path)})()

    srv = ControlServer(address, "cam1", Core2(), None, lambda: None)
    assert srv.listen()
    path = str(tmp_path / "still.jpg")
    threads = []
    work = srv._work
    srv._work = lambda s, req: (threads.append(threading.current_thread().name), work(s, req))
    try:
        look, status, zoomed, bad = ask_all(app, srv, [
            {"cmd": "look", "path": path}, {"cmd": "status"},
            {"cmd": "look", "path": path, "zoom": "0.5,0.5,0.5,0.5"}, {"cmd": "look", "path": path, "at": 1.0}])
    finally:
        srv.close()
    assert look["ok"] and look["path"] == path and (look["width"], look["height"]) == (320, 180)
    assert len(look["stills"]) == 1 and open(path, "rb").read()[:3] == b"\xff\xd8\xff"
    assert threads == ["look"] * 3                          # not the thread of the event loop
    assert status["held"]["bytes"] > 0 and status["recent_seconds"] == 60.0 and status["video_codec"] == "h264"
    assert zoomed["ok"] and zoomed["region"] == "0.5,0.5,0.5,0.5"
    assert not bad["ok"] and bad["error"] == "not_held" and "nothing in memory from that time" in bad["message"]
    assert bad["held"] == status["held"]
    assert "last 0:00:0" in cams.live_state(dict(status, ok=True)) and "in memory (0 MB)" in cams.live_state(dict(status, ok=True))


def test_a_camera_without_that_memory_says_so(app, address, tmp_path):
    srv = ControlServer(address, "cam1", Core(), None, lambda: None)       # (an older worker, or one whose memory failed)
    reply = srv.handle({"cmd": "look", "path": str(tmp_path / "still.jpg")})
    assert not reply["ok"] and reply["error"] == "no_pictures" and "keeps no pictures in memory" in reply["message"]
    assert "held" not in srv.status()
    class Core2(Core):
        vid_worker = type("W", (), {"last_frame_time": 0.0, "recent": kept(tmp_path, seconds=0.0)})()
    st = ControlServer(address, "cam1", Core2(), None, lambda: None).status()
    assert st["recent_seconds"] == 0 and st["held"]["bytes"] > 0                   # `sara cameras` says what it holds
    assert "in memory" not in cams.live_state(dict(st, ok=True))                  # no --recent: not in `sara status`


def test_whoever_asked_and_left_gets_no_reply(app, address):
    srv = ControlServer(address, "cam1", Core(), None, lambda: None)
    srv._reply(object(), {"ok": True})                      # a connection that is no longer on record: nothing is written


# ---------------------------------------------------------------- sara events, sara samples

def test_events_and_samples_are_answered_from_the_camera_s_memory(app, address):
    from sara.activity import Activity, Rule
    from test_activity import T0, still_scene, moving
    act = Activity(rule=Rule(ratio=3.0, floor=400, quiet=5.0, max_s=300.0, margin=12.0), clock=lambda: 0.0)
    t = moving(act, still_scene(act, 60), 2.0)
    act.lost("the stream ended", t + 7)

    class Core2(Core):
        vid_worker = type("W", (), {"last_frame_time": 0.0, "activity": act})()

    srv = ControlServer(address, "cam1", Core2(), None, lambda: None)
    assert srv.listen()
    try:
        events, samples, status = ask_all(app, srv, [{"cmd": "events", "from": T0}, {"cmd": "samples", "from": T0 + 5,
                                                                                    "to": T0 + 6}, {"cmd": "status"}])
    finally:
        srv.close()
    assert [(r["kind"], r.get("state")) for r in events["events"]] == [("motion", "end"), ("lost", None)]
    assert [s["pictures"] for s in samples["samples"]] == [10, 10]
    assert status["activity"] == {"motion": 1, "sound": 0, "lost": 1, "last": round(t + 7, 3), "dir": None,
                                  "refused": None}
    line = cams.live_state(dict(status, ok=True))
    assert "events of the last hour: motion 1 sound 0 lost 1" in line and "disk" not in line
    said = dict(status, ok=True, activity=dict(status["activity"], dir="/e/gate"))
    assert "lost 1 (on disk)" in cams.live_state(said)
    said["activity"].update(dir=None, refused="/e/gate/2026-12-19.samples.jsonl: Permission denied")
    assert "lost 1 (NOT on disk: /e/gate/2026-12-19.samples.jsonl: Permission denied)" in cams.live_state(said)
    reply = ControlServer(address, "cam1", Core(), None, lambda: None).handle({"cmd": "events"})
    assert not reply["ok"] and reply["error"] == "not_recorded"                      # an older worker
    assert "keeps no record of what happens" in reply["message"]


def test_status_carries_the_regions_motion_by_pictures_watches(app, address):
    """--motion-area and --motion-ignore as `sara cameras --json` gives them: region texts; [] where none was
    given; none at all where key pictures are not compared."""
    from sara import keypictures

    k = keypictures.KeyPictures(lambda *a: None)
    k.regions([(0, 0, 0.5, 1)], [(0.5625, 1 / 9, 0.25, 1 / 3), (0, 0, 0.0625, 0.1111)])

    class Core3(Core):
        vid_worker = type("W", (), {"last_frame_time": 0.0, "key_pictures": k})()

    server = ControlServer(address, "cam1", Core3(), None, lambda: None)
    try:
        st = server.status()
        assert st["motion_area"] == ["0,0,0.5,1"]
        assert st["motion_ignore"] == ["0.5625,0.1111,0.25,0.3333", "0,0,0.0625,0.1111"]
        Core3.vid_worker.key_pictures = keypictures.KeyPictures(lambda *a: None)
        st = server.status()
        assert st["motion_area"] == [] and st["motion_ignore"] == []
        Core3.vid_worker.key_pictures = None                    # SARA_MOTION_PICTURES=0
        st = server.status()
        assert "motion_area" not in st and "motion_ignore" not in st
    finally:
        server.server.close()


def test_a_window_is_hidden_and_shown_and_a_camera_without_one_says_so(app, address):
    class Window(View):
        on = True
        def put_away(self): self.on = False
        def bring_back(self): self.on = True
        def isVisible(self): return self.on

    view = Window()
    server = ControlServer(address, "cam1", Core(), view, lambda: None)
    assert server.listen()
    try:
        hidden, st, shown, st2 = ask_all(app, server, [{"cmd": "hide"}, {"cmd": "status"}, {"cmd": "show"},
                                                       {"cmd": "status"}])
        server.view = None
        none, = ask_all(app, server, [{"cmd": "hide"}])
    finally:
        server.close()
    assert hidden == shown == {"ok": True} and st["hidden"] is True and st2["hidden"] is False
    assert "window hidden" in cams.live_state(st) and "window hidden" not in cams.live_state(st2)
    assert none["error"] == "no_window"


def test_recording_and_the_stream_are_switched_on_or_off_never_toggled(app, address):
    """What R and T of a window `sara show` opened ask of the camera (showing.Switches)."""
    class Out(Player):
        target_url, picture, asked = "rtmp://x/y", True, 0
        def on(self): self.asked += 1; self._state = "on" if self.picture else "off"
        def off(self): self.asked += 1; self._state = "off"

    core = Core()
    core.recorder, core.streamer = Out("off"), Out("on")
    server = ControlServer(address, "cam1", core, None, lambda: None)
    switch = lambda what, on: server.handle({"cmd": "switch", "what": what, "on": on})      # noqa: E731
    try:
        assert switch("record", True) == switch("record", True) == {"ok": True, "state": "on"}
        assert core.recorder.asked == 1                                      # on already: nothing done
        assert switch("record", False) == {"ok": True, "state": "off"}
        assert switch("stream", False) == {"ok": True, "state": "off"}
        core.streamer.target_url = None
        assert "no -t URL" in switch("stream", True)["message"]
        core.recorder.picture = False
        assert "no picture yet" in switch("record", True)["message"]
        for what, on in (("sound", True), ("record", "yes"), ("record", None)):
            assert switch(what, on)["error"] == "bad_parameter"
        core.standby = object()
        assert "standby" in switch("record", True)["message"] and core.recorder.asked == 3
    finally:
        server.server.close()
