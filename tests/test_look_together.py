"""`sara look --together`: a still of each camera in one JPEG, each with its camera's id in its corner, and one reply
line (recent.together, cams._together).  Of the command line alone: what the doors serve stays as it was."""
import json
import os
import re
import shlex

import av
import numpy as np
import pytest

from sara import api
from sara import recent


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import api_world
    return api_world.World(tmp_path_factory.mktemp("world"), extra=True)


def picture(w, h, colour):
    return np.full((h, w, 3), colour, np.uint8)


def look_folder(world):
    return os.path.join(world.run_dir, "sara", "look")


NAME = r"together-\d{8}-\d{6}-\d{3}\.jpg"       # (the world's moment on this computer's clock)


def jpeg_size(path):
    with av.open(path) as c:
        f = next(c.decode(video=0))
        return f.width, f.height


# ---------------------------------------------------------------- the picture

def test_cells_have_the_shape_most_stills_have_and_another_shape_is_centred_in_its_cell():
    red, green, blue, grey = (200, 40, 40), (40, 200, 40), (40, 40, 200), (128, 128, 128)
    stills = [(picture(640, 360, red), "gate"), (picture(640, 360, green), "yard"), (picture(480, 360, blue), "porch"),
              (picture(640, 360, grey), "drive")]
    rgb, cols, (cw, ch) = recent.together(stills, 1280)
    assert cols == 2 and (cw, ch) == (640, 360) and rgb.shape == (720, 1280, 3)
    porch = rgb[360:720, 0:640]
    assert (porch[100, 40] == 0).all() and (porch[100, 600] == 0).all()          # black beside the 4:3 still
    assert tuple(porch[100, 320]) == (40, 40, 200)                               # the still, centred
    assert (porch[100, 79] == 0).all() and tuple(porch[100, 81]) == (40, 40, 200)  # 480 wide: from 80 to 560
    assert tuple(rgb[100, 320]) == red and tuple(rgb[100, 960]) == green and tuple(rgb[460, 960]) == grey


def test_a_tie_of_shapes_takes_the_wider_and_shapes_within_one_percent_are_one():
    assert recent.common_shape([(480, 360), (640, 360)]) == (640, 360)
    assert recent.common_shape([(640, 360), (480, 360), (400, 300)]) == (480, 360)
    assert recent.common_shape([(642, 360), (640, 360), (480, 360)]) == (642, 360)     # 0.3 % apart: one shape
    assert recent.same_shape((1920, 1080), (1280, 720)) and not recent.same_shape((640, 360), (640, 340))


def test_a_cell_is_never_wider_than_the_widest_still_and_a_narrow_still_is_not_enlarged():
    rgb, cols, cell = recent.together([(picture(640, 360, (9, 9, 9)), "a"), (picture(640, 360, (9, 9, 9)), "b")], 2560)
    assert cols == 2 and cell == (640, 360) and rgb.shape[:2] == (360, 1280)
    rgb, cols, cell = recent.together([(picture(640, 360, (200, 200, 200)), "a"),
                                       (picture(320, 180, (100, 150, 200)), "b")], 1280)
    assert cell == (640, 360)
    b = rgb[:, 640:]
    assert tuple(b[180, 320]) == (100, 150, 200) and (b[180, 150] == 0).all() and (b[80, 320] == 0).all()
    assert tuple(b[90, 160]) == (100, 150, 200) and tuple(b[269, 479]) == (100, 150, 200)   # 320x180 in the middle
    rgb, cols, cell = recent.together([(picture(640, 360, (9, 9, 9)), "x")] * 5, 1280)  # five: three in a row
    assert cols == 3 and cell == (426, 240) and rgb.shape[:2] == (480, 1278)


