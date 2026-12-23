"""activity.py: the numbers of every second and the events of Sara's simple rule, in memory and on disk,
fed with packet sizes and sound levels made up here (no camera, no decoder)."""
import json
import os
import random
import time

import av
import numpy as np
import pytest

from sara import activity
from sara import api
from sara.activity import Activity, Rule

T0 = 1_797_000_000.0        # a moment of December 2026 (a whole minute), as time.time() counts
FPS = 10


def still_scene(a, seconds, start=T0, fps=FPS, gop=2.0, small=(100, 160), key=20000, seed=1):
    """A camera that sees nothing move: pictures of 100 to 160 bytes (the user's empty rooms at night
    sent ~130), a key picture every `gop` seconds.  Returns the time after the last picture."""
    r = random.Random(seed)
    n = int(seconds * fps)
    per_gop = int(gop * fps)
    for i in range(n):
        t = start + i / fps
        a.video(key if i % per_gop == 0 else r.randint(*small), i % per_gop == 0, t)
    return start + n / fps


def moving(a, start, seconds, size=3000, fps=FPS):
    for i in range(int(seconds * fps)):
        a.video(size, False, start + i / fps)
    return start + int(seconds * fps) / fps


def kinds(recs):
    return [(r["kind"], r.get("state")) for r in recs]


@pytest.fixture
def clock():
    box = [T0 + 10_000]
    return box


def fresh(folder=None, clock=None, **rule):
    return Activity(folder, rule=Rule(**{"ratio": api.MOTION_RATIO, "floor": api.MOTION_FLOOR, "quiet": 5.0,
                                         "max_s": 300.0, "margin": 12.0, "base_s": api.MOTION_BASE_S, **rule}),
                    clock=(lambda: clock[0]) if clock else (lambda: 0.0))     # (0: now is the last packet's time)


# ---------------------------------------------------------------- samples

def test_a_second_counts_its_pictures_their_bytes_and_the_loudest_sound():
    a = fresh()
    a.video(20000, True, T0 + 0.05)
    a.video(150, False, T0 + 0.15)
    a.video(130, False, T0 + 0.95)
    a.sound(-40.0, T0 + 0.2)
    a.sound(-31.5, T0 + 0.6)
    a.video(140, False, T0 + 2.5)          # a second without anything between them
    s = {x["t"]: x for x in a.samples(T0, T0 + 2)}
    assert s[int(T0)] == {"t": int(T0), "time": activity.stamp(T0), "pictures": 3, "other_bytes": 280,
                          "largest_other_bytes": 150, "key_bytes": 20000, "sound_dbfs": -31.5,
                          "changed_cells": None}
    assert (s[int(T0) + 1]["pictures"], s[int(T0) + 1]["sound_dbfs"]) == (0, None)        # no sound: None, not a level
    assert s[int(T0) + 2]["other_bytes"] == 140 and len(s) == 3


def test_samples_are_written_one_line_a_minute_and_read_back_as_memory_has_them(tmp_path):
    folder = tmp_path / "events" / "gate"
    a = fresh(str(folder))
    still_scene(a, 61)
    a.sound(-45.0, T0 + 61.05)
    end = still_scene(a, 89, start=T0 + 61.1)
    a.video(150, False, end + 60)                          # a later minute: the ones before are done
    files = sorted(os.listdir(folder))
    day = activity.day_of(T0)
    assert files == [f"{day}.samples.jsonl"]               # no events
    lines = [json.loads(x) for x in open(folder / files[0])]
    assert [x["t"] for x in lines] == [T0, T0 + 60, T0 + 120]
    assert all(len(x[k]) == 60 for x in lines for k in ("n", "b", "k", "l", "a", "c"))
    assert lines[1]["a"][1] == -45.0 and lines[0]["a"][0] is None and sum(lines[0]["n"]) == 600
    assert activity.read_samples(str(folder), T0, T0 + 179) == a.samples(T0, T0 + 179)
    if os.name != "nt":
        assert os.stat(folder).st_mode & 0o777 == 0o700 and os.stat(folder / files[0]).st_mode & 0o777 == 0o600


def test_after_a_failed_write_the_camera_no_longer_says_it_writes(tmp_path, monkeypatch, caplog):
    """Seen on Windows: a folder the same user's raised process had made (util.own_dirs says how) took no file,
    and `sara status` went on saying "(on disk)"; with `-l CRITICAL` the one warning was not in the log either."""
    folder = tmp_path / "events" / "gate"
    a = fresh(str(folder))
    assert a.summary()["dir"] == str(folder) and a.summary()["refused"] is None

    def refused(path, data):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(activity, "append_line", refused)
    with caplog.at_level("WARNING"):
        still_scene(a, 61)
        a.video(150, False, T0 + 130)                      # two minutes are done: two writes would have failed
    assert caplog.text.count("events are no longer written") == 1, "said once"
    assert a.summary()["dir"] is None and os.listdir(folder) == []
    assert a.summary()["refused"].endswith("samples.jsonl: Permission denied")
    assert a.summary()["motion"] == 0 and a.samples(T0, T0 + 59), "memory goes on as before"


def test_the_user_s_own_folders_take_no_mode_on_windows(tmp_path, monkeypatch):
    from sara import util
    made = []
    monkeypatch.setattr(os, "makedirs", lambda path, **kw: made.append((path, kw)))
    monkeypatch.setattr(util, "WINDOWS", True)
    util.own_dirs("a")
    monkeypatch.setattr(util, "WINDOWS", False)
    util.own_dirs("b")
    assert made == [("a", {"exist_ok": True}), ("b", {"mode": 0o700, "exist_ok": True})]


