"""What happened at a camera, written down while it happens: numbers for every second (samples) and the
begin and end of what Nova's simple rule calls an event (`nova events`, `nova samples`).

The decoder's thread hands every video packet here as it comes (its size, whether it begins a key picture,
the time), the level of every sound frame it decodes, and every change of the connection.  No picture is
decoded for it: the size of a picture the camera compressed says how much changed since the picture before,
and that is what the motion rule reads.

Samples, one a second: `t`, `pictures`, `key_bytes` of the key pictures, `other_bytes` of the others, and
`sound_dbfs` the loudest sound frame (None without sound); a file keeps them as a line a minute of arrays (`n`,
`k`, `b`, `a`).  Events: `motion` and `sound` with a begin and an end record, `lost` and `back` for the
connection.  A record's fields are api.py's (EVENT, SAMPLE): what a reply carries is written as it is.  The rule is simple on purpose, and a caller
can redo it from the samples: nothing is judged here that the numbers do not show.

In memory the last hour, always; on disk with --events (one line a minute of samples, one line a record),
the camera's process the only writer.  A moment is this computer's clock at the packet's arrival."""
import bisect
import json
import logging
import math
import os
import re
import threading
import time
from collections import deque

from api import stamp, moment       # a moment in a record: api.py's words (stamp: also the launcher's)

# ---------------------------------------------------------------------- the motion rule
# A picture that is not a key picture is as large as what changed since the one before.  Its baseline is the
# median size of such pictures over BASE_S, learned from the pictures that were not active; a picture is
# active above max(RATIO x baseline, baseline + FLOOR bytes), and a motion event begins with two active
# pictures within PAIR_S.  The test camera of December 2026 (1080p at 10 a second, x264, a still scene with
# the noise of a sensor, a moving picture of 320x320 for six seconds each minute): the still scene sent 230
# to 340 bytes a picture, the moving one 2.2 kB, 9.6 to 10.7 times its baseline; the user's empty rooms at
# night send ~130 bytes.  FLOOR keeps a camera whose still pictures are a hundred bytes from calling a few
# hundred more an event.  Each packet costs about 5 µs here (a 24-core PC).
RATIO = 3.0                 # NOVA_MOTION_RATIO
FLOOR = 400                 # NOVA_MOTION_FLOOR, bytes
PAIR_S = 1.0                # two active pictures within this begin an event (one is a camera's hiccup)
BASE_S = 300.0              # the baseline is the median of this many seconds of pictures that were not active
LEARN_N = 50                # pictures it needs before the first event
QUIET_S = 5.0               # NOVA_QUIET_S: an event ends after this long without an active picture / sound frame
MAX_S = 300.0               # NOVA_EVENT_MAX_S: an event this long is cut ("more": true) and the baseline learned anew
RELEARN_S = 60.0            # ... from this last stretch, active pictures and all: a change that stays ends by itself
# ---------------------------------------------------------------------- the sound rule
# A sound frame's level is the RMS of its samples in dBFS.  Its baseline is the median of the loudest frame of
# each second over BASE_S (the seconds without an active frame); a frame is active MARGIN dB above it and
# above SOUND_MIN_DB, two active frames within PAIR_S begin a `sound` event.  The test camera's G.711 sound:
# a room's noise at -52 dBFS, a tone for two seconds at -27.
MARGIN_DB = 12.0            # NOVA_SOUND_DB
SOUND_MIN_DB = -50.0        # quieter than this is no event whatever the baseline (digital silence is -100 here)
LEARN_SOUND_S = 30          # seconds of sound it needs before the first event
SILENCE_DB = -100.0         # the level of a frame of zeros (log10(0) has no number)
# ---------------------------------------------------------------------- memory and files
HOUR_S = 3600.0             # kept in memory, with or without --events
MAX_EVENTS = 5000           # records in memory at most (an hour of a camera that drops its connection often)
DAYS = 30                   # NOVA_EVENTS_DAYS: files of days older than this are removed by the camera's process
KINDS = ("motion", "sound", "lost", "back")
SAMPLES = "samples.jsonl"
EVENTS = "events.jsonl"
_DAY_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.(samples|events)\.jsonl$")


