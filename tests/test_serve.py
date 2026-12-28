"""serve.py: `sara serve`, the five commands over HTTP.  A real server on a free port of 127.0.0.1 in front of the
made-up cameras of tests/api_world.py: its replies are the command line's, its examples in the manual are what it
answers, its OpenAPI document is what it takes and answers, and it is safe by default."""
import contextlib
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import textwrap
import threading
import time

import pytest

from sara import api
from sara import serve

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIVE = api.HTTP_COMMANDS            # (screens and place are of the command line alone)
REAL_TIME = time.time               # the world stops the clock; a few waits here need the real one


@pytest.fixture(autouse=True)
def notes_unlimited(monkeypatch):
    """The cases write notes faster than a camera takes them (10 a second): the rate has a test of its own."""
    monkeypatch.setenv("SARA_NOTES_PER_S", "100000")


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import api_world
    return api_world.World(tmp_path_factory.mktemp("world"), extra=True)


def lines(got):
    return [json.loads(x) for x in got["stdout"].splitlines() if x.strip()]


@contextlib.contextmanager
def camera_trouble(world, line):
    """--failed and --busy of test_api's cases: the gate camera fails, or is making a clip."""
    from sara import activity
    gate = world.servers["gate"].core.vid_worker.recent
    saved = gate.look, gate.clip, activity._rate_ok, activity.append_line
    if " --failed" in line:
        gate.look = gate.clip = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the disk caught fire"))
        activity.append_line = lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device"))
    busy = " --busy" in line
    if busy:
        gate._clipping.acquire()
        activity._rate_ok = lambda folder, per_s: False
    try:
        yield line.replace(" --failed", "").replace(" --busy", "")
    finally:
        gate.look, gate.clip, activity._rate_ok, activity.append_line = saved
        if busy:
            gate._clipping.release()


def as_over_http(cmd, reply):
    """A command line's --json reply as sara serve gives it: `url` in place of a file's path, the hint as a
    request."""
    r = dict(reply)
    if r.get("ok") and r.get("path") and cmd in ("look", "clip"):
        r["url"] = api.HTTP_FILES + os.path.basename(r.pop("path"))
    if r.get("hint"):
        r["hint"] = api.http_hint(r["hint"])
    if r.get("ok"):
        r.update({f.name: "*" for f in api.COMMANDS[cmd]["fields"] if f.varies and f.name in r})
    return r


def masked(cmd, replies):
    return [dict(r, **{f.name: "*" for f in api.COMMANDS[cmd]["fields"] if f.varies and f.name in r})
            if r.get("ok") else r for r in replies]


# ---------------------------------------------------------------- the replies are the command line's

def test_every_command_over_http_answers_what_the_command_line_answers(world):
    """Each case of test_api (every success and every error code of every command) asked over HTTP: the body is
    the command line's --json reply, line for line, with `url` beside a file's `path` and the hint as the request
    that would work; every line is what the table says for HTTP; the status is the table's; and no line carries a
    camera's address, password or options."""
    import test_api
    from api_world import SECRET
    asked = 0
    with world.serving(notes=True):
        for cmd in FIVE:
            if cmd == "stream":
                continue                            # its body is the video: its own tests at the end
            for case in test_api.SUCCESS_CASES[cmd] + test_api.ERROR_CASES[cmd]:
                with camera_trouble(world, case) as line:
                    words = line.split()[1:]
                    request = api.http_request(cmd, words)
                    if request is None:             # several cameras, or none, for a one-camera path
                        continue
                    cli = [json.loads(x) for x in world.run(line + " --json")["stdout"].splitlines()]
                    opened = world.opened[-1] if world.opened else None
                    method, _, path = request.partition(" ")
                    got = world.get(path, form=b"" if method == "POST" else None)
                asked += 1
                body = lines(got)
                values, bad = api.parse_cli(cmd, words)
                if cmd == "keep" and not bad and serve.sets_rule(values):
                    # a rule is set on the computer itself: over HTTP the same request is refused, and deletes nothing
                    assert got["status"] == 403 and [r["error"] for r in body] == ["forbidden"], request
                    assert body[0]["hint"].startswith("GET /v1/keep?"), body
                    assert ("dry=1" in body[0]["hint"]) == (not values.get("none")), body   # (a read for --none)
                    assert api.check_reply(cmd, body[0], http=True) == []
                    continue
                if cmd == "look" and cli[0].get("source") == "camera":
                    # a camera that does not run: the command line connects to it, a token gets no connection
                    assert [r["error"] for r in body] == ["not_running"] and got["status"] == 409, request
                    assert "sara look porch" in body[0]["message"] and body[0]["hint"] == "GET /v1/cameras", body
                    assert not world.opened or world.opened[-1] is opened, request      # no connection was made
                    continue
                if cmd == "look" and cli[0].get("hint") == "sara look porch":
                    # a moment of a camera that does not run: the command line's hint is a still of now, which HTTP
                    # does not give; there the hint stays the list of cameras
                    assert [(r["error"], r["hint"]) for r in body] == [("not_running", "GET /v1/cameras")], body
                    assert body[0]["message"] == "porch is not running (its owner starts it).", body
                    continue
                assert masked(cmd, body) == [as_over_http(cmd, r) for r in cli], request
                for r in body:
                    assert api.check_reply(cmd, r, searched=" --wait" not in line, http=True) == [], (request, r)
                assert got["status"] == api.http_status(body), request
                assert got["type"] == serve.NDJSON
                text = got["stdout"]
                assert SECRET not in text and "192.0.2." not in text and "rtsp" not in text and "rtmp" not in text
    assert asked >= 30


