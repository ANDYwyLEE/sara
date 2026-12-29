"""relay.py and `sara stream`: a camera's packets, live, as a Matroska stream for a program with its own decoder;
the camera's own work never waits for a reader."""
import io
import json
import os
import socket
import struct
import signal
import subprocess
import sys
import threading
import time

import av
import pytest

from sara import api
from sara import cams
from sara import relay
from sara.recent import Recent
from test_recent import H, T0, W, av1, camera, which

STEP = 0.04                 # the test camera sends 25 pictures a second


@pytest.fixture(scope="module")
def cam(tmp_path_factory):
    return camera(tmp_path_factory.mktemp("stream"), n=100)


def packets(path):
    with av.open(path) as c:
        vs = c.streams.video[0]
        return [(bytes(p), p.is_keyframe, p.pts, p.dts, p.duration, p.time_base)
                for p in c.demux(vs) if p.dts is not None]


def begin(r, path):
    with av.open(path) as c:
        r.begin(c.streams.video[0])


def feed(r, pkts, start, every=STEP, first=0):
    """Hand packets to the memory as a camera's decoder thread does, at the times given."""
    for i, (data, key, pts, dts, dur, tb) in enumerate(pkts):
        r.add(data, key, t=start + (first + i) * every, pts=pts, dts=dts, dur=dur, tb=tb)


class Stream:
    """One stream of a memory, read as the launcher reads it: the relay's thread writes into one end of a socket
    pair; `reply`, then `pieces()` / `video()` from the other end."""

    def __init__(self, r, start=None, read=True):
        self.mine, self.theirs = socket.socketpair()
        for end in (self.mine, self.theirs):     # what memory holds fits before anything is read, as on Linux (a
            for opt in (socket.SO_SNDBUF, socket.SO_RCVBUF):        # Mac's socket pair holds 8 KB: the writer waited)
                end.setsockopt(socket.SOL_SOCKET, opt, 1 << 21)
        self.r = r
        self.thread = threading.Thread(target=self._run, args=(start,), daemon=True)
        self.thread.start()
        self.f = self.theirs.makefile("rb")
        self.reply = json.loads(self.f.readline()) if read else None

    def _run(self, start):
        try:
            self.r.relay.serve(self.mine, start)
        finally:
            try:
                self.mine.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.mine.close()

    def all(self, timeout=10):
        """Every piece until the stream's end: (Matroska bytes, the end record or None)."""
        data, end = b"", None
        self.theirs.settimeout(timeout)
        for kind, body in relay.read_pieces(self.f):
            if kind == "D":
                data += body
            else:
                end = body
        return data, end

    def reader(self):
        return self.r.relay.readers[0]


def caught_up(r, n=1, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rs = list(r.relay.readers)
        if len(rs) >= n and all(x.idle.is_set() and not x.q for x in rs):
            return True
        time.sleep(0.005)
    return False


def decoded(data):
    """What a program gets from the stream: START_T, and (t, which picture) of every decoded picture."""
    with av.open(io.BytesIO(data), format="matroska") as c:
        v = c.streams.video[0]
        start = float(c.metadata["START_T"])
        frames = [(start + float(f.pts * v.time_base), which(f.to_ndarray(format="rgb24")))
                  for f in c.decode(v)]
        return start, frames, v.codec_context.name, (v.codec_context.width, v.codec_context.height), c.metadata


# ---------------------------------------------------------------- the stream itself

def test_the_stream_is_the_camera_s_pictures_from_a_key_picture_each_once_with_its_moment(cam):
    """A stream asked for from a moment begins with the key picture before it, sends what memory holds and goes
    on live: every picture once, in order, and START_T + timestamp is the moment its packet came."""
    r = Recent(60.0, clock=lambda: T0 + 1000.0)
    begin(r, cam)
    pkts = packets(cam)
    feed(r, pkts[:50], T0)
    s = Stream(r, start=T0 + 25 * STEP + 0.01)          # picture 25: its key picture is 20
    assert s.reply == {"ok": True, "start": round(T0 + 20 * STEP, 6), "codec": "h264", "width": W, "height": H,
                       "notes": []}
    assert caught_up(r)
    feed(r, pkts[50:], T0, first=50)                    # live: the camera goes on
    assert caught_up(r)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    data, end = s.all()
    start, frames, codec, size, meta = decoded(data)
    assert codec == "h264" and size == (W, H) and start == T0 + 20 * STEP
    assert [w for _, w in frames] == [i % 64 for i in range(20, 100)]
    assert all(abs(t - (T0 + i * STEP)) < 0.0015 for t, i in zip([t for t, _ in frames], range(20, 100)))
    assert meta["creation_time"].startswith(time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(T0 + 20 * STEP)))
    assert end == {"ended": "stopped", "message": relay.STOPPED, "to": round(T0 + 99 * STEP, 6), "pictures": 80}


def test_a_stream_of_now_begins_with_the_newest_key_picture(cam):
    r = Recent(60.0)
    begin(r, cam)
    feed(r, packets(cam)[:55], T0)
    s = Stream(r)
    assert s.reply["start"] == round(T0 + 50 * STEP, 6)
    assert caught_up(r)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    data, end = s.all()
    assert [w for _, w in decoded(data)[1]] == list(range(50, 55)) and end["pictures"] == 5


