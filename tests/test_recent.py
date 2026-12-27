"""recent.py: a camera's last packets kept in memory, and the stills `sara look` makes of them."""
import io
import logging

import av
import numpy as np
import pytest

from sara import recent
from sara.recent import Recent, LookError
from test_copy import has_encoder

T0 = 1_797_000_000.0        # a moment of December 2026, as time.time() counts
W, H = 320, 180
GOP = 10


def camera(folder, name="cam.ts", codec="libx264", n=60, size=(W, H)):
    """What a camera sends, as a file: MPEG-TS, a key picture every GOP pictures.  Picture i carries i as six
    squares along its top, black or white, which a codec and a JPEG leave as they are."""
    path = str(folder / name)
    with av.open(path, "w", format="mpegts") as c:
        s = c.add_stream(codec, rate=25)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = size[0], size[1], "yuv420p"
        s.codec_context.gop_size = GOP
        s.codec_context.options = {"bf": "0", **({"x265-params": "log-level=error:bframes=0"} if codec == "libx265"
                                                 else {"preset": "ultrafast"})}
        for i in range(n):
            img = np.full((size[1], size[0], 3), 128, np.uint8)
            for b in range(6):
                img[10:50, 10 + b * 50:50 + b * 50] = 255 if i >> b & 1 else 0
            f = av.VideoFrame.from_ndarray(img, format="rgb24").reformat(format="yuv420p")
            f.pts = i
            c.mux(s.encode(f))
        c.mux(s.encode())
    return path


def av1(path, n=40):
    """The same pictures as an AV1 camera's, in Matroska (MPEG-TS does not carry AV1), a key picture every GOP."""
    with av.open(camera(path.parent, name="h264.ts", n=n)) as i, av.open(str(path), "w", format="matroska") as o:
        s = o.add_stream("libsvtav1", rate=25)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = W, H, "yuv420p"
        s.codec_context.options = {"preset": "12", "g": str(GOP), "crf": "30", "svtav1-params": "pred-struct=1"}
        for k, f in enumerate(i.decode(video=0)):
            f = f.reformat(format="yuv420p")
            f.pts, f.time_base, f.pict_type = k, s.codec_context.time_base, 0
            o.mux(s.encode(f))
        o.mux(s.encode())
    return str(path)


def filled(path, seconds=0.0, n=None, start=T0, every=0.1, **kw):
    """A Recent that was handed the file's packets as a camera's, one every `every` seconds from `start`."""
    r = Recent(seconds, clock=lambda: start + 1000.0, **kw)
    with av.open(path) as c:
        vs = c.streams.video[0]
        r.begin(vs)
        pkts = [p for p in c.demux(vs) if p.dts is not None][:n]
        for i, p in enumerate(pkts):
            r.add(bytes(p), p.is_keyframe, t=start + i * every)
    return r


def pixels(jpeg):
    with av.open(io.BytesIO(jpeg)) as c:
        return next(c.decode(video=0)).to_ndarray(format="rgb24")


