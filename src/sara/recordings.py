"""A camera's recordings on disk as a source of pictures (`sara look`, `sara clip`): what memory (recent.py)
no longer holds, the files under videos/NAME/ still may.

What is here:
  - the names of the files the recorder writes (recorder.py names them with these functions): a finished
    segment YYYYMMDD_HHMM_HHMM.mp4 (its first and last minute on this computer's clock), one a crash left
    YYYYMMDD_HHMM_recovered.mp4 (the minute it was last written to), the one being written NAME_output.mp4;
    a name that is taken gets _1, _2, ...
  - the moment a file begins.  Since December 2026 the recorder writes it into the file: the MP4's `date`
    tag (what players show as the recording's date) is when the file's first picture came to this computer,
    to the microsecond.  An older file says it in its name to the minute; its modification time is when it
    was last written to, its length how long before that it began (a file is closed a moment after the
    packet that ends it came, so the two agree to a fraction of a second where the name agrees, and the
    name's minute bounds them where it does not).
  - an index of a folder that reads names and sizes alone (a month of files at 30 min is 1500 names), and a
    reader that opens the files a request needs: the packets of a stretch, each with the moment its picture
    came (`t`), in the form recent.py and clip.py make stills, sheets and clips of.

The time of a picture in a file is the file's beginning + its timestamp, less the first picture's: the
recorder's timeline (avwriter._Timeline) follows the time each packet came and keeps an outage as a gap.
Within a file the times are the camera's own, which keep the distance between pictures exactly; a camera's
clock that runs a little fast or slow against this computer's moves the end of a 30-minute file by about as
much as it differs (tens of milliseconds for a good one).

Nothing here writes, moves or deletes a file.  No Qt; PyAV is imported when a file is opened."""
import bisect
import datetime
import logging
import os
import re
import threading
import time

from .util import short_err

START_TAG = "date"              # the MP4 tag the recorder writes a file's first picture's moment into
TEMP_SUFFIX = "_output"         # NAME_output.mp4: the file being written (recorder._temp_path)
RECOVERED = "_recovered"        # YYYYMMDD_HHMM_recovered.mp4: a file a crash left (recorder._recover_leftovers)
EXTENSIONS = (".mp4", ".mov", ".mkv", ".ts")
GROWING_S = 120.0               # a NAME_output file written to this recently is being written now
EARLY_S = 1.0                   # as recent.EARLY_S: a moment this much before the first picture is that picture

_NAME = re.compile(r"^(\d{8})_(\d{4})(?:_(\d{4})|" + RECOVERED + r")(?:_\d+)?$")


# ---------------------------------------------------------------------- the names (recorder.py uses these)

def segment_stem(start_ts, end_ts):
    """20261212_0213_0243: a finished segment's name without its extension, its first and last minute."""
    return (time.strftime("%Y%m%d_%H%M", time.localtime(start_ts)) + "_"
            + time.strftime("%H%M", time.localtime(end_ts)))


def recovered_stem(mtime):
    """20261212_0213_recovered: a file a crash left, by the minute it was last written to."""
    return time.strftime("%Y%m%d_%H%M", time.localtime(mtime)) + RECOVERED


def temp_stem(url_name):
    """The name of the file being written, without its extension."""
    return f"{url_name}{TEMP_SUFFIX}"


def start_text(t):
    """The `date` tag of a file whose first picture came at t: ISO 8601 in UTC, to the microsecond."""
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def start_of_text(text):
    """The moment of a `date` tag that start_text wrote; None for any other (a date a user set, a day)."""
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)\.(\d{6})Z", str(text or "").strip())
    if not m:
        return None
    y, mo, d, h, mi, s, us = (int(v) for v in m.groups())
    try:
        return datetime.datetime(y, mo, d, h, mi, s, us, datetime.timezone.utc).timestamp()
    except ValueError:
        return None


