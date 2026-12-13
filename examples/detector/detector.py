#!/usr/bin/env python3
"""A detector beside Sara: it watches one camera's pictures and leaves what it finds with the camera as notes.

    python3 detector.py gate              watch the camera `gate` and write a note for each thing it finds
    python3 detector.py gate --dry        print the notes it would write, write none
    python3 detector.py gate --sara "/opt/sara/sara -c /etc/sara/cameras.ini"

It uses three of Sara's commands and nothing else of Sara's (their pages: `sara api cameras`, `stream`, `note`):

    sara cameras ID --json    once at the start: does the camera keep event files, where notes go?
    sara stream ID --json     the camera's video, live, as Matroska on standard output; one JSON line on standard
                              error when it begins (where its time 0 is), one when it ends (why)
    sara note ID ...          one finding, written into the camera's event record: `sara events` gives it to every
                              program and AI agent that asks

The "model" is a stand-in: the grey difference between two pictures a few tenths of a second apart, and the box
around what changed. Put a real one into `detect()` below; nothing else needs to know.

Standard library, PyAV and numpy (both are Sara's own dependencies).
"""
import argparse
import json
import os
import queue
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time

import av
import numpy as np

BY = "example-detector"     # `--by` of every note: the same word every time, so that its notes can be found by it
QUIET_S = 1.0               # a thing has ended when no picture looked at has shown it for this long
LONGEST_S = 60.0            # a thing that goes on longer is noted in pieces of this length, so that none waits
FEWEST = 2                  # a thing seen in fewer pictures than this is not noted (a flicker, a jump in the video)
AGAIN_S = 5.0               # how long to wait before asking again for a stream that is busy or has no picture yet


# ------------------------------------------------------------------------------------------- the model's place
# A real detector calls its model here, with the same answer: a list of (kind, region, confidence, text), where
# kind is a word of a-z, 0-9 and _ (never `motion`, `sound`, `lost`, `back` or `note`: those are Sara's own),
# region is (left, top, width, height) as fractions of the picture, confidence 0 to 1 and text a short label.

SMALL = 160     # the difference is taken on the picture made about this many pixels wide
LEVEL = 24      # a pixel whose grey changed by more than this (of 255) has changed
AREA = 0.001    # and something changed where at least this share of the picture did

_before = None  # the picture the last call was given, made small and grey


