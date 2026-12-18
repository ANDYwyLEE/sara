"""What a first user's model missed, in front of the made-up cameras of tests/api_world.py: `sara cameras` says
since when a camera's process runs (`started`) and the owner's line about it (`description`); `sara events
--count` says how many, not what; the MCP tools say how to ask (count first) and that a still is the model's."""
import json

import pytest

from sara import api
from sara import cams
from api_world import NOW


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import api_world
    return api_world.World(tmp_path_factory.mktemp("world"))


def replies(world, line):
    got = world.run(line)
    return [json.loads(x) for x in got["stdout"].splitlines()], got["exit"]


# ---------------------------------------------------------------- sara cameras: started, description

def test_started_from_the_pid_file_else_the_process_s_uptime_and_null_without_a_process(world, monkeypatch):
    monkeypatch.setitem(world.pids, "yard", dict(world.pids["yard"], started=int(NOW) - 300))
    rs, code = replies(world, "cameras --json")
    by = {r["camera"]: r for r in rs}
    assert code == 0 and all(api.check_reply("cameras", r) == [] for r in rs)
    assert by["yard"]["started"] == api.moment(NOW - 300)               # the launcher wrote it at the start
    assert by["gate"]["started"] == api.moment(NOW - 7200)              # (no `started` in its entry: its uptime)
    assert by["porch"]["started"] is None and not by["porch"]["running"]
    assert cams._started({"pid": 1}, None) is None                       # a process that says nothing: null


def test_a_description_given_absent_cleaned_and_cut(tmp_path, capsys):
    ini = tmp_path / "cameras.ini"
    long = "x" * 400
    ini.write_text("[gate]\nurl = rtsp://192.0.2.1/x\ndescription =   The drive's gate \x1b[31mred\x1b[0m\n"
                   f"[yard]\nurl = rtsp://192.0.2.2/x\n[long]\nurl = rtsp://192.0.2.3/x\ndescription = {long}\n")
    _, _, found = cams.load(str(ini))
    assert "unknown key" not in capsys.readouterr().err                  # a key of its own: no warning
    by = {c.id: c.description for c in found}
    assert by == {"gate": "The drive's gate red", "yard": None, "long": "x" * cams.DESCRIPTION_CHARS}


def test_the_description_in_the_reply_and_under_the_camera_s_line(world):
    rs, _ = replies(world, "cameras gate yard --json")
    assert [r["description"] for r in rs] == ["The drive's gate, seen from the house: who comes in", None]
    text = world.run("cameras")["stdout"].splitlines()
    i = next(n for n, x in enumerate(text) if x.startswith("gate "))
    assert text[i + 1].strip() == "The drive's gate, seen from the house: who comes in" and text[i + 1].startswith(" ")
    assert text[i + 2].startswith("yard ")                               # one line for a camera without one


# ---------------------------------------------------------------- sara events --count

def test_count_says_how_many_by_kind_and_the_last_and_no_events(world):
    listed, _ = replies(world, "events --from -6h --limit 100000 --json")
    counted, code = replies(world, "events --from -6h --count --json")
    assert code == 0 and [r["camera"] for r in counted] == [r["camera"] for r in listed]
    for whole, r in zip(listed, counted):
        assert api.check_reply("events", r) == [] and "events" not in r and "hint" in r
        kinds = [e["kind"] for e in whole["events"]]
        assert r["counts"] == {k: kinds.count(k) for k in r["counts"]} and sum(r["counts"].values()) == len(kinds)
        own = [k for k in r["counts"] if k in ("motion", "sound", "lost", "back")]
        assert list(r["counts"])[:len(own)] == [k for k in ("motion", "sound", "lost", "back") if k in own]
        assert r["last"] == (api.moment(max(e["t"] for e in whole["events"])) if kinds else None)
        assert r["found"] == len(kinds) and (r["from"], r["to"], r["source"]) == (whole["from"], whole["to"],
                                                                                    whole["source"])
    gate = counted[0]
    assert gate["camera"] == "gate" and list(gate["counts"]) == ["motion", "lost", "back", "animal"]


def test_count_with_kinds_and_a_stretch_without_events(world):
    rs, _ = replies(world, "events gate --from -6h --kind motion --count --json")
    assert list(rs[0]["counts"]) == ["motion"]
    rs, _ = replies(world, "events gate --from 01:00 --to 01:30 --count --json")
    assert rs[0]["counts"] == {} and rs[0]["last"] is None and api.check_reply("events", rs[0]) == []
    lines = world.run("events gate yard --from -6h --count")["stdout"].splitlines()
    assert lines[0].startswith("gate  motion 2, lost 1, back 1, animal 1  (last ") and lines[1].startswith("yard  sound 1")
    assert world.run("events gate --from 01:00 --to 01:30 --count")["stdout"].splitlines()[0] == "gate  nothing"


def test_count_is_refused_with_follow_and_wait(world):
    for other in ("--follow", "--wait 5"):
        rs, code = replies(world, f"events gate --count {other} --json")
        assert code == 2 and rs[0]["error"] == "bad_parameter" and "does not go with" in rs[0]["message"], rs
    assert "`--count` does not go with `--follow`" in api.page("events")


# ---------------------------------------------------------------- the MCP tools