def test_options_of_the_command_line_alone_are_refused_over_http(world):
    """-o and --dir would let a caller name a place on the server's disk: the table keeps them to the command
    line, and the server refuses them as it refuses an option no command has."""
    with world.serving():
        for path in ("/v1/cameras/gate/look?o=/tmp/x.jpg", "/v1/cameras/gate/look?dir=/tmp",
                     "/v1/cameras/gate/clip?from=-10s&o=/tmp/x.mp4", "/v1/cameras/gate/clip?from=-10s&dir=/etc",
                     "/v1/cameras?json=1", "/v1/cameras/gate/look?fast=1", "/v1/cameras/gate/look?camera=yard",
                     "/v1/cameras/gate/look?width=wide", "/v1/events?%zz"):
            got = world.get(path)
            r = lines(got)[0]
            assert got["status"] == 400 and r["error"] == "bad_parameter", path
            assert r["hint"] == "GET /v1/manual/" + path.split("?")[0].split("/")[-1], path     # the page


def test_the_commands_of_the_command_line_alone_are_no_requests(world):
    """`sara screens` and `sara place` arrange the windows of the computer that shows them: the server has no path
    for them (404 as any path it does not know), its table names none, and neither are MCP tools."""
    with world.serving():
        for path in ("/v1/screens", "/v1/place", "/v1/cameras/gate/place", "/v1/place?geometry=0,0,640,360"):
            got = world.get(path)
            assert got["status"] == 404 and lines(got)[0]["error"] == "not_found", path
        served = {"table": world.get("/v1")["stdout"], "core": world.get("/v1/manual")["stdout"],
                  "all": world.get("/v1/manual?all=1")["stdout"], "mcp": world.get("/v1/manual/mcp")["stdout"],
                  "openapi": world.get("/v1/openapi.json")["stdout"]}
        for page in ("place", "screens"):
            got = world.get(f"/v1/manual/{page}")
            assert got["status"] == 404 and lines(got)[0]["error"] == "not_found"
            assert page not in lines(got)[0]["message"].split("its pages are")[1]   # (a door's pages)
    # what the server serves is the manual and the table without the commands of the command line alone
    assert json.loads(served["table"]) == api.table(remote=True)
    assert served["core"] == api.core(remote=True) and served["all"] == api.manual(remote=True)
    assert served["mcp"] == api.page("mcp", remote=True)
    for text in served.values():
        assert "sara place" not in text and "sara screens" not in text and "no_window" not in text
    assert not {"sara_place", "sara_screens"} & {t["name"] for t in api.tools(notes=True)}
    assert api.http_request("place", ["kitchen", "--grid", "2x2"]) is None
    assert api.http_hint("sara place kitchen --geometry 0,0,640,360") is None
    assert api.tool_hint("sara place kitchen") is None and api.tool_hint("sara screens") is None
    for cmd in ("screens", "place"):
        assert f"`sara {cmd}`" not in api.http_text() and api.COMMANDS[cmd]["mcp"] in api.mcp_text()
        assert api.COMMANDS[cmd]["mcp"] not in api.mcp_text(remote=True)