def test_a_moment_before_memory_begins_where_memory_begins_with_a_note(cam):
    r = Recent(60.0)
    begin(r, cam)
    feed(r, packets(cam)[:30], T0)
    s = Stream(r, start=T0 - 60)
    assert s.reply["start"] == T0 and "memory begins at" in s.reply["notes"][0]
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    s.all()


@pytest.mark.parametrize("codec", ["libx264", "libx265"])
def test_parameter_sets_out_of_band_go_into_the_header_and_the_packets_get_lengths(tmp_path, codec):
    """What an RTSP camera gives (its parameter sets in the stream's extradata, Annex B packets): FFmpeg's header
    makes an avcC / hvcC of them, and the packets go in with lengths in place of start codes."""
    from test_copy import has_encoder
    if not has_encoder(codec):
        pytest.skip(f"no {codec} here")
    path = str(tmp_path / "cam.mkv")
    src = camera(tmp_path, n=40, codec=codec)
    with av.open(src) as i, av.open(path, "w", format="matroska") as o:  # a stream whose extradata holds the sets
        vs = i.streams.video[0]
        os_ = o.add_stream_from_template(vs)
        for p in i.demux(vs):
            if p.dts is not None:
                p.stream = os_
                o.mux(p)
    hevc = codec == "libx265"
    with av.open(path) as c:
        vs = c.streams.video[0]
        bsf = av.bitstream.BitStreamFilterContext("hevc_mp4toannexb" if hevc else "h264_mp4toannexb", vs)
        r = Recent(60.0)
        r.begin(vs)
        r._conn.extradata = _sets_of(r._conn.extradata, hevc)
        n = 0
        for p in c.demux(vs):
            if p.dts is None:
                continue
            for q in bsf.filter(p):
                r.add(bytes(q), q.is_keyframe, t=T0 + n * STEP, pts=q.pts, dts=q.dts, dur=q.duration,
                      tb=q.time_base)
                n += 1
    assert relay.needs_lengths(r._conn)
    s = Stream(r, start=T0)
    assert caught_up(r)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    data, _ = s.all()
    _, frames, name, _, _ = decoded(data)
    assert name == ("hevc" if hevc else "h264") and [w for _, w in frames] == list(range(40))


def test_an_av1_camera_s_stream(tmp_path):
    """The wheel reads AV1 with libdav1d, and by that name no stream could be made: "UnknownCodecError: libdav1d"."""
    from test_copy import has_encoder
    if not has_encoder("libsvtav1") or "libdav1d" not in av.codecs_available:
        pytest.skip("no AV1 here")
    path = av1(tmp_path / "cam.mkv")
    r = Recent(60.0)
    begin(r, path)
    feed(r, packets(path), T0)
    s = Stream(r, start=T0)
    assert s.reply["ok"] and s.reply["codec"] == "av1"
    assert caught_up(r)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    data, _ = s.all()
    _, frames, _, size, _ = decoded(data)
    assert size == (W, H) and [w for _, w in frames] == list(range(40))


def _sets_of(extradata, hevc):
    """The parameter sets of an avcC / hvcC, each behind a four-byte start code: as FFmpeg's RTSP reader gives a
    camera's."""
    out = []
    if not hevc:
        n, i = extradata[5] & 0x1f, 6
        for _ in range(n):
            size = int.from_bytes(extradata[i:i + 2], "big")
            out.append(extradata[i + 2:i + 2 + size])
            i += 2 + size
        n, i = extradata[i], i + 1
        for _ in range(n):
            size = int.from_bytes(extradata[i:i + 2], "big")
            out.append(extradata[i + 2:i + 2 + size])
            i += 2 + size
    else:
        arrays, i = extradata[22], 23
        for _ in range(arrays):
            count, i = int.from_bytes(extradata[i + 1:i + 3], "big"), i + 3
            for _ in range(count):
                size = int.from_bytes(extradata[i:i + 2], "big")
                out.append(extradata[i + 2:i + 2 + size])
                i += 2 + size
    return b"".join(b"\0\0\0\1" + x for x in out)


def test_start_codes_become_lengths():
    data = b"\0\0\0\1\x67AB\0\0\1\x68C\0\0\0\1\x65DEF"
    assert relay.nal_lengths(data) == b"\0\0\0\3\x67AB\0\0\0\2\x68C\0\0\0\4\x65DEF"
    assert relay.nal_lengths(b"\0\0\0\4abcd") == b"\0\0\0\4abcd"           # (no start code: as it is)


def test_two_pictures_that_came_in_the_same_millisecond_are_a_millisecond_apart(cam):
    """A connection's first seconds come at once (FFmpeg reads them while it opens the stream): their moments
    are the same, and a timestamp that does not go forward is refused by some muxers a reader may write to."""
    r = Recent(60.0)
    begin(r, cam)
    feed(r, packets(cam)[:20], T0, every=0.0)
    s = Stream(r, start=T0 - 0.5)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    data, _ = s.all()
    times = [t for t, _ in decoded(data)[1]]
    assert len(times) == 20 and all(b - a == pytest.approx(0.001, abs=1e-6) for a, b in zip(times, times[1:]))


# ---------------------------------------------------------------- reconnects

