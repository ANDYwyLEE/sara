# showing.py
"""`sara show ID`: a window on a camera that runs without one.

The camera's process is left as it is: it keeps its connection, its memory, its recording and whoever reads it.  The
window is a process of its own (camera.py --show) with the ordinary window (view.py, saragl.py) and the ordinary
decoder (videoworker.py); what differs is where its video comes from: not from the camera's address but from the
running camera's control channel, as `sara stream` has it (relay.py: the camera's packets, from its newest key picture
on).  So the camera has one connection still, and whatever becomes of the window (closed, its display gone, OpenGL
that fails) is the window's end and not the camera's.

Shown finds the running camera (the launcher's record names its control channel) and opens its stream; Stream is that
stream as a file for av.open().  Its read() never waits long: it looks up four times a second, so that the window
closes when it is asked to, and while nothing comes it asks the camera what its trouble is and has the window say it
("Unreachable: ..."), as the camera's own window would.

VideoWorker._run_shown() goes round: the camera restarted, its video changed, or the window fell behind: the stream
ends and is opened again.  A camera that has ended is waited for (GONE_S: `sara restart`), then the window closes; one
that came back with a window of its own (`sara start ID`) needs this one no more."""
import logging
import queue
import socket
import threading
import time

LOOK_UP_S = 0.25        # a read that waits looks this often whether the window is to close
TELL_AFTER_S = 3.0      # nothing has come for this long: the camera is asked why ...
TELL_EVERY_S = 1.0      # ... and again this often
SILENT_S = 5.0          # video that comes after a silence this long is begun anew, from the camera's newest key picture:
                        # a decoder that waited through the silence holds a picture from before it
GONE_S = 60.0           # the window of a camera that has ended waits this long for it to run again, then closes
PIECES = 256            # packets that wait for the window's decoder; the camera drops a reader that falls behind


class Shown:
    """The running camera `camera_id` as a window sees it."""

    def __init__(self, camera_id):
        self.camera_id = camera_id

    def entry(self):
        """The camera's entry in the launcher's record while it runs, else None."""
        from . import cams
        try:
            e = cams.read_pids().get(self.camera_id)
        except SystemExit:                  # the record cannot be read at this moment
            return None
        return e if e and cams.alive(e["pid"]) else None

    @staticmethod
    def has_window(entry):
        """Does the camera have a window of its own (`sara start ID`)?"""
        return str(entry.get("mode", "")).startswith("window")

    @staticmethod
    def trouble(entry):
        """Why the camera has no picture now, in the words its own window would show; None while it has one, or
        where it gives no reason."""
        from . import cams
        st = cams.control(entry.get("control"), {"cmd": "status"}, timeout=1.0)
        if st is None:
            return "The camera does not answer"
        if not st.get("ok") or st.get("playing"):
            return None
        return st.get("status") or None

    def open(self, entry, going, say):
        """The camera's stream from its newest key picture on, as a file for av.open(); None where there is none (the
        reason has been said).  `going()`: False once the window is to close; `say(text)`: the window's overlay."""
        s = Stream(self, entry, going, say)
        if s.begin():
            return s
        s.close()
        return None


class Stream:
    """One reading of a running camera's stream.  A thread takes the pieces off the connection (a named pipe's read
    on Windows has no time limit), read() hands them on."""

    def __init__(self, shown, entry, going, say):
        self.shown, self.entry, self.going, self.say = shown, entry, going, say
        self.q = queue.Queue(maxsize=PIECES)
        self.closed = False
        self.f = None                       # the connection, once the camera has answered
        self.why = None                     # why it ended: (code, message)
        self.buf, self.pos = b"", 0
        self.came = None                    # when the last piece came (monotonic)
        self.asked = time.monotonic()       # when anything was last heard, or the camera last asked for its trouble
        self.over = False

    # ------------------------------------------------------------------ the thread at the connection
    def _take(self):
        from . import cams
        from . import relay
        f = None
        try:
            reply, f = cams.control_stream(self.entry.get("control"), {"cmd": "stream"})
            self.f = f
            if not self._put(("reply", reply)) or f is None:
                return
            for kind, body in relay.read_pieces(f):
                if kind == "E":
                    self.why = (body.get("ended"), body.get("message"))
                    break
                if not self._put((time.monotonic(), body)):
                    return
        except Exception as e:              # the connection was cut, by close() or by the camera's end
            logging.debug(f"[Show] the camera's stream was cut: {type(e).__name__}: {e}")
        finally:
            if f is not None:
                f.close()
            self._put(None)

    def _put(self, item):
        while not self.closed:
            try:
                self.q.put(item, timeout=LOOK_UP_S)
                return True
            except queue.Full:
                pass                        # the decoder is behind: the camera's side sees it too, and drops us
        return False

    # ------------------------------------------------------------------ the window's decoder
    def _next(self):
        """The next item off the connection; None when it is over or the window closes.  While nothing comes the
        window says what the camera's trouble is."""
        quiet = time.monotonic()
        while self.going():
            try:
                return self.q.get(timeout=LOOK_UP_S)
            except queue.Empty:
                now = time.monotonic()
                if now - quiet >= TELL_AFTER_S and now - self.asked >= TELL_EVERY_S:
                    text = self.shown.trouble(self.entry)
                    self.asked = time.monotonic()
                    if text and self.going():
                        self.say(text)
        return None

    def begin(self):
        """Ask for the stream and wait for the answer.  False where there is none."""
        threading.Thread(target=self._take, name="show", daemon=True).start()
        item = self._next()
        reply = item[1] if item else None
        if reply and reply.get("ok"):
            return True
        if self.going():
            text = self.shown.trouble(self.entry) or (reply or {}).get("message") or "The camera does not answer"
            self.say(text)
            logging.debug(f"[Show] no stream: {(reply or {}).get('error')}: {(reply or {}).get('message')}")
        return False

    def read(self, n=-1):
        if self.pos >= len(self.buf):
            if self.over:
                return b""
            item = self._next()
            if item is None or (self.came is not None and item[0] - self.came > SILENT_S):
                if item is not None:
                    self.why = ("silent", f"nothing came for {item[0] - self.came:.0f} s")
                self.over = True
                return b""
            self.came, self.buf, self.pos = item[0], item[1], 0
        end = len(self.buf) if n is None or n < 0 else self.pos + n
        out = self.buf[self.pos:end]
        self.pos += len(out)
        return out

    def close(self):
        self.closed = self.over = True
        s = getattr(self.f, "s", None)      # a socket is cut at once; Windows' pipe ends with its next piece
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
