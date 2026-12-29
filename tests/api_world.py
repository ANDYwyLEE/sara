"""Cameras made up for the API's examples and its tests (api.py, docs/gen_api.py --examples, test_api.py).

Three cameras on a clock that stands at 2026-12-12 08:00:00 UTC:
  gate   runs, keeps 2 min in memory (H.264 640x360, 10 pictures a second, a key picture every 2 s), writes
         its events to disk and records (-e copy): last night something moved at 02:13:20 for 6 s, its connection
         went at 03:40:00 for 12 s, and at 07:59:10 something moved again; its recording of 02:12 to 02:15 was
         made by the real recorder (recorder.AVRecorder), at the world's times; at 07:30 an assistant left a note
         on the night's motion (activity.write_note, as `sara note` writes it)
  yard   runs, keeps 2 min in memory, writes nothing to disk (its events come from its memory: a sound at 07:19:40)
  porch  is configured and does not run: `sara look porch` connects to it, and its source sends the cameras' video
         (a stand-in for the connection: camsource.open_input reads the GOP below, camsource.probe finds the host)
  drive  does not run and has recorded a file a day (1.9 GB each, sparse) from 2026-06-15 to 2026-12-11: what
         `sara keep` is shown with
and, with `extra=True`, two more for the errors: `door` runs and has had no picture yet, `lane` runs and does not
answer; the two share a recording folder (lane's name is door's), which `sara keep` refuses.  With `windows=True`, six
cameras that run with a window (kitchen, hall, garden, garage, office, entrance) on two monitors, for `sara screens`
and `sara place`: a window of Sara's stand-in (_Window) answers on each one's real control server.  The rules of
`sara keep` live in the world's own settings folder.  The replies are the real code's: the launcher (cams.main) asks each camera's real control server
(control.ControlServer.handle) over a stand-in for the socket that sends JSON there and back.  Every camera's
cameras.ini line has a password and a stream key in it, which no reply may carry."""
import contextlib
import io
import json
import os
import random
import shlex
import time
from fractions import Fraction

NOW = 1_797_062_400.0           # 2026-12-12 08:00:00 UTC
SECRET = "s3cret-Pa55"          # in every URL and opts line of the world's cameras.ini
TOKEN = "the-world-s-token-0123456789"      # of the world's `sara serve`
FPS, GOP = 10, 20
SIZE = (640, 360)
HELD_S = 120.0
ENV_KEYS = ("TZ", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "LOCALAPPDATA", "APPDATA")


def own_runtime(folder):
    """The environment that keeps a launcher started in a process of its own inside `folder`: a runtime folder that
    EXISTS (one that is not there sends the launcher to its fallback, the user's own folder in the temp folder) and
    a temp folder of its own, where Windows has the launcher's folder whatever XDG_RUNTIME_DIR says."""
    run, temp = os.path.join(str(folder), "run"), os.path.join(str(folder), "temp")
    os.makedirs(run, mode=0o700, exist_ok=True)
    os.makedirs(temp, exist_ok=True)
    return {"XDG_RUNTIME_DIR": run, "TMPDIR": temp, "TEMP": temp, "TMP": temp}


GOP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "world_gop.bin")


def _gop_packets():
    """The cameras' video: one closed group of pictures (a key picture and 19 others) of a still scene with a small
    moving mark: [(bytes, key)].  Read from tests/world_gop.bin, where `python tests/api_world.py --gop` wrote
    what libx264 made of the pictures once (_encode_gop).  Encoded at every run they were other bytes on another
    kind of processor (an Apple Silicon runner of December 2026: 4406 bytes where a PC made 4089), and the
    manual's examples carry sizes that are sums of these."""
    with open(GOP_FILE, "rb") as f:
        data = f.read()
    out, i = [], 0
    while i < len(data):                            # a packet: 1 byte (a key picture or not), 4 of its length, it
        n = int.from_bytes(data[i + 1:i + 5], "big")
        out.append((data[i + 5:i + 5 + n], bool(data[i])))
        i += 5 + n
    return out


