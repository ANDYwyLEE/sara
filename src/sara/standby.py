"""`sara standby ID`: a camera process that holds no connection to its camera until a picture is asked of it.

The process is the camera's own (camera.py --standby, headless): its control channel, its memory of packets
(recent.py), the launcher's commands for programs.  It records nothing, streams nothing to a target, writes no
events, detects no motion, decodes nothing for itself and uses no GPU, whatever the camera's options in
cameras.ini say.

At its start it connects once with FFmpeg's normal probing, learns the camera's facts (codec, size, frame rate,
sound) and disconnects.  A still of now (`sara look ID`), a clip or a stream wakes it: the reader thread
(videoworker.VideoWorker) connects with short probing (camsource.SHORT_PROBE: the session description gives codec
and size at once; the frame rate is the kept facts'), and the first key picture answers the request that woke it.
The connection stays while it is used and STANDBY_IDLE_S (SARA_STANDBY_IDLE_S) more; then it is closed and
memory is emptied.  A camera that goes away while connected is not chased: the next request connects again.

Who waits for the key picture: the camera.  The request is parked on the thread the control channel gave it
(control.py answers `look` and `clip` on a thread of their own, never on the thread that reads the channel, so
`sara stop` and `sara cameras` are answered meanwhile) and answered when the key picture is in memory; the
launcher asks once and waits as it waits for any still.  Asking again from the launcher would cost a round trip
per try, a pause between tries on top of the key picture's own wait, and the same loop in every command and in
`sara serve`.

This module is the state that the reader thread and the requests share, under one lock; no Qt, no PyAV."""
import logging
import os
import threading
import time

STANDBY_IDLE_S = 60.0       # without use this long, the connection is closed and memory emptied (SARA_STANDBY_IDLE_S)
IDLE_ENV = "SARA_STANDBY_IDLE_S"
WAIT_S = 55.0               # a request waits this long for the connection and its first key picture (the launcher
                            # waits cams.LOOK_ANSWER_S, 60 s, for the reply)
FPS_COUNT_S = 3.0           # facts learned again from a connection: its pictures are counted over this long
SETTLE_S = 2.0              # at a disconnect, a request that was told the key picture is there takes its copy meanwhile
KEPT = 8                    # the outcomes of this many connections are kept for the requests that waited for them


def idle_seconds(environ=None):
    """STANDBY_IDLE_S, or SARA_STANDBY_IDLE_S where it is a number of seconds (at least 1)."""
    v = (os.environ if environ is None else environ).get(IDLE_ENV)
    if not v:
        return STANDBY_IDLE_S
    try:
        return max(1.0, float(v))
    except ValueError:
        logging.warning(f"[Standby] {IDLE_ENV}={v!r} is not a number of seconds; using {STANDBY_IDLE_S:.0f} s")
        return STANDBY_IDLE_S


def facts_text(f):
    """'h264 1920x1080 10 fps, sound pcm_mulaw 8000 Hz mono' of the kept facts."""
    if not f:
        return "nothing known yet"
    fps = f" {f['fps']:g} fps" if f.get("fps") else ""
    return (f"{f.get('codec') or '?'} {f.get('width') or '?'}x{f.get('height') or '?'}{fps}, "
            + (f"sound {f['audio']}" if f.get("audio") else "no sound"))


