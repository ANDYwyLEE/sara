"""A camera's last pictures, kept in memory as its packets came, and the stills made of them when one is
asked for (`sara look`).

The decoder's thread hands every video packet here as it comes (Recent.take): its bytes, the time, whether
it begins a key picture.  They are kept `seconds` back (--recent), and always as far back as the last key
picture, so that the picture of this moment can be made whatever was asked for.  Keeping them costs their
size and one copy of each: four 1080p cameras at 10 pictures a second sent 0.10 to 0.51 Mbit/s, 4 to 19 MB
for five minutes (December 2026).

Nothing is decoded for it.  A still is made when one is asked for: from the key picture before its moment
on, by a software decoder of its own, on the thread that asks.  So it is there whatever decodes the camera
for its window, and where nothing does (--headless -e copy), and a camera nobody asks about costs nothing.
The packets keep their times as the camera gave them, and each connection what a file of them needs: a
clip (`sara clip`, clip.py) is made of the same memory.

A moment is the time a packet arrived at this computer, not the camera's own clock: cameras' clocks step
and start again (docs/recording.md), and what is asked for is "what was there at 02:13:20", by the clock of
whoever asks."""
import bisect
import contextlib
import logging
import math
import os
import threading
import time
from collections import deque
from fractions import Fraction

import av
import numpy as np

from .api import stamp, moment, region_text          # noqa: F401  (stamp: a moment's text, for clip.py too)
from .dispframe import rgba_array
from .util import short_err

KEPT_BYTES = 32 << 20           # without --recent: the packets since the last key picture, this much at most
RECENT_MB = 512                 # with --recent: megabytes at most (SARA_RECENT_MB), whatever the time asked for
# Pictures that are not compressed (a capture device's): one second of them is as large as minutes of a camera's
NOT_KEPT = ("rawvideo", "wrapped_avframe")
# FFmpeg's own decoders that only decode through a device (videoworker.DEVICE_ONLY)
NO_SOFTWARE = ("av1",)
# The decoder a still is made with runs on one thread.  What a decoder allocates stays with the process when
# it is freed (glibc keeps it for the next one), and frame threads multiply it; malloc_trim() after a still
# hands most of it back where there is one (give_back).  Megabytes a camera's process grew by after its first
# stills with give_back(), and the time of a still at the end of 2 s between key pictures at 25 a second
# (a 24-core PC, December 2026):
#     2160p HEVC     1 thread +7 MB 683 ms at most    2 threads +36 to 132 MB 373 ms    4: +146 to 165 MB 329 ms
#     1080p25 H.264  1 thread +6 MB 118 ms             1080p10 H.264  1 thread 47 ms
# Without give_back() one thread had left +140 MB (2160p) and +36 MB (1080p) behind.  Half a second more for
# the rare 2160p still is cheaper than a hundred megabytes kept by every camera that was once asked.
THREADS = 1
TILES = 6                       # stills on a sheet where no count is asked for
MAX_TILES = 36
MAX_DECODED = 1500              # packets decoded for one request at most; past it the stills are key pictures
KEYS_FROM = 2.0                 # a sheet whose stills are this many key picture intervals apart is made of key pictures
EARLY_S = 1.0                   # a moment this much before what is held is answered with the oldest picture held
RECORDING_S = 10.0              # while the camera records, memory holds at least this (Recent.hold_at_least)
BURST_RUN = 3                   # packets in a row that come faster than their timestamps go are a burst (Recent.came)
WIDTH = 1280                    # of the JPEG, where none is asked for
JPEG_Q = 3                      # FFmpeg's scale for a JPEG, 2 (best) to 31
LABEL_GLYPH = 160               # a label's glyphs are scaled by the still's width over this (a 5x7 font)
SAME_SHAPE = 0.01               # two pictures whose w/h differ by less than this part are of one shape (look --together)

_FONT = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11111", "00010", "00100", "00010", "00001", "10001", "01110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    ":": ("00000", "00100", "00100", "00000", "00100", "00100", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "00110", "00110"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    " ": ("00000",) * 7,
    # capitals and `_`: a camera's id on a picture of several cameras (`look --together`), written in capitals (a
    # 5x7 capital is read more surely than a small letter); 0 has its stroke, O none
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "10001", "11001", "10101", "10011", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "10001", "01010", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
}


class LookError(Exception):
    """Why there is no still or clip: said to whoever asked, in their terms, with a code of api.ERRORS."""
    def __init__(self, message, code="no_pictures"):
        super().__init__(message)
        self.code = code


