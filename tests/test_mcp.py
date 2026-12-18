"""mcp.py: Sara's reading commands as MCP tools, through `sara mcp` (standard input and output) and `sara serve`'s
/mcp.  A small client speaks both eras of the protocol to both doors, in front of the made-up cameras of
tests/api_world.py: the tools are the table's, their results the commands' --json replies, and the doors behave as
the command line and HTTP do."""
import base64
import io
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from sara import api
from sara import mcp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODERN = "2026-07-28"
TOOLS_CHARS = 12000         # every tool definition together, as a client loads them into every conversation


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import api_world
    return api_world.World(tmp_path_factory.mktemp("world"))


def meta(version=MODERN):
    return {"io.modelcontextprotocol/protocolVersion": version, "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"}}


def request(method, params=None, rid=1, version=MODERN):
    """A request of the modern era (`version`), or of the legacy one (version None: no _meta)."""
    params = dict(params or {})
    if version:
        params["_meta"] = meta(version)
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}


def headers_of(msg, version=MODERN):
    """The headers a client of the modern era sends with a message at /mcp (none of them for the legacy era but
    its version)."""
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if version:
        h["MCP-Protocol-Version"] = version
    if version in mcp.MODERN and "method" in msg:
        h["Mcp-Method"] = msg["method"]
        if msg["method"] == "tools/call":
            h["Mcp-Name"] = msg["params"]["name"]
    return h


def post(world, msg, version=MODERN, headers=None, raw=None):
    """POST a message to the world's /mcp -> (status, the JSON body or None, the reply)."""
    h = headers_of(msg, version) if headers is None else headers
    got = world.get(api.MCP_PATH, form=raw if raw is not None else json.dumps(msg).encode(), method="POST",
                    headers=h)
    body = json.loads(got["body"]) if got["body"].strip() else None
    return got["status"], body, got


def stdio(world, messages, notes=False, local=True, hold=0.0):
    """Messages through mcp.stdio_loop in front of the world, as `sara mcp` reads them -> {id: response} (and the
    lines it wrote, every one a message).  `hold`: seconds the input stays open after the last message (its end
    ends a call that waits)."""
    def lines():
        for m in messages:
            yield json.dumps(m).encode() + b"\n" if not isinstance(m, bytes) else m
        time.sleep(hold)
    out = io.BytesIO()
    with world.patched():
        mcp.stdio_loop(lines(), out, mcp.Door(world.ini, notes=notes, local=local))
    written = [json.loads(x) for x in out.getvalue().splitlines()]
    return {r.get("id"): r for r in written}, written


def call(name, arguments=None, rid=1, version=MODERN):
    return request("tools/call", {"name": name, "arguments": arguments or {}}, rid, version)


def jpeg_size(data):
    """(width, height) of a JPEG from its SOF marker; None for anything that is not one."""
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + length
    return None


# ---------------------------------------------------------------- the tools are the table's

def test_the_tools_are_made_from_the_table_and_stay_small():
    tools = api.tools(notes=True)
    assert [t["name"] for t in tools] == ["sara_cameras", "sara_events", "sara_samples", "sara_look", "sara_note",
                                          "sara_manual"]
    assert [t["name"] for t in api.tools()] == [n["name"] for n in tools if n["name"] != "sara_note"]
    assert len(json.dumps(tools)) < TOOLS_CHARS, len(json.dumps(tools))
    for t in tools[:-1]:
        cmd = t["name"][5:]
        props = t["inputSchema"]["properties"]
        assert list(props) == [p.name for p in api.tool_params(cmd)]
        assert t["inputSchema"]["additionalProperties"] is False and t["inputSchema"]["type"] == "object"
        assert "json" not in props and "o" not in props and "dir" not in props and "follow" not in props
        assert t["description"].startswith(api.COMMANDS[cmd]["summary"]) and f'page "{cmd}"' in t["description"]
        assert t["annotations"]["readOnlyHint"] is (cmd != "note") and t["annotations"]["openWorldHint"] is False
    look = tools[3]["inputSchema"]
    assert look["properties"]["camera"]["type"] == "string" and look["required"] == ["camera"]
    assert look["properties"]["width"]["default"] == api.MCP_WIDTH
    assert tools[1]["inputSchema"]["properties"]["wait"]["maximum"] == api.MCP_WAIT_S
    assert tools[0]["inputSchema"]["properties"]["camera"]["type"] == "array"
    assert tools[-1]["inputSchema"]["properties"]["page"]["enum"] == list(api.REMOTE_PAGES)
    assert "mcp" in api.PAGES and "sara_look" in api.page("mcp") and "`sara api mcp`" in api.core()
    for cmd in api.ORDER:                       # each command a tool, or the manual says why not
        assert api.COMMANDS[cmd]["mcp"] is True or api.COMMANDS[cmd]["mcp"] in api.page("mcp")


