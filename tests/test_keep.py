"""keep.py and `sara keep`: how long recordings and event files stay.  The one part of Sara that deletes, so every
condition a file must meet before it goes is a test here, each with real files in a temporary folder: what is
not the recorder's, what is in a sub-folder or behind a link, the file being written and young files, folders two
cameras share and folders such as the home folder, rules out of range, a clock set back or forward, a full disk,
a file that cannot be removed, two processes at once."""
import errno
import json
import logging
import os
import subprocess
import sys
import textwrap
import time

import pytest

from sara import api
from sara import cams
from sara import keep
import sparsefile
from sara.recordings import segment_stem, recovered_stem, temp_stem

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = 86400.0
NOW = time.time()


@pytest.fixture(autouse=True)
def own_settings(tmp_path, monkeypatch):
    """Rules, their lock and keep.log in this test's own settings folder; a home folder of its own."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))      # (Windows)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # (Windows' home for expanduser)
    (tmp_path / "home").mkdir()
    keep._said.clear()
    keep._refused_said.clear()


def recording(folder, start, seconds=1800.0, size=1000, name=None):
    """A file named as the recorder names a finished segment, dated as it would leave it."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, (name or segment_stem(start, start + seconds)) + ".mp4")
    with open(path, "wb") as f:
        f.write(b"\0" * size)
    os.utime(path, (start + seconds, start + seconds))
    return path


def days_of(folder, days, now=NOW, size=1000):
    """A 30-minute recording a day for `days` days, the one of day k ending k days and 90 minutes before now:
    [path], oldest first.  Counted back from the newest (k = 1), a rule of N days deletes those of k > N; counted
    back from now (a file being written beside them), those of k >= N."""
    return [recording(folder, now - k * DAY - 5400 - 1800, size=size) for k in range(days, 0, -1)]


def day_file(folder, t, what="events"):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("%Y-%m-%d", time.localtime(t)) + f".{what}.jsonl")
    with open(path, "w") as f:
        f.write('{"kind": "lost", "t": %f}\n' % t)
    end = time.mktime(time.localtime(t)[:3] + (0, 0, 0, 0, 0, -1)) + DAY
    os.utime(path, (min(end - 1, NOW - 7200), min(end - 1, NOW - 7200)))
    return path


def folders(rec, ev=None):
    return {"recording folder": str(rec), "events folder": str(ev) if ev else None}


def run(tmp_path, rec, rule, ev=None, others=None, now=NOW, dry=False):
    return keep.enforce(str(tmp_path / "cameras.ini"), "gate", folders(rec, ev), others or {}, now=now,
                        rule=rule, dry=dry)


def left(folder):
    return sorted(os.listdir(folder))


# ---------------------------------------------------------------- what a file must be

def test_only_names_the_recorder_gives_are_deleted(tmp_path):
    """Every name here is old enough to go, and only the recorder's own go: a file of the owner's (holiday.mp4),
    names that look almost like a segment's, another extension, a hidden file, a snapshot."""
    rec = tmp_path / "videos" / "gate"
    old = NOW - 400 * DAY
    stays = recording(rec, NOW - 10 * DAY)                          # (the newest: the rule counts back from it)
    mine = [recording(rec, old), recording(rec, old + 3600, name=segment_stem(old + 3600, old + 5400) + "_1"),
            recording(rec, old + 7200, name=recovered_stem(old + 9000)),
            recording(rec, old + 9800, name=recovered_stem(old + 9800) + "_2")]
    theirs = ["holiday.mp4", segment_stem(old, old + 60) + ".txt", segment_stem(old, old + 60) + ".jpg",
              time.strftime("%Y%m%d_%H%M", time.localtime(old)) + ".mp4", "20261399_1200_1230.mp4",
              "." + segment_stem(old, old + 60) + ".mp4", segment_stem(old, old + 60) + "_x.mp4",
              "gate_20260101_120000.png", segment_stem(old, old + 60) + ".mp4.part", "x" + segment_stem(old, old + 60)
              + ".mp4"]
    for name in theirs:
        p = rec / name
        p.write_bytes(b"x" * 2000)
        os.utime(p, (old, old))
    got = run(tmp_path, rec, {"days": 1})
    assert sorted(i.name for i in got.gone) == sorted(os.path.basename(p) for p in mine)
    assert left(rec) == sorted(theirs + [os.path.basename(stays)])


def test_a_recording_in_a_sub_folder_is_left(tmp_path):
    rec = tmp_path / "videos" / "gate"
    deep = recording(rec / "2025", NOW - 400 * DAY)
    os.utime(rec / "2025", (NOW - 400 * DAY, NOW - 400 * DAY))
    run(tmp_path, rec, {"days": 1})
    assert os.path.exists(deep) and left(rec) == ["2025"]