def test_the_tools_ask_count_first_and_give_the_still_to_the_model():
    tools = {t["name"]: t for t in api.tools()}
    events, look = tools["sara_events"], tools["sara_look"]
    assert events["inputSchema"]["properties"]["count"]["type"] == "boolean"
    assert "ask with `count` first" in events["description"]
    assert ("The picture is given to you, the model: the person you talk with may not see it, so say what you see, "
            "and show it by your app's own means when they ask to see it.") in look["description"]
    assert "the person you talk with" not in api.page("look") and "the person you talk with" not in api.core()


def test_count_through_mcp_and_http(world):
    from test_mcp import call, stdio
    got, _ = stdio(world, [call("sara_events", {"camera": ["gate"], "from": "-6h", "count": True})])
    r = got[1]["result"]["structuredContent"]["replies"][0]
    assert not got[1]["result"]["isError"] and r["counts"]["motion"] == 2 and "events" not in r
    with world.serving():
        body = world.get("/v1/events?camera=gate&from=-6h&count=1")
        line = json.loads(body["stdout"].splitlines()[0])
    assert body["status"] == 200 and line["counts"]["motion"] == 2 and api.check_reply("events", line, http=True) == []


# ---------------------------------------------------------------- the second look: a wait's end, days

def _two_cameras(tmp_path, monkeypatch):
    """Two cameras that do not run and write event files (empty ones of today) -> cameras.ini's path."""
    import time
    from sara import activity
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(cams, "read_pids", lambda: {})
    ini = tmp_path / "cameras.ini"
    ini.write_text("".join(f"[{c}]\nurl = rtsp://192.0.2.1/{c}\nopts = --events-dir {tmp_path / 'ev'}\n" for c in "ab"))
    for c in "ab":
        (tmp_path / "ev" / c).mkdir(parents=True)
        (tmp_path / "ev" / c / f"{activity.day_of(time.time())}.{activity.EVENTS}").write_text("")
    return str(ini)


def test_a_wait_s_timeout_asks_the_same_question_again(tmp_path, monkeypatch, capsys):
    ini = _two_cameras(tmp_path, monkeypatch)
    for words, hint in ((["a", "--kind", "motion"], "sara events a --kind motion --wait 1"),
                        (["a", "--kind", "motion,sound"], "sara events a --kind motion,sound --wait 1"),
                        (["a", "--kind", "lost"], "sara events a --kind lost --wait 1"),     # (lost: back too)
                        (["a"], "sara events a --wait 1"),
                        (["a", "b", "--kind", "plate"], "sara events a b --kind plate --wait 1")):
        assert cams.main(["-c", ini, "events", *words, "--wait", "1", "--json"]) == 1
        r = json.loads(capsys.readouterr().out)
        assert r["error"] == "timeout" and r["hint"] == hint, (words, r)
    assert api.tool_hint("sara events a b --kind lost,motion --wait 1") == \
        'sara_events {"camera": ["a", "b"], "kind": ["lost", "motion"], "wait": 1}'
    assert api.http_hint("sara events a b --kind lost,motion --wait 1") == \
        f"GET {api.HTTP_PREFIX}/events?camera=a&camera=b&kind=lost,motion&wait=1"


def test_over_mcp_a_wait_that_ends_with_nothing_is_no_error_and_other_failures_are(world):
    from test_mcp import call, stdio
    got, _ = stdio(world, [call("sara_events", {"camera": ["gate"], "kind": ["motion"], "wait": 1}),
                           call("sara_events", {"camera": ["gate"], "from": "noon"}, 2)], hold=2)
    r = got[1]["result"]
    reply = r["structuredContent"]["replies"][0]
    assert r["isError"] is False and (reply["ok"], reply["error"]) == (False, "timeout")
    assert reply["hint"] == 'sara_events {"camera": ["gate"], "kind": ["motion"], "wait": 1}'
    assert got[2]["result"]["isError"] is True                           # a wrong argument stays a failure
    with world.serving():                                                # over HTTP: as before, its hint a request
        got = world.get("/v1/events?camera=gate&kind=motion&wait=1")
    line = json.loads(got["stdout"].splitlines()[0])
    assert got["status"] == api.ERRORS["timeout"][1] and line["hint"] == "GET /v1/events?camera=gate&kind=motion&wait=1"


def test_a_timeout_that_is_no_wait_stays_an_error_over_mcp(tmp_path_factory):
    import api_world
    from sara import mcp
    from test_mcp import call, stdio
    world = api_world.World(tmp_path_factory.mktemp("world"), extra=True)    # `lane` runs and does not answer
    got, _ = stdio(world, [call("sara_events", {"camera": ["lane"]})])
    reply = got[1]["result"]["structuredContent"]["replies"][0]
    assert reply["error"] == "timeout" and got[1]["result"]["isError"] is True
    assert not mcp.waited("events", {"wait": None}, {"error": "timeout", "hint": "sara events gate --wait 1"})


def test_a_when_takes_days():
    from sara.util import parse_when
    now = 1_797_000_000.0
    assert parse_when("-3d", now) == now - 3 * 86400 and parse_when("-0.5d", now) == now - 43200
    with pytest.raises(ValueError):
        parse_when("-3x", now)
    values, bad = api.parse_cli("events", ["--from", "-30d"], now)
    assert bad is None and values["from"] == now - 30 * 86400
    assert "`-3d`" in api.WHEN_TEXT and "-3d" in api.core() and "days in hours" not in api.core()
