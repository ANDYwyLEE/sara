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
NOVA_MOTION_PICTURES=0."""
import logging
import os
import threading
import time

import numpy as np

import api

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
        v = float(os.environ.get("NOVA_MOTION_CELL_LEVEL") or api.PICTURE_CELL_LEVEL)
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
    prev's levels, joined by straight lines -> the part of cur it does not explain."""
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
    return cur - np.interp(prev, xs, ys)


def changed(prev, cur, level=None):
    """Two key pictures made small (small()) -> the cells that changed: GY rows of GX booleans.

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
    return mask


def region_of(mask):
    """Cells -> (how many, the rectangle around them as (rx, ry, rw, rh) fractions of the picture, or None)."""
    n = int(mask.sum())
    if not n:
        return 0, None
    ys, xs = np.nonzero(mask)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    return n, (x0 / GX, y0 / GY, (x1 - x0) / GX, (y1 - y0) / GY)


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
    def __init__(self, found):
        self._found = found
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
        self._found(t, *self.judge(prev[1], pic))

    def judge(self, prev, pic):
        """A key picture against the one before -> (cells, region): the changed cells that count and the rectangle
        around them, which holds where the thing was and where it is now."""
        mask = changed(prev, pic)
        # a cell that changes at most key pictures (a clock written into the picture, a screen, leaves in the
        # wind) is left out until it is still again: else it is one event without end
        self._often = self._often * (1 - OFTEN_ALPHA) + mask * OFTEN_ALPHA
        return region_of(mask & (self._often <= OFTEN_MUTE))

    def _decode(self, data, conn):
        """A key picture's packet -> its picture made small, by a decoder of its own opened for it and closed after:
        one kept open holds its pictures' memory (a 2160p HEVC camera's process +84 MB, a 1080p H.264 one's +12 MB),
        one opened each time hands it back (+4 MB and +2 MB) for a little more time (41 ms a key picture in place of
        25 at 2160p, 4.7 in place of 3.8 at 1080p; a 24-core PC, December 2026)."""
        import av
        import recent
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