def date_link(path, t):
    """Date a link itself, not what it points to (Windows' os.utime cannot: SetFileTime on the link opened as a
    reparse point)."""
    if os.utime in os.supports_follow_symlinks:
        os.utime(path, (t, t), follow_symlinks=False)
        return
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    k32.SetFileTime.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    FILE_WRITE_ATTRIBUTES, OPEN_EXISTING = 0x100, 3
    FILE_FLAG_OPEN_REPARSE_POINT, FILE_FLAG_BACKUP_SEMANTICS = 0x00200000, 0x02000000
    h = k32.CreateFileW(str(path), FILE_WRITE_ATTRIBUTES, 7, None, OPEN_EXISTING,
                        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, None)
    assert h not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    try:
        ft = ctypes.c_ulonglong(int(t * 10 ** 7) + 116444736000000000)     # (100 ns since 1601)
        assert k32.SetFileTime(h, None, ctypes.byref(ft), ctypes.byref(ft)), ctypes.get_last_error()
    finally:
        k32.CloseHandle(h)
    assert abs(os.lstat(path).st_mtime - t) < 1


def test_links_are_never_followed_and_never_deleted(tmp_path):
    """A link named like a recording, to a file elsewhere and to a folder: the link stays, the file it points to
    stays, the folder and what is in it stay."""
    rec = tmp_path / "videos" / "gate"
    rec.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    target = recording(elsewhere, NOW - 400 * DAY)
    inner = recording(elsewhere / "folder", NOW - 400 * DAY)
    old = NOW - 300 * DAY
    file_link = rec / (segment_stem(old, old + 60) + ".mp4")
    dir_link = rec / (segment_stem(old + 120, old + 180) + ".mp4")
    os.symlink(target, file_link)
    os.symlink(elsewhere / "folder", dir_link)
    for p in (file_link, dir_link):
        date_link(p, old)
    got = run(tmp_path, rec, {"days": 1})
    assert got.gone == [] and not keep.plan({"days": 1}, str(rec), None, NOW)
    assert os.path.islink(file_link) and os.path.islink(dir_link)
    assert os.path.exists(target) and os.path.exists(inner)


def test_the_camera_s_folder_itself_may_be_a_link_to_a_disk(tmp_path):
    """videos/gate -> /mnt/disk/gate is a way to record onto another disk: the files there are the camera's and
    are found by the folder's real path (where the recorder writes too)."""
    disk = tmp_path / "disk" / "gate"
    files = days_of(disk, 5)
    (tmp_path / "videos").mkdir()
    os.symlink(disk, tmp_path / "videos" / "gate")
    got = run(tmp_path, tmp_path / "videos" / "gate", {"days": 2})
    assert len(got.gone) == 3 and not any(os.path.exists(p) for p in files[:3])


def test_the_file_being_written_and_young_files_are_never_deleted(tmp_path):
    """Whatever the rule: NAME_output.mp4 (even one a crash left, old), and files written to within the last hour,
    also with the smallest gigabyte rule over a folder far larger."""
    rec = tmp_path / "videos" / "gate"
    old_files = days_of(rec, 3, size=10 ** 6)
    writing = rec / (temp_stem("gate") + ".mp4")
    writing.write_bytes(b"\0" * 2000)
    crash = rec / (temp_stem("gate") + "_1.mp4")
    crash.write_bytes(b"\0" * 2000)
    os.utime(crash, (NOW - 400 * DAY, NOW - 400 * DAY))
    young = recording(rec, NOW - 2400, seconds=600)                 # ended 30 min ago
    young_recovered = recording(rec, NOW - 1200, name=recovered_stem(NOW - 600), seconds=600)
    big = os.path.join(rec, segment_stem(NOW - 1500, NOW - 900) + "_1.mp4")
    sparsefile.make(big, 3 * 10 ** 9)                                # alone more than the rule: young, stays
    os.utime(big, (NOW - 900, NOW - 900))
    got = run(tmp_path, rec, {"gb": 1, "days": 1})
    assert sorted(i.path for i in got.gone) == sorted(old_files)
    for p in (writing, crash, young, young_recovered, big):
        assert os.path.exists(p), p


def test_a_file_dated_ahead_of_the_clock_is_never_deleted(tmp_path):
    rec = tmp_path / "videos" / "gate"
    future = recording(rec, NOW + 30 * DAY)
    days_of(rec, 3)
    got = run(tmp_path, rec, {"days": 1}, now=NOW)
    assert len(got.gone) == 3 and os.path.exists(future) and future not in [i.path for i in got.gone]


