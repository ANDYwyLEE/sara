"""Where Sara keeps the user's files (places.py), and the three commands about them: sara paths, sara init,
sara migrate (a checkout that kept everything, as Sara did before 2026-12-19, to the places of the system)."""
import errno
import json
import os
import sys

import pytest

from sara import cams, places

INI = "[yard]\nurl = rtsp://192.0.2.1/stream\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Every place of this user in tmp_path (the variables of every system), and a checkout of its own."""
    for var, sub in (("XDG_CONFIG_HOME", "config"), ("APPDATA", "config"), ("XDG_DATA_HOME", "share"),
                     ("LOCALAPPDATA", "local"), ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                     ("XDG_VIDEOS_DIR", "Videos"), ("XDG_PICTURES_DIR", "Pictures")):
        monkeypatch.setenv(var, str(tmp_path / sub))
    monkeypatch.delenv("SARA_CHECKOUT_FILES", raising=False)        # these tests are about a checkout that keeps them
    code = tmp_path / "sara"
    code.mkdir()
    monkeypatch.setattr(cams, "HERE", str(code))
    return tmp_path, code


def test_each_place_is_the_system_s_and_none_is_in_the_checkout(home):
    tmp, code = home
    at = places.standard()
    assert at["config"] == os.path.join(places.config(), "cameras.ini")
    assert at["recordings"] == str(tmp / "Videos" / "Sara") and at["snapshots"] == str(tmp / "Pictures" / "Sara")
    assert at["events"] == os.path.join(places.data(), "events")
    assert at["pids"].endswith("pids.json") and at["logs"].endswith("logs")
    assert places.cache() not in (places.data(), places.state(), places.config())      # free to throw away
    for what, path in at.items():
        assert os.path.commonpath([str(tmp), path]) == str(tmp), what
        assert os.path.commonpath([str(code), path]) != str(code), what
    if os.name != "nt":
        assert places.config() == str(tmp / "config" / "sara")
        assert places.data() == str(tmp / "share" / "sara") and places.state() == str(tmp / "state" / "sara")
    else:
        assert places.config() == str(tmp / "config" / "sara") and places.data() == str(tmp / "local" / "sara")


def test_a_checkout_with_its_own_cameras_ini_keeps_everything_until_it_is_moved(home):
    tmp, code = home
    assert not places.kept_in_checkout(str(code))
    (code / "cameras.ini").write_text(INI)
    assert places.kept_in_checkout(str(code))
    old = places.in_checkout(str(code))
    assert old["recordings"] == str(code / "videos") and old["pids"] == str(code / ".sara-pids.json")
    os.makedirs(places.config())
    (tmp / "config" / "sara" / "cameras.ini").write_text(INI)           # the settings folder's is the one read
    assert not places.kept_in_checkout(str(code))


def test_the_desktop_names_the_videos_folder_in_the_user_s_language(home, monkeypatch):
    tmp, _ = home
    os.makedirs(tmp / "config")
    (tmp / "config" / "user-dirs.dirs").write_text('# written by xdg-user-dirs-update\n'
                                                   'XDG_VIDEOS_DIR="$HOME/비디오"\nXDG_PICTURES_DIR="$HOME/"\n',
                                                   encoding="utf-8")
    assert places._desktop_folder("VIDEOS") == os.path.join(os.path.expanduser("~"), "비디오")
    assert places._desktop_folder("PICTURES") is None                 # the home folder itself: turned off
    assert places._desktop_folder("MUSIC") is None


@pytest.mark.skipif(os.name != "nt", reason="the known folders are Windows'")
def test_windows_says_where_its_videos_and_pictures_folders_are():
    for name in ("VIDEOS", "PICTURES"):
        path = places._windows_folder(name)
        assert path and os.path.isabs(path)


