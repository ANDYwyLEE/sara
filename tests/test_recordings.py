"""recordings.py: `sara look` and `sara clip` of the recordings on disk.  The files are made by the real
recorder (recorder.AVRecorder), fed a camera's packets or pictures at the moments they came, the way a camera's
process does; picture i shows i as six squares (test_recent.camera), so a still says which picture it is."""
import os
import queue
import time
from fractions import Fraction
from types import SimpleNamespace

import av
import numpy as np
import pytest

from sara import recent
from sara import recorder
from sara import recordings
from sara.campacket import CamStream, CamPacket, FRAME, PACKET
from sara.recent import Recent, LookError
from test_copy import has_encoder
from test_recent import av1, camera, pixels, which

T0 = 1_797_041_520.0            # 2026-12-12 02:12:00 UTC: a minute's beginning, as the recorder's names need
FPS = 25


class Worker:
    """The camera's side as the recorder sees it: its size, its options, its memory of packets."""
    def __init__(self, memory, encoder="copy", enc_v=None, size=(320, 180)):
        self.recent, self.encoder, self.enc_v, self.size = memory, encoder, enc_v or {}, size

    def width(self): return self.size[0]
    def height(self): return self.size[1]
    def set_rec_on(self, v): pass
    def get_fps(self): return FPS
    def get_stream_codec(self): return "h264"
    def get_sample_rate(self): return 0
    def get_channels(self): return 0
    def get_gpu_idx(self): return 0

    def get_ffopts(self):
        return SimpleNamespace(enc_v=self.enc_v, enc_a={}, mux={}, v_encoder=self.encoder, no_audio=True, v_tag=None,
                               a_encoder=None, vf=None, metadata=None)


class Clock:
    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t

    def __getattr__(self, name):
        return getattr(time, name)


class Camera:
    """A recording camera: its packets go into memory as they come, and to the recorder, as packets (-e copy)
    or as the pictures the decoder makes of them.  came(i): the moment packet i came."""

    def __init__(self, folder, source, monkeypatch, encoder="copy", enc_v=None, interval=None, held=0.0):
        with av.open(source) as c:
            vs = c.streams.video[0]
            self.cam = CamStream(vs)
            self.memory = Recent(held, clock=lambda: self.clock.t)
            self.memory.begin(vs)
            self.packets = [p for p in c.demux(vs) if p.dts is not None]
            self.tb = self.packets[0].time_base
            self.data = [(bytes(p), p.is_keyframe, p.pts, p.dts, p.duration) for p in self.packets]
        self.copy = encoder == "copy"
        self.dec = av.CodecContext.create("h264", "r") if not self.copy else None
        self.clock = Clock(T0)
        monkeypatch.setattr(recorder, "time", self.clock)
        self.rec = recorder.AVRecorder("cam", queue.Queue(), Worker(self.memory, encoder, enc_v), None,
                                       "copy" if self.copy else None)
        self.rec.set_dir(str(folder))
        if interval:
            self.rec.interval_s = interval
        self.rec.flag = True
        self.folder = os.path.join(str(folder), "cam")
        self.times = []

    def send(self, i, t):
        """Packet i (of the camera's file, its times as they were) came at t."""
        data, key, pts, dts, dur = self.data[i]
        self.clock.t = t
        self.times.append(t)
        self.memory.add(data, key, t=t, pts=pts, dts=dts, dur=dur, tb=self.tb)
        if self.copy:
            self.rec.write(PACKET, CamPacket(data, pts, dts, self.tb, key, self.cam, dur))
            return
        p = av.Packet(data)
        p.pts, p.dts, p.time_base = pts, dts, self.tb
        for f in self.dec.decode(p):
            f.time_base = self.tb
            self.rec.write(FRAME, f)

    def close(self):
        if self.dec is not None:
            for f in self.dec.decode(None):
                f.time_base = self.tb
                self.rec.write(FRAME, f)
        self.rec._close_writer()


def came(n, rng, start=T0 + 0.3, burst=0):
    """The moments n packets of 25 a second came: late by 0 to 15 ms each on their way; the first `burst` all at
    once (what FFmpeg reads while it opens a stream)."""
    t = [start + i / FPS + rng.uniform(0.0, 0.015) for i in range(n)]
    for i in range(burst):
        t[i] = t[burst - 1] + i * 1e-4
    return t


def recorded(tmp_path, monkeypatch, n=60, burst=0, **kw):
    src = camera(tmp_path, n=n)
    cam = Camera(tmp_path / "videos", src, monkeypatch, **kw)
    for i, t in enumerate(came(n, np.random.default_rng(7), burst=burst)):
        cam.send(i, t)
    cam.close()
    return cam