def test_event_day_files_go_by_days_and_nothing_else_of_that_folder(tmp_path):
    ev = tmp_path / "events" / "gate"
    old = [day_file(ev, NOW - k * DAY, w) for k in (40, 41) for w in ("events", "samples")]
    new = [day_file(ev, NOW - k * DAY) for k in (0, 1, 5)]
    for name in ("notes.rate", "2026-01-01.events.jsonl.bak", "README", "2026-13-40.events.jsonl"):
        (ev / name).write_text("x")
        os.utime(ev / name, (NOW - 400 * DAY, NOW - 400 * DAY))
    rec = tmp_path / "videos" / "gate"
    rec.mkdir(parents=True)
    got = run(tmp_path, rec, {"days": 30}, ev=ev)
    assert sorted(i.path for i in got.gone) == sorted(old)
    assert all(os.path.exists(p) for p in new)
    assert {"notes.rate", "2026-01-01.events.jsonl.bak", "README", "2026-13-40.events.jsonl"} <= set(left(ev))
    got = run(tmp_path, rec, {"gb": 1}, ev=ev)                       # a rule of gigabytes leaves event files alone
    assert got.gone == []


def test_a_file_that_changed_since_it_was_listed_is_left(tmp_path):
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 4)
    chosen = keep.plan({"days": 1}, str(rec), None, NOW)
    assert [i.path for i, _ in chosen] == files[:3]
    with open(files[0], "ab") as f:
        f.write(b"more")                                            # written to after it was looked at
    os.remove(files[1])
    with open(files[1], "wb") as f:                                 # replaced by another file of the same name
        f.write(b"\0" * 1000)
    gone, failed = keep.remove(chosen, "gate")
    assert [i.path for i in gone] == [files[2]] and failed == []
    assert os.path.exists(files[0]) and os.path.exists(files[1])


# ---------------------------------------------------------------- whose folder

def test_two_cameras_that_share_a_folder_are_refused_and_nothing_is_deleted(tmp_path):
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 5)
    ev = tmp_path / "events"
    for others, word in (({"yard": folders(rec)}, "the same folder"),
                         ({"yard": folders(rec / "yard")}, "one inside the other"),
                         ({"yard": folders(tmp_path / "videos")}, "one inside the other"),
                         ({"yard": folders(tmp_path / "x", ev=rec)}, "the same folder"),
                         ({"yard": folders(tmp_path / "x", ev=str(rec).upper() if os.name == "nt" else rec)},
                          "the same folder")):
        got = run(tmp_path, rec, {"days": 1}, others=others)
        assert got.refused and word in got.refused and "yard" in got.refused, (others, got.refused)
        assert got.gone == [] and all(os.path.exists(p) for p in files)
    assert run(tmp_path, rec, {"days": 1}, ev=ev / "gate", others={"yard": folders(tmp_path / "videos" / "yard",
                                                                                   ev / "yard")}).refused is None


@pytest.mark.parametrize("which", ["root", "home", "above home", "sara", "empty", "unset"])
def test_a_folder_such_as_the_root_or_the_home_folder_is_refused(tmp_path, monkeypatch, which):
    """Nothing is ever listed there: plan() is not reached."""
    home = tmp_path / "home"
    days_of(home, 3)
    folder = {"root": os.path.abspath(os.sep), "home": str(home), "above home": str(tmp_path), "sara": ROOT,
              "empty": "", "unset": None}[which]
    monkeypatch.setattr(keep, "plan", lambda *a, **k: pytest.fail("plan() reached for " + which))
    got = keep.enforce(str(tmp_path / "cameras.ini"), "gate", {"recording folder": folder, "events folder": None},
                       {}, rule={"days": 1})
    assert got.refused and got.gone == []
    if folder:                                                      # (an events folder may be unset: none)
        got = keep.enforce(str(tmp_path / "cameras.ini"), "gate", {"recording folder": str(tmp_path / "v" / "gate"),
                                                                   "events folder": folder}, {}, rule={"days": 1})
        assert got.refused and "events folder" in got.refused, which
    assert len(os.listdir(home)) == 3


def _short(path):
    """Windows: the 8.3 name of an existing path, or None where the disk keeps none."""
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, 1024)
    return buf.value if n and buf.value.lower() != str(path).lower() else None