def test_a_minute_without_anything_is_not_written(tmp_path):
    a = fresh(str(tmp_path))
    a.video(150, False, T0 + 1)
    a.video(150, False, T0 + 600)                          # nine minutes of nothing between them
    lines = activity.read_lines(tmp_path / f"{activity.day_of(T0)}.samples.jsonl")
    assert [x["t"] for x in lines] == [T0]


def test_a_minute_written_when_the_connection_went_and_again_at_its_end_counts_once(tmp_path):
    a = fresh(str(tmp_path))
    a.video(150, False, T0 + 1)
    a.lost("the stream ended", T0 + 2)                     # the minute so far goes to the file at once
    a.video(170, False, T0 + 30)
    a.video(150, False, T0 + 61)
    rows = activity.read_samples(str(tmp_path), T0, T0 + 59)
    assert len(rows) == 60 and sum(r["pictures"] for r in rows) == 2 and rows[30]["other_bytes"] == 170


def test_samples_ask_for_nothing_that_has_not_come_yet(clock):
    a = fresh(clock=clock)
    clock[0] = T0 + 20.5
    a.video(150, False, T0 + 20.2)
    assert a.samples(T0)[-1]["t"] == int(T0) + 20


def test_memory_holds_the_last_hour():
    a = fresh()
    for m in range(70):
        a.video(150, False, T0 + m * 60)
    held = a.samples()
    assert held[0]["t"] >= T0 + 69 * 60 - activity.HOUR_S - 60 and held[-1]["t"] == T0 + 69 * 60


# ---------------------------------------------------------------- motion by sizes

def test_a_still_scene_makes_no_event_and_a_moving_one_makes_one_with_its_begin_and_end():
    a = fresh()
    t = still_scene(a, 60)
    assert a.events() == []
    end = moving(a, t, 4.0)                                # four seconds of 3 kB pictures (a person walks by)
    still_scene(a, 20, start=end)
    recs = a.events()
    assert kinds(recs) == [("motion", "begin"), ("motion", "end")]
    begin, done = recs
    assert begin["t"] == t and 100 <= begin["base_bytes"] <= 160 and begin["from"]["t"] == begin["t"]
    assert begin["found_by"] == "sizes" and begin["region"] is None
    assert done["from"]["t"] == begin["t"] and done["to"]["t"] == done["t"] == end   # the end of its last second
    assert done["pictures"] == 40 and done["bytes"] == 40 * 3000 and done["key_pictures"] == 0
    assert done["peak_ratio"] == pytest.approx(3000 / done["base_bytes"], rel=0.01)     # (base_bytes is rounded)
    assert done["seconds"] == 4.0 and done["more"] is False and done["found_by"] == "sizes" and done["region"] is None


def test_an_event_ends_after_the_quiet_time_and_not_before():
    a = fresh()
    t = still_scene(a, 60)
    t = moving(a, t, 1.0)
    t = still_scene(a, 4.0, start=t, seed=2)                # quieter than QUIET_S: the same event
    t = moving(a, t, 1.0)
    still_scene(a, 7, start=t, seed=3)
    assert kinds(a.events()) == [("motion", "begin"), ("motion", "end")]
    assert a.events()[-1]["pictures"] == 20


def test_the_rule_reads_a_second_s_mean_so_a_camera_s_rhythm_of_sizes_is_no_motion():
    """A camera of the user's at 20 a second sends 1.6 kB, 4.9 kB, ... and every 20th picture 7 to 24 kB (not a key
    picture): WP1's rule, which read single pictures, called 2100 s of 2400 motion.  Each second's mean is flat."""
    a = fresh()
    r = random.Random(3)
    for i in range(20 * 600):                               # ten minutes
        big = i % 20 == 19
        size = r.randint(7000, 24000) if big else (1600 if i % 2 else 4900) + r.randint(-200, 200)
        a.video(30000 if i % 40 == 0 else size, i % 40 == 0, T0 + i / 20)
    assert a.events() == []


def test_two_large_pictures_in_a_quiet_room_are_an_event_of_their_second_and_one_is_not():
    """A quiet room's events of the user's were one or two large pictures (a restaurant at 135 B a picture: the mean
    of that second 465 B); FLOOR is low enough for two, a hiccup of a few hundred bytes is not, and since WP5c a
    single large picture is left out: a thing that moves makes more than one picture larger."""
    a = fresh()
    t = still_scene(a, 60, small=(120, 150))
    a.video(600, False, t + 0.05)                          # a few hundred bytes more: the mean +45 B
    a.video(600, False, t + 0.06)
    t = still_scene(a, 10, start=t + 0.1, small=(120, 150), seed=2)
    a.video(9000, False, t + 0.05)                         # one picture of 9 kB alone
    t = still_scene(a, 10, start=t + 0.1, small=(120, 150), seed=4)
    assert a.events() == []
    a.video(3500, False, t + 0.05)                         # two of 3.5 kB: that second's mean without the larger 460 B
    a.video(3400, False, t + 0.06)
    still_scene(a, 10, start=t + 0.1, small=(120, 150), seed=3)
    recs = a.events()
    assert kinds(recs) == [("motion", "begin"), ("motion", "end")] and recs[1]["seconds"] == 1.0


def test_no_event_before_the_baseline_has_its_seconds():
    """A camera that starts with motion has no baseline yet: what moves then is learned as the picture."""
    a = fresh()
    moving(a, T0, api.MOTION_LEARN_S - 4, size=4000)
    moving(a, T0 + api.MOTION_LEARN_S - 4, 3, size=9000)   # the 27th to 29th second: still learning
    a.video(4000, False, T0 + api.MOTION_LEARN_S)
    assert a.events() == []