def still(src, t):
    data, info = recordings.look(src, at=t)
    return which(pixels(data)), info


# ---------------------------------------------------------------- the moment a picture came

@pytest.mark.parametrize("way", ["copy", "libx264", "libx264 with B-frames"])
def test_a_still_of_a_recording_is_the_picture_that_came_at_that_moment(tmp_path, monkeypatch, way):
    if way != "copy" and not has_encoder("libx264"):
        pytest.skip("no libx264")
    enc = {"copy": {}, "libx264": {"preset": "ultrafast"}, "libx264 with B-frames": {"preset": "veryfast", "bf": "3"}}
    cam = recorded(tmp_path, monkeypatch, encoder="copy" if way == "copy" else "libx264", enc_v=enc[way])
    src = recordings.Source(cam.folder)
    o, seg = src.find(cam.times[30])
    assert o.exact and not seg.growing and seg.name.startswith("20")
    assert o.encoder == (None if way == "copy" else "libx264")
    for i in range(0, 60):
        # half a picture after picture i came: its time in the file is off by the way's lateness at most (the
        # file counts from its first picture, which was late too), less than half a picture
        shown, info = still(src, cam.times[i] + 0.5 / FPS)
        assert shown == i, (i, info)
        assert abs(info["stills"][0]["t"] - cam.times[i]) <= 0.015


def test_a_file_begun_with_the_burst_of_a_connection_s_opening_is_put_right(tmp_path, monkeypatch):
    cam = recorded(tmp_path, monkeypatch, burst=20)        # 20 packets came at once, the recorder began with them
    src = recordings.Source(cam.folder)
    for i in (0, 10, 25, 40, 59):
        # those that came at once are at the moments the stream gives them, before the burst's last one
        t = cam.times[19] - (19 - i) / FPS if i < 20 else cam.times[i]
        shown, info = still(src, t + 0.5 / FPS)
        assert shown == i and info["stills"][0]["t"] == pytest.approx(t, abs=0.016)


def test_the_moment_of_the_first_picture_skips_the_burst_and_not_a_camera_s_own_step():
    tb = Fraction(1, 90000)

    class Conn:
        pass
    r = Recent(60)
    r._conn = Conn()
    for i in range(10):                                     # still coming at once: not settled
        r.add(b"x", i % 20 == 0, t=100 + i * 0.001, pts=i * 3600, dts=i * 3600, tb=tb)
    assert r.came(7 * 3600) == (pytest.approx(100.009 - 2 * 0.04), False)    # as far as known yet
    for i in range(10, 30):
        r.add(b"x", i % 20 == 0, t=100 + i * 0.001, pts=i * 3600, dts=i * 3600, tb=tb)
    for i in range(30, 60):
        r.add(b"x", False, t=100.029 + (i - 29) * 0.04, pts=i * 3600, dts=i * 3600, tb=tb)
    assert r.came(0) == (pytest.approx(100.069 - 1.2), True)
    assert r.came(stamp=0.4) == (pytest.approx(100.069 - 0.8), True)
    assert r.came(40 * 3600) == (pytest.approx(100.029 + 11 * 0.04), True)
    stepped = Recent(60)
    stepped._conn = Conn()
    for i in range(20):         # the camera's timestamps step 2 s while its packets come one by one: no burst
        ts = (i + (50 if i >= 10 else 0)) * 3600
        stepped.add(b"x", True, t=200 + i * 0.04, pts=ts, dts=ts, tb=tb)
    assert stepped.came(9 * 3600) == (pytest.approx(200.36), True)


def test_a_recording_says_when_it_began_in_its_date_and_plays_as_before(tmp_path, monkeypatch):
    cam = recorded(tmp_path, monkeypatch)
    name = [n for n in os.listdir(cam.folder) if n.endswith(".mp4")]
    assert len(name) == 1 and name[0].startswith(recordings.segment_stem(T0, T0)[:13])
    path = os.path.join(cam.folder, name[0])
    with av.open(path) as c:
        assert recordings.start_of_text(c.metadata["date"]) == pytest.approx(cam.times[0], abs=0.001)
        assert sum(1 for _ in c.decode(video=0)) == 60                           # every picture, as before
    assert recordings.head_start(path) == pytest.approx(cam.times[0], abs=0.001)    # read without FFmpeg


