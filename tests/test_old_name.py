"""Sara was called Nova until 2.0: what an installation under the old name left is taken over."""
import os

from sara import cams
from sara import util


def test_a_variable_under_its_old_name_counts_where_the_new_one_is_not_set():
    env = {"NOVA_TIMEOUT": "7", "NOVA_GPU_DEVICES": "1", "SARA_GPU_DEVICES": "0", "NOVATEL": "x", "HOME": "/h"}
    assert util.old_env_names(env) == ["NOVA_TIMEOUT"]
    assert env["SARA_TIMEOUT"] == "7" and env["SARA_GPU_DEVICES"] == "0" and "SARATEL" not in env
    assert env["NOVA_TIMEOUT"] == "7"                       # nothing of the old name is taken away
    assert util.old_env_names(env) == []                    # a second look finds nothing new
    assert util.old_names_note([]) is None
    assert util.old_names_note(["NOVA_TIMEOUT"]).startswith("note: NOVA_TIMEOUT in the environment is read as SARA_")
    assert " are read as SARA_" in util.old_names_note(["NOVA_A", "NOVA_B"], "[env] of cameras.ini")


def test_the_env_section_of_cameras_ini_is_read_with_its_old_names(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cams, "NOTES", True)                # a command for a person (main sets it by the command)
    ini = tmp_path / "cameras.ini"
    ini.write_text("[env]\nNOVA_TIMEOUT = 9\n\n[a]\nurl = rtsp://127.0.0.1/a\n")
    os.chmod(ini, 0o600)
    _, env, cams_ = cams.load(str(ini))
    assert env["SARA_TIMEOUT"] == "9" and [c.id for c in cams_] == ["a"]
    assert "NOVA_TIMEOUT in [env] of cameras.ini is read as SARA_" in capsys.readouterr().err
    cams.load(str(ini), quiet=True)
    assert capsys.readouterr().err == ""


def test_a_settings_folder_under_the_old_name_is_copied_once_and_stays(tmp_path, monkeypatch, capsys):
    base = tmp_path / "config"
    old = base / "nova"
    (old / "windows").mkdir(parents=True)
    (old / "nova.conf").write_text("[a]\ngeom=1\n")
    (old / "windows" / "w.ini").write_text("x=1\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(base))
    monkeypatch.setenv("APPDATA", str(base))
    monkeypatch.setattr(util, "_ADOPTED", set())
    new = util.config_dir()
    assert new == str(base / "sara")
    assert sorted(os.listdir(new)) == ["sara.conf", "windows"] and (base / "sara" / "windows" / "w.ini").read_text() == "x=1\n"
    assert (base / "sara" / "sara.conf").read_text() == "[a]\ngeom=1\n"
    assert sorted(os.listdir(old)) == ["nova.conf", "windows"]                    # the old folder is as it was
    err = capsys.readouterr().err
    assert "settings taken over from" in err and str(old) in err and err.count("\n") == 1
    (old / "later.txt").write_text("a change in the old folder after the copy")
    monkeypatch.setattr(util, "_ADOPTED", set())
    assert util.config_dir() == new and not (base / "sara" / "later.txt").exists()   # once: what is there stays
    assert capsys.readouterr().err == ""


def test_a_command_a_program_reads_takes_the_folder_over_without_a_word(tmp_path, monkeypatch, capsys):
    (tmp_path / "nova").mkdir()
    (tmp_path / "nova" / "nova.conf").write_text("[a]\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(util, "_ADOPTED", set())
    assert os.listdir(util.config_dir(say=False)) == ["sara.conf"] and capsys.readouterr().err == ""


def test_the_api_commands_get_no_note_on_standard_error(tmp_path, monkeypatch, capsys):
    ini = tmp_path / "cameras.ini"
    ini.write_text("[env]\nNOVA_TIMEOUT = 9\n\n[a]\nurl = rtsp://127.0.0.1/a\n")
    os.chmod(ini, 0o600)
    monkeypatch.setattr(cams, "NOTES", False)
    assert cams.load(str(ini))[1]["SARA_TIMEOUT"] == "9" and capsys.readouterr().err == ""


def test_without_an_old_folder_nothing_is_made_or_said(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(util, "_ADOPTED", set())
    assert util.config_dir() == str(tmp_path / "sara") and os.listdir(tmp_path) == []
    assert capsys.readouterr().err == ""


def test_cameras_started_before_the_upgrade_stay_known(tmp_path, monkeypatch):
    old, new = tmp_path / ".nova-pids.json", tmp_path / ".sara-pids.json"
    monkeypatch.setattr(cams, "OLD_PIDS", str(old))
    monkeypatch.setattr(cams, "PIDS", str(new))
    cams.adopt_old_pids()                                   # neither is there
    assert os.listdir(tmp_path) == []
    old.write_text('{"a": {"pid": 1, "mode": "window"}}')
    cams.adopt_old_pids()
    assert not old.exists() and cams.read_pids() == {"a": {"pid": 1, "mode": "window"}}
    old.write_text("{}")                                    # a Nova elsewhere wrote one again: the new record stays
    cams.adopt_old_pids()
    assert cams.read_pids() == {"a": {"pid": 1, "mode": "window"}} and old.exists()


def test_the_desktop_entry_under_the_old_name_is_found_for_removal(tmp_path):
    apps = tmp_path / "applications"
    apps.mkdir()
    (apps / "nova.desktop").write_text("old")
    (apps / "nova.wayland.desktop").write_text("old")
    (apps / "other.desktop").write_text("x")
    files = {str(apps / "sara.desktop"): "new", str(apps / "sara.wayland.desktop"): "new",
             str(tmp_path / "icons" / "sara.png"): "icon"}
    assert sorted(cams.old_desktop_files(files)) == [str(apps / "nova.desktop"), str(apps / "nova.wayland.desktop")]
