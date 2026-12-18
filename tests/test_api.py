"""api.py: the one table of `sara cameras`, `sara events`, `sara samples`, `sara look`, `sara clip`, `sara stream`,
`sara note` and `sara keep`, and that
everything an agent reads agrees with it: the parsing, the replies, the examples, docs/agents.md, the speed."""
import ast
import glob
import json
import os
import re
import subprocess
import sys
import textwrap
import time

import pytest

from sara import api
from sara import cams

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIVE = ("cameras", "events", "samples", "look", "clip", "stream", "note", "keep", "screens", "place")
# (the five that read, and the rest; screens and place are of the command line alone)


@pytest.fixture(autouse=True)
def notes_unlimited(monkeypatch):
    """The cases write notes faster than a camera takes them (10 a second): the rate has a test of its own."""
    monkeypatch.setenv("SARA_NOTES_PER_S", "100000")


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import api_world
    return api_world.World(tmp_path_factory.mktemp("world"), extra=True)


@pytest.fixture(scope="module")
def windows(tmp_path_factory):
    """The world with six camera windows on two monitors: screens and place."""
    import api_world
    return api_world.World(tmp_path_factory.mktemp("windows"), windows=True)


def world_of(cmd, world, windows):
    return world if cmd in api.HTTP_COMMANDS else windows


def replies(out):
    """The JSON lines a command printed (sara stream's on standard error: its standard output is the video)."""
    return [json.loads(line) for line in out.get("stdout", out.get("stderr", "")).splitlines() if line.strip()]


# ---------------------------------------------------------------- (1) the parsing comes from the table

def test_the_five_commands_read_no_option_outside_the_table():
    """An option parsed by hand in the launcher (take_option, `"--x" in tokens`) would be one the manual does not
    have: the launcher's code of these commands names no option, it asks api.parse_cli."""
    tree = ast.parse(open(os.path.join(ROOT, "src", "sara", "cams.py"), encoding="utf-8").read())
    funcs = {"cmd_cameras", "cmd_events", "cmd_samples", "cmd_look", "cmd_clip", "cmd_stream", "cmd_note",
             "cmd_keep", "keep_hint", "api_command", "look_request", "clip_request"}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in funcs:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and \
                        re.fullmatch(r"--?[a-z][\w-]*", sub.value) and sub.value not in ("-h", "--help"):
                    found.append(f"{node.name}: {sub.value!r}")
                if isinstance(sub, ast.Call) and getattr(sub.func, "id", None) in ("take_option", "option_value"):
                    found.append(f"{node.name}: {sub.func.id}()")
    assert not found, found
    assert set(cams.API_COMMANDS) == set(FIVE) == set(api.ORDER) and not set(FIVE) & set(cams.COMMANDS)


def _a_value(p):
    return {"when": "-10s", "int": str(p.low), "float": str(p.high), "choice": (p.choices or [""])[-1],
            "kinds": ",".join(p.choices or []) if p.many else "plate", "region": "0.5,0.5,0.5,0.5",
            "text": "x" * int(p.high or 1), "json": '{"a": 1}',
            "path": "x" + (p.suffixes[0] if p.suffixes else ""), "cells": "2x2", "geometry": "0,0,640,360",
            "screen": "1"}.get(p.type)


def test_every_option_of_the_table_is_taken_and_any_other_refused():
    now = 1_797_000_000.0
    for cmd in FIVE:
        for p in api.COMMANDS[cmd]["params"]:
            if p.type == "camera":
                continue
            one = [] if cmd == "screens" else ["gate"]
            words = one + ([p.cli] if p.type == "flag" else [p.cli, _a_value(p)])
            if cmd == "place" and p.name in ("cell", "span", "fill", "gap"):
                words += ["--grid", "3x3"]
            if cmd == "clip" and p.name != "from":
                words += ["--from", "-1m"] + (["--as", "video"] if p.name in ("width", "fps", "speed") else [])
            if cmd == "look" and p.name in ("to", "tiles"):
                words += ["--from", "-1m"]
            if cmd == "note":
                words += [x for n, x in (("kind", ["--kind", "fox"]), ("by", ["--by", "me"])) if p.name != n
                          for x in x] + (["--from", "-1m"] if p.name == "to" else [])
            if cmd == "keep" and p.name == "yes":
                words += ["--days", "30"]
            values, bad = api.parse_cli(cmd, words, now)
            assert bad is None, (cmd, words, bad)
            assert values[p.name] is not None and values.get("camera", []) == one
            assert p.name in values.given
        values, bad = api.parse_cli(cmd, ([] if cmd == "screens" else ["gate"]) + ["--fast"], now)
        assert values is None and bad["error"] == "bad_parameter" and "does not know `--fast`" in bad["message"]
        assert bad["hint"] == f"sara api {cmd}"


