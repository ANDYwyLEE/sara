"""`sara serve`: the commands of api.py (`cameras`, `events`, `samples`, `look`, `clip`, `stream`, `note`, `keep`)
over HTTP, for an agent or a program on another machine.  The standard library alone (http.server), one thread per request: a clip that takes
seconds holds its own thread, the other requests and the cameras go on.

Nothing about these commands is written here: a query is read by api.parse_query (the table's rules, the same
function the launcher reads a command line with), the request is run by cams.answer (the launcher's own code: it
asks the camera processes over their control channels and reads the event files), and the reply is the
command's `--json` reply.  The server adds what HTTP needs and the table says: `url` in place of a file's `path`, a
hint as the request that would work, the status of the error code, and the codes of the server itself
(`unauthorized`, `not_found`, `busy` when api.HTTP_AT_ONCE requests are being answered, `forbidden`).

Writing is the owner's decision: `note` (POST) is refused with `forbidden` unless the server was started with
--notes, and a `keep` request that would set a rule is refused always (a rule is set on the computer itself).
A note's fields come in the query or as a form in the body (read by the same api.parse_query); its content never
reaches the server's log (a POST's line names its path alone).  The server enforces the keep rules of the cameras
that do not run, every hour (keep.py; each deleted file is a line of its log).

The same commands are MCP tools at POST /mcp (mcp.py: the protocol, both its eras), behind the same token; a request whose Origin header names another host is refused (403), and GET and DELETE there are 405.

Safe by default: bound to 127.0.0.1 unless --bind says otherwise; a bearer token always, made at the first start
and kept in a file only this user can read (its path is printed, the token never), compared in constant time;
files are served only by the names this server handed out in a reply (no path from the caller reaches the file
system), and -o / --dir are refused over HTTP by the table."""
import contextlib
import hashlib
import hmac
import http.server
import ipaddress
import json
import os
import secrets
import select
import shutil
import signal
import socket
import ssl
import sys
import threading
import time
from urllib.parse import quote, unquote, urlsplit

from . import api
from . import cams
from .util import own_dirs, printable

TOKEN_FILE = "serve-token"      # in Sara's configuration folder (config_dir)
READ_S = 30.0                   # a connection that sends no whole request in this time is closed
FILES_KEPT = 4096               # names of handed-out files remembered (Sara removes the files: stills after an
                                # hour, clips after a day); the oldest name is forgotten beyond this
TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".mp4": "video/mp4", ".mkv": "video/x-matroska",
         ".mov": "video/quicktime"}
NDJSON = "application/x-ndjson"
STREAMS_END_S = 2.0             # a server that stops waits this long for its `stream` replies to end with their trailer
FORM = "application/x-www-form-urlencoded"
BODY_BYTES = 16384              # a POST's body at most: a note is 4000 bytes, which percent-encoding can triple
CHUNK_LINE = 1024               # a body in chunks: a chunk's size line, or a trailer line, at most this long
TRAILER_BYTES, TRAILER_LINES = 8192, 32     # its trailers (read to their end and left out) at most
# A request answered without its body being read (a wrong token, type or size): a socket closed with bytes unread
# sends a reset, and over TLS the client then loses the answer.  So after the answer the writing side is shut and
# what the client still sends is read and dropped, this long and this much at most, before the connection closes.
DRAIN_S, DRAIN_BYTES = 2.0, 1 << 20

USAGE = f"""\
sara serve [--bind ADDRESS] [--port PORT] [--cert FILE --key FILE] [--notes]

Answers sara cameras, events, samples, look, clip, stream, note and keep over HTTP for a program or an AI agent on another machine
(GET {api.HTTP_PREFIX}/manual: the core of the manual; docs/agents.md is all of it). Runs in the foreground; Ctrl-C ends it.

  --bind ADDRESS   the address to listen on (default 127.0.0.1: this computer alone; 0.0.0.0 every network)
  --port PORT      default {api.HTTP_PORT}
  --cert FILE --key FILE   HTTPS with this certificate and its key (PEM); without them token and pictures cross
                   the network unencrypted
  --notes          take notes too (POST .../note: sara note), which whoever has the token then writes into the
                   event files of the cameras that write them; without it the server only reads
MCP (Model Context Protocol) answers at POST {api.MCP_PATH}: the same commands as the tools of sara mcp, for an AI app
elsewhere (sara_note only with --notes); the manual's page: sara api mcp.
Every request needs the header "Authorization: Bearer TOKEN"; the token is made at the first start and kept in
a file only you can read, whose path is printed at the start. Every hour it enforces the `sara keep` rules of the
cameras that do not run (a running camera enforces its own); a rule itself is set with sara keep, not over HTTP.
"""