def test_a_date_the_owner_gave_is_left_as_it_is(tmp_path, monkeypatch):
    from sara import avwriter
    path = str(tmp_path / "x.mp4")
    w = avwriter.AVWriter(None, path=path, width=64, height=48, fps=25, encoder="libx264", stamp_start=True,
                          first_came=T0, metadata={"date": "2026"}, enc_v_opts={"preset": "ultrafast"},
                          audio_enable=False)
    f = av.VideoFrame.from_ndarray(np.zeros((48, 64, 3), np.uint8), format="rgb24")
    f.pts, f.time_base = 0, Fraction(1, 25)
    w.write_video(f)
    w.close()
    with av.open(path) as c:
        assert c.metadata["date"] == "2026"
    assert recordings.head_start(path) is None


# ---------------------------------------------------------------- no hole, the file being written

def test_the_file_being_written_holds_what_memory_no_longer_does(tmp_path, monkeypatch):
    src_file = camera(tmp_path, n=60)
    cam = Camera(tmp_path / "videos", src_file, monkeypatch)       # memory without --recent: since the key picture
    times = came(60, np.random.default_rng(3))
    for i in range(45):
        cam.send(i, times[i])
    src = recordings.Source(cam.folder)
    assert [s.growing for s in src.segments] == [True] and src.segments[0].name.endswith("_output.mp4")
    for i in range(45):                                     # every moment so far: from the file or from memory
        t = times[i] + 0.5 / FPS
        if t >= cam.memory.held()["from"]["t"]:            # memory holds it, as `sara look` asks (cams._covers)
            data, _ = cam.memory.look(at=t)
        else:
            data, _ = recordings.look(src, at=t)
        assert which(pixels(data)) == i, i
    cam.close()


def test_a_recording_camera_keeps_seconds_beside_the_file_it_writes(tmp_path, monkeypatch):
    cam = Camera(tmp_path / "videos", camera(tmp_path, n=10), monkeypatch)
    cam.rec.flag = False
    monkeypatch.setattr(cam.rec, "_start_worker", lambda: None)
    monkeypatch.setattr(cam.rec, "_tell_worker", lambda *a: None)
    cam.rec.on()
    assert cam.memory.seconds == recent.RECORDING_S
    held = Recent(300)
    held.hold_at_least(recent.RECORDING_S)
    assert held.seconds == 300


# ---------------------------------------------------------------- sheets, clips, more files

def test_a_sheet_crosses_files_and_says_where_none_was_recorded(tmp_path, monkeypatch):
    src_file = camera(tmp_path, n=60)
    cam = Camera(tmp_path / "videos", src_file, monkeypatch, interval=60)
    gop = recent_gop = 10
    k = 0
    for second in list(range(0, 100)) + list(range(160, 200)):     # 02:12:00 to 02:13:40, 02:14:40 to 02:15:20
        for j in range(FPS):
            data, key, *_ = cam.data[(second * FPS + j) % recent_gop]
            n = second * FPS + j
            cam.clock.t = T0 + n / FPS + 0.004
            cam.memory.add(data, key, t=cam.clock.t, pts=n * 3600, dts=n * 3600, tb=cam.tb)
            cam.rec.write(PACKET, CamPacket(data, n * 3600, n * 3600, cam.tb, key, cam.cam, 3600))
            k += 1
    cam.close()
    src = recordings.Source(cam.folder)
    assert len(src.segments) >= 3 and gop
    data, info = recordings.look(src, start=T0 + 30, end=T0 + 190, tiles=6)
    times = [s["t"] for s in info["stills"]]
    assert len(times) == 4 and times == sorted(times) and times[0] == pytest.approx(T0 + 30, abs=0.5)   # 2 in the gap
    assert info["notes"] == ["2 of the 6 moments fall where nothing was recorded: they are left out"]
    a, b = src.bounds()
    assert a == pytest.approx(T0 + 0.004, abs=0.01) and b == pytest.approx(T0 + 200 - 0.04 + 0.004, abs=0.05)


