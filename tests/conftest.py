"""Shared fixtures. Tests run against the package (`pip install -e .`), never with the user's own files."""
import atexit
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
# Never a real display, on CI runners or in a desktop session: a session can export QT_QPA_PLATFORM itself
# (Xfce's Wayland session sets wayland), and setdefault then put the GUI tests' windows on the screen.
os.environ["QT_QPA_PLATFORM"] = "offscreen"
# A test that records or streams does not hold the machine it runs on awake (awake.py); the tests of that
# module take the variable out again.
os.environ["SARA_KEEP_AWAKE"] = "0"
# A checkout with its own cameras.ini (Sara before 2026-12-19) keeps its files in its folder: never the suite's.
os.environ["SARA_CHECKOUT_FILES"] = "0"

# Window settings (geometry/zoom per camera) must never reach the user's real Sara.conf: on Linux
# QSettings follows XDG_CONFIG_HOME, elsewhere the ini format below is pointed at a temp dir.
SETTINGS_DIR = tempfile.mkdtemp(prefix="sara-test-settings-")
os.environ["XDG_CONFIG_HOME"] = SETTINGS_DIR
# Windows has no XDG: util.config_dir (sara serve's token, sara keep's rules) is %APPDATA%\\sara and cams.cache_dir
# (clips) %LOCALAPPDATA%\\sara, which are the user's own; a test that sets XDG_* for a folder of its own sets these too.
os.environ["APPDATA"] = SETTINGS_DIR
CACHE_DIR = os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="sara-test-cache-")
# The user's other places (places.py): data, state, cache, and the recordings' and snapshots' folders, which a
# camera without --recording-dir writes into (~/Videos/Sara), are temp folders too, on every system.
PLACES_DIR = tempfile.mkdtemp(prefix="sara-test-places-")
for _var, _sub in (("XDG_DATA_HOME", "share"), ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                   ("XDG_VIDEOS_DIR", "Videos"), ("XDG_PICTURES_DIR", "Pictures")):
    os.environ[_var] = os.path.join(PLACES_DIR, _sub)
# A run leaves none behind (a morning of runs left 298 such folders in /tmp; on Windows nothing ever clears them).
for _made in (SETTINGS_DIR, CACHE_DIR, PLACES_DIR):
    atexit.register(shutil.rmtree, _made, ignore_errors=True)
try:
    from PySide6.QtCore import QSettings
    QSettings.setDefaultFormat(QSettings.IniFormat)
    for fmt in (QSettings.IniFormat, QSettings.NativeFormat):
        QSettings.setPath(fmt, QSettings.UserScope, SETTINGS_DIR)
except ImportError:                                       # pragma: no cover
    pass


@pytest.fixture(autouse=True)
def _no_gpus_of_this_machine(monkeypatch):
    """What sits on the PCI bus of the machine the tests run on is not theirs to go by: on a PC whose
    NVIDIA card had no kernel driver (a new mainboard that did not hold the module's key), every test
    that lets a stand-in cuda decoder fail was answered with that machine's trouble.  util.pci_gpus()
    finds nothing here, unless a test gives it a tree of its own or puts cards there itself; the same for
    a Windows PC's (util.windows_gpus.real is the function itself)."""
    from sara import util
    real = util.pci_gpus
    monkeypatch.setattr(util, "pci_gpus", lambda root=None: real(root) if root else [])
    none = lambda: []                                      # noqa: E731
    none.real = util.windows_gpus
    monkeypatch.setattr(util, "windows_gpus", none)


@pytest.fixture(scope="session")
def test_clip(tmp_path_factory):
    """A 3 s, 320x180, 25 fps H.264 clip written with PyAV, so no ffmpeg binary is needed."""
    import av
    import numpy as np

    path = tmp_path_factory.mktemp("media") / "clip.mp4"
    with av.open(str(path), "w") as out:
        v = out.add_stream("libx264", rate=25)
        v.codec_context.width, v.codec_context.height, v.codec_context.pix_fmt = 320, 180, "yuv420p"
        v.codec_context.options = {"preset": "ultrafast", "tune": "zerolatency"}
        for i in range(75):
            img = np.zeros((180, 320, 3), dtype=np.uint8)
            img[:, :, 0] = np.linspace(0, 255, 320, dtype=np.uint8)[None, :]
            img[:, :, 1] = (i * 3) % 256
            img[:, (i * 4) % 320:(i * 4) % 320 + 8, :] = 255          # a moving bar
            frame = av.VideoFrame.from_ndarray(img, format="rgb24")
            frame.pts = i
            for pkt in v.encode(frame):
                out.mux(pkt)
        for pkt in v.encode(None):
            out.mux(pkt)
    return path
