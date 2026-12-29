"""clip.py: `sara clip`, a stretch of a camera's memory written to a file as it came (copy), as its key pictures
or as video made small; the control command and the launcher's `clip`."""
import os
import threading
import time
from fractions import Fraction
from types import SimpleNamespace

import av
import pytest

from sara import cams
from sara import clip
from sara import recent
from sara.recent import Recent, LookError
from test_copy import has_encoder
from test_recent import GOP, H, T0, W, camera, which

STEP = 0.04                 # the test camera sends 25 pictures a second


@pytest.fixture(scope="module")
def cam(tmp_path_factory):
    return camera(tmp_path_factory.mktemp("clip"), n=100)


def fill(path, r=None, seconds=60.0, start=T0, every=STEP, first=0, n=None, times=True, pts_shift=None):
    """A Recent handed the file's packets as a camera's (one connection), one every `every` seconds from
    `start`, with the camera's times unless `times` is False.  `pts_shift(i)`: seconds added to packet i's
    times (a camera whose clock steps)."""
    r = r or Recent(seconds, clock=lambda: start + 1000.0)
    with av.open(path) as c:
        vs = c.streams.video[0]
        r.begin(vs)
        pkts = [p for p in c.demux(vs) if p.dts is not None][first:None if n is None else first + n]
        for i, p in enumerate(pkts):
            kw = {}
            if times:
                d = int(round(pts_shift(i) / p.time_base)) if pts_shift else 0
                kw = {"pts": p.pts + d, "dts": p.dts + d, "dur": p.duration, "tb": p.time_base}
            r.add(bytes(p), p.is_keyframe, t=start + i * every, **kw)
    return r


def read(path):
    """What a player gets from the file: codec, size, the packets' times (s) and key flags, the pictures."""
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        pk = [(float(p.pts * v.time_base), p.is_keyframe) for p in c.demux(v) if p.dts is not None]
        c.seek(0)
        frames = [(float(f.pts * f.time_base), which(f.to_ndarray(format="rgb24")) if f.width == W else None,
                   f.width, f.height) for f in c.decode(v)]
        return SimpleNamespace(codec=v.codec_context.name, size=(v.codec_context.width, v.codec_context.height),
                               times=[t for t, _ in pk], keys=[k for _, k in pk], frames=frames,
                               shows=[f[1] for f in frames], seconds=c.duration / 1e6 if c.duration else 0.0,
                               tag=v.codec_context.codec_tag)


def at(i):
    return T0 + i * STEP + 0.001


def seq(a, b):
    """The pictures a to b - 1 as which() reads them (six squares: picture 64 looks like picture 0)."""
    return [i % 64 for i in range(a, b)]


# ---------------------------------------------------------------- --as copy

def test_a_copy_is_the_camera_s_packets_from_the_key_picture_before_the_stretch(cam, tmp_path):
    r = fill(cam)
    path = str(tmp_path / "copy.mp4")
    info = r.clip(path, at(25), at(64))
    f = read(path)
    assert f.codec == "h264" and f.size == (W, H)
    assert f.shows == seq(20, 65)                   # every picture, from the key picture at 20
    assert f.keys[0] and f.keys.count(True) == 5            # a player gets a key picture first
    assert f.times[0] == 0.0 and f.times == pytest.approx([i * STEP for i in range(45)], abs=1e-4)
    assert info["pictures"] == 45 and info["decoded"] == 0 and info["codec"] == "h264"
    assert info["from"] == {"t": round(T0 + 20 * STEP, 3), "time": recent.stamp(T0 + 20 * STEP)}
    assert info["to"]["t"] == round(T0 + 64 * STEP, 3)
    assert info["seconds"] == pytest.approx(45 * STEP, abs=0.01) and info["bytes"] == os.path.getsize(path)
    assert (info["width"], info["height"]) == (W, H) and info["as"] == "copy"
    assert any("no sound" in n for n in info["notes"]) and not os.path.exists(path + ".part")


