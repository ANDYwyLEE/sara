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
that came back with a window of its own (`sara start ID`) needs this one no more.

Switches are the window's R and T: the camera records and streams, not the window.  A press goes to the camera as a
command on a connection of its own beside the stream's (control.py takes any number), and once a second the camera is
asked what is on, for the window's icons: another window or a restart may have changed it.

Sound is the window's A: the camera, which decodes its sound anyway, sends it over one more connection for as long as
A is on, and the window's own player plays it, so nothing of the computer's sound system runs in the camera."""
import logging
import queue
import socket
import threading
import time

from PySide6.QtCore import QObject, Signal

from .player import Player

LOOK_UP_S = 0.25        # a read that waits looks this often whether the window is to close
TELL_AFTER_S = 3.0      # nothing has come for this long: the camera is asked why ...
TELL_EVERY_S = 1.0      # ... and again this often
SILENT_S = 5.0          # video that comes after a silence this long is begun anew, from the camera's newest key picture:
                        # a decoder that waited through the silence holds a picture from before it
GONE_S = 60.0           # the window of a camera that has ended waits this long for it to run again, then closes
SWITCHED_S = 20.0       # a camera that ends a recording closes its file before it answers
LOOK_S = 1.0            # the camera is asked this often whether it records and streams
PIECES = 256            # packets that wait for the window's decoder; the camera drops a reader that falls behind


class Shown:
    """The running camera `camera_id` as a window sees it."""

    def __init__(self, camera_id):
        self.camera_id = camera_id
        self.rate = None                    # pictures a second, as the camera counts them (its stream does not say)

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
        from . import cams
        s = Stream(self, entry, going, say)
        if s.begin():
            fps = (cams.control(entry.get("control"), {"cmd": "status"}, timeout=1.0) or {}).get("fps")
            self.rate = fps if isinstance(fps, (int, float)) and fps > 0 else None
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
        _cut(self.f)


def _cut(f):
    """End a connection that another thread reads: a socket at once; Windows' pipe ends with its next piece."""
    s = getattr(f, "s", None)
    if s is not None:
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class Switch(Player):
    """The camera's recorder (`what` record) or live stream (`stream`) in the place of the window's own."""
    stat_sig = Signal(bool)

    def __init__(self, switches, what, icon):
        super().__init__(what, icon)
        self.switches, self.what = switches, what
        self.now = "n/a" if what == "stream" else "off"        # as the camera's status says it

    def state(self): return self.now
    def available(self): return self.now != "n/a"
    def is_on(self): return self.now in ("on", "waiting")
    def is_off(self): return not self.is_on()
    def on(self): self.switches.ask(self.what, True)
    def off(self): self.switches.ask(self.what, False)
    def close(self): pass                   # the window closes: the camera goes on with what it does
    def get_icon(self): return self.icon if self.now == "on" else self.icon_gray

    @property
    def target_url(self):
        """Not None where the camera has a target to stream to (its address stays with the camera)."""
        return "" if self.available() else None


class Sound:
    """The camera's sound into `q`, the queue of the window's AudioPlayer, which switches it as it switches a decoder
    (set_audio_on).  `refused(reply)` where the camera gives none."""

    def __init__(self, shown, q, refused):
        self.shown, self.q, self.refused = shown, q, refused
        self.turn = self.f = None

    def set_audio_on(self, on):
        self.turn = turn = object() if on else None
        _cut(self.f)
        if on:
            threading.Thread(target=self._run, args=(turn,), name="sound", daemon=True).start()

    def _run(self, turn):
        from . import cams
        from . import relay
        from .videoworker import _queue_nowait_put
        while self.turn is turn:
            entry = self.shown.entry()
            reply, f = cams.control_stream(entry.get("control"), {"cmd": "sound"}, timeout=5.0) if entry else (None, None)
            if f is None:
                if reply is not None:
                    if self.turn is turn:
                        self.refused(reply)
                    return
                time.sleep(LOOK_S)              # it restarts: its sound comes again with it
                continue
            self.f = f
            try:
                for kind, body in relay.read_pieces(f):
                    if self.turn is not turn:
                        break
                    if kind == "A":
                        _queue_nowait_put(self.q, body)
            except (OSError, ValueError):       # cut, by set_audio_on() or by the camera's end
                pass
            finally:
                f.close()
            time.sleep(0.2)                     # (a camera that is closing takes the question and ends it at once)


class Switches(QObject):
    """What of the camera its window switches: `recorder` and `streamer`, kept as the camera says they are, and the
    `sound` it listens to."""
    told = Signal(str)                      # words for the window: why a key did nothing
    silent = Signal()                       # the camera gives no sound: the window's player goes off again

    def __init__(self, shown, audio_q):
        super().__init__()
        self.shown = shown
        self.sound = Sound(shown, audio_q, self._no_sound)
        self.recorder, self.streamer = Switch(self, "record", "rec.png"), Switch(self, "stream", "strm.png")
        self.q, self.entry = queue.Queue(), None
        self.going = True

    def start(self):
        threading.Thread(target=self._run, name="switches", daemon=True).start()

    def stop(self):
        self.going = False
        self.sound.set_audio_on(False)
        self.q.put(None)

    def ask(self, what, on):
        self.q.put((what, on))

    def _run(self):
        while self.going:
            try:
                item = self.q.get(timeout=LOOK_S)
            except queue.Empty:
                item = None
            try:
                if item is not None and self.going:
                    self._switch(*item)
                if self.going:
                    self._look()
            except RuntimeError:            # the window has gone, and its Qt objects with it
                return

    def _control(self, request, timeout):
        """The camera's answer; its entry in the record is read again only when it did not answer (a restart)."""
        from . import cams
        for again in (False, True):
            if again or self.entry is None:
                self.entry = self.shown.entry()
            reply = cams.control(self.entry.get("control"), request, timeout=timeout) if self.entry else None
            if reply is not None:
                return reply
        return None

    def _switch(self, what, on):
        reply = self._control({"cmd": "switch", "what": what, "on": on}, SWITCHED_S)
        if reply is None:
            self.told.emit("The camera does not answer")
        elif not reply.get("ok"):
            self._say(reply)

    def _no_sound(self, reply):
        self._say(reply)
        self.silent.emit()

    def _say(self, reply):
        if reply.get("error") == "unknown_command":
            self.told.emit(f"This camera was started by an older Sara. After `sara restart {self.shown.camera_id}` "
                           f"R, T and A work here")
        else:
            self.told.emit(reply.get("message") or "The camera refused")

    def _look(self):
        st = self._control({"cmd": "status"}, 3.0) or {}
        for player, now in ((self.recorder, st.get("record", "off")), (self.streamer, st.get("stream", "n/a"))):
            if now != player.now:
                player.now = now
                player.stat_sig.emit(player.is_on())