class _Conn:
    """What a decoder has to know of the stream of one connection, taken while the connection is open, and
    what a file of its packets has to (`cam`, a campacket.CamStream: `sara clip --as copy`).  `codec` is the
    decoder's name, `sends` what the camera sends, for whoever is told: "av1" where the decoder is libdav1d."""
    __slots__ = ("codec", "sends", "width", "height", "extradata", "cam")

    def __init__(self, stream):
        ctx = stream.codec_context
        self.codec = ctx.codec.name
        self.sends = ctx.codec.canonical_name or ctx.codec.name
        self.width, self.height = int(ctx.width or 0), int(ctx.height or 0)
        self.extradata = bytes(ctx.extradata or b"")
        self.cam = None


class _Kept:
    """One packet: when it came (time.time()), whether it begins a key picture, its bytes, its connection,
    and its times as the camera gave them (pts, dts, duration in time_base `tb`; None where unknown), which a
    clip writes as a recording would."""
    __slots__ = ("t", "key", "data", "conn", "pts", "dts", "dur", "tb")

    def __init__(self, t, key, data, conn, pts=None, dts=None, dur=0, tb=None):
        self.t, self.key, self.data, self.conn = t, key, data, conn
        self.pts, self.dts, self.dur, self.tb = pts, dts, dur or 0, tb


def clock_text(t, tenths=True):
    """12:34:56.7 of this computer's clock."""
    whole = math.floor(t * 10) / 10 if tenths else math.floor(t)
    text = time.strftime("%H:%M:%S", time.localtime(whole))
    return f"{text}.{int(round((whole - math.floor(whole)) * 10)) % 10}" if tenths else text




