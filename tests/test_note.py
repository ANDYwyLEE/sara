"""`sara note`: records written in from outside into a camera's event files (activity.make_note, write_note,
append_line; cams.cmd_note; sara serve's POST).  Every line whole whoever writes it, found wherever an agent looks,
stored and given back exactly, never taken for one of Sara's own, bounded, and over HTTP the owner's decision."""
import json
import multiprocessing
import os
import threading
import time

import pytest

from sara import activity
from sara import api
from sara import cams

T0 = 1_797_000_000.0        # a moment of December 2026, as time.time() counts


def note(kind="plate", by="detector", start=None, end=None, now=None, **kw):
    now = time.time() if now is None else now
    start = now - 5 if start is None else start
    rec, why = activity.make_note(kind, by, start, start if end is None else end, now, **kw)
    assert why is None, why
    return rec


def lines_of(path):
    with open(path, "rb") as f:
        return f.read().split(b"\n")


# ---------------------------------------------------------------- whole lines, whoever writes

def _writer(folder, who, n, day_t):
    """A process that writes n records into the camera's folder as one of Sara's writers does: "camera" as the
    camera's own process (Activity._write), "note" as `sara note` (write_note: the rate's file, then the line)."""
    os.environ["SARA_NOTES_PER_S"] = "1000000"
    import random
    from sara import activity as act
    r = random.Random(who)
    cam = act.Activity(folder, clock=lambda: day_t) if who == "camera" else None
    for i in range(n):
        if cam is not None:
            cam._write(act.EVENTS, {"kind": "lost", "t": day_t, "time": "x", "reason": f"{who} {i} " + "r" * r.randint(0, 300)},
                       day_t)
        else:
            # sizes from a few bytes to the most a note may be: a line that is written in several pieces by the
            # system would show here as two writers' bytes in one line
            pad = r.randint(0, 3600)
            rec, why = act.make_note("plate", who, day_t, day_t, day_t + 1, text=f"{i}",
                                     data=json.dumps({"i": i, "pad": "é" * (pad // 2)}, ensure_ascii=False))
            assert why is None, why
            assert act.write_note(folder, rec) is None


def test_several_processes_append_to_one_day_file_and_every_line_is_whole(tmp_path):
    """Two note writers and the camera's own writer, each a process of its own, 6000 records into the same day
    file at once (notes up to 4000 bytes): every line parses, none is missing, none is two records run together.
    Spawned processes, as on Windows and macOS (this test runs on both in CI: the Windows lock is exercised)."""
    folder = str(tmp_path / "cam")
    os.makedirs(folder)
    n = 2000
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_writer, args=(folder, who, n, T0)) for who in ("camera", "note-a", "note-b")]
    for p in procs:
        p.start()
    for p in procs:
        p.join(240)
        assert p.exitcode == 0
    path = os.path.join(folder, f"{activity.day_of(T0)}.{activity.EVENTS}")
    raw = lines_of(path)
    assert raw[-1] == b"" and all(raw[:-1])                 # newline-terminated, no empty line
    recs = [json.loads(line) for line in raw[:-1]]          # every line one JSON object
    seen = {"camera": set(), "note-a": set(), "note-b": set()}
    for rec in recs:
        if rec["kind"] == "lost":
            who, i, _ = rec["reason"].split(" ", 2)
            seen[who].add(int(i))
        else:
            assert len(json.dumps(rec, ensure_ascii=False).encode()) < activity.NOTE_LINE_BYTES
            seen[rec["by"]].add(int(rec["text"]))
            assert rec["data"]["i"] == int(rec["text"])
    assert {k: len(v) for k, v in seen.items()} == {"camera": n, "note-a": n, "note-b": n}
    assert len(recs) == 3 * n


def test_a_line_a_crash_cut_off_does_not_take_the_next_record_with_it(tmp_path):
    folder = str(tmp_path)
    rec = note(start=T0, now=T0 + 10)
    path = os.path.join(folder, f"{activity.day_of(T0)}.{activity.EVENTS}")
    with open(path, "w") as f:
        f.write('{"kind": "motion", "state": "beg')            # the camera's process died in the middle
    assert activity.write_note(folder, rec) is None
    assert activity.read_events(folder) == [rec]


# ---------------------------------------------------------------- stored and given back exactly

def test_text_and_data_come_back_exactly_and_a_record_stays_one_line(tmp_path):
    text = 'Ölçü "AB-123" \\ 番号\nline two  \x85\t\x00 \U0001F98A'
    data = {"quote": "\"'", "newline": "a\nb\r\n", "nested": {"list": [1, 2.5, None, True, "ü"]}, "": ""}
    rec = note(start=T0, now=T0 + 10, text=text, data=json.dumps(data), region="0.1,0.2,0.3,0.4")
    assert activity.write_note(str(tmp_path), rec) is None
    raw = lines_of(tmp_path / f"{activity.day_of(T0)}.{activity.EVENTS}")
    assert len(raw) == 2 and raw[1] == b""                  # one line
    for ch in (" ", " ", "\x85"):                 # which some readers take for a line's end
        assert ch.encode() not in raw[0]
    assert "番号".encode() in raw[0]                         # UTF-8 as it is, not \\u escapes
    back = activity.read_events(str(tmp_path))[0]
    assert back == rec and back["text"] == text and back["data"] == data


def test_a_note_s_fields_are_the_table_s(tmp_path):
    rec = note(start=T0, end=T0 + 6, now=T0 + 60, text="fox", data='{"n": 1}', region="0.1,0.2,0.3,0.4")
    assert api.check_fields(rec, api.EVENT, event=True) == []
    assert list(rec) == ["kind", "t", "time", "from", "to", "region", "text", "data", "by", "written"]
    assert rec["t"] == T0 + 6 and rec["from"]["t"] == T0 and rec["written"]["t"] == T0 + 60
    bare = note(start=T0, now=T0 + 60)
    assert bare["region"] is bare["text"] is bare["data"] is None and bare["from"] == bare["to"]
    assert api.check_fields(bare, api.EVENT, event=True) == []


# ---------------------------------------------------------------- never Sara's, bounded

@pytest.mark.parametrize("kind", ["motion", "sound", "lost", "back", "note", "Plate", "1plate", "pl-ate", "",
                                  "a" * 33, "plate,fox", "pläte"])
def test_a_note_never_takes_one_of_sara_s_kinds_or_a_kind_that_is_not_one_word(kind):
    rec, why = activity.make_note(kind, "me", T0, T0, T0 + 1)
    assert rec is None and why
    values, bad = api.parse_cli("note", ["gate", "--kind", kind, "--by", "me"], T0)
    assert values is None and bad["error"] == "bad_parameter"


def test_bounds_of_a_note():
    now = T0 + 100
    cases = [dict(by=""), dict(by="x" * 33), dict(by="a\nb"), dict(by="\x1b[31m"), dict(text="x" * 201),
             dict(start=T0, end=T0 - 1), dict(start=T0 - 2 * 86400, end=T0), dict(start=now + 61, end=now + 61),
             dict(start=now - 31 * 86400, end=now - 31 * 86400), dict(data="[1, 2]"), dict(data="{"),
             dict(data='{"x": NaN}'), dict(data="[" * 3000 + "]" * 3000), dict(data=json.dumps({"x": "y" * 4000})),
             dict(data='{"x": 1e999}'),
             dict(data=json.dumps({"x": "y" * 3900}), text="z" * 200)]
    for c in cases:
        kw = {"kind": "fox", "by": "me", "start": T0, "end": T0, "now": now, **c}
        rec, why = activity.make_note(kw.pop("kind"), kw.pop("by"), kw.pop("start"), kw.pop("end"), kw.pop("now"),
                                      **kw)
        assert rec is None and why, c
    big, why = activity.make_note("fox", "me", T0, T0, now, data=json.dumps({"x": "y" * 3700}))
    assert why is None and len(activity.note_line(big)) <= activity.NOTE_LINE_BYTES
    assert activity.make_note("fox", "me", now + 30, now + 30, now)[1] is None        # a clock a little ahead
    assert activity.make_note("fox", "x" * 32, T0 - 86400, T0, now)[1] is None          # a day, 32 characters


def test_more_than_ten_notes_a_second_per_camera_are_busy(tmp_path, monkeypatch):
    clock = [T0]
    monkeypatch.setattr(activity, "_rate_clock", lambda: clock[0])
    monkeypatch.delenv("SARA_NOTES_PER_S", raising=False)
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    rec = note(start=T0, now=T0)
    assert [activity.write_note(a, rec) for _ in range(activity.NOTES_PER_S)] == [None] * activity.NOTES_PER_S
    assert activity.write_note(a, rec) == "busy"
    assert activity.write_note(b, rec) is None              # per camera
    clock[0] += 1.01
    assert activity.write_note(a, rec) is None
    clock[0] -= 3600                                        # a clock set back does not stop the notes
    assert activity.write_note(a, rec) is None
    assert len(activity.read_events(a)) == activity.NOTES_PER_S + 2
    assert str(activity.NOTES_PER_S) in api.ERRORS["busy"][2] and str(activity.NOTES_PER_S) in api.core()


# ---------------------------------------------------------------- found where an agent looks

def _folder_with_events(tmp_path):
    a = activity.Activity(str(tmp_path), clock=lambda: T0)
    a.lost("the stream ended", T0 - 600)
    a.video(150, False, T0 - 590)
    return str(tmp_path)


def test_a_search_finds_a_note_by_its_stretch_and_its_kind_beside_sara_s_records(tmp_path):
    folder = _folder_with_events(tmp_path)
    plate = note(start=T0 - 300, now=T0)
    fox = note("fox", "assistant", start=T0 - 200, end=T0 - 100, now=T0)
    for r in (plate, fox):
        assert activity.write_note(folder, r) is None
    every = activity.read_events(folder)
    assert [r["kind"] for r in every] == ["lost", "back", "plate", "fox"]
    assert activity.read_events(folder, kinds=["note"]) == [plate, fox]
    assert activity.read_events(folder, kinds=["fox"]) == [fox]
    assert activity.read_events(folder, kinds=["motion", "lost"]) == every[:2]      # no note among Sara's kinds
    assert activity.read_events(folder, start=T0 - 150, end=T0 - 140) == [fox]       # inside its stretch
    assert activity.read_events(folder, start=T0 - 99) == []


def test_a_note_about_yesterday_written_today_is_found_in_yesterday_s_file(tmp_path):
    folder = _folder_with_events(tmp_path)
    then = T0 - 86400
    rec = note(start=then, now=T0)
    assert activity.write_note(folder, rec) is None
    assert os.path.exists(os.path.join(folder, f"{activity.day_of(then)}.{activity.EVENTS}"))
    assert activity.read_events(folder, start=then - 60, end=then + 60) == [rec]
    late = note(start=T0 - 86400 + 60, end=T0, now=T0)               # a day long: found from its first hour
    assert activity.write_note(folder, late) is None
    assert late in activity.read_events(folder, start=T0 - 86400, end=T0 - 86400 + 600)


def test_a_waiting_reader_is_woken_by_a_note_in_an_older_day_s_file_within_a_second(tmp_path):
    """--wait and --follow (and their HTTP forms) watch every day's file: a note about last week goes into last
    week's file and wakes them as one about now does."""
    folder = _folder_with_events(tmp_path)
    for back_days in (0, 1, 6):
        got, woke = [], []

        def show(cid, rec):
            got.append(rec)
            woke.append(time.monotonic())

        rec = note(start=time.time() - back_days * 86400, now=time.time())
        timer = threading.Timer(0.3, lambda: activity.write_note(folder, rec))
        t0 = time.monotonic()
        timer.start()
        assert cams.tail_events({"gate": folder}, ["note"], 5, show) == 0
        assert got == [rec] and woke[0] - t0 - 0.3 < 1.0, back_days


# ---------------------------------------------------------------- the command line

@pytest.fixture
def ini(tmp_path, monkeypatch):
    monkeypatch.setattr(cams, "read_pids", lambda: {})
    monkeypatch.setenv("SARA_NOTES_PER_S", "100000")
    path = tmp_path / "cameras.ini"
    path.write_text(f"[gate]\nurl = rtsp://192.0.2.1/\nopts = --events-dir {tmp_path / 'events'}\n"
                    f"[yard]\nurl = rtsp://192.0.2.2/\n")
    os.chmod(path, 0o600)
    return str(path)


def run(capsys, ini, *words):
    code = cams.main(["-c", ini, *words])
    return code, [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]


def test_sara_note_writes_into_a_camera_that_does_not_run_and_events_gives_it_back(capsys, ini, tmp_path):
    code, (r,) = run(capsys, ini, "note", "gate", "--kind", "plate", "--by", "detector", "--at", "-10s", "--text",
                     "AB-123-CD", "--region", "0.4,0.5,0.1,0.05", "--data", '{"confidence": 0.94}', "--json")
    assert code == 0 and r["ok"] and api.check_reply("note", r) == []
    assert r["note"]["text"] == "AB-123-CD" and r["note"]["region"] == "0.4,0.5,0.1,0.05"
    code, (found,) = run(capsys, ini, "events", "gate", "--kind", "plate", "--json")
    assert code == 0 and found["events"] == [r["note"]] and found["source"] == "files"
    at = r["note"]["to"]["t"]
    assert run(capsys, ini, "events", "gate", "--from", str(at - 1), "--to", str(at), "--json")[1][0]["events"] \
        == [r["note"]]
    code, (no,) = run(capsys, ini, "note", "yard", "--kind", "cat", "--by", "me", "--json")
    assert code == 1 and no["error"] == "not_recorded" and "--events" in no["message"]


def test_a_note_for_a_person_is_one_line_without_control_characters(capsys, ini):
    code = cams.main(["-c", ini, "note", "gate", "--kind", "fox", "--by", "me", "--text", "red\n\x1b[2Jfox"])
    out = capsys.readouterr().out
    assert code == 0 and out.count("\n") == 1 and "\x1b" not in out and "redfox" in out.replace("[2J", "")
    cams.main(["-c", ini, "events", "gate"])
    out = capsys.readouterr().out
    assert "fox by me" in out and "\x1b" not in out


def test_limit_gives_the_newest_records_and_a_hint_that_gets_the_rest_without_a_gap(capsys, ini, tmp_path):
    now = time.time()
    folder = str(tmp_path / "events" / "gate")
    os.makedirs(folder)
    for i in range(120):
        r = note("count", "test", start=now - 3000 + i * 10, now=now, text=str(i))
        assert activity.write_note(folder, r) is None
    for i in range(3):                                      # three of one moment: never split by a cut
        assert activity.write_note(folder, note("same", "test", start=now - 3000 + 69 * 10, now=now,
                                                text=f"s{i}")) is None
    code, (r,) = run(capsys, ini, "events", "gate", "--json")
    assert code == 0 and api.check_reply("events", r) == []
    assert r["found"] == 123 and len(r["events"]) == 50 and r["events"][-1]["text"] == "119"
    got = list(r["events"])
    while r["hint"]:
        words = r["hint"].split()[1:] + ["--json"]
        assert words[0] == "events"
        code, (r,) = run(capsys, ini, *words)
        got = r["events"] + got
    assert sorted(x["text"] for x in got) == sorted([str(i) for i in range(120)] + ["s0", "s1", "s2"])
    assert len(got) == len({json.dumps(x) for x in got})    # none twice (no stretch reaches over a cut here)
    code, (r,) = run(capsys, ini, "events", "gate", "--limit", "500", "--json")
    assert r["found"] == len(r["events"]) == 123 and r["hint"] is None
    cams.main(["-c", ini, "events", "gate", "--limit", "5"])
    out = capsys.readouterr().out
    assert "118 older records left out (--limit 5): sara events gate --from" in out


# ---------------------------------------------------------------- over HTTP: the owner's decision

@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import api_world
    return api_world.World(tmp_path_factory.mktemp("world"))


def test_over_http_notes_are_refused_unless_the_owner_started_the_server_with_notes(world, monkeypatch):
    monkeypatch.setenv("SARA_NOTES_PER_S", "100000")
    form = [("kind", "plate"), ("by", "detector"), ("text", "AB-123-CD")]
    with world.serving() as server:
        log = []
        server.log = log.append
        got = world.get("/v1/cameras/gate/note", form=form)
        r = json.loads(got["stdout"])
        assert got["status"] == 403 and r["error"] == "forbidden" and "sara serve --notes" in r["message"]
        assert api.check_reply("note", r, http=True) == []
        assert world.get("/v1/cameras/gate/note", form=form, auth=False)["status"] == 401      # the token first
    with world.serving(notes=True) as server:
        log = []
        server.log = log.append
        got = world.get("/v1/cameras/gate/note", form=form + [("data", '{"ü": "\\n"}')])
        r = json.loads(got["stdout"])
        assert got["status"] == 200 and r["note"]["text"] == "AB-123-CD" and r["note"]["data"] == {"ü": "\n"}
        found = json.loads(world.get("/v1/events?camera=gate&kind=plate")["stdout"])
        assert r["note"] in found["events"]
        assert not any("AB-123-CD" in line for line in log) and any("POST /v1/cameras/gate/note" in x for x in log)
        assert world.get("/v1/cameras/gate/note?kind=fox&by=me", form=b"")["status"] == 200      # the query too
        for kw, status in ((dict(), 400),                                                          # a GET
                           (dict(form=b"x" * 20000), 400),
                           (dict(form=b'{"kind": "fox"}', headers={"Content-Type": "application/json"}), 400),
                           (dict(form=[("kind", "motion"), ("by", "me")]), 400),
                           (dict(form=[("kind", "fox"), ("by", "me"), ("o", "/tmp/x")]), 400)):
            got = world.get("/v1/cameras/gate/note", **kw)
            assert got["status"] == status and json.loads(got["stdout"])["error"] == "bad_parameter", kw
        assert world.get("/v1/cameras", form=b"")["status"] == 400                                  # a POST


def test_notes_over_http_beside_the_camera_s_own_writer_keep_every_line_whole(world, monkeypatch, tmp_path):
    """Eight callers POST notes at once while another process writes as the camera's own process does."""
    monkeypatch.setenv("SARA_NOTES_PER_S", "100000")
    import api_world
    folder = os.path.join(world.folder, "events", "Front_gate")
    day = activity.day_of(api_world.NOW)
    before = len(activity.read_lines(os.path.join(folder, f"{day}.{activity.EVENTS}")))
    ctx = multiprocessing.get_context("spawn")
    cam = ctx.Process(target=_writer, args=(folder, "camera", 1500, api_world.NOW))
    errors = []

    def caller(k):
        for i in range(40):
            got = world.get("/v1/cameras/gate/note", form=[("kind", "load"), ("by", f"c{k}"), ("text", str(i)),
                                                            ("data", json.dumps({"pad": "x" * (i * 80)}))])
            if got["status"] != 200:
                errors.append(got["stdout"])

    with world.serving(notes=True):
        cam.start()
        threads = [threading.Thread(target=caller, args=(k,)) for k in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        cam.join(120)
    assert not errors and cam.exitcode == 0
    path = os.path.join(folder, f"{day}.{activity.EVENTS}")
    raw = lines_of(path)
    recs = [json.loads(x) for x in raw[:-1]]
    assert len(recs) == before + 8 * 40 + 1500
    assert sorted((r["by"], r["text"]) for r in recs if r["kind"] == "load") == \
        sorted((f"c{k}", str(i)) for k in range(8) for i in range(40))


def test_an_event_that_ended_is_given_once_whatever_its_begin_s_rounding(tmp_path):
    """A begin record's `t` is rounded to the millisecond and its `from` rounded up: a search matched the end to
    its begin by `t` and gave both when the two roundings differed (found by a model that had the manual alone)."""
    a = activity.Activity(str(tmp_path), clock=lambda: 0.0)
    t = T0 + 0.0004                                        # rounds down, rounds up: the case that failed
    for i in range(600):
        a.video(9000 if i % 20 == 0 else 150, i % 20 == 0, t - 60 + i / 10)
    for i in range(20):
        a.video(3000, False, t + i / 10)
    for i in range(100):
        a.video(150, False, t + 2 + i / 10)
    got = activity.read_events(str(tmp_path))
    assert [(r["kind"], r.get("state")) for r in got] == [("motion", "end")]


def test_notes_alone_are_not_asked_of_a_camera_s_memory(capsys, ini, monkeypatch):
    """A running camera without event files holds no note: `--kind note` gives it nothing, without asking it (a
    camera of an older Sara refused a kind it did not know, and the whole search ended with exit 2)."""
    monkeypatch.setattr(cams, "read_pids", lambda: {"yard": {"pid": 1, "control": "y"}})
    monkeypatch.setattr(cams, "alive", lambda pid: True)
    asked = []

    def control(address, request, timeout=3.0):
        asked.append(request["cmd"])
        if request["cmd"] == "status":
            return {"ok": True, "uptime": 99, "playing": True}
        return {"ok": False, "error": "bad_parameter", "message": "kinds are some of motion, sound, lost, back."}

    monkeypatch.setattr(cams, "control", control)
    code, got = run(capsys, ini, "events", "yard", "--kind", "note", "--json")
    assert code == 0 and got[0]["ok"] and got[0]["events"] == [] and "events" not in asked