def test_a_reconnect_with_the_same_video_goes_on_from_its_key_picture_with_the_hole_in_time(cam):
    r = Recent(60.0)
    begin(r, cam)
    pkts = packets(cam)
    feed(r, pkts[:30], T0)
    s = Stream(r, start=T0)
    begin(r, cam)                                        # the camera's next connection, the same video
    feed(r, pkts[35:60], T0 + 10.0)                      # it begins between key pictures, 10 s later
    assert caught_up(r)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    data, end = s.all()
    frames = decoded(data)[1]
    assert [w for _, w in frames] == list(range(30)) + list(range(40, 60))      # from its first key picture
    assert frames[30][0] == pytest.approx(T0 + 10.0 + 5 * STEP, abs=0.0015)     # the hole is in the times
    assert end["ended"] == "stopped"


def test_a_reconnect_with_other_video_ends_the_stream_with_changed(cam, tmp_path):
    r = Recent(60.0)
    begin(r, cam)
    feed(r, packets(cam)[:30], T0)
    s = Stream(r, start=T0)
    other = camera(tmp_path, name="big.ts", n=20, size=(W * 2, H * 2))
    begin(r, other)
    feed(r, packets(other), T0 + 5.0)
    data, end = s.all()
    assert end["ended"] == "changed" and f"{W}x{H} -> h264 {W * 2}x{H * 2}" in end["message"]
    assert len(decoded(data)[1]) == 30
    s2 = Stream(r)                                       # opened again: the new video
    assert (s2.reply["width"], s2.reply["height"]) == (W * 2, H * 2)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    s2.all()


@pytest.mark.parametrize("start", [None, "before", "after"])
def test_a_stream_asked_for_between_a_changed_reconnect_and_its_first_key_picture_waits_for_it(cam, tmp_path, start,
                                                                                            monkeypatch):
    """A camera reconnects with other video and its first packets are not a key picture (a server sends from where
    its stream is): memory holds the old video's key pictures and the new one's packets before its first.  A
    stream asked for then (`--from` just before the reconnect, just after it, or now) waits for the new video's key
    picture and begins with it.  It used to find no key picture to begin with: IndexError in the camera's log, and
    the caller waited for a reply until its time ran out (the first real client met it, 2026-12-12)."""
    monkeypatch.setattr(relay, "WAIT_KEY_S", 5)
    r = Recent(60.0)
    begin(r, cam)
    feed(r, packets(cam)[:30], T0)
    other = camera(tmp_path, name="big.ts", n=40, size=(W * 2, H * 2))
    pk = packets(other)
    begin(r, other)
    feed(r, pk[31:34], T0 + 5.0)                         # (a key picture every GOP = 10: 31..33 are not)
    at = {None: None, "before": T0 + 4.9, "after": T0 + 5.05}[start]
    t = threading.Timer(0.3, lambda: feed(r, pk[:10], T0 + 6.0))
    t.start()
    s = Stream(r, start=at)
    t.join()
    assert s.reply["ok"], s.reply
    assert (s.reply["width"], s.reply["height"]) == (W * 2, H * 2)
    assert s.reply["start"] == pytest.approx(T0 + 6.0, abs=0.002)          # the new video's first key picture
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    data, end = s.all()
    assert end["ended"] == "stopped" and len(decoded(data)[1]) == 10


# ---------------------------------------------------------------- the camera never waits