def _env_float(name, default, low=None):
    try:
        v = float(os.environ.get(name) or default)
    except ValueError:
        logging.warning(f"[Activity] {name}={os.environ.get(name)!r} is not a number; {default} is used")
        return default
    return default if low is not None and v < low else v


class Rule:
    """The constants of both rules, with the environment's overrides."""
    def __init__(self, ratio=None, floor=None, quiet=None, max_s=None, margin=None):
        self.ratio = _env_float("NOVA_MOTION_RATIO", RATIO, 1.0) if ratio is None else ratio
        self.floor = _env_float("NOVA_MOTION_FLOOR", FLOOR, 0.0) if floor is None else floor
        self.quiet = _env_float("NOVA_QUIET_S", QUIET_S, 0.5) if quiet is None else quiet
        self.max_s = _env_float("NOVA_EVENT_MAX_S", MAX_S, 10.0) if max_s is None else max_s
        self.margin = _env_float("NOVA_SOUND_DB", MARGIN_DB, 1.0) if margin is None else margin




def day_of(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def folder_name(camera_name):
    """The folder of a camera's files under events/ (and videos/): what NovaCore makes of its name."""
    return re.sub(r'[^\w.\-]+', '_', str(camera_name or "")).strip(".") or "camera"


def level_db(frame):
    """The RMS level of a decoded sound frame in dBFS, SILENCE_DB for a frame of zeros; None for a frame
    whose samples cannot be read."""
    import numpy as np
    try:
        pcm = frame.to_ndarray()
    except Exception:
        return None
    if not pcm.size:
        return None
    if pcm.dtype.kind == "f":
        x = pcm.astype(np.float64, copy=False)
    elif pcm.dtype == np.uint8:
        x = (pcm.astype(np.float64) - 128.0) / 128.0
    elif pcm.dtype.kind == "i":
        x = pcm.astype(np.float64) / float(1 << (8 * pcm.dtype.itemsize - 1))
    else:
        return None
    ms = float(np.mean(x * x))
    return SILENCE_DB if ms <= 1e-10 else max(SILENCE_DB, round(10.0 * math.log10(ms), 1))


def _median(values):
    s = sorted(values)
    n = len(s)
    return 0.0 if not n else s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


class _Open:
    """An event that has begun and not ended."""
    __slots__ = ("kind", "begin", "last", "peak", "n", "bytes", "base")

    def __init__(self, kind, begin, base):
        self.kind, self.begin, self.last, self.peak, self.n, self.bytes, self.base = kind, begin, begin, 0.0, 0, 0, base


class Activity:
    def __init__(self, folder=None, rule=None, clock=time.time):
        self.rule = rule or Rule()
        self._clock = clock
        self._lock = threading.Lock()   # the decoder's thread writes, the control channel reads
        self._last_t = 0.0
        # samples: the second being counted, the minute it belongs to, and the minutes before it
        self._minute = None             # {"t": minute start, "n": [60], "b", "k", "a"}
        self._minutes = deque()         # finished minutes of the last hour
        # motion
        self._learned = deque()         # (t, size) of non-key pictures that were not active, BASE_S back
        self._last_min = deque()        # (t, size) of every non-key picture, RELEARN_S back
        self._base = None               # the baseline in bytes; None until LEARN_N pictures are learned
        self._base_at = -1              # the second it was computed in
        self._pending = None            # the time of an active picture that may begin an event
        self._motion = None             # the open motion event
        # sound
        self._sound_learned = deque()   # (second, loudest level) of seconds without an active frame
        self._sound_base = None
        self._sound_pending = None
        self._sound = None
        self._sec_active = False        # the second being counted had an active sound frame
        # the connection: None before the first connection or failure, else "up" / "down"
        self._conn = None
        self._down_t = None
        self._events = deque()          # records of the last hour
        # on disk
        self.folder = folder
        self._days = int(_env_float("NOVA_EVENTS_DAYS", DAYS, 1))
        self._cleaned = None            # the day old files were last removed on
        self._write_failed = False
        if folder:
            try:
                os.makedirs(folder, mode=0o700, exist_ok=True)
            except OSError as e:
                logging.warning(f"[Activity] events are not written: cannot make {folder} ({e.strerror or e})")
                self.folder = None

    # ------------------------------------------------------------------ the decoder's thread
    def _now(self, t):
        t = max(self._clock() if t is None else float(t), self._last_t)    # a clock set back does not reorder them
        self._last_t = t
        return t

    def video(self, size, key, t=None):
        """A video packet: its bytes, whether it begins a key picture."""
        with self._lock:
            t = self._now(t)
            self._conn_up(t)
            slot = self._slot(t)
            m = self._minute
            m["n"][slot] += 1
            m["k" if key else "b"][slot] += int(size)
            if not key:
                self._picture(t, int(size))
            self._ends(t)

    def take(self, packet):
        """VideoWorker: a video packet as it came."""
        if packet.size:
            self.video(packet.size, packet.is_keyframe)

    def sound(self, level, t=None):
        """The level of a decoded sound frame in dBFS (level_db)."""
        if level is None:
            return
        with self._lock:
            t = self._now(t)
            slot = self._slot(t)
            m = self._minute
            a = m["a"][slot]
            m["a"][slot] = level if a is None else max(a, level)
            self._sound_frame(t, level)
            self._ends(t)

    def sound_frame(self, frame):
        """VideoWorker: a decoded sound frame."""
        self.sound(level_db(frame))

    def lost(self, reason, t=None):
        """The connection ended, or the camera could not be reached (`reason` says which).  Said once: the
        attempts after it that fail too are the same loss."""
        with self._lock:
            t = self._now(t)
            self._slot(t)
            if self._conn == "down":
                return
            self._conn, self._down_t = "down", t
            self._end_all(t, None)
            self._record({"kind": "lost", "t": round(t, 3), "time": stamp(t), "reason": str(reason)})
            self._flush_minute()

    def close(self):
        """The camera stops: open events end where their last activity was, the minute is written."""
        with self._lock:
            t = self._now(None)
            self._slot(t)
            self._end_all(t, "Nova stopped")
            self._flush_minute()

    def _conn_up(self, t):
        if self._conn == "up":
            return
        if self._conn == "down":
            self._record({"kind": "back", "t": round(t, 3), "time": stamp(t),
                          "seconds": round(t - self._down_t, 1)})
        self._conn = "up"

    # ------------------------------------------------------------------ samples
    def _slot(self, t):
        """The index of time t's second in the minute being counted; the minutes before it are finished."""
        sec = int(math.floor(t))
        start = sec - sec % 60
        m = self._minute
        if m is None or m["t"] != start:
            if m is not None:
                self._close_seconds(m, 60)
                self._finish_minute()
            self._minute = m = {"t": start, "n": [0] * 60, "b": [0] * 60, "k": [0] * 60, "a": [None] * 60,
                                "_done": 0}
        slot = sec - start
        self._close_seconds(m, slot)
        return slot

    def _close_seconds(self, m, upto):
        """The seconds of minute m before `upto` are over: the sound rule learns from them."""
        while m["_done"] < upto:
            i = m["_done"]
            a = m["a"][i]
            if a is not None and not self._sec_active:
                q = self._sound_learned
                q.append((m["t"] + i, a))
                while q and q[0][0] < m["t"] + i - BASE_S:
                    q.popleft()
                if len(q) >= LEARN_SOUND_S:
                    self._sound_base = _median(v for _, v in q)
            self._sec_active = False
            m["_done"] += 1

    def _finish_minute(self):
        m = self._minute
        line = {k: m[k] for k in ("t", "n", "b", "k", "a")}
        if any(line["n"]) or any(a is not None for a in line["a"]):
            self._minutes.append(line)
            self._write(SAMPLES, line, m["t"])
        while self._minutes and self._minutes[0]["t"] < m["t"] - HOUR_S:
            self._minutes.popleft()
        self._minute = None

    def _flush_minute(self):
        """Write the minute counted so far (the connection is gone, or the camera stops); counting goes on
        in the same minute where it was."""
        m = self._minute
        if m is None:
            return
        line = {k: list(m[k]) if k != "t" else m[k] for k in ("t", "n", "b", "k", "a")}
        if any(line["n"]) or any(a is not None for a in line["a"]):
            self._write(SAMPLES, line, m["t"])

    # ------------------------------------------------------------------ the motion rule
    def _picture(self, t, size):
        rule = self.rule
        sec = int(t)
        if sec != self._base_at:            # the median once a second: 25 pictures a second need no more
            self._base_at = sec
            self._base = _median(s for _, s in self._learned) if len(self._learned) >= LEARN_N else None
        base = self._base
        last = self._last_min
        last.append((t, size))
        while last[0][0] < t - RELEARN_S:
            last.popleft()
        active = base is not None and size > max(rule.ratio * base, base + rule.floor)
        if not active:
            q = self._learned
            q.append((t, size))
            while q[0][0] < t - BASE_S:
                q.popleft()
            return
        ratio = size / base if base > 0 else float(size)
        ev = self._motion
        if ev is None:
            p = self._pending
            if p is None or t - p[0] > PAIR_S:
                self._pending = (t, size, ratio)
                return
            ev = self._motion = _Open("motion", p[0], base)
            ev.n, ev.bytes, ev.peak = 1, p[1], p[2]
            self._pending = None
            self._record({"kind": "motion", "state": "begin", "t": round(ev.begin, 3), "time": stamp(ev.begin),
                          "from": moment(ev.begin), "base_bytes": round(base)})
        ev.last, ev.n, ev.bytes, ev.peak = t, ev.n + 1, ev.bytes + size, max(ev.peak, ratio)

    # ------------------------------------------------------------------ the sound rule
    def _sound_frame(self, t, level):
        base = self._sound_base
        if base is None or level <= max(base + self.rule.margin, SOUND_MIN_DB):
            return
        self._sec_active = True
        ev = self._sound
        if ev is None:
            p = self._sound_pending
            if p is None or t - p[0] > PAIR_S:
                self._sound_pending = (t, level)
                return
            ev = self._sound = _Open("sound", p[0], base)
            ev.n, ev.peak = 1, p[1]
            self._sound_pending = None
            self._record({"kind": "sound", "state": "begin", "t": round(ev.begin, 3), "time": stamp(ev.begin),
                          "from": moment(ev.begin), "base_dbfs": base})
        ev.last, ev.n, ev.peak = t, ev.n + 1, max(ev.peak, level)

    # ------------------------------------------------------------------ ends
    def _ends(self, t):
        """End what has been quiet for QUIET_S; cut what has gone on for MAX_S."""
        for ev in (self._motion, self._sound):
            if ev is None:
                continue
            if t - ev.last > self.rule.quiet:
                self._end(ev, ev.last, False)
            elif t - ev.begin >= self.rule.max_s:
                self._end(ev, t, True)

    def _end_all(self, t, note):
        for ev in (self._motion, self._sound):
            if ev is not None:
                self._end(ev, ev.last, False, note)
        self._pending = self._sound_pending = None

    def _end(self, ev, end, more, note=None):
        rec = {"kind": ev.kind, "state": "end", "t": round(end, 3), "time": stamp(end), "from": moment(ev.begin),
               "to": moment(end), "seconds": round(end - ev.begin, 1), "more": bool(more),
               "notes": [note] if note else []}
        if ev.kind == "motion":
            rec.update(base_bytes=round(ev.base), peak_ratio=round(ev.peak, 1), pictures=ev.n, bytes=ev.bytes)
            self._motion = None
            if more:
                # a change that stays (the light, the camera turned, day to night) is the picture now
                self._learned = deque(self._last_min)
                self._base_at = -1
        else:
            rec.update(base_dbfs=ev.base, peak_dbfs=ev.peak, sound_frames=ev.n)
            self._sound = None
            if more:
                m = self._minute
                self._sound_learned = deque((m["t"] + i, a) for i, a in enumerate(m["a"][:m["_done"]])
                                            if a is not None) if m else deque()
                self._sound_base = _median(v for _, v in self._sound_learned) if self._sound_learned else None
        self._record(rec)

    def _record(self, rec):
        q = self._events
        q.append(rec)
        while q and (len(q) > MAX_EVENTS or q[0]["t"] < rec["t"] - HOUR_S):
            q.popleft()
        self._write(EVENTS, rec, rec["t"])

    # ------------------------------------------------------------------ files
    def _write(self, what, obj, t):
        if not self.folder or self._write_failed:
            return
        day = day_of(t)
        path = os.path.join(self.folder, f"{day}.{what}")
        try:
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (json.dumps(obj, separators=(",", ":")) + "\n").encode())
            finally:
                os.close(fd)
        except OSError as e:
            self._write_failed = True
            logging.warning(f"[Activity] events are no longer written: {path}: {e.strerror or e}")
            return
        if self._cleaned != day:
            self._cleaned = day
            remove_old(self.folder, self._days, t)

    # ------------------------------------------------------------------ whoever asks
    def samples(self, start=None, end=None):
        """The seconds from start to end (None: the last hour, now) that memory holds, as records."""
        with self._lock:
            self._slot(self._now(None))
            lines = list(self._minutes)
            m = self._minute
            if m is not None:
                lines.append({k: list(m[k]) if k != "t" else m[k] for k in ("t", "n", "b", "k", "a")})
                upto = m["_done"] + 1
            else:
                upto = 60
        out = seconds_of(lines, start, end)
        if m is not None:                   # the seconds of this minute that have not come yet
            cut = m["t"] + upto
            out = [s for s in out if s["t"] < cut]
        return out

    def fps(self, seconds=10):
        """Pictures a second over the last `seconds` whole seconds; None when none came."""
        now = math.floor(self._clock())
        got = [s["pictures"] for s in self.samples(now - seconds, now - 1)]
        return round(sum(got) / float(seconds), 1) if any(got) else None

    def events(self, start=None, end=None, kinds=None, ends=False):
        """The records of memory from start to end; `ends`: without the begin records of events that ended."""
        with self._lock:
            self._slot(self._now(None))
            recs = list(self._events)
        return pick(recs, start, end, kinds, ends)

    def summary(self):
        """For `nova status`: the events of the last hour, {"motion": n, "sound": n, "lost": n, "last": t of
        the last one, "dir": the folder written to or None}."""
        with self._lock:
            recs = list(self._events)
            now = self._clock()
        counts = {k: 0 for k in ("motion", "sound", "lost")}
        last = None
        for r in recs:
            if r["kind"] in counts and r.get("state") != "end" and now - r["t"] <= HOUR_S:
                counts[r["kind"]] += 1
                last = r["t"]
        return {**counts, "last": last, "dir": self.folder}