@pytest.mark.skipif(os.name != "nt", reason="Windows' ways of naming one folder: drive letters, \\\\?\\, 8.3 names, case")
def test_on_windows_every_name_of_a_folder_is_that_folder_to_the_guards(tmp_path):
    """A disk's root, the home folder, Sara's folder and another camera's folder are refused under any name Windows
    gives them: either slash, any case, the \\\\?\\ prefix (realpath keeps it where it is given: the home folder
    named so was let through), an 8.3 name; a folder on another drive is never inside one on this drive."""
    home = tmp_path / "home"
    drive = os.path.splitdrive(str(tmp_path))[0]
    for root in (drive + "\\", drive.lower() + "/", "\\", "/", "\\\\?\\" + drive + "\\", "\\\\.\\" + drive + "\\"):
        assert keep.unsafe(root) == "its folder is the root of a disk", root
    for name in (str(home).upper(), str(home).replace("\\", "/"), "\\\\?\\" + str(home), str(home) + "\\.",
                 str(home / "x") + "\\..", _short(home), "\\\\?\\" + str(tmp_path)):
        if name:
            assert keep.unsafe(name) == "its folder is the home folder or a folder above it", name
    for name in ("\\\\?\\" + keep.HERE, keep.HERE.upper()):
        assert keep.unsafe(name) == "its folder is Sara's own folder or a folder above it", name
    rec = tmp_path / "videos" / "A Long Camera Folder"
    files = days_of(rec, 5)
    for other in ("\\\\?\\" + str(rec), str(rec).lower(), _short(rec), _short(rec.parent)):
        if other:
            got = run(tmp_path, rec, {"days": 1}, others={"yard": folders(other)})
            assert got.refused and "yard" in got.refused and got.gone == [], other
    assert all(os.path.exists(p) for p in files)
    elsewhere = ("Z:" if drive.upper() != "Z:" else "Y:") + "\\videos\\yard"
    assert not keep._inside(keep._real(elsewhere), keep._real(str(rec)))
    assert run(tmp_path, rec, {"days": 1}, others={"yard": folders(elsewhere)}, dry=True).refused is None


# ---------------------------------------------------------------- the rule itself

def test_a_rule_out_of_range_is_refused_by_the_table_and_deletes_nothing_from_the_file(tmp_path):
    for words in (["--days", "0"], ["--days", "-5"], ["--days", "3651"], ["--days", "1e9"], ["--days", "1.5"],
                  ["--gb", "0"], ["--gb", "0.5"], ["--gb", "-1"], ["--gb", "nan"], ["--gb", "inf"],
                  ["--gb", "100001"], ["--days"], ["--yes"], ["--none", "--days", "3"], ["--yes", "--dry", "--days", "3"]):
        values, bad = api.parse_cli("keep", words)
        assert values is None and bad["error"] == "bad_parameter", words
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 5)
    config = str(tmp_path / "cameras.ini")
    for stored in ({"days": 0}, {"days": -1}, {"days": 10 ** 9}, {"days": True}, {"days": "1"}, {"days": 1.5},
                   {"gb": 0}, {"gb": 0.5}, {"gb": False}, {}, {"days": None, "gb": None}, "1", None, []):
        os.makedirs(os.path.dirname(keep.rules_path()), exist_ok=True)
        with open(keep.rules_path(), "w") as f:
            json.dump({"rules": {keep.config_key(config): {"gate": stored}}}, f)
        assert keep.rule_of(config, "gate") is None, stored
        assert keep.enforce(config, "gate", folders(rec), {}).gone == []
    with open(keep.rules_path(), "w") as f:
        f.write("{not json")
    assert keep.rule_of(config, "gate") is None and keep.enforce(config, "gate", folders(rec), {}).gone == []
    assert all(os.path.exists(p) for p in files)


def test_rules_belong_to_their_cameras_ini_and_are_written_whole(tmp_path):
    a, b = str(tmp_path / "a.ini"), str(tmp_path / "b.ini")
    keep.write_rules(a, {"gate": {"days": 90, "gb": None}})
    keep.write_rules(b, {"gate": {"days": None, "gb": 500}, "yard": {"days": 7, "gb": None}})
    assert keep.rule_of(a, "gate")["days"] == 90 and keep.rule_of(a, "yard") is None
    assert keep.rule_of(b, "gate")["gb"] == 500 and keep.rule_of(os.path.join(str(tmp_path), ".", "b.ini"), "yard")
    keep.write_rules(b, {"gate": None, "yard": None})
    assert keep.read_rules()["rules"] == {keep.config_key(a): {"gate": keep.read_rules()["rules"][keep.config_key(a)]
                                                                ["gate"]}}
    assert not os.path.exists(keep.rules_path() + ".part")


def test_days_count_back_from_the_newest_file_and_a_clock_set_forward_or_back_deletes_nothing_more(tmp_path):
    """100 days of files, a rule of 90: ten go.  The same rule run again with the clock a year ahead, and a year
    back, deletes nothing: the line is drawn from the camera's newest file, not from the clock alone."""
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 100)
    got = run(tmp_path, rec, {"days": 90})
    assert sorted(i.path for i in got.gone) == files[:10]
    for now in (NOW + 365 * DAY, NOW - 365 * DAY, NOW + 3650 * DAY):
        assert run(tmp_path, rec, {"days": 90}, now=now).gone == []
    assert left(rec) == sorted(os.path.basename(p) for p in files[10:])
    ev = tmp_path / "events" / "gate"
    for k in range(40, 0, -1):
        day_file(ev, NOW - k * DAY)
    at_now = len(run(tmp_path, tmp_path / "none", {"days": 30}, ev=ev, dry=True).chosen)
    assert 8 <= at_now <= 10
    assert len(run(tmp_path, tmp_path / "none", {"days": 30}, ev=ev, now=NOW + 365 * DAY).gone) == at_now