def test_a_reader_that_stops_reading_is_dropped_and_the_camera_does_not_wait(cam, monkeypatch):
    """The reader reads nothing: its socket fills, its thread blocks in a write, and its queue grows until it is
    BEHIND_S behind; then the queue is emptied at once.  Handing a packet over takes the same few microseconds
    all along, and memory holds no more than it would without the reader.  When the reader reads on it finds
    the stream's end and why."""
    monkeypatch.setattr(relay, "BEHIND_S", 2.0)
    big = [(p[0] * 40,) + p[1:] for p in packets(cam)]   # 40 times the bytes: the socket fills in a second
    clock = {"t": T0}
    r = Recent(1.0, clock=lambda: clock["t"])
    begin(r, cam)
    feed(r, big[:10], T0)
    s = Stream(r, start=T0)
    took = []
    for i in range(10, 400):
        clock["t"] = T0 + i * STEP
        data, key, pts, dts, dur, tb = big[i % len(big)]
        t0 = time.perf_counter()
        r.add(data, key, t=clock["t"], pts=pts, dts=dts, dur=dur, tb=tb)
        took.append(time.perf_counter() - t0)
    reader = s.reader()
    assert reader.ended[0] == "fell_behind" and len(reader.q) == 0
    # (the slowest one: far under a blocked write, which lasts until the reader is dropped; a shared runner's
    # scheduler took 11 ms from one of the 390 once)
    assert max(took) < 0.1 and sorted(took)[len(took) // 2] < 0.0005
    assert r.held()["seconds"] <= 1.5                   # (memory keeps its own second, not the reader's)
    data, end = s.all()
    assert end["ended"] == "fell_behind" and "did not keep up" in end["message"]


def test_a_reader_that_goes_away_is_forgotten(cam):
    r = Recent(60.0)
    begin(r, cam)
    pkts = packets(cam)
    feed(r, pkts[:20], T0)
    s = Stream(r, start=T0)
    assert caught_up(r)
    s.f.close()
    s.theirs.close()
    deadline = time.monotonic() + 10
    while r.relay.count() and time.monotonic() < deadline:
        feed(r, pkts[20:30], T0 + 1)
        time.sleep(0.05)
    assert r.relay.count() == 0


def test_a_reader_that_goes_away_while_the_camera_sends_nothing_is_forgotten_too(cam):
    """The camera is in a reconnect (no packets for minutes): a reader that leaves gives its place back within
    about a second, not at the camera's next picture; else readers that come and go meanwhile fill the camera's
    four places and the next is told `busy` (the hammering of 2026-12-12 met it 900 times in 980)."""
    r = Recent(60.0)
    begin(r, cam)
    feed(r, packets(cam)[:20], T0)
    s = Stream(r, start=T0)
    assert caught_up(r)
    s.f.close()
    s.theirs.close()
    deadline = time.monotonic() + 5
    while r.relay.count() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert r.relay.count() == 0


def test_a_stream_begun_from_far_back_may_take_its_time_to_catch_up(cam, monkeypatch):
    """A reader that asked to begin 30 s back is that far behind from the start: only falling further behind
    than BEHIND_S beyond it drops it."""
    monkeypatch.setattr(relay, "BEHIND_S", 1.0)
    clock = {"t": T0 + 99 * STEP}
    r = Recent(60.0, clock=lambda: clock["t"])
    begin(r, cam)
    feed(r, packets(cam), T0)
    s = Stream(r, start=T0, read=False)
    deadline = time.monotonic() + 5
    while not r.relay.readers and time.monotonic() < deadline:
        time.sleep(0.01)
    assert r.relay.readers[0].allowed == pytest.approx(1.0 + 99 * STEP)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    s.reply = json.loads(s.f.readline())
    data, end = s.all()
    assert end["pictures"] == 100


def test_a_stream_does_not_hold_what_memory_has_let_go(cam):
    """The packets a stream began with (half an hour of them, asked for from there) are its own only until they are
    written: a stream that goes on for days does not keep them beside the camera's memory."""
    r = Recent(60.0, clock=lambda: T0 + 99 * STEP)
    begin(r, cam)
    pkts = packets(cam)
    before = [sys.getrefcount(p[0]) for p in pkts]
    feed(r, pkts, T0)
    s = Stream(r, start=T0)
    assert caught_up(r)
    r.clear()
    held = [i for i, p in enumerate(pkts) if sys.getrefcount(p[0]) > before[i]]
    assert set(held) <= {0, 99}             # (the first and the last one it wrote)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    assert s.all()[1]["pictures"] == 100


def test_four_streams_at_once_and_one_more_is_told_busy(cam):
    r = Recent(60.0)
    begin(r, cam)
    feed(r, packets(cam)[:20], T0)
    streams = [Stream(r) for _ in range(relay.READERS)]
    assert all(s.reply["ok"] for s in streams)
    extra = Stream(r)
    assert extra.reply["ok"] is False and extra.reply["error"] == "busy"
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    for s in streams:
        assert s.all()[1]["ended"] == "stopped"


def test_a_camera_without_a_key_picture_waits_for_one_then_says_so(cam, monkeypatch):
    monkeypatch.setattr(relay, "WAIT_KEY_S", 0.3)
    r = Recent(60.0)
    begin(r, cam)
    s = Stream(r)
    assert s.reply["error"] == "no_pictures" and "no key picture has come in 0.3 s" in s.reply["message"]
    pkts = packets(cam)
    t = threading.Timer(0.1, lambda: feed(r, pkts[:12], T0))
    monkeypatch.setattr(relay, "WAIT_KEY_S", 5)
    t.start()
    s = Stream(r)                                        # the key picture comes while it waits
    assert s.reply["ok"]
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    s.all()


# ---------------------------------------------------------------- the launcher and the control channel

def test_the_launcher_writes_the_video_and_says_its_first_and_last_line(cam, tmp_path, capsys, monkeypatch):
    r = Recent(60.0)
    begin(r, cam)
    feed(r, packets(cam)[:30], T0)

    def control_stream(address, request, timeout=15.0):
        a, b = socket.socketpair()

        def run():
            r.relay.serve(a, request.get("from"))
            a.shutdown(socket.SHUT_RDWR)
            a.close()
        threading.Thread(target=run, daemon=True).start()
        threading.Timer(0.5, lambda: r.relay.end_all("stopped", relay.STOPPED)).start()
        f = b.makefile("rb")
        return json.loads(f.readline()), cams._Owned(f, b)

    out = io.BytesIO()
    out.isatty = lambda: False
    monkeypatch.setattr(cams, "control_stream", control_stream)
    monkeypatch.setattr(cams, "_running", lambda: {"gate": {"pid": 1, "control": "x"}})
    monkeypatch.setattr(cams.DOOR, "video", out, raising=False)
    code = cams.cmd_stream({"camera": ["gate"], "from": T0, "json": True}, None, None, [], True)
    err = [json.loads(x) for x in capsys.readouterr().err.splitlines()]
    assert code == 0 and [api.check_reply("stream", x) for x in err] == [[], []]
    assert err[0]["start"] == api.moment(T0) and err[1]["ended"] == "stopped" and err[1]["pictures"] == 30
    assert [w for _, w in decoded(out.getvalue())[1]] == list(range(30))


def test_the_launcher_does_not_write_video_into_a_terminal(monkeypatch, capsys):
    class Tty(io.BytesIO):
        def isatty(self):
            return True
    monkeypatch.setattr(cams.DOOR, "video", None, raising=False)
    monkeypatch.setattr(cams.sys, "stdout", type("O", (), {"buffer": Tty()})())
    assert cams.cmd_stream({"camera": ["gate"], "from": None}, None, None, [], True) == 2
    assert json.loads(capsys.readouterr().err)["error"] == "bad_parameter"


def test_the_end_of_a_camera_s_process_ends_the_stream_with_stopped():
    f = io.BytesIO(b"D" + struct.pack(">I", 3) + b"abc" + b"D" + struct.pack(">I", 20) + b"cut short")
    assert list(relay.read_pieces(f)) == [("D", b"abc")]


@pytest.mark.skipif(os.name != "nt", reason="a named pipe of Windows")
def test_on_windows_a_stream_is_written_into_the_control_channel_s_named_pipe():
    """relay.PipeConn writes the camera's end of a pipe opened for overlapped I/O, as Qt's QLocalServer opens it:
    what it writes is read whole at the other end, a reader that takes nothing ends the write after its time limit,
    and a reader that has gone is noticed without a write."""
    import _winapi
    import secrets
    name = r"\\.\pipe\sara-test-" + secrets.token_hex(4)
    server = _winapi.CreateNamedPipe(name, _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED,
                                     _winapi.PIPE_WAIT, 1,      # (byte mode: 0)
                                     65536, 65536, 0, _winapi.NULL)
    try:
        client = open(name, "r+b", buffering=0)
        conn = relay.PipeConn(server)             # (a duplicate: the server's own handle stays, as Qt's does)
        conn.settimeout(2.0)
        data = bytes(range(256)) * 4096           # 1 MB, more than the pipe holds
        got = []
        reader = threading.Thread(target=lambda: got.append(relay._read(client, len(data))))
        reader.start()
        conn.sendall(data)
        reader.join(10)
        assert got == [data] and not conn.gone() and not relay._gone(conn)
        conn.settimeout(0.5)
        t0 = time.monotonic()
        with pytest.raises(TimeoutError):
            conn.sendall(data)                    # nobody reads
        assert time.monotonic() - t0 < 5
        client.close()
        assert conn.gone() and relay._gone(conn)
        with pytest.raises(OSError):
            conn.sendall(b"more")
        conn.close()
        conn.close()
    finally:
        _winapi.CloseHandle(server)


def test_sara_stream_reads_a_running_camera_over_its_control_channel(tmp_path, monkeypatch):
    """sara.py --headless --recent, asked over its control channel as `sara stream` asks; ffprobe (FFmpeg's
    own program, where it is installed) reads what comes; the camera's stop ends the stream with `stopped`.  On
    Windows the channel is a named pipe (relay.PipeConn writes it) and the camera is stopped as `sara stop` does."""
    import shutil
    import signal
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    address = cams.control_address("streamed")
    src = camera(tmp_path, n=256)              # (the file plays again and again: 256 = 4 x 64, see which())
    log = tmp_path / "out.log"
    cmd = [sys.executable, "-u", "-m", "sara.camera", "--headless", "--recent", "30s", "-i", src,
           "-n", "streamed", "--snapshot-dir", str(tmp_path / "snap"), "--control", address, "-l", "INFO"]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=root)
    with open(log, "w", encoding="utf-8") as f:
        p = subprocess.Popen(cmd, cwd=tmp_path, env=env, stdout=f, stderr=subprocess.STDOUT)
    said = lambda: log.read_text(encoding="utf-8", errors="replace")      # noqa: E731
    try:
        reply, conn, deadline = None, None, time.time() + 60
        while time.time() < deadline and p.poll() is None and conn is None:
            time.sleep(0.3)
            reply, conn = cams.control_stream(address, {"cmd": "stream"})
        assert conn is not None, f"{reply}\n{said()}"
        assert reply["ok"] and reply["codec"] == "h264" and (reply["width"], reply["height"]) == (W, H)
        got, end = b"", None
        t_end = time.time() + 3
        pieces = relay.read_pieces(conn)
        for kind, body in pieces:
            if kind == "D":
                got += body
            if time.time() > t_end:
                break
        if os.name == "nt":
            assert cams.control(address, {"cmd": "stop"}) == {"ok": True}
        else:
            p.send_signal(signal.SIGINT)
        for kind, body in pieces:
            if kind == "D":
                got += body
            else:
                end = body
        conn.close()
        assert end is not None and end["ended"] == "stopped", said()
        shown = [w for _, w in decoded(got)[1]]
        assert len(shown) > 20 and shown == [(shown[0] + i) % 64 for i in range(len(shown))]
        if shutil.which("ffprobe"):
            path = tmp_path / "got.mkv"
            path.write_bytes(got)
            r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                                "stream=codec_name,nb_read_frames", "-of", "json", "-i", "pipe:0"],
                               input=got, capture_output=True)
            s = json.loads(r.stdout)["streams"][0]
            assert s["codec_name"] == "h264" and int(s["nb_read_frames"]) == len(shown), r.stderr
        p.wait(timeout=30)
    finally:
        if p.poll() is None:
            p.kill()


