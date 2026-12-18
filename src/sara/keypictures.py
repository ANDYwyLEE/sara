"""Motion by pictures: every key picture of a camera made small and compared with the one before it, a grid of
changed cells (activity.py turns them into motion events with a `region`).

The sizes of the pictures (activity.py's other signal) say nothing at a camera that sends a constant bit rate: a
gate camera of December 2026 sent 37 kB +- 0.5 kB a picture by day, every picture alike, whatever moved.  A key
picture can be decoded by itself, and the cameras send one every 1 to 4 s: decoded, made 64x36 grey and compared
with the key picture before, it says what changed and where, at any bit rate.

The camera's own work never waits for it.  The decoder's thread hands a key picture over (its packet, or the
picture it decoded anyway for a window or a recording) and goes on; a thread of this module's decodes and compares.
It holds one key picture at a time: one that comes while the last is still being made small is skipped and
counted (`skipped`).  Cost on a 24-core PC (December 2026), one key picture every 2 s, measured over 17 minutes
against the same camera with it off: a 1080p H.264 camera +0.8 % of a core, a 2160p HEVC one +2.7 %, memory
the same.

How a change of the whole picture (the light, the camera's switch to night, its exposure) is told from motion:
the picture before is mapped to this one by the curve of brightness that fits all its pixels (for each band of
its levels the median level they have now; learned once, then again without the cells that changed), and only
what that curve does not explain counts; a change that is left in more than half the cells is the light
(api.PICTURE_CELLS_WHOLE).  Off with
SARA_MOTION_PICTURES=0.

Where to look is the camera's owner's to say (--motion-area, --motion-ignore: watched_cells): the light is still
judged on the whole picture, and the regions choose which of the cells that count are handed on."""
import logging
import os
import threading
import time

import numpy as np

from . import api

W, H = api.PICTURE_SIZE
GX, GY = api.PICTURE_GRID
CW, CH = W // GX, H // GY       # a cell's pixels
BANDS = 32                      # of brightness, for the tone curve (_fit)
NOISE = api.PICTURE_NOISE       # a cell changed above this many times the median cell ... (compare)
JUMP = api.PICTURE_JUMP         # ... and above this much of the change of the whole picture's mean level
OFTEN_ALPHA = 0.05              # a cell's share of key pictures that changed it, over about the last 20 ...
OFTEN_MUTE = 0.5                # ... above this, it changes all the time and does not count (KeyPictures.judge)
OFTEN_START = 0.6               # where it starts: a camera's clock in the picture never begins an event


def enabled():
    return (os.environ.get(api.PICTURES_ENV) or "1").strip().lower() not in ("0", "no", "off", "false")


def cell_level():
    try:
        v = float(os.environ.get("SARA_MOTION_CELL_LEVEL") or api.PICTURE_CELL_LEVEL)
    except ValueError:
        return api.PICTURE_CELL_LEVEL
    return v if v > 0 else api.PICTURE_CELL_LEVEL


def small(frame):
    """A decoded picture (an av.VideoFrame of any pixel format) -> its brightness as 36 rows of 64 floats, each the
    mean of the pixels it stands for (FFmpeg's area scaler: a blur that takes a sensor's noise out)."""
    g = frame.reformat(width=W, height=H, format="gray", interpolation="AREA").to_ndarray()
    return np.asarray(g, dtype=np.float32)


def _fit(prev, cur, use):
    """cur as a function of prev's brightness alone (the tone curve of a light, an exposure, a camera's switch to
    night, clipped where it clips), learned on the pixels where `use` is true: the median of cur over each band of
    prev's levels, joined by straight lines, and beyond the first and the last of them parallel to no change at
    all -> the part of cur it does not explain."""
    p, c = prev[use], cur[use]
    band = np.minimum((p * (BANDS / 256.0)).astype(np.int32), BANDS - 1)
    xs, ys = [], []
    for i in np.unique(band):
        sel = band == i
        if sel.sum() >= 4:
            xs.append(float(np.median(p[sel])))
            ys.append(float(np.median(c[sel])))
    if not xs:
        return cur - prev
    fit = np.interp(prev, xs, ys)
    # Beyond the curve's ends (levels that fewer than 4 pixels of a band have: the few bright pixels of a dark
    # picture, the few dark ones of a bright one) the light did what it did at the end.  np.interp alone says
    # "they all became the end's level": at a gate camera's dusk (December 2026) the camera's date, drawn white
    # into a picture that grew dark, stood 14 to 30 levels off a curve that ended at level 106, and the cells
    # under it changed in 164 of 828 key pictures where nothing but the light did; so, in 2.
    fit = np.where(prev > xs[-1], prev + (ys[-1] - xs[-1]), fit)
    fit = np.where(prev < xs[0], prev + (ys[0] - xs[0]), fit)
    return cur - np.clip(fit, 0.0, 255.0)