# ---------------------------------------------------------------------- reading (memory and files alike)

def seconds_of(lines, start=None, end=None):
    """Minute lines -> one record a second (api.SAMPLE), from start to end."""
    out = []
    for line in lines:
        t0 = line.get("t")
        if not isinstance(t0, (int, float)):
            continue
        if (start is not None and t0 + 60 <= start) or (end is not None and t0 > end):
            continue
        for i in range(60):
            t = t0 + i
            if (start is not None and t < math.floor(start)) or (end is not None and t > end):
                continue
            try:
                out.append({"t": t, "time": stamp(t), "pictures": line["n"][i], "key_bytes": line["k"][i],
                            "other_bytes": line["b"][i], "sound_dbfs": line["a"][i]})
            except (KeyError, IndexError, TypeError):
                break
    out.sort(key=lambda s: s["t"])
    merged = []
    for s in out:                       # a minute written twice (the connection went in it): the later counts
        if merged and merged[-1]["t"] == s["t"]:
            merged[-1] = s
        else:
            merged.append(s)
    return merged


def begin_of(rec):
    """When an event began: its `from` (a file of before December 2026's contract: `begin`), else its own t."""
    f = rec.get("from")
    return f.get("t") if isinstance(f, dict) else rec.get("begin", rec.get("t"))