def test_a_picture_s_moment_from_the_stream_is_the_one_look_shows(cam):
    """START_T + timestamp, given to `look --at`, shows that picture, not the one before: the moment is rounded up
    to the millisecond, never down (a manual-only test found look showing the picture before 3 times in 4)."""
    r = Recent(60.0, clock=lambda: T0 + 1000.0)
    begin(r, cam)
    feed(r, packets(cam)[:30], T0 + 0.000437, every=0.040291)
    s = Stream(r, start=T0)
    r.relay.end_all("stopped", relay.STOPPED, wait=5)
    data, _ = s.all()
    for t, shown in decoded(data)[1][::3]:
        _, info = r.look(at=t, width=W)
        assert which_t(r, info["stills"][0]["t"]) == shown and 0 <= info["stills"][0]["t"] - t < 0.0011
        assert api.moment(info["stills"][0]["t"])["t"] == info["stills"][0]["t"]      # a reply's t given back


def which_t(r, t):
    """The picture memory holds at moment t (its packet's index in this file)."""
    times = [k.t for k in r._kept]
    return max(i for i, x in enumerate(times) if x <= t)


# ---------------------------------------------------------------- the manual's program

FAKE_SARA = '''#!{python}
"""`sara` for the manual's program: the real launcher (cams.main) against the made-up cameras of api_world, in a
process of its own as `sara stream` is.  Its streams end with the reasons the test gives, one per call."""
import faulthandler, json, os, signal, sys
sys.path[:0] = [{root!r}, {tests!r}]
here = os.environ["FAKE_SARA_DIR"]
# The made-up cameras live in this process, and with them the threads their libraries start (numpy's, one per
# core): they take none of the signals a test ends the stream with, as in the real program, where a camera is a
# process of its own and the launcher has its main thread and the one it starts itself (cams.start_apart).
signals = {{signal.SIGINT, signal.SIGTERM, signal.SIGALRM}} if hasattr(signal, "pthread_sigmask") else None
if signals:
    signal.pthread_sigmask(signal.SIG_BLOCK, signals)
# One that is still there after a minute writes where each of its threads stands and ends (stuck() shows it):
# a stream that does not end leaves its test reading for ever, without a word (GitHub's runners, December 2026).
faulthandler.dump_traceback_later({hung_s}, exit=True, file=open(os.path.join(here, "stuck"), "a"))
import api_world
from sara import cams
from sara import relay
calls = os.path.join(here, "calls")
n = len(open(calls).read().splitlines()) if os.path.exists(calls) else 0
ends = json.loads(os.environ.get("FAKE_SARA_ENDS") or "[]")
reason = ends[n] if n < len(ends) else "stopped"
os.makedirs(os.path.join(here, f"world{{n}}"))
w = api_world.World(os.path.join(here, f"world{{n}}"))
w.stop_streams = not os.environ.get("FAKE_SARA_OPEN")       # (open: the camera goes on sending nothing new)
if reason == "not_running":
    w.pids.pop("gate")
end_all = relay.Relay.end_all
relay.Relay.end_all = lambda self, code, message, wait=0.0: end_all(self, reason, f"the test ends it: {{reason}}", wait)
said = []
write = sys.stderr.write
sys.stderr.write = lambda text: (said.append(text), write(text))[1]
with w.patched():
    if signals:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, signals)
    code = cams.main(["-c", w.ini] + sys.argv[1:])
with open(calls, "a") as f:
    f.write(json.dumps({{"args": sys.argv[1:], "said": "".join(said), "exit": code}}) + "\\n")
sys.exit(code)
'''