def rewrite_start(path, old, new):
    """The recorder's own correction of a file it writes: its `date` tag from moment old to moment new, in
    place (the same number of characters, found once in the header).  True when done."""
    a, b = start_text(old).encode(), start_text(new).encode()
    if len(a) != len(b):
        return False
    try:
        with open(path, "r+b") as f:
            head = f.read(65536)
            i = head.find(a)
            if i < 0 or head.find(a, i + 1) >= 0:
                return False
            f.seek(i)
            f.write(b)
        return True
    except OSError:
        return False


def name_minute(stem):
    """(the first minute a segment's name says, as time.time() counts; the last minute's, or None) for the
    name of a finished or recovered segment; None for another name."""
    m = _NAME.match(stem)
    if not m:
        return None
    day, hm, end = m.groups()
    try:
        lo = time.mktime(time.strptime(day + hm, "%Y%m%d%H%M"))
    except (ValueError, OverflowError):
        return None
    if end is None:
        return lo, None
    hi = time.mktime(time.strptime(day + end, "%Y%m%d%H%M"))
    while hi < lo:
        hi += 86400                     # past midnight (a day or more: the next file's start bounds it)
    return lo, hi


def head_start(path, size=65536):
    """The `date` tag start_text wrote, read from the head of an MP4 without PyAV (the recorder's files have
    their header first, `empty_moov`: an iTunes-style ©day atom of the moov); None where there is none."""
    try:
        with open(path, "rb") as f:
            head = f.read(size)
    except OSError:
        return None
    i = head.find(b"\xa9day")
    if i < 0 or head[i + 8:i + 12] != b"data":
        return None
    n = int.from_bytes(head[i + 4:i + 8], "big")         # the data atom: size, "data", type, locale, the text
    return start_of_text(head[i + 20:i + 4 + n].decode("ascii", "replace"))


# ---------------------------------------------------------------------- the index: names, sizes, times of change

class Segment:
    """A file of a camera's folder as its name and the system know it, nothing opened: `lo` the earliest its
    first picture can have come, `hi` the latest its last one can have (when it was last written to)."""
    __slots__ = ("path", "name", "lo", "hi", "bytes", "growing", "recovered")

    def __init__(self, path, name, lo, hi, size, growing=False, recovered=False):
        self.path, self.name, self.lo, self.hi, self.bytes = path, name, lo, hi, size
        self.growing, self.recovered = growing, recovered

    def __repr__(self):
        return f"Segment({self.name}, {self.lo:.0f}..{self.hi:.0f})"


def index(folder, now=None):
    """The segments of a camera's recording folder, oldest first: [Segment].  Names and the system's facts
    alone: 5000 files took {INDEX_MS} ms (see the CHANGELOG)."""
    now = time.time() if now is None else now
    out = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return out
    for e in entries:
        stem, ext = os.path.splitext(e.name)
        if ext.lower() not in EXTENSIONS or e.name.startswith("."):
            continue
        try:
            # (Windows: a listing gives the size and time of a file being written as they were when it was opened,
            # 0 bytes; the file itself has them)
            st = os.stat(e.path) if os.name == "nt" and TEMP_SUFFIX in stem else e.stat()
            if not e.is_file():
                continue
        except OSError:
            continue
        mtime, size = st.st_mtime, st.st_size
        if size < 1024:
            continue                    # a header at most: nothing to show yet
        minute = name_minute(stem)
        if minute is not None:
            lo, _ = minute
            recovered = stem.split("_")[2:3] == [RECOVERED[1:]]
            if recovered:
                lo = 0.0                # (named by its last write: it began any time before)
            out.append(Segment(e.path, e.name, lo, mtime, size, recovered=recovered))
        elif TEMP_SUFFIX in stem:
            # being written (or left by a crash, until the camera records again): its start is in it (an older
            # one's after the file before it, below)
            out.append(Segment(e.path, e.name, head_start(e.path) or 0.0, mtime, size,
                               growing=now - mtime < GROWING_S))
    out.sort(key=lambda s: (s.hi, s.name))
    # a file that names no beginning began after the one before it ended
    prev_hi = 0.0
    for s in out:
        if s.lo == 0.0:
            s.lo = prev_hi
        prev_hi = max(prev_hi, s.hi)
    out.sort(key=lambda s: (s.lo, s.hi))
    return out


