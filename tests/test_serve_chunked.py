"""`sara serve` takes a request body in chunks (Transfer-Encoding: chunked) as it takes one with its Content-Length:
at /mcp and in the form of a note.  Raw sockets against the world's server, every read bounded."""
import json
import socket
import time
from urllib.parse import urlsplit

import pytest

from sara import api
from sara import mcp
from sara import serve
from api_world import TOKEN
from test_mcp import MODERN, call, headers_of, request


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import api_world
    return api_world.World(tmp_path_factory.mktemp("world"))


@pytest.fixture(autouse=True)
def fast_notes(monkeypatch):
    monkeypatch.setenv("SARA_NOTES_PER_S", "100000")


def chunked(data, sizes=None, upper=False, extension="", trailer=b""):
    """`data` in chunks of `sizes` (the rest in one), then the last chunk and its trailers."""
    out, i = b"", 0
    for n in list(sizes or []) + [len(data)]:
        part = data[i:i + n]
        if not part:
            continue
        size = format(len(part), "X" if upper else "x")
        out += f"{size}{extension}\r\n".encode() + part + b"\r\n"
        i += len(part)
    return out + b"0\r\n" + trailer + b"\r\n"


def raw(world, path, headers, parts=(), shut=False, timeout=15):
    """POST to the world's server over a socket of its own: the request line and `headers`, then each of `parts`
    as a write of its own (a number: a pause of that many seconds) -> (status, {header: value}, body bytes, seconds from the first write to the reply's
    end).  `shut`: the writing side is shut down after the parts (the input ends)."""
    u = urlsplit(world.address)
    head = f"POST {path} HTTP/1.1\r\nHost: {u.netloc}\r\nAuthorization: Bearer {TOKEN}\r\n"
    head += "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
    with socket.create_connection((u.hostname, u.port), timeout=timeout) as s:
        t0 = time.monotonic()
        s.sendall(head.encode())
        for p in parts:
            time.sleep(p if isinstance(p, float) else 0.02)     # (each a write of its own, seen apart)
            if not isinstance(p, float):
                s.sendall(p)
        if shut:
            s.shutdown(socket.SHUT_WR)
        got = b""
        try:
            while chunk := s.recv(65536):
                got += chunk
        except ConnectionResetError:
            pass
        took = time.monotonic() - t0
    head, _, body = got.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    assert lines[0].startswith("HTTP/1."), got[:200]
    fields = dict(x.split(": ", 1) for x in lines[1:] if ": " in x)
    return int(lines[0].split()[1]), fields, body, took


def mcp_chunked(world, msg, version=MODERN, **kw):
    """A message to /mcp in chunks -> (status, the JSON body or None, seconds)."""
    h = dict(headers_of(msg, version), **{"Transfer-Encoding": "chunked"})
    status, fields, body, took = raw(world, api.MCP_PATH, h, [chunked(json.dumps(msg).encode(), **kw)])
    assert "Content-Length" in fields and int(fields["Content-Length"]) == len(body)     # (answers as before)
    return status, json.loads(body) if body.strip() else None, took


def refused(world, headers, parts=(), shut=False, path=None):
    """A body /mcp refuses -> its message; the refusal comes at once."""
    h = dict({"Content-Type": "application/json"}, **headers)
    status, _, body, took = raw(world, path or api.MCP_PATH, h, parts, shut=shut)
    assert status == 400 and took < 5, (status, body, took)
    reply = json.loads(body)
    assert reply["error"]["code"] == mcp.INVALID_REQUEST
    return reply["error"]["message"]


def test_a_body_in_chunks_at_mcp_is_read_as_a_whole(world):
    msg = request("tools/list")
    with world.serving():
        status, body, _ = mcp_chunked(world, msg)                                   # one chunk
        assert status == 200 and body["result"]["tools"] == api.tools()
        msg = call("sara_manual", {"page": "mcp ü"}, rid=2)                         # (a page that is not there)
        data = json.dumps(msg, ensure_ascii=False).encode()
        cut = data.index("ü".encode()) + 1                                          # in the middle of the ü
        for kw in ({"sizes": [1, 7, cut - 8]}, {"sizes": [3, 1, 200], "upper": True},
                   {"sizes": [16], "extension": ";name=value"}, {"trailer": b"X-Trailer: 1\r\nX-Other: two\r\n"}):
            h = dict(headers_of(msg), **{"Transfer-Encoding": " Chunked "})
            status, fields, body, _ = raw(world, api.MCP_PATH, h, [chunked(data, **kw)])
            r = json.loads(body)
            assert status == 200 and r["id"] == 2 and r["result"]["isError"], (kw, r)
            assert r["result"]["structuredContent"]["error"] == "not_found", kw
        status, body, _ = mcp_chunked(world, request("tools/list", version=None), version=None)  # the legacy era
        assert status == 200 and body["result"]["tools"] == api.tools()