def test_a_query_string_is_read_by_the_same_rules_as_a_command_line():
    """`sara serve` reads `?from=-10s&width=640` with the function the launcher reads `--from -10s --width 640`
    with: the same values, the same refusals in the same words, and what is for the command line alone refused."""
    now = 1_797_000_000.0
    cases = [("look", "gate", "at=-10s&width=640&zoom=0.5,0.5,0.25,0.25", ["--at", "-10s", "--width", "640", "--zoom",
                                                                          "0.5,0.5,0.25,0.25"]),
             ("look", "gate", "from=-2m&tiles=9", ["--from", "-2m", "--tiles", "9"]),
             ("look", "gate", "width=99999", ["--width", "99999"]),
             ("look", "gate", "tiles=4", ["--tiles", "4"]),
             ("clip", "gate", "from=-5m&as=keys&speed=10", ["--from", "-5m", "--as", "keys", "--speed", "10"]),
             ("clip", "gate", "from=-5m&fps=5", ["--from", "-5m", "--fps", "5"]),
             ("events", None, "camera=gate&camera=yard&kind=motion,lost&wait=30",
              ["gate", "yard", "--kind", "motion,lost", "--wait", "30"]),
             ("events", None, "kind=fox", ["--kind", "fox"]),
             ("events", None, "kind=Fox", ["--kind", "Fox"]),
             ("events", None, "kind=note,plate&limit=5", ["--kind", "note,plate", "--limit", "5"]),
             ("note", "gate", "kind=plate&by=detector&at=-10s&region=0.1,0.2,0.3,0.4&text=AB-123-CD&data=%7B%7D",
              ["--kind", "plate", "--by", "detector", "--at", "-10s", "--region", "0.1,0.2,0.3,0.4", "--text",
               "AB-123-CD", "--data", "{}"]),
             ("note", "gate", "kind=motion&by=x", ["--kind", "motion", "--by", "x"]),
             ("note", "gate", "kind=fox,cat&by=x", ["--kind", "fox,cat", "--by", "x"]),
             ("samples", "gate", "from=noon", ["--from", "noon"]),
             ("keep", None, "camera=gate&days=90&dry=1", ["gate", "--days", "90", "--dry"]),
             ("keep", None, "gb=0.5", ["--gb", "0.5"])]
    for cmd, cid, query, words in cases:
        q = api.parse_query(cmd, query, cid, now)
        c = api.parse_cli(cmd, ([cid] if cid else []) + words, now)
        assert q == c, (cmd, query)
    for cmd, query in (("look", "o=x.jpg"), ("events", "follow"), ("cameras", "json=1"), ("look", "--at=-1s")):
        values, bad = api.parse_query(cmd, query, None, now)
        assert values is None and bad["error"] == "bad_parameter", query


def test_the_rules_between_options_are_kept_and_said_in_the_manual_s_words():
    now = 1_797_000_000.0
    for cmd in FIVE:
        for rule in api.COMMANDS[cmd]["rules"]:
            said = api.core_rules() if rule in api.CORE_RULES else api.command_text(cmd)
            assert api.rule_text(cmd, rule).rstrip(".") in said, (cmd, rule)
            assert cmd in said if rule in api.CORE_RULES else True
    for cmd, words, rule in (("look", ["--at", "-5s", "--from", "-9s"], ("one_of", "at", "from")),
                             ("look", ["--to", "-5s"], ("needs", "to", "from")),
                             ("look", ["--from", "-1s", "--to", "-9s"], ("order", "from", "to")),
                             ("look", ["a", "b", "-o", "x.jpg"], ("one_camera", "o", "together")),
                             ("look", ["--together", "--tiles", "4"], ("not_with", "together", "from", "to", "tiles",
                                                                      "zoom")),
                             ("clip", ["gate", "--from", "-1m", "--width", "320"], ("only_as", "width", "keys", "video")),
                             ("clip", ["gate", "--from", "-1m", "--as", "keys", "--fps", "5"], ("only_as", "fps", "video")),
                             ("events", ["--wait", "5", "--follow"], ("one_of", "wait", "follow")),
                             ("keep", ["--yes"], ("needs_any", "yes", "days", "gb")),
                             ("keep", ["--days", "3", "--none"], ("one_of", "none", "days"))):
        values, bad = api.parse_cli(cmd, words, now)
        sentence = api.rule_text(cmd, rule)
        if rule[0] == "order":          # the manual's sentence, then how the two moments were read
            assert bad["message"].startswith(sentence + " They were read as "), (cmd, words)
        else:
            assert bad["message"] == sentence, (cmd, words)
    for words, word in ((["--at", "noon"], "not a moment"), (["--tiles", "1", "--from", "-9"], "from 2 to 36"),
                        (["--width", "wide"], "from 16 to 8192"), (["--zoom", "2,2,1,1"], "rx,ry,rw,rh"),
                        (["--at"], "needs a value"), (["-o", "x.png"], ".jpg")):
        assert word in api.parse_cli("look", words, now)[1]["message"], words
    assert "takes one camera id" in api.parse_cli("clip", ["--from", "-1m"], now)[1]["message"]
    assert "needs `--from`" in api.parse_cli("clip", ["gate"], now)[1]["message"]
    values, _ = api.parse_cli("events", [], now)
    assert values["from"] == now - 3600 and values["to"] is None and not values.given      # the defaults
    assert api.parse_cli("look", ["--at", "now"], now)[0]["at"] is None                   # the newest picture