def summary(segments, now=None):
    """`recorded` of `sara cameras` (api.py): {"from", "to", "bytes", "files"} by the names alone; None without
    a file.  `from` is the first file's first minute (to the second once the file is opened by a request)."""
    from .api import moment
    if not segments:
        return None
    first = opened_start(segments[0]) or head_start(segments[0].path)
    b = max(s.hi for s in segments)
    a = first if first is not None else (segments[0].lo or b)
    return {"from": moment(a), "to": moment(b), "seconds": round(b - a, 1),
            "bytes": sum(s.bytes for s in segments), "files": len(segments)}


# ---------------------------------------------------------------------- an opened file

class Opened:
    """What a request needs of a file: when its first picture came (`start`; `exact`: from its tag, else
    estimated), its first picture's timestamp, its length, its video's connection (recent._Conn) and its
    streams.  Kept by path, size and time of change (a sara serve asked twice opens a file once)."""
    __slots__ = ("path", "start", "exact", "pts0", "tb", "seconds", "conn", "codec", "audio", "encoder", "key")

    @property
    def end(self):
        return self.start + self.seconds


_opened = {}
_opened_lock = threading.Lock()
KEEP_OPENED = 256


def opened_start(seg):
    """The start of a segment opened before (by this process), else None: nothing is opened for it."""
    with _opened_lock:
        o = _opened.get(seg.path)
    return o.start if o is not None and o.key == (seg.bytes, seg.hi) else None


def open_segment(seg):
    """Opened for a Segment; raises recent.LookError (failed) where the file cannot be read."""
    with _opened_lock:
        o = _opened.get(seg.path)
    if o is not None and o.key == (seg.bytes, seg.hi):
        return o
    import av
    from .recent import LookError, _Conn
    try:
        with av.open(seg.path) as c:
            o = _read_facts(c, seg)
    except av.error.FFmpegError as e:
        raise LookError(f"the recording {seg.name} cannot be read: {short_err(e)}", "failed") from e
    except (StopIteration, IndexError):
        raise LookError(f"the recording {seg.name} has no picture yet", "no_pictures") from None
    with _opened_lock:
        _opened[seg.path] = o
        while len(_opened) > KEEP_OPENED:
            _opened.pop(next(iter(_opened)))
    return o


def _read_facts(c, seg):
    from .recent import _Conn
    v = c.streams.video[0]
    first = next(p for p in c.demux(v) if p.size and p.pts is not None)
    o = Opened()
    o.path, o.key, o.tb = seg.path, (seg.bytes, seg.hi), v.time_base
    o.pts0 = first.pts
    o.conn = _Conn(v)
    o.codec = o.conn.codec
    o.audio = next((s.codec_context.name for s in c.streams.audio), None)
    # the stream's own `encoder`, which Sara's recorder writes where it encodes (Lavc...: FFmpeg's default)
    enc = v.metadata.get("encoder") or ""
    o.encoder = enc if enc and not enc.startswith("Lav") else None
    if c.duration:
        o.seconds = c.duration / 1e6 - float((first.pts - (v.start_time or first.pts)) * v.time_base)
    else:
        o.seconds = float((v.duration or 0) * v.time_base)
    o.seconds = max(0.0, o.seconds)
    exact = start_of_text(c.metadata.get(START_TAG) or c.metadata.get(START_TAG.upper()))
    o.exact = exact is not None
    if exact is not None:
        o.start = exact
    else:
        # an older file: when it was last written to, less its length, inside the minute its name says
        o.start = seg.hi - o.seconds
        minute = name_minute(os.path.splitext(seg.name)[0])
        if minute is not None and not seg.recovered:
            o.start = min(max(o.start, minute[0]), minute[0] + 59.999)
    return o