# ---------------------------------------------------------------- the manual's examples are real

def test_every_http_example_in_the_manual_is_what_the_server_answers(tmp_path):
    """The examples of the manual's "Over HTTP" run again against a real server on a free port, on the fixed
    clock, in their order: the same status, the same type, the same body (`ms` and an encoder's bytes aside)."""
    import api_world
    tz = os.environ.get("TZ")
    if not api_world.utc():
        pytest.skip("the time zone cannot be set here")
    try:
        w = api_world.World(tmp_path)
        with w.serving(notes=True):
            for ex in api.HTTP_EXAMPLES:
                path, _, how = ex[:3]
                stored = api.EXAMPLES.get(api.http_example_key(ex))
                assert stored is not None, f"no output for {api.http_example_key(ex)}: run python docs/gen_api.py " \
                                           f"--examples"
                got = w.example(path, how, *ex[3:])
                assert (got["status"], got["type"]) == (stored["status"], stored["type"]), path
                cmd = next((c for c in FIVE if path.split("?")[0].endswith(api.COMMANDS[c]["http"][1].split("/")[-1])),
                           None)
                if cmd:
                    assert masked(cmd, lines(got)) == masked(cmd, lines(stored)), path
                else:
                    assert got["stdout"] == stored["stdout"], path
                if how.startswith("-o"):
                    magic = b"\x1a\x45\xdf\xa3" if got["type"] == "video/x-matroska" else b"\xff\xd8\xff"
                    assert w.get(path)["body"][:len(magic)] == magic           # a JPEG, a Matroska stream
    finally:
        if tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = tz
        time.tzset()


def test_the_manual_table_and_openapi_document_are_served(world):
    with world.serving():
        got = world.get("/v1/manual")
        assert got["status"] == 200 and got["type"].startswith("text/markdown")
        assert got["body"].decode() == api.core(remote=True)                  # (as a door serves it)
        assert world.get("/v1/manual?all=1")["body"].decode() == api.manual(remote=True)
        for p in api.REMOTE_PAGES:
            got = world.get(f"/v1/manual/{p}")
            assert got["status"] == 200 and got["body"].decode() == api.page(p, remote=True), p
        got = world.get("/v1/manual/evnets")           # no such page: its pages listed, the nearest asked for
        r = lines(got)[0]
        assert got["status"] == 404 and r["error"] == "not_found" and r["hint"] == "GET /v1/manual/events"
        assert all(p in r["message"] for p in api.REMOTE_PAGES)
        got = world.get("/v1/manual?everything=1")
        assert got["status"] == 400 and lines(got)[0]["hint"] == "GET /v1/manual?all=1"
        assert json.loads(world.get("/v1")["body"]) == json.loads(json.dumps(api.table(remote=True)))
        assert json.loads(world.get("/v1/openapi.json")["body"]) == json.loads(json.dumps(api.openapi()))
        got = world.get("/v1/cameras/gate")
        assert got["status"] == 404 and lines(got)[0]["error"] == "not_found"


# ---------------------------------------------------------------- the OpenAPI document is what the server does

def _valid(value, schema, doc, where="body"):
    """A small check of a value against the subset of JSON Schema api.openapi() writes -> problems."""
    if "$ref" in schema:
        schema = doc["components"]["schemas"][schema["$ref"].split("/")[-1]]
    if "anyOf" in schema:
        if not any(not _valid(value, s, doc, where) for s in schema["anyOf"]):
            return [f"{where}: none of anyOf"]
        return []
    types = schema.get("type")
    types = types if isinstance(types, list) else [types]
    kind = {dict: "object", list: "array", str: "string", bool: "boolean", type(None): "null"}.get(type(value))
    if isinstance(value, int) and not isinstance(value, bool):
        kind = "integer"
    elif isinstance(value, float):
        kind = "number"
    if None not in types and kind not in types and not (kind == "integer" and "number" in types):
        return [f"{where} is {kind}, not {types}"]
    problems = []
    if kind == "object":
        problems += [f"{where}.{k} is missing" for k in schema.get("required", []) if k not in value]
        for k, v in value.items():
            if k in schema.get("properties", {}):
                problems += _valid(v, schema["properties"][k], doc, f"{where}.{k}")
    if kind == "array" and "items" in schema:
        for i, v in enumerate(value):
            problems += _valid(v, schema["items"], doc, f"{where}[{i}]")
    return problems


