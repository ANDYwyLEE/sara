"""`sara mcp` and `sara serve`'s /mcp: Sara's reading commands as the tools of an MCP server (Model Context Protocol),
for an AI app that has neither a shell nor an HTTP tool of its own.  The standard library alone.

Two doors, one protocol: `sara mcp` speaks newline-delimited JSON-RPC on standard input and output (an app on this
computer starts it as its own process; nothing but messages on standard output, log lines on standard error; it
ends when standard input ends), and `sara serve` answers the same at POST /mcp (serve.py: its token, one
application/json object a request, never an event stream).  Both eras of the protocol are spoken: a request whose
`_meta` names its version (2026-07-28: stateless, `server/discover`) is answered by itself, and `initialize` begins
the handshake of the versions before (2025-11-25 back to 2024-11-05).  Tools alone: no resources, prompts, sessions,
sampling or logging.

Nothing about a command is written here: the tools are api.tools() (the table), their arguments are read by
api.parse (the table's rules, as a command line's and a query's are), the command is run by cams.answer, and a
tool's result is the command's --json reply.  On standard input the commands behave as on the command line (a file
is a `path`; a still of now of a camera that does not run connects to it), at /mcp as over HTTP (a `url`;
`not_running`).  A failure of a command is a tool result with isError, its hint the tool call that would work;
but a wait in which nothing came (`sara_events` with `wait`, its `timeout` reply) is an answer, not a failure: no
isError."""
import base64
import json
import os
import sys
import threading
import time

from . import api

MODERN = ("2026-07-28",)                                        # versions with the version in every request's _meta
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # versions that begin with `initialize`
SUPPORTED = MODERN + LEGACY
NO_HEADER = "2025-03-26"        # an HTTP request without MCP-Protocol-Version is of this version (2025-11-25 transport)
TTL_MS = 3_600_000              # how long a client may keep the tool list (it changes with Sara's version alone)
DRAIN_S = 5.0                   # standard input ended: calls still running get this long to answer
BODY_BYTES = 65536              # a POST to /mcp at most (a note's arguments are 4000 bytes)

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPS = "io.modelcontextprotocol/clientCapabilities"
META_SERVER = "io.modelcontextprotocol/serverInfo"
SERVER = {"name": "sara", "title": "Sara", "version": f"api {api.API}"}
INSTRUCTIONS = ("Sara's cameras: which run and what they hold (sara_cameras), what happened and when (sara_events), "
                "stills and sheets of stills (sara_look). Ask events before pictures. sara_manual explains every "
                "option and reply field; its page \"mcp\" says how the manual's commands are these tools.")

PARSE_ERROR, INVALID_REQUEST, NO_METHOD, INVALID_PARAMS = -32700, -32600, -32601, -32602
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022

USAGE = """\
sara mcp [--notes]

An AI app starts this, you do not: give the app this launcher's whole path and the argument mcp in its MCP settings,
and it runs it as its own process whenever it needs it.

Sara's reading commands as the tools of an MCP server (Model Context Protocol) on standard input and output, for
an AI app on this computer. Tools: sara_cameras, sara_events, sara_samples, sara_look (the JPEG itself) and
sara_manual. Nothing but MCP messages goes to standard output; log lines go to standard error; it ends when its
standard input ends.

  --notes          sara_note too: the app's model can then write notes into the cameras' event files

For an app on this computer: this command. From a machine that signs in here with ssh and a key: the app's
command is ssh HOST /path/to/sara mcp. For an app elsewhere: sara serve, which answers the same at
http://HOST:PORT/mcp with its token (sara serve --help). The manual's page: sara api mcp.
"""


class Fault(Exception):
    """A JSON-RPC error: its code, message and data, and the HTTP status that goes with it at /mcp."""
    def __init__(self, code, message, data=None, status=200):
        super().__init__(message)
        self.code, self.message, self.data, self.status = code, message, data, status


class Stopped(Exception):
    """Standard input ended (or the caller at /mcp left) while a call waited: it ends without an answer."""


class State:
    """What a door remembers between messages: on standard input the version `initialize` chose (for the process,
    as the versions before 2026-07-28 have it); at /mcp nothing (each request names its version in a header)."""
    def __init__(self, version=None):
        self.version = version