# ---------------------------------------------------------------------- packets of a stretch

class Source:
    """A camera's recordings as packets for recent.look_kept and clip.make: `around(moments)` for stills and
    sheets (the key picture interval of each moment), `stretch(a, b)` for a clip (one file's).  `notes` says
    what a reply should (an older file's start, to a second or so)."""

    def __init__(self, folder, now=None):
        self.folder = folder
        self.unreadable = None          # the name of a file being written that cannot be read yet
        self.segments = index(folder, now)
        self.notes = []
        self._los = [s.lo for s in self.segments]

    def __bool__(self):
        return bool(self.segments)

    def candidates(self, t):
        """The segments that may hold moment t, nearest first."""
        i = bisect.bisect_right(self._los, t + EARLY_S)
        return [s for s in self.segments[:i][::-1] if s.hi + 2.0 >= t][:3]

    def find(self, t):
        """(Opened, Segment) of the file that holds moment t (its first picture at or before it, its last at
        or after), else None."""
        for seg in self.candidates(t):
            try:
                o = open_segment(seg)
            except Exception as e:
                logging.debug(f"[Recordings] {seg.name}: {short_err(e)}")
                if seg.growing:
                    self.unreadable = seg.name
                continue
            if seg.growing and not o.seconds:
                self.unreadable = seg.name      # (Matroska: no length before it is finished)
                continue
            if o.start - EARLY_S <= t <= o.end + 1.0:
                return o, seg
        return None

    def why_not(self):
        """What a reply that found nothing adds about the file being written ("" when it could be read)."""
        if not self.unreadable:
            return ""
        return (f"; the file being written ({self.unreadable}) cannot be read before it is finished: only a "
                f"fragmented MP4 (the recorder's own; MPEG-TS too) can, and --ffmpeg chose another container or "
                f"movflags")

    def bounds(self):
        """(the first picture's moment, the last's) of what the files hold, the ends opened; (None, None)."""
        if not self.segments:
            return None, None
        a = b = None
        for seg in self.segments[:2]:
            try:
                a = open_segment(seg).start
                break
            except Exception:
                continue
        for seg in self.segments[::-1][:2]:
            try:
                b = open_segment(seg).end
                break
            except Exception:
                continue
        return (a if a is not None else self.segments[0].lo), (b if b is not None else self.segments[-1].hi)

    def after(self, t):
        """The first moment after t (a file's end) that a later file holds; None when no file begins later."""
        i = bisect.bisect_right(self._los, t - 2.0)
        for seg in self.segments[i:]:
            try:
                o = open_segment(seg)
            except Exception:
                continue
            if o.start >= t - 1.0 and o.end > t + 0.001:   # (a file begins where the one before ends)
                return max(o.start, t)
        return None

    def nearest(self, t):
        """The moment nearest to t that a file holds (the end of the file before, the start of the one after);
        None without a file or a time."""
        if t is None or not self.segments:
            return None
        i = bisect.bisect_right(self._los, t)
        best = None
        for seg in self.segments[max(0, i - 2):i + 2]:
            try:
                o = open_segment(seg)
            except Exception:
                continue
            m = min(max(t, o.start), o.end)
            if best is None or abs(m - t) < abs(best - t):
                best = m
        return best

    def note_old(self, o):
        if not o.exact:
            note = ("a recording written before Sara kept its exact start: its times are from its name and when it "
                    "was last written to, right to about a second")
            if note not in self.notes:
                self.notes.append(note)

    def read(self, o, a, b, keys_only=False, through_key=False, limit_s=None):
        """The packets of file `o` from the key picture at or before moment a to the last picture by moment b
        (with `through_key`, on to the next key picture after b): [recent._Kept] in decode order, `t` the moment
        each picture came.  keys_only: the other pictures' bytes are left out (their times stay)."""
        import av
        self.note_old(o)
        with av.open(o.path) as c:
            v = c.streams.video[0]
            # FFmpeg seeks an MP4 by the times pictures are decoded at, which come before the ones they are
            # shown at by as many pictures as an encoder holds back (B-frames): from a little before, and
            # further back where a key picture after the moment came first
            for back in (2.0, 12.0, 60.0, None):
                try:
                    if back is None or a - back <= o.start:
                        c.seek(0)
                    else:
                        c.seek(o.pts0 + int((a - back - o.start) / o.tb), stream=v, backward=True, any_frame=False)
                except av.error.FFmpegError:
                    c.seek(0)
                    back = None
                out = self._collect(c, v, o, a, b, keys_only, through_key, limit_s, last_try=back is None)
                if out is not None:
                    return out
        return []

    @staticmethod
    def _collect(c, v, o, a, b, keys_only, through_key, limit_s, last_try):
        """read's packets from where the file was sought to; None where its first key picture is past a."""
        from .recent import _Kept
        out, started = [], False
        for p in c.demux(v):
            if not p.size or p.pts is None:
                continue
            t = o.start + float((p.pts - o.pts0) * o.tb)
            td = o.start + float(((p.dts if p.dts is not None else p.pts) - o.pts0) * o.tb)
            if not started:
                if not p.is_keyframe:
                    continue
                if t > a + EARLY_S and not last_try:
                    return None
                started = True
            elif p.is_keyframe and t <= a:
                out = []                                    # a later key picture still at or before a
            if through_key and p.is_keyframe and t > b and out:
                out.append(_kept(_Kept, p, t, o, keys_only))
                break
            if not through_key and td > b and out:
                break                                       # (and every packet after it is shown later)
            if limit_s and out and t - out[0].t > limit_s:
                break
            out.append(_kept(_Kept, p, t, o, keys_only))
        return out


