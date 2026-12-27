"""A clip of a camera's video, made when one is asked for (`sara clip`): a stretch of the packets a camera
keeps in memory (recent.py) written to a file, as they came or made small for whoever has to read it.

    copy    the camera's packets from the key picture before the stretch on, written the way `-e copy`
            records (avwriter.AVWriter without an encoder): exact, and no picture is decoded
    keys    the key pictures alone, each shown until the next one came, scaled and encoded: one decoded
            picture per key picture interval, about 150 for five minutes whatever the camera sends
    video   every picture decoded, at most `fps` of them a second kept, scaled and encoded: full motion in
            a small file, for the cost of a decoder and an encoder over the stretch

A clip is made of a list of packets in the order they came, each with `t` (when it came, time.time()),
`key`, `data`, its times as the camera gave them (`pts`, `dts`, `dur` in `tb`) and `conn`, the connection
it came over (recent._Conn: what a decoder needs, and `cam`, the campacket.CamStream a file is made with).
Where they are kept is not its business: today memory, later the recordings on disk.

Its times are the ones a recording of the same packets has: the camera's own within a connection, held
against the time each packet came where the camera's clock steps (avwriter._Timeline, which is given the
packets' arrival as its clock).  Its first picture is at 0; the reply says when that picture and the last
came, by this computer's clock.  A clip is one connection and has no sound yet."""
import bisect
import logging
import os
import time
from fractions import Fraction

import av

from .recent import LookError, clock_text, moment, decoder, EARLY_S, memory_more
from .util import short_err