def config_dir():
    """Sara's configuration folder of this user (util.config_dir)."""
    from .util import config_dir as folder
    return folder()


def token_path():
    return os.path.join(config_dir(), TOKEN_FILE)


def load_token(path=None):
    """The server's token -> (token, path, made now): read from its file, or made and written there, readable by
    this user alone (made with these rights, never widened later)."""
    path = path or token_path()
    try:
        with open(path, encoding="utf-8") as f:
            token = f.read().strip()
        if len(token) >= 16:
            return token, path, False
    except FileNotFoundError:
        pass
    own_dirs(os.path.dirname(path))
    token = secrets.token_urlsafe(32)
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)                         # a file too short to be a token is made again
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    return token, path, True


def is_loopback(host):
    if host in ("localhost", ""):
        return host == "localhost"
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


class BodyRefused(Exception):
    """A request body that is not read, and why: the end of a sentence "... takes WHY." (the connection closes)."""


class Gone(Exception):
    """The caller left (or the server stops) while its request was held: --wait and --follow end."""


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128                # connections that wait to be taken (Python's 5: a busy Mac reset the sixth)

    def __init__(self, address, config, token, tls=None, log=None, notes=False):
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        self.config, self.tls, self.log, self.notes = config, tls, log, notes
        self._digest = hashlib.sha256(token.encode()).digest()
        self._token = token
        self.slots = threading.BoundedSemaphore(api.HTTP_AT_ONCE)
        self.files, self.files_lock = {}, threading.Lock()
        self.stopping = threading.Event()
        self.streams, self.streams_lock = 0, threading.Lock()      # `stream` replies being written
        super().__init__(address, Handler)

    def token_ok(self, given):
        """Constant time: the digests of the same length are compared, whatever the caller sent."""
        return hmac.compare_digest(hashlib.sha256(given.encode("utf-8", "replace")).digest(), self._digest)

    def masked(self, text):
        return text.replace(self._token, "***") if self._token else text

    def hand_out(self, path):
        """The `url` of a file a reply names: its name, remembered with its path."""
        name = os.path.basename(path)
        with self.files_lock:
            self.files.pop(name, None)
            self.files[name] = path
            while len(self.files) > FILES_KEPT:
                self.files.pop(next(iter(self.files)))
        return api.HTTP_FILES + quote(name)

    def file_of(self, name):
        """The path of a name this server handed out, while the file is there; None for any other name."""
        with self.files_lock:
            path = self.files.get(name)
        return path if path and os.path.isfile(path) else None

    def handle_error(self, request, client_address):
        """One line, not a traceback: a caller that leaves or speaks no TLS is no fault of the server."""
        kind, value = sys.exc_info()[:2]
        if self.log and not isinstance(value, (ConnectionError, ssl.SSLError, socket.timeout, Gone)):
            self.log(f"{client_address[0]}  {kind.__name__}: {value}")

    def stop(self):
        self.stopping.set()
        self.shutdown()
        self.server_close()
        self.let_streams_end()

    def let_streams_end(self, wait=STREAMS_END_S):
        """The server stops: each `stream` reply ends after the picture it is writing, with its trailer (`closed`,
        cams.cmd_stream); wait for them that long at most."""
        deadline = time.monotonic() + wait
        while self.streams and time.monotonic() < deadline:
            time.sleep(0.02)