CONTEXT = {"keep": {"yes": "days=30"},
           "clip": {"from": "from=-20s", "width": "from=-20s&as=keys", "speed": "from=-20s&as=keys",
                    "fps": "from=-20s&as=video", "to": "from=-30m"},
           "look": {"to": "from=-30m", "tiles": "from=-60s"},
           "events": {"to": "from=-30m"}, "samples": {"to": "from=-30m"}, "note": {"to": "from=-30m"}}
NEEDED = {"note": "kind=fox&by=walker"}     # what a request of the command needs whatever else it asks


def _ask(world, path, query, timeout=30, method="get"):
    return world.get(path + ("?" + query if query else ""), timeout=timeout,
                     form=b"" if method == "post" else None)


def _pair(name, value):
    from urllib.parse import quote
    return f"{name}={quote(str(value), safe=':,-')}"


def test_the_openapi_document_is_what_the_server_takes_and_answers(world):
    """Walked from the document: every path it names is answered; every query parameter is taken with each value
    its schema names (example, default, minimum, maximum, every choice) and refused beyond its range or choices
    (400, bad_parameter), an unknown one too; every status that comes is one of the responses the document lists
    for that path, and every line validates against the schema of that response."""
    doc = api.openapi()
    statuses = set()
    with world.serving(notes=True):
        look = lines(world.get("/v1/cameras/gate/look"))[0]
        for path, ops in doc["paths"].items():
            (method, op), = ops.items()
            real = path.replace("{camera}", "gate").replace("{name}", look["url"].rsplit("/", 1)[1])
            cmd = op["operationId"] if op["operationId"] in FIVE else None

            def check(got, why):
                status = str(got["status"])
                statuses.add(status)
                assert status in op["responses"], (why, status, got["stdout"][:300])
                content = op["responses"][status]["content"]
                kind = got["type"].split(";")[0]
                assert kind in content, (why, kind)
                schema = content[kind].get("schema")
                if schema:
                    for r in lines(got):
                        assert _valid(r, schema, doc) == [], (why, r)
                        if cmd:
                            assert api.check_reply(cmd, r, http=True) == [], (why, r)

            if cmd is None:
                check(world.get(real), path)
                continue
            need = NEEDED.get(cmd, "")
            base = "&".join(x for x in (need, CONTEXT.get(cmd, {}).get("from", "")) if x)
            check(_ask(world, real, base, method=method), path)
            if method == "post":                    # the same as a form in the body
                body = op["requestBody"]["content"]["application/x-www-form-urlencoded"]["schema"]
                form = [(k, v["examples"][0]) for k, v in body["properties"].items() if k in body["required"]]
                got = world.get(real, form=form)
                check(got, (path, form))
                assert got["status"] == 200, got["stdout"]
            for p in op["parameters"]:
                if p["in"] != "query":
                    continue
                name, sch = p["name"], p["schema"]
                ctx = "" if name == "from" else CONTEXT.get(cmd, {}).get(name, CONTEXT.get(cmd, {}).get("from", ""))
                ctx = "&".join(x for x in (need, ctx) if x)
                if name == "follow":
                    continue                        # streams until the caller leaves: its own test below
                if sch.get("type") == "array":
                    values = sch["items"]["examples"]
                elif name == "wait":
                    values = [sch["minimum"]]
                else:
                    values = list(sch.get("examples", [])) + list(sch.get("enum", []))
                    values += [sch[k] for k in ("default", "minimum", "maximum") if k in sch]
                    if sch.get("type") == "boolean":
                        values.append("true")
                assert values, (path, name)
                for v in values:
                    q = "&".join(x for x in (ctx, _pair(name, v)) if x)
                    got = _ask(world, real, q, method=method)
                    check(got, (path, q))
                    assert all(r.get("error") != "bad_parameter" for r in lines(got)), (path, q, got["stdout"])
                wrong = [f"{name}={sch['maximum'] * 10 + 1}"] if "maximum" in sch else []
                wrong += [f"{name}=nothing-of-it"] if "enum" in sch or name in ("from", "at", "zoom", "kind") else []
                for w in wrong:
                    got = _ask(world, real, "&".join(x for x in (ctx, w) if x), method=method)
                    check(got, (path, w))
                    assert got["status"] == 400 and lines(got)[0]["error"] == "bad_parameter", (path, w)
            got = _ask(world, real, "&".join(x for x in (base, "nothing=1") if x), method=method)
            check(got, (path, "nothing=1"))
            assert got["status"] == 400
    assert {"200", "400", "404"} <= statuses


