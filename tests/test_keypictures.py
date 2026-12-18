"""keypictures.py: motion by pictures, each key picture made small and compared with the one before.  Pictures made
up here (a still scene, a block that moves, the light, a sensor's noise); no camera."""
import io
import os
import threading
import time
from fractions import Fraction

import av
import numpy as np
import pytest

from sara import activity
from sara import api
from sara import keypictures as kp

H, W = 360, 640
_yy, _xx = np.mgrid[0:H, 0:W]
SCENE = (100 + 60 * np.sin(_xx / 30.0) * np.cos(_yy / 23.0) + 40 * ((_xx // 80 + _yy // 60) % 2)).clip(0, 255)
BLOCK = 34                                      # pixels: smaller than a cell (40 x 40 of this picture)


def picture(grey):
    rgb = np.repeat(np.clip(grey, 0, 255).astype(np.uint8)[:, :, None], 3, axis=2)
    return av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuv420p")


def with_block(scene, x, y=180, v=235.0):
    s = scene.copy()
    s[y:y + BLOCK, x:x + BLOCK] = v
    return s


def grain(scene, sd, seed):
    return scene + np.random.default_rng(seed).normal(0, sd, scene.shape)


def small(grey):
    return kp.small(picture(grey))


def inside(region, x, y, w=BLOCK, h=BLOCK):
    rx, ry, rw, rh = region
    return rx * W <= x and x + w <= (rx + rw) * W and ry * H <= y and y + h <= (ry + rh) * H


# ---------------------------------------------------------------- the comparison

def test_a_block_that_moved_is_found_where_it_was_and_where_it_is():
    before = small(grain(with_block(SCENE, 100), 3, 1))
    cells, region = kp.compare(before, small(grain(with_block(SCENE, 400), 3, 2)))
    assert kp.active(cells) and inside(region, 100, 180) and inside(region, 400, 180)
    assert region[2] * W < 420 and region[3] < 0.3              # and not much more than that


def test_the_same_scene_with_a_sensor_s_grain_is_no_change():
    for sd in (3, 12, 25):
        assert kp.compare(small(grain(SCENE, sd, 1)), small(grain(SCENE, sd, 2))) == (0, None)


@pytest.mark.parametrize("light", [
    lambda s: s + 30,                                   # brighter
    lambda s: s * 1.3,                                  # more exposure (and clipped where it is bright)
    lambda s: 255 * (s / 255) ** 0.6,                   # another curve
    lambda s: s + 120,                                  # much brighter: half the picture clipped
    lambda s: 255 * (s / 255) ** 1.5 * 0.5 + 20,        # night: dark, flat
    lambda s: (s - 40) * 0.6,                           # dusk
], ids=["brighter", "exposure", "curve", "clipped", "night", "dusk"])
def test_a_change_of_the_whole_picture_s_light_is_no_motion(light):
    cells, _ = kp.compare(small(grain(SCENE, 3, 1)), small(grain(light(SCENE), 3, 2)))
    assert not kp.active(cells) or cells == 0


def test_a_block_is_found_while_the_light_changes_slowly():
    """Dawn: every key picture a little brighter than the one before, and something moves."""
    before = small(grain(with_block(SCENE, 100) * 0.8, 3, 1))
    cells, region = kp.compare(before, small(grain(with_block(SCENE, 400) * 0.83, 3, 2)))
    assert kp.active(cells) and inside(region, 400, 180)


def date_drawn_into(scene):
    """A dark scene with the camera's date drawn into it: a few pixels far brighter than everything else, and of
    many levels (letters and scene mixed where the picture is made small), so that no band of them has 4 pixels."""
    out = scene.copy()
    for i in range(12):
        out[20:30, 420 + 10 * i:430 + 10 * i] = 110 + 12 * i
    return out


@pytest.mark.parametrize("light", [1.0, 0.99, 0.97, 1.03, 0.9], ids=["none", "-1 %", "-3 %", "+3 %", "-10 %"])
def test_a_few_bright_pixels_in_a_dark_picture_are_no_motion_while_the_light_changes(light):
    """A gate camera at dusk, December 2026: the date the camera draws into its picture is brighter than all the
    rest of a picture that grows dark, and the cells under it changed at one key picture in five.  The tone curve
    knows nothing of levels that only a few pixels have; beyond its last level it goes on as it ended."""
    dark = SCENE * 0.4                                  # levels up to 80
    before, now = small(grain(date_drawn_into(dark), 2, 1)), small(grain(date_drawn_into(dark * light), 2, 2))
    assert kp.compare(before, now)[0] == 0


def test_a_few_dark_pixels_in_a_bright_picture_are_no_motion_while_the_light_changes():
    bright = 150 + SCENE * 0.4

    def drawn(scene):
        out = scene.copy()
        for i in range(12):
            out[20:30, 420 + 10 * i:430 + 10 * i] = 8 + 10 * i
        return out
    before, now = small(grain(drawn(bright), 2, 1)), small(grain(drawn(bright * 0.97), 2, 2))
    assert kp.compare(before, now)[0] == 0


def test_a_bright_thing_is_found_in_a_dark_picture_whose_date_is_brighter_still():
    dark = date_drawn_into(SCENE * 0.4)
    cells, region = kp.compare(small(grain(dark, 2, 1)), small(grain(with_block(dark * 0.97, 400, v=200.0), 2, 2)))
    assert kp.active(cells) and inside(region, 400, 180)


def test_more_than_half_the_cells_changed_is_not_active():
    other = 255 - SCENE[::-1, ::-1] * 0.7 + 60 * np.sin(_yy / 7.0)      # the camera turned to something else
    cells, _ = kp.compare(small(SCENE), small(other))
    assert not kp.active(cells)     # (more than half, or none: every cell changed so much that none stands out)


def test_a_lamp_that_lights_a_corner_is_said_as_motion_there():
    """What the rule cannot tell: the light of one lamp is a local change (the manual says so)."""
    lit = SCENE + np.where((_xx < 160) & (_yy < 120), 70, 0)
    cells, region = kp.compare(small(SCENE), small(lit))
    assert kp.active(cells) and region[0] == 0 and region[1] == 0


def test_the_cell_level_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("SARA_MOTION_CELL_LEVEL", "200")
    assert kp.compare(small(with_block(SCENE, 100)), small(with_block(SCENE, 400))) == (0, None)
    monkeypatch.setenv("SARA_MOTION_CELL_LEVEL", "much")
    assert kp.cell_level() == api.PICTURE_CELL_LEVEL


def test_off_with_the_environment(monkeypatch):
    monkeypatch.setenv(api.PICTURES_ENV, "0")
    assert not kp.enabled()
    monkeypatch.setenv(api.PICTURES_ENV, "1")
    assert kp.enabled()


# ---------------------------------------------------------------- a camera's stream

FPS, GOP = 10, 20


def stream(seconds, block_at):
    """H.264 of the scene at 10 a second, a key picture every 2 s: [(bytes, key)]; block_at(i) -> x of the block."""
    out = []
    with av.open(io.BytesIO(), "w", format="h264") as c:
        s = c.add_stream("libx264", rate=FPS)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = W, H, "yuv420p"
        s.codec_context.gop_size = GOP
        s.codec_context.options = {"bf": "0", "preset": "ultrafast", "threads": "1", "sc_threshold": "0",
                                   "keyint_min": str(GOP)}
        for i in range(seconds * FPS):
            f = picture(grain(with_block(SCENE, block_at(i)), 2, i))
            f.pts = i
            out += [(bytes(p), p.is_keyframe) for p in s.encode(f)]
        out += [(bytes(p), p.is_keyframe) for p in s.encode()]
    return out, b"".join(p for p, _ in out)


def conn_of(data):
    from sara.recent import _Conn
    with av.open(io.BytesIO(data), format="h264") as c:
        return _Conn(c.streams.video[0])


def wait_idle(k, timeout=10.0):
    end = time.monotonic() + timeout
    while (k._busy or k._item is not None) and time.monotonic() < end:
        time.sleep(0.002)


def test_a_moving_block_at_its_camera_is_an_event_whose_region_shows_it_in_a_still():
    """The whole way an agent goes: `events` gives a motion event found by pictures with a region, and `look --zoom
    REGION --at FROM` shows the block (the still is decoded here and the block's bright pixels counted)."""
    from sara.recent import Recent
    t0 = 1_797_000_000.0

    def block_at(i):                                    # still at x=60, moves 30-34 s to x=480, stays
        s = i / FPS
        return 60 if s < 30 else 480 if s >= 34 else int(60 + (s - 30) * 105)
    packets, data = stream(60, block_at)
    conn = conn_of(data)
    clock = [t0]
    act = activity.Activity(None, clock=lambda: clock[0])
    rec = Recent(120.0, clock=lambda: clock[0])
    with av.open(io.BytesIO(data), format="h264") as c:
        rec.begin(c.streams.video[0])
    k = kp.KeyPictures(act.pictures)
    try:
        for i, (pkt, key) in enumerate(packets):
            t = clock[0] = t0 + i / FPS + 0.01
            rec.add(pkt, key, t=t, pts=i, dts=i, dur=1, tb=Fraction(1, FPS))
            act.video(len(pkt), key, t)
            if key:
                k.packet(pkt, conn, t)
                wait_idle(k)
        assert k.counts()["compared"] == 29 and k.skipped == 0
    finally:
        k.close()
    motion = act.events(kinds=["motion"], ends=True)
    assert len(motion) == 1 and motion[0]["state"] == "end"
    ev = motion[0]
    assert ev["found_by"] in ("pictures", "both") and ev["key_pictures"] >= 1
    assert 30 <= ev["from"]["t"] - t0 <= 34.1
    region = tuple(float(v) for v in ev["region"].split(","))
    assert ev["region_at"]["t"] >= ev["from"]["t"]
    x_then = block_at(round((ev["region_at"]["t"] - t0 - 0.01) * FPS))
    assert inside(region, x_then, 180)                  # where it was at that moment
    assert region[2] <= 0.6                             # not the whole way it went
    jpeg, shown = rec.look(at=ev["region_at"]["t"], zoom=region)
    with av.open(io.BytesIO(jpeg)) as c:
        still = next(c.decode(video=0)).to_ndarray(format="rgb24")
    # the block's pixels in the camera's picture, as many as the zoom keeps of them
    sx, sy = still.shape[1] / (region[2] * W), still.shape[0] / (region[3] * H)
    bright = (still.mean(axis=2) > 220).sum() / (sx * sy)
    assert bright >= 0.8 * BLOCK * BLOCK
    assert shown["region"] == ev["region"] or shown["region"] == api.region_text(region)


def test_a_key_picture_that_comes_while_the_last_is_made_is_skipped_and_counted():
    """The camera's thread never waits: one key picture at a time, the others skipped."""
    packets, data = stream(6, lambda i: 60)
    keys = [p for p, key in packets if key]
    conn = conn_of(data)
    gate = threading.Event()
    seen = []
    k = kp.KeyPictures(lambda t, cells, region: (seen.append(t), gate.wait(5)))
    try:
        k.packet(keys[0], conn, 1.0)                    # the first of the connection: nothing to compare with
        wait_idle(k)
        k.packet(keys[1], conn, 2.0)                    # compared: its verdict waits at the gate
        time.sleep(0.2)
        t0 = time.perf_counter()
        k.packet(keys[2], conn, 3.0)                    # comes while the last is still busy
        assert time.perf_counter() - t0 < 0.05 and k.skipped == 1
        gate.set()
        wait_idle(k)
        assert seen == [2.0] and k.compared == 1
    finally:
        gate.set()
        k.close()


def test_a_new_connection_compares_from_its_second_key_picture_on():
    packets, data = stream(6, lambda i: 60)
    keys = [p for p, key in packets if key]
    seen = []
    a, b = conn_of(data), conn_of(data)
    k = kp.KeyPictures(lambda t, cells, region: seen.append((t, cells)))
    try:
        for t, p, conn in [(1.0, keys[0], a), (2.0, keys[1], a), (3.0, keys[2], b), (4.0, keys[1], b)]:
            k.packet(p, conn, t)
            wait_idle(k)
    finally:
        k.close()
    assert seen == [(2.0, 0), (4.0, 0)]


def test_a_decoded_picture_is_used_and_one_that_cannot_be_read_falls_back_to_its_packet():
    packets, data = stream(6, lambda i: 60 if i < 15 else 400)
    keys = [p for p, key in packets if key]
    conn = conn_of(data)
    pictures = []
    with av.open(io.BytesIO(data), format="h264") as c:
        pictures = list(c.decode(video=0))[::GOP]      # (the key pictures)
    seen = []
    k = kp.KeyPictures(lambda t, cells, region: seen.append((t, cells)))

    class Unreadable:                                   # a picture in a device's memory
        def reformat(self, **kw):
            raise ValueError("not in memory")
    try:
        k.frame(pictures[0], keys[0], conn, 1.0)
        wait_idle(k)
        k.frame(pictures[1], keys[1], conn, 2.0)
        wait_idle(k)
        assert k.decoders == 0 and k.frames_ok          # no decoder of its own was needed
        k.frame(Unreadable(), keys[2], conn, 3.0)
        wait_idle(k)
        assert not k.frames_ok and k.decoders == 1
    finally:
        k.close()
    assert [t for t, _ in seen] == [2.0, 3.0]


def test_a_codec_without_a_decoder_on_the_cpu_is_not_compared(caplog):
    class Conn:
        codec, width, height, extradata, cam = "av1", 640, 360, b"", None
    import logging
    caplog.set_level(logging.INFO)
    k = kp.KeyPictures(lambda *a: None)
    try:
        k.packet(b"\x00" * 100, Conn, 1.0)
        wait_idle(k)
        k.packet(b"\x00" * 100, Conn, 3.0)
        wait_idle(k)
    finally:
        k.close()
    assert k.compared == 0 and k.failed == 0 and caplog.text.count("not compared on this connection") == 1


# ---------------------------------------------------------------- the camera's worker

@pytest.fixture
def app():
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication([])


def camera_file(folder, seconds=20):
    """A camera as a file: the scene at 10 a second, a key picture every 2 s, the block moving at 12-16 s (the
    first comparisons of a camera count no cell: OFTEN_START)."""
    path = str(folder / "cam.ts")
    with av.open(path, "w", format="mpegts") as c:
        v = c.add_stream("libx264", rate=FPS)
        v.codec_context.width, v.codec_context.height, v.codec_context.pix_fmt = W, H, "yuv420p"
        v.codec_context.gop_size = GOP
        v.codec_context.options = {"bf": "0", "preset": "ultrafast", "sc_threshold": "0", "keyint_min": str(GOP)}
        for i in range(seconds * FPS):
            s = i / FPS
            f = picture(with_block(SCENE, 60 if s < 12 else 480 if s >= 16 else int(60 + (s - 12) * 105)))
            f.pts = i
            c.mux(v.encode(f))
        c.mux(v.encode())
    return path


@pytest.mark.parametrize("decoding", [False, True], ids=["packets kept only", "decoded anyway"])
def test_the_worker_hands_its_key_pictures_over_whether_it_decodes_or_not(app, tmp_path, decoding):
    from sara.videoworker import VideoWorker
    w = VideoWorker(str(tmp_path / "none.ts"), 30, False, None, True, None, recent=60)
    w.kept_only = not decoding
    got = []
    w.activity = type("A", (), {"take": lambda self, p: None, "lost": lambda self, r: None,
                                "pictures": lambda self, t, c, r: got.append(c)})()
    k = w.key_pictures
    offer = k._offer

    def paced(item):                                    # a file comes faster than a camera: as a camera's would
        wait_idle(k)
        offer(item)
    k._offer = paced
    with av.open(camera_file(tmp_path)) as c:
        w._stream_loop(c, "file")
    wait_idle(k)
    assert k.compared == 9 and k.skipped == 0 and any(got)
    assert (k.decoders == 0) == decoding                 # decoded anyway: the camera's own pictures, no second decoder


def test_off_the_worker_compares_nothing(app, tmp_path, monkeypatch):
    from sara.videoworker import VideoWorker
    monkeypatch.setenv(api.PICTURES_ENV, "0")
    w = VideoWorker(str(tmp_path / "none.ts"), 30, False, None, True, None, recent=60)
    assert w.key_pictures is None
    w.kept_only = True
    w.activity = activity.Activity(None, clock=lambda: 0.0)
    with av.open(camera_file(tmp_path)) as c:
        w._stream_loop(c, "file")
    assert all(s["changed_cells"] is None for s in w.activity.samples())


def test_a_cell_that_changes_at_every_key_picture_is_left_out_until_it_is_still():
    """A camera's clock written into the picture changes a cell at every key picture: it must not be one motion
    event without end; something that moves elsewhere is found all the same."""
    k = kp.KeyPictures(lambda *a: None)
    k._often = np.full((kp.GY, kp.GX), kp.OFTEN_START)
    clock = lambda n: SCENE + np.where((_xx > 560) & (_yy < 30), 120 * (n % 2), 0)     # noqa: E731
    found = [k.judge(small(clock(n - 1)), small(clock(n)))[0] for n in range(1, 30)]
    assert found == [0] * 29
    cells, region = k.judge(small(with_block(clock(29), 100)), small(with_block(clock(30), 400)))
    assert kp.active(cells) and inside(region, 400, 180) and region[0] + region[2] < 0.9


# ---------------------------------------------------------------- a cell remembers its looks

KEY_S = 2.0                                     # a key picture every 2 s, as the cameras send them
T0 = 1_797_000_000.0
LIGHTS = [(400 + 9 * i, 90 + 7 * (i % 3)) for i in range(4)]       # a string of four small lights, in one cell


def lights(scene, on):
    """The scene with the lights of `on` (indexes into LIGHTS) lit."""
    s = scene.copy()
    for i in on:
        x, y = LIGHTS[i]
        s[y:y + 6, x:x + 6] = 250
    return s


def run(k, scenes, seed=0):
    """Key pictures of `scenes` 2 s apart, each with a sensor's grain, judged one after the other -> [(cells,
    region)] of every key picture after the first."""
    pics = [small(grain(s, 3, seed + i)) for i, s in enumerate(scenes)]
    return [k.judge(a, b, T0 + KEY_S * (i + 1)) for i, (a, b) in enumerate(zip(pics, pics[1:]))]


def counted(results):
    return [i for i, (cells, _) in enumerate(results) if cells]


def blinking(patterns, n, seed):
    """n key pictures of the lights, each showing one of `patterns` at random (as a string of lights that blinks
    showed one key picture in ten: most key pictures the same look, some the other)."""
    rng = np.random.default_rng(seed)
    return [lights(SCENE, patterns[0] if rng.random() < 0.6 else patterns[rng.integers(len(patterns))])
            for _ in range(n)]


@pytest.mark.parametrize("patterns", [[(), (0, 1, 2, 3)], [(), (0, 2), (1, 3)]], ids=["two looks", "three looks"])
def test_lights_that_blink_between_looks_they_showed_before_are_silent_once_seen(patterns):
    """A string of lights on a shelf made 88 of a room's 93 events in 30 min (December 2026), each one key
    picture long, in one cell: a thing that alternates between a few looks is not motion.  Each look's first
    showing is (the cell has not seen it), none after; the rule before the looks found it every time."""
    scenes = [SCENE] * 3 + blinking(patterns, 150, 7)
    new = counted(run(kp.KeyPictures(lambda *a: None), scenes))
    assert len(new) <= len(patterns) - 1
    old = counted(run(kp.KeyPictures(lambda *a: None, looks=0, pad=0, mute_later=True), scenes))
    assert len(old) >= 20


def test_a_door_that_stays_open_for_minutes_is_silent_when_it_shuts_and_opens_again():
    door = SCENE.copy()
    door[120:300, 80:200] = 40                                  # open: dark behind it
    scenes = [SCENE] * 5 + [door] * 150 + [SCENE] * 10 + [door] * 60 + [SCENE] * 5     # open 5 min, then 2 min
    new = counted(run(kp.KeyPictures(lambda *a: None), scenes))
    assert new == [4]                                           # it opened the first time: once


def test_a_look_not_seen_for_longer_than_it_is_kept_is_new_again():
    door = SCENE.copy()
    door[120:300, 80:200] = 40
    k = kp.KeyPictures(lambda *a: None, forget_s=60)
    new = counted(run(k, [SCENE] * 5 + [door] * 40 + [SCENE] * 5))     # 80 s open: the shut look forgotten
    assert new == [4, 44]


def test_a_block_that_moves_through_the_blinking_cell_is_found_where_it_is():
    k = kp.KeyPictures(lambda *a: None)
    run(k, [SCENE] * 3 + blinking([(), (0, 1, 2, 3)], 60, 3))  # the lights learned
    xs = list(range(250, 560, 30))                              # through the lights' cell (x 400 to 440)
    rng = np.random.default_rng(5)
    scenes = [with_block(lights(SCENE, (0, 1, 2, 3) if rng.random() < 0.5 else ()), x, y=80) for x in xs]
    pics = [small(grain(s, 3, 100 + i)) for i, s in enumerate(scenes)]
    for i, (a, b) in enumerate(zip(pics, pics[1:])):
        cells, region = k.judge(a, b, T0 + 1000 + KEY_S * i)
        assert kp.active(cells) and inside(region, xs[i + 1], 80), (i, xs[i + 1], cells, region)


def test_something_new_in_a_cell_that_learned_two_looks_is_found():
    k = kp.KeyPictures(lambda *a: None)
    learned = run(k, [SCENE] * 3 + blinking([(), (0, 1, 2, 3)], 60, 4))
    assert len(counted(learned)) <= 1
    cat = lights(SCENE, ())
    cat[86:126, 396:446] = 30                                   # something dark sits down where the lights are
    cells, region = k.judge(small(grain(lights(SCENE, (0, 1, 2, 3)), 3, 1)), small(grain(cat, 3, 2)), T0 + 1000)
    assert kp.active(cells) and inside(region, 396, 86, 50, 40)


def test_a_person_who_keeps_moving_in_one_place_for_ten_minutes_is_motion_to_the_end():
    """Rate alone does not mute: a person at a desk changes the same cells at most key pictures, and is motion."""
    rng = np.random.default_rng(11)

    def person(x, y, arm):
        s = SCENE.copy()
        s[y:y + 60, x:x + 36] = 60                              # a body ...
        s[y + 8:y + 20, x + 8:x + 28] = 200                     # ... a face ...
        s[y + 24 + arm:y + 30 + arm, x + 36:x + 56] = 90        # ... an arm that moves
        return s
    scenes = [SCENE] * 5 + [person(300 + int(rng.integers(-12, 13)), 160 + int(rng.integers(-8, 9)),
                                   int(rng.integers(0, 24))) for _ in range(300)]       # 10 min
    new = counted(run(kp.KeyPictures(lambda *a: None), scenes))
    last_minute = [i for i in new if i >= len(scenes) - 1 - 30]
    assert len(last_minute) >= 20


def test_a_cell_remembers_no_looks_where_the_environment_says_so(monkeypatch):
    monkeypatch.setenv(api.LOOKS_ENV, "0")
    assert kp.KeyPictures(lambda *a: None).looks is None
    monkeypatch.setenv(api.LOOKS_ENV, "2")
    assert kp.KeyPictures(lambda *a: None).looks.n == 2
    monkeypatch.delenv(api.LOOKS_ENV)
    assert kp.KeyPictures(lambda *a: None).looks.n == api.PICTURE_LOOKS


def test_an_event_s_region_is_one_cell_wider_on_every_side_and_clipped_to_the_picture():
    cw, ch = 1 / kp.GX, 1 / kp.GY
    assert kp.pad_region((5 * cw, 3 * ch, cw, ch)) == pytest.approx((4 * cw, 2 * ch, 3 * cw, 3 * ch))
    assert kp.pad_region((0.0, 0.0, cw, 2 * ch)) == pytest.approx((0.0, 0.0, 2 * cw, 3 * ch))
    assert kp.pad_region((15 * cw, 8 * ch, cw, ch)) == pytest.approx((14 * cw, 7 * ch, 2 * cw, 2 * ch))
    assert kp.pad_region(None) is None
    k = kp.KeyPictures(lambda *a: None)
    cells, region = run(k, [SCENE] * 5 + [with_block(SCENE, 400)])[-1]
    assert inside(region, 400 - W / kp.GX, 180 - H / kp.GY, BLOCK + 2 * W / kp.GX, BLOCK + 2 * H / kp.GY)


# ---------------------------------------------------------------- where to look: --motion-area, --motion-ignore

def cells_of(mask):
    """A mask of cells -> (the columns, the rows) it holds."""
    ys, xs = np.nonzero(mask)
    return sorted(set(xs.tolist())), sorted(set(ys.tolist()))


def test_a_region_holds_the_cells_whose_centre_lies_inside_it():
    # a shelf with a string of blinking lights: a tenth of the picture
    assert cells_of(kp.region_cells((0.5625, 0.1111, 0.25, 0.3333))) == ([9, 10, 11, 12], [1, 2, 3])
    assert cells_of(kp.region_cells((0.5625, 0.0, 0.25, 0.5556))) == ([9, 10, 11, 12], [0, 1, 2, 3, 4])
    assert kp.region_cells((0, 0, 1, 1)).all()
    # edges: left and top in, right and bottom out, so regions side by side share no cell and leave none out
    left, right = kp.region_cells((0, 0, 0.53125, 1)), kp.region_cells((0.53125, 0, 0.46875, 1))
    assert cells_of(left)[0] == list(range(8)) and cells_of(right)[0] == list(range(8, 16))
    assert not (left & right).any() and (left | right).all()


@pytest.mark.parametrize("region, cell", [
    ((0.40, 0.25, 0.02, 0.03), (6, 2)),                 # inside one cell, off its centre
    ((0.0, 0.0, 0.01, 0.01), (0, 0)),                   # in a corner
    ((0.99, 0.99, 0.01, 0.01), (15, 8)),                # in the other
    ((0.0, 0.2, 1.0, 0.02), (8, 1)),                    # a line across, between two rows of centres
])
def test_a_region_that_holds_no_cell_s_centre_holds_the_cell_its_own_centre_lies_in(region, cell):
    mask = kp.region_cells(region)
    assert mask.sum() == 1 and mask[cell[1], cell[0]]


def test_the_watched_cells_are_the_areas_less_the_ignored_regions():
    assert kp.watched_cells() is None and kp.watched_cells([], []) is None                 # every cell
    shelf = (0.5625, 0.1111, 0.25, 0.3333)
    w = kp.watched_cells(ignores=[shelf])
    assert w.sum() == 144 - 12 and not w[1:4, 9:13].any()
    w = kp.watched_cells(areas=[(0, 0, 0.5, 1), (0.75, 0, 0.25, 0.5556)], ignores=[(0, 0, 0.25, 1), shelf])
    assert cells_of(w)[0] == [4, 5, 6, 7, 12, 13, 14, 15] and w.sum() == 4 * 9 + 4 * 5 - 3
    # an ignored region wins over an area
    assert kp.watched_cells(areas=[shelf], ignores=[(0.625, 0.1111, 0.0625, 0.3333)]).sum() == 9
    # the complement of the shelf written as areas is what ignoring the shelf leaves
    around = [(0, 0, 0.5625, 1), (0.8125, 0, 0.1875, 1), (0.5625, 0, 0.25, 0.1111), (0.5625, 0.4444, 0.25, 0.5556)]
    assert (kp.watched_cells(areas=around) == kp.watched_cells(ignores=[shelf])).all()
    with pytest.raises(ValueError, match="the areas and ignored regions of gate leave no cell to watch"):
        kp.watched_cells(areas=[shelf], ignores=[(0.5, 0, 0.5, 0.5)], who="gate")
    with pytest.raises(ValueError, match="leave no cell"):
        kp.watched_cells(ignores=[(0, 0, 1, 1)])


@pytest.mark.parametrize("text, words", [
    ("0.1,0.2,0.3", "--motion-ignore needs four ratios rx,ry,rw,rh of the picture (as --zoom: 0,0,1,1 is the "
                    "whole picture), not '0.1,0.2,0.3'"),
    ("a,b,c,d", "needs four ratios"),
    ("0,0,1,1,1", "needs four ratios"),
    ("0,0,nan,1", "needs four ratios"),
    ("", "needs four ratios"),
    ("1.5,0,0.1,0.1", "--motion-ignore '1.5,0,0.1,0.1': 1.5 is outside 0..1"),
    ("-0.1,0,0.1,0.1", "-0.1 is outside 0..1"),
    ("0.2,0.2,0,0.5", "--motion-ignore '0.2,0.2,0,0.5': its width is 0"),
    ("0.2,0.2,0.5,0", "its height is 0"),
    ("0.6,0,0.5,1", "--motion-ignore '0.6,0,0.5,1': the rectangle leaves the picture (rx + rw is 1.1, more than 1)"),
    ("0,0.9,1,0.2", "(ry + rh is 1.1, more than 1)"),
])
def test_a_region_that_cannot_be_one_is_refused_with_its_option_and_its_text(text, words):
    with pytest.raises(ValueError) as e:
        kp.parse_region("--motion-ignore", text)
    assert words in str(e.value)


def test_a_region_is_read_as_zoom_writes_it():
    assert kp.parse_region("--motion-area", "0.5625,0.1111,0.25,0.3333") == (0.5625, 0.1111, 0.25, 0.3333)
    assert kp.parse_region("--motion-area", "0,0,1,1") == (0, 0, 1, 1)
    assert kp.parse_region("--motion-area", "0.6667,0,0.3334,1") == pytest.approx((0.6667, 0, 0.3333, 1))  # (short)
    assert api.region_text(kp.parse_region("--motion-area", "0.0625,0.6667,0.25,0.1111")) == "0.0625,0.6667,0.25,0.1111"


LIGHTS_CELL = (10 / kp.GX, 2 / kp.GY, 1 / kp.GX, 1 / kp.GY)        # the cell the lights are in


def test_a_change_in_an_ignored_region_does_not_count_and_one_outside_does():
    """The lights come on (a look their cell has not seen) while a block comes in elsewhere: ignored, the lights'
    cell is not counted, and the event's region is the block's."""
    scenes = [SCENE] * 5 + [lights(with_block(SCENE, 100), (0, 1, 2, 3))]
    cells, region = run(kp.KeyPictures(lambda *a: None), scenes)[-1]
    assert kp.active(cells) and region[0] + region[2] > 10 / kp.GX           # both, without regions
    k = kp.KeyPictures(lambda *a: None)
    k.regions(ignores=[LIGHTS_CELL])
    ignored, region = run(k, scenes)[-1]
    assert 0 < ignored < cells and inside(region, 100, 180) and region[0] + region[2] <= 5 / kp.GX
    # the lights alone: nothing
    k = kp.KeyPictures(lambda *a: None)
    k.regions(ignores=[LIGHTS_CELL])
    assert run(k, [SCENE] * 5 + [lights(SCENE, (0, 1, 2, 3))])[-1] == (0, None)
    # what the cells remember is kept for every cell: the lights' look is known once the region is taken out
    k.watch = None
    on = lights(SCENE, (0, 1, 2, 3))
    assert [cells for cells, _ in run(k, [on, SCENE, on, SCENE], seed=50)] == [0, 0, 0]
    fresh = kp.KeyPictures(lambda *a: None)                                   # (one that never saw it: once)
    assert [cells for cells, _ in run(fresh, [SCENE] * 5 + [on, SCENE, on, SCENE], seed=50)][4:] == [1, 0, 0, 0]


def test_with_an_area_only_the_cells_inside_it_count():
    scenes = [SCENE] * 5 + [lights(with_block(SCENE, 100), (0, 1, 2, 3))]
    k = kp.KeyPictures(lambda *a: None)
    k.regions(areas=[(0.5, 0, 0.5, 1)])                                       # the right half: the lights
    cells, region = run(k, scenes)[-1]
    assert cells == 1 and region == pytest.approx(kp.pad_region(LIGHTS_CELL))
    k = kp.KeyPictures(lambda *a: None)
    k.regions(areas=[(0, 0, 0.5, 1)])                                         # the left half: the block
    cells, region = run(k, scenes)[-1]
    assert kp.active(cells) and inside(region, 100, 180) and region[0] + region[2] <= 0.5


def test_the_light_is_judged_on_the_whole_picture_with_a_small_area(monkeypatch):
    """A lamp that lights the whole room changes the picture's brightness, which the tone curve takes out, in a
    small area too; and a key picture where more than half the cells count is the light, handed on whole (not
    as the few cells of the area), so that no event begins."""
    k = kp.KeyPictures(lambda *a: None)
    k.regions(areas=[(0.4, 0.4, 0.2, 0.2)])
    for light in (lambda s: s + 30, lambda s: 255 * (s / 255) ** 0.6, lambda s: (s - 40) * 0.6):
        assert run(k, [SCENE] * 5 + [light(SCENE)], seed=9)[-1] == (0, None)
    # more than half: (with a picture's median cell as noise level no comparison leaves more than half the cells
    # changed: so they are made up here)
    many = np.zeros((kp.GY, kp.GX), bool)
    many[:, :12] = True                                                       # 108 cells
    monkeypatch.setattr(kp, "changed_level", lambda prev, cur, level=None: (many, 6.0))
    k = kp.KeyPictures(lambda *a: None, looks=0)
    k.regions(areas=[(0.4, 0.4, 0.2, 0.2)])
    k._often, k._muted = np.zeros((kp.GY, kp.GX)), np.zeros((kp.GY, kp.GX), bool)
    cells, region = k.judge(small(SCENE), small(SCENE), T0)
    assert cells == 108 and not kp.active(cells)
    a = activity.Activity(None, clock=lambda: T0)
    a.pictures(T0, cells, region)
    assert not [r for r in a.events() if r["kind"] == "motion"]
    few = np.zeros((kp.GY, kp.GX), bool)
    few[3:6, 5:10] = True                                                     # 15 cells, 4 of them in the area
    monkeypatch.setattr(kp, "changed_level", lambda prev, cur, level=None: (few, 6.0))
    k._muted = np.zeros((kp.GY, kp.GX), bool)
    assert k.judge(small(SCENE), small(SCENE), T0 + 2)[0] == 4


def test_the_regions_are_logged_once_at_the_start(caplog):
    k = kp.KeyPictures(lambda *a: None)
    with caplog.at_level("INFO"):
        k.regions()
        assert not caplog.records and k.watch is None
        k.regions([(0, 0, 0.5, 1)], [(0.5625, 0.1111, 0.25, 0.3333)], "gate")
    assert [r.getMessage() for r in caplog.records] == [
        "[KeyPictures] motion by pictures: 72 of 144 cells watched; area 0,0,0.5,1; ignored 0.5625,0.1111,0.25,0.3333"]
    assert k.areas == [(0, 0, 0.5, 1)] and k.ignores == [(0.5625, 0.1111, 0.25, 0.3333)]


# ---------------------------------------------------------------- the camera's options

def sara_py(cwd, *args, timeout=60):
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=root)
    return subprocess.run([sys.executable, "-u", "-m", "sara.camera", *args], capture_output=True,
                          text=True, cwd=cwd, env=env, timeout=timeout)


@pytest.mark.parametrize("args, words", [
    (["--motion-ignore", "0.5,0.5,0.6,0.1"], "--motion-ignore '0.5,0.5,0.6,0.1': the rectangle leaves the picture "
                                            "(rx + rw is 1.1, more than 1)"),
    (["--motion-area", "0,0,1,1", "--motion-area", "-0.5,0,0.1,0.1"], "--motion-area '-0.5,0,0.1,0.1': -0.5 is "
                                                                     "outside 0..1"),
    (["--motion-area", "0.25"], "--motion-area needs four ratios rx,ry,rw,rh of the picture"),
    (["--motion-area", "0,0,0.5,1", "--motion-ignore", "0,0,0.5,0.5", "--motion-ignore", "0,0.5,0.5,0.5"],
     "the areas and ignored regions of gate leave no cell to watch"),
])
def test_regions_that_cannot_be_watched_stop_the_start_with_words(args, words, tmp_path):
    """Before anything is opened: `sara start` shows the end of the camera's log where a camera ends at once."""
    out = sara_py(tmp_path, "--headless", "--recent", "30s", "-i", "rtsp://127.0.0.1:9/none", "-n", "gate", *args)
    assert out.returncode != 0 and words in out.stdout, (out.stdout, out.stderr)
    assert "Traceback" not in out.stdout + out.stderr


def test_a_camera_with_regions_says_how_many_cells_it_watches(test_clip, tmp_path):
    import signal
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=root)
    cmd = [sys.executable, "-u", "-m", "sara.camera", "--headless", "--recent", "30s", "-i", str(test_clip),
           "-n", "regions", "--motion-ignore", "0.5625,0.1111,0.25,0.3333", "--motion-ignore", "0,0,0.0625,0.1111",
           "--motion-area", "0,0,1,1"]
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
    p = subprocess.Popen(cmd, cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)
    lines = []
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            line = p.stdout.readline()
            if not line:
                break
            lines.append(line)
            if "cells watched" in line:
                break
    finally:
        p.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        try:
            p.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
    assert any("[KeyPictures] motion by pictures: 131 of 144 cells watched; area 0,0,1,1; ignored "
               "0.5625,0.1111,0.25,0.3333 0,0,0.0625,0.1111" in line for line in lines), "".join(lines)