def test_one_name_means_one_thing_in_every_reply():
    """`from` is a moment wherever it is, `bytes` an integer, `notes` a list: a name with two types would be two
    things under one name."""
    seen = {}
    fields = [f for c in FIVE for f in api.COMMANDS[c]["fields"]] + api.FAILURE
    fields += [f for v in api.OBJECTS.values() for f in v]
    for f in fields:
        seen.setdefault(f.name, set()).add(f.type)
    assert {k: v for k, v in seen.items() if len(v) > 1} == {}
    params = {}
    for c in FIVE:
        for p in api.COMMANDS[c]["params"]:
            params.setdefault(p.name, set()).add((p.type, p.cli))      # (a list or one, `many`, as for `camera`)
    assert {k: v for k, v in params.items() if len(v) > 1} == {}
    for c in FIVE:
        assert set(api.COMMANDS[c]["errors"]) <= set(api.ERRORS)
        names = [f.name for f in api.COMMANDS[c]["fields"]]
        assert names[:2] == ["ok", "camera"] and len(names) == len(set(names))


# ---------------------------------------------------------------- (2) the replies are what the table says

ERROR_CASES = {
    "cameras": ["cameras nobody", "cameras --fast"],
    "events": ["events", "events nobody", "events --kind Fox", "events porch", "events yard --wait 5", "events lane",
               "events gate --wait 1"],
    "samples": ["samples nobody", "samples gate --to -1h --from -1m", "samples porch", "samples lane",
                "samples yard --from 01:00 --to 02:00"],
    "look": ["look", "look nobody", "look --width 1", "look porch --at -30s", "look gate --at 01:00", "look door", "look lane",
             "look gate --failed", "look porch door --together --at -30s"],
    "clip": ["clip nobody --from -1m", "clip gate", "clip porch --from -1m", "clip gate --from 01:00 --to 01:01",
             "clip door --from -1m", "clip lane --from -1m", "clip gate --from -10s --busy",
             "clip gate --from -10s --failed"],
    "stream": ["stream nobody > x.mkv", "stream gate --to -1s > x.mkv", "stream gate yard > x.mkv",
               "stream porch > x.mkv", "stream door > x.mkv", "stream lane > x.mkv", "stream gate --busy > x.mkv",
               "stream gate --failed > x.mkv"],
    "note": ["note nobody --kind fox --by me", "note gate --kind motion --by me", "note gate --by me",
             "note gate --kind fox --by me --at 1797070000", "note gate --kind fox --by me --data [1]",
             "note gate --kind fox --by me --text " + "x" * 201, "note yard --kind fox --by me",
             "note porch --kind fox --by me", "note gate --kind fox --by me --busy",
             "note gate --kind fox --by me --failed"],
    "keep": ["keep nobody", "keep --days 0", "keep gate --gb 0.5", "keep door --days 30", "keep gate --yes",
             "keep gate --days 365 --failed"],
    "screens": ["screens gate", "screens --fast", "screens --nodisplay", "screens --slowqt", "screens --noqt"],
    "place": ["place nobody", "place --cell 2", "place kitchen --screen 9", "place porch gate", "place kitchen --deaf",
              "place kitchen --geometry 10,10,640,360 --failed", "place --grid 2x2 --cell 3",
              "place kitchen hall --geometry 0,0,640,360", "place kitchen --fullscreen off --screen 1",
              "place kitchen --grid 3x3 --cell 8 --span 2x2"],
}
SUCCESS_CASES = {
    "cameras": ["cameras", "cameras gate porch"],
    "events": ["events gate yard", "events gate --from 00:00 --kind motion", "events yard --from 07:00", "events gate yard --from -10h"],
    "samples": ["samples gate --from 02:13:00 --to 02:14:00", "samples yard --from -10s"],
    "look": ["look gate yard", "look gate --at -30s --zoom 0.25,0.25,0.5,0.5", "look gate yard --from -60s --tiles 9",
             "look porch --zoom 0.25,0.25,0.5,0.5 --width 200", "look gate yard porch --together",
             "look gate yard --together --at -30s --width 640"],
    "clip": ["clip gate --from -20s", "clip gate --from -20s --as video --fps 2 --width 320", "clip yard --from -1m --as keys"],
    "stream": ["stream gate > x.mkv", "stream yard --from -30s > x.mkv", "stream gate --from 01:00 > x.mkv"],
    "note": ["note gate --kind fox --by me", "note gate --kind plate --by detector --at -30s --region 0.1,0.2,0.3,0.4 "
             "--text AB-123-CD --data {}", "note gate --kind fox --by me --from 02:13 --to 02:14"],
    "keep": ["keep", "keep gate drive", "keep drive --days 90", "keep drive --gb 100 --dry", "keep gate --days 365",
             "keep gate yard --none", "keep drive --days 120 --yes", "keep drive"],
    "screens": ["screens", "screens --nowindows"],
    "place": ["place", "place kitchen hall --screen 1 --grid 2x1", "place --screen 2 --fill --gap 4 --dry",
              "place office --geometry 100,100,400,300", "place garage --zoom 0.5,0.5,0.5,0.5 --front",
              "place kitchen --fullscreen on --screen 2", "place kitchen --fullscreen off",
              "place kitchen hall garden --screen primary --grid 3x3 --span 2x2 --cell 1"],
}


