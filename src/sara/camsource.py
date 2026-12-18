"""A camera's source as Sara opens it, and a still read straight from it.

The rules of a source, shared by the camera's reader (videoworker.py) and by `sara look` of a camera that does
not run: what an address may show of itself (mask), the connection's time limit (SARA_TIMEOUT), the options a
network source is opened with, what a capture device is, and the plain TCP probe that finds a camera that does
not answer before av.open() waits for it.

still(): `sara look ID` of a camera that is in cameras.ini and does not run.  The launcher connects to the
camera's source itself, in its own process: it reads to the first key picture (the video alone), disconnects,
and makes the still of that picture with what makes stills of memory and of the recordings (recent.look_kept).
No camera process is started and nothing is written but the JPEG.  Only the video's packets are used.  An RTSP source is opened with short probing:
the session description gives codec, size, pixel format and parameter sets at once, and FFmpeg's analysis of
the first packets (3 to 5 s of a 10 fps camera, for a frame rate a still does not need) is left out.

No Qt here, and PyAV is imported when a still is read: the launcher answers running cameras without either."""
import errno
import logging
import os
import re
import selectors
import socket
import threading
import time
from urllib.parse import urlparse

from .util import LINUX, MAC, WSL, mask_url

# schemes whose host is probed with a plain TCP connect before av.open(), and their default ports
PROBE_PORTS = {"rtsp": 554, "rtsps": 322, "rtmp": 1935, "rtmps": 443, "http": 80, "https": 443, "tcp": None}
CONNECT_IN_PROGRESS = {errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, getattr(errno, "WSAEWOULDBLOCK", 10035)}
# An RTSP source of a still is opened with these, unless the camera's own --ffmpeg sets them: av.open() took
# 0.15 to 0.21 s in place of 3 to 5 s on a 1080p camera that sends 10 pictures a second (December 2026)
SHORT_PROBE = {"probesize": "32", "analyzeduration": "0", "fpsprobesize": "0"}
# (RTSP's allowed_media_types=video, which leaves the camera's sound out of the session, was measured too: the first
# picture came as soon as without it, 0.12 to 0.31 s against 0.06 to 0.30 s for a camera with sound; not used)
SHORT_SCHEMES = ("rtsp://", "rtsps://")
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


def without_address(text) -> str:
    """A message with every address in it (scheme://...) said as "an address": no reply carries one, masked or
    not (a host, a path and a stream key are the owner's too)."""
    return re.sub(r"\b[a-z][a-z0-9+.-]*://\S*", "an address", mask(text), flags=re.I)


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


# ---------------------------------------------------------------------- a still of a camera that does not run

def source_of(tokens):
    """(the camera's source, its --ffmpeg) from the options cameras.ini gives it (cams.camera_args: [defaults]
    opts, its own opts, its name and URL), read as the camera's process reads them (saraargs); only these two
    concern reaching and reading the source.  ValueError where the options cannot be read."""
    import contextlib
    import io
    from . import saraargs
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            args, _ = saraargs.build_parser().parse_known_args(_ffmpeg_kept(tokens))
    except SystemExit:
        why = mask(err.getvalue().strip().splitlines()[-1] if err.getvalue().strip() else "")
        raise ValueError(why.split(": error: ", 1)[-1] or "its options cannot be read") from None
    return args.url, args.ffmpeg or ""


def _ffmpeg_kept(tokens):
    """What SaraParser.parse_args does before argparse sees them: --ffmpeg's value may begin with '-'."""
    out, i = [], 0
    while i < len(tokens):
        if tokens[i] == "--ffmpeg" and i + 1 < len(tokens):
            out.append(f"--ffmpeg= {tokens[i + 1]}")
            i += 2
        else:
            out.append(tokens[i])
            i += 1
    return out


def open_plan(src, ffmpeg="", short=True, environ=None):
    """How the source is opened: (file, format or None, options, a capture device?, short probing?), or
    LookError for a capture device that needs a name.  The options are the camera reader's (conn_options,
    then the input side of the camera's --ffmpeg); an RTSP source gets SHORT_PROBE where the camera's own
    --ffmpeg does not set them.  Nothing of the camera's decoder, recording or streaming."""
    from .ffparser import FFmpegParser
    from .recent import LookError
    file, fmt = device_source(src)
    if file is None:
        raise LookError(f"the capture device {src!r} needs a name on this platform, e.g. "
                        f"-i \"dshow://video=Integrated Camera\"", "failed")
    device = bool(fmt)
    ffo = FFmpegParser.parse(ffmpeg)
    options = conn_options(src, environ)
    options.update(ffo.open)
    if not fmt and ffo.in_fmt:
        fmt = ffo.in_fmt
    rtsp = file.lower().startswith(SHORT_SCHEMES) and fmt in (None, "rtsp")
    shortened = bool(rtsp and short)
    if shortened:
        for k, v in SHORT_PROBE.items():
            options.setdefault(k, v)
    return file, fmt, options, device, shortened


