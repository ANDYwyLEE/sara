"""tests/sparsefile.py: the tests' large recordings take no room on the disk, on every system."""
import os

import pytest

import sparsefile


def test_a_file_of_gigabytes_takes_no_room(tmp_path):
    p = sparsefile.make(tmp_path / "day.mp4", 3 * 10 ** 9)
    assert os.path.getsize(p) == 3 * 10 ** 9 and sparsefile.on_disk(p) <= sparsefile.ROOM
    with open(p, "rb") as f:
        f.seek(2 * 10 ** 9)
        assert f.read(16) == b"\0" * 16
    small = tmp_path / "written.mp4"
    small.write_bytes(b"x" * 5000)
    sparsefile.make(small, 4 * 10 ** 8)                             # one that is there grows
    assert os.path.getsize(small) == 4 * 10 ** 8 and small.read_bytes()[:5000] == b"x" * 5000
    assert sparsefile.on_disk(small) <= sparsefile.ROOM + 65536


def test_where_a_file_takes_its_size_it_is_removed_and_the_next_is_not_made(tmp_path, monkeypatch):
    real = sparsefile.on_disk
    monkeypatch.setattr(sparsefile, "on_disk", lambda p: os.path.getsize(p))      # a file system without sparse files
    with pytest.raises(OSError, match="keeps no sparse files"):
        sparsefile.make(tmp_path / "day.mp4", 10 ** 8)
    assert not os.path.exists(tmp_path / "day.mp4")
    monkeypatch.setattr(sparsefile, "on_disk", real)