def parse_region(option, text):
    """The text of a --motion-area or --motion-ignore, 'rx,ry,rw,rh' ratios of the picture as --zoom has them ->
    (rx, ry, rw, rh); ValueError with words that name the option and the text where it is not one."""
    try:
        r = tuple(float(v) for v in str(text).split(","))
    except ValueError:
        r = ()
    if len(r) != 4 or any(v != v or abs(v) == float("inf") for v in r):
        raise ValueError(f"{option} needs four ratios rx,ry,rw,rh of the picture (as --zoom: 0,0,1,1 is the whole "
                         f"picture), not {text!r}")
    bad = next((v for v in r if not 0.0 <= v <= 1.0), None)
    if bad is not None:
        raise ValueError(f"{option} {text!r}: {bad:g} is outside 0..1")
    rx, ry, rw, rh = r
    if rw == 0 or rh == 0:
        raise ValueError(f"{option} {text!r}: its {'width' if rw == 0 else 'height'} is 0")
    # (a thousandth over is a ratio written short: 0.6667,0,0.3334,1)
    for name, end in (("rx + rw", rx + rw), ("ry + rh", ry + rh)):
        if end > 1.001:
            raise ValueError(f"{option} {text!r}: the rectangle leaves the picture ({name} is {end:g}, more than 1)")
    return rx, ry, min(rw, 1.0 - rx), min(rh, 1.0 - ry)


def region_cells(region):
    """A region (rx, ry, rw, rh) -> the cells it holds, GY rows of GX booleans: those whose centre lies inside it
    (left and top edges in, right and bottom out, so that regions side by side share no cell and leave none
    out); one that holds no cell's centre holds the cell its own centre lies in (a region drawn around one small
    light is not empty)."""
    rx, ry, rw, rh = region
    cx, cy = np.arange(GX) + 0.5, np.arange(GY) + 0.5
    eps = 1e-9
    xs = (cx >= rx * GX - eps) & (cx < (rx + rw) * GX - eps)
    ys = (cy >= ry * GY - eps) & (cy < (ry + rh) * GY - eps)
    mask = ys[:, None] & xs[None, :]
    if not mask.any():
        x = min(int((rx + rw / 2) * GX), GX - 1)
        y = min(int((ry + rh / 2) * GY), GY - 1)
        mask[y, x] = True
    return mask


def watched_cells(areas=(), ignores=(), who="the camera"):
    """The cells motion by pictures looks at: those of the areas (all cells where none is given) less those of
    the ignored regions -> GY rows of GX booleans, or None where neither is given (every cell); ValueError where
    nothing is left.  The camera (--motion-area, --motion-ignore) and tools/picture_replay.py (--area, --ignore)
    both take it from here."""
    if not areas and not ignores:
        return None
    watch = np.zeros((GY, GX), bool) if areas else np.ones((GY, GX), bool)
    for r in areas:
        watch |= region_cells(r)
    for r in ignores:
        watch &= ~region_cells(r)
    if not watch.any():
        raise ValueError(f"the areas and ignored regions of {who} leave no cell to watch")
    return watch


def regions_text(areas, ignores, watch):
    """The log line of a camera with regions: how many cells it watches, and the regions."""
    parts = [f"{int(watch.sum())} of {GX * GY} cells watched"]
    if areas:
        parts.append("area " + " ".join(api.region_text(r) for r in areas))
    if ignores:
        parts.append("ignored " + " ".join(api.region_text(r) for r in ignores))
    return "motion by pictures: " + "; ".join(parts)


def changed(prev, cur, level=None):
    """Two key pictures made small (small()) -> the cells that changed: GY rows of GX booleans."""
    return changed_level(prev, cur, level)[0]