class Recent:
    def __init__(self, seconds=0.0, max_bytes=None, clock=time.time):
        self.seconds = max(0.0, float(seconds or 0.0))
        self.standby = False            # the memory of a camera on standby (standby.py): it begins at its connection
        if max_bytes is None:
            try:
                mb = float(os.environ.get("SARA_RECENT_MB") or RECENT_MB)
            except ValueError:
                mb = RECENT_MB
            max_bytes = int(max(1.0, mb) * (1 << 20)) if self.seconds else KEPT_BYTES
        self.max_bytes = max_bytes
        self._clock = clock
        self._kept = deque()
        self._bytes = 0
        self._last_key = None           # the newest key picture's packet while it is kept
        self._last_t = 0.0
        self._conn = None               # the open connection's stream; None: its packets are not kept
        self._short_told = False
        self._lock = threading.Lock()   # the decoder's thread writes, whoever asks reads
        self._asked = threading.Lock()  # one still at a time: a wall asked about all at once decodes on few cores
        self._clipping = threading.Lock()   # one clip at a time (stills go on beside it)
        self._clip_what = None              # (what is being made, when it was begun) while a clip is
        from .relay import Relay
        self.relay = Relay(self)            # `sara stream`: the readers of these packets as they come

    # ------------------------------------------------------------------ the decoder's thread
    def begin(self, stream):
        """A connection is open: its packets are this stream's from here on."""
        try:
            conn = _Conn(stream)
        except Exception as e:          # a stream without a codec the build knows
            logging.debug(f"[Recent] this connection's packets are not kept: {short_err(e)}")
            conn = None
        if conn is not None and conn.codec not in NOT_KEPT:
            from .campacket import CamStream
            try:
                conn.cam = CamStream(stream)    # (a template stream: made while the connection is open)
            except Exception as e:
                logging.debug(f"[Recent] no copy of this connection's packets can be written: {short_err(e)}")
        self._conn = None if conn is None or conn.codec in NOT_KEPT else conn

    def clear(self):
        """Nothing is held any more, and nothing is kept until the next connection begins (`sara standby`: the
        connection was closed)."""
        with self._lock:
            self._kept.clear()
            self._bytes = 0
            self._last_key = None
            self._conn = None
        give_back()

    def take(self, packet):
        """A video packet of the open connection, as it came."""
        if self._conn is not None and packet.size:
            self.add(bytes(packet), packet.is_keyframe, pts=packet.pts, dts=packet.dts, dur=packet.duration,
                     tb=packet.time_base)

    def add(self, data, key, t=None, pts=None, dts=None, dur=0, tb=None):
        conn = self._conn
        if conn is None:
            return
        t = max(self._clock() if t is None else t, self._last_t)       # a clock that is set back does not reorder them
        self._last_t = t
        kept = _Kept(t, bool(key), data, conn, pts, dts, dur, tb)
        with self._lock:
            q = self._kept
            q.append(kept)
            self._bytes += len(data)
            if kept.key:
                self._last_key = kept
            if self.relay.readers:
                self.relay.hand(kept, t)    # into each reader's queue: nothing here waits for a reader
            floor, short = t - self.seconds, False
            while len(q) > 1:
                head = q[0]
                if self._bytes <= self.max_bytes:
                    if head is self._last_key or head.t >= floor:
                        break
                else:
                    short = True
                q.popleft()
                self._bytes -= len(head.data)
                if head is self._last_key:
                    self._last_key = None
            held = t - q[0].t
        if short and self.seconds and not self._short_told:
            self._short_told = True
            logging.info(f"[Recent] --recent: the camera sends more than {self.max_bytes >> 20} MB in "
                         f"{self.seconds:.0f} s; the last {held:.0f} s are kept (SARA_RECENT_MB sets the limit)")

    # ------------------------------------------------------------------ whoever asks
    def held(self):
        """What is in memory, in a reply's words (api.py: `held`): {"from", "to"} (moments, None when nothing
        is), "seconds" from one to the other, "bytes".  It begins at the oldest key picture: what came before it
        cannot be decoded, and a still or a clip of an earlier moment is one of that picture."""
        with self._lock:
            q = self._kept
            first = next((k.t for k in q if k.key), None)
            a, b, size = (first, q[-1].t, self._bytes) if first is not None else (None, None, self._bytes)
        return {"from": moment(a), "to": moment(b), "seconds": round(b - a, 1) if a is not None else 0.0,
                "bytes": size}

    def hold_at_least(self, seconds):
        """Memory holds at least these seconds from now on (the recorder's: a file being written can be read up
        to its last fragment, which is up to a key picture interval of the recording and its encoder's delay
        behind, 4 s of a 1080p camera at 10 pictures a second with libx264; what is newer comes from memory, and
        the pictures since the camera's last key picture alone may be less)."""
        if self.seconds < seconds:
            self.seconds = float(seconds)

    def came(self, pts=None, stamp=None):
        """(when the open connection's packet with this pts came, as the stream's own flow has it; whether that
        is settled) -> (None, False) where memory does not hold it.  The recorder writes it into a file it
        begins (recorder._came), whose later pictures are that moment + their distance in the timestamps.
        `stamp` (seconds of the connection's timestamps) in place of pts: asked again for a packet memory may
        no longer hold.

        Not always the moment the packet was taken: the seconds of video FFmpeg reads while it opens a stream
        come at once (3 s of the 1080p test camera's, December 2026: taken one after the other as fast as they
        are decoded), and a file begun with one of them would put every later picture that much after it
        came.  Such a burst is BURST_RUN packets or more in a row, each taken in less than half the time its
        timestamp says it follows the one before by: the packet's moment is then the burst's last one less
        the distance in timestamps (a camera's timestamps that step while its packets come one by one,
        docs/recording.md, are a single packet, not a run).  Until a packet has come at its pace after it (the
        packet may be the newest, or a burst may still go on), the moment is not settled: the recorder asks
        again (recorder._settle)."""
        conn = self._conn
        with self._lock:
            run = [k for k in self._kept if k.conn is conn] if conn is not None else []

        def at(k):
            v = k.dts if k.dts is not None else k.pts
            return None if v is None or not k.tb else float(v * k.tb)

        def rushed(x, y):               # y came after x faster than their timestamps say
            a, b = at(x), at(y)
            return a is not None and b is not None and 0.0 < b - a < 1.0 and y.t - x.t < 0.5 * (b - a)

        if pts is not None:
            i = next((j for j in range(len(run) - 1, -1, -1) if run[j].pts == pts), None)
            mine = at(run[i]) if i is not None else None
        else:
            i = next((j for j, k in enumerate(run) if at(k) is not None and at(k) >= stamp - 1e-6), None)
            mine = stamp
        if i is None:
            return None, False
        if mine is None:
            return run[i].t, True
        j, h = i, i
        while j + 1 < len(run) and rushed(run[j], run[j + 1]):
            j += 1
        while h > 0 and rushed(run[h - 1], run[h]):
            h -= 1
        burst = j - h >= BURST_RUN - 1
        settled = j < len(run) - 1      # a packet that came at its pace since: the burst, if any, is over
        if not burst:
            j = i
        return min(run[i].t, run[j].t - (at(run[j]) - mine)), settled

    @property
    def codec(self):
        """The video codec of the open connection (or of the last one kept); None before the first."""
        conn = self._conn
        if conn is None:
            with self._lock:
                conn = self._kept[-1].conn if self._kept else None
        return conn.sends if conn is not None else None

    def look(self, at=None, start=None, end=None, tiles=1, zoom=None, width=WIDTH):
        """(a JPEG, what it shows) of what memory holds: look_kept, which says what the options are.  One
        still at a time (a wall asked about all at once decodes on few cores)."""
        with self._lock:
            kept = list(self._kept)
        return look_kept(kept, at, start, end, tiles, zoom, width, now=self._clock(), held_s=self.seconds,
                         asked=self._asked,
                         not_held=(lambda a, b: _not_held(a, b, self.seconds, True)) if self.standby else None)

    def clip(self, path, start, end=None, **kw):
        """A clip of what memory holds from `start` to `end` (None: the newest packet) written to `path`
        (clip.make, which says what the options are); its reply without "ok".  One at a time: a clip asked
        for while one is made is refused at once (LookError), with what runs."""
        from . import clip
        if not self._clipping.acquire(blocking=False):
            what, since = self._clip_what or ("a clip", time.monotonic())
            raise LookError(f"a clip of this camera is being made ({what}, begun {time.monotonic() - since:.0f} s "
                            f"ago): one at a time, ask again when it is done", "busy")
        try:
            how = kw.get("as_") or "copy"
            self._clip_what = (f"--as {how} from {clock_text(start)}", time.monotonic())
            with self._lock:
                kept = list(self._kept)
            try:
                return clip.make(kept, path, start, end, held_s=self.seconds, on_standby=self.standby, **kw)
            finally:
                del kept
                give_back()
        finally:
            self._clip_what = None
            self._clipping.release()