def which(rgb):
    """The file's picture that these pixels show (the whole picture, in any size)."""
    h, w = rgb.shape[:2]
    return sum(1 << b for b in range(6) if rgb[30 * h // H, (30 + b * 50) * w // W].mean() > 128)


def at(i):
    return T0 + i * 0.1 + 0.01


@pytest.fixture(scope="module")
def cam(tmp_path_factory):
    return camera(tmp_path_factory.mktemp("recent"))


# ---------------------------------------------------------------- what is kept

def test_without_a_time_the_packets_since_the_last_key_picture_are_kept(cam):
    r = filled(cam, n=37)                                   # key pictures at 0, 10, 20, 30
    held = r.held()
    assert len(r._kept) == 7 and held["from"]["t"] == T0 + 3.0 and held["to"]["t"] == T0 + 3.6
    assert held["seconds"] == 0.6 and held["to"]["time"] == recent.stamp(T0 + 3.6)
    jpeg, info = r.look()
    assert which(pixels(jpeg)) == 36 and info["decoded"] == 7
    assert info["stills"] == [{"t": T0 + 3.6, "time": recent.stamp(T0 + 3.6)}]


def test_a_time_is_kept_and_never_less_than_back_to_the_last_key_picture(cam):
    r = filled(cam, seconds=2.0, n=60)
    held = r.held()
    assert r._kept[-1].t - r._kept[0].t == pytest.approx(2.0)
    assert held["to"]["t"] - held["from"]["t"] == pytest.approx(1.9) and held["seconds"] == 1.9   # from its key picture
    slow = filled(cam, seconds=0.5, n=20, every=1.0)       # a key picture every 10 s, half a second asked for
    assert len(slow._kept) == 10 and which(pixels(slow.look()[0])) == 19


def test_the_memory_a_camera_may_take_is_limited_whatever_the_time(cam, caplog):
    with caplog.at_level(logging.INFO):
        r = filled(cam, seconds=3600.0, max_bytes=20_000)
    held = r.held()
    assert held["bytes"] <= 20_000 < held["bytes"] + 20_000 and len(r._kept) < 60
    said = [m for m in caplog.messages if "--recent" in m]
    assert len(said) == 1 and "SARA_RECENT_MB" in said[0]   # said once, not for every packet
    assert which(pixels(r.look()[0])) == 59                 # the newest is still there


def test_megabytes_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("SARA_RECENT_MB", "64")
    assert Recent(60).max_bytes == 64 << 20 and Recent().max_bytes == recent.KEPT_BYTES
    monkeypatch.setenv("SARA_RECENT_MB", "many")
    assert Recent(60).max_bytes == recent.RECENT_MB << 20


def test_a_clock_that_is_set_back_does_not_reorder_what_is_kept(cam):
    r = filled(cam, seconds=60.0, n=20)
    r.add(b"x", False, t=T0 - 500.0)
    assert r.held()["to"]["t"] == T0 + 1.9


def test_pictures_that_are_not_compressed_are_not_kept(tmp_path):
    path = str(tmp_path / "raw.nut")
    with av.open(path, "w") as c:
        s = c.add_stream("rawvideo", rate=5)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = 64, 48, "yuv420p"
        for i in range(3):
            f = av.VideoFrame.from_ndarray(np.zeros((48, 64, 3), np.uint8), format="rgb24").reformat(format="yuv420p")
            f.pts = i
            c.mux(s.encode(f))
        c.mux(s.encode())
    r = filled(path, seconds=60.0)
    assert len(r._kept) == 0 and r.held() == {"from": None, "to": None, "seconds": 0.0, "bytes": 0}
    with pytest.raises(LookError, match="no picture yet"):
        r.look()


# ---------------------------------------------------------------- one still

def test_a_still_is_the_picture_the_camera_showed_at_that_moment(cam):
    r = filled(cam, seconds=60.0)
    for i, decoded in ((0, 1), (7, 8), (10, 1), (34, 5), (59, 10)):
        jpeg, info = r.look(at=at(i))
        assert which(pixels(jpeg)) == i and info["decoded"] == decoded, i
        assert info["stills"][0]["t"] == pytest.approx(T0 + i * 0.1)
        assert (info["width"], info["height"], info["columns"]) == (W, H, 1)
        assert (info["source_width"], info["source_height"], info["region"]) == (W, H, "0,0,1,1")
    assert which(pixels(r.look(at=T0 + 100.0)[0])) == 59    # past the newest: the newest
    assert r.look()[1]["age_seconds"] == pytest.approx(1000.0 - 5.9, abs=0.1)


def test_a_still_is_never_larger_than_the_camera_s_picture(cam):
    r = filled(cam)
    assert pixels(r.look(width=1280)[0]).shape == (H, W, 3)
    assert pixels(r.look(width=160)[0]).shape == (90, 160, 3)
    assert pixels(r.look(width=101)[0]).shape == (56, 100, 3)     # even, for the JPEG's colour planes


def test_a_region_is_cut_out_of_the_camera_s_own_pixels(tmp_path):
    """--zoom: the still is the region in the camera's pixels, not a part of a picture made smaller first."""
    path = str(tmp_path / "quarters.ts")
    with av.open(path, "w", format="mpegts") as c:
        s = c.add_stream("libx264", rate=25)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = 640, 360, "yuv420p"
        s.codec_context.options = {"bf": "0", "preset": "ultrafast", "crf": "10"}
        img = np.zeros((360, 640, 3), np.uint8)
        img[:180, :320], img[:180, 320:], img[180:, :320], img[180:, 320:] = 40, 100, 160, 220
        for i in range(3):
            f = av.VideoFrame.from_ndarray(img, format="rgb24").reformat(format="yuv420p")
            f.pts = i
            c.mux(s.encode(f))
        c.mux(s.encode())
    r = filled(path)
    for zoom, level in (((0.0, 0.0, 0.5, 0.5), 40), ((0.5, 0.0, 0.5, 0.5), 100), ((0.0, 0.5, 0.5, 0.5), 160),
                        ((0.5, 0.5, 0.5, 0.5), 220)):
        jpeg, info = r.look(zoom=zoom)
        rgb = pixels(jpeg)
        assert rgb.shape == (180, 320, 3) and abs(float(rgb.mean()) - level) < 3, zoom
        assert info["region"] == f"{zoom[0]:g},{zoom[1]:g},0.5,0.5"
        assert (info["source_width"], info["source_height"]) == (640, 360)
    jpeg, info = r.look(zoom=(0.25, 0.25, 0.5, 0.5), width=160)     # across all four, made smaller
    rgb = pixels(jpeg)
    assert rgb.shape == (90, 160, 3)
    assert [round(float(rgb[y, x].mean()) / 20) * 20 for y, x in ((20, 40), (20, 120), (70, 40), (70, 120))] == [40, 100, 160, 220]
    assert recent.region_of((0.99, 0.99, 0.5, 0.5), 640, 360) == (634, 356, 6, 4)       # inside the picture
    assert recent.region_of(None, 640, 360) == (0, 0, 640, 360)


def test_a_picture_of_an_odd_width_keeps_its_right_edge(tmp_path):
    """A still in the camera's own size goes the way a window's picture goes (dispframe.rgba_lines): FFmpeg's
    routine for it writes eight pixels at a time and left the last columns of such a width unwritten."""
    path = camera(tmp_path, name="odd.ts", n=3, size=(324, 180))
    rgb = pixels(filled(path).look(width=324)[0])
    assert rgb.shape == (180, 324, 3)
    assert abs(int(rgb[90, 323].mean()) - 128) < 6 and abs(int(rgb[90, 300].mean()) - 128) < 6


# ---------------------------------------------------------------- a sheet

def test_a_sheet_shows_the_stills_row_by_row_each_with_its_time(cam):
    r = filled(cam, seconds=60.0)
    jpeg, info = r.look(start=at(31), end=at(36), tiles=6, width=3 * W)
    rgb = pixels(jpeg)
    assert rgb.shape == (2 * H, 3 * W, 3) and info["columns"] == 3
    assert (info["width"], info["height"]) == (3 * W, 2 * H)
    shown = [which(rgb[y:y + H, x:x + W]) for y in (0, H) for x in (0, W, 2 * W)]
    assert shown == [31, 32, 33, 34, 35, 36]
    assert [p["t"] for p in info["stills"]] == pytest.approx([T0 + i * 0.1 for i in range(31, 37)])
    assert info["decoded"] == 7                             # from the key picture at 30 on, once
    corner = rgb[H - 9:H, 0:60]                             # the first still's time: white on black
    assert (corner < 40).mean() > 0.5 and (corner > 200).mean() > 0.1
    assert rgb[60:160, 100:200].std() < 3                   # and nothing written anywhere else


def test_stills_that_are_far_apart_are_key_pictures(cam):
    """A sheet over a long stretch is an overview: a still for every key picture nearest to its moment costs
    one picture to decode, and its time says which it is."""
    r = filled(cam, seconds=60.0)
    jpeg, info = r.look(start=T0, end=at(59), tiles=3, width=3 * W)       # 2.95 s apart, key pictures 1 s apart
    rgb = pixels(jpeg)
    assert [which(rgb[0:H, x:x + W]) for x in (0, W, 2 * W)] == [0, 30, 50]
    assert info["decoded"] == 3 and info["columns"] == 3


def test_moments_that_show_the_same_picture_make_one_still(cam):
    r = filled(cam, seconds=60.0, n=11)
    r.add(b"", False, t=T0 + 30.0)                          # nothing came for half a minute
    jpeg, info = r.look(start=T0 + 12.0, end=T0 + 14.0, tiles=4)
    assert len(info["stills"]) == 1 and which(pixels(jpeg)) == 10


def test_a_long_stretch_between_key_pictures_is_not_decoded_whole(cam, monkeypatch):
    monkeypatch.setattr(recent, "MAX_DECODED", 5)
    r = filled(cam, seconds=60.0)
    jpeg, info = r.look(at=at(48))
    assert which(pixels(jpeg)) == 50 and info["decoded"] == 1 and "key picture" in info["notes"][0]


# ---------------------------------------------------------------- what is not there

def test_a_moment_before_what_is_held_is_answered_with_what_is_held(cam):
    r = filled(cam, seconds=3.0)                            # holds 2.9 to 5.9: from the key picture at 3.0 on
    with pytest.raises(LookError) as e:
        r.look(at=T0 - 60.0)
    assert "nothing in memory from that time" in str(e.value) and "a longer --recent, its owner's option, keeps more" in str(e.value)
    assert which(pixels(r.look(at=T0 + 2.5)[0])) == 30      # within a second of it: the oldest picture
    with pytest.raises(LookError, match="nothing in memory"):
        r.look(start=T0 - 60.0, end=T0 - 30.0)
    jpeg, info = r.look(start=T0 - 60.0, tiles=2, width=2 * W)
    assert "memory begins at" in info["notes"][0] and info["stills"][0]["t"] == pytest.approx(T0 + 3.0)
    assert "keeps more with --recent" in str(pytest.raises(LookError, filled(cam, n=37).look, at=T0).value)


def test_nothing_can_be_shown_before_the_first_key_picture(cam):
    r = Recent(60.0)
    with pytest.raises(LookError, match="no picture yet"):
        r.look()
    with av.open(cam) as c:
        vs = c.streams.video[0]
        r.begin(vs)
        pkts = [p for p in c.demux(vs) if p.dts is not None]
        for i, p in enumerate(pkts[3:9]):                   # a connection begins between two key pictures
            r.add(bytes(p), p.is_keyframe, t=T0 + i * 0.1)
        with pytest.raises(LookError, match="no key picture in memory yet"):
            r.look()
        for i, p in enumerate(pkts[9:13]):
            r.add(bytes(p), p.is_keyframe, t=T0 + 1 + i * 0.1)
    assert which(pixels(r.look(at=T0 + 0.3)[0])) == 10      # what came before it shows as the key picture


def test_what_a_new_connection_sends_before_its_key_picture_shows_the_picture_before(cam):
    """A camera comes back between two key pictures: the still of that moment is the last picture of the
    connection before, and the first one after the new connection's key picture is its own."""
    r = filled(cam, seconds=60.0, n=17)
    with av.open(cam) as c:
        vs = c.streams.video[0]
        r.begin(vs)                                         # a new connection
        pkts = [p for p in c.demux(vs) if p.dts is not None]
        for i, p in enumerate(pkts[45:55]):
            r.add(bytes(p), p.is_keyframe, t=T0 + 10.0 + i * 0.1)
    assert which(pixels(r.look(at=T0 + 10.25)[0])) == 16
    assert which(pixels(r.look()[0])) == 54


@pytest.mark.skipif(not has_encoder("libx265"), reason="this FFmpeg build has no HEVC encoder")
def test_an_hevc_camera_s_stills(tmp_path):
    r = filled(camera(tmp_path, name="hevc.ts", codec="libx265", n=25), seconds=60.0)
    assert [which(pixels(r.look(at=at(i))[0])) for i in (4, 10, 23)] == [4, 10, 23]


def test_a_codec_this_build_decodes_only_on_a_gpu_is_named(cam, monkeypatch):
    r = filled(cam)
    monkeypatch.setattr(recent, "NO_SOFTWARE", ("h264",))
    with pytest.raises(LookError, match="only through a GPU"):
        r.look()


# ---------------------------------------------------------------- the pieces

def test_the_font_writes_a_time_into_the_corner():
    rgb = np.full((90, 160, 3), 128, np.uint8)
    recent.label(rgb, "12:34:56.7")
    box = rgb[81:90, 0:61]
    assert set(np.unique(box)) == {0, 255}
    one = box[1:8, 1:6, 0] // 255                           # the glyph of "1"
    assert ["".join(map(str, row)) for row in one] == list(recent._FONT["1"])
    assert (rgb[:81] == 128).all() and (rgb[81:, 61:] == 128).all()
    small = np.full((8, 20, 3), 128, np.uint8)
    recent.label(small, "12:34:56.7")                       # no room: nothing is written
    assert (small == 128).all()
    big = np.full((360, 640, 3), 128, np.uint8)
    recent.label(big, "12:34:56")
    assert (big[360 - 36:, 0:(8 * 6 + 1) * 4] != 128).any() and (big[:360 - 36] == 128).all()


def test_times_are_this_computer_s_clock():
    import time
    t = time.mktime((2026, 12, 12, 2, 13, 20, 0, 0, -1))
    assert recent.clock_text(t + 0.46) == "02:13:20.4" and recent.clock_text(t + 0.96, tenths=False) == "02:13:20"
    assert recent.clock_text(t + 0.999) == "02:13:20.9" and recent.stamp(t + 59.95) == "2026-12-12 02:14:19.9"


def test_a_jpeg_is_a_jpeg():
    rgb = np.zeros((90, 160, 3), np.uint8)
    rgb[:, 80:] = (200, 40, 40)
    data = recent.jpeg(rgb)
    assert data[:3] == b"\xff\xd8\xff" and data[-2:] == b"\xff\xd9"
    back = pixels(data)
    assert back.shape == (90, 160, 3) and abs(int(back[45, 120, 0]) - 200) < 8 and back[45, 40].max() < 8


# ---------------------------------------------------------------- a request

def test_a_request_writes_the_file_and_says_what_it_shows(cam, tmp_path):
    r = filled(cam, seconds=60.0)
    path = str(tmp_path / "still.jpg")
    reply = recent.answer(r, {"cmd": "look", "path": path, "at": at(25), "zoom": "0,0,0.5,0.5", "width": 100})
    assert reply["ok"] and reply["path"] == path and reply["bytes"] == len(open(path, "rb").read())
    assert (reply["width"], reply["height"]) == (100, 56) and reply["region"] == "0,0,0.5,0.5"
    assert recent.answer(r, {"cmd": "look", "path": path, "at": at(25)})["ok"]
    assert which(pixels(open(path, "rb").read())) == 25 and not (tmp_path / "still.jpg.part").exists()
    sheet = recent.answer(r, {"cmd": "look", "path": path, "from": at(20), "to": at(25)})
    assert sheet["ok"] and len(sheet["stills"]) == recent.TILES and sheet["columns"] == 3


def test_a_request_that_cannot_be_answered_says_why(cam, tmp_path):
    r = filled(cam, seconds=60.0)
    path = str(tmp_path / "still.jpg")
    ask = lambda **kw: recent.answer(r, {"cmd": "look", "path": path, **kw})      # noqa: E731
    assert "path" in recent.answer(r, {"cmd": "look"})["message"]
    assert "path" in recent.answer(r, {"cmd": "look", "path": "still.jpg"})["message"]     # a path of its own folder
    assert "zoom is rx,ry,rw,rh" in ask(zoom="1,2,3")["message"] and "zoom" in ask(zoom=[0, 0, 2, 2])["message"]
    assert "width" in ask(width=4)["message"] and "width" in ask(width="wide")["message"]
    assert "times in seconds" in ask(at="noon")["message"]
    assert {ask(width=4)["error"], ask(at="noon")["error"]} == {"bad_parameter"}
    early = ask(at=T0 - 99.0)
    assert not early["ok"] and early["error"] == "not_held" and "nothing in memory" in early["message"]
    assert early["held"]["from"]["t"] == T0
    gone = recent.answer(r, {"cmd": "look", "path": str(tmp_path / "no" / "such" / "still.jpg")})
    assert not gone["ok"] and "cannot write" in gone["message"]


# ---------------------------------------------------------------- the decoder's thread

@pytest.fixture(scope="module")
def app():
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication([])


def a_worker(tmp_path, **kw):
    from sara.videoworker import VideoWorker
    return VideoWorker(str(tmp_path / "none.ts"), 30, False, None, True, None, **kw)


def test_the_worker_keeps_what_it_is_asked_to(app, tmp_path):
    assert a_worker(tmp_path).recent.seconds == 0.0 and a_worker(tmp_path, recent=300).recent.seconds == 300.0


def test_a_camera_that_only_keeps_its_packets_is_not_decoded(app, cam, tmp_path, caplog):
    """--headless --recent with neither -r nor -t: nothing takes the pictures until a still is asked for, and
    that is made of the packets.  One connection over the file: every packet is kept, none decoded."""
    w = a_worker(tmp_path, recent=60)
    w.kept_only = True
    opened = []
    from sara import videoworker
    real = videoworker._VideoDecode.open
    videoworker._VideoDecode.open = lambda self: (opened.append(1), real(self))[1]
    try:
        with caplog.at_level(logging.INFO), av.open(cam) as c:
            w._stream_loop(c, "file")
    finally:
        videoworker._VideoDecode.open = real
    assert not opened and w._session_frames == 60 and w.size() == (W, H)
    assert any("First packet (h264 320x180) not decoded: its packets are kept for `sara look`" in m for m in caplog.messages)
    assert len(w.recent._kept) == 60
    assert which(pixels(w.recent.look()[0])) == 59


def test_without_that_a_headless_camera_is_decoded_as_ever(app, cam, tmp_path, caplog):
    w = a_worker(tmp_path, recent=60)                       # --headless --recent -r: the recorder takes pictures
    with caplog.at_level(logging.INFO), av.open(cam) as c:
        w._stream_loop(c, "file")
    assert any("First frame (h264, SW)" in m for m in caplog.messages) and len(w.recent._kept) == 60


def test_core_says_when_nothing_takes_a_camera_s_pictures(app, tmp_path, monkeypatch):
    from sara import saracore
    made = []

    class Worker:
        def __init__(self, *a, **kw):
            made.append(self)
            self.recent_s = kw.get("recent")
            for name in ("img_sig", "stat_sig", "sz_sig", "exit_sig"):
                setattr(self, name, type("S", (), {"connect": lambda self, f: None})())
        def get_queues(self): return None, None, None, None

    stub = lambda *a, **kw: type("P", (), {"stat_sig": type("S", (), {"connect": lambda self, f: None})(),      # noqa: E731
                                           "set_dir": lambda self, d: None, "set_interval": lambda self, i: None})()
    for name in ("AudioPlayer", "AVRecorder", "AVStreamer"):
        monkeypatch.setattr(saracore, name, stub)
    monkeypatch.setattr(saracore, "VideoWorker", Worker)
    monkeypatch.setattr(saracore, "KeepAwake", lambda name: None)

    def core(headless, recent, record=False, target=None):
        saracore.SaraCore("rtsp://10.0.0.9/s", 30, False, None, headless, record, None, False, "cam", str(tmp_path),
                          str(tmp_path), None, None, target, recent=recent)
        return made[-1].kept_only, made[-1].recent_s

    assert core(True, 300) == (True, 300)
    assert core(True, 0) == (False, 0)                      # plain --headless decodes, as it always did
    assert core(False, 300) == (False, 300)                 # a window shows the pictures
    assert core(True, 300, record=True) == (False, 300) and core(True, 300, target="rtmp://x/y") == (False, 300)


def test_trouble_with_that_memory_is_not_the_camera_s(app, cam, tmp_path, caplog):
    w = a_worker(tmp_path, recent=60)
    w.recent.take = lambda packet: 1 / 0
    with caplog.at_level(logging.INFO), av.open(cam) as c:
        w._stream_loop(c, "file")
    said = [m for m in caplog.messages if "no longer kept in memory" in m]
    assert len(said) == 1 and "ZeroDivisionError" in said[0] and w.recent is None
    assert w._session_frames == 60                          # every picture was decoded all the same


# ---------------------------------------------------------------- end to end

def test_sara_look_gets_a_still_from_a_running_camera(tmp_path, monkeypatch):
    """sara.py --headless --recent, asked over its control channel as `sara look` asks: the camera is not
    decoded, and the still is one of its pictures."""
    import os
    import signal
    import subprocess
    import sys
    import time
    from sara import cams

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    windows = os.name == "nt"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    address = cams.control_address("looked")
    src = camera(tmp_path, n=60)
    log = tmp_path / "out.log"
    cmd = [sys.executable, "-u", "-m", "sara.camera", "--headless", "--recent", "30s", "-i", src, "-n", "looked",
           "--snapshot-dir", str(tmp_path / "snap"), "--control", address, "-l", "INFO"]
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if windows else {}
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=root)
    with open(log, "w", encoding="utf-8") as f:
        p = subprocess.Popen(cmd, cwd=tmp_path, env=env, stdout=f, stderr=subprocess.STDOUT, **kw)
    said = lambda: log.read_text(encoding="utf-8", errors="replace")      # noqa: E731
    try:
        path = str(tmp_path / "still.jpg")
        reply, deadline = None, time.time() + 60
        while time.time() < deadline and p.poll() is None and not (reply and reply.get("ok")):
            time.sleep(0.5)
            reply = cams.control(address, {"cmd": "look", "path": path}, timeout=30)
        assert p.poll() is None, "sara.py exited early:\n" + said()
        assert reply and reply["ok"], f"{reply}\n{said()}"
        assert (reply["width"], reply["height"]) == (W, H) and 0 <= which(pixels(open(path, "rb").read())) < 60
        sheet = cams.control(address, {"cmd": "look", "path": path, "from": time.time() - 30, "tiles": 4}, timeout=30)
        assert sheet["ok"] and 1 <= len(sheet["stills"]) <= 4, sheet
        status = cams.control(address, {"cmd": "status"})
        assert status["recent_seconds"] == 30 and status["held"]["bytes"] > 0 and status["video"] == f"{W}x{H}"
        p.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGINT)
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            assert windows, "sara.py did not quit on SIGINT:\n" + said()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    out = said()
    assert "not decoded: its packets are kept for `sara look`" in out and "First frame" not in out, out
    assert "Traceback" not in out, out