class Handler(http.server.BaseHTTPRequestHandler):
    def version_string(self):
        return "Sara"
    protocol_version = "HTTP/1.0"           # one request a connection: a held request ends with its connection
    timeout = READ_S

    def setup(self):
        if self.server.tls is not None:     # the handshake on this request's thread, not the one that accepts
            self.request.settimeout(READ_S)
            self.request = self.server.tls.wrap_socket(self.request, server_side=True)
        super().setup()
        self.body_read = False                  # (one request a connection: its body, once read)

    def finish(self):
        try:
            super().finish()                    # (the answer is written)
        finally:
            if self.body_unread():
                self.drain()

    def body_unread(self):
        headers = getattr(self, "headers", None)
        if headers is None or self.body_read:
            return False
        if "Transfer-Encoding" in headers:
            return True
        try:
            return int(headers.get("Content-Length") or 0) > 0
        except ValueError:
            return True

    def drain(self):
        """After an answer to a request whose body was not read: the writing side shut, what still comes read and
        dropped (DRAIN_S, DRAIN_BYTES at most) until the client closes.  Nothing of it is looked at."""
        sock = self.connection
        try:
            sock.shutdown(socket.SHUT_WR)       # (a TLS socket reads its raw bytes from here on: dropped all the same)
            deadline, dropped = time.monotonic() + DRAIN_S, 0
            while dropped < DRAIN_BYTES:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                sock.settimeout(left)
                data = sock.recv(min(65536, DRAIN_BYTES - dropped))
                if not data:
                    break
                dropped += len(data)
        except OSError:
            pass

    # ------------------------------------------------------------------ the request
    def do_GET(self):
        self.answer()

    def do_POST(self):
        self.answer()

    def answer(self):
        t0, self._status = time.monotonic(), None
        try:
            if self.is_mcp() and not self.origin_ok():
                # a page in a browser that names this server by another host (DNS rebinding): the transport's rule
                return self.send_body(403, "application/json", json.dumps({"jsonrpc": "2.0", "error": {
                    "code": -32600, "message": "Forbidden: the Origin header names another host."}}))
            if not self.authorized():
                return self.send_replies(None, [api.failure(
                    "unauthorized", "This server needs the header `Authorization: Bearer TOKEN` with its token; its "
                                    "owner has it.")])
            if not self.server.slots.acquire(blocking=False):
                return self.send_replies(None, [api.failure(
                    "busy", f"The server is answering {api.HTTP_AT_ONCE} requests, all it takes at once; ask again "
                            f"in a moment.")])
            try:
                self.route()
            finally:
                self.server.slots.release()
        except (Gone, ConnectionError, socket.timeout, ssl.SSLError):
            pass
        except Exception as e:                                  # a fault of Sara: the caller is told, as a reply
            if self.server.log:
                self.server.log(f"{self.client_address[0]}  {type(e).__name__}: {e}")
            if self._status is None:
                with_suppressed(lambda: self.send_replies(None, [api.failure(
                    "failed", f"sara serve: {type(e).__name__}: the server's log says more.")]))
        finally:
            if self.server.log:
                shown = self.path if self.command == "GET" else urlsplit(self.path).path    # (a note's words: not)
                self.server.log(f"{self.client_address[0]}  {self.command} {printable(self.server.masked(shown), 300)}"
                                f"  {self._status}  {(time.monotonic() - t0) * 1000:.0f} ms")

    def do_other(self):
        if self.is_mcp():
            return self.answer()                # (405 there, after the token)
        self._status = None
        self.send_replies(None, [api.failure("bad_parameter", f"sara serve answers GET (and POST for note), not "
                                                              f"{self.command}.", hint=f"GET {api.HTTP_PREFIX}/manual")])

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_other

    def authorized(self):
        given = self.headers.get("Authorization", "")
        scheme, _, token = given.partition(" ")
        return scheme.lower() == "bearer" and self.server.token_ok(token.strip())

    def is_mcp(self):
        return urlsplit(self.path).path.rstrip("/") == api.MCP_PATH

    def origin_ok(self):
        """No Origin header (an app, not a browser), or one of this computer or of the address the server listens
        on, at its port."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        try:
            u = urlsplit(origin)
            host, port = (u.hostname or "").lower(), u.port
        except ValueError:
            return False
        if u.scheme not in ("http", "https") or not host:
            return False
        if is_loopback(host):
            return True
        bind, own_port = self.server.server_address[:2]
        return host == str(bind).lower() and port == own_port

    def route(self):
        url = urlsplit(self.path)
        if self.is_mcp():
            if self.command != "POST":
                return self.send_body(405, "application/json", json.dumps({"jsonrpc": "2.0", "error": {
                    "code": -32600, "message": f"{api.MCP_PATH} takes POST alone."}}), {"Allow": "POST"})
            return self.mcp_post()
        parts = [unquote(p) for p in url.path.split("/")[1:]]
        while len(parts) > 1 and parts[-1] == "":
            parts.pop()
        prefix = api.HTTP_PREFIX.strip("/")
        if not parts or parts[0] != prefix:
            return self.not_found()
        rest = parts[1:]
        method = self.command
        for cmd in api.HTTP_COMMANDS:                   # a command's own method; any other path is a GET
            pattern = api.COMMANDS[cmd]["http"][1].strip("/").split("/")
            if len(pattern) == len(rest) and all(p == r or p == "{camera}" for p, r in zip(pattern, rest)):
                want = api.COMMANDS[cmd]["http"][0]
                break
        else:
            want = "GET"
        if method != want:
            return self.send_replies(None, [api.failure(
                "bad_parameter", f"{printable(urlsplit(self.path).path, 80)} takes {want}, not {method}.",
                hint=f"GET {api.HTTP_PREFIX}/manual")])
        if not rest:
            return self.send_body(200, "application/json", json.dumps(api.table(remote=True), indent=1)
                                  + "\n")
        if rest[0] == "manual" and len(rest) <= 2:     # the core, ?all=1 everything, /manual/CMD a page
            if len(rest) == 2:
                if rest[1] not in api.REMOTE_PAGES:
                    reply = api.no_page(rest[1], remote=True)
                    return self.send_replies(None, [dict(reply, hint=api.http_hint(reply["hint"]))])
                return self.send_body(200, "text/markdown; charset=utf-8", api.page(rest[1], remote=True))
            if url.query not in ("", "all=1", "all=0"):
                return self.send_replies(None, [api.failure(
                    "bad_parameter", f"{api.HTTP_PREFIX}/manual takes `all=1` (everything) or nothing (its core).",
                    hint=f"GET {api.HTTP_PREFIX}/manual?all=1")])
            return self.send_body(200, "text/markdown; charset=utf-8",
                                  api.manual(remote=True) if url.query == "all=1"
                                  else api.core(remote=True))
        if rest == ["openapi.json"]:
            return self.send_body(200, "application/json", json.dumps(api.openapi(), indent=1) + "\n")
        if len(rest) == 2 and rest[0] == "files":
            return self.send_file(rest[1])
        for cmd in api.HTTP_COMMANDS:
            pattern = api.COMMANDS[cmd]["http"][1].strip("/").split("/")
            if len(pattern) == len(rest) and all(p == r or p == "{camera}" for p, r in zip(pattern, rest)):
                camera = rest[pattern.index("{camera}")] if "{camera}" in pattern else None
                if camera is not None and not camera:
                    break
                query = url.query
                if want == "POST":
                    if cmd == "note" and not self.server.notes:
                        return self.send_replies(cmd, [api.failure(
                            "forbidden", "This server takes no notes: its owner allows them by starting it with "
                                         "`sara serve --notes`.", camera)])
                    body = self.read_form()
                    if body is None:
                        return
                    query = "&".join(q for q in (query, body) if q)
                return self.run_command(cmd, camera, query)
        return self.not_found()

    def read_body(self, limit, need):
        """The request's body: by its Content-Length, or in chunks (Transfer-Encoding: chunked), read to the end of
        its trailers so that nothing of it is left on the connection (mcp_post's wait takes anything readable for the
        caller's end).  b"" where neither header came, unless `need`.  BodyRefused(why) for any other body."""
        te, cl = self.headers.get("Transfer-Encoding"), self.headers.get("Content-Length")
        most = f"a body of {limit} bytes at most, with its Content-Length or in chunks"
        if te is None:
            if cl is None:
                if need:
                    raise BodyRefused(most)
                return b""
            try:
                size = int(cl)
            except ValueError:
                raise BodyRefused(most) from None
            if not 0 <= size <= limit:
                raise BodyRefused(most)
            data = self.rfile.read(size)
            self.body_read = True
            return data
        if cl is not None:
            raise BodyRefused("a body with its Content-Length or in chunks, not both (both were given)")
        if te.strip().lower() != "chunked":
            raise BodyRefused(f"a body in chunks (Transfer-Encoding: chunked) and no other coding, not "
                              f"{printable(te, 60)!r}")

        def line():
            text = self.rfile.readline(CHUNK_LINE + 1)
            if not text.endswith(b"\n"):
                raise BodyRefused(f"lines of {CHUNK_LINE} bytes at most in a body in chunks" if len(text) > CHUNK_LINE
                                  else "a body in chunks to its end (it ended before)")
            return text

        data = bytearray()
        while True:
            size_text = line().split(b";", 1)[0].strip()
            if not size_text or size_text.strip(b"0123456789abcdefABCDEF"):
                raise BodyRefused("a body in chunks, each with its size in hex")
            size = int(size_text, 16)
            if len(data) + size > limit:
                raise BodyRefused(most)                 # (the rest is not read)
            if size == 0:
                break
            chunk = self.rfile.read(size)
            if len(chunk) < size:
                raise BodyRefused("a body in chunks to its end (it ended before)")
            if self.rfile.read(2) != b"\r\n":
                raise BodyRefused("a body in chunks, each chunk's data followed by CRLF")
            data += chunk
        read = 0
        for _ in range(TRAILER_LINES + 1):              # trailers, to the empty line: read and left out
            text = line()
            if text in (b"\r\n", b"\n"):
                self.body_read = True
                return bytes(data)
            read += len(text)
            if read > TRAILER_BYTES:
                break
        raise BodyRefused(f"a body in chunks with {TRAILER_LINES} trailer lines ({TRAILER_BYTES} bytes) at most")

    def mcp_post(self):
        """POST /mcp: one JSON-RPC message, answered with one JSON object (mcp.http_answer); a notification 202."""
        from . import mcp
        kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        general = (f"{api.MCP_PATH} takes a JSON body (application/json) of {mcp.BODY_BYTES} bytes at most, with its "
                   f"Content-Length or in chunks.")
        try:
            if kind != "application/json":
                raise BodyRefused(general)
            body = self.read_body(mcp.BODY_BYTES, need=True)
        except BodyRefused as e:
            why = str(e)
            self.close_connection = True
            return self.send_body(400, "application/json", json.dumps({"jsonrpc": "2.0", "error": {
                "code": mcp.INVALID_REQUEST, "message": why if why == general else general
                if why.startswith("a body of ") else f"{api.MCP_PATH} takes {why}."}}))

        def wait(seconds):
            if self.server.stopping.is_set():
                raise Gone
            if select.select([self.connection], [], [], seconds)[0] or self.server.stopping.is_set():
                raise Gone                      # one request a connection: anything readable is its end

        door = mcp.Door(self.server.config, notes=self.server.notes, local=False, sleep=wait,
                        hand_out=self.server.hand_out)
        status, text = mcp.http_answer(body, self.headers, door)
        if text is None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_body(status, "application/json", text + "\n")

    def read_form(self):
        """A POST's body, a form (application/x-www-form-urlencoded, what curl --data-urlencode sends) as its
        text; None when it cannot be read (the reply is sent)."""
        kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        try:
            data = self.read_body(BODY_BYTES, need=False)     # (read first: nothing of it is left unread)
            if data and kind != FORM:
                raise BodyRefused(f"a form ({FORM}: curl --data-urlencode) or the query, not "
                                  f"{printable(kind, 60) or 'no type'}")
            try:
                return data.decode("utf-8")
            except UnicodeDecodeError:
                why = "a form in UTF-8"
        except BodyRefused as e:
            why = str(e)
        self.close_connection = True
        self.send_replies(None, [api.failure("bad_parameter", f"sara serve takes {why}.",
                                             hint=f"GET {api.HTTP_PREFIX}/manual")])
        return None

    def not_found(self):
        self.send_replies(None, [api.failure("not_found", f"sara serve has no {printable(urlsplit(self.path).path, 80)!r}"
                                                          f"; the manual names every path.",
                                             hint=f"GET {api.HTTP_PREFIX}/manual")])

    # ------------------------------------------------------------------ a command
    def for_http(self, cmd, reply):
        """A command's reply as it goes over HTTP: `url` beside a file's path, the hint as a request."""
        reply = dict(reply)
        if reply.get("ok") and cmd in ("look", "clip") and reply.get("path"):
            # a path on this server is of no use to the caller, and names its owner's folders: `url` in its place
            reply["url"] = self.server.hand_out(reply.pop("path"))
        if reply.get("hint"):
            reply["hint"] = api.http_hint(reply["hint"])
        return cams._ordered(cmd, reply) if cmd else reply

    def run_command(self, cmd, camera, query):
        values, bad = api.parse_query(cmd, query, camera)
        if bad:
            return self.send_replies(cmd, [self.for_http(cmd, bad)])
        if cmd == "keep" and sets_rule(values):
            return self.send_replies(cmd, [self.for_http(cmd, api.failure(
                "forbidden", "A keep rule is set on the computer itself, where its owner runs `sara keep`: over HTTP "
                             "keep only reads; `dry=1` says what the rule would delete.", None,
                hint=dry_hint(values)))])
        if cmd == "stream":
            return self.run_stream(values)
        follow = cmd == "events" and values.get("follow")
        lines, started = [], []

        def emit(c, reply):
            reply = self.for_http(c, reply)
            if not follow:
                lines.append(reply)
                return
            if not started:
                self.start_stream(api.http_status([reply]))
                started.append(True)
            self.write(json.dumps(reply) + "\n")

        def wait(seconds):
            if follow and not started:          # the search is done and the waiting begins: the caller sees 200
                self.start_stream(200)
                started.append(True)
            if self.server.stopping.is_set():
                raise Gone
            readable = select.select([self.connection], [], [], seconds)[0]
            if readable or self.server.stopping.is_set():
                raise Gone                      # one request a connection: anything readable is its end

        cams.DOOR.emit, cams.DOOR.sleep = emit, wait
        try:
            cams.answer(cmd, values, self.server.config, True)
        except SystemExit:                      # cameras.ini cannot be read: its owner sees why with sara list
            emit(cmd, api.failure("failed", "sara serve cannot read its cameras.ini now; its owner sees why with "
                                            "`sara list`."))
        finally:
            cams.DOOR.emit = cams.DOOR.sleep = None
        if not follow:
            self.send_replies(cmd, lines)

    def run_stream(self, values):
        """`sara stream` over HTTP: the video as the body, chunked (HTTP/1.1; close-delimited for an HTTP/1.0
        caller), the first line in the header X-Sara-Reply and the last in the trailer X-Sara-End.  A failure
        before it begins is the usual JSON reply."""
        chunked = self.request_version != "HTTP/1.0"
        state = {"started": False, "failure": None, "end": None}

        def emit(c, reply):
            reply = self.for_http(c, reply)
            if not reply.get("ok"):
                state["failure"] = reply
            elif "ended" in reply:
                state["end"] = reply
            else:
                self.protocol_version = "HTTP/1.1" if chunked else "HTTP/1.0"
                self.send_response(200)
                self.send_header("Content-Type", "video/x-matroska")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Sara-Reply", json.dumps(reply))
                self.send_header("Connection", "close")
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                    self.send_header("Trailer", "X-Sara-End")
                self.end_headers()
                state["started"] = True

        class Video:
            def write(_, data):
                try:
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) if chunked else data)
                except OSError:
                    raise BrokenPipeError from None     # the caller left: sara stream ends its stream

            def flush(_):
                try:
                    self.wfile.flush()
                except OSError:
                    raise BrokenPipeError from None

            def isatty(_):
                return False

        cams.DOOR.emit, cams.DOOR.video, cams.DOOR.stopping = emit, Video(), self.server.stopping
        with self.server.streams_lock:
            self.server.streams += 1            # (a server that stops waits a moment for their trailers)
        try:
            try:
                cams.answer("stream", values, self.server.config, True)
            except SystemExit:
                emit("stream", api.failure("failed", "sara serve cannot read its cameras.ini now; its owner sees why "
                                                     "with `sara list`."))
            finally:
                cams.DOOR.emit = cams.DOOR.video = cams.DOOR.stopping = None
            if not state["started"]:
                return self.send_replies("stream", [state["failure"] or api.failure("failed",
                                                                                    "the stream gave nothing.")])
            if chunked:
                trailer = f"X-Sara-End: {json.dumps(state['end'])}\r\n" if state["end"] else ""
                with_suppressed(lambda: (self.wfile.write(f"0\r\n{trailer}\r\n".encode()), self.wfile.flush()))
            self.close_connection = True
        finally:
            with self.server.streams_lock:
                self.server.streams -= 1

    # ------------------------------------------------------------------ what goes back
    def send_replies(self, cmd, replies):
        status = api.http_status(replies)
        extra = {"WWW-Authenticate": 'Bearer realm="sara"'} if status == 401 else {}
        self.send_body(status, NDJSON, "".join(json.dumps(r) + "\n" for r in replies), extra)

    def send_body(self, status, kind, text, extra=None):
        data = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.write(data)

    def start_stream(self, status):
        self.send_response(status)
        self.send_header("Content-Type", NDJSON)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.flush()

    def write(self, data):
        try:
            self.wfile.write(data.encode("utf-8") if isinstance(data, str) else data)
            self.wfile.flush()
        except OSError:
            raise Gone from None

    def send_file(self, name):
        path = self.server.file_of(name)
        if path is None:
            return self.send_replies(None, [api.failure(
                "not_found", f"no file {printable(name, 80)!r} here: this server serves the files its replies named "
                             f"(`url`), while Sara keeps them (stills an hour, clips a day).",
                hint=f"GET {api.HTTP_PREFIX}/manual")])
        try:
            f = open(path, "rb")
        except OSError:
            return self.send_replies(None, [api.failure("not_found", f"the file {name!r} is gone.")])
        with f:
            size = os.fstat(f.fileno()).st_size
            self.send_response(200)
            self.send_header("Content-Type", TYPES.get(os.path.splitext(name)[1].lower(), "application/octet-stream"))
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f'inline; filename="{name}"')
            self.end_headers()
            try:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
            except OSError:
                raise Gone from None

    # ------------------------------------------------------------------ http.server's own
    def send_response(self, code, message=None):
        self._status = code
        super().send_response(code, message)

    def send_error(self, code, message=None, explain=None):
        """A request http.server cannot read (its line, its headers): a reply in the envelope, not an HTML page."""
        self._status = code
        body = json.dumps(api.failure("bad_parameter", f"sara serve cannot read this request: {message or code}.",
                                      hint=f"GET {api.HTTP_PREFIX}/manual")) + "\n"
        with_suppressed(lambda: (self.send_response_only(code), self.send_header("Content-Type", NDJSON),
                                 self.send_header("Connection", "close"), self.end_headers(),
                                 self.wfile.write(body.encode())))

    def log_request(self, code="-", size="-"):
        pass                                    # do_GET writes one line of its own, with the time taken

    def log_message(self, format, *args):
        if self.server.log:
            self.server.log(f"{self.client_address[0]}  {printable(self.server.masked(format % args), 300)}")


