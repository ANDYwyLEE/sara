#!/usr/bin/env python3
"""Run Sara's motion rule over a video file, and print the motion events it makes of the file's key pictures
(and, with --sizes, of its packets' sizes): what a camera would have written in `sara events` had it sent that
video.  For a recording of your own
or a capture of `sara stream`: to see what the rule finds and misses in a scene before relying on it, and what a
change of a constant would do.

    python tools/picture_replay.py FILE [--start WHEN] [--json] [--cells] [--old] [--sizes] [--sizes-only]
                                   [--looks N] [--alike A] [--forget S] [--pad N] [--cell-level L]
                                   [--ratio R] [--floor B] [--base-s S] [--base-q Q] [--steady-s S] [--plain]
                                   [--quiet S]

FILE is any video file FFmpeg opens (a Sara recording, a `sara stream` capture, an .mp4).  Only its key pictures
are decoded: half an hour of a 1080p camera that sends one every 2 s took 6 s (H.264) and 37 s (HEVC) on a
24-core PC (December 2026).  Times are seconds
into the file, or moments where --start gives the moment of its timestamp 0 (for a `sara stream` capture the
`start` of its first line; seconds since 1970 or what `sara events --from` takes).  The rule replayed is Sara's own
(keypictures.py compares, activity.py makes the events), so what it prints is what the camera would have written
from the same key pictures; --sizes adds the rule by sizes, from the packets' sizes as the camera would have
counted them in its samples (each packet at the second of its timestamp: give --start for the seconds of the
clock, which is where a camera's seconds begin), and --sizes-only runs that alone and decodes nothing (half an
hour of a 25-a-second camera in a few seconds).  --ratio, --floor, --base-s, --base-q, --steady-s and --plain
are the size rule's, as tools/motion_replay.py takes them (which replays the samples cameras wrote, not a file).

--old replays the rule as it was before cells remembered their looks (no looks, the region not widened, a cell
that changes at most key pictures muted whenever that begins).  --cells prints every key picture that had changed
cells: how many changed, how many of them counted (not a look the cell remembers, not a clock), and their
rectangle.  --json prints one
JSON object a line: each event's end record as `sara events --json` gives it, then a summary."""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import activity                 # noqa: E402
import api                      # noqa: E402
import keypictures as kp        # noqa: E402
import util                     # noqa: E402