def test_a_slow_camera_s_mean_reaches_back_for_its_pictures():
    """At 2 pictures a second one second is too few for a mean: seconds before are added up to MOTION_PICTURES."""
    assert activity.second_mean([(2, 0, 200, 150)]) is None
    assert activity.second_mean([(2, 0, 200, 150), (2, 0, 200, 190), (2, 5000, 100, 100)]) == 100.0  # 5, 500 B
    assert activity.second_mean([(10, 9000, 900, 100)]) == 100.0         # the key picture is not one; 9 others
    assert activity.second_mean([(11, 9000, 2000, 1100)]) == 100.0       # 10 others: the largest left out
    assert activity.second_mean([(11, 9000, 2000, 1100)], plain=True) == 200.0
    assert activity.second_mean([(11, 9000, 2000, None)]) == 200.0       # (samples of before: the plain mean)
    assert activity.second_mean([(6, 0, 1500, 1000)]) == 100.0           # 6 others: 5 left
    assert activity.second_mean([(5, 0, 1400, 1000)]) == 280.0           # 5: taken whole, as before


def test_key_pictures_are_never_active():
    a = fresh()
    still_scene(a, 120, gop=1.0, key=60000)                 # a key picture every second, 400 times the others
    assert a.events() == []


def test_a_camera_whose_packets_come_in_bursts_does_not_look_active():
    """frontdesk sends its pictures in bursts: the mean is per picture, so a burst is not a large picture."""
    a = fresh()
    r = random.Random(4)
    for s in range(120):
        for i in range(10):                                # ten pictures in the same millisecond, once a second
            a.video(20000 if i == 0 and s % 2 == 0 else r.randint(100, 160), i == 0 and s % 2 == 0, T0 + s + i * 1e-4)
    assert a.events() == []


def test_a_few_hundred_bytes_more_on_a_tiny_baseline_is_no_event():
    """Three times 130 bytes is no movement: an event needs FLOOR bytes above the baseline too."""
    a = fresh()
    t = still_scene(a, 60)
    moving(a, t, 3.0, size=400)                            # 3 times the baseline, 270 bytes above it
    assert a.events() == []
    b = fresh(floor=0)
    t = still_scene(b, 60)
    moving(b, t, 3.0, size=400)
    assert kinds(b.events()) == [("motion", "begin")]


def test_a_dawn_that_raises_the_sizes_a_hundredfold_in_twenty_minutes_is_no_motion():
    """A gate camera of the user's sent 120 B a picture in the dark and 37 kB once it was light, rising over some
    twenty minutes: a median of 5 min followed too slowly (20 events in 40 min); one of 90 s follows."""
    a = fresh()
    r = random.Random(5)
    fps, minutes = 25, 30
    for i in range(fps * 60 * minutes):
        t = T0 + i / fps
        level = 120 * 300 ** min(1.0, max(0.0, (i / fps - 300) / 1200))        # 120 B to 36 kB from minute 5 to 25
        a.video(int(level * 4) if i % 50 == 0 else int(level * r.uniform(0.85, 1.15)), i % 50 == 0, t)
    assert a.events() == []


def test_a_level_that_stays_ends_the_event_where_it_began_and_becomes_the_baseline():
    """The light goes on and stays (an empty front desk of the user's went from 220 to 580 B a picture): the event
    ends where the level began, not at the longest, and the new level makes no event."""
    a = fresh()
    t = still_scene(a, 60, small=(200, 240))
    t = moving(a, t, 10.0, size=5000)                       # someone switches the light on and goes
    t2 = still_scene(a, 120, start=t, small=(560, 600), seed=5)
    recs = a.events()
    assert kinds(recs) == [("motion", "begin"), ("motion", "end")]
    assert recs[1]["more"] is False and recs[1]["t"] == pytest.approx(t + 1, abs=1.01)
    assert a._sizes.base > 500                              # the picture as it is now
    moving(a, t2, 2.0, size=5000)
    assert kinds(a.events())[-1] == ("motion", "begin")     # and motion on it is found again


