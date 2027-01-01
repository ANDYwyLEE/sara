"""Zoomer: the zoom is a region of the picture; the window shows it widened to its own shape (view_rect), and
where that leaves bars the picture is shown whole, cut or stretched (FITS)."""
import pytest
from PySide6.QtCore import QPointF, QRect

from sara import logsync  # noqa: F401  (installs logging.trace before zoomer logs)
from sara.zoomer import Zoomer

REGION = (768, 108, 384, 864)      # a tall region of a 1920x1080 frame, the shape of a 400x900 window


def tall():
    z = Zoomer(1920, 1080, 400, 900)
    z.set_rect(QRect(*REGION))
    return z


def test_resizing_keeps_the_region_and_shows_the_picture_around_it():
    z = tall()
    assert z.view_rect().getRect() == REGION and z.scale() == pytest.approx(900 / 864)
    z.resize(1600, 900)                                     # widened: the sides show the picture
    assert z.getRect() == REGION                            # the region is untouched
    v = z.view_rect()
    assert v.height() == 864 and v.width() == pytest.approx(864 * 1600 / 900)
    assert v.center().x() == pytest.approx(768 + 192) and z.ratio() == pytest.approx(1600 / 900)
    assert z.width() / z.height() == pytest.approx(384 / 864) and z.scale() == pytest.approx(900 / 864)
    z.resize(400, 1200)                                     # taller: more above and below, until the frame ends
    v = z.view_rect()
    assert (v.width(), v.height(), v.y()) == (384, 1080, 0) and v.contains(QRect(*REGION))
    assert z.ratio() == pytest.approx(384 / 1080)           # the rest of the window is letterboxed
    z.resize(400, 900)                                      # and back: exactly the region
    assert z.view_rect().getRect() == REGION


def test_view_stops_at_the_frame_edge_and_letterboxes_only_what_no_picture_can_fill():
    z = Zoomer(1920, 1080, 1600, 900)
    z.set_rect(QRect(0, 108, 384, 864))                     # region at the left edge: the view shifts right
    v = z.view_rect()
    assert v.x() == 0 and v.width() == pytest.approx(1536)
    z = Zoomer(1920, 1080, 2000, 900)                       # wider than the frame can fill
    z.set_rect(QRect(100, 0, 200, 1080))
    v = z.view_rect()
    assert (v.width(), v.height()) == (1920, 1080) and z.ratio() == pytest.approx(16 / 9)   # bars at the sides
    z = Zoomer(1920, 1080, 400, 900)                        # no zoom: the whole frame, as before
    assert z.view_rect().getRect() == (0, 0, 1920, 1080) and z.ratio() == pytest.approx(16 / 9)


def test_wheel_pan_and_middle_click_act_on_what_is_shown():
    z = tall()
    z.resize(1600, 900)
    z.zoom(None, 1)                                         # one notch in, from the widened view
    assert z.width() == pytest.approx(1536 * 10 / 11) and z.width() / z.height() == pytest.approx(1600 / 900)
    z = tall()
    z.pan(100, 0)                                           # the picture follows the pointer: 100 px right
    assert z.x() == pytest.approx(768 - 100 * 864 / 900) and z.getRect()[2:] == (384, 864)
    z.pan(-100000, 0); z.pan(0, 100000)                     # stops at the frame's edges
    assert (z.x(), z.y()) == (1920 - 384, 0)
    z = tall()
    z.resize(1600, 900)
    z.fit_widget()                                          # middle click: the shown picture is the region now
    assert z.getRect() == tuple(round(v) for v in z.view_rect().getRect()) and z.width() == pytest.approx(1536)
    z = Zoomer(1920, 1080, 400, 900)
    z.fit_widget()                                          # unzoomed: the frame cut to the window's shape
    assert z.is_zoom() and z.height() == 1080 and z.width() == pytest.approx(480)
    z.resize(400, 450); z.reset()                           # Esc: the whole frame again
    assert not z.is_zoom()