def pick(recs, start=None, end=None, kinds=None, ends=False):
    """The records from start to end of these kinds (lost takes back with it), in the order of their times.
    `ends`: an event that ended is its end record alone (a search wants what happened, once); one that has
    not ended is its begin record."""
    want = set(kinds or KINDS)
    if "lost" in want:
        want.add("back")
    out = [r for r in recs if isinstance(r, dict) and r.get("kind") in want and isinstance(r.get("t"), (int, float))
           and (start is None or r["t"] >= start)
           and (end is None or r["t"] <= end or (r.get("state") == "end" and (begin_of(r) or r["t"]) <= end))]
    if ends:
        ended = {(r["kind"], begin_of(r)) for r in out if r.get("state") == "end"}
        ended |= {(r["kind"], begin_of(r)) for r in recs if isinstance(r, dict) and r.get("state") == "end"}
        out = [r for r in out if r.get("state") != "begin" or (r["kind"], r["t"]) not in ended]
    out.sort(key=lambda r: r["t"])
    return out


def day_files(folder, what, start=None, end=None):
    """The files of `what` (SAMPLES, EVENTS) in a camera's folder for the days from start to end (a day
    before start too: an event that ended after midnight began the day before), oldest first."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    first = day_of(start - 86400) if start is not None else None
    last = day_of(end) if end is not None else None
    out = []
    for n in sorted(names):
        m = _DAY_FILE.match(n)
        if not m or n.split(".", 1)[1] != what:
            continue
        if (first and m.group(1) < first) or (last and m.group(1) > last):
            continue
        out.append(os.path.join(folder, n))
    return out


def read_lines(path):
    """The JSON objects of a file, one a line; a line that is not one (cut by a crash) is left out."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except OSError:
        pass
    return out