def _run_windows(world, line):
    import subprocess as sp
    hooks = {h for h in ("--failed", "--deaf", "--nowindows", "--nodisplay", "--slowqt", "--noqt") if f" {h}" in line}
    for h in hooks:
        line = line.replace(f" {h}", "")
    saved = dict(world.pids), dict(world.servers), cams.no_display, cams.python_exe, cams.subprocess.run
    kitchen = world.windows["kitchen"]
    if "--failed" in hooks:
        kitchen.place = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the window manager went away"))
    if "--deaf" in hooks:
        del world.servers["kitchen"]
    if hooks & {"--nowindows", "--nodisplay", "--slowqt", "--noqt"}:
        for cid in world.windows:
            world.pids.pop(cid)
    if "--nodisplay" in hooks:
        cams.no_display = lambda env: True
    if "--slowqt" in hooks:
        cams.subprocess.run = lambda *a, **k: (_ for _ in ()).throw(sp.TimeoutExpired(a[0], k.get("timeout")))
    if "--noqt" in hooks:
        cams.python_exe = lambda defaults: os.path.join(world.folder, "no-such-python")
    try:
        return world.run(with_json(line))
    finally:
        world.pids.clear()
        world.pids.update(saved[0])
        world.servers.clear()
        world.servers.update(saved[1])
        cams.no_display, cams.python_exe, cams.subprocess.run = saved[2:]
        kitchen.__dict__.pop("place", None)


def with_json(line):
    """`line --json`, before a `> FILE` of sara stream."""
    words, _, target = line.partition(" > ")
    return f"{words} --json" + (f" > {target}" if target else "")


def _run(world, line):
    """`line --json` in the world; --failed and --busy are this test's: the camera fails or is making a clip (or
    has all the streams it gives); and for the windows: --deaf (kitchen does not answer), --nowindows (no window
    is open: Qt is asked by a process of its own), --nodisplay (and this shell has no display), --slowqt and --noqt
    (that process takes too long, cannot be started)."""
    if line.split()[0] in ("screens", "place"):
        return _run_windows(world, line)
    from sara import activity
    from sara import keep
    from sara import relay
    gate = world.servers["gate"].core.vid_worker.recent
    failing, busy = " --failed" in line, " --busy" in line
    line = line.replace(" --failed", "").replace(" --busy", "")
    saved = gate.look, gate.clip, relay.header, activity._rate_ok, activity.append_line, keep.write_rules
    if failing:
        gate.look = gate.clip = relay.header = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the disk caught fire"))
        activity.append_line = lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device"))
        keep.write_rules = lambda *a, **k: (_ for _ in ()).throw(OSError(30, "Read-only file system"))
    if busy:
        gate._clipping.acquire()
        gate.relay.readers += [relay._Reader(gate.relay, None, 1.0) for _ in range(relay.READERS)]
        activity._rate_ok = lambda folder, per_s: False
    try:
        return world.run(with_json(line))
    finally:
        gate.look, gate.clip, relay.header, activity._rate_ok, activity.append_line, keep.write_rules = saved
        if busy:
            gate._clipping.release()
            gate.relay.readers.clear()


@pytest.mark.parametrize("cmd", FIVE)
def test_every_reply_and_every_error_is_what_the_table_says(world, windows, cmd):
    """Run against made-up cameras, each command's replies have every field of the table and no other, of its
    type; and every error code the table lists for the command comes out of one of the cases, with its exit."""
    codes = set()
    for line in SUCCESS_CASES[cmd] + ERROR_CASES[cmd]:
        out = _run(world_of(cmd, world, windows), line)
        got = replies(out)
        assert got, line
        tail = " --wait" in line or " --follow" in line
        for r in got:
            assert api.check_reply(cmd, r, searched=not tail) == [], (line, r)
            if not r["ok"]:
                codes.add(r["error"])
        assert out["exit"] == api.exit_code(got), line
        if line in SUCCESS_CASES[cmd]:
            assert all(r["ok"] for r in got) and out["exit"] == 0, (line, got)
    assert codes == set(api.COMMANDS[cmd]["errors"]) - set(api.HTTP_ONLY)      # (forbidden: test_serve.py)