class Door:
    """Where the tools run.  `local`: `sara mcp`, the command line's behaviour; else sara serve's /mcp, where
    `hand_out(path)` gives a file's `url`.  `sleep(seconds)`: the waits of `events --wait`, which raise Stopped
    when the caller is gone."""
    def __init__(self, config, notes=False, local=True, sleep=None, hand_out=None):
        self.config, self.notes, self.local, self.sleep, self.hand_out = config, notes, local, sleep, hand_out

    def run(self, cmd, values):
        """The command's replies, as its --json lines (cams.answer, its replies caught on their way out)."""
        from . import cams
        replies = []
        cams.DOOR.emit = lambda c, reply: replies.append(reply)
        cams.DOOR.sleep, cams.DOOR.local = self.sleep, self.local
        try:
            cams.answer(cmd, values, self.config, True)
        except SystemExit:                      # cameras.ini cannot be read now: its owner sees why with sara list
            replies.append(api.failure("failed", "Sara cannot read its cameras.ini now; its owner sees why with "
                                                 "`sara list`."))
        finally:
            cams.DOOR.emit = cams.DOOR.sleep = None
            cams.DOOR.local = False
        return replies

    def outward(self, cmd, reply):
        if self.hand_out and reply.get("ok") and reply.get("path"):
            reply["url"] = self.hand_out(reply.pop("path"))    # (a path on the server is of no use there)
        return reply


# ---------------------------------------------------------------------- the tools