def test_a_hint_is_the_tool_call_that_would_work():
    assert api.tool_hint("sara look gate --at 1797062280.0") == 'sara_look {"camera": "gate", "at": "1797062280.0"}'
    assert api.tool_hint("sara events gate --wait 60") == 'sara_events {"camera": ["gate"], "wait": 60}'
    assert api.tool_hint("sara api look") == 'sara_manual {"page": "look"}'
    assert api.tool_hint("sara api") == "sara_manual {}"
    assert api.tool_hint("sara cameras") == "sara_cameras {}"
    for none in ("sara clip gate --from -1m", "sara look gate -o x.jpg", "sara clip ... -o FILE", None, ""):
        assert api.tool_hint(none) is None, none


# ---------------------------------------------------------------- both eras, both doors

def test_both_eras_on_standard_input(world):
    got, written = stdio(world, [
        request("server/discover", rid=1),
        request("tools/list", rid=2),
        request("ping", rid=3),
        request("server/discover", rid=4, version="1900-01-01"),
        {"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {"_meta": {
            "io.modelcontextprotocol/protocolVersion": MODERN}}},              # no clientCapabilities
        {"jsonrpc": "2.0", "id": 6, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "old", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        request("ping", rid=7, version=None),
        request("tools/list", rid=8, version=None),
        request("resources/list", rid=9, version=None),
        b"this is not json\n",
        [request("ping", rid=10, version=None)],
    ])
    d = got[1]["result"]
    assert d["resultType"] == "complete" and d["supportedVersions"][0] == MODERN and "2025-11-25" in d["supportedVersions"]
    assert d["capabilities"] == {"tools": {}} and d["ttlMs"] >= 0 and d["cacheScope"] in ("public", "private")
    assert d["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "sara"
    assert got[2]["result"]["tools"] == api.tools() and got[2]["result"]["resultType"] == "complete"
    assert "ttlMs" in got[2]["result"] and "cacheScope" in got[2]["result"]
    assert got[3]["error"]["code"] == -32601                                  # no ping in 2026-07-28
    assert got[4]["error"]["code"] == -32022 and got[4]["error"]["data"]["requested"] == "1900-01-01"
    assert MODERN in got[4]["error"]["data"]["supported"]
    assert got[5]["error"]["code"] == -32602
    init = got[6]["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["capabilities"] == {"tools": {}}
    assert init["serverInfo"]["name"] == "sara" and "resultType" not in init
    assert got[7]["result"] == {}
    assert got[8]["result"] == {"tools": api.tools()}                         # the legacy shape: no resultType
    assert got[9]["error"]["code"] == -32601
    assert got[None]["error"]["code"] in (-32700, -32600)
    assert [r["error"]["code"] for r in written if r.get("id") is None] == [-32700, -32600]
    assert len(written) == 11                                                 # (the notification: no answer)


@pytest.mark.parametrize("version", mcp.LEGACY)
def test_initialize_answers_each_version_it_speaks_and_its_newest_for_another(world, version):
    got, _ = stdio(world, [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}])
    assert got[1]["result"]["protocolVersion"] == version
    got, _ = stdio(world, [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2024-01-01", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}])
    assert got[1]["result"]["protocolVersion"] == mcp.LEGACY[0]


def test_both_eras_over_http(world):
    with world.serving():
        status, body, _ = post(world, request("server/discover"))
        assert status == 200 and body["result"]["supportedVersions"][0] == MODERN
        status, body, _ = post(world, request("tools/list"))
        assert status == 200 and body["result"]["tools"] == api.tools()
        status, body, _ = post(world, request("tools/list", version="1900-01-01"), version="1900-01-01")
        assert status == 400 and body["error"]["code"] == -32022
        status, body, _ = post(world, request("nothing/here"))
        assert status == 404 and body["error"]["code"] == -32601
        # the headers mirror the body
        msg = call("sara_cameras")
        for name, value in (("MCP-Protocol-Version", "2025-11-25"), ("Mcp-Method", "tools/list"),
                            ("Mcp-Name", "sara_events"), ("Mcp-Name", None)):
            h = headers_of(msg)
            if value is None:
                del h[name]
            else:
                h[name] = value
            status, body, _ = post(world, msg, headers=h)
            assert status == 400 and body["error"]["code"] == -32020, (name, value)
        h = dict(headers_of(msg), **{"Mcp-Name": "=?base64?" + base64.b64encode(b"sara_cameras").decode() + "?="})
        assert post(world, msg, headers=h)[0] == 200
        # the legacy era: initialize, its version in the header afterwards, ping; a missing header is 2025-03-26
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
        status, body, got = post(world, init, version=None)
        assert status == 200 and body["result"]["protocolVersion"] == "2025-11-25"
        assert "Mcp-Session-Id" not in got["headers"]
        note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        status, body, got = post(world, note, version="2025-11-25")
        assert status == 202 and body is None and got["body"] == b""
        assert post(world, request("ping", version=None), version="2025-11-25")[1]["result"] == {}
        status, body, _ = post(world, request("tools/list", version=None), version=None)
        assert status == 200 and body["result"]["tools"] == api.tools()
        status, body, _ = post(world, request("tools/list", version=None), version="2099-01-01")
        assert status == 400 and body["error"]["code"] == -32022
        status, body, _ = post(world, {}, raw=b"{not json")
        assert status == 400 and body["error"]["code"] == -32700


# ---------------------------------------------------------------- every tool against the made-up cameras

def check_result(result, cmd):
    """The result of a command's tool: its reply as structuredContent and as text, each reply what the table
    says."""
    text = [c for c in result["content"] if c["type"] == "text"]
    assert len(text) == 1 and json.loads(text[0]["text"]) == result["structuredContent"]
    s = result["structuredContent"]
    replies = s["replies"] if set(s) == {"replies"} else [s]
    for r in replies:
        if r.get("ok") or cmd != "look":
            assert api.check_reply(cmd, r, http="url" in r) == [], r
    assert result["isError"] == (api.http_status(replies) != 200)
    return replies


@pytest.mark.parametrize("door", ["stdio", "http"])
def test_each_tool_answers_what_its_command_answers(world, door):
    from api_world import at
    calls = {
        1: ("sara_cameras", {}),
        2: ("sara_events", {"camera": ["gate"], "from": at(2, 0), "to": str(at(3, 0))}),     # (a WHEN: either)
        3: ("sara_samples", {"camera": "gate", "from": at(2, 13, 18), "to": at(2, 13, 24)}),
        4: ("sara_look", {"camera": "gate"}),
        5: ("sara_look", {"camera": "gate", "from": -60, "tiles": 4, "width": 640}),
        6: ("sara_note", {"camera": "gate", "kind": "plate", "by": "detector", "at": "-10s", "text": "AB-1",
                          "data": {"confidence": 0.9}}),
        7: ("sara_manual", {}),
        8: ("sara_manual", {"page": "look"}),
        9: ("sara_manual", {"page": "nope"}),
        10: ("sara_look", {"camera": "nobody"}),
        11: ("sara_look", {"camera": "gate", "width": 5}),
        12: ("sara_events", {"camera": ["gate"], "follow": True}),
        13: ("sara_look", {"camera": ["gate", "yard"]}),
        14: ("sara_nothing", {}),
        15: ("sara_cameras", None),
    }
    messages = [call(n, a, rid) for rid, (n, a) in calls.items()]
    messages.append({"jsonrpc": "2.0", "id": 16, "method": "tools/call", "params": {
        "name": "sara_cameras", "arguments": ["gate"], "_meta": meta()}})
    if door == "stdio":
        got, _ = stdio(world, messages, notes=True)
    else:
        got = {}
        with world.serving(notes=True):
            for m in messages:
                got[m["id"]] = post(world, m)[1]
    res = {rid: r.get("result") for rid, r in got.items()}
    assert [r["camera"] for r in check_result(res[1], "cameras")] == ["gate", "yard", "porch", "drive"]
    ev = check_result(res[2], "events")
    assert ev[0]["ok"] and any(e["kind"] == "motion" for e in ev[0]["events"])
    assert check_result(res[3], "samples")[0]["samples"]
    for rid, width in ((4, api.MCP_WIDTH), (5, 640)):
        reply = check_result(res[rid], "look")[0]
        image = res[rid]["content"][0]
        assert image["type"] == "image" and image["mimeType"] == "image/jpeg"
        data = base64.b64decode(image["data"])
        assert jpeg_size(data) == (reply["width"], reply["height"]) and reply["bytes"] == len(data)
        assert reply["width"] <= width and not res[rid]["isError"]
        if door == "stdio":
            assert "url" not in reply and os.path.isfile(reply["path"])
        else:
            assert "path" not in reply and reply["url"].startswith(api.HTTP_FILES)
    assert res[4]["structuredContent"]["width"] == 640           # (the camera's own pixels: never wider)
    assert res[5]["structuredContent"]["columns"] == 2
    note = check_result(res[6], "note")[0]
    assert note["ok"] and note["note"]["text"] == "AB-1" and note["note"]["data"] == {"confidence": 0.9}
    assert res[7]["content"][0]["text"] == api.core(remote=True) and not res[7]["isError"]
    assert res[8]["content"][0]["text"] == api.page("look", remote=True)     # (as the doors serve it)
    assert res[9]["isError"] and res[9]["structuredContent"]["error"] == "not_found"
    assert res[9]["structuredContent"]["hint"].startswith("sara_manual")
    bad = check_result(res[10], "look")[0]
    assert res[10]["isError"] and bad["error"] == "unknown_camera" and bad["hint"] == "sara_cameras {}"
    for rid, word in ((11, "16 to 8192"), (12, "`follow`"), (13, "one camera id")):
        r = res[rid]["structuredContent"]
        r = r["replies"][0] if "replies" in r else r
        assert res[rid]["isError"] and r["error"] == "bad_parameter" and word in r["message"], r
        assert r["hint"].startswith("sara_manual {\"page\": ")
    assert got[14]["error"]["code"] == -32602 and "sara_cameras" in got[14]["error"]["message"]
    assert check_result(res[15], "cameras")
    assert got[16]["error"]["code"] == -32602


def test_a_camera_that_does_not_run_is_connected_to_on_standard_input_and_not_running_over_http(world):
    got, _ = stdio(world, [call("sara_look", {"camera": "porch"})])
    r = got[1]["result"]
    assert not r["isError"] and r["structuredContent"]["source"] == "camera" and r["content"][0]["type"] == "image"
    opened = len(world.opened)
    with world.serving():
        _, body, _ = post(world, call("sara_look", {"camera": "porch"}))
    r = body["result"]
    assert r["isError"] and r["structuredContent"]["error"] == "not_running" and len(r["content"]) == 1
    assert r["structuredContent"]["hint"] == "sara_cameras {}"
    assert len(world.opened) == opened                                    # no connection was made


def test_a_jpeg_too_large_for_a_block_is_not_sent_and_the_reply_says_so(world, monkeypatch):
    monkeypatch.setattr(api, "MCP_IMAGE_BYTES", 100)
    got, _ = stdio(world, [call("sara_look", {"camera": "gate"})])
    r = got[1]["result"]
    assert not r["isError"] and [c["type"] for c in r["content"]] == ["text"]
    assert any("`width`" in n for n in r["structuredContent"]["notes"])


def test_sara_note_is_a_tool_only_where_the_owner_takes_notes(world):
    got, _ = stdio(world, [request("tools/list"), call("sara_note", {"camera": "gate", "kind": "fox", "by": "a"}, 2)])
    assert "sara_note" not in [t["name"] for t in got[1]["result"]["tools"]]
    assert got[2]["error"]["code"] == -32602 and "--notes" in got[2]["error"]["message"]
    with world.serving(notes=False):
        _, body, _ = post(world, request("tools/list"))
        assert "sara_note" not in [t["name"] for t in body["result"]["tools"]]
    with world.serving(notes=True):
        _, body, _ = post(world, request("tools/list"))
        assert "sara_note" in [t["name"] for t in body["result"]["tools"]]


def test_a_wait_over_mcp_is_a_minute_at_most_and_its_timeout_hint_asks_again(world):
    got, _ = stdio(world, [call("sara_events", {"camera": ["gate"], "wait": 61}),
                           call("sara_events", {"camera": ["gate"], "wait": 1}, 2)], hold=3)
    r = got[1]["result"]["structuredContent"]["replies"][0]
    assert r["error"] == "bad_parameter" and "60" in r["message"]
    r = got[2]["result"]
    assert not r["isError"] and r["structuredContent"]["replies"][0]["error"] == "timeout"     # nothing came: an answer
    assert r["structuredContent"]["replies"][0]["hint"] == 'sara_events {"camera": ["gate"], "wait": 1}'


def test_a_slow_call_holds_only_itself_on_standard_input(world):
    """A call that waits does not hold the messages after it: they are answered first, each by its id."""
    got, written = stdio(world, [call("sara_events", {"camera": ["gate"], "wait": 1}, 1), request("tools/list", rid=2)],
                         hold=3)
    assert [r["id"] for r in written] == [2, 1]
    got, written = stdio(world, [call("sara_events", {"camera": ["gate"], "wait": 30}, 1)])
    assert written == []                        # its input ended: the wait ends, unanswered, at once


# ---------------------------------------------------------------- the HTTP door's own

def test_mcp_over_http_has_the_server_s_token_origin_rule_and_methods(world):
    with world.serving() as server:
        msg = request("tools/list")
        got = world.get(api.MCP_PATH, auth=False, form=json.dumps(msg).encode(), method="POST",
                        headers=headers_of(msg))
        assert got["status"] == 401 and got["headers"]["WWW-Authenticate"].startswith("Bearer")
        for method in ("GET", "DELETE"):
            got = world.get(api.MCP_PATH, method=method)
            assert got["status"] == 405 and got["headers"]["Allow"] == "POST", method
        for origin, status in (("http://evil.example:8600", 403), ("null", 403),
                               (f"http://127.0.0.1:{server.server_address[1]}", 200), ("http://localhost:3000", 200)):
            st, body, _ = post(world, msg, headers=dict(headers_of(msg), Origin=origin))
            assert st == status, origin
            if status == 403:
                assert "id" not in body and body["error"]["code"] == -32600
        got = world.get(api.MCP_PATH, form=json.dumps(msg).encode(), method="POST",
                        headers=dict(headers_of(msg), **{"Content-Type": "text/plain"}))
        assert got["status"] == 400
        st, body, got = post(world, {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}})
        assert st == 202 and got["body"] == b""


def test_a_plain_server_answers_mcp_and_its_v1_replies_are_unchanged(world):
    """`sara serve` answers /mcp with no option, and gains that path alone: /v1 answers as before."""
    from sara import serve
    assert "--mcp" not in serve.USAGE and api.MCP_PATH in serve.USAGE
    with world.serving():
        before = world.get("/v1/cameras/gate/samples?from=02:13:20&to=02:13:21")
        assert post(world, request("tools/list"))[0] == 200
        after = world.get("/v1/cameras/gate/samples?from=02:13:20&to=02:13:21")
        assert after["status"] == before["status"] == 200 and after["body"] == before["body"]
        assert world.get("/v1/mcp")["status"] == 404


# ---------------------------------------------------------------- `sara mcp` as a process

def test_sara_mcp_writes_messages_alone_to_standard_output_and_ends_with_its_input(tmp_path):
    """The launcher's `sara mcp` with a cameras file of its own: its standard output is MCP messages and nothing
    else, its log goes to standard error, and when its standard input ends it ends, leaving nothing behind."""
    from api_world import own_runtime
    ini = tmp_path / "cameras.ini"
    ini.write_text("[gate]\nurl = rtsp://192.0.2.1/x\n[yard]\nurl = rtsp://192.0.2.2/x\n")
    os.chmod(ini, 0o600)
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path / "config"), APPDATA=str(tmp_path / "config"),
               XDG_CACHE_HOME=str(tmp_path / "cache"), LOCALAPPDATA=str(tmp_path / "cache"), HOME=str(tmp_path),
               **own_runtime(tmp_path))
    p = subprocess.Popen([sys.executable, "-m", "sara", "-c", str(ini), "mcp"], cwd=str(tmp_path),
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    messages = [request("server/discover"), call("sara_cameras", rid=2), call("sara_events", {"camera": ["yard"]}, 3),
                call("sara_manual", {"page": "mcp"}, 4), request("tools/list", rid=5, version=None)]
    t0 = time.monotonic()
    out, err = p.communicate(b"".join(json.dumps(m).encode() + b"\n" for m in messages), timeout=60)
    assert p.returncode == 0 and time.monotonic() - t0 < 30
    lines = out.decode().splitlines()
    got = {json.loads(x)["id"]: json.loads(x) for x in lines}           # every line one message
    assert sorted(got) == [1, 2, 3, 4, 5] and all(json.loads(x)["jsonrpc"] == "2.0" for x in lines)
    assert [r["camera"] for r in got[2]["result"]["structuredContent"]["replies"]] == ["gate", "yard"]
    assert got[3]["result"]["isError"] and got[3]["result"]["structuredContent"]["replies"][0]["error"] == "not_recorded"
    assert got[4]["result"]["content"][0]["text"] == api.page("mcp", remote=True)
    assert b"sara mcp:" in err and b"tools/call sara_cameras" in err and b"192.0.2" not in out + err
    assert not os.path.exists(os.path.join(str(tmp_path), "config", "sara", "serve-token"))


# The runner of the next test: the launcher's `sara mcp`, with one look at the start, just before the loop reads its
# first message: a child process started now, with standard input inherited, must read nothing (end of file at once).
MCP_RUNNER = """import os, subprocess, sys
sys.path.insert(0, {root!r})
from sara import cams
from sara import mcp
loop = mcp.stdio_loop
def first_a_child(*args, **kw):
    try:
        r = subprocess.run([sys.executable, "-c", "import sys; print(len(sys.stdin.buffer.read()))"],
                           stdout=subprocess.PIPE, timeout=10)
        said = r.stdout.decode().strip()
    except subprocess.TimeoutExpired:
        said = "waited"
    print("a child read: " + said, file=sys.stderr, flush=True)
    return loop(*args, **kw)
mcp.stdio_loop = first_a_child
sys.exit(cams.main(sys.argv[1:]) or 0)
"""


def test_sara_mcp_loads_numpy_and_pyav_on_a_call_s_thread_while_it_waits_on_its_input(tmp_path):
    """A real `sara mcp` whose input stays open: `sara_look` of a camera that does not run imports numpy and PyAV
    on the call's thread while the main thread waits in its read of standard input.  On Windows the load of their
    DLLs hung for good while that read was pending on the pipe, until the messages were read from a copy and
    descriptor 0 became the null device; on every platform a child process of the server reads nothing."""
    import queue
    from api_world import own_runtime
    from test_look_source import _video
    src = _video(tmp_path / "cam.mp4")
    ini = tmp_path / "cameras.ini"
    ini.write_text(f"[cam]\nurl = {src}\nopts = --headless\n")
    os.chmod(ini, 0o600)
    runner = tmp_path / "runner.py"
    runner.write_text(MCP_RUNNER.format(root=ROOT))
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path / "config"), APPDATA=str(tmp_path / "config"),
               XDG_CACHE_HOME=str(tmp_path / "cache"), LOCALAPPDATA=str(tmp_path / "cache"), HOME=str(tmp_path),
               **own_runtime(tmp_path))
    with open(tmp_path / "err.txt", "wb") as err:
        p = subprocess.Popen([sys.executable, str(runner), "-c", str(ini), "mcp"], cwd=str(tmp_path),
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, env=env)
    lines = queue.Queue()

    def read():
        for raw in p.stdout:
            lines.put(raw)
        lines.put(None)
    threading.Thread(target=read, daemon=True).start()

    def fail(why):
        p.kill()
        p.wait()
        pytest.fail(f"{why}; standard error of sara mcp:\n{(tmp_path / 'err.txt').read_text(errors='replace')}")
    try:
        t0 = time.monotonic()                   # the child's look first (so that it cannot take the request)
        while "a child read:" not in (tmp_path / "err.txt").read_text(errors="replace"):
            if p.poll() is not None or time.monotonic() - t0 > 30:
                fail("sara mcp did not come to its loop in 30 s")
            time.sleep(0.05)
        t0 = time.monotonic()
        p.stdin.write(json.dumps(call("sara_look", {"camera": "cam"}, rid=7)).encode() + b"\n")
        p.stdin.flush()
        try:
            raw = lines.get(timeout=60)
        except queue.Empty:
            fail("no answer to sara_look in 60 s")
        if raw is None:
            fail("standard output ended without an answer")
        took = time.monotonic() - t0
        got = json.loads(raw)
        assert got["jsonrpc"] == "2.0" and got["id"] == 7, got
        r = got["result"]
        assert not r["isError"] and r["structuredContent"]["source"] == "camera", r["structuredContent"]
        image = r["content"][0]
        assert image["type"] == "image" and image["mimeType"] == "image/jpeg"
        assert jpeg_size(base64.b64decode(image["data"])) == (320, 240)
        p.stdin.close()
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            fail("sara mcp did not end within 30 s of its input closing")
        rest = []
        while (raw := lines.get(timeout=10)) is not None:
            rest.append(raw)
        assert all(json.loads(x)["jsonrpc"] == "2.0" for x in rest)        # (every line a message)
        assert p.returncode == 0, (tmp_path / "err.txt").read_text(errors="replace")
        text = (tmp_path / "err.txt").read_text(errors="replace")
        assert "a child read: 0" in text, text
        assert took < 60
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    assert not os.path.exists(os.path.join(str(tmp_path), "config", "sara", "serve-token"))


