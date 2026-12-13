"""tools/picture_replay.py: the rule by pictures replayed over a video file (one made up here: a still scene, lights
that blink, a block that crosses it once)."""
import json
import os
import sys

import av
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import picture_replay                                   # noqa: E402
import test_keypictures as tk                           # noqa: E402

FPS, GOP = 10, 20


def video(path, seconds=120):
    """An .mp4 of the scene at 10 a second, a key picture every 2 s: the lights blink (two looks) all along, the
    block crosses 60-64 s."""
    rng = np.random.default_rng(3)
    with av.open(path, "w") as c:
        s = c.add_stream("libx264", rate=FPS)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = tk.W, tk.H, "yuv420p"
        s.codec_context.gop_size = GOP
        s.codec_context.options = {"bf": "0", "preset": "ultrafast", "sc_threshold": "0", "keyint_min": str(GOP)}
        on = False
        for i in range(seconds * FPS):
            if i % GOP == 0:
                on = rng.random() < 0.3
            scene = tk.lights(tk.SCENE, (0, 1, 2, 3) if on else ())
            t = i / FPS
            if 60 <= t < 64:
                scene = tk.with_block(scene, int(60 + (t - 60) * 100))
            f = tk.picture(tk.grain(scene, 2, i))
            f.pts = i
            for p in s.encode(f):
                c.mux(p)
        for p in s.encode():
            c.mux(p)


