"""`sara screens` and `sara place`: the screens' numbering and the grids' arithmetic (util.py, no Qt), the launcher
against the world's camera windows (tests/api_world.py: six windows on two monitors), and the window itself
(view.py) on Qt's offscreen platform, there with two screens in a process of its own."""
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time

import pytest

from sara import api
from sara import cams
from sara import util

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------- screens and grids, without Qt

def test_screens_are_numbered_left_to_right_then_top_to_bottom():
    screens = [{"name": "primary", "x": 0, "y": 0, "width": 2560, "height": 1440},
               {"name": "above", "x": -1920, "y": -1080, "width": 1920, "height": 1080},
               {"name": "left", "x": -1920, "y": 0, "width": 1920, "height": 1080},
               {"name": "right", "x": 2560, "y": 200, "width": 1080, "height": 1920}]
    got = util.number_screens(screens)
    assert [(s["screen"], s["name"]) for s in got] == [(1, "above"), (2, "left"), (3, "primary"), (4, "right")]
    assert util.screen_at((-1000, 100, 400, 300), got) == 2                  # its centre decides
    assert util.screen_at((2400, 100, 400, 300), got) == 4                   # centre at 2600: the right one
    assert util.screen_at((5000, 5000, 10, 10), got) is None
    assert screens[0].get("screen") is None                                   # (the list given is left alone)


def test_overlap_is_a_common_area_not_a_common_edge():
    assert util.overlap((0, 0, 100, 100), (99, 99, 10, 10))
    assert not util.overlap((0, 0, 100, 100), (100, 0, 100, 100))
    assert not util.overlap((0, 0, 100, 100), None)


def test_cells_in_reading_order_a_block_and_the_free_cells_after_it():
    assert util.grid_cells(3, 2, 6) == [[1], [2], [3], [4], [5], [6]]
    assert util.grid_cells(3, 2, 2, first=5) == [[5], [6]]
    assert util.grid_cells(3, 3, 6, span=(2, 2)) == [[1, 2, 4, 5], [3], [6], [7], [8], [9]]
    assert util.grid_cells(4, 3, 3, first=6, span=(2, 2)) == [[6, 7, 10, 11], [8], [9]]
    with pytest.raises(ValueError, match="7 cameras and 6 places"):
        util.grid_cells(3, 2, 7)
    with pytest.raises(ValueError, match="3 cameras and 2 places from cell 5"):
        util.grid_cells(3, 2, 3, first=5)
    with pytest.raises(ValueError, match="leaves the grid"):
        util.grid_cells(3, 3, 1, first=3, span=(2, 1))
    with pytest.raises(ValueError, match="cells 1 to 6"):
        util.grid_cells(3, 2, 1, first=7)


def test_a_grid_of_pictures_keeps_their_shape_and_is_centred():
    area = (0, 0, 1920, 1080)
    cells = util.grid_cells(3, 2, 6)
    rects = util.grid_rects(area, 3, 2, cells, [16 / 9] * 5 + [4 / 3])
    assert rects[:3] == [(0, 180, 640, 360), (640, 180, 640, 360), (1280, 180, 640, 360)]
    assert rects[5] == (1360, 540, 480, 360)               # 4:3 in a 16:9 cell: as large as fits, centred
    # the whole area divided, with gaps between and at the edges
    filled = util.grid_rects(area, 2, 2, util.grid_cells(2, 2, 4), [16 / 9] * 4, fill=True, gap=10)
    assert filled == [(10, 10, 945, 525), (965, 10, 945, 525), (10, 545, 945, 525), (965, 545, 945, 525)]
    # a monitor left of the primary one (negative x), a panel at the top (area begins at y 30)
    left = util.grid_rects((-1920, 30, 1920, 1050), 2, 1, util.grid_cells(2, 1, 2), [16 / 9, 16 / 9])
    assert left == [(-1920, 285, 960, 540), (-960, 285, 960, 540)]
    # a block of 2x2 cells is as large as two cells and the gap between them
    big = util.grid_rects((0, 0, 1920, 1080), 3, 3, util.grid_cells(3, 3, 2, span=(2, 2)), [16 / 9] * 2, gap=0)
    assert big[0] == (0, 0, 1280, 720) and big[1] == (1280, 0, 640, 360)


@pytest.mark.parametrize("area", [(0, 0, 3440, 1440), (0, 25, 2048, 1042), (0, 0, 1920, 1080), (-1917, 7, 1913, 1031),
                                  (1920, 0, 2560, 1400)])
