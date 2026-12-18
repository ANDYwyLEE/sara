#!/usr/bin/env python3
"""Run Sara's motion rule over the samples cameras wrote (`--events`), and print what it calls motion: events per
camera per hour, and every stretch it called active.  For choosing the rule's constants on real cameras without
running them again, and for seeing what a change of a constant would have done.

    python tools/motion_replay.py EVENTS_DIR [CAMERA ...] [--from WHEN] [--to WHEN] [--ratio R] [--floor B]
                                  [--base-s S] [--base-q Q] [--steady-s S] [--quiet S] [--plain] [--written]
                                  [--quiet-list]

EVENTS_DIR is the folder of the cameras' folders (`events/` under --output-dir, or --events-dir); CAMERA a folder's
name, every one without.  The rule replayed is activity.py's own (an Activity is fed each second's pictures as
the samples count them: one key picture of `key_bytes`, one of `largest_other_bytes` and the rest of
`other_bytes` shared out, and the second's `changed_cells`), so what it prints is what the camera would have
written from the same pictures.  Samples written by a Sara before 2026-12-12 have no `largest_other_bytes`: their
seconds are fed as pictures of one size, which makes the plain mean of the rule before (the tool says how many).
--plain replays the size rule as it was before then (the largest picture not left out, the median as baseline);
--written prints the motion events the cameras wrote instead (whatever rule they ran then).  To replay the rule
on a video file in place of samples: tools/picture_replay.py FILE --sizes."""
import argparse
import collections
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from sara import activity                 # noqa: E402
from sara import util                     # noqa: E402


def replay(folder, rule, start=None, end=None):
    """The motion records the rule makes of a camera's samples -> (end records, seconds with pictures, of them
    the seconds without largest_other_bytes)."""
    secs = activity.read_samples(folder, start, end)
    clock = [secs[0]["t"] if secs else 0.0]
    a = activity.Activity(None, rule=rule, clock=lambda: clock[0])
    a._conn = "up"                                  # (the samples hold no losses: a gap is a second without pictures)
    got = []                                        # (memory keeps an hour of records: these are all of them)
    keep = a._record
    a._record = lambda rec: (got.append(rec), keep(rec))
    seen = old = 0
    for s in secs:
        t, n = s["t"], s["pictures"]
        if n:
            seen += 1
            others = n - (1 if s["key_bytes"] else 0)
            sizes = []
            big = s.get("largest_other_bytes")
            if big is None:
                old += 1
            elif others:
                sizes, others = [big], others - 1
            rest = s["other_bytes"] - sum(sizes)
            each, extra = divmod(rest, others) if others else (0, 0)
            sizes += [each + (1 if j < extra else 0) for j in range(others)]
            i = 0
            if s["key_bytes"]:
                clock[0] = t + 0.001
                a.video(s["key_bytes"], True, clock[0])
                i = 1
            for j, size in enumerate(sizes):
                clock[0] = t + (i + j) / n + 0.001
                a.video(size, False, clock[0])
        if s.get("changed_cells") is not None:
            a.pictures(t + 0.002, s["changed_cells"], (0.0, 0.0, 1.0, 1.0))
    clock[0] = (secs[-1]["t"] + 3600) if secs else 0.0
    a.close()
    return [r for r in got if r["kind"] == "motion" and r.get("state") == "end"], seen, old


def written(folder, start=None, end=None):
    recs = activity.read_events(folder, start, end, kinds=["motion"])
    return [r for r in recs if r.get("state") == "end"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("events_dir")
    ap.add_argument("camera", nargs="*")
    ap.add_argument("--from", dest="start")
    ap.add_argument("--to", dest="end")
    ap.add_argument("--ratio", type=float)
    ap.add_argument("--floor", type=float)
    ap.add_argument("--base-s", type=float)
    ap.add_argument("--base-q", type=float)
    ap.add_argument("--steady-s", type=int)
    ap.add_argument("--quiet", type=float)
    ap.add_argument("--plain", action="store_true", help="the size rule before 2026-12-12: the second's largest "
                    "picture not left out, the median as baseline")
    ap.add_argument("--written", action="store_true", help="the motion events the cameras wrote, not a replay")
    ap.add_argument("--quiet-list", action="store_true", help="the counts alone, not every event")
    o = ap.parse_args(argv)
    start = util.parse_when(o.start) if o.start else None
    end = util.parse_when(o.end) if o.end else None
    rule = activity.Rule(ratio=o.ratio, floor=o.floor, base_s=o.base_s, steady_s=o.steady_s, quiet=o.quiet,
                         base_q=o.base_q, plain=o.plain)
    names = o.camera or sorted(n for n in os.listdir(o.events_dir) if os.path.isdir(os.path.join(o.events_dir, n)))
    if not o.written:
        print(activity.size_rule_text(rule))
    for name in names:
        folder = os.path.join(o.events_dir, name)
        old = 0
        if o.written:
            ends, seen = written(folder, start, end), None
        else:
            ends, seen, old = replay(folder, rule, start, end)
        active = sum(r.get("seconds") or 0.0 for r in ends)
        hours = collections.Counter(time.strftime("%H", time.localtime(activity.begin_of(r))) for r in ends)
        per_hour = " ".join(f"{h}h:{n}" for h, n in sorted(hours.items())) or "-"
        print(f"{name}: {len(ends)} events, {active:.0f} s active"
              + (f" of {seen} s with pictures" if seen is not None else "") + f"  [{per_hour}]")
        if old and not rule.plain:
            print(f"    {old} of these {seen} s have no largest_other_bytes (written by a Sara before 2026-12-12): "
                  "their mean is the plain one, the largest picture not left out")
        if o.quiet_list:
            continue
        for r in ends:
            b = activity.begin_of(r)
            peak = r.get("peak_ratio")
            print(f"    {time.strftime('%H:%M:%S', time.localtime(b))}  {r.get('seconds', 0):6.1f} s  "
                  f"{r.get('found_by', 'sizes'):8s} peak {peak if peak is not None else '-'}x "
                  f"base {r.get('base_bytes')} B" + ("  (cut, more)" if r.get("more") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