def fake_sara(tmp_path):
    """A `sara` of the made-up cameras (FAKE_SARA) in tmp_path/bin -> its path."""
    import stat
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    fake = bin_ / "sara"
    fake.write_text(FAKE_SARA.format(python=sys.executable, root=root, tests=os.path.join(root, "tests"),
                                     hung_s=FAKE_SARA_S))
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    if os.name == "nt":                         # (Windows starts `sara` as sara.bat, as Sara's own launcher is)
        (bin_ / "sara.bat").write_text(f'@"{sys.executable}" "%~dp0sara" %*\n')
    return fake


def drain(p, quiet_s=1.0, limit_s=20.0):
    """What `sara stream` has written to standard output until it writes nothing more for quiet_s, read without
    waiting in a read (the made-up camera sends what memory holds, then nothing: the test then ends it).  Read as it
    comes: a pipe holds 4 kB on Windows, and a stream that waits in its write sends no more pictures."""
    got, quiet_until, end = b"", time.time() + quiet_s, time.time() + limit_s
    fd = p.stdout.fileno()
    while time.time() < min(quiet_until, end):
        if os.name == "nt":
            import _winapi
            import msvcrt
            n = _winapi.PeekNamedPipe(msvcrt.get_osfhandle(fd), 0)[0]
        else:
            import select
            n = 65536 if select.select([fd], [], [], 0.05)[0] else 0
        if n:
            data = os.read(fd, n)
            if not data:
                break
            got += data
            quiet_until = time.time() + quiet_s
        else:
            time.sleep(0.05)
    return got


def reader_ends(p, how):
    """End a `sara stream` as its reader would: a signal (Windows: Ctrl-Break, CTRL_BREAK_EVENT, to the group of
    its own it was started in), or by closing its end of the pipe."""
    import signal
    if how == "close":
        p.stdout.close()
    else:
        p.send_signal(getattr(signal, how))