def test_a_change_that_stays_and_moves_is_cut_at_the_longest_and_then_learned():
    """The picture changes for good and goes on changing (a camera turned to the street): the event is cut at
    max_s with "more", the baseline is learned anew from the last minute."""
    a = fresh(max_s=60.0)
    t = still_scene(a, 60)
    for i in range(200 * FPS):                              # 1.5 to 6 kB a picture, never level for long
        a.video(1500 * (1 + (i // FPS) % 4), False, t + i / FPS)
    recs = a.events()
    assert kinds(recs)[:2] == [("motion", "begin"), ("motion", "end")]
    assert recs[1]["more"] is True and recs[1]["seconds"] == pytest.approx(60, abs=1.01)
    assert a._sizes.base > 2000


def test_the_rule_s_constants_come_from_the_environment(monkeypatch):
    for k, v in {"SARA_MOTION_RATIO": "4", "SARA_MOTION_FLOOR": "900", "SARA_QUIET_S": "8", "SARA_EVENT_MAX_S": "120",
                 "SARA_SOUND_DB": "20", "SARA_MOTION_BASE_S": "60"}.items():
        monkeypatch.setenv(k, v)
    r = Rule()
    assert (r.ratio, r.floor, r.quiet, r.max_s, r.margin, r.base_s) == (4.0, 900.0, 8.0, 120.0, 20.0, 60.0)
    monkeypatch.setenv("SARA_MOTION_RATIO", "lots")
    monkeypatch.setenv("SARA_QUIET_S", "0")                # below what makes sense: the default
    assert Rule().ratio == api.MOTION_RATIO and Rule().quiet == api.MOTION_QUIET_S


def test_the_baseline_s_place_comes_from_the_environment_and_plain_is_the_rule_before(monkeypatch):
    monkeypatch.setenv("SARA_MOTION_BASE_Q", "0.75")
    assert Rule().base_q == 0.75 and Rule(plain=True).base_q == 0.5
    monkeypatch.setenv("SARA_MOTION_BASE_Q", "2")          # no place in a sorted list: the default
    assert Rule().base_q == api.MOTION_BASE_Q


def beat_camera(a, seconds, fps, base, every, big, start=T0, gop=2.0, seed=7):
    """A still camera of `base` bytes a picture (+-10 %) that sends one non-key picture of `big` bytes every
    `every` seconds."""
    r = random.Random(seed)
    per_gop, per_beat = int(gop * fps), int(every * fps)
    for i in range(int(seconds * fps)):
        key = i % per_gop == 0
        size = 40 * base if key else big if i % per_beat == per_beat // 2 + 1 else int(base * r.uniform(0.9, 1.1))
        a.video(size, key, start + i / fps)
    return start + int(seconds * fps) / fps


@pytest.mark.parametrize("fps", [10, 20, 25])
def test_one_large_picture_at_a_fixed_beat_is_no_motion_whatever_the_beat_and_the_baseline(fps):
    """WP5c: the camera at 20 a second made an event every 6 s once its baseline fell (one picture lifted its
    second's mean just over RATIO).  The second's largest picture is left out: no beat, however rare, is motion;
    by the plain mean (the rule before) the same camera makes events."""
    for base in (130, 1500, 4000):
        for every in (3, 6, 20):
            big = max(20000, 12 * base)
            a = fresh()
            beat_camera(a, 300, fps, base, every, big)
            assert a.events() == [], (fps, base, every)
    b = fresh(plain=True)
    beat_camera(b, 300, fps, 130, 20, 20000)
    assert len([r for r in b.events() if r.get("state") == "end"]) >= 10


def cycle_camera(a, seconds, phase=0.0, start=T0, fps=20, moves=None, seed=8):
    """The camera at 20 a second as it was captured (December 2026): key pictures every 3 s, by turns 170 kB and
    95 kB; the second after the large one 70 to 300 B a picture; after the smaller one, for 3 s, pictures of 1 to
    4 kB with a large one of 10 to 40 kB every 0.5 s or so.  `moves` (from, to): every picture 3 times larger."""
    r = random.Random(seed)
    for i in range(int(seconds * fps)):
        t = start + phase + i / fps
        k, j = divmod(i % (6 * fps), 3 * fps)               # which half of the 6 s cycle, and the picture in it
        if j == 0:
            size, key = (170000 if k == 0 else 95000), True
        elif k == 0:
            size, key = (r.randint(70, 300) if j < fps else r.randint(300, 2000)), False
        else:
            size, key = (r.randint(10000, 40000) if j % 11 == 1 else r.randint(1000, 4000)), False
        if moves and moves[0] <= t - start < moves[1] and not key:
            size *= 3
        a.video(size, key, t)


def test_a_camera_s_own_cycle_of_large_and_small_seconds_is_no_motion_at_any_phase():
    """Whole seconds of that camera swing twentyfold in its 6 s cycle; a median of 90 s falls between the cycle's
    high and low seconds.  The baseline at 0.9 of the still seconds holds the cycle, at every phase of the camera's
    seconds against the clock's; the plain rule made events at some."""
    plain = 0
    for phase in (0.0, 0.25, 0.5, 0.75):
        a = fresh()
        cycle_camera(a, 600, phase)
        assert a.events() == [], phase
        b = fresh(plain=True)
        cycle_camera(b, 600, phase)
        plain += len([r for r in b.events() if r.get("state") == "end"])
    assert plain > 0
    a = fresh()
    cycle_camera(a, 600, moves=(300, 306))                  # something moves for 6 s: every picture larger
    ends = [r for r in a.events() if r.get("state") == "end"]
    assert len(ends) == 1 and 300 <= ends[0]["from"]["t"] - T0 <= 306


@pytest.mark.parametrize("fps", [10, 25])
def test_motion_that_raises_every_picture_of_a_second_is_found_at_the_ratio(fps):
    """Real motion makes all the pictures of a second larger: 2.3 times a baseline of 1.1 kB is found (the 0.9
    place of a still scene's means is a few per cent above its median), 1.6 times is not."""
    for times, found in ((2.3, True), (1.6, False)):
        a = fresh()
        t = still_scene(a, 120, fps=fps, small=(1000, 1200), key=40000)
        t = moving(a, t, 3.0, size=int(1100 * times), fps=fps)
        still_scene(a, 20, start=t, fps=fps, small=(1000, 1200), key=40000, seed=2)
        assert (kinds(a.events()) == [("motion", "begin"), ("motion", "end")]) is found, (fps, times)


def test_a_slow_camera_s_seconds_are_taken_whole_as_before():
    """At 3 pictures a second no second has the pictures to leave one out: a large picture counts as it did."""
    a, b = fresh(), fresh(plain=True)
    for x in (a, b):
        t = still_scene(x, 120, fps=3, gop=4.0, small=(120, 150))
        x.video(4000, False, t + 0.1)
        still_scene(x, 20, start=t + 0.34, fps=3, gop=4.0, small=(120, 150), seed=2)
    assert kinds(a.events()) == kinds(b.events()) == [("motion", "begin"), ("motion", "end")]


# ---------------------------------------------------------------- motion by pictures (keypictures.py hands them in)

def with_key_pictures(a, start, seconds, verdicts=None, seed=1):
    """A still scene whose key pictures (one every 2 s) keypictures.py compared: `verdicts` {seconds after start:
    (cells, region)}, every other key picture unchanged.  Its verdict comes 10 ms after the key picture."""
    verdicts = verdicts or {}
    for k in range(int(seconds // 2)):
        t = start + 2 * k
        still_scene(a, 0.05, start=t, seed=seed + k)
        cells, region = verdicts.get(2 * k, (0, None))
        a.pictures(t + 0.01, cells, region)
        still_scene(a, 1.95, start=t + 0.05, seed=seed + k + 100)
    return start + 2 * (seconds // 2)


def test_a_change_in_the_key_pictures_alone_is_motion_with_its_region():
    """A camera at its bit rate's ceiling: sizes flat, the key pictures show something move."""
    a = fresh()
    t = with_key_pictures(a, T0, 60)
    with_key_pictures(a, t, 30, {10: (3, (0.25, 0.5, 0.125, 0.111)), 12: (2, (0.5, 0.5, 0.0625, 0.111))})
    recs = a.events()
    assert kinds(recs) == [("motion", "begin"), ("motion", "end")]
    begin, done = recs
    assert begin["found_by"] == "pictures" and begin["region"] == "0.25,0.5,0.125,0.111"
    assert begin["t"] == pytest.approx(t + 10.01)
    assert done["found_by"] == "pictures" and done["key_pictures"] == 2 and done["pictures"] == 0
    assert done["region"] == "0.5,0.5,0.0625,0.111" and done["peak_ratio"] is None     # the tightest view
    assert done["region_at"]["t"] == pytest.approx(t + 12.01, abs=1e-3) and begin["region_at"] == begin["from"]
    assert done["to"]["t"] == pytest.approx(t + 12.01, abs=1e-3)
    secs = {s["t"]: s["changed_cells"] for s in a.samples(t + 9, t + 13)}
    assert secs[int(t + 10)] == 3 and secs[int(t + 11)] is None and secs[int(t + 12)] == 2 and secs[int(t + 9)] is None
    assert secs[int(t + 8)] == 0 if int(t + 8) in secs else True


def test_more_than_half_the_cells_is_the_light_and_no_motion():
    a = fresh()
    t = still_scene(a, 60)
    with_key_pictures(a, t, 20, {4: (api.PICTURE_CELLS_WHOLE + 1, (0.0, 0.0, 1.0, 1.0))})
    assert a.events() == [] and a.samples(t + 4, t + 4)[0]["changed_cells"] == api.PICTURE_CELLS_WHOLE + 1


def test_sizes_and_pictures_at_the_same_time_are_one_event_found_by_both():
    """An agent reads one event for one thing that moved, not two."""
    a = fresh()
    t = still_scene(a, 60)
    end = moving(a, t, 4.0)
    a.pictures(t + 1.01, 4, (0.5, 0.25, 0.25, 0.222))      # (its verdict comes a little after the key picture)
    still_scene(a, 20, start=end)
    recs = a.events()
    assert kinds(recs) == [("motion", "begin"), ("motion", "end")]
    assert recs[0]["found_by"] == "sizes" and recs[1]["found_by"] == "both"
    assert recs[1]["region"] == "0.5,0.25,0.25,0.222" and recs[1]["seconds"] == 4.0


def test_an_event_that_goes_on_says_what_is_known_of_it_so_far():
    """A car's lights at a gate by night begin an event by sizes, with no region; a key picture shows where some
    seconds later, and the records said so only when the event had ended.  A program that looks at an event while
    it goes on (a first word after 3 s) needs the region then: `going_on` is what a search puts into the begin
    record as `so_far`."""
    a = fresh()
    t = still_scene(a, 60)
    assert a.going_on() == []
    end = moving(a, t, 3.0)
    (begin,) = a.events()
    assert begin["state"] == "begin" and begin["found_by"] == "sizes" and begin["region"] is None
    (g,) = a.going_on()
    assert g["kind"] == "motion" and g["from"] == begin["from"] and list(g["so_far"]) == [
        "to", "seconds", "found_by", "region", "region_at", "peak_ratio", "key_pictures"]
    assert g["so_far"]["found_by"] == "sizes" and g["so_far"]["region"] is None and g["so_far"]["key_pictures"] == 0
    assert g["so_far"]["region_at"] is None and g["so_far"]["peak_ratio"] > 2
    a.pictures(t + 1.01, 4, (0.5, 0.25, 0.25, 0.222))
    (g,) = a.going_on()
    assert g["so_far"]["found_by"] == "both" and g["so_far"]["region"] == "0.5,0.25,0.25,0.222"
    assert g["so_far"]["region_at"]["t"] == pytest.approx(t + 1.01, abs=1e-3) and g["so_far"]["key_pictures"] == 1
    # the control channel's answer carries it beside the records, which stay as they were written
    reply = activity.answer(a, {"cmd": "events", "from": t, "to": None})
    assert reply["going_on"] == [g] and reply["events"] == [begin] and "so_far" not in begin
    # what it said so far is what the end record says once the event has ended (the last second was still being
    # counted when it was asked: the end is a second later)
    still_scene(a, 20, start=end)
    done = a.events()[-1]
    assert done["state"] == "end" and a.going_on() == []
    assert {k: done[k] for k in g["so_far"] if k not in ("to", "seconds")} == {
        k: v for k, v in g["so_far"].items() if k not in ("to", "seconds")}
    assert g["so_far"]["seconds"] == 2.0 and done["seconds"] == 3.0 and g["so_far"]["to"]["t"] == done["to"]["t"] - 1


def test_a_sound_that_goes_on_says_its_level_so_far():
    a = fresh()
    a._sound = activity._Open("sound", T0, -50.0)
    a._sound.last, a._sound.peak, a._sound.n = T0 + 2.0, -21.5, 40
    (g,) = a.going_on()
    assert g["kind"] == "sound" and g["so_far"] == {"to": activity.moment(T0 + 2.0), "seconds": 2.0,
                                                    "peak_dbfs": -21.5, "sound_frames": 40}


def test_a_long_key_picture_interval_keeps_a_pictures_event_open_between_them():
    """A camera with a key picture every 8 s ("smart codec"): the event ends 1.5 intervals after the last."""
    a = fresh()
    r = random.Random(1)
    for i in range(10 * 100):                               # 100 s at 10 a second, a key picture every 8 s
        t = T0 + i / 10
        key = i % 80 == 0
        a.video(20000 if key else r.randint(100, 160), key, t)
        if key and t >= T0 + 40:
            changed = T0 + 48 <= t <= T0 + 64
            a.pictures(t, 3 if changed else 0, (0.1, 0.1, 0.1, 0.1) if changed else None)
    recs = a.events()
    assert kinds(recs) == [("motion", "begin"), ("motion", "end")]
    assert recs[1]["key_pictures"] == 3 and recs[1]["seconds"] == pytest.approx(16.0, abs=0.01)


# ---------------------------------------------------------------- sound

def quiet_room(a, seconds, start=T0, level=-55.0, fps=25, seed=1):
    r = random.Random(seed)
    for i in range(int(seconds * fps)):
        a.sound(level + r.uniform(-3, 3), start + i / fps)
    return start + int(seconds * fps) / fps


def test_a_sound_above_the_room_s_own_level_is_an_event():
    a = fresh()
    t = quiet_room(a, 60)
    assert a.events() == []
    for i in range(50):                                    # two seconds of a door bell
        a.sound(-12.0, t + i / 25)
    quiet_room(a, 10, start=t + 2, seed=2)
    begin, end = a.events()
    assert (begin["kind"], begin["state"], end["state"]) == ("sound", "begin", "end")
    assert end["peak_dbfs"] == -12.0 and end["sound_frames"] == 50 and -56 < end["base_dbfs"] < -51
    assert end["seconds"] == pytest.approx(1.96, abs=0.05)


def test_a_loud_room_needs_more_and_a_silent_one_stays_silent():
    a = fresh()
    t = quiet_room(a, 60, level=-30.0)                     # a fan: -30 dBFS all the time
    for i in range(25):
        a.sound(-24.0, t + i / 25)                         # 6 dB more: below the margin
    assert a.events() == []
    b = fresh()
    t = quiet_room(b, 60, level=activity.SILENCE_DB)       # a camera that sends zeros
    for i in range(25):
        b.sound(-60.0, t + i / 25)                         # 40 dB above zeros, but quieter than SOUND_MIN_DB
    assert b.events() == []


def test_a_sound_frame_s_level_whatever_its_sample_format():
    def frame(arr, fmt, layout="mono"):
        return av.AudioFrame.from_ndarray(arr, format=fmt, layout=layout)
    full = np.full((1, 800), 0.5, np.float32)
    assert activity.level_db(frame(full, "flt")) == pytest.approx(-6.0, abs=0.1)
    stereo = frame(np.full((2, 1024), 0.5, np.float32), "fltp", "stereo")
    assert activity.level_db(stereo) == pytest.approx(-6.0, abs=0.1)
    assert activity.level_db(frame((full * 32767).astype(np.int16), "s16")) == pytest.approx(-6.0, abs=0.1)
    assert activity.level_db(frame((full * 2**31).astype(np.int32), "s32")) == pytest.approx(-6.0, abs=0.1)
    assert activity.level_db(frame(np.full((1, 800), 192, np.uint8), "u8")) == pytest.approx(-6.0, abs=0.1)
    assert activity.level_db(frame(np.zeros((1, 800), np.int16), "s16")) == activity.SILENCE_DB


def test_g711_sound_as_a_camera_sends_it_is_measured_from_the_decoded_frames():
    """pcm_mulaw and pcm_alaw, most cameras' sound: the frames Sara decodes anyway give the level."""
    for codec in ("pcm_mulaw", "pcm_alaw"):
        enc = av.CodecContext.create(codec, "w")
        enc.sample_rate, enc.format, enc.layout = 8000, "s16", "mono"
        enc.open()
        tone = (np.sin(np.arange(1600) * 2 * np.pi * 440 / 8000) * 0.25 * 32767).astype(np.int16).reshape(1, -1)
        f = av.AudioFrame.from_ndarray(tone, format="s16", layout="mono")
        f.sample_rate, f.pts = 8000, 0
        dec = av.CodecContext.create(codec, "r")
        dec.sample_rate, dec.layout = 8000, "mono"
        levels = [activity.level_db(out) for p in enc.encode(f) for out in dec.decode(p)]
        assert levels and all(abs(v - (-15.1)) < 0.5 for v in levels), (codec, levels)


# ---------------------------------------------------------------- the connection

def test_the_connection_s_loss_is_said_once_and_its_return_with_the_time_it_was_gone():
    a = fresh()
    a.video(150, False, T0 + 1)                            # the first connection: no record
    a.lost("no picture for 10 s; reconnecting", T0 + 12)
    a.lost("unreachable: 192.0.2.7:554 does not answer", T0 + 25)     # the attempts after it: the same loss
    a.video(150, False, T0 + 70)
    recs = a.events()
    assert kinds(recs) == [("lost", None), ("back", None)]
    assert recs[0]["reason"] == "no picture for 10 s; reconnecting" and recs[1]["seconds"] == 58.0


def test_a_camera_that_cannot_be_reached_from_the_start_is_lost():
    a = fresh()
    a.lost("unreachable: 192.0.2.7:554 does not answer", T0)
    a.video(150, False, T0 + 30)
    assert kinds(a.events()) == [("lost", None), ("back", None)]


def test_a_lost_connection_ends_the_motion_it_was_in_and_a_stop_ends_what_is_open():
    a = fresh()
    t = still_scene(a, 60)
    t = moving(a, t, 2.0)
    a.lost("the stream ended", t + 1)
    assert kinds(a.events()) == [("motion", "begin"), ("motion", "end"), ("lost", None)]
    assert a.events()[1]["t"] == t
    b = fresh()
    t = still_scene(b, 60)
    moving(b, t, 2.0)
    b.close()
    assert b.events()[-1]["notes"] == ["Sara stopped"] and b.events()[-1]["state"] == "end"


# ---------------------------------------------------------------- records and files

def test_events_go_to_the_file_of_their_day_and_old_days_are_removed(tmp_path, monkeypatch):
    monkeypatch.setenv("SARA_EVENTS_DAYS", "3")
    for d in (2, 5):                                        # files a run of days ago left
        day = activity.day_of(T0 - d * 86400)
        for what in ("samples", "events"):
            (tmp_path / f"{day}.{what}.jsonl").write_text("{}\n")
    (tmp_path / "notes.txt").write_text("mine")
    a = fresh(str(tmp_path))
    a.lost("the stream ended", T0)
    names = sorted(os.listdir(tmp_path))
    assert names == sorted([f"{activity.day_of(T0 - 2 * 86400)}.{w}.jsonl" for w in ("samples", "events")]
                           + [f"{activity.day_of(T0)}.events.jsonl", "notes.txt"])
    a.lost("x", T0 + 86400)                                 # (the same loss: nothing written)
    a.video(150, False, T0 + 86400)
    assert f"{activity.day_of(T0 + 86400)}.events.jsonl" in os.listdir(tmp_path)      # back, filed under its day


def test_a_search_gives_an_event_once_and_an_open_one_by_its_begin(tmp_path):
    a = fresh(str(tmp_path))
    t = still_scene(a, 60)
    t = moving(a, t, 2.0)
    t = still_scene(a, 10, start=t)
    t2 = moving(a, t, 2.0)                                  # still going on
    search = activity.read_events(str(tmp_path))
    assert kinds(search) == [("motion", "end"), ("motion", "begin")] and search[1]["t"] == pytest.approx(t, abs=1e-3)
    assert kinds(activity.read_events(str(tmp_path), ends=False)) == [("motion", "begin"), ("motion", "end"),
                                                                      ("motion", "begin")]
    assert activity.read_events(str(tmp_path), start=t2 + 1) == []
    first_end = search[0]
    within = activity.read_events(str(tmp_path), start=first_end["from"]["t"] - 5, end=first_end["from"]["t"] + 0.5)
    assert within == [first_end]                            # an event that began in the stretch and ended after it
    assert activity.read_events(str(tmp_path), kinds=["sound"]) == []
    assert a.events(kinds=["motion"], ends=True) == search


def test_lost_takes_back_with_it_and_a_line_cut_by_a_crash_is_left_out(tmp_path):
    a = fresh(str(tmp_path))
    a.video(150, False, T0)
    a.lost("the stream ended", T0 + 5)
    a.video(150, False, T0 + 20)
    path = tmp_path / f"{activity.day_of(T0)}.events.jsonl"
    with open(path, "a") as f:
        f.write('{"kind": "motion", "state": "beg')
    assert kinds(activity.read_events(str(tmp_path), kinds=["lost"])) == [("lost", None), ("back", None)]
    assert kinds(activity.read_events(str(tmp_path), kinds=["motion"])) == []


def test_a_record_with_keys_a_reader_does_not_know_is_read_all_the_same(tmp_path):
    path = tmp_path / f"{activity.day_of(T0)}.events.jsonl"
    path.write_text(json.dumps({"kind": "motion", "state": "end", "t": T0 + 9, "begin": T0, "seconds": 9,
                                "region": [0.1, 0.2, 0.3, 0.3]}) + "\n")
    assert activity.read_events(str(tmp_path))[0]["region"] == [0.1, 0.2, 0.3, 0.3]


def test_a_folder_that_cannot_be_made_leaves_the_record_in_memory(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("")
    a = fresh(str(blocker / "gate"))
    a.lost("the stream ended", T0)
    assert a.folder is None and kinds(a.events()) == [("lost", None)] and "events are not written" in caplog.text


def test_what_sara_status_says(clock):
    a = fresh(clock=clock)
    clock[0] = T0 + 200
    t = still_scene(a, 60)
    moving(a, t, 2.0)
    a.lost("the stream ended", T0 + 90)
    s = a.summary()
    assert (s["motion"], s["sound"], s["lost"], s["dir"]) == (1, 0, 1, None) and s["last"] == T0 + 90


def test_the_control_channel_s_request():
    a = fresh()
    t = still_scene(a, 60)
    moving(a, t, 2.0)
    a.lost("the stream ended", t + 10)
    reply = activity.answer(a, {"cmd": "events", "from": T0, "kinds": ["lost"]})
    assert reply["ok"] and kinds(reply["events"]) == [("lost", None)]
    assert kinds(activity.answer(a, {"cmd": "events"})["events"]) == [("motion", "end"), ("lost", None)]
    rows = activity.answer(a, {"cmd": "samples", "from": T0 + 10, "to": T0 + 19})["samples"]
    assert [r["t"] for r in rows] == list(range(int(T0) + 10, int(T0) + 20)) and rows[0]["pictures"] == 10
    assert not activity.answer(a, {"cmd": "events", "from": "noon"})["ok"]
    assert activity.answer(a, {"cmd": "events", "kinds": ["fox"]}) == {"ok": True, "events": [],     # (a note's kind)
                                                                    "going_on": []}
    fox = activity.answer(a, {"cmd": "events", "kinds": ["Fox!"]})
    assert fox["error"] == "bad_parameter" and "kinds are words" in fox["message"]


def test_a_picture_costs_little_time():
    """The decoder's thread hands every packet over: it must not notice.  (About 5 µs a packet on the
    24-core PC of December 2026; the bound here is for slow machines and busy test runners.)"""
    a = fresh()
    t = still_scene(a, 400)                                 # a full baseline
    n = 20000
    t0 = time.perf_counter()
    for i in range(n):
        a.video(130, False, t + i / 25)
    assert (time.perf_counter() - t0) / n < 100e-6


# ---------------------------------------------------------------- the decoder's thread

@pytest.fixture(scope="module")
def app():
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication([])


def camera_with_sound(folder, seconds=3):
    """A camera as a file: H.264 at 10 pictures a second (a key picture every 10) and AAC sound at -6 dBFS."""
    path = str(folder / "cam.ts")
    with av.open(path, "w", format="mpegts") as c:
        v = c.add_stream("libx264", rate=FPS)
        v.codec_context.width, v.codec_context.height, v.codec_context.pix_fmt = 160, 96, "yuv420p"
        v.codec_context.gop_size = 10
        v.codec_context.options = {"bf": "0", "preset": "ultrafast"}
        a = c.add_stream("aac", rate=16000)
        a.codec_context.layout = "mono"
        for i in range(seconds * FPS):
            f = av.VideoFrame.from_ndarray(np.full((96, 160, 3), (i * 7) % 255, np.uint8), format="rgb24")
            f.pts = i
            c.mux(v.encode(f.reformat(format="yuv420p")))
        for i in range(seconds * 16000 // 1024):
            s = av.AudioFrame.from_ndarray(np.full((1, 1024), 0.5, np.float32), format="fltp", layout="mono")
            s.sample_rate, s.pts = 16000, i * 1024
            c.mux(a.encode(s))
        c.mux(v.encode())
        c.mux(a.encode())
    return path


def test_the_worker_hands_over_every_packet_every_sound_frame_and_the_end_of_the_stream(app, tmp_path):
    from sara.videoworker import VideoWorker
    w = VideoWorker(str(tmp_path / "none.ts"), 30, False, None, True, None, recent=60)
    w.kept_only = True                      # nothing decodes the pictures: they are counted all the same
    # (a moment of these years: Windows' localtime takes no moment before 1970, which the 30 days before 0 are)
    w.activity = Activity(str(tmp_path / "events"), clock=lambda: 1.8e9)
    with av.open(camera_with_sound(tmp_path)) as c:
        w._stream_loop(c, "file")
    rows = w.activity.samples()
    assert sum(r["pictures"] for r in rows) == 30 and sum(r["key_bytes"] for r in rows) > 0 and sum(r["other_bytes"] for r in rows) > 0
    assert max(r["sound_dbfs"] for r in rows if r["sound_dbfs"] is not None) == pytest.approx(-6.0, abs=0.5)
    assert kinds(w.activity.events()) == [("lost", None)] and w.activity.events()[0]["reason"] == "the stream ended"
    assert any(n.endswith(".events.jsonl") for n in os.listdir(tmp_path / "events"))


def test_a_record_that_fails_is_not_the_camera_s_trouble(app, tmp_path, caplog):
    from sara.videoworker import VideoWorker
    w = VideoWorker(str(tmp_path / "none.ts"), 30, False, None, True, None)

    class Broken:
        def take(self, packet):
            raise ValueError("broken")
    w.activity = Broken()
    w._note("take", object())
    assert w.activity is None and "no longer recorded (sara events)" in caplog.text
    w._note("lost", "the stream ended")                    # nothing to hand it to: nothing happens


def test_the_rate_of_a_camera_that_has_just_started_is_counted_over_the_seconds_it_ran():
    """Over ten seconds of which it ran three it was a third of the camera's: what a window of `sara show` asks for
    when the camera was restarted."""
    now = [T0 + 0.5]
    a = Activity(None, clock=lambda: now[0])
    assert a.fps() is None
    rates = {}
    for i in range(25 * 20):
        now[0] = T0 + 0.5 + i / 25
        a.video(130, i % 50 == 0)
        rates[int(now[0] - T0)] = a.fps()
    assert rates[0] is None                                                  # half a second says nothing yet
    assert {rates[s] for s in range(2, 20)} == {25.0}
    now[0] += 6                                                             # it sends nothing for six seconds
    assert a.fps() == 11.2                                                  # (four whole seconds and a half one of ten)