def test_middle_click_takes_the_bars_away_whatever_was_zoomed_before():
    """1 January 2027: bars at the sides, and the middle click did nothing: a region as wide as the picture was
    left from an earlier one, and the click only made it the region again."""
    for before in ((2000, 720), (1280, 1000), None):
        for window in ((2300, 720), (1280, 1100)):
            z = Zoomer(1280, 720, 1280, 720)
            if before:
                z.resize(*before); z.fit_widget()
            z.resize(*window)
            z.fit_widget()
            assert z.ratio() == pytest.approx(window[0] / window[1], rel=2e-3), (before, window)
    for window in ((1280, 720), (1601, 900), (853, 480)):   # no bars to speak of: no region nobody sees is left behind
        z = Zoomer(1280, 720, *window)
        z.fit_widget()
        assert not z.is_zoom(), window


def test_fill_and_stretch_leave_no_bars_and_fit_comes_back_as_it_was():
    for window in ((3440, 1440), (900, 1200)):
        z = Zoomer(1920, 1080, *window)
        whole, wr = (0, 0, 1920, 1080), window[0] / window[1]
        assert z.fitting == "fit" and z.ratio() == pytest.approx(16 / 9)
        z.next_fit()
        v = z.view_rect()
        assert z.fitting == "fill" and z.ratio() == pytest.approx(wr) and v.width() / v.height() == pytest.approx(wr)
        assert v.center() == QPointF(960, 540) and (v.width() == 1920 or v.height() == 1080)      # cut no more than needed
        z.next_fit()
        assert z.fitting == "stretch" and z.ratio() == pytest.approx(wr) and z.view_rect().getRect() == whole
        assert z.part() == (0, 0, 1, 1)
        z.next_fit()
        assert z.fitting == "fit" and z.view_rect().getRect() == whole and not z.is_zoom()        # the region: never touched


def test_a_cut_picture_moves_under_ctrl_drag_and_the_wheel_leaves_no_region_behind():
    z = Zoomer(1920, 1080, 3440, 1440)
    assert not z.movable()                                  # the whole picture is there: nothing to move to
    z.next_fit()
    assert z.movable()
    z.pan(0, 5000)                                          # the picture follows the pointer down: its top comes
    assert z.view_rect().y() == 0 and not z.is_zoom()
    z.pan(0, -5000)
    assert z.view_rect().bottom() == pytest.approx(1080) and z.view_rect().x() == 0 and not z.is_zoom()
    z.pan(0, 100)
    y, s = z.view_rect().y(), z.scale()
    assert y == pytest.approx(1080 - z.view_rect().height() - 100 / s)
    z.zoom(None, 3)
    assert z.is_zoom() and z.ratio() == pytest.approx(3440 / 1440) and z.view_rect().width() == pytest.approx(1920 * (10 / 11) ** 3)
    z.zoom(None, -4)                                        # out again, further than it goes
    assert not z.is_zoom() and z.view_rect().y() == pytest.approx(y, abs=2)


def test_the_wheel_keeps_the_point_under_the_pointer_in_every_fit():
    for fitting in ("fill", "stretch"):
        z = Zoomer(1920, 1080, 3440, 1440)
        z.fitting = fitting

        def under(px, py):
            v = z.view_rect()
            return v.x() + px / 3440 * v.width(), v.y() + py / 1440 * v.height()
        p = (2500, 300)
        at, shape = under(*p), z.view_rect().width() / z.view_rect().height()
        z.zoom(QPointF(*p), 2)
        assert under(*p) == pytest.approx(at) and z.view_rect().width() / z.view_rect().height() == pytest.approx(shape)
        v = z.view_rect()
        z.pan(-344, 0)                                      # a tenth of the window: a tenth of what is shown
        assert z.view_rect().x() == pytest.approx(min(1920 - v.width(), v.x() + v.width() / 10))