def open_input(file, fmt, options, timeout):
    """av.open() of the source (the tests' world stands in for it)."""
    import av
    kwargs = {"options": dict(options), "timeout": timeout}
    if fmt:
        kwargs["format"] = fmt
    return av.open(file, **kwargs)


def probe(file, budget_s):
    """(None, None) where the host answers or no probe applies; else (the reason, probe_tcp's, and the
    (host, port) it was about)."""
    try:
        target = probe_target(file)
    except BadURL:
        return None, None           # av.open() says what is wrong with it
    if target is None:
        return None, None
    try:
        return probe_tcp(target[0], target[1], budget_s), target
    except Exception as e:          # the probe is an optimisation: av.open() is the judge
        logging.debug(f"probe skipped: {type(e).__name__}")
        return None, None


def resolve(cid, url, deadline):
    """A brand shortcut (onvif:// hik:// ...) as the camera's reader resolves it -> rtsp://...; any other source
    as it is.  LookError where its address cannot be found."""
    from .auth import shortcut_scheme
    if shortcut_scheme(url) is None:
        return url
    from .auth import resolve_input_uri, last_failure
    from .recent import LookError
    try:
        found = resolve_input_uri(url, should_stop=lambda: time.monotonic() > deadline, quiet=True)
    except Exception as e:
        found, why = None, f"{type(e).__name__}"
    else:
        why = last_failure() or "no answer"
    if not found:
        raise LookError(f"{cid}'s address could not be found: {without_address(why)[:160]}", "failed")
    return found


def _unreachable(cid, reason, target, budget_s):
    """The words of a probe that failed, without the address: not the host, not the port (the camera's own)."""
    host, port = target
    if not reason.startswith(f"{host}:{port}"):                 # the name of the host was not found
        why = reason[len(host) + 2:] if reason.startswith(f"{host}: ") else "?"
        return (f"the name of {cid}'s host was not found in {budget_s:.0f} s." if why == "name lookup timed out" else
                f"the name of {cid}'s host cannot be looked up ({why.rstrip('.')}).")
    if reason.endswith(" does not answer"):
        return f"{cid} does not answer at its address in {budget_s:.0f} s (switched off, or not on this network?)."
    why = reason.rsplit(": ", 1)[-1]
    said = why.rstrip(".")                                      # (Windows' texts end with a full stop)
    if why == strerror(errno.ECONNREFUSED):
        return f"{cid} refuses the connection: nothing takes it at the port of its address ({said})."
    return f"{cid} cannot be reached at its address ({said})."


def _open_failed(cid, e, src, waited):
    """The message of an av.open() that failed: in words a person reads, and never the address."""
    import av
    from .util import short_err
    text = without_address(mask(short_err(e)).replace(mask(src), "its address"))
    if isinstance(e, av.error.HTTPUnauthorizedError):
        return f"{cid} refuses the user name and password of its address (401 Unauthorized)."
    if isinstance(e, av.error.HTTPForbiddenError):
        return f"{cid} refuses the request (403 Forbidden)."
    if isinstance(e, av.error.HTTPNotFoundError):
        return f"{cid} has no stream at the path of its address (404 Not Found)."
    if isinstance(e, (av.error.HTTPClientError, av.error.HTTPServerError, getattr(av.error, "HTTPError", ()))):
        return f"{cid} refuses the request for the stream of its address ({text})."
    if isinstance(e, (av.error.ExitError, av.error.TimeoutError)):
        return f"{cid} took the connection but did not answer in {waited:.0f} s."
    if isinstance(e, av.error.ConnectionRefusedError):
        return f"{cid} refuses the connection ({text})."
    return f"{cid} cannot be opened: {text}."


def still(cid, url, ffmpeg="", zoom=None, width=None, limit=60.0, short=True, environ=None):
    """(the JPEG, what it shows, the moments of its stages) of camera `cid` whose source is `url`, read now.
    What it shows is recent.look_kept's, with `source` camera, `ms` the whole time and a note; the stages are
    time.monotonic() moments: start, opened, first_packet, key, decoded, jpeg (not in the reply: for the
    measurements and the log).  LookError with failed, timeout or no_pictures; no message holds the address.

    `limit`: the whole still at most this many seconds; the connection itself has the camera reader's time
    limit (SARA_TIMEOUT, of `environ` where it is given).  A short-probed RTSP source that gives no picture is
    opened once more, with FFmpeg's normal probing, inside what is left of the limit."""
    from . import recent
    from .recent import LookError
    stages = {"start": time.monotonic()}
    deadline = stages["start"] + limit
    t_s = timeout_seconds(environ)
    src = resolve(cid, url, deadline)
    file, fmt, options, device, shortened = open_plan(src, ffmpeg, short, environ)
    if not device:
        budget = min(t_s, max(0.5, deadline - time.monotonic()))
        reason, target = probe(file, budget)
        if reason is not None:
            raise LookError(_unreachable(cid, reason, target, budget), "failed")
    try:
        data, info = _read(cid, src, file, fmt, options, device, deadline, t_s, stages, zoom, width or recent.WIDTH,
                           retry=shortened)
    except _Again as again:
        logging.debug(f"[look] {cid}: no picture with short probing ({again}); once more with normal probing")
        stages["again"] = time.monotonic()
        for k in ("opened", "first_packet", "key", "decoded"):
            stages.pop(k, None)
        file, fmt, options, device, _ = open_plan(src, ffmpeg, False, environ)
        data, info = _read(cid, src, file, fmt, options, device, deadline, t_s, stages, zoom, width or recent.WIDTH,
                           retry=False)
    info["ms"] = round((time.monotonic() - stages["start"]) * 1000)
    info["notes"] = [*info.get("notes", []), f"{cid} is not running: connected for this still"]
    return data, info, stages


