"""sara.listen - the sound of a camera's microphone, for a program: `sara listen`.

The sound alone, over a connection of its own (an RTSP camera is asked for its sound and sends no picture; one that sends nothing
then is asked for both, and the picture is thrown away), as plain samples: 16-bit, mono, 16000 a second, the form that speech
recognition takes.  Nothing is written to a file, and the camera need not run in Sara.
"""
import time

import av

from . import auth

RATE = 16000
ANSWER_S = 8.0          # a camera is waited for this long
QUIET_S = 15.0          # and one that sent sound and stops, this long (silence is sound too: the samples go on)


class ListenError(Exception):
    """Why there is no sound, in words for the camera's owner.  error: the same in one word, for a program."""
    def __init__(self, text, error="listen_failed"):
        super().__init__(text)
        self.error = error


class _Nothing(Exception):
    """The camera answered, and sent no sound."""


def _pieces(own, options, alone):
    """The sound over one connection.  alone: only the sound is asked for, and _Nothing says that none came."""
    asked = time.monotonic()
    with av.open(own, options=options, timeout=(ANSWER_S, QUIET_S)) as f:
        if not f.streams.audio:
            raise ListenError("the camera sends no sound (its microphone is switched on in the camera's own settings, "
                              "where it has one)", "no_sound")
        came = time.monotonic()
        if alone and came - asked > ANSWER_S:               # (FFmpeg waited in vain for a first packet)
            raise _Nothing
        to, first = av.AudioResampler(format="s16", layout="mono", rate=RATE), True
        try:
            for packet in f.demux():
                if packet.stream.type != "audio":
                    if time.monotonic() - came > QUIET_S:   # (the picture goes on without the sound)
                        raise ListenError("the camera sends its picture and no sound" if first else
                                          "the camera stopped sending sound, its picture goes on")
                    continue
                if packet.stream.index != f.streams.audio[0].index:
                    continue
                came, first = time.monotonic(), False
                try:
                    frames = packet.decode()
                except av.error.InvalidDataError:           # (one broken packet is not the end of the sound)
                    continue
                for frame in frames:
                    frame.pts = None                        # (a camera whose clock steps: the samples count, not its times)
                    for part in to.resample(frame):
                        yield bytes(part.planes[0])[:part.samples * 2]
        except av.error.ExitError:                          # (QUIET_S without a packet)
            if alone and first:
                raise _Nothing from None
            raise


def samples(url, opened=None):
    """The sound of a camera as it comes, in pieces of bytes, until the camera ends it.  opened: called with the first of it."""
    own = auth.resolve_input_uri(url, quiet=True)
    if not own:
        raise ListenError("the camera gave no address for its stream")
    ways = [({}, False)]
    if own.lower().startswith("rtsp://"):                   # (sonoff-hack's cameras send no sound without the picture)
        tcp = {"rtsp_transport": "tcp"}
        ways = [({**tcp, "allowed_media_types": "audio"}, True), (tcp, False)]
    try:
        for options, alone in ways:
            try:
                for piece in _pieces(own, options, alone):
                    if opened:
                        opened()
                        opened = None
                    yield piece
                return
            except _Nothing:
                continue
    except (av.error.HTTPUnauthorizedError, av.error.HTTPForbiddenError):
        raise ListenError("the camera refuses the login", "listen_refused") from None
    except av.error.FFmpegError as e:                       # (its words name the address: only the reason is told)
        raise ListenError(f"the camera did not answer, or stopped sending ({e.strerror or type(e).__name__})") from None


HELP = f"""\
sara listen ID > FILE     the camera's microphone on standard output, for a program: plain samples, 16-bit, mono, {RATE} a
                          second (sara listen ID | aplay -r {RATE} -f S16_LE)
  --json                  its first line, and why it ended, for a program: on standard error

It goes on until the camera ends it or the program that reads it does. The camera need not run in Sara: this is a connection
of its own, without the picture (a camera that sends no sound alone is asked for both, and the picture is thrown away).
Before you listen to people, know what the law says where the camera hangs: in many countries sound is forbidden where
pictures are allowed."""