class Standby:
    """What the reader thread (the connection) and the requests (control.py) share.

    Connections are counted (`gen`); a request is answered by the first key picture of the connection it waited
    for, or told why that connection gave none (it could not be made, or ended before a key picture)."""

    def __init__(self, camera_id, idle_s=None, clock=time.monotonic):
        self.cid = camera_id
        self.idle_s = idle_seconds() if idle_s is None else float(idle_s)
        self._clock = clock
        self._cv = threading.Condition()
        self.facts = None               # {"codec", "width", "height", "fps", "audio"}: learned at the start
        self.learning = {"state": "learning", "message": None, "seconds": None}
        self.gen = 0                    # connections begun
        self.making = 0                 # the connection being made now (begun, not open yet; 0: none)
        self.open_gen = 0               # the connection that is open now (0: none)
        self.key_gen = 0                # the newest connection whose first key picture is in memory
        self._outcome = {}              # connection -> why it gave no key picture (`failed`)
        self._wanted = False            # a request asks for a connection
        self._stopping = False
        self.last_use = clock()
        self.busy = 0                   # requests being answered
        self.relearn = False            # the facts are learned again from the open connection
        self._count = None              # (pictures, first timestamp, last timestamp) while they are
        self.times = {}                 # the open connection's moments (time.time()): begun, opened, first packet, key

    # ------------------------------------------------------------------ the reader thread
    def learned(self, facts, seconds):
        with self._cv:
            self.facts = dict(facts)
            self.learning = {"state": "learned", "message": None, "seconds": round(seconds, 2)}
            self._cv.notify_all()

    def learn_failed(self, message, seconds):
        with self._cv:
            self.learning = {"state": "failed", "message": message, "seconds": round(seconds, 2)}
            self._cv.notify_all()

    def wait_wake(self, going=lambda: True):
        """Wait for a request that asks for a connection; False when the camera stops."""
        with self._cv:
            while not self._wanted and not self._stopping and going():
                self._cv.wait(0.5)
            if self._stopping or not going():
                return False
            self._wanted = False
            return True

    def begin(self):
        """A connection is being made: its number."""
        with self._cv:
            self.gen += 1
            self.making = self.gen
            self.times = {"begun": time.time()}
            return self.gen

    def opened(self, gen, codec, width, height, audio):
        """The connection is open: what it says of the video, against the kept facts.  True where they do not fit
        (another codec or size, or none were learned): they are learned again from this connection."""
        with self._cv:
            self.open_gen, self.making = gen, 0
            self.times["opened"] = time.time()
            self.last_use = max(self.last_use, self._clock())
            f = self.facts
            fits = bool(f) and f.get("codec") == codec and (f.get("width"), f.get("height")) == (width, height)
            if not fits:
                was = facts_text(f) if f else None
                self.facts = {"codec": codec, "width": width, "height": height, "fps": None, "audio": audio}
                self.relearn, self._count = True, None
                if was:
                    logging.info(f"[Standby] the camera's video is now {codec} {width}x{height} (it was {was}): its "
                                 f"facts are learned again from this connection")
            elif audio != f.get("audio"):
                self.facts = dict(f, audio=audio)
            return not fits

    def picture(self, stamp):
        """A video packet of the open connection (its timestamp in seconds, None where it has none): where the
        facts are learned again, the frame rate is counted from the packets' timestamps over FPS_COUNT_S."""
        if "first" not in self.times:
            self.times["first"] = time.time()
        if not self.relearn or stamp is None:
            return
        n, first, last = self._count or (0, stamp, stamp)
        self._count = (n + 1, first, max(last, stamp))
        if stamp - first >= FPS_COUNT_S and n >= 2:
            fps = round(n / (stamp - first), 2)
            with self._cv:
                if self.facts is not None:
                    self.facts["fps"] = round(fps) if abs(fps - round(fps)) < 0.1 else fps
                self.relearn, self._count = False, None
            logging.info(f"[Standby] facts learned again: {facts_text(self.facts)}")

    def key(self):
        """A key picture of the open connection is in memory."""
        with self._cv:
            if self.open_gen and self.key_gen != self.open_gen:
                self.key_gen = self.open_gen
                self.times["key"] = time.time()
                self._cv.notify_all()

    def idle(self, readers=0, now=None):
        """Has the open connection gone unused for idle_s?  An open stream (`readers`) is use while it is open."""
        now = self._clock() if now is None else now
        with self._cv:
            if readers:
                self.last_use = now
                return False
            return self.busy == 0 and now - self.last_use >= self.idle_s

    def failed(self, gen, message):
        """The connection could not be made: the requests that waited for it are told why (`failed`)."""
        with self._cv:
            self._keep(gen, message)
            if self.open_gen == gen:
                self.open_gen = 0
            if self.making == gen:
                self.making = 0
            self._cv.notify_all()

    def settle(self, going=lambda: True):
        """Before memory is emptied: a request that was told the key picture is there takes its copy first."""
        deadline = self._clock() + SETTLE_S
        with self._cv:
            while self.busy and going() and self._clock() < deadline:
                self._cv.wait(0.05)

    def ended(self, gen, why):
        """The connection is closed (idle, lost or stopped); memory is emptied by the caller."""
        with self._cv:
            if self.key_gen != gen:
                self._keep(gen, f"{self.cid}'s stream ended before its first key picture ({why}).")
            self.open_gen = self.making = 0
            self.relearn, self._count = False, None
            self._cv.notify_all()

    def _keep(self, gen, outcome):
        self._outcome[gen] = outcome
        for old in sorted(self._outcome)[:-KEPT]:
            del self._outcome[old]

    def stop(self):
        with self._cv:
            self._stopping = True
            self._cv.notify_all()

    # ------------------------------------------------------------------ the requests
    def connected(self):
        """Is a connection open, and its first key picture in memory?"""
        with self._cv:
            return bool(self.open_gen) and self.key_gen == self.open_gen

    def wake(self):
        """A request that uses the connection: the time of last use is now, and a connection is asked for where
        none is open.  -> (the connection it waits for, whether it made one: its key picture is not there yet).
        Every wake() is followed by done()."""
        with self._cv:
            self.last_use = self._clock()
            self.busy += 1
            if self.open_gen and self.key_gen == self.open_gen:
                return self.open_gen, False
            if self.open_gen or self.making:
                return self.open_gen or self.making, True
            self._wanted = True
            self._cv.notify_all()
            return self.gen + 1, True

    def wait_key(self, gen, limit=WAIT_S, going=lambda: True):
        """Wait until connection `gen` (or a later one) has its first key picture in memory.  LookError where it
        gives none: `failed` (it could not be made, or ended), `timeout` (no key picture within `limit`)."""
        from .recent import LookError
        t0 = self._clock()
        with self._cv:
            while True:
                if self.key_gen >= gen and self.open_gen:
                    return
                if gen in self._outcome:
                    raise LookError(self._outcome[gen], "failed")
                if self._stopping or not going():
                    raise LookError(f"{self.cid} was stopped while it connected.", "failed")
                left = t0 + limit - self._clock()
                if left <= 0:
                    raise LookError(f"no key picture came from {self.cid} in {limit:.0f} s after it was woken from "
                                    f"standby: a camera sends one every few seconds, one with a longer key picture "
                                    f"interval needs that long.", "timeout")
                self._cv.wait(min(0.25, left))

    def done(self):
        """A request that wake() let in has been answered: the idle time counts from now."""
        with self._cv:
            self.busy = max(0, self.busy - 1)
            self.last_use = self._clock()
            self._cv.notify_all()

    def state(self):
        """For the camera's status reply (control.py)."""
        with self._cv:
            return {"connected": bool(self.open_gen), "connections": self.gen, "facts": dict(self.facts or {}) or None,
                    "learning": dict(self.learning), "idle_seconds": self.idle_s,
                    "unused_seconds": round(max(0.0, self._clock() - self.last_use), 1)}