KINDS = ("copy", "keys", "video")
MAX_S = 900.0                   # a clip is this long at most (15 min)
WIDTH = 640                     # of a clip that is encoded, where none is asked for
FPS = 10.0                      # pictures a second at most in a clip --as video, where none is asked for
MAX_SPEED = 1000.0
CUT = ("the camera's connection ended at", "a clip is ")      # how the notes of a clip cut short begin
FORMATS = {".mp4": "mp4", ".mov": "mov", ".mkv": "matroska"}
ENCODERS = ("libx264",)         # tried first; then whatever H.264 encoder the build has
ENCODER_OPTS = {"libx264": {"preset": "veryfast", "crf": "23"}}
TB = Fraction(1, 1000)          # of a clip that is encoded: milliseconds
# Decoder threads of a clip that is encoded: four, and no more than a quarter of the cores, frame threads
# (recent.decoder).  The software decoder is nearly all of the time a clip --as video takes (scaling a 2160p
# picture to 640 took 0.4 ms, the encoder at 640x360 less).  Five minutes of the 2160p HEVC test camera at 25
# a second, in its process (a 24-core PC, December 2026): 1 thread 89.5 s; slice threads alone (PyAV's
# default, which only a stream cut into rows gains from: the test camera's is) 49 s with 2, 30.5 s with 4,
# 27 s with 8; frame threads 24.4 s with 4.  While a clip was made the process held 130 to 280 MB more (the
# decoder's pictures, 12 MB each at 2160p); afterwards, with give_back(), 0 to 3 MB more with slice threads
# and 31 MB more with frame threads after five clips (22 after the first, none more after the next four).
# A 1080p camera at 10 a second: 6.2 s with 1 thread, 2.2 s with 4 frame threads.
THREADS = max(1, min(4, (os.cpu_count() or 1) // 4))


def make(kept, path, start, end=None, as_="copy", width=WIDTH, fps=FPS, speed=1.0, held_s=0.0, threads=None,
         files=None, on_standby=False):
    """Write the clip of `kept` from `start` to `end` (None: the newest packet) to `path` (.mp4, .mov, .mkv)
    -> what it holds (api.py, `clip`): {"path", "bytes", "as", "from" and "to" (moments: when its first and
    its last picture came), "seconds" (its length), "pictures", "decoded" (pictures decoded for it), "codec",
    "encoder", "width", "height", "source_width", "source_height", "ms", "notes"}, and "goes_on": the moment
    a clip that ended before `end` goes on from (None when it did not).  LookError where there is none, said
    in the asker's terms.  `files`: the packets are a recording's (recordings.Opened, the file they are of):
    a copy is then the file's own packets and its sound (_remux)."""
    t0 = time.monotonic()
    if as_ not in KINDS:
        raise LookError(f"--as is one of {', '.join(KINDS)}, not {as_!r}", "bad_parameter")
    fmt = FORMATS.get(os.path.splitext(path)[1].lower())
    if fmt is None:
        raise LookError(f"a clip is a file ending in {', '.join(FORMATS)}", "bad_parameter")
    if not os.path.isdir(os.path.dirname(path) or "."):
        raise LookError(f"cannot write {path}: there is no such folder", "bad_parameter")
    notes = []
    run = stretch(kept, start, end, notes, held_s, on_standby)
    times = timeline(run)
    part = f"{path}.part"
    goes_on = run[-1].t if any(n.startswith(CUT) for n in notes) else None
    try:
        if as_ == "copy" and files is not None:
            info = _remux(run, files, part, fmt)
        elif as_ == "copy":
            info = _copy(run, part, fmt, notes)
        else:
            info = _encoded(run, times, part, fmt, as_, width, fps, speed,
                            THREADS if threads is None else threads, notes)
        info.update(_length(part))
        os.replace(part, path)
    except OSError as e:
        raise LookError(f"cannot write {path}: {e.strerror or e}", "bad_parameter")
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    sound = info.pop("sound", None)
    if sound:
        notes.append(f"with the recording's sound ({sound})")
    elif files is not None and files.audio and as_ != "copy":
        notes.append(f"video only: --as copy carries the recording's sound ({files.audio})")
    elif files is None:
        notes.append("video only: a clip of memory has no sound")
    size, ms = os.path.getsize(path), round((time.monotonic() - t0) * 1000)
    logging.info(f"[Clip] --as {as_} {clock_text(run[0].t)} to {clock_text(run[-1].t)}: {info['pictures']} pictures, "
                 f"{size / 1048576:.1f} MB in {ms / 1000:.1f} s -> {path}")
    return {"path": path, "bytes": size, "as": as_, "from": moment(run[0].t), "to": moment(run[-1].t),
            "seconds": info.pop("seconds"), "pictures": info.pop("pictures"), "decoded": info.pop("decoded"),
            "codec": info.pop("codec"), "encoder": info.pop("encoder", None), **info, "ms": ms, "notes": notes,
            "goes_on": goes_on}


# ---------------------------------------------------------------------- which packets, at which times

def stretch(kept, start, end, notes, held_s=0.0, on_standby=False):
    """The packets of the clip: from the key picture at or before `start` to the last that came by `end`,
    of that key picture's connection, MAX_S at most.  What was cut is said in `notes`."""
    if not kept:
        raise LookError("no picture yet: the camera has not sent one since Sara started")
    keys = [i for i, k in enumerate(kept) if k.key]
    if not keys:
        raise LookError("no key picture in memory yet: a clip begins with one")
    first, last = kept[keys[0]].t, kept[-1].t
    a = float(start)
    b = last if end is None else min(float(end), last)
    if a > last:
        raise LookError(f"nothing in memory from that time yet: the newest picture came at {clock_text(last)}",
                        "not_held")
    if b < first - EARLY_S or a > b:
        more = memory_more(first, last, held_s, on_standby)
        raise LookError(f"nothing in memory from that time: it holds {clock_text(first)} to {clock_text(last)} "
                        f"({last - first:.0f} s; {more})", "not_held")
    if a < first:
        if a < first - EARLY_S:
            notes.append(f"memory begins at {clock_text(first)}: the clip begins there, not at {clock_text(a)}")
        k = keys[0]
    else:
        key_t = [kept[i].t for i in keys]
        k = keys[bisect.bisect_right(key_t, a) - 1]
    conn, i = kept[k].conn, k
    while i + 1 < len(kept) and kept[i + 1].t <= b:
        nxt = kept[i + 1]
        if nxt.conn is not conn:
            notes.append(f"the camera's connection ended at {clock_text(kept[i].t)}: the clip ends there "
                         f"(a clip is one connection)")
            break
        if nxt.t - kept[k].t > MAX_S:
            notes.append(f"a clip is {MAX_S / 60:.0f} min at most: it ends at {clock_text(kept[i].t)}")
            break
        i += 1
    return kept[k:i + 1]


def timeline(run):
    """The time of each packet's picture in the clip, in seconds, the first at 0: what a recording of
    these packets writes (avwriter._Timeline, with the time each packet came as its clock)."""
    from .avwriter import _Timeline, TimestampWatch
    now = [run[0].t]
    watch = TimestampWatch(live=True)
    watch.SAY_AFTER = float("inf")      # (the camera's recorder says that, not every clip)
    tl = _Timeline(run[0].t, None, watch, clock=lambda: now[0])
    out = []
    for p in run:
        now[0] = p.t
        dts = p.dts if p.dts is not None else p.pts
        src = dts * p.tb if dts is not None and p.tb else None
        lead = float((p.pts - dts) * p.tb) if src is not None and p.pts is not None else 0.0
        out.append(tl.map(src) + max(0.0, lead))
    return out


def _rate(run):
    """Pictures a second over the stretch (a file's nominal rate; its times are the pictures' own)."""
    span = run[-1].t - run[0].t
    return max(1, round((len(run) - 1) / span)) if span > 0 else 25


def _length(path):
    """{"seconds": the file's length as a player reads it}."""
    with av.open(path) as c:
        v = c.streams.video[0]
        seconds = c.duration / 1e6 if c.duration else float((v.duration or 0) * (v.time_base or 0))
        return {"seconds": round(seconds, 2)}


# ---------------------------------------------------------------------- --as copy

def _copy(run, path, fmt, notes):
    from .avwriter import AVWriter, CopyRefused, TimestampWatch
    from .campacket import CamPacket
    conn = run[0].conn
    cam = conn.cam
    if cam is None:
        raise LookError(f"the camera's {conn.codec} packets cannot be written as they are; --as video can",
                        "bad_parameter")

    def packet(p):
        return CamPacket(p.data, p.pts, p.dts, p.tb, p.key, cam, p.dur)

    now = [run[0].t]
    watch = TimestampWatch(live=True)
    watch.SAY_AFTER = float("inf")
    first = packet(run[0])
    mux = {"f": fmt, **({"movflags": "+faststart"} if fmt in ("mp4", "mov") else {})}
    try:
        w = AVWriter(None, path=path, width=cam.width or conn.width, height=cam.height or conn.height,
                     fps=_rate(run), encoder="copy", source_codec=cam.codec, first=first, audio_enable=False,
                     mux_opts=mux, timestamps=watch, clock=lambda: now[0])
    except CopyRefused as e:
        raise LookError(f"{e}; --as video can", "bad_parameter") from e
    except av.error.FFmpegError as e:
        raise LookError(f"the file cannot be made: {short_err(e)}", "failed") from e
    try:
        for p in run:
            pk = first if p is run[0] else packet(p)
            if not w.takes(pk):
                notes.append(f"the camera's stream changed at {clock_text(p.t)} (other parameter sets): "
                             f"the clip ends there")
                break
            now[0] = p.t
            w.write_packet(pk)
    finally:
        w.close()
    w_, h_ = cam.width or conn.width, cam.height or conn.height
    return {"codec": cam.codec, "encoder": None, "width": w_, "height": h_, "source_width": w_, "source_height": h_,
            "pictures": w.v_frames, "decoded": 0}


def _remux(run, o, path, fmt):
    """--as copy of a recording: the file's own packets from the run's first picture (a key picture) to its
    last, and the file's sound of that stretch, their times less the first picture's.  Nothing is decoded or
    encoded: the recording's pictures (the camera's where it recorded with -e copy, Sara's encoder's
    otherwise) and its sound as they are in it."""
    first, last = run[0], run[-1]
    t0, t1 = float(first.pts * o.tb), float(max(k.pts for k in run) * o.tb)
    opts = {"movflags": "+faststart"} if fmt in ("mp4", "mov") else {}
    n, sound = 0, None
    with av.open(o.path) as src, av.open(path, "w", format=fmt, options=opts) as out:
        v = src.streams.video[0]
        au = src.streams.audio[0] if src.streams.audio else None
        ov = out.add_stream_from_template(v, opaque=True)       # as in relay.header(): AV1 is read by libdav1d
        oa = out.add_stream_from_template(au) if au is not None else None
        src.seek(first.pts, stream=v, backward=True, any_frame=False)
        video_done = False
        for p in src.demux(*([v] + ([au] if au is not None else []))):
            if p.pts is None or p.dts is None or not p.size:
                continue
            at = float(p.pts * p.time_base)
            if p.stream is v:
                if video_done or p.dts < first.dts:
                    continue
                if p.dts > last.dts:
                    video_done = True
                    if au is None:
                        break
                    continue
                shift, stream = int(round(t0 / p.time_base)), ov
                n += 1
            else:
                if at < t0:
                    continue
                if at > t1 + float(p.duration or 0) * float(p.time_base):
                    if video_done:
                        break
                    continue
                shift, stream = int(round(t0 / p.time_base)), oa
                sound = au.codec_context.name
            p.pts -= shift
            p.dts -= shift
            p.stream = stream
            out.mux(p)
    conn = first.conn
    return {"codec": conn.sends, "encoder": o.encoder, "width": conn.width, "height": conn.height,
            "source_width": conn.width, "source_height": conn.height, "pictures": n, "decoded": 0, "sound": sound}


# ---------------------------------------------------------------------- --as keys, --as video

def _encoder(container, w, h, rate):
    """A video stream of the container with an H.264 encoder: libx264 where the build has it, else its own."""
    names = list(ENCODERS)
    try:
        own = av.Codec("h264", "w").name
        if own not in names:
            names.append(own)
    except Exception:
        pass
    why = "this FFmpeg build has no H.264 encoder"
    for name in names:
        try:
            s = container.add_stream(name, rate=rate)
            s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt = w, h, "yuv420p"
            s.codec_context.sample_aspect_ratio = Fraction(1, 1)   # square pixels, said: a player without it may
            s.codec_context.time_base = TB                         # guess another shape (Telegram, 12-19)
            s.time_base = TB
            s.codec_context.options = dict(ENCODER_OPTS.get(name, {}))
            s.codec_context.open()
            return s
        except Exception as e:
            why = f"{name}: {short_err(e)}"
            logging.debug(f"[Clip] {why}")
    raise LookError(f"no encoder for the clip ({why})", "failed")


def _encoded(run, times, path, fmt, as_, width, fps, speed, threads, notes):
    conn = run[0].conn
    ctx = decoder(conn, threads, "a clip")
    speed = float(speed or 1.0)
    want = [i for i, p in enumerate(run) if p.key] if as_ == "keys" else list(range(len(run)))
    step = 1.0 / float(fps) if as_ == "video" else 0.0
    # (the length of a file's last picture is one interval at this rate: the camera's own for key pictures)
    rate = max(1, round(float(fps))) if as_ == "video" else _rate(run)
    end_t = times[-1] / speed                   # (keys) the last picture is shown up to the stretch's end
    opts = {"movflags": "+faststart"} if fmt in ("mp4", "mov") else {}
    out = av.open(path, "w", format=fmt, options=opts)
    state = {"stream": None, "size": None, "source": None, "pts": -1, "next": 0.0, "n": 0, "last": None}

    def put(frame, t):
        """Encode this decoded picture at clip time t (seconds)."""
        pts = int(round(t / TB))
        if pts <= state["pts"]:
            return
        if state["stream"] is None:
            sw, sh = frame.width, frame.height
            ow = max(16, min(int(width), sw)) & ~1
            oh = max(2, int(round(sh * ow / sw))) & ~1
            state["source"], state["size"] = [sw, sh], (ow, oh)
            state["stream"] = _encoder(out, ow, oh, rate)
        ow, oh = state["size"]
        small = frame.reformat(ow, oh, "yuv420p", interpolation="AREA")
        small.pts, small.time_base = pts, TB
        state["pts"] = pts
        state["last"] = frame if as_ == "keys" else None
        out.mux(state["stream"].encode(small))
        state["n"] += 1

    def took(frames):
        for f in frames:
            if not f.width or not f.height or f.pts is None:
                continue
            t = times[f.pts] / speed
            if step:
                if t + 1e-6 < state["next"]:
                    continue                    # more pictures a second than asked for
                state["next"] = max(state["next"] + step, t - step)
            put(f, t)

    decoded = 0
    try:
        for i in want:
            p = av.Packet(run[i].data)
            p.pts = p.dts = i                   # a picture comes out with the index of its packet
            decoded += 1
            try:
                took(ctx.decode(p))
            except av.error.FFmpegError as e:
                logging.debug(f"[Clip] a packet was refused ({short_err(e)}); on with the next")
        try:
            took(ctx.decode(None))
        except av.error.FFmpegError:
            pass
        if state["stream"] is None:
            raise LookError("the decoder made no picture of what is in memory")
        if as_ == "keys" and state["last"] is not None and end_t > state["pts"] * TB + 0.05:
            put(state["last"], end_t)           # the last key picture lasts to the end of the stretch
        state["last"] = None
        out.mux(state["stream"].encode(None))
        name = state["stream"].codec_context.name
    finally:
        out.close()
        del ctx
    ow, oh = state["size"]
    return {"codec": "h264", "encoder": name, "width": ow, "height": oh, "source_width": state["source"][0],
            "source_height": state["source"][1], "pictures": state["n"], "decoded": decoded}


# ---------------------------------------------------------------------- a request from the control channel

def answer(recent, request):
    """`{"cmd": "clip", "path": FILE, "from": T, "to": T, "as": ..., "width": W, "fps": F, "speed": N}` of the
    control channel (control.py) -> its reply (api.py: `clip`).  Times as time.time() counts them."""
    from .api import failure
    path = request.get("path")
    if not path or not os.path.isabs(path):
        return failure("bad_parameter", "clip needs the absolute path of the file to write.")
    try:
        start = float(request["from"])
        end = None if request.get("to") is None else float(request["to"])
    except (KeyError, TypeError, ValueError):
        return failure("bad_parameter", "a clip needs from (and may have to): times in seconds.")
    as_ = request.get("as") or "copy"
    if as_ not in KINDS:
        return failure("bad_parameter", f"as is one of {', '.join(KINDS)}.")
    try:
        width = int(request.get("width") or WIDTH)
        if not 16 <= width <= 8192:
            raise ValueError
    except (TypeError, ValueError):
        return failure("bad_parameter", "width is the clip's width in pixels, 16 to 8192.")
    try:
        fps = float(request.get("fps") or FPS)
        speed = float(request.get("speed") or 1.0)
        if not (0.1 <= fps <= 120 and 1.0 <= speed <= MAX_SPEED):
            raise ValueError
    except (TypeError, ValueError):
        return failure("bad_parameter", f"fps is 0.1 to 120 pictures a second, speed 1 to {MAX_SPEED:.0f}.")
    if as_ == "copy" and (speed != 1.0 or request.get("fps") or request.get("width")):
        return failure("bad_parameter", "a copy is the camera's packets as they came: width, fps and speed are for "
                                        "as keys and as video.")
    try:
        threads = request.get("threads")             # (not an option of sara clip: for measuring THREADS)
        threads = None if threads is None else max(1, min(16, int(threads)))
    except (TypeError, ValueError):
        threads = None
    try:
        info = recent.clip(path, start, end, as_=as_, width=width, fps=fps, speed=speed, threads=threads)
    except LookError as e:
        return failure(e.code, str(e), held=recent.held())
    except Exception as e:
        logging.warning(f"[Clip] a clip could not be made: {type(e).__name__}: {short_err(e)}")
        return failure("failed", f"{type(e).__name__}: {short_err(e)}", held=recent.held())
    return {"ok": True, **info}