def test_a_camera_whose_clock_steps_holds_its_deletions_for_a_day(tmp_path):
    rec = tmp_path / "videos" / "gate"
    config = str(tmp_path / "cameras.ini")
    keep.write_rules(config, {"gate": {"days": 2, "gb": None}})
    clock = {"wall": NOW, "mono": 1000.0}
    k = keep.Keeper(config, "gate", folders(rec), lambda: {}, clock=lambda: clock["wall"], mono=lambda: clock["mono"])
    days_of(rec, 3)
    assert len(k.run_once().gone) == 1
    files = days_of(rec, 6)
    clock.update(wall=clock["wall"] + 365 * DAY, mono=clock["mono"] + 3600)     # set a year ahead while it ran
    assert k.run_once() is None and len(left(rec)) == 6
    clock.update(wall=clock["wall"] + 3600, mono=clock["mono"] + 3600)
    assert k.run_once() is None                                     # still within the day
    clock.update(wall=clock["wall"] + DAY, mono=clock["mono"] + DAY)
    run_ = k.run_once()
    assert run_ is not None and sorted(i.path for i in run_.gone) == files[:4]   # a day later: counted again


def test_gigabytes_go_oldest_first_and_count_the_file_being_written(tmp_path):
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 6, size=0)
    for p in files:
        written = os.path.getmtime(p)
        sparsefile.make(p, 4 * 10 ** 8)                             # 0.4 GB each (sparse)
        os.utime(p, (written, written))
    writing = rec / (temp_stem("gate") + ".mp4")
    sparsefile.make(writing, 5 * 10 ** 8)
    got = run(tmp_path, rec, {"gb": 1.5}, dry=True)                 # 2.4 + 0.5 GB: 4 of the oldest go
    assert [i.path for i, _ in got.chosen] == files[:4] and all(os.path.exists(p) for p in files)
    got = run(tmp_path, rec, {"gb": 1.5, "days": 5})               # days and gigabytes: whichever deletes more
    assert sorted(i.path for i in got.gone) == files[:4]


# ---------------------------------------------------------------- removing

def test_a_file_that_cannot_be_removed_is_said_once_and_the_others_go(tmp_path, monkeypatch, caplog):
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 5)
    real = os.unlink

    def unlink(path, *a, **k):
        if os.path.basename(path) == os.path.basename(files[1]):
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "unlink", unlink)
    caplog.set_level(logging.INFO)
    got = run(tmp_path, rec, {"days": 1})
    assert len(got.gone) == 3 and [i.path for i in got.failed] == [files[1]]
    run(tmp_path, rec, {"days": 1})
    said = [r for r in caplog.records if "cannot delete" in r.getMessage()]
    assert len(said) == 1 and files[1] in said[0].getMessage()
    assert left(rec) == sorted(os.path.basename(p) for p in files[1:2] + files[4:])


def test_every_deletion_is_one_line_with_what_and_why_in_the_log_and_in_keep_log(tmp_path, caplog):
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 4)
    caplog.set_level(logging.INFO)
    got = run(tmp_path, rec, {"days": 2})
    lines = [r.getMessage() for r in caplog.records if "deleted" in r.getMessage()]
    assert len(lines) == 2 and len(got.gone) == 2
    for line, path in zip(lines, files[:2]):
        assert path in line and "older than the rule's 2 days" in line
    audit = open(keep.log_path()).read().splitlines()
    assert len(audit) == 2 and files[0] in audit[0] and "gate: deleted" in audit[0]


def test_a_full_disk_still_deletes(tmp_path, monkeypatch):
    """No lock file can be made and keep.log takes nothing: the files still go (that is when it matters most)."""
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 4)
    real_open = os.open

    def full(path, *a, **k):
        if str(path).endswith((keep.LOCK, keep.LOG)):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(path, *a, **k)

    monkeypatch.setattr(os, "open", full)
    got = run(tmp_path, rec, {"days": 2})
    assert sorted(i.path for i in got.gone) == files[:2]


def test_two_processes_enforcing_at_once_delete_each_file_once(tmp_path):
    rec = tmp_path / "videos" / "gate"
    files = days_of(rec, 300)
    script = textwrap.dedent(f"""
        import sys, json, time
        sys.path.insert(0, {ROOT!r})
        from sara import keep
        while time.time() < {time.time() + 1.5}:
            pass
        run = keep.enforce({str(tmp_path / 'cameras.ini')!r}, "gate", {{"recording folder": {str(rec)!r},
                           "events folder": None}}, {{}}, rule={{"days": 10}})
        print(json.dumps({{"gone": [i.path for i in run.gone], "failed": [i.path for i in run.failed]}}))
    """)
    env = dict(os.environ)
    procs = [subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, env=env)
             for _ in range(4)]
    outs = [json.loads(p.communicate(timeout=60)[0]) for p in procs]
    gone = [p for o in outs for p in o["gone"]]
    assert sorted(gone) == files[:290] and not any(o["failed"] for o in outs)
    assert len(open(keep.log_path()).read().splitlines()) == 290