def test_a_copy_keeps_the_camera_s_times_not_the_arrival(cam, tmp_path):
    """Packets that came in bursts (two at once, then a pause): the file has the camera's even times."""
    r = Recent(60.0)
    with av.open(cam) as c:
        vs = c.streams.video[0]
        r.begin(vs)
        for i, p in enumerate(p for p in c.demux(vs) if p.dts is not None):
            r.add(bytes(p), p.is_keyframe, t=T0 + (i // 2) * 2 * STEP, pts=p.pts, dts=p.dts, tb=p.time_base)
    path = str(tmp_path / "burst.mp4")
    r.clip(path, T0, T0 + 1.5)
    assert read(path).times[:6] == pytest.approx([0, 0.04, 0.08, 0.12, 0.16, 0.2], abs=1e-4)


def test_a_camera_clock_that_steps_back_is_no_hole_in_the_clip(cam, tmp_path):
    """A camera whose timestamps step back two seconds while its pictures come on time (RTCP sender reports
    that do not fit): the clip goes on by the picture's own step, as a recording does."""
    r = fill(cam, pts_shift=lambda i: -2.0 if i >= 50 else 0.0)
    path = str(tmp_path / "step.mp4")
    r.clip(path, T0, at(99))
    t = read(path).times
    assert len(t) == 100 and t[-1] == pytest.approx(99 * STEP, abs=0.01)
    assert all(0.0 < b - a < 0.1 for a, b in zip(t, t[1:]))


def test_packets_without_the_camera_s_times_are_written_at_their_arrival(cam, tmp_path):
    r = fill(cam, times=False, every=0.1)
    path = str(tmp_path / "arrival.mp4")
    r.clip(path, T0, T0 + 1.91)
    f = read(path)
    assert f.shows == seq(0, 20) and f.times[1] == pytest.approx(0.1, abs=1e-3)


@pytest.mark.skipif(not has_encoder("libx265"), reason="this FFmpeg build has no HEVC encoder")
def test_an_hevc_copy_plays_where_a_player_wants_hvc1(tmp_path):
    r = fill(camera(tmp_path, name="hevc.ts", codec="libx265", n=30))
    path = str(tmp_path / "hevc.mp4")
    r.clip(path, T0, None)
    f = read(path)
    assert f.codec == "hevc" and f.tag == "hvc1" and f.shows == list(range(30)) and f.keys[0]


def test_a_copy_can_be_matroska(cam, tmp_path):
    path = str(tmp_path / "copy.mkv")
    fill(cam).clip(path, at(10), at(30))
    assert read(path).shows == seq(10, 31)


# ---------------------------------------------------------------- --as keys, --as video

def test_keys_are_the_key_pictures_each_shown_until_the_next(cam, tmp_path):
    r = fill(cam)
    path = str(tmp_path / "keys.mp4")
    info = r.clip(path, at(5), at(95), as_="keys")
    f = read(path)
    assert f.codec == "h264" and f.size == (W, H) and f.keys[0]
    assert f.shows == [i % 64 for i in (0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 90)]       # the last lasts to the stretch's end
    assert f.times == pytest.approx([i * GOP * STEP for i in range(10)] + [95 * STEP], abs=1e-3)
    assert info["decoded"] == 10 and info["pictures"] == 11 and info["seconds"] == pytest.approx(96 * STEP, abs=0.01)


def test_speed_shortens_a_clip_of_key_pictures(cam, tmp_path):
    path = str(tmp_path / "fast.mp4")
    fill(cam).clip(path, T0, at(90), as_="keys", speed=4)
    f = read(path)
    assert f.times[:3] == pytest.approx([0, 0.1, 0.2], abs=1e-3) and f.times[-1] == pytest.approx(0.9, abs=1e-3)


def test_video_is_every_picture_decoded_at_most_fps_kept_and_scaled(cam, tmp_path):
    r = fill(cam)
    path = str(tmp_path / "video.mp4")
    info = r.clip(path, T0, at(99), as_="video", width=160, fps=5)
    f = read(path)
    assert f.size == (160, 90) and f.keys[0] and info["decoded"] == 100
    assert info["pictures"] == len(f.times) == 20                # 4 s at 5 a second
    assert all(b - a >= 0.2 - 1e-3 for a, b in zip(f.times, f.times[1:]))
    full = str(tmp_path / "full.mp4")
    r.clip(full, T0, at(99), as_="video", fps=25)
    assert read(full).shows == seq(0, 100)                  # each picture where it was: none lost, none twice


def test_a_clip_is_never_wider_than_the_camera_s_pictures(cam, tmp_path):
    path = str(tmp_path / "wide.mp4")
    info = fill(cam).clip(path, T0, at(20), as_="video", width=4000)
    assert (info["width"], info["height"]) == (W, H) and (info["source_width"], info["source_height"]) == (W, H)
    with av.open(path) as c:                    # square pixels, said in the file (it was "N/A" before 12-19)
        assert c.streams.video[0].codec_context.sample_aspect_ratio == Fraction(1, 1)


def test_a_codec_this_build_decodes_only_on_a_gpu_is_named_but_copied(cam, tmp_path, monkeypatch):
    r = fill(cam)
    monkeypatch.setattr(recent, "NO_SOFTWARE", ("h264",))
    with pytest.raises(LookError, match="only through a GPU, and a clip"):
        r.clip(str(tmp_path / "v.mp4"), T0, at(20), as_="video")
    assert r.clip(str(tmp_path / "c.mp4"), T0, at(20))["pictures"] == 21


def test_a_clip_s_decoder_has_frame_threads_where_it_has_more_than_one(cam):
    """PyAV's default is slice threads alone, which a camera that sends one slice a picture gains nothing from."""
    conn = fill(cam)._conn
    from av.codec.context import ThreadType
    assert recent.decoder(conn, 4).thread_type & ThreadType.FRAME
    assert recent.decoder(conn).thread_count == recent.THREADS == 1
    assert 1 <= clip.THREADS <= 4


# ---------------------------------------------------------------- the stretch

def test_a_clip_is_one_connection(cam, tmp_path):
    r = fill(cam, n=40)
    fill(cam, r=r, first=50, n=30, start=T0 + 10.0)              # the camera came back ten seconds later
    path = str(tmp_path / "one.mp4")
    info = r.clip(path, at(15), T0 + 20.0)
    assert read(path).shows == seq(10, 40)
    assert any("connection ended at" in n for n in info["notes"])
    after = r.clip(path, T0 + 10.0, None)
    assert read(path).shows == seq(50, 80) and not any("connection" in n for n in after["notes"])


def test_a_clip_is_fifteen_minutes_at_most(cam, tmp_path, monkeypatch):
    monkeypatch.setattr(clip, "MAX_S", 1.0)
    info = fill(cam).clip(str(tmp_path / "long.mp4"), T0, None)
    assert info["pictures"] == 26 and any("at most" in n for n in info["notes"])


def test_a_stretch_before_memory_begins_where_memory_begins(cam, tmp_path):
    r = fill(cam, seconds=1.0)                                   # held: from the key picture at 80 on
    info = r.clip(str(tmp_path / "early.mp4"), T0, None)
    assert info["from"]["t"] == round(T0 + 80 * STEP, 3) and any("memory begins" in n for n in info["notes"])


def test_a_stretch_memory_does_not_hold_is_refused(cam, tmp_path):
    r = fill(cam, seconds=1.0)
    with pytest.raises(LookError, match="nothing in memory from that time"):
        r.clip(str(tmp_path / "x.mp4"), T0 - 99, T0 - 50)
    with pytest.raises(LookError, match="newest picture came at"):
        r.clip(str(tmp_path / "x.mp4"), T0 + 99, None)
    with pytest.raises(LookError, match="no picture yet"):
        Recent(60).clip(str(tmp_path / "x.mp4"), T0, None)


def test_a_clip_is_written_whole_or_not_at_all(cam, tmp_path, monkeypatch):
    def fail(*a, **kw):
        open(a[1], "wb").write(b"half")
        raise LookError("broken")
    monkeypatch.setattr(clip, "_copy", fail)
    path = str(tmp_path / "half.mp4")
    with pytest.raises(LookError):
        fill(cam).clip(path, T0, None)
    assert not os.path.exists(path) and not os.path.exists(path + ".part")


# ---------------------------------------------------------------- one at a time

def test_one_clip_at_a_time_and_stills_go_on_beside_it(cam, tmp_path, monkeypatch):
    r = fill(cam)
    going, done = threading.Event(), threading.Event()
    real = clip.make

    def slow(*a, **kw):
        going.set()
        done.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(clip, "make", slow)
    first = {}
    th = threading.Thread(target=lambda: first.update(r.clip(str(tmp_path / "a.mp4"), at(10), at(50), as_="keys")))
    th.start()
    try:
        assert going.wait(10)
        with pytest.raises(LookError, match=r"being made \(--as keys from .*\): one at a time"):
            r.clip(str(tmp_path / "b.mp4"), T0, None)
        assert which(pixels(r.look()[0])) == 99 % 64            # a still meanwhile
    finally:
        done.set()
        th.join(10)
    assert first["pictures"] == 5 and r.clip(str(tmp_path / "c.mp4"), T0, at(5))["pictures"] == 6


def pixels(jpeg):
    import io
    with av.open(io.BytesIO(jpeg)) as c:
        return next(c.decode(video=0)).to_ndarray(format="rgb24")


# ---------------------------------------------------------------- a request

def test_a_request_writes_the_clip_and_says_what_it_holds(cam, tmp_path):
    r = fill(cam)
    path = str(tmp_path / "asked.mp4")
    reply = clip.answer(r, {"cmd": "clip", "path": path, "from": at(30), "to": at(60), "as": "video", "width": 160})
    assert reply["ok"] and reply["path"] == path and reply["width"] == 160 and reply["encoder"]
    reply = clip.answer(r, {"cmd": "clip", "path": path, "from": at(30)})
    assert reply["ok"] and reply["as"] == "copy" and reply["pictures"] == 70


def test_a_request_that_cannot_be_answered_says_why(cam, tmp_path):
    r = fill(cam, seconds=1.0)
    path = str(tmp_path / "x.mp4")
    ask = lambda **kw: clip.answer(r, {"cmd": "clip", "path": path, "from": T0, **kw})     # noqa: E731
    said = lambda reply: (reply["error"], reply["message"])                               # noqa: E731
    assert "path" in clip.answer(r, {"cmd": "clip", "from": T0})["message"]
    assert "path" in clip.answer(r, {"cmd": "clip", "path": "x.mp4", "from": T0})["message"]
    assert "from" in clip.answer(r, {"cmd": "clip", "path": path})["message"]
    assert "as is one of" in ask(**{"as": "gif"})["message"]
    assert "width" in ask(**{"as": "keys", "width": 2})["message"]
    assert "speed" in ask(**{"as": "keys", "speed": 0.5})["message"]
    assert "as keys and as video" in ask(width=320)["message"]
    avi = clip.answer(r, {"cmd": "clip", "path": str(tmp_path / "x.avi"), "from": T0})
    assert said(avi)[0] == "bad_parameter" and ".mp4" in said(avi)[1]
    gone = ask(to=T0 + 0.5)
    assert not gone["ok"] and gone["error"] == "not_held" and "nothing in memory" in gone["message"]
    assert gone["held"]["bytes"] > 0
    nowhere = clip.answer(r, {"cmd": "clip", "path": str(tmp_path / "no" / "such.mp4"), "from": T0})
    assert not nowhere["ok"] and nowhere["error"] == "bad_parameter" and "such.mp4" in nowhere["message"]


# ---------------------------------------------------------------- the launcher

def test_the_launcher_s_options_become_the_request():
    from sara import api
    values, bad = api.parse_cli("clip", ["gate", "--from", "-5m", "--as", "video", "--fps", "5", "--width", "320",
                                         "--json", "-o", "x.mp4"], now=T0)
    assert bad is None and cams.clip_request(values) == {"cmd": "clip", "from": T0 - 300, "as": "video", "fps": 5.0,
                                                         "width": 320, "speed": 1}
    assert (values["o"], values["dir"], values["json"]) == ("x.mp4", None, True)
    values, _ = api.parse_cli("clip", ["gate", "--from", "-5m", "--to", "-1m", "--as", "keys", "--speed", "10"], now=T0)
    assert cams.clip_request(values) == {"cmd": "clip", "from": T0 - 300, "to": T0 - 60, "as": "keys", "speed": 10.0,
                                         "width": 640}
    values, _ = api.parse_cli("clip", ["gate", "--from", "-5m"], now=T0)
    assert cams.clip_request(values) == {"cmd": "clip", "from": T0 - 300, "as": "copy"}      # a copy: as it came


@pytest.mark.parametrize("words, said", [
    ([], "needs `--from`"),
    (["--from", "-1m", "--as", "gif"], "`--as` is copy or keys or video, not 'gif'"),
    (["--from", "-1m", "--width", "320"], "`--width` is for `--as keys` and `--as video`"),
    (["--from", "-1m", "--as", "keys", "--fps", "5"], "`--fps` is for `--as video`"),
    (["--from", "-1m", "--as", "video", "--speed", "0"], "`--speed` takes a number from 1 to 1000"),
    (["--from", "-1m", "-o", "x.gif"], ".mp4 or .mkv or .mov"),
    (["--from", "-1m", "-o", "x.mp4", "--dir", "d"], "Give `-o` or `--dir`, not both"),
    (["--from", "-1m", "--loud"], "does not know `--loud`"),
])
def test_the_launcher_refuses_what_a_clip_cannot_be(words, said):
    from sara import api
    values, bad = api.parse_cli("clip", ["gate"] + words, now=T0)
    assert values is None and bad["error"] == "bad_parameter" and said in bad["message"]


def test_the_launcher_waits_longer_for_a_longer_stretch():
    short = cams.clip_wait({"from": T0 - 10}, now=T0)
    long = cams.clip_wait({"from": T0 - 600, "to": T0 - 300}, now=T0)
    assert cams.LOOK_ANSWER_S <= short < long == cams.CLIP_ANSWER_S + cams.CLIP_PER_S * 300
    assert cams.clip_wait({"from": T0 - 99999}, now=T0) == cams.CLIP_ANSWER_S + cams.CLIP_PER_S * 900


def test_clips_go_to_the_cache_on_disk_which_cannot_fill_up(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    if os.name == "nt":
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    monkeypatch.setattr(cams.sys, "platform", "linux" if os.name != "nt" else cams.sys.platform)
    monkeypatch.setattr(cams, "CLIP_FREE_MB", 0)                    # (a small board's /tmp has less than its 1024)
    d, bad = cams.clip_dir()
    cache = os.path.join(str(tmp_path / "cache"), "sara")           # Windows: a folder of its own in the data folder
    assert d == os.path.join(cache, *(["cache"] if os.name == "nt" else []), "clips") and bad is None
    now = time.time()

    def made(name, mb, age):
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.truncate(mb << 20)
        os.utime(p, (now - age, now - age))
        return p
    old = made("old.mp4", 1, cams.CLIPS_KEPT_S + 60)
    a, b, c = made("a.mp4", 3, 300), made("b.mkv", 3, 200), made("c.mp4", 3, 100)
    other = made("notes.txt", 1, cams.CLIPS_KEPT_S + 60)
    monkeypatch.setattr(cams, "CLIPS_MAX_MB", 6)
    cams.clip_dir(now)
    assert [os.path.exists(p) for p in (old, a, b, c, other)] == [False, False, True, True, True]
    monkeypatch.setattr(cams, "CLIP_FREE_MB", 1 << 40)
    d, bad = cams.clip_dir(now)
    assert d is None and bad["error"] == "bad_parameter" and "MB free: no clip is written there" in bad["message"]


def test_the_launcher_says_what_the_clip_holds():
    reply = {"ok": True, "as": "keys", "from": {"t": T0, "time": "2026-12-11 15:40:00.0"},
             "to": {"t": T0 + 300, "time": "2026-12-11 15:45:00.0"}, "seconds": 300.0, "pictures": 151,
             "width": 640, "height": 360, "codec": "h264", "bytes": 3 << 20, "ms": 1200, "path": "/c/x.mp4",
             "notes": ["video only: a clip has no sound yet"]}
    assert cams.clip_line("gate", reply) == (
        "gate  keys  15:40:00.0 to 15:45:00.0  300.0 s  151 pictures  640x360 h264  3.0 MB  1.2 s to make  /c/x.mp4\n"
        "      ! video only: a clip has no sound yet")
    no = {"ok": False, "camera": "gate", "error": "busy", "message": "a clip is made.", "hint": "sara clip gate"}
    assert cams.clip_line("gate", no) == "gate  busy: a clip is made.\n      hint: sara clip gate"


# ---------------------------------------------------------------- end to end

def test_sara_clip_gets_a_file_from_a_running_camera(tmp_path, monkeypatch):
    """sara.py --headless --recent, asked over its control channel as `sara clip` asks."""
    import signal
    import subprocess
    import sys

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    windows = os.name == "nt"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    address = cams.control_address("clipped")
    src = camera(tmp_path, n=100)
    log = tmp_path / "out.log"
    cmd = [sys.executable, "-u", "-m", "sara.camera", "--headless", "--recent", "30s", "-i", src, "-n", "clipped",
           "--snapshot-dir", str(tmp_path / "snap"), "--control", address, "-l", "INFO"]
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if windows else {}
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=root)
    with open(log, "w", encoding="utf-8") as f:
        p = subprocess.Popen(cmd, cwd=tmp_path, env=env, stdout=f, stderr=subprocess.STDOUT, **kw)
    said = lambda: log.read_text(encoding="utf-8", errors="replace")      # noqa: E731
    try:
        path = str(tmp_path / "clip.mp4")
        reply, deadline = None, time.time() + 60
        while time.time() < deadline and p.poll() is None and not (reply and reply.get("ok")):
            time.sleep(0.5)
            reply = cams.control(address, {"cmd": "clip", "path": path, "from": time.time() - 30}, timeout=30)
        assert p.poll() is None, "sara.py exited early:\n" + said()
        assert reply and reply["ok"], f"{reply}\n{said()}"
        f = read(path)
        assert f.codec == "h264" and f.size == (W, H) and f.keys[0] and f.times[0] == 0.0
        assert reply["pictures"] == len(f.shows) and f.shows == [(f.shows[0] + i) % 64 for i in range(len(f.shows))]
        small = cams.control(address, {"cmd": "clip", "path": str(tmp_path / "keys.mp4"), "from": time.time() - 30,
                                       "as": "keys", "width": 160}, timeout=30)
        assert small["ok"] and small["width"] == 160, small
        p.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGINT)
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            assert windows, "sara.py did not quit on SIGINT:\n" + said()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    assert "Traceback" not in said(), said()