def changed_level(prev, cur, level=None):
    """changed(), and the level a cell had to pass (Looks compares a cell's remembered looks at the same level).

    A cell changed where what the tone curve (_fit) leaves differs from it by more than the highest of: `level`
    (api.PICTURE_CELL_LEVEL), NOISE times the median cell (a dark room's noise and its compression leave every cell
    a little and some cells much: in a test stream of it the median was 1.3, the largest 9.1, of 255), and
    JUMP times the change of the whole picture's mean level (a camera's switch to night left 5.6 in a cell of a
    mean that fell from 164 to 66: a tone curve fits most of such a change, not all)."""
    level = cell_level() if level is None else level
    cells = _cells(_fit(prev, cur, np.ones(prev.shape, bool)))
    level = max(level, NOISE * float(np.median(cells)), JUMP * abs(float(cur.mean()) - float(prev.mean())))
    mask = cells > level
    n = int(mask.sum())
    if 0 < n < GX * GY:
        # again without the changed cells: a thing that moved must not bend the curve of the light
        keep = ~np.repeat(np.repeat(mask, CH, axis=0), CW, axis=1)
        if keep.sum() >= 64:
            mask = _cells(_fit(prev, cur, keep)) > level
    return mask, level


def region_of(mask):
    """Cells -> (how many, the rectangle around them as (rx, ry, rw, rh) fractions of the picture, or None)."""
    n = int(mask.sum())
    if not n:
        return 0, None
    ys, xs = np.nonzero(mask)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    return n, (x0 / GX, y0 / GY, (x1 - x0) / GX, (y1 - y0) / GY)


def pad_region(region, cells=1):
    """A region widened by `cells` cells on every side, clipped to the picture: a zoom on it shows the thing and
    what is around it (one cell is 120x120 of a 1080p picture: at a gate it showed half a car)."""
    if region is None or cells <= 0:
        return region
    x0, y0 = round(region[0] * GX) - cells, round(region[1] * GY) - cells
    x1, y1 = round((region[0] + region[2]) * GX) + cells, round((region[1] + region[3]) * GY) + cells
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(GX, x1), min(GY, y1)
    return (x0 / GX, y0 / GY, (x1 - x0) / GX, (y1 - y0) / GY)


def looks_wanted():
    try:
        v = int(os.environ.get(api.LOOKS_ENV) or api.PICTURE_LOOKS)
    except ValueError:
        return api.PICTURE_LOOKS
    return max(0, min(v, 64))


class Looks:
    """Each cell's last few looks (its 4 x 4 pixels of a key picture made small), each with when it was last seen.
    A cell that changed from the key picture before (changed()) counts only where its new look is unlike every look
    it remembers: lights that blink, a screen that alternates, a door that stands open or shut are silent once each
    of their looks was seen; something new in the cell is found.  A look seen again is kept as it is now (so it
    follows a slow change of the light); one not seen for forget_s is forgotten, and where the cell remembers as
    many as it can, the one seen longest ago makes room.  Memory: 10 kB a look a cell keeps (pixels and times; 40 kB
    for 4); time: comparing a key picture took 0.86 ms in place of 0.78 (1080p, a 24-core PC, December 2026),
    beside 6 to 44 ms to decode it."""
    def __init__(self, n, forget_s, alike=None):
        self.n, self.forget = int(n), float(forget_s)
        self.alike = api.PICTURE_ALIKE if alike is None else float(alike)
        self.pix = self.seen = self.cur = None

    def empty(self):
        return self.pix is None

    @staticmethod
    def _blocks(pic):
        return pic.reshape(GY, CH, GX, CW).transpose(0, 2, 1, 3).reshape(GY, GX, CH * CW)

    def start(self, pic, t):
        self.pix = np.zeros((GY, GX, self.n, CH * CW), np.float32)
        self.seen = np.full((GY, GX, self.n), -np.inf)
        self.cur = np.zeros((GY, GX), np.intp)
        self.pix[:, :, 0] = self._blocks(pic)
        self.seen[:, :, 0] = t

    def take(self, pic, mask, level, t):
        """The key picture of moment t, the cells that changed (mask) at `level` -> the changed cells whose look is
        new; the looks are brought up to date."""
        b = self._blocks(pic)
        self.seen[self.seen < t - self.forget] = -np.inf
        diff = np.abs(self.pix - b[:, :, None, :]).mean(axis=3)
        diff[np.isinf(self.seen)] = np.inf
        # the look before is unlike this one where it changed (the comparison with the tone curve says so)
        np.put_along_axis(diff, self.cur[:, :, None], np.inf, axis=2)
        best = diff.argmin(axis=2)
        known = mask & (np.take_along_axis(diff, best[:, :, None], axis=2)[:, :, 0] <= self.alike * level)
        new = mask & ~known
        slot = np.where(known, best, self.cur)
        lru = self.seen.argmin(axis=2)          # an empty one first (-inf), else the one seen longest ago
        slot = np.where(new, lru, slot)
        ys, xs = np.indices((GY, GX))
        self.pix[ys, xs, slot] = b
        self.seen[ys, xs, slot] = t
        self.cur = slot
        return new