def sets_rule(values):
    """Would this `keep` request set or take away a rule (which is done on the computer itself, not over HTTP)?"""
    return not values.get("dry") and (values.get("days") is not None or values.get("gb") is not None
                                      or bool(values.get("none")) or bool(values.get("yes")))


def dry_hint(values):
    """The `keep` request that only reads what the asked rule would delete (as a command line: for_http turns it
    into the request)."""
    words = ["sara", "keep", *values.get("camera", [])]
    for name in ("days", "gb"):
        if values.get(name) is not None:
            words += [api.flag_text(api.param("keep", name)), f"{values[name]:g}"]
    return " ".join(words + ([api.flag_text(api.param("keep", "dry"))] if len(words) > 2 + len(values.get("camera", []))
                             else []))


class _Log:
    """A logger for keep.enforce that writes the server's lines."""
    def info(self, text):
        log_line(text)
    warning = error = debug = info


def keep_rules(server, config, every_s=None):
    """The server's own part of `sara keep`: every hour the rules of the cameras that do not enforce theirs
    themselves (cams.keep_unattended), on a thread of its own, until the server stops."""
    from . import keep
    every_s = keep.HOUR_S if every_s is None else every_s
    wait = min(60.0, every_s)                   # the first a minute after the start, then every hour
    while not server.stopping.wait(wait):
        wait = every_s
        try:
            cams.keep_unattended(config, log=_Log())
        except Exception as e:                  # never the server's end: said, and tried again in an hour
            log_line(f"keep: {type(e).__name__}: {e}")


