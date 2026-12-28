"""sara.listen - the sound of a camera's microphone, for a program: `sara listen`.

The sound alone, over a connection of its own (an RTSP camera is asked for its sound and sends no picture), as plain samples:
16-bit, mono, 16000 a second, the form that speech recognition takes.  Nothing is written to a file, and the camera need not run
in Sara.
"""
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


def samples(url, opened=None):
    """The sound of a camera as it comes, in pieces of bytes, until the camera ends it.  opened: called once it is there."""
    own = auth.resolve_input_uri(url, quiet=True)
    if not own:
        raise ListenError("the camera gave no address for its stream")
    rtsp = own.lower().startswith("rtsp://")
    options = {"rtsp_transport": "tcp", "allowed_media_types": "audio"} if rtsp else {}
    try:
        with av.open(own, options=options, timeout=(ANSWER_S, QUIET_S)) as f:
            if not f.streams.audio:
                raise ListenError("the camera sends no sound (its microphone is switched on in the camera's own settings, "
                                  "where it has one)", "no_sound")
            to = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            if opened:
                opened()
            for packet in f.demux(f.streams.audio[0]):
                try:
                    frames = packet.decode()
                except av.error.InvalidDataError:           # (one broken packet is not the end of the sound)
                    continue
                for frame in frames:
                    frame.pts = None                        # (a camera whose clock steps: the samples count, not its times)
                    for part in to.resample(frame):
                        yield bytes(part.planes[0])[:part.samples * 2]
    except (av.error.HTTPUnauthorizedError, av.error.HTTPForbiddenError):
        raise ListenError("the camera refuses the login", "listen_refused") from None
    except av.error.FFmpegError as e:                       # (its words name the address: only the reason is told)
        raise ListenError(f"the camera did not answer, or stopped sending ({e.strerror or type(e).__name__})") from None


HELP = f"""\
sara listen ID > FILE     the camera's microphone on standard output, for a program: plain samples, 16-bit, mono, {RATE} a
                          second (sara listen ID | aplay -r {RATE} -f S16_LE)
  --json                  its first line, and why it ended, for a program: on standard error

It goes on until the camera ends it or the program that reads it does. The camera need not run in Sara: this is a connection
of its own, without the picture. Before you listen to people, know what the law says where the camera hangs: in many countries
sound is forbidden where pictures are allowed."""