def compare(prev, cur, level=None):
    """Two key pictures made small -> (changed cells, the rectangle around them or None)."""
    return region_of(changed(prev, cur, level))


def _cells(rest):
    """The mean absolute difference of each cell: GY rows of GX."""
    return np.abs(rest).reshape(GY, CH, GX, CW).mean(axis=(1, 3))


def active(cells):
    return api.PICTURE_CELLS_MIN <= cells <= api.PICTURE_CELLS_WHOLE


class KeyPictures:
    """The thread that makes a camera's key pictures small and compares them.  `found(t, cells, region)` is called
    on that thread for every key picture compared with one before it (activity.Activity.pictures)."""
    def __init__(self, found, looks=None, forget_s=None, pad=None, mute_later=False, alike=None):
        """looks: how many looks each cell remembers (api.PICTURE_LOOKS, SARA_MOTION_LOOKS; 0: none), forget_s: how
        long one unseen is kept, pad: cells the region is widened by, mute_later: a cell that begins to change at
        most key pictures later is muted too (the rule of December 2026 before the looks; tools/picture_replay.py
        --old)."""
        self._found = found
        n = looks_wanted() if looks is None else int(looks)
        self.looks = Looks(n, api.PICTURE_FORGET_S if forget_s is None else forget_s, alike) if n > 0 else None
        self.pad = api.PICTURE_PAD if pad is None else int(pad)
        self.mute_later = mute_later
        self._muted = None              # the cells left out as a clock (judge)
        self._cv = threading.Condition()
        self._item = None               # the key picture waiting: ("packet" | "frame", what, conn, t)
        self._busy = False
        self._stop = False
        self._thread = None
        self._prev = None               # (conn, small picture) of the key picture compared last
        self.decoders = 0               # decoders of its own opened (one a key picture where it decodes packets)
        self._no_decoder = None         # the connection no decoder could be opened for
        self.compared = self.skipped = self.failed = 0
        self.busy_s = 0.0               # the thread's time, decoding and comparing
        self.frames_ok = True           # the camera's decoded pictures can be used (else its packets are decoded)
        self._often = None              # each cell's share of key pictures that changed it, of late (OFTEN_ALPHA)
        self.watch = None               # the cells that are handed on (watched_cells); None: every cell
        self.areas, self.ignores = [], []

    def regions(self, areas=(), ignores=(), who="the camera"):
        """Where to look (--motion-area, --motion-ignore): regions (rx, ry, rw, rh); ValueError where they leave
        no cell.  Logged once, where any is given."""
        self.watch = watched_cells(areas, ignores, who)
        self.areas, self.ignores = list(areas), list(ignores)
        if self.watch is not None:
            logging.info(f"[KeyPictures] {regions_text(self.areas, self.ignores, self.watch)}")

    # ------------------------------------------------------------------ the decoder's thread
    def packet(self, data, conn, t):
        """A key picture's packet as it came (bytes), its connection (recent._Conn), when it came."""
        self._offer(("packet", data, conn, t))

    def frame(self, frame, data, conn, t):
        """A key picture the camera decoded anyway, with its packet should it not be usable."""
        self._offer(("frame", (frame, data), conn, t))

    def _offer(self, item):
        with self._cv:
            if self._stop:
                return
            if self._busy or self._item is not None:
                self.skipped += 1           # the camera never waits: the last is still being made
                return
            self._item = item
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="key pictures", daemon=True)
                self._thread.start()
            self._cv.notify()

    def close(self):
        with self._cv:
            self._stop = True
            self._item = None
            self._cv.notify()

    def counts(self):
        return {"compared": self.compared, "skipped": self.skipped, "failed": self.failed,
                "busy_s": round(self.busy_s, 3)}

    # ------------------------------------------------------------------ its own thread
    def _run(self):
        while True:
            with self._cv:
                while self._item is None and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                item, self._item, self._busy = self._item, None, True
            began = time.thread_time()
            try:
                self._take(*item)
            except Exception as e:          # whatever goes wrong here is not the camera's trouble
                self.failed += 1
                if self.failed in (1, 100):
                    logging.warning(f"[KeyPictures] a key picture could not be compared: {type(e).__name__}: "
                                    f"{str(e)[:120]}")
            finally:
                self.busy_s += time.thread_time() - began
                with self._cv:
                    self._busy = False

    def _take(self, how, what, conn, t):
        pic = None
        if how == "frame":
            frame, data = what
            try:
                pic = small(frame)
            except Exception as e:
                self.frames_ok = False      # (a picture in a device's memory): its packets from here on
                logging.info(f"[KeyPictures] the camera's decoded pictures cannot be read here ({str(e)[:80]}); "
                             f"its key pictures are decoded on their own")
                what = data
        if pic is None:
            pic = self._decode(what, conn)
            if pic is None:
                return
        prev, self._prev = self._prev, (conn, pic)
        if prev is None or prev[0] is not conn or prev[1].shape != pic.shape:
            if self._often is None:
                self._often = np.full((GY, GX), OFTEN_START)
            return                          # the first of a connection: nothing to compare with
        self.compared += 1
        self._found(t, *self.judge(prev[1], pic, t))

    def judge(self, prev, pic, t=None):
        """A key picture against the one before -> (cells, region): the changed cells that count and the rectangle
        around them (which holds where the thing was and where it is now), one cell wider on every side."""
        t = time.time() if t is None else t
        mask, level = changed_level(prev, pic)
        if self._often is None:
            self._often = np.full((GY, GX), OFTEN_START)
        # a cell that changes at most key pictures from the start on (a clock written into the picture) is left out
        # until it is still; one that begins to change later (a person at a desk) is not: rate alone does not mute
        self._often = self._often * (1 - OFTEN_ALPHA) + mask * OFTEN_ALPHA
        often = self._often > OFTEN_MUTE
        if self._muted is None:
            self._muted = often
        self._muted = often if self.mute_later else self._muted & often
        count = mask & ~self._muted
        if self.looks is not None:
            if self.looks.empty():
                self.looks.start(prev, t)
            count &= self.looks.take(pic, mask, level, t)
        # The regions choose among the cells that count, after all of the above: the looks, the clock and the share
        # are kept for every cell, and more than half the picture is the light (activity.py says so of the count
        # handed on), whatever the regions: a lamp switched on is not motion in a small area.
        if self.watch is not None and int(count.sum()) <= api.PICTURE_CELLS_WHOLE:
            count &= self.watch
        n, region = region_of(count)
        return n, pad_region(region, self.pad)

    def _decode(self, data, conn):
        """A key picture's packet -> its picture made small, by a decoder of its own opened for it and closed after:
        one kept open holds its pictures' memory (a 2160p HEVC camera's process +84 MB, a 1080p H.264 one's +12 MB),
        one opened each time hands it back (+4 MB and +2 MB) for a little more time (41 ms a key picture in place of
        25 at 2160p, 4.7 in place of 3.8 at 1080p; a 24-core PC, December 2026)."""
        import av
        from . import recent
        if self._no_decoder is conn:
            return None
        try:
            ctx = recent.decoder(conn, 1, "motion by pictures")
        except Exception as e:
            self._no_decoder = conn
            logging.info(f"[KeyPictures] key pictures are not compared on this connection: {e}")
            return None
        self.decoders += 1
        frames = None
        try:
            frames = list(ctx.decode(av.Packet(data))) + list(ctx.decode(None))
            frames = [f for f in frames if f.width and f.height]
            return small(frames[-1]) if frames else None
        finally:
            del ctx, frames
            recent.give_back()
