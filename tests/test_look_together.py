"""`sara look --together`: a still of each camera in one JPEG, each with its camera's id in its corner
(recent.together)."""
import numpy as np

import recent


def picture(w, h, colour):
    return np.full((h, w, 3), colour, np.uint8)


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