# ---------------------------------------------------------------- safe by default

def test_keep_only_reads_over_http_and_the_server_enforces_rules_of_cameras_that_do_not_run(world, tmp_path):
    """A request that would set a rule (days, gb, none, yes) is `forbidden` and changes nothing; `dry=1` reads what
    it would delete.  The server's hourly run (serve.keep_rules) enforces a rule of a camera that does not run."""
    from sara import keep
    drive = os.path.join(world.folder, "videos", "drive")
    with world.serving():                       # (the world's clock and its own settings folder, while it serves)
        before, rules = sorted(os.listdir(drive)), keep.read_rules()
        for q in ("camera=drive&days=1", "camera=drive&gb=1", "camera=drive&none=1", "camera=drive&days=1&yes=1",
                  "days=1&yes=true"):
            got = world.get("/v1/keep?" + q)
            assert got["status"] == 403 and lines(got)[0]["error"] == "forbidden", q
        got = world.get("/v1/keep?camera=drive&days=1&dry=1")
        r = lines(got)[0]
        assert got["status"] == 200 and r["step"] == "dry" and r["recordings_deleted"]["files"] > 0
        assert sorted(os.listdir(drive)) == before and keep.read_rules() == rules
        # the hourly run itself, as sara serve starts it, every 50 ms here
        keep.write_rules(world.ini, {"drive": {"days": 30, "gb": None}})
        server = type("S", (), {"stopping": threading.Event()})()
        th = threading.Thread(target=serve.keep_rules, args=(server, world.ini, 0.05), daemon=True)
        th.start()
        deadline = REAL_TIME() + 10
        while len(os.listdir(drive)) > 30 and REAL_TIME() < deadline:
            threading.Event().wait(0.05)
        server.stopping.set()
        th.join(5)
        keep.write_rules(world.ini, {"drive": None})
    assert len(os.listdir(drive)) == 30                             # the 30 days before its newest file


def test_a_request_without_the_server_s_token_is_refused_and_the_token_is_never_logged(world, tmp_path):
    from api_world import TOKEN
    log = []
    with world.serving() as server:
        server.log = log.append
        for path, auth, token in (("/v1/cameras", False, None), ("/v1/cameras", True, "x" * 40),
                                  ("/v1/manual", True, TOKEN[:-1]), ("/v1/files/x.jpg", True, TOKEN + "x"),
                                  (f"/v1/cameras?token={TOKEN}", False, None)):
            got = world.get(path, auth=auth, token=token)
            r = lines(got)[0]
            assert got["status"] == 401 and r["error"] == "unauthorized", path
            assert got["headers"]["WWW-Authenticate"].startswith("Bearer")
        req = __import__("urllib.request").request.Request(world.address + "/v1/cameras",
                                                            headers={"Authorization": f"Basic {TOKEN}"})
        with pytest.raises(__import__("urllib.error").error.HTTPError):
            __import__("urllib.request").request.urlopen(req, timeout=10)
        assert world.get("/v1/cameras")["status"] == 200
    assert log and not any(TOKEN in line for line in log)
    assert any("***" in line for line in log)
    assert server.token_ok(TOKEN) and not server.token_ok("") and not server.token_ok(TOKEN * 2)


def test_files_are_served_by_the_names_the_server_handed_out_alone(world):
    """No path from the caller reaches the file system: a name the server never gave, one with the folders of a
    path in it, a still Sara wrote for the command line, and a handed-out file that Sara removed are not found."""
    with world.serving() as server:
        r = lines(world.get("/v1/cameras/gate/look?width=320"))[0]
        name = r["url"].rsplit("/", 1)[1]
        assert world.get(r["url"])["body"][:3] == b"\xff\xd8\xff"
        assert world.get(r["url"])["type"] == "image/jpeg"
        clip = lines(world.get("/v1/cameras/gate/clip?from=-10s&as=keys"))[0]
        got = world.get(clip["url"])
        assert got["type"] == "video/mp4" and len(got["body"]) == clip["bytes"]
        cli = world.run("look yard --json")
        other = os.path.basename(json.loads(cli["stdout"])["path"])
        for bad in (other, "..%2F..%2Fcameras.ini", "%2Fetc%2Fpasswd", "..", "cameras.ini", name + ".part",
                    name.replace("gate", "yard")):
            got = world.get("/v1/files/" + bad)
            assert got["status"] == 404 and lines(got)[0]["error"] == "not_found", bad
        assert world.get("/v1/files/a/b")["status"] == 404
        with contextlib.suppress(FileNotFoundError):       # (the world's clock is hours ahead: Sara may have)
            os.remove(server.files[name])
        assert world.get(r["url"])["status"] == 404