def test_five_thousand_files_are_enforced_in_well_under_a_second(tmp_path, capsys):
    """A month of a camera at 30 min is 1500 files; 5000 files a rule of 30 days over 104 days of 30 min files."""
    rec = tmp_path / "videos" / "gate"
    rec.mkdir(parents=True)
    start = NOW - 105 * DAY
    for i in range(5000):
        t = start + i * 1800
        p = rec / (segment_stem(t, t + 1800) + ".mp4")
        p.write_bytes(b"")
        os.utime(p, (t + 1800, t + 1800))
    t0 = time.perf_counter()
    chosen = keep.plan({"days": 30}, str(rec), None, NOW)
    planned = time.perf_counter() - t0
    t0 = time.perf_counter()
    gone, _ = keep.remove(chosen, "gate", log=logging.getLogger("quiet"))
    removed = time.perf_counter() - t0
    with capsys.disabled():
        print(f"\n[keep] 5000 files: plan {planned * 1000:.0f} ms, {len(gone)} removed in {removed * 1000:.0f} ms")
    assert 3500 < len(gone) < 3600 and planned < 2.0


# ---------------------------------------------------------------- who enforces, when

def test_a_rule_set_deletes_on_its_schedule_without_asking_and_a_read_never_deletes(tmp_path):
    rec = tmp_path / "videos" / "gate"
    config = str(tmp_path / "cameras.ini")
    files = days_of(rec, 5)
    keep.write_rules(config, {"gate": {"days": 3, "gb": None}})
    for _ in range(3):
        keep.plan(keep.rule_of(config, "gate"), str(rec), None, NOW)     # what a read does
    assert len(left(rec)) == 5
    k = keep.Keeper(config, "gate", folders(rec), lambda: {})
    assert sorted(i.path for i in k.run_once().gone) == files[:2]
    assert k.state()["days"] == 3 and k.state()["checked"]


def test_the_keeper_wakes_when_the_recorder_finishes_a_file(tmp_path):
    from types import SimpleNamespace
    from sara import recorder

    class Fake:
        n = 0

        def poke(self):
            self.n += 1

    r = SimpleNamespace(ext=".mp4", url_name="gate", keeper=Fake())
    r._unique = lambda base: recorder.AVRecorder._unique(r, base)
    (tmp_path / "v").mkdir()
    src = tmp_path / "v" / "gate_output.mp4"
    src.write_bytes(b"x")
    assert recorder.AVRecorder._rename(r, str(src), NOW - 1800, NOW)
    assert r.keeper.n == 1 and os.listdir(tmp_path / "v") == [segment_stem(NOW - 1800, NOW) + ".mp4"]


def test_the_keeper_follows_a_rule_that_changes_while_the_camera_runs(tmp_path):
    """A rule shortened while the camera records: the next run deletes more, never the file being written; the
    camera's event files go by the rule's days, else by SARA_EVENTS_DAYS (activity.py)."""
    rec = tmp_path / "videos" / "gate"
    config = str(tmp_path / "cameras.ini")
    files = days_of(rec, 10)
    writing = rec / (temp_stem("gate") + ".mp4")
    writing.write_bytes(b"\0" * 5000)

    class Act:
        rule_days = "untouched"

    act = Act()
    k = keep.Keeper(config, "gate", folders(rec), lambda: {}, activity=act)
    assert act.rule_days is None and k.run_once() is None
    keep.write_rules(config, {"gate": {"days": 8, "gb": None}})
    assert sorted(i.path for i in k.run_once().gone) == files[:3] and act.rule_days == 8
    keep.write_rules(config, {"gate": {"days": 1, "gb": None}})
    assert sorted(i.path for i in k.run_once().gone) == files[3:] and writing.exists()
    keep.write_rules(config, {"gate": None})
    k.run_once()
    assert act.rule_days is None


def test_activity_leaves_old_event_files_to_a_rule_by_days(tmp_path):
    from sara import activity
    ev = tmp_path / "events" / "gate"
    old = day_file(ev, NOW - 40 * DAY)
    a = activity.Activity(str(ev))
    a.rule_days = 365
    a.lost("test", NOW)
    assert os.path.exists(old)
    b = activity.Activity(str(ev))
    b.lost("test", NOW + DAY)
    assert not os.path.exists(old)


# ---------------------------------------------------------------- sara keep