def test_each_cell_has_its_id_in_capitals_in_its_lower_left_corner_where_it_fits():
    stills = [(picture(640, 360, (128, 128, 128)), "gate"), (picture(640, 360, (128, 128, 128)), "yard_2")]
    rgb, _, (cw, ch) = recent.together(stills, 1280)
    for i, text in enumerate(("GATE", "YARD_2")):
        alone = picture(cw, ch, (128, 128, 128))
        recent.label(alone, text)
        assert (rgb[:, i * cw:(i + 1) * cw] == alone).all(), text
        s = round(cw / recent.LABEL_GLYPH)
        box = rgb[ch - 9 * s:ch, i * cw:i * cw + (len(text) * 6 + 1) * s]
        assert (box == 255).any() and (box == 0).any() and not (box == 128).any()   # white on black
        assert (rgb[ch - 9 * s - 1, i * cw] == 128).all()                          # above it: the still
    narrow = recent.together([(picture(40, 30, (128, 128, 128)), "a_long_camera_id")], 40)[0]
    assert (narrow == 128).all()                                                   # no room: left out


def test_the_font_has_every_character_an_id_is_written_with():
    chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-."
    glyphs = {c: recent._FONT[c] for c in chars}
    for c, g in glyphs.items():
        assert len(g) == 7 and all(len(row) == 5 and set(row) <= {"0", "1"} for row in g), c
        assert "1" in "".join(g), c
    assert len(set(glyphs.values())) == len(chars)                                 # no two alike: O and 0 apart

    def written(text):
        rgb = picture(320, 60, (128, 128, 128))
        recent.label(rgb, text)
        return rgb
    assert (written("cam_1".upper()) == written("CAM_1")).all()
    assert (written("A!B") == written("A B")).all() and not (written("A!B") == written("AXB")).all()


# ---------------------------------------------------------------- the command and its reply

def test_one_jpeg_one_reply_line_and_the_stills_removed(world):
    out = world.run("look gate yard porch --together --json")
    got = [json.loads(line) for line in out["stdout"].splitlines()]
    assert out["exit"] == 0 and len(got) == 1
    r = got[0]
    assert api.check_reply("look", r) == [] and r["ok"] and r["camera"] is None
    assert r["cameras"] == ["gate", "yard", "porch"] and [s["camera"] for s in r["stills"]] == r["cameras"]
    assert r["missing"] == [] and r["columns"] == 3 and (r["width"], r["height"]) == (1278, 240)
    assert [s["source"] for s in r["stills"]] == ["memory", "memory", "camera"]
    assert r["notes"] == ["porch is not running: connected for this still"]
    assert list(r) == [f.name for f in api.COMMANDS["look"]["cli"]["fields"]]     # in the table's order
    path = r["path"].replace("/run/user/1000/sara", os.path.join(world.run_dir, "sara"))
    assert re.fullmatch(NAME, os.path.basename(path))
    assert jpeg_size(path) == (r["width"], r["height"]) and os.path.getsize(path) == r["bytes"]
    assert os.listdir(look_folder(world)) == [os.path.basename(path)]               # no still of a camera


def test_o_takes_the_picture_of_several_cameras_and_dir_gets_the_picture_alone(world, tmp_path):
    out = world.run(f"look gate yard --together -o {shlex.quote(str(tmp_path / 'all.jpg'))} --json")   # (Windows' \\)
    r = json.loads(out["stdout"])
    assert out["exit"] == 0 and r["path"] == str(tmp_path / "all.jpg") and os.listdir(tmp_path) == ["all.jpg"]
    assert jpeg_size(r["path"]) == (1280, 360)
    out = world.run(f"look gate yard --together --dir {shlex.quote(str(tmp_path / 'd'))} --width 640 --json")
    r = json.loads(out["stdout"])
    assert [re.fullmatch(NAME, n) is not None for n in os.listdir(tmp_path / "d")] == [True] and r["width"] == 640
    assert all(re.fullmatch(NAME, n) for n in os.listdir(look_folder(world)))      # the stills removed
    bad = world.run("look gate yard -o x.jpg --json")                              # without --together: as before
    assert bad["exit"] == 2
    assert json.loads(bad["stdout"])["message"] == api.rule_text("look", ("one_camera", "o", "together"))


