"""`sara stream`: a camera's video packets, live, as a Matroska stream, for a program that decodes them itself (a
detector that watches every picture).  It opens Sara's stream in place of the camera's address and keeps its code;
the camera has one connection, Sara's, with Sara's reconnects.

In the camera's process (Relay, one per camera, beside its memory of packets, recent.Recent): the decoder's thread
hands every video packet it keeps to each reader's queue and goes on; it never waits for a reader.  Each reader has
a thread of its own that writes its packets, as they came, into its connection: the camera's control channel
(control.py), which the launcher's `sara stream` copies to its standard output and `sara serve` into an HTTP reply.
A reader that falls more than BEHIND_S behind is dropped: its queue is emptied at once and it is told why, as far
as it reads on.  So a reader that is slow, stalls or vanishes costs the camera nothing but its own queue.

The stream is made here, once per reader: FFmpeg's Matroska header (written by PyAV from the connection's own
stream: CodecPrivate as FFmpeg writes it, the date), then one Cluster per packet, written by hand.  (FFmpeg's
muxer gives a packet out only when the next one comes: a picture's interval late, 100 ms at 10 a second; it has no
call to flush through PyAV.)  A picture's timestamp is the moment its packet came less the stream's start, in
milliseconds, and the start is the Matroska date (and the tag START_T, seconds since 1970): a reader's t of a
picture is START_T + its timestamp, which is the moment `sara look --at` takes, and a hole in the camera's stream
is a hole in time.

Between the camera and the launcher the stream goes in pieces: b"D" + 4 bytes of length + bytes of the Matroska
stream; at its end b"E" + 4 bytes + a JSON object (why it ended).  Before them one JSON line, the reply."""
import json
import logging
import math
import socket
import struct
import threading
import time
from collections import deque

READERS = 4             # readers per camera at most; one more is told `busy` (each costs the camera its own copy of
                        # the stream's framing: see CHANGELOG for the measured cost per reader)
BEHIND_S = 10.0         # a reader whose next packet came this long ago (more than it asked to begin behind) is dropped
SEND_S = 30.0           # a write the reader takes nothing of for this long ends its stream (after BEHIND_S: the reader
                        # that reads on is told why it was dropped)
WAIT_KEY_S = 10.0       # a stream asked for before the camera's first key picture waits this long for it
PIECE = 256 << 10       # bytes written at once at most (what is queued goes in one write)
DATA, END, SOUND = b"D", b"E", b"A"
SOUND_WAITS = 100       # buffers of sound that wait for a listener (about 2 s); the oldest go first: sound is of now
ENDED = ("fell_behind", "changed", "stopped")
STOPPED = "the camera was stopped (its owner starts it again)"

_CLUSTER, _TIMESTAMP, _BLOCK = b"\x1f\x43\xb6\x75", b"\xe7", b"\xa3"


# ---------------------------------------------------------------------- Matroska, by hand where it pays

def _vint(n):
    """EBML's length of n bytes: the shortest of 1 to 8 bytes (all ones is "unknown", never written here)."""
    for size in range(1, 9):
        if n < (1 << (7 * size)) - 1:
            return ((1 << (7 * size)) | n).to_bytes(size, "big")
    raise ValueError(n)