def test_every_failure_of_stream_is_one_line_on_standard_error_and_nothing_on_standard_output(world):
    """The video is standard output, so a stream's replies are standard error, for every error it can give: one
    JSON line with --json, one line of text (and its hint) without, the exit code of the table, and not a byte on
    standard output (a client read them from standard output and stumbled, 2026-12-12)."""
    seen = set()
    for line in ERROR_CASES["stream"]:
        out = _run(world, line)
        got = replies(out)
        assert len(got) == 1 and not got[0]["ok"], (line, out)
        seen.add(got[0]["error"])
        assert out["exit"] == api.ERRORS[got[0]["error"]][0], line
        assert os.path.getsize(out["file"]) == 0, line
        plain = world.run(line.replace(" --failed", "").replace(" --busy", ""))
        if plain["exit"]:
            said = plain["stderr"].splitlines()
            assert said and said[0].split()[1].rstrip(":") in api.ERRORS and not said[0].startswith("{"), (line, said)
            assert os.path.getsize(plain["file"]) == 0, line
    assert seen == set(api.COMMANDS["stream"]["errors"])


def test_a_new_field_or_error_outside_the_table_is_found():
    good = {"ok": True, "camera": "gate", "path": "/x.jpg", "source": "memory", "bytes": 1, "width": 2, "height": 2,
            "stills": [{"t": 1.0, "time": "x"}], "columns": 1, "source_width": 2, "source_height": 2, "region": "0,0,1,1",
            "age_seconds": 0.0, "decoded": 1, "ms": 1, "notes": []}
    assert api.check_reply("look", good) == []
    assert api.check_reply("look", dict(good, faces=3)) == ["reply.faces is not in the table"]
    assert api.check_reply("look", {k: v for k, v in good.items() if k != "region"}) == ["reply.region is missing"]
    assert api.check_reply("look", dict(good, width="2")) == ["reply.width is str, not integer"]
    assert api.check_reply("look", dict(good, stills=[{"t": 1.0}])) == ["reply.stills[0].time is missing"]
    bad = api.failure("busy", "x", "gate")
    assert "not one of sara look's errors" in api.check_reply("look", bad)[0]
    with pytest.raises(ValueError):
        api.failure("on_fire", "x")
    rec = {"kind": "lost", "t": 1.0, "time": "x", "reason": "r", "peak_ratio": 2.0}
    assert api.check_fields(rec, api.EVENT, event=True) == [".peak_ratio does not belong here".join(["reply", ""])]


def test_every_error_code_in_the_code_is_one_of_the_table():
    """A camera process's error (recent.py, clip.py, activity.py, control.py) and the launcher's carry a code of
    api.ERRORS; control.py's `unknown_command` is the one the launcher turns into not_running."""
    used = set()
    for f in glob.glob(os.path.join(ROOT, "src", "sara", "*.py")):
        text = open(f, encoding="utf-8").read()
        used |= set(re.findall(r'failure\(\s*"(\w+)"', text))
        used |= set(re.findall(r'"error": "(\w+)"', text))
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "LookError" and len(node.args) > 1:
                used.add(node.args[1].value)
    assert used - {"unknown_command"} <= set(api.ERRORS), used - set(api.ERRORS)
    assert {"not_held", "busy", "bad_parameter", "no_pictures", "failed"} <= used


def test_no_reply_carries_a_camera_s_address_password_or_options(world, windows):
    """Not on the command line, with --json and without, and not over HTTP (sara serve), where the table, the
    manual and the OpenAPI document are served too."""
    from api_world import SECRET

    def clean(out, line):
        assert SECRET not in out and "192.0.2." not in out and "rtsp" not in out and "rtmp" not in out, line

    lines = [line for c in FIVE for line in SUCCESS_CASES[c] + ERROR_CASES[c] if "--wait" not in line]
    for line in lines + ["cameras", "events --from 00:00", "look gate", "stream gate > x.mkv"]:
        w = world_of(line.split()[0], world, windows)
        out = _run(w, line) if "--" in line or line.startswith(("look", "stream", "screens", "place")) else w.run(line)
        clean(out.get("stdout", out.get("stderr")), line)
    with world.serving(notes=True):
        for line in lines:
            line = line.partition(" > ")[0]
            request = api.http_request(line.split()[0], line.replace(" --failed", "").replace(" --busy", "").split()[1:])
            if request:
                method, _, path = request.partition(" ")
                clean(world.get(path, form=b"" if method == "POST" else None)["stdout"], request)
        for path in ("/v1", "/v1/manual", "/v1/openapi.json", "/v1/cameras", "/v1/events?from=00:00"):
            clean(world.get(path)["stdout"], path)