@pytest.mark.parametrize("terminal", [True, False])
def test_at_a_terminal_sara_mcp_says_what_it_is_and_to_an_app_nothing(tmp_path, monkeypatch, terminal):
    """`sara mcp` typed at a terminal says on standard error what it is, how an app is given it and how it ends,
    then serves as always; with a pipe (an app) not a word of it.  Standard output is messages alone either way."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    ini = tmp_path / "cameras.ini"
    ini.write_text("[gate]\nurl = rtsp://192.0.2.1/x\n")
    os.chmod(ini, 0o600)
    (tmp_path / "in").write_bytes(json.dumps(request("tools/list")).encode() + b"\n")
    fin, fout = open(tmp_path / "in", "rb"), open(tmp_path / "out", "wb")
    ferr = open(tmp_path / "err", "w", encoding="utf-8")
    real_isatty = os.isatty
    monkeypatch.setattr(os, "isatty", lambda fd: terminal if fd == fin.fileno() else real_isatty(fd))
    monkeypatch.setattr(sys, "stdin", fin)
    monkeypatch.setattr(sys, "stdout", fout)
    monkeypatch.setattr(sys, "stderr", ferr)
    try:
        code = mcp.main([], str(ini))
    finally:
        for f in (fin, fout, ferr):
            f.close()
    assert code == 0
    err = (tmp_path / "err").read_text(encoding="utf-8")
    lines = (tmp_path / "out").read_bytes().decode().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["id"] == 1                  # the answer, nothing else
    notice = mcp.terminal_notice(mcp.launcher_path())
    if terminal:
        assert err.startswith(notice) and "sara mcp: the tools of" in err[len(notice):]
        assert 4 <= len(notice.splitlines()) <= 7 and "ssh HOST " in notice and "Ctrl-C" in notice and "sara serve" in notice
        assert "claude mcp add sara -- " in notice and json.dumps(mcp.launcher_path()) in notice
        assert os.path.isfile(mcp.launcher_path())                              # (the launcher of this checkout)
    else:
        assert "Ctrl-C" not in err and "claude mcp add" not in err and err.startswith(time.strftime("%Y-"))
