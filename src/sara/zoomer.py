"""Zoom math: the zoomed region in frame pixels, and what the window shows of it."""
import logging
from PySide6.QtCore import QRectF, QPointF

# What becomes of a picture that has not the window's shape (key Z): shown whole with bars beside it, cut until
# there are none, or pulled to the window's shape.
FITS = ("fit", "fill", "stretch")


def _within(v, low, high):
    return min(max(low, v), high)


class Zoomer(QRectF):
    """The zoomed region of the picture, in frame pixels (the rectangle itself). It is what the user chose
    and what is remembered; what the window shows is view_rect(): the region widened to the window's
    shape, so resizing the window keeps the region and reveals the picture around it, and narrowing the
    window back shows exactly the region again. The wheel and Ctrl-drag act on what is shown.
    `fitting` (one of FITS) says what is done where that leaves bars; the region knows nothing of it."""
    def __init__(self, w_video: int, h_video: int, w_widget: int, h_widget: int):
        super().__init__(0, 0, w_video, h_video)

        self.w_video = w_video
        self.h_video = h_video
        self.w_widget = w_widget
        self.h_widget = h_widget
        self.fitting = FITS[0]
        self.cut_at = (0.5, 0.5)        # fill: which part of a picture too wide or too tall: 0 one end, 1 the other
        self._scale_cache = 1.0
        self._calc_scale()
        logging.trace(
            f"[Zoomer] __init__: {self.getRect()}, "
            f"video:({self.w_video}x{self.h_video}), "
            f"widget:({self.w_widget}x{self.h_widget})"
        )


    #def toRect(self): return self

    def set_rect(self, r):
        x1, y1 = max(0, r.x()), max(0, r.y())
        x2 = min(self.w_video, r.x() + r.width())
        y2 = min(self.h_video, r.y() + r.height())
        w, h = max(1, x2 - x1), max(1, y2 - y1)
        self.setRect(x1, y1, w, h)

        self._calc_scale()
        logging.debug(
            f"[Zoomer] set_rect: {self.getRect()}, "
            f"video:({self.w_video}x{self.h_video}), "
            f"widget:({self.w_widget}x{self.h_widget})"
        )

    def reset(self):
        self.setRect(0,0, self.w_video, self.h_video)
        self.cut_at = (0.5, 0.5)
        self._calc_scale()
        logging.debug(
            f"[Zoomer] reset: {self.getRect()}, "
            f"video:({self.w_video}x{self.h_video}), "
            f"widget:({self.w_widget}x{self.h_widget})"
        )

    def resize(self, w, h):
        """The window changed size: the region stays, the scale follows (see view_rect)."""
        self.w_widget = w
        self.h_widget = h
        self._calc_scale()

    def next_fit(self):
        """Z: the next of FITS."""
        self.fitting = FITS[(FITS.index(self.fitting) + 1) % len(FITS)]
        self.cut_at = (0.5, 0.5)
        self._calc_scale()

    def _to_window(self, r, at=(0.5, 0.5)):
        """The largest part of r that has the window's shape, its middle or the part `at` says."""
        wr = self.w_widget / self.h_widget
        w, h = min(r.width(), r.height() * wr), min(r.height(), r.width() / wr)
        return QRectF(r.x() + (r.width() - w) * at[0], r.y() + (r.height() - h) * at[1], w, h)

    def _set(self, r: QRectF):
        self.setRect(r.x(), r.y(), r.width(), r.height())

    def view_rect(self) -> QRectF:
        """What the window shows: the region widened about its centre to the window's shape, so the
        space a resize adds shows the picture around the region instead of black bars. It stops at the
        frame's edges (shifted, not cut) and only the part no picture can fill is letterboxed, and the
        region itself is shown whole: "fit". "fill" cuts what would leave bars; "stretch" shows the region
        as it is, in the window's shape."""
        vw, vh, ww, wh = self.w_video, self.h_video, self.w_widget, self.h_widget
        if ww <= 0 or wh <= 0 or vw <= 0 or vh <= 0:
            return QRectF(0, 0, vw, vh)
        x, y, w, h = self.x(), self.y(), self.width(), self.height()
        if self.fitting == "stretch" or not self.is_zoom():
            whole = QRectF(x, y, w, h)
            return self._to_window(whole, self.cut_at) if self.fitting == "fill" else whole
        wr = ww / wh
        if w / h < wr: nw, nh = min(vw, h * wr), h      # window wider than the region: more at the sides
        else: nw, nh = w, min(vh, w / wr)                # taller: more above and below
        nx = min(max(0.0, x + (w - nw) / 2), vw - nw)
        ny = min(max(0.0, y + (h - nh) / 2), vh - nh)
        v = QRectF(nx, ny, nw, nh)
        return self._to_window(v, self.cut_at) if self.fitting == "fill" else v

    def part(self):
        """What the window shows, as fractions of the picture: (x, y, width, height)."""
        v, vw, vh = self.view_rect(), self.w_video or 1, self.h_video or 1
        return v.x() / vw, v.y() / vh, v.width() / vw, v.height() / vh

    def scale(self):
        return self._scale_cache

    def _calc_scale(self):
        ww, wh = self.w_widget, self.h_widget
        if ww <= 0 or wh <= 0:
            self._scale_cache = 1.0; return
        v = self.view_rect()
        vw, vh = v.width(), v.height()
        if vw <= 0 or vh <= 0:
            self._scale_cache = 1.0; return
        fr = vw / vh; wr = ww / wh
        if fr < wr: h = float(wh); w = h * fr
        else: w = float(ww); h = w / fr
        self._scale_cache =  w / vw # or h / vh
        #print(self)

    def is_zoom(self):
        x, y, w, h = self.getRect()
        vw, vh = self.w_video, self.h_video
        return x != 0 or y != 0 or w != vw  or h != vh

    def ratio(self):
        """Aspect ratio the picture has in the window (the region widened to it: view_rect)."""
        v = self.view_rect()
        if self.fitting == "stretch" and self.w_widget > 0 and self.h_widget > 0:
            return self.w_widget / self.h_widget
        return v.width() / v.height() if v.height() > 0 else 1

    def movable(self):
        """Whether there is more of the picture than the window shows: a zoomed region, or a cut ("fill")."""
        v = self.view_rect()
        return self.is_zoom() or self.w_video - v.width() > 1 or self.h_video - v.height() > 1

    def pan(self, dx, dy):
        """Ctrl-drag: move the region by a pointer movement of (dx, dy) window pixels, the picture
        following the pointer; it stops at the frame's edges. Unzoomed and cut, the cut moves."""
        if not self.movable(): return
        v = self.view_rect()                     # what is shown is what moves
        sx = sy = self._scale_cache or 1.0
        if self.fitting == "stretch": sx, sy = self.w_widget / v.width(), self.h_widget / v.height()
        room_x, room_y = self.w_video - v.width(), self.h_video - v.height()
        x, y = _within(v.x() - dx / sx, 0.0, room_x), _within(v.y() - dy / sy, 0.0, room_y)
        if self.is_zoom():
            self.setRect(x, y, v.width(), v.height())
            self._calc_scale()
        else: self._cut_from(x, y, room_x, room_y)

    def _cut_from(self, x, y, room_x, room_y):
        self.cut_at = tuple(_within(p / room, 0.0, 1.0) if room > 0 else 0.5 for p, room in ((x, room_x), (y, room_y)))

    def fit_widget(self):
        """Middle click: the region becomes what is shown, the picture a resize revealed included, cut to the
        window's shape where there are bars."""
        v = self.view_rect()
        if self.fitting == "fit":
            cut = self._to_window(v)
            if v.width() - cut.width() >= 1 or v.height() - cut.height() >= 1: v = cut
        elif not self.is_zoom(): return          # nothing beside the picture, and no region to take over
        self.set_rect(v)

    def _zoom_without_bars(self, pos, step):
        """zoom() where the picture fills the window ("fill", "stretch"): what is shown grows or shrinks around
        the pointer and keeps its shape; it is moved, not cut, at the frame's edges."""
        v, vw, vh = self.view_rect(), self.w_video, self.h_video
        k = (10 / 11) ** step
        w, h = v.width() * k, v.height() * k
        if step > 0 and (w < 50 or h < 30): return
        if self.fitting == "fill" and (w >= vw or h >= vh):     # out as far as it goes: no region any more
            self.reset()
            full = self.view_rect()
            room_x, room_y = vw - full.width(), vh - full.height()
            self._cut_from(v.center().x() - full.width() / 2, v.center().y() - full.height() / 2, room_x, room_y)
            return
        w, h = min(w, vw), min(h, vh)
        fx = 0.5 if pos is None else _within(pos.x() / self.w_widget, 0.0, 1.0)
        fy = 0.5 if pos is None else _within(pos.y() / self.h_widget, 0.0, 1.0)
        self.setRect(_within(v.x() + (v.width() - w) * fx, 0.0, vw - w), _within(v.y() + (v.height() - h) * fy, 0.0, vh - h), w, h)
        self._calc_scale()

    def zoom(self, pos, step):
        if self.fitting != "fit":
            self._zoom_without_bars(pos, step)
            return
        if step != 0 and self.is_zoom():
            self._set(self.view_rect())          # zoom from what is shown, not from the region alone
        if pos == None:
            pos = QPointF(self.w_widget / 2, self.h_widget / 2)
        else:
            pos = QPointF(pos)

        # transform from widget to frame coordinate
        f_ratio = self.width() / self.height()
        w_ratio = self.w_widget / self.h_widget
        if w_ratio < f_ratio:
            ratio_fw = self.width() / self.w_widget
        else:
            ratio_fw = self.height() / self.h_widget
        pos = pos * ratio_fw + self.topLeft()
        diff_x = (self.w_widget * ratio_fw - self.width()) / 2
        diff_y = (self.h_widget * ratio_fw - self.height()) / 2
        pos.setX(pos.x() - diff_x)
        pos.setY(pos.y() - diff_y)

        #cut outside of frame area if  x < 0 or x > h or w
        pos.setX(pos.x() if pos.x() >= self.left() else self.left())
        pos.setY(pos.y() if pos.y() >= self.top() else self.top())
        pos.setX(pos.x() if pos.x() <= self.right() else self.right())
        pos.setY(pos.y() if pos.y() <= self.bottom() else self.bottom())

        # zooming calculate: 10 % per step (a key press, a wheel notch); a hi-res wheel or touchpad sends
        # fractions of a notch and zooms by that fraction
        K = (10 / 11) ** step if step > 0 else (11 / 10) ** -step
        x1 = pos.x() - (pos.x() - self.left()) * K
        x2 = pos.x() + (self.right() - pos.x()) * K
        y1 = pos.y() - (pos.y() - self.top()) * K
        y2 = pos.y() + (self.bottom() - pos.y()) * K

        # zomming out
        if step > 0:
            if x2 - x1 < 50 or y2 - y1 < 30:
                self._calc_scale()
                return

            if w_ratio < f_ratio:
                y1 = self.top()
                y2 = self.bottom()
                f_ratio = (x2 - x1) / (y2 - y1)
                if w_ratio > f_ratio:
                    h = y2 - y1
                    h1 = pos.y() - y1
                    h2 = y2 - pos.y()
                    target_h =  (x2 - x1)  / w_ratio
                    df = h - target_h
                    df1 = df * h1 / h
                    df2 = df * h2 / h
                    y1 = y1 + df1
                    y2 = y2 - df2

            elif w_ratio > f_ratio:
                x1 = self.left()
                x2 = self.right()
                f_ratio = (x2 - x1) / (y2 - y1)
                if w_ratio < f_ratio:
                    w = x2 - x1
                    w1 = pos.x() - x1
                    w2 = x2 - pos.x()
                    target_w =  (y2 - y1)  * w_ratio
                    df = w - target_w
                    df1 = df * w1 / w
                    df2 = df * w2 / w
                    x1 = x1 + df1
                    x2 = x2 - df2

        # zomming in
        elif step <= 0:
            if x2 - x1 > self.w_video:
                x1 = 0
                x2 = self.w_video
            if y2 - y1 > self.h_video:
                y1 = 0
                y2 = self.h_video


        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(self.w_video, x2), min(self.h_video, y2)
        w, h = max(1, x2 - x1), max(1, y2 - y1)
        self.setRect(x1, y1, w, h)
        self._calc_scale()