def test_a_camera_without_a_still_is_missing_and_none_at_all_is_a_failure(world):
    out = world.run("look gate porch door --together --at -30s --json")
    r = json.loads(out["stdout"])
    assert out["exit"] == 0 and api.check_reply("look", r) == [] and r["cameras"] == ["gate"]
    assert [(m["camera"], m["error"]) for m in r["missing"]] == [("porch", "not_running"), ("door", "no_pictures")]
    assert r["notes"][-2:] == ["porch: not_running", "door: no_pictures"] and r["columns"] == 1
    person = world.run("look gate porch --together --at -30s")["stdout"].splitlines()
    assert re.fullmatch(r"1 camera  \d\d:\d\d:29\.9  640x360  \d+ kB  /run/user/1000/sara[/\\]look[/\\]" + NAME,
                        person[0])
    assert person[1].startswith("! porch: not_running: porch is not running") and len(person) == 2
    out = world.run("look porch door --together --at -30s --json")
    r = json.loads(out["stdout"])
    assert out["exit"] == 1 and api.check_reply("look", r) == [] and r["error"] == "no_pictures"
    assert r["camera"] is None and [m["camera"] for m in r["missing"]] == ["porch", "door"]
    assert all(re.fullmatch(NAME, n) for n in os.listdir(look_folder(world)))      # the stills removed
    assert api.check_reply("look", dict(r, missing=[{"camera": "porch"}])) == ["reply.missing[0].error is missing",
                                                                                "reply.missing[0].message is missing"]


def test_together_does_not_go_with_a_sheet_or_a_region():
    now = 1_797_000_000.0
    sentence = api.rule_text("look", ("not_with", "together", "from", "to", "tiles", "zoom"))
    assert sentence == "`--together` does not go with `--from`, `--to`, `--tiles` or `--zoom`."
    for words in (["--from", "-1m"], ["--from", "-1m", "--to", "-1s"], ["--tiles", "4"], ["--zoom", "0,0,0.5,0.5"]):
        values, bad = api.parse_cli("look", ["--together"] + words, now)
        assert values is None and bad["message"] == sentence and bad["hint"] == "sara api look", words
    values, bad = api.parse_cli("look", ["a", "b", "--together", "-o", "x.jpg", "--at", "-5s"], now)
    assert bad is None and values["together"] and values["camera"] == ["a", "b"]
    assert api.parse_cli("look", ["a", "b"], now)[0]["together"] is False


# ---------------------------------------------------------------- the doors stay as they were

def test_the_doors_serve_what_they_served_before_and_refuse_together(world):
    """`--together` is of the command line alone: no tool, no query parameter, no word of it in the doors' manual,
    table or OpenAPI document (which are those of before it came: the hashes of main's, checked when it was
    made), and a request with it is refused as -o is."""
    served = [api.tools(notes=True), api.openapi(), api.table(remote=True), api.manual(remote=True),
              api.page("mcp", remote=True)]
    for doc in served:
        text = doc if isinstance(doc, str) else json.dumps(doc)
        assert "--together" not in text and "\"together\"" not in text and "\"still\"" not in text
    assert "together" not in api.page("look", remote=True) and "together" in api.page("look")
    assert "(any number" not in api.page("look", remote=True) and "`-o` takes one camera id." in api.page("look", True)
    assert set(api.openapi()["components"]["schemas"]) == set(api.OBJECTS) | {"failure"}
    assert "sara look --together" in api.core() and "million pixels" in api.core()
    assert api.way(remote=True) == api.WAY and api.WAY in api.core(remote=True)
    with world.serving():
        got = world.get("/v1/cameras/gate/look?together=1")
        r = json.loads(got["stdout"])
        assert got["status"] == 400 and r["message"] == "`--together` is for the command line alone."
