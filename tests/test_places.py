"""Where Sara keeps the user's files (places.py), and the two commands about them: sara paths, sara init."""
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
    assert got["ok"] and got["config"] == cams.INI
    assert got["recordings"] == str(tmp / "Videos" / "Sara") and got["code"] == str(code)
    assert cams.main(["paths"]) == 0
    out = capsys.readouterr().out
    assert "recordings" in out and "cameras.ini" in out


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


def test_a_cameras_ini_in_sara_s_folder_is_named_but_not_read(home, monkeypatch):
    """A Sara before 2026-12-19 kept cameras.ini in its own folder: the message says where it goes now."""
    tmp, code = home
    monkeypatch.setattr(cams, "INI", str(tmp / "config" / "sara" / "cameras.ini"))
    (code / "cameras.ini").write_text(INI)
    with pytest.raises(SystemExit) as e:
        cams.load(cams.INI)
    said = str(e.value)
    assert "not found" in said and "before 2026-12-19" in said and "sara init" not in said
    assert said.rstrip(".").endswith(places.tilde(cams.INI))
    with pytest.raises(SystemExit) as e:                                # -c names another file: no word about it
        cams.load(str(tmp / "other.ini"))
    assert "before 2026-12-19" not in str(e.value)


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


def test_windows_folders_that_onedrive_uploads_are_not_used(home, monkeypatch):
    """OneDrive's backup of folders moves Pictures (and Videos) into OneDrive: recordings and snapshots stay on the
    PC, in the user's own folder, and doctor says so in a line each."""
    from sara import doctor
    tmp, _ = home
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
    notes = [text for mark, text in doctor.cloud_verdicts()]
    assert len(notes) == 2 and "OneDrive" in notes[0] and "--recording-dir" in notes[0] and "--snapshot-dir" in notes[1]
    monkeypatch.delenv("OneDrive")                                     # a service without OneDrive's variables
    monkeypatch.setattr(places, "_windows_folder", lambda name: str(user / "OneDrive - Contoso" / "Videos"))
    assert places.standard()["recordings"] == os.path.join(str(user), "Videos", "Sara")
    monkeypatch.setattr(places, "_windows_folder", lambda name: str(tmp / "D" / "Media"))     # the user's own choice
    assert places.standard()["recordings"] == os.path.join(str(tmp / "D" / "Media"), "Sara")
    assert not places.cloud_folders() and not doctor.cloud_verdicts()