def test_a_clip_of_the_recordings_is_one_file_s_stretch(tmp_path, monkeypatch):
    cam = Camera(tmp_path / "videos", camera(tmp_path, n=60), monkeypatch, interval=60)
    for n in range(80 * FPS):                               # 02:12:00 to 02:13:20: two files
        data, key, *_ = cam.data[n % 10]
        cam.clock.t = T0 + n / FPS + 0.004
        cam.memory.add(data, key, t=cam.clock.t, pts=n * 3600, dts=n * 3600, tb=cam.tb)
        cam.rec.write(PACKET, CamPacket(data, n * 3600, n * 3600, cam.tb, key, cam.cam, 3600))
    cam.close()
    src = recordings.Source(cam.folder)
    first, _ = src.find(T0 + 50)
    info = recordings.clip(src, "cam", str(tmp_path / "c.mp4"), T0 + 50, T0 + 70, as_="copy", width=None,
                           fps=None, speed=None)
    assert info["goes_on"] == pytest.approx(first.end) and info["to"]["t"] <= first.end + 0.01
    assert any("ends at" in n for n in info["notes"])
    assert src.after(info["goes_on"]) == pytest.approx(src.find(T0 + 70)[0].start)
    with av.open(str(tmp_path / "c.mp4")) as c:
        assert c.streams.video[0].frames or sum(1 for _ in c.demux(video=0)) > 200
    keys = recordings.clip(src, "cam", str(tmp_path / "k.mp4"), T0 + 62, T0 + 70, as_="keys", width=None,
                           fps=None, speed=None)
    assert keys["goes_on"] is None and keys["from"]["t"] <= T0 + 62


def test_a_copy_of_the_recordings_carries_their_sound(tmp_path):
    folder = tmp_path / "videos" / "cam"
    folder.mkdir(parents=True)
    path = str(folder / (recordings.segment_stem(T0, T0 + 60) + ".mp4"))
    with av.open(path, "w", format="mp4", options={"movflags": "+frag_keyframe+empty_moov"}) as c:
        c.metadata["date"] = recordings.start_text(T0)
        v = c.add_stream("libx264", rate=25)
        v.codec_context.width, v.codec_context.height, v.codec_context.pix_fmt = 64, 48, "yuv420p"
        v.codec_context.options = {"preset": "ultrafast", "g": "25"}
        a = c.add_stream("aac", rate=16000)
        a.codec_context.layout = "mono"
        for i in range(250):
            f = av.VideoFrame.from_ndarray(np.full((48, 64, 3), i % 255, np.uint8), format="rgb24")
            f.pts = i
            c.mux(v.encode(f))
        c.mux(v.encode())
        for i in range(10 * 16):
            f = av.AudioFrame.from_ndarray(np.zeros((1, 1000), np.float32), format="fltp", layout="mono")
            f.sample_rate, f.pts = 16000, i * 1000
            c.mux(a.encode(f))
        c.mux(a.encode())
    os.utime(path, (T0 + 10.1, T0 + 10.1))
    src = recordings.Source(str(folder))
    info = recordings.clip(src, "cam", str(tmp_path / "s.mp4"), T0 + 2, T0 + 6, as_="copy", width=None, fps=None,
                           speed=None)
    assert any("with the recording's sound (aac)" in n for n in info["notes"])
    with av.open(str(tmp_path / "s.mp4")) as c:
        assert c.streams.audio and c.streams.audio[0].codec_context.name == "aac"
        assert 3.5 < float(c.duration) / av.time_base < 6.5
    keys = recordings.clip(src, "cam", str(tmp_path / "k.mp4"), T0 + 2, T0 + 6, as_="keys", width=None, fps=None,
                           speed=None)
    assert any("--as copy carries the recording's sound" in n for n in keys["notes"])


def test_a_copy_of_an_av1_recording(tmp_path):
    """The recording's own stream, by its codec: libdav1d, which reads it, is no name a file can be written by."""
    if not has_encoder("libsvtav1") or "libdav1d" not in av.codecs_available:
        pytest.skip("no AV1 here")
    folder = tmp_path / "videos" / "cam"
    folder.mkdir(parents=True)
    path = str(folder / (recordings.segment_stem(T0, T0 + 60) + ".mp4"))
    with av.open(av1(tmp_path / "cam.mkv", n=100)) as i, av.open(path, "w", format="mp4") as o:
        o.metadata["date"] = recordings.start_text(T0)
        v = o.add_stream_from_template(i.streams.video[0], opaque=True)
        for p in i.demux(video=0):
            if p.dts is not None:
                p.stream = v
                o.mux(p)
    os.utime(path, (T0 + 4.1, T0 + 4.1))
    info = recordings.clip(recordings.Source(str(folder)), "cam", str(tmp_path / "c.mp4"), T0 + 1, T0 + 2, as_="copy",
                           width=None, fps=None, speed=None)
    assert info["codec"] == "av1"
    with av.open(str(tmp_path / "c.mp4")) as c:
        shown = [which(f.to_ndarray(format="rgb24")) for f in c.decode(video=0)]
    assert len(shown) == info["pictures"] and shown == list(range(shown[0], shown[0] + len(shown)))


# ---------------------------------------------------------------- old files, names, the index