# A reader's ways to end a stream: Windows has no SIGINT or SIGTERM a program can send (its SIGTERM is
# TerminateProcess, which ends a process unseen), and Ctrl-Break is its signal.
ENDS = ["CTRL_BREAK_EVENT", "close"] if os.name == "nt" else ["SIGINT", "SIGTERM", "close"]
GROUP = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
SIGNAL_NAME = {"CTRL_BREAK_EVENT": "SIGBREAK"}


FAKE_SARA_S = 60                # a fake sara's whole life at most, in seconds (its tests take 1 to 3)


def stuck(tmp_path):
    """What a fake sara that did not end wrote before it was ended ("" where none did): for a failure's text."""
    try:
        text = (tmp_path / "stuck").read_text()
    except OSError:
        return ""
    return f"\n`sara stream` did not end within {FAKE_SARA_S} s; its threads then:\n{text}" if text.strip() else ""


@pytest.mark.parametrize("as_json", [True, False])
@pytest.mark.parametrize("how", ENDS)
def test_sara_stream_ended_by_its_reader_ends_quietly_with_its_last_line(tmp_path, how, as_json):
    """A client stops its reader with SIGINT or SIGTERM, or closes the pipe: sara stream ends after a whole
    picture, its last line says `closed`, nothing else is on standard error (no traceback, no "Broken pipe"), exit
    0, and the video read up to then decodes to its end.  A closed pipe is noticed while the camera sends nothing
    (it would hold one of the camera's streams).  (The first client met a traceback for SIGINT and no last line
    for SIGTERM, 2026-12-12.)"""
    if how == "SIGINT" and signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        pytest.skip("SIGINT is ignored here (the suite runs as a background job, as under nohup): the stream "
                    "inherits that, like every program")
    env = dict(os.environ, FAKE_SARA_DIR=str(tmp_path), FAKE_SARA_OPEN="1", QT_QPA_PLATFORM="offscreen")
    p = subprocess.Popen([sys.executable, str(fake_sara(tmp_path)), "stream", "gate"] + ["--json"] * as_json,
                         env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **GROUP)
    try:
        first = p.stderr.readline().decode()
        video = drain(p)                        # (what memory holds is sent: the stream waits for the camera)
        reader_ends(p, how)
        video = None if how == "close" else video + p.stdout.read()
        rest = p.stderr.read().decode()
        code = p.wait(10)
    finally:
        if p.poll() is None:
            p.kill()
    said = (first + rest).splitlines()
    assert code == 0 and len(said) == 2, first + rest + stuck(tmp_path)
    why = cams.CLOSED if how == "close" else f"the reader ended the stream ({SIGNAL_NAME.get(how, how)})"
    if as_json:
        last = json.loads(said[1])
        assert api.check_reply("stream", json.loads(said[0])) == [] and api.check_reply("stream", last) == []
        assert last["ended"] == "closed" and last["message"] == why and last["pictures"] == 20
    else:
        assert said[1].startswith("gate  stream ended (closed) after 20 pictures") and said[1].endswith(why)
    if video is not None:
        assert len(decoded(video)[1]) == 20


@pytest.mark.parametrize("gap", [0, 0.001, 0.05])
def test_a_second_signal_while_sara_stream_ends_changes_nothing(tmp_path, gap):
    """Ctrl-C in a terminal reaches a reader and its `sara stream` at once, and a reader that ends its stream with
    SIGTERM sends a second signal: the first ends it, quietly, with its last line and exit 0.  (The example
    detector met a traceback and exit 1 when the second came while the first was being handled, and death by
    SIGTERM when it came after, 2026-12-12.)"""
    env = dict(os.environ, FAKE_SARA_DIR=str(tmp_path), FAKE_SARA_OPEN="1", QT_QPA_PLATFORM="offscreen")
    p = subprocess.Popen([sys.executable, str(fake_sara(tmp_path)), "stream", "gate", "--json"], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, **GROUP)
    try:
        first = p.stderr.readline().decode()
        video = drain(p)
        reader_ends(p, ENDS[0])                 # (Windows: Ctrl-Break twice)
        time.sleep(gap)
        reader_ends(p, ENDS[1] if os.name != "nt" else ENDS[0])
        video += p.stdout.read()
        rest = p.stderr.read().decode()
        code = p.wait(10)
    finally:
        if p.poll() is None:
            p.kill()
    said = (first + rest).splitlines()
    assert code == 0 and len(said) == 2, first + rest + stuck(tmp_path)
    assert json.loads(said[1])["ended"] == "closed" and len(decoded(video)[1]) == 20


def test_a_thread_started_apart_takes_none_of_the_stream_s_signals():
    """cams.start_apart: the thread it starts blocks SIGINT, SIGTERM and SIGALRM, and its caller's mask is as it
    was."""
    import signal
    if not hasattr(signal, "pthread_sigmask"):
        pytest.skip("no signal masks here")
    mine, theirs = signal.pthread_sigmask(signal.SIG_BLOCK, []), []
    t = cams.start_apart(threading.Thread(target=lambda: theirs.append(signal.pthread_sigmask(signal.SIG_BLOCK, []))))
    t.join(10)
    assert theirs and {signal.SIGINT, signal.SIGTERM, signal.SIGALRM} <= theirs[0]
    assert signal.pthread_sigmask(signal.SIG_BLOCK, []) == mine
    assert not {signal.SIGINT, signal.SIGTERM, signal.SIGALRM} & mine


