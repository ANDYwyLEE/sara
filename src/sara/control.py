# control.py
"""A camera's control channel: `sara stop`, `sara status` and `sara layout apply` talk to the running
camera through it instead of signals, which also works on Windows, where Ctrl-Break only reaches
processes on the caller's console.

The launcher passes the address (--control): a Unix socket in the user's private runtime directory or
a named pipe, both accessible to this user only. One JSON line in, one JSON line out:
  {"cmd": "status"}  -> {"ok": true, "pid": ..., "video": "1920x1080", "record": "on", ...}
  {"cmd": "stop"}    -> {"ok": true}, then the camera quits as on Ctrl-C (state and recordings saved)
  {"cmd": "place", "geometry": "x,y,w,h", "zoom": "rx,ry,rw,rh", "fullscreen": "on" | "off", "screen": "x,y,w,h",
   "front": true}    -> moves the window (`sara layout apply`, `sara place`), each part optional; the reply's
                        `notes` say what was done in place of what was asked
  {"cmd": "hide"} / {"cmd": "show"}  -> the window off the screen, or on it again and in front (`sara hide`, `sara
                        show`); the camera runs on
  {"cmd": "sound"}   -> the reply line, then the camera's sound as it comes until the caller leaves (relay.Sound):
                        what A plays in a window `sara show` opened; a connection of its own, as `stream` has
  {"cmd": "switch", "what": "record" | "stream", "on": true | false}  -> {"ok": true, "state": "on"}: the camera
                        begins or ends its recording or its live stream (R and T of a window `sara show` opened)
  {"cmd": "window"}  -> where the window is: {"ok": true, "geometry", "shown", "zoom", "state", "video"} (view.py)
  {"cmd": "screens"} -> the monitors as the window sees them: {"ok": true, "screens": [...]} (util.qt_screens)
  {"cmd": "look", "path": FILE, "at": T | "from": T, "to": T, "tiles": N, "zoom": ..., "width": W}
                     -> a still (or a sheet of stills) of the camera's last pictures written to FILE (recent.py);
                        the reply says what it shows.  Made on a thread of its own: the window goes on meanwhile
  {"cmd": "clip", "path": FILE, "from": T, "to": T, "as": "copy" | "keys" | "video", "width": W, "fps": F,
   "speed": N}       -> a clip of what the camera holds in memory written to FILE (clip.py), on a thread of its
                        own like a still; one at a time per camera, a second is refused at once
  {"cmd": "events", "from": T, "to": T, "kinds": [...]}  -> {"ok": true, "events": [...]}: the records of the last
                        hour in memory (activity.py); `sara events` reads the files where the camera has --events
  {"cmd": "samples", "from": T, "to": T}  -> {"ok": true, "samples": [...]}: one record a second, as above
  {"cmd": "stream", "from": T}  -> the reply line, then the camera's video as it comes until the caller leaves
                        (relay.py): the first request that does not end.  Its connection is written by a thread
                        of its own through a duplicate of its descriptor, never by the event loop"""
import os
import json
import time
import logging
import socket
import threading

from .util import own_dirs

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

FRESH_FRAME_S = 3.0      # a frame this recent means the camera is playing, whatever the overlay said last
STOP_TELL_MS = 300       # a camera on standby stopped while a request waits: its reply is written before it quits
WAIT_STREAM_S = 13.0     # a stream of a camera on standby waits this long for its connection's first key picture
                         # (the launcher waits cams.STREAM_WAIT_S, 15 s, for the stream's reply)


def _player_state(p):
    if p is None or (hasattr(p, "available") and not p.available()):
        return "n/a"
    if hasattr(p, "state"):
        return p.state()
    return "on" if p.is_on() else "off"


def _activity(core):
    """The camera's record of what happened (activity.py); None where it has none."""
    return getattr(getattr(core, "vid_worker", None), "activity", None)


def _recent(core):
    """The camera's memory of its last packets (recent.py); None where it has none."""
    return getattr(getattr(core, "vid_worker", None), "recent", None)


def _standby(core):
    """standby.Standby of a camera on standby (`sara standby ID`); None for any other."""
    return getattr(core, "standby", None)