def _jpeg(path):
    """A still's JPEG as an image block -> (block, None), or (None, the note that says why it is not sent)."""
    try:
        with open(path, "rb") as f:
            data = f.read(api.MCP_IMAGE_BYTES + 1)
    except OSError as e:
        return None, f"The JPEG could not be read for its image block: {e.strerror or e}."
    if len(data) > api.MCP_IMAGE_BYTES:
        return None, (f"The JPEG is larger than an image block here ({api.MCP_IMAGE_BYTES} bytes): it is not sent; "
                      f"a smaller `width` (or `zoom`) gives a smaller one.")
    return {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/jpeg"}, None


def waited(cmd, values, reply):
    """Is this the end of a wait in which nothing came (`events --wait`, its `timeout` that asks the same again)?
    Half of all waits end so: an answer, not a failed call (a camera that does not answer is a `timeout` too, and
    its hint is no wait)."""
    return (cmd == "events" and (values or {}).get("wait") is not None and reply.get("error") == "timeout"
            and str(reply.get("hint") or "").startswith("sara events ") and "--wait" in str(reply.get("hint")))


def tool_result(cmd, replies, door, values=None):
    """A command's replies as a tool's result: the reply (or {"replies": [...]} where the tool takes several
    cameras) as structuredContent and as text, a still's JPEG first as an image block, isError where it gave
    nothing (as its HTTP status would say), but for a wait that ended with nothing (`waited`)."""
    failed = [r for r in replies if not waited(cmd, values, r)]
    from . import cams
    content, out = [], []
    for reply in replies:
        reply = dict(reply)
        if cmd == "look" and reply.get("ok") and reply.get("path"):
            block, note = _jpeg(reply["path"])
            if block:
                content.append(block)
            else:
                reply["notes"] = list(reply.get("notes") or []) + [note]
        reply = door.outward(cmd, reply)
        if reply.get("hint"):
            reply["hint"] = api.tool_hint(reply["hint"])
        out.append(cams._ordered(cmd, reply))
    many = any(p.type == "camera" and p.many for p in api.tool_params(cmd))
    structured = {"replies": out} if many else out[0]
    content.append({"type": "text", "text": json.dumps(structured)})
    return {"content": content, "structuredContent": structured,
            "isError": bool(failed) and api.http_status(failed) != 200}


def manual_result(args):
    """sara_manual: a page of the manual (`sara api PAGE`), or its core."""
    page, other = args.get("page"), sorted(set(args) - {"page"})
    if other or page is not None and page not in api.REMOTE_PAGES:
        reply = (api.failure("bad_parameter", f"{api.MANUAL_TOOL} takes `page` alone, not {', '.join(other)}.",
                             hint="sara api") if other else api.no_page(page, remote=True))
        reply["hint"] = api.tool_hint(reply["hint"])
        return {"content": [{"type": "text", "text": json.dumps(reply)}], "structuredContent": reply,
                "isError": True}
    text = api.page(page, remote=True) if page else api.core(remote=True)
    return {"content": [{"type": "text", "text": text}], "isError": False}


def call_tool(params, door):
    """tools/call -> its result; an unknown tool or arguments that are no object are protocol errors (Fault)."""
    name, args = params.get("name"), params.get("arguments")
    names = [t["name"] for t in api.tools(door.notes)]
    if name not in names:
        extra = " (sara_note: only where the owner started Sara with --notes)" if name == api.tool_name("note") else ""
        raise Fault(INVALID_PARAMS, f"Unknown tool: {str(name)[:60]}{extra}; the tools are {', '.join(names)}.")
    args = {} if args is None else args
    if not isinstance(args, dict):
        raise Fault(INVALID_PARAMS, f"The arguments of {name} are a JSON object.")
    if name == api.MANUAL_TOOL:
        return manual_result(args)
    cmd = name[len("sara_"):]
    values, bad = api.parse(cmd, api.tool_pairs(cmd, args), door="mcp", params=api.tool_params(cmd))
    return tool_result(cmd, [bad] if bad else door.run(cmd, values), door, values)


# ---------------------------------------------------------------------- the protocol

def _header(headers, name):
    """A header's value (None without it), the Base64 form (`=?base64?...?=`) decoded."""
    v = headers.get(name)
    if v is not None and v.startswith("=?base64?") and v.endswith("?=") and len(v) > 11:
        try:
            return base64.b64decode(v[9:-2], validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            raise Fault(HEADER_MISMATCH, f"{name} is not Base64 of UTF-8.", status=400) from None
    return v


def _unsupported(version):
    return Fault(UNSUPPORTED_VERSION, "Unsupported protocol version",
                 {"supported": list(SUPPORTED), "requested": str(version)[:40]}, status=400)


def _version(method, params, state, headers):
    """The protocol version of a request -> (version, modern): from its `_meta` (2026-07-28 and after), else from
    the handshake (standard input) or the MCP-Protocol-Version header (HTTP)."""
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    asked = meta.get(META_VERSION)
    header = headers.get("MCP-Protocol-Version") if headers is not None else None
    if asked is not None:
        if asked not in SUPPORTED:
            raise _unsupported(asked)
        if not isinstance(meta.get(META_CAPS), dict):
            raise Fault(INVALID_PARAMS, f"The request's _meta has no {META_CAPS}.", status=400)
        if headers is not None:
            for name, body in (("MCP-Protocol-Version", asked), ("Mcp-Method", method)) + (
                    (("Mcp-Name", params.get("name")),) if method == "tools/call" else ()):
                got = _header(headers, name)
                if got != body:
                    raise Fault(HEADER_MISMATCH, f"Header mismatch: {name} " + (
                        "is missing" if got is None else f"{got[:60]!r} does not match the body's {str(body)[:60]!r}"),
                        status=400)
        return asked, True
    if headers is None:
        return state.version or LEGACY[0], False
    version = header or NO_HEADER
    if version in MODERN:
        raise Fault(INVALID_PARAMS, f"MCP-Protocol-Version {version} needs {META_VERSION} in the request's _meta.",
                    status=400)
    if version not in SUPPORTED:
        raise _unsupported(version)
    return version, False


def answer(msg, door, state, headers=None):
    """One JSON-RPC message -> (HTTP status, the response or None).  `headers`: the HTTP request's (/mcp), None on
    standard input."""
    if isinstance(msg, list):
        return 400, _error(None, Fault(INVALID_REQUEST, "One message at a time: Sara takes no JSON-RPC batch."))
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return 400, _error(None, Fault(INVALID_REQUEST, "Not a JSON-RPC 2.0 message."))
    method, rid = msg.get("method"), msg.get("id")
    request = "id" in msg
    if method is None and ("result" in msg or "error" in msg):
        return 202, None                        # a response: Sara sends no requests, so it answers none
    if not isinstance(method, str) or request and (rid is None or isinstance(rid, bool)
                                                   or not isinstance(rid, (str, int))):
        return 400, _error(rid if request else None, Fault(INVALID_REQUEST, "Not a JSON-RPC 2.0 request."))
    params = msg.get("params", {})
    if not request:
        return 202, None                        # notifications: initialized, cancelled (stdio_loop has its own)
    try:
        if not isinstance(params, dict):
            raise Fault(INVALID_PARAMS, "params is an object.", status=400)
        if method == "initialize":
            return 200, _result(rid, _initialize(params, state), None)
        version, modern = _version(method, params, state, headers)
        if method == "server/discover" and modern:
            result = {"supportedVersions": list(SUPPORTED), "capabilities": {"tools": {}},
                      "instructions": INSTRUCTIONS, "ttlMs": TTL_MS, "cacheScope": "public"}
        elif method == "ping" and not modern:
            result = {}
        elif method == "tools/list":
            result = {"tools": api.tools(door.notes)}
            if modern:
                result.update(ttlMs=TTL_MS, cacheScope="public")
        elif method == "tools/call":
            result = call_tool(params, door)
        else:
            raise Fault(NO_METHOD, f"Method not found: {method[:60]}", status=404 if modern else 200)
        return 200, _result(rid, result, version)
    except Fault as f:
        return f.status, _error(rid, f)


def _initialize(params, state):
    """The handshake of the versions before 2026-07-28: the client's version where Sara speaks it, else Sara's
    newest of them; kept for the process on standard input."""
    asked = params.get("protocolVersion")
    state.version = asked if asked in LEGACY else LEGACY[0]
    return {"protocolVersion": state.version, "capabilities": {"tools": {}}, "serverInfo": SERVER,
            "instructions": INSTRUCTIONS}


def _result(rid, result, version):
    if version in MODERN:
        result = {"resultType": "complete", **result, "_meta": {META_SERVER: SERVER}}
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid, fault):
    error = {"code": fault.code, "message": fault.message}
    if fault.data is not None:
        error["data"] = fault.data
    return {"jsonrpc": "2.0", "id": rid, "error": error}


def http_answer(body, headers, door):
    """A POST to /mcp: its body (bytes) and headers -> (status, the JSON text to send or None: 202, no body)."""
    try:
        msg = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return 400, json.dumps(_error(None, Fault(PARSE_ERROR, "Parse error: the body is not JSON.")))
    status, response = answer(msg, door, State(), headers)
    return status, None if response is None else json.dumps(response)


# ---------------------------------------------------------------------- `sara mcp`: standard input and output

def stdio_loop(infile, outfile, door, log=None):
    """Read messages from `infile` (bytes, one a line) until it ends, write the answers to `outfile`.  A tool call
    runs on a thread of its own (a still takes a second, a wait up to a minute) and is answered when it is done;
    the rest at once, in order.  When `infile` ends, calls still running get DRAIN_S to answer."""
    state, lock = State(), threading.Lock()
    stopping, cancelled, running = threading.Event(), set(), []
    slots = threading.BoundedSemaphore(api.HTTP_AT_ONCE)

    def sleep(seconds):
        if stopping.wait(seconds):
            raise Stopped
    door.sleep = sleep

    def send(response):
        line = json.dumps(response) + "\n"      # (JSON escapes every newline inside: one message a line)
        with lock:
            if response.get("id") in cancelled:
                cancelled.discard(response.get("id"))
                return
            outfile.write(line.encode("utf-8"))
            outfile.flush()

    def call(msg):
        t0 = time.monotonic()
        try:
            _, response = answer(msg, door, state)
        except Stopped:
            return
        except Exception as e:                  # a fault of Sara's: the caller is told, the log says what
            response = _error(msg.get("id"), Fault(-32603, f"Internal error: {type(e).__name__}"))
            if log:
                log(f"{type(e).__name__}: {e}")
        finally:
            slots.release()
        if log:
            name = (msg.get("params") or {}).get("name") if isinstance(msg.get("params"), dict) else None
            result = response.get("result") or {}
            what = response["error"]["code"] if "error" in response else "isError" if result.get("isError") else "ok"
            log(f"tools/call {str(name)[:40]}  {what}  {(time.monotonic() - t0) * 1000:.0f} ms")
        send(response)

    for raw in infile:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            send(_error(None, Fault(PARSE_ERROR, "Parse error: a line that is not JSON.")))
            continue
        if isinstance(msg, dict) and msg.get("method") == "notifications/cancelled" and "id" not in msg:
            rid = (msg.get("params") or {}).get("requestId") if isinstance(msg.get("params"), dict) else None
            with lock:
                if any(th.name == f"call {rid!r}" and th.is_alive() for th in running):
                    cancelled.add(rid)          # its answer is not sent (it ends on its own)
            continue
        if isinstance(msg, dict) and msg.get("method") == "tools/call" and "id" in msg:
            if not slots.acquire(blocking=False):
                send(_error(msg.get("id"), Fault(-32603, f"Sara answers {api.HTTP_AT_ONCE} calls at once; ask "
                                                         f"again in a moment.")))
                continue
            th = threading.Thread(target=call, args=(msg,), name=f"call {msg.get('id')!r}", daemon=True)
            running[:] = [t for t in running if t.is_alive()] + [th]
            th.start()
            continue
        _, response = answer(msg, door, state)
        if response is not None:
            send(response)
    stopping.set()
    deadline = time.monotonic() + DRAIN_S
    for th in running:
        th.join(max(0.0, deadline - time.monotonic()))


def launcher_path():
    """The launcher's whole path where this runs (./sara, sara.bat on Windows), or a stand-in where it is not there."""
    from . import cams
    path = os.path.join(cams.HERE, "sara.bat" if sys.platform == "win32" else "sara")
    return path if os.path.isfile(path) else "/path/to/sara"


def terminal_notice(launcher):
    """What a person who typed `sara mcp` at a terminal is told before it waits (standard error)."""
    shown = f'"{launcher}"' if " " in launcher else launcher
    settings = json.dumps({"mcpServers": {"sara": {"command": launcher, "args": ["mcp"]}}})
    return (f"sara mcp: an MCP server that an AI app starts as its own process; it now waits for MCP messages on "
            f"standard input.\n"
            f"  Give it to an app: claude mcp add sara -- {shown} mcp\n"
            f"  or in the app's JSON settings: {settings}\n"
            f"  From another machine that signs in here with ssh: ssh HOST {shown} mcp as the app's command.\n"
            f"  An app elsewhere uses sara serve instead (sara serve --help).\n"
            f"  Ctrl-C ends it.\n")


def main(tokens, config):
    """`sara mcp [--notes]` -> exit code."""
    notes = False
    for t in tokens:
        if t in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        if t != "--notes":
            print(f"sara mcp: unknown option {t!r}\n\n{USAGE}", end="", file=sys.stderr)
            return 2
        notes = True
    if sys.stdin is None or sys.stdout is None:
        print("sara mcp: needs standard input and output (the AI app starts it with both as pipes)", file=sys.stderr)
        return 2
    try:
        stdin_fd, stdout_fd = sys.stdin.fileno(), sys.stdout.fileno()
    except (AttributeError, OSError, ValueError):
        print("sara mcp: standard input or output is not a file it can read or write", file=sys.stderr)
        return 2
    from . import cams
    cams.load(config, quiet=True)               # cameras.ini missing or broken: said now, on standard error
    if os.isatty(stdin_fd):                     # a person typed it (an app gives a pipe): say what it is
        print(terminal_notice(launcher_path()), end="", file=sys.stderr, flush=True)
    # The messages are read from a private copy of the real standard input (os.dup: not inherited), and descriptor 0
    # becomes the null device.  Two reasons.  On Windows, while a read waits on a pipe, GetFileType() of that pipe
    # waits too, and the C runtime of a DLL being loaded (numpy's, FFmpeg's) asks it of the standard input: the
    # load of a call's thread then hangs for good under the loader lock (seen with `sara_look` of a camera that does
    # not run).  And on every platform a child process (the launcher runs tasklist, ps, python -c) or a library
    # must not be able to read the client's messages from an inherited standard input.
    infile = os.fdopen(os.dup(stdin_fd), "rb")
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, stdin_fd)
    os.close(nul)
    sys.stdin = open(os.devnull, "r")
    # Standard output carries MCP messages alone: whatever else would be written there (a print, a library's line)
    # goes to standard error, and the messages to a copy of the real standard output.
    sys.stdout.flush()
    out = os.fdopen(os.dup(stdout_fd), "wb", buffering=0)
    os.dup2(sys.stderr.fileno(), stdout_fd)
    sys.stdout = sys.stderr

    def log(text):
        print(time.strftime("%Y-%m-%d %H:%M:%S ") + "sara mcp: " + text, file=sys.stderr, flush=True)
    log(f"the tools of {os.path.abspath(config)} on standard input and output; notes: "
        + ("taken (--notes)" if notes else "refused (--notes takes them)"))
    try:
        stdio_loop(infile, out, Door(config, notes=notes, local=True), log)
    except KeyboardInterrupt:
        pass
    return 0
