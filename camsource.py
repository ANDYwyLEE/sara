"""A camera's source as Sara opens it: what an address may show of itself (mask), the connection's time limit
(SARA_TIMEOUT), the options a network source is opened with, what a capture device is, and the plain TCP probe
that finds a camera that does not answer before av.open() waits for it.  The camera's reader (videoworker.py)
uses them; no Qt and no PyAV here."""
import errno
import logging
import os
import re
import selectors
import socket
import threading
import time
from urllib.parse import urlparse

from util import LINUX, MAC, WSL, mask_url

# schemes whose host is probed with a plain TCP connect before av.open(), and their default ports
PROBE_PORTS = {"rtsp": 554, "rtsps": 322, "rtmp": 1935, "rtmps": 443, "http": 80, "https": 443, "tcp": None}
CONNECT_IN_PROGRESS = {errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, getattr(errno, "WSAEWOULDBLOCK", 10035)}
TRACE = 5                       # logsync.TRACE_LEVEL (logsync imports PyAV, so it is not imported here)


def mask(url) -> str:
    """mask_url(), plus URLs whose password contains '/' or '@' (mask_url cannot see where such a
    password ends): everything before the last '@' of the address is hidden."""
    s = mask_url(url)
    head, sep, rest = s.partition("://")
    if sep and "@" in rest:
        userinfo, _, tail = rest.rpartition("@")
        if not re.fullmatch(r"[^:/@]*(:\*\*\*)?", userinfo):
            return f"{head}://***@{tail}"
    return s


_bad_timeout_warned = False

def timeout_us(environ=None) -> int:
    """SARA_TIMEOUT in microseconds (default 5 s for camera input); a malformed value warns once.  `environ`:
    the camera's environment where it is not this process's (cameras.ini's [env] on top of it)."""
    global _bad_timeout_warned
    v = (os.environ if environ is None else environ).get("SARA_TIMEOUT", "5000000")
    try:
        return max(1, int(v))
    except ValueError:
        if not _bad_timeout_warned:
            _bad_timeout_warned = True
            logging.warning(f"[VideoWorker] SARA_TIMEOUT={v!r} is not a number of microseconds; using 5 s")
        return 5_000_000


def conn_options(url, environ=None):
    """The options a network source is opened with: TCP for RTSP, and SARA_TIMEOUT for its I/O."""
    s = str(timeout_us(environ))
    logging.log(TRACE, f"[VideoWorker] SARA_TIMEOUT={s}")
    options = {}
    if not url: return options
    if url.startswith('rtsp'):
        options['rtsp_transport'] = 'tcp'
        options['timeout'] = s      # rtsp demuxer: socket I/O timeout (us), passed on to its TCP connection
        options['rw_timeout'] = s
    elif url.startswith(('rtmp', 'srt', 'http', 'tcp', 'udp')):
        options['rw_timeout'] = s
    return options


def timeout_seconds(environ=None) -> float:
    return max(1.0, timeout_us(environ) / 1_000_000)


def device_source(src: str):
    """Map capture-device inputs to (file, format). Returns (None, None) for an unusable spec.
       '0'                      -> /dev/video0 (v4l2) | 0:none (avfoundation)
       v4l2:///dev/video2       -> explicit format
       dshow://video=Camera     -> Windows DirectShow (device *name* required)
       avfoundation://0         -> macOS"""
    if src.isdigit():
        if LINUX or WSL: return f"/dev/video{src}", "v4l2"
        if MAC: return f"{src}:none", "avfoundation"
        return None, None
    m = re.match(r'^(v4l2|video4linux2|dshow|avfoundation|gdigrab|x11grab)://(.*)$', src)
    if m:
        return m.group(2), m.group(1)
    return src, None


def strerror(code: int) -> str:
    # socket.errorTab: Windows' WSA error texts (os.strerror() does not know them)
    return getattr(socket, "errorTab", {}).get(code) or os.strerror(code)


# ---------------------------------------------------------------------- the TCP probe

class BadURL(ValueError):
    """host:port cannot be read from the address (a password with an unencoded / ? # [ ]): no probe."""


def probe_target(url):
    """(host, port) the probe connects to; None where it does not apply (devices, udp, srt, files); BadURL
    where the address cannot be read (Python's error text would hold a piece of the password: not raised on)."""
    try:
        p = urlparse(url)
        scheme, host = p.scheme, p.hostname
        port = p.port if scheme in PROBE_PORTS and host else None
    except ValueError:
        raise BadURL() from None
    if scheme not in PROBE_PORTS or not host:
        return None
    port = port or PROBE_PORTS[scheme]
    return (host, port) if port else None


def lookup(host, port, deadline, going=lambda: True):
    """getaddrinfo() that the deadline and going() can abandon (a DNS lookup cannot be interrupted).
    Returns (infos, None), (None, reason), or (None, None) when going() said no."""
    box = {}
    done = threading.Event()
    def run():
        try:
            box["r"] = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except Exception as e:      # OSError, UnicodeError for an invalid name
            box["e"] = e
        finally:
            done.set()
    threading.Thread(target=run, name="sara-dns", daemon=True).start()
    while not done.wait(0.25):
        if not going():
            return None, None
        if time.monotonic() >= deadline:
            return None, f"{host}: name lookup timed out"
    if "e" in box:
        e = box["e"]
        return None, f"{host}: {getattr(e, 'strerror', None) or e}"
    return box["r"], None


def probe_tcp(host, port, budget_s, going=lambda: True):
    """TCP connect to host:port, in 0.5 s slices so that going() can end it.  None = it answers; otherwise a
    short reason.  Every address of the host is tried at once, so a dead IPv6 address does not hide a working
    IPv4 one.  A host whose addresses all refuse or are unroutable is reported at once, a silent one after
    budget_s."""
    deadline = time.monotonic() + budget_s
    infos, reason = lookup(host, port, deadline, going)
    if infos is None:
        return reason
    sel = selectors.DefaultSelector()
    pending = []
    errors = []
    try:
        for family, stype, proto, _, addr in infos:
            try:
                sock = socket.socket(family, stype, proto)
            except OSError as e:
                errors.append(e.strerror or str(e))
                continue
            sock.setblocking(False)
            rc = sock.connect_ex(addr)
            if rc == 0:
                sock.close()
                return None
            if rc in CONNECT_IN_PROGRESS:
                sel.register(sock, selectors.EVENT_WRITE)
                pending.append(sock)
            else:
                errors.append(strerror(rc))        # refused, no route, ...
                sock.close()
        while pending and going():
            left = deadline - time.monotonic()
            if left <= 0:
                break
            for key, _ in sel.select(min(0.5, left)):
                sock = key.fileobj
                rc = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if rc == 0:
                    return None
                errors.append(strerror(rc))
                sel.unregister(sock)
                pending.remove(sock)
                sock.close()
    finally:
        for sock in pending:
            sock.close()
        sel.close()
    if pending or not errors:
        return f"{host}:{port} does not answer"
    return f"{host}:{port}: {errors[-1]}"