def test_the_help_of_a_command_is_its_page_of_the_manual(world, capsys):
    for cmd in FIVE:
        assert cams.main([cmd, "--help"]) == 0
        assert capsys.readouterr().out == api.command_text(cmd) == api.page(cmd)
        assert cams.main(["api", cmd]) == 0
        assert capsys.readouterr().out == api.command_text(cmd)
        assert api.command_text(cmd) in api.manual()
    assert cams.main(["api"]) == 0 and capsys.readouterr().out == api.core()
    assert cams.main(["api", "http"]) == 0 and capsys.readouterr().out == api.page("http")
    assert cams.main(["api", "--all"]) == 0 and capsys.readouterr().out == api.manual()
    assert cams.main(["api", "--help"]) == 0 and capsys.readouterr().out == api.core()   # (a reader tried it)
    assert cams.main(["api", "--json"]) == 0 and json.loads(capsys.readouterr().out)["api"] == api.API
    assert cams.main(["api", "look", "--json"]) == 0 and json.loads(capsys.readouterr().out)["cli"].startswith("sara look")
    # a page the manual does not have: its pages in the message, the nearest one in the hint
    assert cams.main(["api", "evnets"]) == 2
    r = json.loads(capsys.readouterr().out)
    assert r["error"] == "not_found" and r["hint"] == "sara api events" and all(p in r["message"] for p in api.PAGES)
    assert cams.main(["api", "nothing"]) == 2 and json.loads(capsys.readouterr().out)["hint"] == "sara api"
    for words in (["look", "--all"], ["--all", "--json"], ["look", "clip"], ["--nope"]):
        assert cams.main(["api"] + words) == 2, words
        assert json.loads(capsys.readouterr().out)["error"] == "bad_parameter", words
    usage = cams.USAGE
    for cmd in FIVE:
        assert f"sara {cmd}" in usage


def test_the_openapi_document_has_every_command_and_parameter():
    doc = api.openapi()
    json.dumps(doc)
    assert doc["openapi"].startswith("3.1")
    ids = {op["operationId"] for path in doc["paths"].values() for op in path.values()}
    assert not ids & {"screens", "place"} and "/v1/screens" not in doc["paths"]    # (of the command line alone)
    for cmd in api.HTTP_COMMANDS:
        method, path = api.COMMANDS[cmd]["http"]
        op = doc["paths"][api.HTTP_PREFIX + path][method.lower()]
        names = {p["name"] for p in op["parameters"]}
        assert names == {p.name for p in api.COMMANDS[cmd]["params"] if p.http}, cmd
        for e in api.COMMANDS[cmd]["errors"]:
            assert e in op["responses"][str(api.ERRORS[e][1])]["description"]
    assert set(doc["components"]["schemas"]) >= {"moment", "held", "event", "sample", "failure"}


# ---------------------------------------------------------------- (3) the examples are real output

def _masked(cmd, text):
    """An example's output with what varies from run to run (api.F varies: ms, an encoder's bytes) made equal,
    and the size of the gate's recording, which is its muxer's: the world's three minutes are a file one byte
    longer from PyAV 19.1 than from 19.0 (FFmpeg writes its version into the file, and that grew a digit)."""
    varies = {f.name for f in api.COMMANDS[cmd]["fields"] if f.varies}
    out = []
    for line in text.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            out.append(re.sub(r"\b\d+ kB\b", "* kB", line))
            continue
        if r.get("ok"):
            r.update({k: "*" for k in varies if k in r})
        if isinstance(r.get("recorded"), dict) and r["recorded"].get("files") == 1:
            r["recorded"]["bytes"] = "*"
        out.append(json.dumps(r))
    return out


def test_every_example_in_the_manual_is_what_sara_prints(tmp_path):
    """Each example of the table run again against the made-up cameras on the fixed clock prints what the manual
    shows (`python docs/gen_api.py --examples` writes them)."""
    import api_world
    tz = os.environ.get("TZ")
    if not api_world.utc():
        pytest.skip("the time zone cannot be set here")
    try:
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        w = api_world.World(tmp_path / "a")
        windows = api_world.World(tmp_path / "b", windows=True)     # (screens and place, as gen_api.py runs them)
        for cmd in FIVE:
            for args, _ in api.examples(cmd):
                stored = api.example_output(cmd, args)
                assert stored is not None, f"no output for `sara {cmd} {args}`: run python docs/gen_api.py --examples"
                got = (w if cmd in api.HTTP_COMMANDS else windows).run(f"{cmd} {args}")
                assert got["exit"] == stored["exit"], args
                said = "stdout" if "stdout" in stored else "stderr"     # (sara stream's lines: standard error)
                assert _masked(cmd, got[said]) == _masked(cmd, stored[said]), f"sara {cmd} {args}"
        assert set(api.EXAMPLES) == ({f"{c} {a}".strip() for c in FIVE for a, _ in api.examples(c)}
                                     | {api.http_example_key(ex) for ex in api.HTTP_EXAMPLES})
    finally:
        if tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = tz
        time.tzset()


def test_the_world_writes_into_no_folder_of_the_user_s(world):
    """Stills go to the launcher's runtime folder and clips to its cache: in the world both lie inside the world's
    own folder on every system.  (On Windows the runtime folder is %TEMP%\\sara-USER whatever XDG_RUNTIME_DIR
    says: a run of the suite left two stills of the made-up cameras in the folder of the user's own Sara.)"""
    from sara import cams
    real = cams.runtime_dir, cams.cache_dir
    inside = os.path.realpath(world.folder)
    with world.patched():
        for folder in (cams.runtime_dir(), cams.look_dir(), cams.cache_dir()):
            assert os.path.commonpath([os.path.realpath(folder), inside]) == inside, folder
    assert (cams.runtime_dir, cams.cache_dir) == real