def _uint(v):
    return v.to_bytes(max(1, (v.bit_length() + 7) // 8), "big")


def cluster(ms, data, key, offset_ms=0):
    """A Cluster of one SimpleBlock (track 1): `ms` the Cluster's time, `offset_ms` the picture's own time from it
    (a camera's B-frames: its pts less its dts)."""
    block = b"\x81" + struct.pack(">hB", max(-32768, min(32767, offset_ms)), 0x80 if key else 0) + data
    body = _TIMESTAMP + _vint(len(_uint(ms))) + _uint(ms) + _BLOCK + _vint(len(block)) + block
    return _CLUSTER + _vint(len(body)) + body


def cluster_ms(piece):
    """The time of a Cluster that cluster() wrote (milliseconds from the stream's start); None for other bytes."""
    if not piece.startswith(_CLUSTER) or len(piece) < 8:
        return None
    n = 1
    while n <= 8 and not piece[4] & (0x80 >> (n - 1)):
        n += 1                                  # the length of the Cluster's size
    i = 4 + n
    if piece[i:i + 1] != _TIMESTAMP:
        return None
    size = piece[i + 1] & 0x7f                  # (cluster() writes the timestamp's length in one byte)
    return int.from_bytes(piece[i + 2:i + 2 + size], "big")


def nal_lengths(data):
    """An Annex B buffer (start codes, as FFmpeg's RTSP reader gives H.264 and HEVC) as Matroska and MP4 have it:
    each NAL unit behind its length in four bytes (FFmpeg's header says four: its avcC / hvcC)."""
    i = data.find(b"\0\0\1")
    if i < 0:
        return data
    out = bytearray()
    while i >= 0:
        s = i + 3
        j = data.find(b"\0\0\1", s)
        # (zero bytes in front of a start code belong to it: a NAL unit ends with a 1 bit)
        nal = data[s:] if j < 0 else data[s:j].rstrip(b"\0")
        out += len(nal).to_bytes(4, "big")
        out += nal
        i = j
    return bytes(out)


def needs_lengths(conn):
    """Do this connection's packets go into Matroska with their lengths in place of start codes?  Where FFmpeg's
    header turns parameter sets in Annex B into an avcC / hvcC (H.264, HEVC with them out of band).  Without any
    out of band the header names none, and a decoder reads the packets' own start codes."""
    return conn.codec in ("h264", "hevc") and bool(conn.extradata) and conn.extradata[0] != 1


def same_stream(a, b):
    """Can a stream begun with connection a go on with connection b's packets?  The same codec, size and
    parameter sets out of band: what the header told the reader."""
    return a is b or (a.codec, a.width, a.height, a.extradata) == (b.codec, b.width, b.height, b.extradata)


def header(conn, start):
    """FFmpeg's Matroska header for this connection's stream (_Conn, recent.py), dated `start` (seconds since
    1970): bytes up to the first Cluster."""
    import io
    import av
    if conn.cam is None or conn.cam.template is None:
        raise ValueError(getattr(conn.cam, "why", None) or f"the camera's {conn.codec} cannot be written as it is")
    buf = io.BytesIO()
    out = av.open(buf, "w", format="matroska", options={"live": "1"})
    # opaque: by the codec, not by the decoder's name (an AV1 stream's is libdav1d, which no writer knows)
    out.add_stream_from_template(conn.cam.template, opaque=True)
    whole = int(start)
    out.metadata["creation_time"] = (time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(whole)) +
                                     f".{int(round((start - whole) * 1e6)) % 1000000:06d}Z")
    out.metadata["START_T"] = f"{start:.3f}"
    out.start_encoding()
    data = buf.getvalue()
    del out                             # never closed: what closing writes is not this stream's
    return data


# ---------------------------------------------------------------------- the camera's side

class _Reader:
    """One stream: its queue, filled by the decoder's thread, and the thread that writes it."""

    def __init__(self, relay, sock, allowed):
        self.relay, self.sock, self.allowed = relay, sock, allowed
        self.q = deque()
        self.wake = threading.Event()
        self.idle = threading.Event()       # its queue is empty and it waits (tests)
        self.ended = None                   # (code, message) once it is to end
        self.sent, self.last_t = 0, None

    def put(self, kept, now):
        """The decoder's thread: a packet into the queue, and nothing that can wait."""
        if self.ended is not None:
            return
        self.q.append(kept)
        self.idle.clear()
        try:
            oldest = self.q[0].t
        except IndexError:                  # its thread took the packet meanwhile
            oldest = kept.t
        if now - oldest > self.allowed:
            self.q.clear()
            self.end("fell_behind", f"the reader did not keep up: it was more than {self.allowed:.0f} s behind the "
                                    f"camera; open the stream again (a reader takes each picture as it comes)")
        self.wake.set()

    def end(self, code, message):
        if self.ended is None:
            self.ended = (code, message)
            self.wake.set()


class Relay:
    """The readers of one camera's stream.  `recent` is the camera's memory (recent.Recent): its lock is the one
    the decoder's thread hands packets over under, so a reader begins exactly where its history ends."""

    def __init__(self, recent):
        self.recent = recent
        self.readers = []

    def count(self):
        return len(self.readers)

    # the decoder's thread, under recent._lock
    def hand(self, kept, now):
        for r in self.readers:
            try:
                r.put(kept, now)
            except Exception as e:          # a reader's trouble ends that reader, never the camera's memory
                r.end("stopped", f"Sara could not hand the stream on: {type(e).__name__}: {e}")

    def end_all(self, code, message, wait=0.0):
        """End every stream (the camera stops); wait up to `wait` s for their last words to be written."""
        with self.recent._lock:
            readers = list(self.readers)
        for r in readers:
            r.end(code, message)
        deadline = time.monotonic() + wait
        for r in readers:
            th = getattr(r, "thread", None)
            if th is not None:
                th.join(max(0.0, deadline - time.monotonic()))

    def serve(self, sock, start=None):
        """Write one stream into `sock` (a connected socket of the control channel) until it ends: the reply
        line, then the pieces.  `start`: the moment it is to begin at (None: the newest key picture).  Returns when
        the stream is over; the caller closes the socket."""
        try:
            refused, r, history, notes = self._open(sock, start)
        except Exception as e:                  # a reply all the same: the caller never waits for one in vain
            from .api import failure
            logging.warning(f"[Relay] a stream could not begin: {type(e).__name__}: {e}")
            refused, r = failure("failed", f"Sara could not begin the stream: {type(e).__name__}: {e}"), None
        try:
            sock.settimeout(SEND_S)
            if r is None:
                sock.sendall((json.dumps(refused) + "\n").encode())
                return
            r.thread = threading.current_thread()
            self._write(r, history, notes)
        except (OSError, ValueError) as e:      # the reader left (or a write timed out: it stopped reading)
            logging.debug(f"[Relay] a stream ended: {type(e).__name__}: {e}")
        finally:
            if r is not None:
                with self.recent._lock:
                    if r in self.readers:
                        self.readers.remove(r)
                logging.info(f"[Relay] a stream ended after {r.sent} pictures"
                             + (f": {r.ended[0]}" if r.ended else "") + f"; {len(self.readers)} left")

    def _open(self, sock, start):
        """(None, the reader, the packets memory holds from its key picture on, notes) or (a failure, None, ...)."""
        from .api import failure
        deadline = time.monotonic() + WAIT_KEY_S
        while True:
            with self.recent._lock:
                kept = list(self.recent._kept)
                i = _first(kept, start)
                if i is not None and len(self.readers) < READERS:
                    now = self.recent._clock()
                    behind = max(0.0, now - kept[i].t)
                    r = _Reader(self, sock, BEHIND_S + behind)
                    self.readers.append(r)
                    break
            if len(self.readers) >= READERS:
                return failure("busy", f"this camera has {READERS} streams open, all it gives at once; ask again when "
                                       f"one has ended."), None, None, None
            if time.monotonic() >= deadline:
                return failure("no_pictures", f"no key picture has come in {WAIT_KEY_S:g} s: the camera is not "
                                              f"sending (`sara cameras` says why); ask again later."), None, None, None
            time.sleep(0.05)
        history, notes = kept[i:], []
        if start is not None and start < kept[i].t - 1.0:
            from .recent import clock_text
            notes.append(f"memory begins at {clock_text(kept[i].t)}: the stream begins there, not at "
                         f"{clock_text(start)}")
        return None, r, history, notes

    def _write(self, r, history, notes):
        first = history[0]
        # whole milliseconds, and each timestamp rounded up: START_T + timestamp is never before the packet came
        # (a moment a hair early is the picture before's to `look --at`), and at most 1 ms after it
        start, conn = math.floor(first.t * 1000) / 1000, first.conn
        try:
            head = header(conn, start)
        except Exception as e:
            from .api import failure
            logging.warning(f"[Relay] no stream can be made of this camera's video: {type(e).__name__}: {e}")
            with self.recent._lock:
                self.readers.remove(r)
            r.sock.sendall((json.dumps(failure("failed", f"this camera's video cannot be streamed as it is: "
                                                         f"{type(e).__name__}: {e}")) + "\n").encode())
            return
        reply = {"ok": True, "start": start, "codec": conn.sends, "width": conn.width,
                 "height": conn.height, "notes": notes}
        r.sock.sendall((json.dumps(reply) + "\n").encode())
        lengths = needs_lengths(conn)
        state = {"conn": conn, "last": -1, "key": False}
        buf = [DATA + struct.pack(">I", len(head)) + head]

        def take(k):
            """A packet as Matroska; None for one that does not go (it comes before a new connection's key
            picture); raises _Changed where the camera's stream is no longer the one begun."""
            if k.conn is not state["conn"]:
                if not same_stream(state["conn"], k.conn):
                    raise _Changed(k.conn)
                state["conn"], state["key"] = k.conn, False
            if not state["key"]:
                if not k.key:
                    return None             # what a connection sends before its first key picture cannot be read
                state["key"] = True
            ms = math.ceil((k.t - start) * 1000 - 0.001)
            ms = max(ms, state["last"] + 1)     # two pictures that came in the same millisecond: 1 ms apart
            state["last"] = ms
            off = 0
            if k.pts is not None and k.dts is not None and k.tb:
                off = int(round(float((k.pts - k.dts) * k.tb) * 1000))
            data = nal_lengths(k.data) if lengths else k.data
            piece = cluster(ms, data, k.key, off)
            r.sent += 1
            r.last_t = k.t
            return DATA + struct.pack(">I", len(piece)) + piece

        try:
            for k in history:
                p = take(k)
                if p is not None:
                    buf.append(p)
                if sum(map(len, buf)) >= PIECE:
                    r.sock.sendall(b"".join(buf))
                    buf = []
            if buf:
                r.sock.sendall(b"".join(buf))
            buf = []
            history.clear()     # (serve's list too: what the memory lets go is not held for as long as this runs)
            while r.ended is None or r.q:             # (what came before the camera stopped goes out first)
                if not r.q:
                    r.idle.set()
                    if not r.wake.wait(1.0) and _gone(r.sock):
                        raise ConnectionResetError("the reader left while the camera sent nothing")
                r.wake.clear()
                size = 0
                while r.q and size < PIECE:
                    p = take(r.q.popleft())
                    if p is not None:
                        buf.append(p)
                        size += len(p)
                if buf:
                    r.sock.sendall(b"".join(buf))
                    buf = []
        except _Changed as c:
            r.end("changed", f"the camera's video changed at its reconnect ({_what(state['conn'])} -> "
                             f"{_what(c.conn)}): open the stream again")
        end = {"ended": r.ended[0], "message": r.ended[1], "to": r.last_t,
               "pictures": r.sent}
        body = json.dumps(end).encode()
        r.sock.sendall(END + struct.pack(">I", len(body)) + body)


def _gone(sock):
    """Has the reader closed its end?  Nothing is ever sent this way after the request: a connection that is
    readable has ended.  (Without this a reader that leaves while the camera sends nothing, a reconnect that
    takes minutes, would hold one of the camera's READERS streams until its next picture.)"""
    if isinstance(sock, PipeConn):
        return sock.gone()
    import select
    try:
        if not select.select([sock], [], [], 0)[0]:
            return False
        return sock.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


class Sound:
    """The camera's sound, decoded, for the windows of `sara show` that play it (control.py's `sound`; the other end
    is showing.Sound).  One per camera.  As with the pictures, the decoder's thread waits for nobody."""

    def __init__(self):
        self.listeners = []                     # (deque, Event) each
        self._lock = threading.Lock()
        self.closed = False

    def hand(self, pcm, rate, channels):
        """The decoder's thread: a buffer of interleaved 16-bit samples."""
        for q, wake in list(self.listeners):
            q.append((pcm, rate, channels))
            wake.set()

    def serve(self, sock, refused=None):
        """The reply line, then pieces b"A" + length + rate (4 bytes) + channels (1) + samples, until the listener
        or the camera goes.  `refused`: the failure to answer with in place of it."""
        me = (deque(maxlen=SOUND_WAITS), threading.Event())
        try:
            sock.settimeout(SEND_S)
            with self._lock:
                if refused is None and len(self.listeners) >= READERS:
                    refused = {"ok": False, "error": "busy", "message": f"{READERS} windows play this camera's sound"}
                if refused is None:
                    self.listeners.append(me)
            sock.sendall((json.dumps(refused or {"ok": True}) + "\n").encode())
            while refused is None and not self.closed:
                if not me[1].wait(1.0) and _gone(sock):
                    break
                me[1].clear()
                while me[0]:
                    pcm, rate, channels = me[0].popleft()
                    sock.sendall(SOUND + struct.pack(">IIB", len(pcm) + 5, rate, channels) + pcm)
        except (OSError, ValueError) as e:      # the listener left
            logging.debug(f"[Relay] a listener left: {type(e).__name__}: {e}")
        finally:
            with self._lock:
                if me in self.listeners:
                    self.listeners.remove(me)


class _Changed(Exception):
    def __init__(self, conn):
        super().__init__()
        self.conn = conn


def _what(conn):
    return f"{conn.sends} {conn.width}x{conn.height}"


def _first(kept, start):
    """The index of the key picture a stream begins with: the last at or before `start` (None: the newest), the
    oldest memory holds where `start` is before it; and never one from before a change of the camera's stream
    that memory still holds (the stream would end at once).  None while memory holds no key picture of the
    camera's present stream: none at all yet, or the camera reconnected with other video and has sent packets of
    it but not its first key picture (the stream waits for it)."""
    if not kept:
        return None
    # the run of packets that can go into one stream: from the last change of the camera's stream on (the
    # newest packet's stream, not the newest key picture's: that one may be the video before the change)
    newest = kept[-1].conn
    first = 0
    for j in range(len(kept) - 1, -1, -1):
        if not same_stream(kept[j].conn, newest):
            first = j + 1
            break
    run = [i for i in range(first, len(kept)) if kept[i].key]
    if not run:
        return None
    if start is None:
        return run[-1]
    before = [i for i in run if kept[i].t <= start]
    return before[-1] if before else run[0]


# ---------------------------------------------------------------------- the launcher's side

def read_pieces(f):
    """The pieces of a stream from the camera (a binary file-like object, after the reply line) -> yields
    ("D", bytes) and at last ("E", dict); ends without "E" where the camera's process went.  Of its sound: ("A",
    (samples, rate, channels))."""
    while True:
        head = _read(f, 5)
        if len(head) < 5:
            return
        kind, n = head[:1], struct.unpack(">I", head[1:])[0]
        body = _read(f, n)
        if len(body) < n:
            return
        if kind == DATA:
            yield "D", body
        elif kind == SOUND:
            rate, channels = struct.unpack(">IB", body[:5])
            yield "A", (body[5:], rate, channels)
        elif kind == END:
            yield "E", json.loads(body.decode("utf-8"))
            return


def _read(f, n):
    out = b""
    while len(out) < n:
        b = f.read(n - len(out))
        if not b:
            break
        out += b
    return out


def sock_of(fd):
    """A socket object of its own for a connection's file descriptor (a duplicate: the control channel's Qt
    socket keeps its own and closes it when the caller goes).  Windows: the connection is a named pipe, and `fd` its
    handle (QLocalSocket.socketDescriptor): a PipeConn."""
    import os
    if os.name == "nt":
        return PipeConn(fd)
    return socket.socket(fileno=os.dup(fd))


class PipeConn:
    """Windows: the camera's end of a control channel's named pipe, written as serve() writes a socket (sendall
    with a time limit; _gone).  A duplicate of Qt's handle, which Qt opened for overlapped I/O and keeps a read
    pending on: so each write is overlapped too, and waited for here.  Nothing ends the connection from this side:
    Qt's own close would disconnect the pipe and drop what the reader has not read yet (the last line); the reader
    ends it after the last line, and Qt then drops its handle."""

    def __init__(self, handle):
        import _winapi
        me = _winapi.GetCurrentProcess()
        self.h = _winapi.DuplicateHandle(me, int(handle), me, 0, False, _winapi.DUPLICATE_SAME_ACCESS)
        self.timeout = None

    def settimeout(self, seconds):
        self.timeout = seconds

    def sendall(self, data):
        import _winapi
        view = memoryview(data)
        while len(view):
            if self.h is None:
                raise OSError("the pipe is closed")
            ov, err = _winapi.WriteFile(self.h, view[:1 << 20], overlapped=True)
            if err == _winapi.ERROR_IO_PENDING:
                ms = _winapi.INFINITE if self.timeout is None else int(self.timeout * 1000)
                if _winapi.WaitForMultipleObjects([ov.event], False, ms) != _winapi.WAIT_OBJECT_0:
                    ov.cancel()
                    try:
                        ov.GetOverlappedResult(True)
                    except OSError:
                        pass
                    raise TimeoutError("the reader took nothing")
            n, err = ov.GetOverlappedResult(True)     # (raises where the reader has gone: BrokenPipeError)
            view = view[n:]

    def gone(self):
        import _winapi
        try:
            _winapi.PeekNamedPipe(self.h, 0)
            return False
        except OSError:                             # ERROR_BROKEN_PIPE, ERROR_PIPE_NOT_CONNECTED
            return True

    def shutdown(self, how):
        pass

    def close(self):
        import _winapi
        h, self.h = self.h, None
        if h is not None:
            _winapi.CloseHandle(h)