def world(tmp_path, extra_ini=""):
    """A cameras.ini of three cameras whose folders are this test's."""
    v, e = tmp_path / "videos", tmp_path / "events"
    ini = tmp_path / "cameras.ini"
    ini.write_text(f"[gate]\nurl = rtsp://192.0.2.1/\nopts = -r --recording-dir {v} --events-dir {e}\n"
                   f"[yard]\nurl = rtsp://192.0.2.2/\nopts = --recording-dir {v}\n"
                   f"[porch]\nurl = rtsp://192.0.2.3/\nopts = --recording-dir {v}\n" + extra_ini)
    os.chmod(ini, 0o600)
    return str(ini), v, e


def sara(ini, *words):
    import io
    import contextlib
    out = io.StringIO()
    saved = cams.read_pids
    cams.read_pids = lambda: {}
    try:
        with contextlib.redirect_stdout(out):
            code = cams.main(["-c", ini, "keep", *words, "--json"])
    finally:
        cams.read_pids = saved
    return code, [json.loads(x) for x in out.getvalue().splitlines()]


def test_a_rule_that_would_delete_asks_first_and_yes_does_it(tmp_path):
    ini, v, e = world(tmp_path)
    gate = days_of(v / "gate", 100, size=2000)
    yard = days_of(v / "yard", 3)
    evs = [day_file(e / "gate", NOW - k * DAY) for k in (120, 100, 2)]
    code, got = sara(ini, "--days", "90")
    assert code == 0 and [r["step"] for r in got] == ["confirm"] * 3
    g = got[0]
    assert g["hint"] == "sara keep --days 90 --yes" and g["days"] == 90
    assert g["recordings_deleted"]["files"] == 10 and g["recordings_deleted"]["bytes"] == 20000
    began = os.path.getmtime(gate[0]) - 1800
    assert began - 60 < g["recordings_deleted"]["from"]["t"] <= began               # (its name's minute)
    assert g["recordings_deleted"]["to"]["t"] == pytest.approx(os.path.getmtime(gate[9]), abs=0.01)
    assert g["event_files_deleted"]["files"] == 2 and got[1]["recordings_deleted"] is None
    assert len(os.listdir(v / "gate")) == 100 and keep.rule_of(ini, "gate") is None     # nothing set, nothing gone
    code, dry = sara(ini, "gate", "--days", "90", "--dry")
    assert dry[0]["step"] == "dry" and dry[0]["recordings_deleted"] == g["recordings_deleted"]
    assert len(os.listdir(v / "gate")) == 100 and keep.rule_of(ini, "gate") is None
    code, done = sara(ini, "--days", "90", "--yes")
    assert code == 0 and done[0]["step"] == "set" and done[0]["recordings_deleted"] == g["recordings_deleted"]
    assert sorted(os.listdir(v / "gate")) == sorted(os.path.basename(p) for p in gate[10:])
    assert not os.path.exists(evs[0]) and not os.path.exists(evs[1]) and os.path.exists(evs[2])
    assert all(os.path.exists(p) for p in yard) and keep.rule_of(ini, "yard")["days"] == 90
    assert done[0]["recorded"]["files"] == 90
    code, read = sara(ini)
    assert [r["step"] for r in read] == ["read"] * 3 and read[0]["recordings_deleted"] is None
    code, again = sara(ini, "gate", "--days", "80")                 # shorter: asks again
    assert again[0]["step"] == "confirm" and keep.rule_of(ini, "gate")["days"] == 90
    code, none = sara(ini, "gate", "--none")
    assert none[0]["step"] == "set" and none[0]["days"] is None and keep.rule_of(ini, "gate") is None
    for r in got + dry + done + read + again + none:
        assert api.check_reply("keep", r) == [], r


def test_a_rule_that_deletes_nothing_now_is_set_at_once(tmp_path):
    ini, v, e = world(tmp_path)
    days_of(v / "gate", 10)
    code, got = sara(ini, "gate", "--days", "365")
    assert got[0]["step"] == "set" and got[0]["recordings_deleted"] is None and keep.rule_of(ini, "gate")["days"] == 365


def test_sara_keep_refuses_cameras_that_share_a_folder_and_says_why(tmp_path):
    ini, v, e = world(tmp_path, "[shed]\nname = gate\nurl = rtsp://192.0.2.4/\nopts = --recording-dir "
                                f"{tmp_path / 'videos'}\n")
    files = days_of(v / "gate", 10)
    code, got = sara(ini, "gate", "--days", "2", "--yes")
    assert code == 1 and got[0]["error"] == "refused" and "shed" in got[0]["message"]
    assert len(os.listdir(v / "gate")) == 10 and keep.rule_of(ini, "gate") is None
    code, read = sara(ini, "gate", "shed")
    assert all(r["ok"] and "the same folder" in r["refused"] for r in read)
    assert all(os.path.exists(p) for p in files)