def test_the_world_s_video_is_the_file_in_the_repository():
    """The made-up cameras send tests/world_gop.bin again and again: the same bytes on every machine (encoded at
    each run they differed between processors, and the examples' sizes with them); it is a group of 20 pictures
    that begins with a key picture, and a decoder reads all of them."""
    import io
    import av
    import api_world
    packets = api_world._gop_packets()
    assert [key for _, key in packets] == [True] + [False] * (api_world.GOP - 1)
    assert sum(len(data) for data, _ in packets) == 4089, "another video: python docs/gen_api.py --examples"
    with av.open(io.BytesIO(b"".join(data for data, _ in packets)), format="h264") as c:
        frames = list(c.decode(video=0))
    assert len(frames) == api_world.GOP and {(f.width, f.height) for f in frames} == {api_world.SIZE}


# ---------------------------------------------------------------- (4) docs/agents.md is current

# Every reader pays every line it reads at every start: the core is read by all of them, a page before a command's
# first use.  A core of 220 lines and 16,000 characters (about 4,000 tokens) lets a model write most calls from its
# synopses; a page of 12,000 characters (about 3,000 tokens) at most.  docs/agents.md is the core and the pages.
CORE_LINES, CORE_CHARS, PAGE_CHARS = 220, 16000, 12000