def test_the_launcher_of_a_stream_has_no_thread_but_its_own():
    """What start_apart rests on: the modules `sara stream` loads start no thread (numpy would start one per core,
    each free to take the stream's signals)."""
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = ("import os, sys, threading; from sara import cams, api, relay; "
            "tasks = len(os.listdir('/proc/self/task')) if os.path.isdir('/proc/self/task') else 1; "
            "print(threading.active_count(), tasks, 'numpy' in sys.modules, 'av' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=60)
    assert out.stdout.split() == ["1", "1", "False", "False"], out.stdout + out.stderr


def test_only_the_main_thread_of_sara_stream_takes_its_signals(tmp_path):
    """Every thread of a `sara stream` but its main one blocks the signals that end it (Linux tells: /proc).  One
    that did not would take a signal now and then, and the main thread, waiting for the camera's next picture,
    would not be woken: with SIGINT and SIGTERM at once the stream stayed open in 4 of 16 Linux jobs on GitHub's
    runners (2026-12-13), each time in the test above with no gap, never on the development machine."""
    import glob
    import signal
    import subprocess
    if not os.path.isdir("/proc/self/task"):
        pytest.skip("the threads' signal masks are read from /proc")
    env = dict(os.environ, FAKE_SARA_DIR=str(tmp_path), FAKE_SARA_OPEN="1", QT_QPA_PLATFORM="offscreen")
    p = subprocess.Popen([str(fake_sara(tmp_path)), "stream", "gate", "--json"], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def blocked():
        """{thread id: the set of signals it blocks} of the launcher's threads."""
        found = {}
        for path in glob.glob(f"/proc/{p.pid}/task/*/status"):
            try:
                text = open(path).read()
            except OSError:
                continue                                    # (a thread that ended meanwhile)
            mask = int(text.split("SigBlk:")[1].split()[0], 16)
            found[int(path.split("/")[4])] = {sig for sig in signal.valid_signals() if mask >> (sig - 1) & 1}
        return found
    try:
        first = p.stderr.readline().decode()
        deadline = time.monotonic() + 10
        threads = blocked()                        # (its own helper and the stand-in camera; and the main thread
        while ((len(threads) < 3 or signal.SIGTERM in threads[p.pid])   # blocks them itself while it starts one)
               and time.monotonic() < deadline):
            time.sleep(0.02)
            threads = blocked()
        p.send_signal(signal.SIGTERM)
        p.stdout.read()
        rest = p.stderr.read().decode()
        code = p.wait(10)
    finally:
        if p.poll() is None:
            p.kill()
    ends = {signal.SIGINT, signal.SIGTERM, signal.SIGALRM}
    assert len(threads) >= 3 and not ends & threads[p.pid], threads
    assert all(ends <= mask for tid, mask in threads.items() if tid != p.pid), threads
    assert code == 0 and len((first + rest).splitlines()) == 2, first + rest + stuck(tmp_path)


def test_the_manual_s_program_for_reading_a_stream_runs_as_it_is_written(tmp_path, monkeypatch):
    """The program of "Reading a stream" in the manual, run as the text stands, against the real launcher in a
    process of its own (the made-up cameras of api_world): it reads the first line from standard error, decodes
    every picture with its moment, reads the last line, and does what the reason asks: again from its last picture
    after `fell_behind`, again after `changed`, and it gives up where the camera is not running."""
    import re
    code = re.search(r"```python\n(.*?)```", api.STREAM_TEXT, re.S).group(1)
    fake = fake_sara(tmp_path)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.chdir(tmp_path)                 # (Windows looks for a program in the folder it is in first: Sara's)
    monkeypatch.setenv("FAKE_SARA_DIR", str(tmp_path))
    monkeypatch.setenv("FAKE_SARA_ENDS", json.dumps(["fell_behind", "changed", "not_running"]))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    ns = {"__name__": "__manual__"}
    try:
        exec(compile(code, "the manual's program", "exec"), ns)
    except Exception:
        if stuck(tmp_path):
            pytest.fail(stuck(tmp_path))
        raise
    assert not stuck(tmp_path), stuck(tmp_path)
    calls = [json.loads(x) for x in (tmp_path / "calls").read_text().splitlines()]
    assert [c["exit"] for c in calls] == [0, 0, 1]
    lines = [[json.loads(x) for x in c["said"].splitlines()] for c in calls]
    assert [x[-1].get("ended") or x[-1].get("error") for x in lines] == ["fell_behind", "changed", "not_running"]
    to = lines[0][-1]["to"]["t"]
    assert calls[0]["args"] == ["stream", "gate", "--json"] and calls[2]["args"] == ["stream", "gate", "--json"]
    assert calls[1]["args"][:4] == ["stream", "gate", "--json", "--from"]
    assert abs(float(calls[1]["args"][4]) - to) < 0.0015          # its last picture's moment, decoded
    assert lines[0][-1]["pictures"] == 20 and ns["why"] == "not_running"      # (from the newest key picture)