class _Server(QLocalServer):
    """Hands every connection on as a socket it makes itself.  One that Qt makes (nextPendingConnection()) and whose
    signals call Python left a kilobyte behind in the camera's process when it was gone (PySide6 6.12, December
    2026), and the window of `sara show` asks once a second."""

    def __init__(self, parent, take):
        super().__init__(parent)
        self.take = take

    def incomingConnection(self, descriptor):
        s = QLocalSocket(self)
        if s.setSocketDescriptor(descriptor):
            self.take(s)
        else:
            logging.warning(f"[Control] a connection could not be taken: {s.errorString()}")
            s.deleteLater()


class ControlServer(QObject):
    answered = Signal(object, object)       # (connection, reply) from a thread that worked on a request

    def __init__(self, address, camera_id, core, view, quit_fn):
        super().__init__()
        self.answered.connect(self._reply)
        self.address, self.camera_id = address, camera_id
        self.core, self.view, self.quit_fn = core, view, quit_fn
        self.started = time.time()
        self.server = _Server(self, self._accept)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self._buffers = {}

    def listen(self):
        """Start listening; False if another live process already serves this camera."""
        probe = QLocalSocket()
        probe.connectToServer(self.address)
        if probe.waitForConnected(300):
            probe.abort()
            logging.warning(f"[Control] another Sara already runs camera {self.camera_id!r}; "
                            f"this one has no control channel")
            return False
        if os.path.isabs(self.address):
            try:
                own_dirs(os.path.dirname(self.address))
            except OSError as e:                         # the camera runs; `sara stop` falls back to a signal
                logging.warning(f"[Control] no control channel: cannot make {os.path.dirname(self.address)} ({e})")
                return False
        QLocalServer.removeServer(self.address)          # a socket left by a crashed run
        if not self.server.listen(self.address):
            logging.warning(f"[Control] cannot listen on {self.address}: {self.server.errorString()}")
            return False
        logging.debug(f"[Control] listening on {self.address}")
        return True

    def close(self):
        """The camera stops: its streams are told so (and given a moment to say it), then the channel closes."""
        sound = getattr(getattr(self.core, "vid_worker", None), "sound", None)
        if sound is not None:
            sound.closed = True
        recent = _recent(self.core)
        relay = getattr(recent, "relay", None)
        if relay is not None and relay.count():
            from . import relay as relay_
            relay.end_all("stopped", relay_.STOPPED, wait=1.0)
        self.server.close()

    # ------------------------------------------------------------------ connections
    def _accept(self, s):
        self._buffers[s] = b""
        s.readyRead.connect(lambda s=s: self._read(s))
        s.disconnected.connect(lambda s=s: self._drop(s))

    def _drop(self, s):
        self._buffers.pop(s, None)
        try:
            s.deleteLater()
        except RuntimeError:
            # Windows: a pipe connection still open at exit goes with the server, and its destructor
            # emits disconnected for a socket that is already deleted
            pass

    def _read(self, s):
        buf = self._buffers.get(s, b"") + bytes(s.readAll())
        if b"\n" not in buf:
            self._buffers[s] = buf[-65536:]
            return
        line = buf.split(b"\n", 1)[0]
        try:
            req = json.loads(line.decode("utf-8"))
            if isinstance(req, dict) and req.get("cmd") == "stream" and self._stream_from(s, req):
                return                                   # written by the stream's own thread from now on
            if isinstance(req, dict) and req.get("cmd") == "sound" and self._sound_from(s):
                return
            if isinstance(req, dict) and req.get("cmd") in ("look", "clip") and _recent(self.core) is not None:
                threading.Thread(target=self._work, args=(s, req), name=req["cmd"], daemon=True).start()
                return                                   # answered when the still or the clip is written
            reply = self.handle(req)
        except Exception as e:
            reply = {"ok": False, "error": "failed", "message": str(e)}
        self._reply(s, reply)

    def _stream_from(self, s, req):
        """Hand this connection to a thread that writes the camera's stream into it (relay.Relay.serve); False
        where it cannot be (no memory of packets: then handle() says so)."""
        recent = _recent(self.core)
        if recent is None or getattr(recent, "relay", None) is None:
            return False
        sock = self._own_socket(s)
        if sock is None:
            return False
        try:
            start = None if req.get("from") is None else float(req["from"])
        except (TypeError, ValueError):
            start = None

        sb = _standby(self.core)

        def run():
            try:
                if sb is not None:
                    # connects where it has no connection; the stream is use while it is open (standby.py)
                    gen, made = sb.wake()
                    if made:
                        from .recent import LookError
                        try:
                            sb.wait_key(gen, limit=WAIT_STREAM_S)
                        except LookError as e:
                            from .api import failure
                            sock.settimeout(5.0)
                            sock.sendall((json.dumps(failure(e.code, str(e))) + "\n").encode())
                            return
                recent.relay.serve(sock, start)
            except Exception as e:
                logging.warning(f"[Control] a stream ended: {type(e).__name__}: {e}")
            finally:
                if sb is not None:
                    sb.done()
                self._end_socket(sock)

        threading.Thread(target=run, name="stream", daemon=True).start()
        return True

    @staticmethod
    def _own_socket(s):
        """A connection's socket for a thread that writes into it from now on; None where it cannot be had."""
        try:
            fd = int(s.socketDescriptor())                # (Windows: the pipe's handle)
            if fd in (-1, 0):
                return None
            from . import relay
            sock = relay.sock_of(fd)
        except (OSError, ValueError, TypeError) as e:
            logging.warning(f"[Control] a stream cannot have this connection: {type(e).__name__}: {e}")
            return None
        try:
            s.readyRead.disconnect()                     # nothing more is read from it here
        except (RuntimeError, TypeError):
            pass
        return sock

    @staticmethod
    def _end_socket(sock):
        for how in (lambda: sock.shutdown(socket.SHUT_RDWR), sock.close):
            try:
                how()                                    # the caller sees the end; Qt sees it and drops its socket
            except OSError:
                pass

    def _sound_from(self, s):
        """Hand this connection to a thread that writes the camera's sound into it (relay.Sound.serve)."""
        worker = getattr(self.core, "vid_worker", None)
        sound = getattr(worker, "sound", None)
        sock = self._own_socket(s) if sound is not None else None
        if sock is None:
            return False
        why = ("is on standby: its sound is not read" if _standby(self.core) is not None else
               "sends no sound" if getattr(worker, "has_audio", None) is False else None)
        refused = {"ok": False, "error": "failed", "message": f"{self.camera_id} {why}"} if why else None

        def run():
            try:
                sound.serve(sock, refused)
            finally:
                self._end_socket(sock)

        threading.Thread(target=run, name="sound", daemon=True).start()
        return True

    def _work(self, s, req):
        try:
            reply = self.handle(req)
        except Exception as e:
            reply = {"ok": False, "error": "failed", "message": str(e)}
        try:
            self.answered.emit(s, reply)                 # written on the thread the connection lives on
        except RuntimeError:
            pass                                         # the camera is quitting

    def _reply(self, s, reply):
        if s not in self._buffers:
            return                                       # whoever asked has gone
        try:
            s.write((json.dumps(reply) + "\n").encode("utf-8"))
            s.flush()
            s.disconnectFromServer()
        except RuntimeError:
            pass

    # ------------------------------------------------------------------ requests
    def handle(self, req):
        cmd = req.get("cmd") if isinstance(req, dict) else None
        if cmd == "status":
            return {"ok": True, **self.status()}
        if cmd == "stop":
            logging.info("[Control] stop requested")
            sb = _standby(self.core)
            if sb is not None:
                sb.stop()                                # a request waiting for a key picture is told why, at once
            QTimer.singleShot(STOP_TELL_MS if sb is not None and sb.busy else 0, self.quit_fn)
            return {"ok": True}
        if cmd == "place":
            return self.place(req.get("geometry"), req.get("zoom"), req.get("fullscreen"), req.get("screen"),
                              bool(req.get("front")))
        if cmd in ("hide", "show"):
            if self.view is None or not hasattr(self.view, "put_away"):
                return self._no_window()
            (self.view.put_away if cmd == "hide" else self.view.bring_back)()
            return {"ok": True}
        if cmd == "switch":
            return self.switch(req.get("what"), req.get("on"))
        if cmd in ("window", "screens"):
            if self.view is None or not hasattr(self.view, "window_state"):
                return self._no_window()
            if cmd == "window":
                return {"ok": True, **self.view.window_state()}
            return {"ok": True, "screens": self.view.screens()}
        # look, clip, events, samples: replies in api.py's words, an error with one of its codes
        if cmd in ("look", "clip"):
            recent = _recent(self.core)
            if recent is None:
                return {"ok": False, "error": "no_pictures",
                        "message": "this camera keeps no pictures in memory (its log says why)"}
            if _standby(self.core) is not None:
                return self._standby_answer(cmd, req, recent)
            if cmd == "look":
                from .recent import answer
                return answer(recent, req)
            from . import clip
            return clip.answer(recent, req)
        if cmd == "sound":
            return {"ok": False, "error": "failed", "message": "the camera could not hand its sound to this connection"}
        if cmd == "stream":
            if _recent(self.core) is None:
                return {"ok": False, "error": "no_pictures",
                        "message": "this camera keeps no pictures in memory (its log says why)"}
            return {"ok": False, "error": "failed", "message": "the camera could not hand its stream to this "
                                                               "connection (its log says why)"}
        if cmd in ("events", "samples"):
            act = _activity(self.core)
            if act is None and _standby(self.core) is not None:
                return {"ok": False, "error": "not_recorded",
                        "message": "this camera is on standby: it keeps no record of what happens"}
            if act is None:
                return {"ok": False, "error": "not_recorded",
                        "message": "this camera keeps no record of what happens (its log says why)"}
            from . import activity
            return activity.answer(act, req)
        return {"ok": False, "error": "unknown_command", "message": f"unknown command {cmd!r}"}

    def _standby_answer(self, cmd, req, recent):
        """`look` or `clip` of a camera on standby, on the request's own thread.  A still of now wakes it and waits
        here for the first key picture of the connection (standby.py says why the camera waits, not the launcher);
        a moment before the connection is not in memory (`not_held`, and the launcher asks the recordings); a clip
        wakes it and is answered by what memory holds."""
        import time as time_
        from .api import failure
        from .recent import LookError, answer
        from . import clip
        sb, t0, asked = _standby(self.core), time_.monotonic(), time_.time()
        moment = cmd == "clip" or req.get("at") is not None or req.get("from") is not None
        if moment and not sb.connected():
            if cmd == "clip":
                sb.wake()
                sb.done()
            return failure("not_held", f"{self.camera_id} was on standby without a connection: memory holds nothing "
                                       f"before " + ("the connection this request has begun" if cmd == "clip" else
                                                     "its next connection, which a still of now makes") + ".",
                           held=recent.held())
        gen, made = sb.wake()
        try:
            if made:
                try:
                    sb.wait_key(gen)
                except LookError as e:
                    return failure(e.code, str(e), held=recent.held())
            reply = answer(recent, req) if cmd == "look" else clip.answer(recent, req)
        finally:
            sb.done()
        if made and reply.get("ok"):
            reply["source"] = "camera"
            reply["ms"] = round((time_.monotonic() - t0) * 1000)
            reply["notes"] = [*reply.get("notes", []), f"{self.camera_id} was on standby: connected for this still"]
            times = dict(sb.times)
            stages = ", ".join(f"{name} +{times[k] - asked:.3f} s" for k, name in
                               (("opened", "connected"), ("first", "first packet"), ("key", "key picture")) if k in times)
            logging.info(f"[Standby] a still woke it at {asked:.3f}: {stages}, answered +{time_.time() - asked:.3f} s")
        return reply

    def status(self):
        core = self.core
        w, h = core.width(), core.height()
        if self.view is not None:
            # the overlay as shown: the first frame of a connection clears it
            text = getattr(self.view, "render_error", None) or self.view.curr_txt or ""
            playing = not text
        else:
            last_frame = getattr(core.vid_worker, "last_frame_time", 0.0) or 0.0
            playing = bool(last_frame) and time.monotonic() - last_frame < FRESH_FRAME_S
            text = "" if playing else (getattr(core, "last_status", "") or "")
        st = {
            "pid": os.getpid(), "camera": self.camera_id, "name": core.display_name,
            "uptime": int(time.time() - self.started), "window": self.view is not None,
            "video": f"{w}x{h}" if w > 0 and h > 0 else None,
            "audio_codec": getattr(core.vid_worker, "audio_codec", None),
            "playing": playing,
            "status": text,
            "record": _player_state(getattr(core, "recorder", None)),
            "stream": _player_state(getattr(core, "streamer", None)),
            "audio": "on" if getattr(core, "audio", None) and core.audio.is_on() else "off",
        }
        st["notes"] = self._notes()
        rec = getattr(core, "recorder", None)
        if rec is not None and hasattr(rec, "_folder"):
            st["recordings"] = os.path.abspath(rec._folder())   # where its recordings are (sara look, sara clip)
        recent = _recent(core)
        if recent is not None:
            st["held"] = recent.held()                   # what `sara look` and `sara clip` can go back to
            st["recent_seconds"] = recent.seconds        # (--recent; 0: since the last key picture)
            st["video_codec"] = recent.codec
        act = _activity(core)
        if act is not None:
            st["activity"] = act.summary()               # the last hour's events, and where they are written
            st["fps"] = act.fps()
        sb = _standby(core)
        if sb is not None:
            s = sb.state()
            st["standby"] = s                            # (cams.py: the mode of `sara cameras` and `sara standby`)
            facts = s["facts"] or {}
            if facts.get("width") and facts.get("height"):
                st["video"] = f"{facts['width']}x{facts['height']}"
            st["video_codec"] = facts.get("codec")
            st["fps"] = facts.get("fps")
            st["audio_codec"] = facts.get("audio")
            st["playing"] = bool(st["playing"] and s["connected"])
            if not s["connected"]:
                st["held"] = None                        # no connection: memory holds nothing
        keeper = getattr(core, "keeper", None)
        if keeper is not None:
            st["keep"] = keeper.state()                  # its `sara keep` rule, enforced by this process (keep.py)
        kp = getattr(getattr(core, "vid_worker", None), "key_pictures", None)
        if kp is not None:
            st["key_pictures"] = kp.counts()             # motion by pictures: compared, skipped, its thread's time
            from .api import region_text
            st["motion_area"] = [region_text(r) for r in kp.areas]           # --motion-area, --motion-ignore
            st["motion_ignore"] = [region_text(r) for r in kp.ignores]
        if self.view is not None:
            g = self.view.geometry()
            st["geometry"] = f"{g.x()},{g.y()},{g.width()},{g.height()}"
            st["fullscreen"] = bool(self.view.is_fullscreen())
            if hasattr(self.view, "isVisible"):
                st["hidden"] = not self.view.isVisible()             # (`sara hide`)
        return st

    def switch(self, what, on):
        """Recording or the live stream on or off, whichever was asked for (never a toggle: two windows may ask)."""
        def no(code, message):
            return {"ok": False, "error": code, "message": message}
        player = {"record": getattr(self.core, "recorder", None), "stream": getattr(self.core, "streamer", None)}.get(what)
        if player is None or not isinstance(on, bool):
            return no("bad_parameter", "`what` is record or stream, `on` true or false")
        if _standby(self.core) is not None:
            return no("failed", f"{self.camera_id} is on standby: it neither records nor streams")
        if what == "stream" and getattr(player, "target_url", None) is None:
            return no("failed", f"{self.camera_id} has no live stream (no -t URL)")
        if on != player.is_on():
            logging.info(f"[Control] {what} {'on' if on else 'off'} asked for")
            (player.on if on else player.off)()
        if on and not player.is_on():
            return no("failed", f"{self.camera_id} has no picture yet: nothing to {what}")
        return {"ok": True, "state": _player_state(player)}

    def _notes(self):
        """What runs in place of what was asked for: --accel that is not in use, an encoder that is not the
        one named.  Each is a line under the camera in `sara status`, whatever the camera's -l is."""
        core, out = self.core, []
        for what, obj, name in (("", getattr(core, "vid_worker", None), "accel_note"),
                                ("", getattr(core, "camera_events", None), "trouble_note"),
                                ("recording with ", getattr(core, "recorder", None), "encoder_note"),
                                ("streaming with ", getattr(core, "streamer", None), "encoder_note")):
            try:
                note = getattr(obj, name)() if obj is not None and hasattr(obj, name) else None
            except Exception:
                note = None
            if note:
                out.append(what + note)
        return out

    def _no_window(self):
        why = "it is on standby" if _standby(self.core) is not None else "it runs headless, as `sara record` starts it"
        return {"ok": False, "error": "no_window", "message": f"{self.camera_id} has no window: {why}"}

    def place(self, geometry, zoom, fullscreen=None, screen=None, front=False):
        if self.view is None:
            return self._no_window()
        if not hasattr(self.view, "place"):
            return {"ok": False, "error": "failed", "message": "this window cannot be placed"}
        try:
            notes = self.view.place(geometry, zoom, fullscreen=fullscreen, screen=screen, front=front)
        except ValueError as e:
            return {"ok": False, "error": "bad_parameter", "message": str(e)}
        except Exception as e:
            logging.warning(f"[Control] the window could not be placed: {type(e).__name__}: {e}")
            return {"ok": False, "error": "failed", "message": f"the window could not be placed: {type(e).__name__}: {e}"}
        return {"ok": True, "notes": list(notes or [])}