def test_docs_agents_md_is_the_core_and_every_page():
    page = open(os.path.join(ROOT, "docs", "agents.md"), encoding="utf-8").read()
    assert page == api.manual(), "docs/agents.md is out of date: python docs/gen_api.py"
    r = subprocess.run([sys.executable, os.path.join(ROOT, "docs", "gen_api.py"), "--check"], capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr
    core = api.core()
    assert page == core + "".join("\n" + api.page(p) for p in api.PAGES)
    assert len(core.splitlines()) <= CORE_LINES and len(core) <= CORE_CHARS, (len(core.splitlines()), len(core))
    for p in api.PAGES:
        assert len(api.page(p)) <= PAGE_CHARS, (p, len(api.page(p)))
    assert set(api.PAGES) == set(api.ORDER) | {"http", "mcp"}


def _units(text):
    """What a manual says, in pieces: each sentence of a paragraph or list item (a command's synopsis apart from
    what follows it), each row of a table (not its head), each line of code; headings too.  Markup (backticks, bold) and list marks taken off."""
    out, para, code = [], [], False
    lines = text.splitlines()

    def flush():
        out.extend(x for x in re.split(r"(?<=[.!?)`]):?\s+(?=[A-Z`*\"(])", " ".join(para)) if x.strip())
        para.clear()
    for i, line in enumerate(lines):
        if line.startswith("```"):
            flush()
            code = not code
        elif code:
            out.append(line) if line.strip() else None
        elif line.startswith("|"):
            flush()
            head = line.startswith("|---") or i + 1 < len(lines) and lines[i + 1].startswith("|---")
            out.append(line) if not head else None
        elif not line.strip() or line.startswith("#") or re.match(r"^(- |\d+\. )", line):
            flush()
            if line.startswith("#"):
                out.append(line)
            elif line.strip():
                para.append(line)
        else:
            para.append(line.strip())
    flush()
    norm = [re.sub(r"\s+", " ", re.sub(r"^(- |\d+\. )", "", re.sub(r"[`*]", "", u).strip())).rstrip(":").strip()
            for u in out]
    return [u for u in norm if u]


def test_the_manual_says_everything_once_in_the_core_or_on_one_page():
    """`sara api --all` is the core and the pages one after the other (the test above), so nothing of it is lost
    when a reader reads the core and the pages it needs; and none of its sentences, table rows or lines of code is
    in two places.  The one exception is a page's frame (api.frame): its synopsis and first sentence are the core's
    line of the command, and its heading, the lead-ins of its reply and errors and an example's exit line are the
    page's skeleton around what the table says."""
    parts = {"core": api.core(), **{p: api.page(p) for p in api.PAGES}}
    every = _units(api.manual())
    assert sorted(every) == sorted(u for t in parts.values() for u in _units(t))
    heads, skeleton = {}, {}
    for c in api.ORDER:
        f = api.frame(c)
        heads[c] = {f["synopsis"], _units(f["short"])[0]}
        skeleton[c] = set(_units("\n\n".join([f["heading"], f["reply"], f["errors"]])))
        assert heads[c] <= set(_units(parts["core"])) and heads[c] <= set(_units(parts[c])), c
    where = {}
    for name, text in parts.items():
        for u in _units(text):
            where.setdefault(u, []).append(name)
    twice = {u: names for u, names in where.items() if len(names) > 1
             and not re.fullmatch(r"\((exit|HTTP) \d+.*\)", u)
             and not any(sorted(names) == sorted(["core", c]) and u in heads[c] for c in api.ORDER)
             and not ("core" not in names and all(u in skeleton[n] for n in names))}
    assert not twice, twice
    assert len(every) > 400                                  # (the pieces are found at all)


def test_a_wrong_option_says_the_options_there_are_and_the_page_to_read():
    """A model that guessed an option from the core is told at once what the command takes and where its page is;
    every other bad_parameter of the parser names the page too."""
    now = 1_797_000_000.0
    for cmd in FIVE:
        spec = api.COMMANDS[cmd]
        one = [] if not any(p.type == "camera" and p.required for p in spec["params"]) else ["gate"]
        for wrong in (["--camera", "gate"], ["--nope", "1"]):
            bad = api.parse_cli(cmd, one + wrong, now)[1]
            assert bad["error"] == "bad_parameter" and bad["hint"] == f"sara api {cmd}", (cmd, bad)
            assert all(f"`{api.flag_text(p)}`" in bad["message"] for p in spec["params"] if p.type != "camera")
            if any(p.type == "camera" for p in spec["params"]):
                assert "ID" in bad["message"] and "plain word" in bad["message"], bad["message"]
            if cmd not in api.HTTP_COMMANDS:
                continue
            over = api.parse_query(cmd, "nope=1", "gate" if one else None, now)[1]
            assert over["hint"] == f"sara api {cmd}" and api.http_hint(over["hint"]) == f"GET /v1/manual/{cmd}"
            assert all(f"`{p.name}`" in over["message"] for p in spec["params"] if p.http and p.type != "camera")
        for p in spec["params"]:
            if p.type in ("int", "float", "when", "choice", "region", "kinds"):
                bad = api.parse_cli(cmd, one + [p.cli, "?"], now)[1]
                assert bad["error"] == "bad_parameter" and bad["hint"] == f"sara api {cmd}", (cmd, p.name, bad)


def test_the_user_guide_points_to_the_contract_and_lists_no_reply_fields_of_its_own():
    guide = open(os.path.join(ROOT, "docs", "user-guide.md"), encoding="utf-8").read()
    assert guide.count("agents.md") >= 3
    for old in ("`age`", "`source` (the camera", "`pictures` (the time", "`n` pictures", "`after`"):
        assert old not in guide, old


# ---------------------------------------------------------------- (5) fast: no Qt, no PyAV in the launcher

def test_the_launcher_answers_these_commands_without_qt_or_pyav(tmp_path):
    """`sara api`, `sara cameras`, `sara events` (files and a camera's memory) and the launcher's side of
    `sara look`, `sara clip` and `sara stream` import neither PySide6 nor av nor numpy: a model waits for each of
    them (and a stream's launcher only copies bytes: the camera's process makes the stream)."""
    ini = tmp_path / "cameras.ini"
    ev = tmp_path / "events" / "gate"
    ev.mkdir(parents=True)
    (ev / "2026-12-12.events.jsonl").write_text(json.dumps({"kind": "lost", "t": 1797040800.0, "time": "x",
                                                            "reason": "r"}) + "\n")
    ini.write_text(f"[gate]\nurl = rtsp://192.0.2.1/\nopts = --events-dir {tmp_path / 'events'}\n"
                   "[yard]\nurl = rtsp://192.0.2.2/\n")
    os.chmod(ini, 0o600)
    script = textwrap.dedent(f"""
        import sys, json
        sys.path.insert(0, {ROOT!r})
        from sara import cams
        def control(address, request, timeout=3.0):
            if request["cmd"] == "status":
                return {{"ok": True, "uptime": 99, "playing": True, "video": "640x360"}}
            if request["cmd"] == "events":
                return {{"ok": True, "events": []}}
            return {{"ok": True, "path": request.get("path", "/x"), "bytes": 1}}
        cams.read_pids = lambda: {{"gate": {{"pid": 1, "control": "g"}}, "yard": {{"pid": 2, "control": "y"}}}}
        cams.alive = lambda pid: True
        cams.control = control
        cams.control_stream = lambda address, request, timeout=1.0: (None, None)
        for words in (["api"], ["api", "--openapi"], ["cameras", "--json"], ["events", "--from", "1797000000"],
                      ["look", "--json"], ["clip", "gate", "--from", "-1m", "--json"], ["samples", "yard"],
                      ["stream", "gate"]):
            cams.main(["-c", {str(ini)!r}] + words)
        heavy = [m for m in ("PySide6", "av", "numpy") if m in sys.modules]
        print("HEAVY", heavy, file=sys.stderr)
    """)
    from api_world import own_runtime
    env = dict(os.environ, XDG_CACHE_HOME=str(tmp_path / "cache"), LOCALAPPDATA=str(tmp_path / "cache"),
               HOME=str(tmp_path), **own_runtime(tmp_path))                   # (a Mac's clips: ~/Library/Caches)
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert "HEAVY []" in r.stderr, r.stderr[-2000:]