@pytest.mark.parametrize("cols,rows,span,gap", [(3, 2, (1, 1), 0), (3, 3, (2, 2), 8), (4, 3, (2, 2), 5),
                                                (2, 2, (1, 1), 13), (4, 4, (3, 2), 0), (5, 2, (1, 1), 7)])
def test_a_grid_s_windows_of_one_shape_have_one_size_and_line_up(area, cols, rows, span, gap):
    """Without `--fill`: one cell size in whole pixels for the grid, so that windows of the cells' shape are one
    size, lefts are equal in a column and tops in a row, neighbours are `gap` apart, a span's block ends where
    its cells end, and nothing leaves the area; a picture of another shape is fitted and centred in its cell."""
    n = cols * rows - span[0] * span[1] + 1
    blocks = util.grid_cells(cols, rows, n, span=span)
    ratios = [16 / 9] * n
    ratios[-1] = 4 / 3                                       # (one camera of another shape, in the last cell)
    rects = util.grid_rects(area, cols, rows, blocks, ratios, gap=gap)
    ax, ay, aw, ah = area
    for x, y, w, h in rects:
        assert ax <= x and ay <= y and x + w <= ax + aw and y + h <= ay + ah
    singles = {b[0]: r for b, r, q in zip(blocks, rects, ratios) if len(b) == 1 and q == 16 / 9}
    assert len({(r[2], r[3]) for r in singles.values()}) == 1                 # one size
    cw, ch = next(iter(singles.values()))[2:]
    lefts, tops = {}, {}
    for k, (x, y, w, h) in singles.items():
        lefts.setdefault((k - 1) % cols, set()).add(x)
        tops.setdefault((k - 1) // cols, set()).add(y)
    assert all(len(v) == 1 for v in lefts.values()) and all(len(v) == 1 for v in tops.values())
    for k, (x, y, w, h) in singles.items():                  # the neighbour to the right and below: gap apart
        if k % cols and k + 1 in singles:
            assert singles[k + 1][0] - (x + w) == gap
        if k + cols in singles:
            assert singles[k + cols][1] - (y + h) == gap
    big = rects[0]                                           # the span's block: its cells' edges
    c0, r0 = (blocks[0][0] - 1) % cols, (blocks[0][0] - 1) // cols
    x0, y0 = min(v for c, s_ in lefts.items() for v in s_), min(v for r, s_ in tops.items() for v in s_)
    block = (x0 + c0 * (cw + gap), y0 + r0 * (ch + gap), span[0] * cw + (span[0] - 1) * gap,
             span[1] * ch + (span[1] - 1) * gap)
    if span[0] == span[1]:                                   # (a block of the cells' shape: the whole block)
        assert big == block
    else:                                                    # (another shape: fitted in it, centred)
        assert block[0] <= big[0] and block[1] <= big[1] and big[0] + big[2] <= block[0] + block[2] and \
            big[1] + big[3] <= block[1] + block[3] and (big[2] == block[2] or big[3] == block[3])
    odd, cell = rects[-1], blocks[-1][0]                     # the 4:3 one: inside its cell, centred, its shape
    cx, cy = x0 + (cell - 1) % cols * (cw + gap), y0 + (cell - 1) // cols * (ch + gap)
    assert cx <= odd[0] and cy <= odd[1] and odd[0] + odd[2] <= cx + cw and odd[1] + odd[3] <= cy + ch
    assert abs(odd[2] / odd[3] - 4 / 3) < 0.01 and (odd[2] == cw or odd[3] == ch)


def test_the_grid_chosen_for_a_number_of_cameras_gives_the_largest_pictures():
    hd = 16 / 9
    assert util.choose_grid((0, 0, 1920, 1080), 1, hd) == (1, 1)
    assert util.choose_grid((0, 0, 1920, 1080), 4, hd) == (2, 2)
    assert util.choose_grid((0, 0, 1920, 1080), 6, hd) == (3, 2)
    assert util.choose_grid((0, 0, 3840, 1080), 2, hd) == (2, 1)                # a wide area: side by side
    assert util.choose_grid((0, 0, 1080, 1920), 3, hd) == (1, 3)                # a monitor on its side
    cols, rows = util.choose_grid((0, 0, 1920, 1080), 4, hd, span=(2, 2))      # one large and three more
    util.grid_cells(cols, rows, 4, span=(2, 2))                                 # (they fit)
    assert (cols, rows) == (3, 3)


def test_the_options_rules_are_the_table_s():
    now = 1_797_000_000.0
    for words, said in ((["kitchen", "--geometry", "0,0,640,360", "--grid", "2x2"],
                         "`--geometry` does not go with `--grid`, `--screen`"),
                        (["a", "b", "--geometry", "0,0,640,360"], "`--geometry` takes one camera id."),
                        (["--fullscreen", "on", "--grid", "2x2"], "`--fullscreen` does not go with `--grid`"),
                        (["--gap", "4"], "`--cell`, `--span`, `--fill` and `--gap` need `--grid` or `--screen`."),
                        (["--grid", "3"], "`--grid` is CxR"), (["--geometry", "0,0,0,10"], "x,y,w,h in whole pixels"),
                        (["--fullscreen", "toggle"], "`--fullscreen` is on or off"),
                        (["--screen", "a/b"], "a screen's number from 1")):
        values, bad = api.parse_cli("place", words, now)
        assert values is None and said in bad["message"] and bad["hint"] == "sara api place", (words, bad)
    values, _ = api.parse_cli("place", ["a", "--screen", "2", "--grid", "3X2", "--span", "2x1"], now)
    assert (values["grid"], values["span"], values["cell"], values["gap"]) == ("3x2", "2x1", 1, 0)
    assert values.given == {"screen", "grid", "span"}
    assert api.parse_cli("place", ["a", "--geometry", "-1920,0,960,540"], now)[0]["geometry"] == "-1920,0,960,540"
    bad = api.parse_cli("screens", ["kitchen"], now)[1]
    assert "takes no camera id" in bad["message"] and "`--json`" in bad["message"]


# ---------------------------------------------------------------- the launcher against the world's windows

@pytest.fixture
def windows(tmp_path):
    import api_world
    return api_world.World(tmp_path, windows=True)


def run(world, line):
    out = world.run(line)
    return [json.loads(x) for x in out["stdout"].splitlines() if x.startswith("{")], out


def test_a_read_says_where_the_windows_are_and_which_overlap(windows):
    got, out = run(windows, "place --json")
    assert out["exit"] == 0 and [r["camera"] for r in got] == list(windows.windows)
    by = {r["camera"]: r for r in got}
    assert by["kitchen"]["overlaps"] == ["hall"] and by["hall"]["overlaps"] == ["kitchen"]
    assert by["garage"]["screen"] == 2 and by["entrance"]["zoom"] == "0.25,0.25,0.5,0.5"
    assert all(r["step"] == "read" and r["cells"] == [] and r["grid"] is None for r in got)


def test_a_placement_is_read_back_from_the_window_after_the_move(windows, monkeypatch):
    """A window manager that puts every window 30 pixels lower than asked (a title bar it adds): the reply is
    where the window is, and a note says what was asked."""
    import api_world
    real = api_world._Window.place

    def lower(self, geometry=None, zoom=None, **kw):
        if geometry:
            x, y, w, h = util.parse_geom(geometry)
            geometry = f"{x},{y + 30},{w},{h}"
        return real(self, geometry, zoom, **kw)
    monkeypatch.setattr(api_world._Window, "place", lower)
    monkeypatch.setattr(cams, "PLACE_SETTLE_S", 0.01)
    got, out = run(windows, "place kitchen hall --screen 1 --grid 2x1 --json")
    assert out["exit"] == 0
    k, h = got
    assert k["step"] == "placed" and k["geometry"] == "0,300,960,540" and k["cells"] == [1] and k["grid"] == "2x1"
    assert k["notes"] == ["asked 0,270,960,540, got 0,300,960,540: the window manager's choice, or the window's "
                          "smallest size (96x54)"]
    assert h["geometry"] == "960,300,960,540" and windows.windows["hall"].normal == (960, 300, 960, 540)


def test_a_dry_run_moves_nothing_and_says_what_would_overlap(windows):
    before = {c: w.normal for c, w in windows.windows.items()}
    got, out = run(windows, "place kitchen --screen 2 --dry --json")
    assert out["exit"] == 0 and got[0]["step"] == "dry" and got[0]["grid"] == "1x1"
    assert got[0]["geometry"] == "1920,0,2489,1400" or got[0]["geometry"].startswith("19")
    assert set(got[0]["overlaps"]) == {"garage", "office", "entrance"}       # it would cover the right monitor
    assert {c: w.normal for c, w in windows.windows.items()} == before


def test_fullscreen_on_another_screen_and_back(windows):
    got, _ = run(windows, "place kitchen --fullscreen on --screen 2 --json")
    r = got[0]
    assert r["notes"] == [f"its place was moved onto that screen, to {r['geometry']}, to be fullscreen there: "
                          f"`--fullscreen off` returns it there"]
    assert r["state"] == "fullscreen" and r["screen"] == 2
    assert set(r["overlaps"]) == {"garage", "office", "entrance"}           # it covers the whole right monitor
    assert util.screen_at(util.parse_geom(r["geometry"]), windows.windows["kitchen"].screens()) == 2
    got, _ = run(windows, "place kitchen --fullscreen off --json")
    assert got[0]["state"] == "normal" and got[0]["screen"] == 2 and got[0]["geometry"] == "2880,540,640,360"


def test_cameras_without_a_window_and_a_camera_that_does_not_run(windows):
    got, out = run(windows, "place porch gate kitchen --json")
    assert out["exit"] == 1 and [r.get("error") for r in got] == ["not_running", "no_window", None]
    assert got[0]["hint"] == "sara start porch" and "`sara show gate`" in got[1]["message"]
    got, _ = run(windows, "place --json")
    assert "gate" not in [r["camera"] for r in got]                          # without ids: windows alone


def test_a_camera_started_a_moment_ago_is_waited_for(windows, monkeypatch):
    """`sara start a b c` then `sara place a b c`: a window whose channel does not answer yet, of a camera started
    a second ago, is asked again until it answers; one started long ago is not waited for."""
    import api_world
    server = windows.servers.pop("kitchen")
    windows.pids["kitchen"]["started"] = api_world.NOW - 1
    import threading
    t0 = time.monotonic()
    threading.Timer(0.6, lambda: windows.servers.__setitem__("kitchen", server)).start()
    got, out = run(windows, "place kitchen --json")
    assert out["exit"] == 0 and got[0]["step"] == "read" and time.monotonic() - t0 >= 0.5
    windows.servers.pop("kitchen")
    windows.pids["kitchen"]["started"] = api_world.NOW - 3600
    t0 = time.monotonic()
    got, out = run(windows, "place kitchen --json")
    assert got[0]["error"] == "timeout" and time.monotonic() - t0 < 2


def test_a_grid_right_after_the_start_waits_for_the_first_pictures(windows, monkeypatch):
    """`sara start ...` then at once `sara place ... --grid 3x2`: a new window without a picture is asked again
    until its picture has come, so that it has its shape; one whose picture does not come gets the note, after
    PICTURE_WAIT_S; one of a camera that ran long is not waited for."""
    import api_world
    import threading
    office = windows.windows["office"]
    office.video = None
    windows.pids["office"]["started"] = api_world.NOW - 1
    threading.Timer(0.6, lambda: setattr(office, "video", [1280, 960])).start()
    t0 = time.monotonic()
    got, out = run(windows, "place kitchen hall garden garage office entrance --screen 1 --grid 3x2 --dry --json")
    assert out["exit"] == 0 and time.monotonic() - t0 >= 0.5
    assert got[4]["geometry"] == "720,540,480,360" and all(r["notes"] == ["(dry: not moved)"] or r["notes"] == []
                                                           for r in got)
    office.video = None
    monkeypatch.setattr(cams, "PICTURE_WAIT_S", 1.0)
    t0 = time.monotonic()
    got, _ = run(windows, "place office --screen 1 --grid 3x2 --cell 5 --dry --json")
    assert 0.9 <= time.monotonic() - t0 < 3 and got[0]["geometry"] == "640,540,640,360"
    assert got[0]["notes"][0].startswith("its picture's size is not known yet")
    windows.pids["office"]["started"] = api_world.NOW - 600
    t0 = time.monotonic()
    got, _ = run(windows, "place office --screen 1 --grid 3x2 --cell 5 --fill --dry --json")
    run(windows, "place office --screen 1 --grid 3x2 --cell 5 --dry --json")
    assert time.monotonic() - t0 < 0.8


def test_screens_without_a_window_ask_qt_in_a_process_of_its_own(windows):
    """With no window open, a process of Qt's says what screens there are: here the offscreen platform's one."""
    for cid in windows.windows:
        windows.pids.pop(cid)
    got, out = run(windows, "screens --json")
    assert out["exit"] == 0 and len(got) >= 1 and got[0]["screen"] == 1 and got[0]["cameras"] == []
    assert api.check_reply("screens", got[0]) == []


def test_these_commands_are_in_the_core_and_have_pages_and_no_other_door():
    core = api.core()
    for cmd in ("screens", "place"):
        assert api.synopsis(cmd) in core and api.page(cmd).startswith(f"## sara {cmd}")
        assert cmd not in api.MCP_TOOLS and cmd not in api.HTTP_COMMANDS
        assert api.table()["commands"][cmd]["http"] is None
    assert "sara screens --json" in core and "sara layout save NAME" in core
    assert "| screen |" not in core and "| geometry |" not in core          # (the pages say what they are)
    assert {e["error"]: e["http"] for e in api.table()["errors"]}["no_window"] is None
    assert "| `no_window` | 1 |  |" in core


def test_a_door_serves_the_manual_and_the_table_without_the_command_line_s_own():
    """`sara serve` (GET /v1, /v1/manual...) and `sara mcp` (sara_manual) serve the manual and the table as they
    are without `screens` and `place`: the core is the command line's with exactly their parts taken out, the pages
    are the others, the table has neither them nor their errors; `sara api` keeps everything."""
    cli, remote = api.core(), api.core(remote=True)
    cut = cli.replace(api.COMMANDS_AFTER_CLI, api.COMMANDS_AFTER).replace("\n\n" + api.ARRANGE, "")
    # (and `look --together`, of the command line alone too: its option in the synopsis, its step and facts)
    cut = cut.replace(api.synopsis("look"), api.synopsis("look", remote=True)).replace(api.way(), api.WAY)
    cut = cut.replace(" A code without an exit code comes over HTTP alone, one without an HTTP status on the command "
                      "line alone.", "")
    cut = "".join(line for line in cut.splitlines(keepends=True)
                  if not line.startswith(("- `sara screens ", "- `sara place ", "| `no_window` ", "| `no_display` ")))
    assert remote == cut and len(remote) < len(cli)
    assert api.manual(remote=True) == remote + "".join("\n" + api.page(p, remote=True) for p in api.REMOTE_PAGES)
    assert api.REMOTE_PAGES == tuple(p for p in api.PAGES if p not in ("screens", "place"))
    t, full = api.table(remote=True), api.table()
    assert list(t["commands"]) == [c for c in full["commands"] if c not in ("screens", "place")]
    assert [e["error"] for e in t["errors"]] == [e["error"] for e in full["errors"]
                                                 if e["error"] not in ("no_window", "no_display")]
    assert {k: v for k, v in t.items() if k not in ("commands", "errors")} == \
        {k: v for k, v in full.items() if k not in ("commands", "errors")}
    for text in (api.manual(remote=True), json.dumps(t), json.dumps(api.openapi()), json.dumps(api.tools(True))):
        assert "sara place" not in text and "sara screens" not in text and "no_window" not in text
    from sara import mcp
    got = mcp.manual_result({"page": "place"})
    assert got["isError"] and got["structuredContent"]["error"] == "not_found"
    assert mcp.manual_result({})["content"][0]["text"] == remote
    assert mcp.manual_result({"page": "look"})["content"][0]["text"] == api.page("look", remote=True)


def test_a_launcher_command_asked_as_a_page_is_named_the_launcher_s():
    got = api.no_page("layout")
    assert "`sara layout` is the launcher's" in got["message"] and got["hint"] == "sara --help"
    assert "launcher" not in api.no_page("layout", remote=True)["message"]
    assert "launcher" not in api.no_page("lok")["message"] and api.no_page("lok")["hint"] == "sara api look"
    page = api.page("place")
    for words in ("sara layout save NAME", "sara layout list", "sara start ID ...", "sara stop ID ...",
                  "take no `--json`", "`NAME.json` in Sara's layouts folder", "`sara --help`"):
        assert words in page, words


def test_the_usable_part_of_each_monitor_from_the_root_window(monkeypatch):
    left, right = (0, 0, 1920, 1080), (1920, 0, 2560, 1440)
    # Mutter and Muffin: one rectangle a monitor, in any order
    gtk = [1920, 0, 2560, 1400, 0, 32, 1920, 1048]
    assert util.pick_workareas([left, right], gtk=gtk) == [(0, 32, 1920, 1048), (1920, 0, 2560, 1400)]
    # one rectangle for the desktop (of the current one), cut to each monitor
    net = [0, 0, 4480, 1440, 0, 0, 4480, 1400]
    assert util.pick_workareas([left, right], net=net, desktop=1) == [(0, 0, 1920, 1080), (1920, 0, 2560, 1400)]
    assert util.pick_workareas([left, right], gtk=[5000, 0, 10, 10], net=net) == [left, right]
    assert util.pick_workareas([left, right]) == [None, None]
    assert util.pick_workareas([left], net=[0, 0, 100, 100], desktop=3) == [None]       # (no such desktop)
    monkeypatch.delenv("DISPLAY", raising=False)                      # (no display reached: nothing, no error)
    assert util.x11_properties(["_NET_WORKAREA"]) == {}
    assert util.x11_monitors() is None


def test_the_monitors_at_the_edges_of_a_wall(monkeypatch):
    wall = [(1920 * n, 0, 1920, 1080) for n in range(4)] + [(1920 * n, 1080, 1920, 1080) for n in range(4)]
    assert util.outermost(wall) == [0, 4, 0, 3]                             # top, bottom, left, right
    assert util.outermost([(1920, 200, 2560, 1440), (0, 0, 1920, 1080)]) == [1, 0, 1, 0]
    monkeypatch.delenv("DISPLAY", raising=False)
    assert util.x11_fullscreen_over(1) is False                             # (no display reached: no error)


def test_a_monitor_is_named_by_the_window_manager_s_number():
    """Two NVIDIA cards, 1 January 2027: RandR has the lower left monitor before the lower right one, Xinerama (whose
    numbers the window manager goes by) after it. Once over all monitors, a window went fullscreen on the wrong one."""
    a, b, c, d = (0, 0, 3440, 1440), (3440, 0, 3440, 1440), (0, 1440, 3440, 1440), (3440, 1440, 3440, 1440)
    monitors, heads = [("HDMI-0", a), ("DP-0", b), ("DP-1-0", c), ("HDMI-1-0", d)], [a, b, d, c]
    assert [util.fullscreen_edges(monitors, heads, name)[0] for name, _ in monitors] == [0, 1, 3, 2]
    assert util.fullscreen_edges(monitors, heads) == [0, 2, 0, 1]
    assert util.fullscreen_edges(monitors, None, "DP-1-0") == [2] * 4       # Xinerama cannot say: RandR's order
    assert util.fullscreen_edges(monitors, heads, "DP-9") is None
    assert util.fullscreen_edges(monitors, [a, b], "DP-1-0") is None


@pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("Xvfb"), reason="needs Linux with Xvfb")
def test_the_x_server_answers_with_its_monitors_in_both_numberings(monkeypatch):
    x = subprocess.Popen(["Xvfb", "-displayfd", "1", "-screen", "0", "640x480x24", "-nolisten", "tcp", "-noreset"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        number = x.stdout.readline().strip()
        if not number:
            pytest.skip("Xvfb did not start")
        monkeypatch.setenv("DISPLAY", f":{number}")
        with util.X11() as server:
            assert [box for _, box in server.monitors()] == [(0, 0, 640, 480)]
            assert server.heads() == [(0, 0, 640, 480)] == server.heads()
    finally:
        x.terminate()
        x.wait(timeout=10)


def test_the_monitors_are_the_x_server_s_where_qt_has_not_heard_of_a_change(monkeypatch):
    """Qt's list keeps a monitor that was switched off in the middle of a wall (util.qt_monitors)."""
    QtGui = pytest.importorskip("PySide6.QtGui")

    class Rect:
        def __init__(self, *r): self.r = r
        def x(self): return self.r[0]
        def y(self): return self.r[1]
        def width(self): return self.r[2]
        def height(self): return self.r[3]

    class Screen:
        scale = 1.0
        def __init__(self, name, *r): self.n, self.r = name, Rect(*r)
        def name(self): return self.n
        def geometry(self): return self.r
        def availableGeometry(self): return self.r
        def devicePixelRatio(self): return self.scale
    a, b, c = Screen("A", 0, 0, 1920, 1080), Screen("B", 1920, 0, 1920, 1080), Screen("C", 0, 1080, 1920, 1080)

    class App:
        platformName = staticmethod(lambda: "xcb")
        primaryScreen = staticmethod(lambda: b)
        screens = staticmethod(lambda: [a, b, c])
    monkeypatch.setattr(QtGui, "QGuiApplication", App)
    A, B, C = [(s.n, s.r.r) for s in (a, b, c)]
    monkeypatch.setattr(util, "x11_monitors", lambda: [C, A, B])
    assert [(s, n) for s, n, _, _ in util.qt_monitors()] == [(b, "B"), (a, "A"), (c, "C")]      # the same: Qt's
    monkeypatch.setattr(util, "x11_monitors", lambda: [A, B, ("D", (0, 1080, 1280, 1024))])     # C went, D came
    assert util.qt_monitors() == [(b, "B", B[1], B[1]), (a, "A", A[1], A[1]),
                                  (None, "D", (0, 1080, 1280, 1024), (0, 1080, 1280, 1024))]
    monkeypatch.setattr(util, "x11_workareas", lambda wholes: [None] * len(wholes))
    assert [(s["screen"], s["name"], s["primary"]) for s in util.qt_screens()] == [(1, "A", False), (2, "D", False), (3, "B", True)]
    for now in (None, []):                                                                      # no answer: Qt's
        monkeypatch.setattr(util, "x11_monitors", lambda: now)
        assert [n for _, n, _, _ in util.qt_monitors()] == ["B", "A", "C"]
    monkeypatch.setattr(util, "x11_monitors", lambda: [A, B])
    monkeypatch.setattr(Screen, "scale", 2.0)                                                   # other numbers than X's
    assert [n for _, n, _, _ in util.qt_monitors()] == ["B", "A", "C"]


def test_a_window_on_another_workspace_told_from_a_minimized_one_by_its_x_properties():
    """Muffin and Xfwm4 name the current desktop on the root: the window's desktop decides. GNOME's XWayland names
    none: a window on another workspace is iconic without _NET_WM_STATE_HIDDEN, a minimized one iconic with it,
    and a window manager that does not list that atom as supported is never taken to hide windows that way."""
    HIDDEN, FOCUSED, OTHER = 301, 302, 303
    sup = [OTHER, HIDDEN]
    ow = util.other_workspace
    assert ow(mine=[1], now=[0]) and not ow(mine=[0], now=[0]) and not ow(mine=[0xFFFFFFFF], now=[2])
    assert not ow(mine=None, now=[0])
    # rule 1 wins where the current desktop is known, whatever the states say
    assert not ow(mine=[0], now=[0], wm_state=[3, 0], net_state=[FOCUSED], supported=sup, hidden=HIDDEN)
    assert ow(mine=[1], now=[0], wm_state=[3, 0], net_state=[HIDDEN], supported=sup, hidden=HIDDEN)
    # no current desktop on the root (GNOME on Wayland, XWayland)
    assert ow(mine=[1], wm_state=[3, 0], net_state=[FOCUSED], supported=sup, hidden=HIDDEN)        # on another one
    assert not ow(mine=[0], wm_state=[3, 0], net_state=[HIDDEN], supported=sup, hidden=HIDDEN)     # minimized
    assert not ow(mine=[0], wm_state=[1, 0], net_state=None, supported=sup, hidden=HIDDEN)         # shown
    assert not ow(mine=[1], wm_state=[3, 0], net_state=None, supported=[OTHER], hidden=HIDDEN)     # not supported
    assert not ow(mine=[1], wm_state=[3, 0], net_state=None, supported=sup, hidden=None)           # atom unknown
    assert not ow()


def test_a_window_on_another_workspace_is_hidden_and_covers_nothing(windows):
    windows.windows["hall"].away = True
    got, _ = run(windows, "place kitchen hall --json")
    assert got[1]["state"] == "hidden" and got[0]["overlaps"] == [] and got[1]["overlaps"] == []
    got, _ = run(windows, "place hall --geometry 100,100,640,360 --dry --json")
    assert got[0]["state"] == "hidden" and got[0]["geometry"] == "100,100,640,360" and got[0]["overlaps"] == []


def test_a_window_put_in_another_shape_than_its_picture_says_so(windows, monkeypatch):
    monkeypatch.setattr(cams, "PLACE_SETTLE_S", 0.01)
    got, _ = run(windows, "place kitchen --geometry 100,100,1136,708 --json")
    assert got[0]["notes"] == ["its picture is 1920x1080: in 1136x708 it has bars above and below, the picture is "
                               "no larger; 1136x639 fits it"]
    got, _ = run(windows, "place office --geometry 2000,100,1000,480 --json")         # a 4:3 picture
    assert got[0]["notes"] == ["its picture is 1280x960: in 1000x480 it has bars left and right, the picture is "
                               "no larger; 640x480 fits it"]
    for line in ("kitchen --geometry 100,100,1136,640", "entrance --geometry 2000,700,1000,360"):
        got, _ = run(windows, f"place {line} --json")                                    # fits; a zoomed region
        assert got[0]["notes"] == [], line


# ---------------------------------------------------------------- the window itself, on two offscreen screens

WINDOW_SCRIPT = textwrap.dedent("""
    import json, sys, os
    sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
    os.environ["QT_QPA_OFFSCREEN_NO_GLX"] = "1"
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication([sys.argv[0]])
    from sara import logsync
    from test_gui_window import FakeCore, headless
    from sara.view import Sara
    from sara.control import ControlServer
    out = {"screens": None}
    if len(QGuiApplication.screens()) != 2:
        print(json.dumps({"screens": len(QGuiApplication.screens())})); sys.exit(0)
    core = FakeCore("placed")
    w = headless(Sara)(core, geometry="100,100,640,360")
    app.processEvents()
    core.connected(1920, 1080)
    srv = ControlServer("x", "cam", core, w, lambda: None)
    def ask(**req):
        r = srv.handle(req)
        for _ in range(5): app.processEvents()
        return r
    out["screens"] = ask(cmd="screens")["screens"]
    out["first"] = ask(cmd="window")
    out["place"] = ask(cmd="place", geometry="2000,100,960,540", zoom="0.5,0.5,0.5,0.5")
    out["moved"] = ask(cmd="window")
    out["full"] = ask(cmd="place", fullscreen="on")
    out["fullscreen"] = ask(cmd="window")
    out["back"] = ask(cmd="place", geometry="10,10,320,180")
    out["normal"] = ask(cmd="window")
    out["off"] = ask(cmd="place", fullscreen="off", front=True)
    out["bad"] = ask(cmd="place", geometry="1,2,3")
    ask(cmd="place", geometry="1800,100,640,360", zoom="0,0,1,1")
    w.center_orig()                                     # Home
    out["centred"] = ask(cmd="window")
    print(json.dumps(out))
""")


def test_the_window_answers_where_it_is_and_takes_its_place(tmp_path):
    """view.Sara on Qt's offscreen platform with two screens (its configuration file): the screens as `sara
    screens` gives them, the window's state, a move with a zoom, fullscreen on its screen and out of it for a
    move (with a note)."""
    conf = tmp_path / "screens.json"
    conf.write_text(json.dumps({"synthesizeToplevelWindows": False, "screens": [
        {"name": "Right", "x": 1920, "y": 0, "width": 2560, "height": 1440, "logicalDpi": 96, "logicalBaseDpi": 96,
         "dpr": 1},
        {"name": "Left", "x": 0, "y": 0, "width": 1920, "height": 1080, "logicalDpi": 96, "logicalBaseDpi": 96,
         "dpr": 2}]}))
    # (named from the child's folder: Qt splits a platform's arguments at every colon, so C:\\... would be "C")
    env = dict(os.environ, QT_QPA_PLATFORM=f"offscreen:configfile={conf.name}", XDG_CONFIG_HOME=str(tmp_path / "cfg"))
    r = subprocess.run([sys.executable, "-c", f"ROOT = {ROOT!r}\n" + WINDOW_SCRIPT], capture_output=True, text=True,
                       env=env, cwd=str(tmp_path), timeout=120)
    lines = [x for x in r.stdout.splitlines() if x.startswith("{")]
    assert lines, r.stderr[-2000:]
    out = json.loads(lines[-1])
    if not isinstance(out["screens"], list):
        pytest.skip("this Qt's offscreen platform takes no configuration of screens")
    left, right = out["screens"]
    assert (left["screen"], left["name"], left["scale"], right["screen"], right["name"]) == (1, "Left", 2.0, 2, "Right")
    assert out["first"] == {"ok": True, "geometry": "100,100,640,360", "shown": "100,100,640,360", "zoom": "0,0,1,1",
                            "state": "normal", "video": [1920, 1080]}
    assert out["place"] == {"ok": True, "notes": []}
    assert out["moved"]["geometry"] == "2000,100,960,540" and out["moved"]["zoom"] == "0.5,0.5,0.5,0.5"
    assert out["fullscreen"]["state"] == "fullscreen" and out["fullscreen"]["geometry"] == "2000,100,960,540"
    assert out["back"]["notes"] == ["it was fullscreen: it left fullscreen for the move"]
    assert out["normal"]["state"] == "normal" and out["normal"]["geometry"] == "10,10,320,180"
    assert out["off"] == {"ok": True, "notes": []}
    assert out["bad"]["ok"] is False and out["bad"]["error"] == "bad_parameter"
    # most of it on the right monitor, its corner on the smaller one: the middle of the right one
    assert out["centred"]["geometry"] == "2240,180,1920,1080"