def test_paths_says_where_each_thing_is(home, monkeypatch, capsys):
    tmp, code = home
    monkeypatch.setattr(cams, "INI", str(tmp / "config" / "sara" / "cameras.ini"))
    assert cams.main(["paths", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["ok"] and got["checkout"] is False and got["config"] == cams.INI
    assert got["recordings"] == str(tmp / "Videos" / "Sara") and got["code"] == str(code)
    assert cams.main(["paths"]) == 0
    out = capsys.readouterr().out
    assert "recordings" in out and "sara migrate" not in out
    (code / "cameras.ini").write_text(INI)
    assert cams.main(["paths"]) == 0
    assert "`sara migrate`" in capsys.readouterr().out


def test_init_writes_the_first_cameras_ini_for_its_owner_alone(home, monkeypatch, capsys):
    tmp, code = home
    (code / "cameras.example.ini").write_text("; the example\n[defaults]\n")
    monkeypatch.setattr(cams, "EXAMPLE", str(code / "cameras.example.ini"))
    ini = tmp / "config" / "sara" / "cameras.ini"
    monkeypatch.setattr(cams, "INI", str(ini))
    assert cams.main(["init"]) == 0
    assert ini.read_text() == "; the example\n[defaults]\n"
    if os.name != "nt":
        assert ini.stat().st_mode & 0o777 == 0o600
    ini.write_text(INI)
    assert cams.main(["init"]) == 0 and "is there already" in capsys.readouterr().out
    assert ini.read_text() == INI                                       # never written over


def test_a_missing_cameras_ini_is_answered_with_init_and_find(home, monkeypatch):
    tmp, _ = home
    monkeypatch.setattr(cams, "INI", str(tmp / "config" / "sara" / "cameras.ini"))
    with pytest.raises(SystemExit) as e:
        cams.load(cams.INI)
    assert "sara init" in str(e.value) and "sara find" in str(e.value)


def kept(code):
    """A checkout as Sara before 2026-12-19 left it: everything in its folder."""
    ini = code / "cameras.ini"
    ini.write_text(INI)
    if os.name != "nt":
        os.chmod(ini, 0o600)
    for rel, text in (("layouts/wall.json", "{}"), ("logs/yard.log", "a log\n"), ("events/Yard/x.jsonl", "{}\n"),
                      ("videos/Yard/20261218_1200_1205.mp4", "mp4"), ("snapshots/Yard_1.jpg", "jpg"),
                      (".uri_cache.json", "{}")):
        (code / rel).parent.mkdir(parents=True, exist_ok=True)
        (code / rel).write_text(text)
    (code / ".sara-pids.json").write_text(json.dumps({
        "yard": {"pid": 999999, "mode": "headless", "config": str(ini)},
        "other": {"pid": 999998, "mode": "window", "config": "/elsewhere/cameras.ini"}}))
    (code / ".sara-pids.lock").write_text("")


@pytest.fixture
def old(home, monkeypatch):
    tmp, code = home
    kept(code)
    monkeypatch.setattr(cams, "PIDS", str(code / ".sara-pids.json"))
    monkeypatch.setattr(cams, "PIDS_LOCK", str(code / ".sara-pids.lock"))
    monkeypatch.setattr(cams, "alive", lambda pid: False)
    return tmp, code


def test_migrate_moves_what_the_checkout_kept_to_the_system_s_places(old, capsys):
    tmp, code = old
    new = places.standard()
    assert cams.main(["migrate", "--dry-run"]) == 0
    assert "would move recordings" in capsys.readouterr().out and (code / "cameras.ini").exists()
    assert cams.main(["migrate"]) == 0
    out = capsys.readouterr().out
    for rel in ("cameras.ini", "layouts", "logs", "events", "videos", "snapshots", ".sara-pids.json",
                ".sara-pids.lock", ".uri_cache.json"):
        assert not (code / rel).exists(), rel
    assert open(new["config"]).read() == INI
    if os.name != "nt":
        assert os.stat(new["config"]).st_mode & 0o777 == 0o600
    assert os.path.isfile(os.path.join(new["layouts"], "wall.json"))
    assert os.path.isfile(os.path.join(new["logs"], "yard.log"))
    assert os.path.isfile(os.path.join(new["events"], "Yard", "x.jsonl"))
    assert os.path.isfile(os.path.join(new["recordings"], "Yard", "20261218_1200_1205.mp4"))
    assert os.path.isfile(os.path.join(new["snapshots"], "Yard_1.jpg")) and os.path.isfile(new["uri_cache"])
    rec = json.load(open(new["pids"]))
    assert rec["yard"]["config"] == new["config"]                     # launched from the old one: now the new one
    assert rec["other"]["config"] == "/elsewhere/cameras.ini"
    assert "done" in out and not places.kept_in_checkout(str(code))
    assert cams.main(["migrate"]) == 0 and "nothing to move" in capsys.readouterr().out


def test_migrate_waits_for_the_cameras_to_stop(old, monkeypatch):
    tmp, code = old
    monkeypatch.setattr(cams, "alive", lambda pid: pid == 999999)
    with pytest.raises(SystemExit) as e:
        cams.main(["migrate"])
    assert "sara stop yard" in str(e.value) and (code / "cameras.ini").exists()


def test_a_dry_run_lists_the_move_while_the_cameras_run(old, monkeypatch, capsys):
    tmp, code = old
    monkeypatch.setattr(cams, "alive", lambda pid: pid == 999999)
    assert cams.main(["migrate", "--dry-run"]) in (0, None)
    out = capsys.readouterr().out
    assert "sara stop yard" in out and "would move" in out and (code / "cameras.ini").exists()


def test_migrate_will_not_change_what_a_folder_option_inside_the_checkout_means(old):
    tmp, code = old
    (code / "cameras.ini").write_text(INI + "opts = --recording-dir rec\n")
    with pytest.raises(SystemExit) as e:
        cams.main(["migrate"])
    assert "[yard] --recording-dir rec" in str(e.value) and os.path.join(str(code), "rec") in str(e.value)
    assert (code / "videos").exists()


def test_migrate_adds_to_a_folder_that_is_there_and_leaves_a_file_of_the_same_name(old, capsys):
    tmp, code = old
    new = places.standard()
    os.makedirs(os.path.join(new["recordings"], "Yard"))
    with open(os.path.join(new["recordings"], "Yard", "20261218_1200_1205.mp4"), "w") as f:
        f.write("another")
    with open(os.path.join(new["recordings"], "mine.mp4"), "w") as f:
        f.write("the user's")
    (code / "videos" / "Yard" / "20261218_1300_1305.mp4").write_text("mp4")
    assert cams.main(["migrate"]) == 0
    out = capsys.readouterr().out
    assert open(os.path.join(new["recordings"], "Yard", "20261218_1200_1205.mp4")).read() == "another"
    assert os.path.isfile(os.path.join(new["recordings"], "Yard", "20261218_1300_1305.mp4"))
    assert os.path.isfile(os.path.join(new["recordings"], "mine.mp4"))
    assert (code / "videos" / "Yard" / "20261218_1200_1205.mp4").exists() and "left where it is" in out


def test_a_camera_runs_in_the_data_folder_and_records_into_the_videos_folder(home, monkeypatch):
    """Without --recording-dir or --output-dir: ~/Videos/Sara/<camera>; events/ under the data folder."""
    tmp, code = home
    monkeypatch.setattr(cams, "DATA", places.data())
    cam = cams.Camera("yard", {"url": "rtsp://192.0.2.1/", "name": "Yard"})
    got = cams.keep_folders(cam, {})
    assert got["recording folder"] == os.path.join(str(tmp / "Videos" / "Sara"), "Yard")
    cam2 = cams.Camera("yard", {"url": "rtsp://192.0.2.1/", "name": "Yard", "opts": "--events"})
    assert cams.events_folder(cam2, {}) == os.path.join(places.data(), ".", "events", "Yard")


def test_sara_keep_never_deletes_in_sara_s_own_folders(home):
    from sara import keep
    tmp, _ = home
    for root in (places.config(), places.data(), str(tmp / "Videos" / "Sara"), str(tmp / "Pictures" / "Sara")):
        os.makedirs(root, exist_ok=True)
        assert keep.unsafe(root), root
    os.makedirs(tmp / "Videos" / "Sara" / "Yard")
    assert keep.unsafe(str(tmp / "Videos" / "Sara" / "Yard")) is None


def test_a_move_that_stops_halfway_goes_on_when_it_is_run_again(old, monkeypatch, capsys):
    """cameras.ini goes last: until then the checkout still counts as keeping its files, and migrate runs again."""
    tmp, code = old
    new = places.standard()
    real = cams._move

    def fails_at_the_recordings(a, b, left):
        if os.path.basename(a) == "videos":
            raise OSError(28, "No space left on device")
        real(a, b, left)
    monkeypatch.setattr(cams, "_move", fails_at_the_recordings)
    with pytest.raises(OSError):
        cams.main(["migrate"])
    assert (code / "cameras.ini").exists() and (code / "videos").exists() and places.kept_in_checkout(str(code))
    assert os.path.isfile(os.path.join(new["logs"], "yard.log"))              # what went before stays moved
    monkeypatch.setattr(cams, "_move", real)
    assert cams.main(["migrate"]) == 0
    assert not (code / "cameras.ini").exists() and not (code / "videos").exists()
    assert os.path.isfile(os.path.join(new["recordings"], "Yard", "20261218_1200_1205.mp4"))
    assert json.load(open(new["pids"]))["yard"]["config"] == new["config"]


def test_to_another_disk_each_file_is_copied_whole_before_it_has_its_name(old, monkeypatch):
    tmp, code = old
    new = places.standard()

    def another_disk(a, b):
        raise OSError(errno.EXDEV, "Invalid cross-device link")
    monkeypatch.setattr(cams.os, "rename", another_disk)
    assert cams.main(["migrate"]) == 0
    assert open(os.path.join(new["recordings"], "Yard", "20261218_1200_1205.mp4")).read() == "mp4"
    assert not (code / "videos").exists() and not (code / "cameras.ini").exists()
    assert not [f for _, _, files in os.walk(tmp) for f in files if f.endswith(".moving")]


def test_migrate_moves_nothing_when_the_other_disk_has_no_room(old, monkeypatch, capsys):
    tmp, code = old
    monkeypatch.setattr(cams, "_device", lambda path: 1 if str(path).startswith(str(code)) else 2)
    monkeypatch.setattr(cams, "free_bytes", lambda path: 1 << 20)
    with pytest.raises(SystemExit) as e:
        cams.main(["migrate"])
    assert "not enough room" in str(e.value) and "Nothing was moved" in str(e.value)
    for rel in ("cameras.ini", "layouts", "logs", "events", "videos", "snapshots", ".sara-pids.json"):
        assert (code / rel).exists(), rel


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a right on Windows")
def test_a_linked_recordings_folder_is_linked_from_the_new_place(old):
    tmp, code = old
    big = tmp / "bigdisk" / "videos"
    big.parent.mkdir()
    os.rename(code / "videos", big)
    os.symlink(os.path.join("..", "bigdisk", "videos"), code / "videos")       # a relative link, as people make them
    assert cams.main(["migrate"]) == 0
    at = places.standard()["recordings"]
    assert os.path.islink(at) and os.path.realpath(at) == os.path.realpath(big)
    assert os.path.isfile(os.path.join(at, "Yard", "20261218_1200_1205.mp4")) and not os.path.lexists(code / "videos")


def test_a_folder_that_cameras_ini_names_by_its_full_path_stays(old, capsys):
    tmp, code = old
    (code / "cameras.ini").write_text(f"[yard]\nurl = rtsp://192.0.2.1/stream\nopts = --recording-dir {code / 'videos' / 'Yard'}\n")
    assert cams.main(["migrate"]) == 0
    assert "recordings stays" in capsys.readouterr().out
    assert (code / "videos" / "Yard" / "20261218_1200_1205.mp4").exists() and not (code / "logs").exists()


def test_windows_folders_that_onedrive_uploads_are_not_used(home, monkeypatch):
    """OneDrive's backup of folders moves Pictures (and Videos) into OneDrive: recordings and snapshots stay on the
    PC, in the user's own folder, and doctor says so in a line each."""
    from sara import doctor
    tmp, code = home
    user = tmp / "user"
    for var in ("XDG_VIDEOS_DIR", "XDG_PICTURES_DIR"):
        monkeypatch.delenv(var)
    monkeypatch.setattr(places, "WINDOWS", True)
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.setenv("OneDrive", str(user / "OneDrive"))
    monkeypatch.setattr(places, "_windows_folder",
                        lambda name: str(user / "OneDrive" / ("Videos" if name == "VIDEOS" else "Pictures")))
    at = places.standard()
    assert at["recordings"] == os.path.join(str(user), "Videos", "Sara")
    assert at["snapshots"] == os.path.join(str(user), "Pictures", "Sara")
    assert set(places.cloud_folders()) == {"VIDEOS", "PICTURES"}
    monkeypatch.setattr(doctor, "HERE", str(code))
    notes = [text for mark, text in doctor.cloud_verdicts()]
    assert len(notes) == 2 and "OneDrive" in notes[0] and "--recording-dir" in notes[0] and "--snapshot-dir" in notes[1]
    monkeypatch.delenv("OneDrive")                                     # a service without OneDrive's variables
    monkeypatch.setattr(places, "_windows_folder", lambda name: str(user / "OneDrive - Contoso" / "Videos"))
    assert places.standard()["recordings"] == os.path.join(str(user), "Videos", "Sara")
    monkeypatch.setattr(places, "_windows_folder", lambda name: str(tmp / "D" / "Media"))     # the user's own choice
    assert places.standard()["recordings"] == os.path.join(str(tmp / "D" / "Media"), "Sara")
    assert not places.cloud_folders() and not doctor.cloud_verdicts()