def _kept(_Kept, p, t, o, keys_only):
    data = bytes(p) if (p.is_keyframe or not keys_only) else b""
    k = _Kept(t, p.is_keyframe, data, o.conn, p.pts, p.dts, p.duration, o.tb)
    return k


# ---------------------------------------------------------------------- stills, sheets and clips of the files

def _gone(source, t):
    """The message of a moment no file holds."""
    a, b = source.bounds()
    from .recent import clock_text
    from .api import stamp
    return (f"no recording holds {stamp(t)}: the recordings reach from {stamp(a)} to {clock_text(b)} "
            f"({len(source.segments)} files), with gaps where the camera did not record{source.why_not()}")


def look(source, at=None, start=None, end=None, tiles=None, zoom=None, width=None, now=None):
    """(a JPEG, what it shows) of the recordings: what recent.look_kept makes of memory, made of the packets
    of the files: for each moment the key picture interval it is in (a sheet over an hour opens each file it
    crosses once and reads a few seconds of it per still).  recent.LookError where no file holds it."""
    from . import recent
    from .recent import LookError, clock_text
    tiles = tiles or recent.TILES
    width = width or recent.WIDTH
    now = time.time() if now is None else now
    first, last = source.bounds()
    if start is None:
        t = last if at is None else float(at)
        moments = [t]
    else:
        n = max(2, min(recent.MAX_TILES, int(tiles)))
        a, b = float(start), (last if end is None else min(float(end), last))
        if b < first - EARLY_S or a > b:
            raise LookError(_gone(source, a), "not_held")
        if a < first - EARLY_S:
            source.notes.append(f"the recordings begin at {clock_text(first)}: the sheet begins there, not at "
                                f"{clock_text(a)}")
        a = max(a, first)
        if end is not None and float(end) > last + 1.0:
            source.notes.append(f"the recordings end at {clock_text(last)}: the sheet ends there (what came after "
                                f"is in the camera's memory: sara look --at)")
        moments = [a + (b - a) * i / (n - 1) for i in range(n)]
    kept, seen, missed, gaps, found = [], set(), 0, [], []
    for t in moments:
        hit = source.find(t)
        if hit is None:
            missed += 1
            continue
        found.append(t)
        o, _ = hit
        chunk = source.read(o, t, t, through_key=start is not None)
        keys = [k.t for k in chunk if k.key]
        gaps += [b_ - a_ for a_, b_ in zip(keys, keys[1:])]
        for k in chunk:
            key = (o.path, k.pts, k.dts)
            if key not in seen:
                seen.add(key)
                kept.append((o.start, k))
    if not kept:
        raise LookError(_gone(source, moments[0]), "not_held")
    if missed:
        source.notes.append(f"{missed} of the {len(moments)} moments fall where nothing was recorded: "
                            f"{'they are' if missed > 1 else 'it is'} left out")
    kept.sort(key=lambda x: (x[0], x[1].dts if x[1].dts is not None else x[1].pts))
    kept = [k for _, k in kept]
    if start is None:
        data, info = recent.look_kept(kept, at=moments[0], zoom=zoom, width=width, now=now,
                                      not_held=lambda a_, b_: _gone(source, moments[0]))
    else:
        gaps.sort()
        data, info = recent.look_kept(kept, start=found[0], end=found[-1], tiles=max(2, len(found)), zoom=zoom,
                                      width=width, now=now, not_held=lambda a_, b_: _gone(source, moments[0]),
                                      gop=gaps[len(gaps) // 2] if gaps else None,
                                      moments=found if missed else None)
    info["notes"] = source.notes + [n for n in info["notes"] if not n.startswith("memory begins")]
    return data, info


_clipping = {}
_clipping_lock = threading.Lock()


def clip(source, camera, path, start, end=None, now=None, **kw):
    """A clip of the recordings (clip.make, which says what the options are): one file's stretch, from the key
    picture at or before `start`; it ends where the file ends, and says where the next one goes on.  `--as
    copy` is the file's own packets, its sound with them.  One clip of a camera's files at a time in this
    process (sara serve), as the camera makes one of its memory at a time."""
    from . import clip as clips
    from .recent import LookError, clock_text, give_back
    kw = {k: v for k, v in kw.items() if v is not None}     # not given: clip.make's own (640 wide, 10 a second)
    with _clipping_lock:
        lock = _clipping.setdefault(camera, threading.Lock())
    if not lock.acquire(blocking=False):
        raise LookError("a clip of this camera's recordings is being made: one at a time, ask again when it is done",
                        "busy")
    try:
        a = float(start)
        b = (time.time() if now is None else now) if end is None else float(end)
        hit = source.find(a)
        if hit is None:
            # a moment where nothing was recorded: the clip begins with the next file, where it is in the stretch
            later = [s for s in source.segments if s.hi >= a and s.lo <= b]
            for seg in later:
                try:
                    o = open_segment(seg)
                except Exception:
                    continue
                if a < o.start <= b:
                    source.notes.append(f"nothing was recorded at {clock_text(a)}: the clip begins with the next "
                                        f"recording, at {clock_text(o.start)}")
                    hit, a = (o, seg), o.start
                    break
        if hit is None:
            raise LookError(_gone(source, a), "not_held")
        o, seg = hit
        kept = source.read(o, a, b, keys_only=kw.get("as_") == "keys", limit_s=clips.MAX_S + 5)
        if not kept:
            raise LookError(_gone(source, a), "not_held")
        goes_on = None
        if kept[-1].t < b - 1.0:
            last = max(k.t for k in kept)
            if last < o.end - 1.0 and last - kept[0].t >= clips.MAX_S - 1:
                goes_on = None          # (clip.make says the 15 minutes and where to go on)
            else:
                goes_on = o.end
                source.notes.append(f"the recording's file {'is written up to' if seg.growing else 'ends at'} "
                                    f"{clock_text(o.end)}: the clip ends there (a clip from the recordings is one file's)")
        try:
            info = clips.make(kept, path, a, b, files=o, **kw)
        finally:
            del kept
            give_back()
        info["notes"] = source.notes + info["notes"]
        if goes_on is not None and info.get("goes_on") is None:
            info["goes_on"] = goes_on
        return info
    finally:
        lock.release()