def look_kept(kept, at=None, start=None, end=None, tiles=1, zoom=None, width=WIDTH, now=None, held_s=0.0,
              asked=None, not_held=None, gop=None, moments=None):
    """(a JPEG, what it shows) of a list of packets (_Kept, in the order they are decoded in: memory's, or a
    recording's, recordings.py).  One still of the moment `at` (None: the newest picture), or with `start`
    a sheet of `tiles` stills, evenly spread from `start` to `end` (None: the newest), row by row, each
    with its time in its corner.  `zoom`: the region (rx, ry, rw, rh) as ratios of the picture, cut out
    of the camera's own pixels; `width`: of the JPEG, which is never larger than those pixels.  `not_held`:
    the message for a moment the packets do not reach, from (first, last) (memory's words without it); `gop`:
    the seconds between key pictures where the packets are not all of a stretch (a recording's, read around
    each moment), else they say it; `moments`: the sheet's moments where they are not evenly spread (those of
    a stretch of recordings that has gaps).

    What it shows (api.py, `look`): {"stills": [moment, ...] in the sheet's order, "width", "height",
    "columns", "source_width", "source_height" of the camera's picture, "region": rx,ry,rw,rh of it,
    "age_seconds": how old the newest still is, "decoded": packets, "ms": the time it took, "notes": [...]}."""
    t0 = time.monotonic()
    now = time.time() if now is None else now
    not_held = not_held or (lambda a, b: _not_held(a, b, held_s))
    if not kept:
        raise LookError("no picture yet: the camera has not sent one since Sara started")
    times = [k.t for k in kept]
    keys = [i for i, k in enumerate(kept) if k.key]
    if not keys:
        raise LookError("no key picture in memory yet: the camera's next one makes a still possible")
    first, last = kept[keys[0]].t, max(times)
    notes = []
    sheet = start is not None
    if sheet:
        n = max(2, min(MAX_TILES, int(tiles or 0)))
        b = last if end is None else min(float(end), last)
        a = float(start)
        if b < first - EARLY_S or a > b:
            raise LookError(not_held(first, last), "not_held")
        if a < first - EARLY_S:
            notes.append(f"memory begins at {clock_text(first)}: the sheet begins there, not at {clock_text(a)}")
        a = max(a, first)
        wanted_t = list(moments) if moments else [a + (b - a) * i / (n - 1) for i in range(n)]
    else:
        t = last if at is None else float(at)
        if t < first - EARLY_S:
            raise LookError(not_held(first, last), "not_held")
        wanted_t = [min(max(t, first), last)]

    ordered = all(a <= b for a, b in zip(times, times[1:]))
    wanted = [_index(kept, times, keys, t, ordered) for t in wanted_t]
    gop = gop or _key_interval(kept, keys)
    step = (wanted_t[-1] - wanted_t[0]) / (len(wanted_t) - 1) if len(wanted_t) > 1 else 0.0
    by_key = sheet and gop and step >= KEYS_FROM * gop
    if not by_key and _cost(keys, wanted) > MAX_DECODED:
        by_key = True
        notes.append(f"a key picture comes every {gop:.0f} s: the still is the last key picture" if not sheet else
                     "too many pictures between the stills to decode them all: each is a key picture")
    if by_key:
        wanted = [_nearest_key(times, keys, t) for t in wanted_t]
    wanted = sorted(set(wanted))

    tile_w = max(16, width // _columns(len(wanted))) if sheet else width
    with (asked or contextlib.nullcontext()):
        stills, decoded = _decode(kept, keys, wanted, zoom, tile_w)
    if not stills:
        raise LookError("the decoder made no picture of what is in memory")
    shown = sorted(stills, key=lambda i: (times[i], i))    # indices of the packets whose pictures they are
    tile = stills[shown[0]]
    sw, sh = tile.source
    x, y, w, h = tile.region
    info = {"stills": [moment(kept[i].t) for i in shown], "source_width": sw, "source_height": sh,
            "region": region_text((x / sw, y / sh, w / sw, h / sh)), "decoded": decoded,
            "age_seconds": round(max(0.0, now - kept[shown[-1]].t), 1), "notes": notes}
    if len(shown) == 1 and not sheet:
        canvas, info["columns"] = tile.rgb, 1
    else:
        tenths = step < 2.0
        canvas, info["columns"] = _sheet([(stills[i].rgb, clock_text(kept[i].t, tenths)) for i in shown])
    info["height"], info["width"] = canvas.shape[:2]
    data = jpeg(canvas)
    del stills, tile, canvas
    give_back()
    info["ms"] = round((time.monotonic() - t0) * 1000)
    return data, info


# ---------------------------------------------------------------------- which packets

def _index(kept, times, keys, t, ordered=True):
    """The packet whose picture was the camera's at time t: the last that had come by then, and of the
    connection of the key picture before it (what a new connection sends before its first key picture
    cannot be decoded: the picture of that time is the last one of the connection before).  Not `ordered`:
    the pictures are decoded in another order than they came (an encoder's B-frames, in a recording), and
    the one of time t is the latest at or before it."""
    if ordered:
        i = max(bisect.bisect_right(times, t) - 1, keys[0])
    else:
        i = keys[0]
        for j in range(keys[0], len(times)):
            if times[i] <= times[j] <= t:
                i = j
    k = keys[bisect.bisect_right(keys, i) - 1]
    while i > k and kept[i].conn is not kept[k].conn:
        i -= 1
    return i

def _decode(kept, keys, wanted, zoom, tile_w):
    """{packet index: _Still} for the wanted packets (sorted), and how many packets were decoded.  A run
    begins at the key picture before a wanted packet and goes on to the next wanted one where that one's
    key picture is not past it."""
    stills, decoded, i = {}, 0, 0
    while i < len(wanted):
        k = keys[bisect.bisect_right(keys, wanted[i]) - 1]
        j = i
        while j + 1 < len(wanted) and keys[bisect.bisect_right(keys, wanted[j + 1]) - 1] <= wanted[j]:
            j += 1
        decoded += _run(kept, k, wanted[i:j + 1], zoom, tile_w, stills)
        i = j + 1
    return stills, decoded

def _run(kept, k, wanted, zoom, tile_w, stills):
    """Decode from key picture k to the last wanted packet; the pictures of the wanted ones go into
    `stills` under the index of the packet each came out of.  A wanted packet that gave no picture of
    its own (it carried none, or the decoder refused it) is answered with the picture before it."""
    conn = kept[k].conn
    ctx = decoder(conn)
    todo = set(wanted)
    before = {}                         # wanted packet -> the picture of the latest packet before it so far

    def out(frames):
        # (pictures come out in the order they are shown: with B-frames not the order of their packets)
        for f in frames:
            if not f.width or not f.height:
                continue
            at = f.pts if f.pts is not None else k
            if at in todo:
                todo.discard(at)
                before.pop(at, None)
                if at not in stills:
                    stills[at] = _Still(f, zoom, tile_w)
            for w in todo:
                if w > at and (w not in before or before[w].pts is None or before[w].pts < at):
                    before[w] = f

    n = 0
    for i in range(k, wanted[-1] + 1):
        if kept[i].conn is not conn:
            break
        p = av.Packet(kept[i].data)
        p.pts = p.dts = i               # a picture comes out with the pts of its packet: here, which packet
        n += 1
        try:
            out(ctx.decode(p))
        except av.error.FFmpegError as e:
            logging.debug(f"[Recent] a packet was refused ({short_err(e)}); on with the next")
    try:
        out(ctx.decode(None))
    except av.error.FFmpegError:
        pass
    for w in sorted(todo):
        f = before.get(w)
        if f is not None:
            stills.setdefault(f.pts if f.pts is not None else k, _Still(f, zoom, tile_w))
    return n


def decoder(conn, threads=THREADS, what="a still"):
    """An open software decoder for the packets of this connection (_Conn); LookError where there is none.
    More than one thread: frame and slice threads, as FFmpeg's own default (PyAV's is slices alone, which
    only a stream cut into slices or rows gains from)."""
    if conn.codec in NO_SOFTWARE:
        raise LookError(f"this FFmpeg build decodes {conn.codec} only through a GPU, and {what} is made on the CPU")
    try:
        ctx = av.CodecContext.create(av.Codec(conn.codec, "r"))
        if conn.width and conn.height:
            ctx.width, ctx.height = conn.width, conn.height
        if conn.extradata:
            ctx.extradata = conn.extradata
        ctx.thread_count = threads
        if threads > 1:
            ctx.thread_type = "AUTO"
        ctx.open()
    except Exception as e:
        raise LookError(f"no decoder for the camera's {conn.codec}: {short_err(e)}")      # (no_pictures)
    return ctx


_trim = None

def give_back():
    """Hand the memory a still's decoder used back to the system, where the C library has a call for it
    (glibc's malloc_trim; elsewhere the allocator does as it sees fit)."""
    global _trim
    if _trim is None:
        import ctypes
        try:
            _trim = ctypes.CDLL(None).malloc_trim
        except (OSError, AttributeError, TypeError):
            _trim = False
    if _trim:
        _trim(0)


def memory_more(first, last, seconds, on_standby=False):
    """Why memory begins where it does (the end of a not_held message).  A camera on standby holds what came since
    its connection, at most its idle time (its --recent)."""
    if on_standby:
        return ("a camera on standby holds what came since its connection, at most its idle time "
                "(SARA_STANDBY_IDLE_S)" if seconds and last - first >= 0.8 * seconds else
                "its connection was made then: a camera on standby holds what came since")
    return ("the camera keeps more with --recent, its owner's option" if not seconds else
            "a longer --recent, its owner's option, keeps more" if last - first >= 0.8 * seconds else
            "the camera was started then")


def _not_held(first, last, seconds, on_standby=False):
    more = memory_more(first, last, seconds, on_standby)
    return (f"nothing in memory from that time: it holds {clock_text(first)} to {clock_text(last)} "
            f"({last - first:.0f} s; {more})")


def _key_interval(kept, keys):
    """Seconds from one key picture to the next (the median of what is held); 0.0 while only one is."""
    gaps = sorted(kept[b].t - kept[a].t for a, b in zip(keys, keys[1:]))
    return gaps[len(gaps) // 2] if gaps else 0.0


def _cost(keys, wanted):
    """Packets to decode for these wanted packets (Recent._decode's runs)."""
    n, end = 0, -1
    for w in sorted(set(wanted)):
        k = keys[bisect.bisect_right(keys, w) - 1]
        n += w - max(k, end + 1) + 1
        end = w
    return n


def _nearest_key(times, keys, t):
    """The key picture nearest to time t."""
    j = bisect.bisect_right([times[k] for k in keys], t)
    if j == 0:
        return keys[0]
    if j == len(keys):
        return keys[-1]
    return keys[j] if times[keys[j]] - t < t - times[keys[j - 1]] else keys[j - 1]


def region_of(zoom, w, h):
    """(x, y, w, h) in pixels of the region `zoom` = (rx, ry, rw, rh) names in a picture w x h: inside the
    picture, at least 2 x 2."""
    if not zoom:
        return 0, 0, w, h
    rx, ry, rw, rh = zoom
    x, y = min(w - 2, max(0, int(round(rx * w)))), min(h - 2, max(0, int(round(ry * h))))
    return x, y, max(2, min(w - x, int(round(rw * w)))), max(2, min(h - y, int(round(rh * h))))


class _Still:
    """A decoded picture as the rows of RGB that go into the JPEG: the region cut out of it, as wide as
    asked for and never wider than the region is in the camera's pixels."""
    __slots__ = ("rgb", "source", "region")

    def __init__(self, frame, zoom, width):
        w, h = frame.width, frame.height
        self.source = (w, h)
        x, y, cw, ch = self.region = region_of(zoom, w, h)
        ow = max(2, min(int(width), cw)) & ~1
        oh = max(2, int(round(ch * ow / cw))) & ~1
        if (cw, ch) == (w, h) and ow < w:
            # the whole picture, made smaller: straight from the decoder's planes (a 2160p picture took 35 ms
            # through RGBA of its own size and 1.4 ms this way, a 1080p one 7.2 and 0.6: a 24-core PC, December 2026)
            self.rgb = frame.reformat(ow, oh, "rgb24", interpolation="BICUBIC").to_ndarray()
            return
        # a region, or the picture in its own size: by the way a window's pictures are converted, which is
        # right for every width (dispframe.rgba_lines), then cut and scaled
        cut = np.ascontiguousarray(rgba_array(frame)[y:y + ch, x:x + cw])
        self.rgb = (av.VideoFrame.from_ndarray(cut, format="rgba")
                    .reformat(ow, oh, "rgb24", interpolation="BICUBIC").to_ndarray())


def _columns(n):
    """Of a sheet of n stills: up to three in one row, more in rows as near to a square as they come."""
    return max(1, n) if n <= 3 else math.ceil(math.sqrt(n))


def _sheet(tiles):
    """(the stills side by side, row by row, each with its text in its lower left corner; the columns)."""
    cols = _columns(len(tiles))
    rows = math.ceil(len(tiles) / cols)
    th, tw = tiles[0][0].shape[:2]
    canvas = np.zeros((rows * th, cols * tw, 3), np.uint8)
    for i, (rgb, text) in enumerate(tiles):
        y, x = (i // cols) * th, (i % cols) * tw
        h, w = min(th, rgb.shape[0]), min(tw, rgb.shape[1])
        canvas[y:y + h, x:x + w] = rgb[:h, :w]
        label(canvas[y:y + th, x:x + tw], text)
    return canvas, cols


def same_shape(a, b):
    """Are two pictures (w, h) of one shape: their w/h less than SAME_SHAPE apart?"""
    ra, rb = a[0] / a[1], b[0] / b[1]
    return abs(ra - rb) < SAME_SHAPE * max(ra, rb)


def common_shape(sizes):
    """The shape most of these pictures (w, h) have, as the size of one of them: with a tie, the wider shape."""
    groups = []                                     # [the first picture of a shape, how many]
    for size in sizes:
        for g in groups:
            if same_shape(g[0], size):
                g[1] += 1
                break
        else:
            groups.append([size, 1])
    return max(groups, key=lambda g: (g[1], g[0][0] / g[0][1]))[0]


def together(stills, width):
    """One picture of several cameras' stills (`look --together`): stills [(rows of RGB, text)] -> (the picture,
    its columns, (a cell's width, height)).  Side by side, row by row, as a sheet's (_columns); a cell is
    width // columns wide and never wider than the widest still (a still is never larger than its camera's
    pixels, so neither is the picture), and has the shape most of the stills have.  A still is as large as fits
    its cell without being enlarged, centred in it, black around it; its text goes into the cell's lower left
    corner (label: in capitals, left out where it does not fit)."""
    cols = _columns(len(stills))
    rows = math.ceil(len(stills) / cols)
    sw, sh = common_shape([(rgb.shape[1], rgb.shape[0]) for rgb, _ in stills])
    cw = max(2, min(width // cols, max(rgb.shape[1] for rgb, _ in stills))) & ~1
    ch = max(2, round(cw * sh / sw)) & ~1
    canvas = np.zeros((rows * ch, cols * cw, 3), np.uint8)
    for i, (rgb, text) in enumerate(stills):
        h, w = rgb.shape[:2]
        f = min(cw / w, ch / h, 1.0)
        ow, oh = min(cw, max(2, round(w * f))), min(ch, max(2, round(h * f)))
        if (ow, oh) != (w, h):
            rgb = (av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24")
                   .reformat(ow, oh, "rgb24", interpolation="BICUBIC").to_ndarray())
        y, x = (i // cols) * ch, (i % cols) * cw
        canvas[y + (ch - oh) // 2:y + (ch - oh) // 2 + oh, x + (cw - ow) // 2:x + (cw - ow) // 2 + ow] = rgb
        label(canvas[y:y + ch, x:x + cw], text.upper())
    return canvas, cols, (cw, ch)


def read_jpeg(path):
    """A JPEG's picture as rows of RGB (PyAV's decoder: no Qt)."""
    with av.open(path) as c:
        for frame in c.decode(video=0):
            return frame.to_ndarray(format="rgb24")
    raise LookError(f"{os.path.basename(path)} holds no picture", "failed")


def label(rgb, text):
    """Write `text` (digits, ':', '.', '-'; capitals A to Z and '_'; anything else a blank) into the lower left
    corner of a still: white on black, in a 5x7 font of our own, as large as the still allows, and nothing where
    it does not fit.  (FFmpeg's drawtext is not in every build, and Qt's fonts are another set on every machine.)"""
    h, w = rgb.shape[:2]
    s = max(1, round(w / LABEL_GLYPH))
    while s > 1 and (len(text) * 6 + 1) * s > w:
        s -= 1
    bw, bh = (len(text) * 6 + 1) * s, 9 * s
    if bw > w or bh > h:
        return
    box = rgb[h - bh:h, 0:bw]
    box[:] = 0
    for n, ch in enumerate(text):
        for r, row in enumerate(_FONT.get(ch, _FONT[" "])):
            for c, bit in enumerate(row):
                if bit == "1":
                    box[(1 + r) * s:(2 + r) * s, (1 + n * 6 + c) * s:(2 + n * 6 + c) * s] = 255


def jpeg(rgb):
    """Rows of RGB as a JPEG (FFmpeg's encoder: in every build, and it needs no Qt on this thread)."""
    h, w = rgb.shape[:2]
    frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24").reformat(format="yuvj420p")
    enc = av.CodecContext.create("mjpeg", "w")
    enc.width, enc.height, enc.pix_fmt, enc.time_base = w, h, "yuvj420p", Fraction(1, 25)
    enc.qmin = enc.qmax = JPEG_Q            # (the encoder's "global quality" changed nothing: PyAV 19, December 2026)
    enc.open()
    frame.pts = 0
    return b"".join(bytes(p) for p in enc.encode(frame)) + b"".join(bytes(p) for p in enc.encode(None))


# ---------------------------------------------------------------------- a request from the control channel

def answer(recent, request):
    """`{"cmd": "look", ...}` of the control channel (control.py) -> its reply (api.py: `look`; an error with a
    code of api.ERRORS).  The JPEG is written to request["path"]; "at", "from", "to" are times as time.time()
    counts them."""
    from .api import failure
    path = request.get("path")
    if not path or not os.path.isabs(path):
        return failure("bad_parameter", "look needs the absolute path of the file to write.")
    zoom = request.get("zoom")
    if zoom is not None:
        from .util import parse_zoom
        zoom = parse_zoom(zoom if isinstance(zoom, str) else ",".join(str(v) for v in zoom))
        if zoom is None:
            return failure("bad_parameter", "zoom is rx,ry,rw,rh: fractions of the picture, e.g. 0.5,0.25,0.25,0.25.")
    try:
        width = int(request.get("width") or WIDTH)
        if not 16 <= width <= 8192:
            raise ValueError
    except (TypeError, ValueError):
        return failure("bad_parameter", "width is the JPEG's width in pixels, 16 to 8192.")
    try:
        at, start, end = (None if request.get(k) is None else float(request[k]) for k in ("at", "from", "to"))
        tiles = int(request.get("tiles") or TILES)
    except (TypeError, ValueError):
        return failure("bad_parameter", "at, from and to are times in seconds, tiles a count.")
    try:
        data, info = recent.look(at=at, start=start, end=end, tiles=tiles, zoom=zoom, width=width)
    except LookError as e:
        return failure(e.code, str(e), held=recent.held())
    except Exception as e:
        logging.warning(f"[Recent] a still could not be made: {type(e).__name__}: {short_err(e)}")
        return failure("failed", f"{type(e).__name__}: {short_err(e)}", held=recent.held())
    part = f"{path}.part"
    try:
        with open(part, "wb") as f:
            f.write(data)
        os.replace(part, path)
    except OSError as e:
        return failure("bad_parameter", f"cannot write {path}: {e.strerror or e}.")
    return {"ok": True, "path": path, "bytes": len(data), **info}