def test_the_server_listens_on_this_computer_alone_unless_told_and_warns_beyond_it(tmp_path):
    """Started as the owner starts it: bound to 127.0.0.1, the token made in a file only this user reads, its path
    printed and the token not; a second start reads the same token.  Beyond the loopback without a certificate it
    says plainly that token and pictures cross the network unencrypted."""
    ini = tmp_path / "cameras.ini"
    ini.write_text("[gate]\nurl = rtsp://192.0.2.1/\n")
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path / "cfg"), APPDATA=str(tmp_path / "cfg"))
    tokens = []
    for _ in range(2):
        p = subprocess.Popen([sys.executable, "-m", "sara", "-c", str(ini), "serve", "--port", "0"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, cwd=str(tmp_path))
        try:
            out = [p.stdout.readline() for _ in range(3)]
        finally:
            p.terminate()
            p.wait(10)
        path = tmp_path / "cfg" / "sara" / serve.TOKEN_FILE
        token = path.read_text().strip()
        tokens.append(token)
        assert "http://127.0.0.1:" in out[0] and str(path) in out[1] and token not in "".join(out)
        if os.name != "nt":
            assert path.stat().st_mode & 0o777 == 0o600
    assert tokens[0] == tokens[1] and len(tokens[0]) >= 32
    assert serve.is_loopback("127.0.0.1") and serve.is_loopback("::1") and serve.is_loopback("localhost")
    assert not serve.is_loopback("0.0.0.0") and not serve.is_loopback("192.0.2.5") and not serve.is_loopback("")
    assert "unencrypted" in serve.network_note("0.0.0.0", None)
    assert "unencrypted" not in serve.network_note("0.0.0.0", object()) and serve.network_note("127.0.0.1", None) is None
    assert serve.main(["--port", "99999"], str(ini)) == 2 and serve.main(["--cert", "x"], str(ini)) == 2
    assert serve.main(["--fast"], str(ini)) == 2


def test_https_with_the_owner_s_certificate(world, tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("no openssl to make a test certificate")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    r = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj",
                        "/CN=127.0.0.1", "-keyout", str(key), "-out", str(cert)], capture_output=True)
    if r.returncode:
        pytest.skip("openssl could not make a test certificate")
    ctx = ssl.create_default_context(cafile=str(cert))
    ctx.check_hostname = False
    with world.serving(tls=serve.tls_context(str(cert), str(key))):
        got = world.get("/v1/cameras", context=ctx)
        assert got["status"] == 200 and lines(got)[0]["camera"] == "gate"
        host, port = world.address.rsplit("/", 1)[1].split(":")
        with socket.create_connection((host, int(port)), timeout=5) as s:       # plain HTTP to the TLS port
            s.sendall(b"GET /v1 HTTP/1.0\r\n\r\n")
            with contextlib.suppress(OSError):
                assert b"200" not in s.recv(100)
        assert world.get("/v1/cameras", context=ctx)["status"] == 200        # and the server goes on


# ---------------------------------------------------------------- a slow request blocks its own thread alone

def test_a_slow_still_holds_its_own_request_and_the_others_go_on(world):
    gate = world.servers["gate"].core.vid_worker.recent
    saved = gate.look

    def slow(*a, **k):
        time.sleep(2.0)
        return saved(*a, **k)

    gate.look = slow
    try:
        with world.serving():
            box = []
            th = threading.Thread(target=lambda: box.append(world.get("/v1/cameras/gate/look")))
            t0 = REAL_TIME()
            th.start()
            time.sleep(0.2)
            for path in ("/v1/cameras", "/v1/events?camera=gate&from=02:00", "/v1/cameras/yard/look"):
                t1 = REAL_TIME()
                assert world.get(path)["status"] == 200
                assert REAL_TIME() - t1 < 1.0, path
            th.join(10)
            assert box[0]["status"] == 200 and REAL_TIME() - t0 >= 2.0
    finally:
        gate.look = saved