def test_a_call_that_waits_is_not_ended_by_the_rest_of_its_chunked_body(world):
    """Nothing of the body is left on the connection (the trailers included): a call that waits takes anything
    readable there for the caller's end."""
    msg = call("sara_events", {"camera": ["gate"], "wait": 1})
    data = chunked(json.dumps(msg).encode(), sizes=[5, 5], trailer=b"X-Trailer: 1\r\n")
    cut = data.index(b"\r\n0\r\n") + 5                     # the trailers come a moment after the last chunk
    with world.serving():
        status, fields, body, took = raw(world, api.MCP_PATH, dict(headers_of(msg), **{"Transfer-Encoding": "chunked"}),
                                         [data[:cut], 0.3, data[cut:]])
    assert status == 200 and took >= 1.2, (body, took)
    r = json.loads(body)["result"]
    assert not r["isError"] and r["structuredContent"]["replies"][0]["error"] == "timeout"


def test_a_body_in_chunks_that_cannot_be_taken_is_refused_at_once(world):
    with world.serving():
        message = refused(world, {"Transfer-Encoding": "chunked"}, [b"%x\r\n" % (mcp.BODY_BYTES + 1)])
        assert f"{mcp.BODY_BYTES} bytes at most" in message and "in chunks" in message
        message = refused(world, {"Transfer-Encoding": "chunked"}, [b"3000\r\n" + b"x" * 0x3000 + b"\r\n",
                                                                    b"%x\r\n" % (mcp.BODY_BYTES - 0x3000 + 1)])
        assert f"{mcp.BODY_BYTES} bytes at most" in message
        assert "hex" in refused(world, {"Transfer-Encoding": "chunked"}, [b"zz\r\n"])
        assert "hex" in refused(world, {"Transfer-Encoding": "chunked"}, [b"-5\r\n"])
        assert "ended before" in refused(world, {"Transfer-Encoding": "chunked"}, [b"10\r\n{\"jsonrpc\""], shut=True)
        assert "ended before" in refused(world, {"Transfer-Encoding": "chunked"}, [b"2\r\n{}\r\n"], shut=True)
        assert "CRLF" in refused(world, {"Transfer-Encoding": "chunked"}, [b"2\r\n{}xx"])
        assert f"{serve.CHUNK_LINE} bytes" in refused(world, {"Transfer-Encoding": "chunked"},
                                                      [b"1;" + b"e" * serve.CHUNK_LINE + b"\r\n"])
        assert "both" in refused(world, {"Transfer-Encoding": "chunked", "Content-Length": "2"})
        message = refused(world, {"Transfer-Encoding": "gzip, chunked"})
        assert "Transfer-Encoding: chunked" in message and "gzip" in message
        assert "Transfer-Encoding: chunked" in refused(world, {"Transfer-Encoding": "identity"})
        data = json.dumps(request("tools/list")).encode()                         # with its Content-Length: as before
        status, _, body, _ = raw(world, api.MCP_PATH, dict(headers_of(request("tools/list")),
                                                          **{"Content-Length": str(len(data))}), [data])
        assert status == 200 and json.loads(body)["result"]["tools"] == api.tools()


def test_a_note_s_form_in_chunks(world):
    path = f"{api.HTTP_PREFIX}/cameras/gate/note"
    form = {"Content-Type": serve.FORM, "Transfer-Encoding": "chunked"}
    with world.serving(notes=True):
        status, _, body, _ = raw(world, path, form, [chunked(b"kind=fox&by=walker&text=AB-77", sizes=[4, 1])])
        reply = json.loads(body.splitlines()[0])
        assert status == 200 and reply["ok"] and reply["note"]["text"] == "AB-77", reply
        status, _, body, took = raw(world, path, form, [b"%x\r\n" % (serve.BODY_BYTES + 1)])
        reply = json.loads(body.splitlines()[0])
        assert status == 400 and reply["error"] == "bad_parameter" and took < 5
        assert f"{serve.BODY_BYTES} bytes at most" in reply["message"] and "in chunks" in reply["message"]