def with_suppressed(fn):
    try:
        fn()
    except OSError:
        pass


def log_line(text):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + text, file=sys.stderr, flush=True)


def tls_context(cert, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx


def network_note(bind, tls):
    """What the owner is told when the server listens beyond this computer; None on the loopback."""
    if is_loopback(bind):
        return None
    if tls is None:
        return (f"warning: listening on {bind} without --cert/--key: the token, the pictures and the videos cross "
                f"the network unencrypted; anyone on the way can read them and use the token.")
    return f"listening on {bind}: every computer that reaches this one can ask; the token is what keeps them out."


def main(tokens, config):
    """`sara serve [--bind ADDRESS] [--port PORT] [--cert FILE --key FILE]` -> exit code."""
    opts = {"--bind": "127.0.0.1", "--port": str(api.HTTP_PORT), "--cert": None, "--key": None}
    notes = False
    tokens = list(tokens)
    while tokens:
        t = tokens.pop(0)
        if t in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        if t == "--notes":
            notes = True
            continue
        name, eq, value = t.partition("=")
        if name not in opts:
            print(f"sara serve: unknown option {t!r}\n\n{USAGE}", end="", file=sys.stderr)
            return 2
        if not eq:
            if not tokens:
                print(f"sara serve: {name} needs a value", file=sys.stderr)
                return 2
            value = tokens.pop(0)
        opts[name] = value
    try:
        port = int(opts["--port"])
        if not 0 <= port <= 65535:
            raise ValueError
    except ValueError:
        print(f"sara serve: --port takes a number from 1 to 65535, not {opts['--port']!r}", file=sys.stderr)
        return 2
    if bool(opts["--cert"]) != bool(opts["--key"]):
        print("sara serve: --cert and --key come together (the certificate and its private key, PEM)",
              file=sys.stderr)
        return 2
    cams.load(config, quiet=True)               # cameras.ini missing or broken: said now, not at the first request
    tls = None
    if opts["--cert"]:
        try:
            tls = tls_context(opts["--cert"], opts["--key"])
        except (OSError, ssl.SSLError) as e:
            print(f"sara serve: the certificate cannot be used: {e}", file=sys.stderr)
            return 2
    token, path, made = load_token()
    bind = opts["--bind"]
    try:
        server = Server((bind, port), config, token, tls, log=log_line, notes=notes)
    except OSError as e:
        print(f"sara serve: cannot listen on {bind} port {port}: {e.strerror or e}", file=sys.stderr)
        return 1
    host = f"[{bind}]" if ":" in bind else bind
    base = f"{'https' if tls else 'http'}://{host}:{server.server_address[1]}"
    print(f"sara serve: {base}{api.HTTP_PREFIX}  (the cameras of {os.path.abspath(config)})", flush=True)
    print(f"  token: {'made now and ' if made else ''}kept in {path} (send it as \"Authorization: Bearer TOKEN\")",
          flush=True)
    print(f"  give an agent the address, the token and the manual: {base}{api.HTTP_PREFIX}/manual", flush=True)
    note = network_note(bind, tls)
    if note:
        print(f"  {note}", flush=True)
    print("  notes: " + ("taken (--notes): whoever has the token can write them into the cameras' event files" if notes
                         else "refused (it only reads; --notes takes them)"), flush=True)
    print(f"  mcp: {base}{api.MCP_PATH} answers MCP (Model Context Protocol), with the same token; tools: "
          + ", ".join(t["name"] for t in api.tools(notes)), flush=True)
    threading.Thread(target=keep_rules, args=(server, config), name="keep", daemon=True).start()
    print("  keep: the `sara keep` rules of cameras that do not run are enforced from here every hour", flush=True)
    if os.name != "nt":
        signal.signal(signal.SIGTERM, _interrupt)     # SIGTERM ends it as Ctrl-C does: quietly, streams with a trailer
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.stopping.set()
        server.server_close()
        server.let_streams_end()
    return 0


def _interrupt(sig, frame):
    raise KeyboardInterrupt