def replay(path, start=0.0, old=False, looks=None, forget_s=None, pad=None, cell_level=None, quiet=None,
           sizes=False, each=None, alike=None, rule=None, pictures=True):
    """The motion end records the rule makes of a file's key pictures -> (records, summary).  each(t, cells,
    changed, region) is called for every key picture compared.  `rule`: an activity.Rule (its quiet is `quiet`
    where that is given); `pictures` False: the key pictures are not decoded (with `sizes`, the size rule alone)."""
    import av
    if old:
        looks, pad = 0, 0
    k = kp.KeyPictures(lambda *a: None, looks=looks, forget_s=forget_s, pad=pad, mute_later=old, alike=alike)
    clock = [start]
    rule = rule or activity.Rule()
    if quiet is not None:
        rule.quiet = quiet
    a = activity.Activity(None, rule=rule, clock=lambda: clock[0])
    got = []
    keep = a._record
    a._record = lambda rec: (got.append(rec), keep(rec))
    summary = {"file": os.path.basename(path), "key_pictures": 0, "compared": 0, "seconds": 0.0,
               "decode_ms": 0.0, "small_ms": 0.0, "judge_ms": 0.0}
    if cell_level is not None:
        os.environ["SARA_MOTION_CELL_LEVEL"] = str(cell_level)      # (read by keypictures.cell_level)
    level = kp.cell_level()
    with av.open(path) as c:
        s = c.streams.video[0]
        s.codec_context.skip_frame = "NONKEY"
        s.codec_context.thread_type = "SLICE"       # (frame threads would hand pictures back later than their packet)
        prev, first = None, None
        for packet in c.demux(s):
            if packet.pts is None or not packet.size:
                continue
            t = start + float(packet.pts * packet.time_base)
            first = t if first is None else first
            clock[0] = max(clock[0], t)
            if packet.is_keyframe or sizes:
                a.video(packet.size, packet.is_keyframe, t)
            if not packet.is_keyframe or not pictures:
                continue
            b = time.perf_counter()
            frames = [f for f in s.codec_context.decode(packet) if f.width]
            summary["decode_ms"] += (time.perf_counter() - b) * 1000
            if not frames:
                continue
            b = time.perf_counter()
            pic = kp.small(frames[-1])
            summary["small_ms"] += (time.perf_counter() - b) * 1000
            summary["key_pictures"] += 1
            if prev is not None:
                b = time.perf_counter()
                cells, region = k.judge(prev, pic, t)
                summary["judge_ms"] += (time.perf_counter() - b) * 1000
                summary["compared"] += 1
                a.pictures(t, cells, region)
                if each is not None:
                    each(t, cells, int(kp.changed(prev, pic).sum()), region)
            prev = pic
        summary["seconds"] = round((clock[0] - first) if first is not None else 0.0, 1)
    clock[0] += 3600
    a.close()
    n = max(1, summary["compared"])
    for key in ("decode_ms", "small_ms", "judge_ms"):
        summary[key] = round(summary[key] / n, 2)       # per key picture
    summary["looks_kb"] = round(k.looks.pix.nbytes / 1024 + k.looks.seen.nbytes / 1024, 1) \
        if k.looks is not None and not k.looks.empty() else 0
    ends = [r for r in got if r["kind"] == "motion" and r.get("state") == "end"]
    summary["events"] = len(ends)
    summary["sizes"] = activity.size_rule_text(rule) if sizes else None
    summary["rule"] = {"old": bool(old), "looks": 0 if k.looks is None else k.looks.n,
                       "forget_s": None if k.looks is None else k.looks.forget,
                       "alike": None if k.looks is None else k.looks.alike, "pad": k.pad,
                       "cell_level": level, "quiet_s": a.rule.quiet}
    return ends, summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("--start", help="the moment of the file's timestamp 0 (else seconds into the file)")
    ap.add_argument("--json", action="store_true", help="one JSON object a line")
    ap.add_argument("--cells", action="store_true", help="every key picture with changed cells, too")
    ap.add_argument("--old", action="store_true", help="the rule before cells remembered their looks")
    ap.add_argument("--sizes", action="store_true", help="the rule by sizes too")
    ap.add_argument("--sizes-only", action="store_true", help="the rule by sizes alone, no picture decoded")
    ap.add_argument("--looks", type=int, help=f"looks a cell remembers ({api.PICTURE_LOOKS}; 0: none)")
    ap.add_argument("--alike", type=float, help=f"a look this many times a cell's level from a remembered one is "
                    f"it ({api.PICTURE_ALIKE:g})")
    ap.add_argument("--forget", type=float, help=f"seconds a look unseen is kept ({api.PICTURE_FORGET_S})")
    ap.add_argument("--pad", type=int, help=f"cells the region is widened by ({api.PICTURE_PAD})")
    ap.add_argument("--cell-level", type=float, help=f"a cell's level of change ({api.PICTURE_CELL_LEVEL:g})")
    ap.add_argument("--ratio", type=float, help=f"sizes: a second is active above this many times the baseline "
                    f"({api.MOTION_RATIO:g})")
    ap.add_argument("--floor", type=float, help=f"sizes: ... and this many bytes above it ({api.MOTION_FLOOR})")
    ap.add_argument("--base-s", type=float, help=f"sizes: the baseline's still seconds ({api.MOTION_BASE_S})")
    ap.add_argument("--base-q", type=float, help=f"sizes: how far up their sorted means the baseline is "
                    f"({api.MOTION_BASE_Q:g}; 0.5: the median)")
    ap.add_argument("--steady-s", type=int, help=f"sizes: seconds of a level that stays ({api.MOTION_STEADY_S})")
    ap.add_argument("--plain", action="store_true", help="sizes: the rule before 2026-12-12 (the second's largest "
                    "picture not left out, the median as baseline)")
    ap.add_argument("--quiet", type=float, help=f"seconds an event ends after ({api.MOTION_QUIET_S:g})")
    o = ap.parse_args(argv)
    if not os.path.isfile(o.file):
        print(f"{o.file}: no such file", file=sys.stderr)
        return 2
    start = util.parse_when(o.start) if o.start else 0.0

    def when(t):
        return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t * 10) % 10}" if o.start else f"{t:8.1f}"

    def each(t, cells, changed, region):
        if not changed:
            return
        line = {"t": round(t, 3), "cells": cells, "changed": changed,
                "region": None if region is None else api.region_text(region)}
        print(json.dumps(line) if o.json else
              f"  key picture {when(t)}  changed {changed:3d}  counted {cells:3d}  {line['region'] or '-'}")
    rule = activity.Rule(ratio=o.ratio, floor=o.floor, base_s=o.base_s, base_q=o.base_q, steady_s=o.steady_s,
                         plain=o.plain)
    try:
        ends, summary = replay(o.file, start, o.old, o.looks, o.forget, o.pad, o.cell_level, o.quiet,
                               o.sizes or o.sizes_only, each if o.cells else None, o.alike, rule, not o.sizes_only)
    except Exception as e:
        print(f"{o.file}: cannot be read as video ({type(e).__name__}: {e})", file=sys.stderr)
        return 1
    for r in ends:
        if o.json:
            print(json.dumps(r))
        else:
            at = when(r["region_at"]["t"]) if r["region_at"] else "-"
            peak = f"peak {r['peak_ratio']}x" if r["peak_ratio"] else "-"
            print(f"{when(r['from']['t'])}  {r['seconds']:6.1f} s  {r['found_by']:8s} key pictures "
                  f"{r['key_pictures']:3d}  region {r['region'] or '-'}  at {at}  sizes {peak}")
    if o.json:
        print(json.dumps({"summary": summary}))
    elif o.sizes_only:
        print(f"{summary['file']}: {summary['events']} events in {summary['seconds']:.0f} s; {summary['sizes']}")
    else:
        r = summary["rule"]
        print(f"{summary['file']}: {summary['events']} events in {summary['seconds']:.0f} s, "
              f"{summary['compared']} key pictures compared; rule: "
              + ("old (no looks, no widening), " if r["old"] else
                 f"looks {r['looks']}, alike {r['alike']:g}, forget {r['forget_s']:g} s, pad {r['pad']}, ")
              + f"cell level {r['cell_level']:g}, quiet {r['quiet_s']:g} s; per key picture: "
              f"decode {summary['decode_ms']} ms, made small {summary['small_ms']} ms, compared "
              f"{summary['judge_ms']} ms; looks kept {summary['looks_kb']} kB")
        if summary["sizes"]:
            print(summary["sizes"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