def _encode_gop():
    """What _gop_packets reads, made: the pictures drawn and encoded."""
    import av
    import numpy as np
    buf = io.BytesIO()
    with av.open(buf, "w", format="h264") as c:
        s = c.add_stream("libx264", rate=FPS)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = SIZE[0], SIZE[1], "yuv420p"
        s.codec_context.gop_size = GOP
        s.codec_context.options = {"bf": "0", "preset": "ultrafast", "threads": "1"}
        out = []
        for i in range(GOP):
            img = np.full((SIZE[1], SIZE[0], 3), (90, 110, 100), np.uint8)
            img[200:360, 0:640] = (60, 70, 60)                          # the ground
            img[120:200, 260:380] = (150, 140, 120)                     # a gate
            x = 40 + i * 25
            img[230:290, x:x + 30] = (200, 60, 50)                      # something that moves
            f = av.VideoFrame.from_ndarray(img, format="rgb24").reformat(format="yuv420p")
            f.pts = i
            out += [(bytes(p), p.is_keyframe) for p in s.encode(f)]
        out += [(bytes(p), p.is_keyframe) for p in s.encode()]
    return out


def _memory(packets, clock):
    """A Recent holding the last HELD_S of a camera that sent the GOP again and again, with times."""
    import av
    from sara.recent import Recent
    r = Recent(HELD_S, clock=clock)
    with av.open(io.BytesIO(b"".join(p for p, _ in packets)), format="h264") as c:
        r.begin(c.streams.video[0])
    n = int(HELD_S * FPS)
    for i in range(n):
        data, key = packets[i % GOP]
        r.add(data, key, t=NOW - HELD_S + i / FPS + 0.04, pts=i, dts=i, dur=1, tb=Fraction(1, FPS))
    return r


def _recording(folder, packets, start, seconds):
    """The gate's recording of `seconds` from `start`: the real recorder, -e copy, fed the camera's packets at
    the world's times (the moment its file begins comes from the camera's memory, as in a camera's process),
    its file then dated as the recorder would have left it."""
    import queue
    from types import SimpleNamespace
    import av
    from sara import recorder
    from sara.campacket import CamStream, CamPacket, PACKET
    from sara.recent import Recent
    clock = SimpleNamespace(t=start)
    with av.open(io.BytesIO(b"".join(p for p, _ in packets)), format="h264") as c:
        cam = CamStream(c.streams.video[0])
        memory = Recent(HELD_S, clock=lambda: clock.t)
        memory.begin(c.streams.video[0])

    class Worker:
        recent = memory
        def width(self): return SIZE[0]
        def height(self): return SIZE[1]
        def set_rec_on(self, v): pass
        def get_fps(self): return FPS
        def get_stream_codec(self): return "h264"
        def get_sample_rate(self): return 0
        def get_channels(self): return 0
        def get_gpu_idx(self): return 0
        def get_ffopts(self):
            return SimpleNamespace(enc_v={}, enc_a={}, mux={}, v_encoder="copy", no_audio=True, v_tag=None,
                                   a_encoder=None, vf=None, metadata=None)

    saved = recorder.time
    recorder.time = SimpleNamespace(time=lambda: clock.t, localtime=time.localtime, strftime=time.strftime,
                                    monotonic=time.monotonic)
    try:
        r = recorder.AVRecorder("Front_gate", queue.Queue(), Worker(), None, "copy")
        r.set_dir(folder)
        r.flag = True
        tb = Fraction(1, FPS)
        for i in range(int(seconds * FPS)):
            clock.t = start + i / FPS + 0.04
            data, key = packets[i % GOP]
            memory.add(data, key, t=clock.t, pts=i, dts=i, dur=1, tb=tb)
            r.write(PACKET, CamPacket(data, i, i, tb, key, cam, 1))
        r._close_writer()
    finally:
        recorder.time = saved
    sub = os.path.join(folder, "Front_gate")
    for name in os.listdir(sub):
        if name.endswith(".mp4"):
            os.utime(os.path.join(sub, name), (clock.t + 0.1, clock.t + 0.1))
    return sub


DRIVE_DAYS = 180                # drive's files: one a day, the last ending at midnight before NOW
DRIVE_BYTES = 1_900_000_000