class _Again(Exception):
    """The short way gave no picture: open it again with normal probing."""


def _read(cid, src, file, fmt, options, device, deadline, t_s, stages, zoom, width, retry):
    import av
    from . import recent
    from .recent import LookError, _Conn, _Kept
    left = deadline - time.monotonic()
    if left <= 0.5:
        raise LookError(f"no key picture came from {cid} in {deadline - stages['start']:.0f} s.", "timeout")
    open_s = min(t_s, left)
    # the read limit: the camera reader's for one read; the whole wait for a key picture is bounded below
    timeout = None if device else (open_s, t_s)
    refusals = (av.error.HTTPClientError, av.error.HTTPServerError, getattr(av.error, "HTTPError", ()),
                av.error.ExitError, av.error.TimeoutError, av.error.ConnectionRefusedError)
    began = time.monotonic()
    try:
        container = open_input(file, fmt, options, timeout)
    except Exception as e:
        if not device and not isinstance(e, refusals) and time.monotonic() - began >= 0.9 * open_s:
            # (FFmpeg's RTSP gives up a camera that took the connection and says nothing with "Invalid data")
            raise LookError(f"{cid} took the connection but did not answer in {open_s:.0f} s.", "failed") from None
        if retry and not isinstance(e, refusals):
            raise _Again(without_address(str(e))) from None
        raise LookError(_open_failed(cid, e, src, open_s), "failed") from None
    stages["opened"] = time.monotonic()
    try:
        videos = container.streams.video
        if not videos:
            raise LookError(f"{cid}'s source has no video.", "no_pictures")
        stream = videos[0]
        ctx = stream.codec_context
        if ctx.codec is None or not getattr(ctx.codec, "name", None):
            if retry:
                raise _Again("the video's codec is not known")
            raise LookError(f"{cid}'s video is in a codec this FFmpeg build cannot decode.", "no_pictures")
        conn = _Conn(stream)
        key = None
        wait_until = deadline - (0 if device else t_s)      # (a read may take t_s: the whole stays inside limit)
        try:
            for packet in container.demux(stream):
                if packet.size == 0:
                    continue                                    # (the demuxer's end)
                now = time.monotonic()
                stages.setdefault("first_packet", now)
                if packet.is_keyframe:
                    key = _Kept(time.time(), True, bytes(packet), conn)
                    stages["key"] = now
                    break
                if now > wait_until:
                    break
        except (av.error.ExitError, av.error.TimeoutError):
            waited = time.monotonic() - stages["opened"]
            raise LookError(f"{cid} stopped sending: no picture came for {t_s:.0f} s ({waited:.0f} s after it "
                            f"was connected).", "timeout") from None
        except av.error.EOFError:
            pass
        except av.error.FFmpegError as e:
            from .util import short_err
            raise LookError(f"{cid}'s stream broke off: {without_address(short_err(e))}.", "failed") from None
        if key is None:
            waited = time.monotonic() - stages["start"]
            if "first_packet" in stages and time.monotonic() >= wait_until:
                raise LookError(f"no key picture came from {cid} in {waited:.0f} s: a camera sends one every "
                                f"few seconds, one with a longer key picture interval needs that long.", "timeout")
            raise LookError(f"{cid}'s source ended without a key picture.", "no_pictures")
    finally:
        container.close()                                       # disconnected before the picture is decoded

    class _Decoded:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            stages["decoded"] = time.monotonic()

    try:
        data, info = recent.look_kept([key], zoom=zoom, width=width, now=time.time(), asked=_Decoded())
    except LookError as e:
        if retry and e.code == "no_pictures" and key.conn.codec not in recent.NO_SOFTWARE:
            raise _Again(str(e)) from None
        raise LookError(f"{cid}'s key picture gave no picture here: {e}" if "decoder made no picture" not in str(e)
                        else f"the decoder made no picture of {cid}'s key picture.", "no_pictures") from None
    stages["jpeg"] = time.monotonic()
    return data, info