def _open(world, path):
    host, port = world.address.rsplit("/", 1)[1].split(":")
    c = http.client.HTTPConnection(host, int(port), timeout=10)
    from api_world import TOKEN
    c.request("GET", path, headers={"Authorization": f"Bearer {TOKEN}"})
    return c


def _free_slots(server):
    return server.slots._value


def test_requests_beyond_the_limit_are_told_busy_and_a_caller_that_leaves_frees_its_place(world):
    with world.serving() as server:
        server.slots = threading.BoundedSemaphore(1)
        held = _open(world, "/v1/events?camera=gate&wait=30")
        deadline = REAL_TIME() + 5
        while _free_slots(server) and REAL_TIME() < deadline:
            time.sleep(0.02)
        got = world.get("/v1/cameras")
        assert got["status"] == 429 and lines(got)[0]["error"] == "busy"
        held.close()                                    # the caller leaves the held request
        deadline = REAL_TIME() + 5
        while not _free_slots(server) and REAL_TIME() < deadline:
            time.sleep(0.02)
        assert world.get("/v1/cameras")["status"] == 200


def test_follow_sends_each_new_record_as_a_line_until_the_caller_leaves(world):
    from sara import activity
    folder = os.path.join(world.folder, "events", "Front_gate")
    with world.serving() as server:
        c = _open(world, "/v1/events?camera=gate&follow=1")
        r = c.getresponse()
        assert r.status == 200 and r.getheader("Content-Type") == serve.NDJSON
        t = REAL_TIME()
        rec = {"kind": "lost", "t": t, "time": api.stamp(t), "reason": "the stream ended"}
        with open(os.path.join(folder, f"{activity.day_of(t)}.{activity.EVENTS}"), "a") as f:
            f.write(json.dumps(rec) + "\n")
        line = json.loads(r.readline())
        assert line == {"ok": True, "camera": "gate", "events": [rec]}
        assert api.check_reply("events", line, searched=False, http=True) == []
        r.close()
        c.close()
        deadline = REAL_TIME() + 5
        while _free_slots(server) < api.HTTP_AT_ONCE and REAL_TIME() < deadline:
            time.sleep(0.02)
        assert _free_slots(server) == api.HTTP_AT_ONCE


def test_the_server_imports_neither_qt_nor_pyav(tmp_path):
    """A server that holds a decoder or Qt for nothing would hold their memory: it asks the camera processes."""
    ini = tmp_path / "cameras.ini"
    ini.write_text("[gate]\nurl = rtsp://192.0.2.1/\n")
    script = textwrap.dedent(f"""
        import sys, threading, urllib.request
        sys.path.insert(0, {ROOT!r})
        from sara import serve
        s = serve.Server(("127.0.0.1", 0), {str(ini)!r}, "t" * 32)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        for p in ("/v1/cameras", "/v1/events", "/v1/cameras/gate/look", "/v1/manual", "/v1/openapi.json"):
            try:
                urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{{s.server_address[1]}}" + p,
                                       headers={{"Authorization": "Bearer " + "t" * 32}}), timeout=10).read()
            except urllib.error.HTTPError:
                pass
        s.stop()
        print("HEAVY", [m for m in ("PySide6", "av", "numpy") if m in sys.modules], file=sys.stderr)
    """)
    from api_world import own_runtime
    env = dict(os.environ, XDG_CACHE_HOME=str(tmp_path / "cache"), LOCALAPPDATA=str(tmp_path / "cache"),
               HOME=str(tmp_path), **own_runtime(tmp_path))                   # (a Mac's clips: ~/Library/Caches)
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert "HEAVY []" in r.stderr, r.stderr[-2000:]


# ---------------------------------------------------------------- `stream` over HTTP: its ends

def _stream_request(world, read_body=True):
    """GET the gate's stream with a raw HTTP/1.1 connection -> (socket, file, status line, headers)."""
    host, port = world.address.split("//")[1].split(":")
    s = socket.create_connection((host, int(port)), timeout=20)
    s.sendall(f"GET {api.HTTP_PREFIX}/cameras/gate/stream HTTP/1.1\r\nHost: x\r\n"
              f"Authorization: Bearer {world_token()}\r\n\r\n".encode())
    f = s.makefile("rb")
    status = f.readline().decode()
    headers = {}
    while True:
        line = f.readline().decode().strip()
        if not line:
            break
        k, _, v = line.partition(":")
        headers[k.strip().lower()] = v.strip()
    return s, f, status, headers