def read_samples(folder, start=None, end=None):
    lines = []
    for p in day_files(folder, SAMPLES, start, end):
        lines += read_lines(p)
    return seconds_of(lines, start, end)


def read_events(folder, start=None, end=None, kinds=None, ends=True):
    recs = []
    for p in day_files(folder, EVENTS, start, end):
        recs += read_lines(p)
    return pick(recs, start, end, kinds, ends)


def remove_old(folder, days, now=None):
    """Remove the files of days more than `days` before the day of `now`."""
    now = time.time() if now is None else now
    keep_from = day_of(now - days * 86400)
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for n in names:
        m = _DAY_FILE.match(n)
        if m and m.group(1) < keep_from:
            try:
                os.remove(os.path.join(folder, n))
            except OSError:
                pass


# ---------------------------------------------------------------------- a request from the control channel

def answer(activity, request):
    """`{"cmd": "events" | "samples", "from": T, "to": T, "kinds": [...]}` -> its reply, from memory."""
    from api import failure
    try:
        start, end = (None if request.get(k) is None else float(request[k]) for k in ("from", "to"))
    except (TypeError, ValueError):
        return failure("bad_parameter", "from and to are times in seconds.")
    if request.get("cmd") == "samples":
        return {"ok": True, "samples": activity.samples(start, end)}
    kinds = request.get("kinds")
    if kinds is not None and (not isinstance(kinds, list) or not set(kinds) <= set(KINDS)):
        return failure("bad_parameter", f"kinds are some of {', '.join(KINDS)}.")
    return {"ok": True, "events": activity.events(start, end, kinds, ends=bool(request.get("ends", True)))}