def test_an_old_file_begins_where_its_end_and_length_say_within_its_name_s_minute(tmp_path, monkeypatch):
    cam = recorded(tmp_path, monkeypatch)
    new = os.path.join(cam.folder, next(n for n in os.listdir(cam.folder) if n.endswith(".mp4")))
    old = tmp_path / "old" / "cam"
    old.mkdir(parents=True)
    path = str(old / (recordings.segment_stem(T0, T0 + 60) + ".mp4"))       # the recorder's name: local time
    with av.open(new) as i, av.open(path, "w", format="mp4") as o:      # the same pictures, no date in it
        s = o.add_stream_from_template(i.streams.video[0])
        for p in i.demux(video=0):
            if p.dts is not None:
                p.stream = s
                o.mux(p)
    with av.open(path) as c:
        assert "date" not in c.metadata
        seconds = float(c.duration) / av.time_base
    os.utime(path, (T0 + 3.0, T0 + 3.0))
    src = recordings.Source(str(old))
    o, seg = src.find(T0 + 1.0)
    assert not o.exact and o.start == pytest.approx(T0 + 3.0 - seconds, abs=0.01)
    data, info = recordings.look(src, at=T0 + 1.0)
    assert any("right to about a second" in n for n in info["notes"]), info["notes"]
    os.utime(path, (T0 + 200.0, T0 + 200.0))                # written to later (copied): its name's minute wins
    o, seg = recordings.Source(str(old)).find(T0 + 60.5)
    assert o.start == pytest.approx(T0 + 59.999)


def test_names_are_the_recorder_s_own():
    lo = time.mktime((2026, 12, 12, 2, 12, 0, 0, 0, -1))
    assert recordings.segment_stem(lo, lo + 1800) == "20261212_0212_0242"
    assert recordings.name_minute("20261212_0212_0242") == (lo, lo + 1800)     # the minutes of its start and end
    assert recordings.name_minute("20261212_0212_0242_2")[0] == lo
    assert recordings.name_minute("20261212_0212_recovered") == (lo, None)
    assert recordings.name_minute("holiday") is None
    assert recordings.start_of_text(recordings.start_text(T0 + 0.123456)) == pytest.approx(T0 + 0.123456)


def test_the_index_of_five_thousand_files_reads_their_names(tmp_path):
    lo = time.mktime((2026, 1, 1, 0, 0, 0, 0, 0, -1))
    for i in range(5000):
        a = lo + i * 600
        p = tmp_path / (recordings.segment_stem(a, a + 600) + ".mp4")
        p.write_bytes(b"\0" * 2048)
        os.utime(p, (a + 600, a + 600))
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "tiny.mp4").write_bytes(b"x")
    t = time.perf_counter()
    segs = recordings.index(str(tmp_path))
    took = time.perf_counter() - t
    assert len(segs) == 5000 and segs[0].lo == lo and segs[-1].hi == lo + 5000 * 600
    assert took < 4.0, took                                 # 5000 names: about 50 ms on a 24-core PC, 1.5 s on a Pi 3
    src = recordings.Source(str(tmp_path))
    assert [s.lo for s in src.candidates(lo + 4321 * 600 + 5)][0] == lo + 4321 * 600


# ---------------------------------------------------------------- never written

def test_looking_and_clipping_change_no_recording(tmp_path, monkeypatch):
    cam = recorded(tmp_path, monkeypatch)
    def state():
        out = {}
        for n in sorted(os.listdir(cam.folder)):
            p = os.path.join(cam.folder, n)
            st = os.stat(p)
            with open(p, "rb") as f:
                out[n] = (st.st_size, st.st_mtime_ns, hash(f.read()))
        return out
    before = state()
    src = recordings.Source(cam.folder)
    recordings.look(src, at=cam.times[10])
    recordings.look(src, start=cam.times[0], end=cam.times[-1], tiles=4)
    for way in ("copy", "keys", "video"):
        recordings.clip(src, "cam", str(tmp_path / f"{way}.mp4"), cam.times[5], cam.times[50], as_=way, width=None,
                        fps=None, speed=None)
    assert state() == before


def test_a_moment_no_file_holds_says_where_the_recordings_are(tmp_path, monkeypatch):
    cam = recorded(tmp_path, monkeypatch)
    src = recordings.Source(cam.folder)
    with pytest.raises(LookError) as e:
        recordings.look(src, at=T0 - 3600)
    assert e.value.code == "not_held"
    assert src.nearest(T0 - 3600) == pytest.approx(cam.times[0], abs=0.02)
    assert recordings.summary(src.segments)["files"] == 1