def world_token():
    import api_world
    return api_world.TOKEN


def _chunks(f):
    """The chunked body -> (bytes, trailer lines as a dict)."""
    body, trailer = b"", {}
    while True:
        n = int(f.readline().split(b";")[0], 16)
        if n == 0:
            break
        body += f.read(n)
        f.readline()
    while True:
        line = f.readline().decode().strip()
        if not line:
            break
        k, _, v = line.partition(":")
        trailer[k.strip().lower()] = v.strip()
    return body, trailer


def test_a_stream_over_http_has_its_first_line_in_a_header_and_its_last_in_the_trailer(world, capfd):
    with world.serving():
        s, f, status, headers = _stream_request(world)
        body, trailer = _chunks(f)
        s.close()
    assert status.split()[1] == "200" and headers["content-type"] == "video/x-matroska"
    first, last = json.loads(headers["x-sara-reply"]), json.loads(trailer["x-sara-end"])
    assert api.check_reply("stream", first, http=True) == [] and api.check_reply("stream", last, http=True) == []
    assert last["ended"] == "stopped" and last["pictures"] > 0 and body[:4] == b"\x1a\x45\xdf\xa3"
    assert "Traceback" not in capfd.readouterr().err


def test_a_caller_that_leaves_a_stream_over_http_leaves_no_trace_in_the_server_s_log(world, capfd):
    """It closes its connection mid-stream: the server logs no error (no traceback, no line), the camera forgets the
    reader, and the server answers the next request."""
    from sara import relay
    gate = world.servers["gate"].core.vid_worker.recent
    world.stop_streams = False                  # (the stream stays open: the world's camera sends nothing new)
    logged = []
    try:
        with world.serving() as server:
            server.log = logged.append
            s, f, status, headers = _stream_request(world)
            assert status.split()[1] == "200"
            f.read(1000)
            s.shutdown(socket.SHUT_RDWR)
            s.close()
            gate.relay.end_all("stopped", relay.STOPPED, wait=0)     # its end: written to a caller that is gone
            deadline = REAL_TIME() + 10
            while (gate.relay.count() or server.streams) and REAL_TIME() < deadline:
                time.sleep(0.02)
            assert gate.relay.count() == 0 and server.streams == 0
            assert world.get(f"{api.HTTP_PREFIX}/cameras")["status"] == 200
    finally:
        world.stop_streams = True
    assert all(re.fullmatch(r"127\.0\.0\.1  GET \S+  200  \d+ ms", x) for x in logged), logged   # (its access lines)
    assert "Traceback" not in capfd.readouterr().err


def test_a_server_stopped_while_a_stream_runs_ends_it_with_its_trailer(world, capfd):
    """`sara serve` stops (Ctrl-C, SIGTERM) while a caller reads a stream: the stream ends with its trailer,
    `closed`, and the server's log has no traceback."""
    world.stop_streams = False
    try:
        with world.serving() as server:
            s, f, status, headers = _stream_request(world)
            assert status.split()[1] == "200"
            got = {}
            th = threading.Thread(target=lambda: got.update(zip(("body", "trailer"), _chunks(f))), daemon=True)
            th.start()
            time.sleep(0.3)
            server.stopping.set()
            th.join(10)
            s.close()
    finally:
        world.stop_streams = True
    last = json.loads(got["trailer"]["x-sara-end"])
    assert last["ended"] == "closed" and last["message"] == "sara serve was stopped"
    assert api.check_reply("stream", last, http=True) == [] and got["body"][:4] == b"\x1a\x45\xdf\xa3"
    assert "Traceback" not in capfd.readouterr().err


def test_many_callers_at_once_wait_their_turn(world):
    """A server that is busy for a moment lets its callers wait; with Python's five places a Mac reset the others
    (a 2012 iMac whose processor was full), and Linux let them time out."""
    with world.patched():
        server = serve.Server(("127.0.0.1", 0), world.ini, "t" * 32)       # it listens and takes nobody yet
    callers = []
    try:
        for _ in range(40):
            callers.append(socket.create_connection(server.server_address, timeout=2))
    finally:
        for c in callers:
            c.close()
        server.server_close()
    assert len(callers) == 40