def detect(picture):
    """picture: one picture as rows of pixels (height x width x 3, BGR, uint8) -> [(kind, region, confidence,
    text)]. The stand-in finds "something changed here" since the picture it was given before, by the
    simplest honest means; the box holds the thing where it was then and where it is now."""
    global _before
    step = max(1, picture.shape[1] // SMALL)
    grey = picture[::step, ::step].mean(axis=2)                    # every step-th pixel, its three colours' mean
    grey[1:-1, 1:-1] = sum(grey[1 + dy:grey.shape[0] - 1 + dy, 1 + dx:grey.shape[1] - 1 + dx]
                           for dy in (-1, 0, 1) for dx in (-1, 0, 1)) / 9   # each the mean of its 3x3: less noise
    before, _before = _before, grey
    if before is None or before.shape != grey.shape:
        return []
    changed = np.abs(grey - before) > LEVEL
    if changed.mean() < AREA:
        return []
    rows, cols = np.flatnonzero(changed.any(axis=1)), np.flatnonzero(changed.any(axis=0))
    top, bottom, left, right = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
    h, w = grey.shape
    region = (left / w, top / h, (right - left) / w, (bottom - top) / h)
    confidence = float(changed[top:bottom, left:right].mean())     # how much of the box changed
    return [("change", region, confidence, "something changed")]


def forget():
    """A stream begins: the next picture does not follow the last one given to detect() (a model that keeps
    nothing from picture to picture leaves this empty; a tracker forgets its tracks here)."""
    global _before
    _before = None
# ------------------------------------------------------------------------------------------------------------


def say(text):
    print(f"{time.strftime('%H:%M:%S')}  {text}", file=sys.stderr, flush=True)


class Thing:
    """One thing over the pictures that showed it: when it was first and last seen, and the picture it was seen
    best in (its moment, region, confidence and text go into the note)."""

    def __init__(self, kind, t, region, confidence, text):
        self.kind, self.first, self.last, self.pictures = kind, t, t, 0
        self.best = None
        self.saw(t, region, confidence, text)

    def saw(self, t, region, confidence, text):
        self.last, self.pictures = t, self.pictures + 1
        if self.best is None or confidence >= self.best[2]:
            self.best = (t, region, confidence, text)


class Things:
    """Turns findings in pictures into things: one note per thing, not per picture. A kind found in a picture
    goes on the thing of that kind that is open, or opens one; a thing ends when QUIET_S has passed without a
    picture that showed it, when it has gone on for LONGEST_S, or when the stream ends. One thing per kind at a
    time: telling two of a kind apart is a tracker's work (see the README)."""

    def __init__(self, notes):
        self.notes, self.open = notes, {}

    def look(self, t, findings):
        for kind, region, confidence, text in findings:
            if kind in self.open:
                self.open[kind].saw(t, region, confidence, text)
            else:
                self.open[kind] = Thing(kind, t, region, confidence, text)
        for kind, thing in list(self.open.items()):
            if t - thing.last >= QUIET_S or thing.last - thing.first >= LONGEST_S:
                self.end(kind)

    def end(self, kind):
        thing = self.open.pop(kind)
        if thing.pictures >= FEWEST:
            self.notes.put(thing)

    def end_all(self):
        for kind in list(self.open):
            self.end(kind)


class Notes:
    """Writes the notes, in a thread of its own: each `sara note` is a process (some 70 ms), and the stream is
    read on meanwhile (a reader more than 10 s behind the camera is dropped)."""

    def __init__(self, sara, camera, dry, stop):
        self.sara, self.camera, self.dry, self.stop = sara, camera, dry, stop
        self.q, self.refused = queue.Queue(), None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def put(self, thing):
        self.q.put(thing)

    def close(self):
        self.q.put(None)
        self.thread.join(30)

    def _run(self):
        while (thing := self.q.get()) is not None:
            if not self.refused:
                self._write(thing)

    def command(self, thing):
        t, (x, y, w, h), confidence, text = thing.best
        # --at: the picture it was seen best in, with that picture's region, so that `sara look ID --at T
        # --zoom REGION` shows it; the whole stretch in data, for `sara clip ID --from FROM --to TO`
        data = {"confidence": round(confidence, 2), "from": round(thing.first, 3), "to": round(thing.last, 3),
                "seconds": round(thing.last - thing.first, 1), "pictures": thing.pictures}
        return self.sara + ["note", self.camera, "--kind", thing.kind, "--by", BY, "--at", f"{t:.3f}",
                            "--region", f"{x:.4f},{y:.4f},{w:.4f},{h:.4f}", "--text", text,
                            "--data", json.dumps(data), "--json"]

    def _write(self, thing):
        cmd = self.command(thing)
        if self.dry:
            print(shlex.join(cmd), flush=True)
            return
        for _ in range(5):
            p = subprocess.run(cmd, capture_output=True, text=True)
            try:
                reply = json.loads(p.stdout.splitlines()[0])
            except (IndexError, ValueError):
                reply = {"ok": False, "error": "failed", "message": (p.stderr or p.stdout).strip()[-300:]}
            if reply.get("error") != "busy":            # busy: 10 notes in the last second; a second later again
                break
            time.sleep(1)
        if reply["ok"]:
            note = reply["note"]
            print(f"{note['time']}  {note['kind']} {note['region']}  {thing.last - thing.first:.1f} s, "
                  f"{thing.pictures} pictures, confidence {thing.best[2]:.2f}", flush=True)
        elif reply["error"] == "not_recorded":           # every note would be refused: stop
            self.refused = reply["message"]
            self.stop()
        else:
            say(f"a note was not written: {reply['error']}: {reply.get('message')}")


class Reader:
    """`sara stream`, read as the manual's page says: the first line on standard error, the video on standard
    output, the last line on standard error. stop() ends it from anywhere (a signal handler, another thread)."""

    def __init__(self, sara, camera, fps):
        self.sara, self.camera, self.every = sara, camera, 1.0 / fps
        self.p, self.stopping = None, threading.Event()

    def stop(self):
        self.stopping.set()
        p = self.p
        if p is not None and p.poll() is None and os.name != "nt":
            p.send_signal(signal.SIGTERM)       # it ends after a whole picture, with its last line: `closed`
        # (Windows has no SIGTERM a program can send: Pipe.read ends the video there, and watch() closes its end
        # of the pipe, which ends the stream the same way)

    def watch(self, since, look):
        """One stream, from `since` (a moment) or from now -> (why it ended, the moment of the last picture)."""
        cmd = self.sara + ["stream", self.camera, "--json"] + (["--from", f"{since:.3f}"] if since else [])
        self.p = p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        if self.stopping.is_set():
            self.stop()
        first = reply_line(p)
        if not first["ok"]:                     # no stream: this line alone, nothing on standard output
            p.kill()
            p.wait()
            return first["error"], first["message"], since
        start, last, next_t = first["start"]["t"], since, 0.0
        try:
            with av.open(Pipe(p.stdout, self.stopping), format="matroska") as c:
                video = c.streams.video[0]
                video.codec_context.thread_type = "AUTO"
                for frame in c.decode(video):
                    t = start + float(frame.pts * video.time_base)     # when its packet came to Sara: a WHEN
                    if since and round(t, 3) <= round(since, 3):
                        continue                # (from `since` it begins at the key picture before: seen already)
                    last = t
                    if t >= next_t:             # --fps: look at a picture every 1/fps s, decode them all
                        next_t = t + self.every - 0.005         # (a millisecond's rounding keeps the pace)
                        look(t, frame.to_ndarray(format="bgr24"))
        except (av.error.FFmpegError, OSError) as e:       # a stream cut short: its last line still says why
            if not self.stopping.is_set():
                say(f"the video broke off: {e}")
        if self.stopping.is_set() and os.name == "nt":
            p.stdout.close()                    # (Windows: the stream ends when its reader closes its end)
        end = reply_line(p)
        p.wait()
        return end.get("ended", "failed"), end["message"], last


class Pipe:
    """What PyAV reads the video from: read() alone, for on Windows a pipe says it can seek, and PyAV's seeks then
    fail. There a read also ends (the video's end) once stop() was asked, without waiting for the camera's next
    picture: a Python signal handler runs only after the read it came in, and Windows does not cut one short."""

    def __init__(self, f, stopping):
        self.f, self.stopping = f, stopping

    def read(self, n):
        if os.name != "nt":
            return self.f.read(n)
        import _winapi
        import msvcrt
        while not self.stopping.is_set():
            try:
                if _winapi.PeekNamedPipe(msvcrt.get_osfhandle(self.f.fileno()), 0)[0]:
                    return self.f.read(n)
            except OSError:                     # (the stream has ended: the read says so)
                return self.f.read(n)
            time.sleep(0.02)
        return b""


def reply_line(p):
    """One reply line of `sara stream`, from its standard error -> a dict. What is not one (no such command, a
    Sara without `stream`) comes as a failure."""
    line = p.stderr.readline()
    try:
        return json.loads(line)
    except ValueError:
        return {"ok": False, "error": "failed", "message": shlex.join(p.args) + " said: "
                + (line.decode(errors="replace").strip() or "nothing")}


def main():
    ap = argparse.ArgumentParser(description="An example detector beside Sara: notes what changes in a camera.")
    ap.add_argument("camera", help="the camera's id, as `sara cameras` lists it")
    ap.add_argument("--sara", default="sara", help="the command that runs Sara's launcher (default: sara)")
    ap.add_argument("--fps", type=float, default=5.0, help="pictures looked at a second (default: 5)")
    ap.add_argument("--dry", action="store_true", help="print the notes it would write, write none")
    args = ap.parse_args()
    sara = [w.strip('"') for w in shlex.split(args.sara, posix=os.name != "nt")]   # (Windows: backslashes)
    if not shutil.which(sara[0]):
        say(f"there is no command {sara[0]}: give Sara's launcher with --sara")
        return 2

    if not args.dry:                            # notes go into the camera's event files: does it keep them?
        p = subprocess.run(sara + ["cameras", args.camera, "--json"], capture_output=True, text=True)
        reply = json.loads(p.stdout.splitlines()[0]) if p.stdout.strip() else {"ok": False, "error": "failed",
                                                                                "message": p.stderr.strip()}
        if not reply["ok"]:
            say(f"{reply['error']}: {reply['message']}")
            return 2 if reply["error"] == "unknown_camera" else 1
        if not reply["events_on_disk"]:
            say(f"{args.camera} keeps no event files, and notes go into them: its owner adds --events to its "
                f"opts in cameras.ini and starts it again (or run this with --dry)")
            return 1

    reader = Reader(sara, args.camera, args.fps)
    notes = Notes(sara, args.camera, args.dry, reader.stop)
    things = Things(notes)
    for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)):    # (SIGBREAK: Windows' Ctrl-Break)
        if sig is not None:
            signal.signal(sig, lambda *_: reader.stop())
    say(f"watching {args.camera}, {args.fps:g} pictures a second" + (" (dry: no notes written)" * args.dry))

    since, code = None, 0
    while not reader.stopping.is_set():
        if since is None:                       # (from `since` the pictures go on where they stopped)
            forget()
        why, message, last = reader.watch(since, lambda t, picture: things.look(t, detect(picture)))
        things.end_all()                        # no more pictures: what was open has ended
        if reader.stopping.is_set():            # we ended it (a signal, or notes refused): its last line `closed`
            break
        say(f"the stream ended: {why}: {message}")
        if why == "fell_behind":                # this program was too slow: again from its last picture
            since = last
        elif why == "changed":                  # the camera's video changed at a reconnect: again, from now
            since = None
        elif why in ("busy", "no_pictures", "timeout"):    # its streams are taken, or no picture yet: soon again
            reader.stopping.wait(AGAIN_S)
        else:                                   # stopped / not_running (its owner starts it), closed by someone
            code = 2 if why in ("unknown_camera", "bad_parameter") else 1      # else, failed: give up
            break
    notes.close()
    if notes.refused:
        say(f"notes are refused: {notes.refused}")
        code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
