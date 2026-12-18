"""tools/motion_replay.py: the motion rule replayed over the samples a camera wrote (made up here), and over samples
of a Sara before `largest_other_bytes`."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

from sara import activity                                         # noqa: E402
import motion_replay                                    # noqa: E402
import test_activity as ta                              # noqa: E402


def written(folder, beat=True):
    """Ten minutes of a still camera at 20 a second, 130 B a picture, that sends a picture of 20 kB every 20 s (a
    beat), and something that moves for 3 s at minute 6 (every picture 3 kB)."""
    a = activity.Activity(str(folder), rule=activity.Rule(), clock=lambda: 0.0)
    t = ta.beat_camera(a, 360, 20, 130, 20, 20000 if beat else 130)
    t = ta.moving(a, t, 3.0, fps=20)
    ta.beat_camera(a, 240, 20, 130, 20, 20000 if beat else 130, start=t, seed=9)
    a.close()


def test_the_samples_replay_finds_what_the_camera_found(tmp_path, capsys):
    """The tool feeds each second's key picture, its largest other picture and the rest shared out: the rule leaves
    out the same largest picture the camera left out, so the beat is silent and the motion found."""
    folder = tmp_path / "events" / "cam"
    written(folder)
    ends, seen, old = motion_replay.replay(str(folder), activity.Rule())
    assert len(ends) == 1 and abs(ends[0]["from"]["t"] - (ta.T0 + 360)) <= 1 and old == 0 and seen >= 600
    plain, _, _ = motion_replay.replay(str(folder), activity.Rule(plain=True))
    assert len(plain) > 10                                  # the rule before: the beat again and again
    assert motion_replay.main([str(tmp_path / "events"), "--quiet-list"]) == 0
    out = capsys.readouterr().out
    assert "cam: 1 events" in out and "without the second's largest" in out and "no largest_other_bytes" not in out


def test_samples_of_a_sara_before_the_largest_picture_replay_with_the_plain_mean_and_the_tool_says_so(tmp_path,
                                                                                                     capsys):
    folder = tmp_path / "events" / "cam"
    written(folder, beat=False)
    path = folder / f"{activity.day_of(ta.T0)}.samples.jsonl"
    lines = [json.loads(x) for x in open(path)]
    with open(path, "w") as f:                              # as a Sara before 2026-12-12 wrote them
        for line in lines:
            line.pop("l")
            f.write(json.dumps(line) + "\n")
    assert all(s["largest_other_bytes"] is None for s in activity.read_samples(str(folder)))
    ends, seen, old = motion_replay.replay(str(folder), activity.Rule())
    assert old == seen and len(ends) == 1
    assert motion_replay.main([str(tmp_path / "events"), "cam"]) == 0
    out = capsys.readouterr().out
    assert f"{seen} of these {seen} s have no largest_other_bytes" in out and "plain one" in out