def test_sara_keep_on_a_full_disk_makes_room_first_then_writes_the_rule(tmp_path, monkeypatch):
    ini, v, e = world(tmp_path)
    days_of(v / "gate", 10)
    real = keep.write_rules
    calls = []

    def write(*a, **k):
        calls.append(len(os.listdir(v / "gate")))
        if len(calls) == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(*a, **k)

    monkeypatch.setattr(keep, "write_rules", write)
    code, got = sara(ini, "gate", "--days", "5", "--yes")
    assert calls == [10, 5] and got[0]["step"] == "set" and got[0]["recordings_deleted"]["files"] == 5
    assert keep.rule_of(ini, "gate")["days"] == 5


def test_sara_serve_enforces_the_rules_of_cameras_that_do_not_run_and_leaves_the_others(tmp_path, monkeypatch):
    ini, v, e = world(tmp_path)
    gate = days_of(v / "gate", 10)
    yard = days_of(v / "yard", 10)
    keep.write_rules(ini, {"gate": {"days": 2, "gb": None}, "yard": {"days": 2, "gb": None}})
    other = tmp_path / "other.ini"                  # a camera of the same id, from another cameras.ini
    other.write_text("[gate]\nurl = rtsp://192.0.2.9/\n")
    asked = []

    def control(address, req, timeout=3.0):
        asked.append(address)
        return {"ok": True, "keep": {"days": 2}, "recordings": str(tmp_path / "elsewhere")}

    monkeypatch.setattr(cams, "read_pids", lambda: {"yard": {"pid": 1, "control": "y", "config": ini},
                                                    "gate": {"pid": 2, "control": "g", "config": str(other)}})
    monkeypatch.setattr(cams, "alive", lambda pid: True)
    monkeypatch.setattr(cams, "control", control)
    runs = cams.keep_unattended(ini)
    assert set(runs) == {"gate"} and len(runs["gate"].gone) == 8 and asked == ["y"]
    assert all(os.path.exists(p) for p in yard) and all(os.path.exists(p) for p in gate[8:])


def test_the_launcher_answers_sara_keep_without_qt_or_pyav(tmp_path):
    ini, v, e = world(tmp_path)
    days_of(v / "gate", 3)
    script = f"import sys; sys.path.insert(0, {ROOT!r}); from sara import cams; cams.read_pids = lambda: {{}}; " \
             f"cams.main(['-c', {ini!r}, 'keep', '--days', '1', '--json']); " \
             f"print('HEAVY', [m for m in ('PySide6', 'av', 'numpy') if m in sys.modules], file=sys.stderr)"
    from api_world import own_runtime
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                       env=dict(os.environ, **own_runtime(tmp_path)))
    assert "HEAVY []" in r.stderr, r.stderr[-2000:]
    assert json.loads(r.stdout.splitlines()[0])["step"] == "confirm"


def test_the_steady_count_goes_on_where_the_computer_sleeps():
    """What the clock is compared with (rule 7) must count a sleep: time.monotonic does not on Linux and macOS."""
    a, m = keep.steady(), time.monotonic()
    time.sleep(0.05)
    assert 0.04 < keep.steady() - a < 5
    if sys.platform.startswith("linux") and hasattr(time, "CLOCK_BOOTTIME"):
        assert abs(keep.steady() - time.clock_gettime(time.CLOCK_BOOTTIME)) < 1
        assert keep.steady() >= time.monotonic() - 1          # (boot time is monotonic plus what was slept)
    assert keep.Keeper.__init__.__defaults__[-2] is keep.steady


def test_a_nights_sleep_is_no_step_of_the_clock(tmp_path):
    """The computer sleeps eight hours: the clock and the steady count both go on, and the rule is enforced after
    it as before; with a count that stood still through the sleep the same night would hold deletions for a day."""
    rec = tmp_path / "videos" / "Gate"
    rec.mkdir(parents=True)
    config = str(tmp_path / "cameras.ini")
    keep.write_rules(config, {"gate": {"days": 30, "gb": None}}, NOW)
    clock = {"wall": NOW, "steady": 5000.0}
    k = keep.Keeper(config, "gate", {"recording folder": str(rec), "events folder": None}, lambda: {},
                    clock=lambda: clock["wall"], mono=lambda: clock["steady"])
    assert k.clock_stepped() is False
    clock.update(wall=clock["wall"] + 8 * 3600, steady=clock["steady"] + 8 * 3600)      # asleep, both counted
    assert k.clock_stepped() is False
    stood_still = {"wall": NOW, "steady": 5000.0}
    k2 = keep.Keeper(config, "gate", {"recording folder": str(rec), "events folder": None}, lambda: {},
                     clock=lambda: stood_still["wall"], mono=lambda: stood_still["steady"])
    assert k2.clock_stepped() is False
    stood_still.update(wall=stood_still["wall"] + 8 * 3600)                              # the count missed the sleep
    assert k2.clock_stepped() is True

