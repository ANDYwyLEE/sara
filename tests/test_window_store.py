"""The per-window settings files: one file per camera window, and no waiting between windows that close
at the same moment."""
import os
import subprocess
import sys

import pytest

from sara.util import WindowStore, settings_dir


@pytest.fixture
def store(tmp_path):
    return WindowStore(str(tmp_path))


def test_write_read_remove(store, tmp_path):
    assert store.dir == str(tmp_path / "windows")
    assert store.read("abc") == (None, None, None)
    assert store.write("abc", "1,2,300,200", "0,0,1,1")
    assert store.read("abc") == ("1,2,300,200", "0,0,1,1", None)
    assert os.path.exists(store.path("abc")) and store.hashes() == ["abc"]
    store.write("abc", "5,6,300,200", None)                     # a None removes that value
    assert store.read("abc") == ("5,6,300,200", None, None)
    store.remove("abc")
    assert store.read("abc") == (None, None, None) and store.hashes() == []


def test_settings_dir_is_qts_user_settings_folder():
    """Under the tests conftest points Qt's user settings at a temp dir; the store's folder follows it."""
    d = settings_dir()
    assert d and os.path.basename(d) == "sara" and not d.startswith(os.path.expanduser("~/.config"))
    assert WindowStore().dir == os.path.join(d, "windows")


# Qt is loaded before the clock starts, and every writer has loaded it before the first one writes (each says
# "ready" and waits for a line): thirteen interpreters loading Qt at the same moment take a second each on a small
# CI runner (macOS, 3 cores), and a writer that was ready early wrote for 1.3 to 2.8 s on a Windows runner while
# the others still loaded it. Neither says anything about the writers waiting for each other.
# What is compared is the first writer's time with the last one's: writers that wait for each other finish one
# after another (the shared file: the first at once, the last seconds later), while a machine with fewer cores
# than writers makes every one of them slow by the same amount (a Windows runner of GitHub, 4 cores: all thirteen
# between 1.34 and 1.42 s), which is no waiting. A minute is the limit for a single writer.
WRITER = """
import sys, time
from PySide6.QtCore import QSettings
from sara.util import WindowStore
print("ready", flush=True)
sys.stdin.readline()
t0 = time.monotonic()
WindowStore(sys.argv[2]).write(sys.argv[1], "1,2,3,4", "0,0,1,1")
print(f"{time.monotonic() - t0:.3f}")
"""


def test_thirteen_windows_closing_at_once_do_not_wait_for_each_other(tmp_path):
    """Each window has its own file: thirteen simultaneous writers all finish at once (the shared
    QSettings file made the last of them wait seconds, the lock being retried with growing sleeps)."""
    env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(__file__)))
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, f"w{i}", str(tmp_path)], env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for i in range(13)]
    try:
        assert [p.stdout.readline().strip() for p in procs] == ["ready"] * 13
        for p in procs:                                         # all at once, as windows closing together
            p.stdin.write("\n")
            p.stdin.flush()
        times = [float(p.communicate(timeout=60)[0].strip()) for p in procs]
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
    assert all(p.returncode == 0 for p in procs)
    assert max(times) - min(times) < 1.0 and max(times) < 60, times
    assert len(WindowStore(str(tmp_path)).hashes()) == 13