def test_a_file_s_events_as_lines_and_as_json(tmp_path, capsys):
    path = str(tmp_path / "scene.mp4")
    video(path)
    assert picture_replay.main([path, "--json"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    events, summary = lines[:-1], lines[-1]["summary"]
    assert summary["compared"] == 59 and summary["events"] == len(events)
    crossing = [e for e in events if 58 <= e["from"]["t"] <= 66]
    assert len(crossing) == 1 and crossing[0]["found_by"] == "pictures" and crossing[0]["region"]
    assert len(events) <= 2                             # the crossing, and at most the lights' first "on"

    assert picture_replay.main([path, "--old", "--start", "1797000000"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1].startswith("scene.mp4: ") and "old (no looks" in out[-1]
    assert len(out) - 1 > len(events)                   # the rule before the looks: the lights again and again


def test_a_file_that_is_not_video_is_said(tmp_path, capsys):
    path = tmp_path / "notes.txt"
    path.write_text("not a video")
    assert picture_replay.main([str(path)]) == 1
    assert "cannot be read as video" in capsys.readouterr().err
    assert picture_replay.main([str(tmp_path / "nothing.mkv")]) == 2


def test_the_size_rule_alone_on_a_file_decodes_nothing_and_says_its_rule(tmp_path, capsys):
    """--sizes-only replays the rule by sizes from the packets (no key picture decoded); --plain is that rule as it
    was before the second's largest picture was left out, with the same options as tools/motion_replay.py."""
    path = str(tmp_path / "scene.mp4")
    video(path, seconds=60)
    assert picture_replay.main([path, "--sizes-only", "--json", "--ratio", "3"]) == 0
    summary = json.loads(capsys.readouterr().out.splitlines()[-1])["summary"]
    assert summary["key_pictures"] == 0 and "without the second's largest" in summary["sizes"]
    assert "ratio 3" in summary["sizes"] and "baseline at 0.9" in summary["sizes"]
    assert picture_replay.main([path, "--sizes-only", "--plain"]) == 0
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith("scene.mp4: ") and "the rule before 2026-12-12" in last


BLINKER = (485, 45, 30)                 # x, y, side: a square in one cell (column 12, row 1) of the 640x360 picture
BLINKER_CELL = "0.75,0.1111,0.0625,0.1111"


def blinking_video(path, seconds=120, cross=60, part=None):
    """An .mp4 of the scene at 10 a second, a key picture every 2 s: a square that blinks at one key picture in
    three, to a level of its own (no look of it comes back: the rule finds it again and again), and a block that crosses
    the picture at y 180 from `cross` s for 4 s.  part (first, last): only those seconds go into the file, with
    timestamps from 0 (a camera's recording split into files)."""
    rng = np.random.default_rng(5)
    levels = [float(tk.SCENE[BLINKER[1], BLINKER[0]])]
    for _ in range(seconds // 2):
        levels.append(float(rng.integers(0, 256)) if rng.random() < 0.35 else levels[-1])
    x, y, side = BLINKER
    lo, hi = part or (0, seconds)
    with av.open(path, "w") as c:
        s = c.add_stream("libx264", rate=FPS)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = tk.W, tk.H, "yuv420p"
        s.codec_context.gop_size = GOP
        s.codec_context.options = {"bf": "0", "preset": "ultrafast", "sc_threshold": "0", "keyint_min": str(GOP)}
        for i in range(lo * FPS, hi * FPS):
            t = i / FPS
            scene = tk.SCENE.copy()
            scene[y:y + side, x:x + side] = levels[i // GOP]
            if cross <= t < cross + 4:
                scene = tk.with_block(scene, int(60 + (t - cross) * 100))
            f = tk.picture(tk.grain(scene, 2, i))
            f.pts = i - lo * FPS
            for p in s.encode(f):
                c.mux(p)
        for p in s.encode():
            c.mux(p)


def events_of(capsys):
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return lines[:-1], lines[-1]["summary"]


def test_an_ignored_region_is_tried_on_a_file(tmp_path, capsys):
    """--ignore (a camera's --motion-ignore) over the blinking square: the crossing is left, the square's events
    are gone; --area with the rest of the picture leaves the same."""
    path = str(tmp_path / "blink.mp4")
    blinking_video(path)
    assert picture_replay.main([path, "--json"]) == 0
    events, summary = events_of(capsys)
    assert summary["rule"]["watched_cells"] is None and summary["rule"]["ignore"] == []
    assert len(events) >= 5                             # the square, again and again, and the crossing
    assert picture_replay.main([path, "--json", "--ignore", BLINKER_CELL]) == 0
    kept, summary = events_of(capsys)
    assert summary["rule"]["watched_cells"] == 143 and summary["rule"]["ignore"] == [BLINKER_CELL]
    assert len(kept) == 1 and 58 <= kept[0]["from"]["t"] <= 66 and kept[0]["found_by"] == "pictures"
    x0, y0, w, h = (float(v) for v in kept[0]["region"].split(","))
    assert y0 >= 0.333 and y0 + h <= 0.778              # the block's rows, one cell wider (not the square's)
    rest = ["--area", "0,0,0.75,1", "--area", "0.8125,0,0.1875,1", "--area", "0.75,0,0.0625,0.1111",
            "--area", "0.75,0.2222,0.0625,0.7778"]
    assert picture_replay.main([path, "--json", *rest]) == 0
    same, summary = events_of(capsys)
    assert summary["rule"]["watched_cells"] == 143 and [e["from"] for e in same] == [e["from"] for e in kept]
    assert picture_replay.main([path, "--ignore", BLINKER_CELL]) == 0
    assert "143 of 144 cells watched" in capsys.readouterr().out.splitlines()[-1]


def test_regions_that_cannot_be_watched_are_refused(tmp_path, capsys):
    path = str(tmp_path / "blink.mp4")
    blinking_video(path, seconds=6)
    assert picture_replay.main([path, "--ignore", "0,0,1.5,1"]) == 2
    assert "--ignore '0,0,1.5,1': 1.5 is outside 0..1" in capsys.readouterr().err
    assert picture_replay.main([path, "--area", "0,0,0.5,1", "--ignore", "0,0,0.5,1"]) == 2
    assert "the areas and ignored regions of --area and --ignore leave no cell to watch" in capsys.readouterr().err


def test_several_files_are_one_camera_that_ran_through_them(tmp_path, capsys):
    """A camera's recording in two files: replayed together, the cells' looks and the comparison go on from the
    first file into the second, as at the camera: the same key pictures compared and the same events as the one
    file of the whole."""
    whole, a, b = (str(tmp_path / n) for n in ("whole.mp4", "a.mp4", "b.mp4"))
    blinking_video(whole, cross=62)
    blinking_video(a, cross=62, part=(0, 60))
    blinking_video(b, cross=62, part=(60, 120))
    assert picture_replay.main([whole, "--json", "--start", "1797000000"]) == 0
    one, s1 = events_of(capsys)
    assert picture_replay.main([a, b, "--json", "--start", "1797000000"]) == 0
    two, s2 = events_of(capsys)
    assert s2["file"] == "2 files" and s2["compared"] == s1["compared"] == 59
    # (the second file's timestamp 0 is where the first ended, 0.1 s after its last picture: it has no `date` tag)
    assert len(two) == len(one) >= 3
    assert all(abs(x["from"]["t"] - y["from"]["t"]) <= 0.15 and x["region"] == y["region"] for x, y in zip(two, one))
    assert picture_replay.main([a, b, "--ignore", BLINKER_CELL]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and lines[-1].startswith("2 files: 1 events") and "143 of 144 cells watched" in lines[-1]
