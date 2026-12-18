"""A request `sara serve` answers without reading its body (a wrong token, type or size) gets its answer every time,
over HTTPS too: the server shuts its writing side and drops what still comes (serve.DRAIN_S, serve.DRAIN_BYTES)
before it closes, where a close with bytes unread would send a reset that, behind TLS, loses the answer."""
import http.client
import shutil
import socket
import ssl
import subprocess
import threading
import time
from urllib.parse import urlsplit

import pytest

from sara import api
from sara import serve
from api_world import TOKEN


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import api_world
    return api_world.World(tmp_path_factory.mktemp("world"))


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("no openssl to make a test certificate")
    folder = tmp_path_factory.mktemp("cert")
    cert, key = folder / "cert.pem", folder / "key.pem"
    r = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj",
                        "/CN=127.0.0.1", "-keyout", str(key), "-out", str(cert)], capture_output=True)
    if r.returncode or not cert.exists():
        pytest.skip("openssl could not make a test certificate")
    return serve.tls_context(str(cert), str(key))


def handlers():
    return sum("process_request_thread" in t.name for t in threading.enumerate())


NOTE = f"{api.HTTP_PREFIX}/cameras/gate/note"
CASES = [   # (path, token, content type, body, the status)
    (api.MCP_PATH, "not-the-token", "application/json", b'{"jsonrpc": "2.0", "id": 1, "method": "ping"}', 401),
    (api.MCP_PATH, TOKEN, "text/plain", b'{"jsonrpc": "2.0", "id": 1, "method": "ping"}', 400),
    (api.MCP_PATH, TOKEN, "application/json", b"x" * 70000, 400),
    (NOTE, "not-the-token", serve.FORM, b"kind=fox&by=walker&text=AB-1", 401),
    (NOTE, TOKEN, "text/plain", b"kind=fox&by=walker&text=AB-1", 400),
    (NOTE, TOKEN, serve.FORM, b"x" * 70000, 400),
]


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_every_refused_post_gets_its_answer(world, request, scheme):
    context = None
    if scheme == "https":
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    with world.serving(tls=request.getfixturevalue("tls") if scheme == "https" else None, notes=True):
        u = urlsplit(world.address)
        for path, token, kind, body, want in CASES:
            got = []
            for _ in range(20):
                c = (http.client.HTTPSConnection(u.hostname, u.port, context=context, timeout=10) if context else
                     http.client.HTTPConnection(u.hostname, u.port, timeout=10))
                try:
                    c.request("POST", path, body=body, headers={"Authorization": f"Bearer {token}",
                                                                "Content-Type": kind})
                    r = c.getresponse()
                    r.read()
                    got.append(r.status)
                except OSError as e:
                    got.append(type(e).__name__)
                finally:
                    c.close()
            assert got == [want] * 20, (scheme, path, kind, len(body), got)


def raw_head(world, content_length):
    u = urlsplit(world.address)
    s = socket.create_connection((u.hostname, u.port), timeout=10)
    s.sendall(f"POST {api.MCP_PATH} HTTP/1.1\r\nHost: {u.netloc}\r\nAuthorization: Bearer not-the-token\r\n"
              f"Content-Type: application/json\r\nContent-Length: {content_length}\r\n\r\n".encode())
    return s


def test_a_body_that_never_comes_is_answered_at_once_and_holds_the_server_only_for_the_bound(world):
    with world.serving():
        before = handlers()
        t0 = time.monotonic()
        with raw_head(world, 1 << 20) as s:                         # 1 MiB declared, nothing sent
            got = b""
            while chunk := s.recv(65536):                           # (the server shuts its side after the answer)
                got += chunk
            answered = time.monotonic() - t0
            assert got.startswith(b"HTTP/1.0 401") and answered < 1, (got[:80], answered)
            while handlers() > before and time.monotonic() - t0 < serve.DRAIN_S + 3:
                time.sleep(0.05)
            freed = time.monotonic() - t0
        assert handlers() == before and freed < serve.DRAIN_S + 1 < serve.READ_S, freed


def test_a_sender_that_goes_on_past_the_bound_is_cut_off(world):
    with world.serving():
        with raw_head(world, 64 << 20) as s:                        # 64 MiB declared, and sent
            t0, sent, error = time.monotonic(), 0, None
            block = b"x" * 65536
            try:
                while sent < 64 << 20 and time.monotonic() - t0 < 10:
                    s.sendall(block)
                    sent += len(block)
            except OSError as e:
                error = e
    assert error is not None and sent < 64 << 20, (sent, time.monotonic() - t0)
    assert time.monotonic() - t0 < serve.DRAIN_S + 3