def _days_recorded(folder):
    """drive's recordings as the recorder names them, a day each, sparse (their size, no room on the disk:
    tests/sparsefile.py, which is what makes that true on Windows)."""
    from sara.recordings import segment_stem
    import sparsefile
    os.makedirs(folder, exist_ok=True)
    midnight = NOW - 8 * 3600
    for k in range(DRIVE_DAYS, 0, -1):
        start = midnight - k * 86400
        path = os.path.join(folder, segment_stem(start, start + 86400) + ".mp4")
        sparsefile.make(path, DRIVE_BYTES)
        os.utime(path, (start + 86400, start + 86400))


def at(h, m, s=0.0):
    """That time of the world's day (UTC)."""
    return NOW - 8 * 3600 + h * 3600 + m * 60 + s


def _still(a, start, seconds, seed=1):
    rnd = random.Random(seed)
    for i in range(int(seconds * FPS)):
        key = i % GOP == 0
        t = start + i / FPS + 0.04
        a.video(9000 if key else rnd.randint(180, 260), key, t)
        if key:
            a.pictures(t + 0.004, 0, None)                    # its key picture compared: nothing changed
    return start + seconds


def _moving(a, start, seconds):
    """Something crosses the lower part of the picture from left to right: large pictures, and the key pictures
    find the cells it passed (keypictures.py's verdict, 4 ms after each: the region one cell wider than the cells)."""
    from sara import keypictures
    for i in range(int(seconds * FPS)):
        key = i % GOP == 0
        t = start + i / FPS + 0.04
        a.video(9000 if key else 2400 + (i * 37) % 300, key, t)
        if key:
            x = 1 + 4 * (i // GOP)
            a.pictures(t + 0.004, 3, keypictures.pad_region((x / 16, 6 / 9, 4 / 16, 1 / 9)))
    return start + seconds


GATE_CLOCK = "0.75,0,0.25,0.1111"      # the gate camera's clock, written into its picture: --motion-ignore


class _Core:
    """What the control server reads of a camera's process: a headless camera whose decoder runs."""
    recorder = streamer = audio = None

    def __init__(self, name, recent=None, activity=None, audio=None, playing=True, status="", ignore=()):
        from sara import keypictures
        self.display_name = name
        self.vid_worker = type("W", (), {})()
        self.vid_worker.recent, self.vid_worker.activity, self.vid_worker.audio_codec = recent, activity, audio
        # its motion by pictures, with the regions of its opts (no key picture is handed to it here)
        self.vid_worker.key_pictures = keypictures.KeyPictures(lambda *a: None)
        self.vid_worker.key_pictures.regions((), [keypictures.parse_region("--motion-ignore", r) for r in ignore])
        self.vid_worker.last_frame_time = time.monotonic() + 1e6 if playing else 0.0
        self.last_status = status
        self._size = SIZE if recent is not None and playing else (0, 0)

    def width(self):
        return self._size[0]

    def height(self):
        return self._size[1]


# Two monitors: the left one plain, the primary one on the right with a panel of 40 pixels at its foot.
SCREENS = [{"name": "HDMI-1", "primary": False, "x": 0, "y": 0, "width": 1920, "height": 1080,
            "area": "0,0,1920,1080", "scale": 1.0},
           {"name": "DP-1", "primary": True, "x": 1920, "y": 0, "width": 2560, "height": 1440,
            "area": "1920,0,2560,1400", "scale": 1.0}]
# The windows as a person left them (hall over kitchen), each with its picture's size and zoom.
WINDOWS = {"kitchen": ("40,40,640,360", (1920, 1080), "0,0,1,1"),
           "hall": ("600,200,640,360", (1280, 720), "0,0,1,1"),
           "garden": ("1300,40,560,315", (1920, 1080), "0,0,1,1"),
           "garage": ("2000,60,960,540", (2560, 1440), "0,0,1,1"),
           "office": ("3000,60,640,480", (1280, 960), "0,0,1,1"),
           "entrance": ("2000,700,640,360", (1920, 1080), "0.25,0.25,0.5,0.5")}


class _Window:
    """A camera window as control.py sees one (view.Sara's window_state, screens and place), on the two monitors
    above, under a window manager that puts a window where it is asked (no smaller than view.py's 96x54)."""
    render_error = curr_txt = None

    def __init__(self, geometry, video, zoom):
        from sara.util import parse_geom
        self.normal, self.video, self.zoom, self.state = parse_geom(geometry), list(video), zoom, "normal"
        self.full = None                # the screen it is fullscreen on
        self.away = False               # on another workspace: state hidden, whatever is asked

    def screens(self):
        from sara.util import number_screens
        return number_screens(SCREENS)

    def window_state(self):
        from sara.util import geom_text
        shown = self.full if self.state == "fullscreen" else self.normal
        return {"geometry": geom_text(self.normal), "shown": None if self.away else geom_text(shown),
                "zoom": self.zoom, "state": "hidden" if self.away else self.state, "video": self.video}

    def place(self, geometry=None, zoom=None, fullscreen=None, screen=None, front=False):
        from sara.api import region_text
        from sara.util import parse_geom, parse_zoom, screen_at, geom_text
        notes = []
        if geometry:
            if self.state == "fullscreen":
                notes.append("it was fullscreen: it left fullscreen for the move")
            x, y, w, h = parse_geom(geometry)
            self.normal, self.state = (x, y, max(96, w), max(54, h)), "normal"
        if fullscreen == "off":
            self.state = "normal"
        if fullscreen == "on":
            scr = self.screens()
            n = screen_at(parse_geom(screen), scr) if screen else screen_at(self.normal, scr)
            s = next(s for s in scr if s["screen"] == (n or 1))
            if screen_at(self.normal, scr) != s["screen"]:      # onto that screen first, as view.py does
                w, h = min(self.normal[2], s["width"]), min(self.normal[3], s["height"])
                self.normal = (s["x"] + (s["width"] - w) // 2, s["y"] + (s["height"] - h) // 2, w, h)
                notes.append(f"its place was moved onto that screen, to {geom_text(self.normal)}, to be fullscreen "
                             f"there: `--fullscreen off` returns it there")
            self.full, self.state = (s["x"], s["y"], s["width"], s["height"]), "fullscreen"
        if zoom:
            self.zoom = region_text(parse_zoom(zoom))
        return notes


class World:
    def __init__(self, folder, extra=False, windows=False):
        from sara import activity
        from sara.control import ControlServer
        # one with a GUI: the application is the process's only one, and a window's test that runs after this one
        # in the same process ended it with a segmentation fault at its first OpenGL context
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication
        self.app = QGuiApplication.instance() or QGuiApplication([])
        self.folder = str(folder)
        self.run_dir, self.cache = os.path.join(self.folder, "run"), os.path.join(self.folder, "cache")
        self.ini = os.path.join(self.folder, "cameras.ini")
        events = os.path.join(self.folder, "events")
        videos = os.path.join(self.folder, "videos")
        lines = ["[gate]", f"name = Front gate", "description = The drive's gate, seen from the house: who comes in",
                 f"url = rtsp://admin:{SECRET}@192.0.2.10:554/stream1",
                 f"opts = --recent 2m --events-dir {events} -r -e copy --recording-dir {videos} "
                 f"--motion-ignore {GATE_CLOCK}", "",
                 "[yard]", f"url = rtsp://admin:{SECRET}@192.0.2.11/live", "opts = --recent 2m", "",
                 "[porch]", f"url = rtsp://admin:{SECRET}@192.0.2.12/live", f"opts = -t rtmp://192.0.2.99/{SECRET}", "",
                 "[drive]", f"url = rtsp://admin:{SECRET}@192.0.2.15/live", f"opts = -r --recording-dir {videos}", ""]
        if windows:
            for cid, (_, video, _) in WINDOWS.items():
                lines += [f"[{cid}]", f"url = rtsp://admin:{SECRET}@192.0.2.{30 + len(lines) % 50}/live", ""]
        if extra:
            lines += ["[door]", f"url = rtsp://{SECRET}@192.0.2.13/", f"opts = --recording-dir {videos}", "",
                      "[lane]", "name = door", f"url = rtsp://{SECRET}@192.0.2.14/", f"opts = --recording-dir {videos}",
                      ""]
        with open(self.ini, "w") as f:
            f.write("\n".join(lines))
        os.chmod(self.ini, 0o600)
        clock = lambda: NOW                                        # noqa: E731
        packets = _gop_packets()
        _recording(videos, packets, at(2, 12), 180)                               # 02:12 to 02:15
        _days_recorded(os.path.join(videos, "drive"))

        gate = activity.Activity(os.path.join(events, "Front_gate"), clock=clock)
        t = _still(gate, at(2, 12), 80)
        t = _still(gate, _moving(gate, t, 6), 40, seed=2)                         # 02:13:20 for 6 s
        t = _still(gate, at(3, 39), 60, seed=3)
        gate.lost("the stream ended", t)                                          # 03:40:00
        _still(gate, t + 12, 30, seed=4)
        t = _still(gate, at(7, 57), 130, seed=5)
        _still(gate, _moving(gate, t, 4), 46, seed=6)                             # 07:59:10 for 4 s
        fox, _ = activity.make_note("animal", "assistant", at(2, 13, 20.04), at(2, 13, 25.94), at(7, 30),
                                    region="0.06,0.64,0.8,0.17", text="fox, going to the back yard")
        assert activity.write_note(gate.folder, fox) is None
        yard = activity.Activity(None, clock=clock)
        feed = []                                   # (time, what): pictures and sound in the order they came
        rnd = random.Random(7)
        for i in range(3600 * FPS):
            key = i % GOP == 0
            feed.append((NOW - 3600 + i / FPS + 0.04, yard.video, (9000 if key else rnd.randint(180, 260), key)))
        for i in range(3600 * 25):
            t = NOW - 3600 + i / 25
            bark = at(7, 19, 40) <= t < at(7, 19, 42)                                 # a dog barks
            feed.append((t, yard.sound, (-21.5 + (i % 5) * 0.3 if bark else round(-52.0 + rnd.uniform(-2, 2), 1),)))
        for t, what, args in sorted(feed, key=lambda x: x[0]):
            what(*args, t)

        cores = {"gate": _Core("Front gate", _memory(packets, clock), gate, ignore=[GATE_CLOCK]),
                 "yard": _Core("yard", _memory(packets, clock), yard, audio="aac 16000 Hz mono")}
        if extra:
            from sara.recent import Recent
            cores["door"] = _Core("door", Recent(60.0, clock=clock), activity.Activity(None, clock=clock),
                                  playing=False, status=f"Connecting...\nrtsp://***:***@192.0.2.13/{SECRET}")
        self.servers = {cid: ControlServer(cid, cid, core, None, lambda: None) for cid, core in cores.items()}
        self.windows = {}
        if windows:
            for cid, (geometry, video, zoom) in WINDOWS.items():
                self.windows[cid] = _Window(geometry, video, zoom)
                self.servers[cid] = ControlServer(cid, cid, _Core(cid), self.windows[cid], lambda: None)
        for s in self.servers.values():
            s.started = NOW - 7200      # up for two hours (of the world's clock: the real one passed NOW on its day)
        self.pids = {cid: {"pid": 1000 + i, "control": cid} for i, cid in enumerate(list(cores) + ["lane"] * extra)}
        self.pids.update({cid: {"pid": 2000 + i, "control": cid, "mode": "window"} for i, cid in
                          enumerate(self.windows)})
        for cid, mode in (("gate", "headless+rec"), ("yard", "headless")):
            self.pids[cid]["mode"] = mode
        self.stop_streams = True        # a stream ends once it has sent what memory holds (control_stream)
        self.opened = []                # (source, format, options) of each connection the launcher made itself

    # ------------------------------------------------------------------ a camera that does not run, connected to
    def open_input(self, file, fmt, options, timeout):
        """The camera's source as `sara look` of a camera that does not run opens it (camsource.open_input): the
        cameras' video, as an RTSP camera's session would give it."""
        import av
        self.opened.append((file, fmt, dict(options)))
        return av.open(io.BytesIO(b"".join(p for p, _ in _gop_packets())), format="h264")

    # ------------------------------------------------------------------ the launcher's side
    def control_stream(self, address, request, timeout=15.0):
        """`sara stream` of a world's camera: its real relay (relay.Relay.serve) writing into one end of a socket
        pair, the launcher reading the other.  The world's cameras send nothing new: once a stream has sent what
        memory holds, the camera is stopped by its owner, as it were (the stream's end line says so)."""
        import socket
        import threading
        from sara import cams
        from sara import relay
        server = self.servers.get(address)
        if server is None:
            return None, None                                                     # (lane: does not answer)
        recent = server.core.vid_worker.recent
        mine, theirs = socket.socketpair()

        def run():
            try:
                recent.relay.serve(mine, request.get("from"))
            finally:
                with contextlib.suppress(OSError):
                    mine.shutdown(socket.SHUT_RDWR)
                mine.close()

        def stop_when_sent():
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                readers = list(recent.relay.readers)
                if readers and all(r.idle.is_set() and not r.q for r in readers):
                    recent.relay.end_all("stopped", relay.STOPPED)
                    return
                time.sleep(0.01)

        # (The camera is a process of its own: its stand-ins here, threads of the launcher's process, take none
        # of the signals a test ends `sara stream` with.)
        cams.start_apart(threading.Thread(target=run, daemon=True))
        if self.stop_streams:
            cams.start_apart(threading.Thread(target=stop_when_sent, daemon=True))
        f = theirs.makefile("rb")
        line = f.readline()
        reply = json.loads(line.decode()) if line.strip() else None
        if not reply or not reply.get("ok"):
            theirs.close()
            return reply, None
        return reply, cams._Owned(f, theirs)

    def control(self, address, request, timeout=3.0):
        server = self.servers.get(address)
        if server is None:
            return None                                                           # (lane: does not answer)
        return json.loads(json.dumps(server.handle(json.loads(json.dumps(request)))))

    @contextlib.contextmanager
    def patched(self):
        from sara import cams
        from sara import relay
        saved = (cams.read_pids, cams.alive, cams.control, time.time,
                 *(os.environ.get(k) for k in ENV_KEYS))
        saved_stream, saved_wait, saved_cache = cams.control_stream, relay.WAIT_KEY_S, cams.cache_dir
        saved_runtime, saved_names = cams.runtime_dir, dict(cams._NAMES)
        from sara import camsource
        saved_source = camsource.open_input, camsource.probe
        # (a Raspberry Pi 3 has 427 MB of /tmp, in its memory: less than a clip's folder must have free)
        saved_free, cams.CLIP_FREE_MB = cams.CLIP_FREE_MB, 0
        camsource.open_input, camsource.probe = self.open_input, lambda file, budget: (None, None)
        # (the clips' folder as on Linux everywhere: a Mac's is ~/Library/Caches/sara whatever XDG says, the user's own;
        # the stills' folder too: on Windows it is %TEMP%\\sara-USER whatever XDG_RUNTIME_DIR says, the user's own)
        cams.cache_dir = lambda: os.path.join(self.cache, "sara")
        cams.runtime_dir = lambda: os.path.join(self.run_dir, "sara")
        # (the world's clock stands still: its first file's name is its moment, as the manual's examples show it,
        # and the next ones a millisecond later each, as two asked in the same millisecond are named)
        cams._NAMES["last"] = 0
        cams.read_pids, cams.alive, cams.control = (lambda: dict(self.pids)), (lambda pid: True), self.control
        cams.control_stream, relay.WAIT_KEY_S = self.control_stream, 0.3      # (door has no key picture: not 10 s)
        os.environ.update(XDG_RUNTIME_DIR=self.run_dir, XDG_CACHE_HOME=self.cache, LOCALAPPDATA=self.cache,
                          XDG_CONFIG_HOME=os.path.join(self.folder, "config"),  # (sara keep's rules)
                          APPDATA=os.path.join(self.folder, "config"))          # (the same on Windows)
        os.makedirs(self.run_dir, mode=0o700, exist_ok=True)
        time.time = lambda: NOW
        try:
            yield
        finally:
            cams.read_pids, cams.alive, cams.control, time.time = saved[:4]
            cams.control_stream, relay.WAIT_KEY_S, cams.cache_dir = saved_stream, saved_wait, saved_cache
            cams.runtime_dir, cams.CLIP_FREE_MB = saved_runtime, saved_free
            cams._NAMES.update(saved_names)
            camsource.open_input, camsource.probe = saved_source
            for k, v in zip(ENV_KEYS, saved[4:]):
                if k != "TZ":
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def run(self, line):
        """`sara LINE` against the world -> {"stdout": what it printed, "exit": its exit code}, with the world's
        folders written as a user's would be.  A line with `> FILE` (sara stream) writes its standard output's
        bytes there, in the world's folder, and gives {"stderr": what it printed there, "exit", "file": path}."""
        from sara import cams
        words, target = shlex.split(line), None
        if ">" in words:
            words, target = words[:words.index(">")], os.path.join(self.folder, words[words.index(">") + 1])
        out, err = io.StringIO(), io.StringIO()
        binary = io.BytesIO()
        out.buffer = binary
        out.isatty = lambda: False
        with self.patched(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cams.main(["-c", self.ini] + words)
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 1
        if target is None:
            return {"stdout": self.masked(out.getvalue()), "exit": code or 0}
        with open(target, "wb") as f:
            f.write(binary.getvalue())
        return {"stderr": self.masked(err.getvalue()), "exit": code or 0, "file": target}

    def masked(self, text):
        """The world's folders written as a user's would be."""
        text = text.replace(os.path.join(self.run_dir, "sara"), "/run/user/1000/sara")
        return text.replace(self.cache, "/home/me/.cache").replace(self.folder, "/home/me/sara")

    # ------------------------------------------------------------------ the same over HTTP (sara serve)
    @contextlib.contextmanager
    def serving(self, tls=None, notes=False):
        """A real `sara serve` (serve.Server) on a free port of 127.0.0.1 in front of the world, while the block
        runs; `self.address` its address.  `notes`: started with --notes."""
        import threading
        from sara import serve
        with self.patched():
            server = serve.Server(("127.0.0.1", 0), self.ini, TOKEN, tls=tls, notes=notes)
            th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            th.start()
            self.address = f"{'https' if tls else 'http'}://127.0.0.1:{server.server_address[1]}"
            self.server = server
            try:
                yield server
            finally:
                server.stop()
                th.join(5)

    def get(self, path, token=None, auth=True, timeout=30, context=None, form=None, method=None, headers=None):
        """GET path from the world's server -> {"status", "type", "headers", "body": bytes, "stdout": the body as
        text with the world's folders masked (none for a file)}.  `form`: [(name, value)], POSTed as a form (bytes:
        the body as it is)."""
        import urllib.error
        import urllib.parse
        import urllib.request
        from sara import cams
        cams._NAMES["last"] = 0         # (each request names its files from the world's moment, as a command line does)
        data = None
        if form is not None:
            data = form if isinstance(form, bytes) else urllib.parse.urlencode(form).encode()
        req = urllib.request.Request(self.address + path, data=data, method=method)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        if auth:
            req.add_header("Authorization", f"Bearer {token or TOKEN}")
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
                status, headers, body = r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            status, headers, body = e.code, e.headers, e.read()
        kind = headers.get("Content-Type", "")
        text = "" if kind.startswith(("image/", "video/")) else self.masked(body.decode("utf-8"))
        return {"status": status, "type": kind, "headers": headers, "body": body, "stdout": text}

    def example(self, path, how, form=None):
        """An example of api.HTTP_EXAMPLES run against the world's server: what the manual stores."""
        got = self.get(path, auth=how != "no token", form=form)
        return {"status": got["status"], "type": got["type"], "stdout": got["stdout"]}


def utc():
    """Run the world's clock in UTC (examples written anywhere read the same); False where it cannot be set."""
    if not hasattr(time, "tzset"):
        return False
    os.environ["TZ"] = "UTC"
    time.tzset()
    return True


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["--gop"]:
        sys.exit("python tests/api_world.py --gop   writes tests/world_gop.bin, the cameras' video, anew "
                 "(then: python docs/gen_api.py --examples, for the sizes in the manual's examples)")
    made = _encode_gop()
    with open(GOP_FILE, "wb") as out:
        for data, key in made:
            out.write(bytes([1 if key else 0]) + len(data).to_bytes(4, "big") + data)
    print(f"{GOP_FILE}: {len(made)} packets, {sum(len(d) for d, _ in made)} bytes of video")
