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
