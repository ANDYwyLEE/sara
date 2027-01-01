"""The launcher's pure logic: cameras.ini parsing, id/option splitting, GPU dealing, layouts."""
import hashlib
import os
import json
import re
import sys
import tempfile
import time
from types import SimpleNamespace

import pytest

from sara import cams

INI = """\
[defaults]
opts = --opengl -f 30 -l ERROR
python = PYTHON_EXE
stagger = 0

[env]
SARA_TIMEOUT = 5000000
SARA_GPU_DEVICES = 0,1

[a]
url = rtsp://admin:pw@10.0.0.1:554/s

[b]
name = Camera B
url = rtsp://10.0.0.2:554/user=x&password=%41$y&channel=1
opts = -r --gpu 1

[c]
url = rtsp://admin:pw@10.0.0.3:554/s
enabled = no

[d]
url = rtsp://admin:pw@10.0.0.4:554/s

[nourl]
name = forgotten
""".replace("PYTHON_EXE", sys.executable)      # an absolute path on every OS


@pytest.fixture
def cfg(tmp_path):
    p = tmp_path / "cameras.ini"
    p.write_text(INI, encoding="utf-8")
    return cams.load(str(p))


def test_load(tmp_path, capsys):
    p = tmp_path / "cameras.ini"
    p.write_text(INI, encoding="utf-8")
    defaults, env, cs = cams.load(str(p))
    assert [c.id for c in cs] == ["a", "b", "c", "d"]            # [nourl] skipped with a warning
    assert "no url" in capsys.readouterr().err
    assert env["SARA_TIMEOUT"] == "5000000"                       # key case preserved
    assert "%41$y" in cs[1].url                                   # no interpolation of % and $
    assert cs[0].name == "a" and cs[1].name == "Camera B"
    assert [c.enabled for c in cs] == [True, True, False, True]
    assert cams.python_exe(defaults) == sys.executable
    assert defaults.get("stagger") == "0"


def test_missing_ini_exits(tmp_path):
    with pytest.raises(SystemExit):
        cams.load(str(tmp_path / "nope.ini"))


def test_select(cfg):
    _, _, cs = cfg
    assert [c.id for c in cams.select(cs, [], only_enabled=True)] == ["a", "b", "d"]
    assert [c.id for c in cams.select(cs, ["c"], only_enabled=True)] == ["c"]   # by id, even if disabled
    with pytest.raises(SystemExit):
        cams.select(cs, ["zzz"], only_enabled=False)


def test_command_and_mode(cfg):
    defaults, env, cs = cfg
    a, b = cs[0], cs[1]
    argv = cams.command(a, defaults, ["-t", "rtmp://x/live2/k"])
    assert argv[:4] == [sys.executable, "-u", "-m", "sara.camera"]
    assert argv[4:8] == ["--opengl", "-f", "30", "-l"]
    assert argv[-6:] == ["-n", "a", "-i", a.url, "-t", "rtmp://x/live2/k"]
    assert cams.mode_of(argv) == "window+stream"
    assert cams.mode_of(cams.command(a, defaults, [])) == "window"
    assert cams.mode_of(cams.command(a, defaults, [], record=True)) == "headless+rec"
    assert cams.mode_of(cams.command(b, defaults, [])) == "window+rec"
    assert cams.mode_of(cams.command(a, defaults, ["--headless"])) == "headless"     # refused by start


def test_gpu_dealing(cfg, monkeypatch):
    monkeypatch.delenv("SARA_GPU_DEVICES", raising=False)     # the launcher falls back to it
    defaults, env, cs = cfg
    a, b, c, d = cs
    assert cams.gpu_list(env) == ["0", "1"]
    assert cams.gpu_list({"SARA_GPU_DEVICES": "x"}) == []
    plan = {cam.id: cams.assign_gpu(cam, cs, env, cams.command(cam, defaults, [])) for cam in cs}
    assert plan == {"a": "0", "b": "1", "c": "0", "d": "0"}       # a,b,d dealt in order; b pinned; c by file order
    assert cams.assign_gpu(a, cs, env, cams.command(a, defaults, ["--gpu=1"])) == "1"
    assert cams.assign_gpu(a, cs, {"SARA_GPU_DEVICES": "0"}, cams.command(a, defaults, [])) is None
    assert cams.assign_gpu(a, cs, {}, cams.command(a, defaults, [])) is None
    e = cams.process_env({"SARA_GPU_DEVICES": "0,1"}, "1")
    assert e["SARA_GPU_DEVICES"] == "1"


def test_split_ids_and_take_option():
    assert cams.split_ids(["a", "b", "-r", "-t", "x"]) == (["a", "b"], ["-r", "-t", "x"])
    assert cams.split_ids(["--", "a"]) == ([], ["a"])
    assert cams.split_ids([]) == ([], [])
    extra = ["-r", "--layout", "night", "-l", "INFO"]
    assert cams.take_option(extra, "--layout")[0] == "night" and extra == ["-r", "-l", "INFO"]
    extra = ["--layout=work"]
    assert cams.take_option(extra, "--layout")[0] == "work" and extra == []
    assert cams.take_option(["-r"], "--layout") == (None, None)


def test_layouts(cfg, tmp_path, monkeypatch):
    defaults, env, cs = cfg
    monkeypatch.setattr(cams, "LAYOUTS", str(tmp_path / "layouts"))
    with pytest.raises(SystemExit):
        cams.layout_path("bad/name")
    assert cams.layout_path("work-1.v2").endswith("work-1.v2.json")
    with pytest.raises(SystemExit):
        cams.load_layout("missing")
    (tmp_path / "layouts").mkdir()
    (tmp_path / "layouts" / "night.json").write_text(json.dumps(
        {"saved": "2026-10-11T23:00:00", "cameras": {"a": {"geometry": "1,2,3,4", "zoom": "0,0,1,1"}, "zzz": {}}}))
    lay = cams.load_layout("night")
    assert cams.layout_names() == ["night"]
    assert cams.layout_flags(lay, cs[0]) == ["--geometry", "1,2,3,4", "--zoom", "0,0,1,1"]
    assert cams.layout_flags(lay, cs[1]) == []
    argv = cams.command(cs[0], defaults, ["-l", "DEBUG"], layout=lay)
    assert argv[-6:] == ["--geometry", "1,2,3,4", "--zoom", "0,0,1,1", "-l", "DEBUG"]


def test_layout_save_has_the_open_windows_write_their_places_first(cfg, tmp_path, monkeypatch, capsys):
    defaults, env, cs = cfg
    record = {cams.url_hash(cs[0].url): ("0,0,640,360", "0,0,1,1"), cams.url_hash(cs[1].url): ("9,9,90,90", None)}

    class Store:
        read = staticmethod(lambda h: record.get(h, (None, None)))

    def ask(entries, request):
        assert request == {"cmd": "window"} and list(entries) == [cs[0].id]         # the open one alone
        record[cams.url_hash(cs[0].url)] = ("0,1100,640,360", "0,0,1,1")
        return {}
    monkeypatch.setattr(cams, "LAYOUTS", str(tmp_path / "layouts"))
    monkeypatch.setattr(cams, "window_settings", Store)
    monkeypatch.setattr(cams, "read_pids", lambda: {cs[0].id: {"pid": 1, "mode": "window"}})
    monkeypatch.setattr(cams, "with_windows", lambda pids: pids)
    monkeypatch.setattr(cams, "alive", lambda pid: True)
    monkeypatch.setattr(cams, "_ask_windows", ask)
    cams.cmd_layout(defaults, env, cs, cams.Args(["save", "work"]))
    assert cams.load_layout("work")["cameras"] == {cs[0].id: {"geometry": "0,1100,640,360", "zoom": "0,0,1,1"}}


def test_window_title_and_export(cfg):
    defaults, env, cs = cfg
    assert cams.window_title(" Camera B ") == "Sara - Camera B" and cams.window_title("") == "Sara"
    assert cams.re_literal("a.b (1) [x]|y") == r"a\.b \(1\) \[x\]\|y" and cams.re_literal("front-desk 2") == "front-desk 2"
    lay = {"cameras": {"a": {"geometry": "300,760,391,220", "zoom": "0,0,1,1"}, "b": {"geometry": "0,0,10,10"},
                       "c": {}, "zzz": {"geometry": "1,1,1,1"}, "d": {"geometry": "junk"}}}
    sway = cams.export_rules(lay, "work", cs, "sway")
    assert ('for_window [title="^Sara - a$"] floating enable, border none, resize set 391 220, '
            'move absolute position 300 760') in sway
    assert 'for_window [title="^Sara - Camera B$"]' in sway and sway.count("for_window") == 2
    assert "zzz" not in sway and "junk" not in sway and sway.startswith("# Sara layout 'work'")
    kwin = cams.export_rules(lay, "work", cs, "kwin")
    assert ("[sara-a]\nDescription=Sara - a\ntitle=Sara - a\ntitlematch=1\nwmclass=sara.wayland\nwmclassmatch=1\n"
            "position=300,760\npositionrule=3\n"
            "size=391,220\nsizerule=3\nnoborder=true\nnoborderrule=2\n") in kwin
    hypr = cams.export_rules(lay, "work", cs, "hyprland")
    assert hypr.startswith("-- Sara layout")
    assert ('hl.window_rule({ match = { title = "^Sara - a$" }, float = true, border_size = 0, '
            'size = {391, 220}, move = {300, 760} })') in hypr
    hl = cams.export_rules(lay, "work", cs, "hyprlang")
    assert hl.startswith("# Sara layout") and hl.count("windowrule {") == 2
    assert ("windowrule {\n    name = sara-a\n    match:title = ^Sara - a$\n    float = yes\n    move = 300 200\n"
            "    size = 391 220\n    border_size = 0\n}\n").replace("move = 300 200", "move = 300 760") in hl
    with pytest.raises(SystemExit):
        cams.export_rules(lay, "work", cs, "gnome")


def test_uptime_and_restart_groups():
    assert cams.fmt_uptime(5) == "0:00:05" and cams.fmt_uptime(26 * 3600 + 61) == "1d 2:01:01"
    pids = {"a": {"pid": 1, "mode": "window", "layout": "work"}, "b": {"pid": 2, "mode": "headless+rec+stream"},
            "c": {"pid": 3, "mode": "window+rec"}, "e": {"pid": 4, "mode": "headless"}}
    assert cams.restart_groups(["a", "b", "c", "d", "e"], pids, None) == {
        (False, "work", False): ["a"], (True, None, False): ["b"], (False, None, False): ["c", "d"],
        (False, None, True): ["e"]}
    assert cams.restart_groups(["a", "b", "e"], pids, "night") == {
        (False, "night", False): ["a"], (True, None, False): ["b"], (False, None, True): ["e"]}
    a = cams.Args(["x"], ["-r"], "work")
    assert (a.ids, a.extra, a.layout, a.timeout, a.id) == (["x"], ["-r"], "work", None, None)
    assert cams.stop_timeout({"SARA_TIMEOUT": "10000000"}) == 25.0       # 2 x a stalled stream's deadline
    assert cams.stop_timeout({"SARA_TIMEOUT": "2000000"}) == 15.0
    assert cams.stop_timeout({"SARA_TIMEOUT": "x"}) == 25.0
    assert cams.stop_timeout({"SARA_TIMEOUT": "10000000"}, streaming=True) == 55.0   # plus a stream's connect
    a1, a2 = cams.control_address("x y"), cams.control_address("x y")
    assert a1 != a2 and " " not in os.path.basename(a1)      # unique per launch, a usable socket name


def test_url_hash_matches_the_view_key():
    from sara import saracore
    url = "rtsp://admin:pw@10.0.0.1:554/s"
    assert cams.url_hash(url) == saracore.settings_key(url) == hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def test_pids_file_compat(tmp_path, monkeypatch):
    p = tmp_path / ".sara-pids.json"
    monkeypatch.setattr(cams, "PIDS", str(p))
    assert cams.read_pids() == {}
    p.write_text(json.dumps({"old": 123, "new": {"pid": 5, "mode": "window", "gpu": "1"}}))
    d = cams.read_pids()
    assert d["old"] == {"pid": 123, "mode": "?"} and d["new"]["gpu"] == "1"
    cams.write_pids(d)
    assert json.loads(p.read_text())["old"]["pid"] == 123


def test_log_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(cams, "LOGDIR", str(tmp_path))
    (tmp_path / "x.log").write_text("a\n\nb\nc\nd\ne\nf\n")
    assert cams.log_tail("x", 3) == ["d", "e", "f"]
    assert cams.log_tail("missing") == []


def test_a_qt_platform_in_env_reaches_sara_py_as_saras_own(monkeypatch):
    """sara.py ignores a QT_QPA_PLATFORM the desktop exports on a Wayland session; one in cameras.ini [env] is the
    user's choice and is handed on as SARA_QT_PLATFORM."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "wayland")            # the desktop's
    monkeypatch.delenv("SARA_QT_PLATFORM", raising=False)
    assert "SARA_QT_PLATFORM" not in cams.child_env({})
    e = cams.child_env({"QT_QPA_PLATFORM": "wayland"})
    assert e["SARA_QT_PLATFORM"] == "wayland" and e["QT_QPA_PLATFORM"] == "wayland"
    assert cams.child_env({"QT_QPA_PLATFORM": "wayland", "SARA_QT_PLATFORM": "xcb"})["SARA_QT_PLATFORM"] == "xcb"


def test_windows_without_a_place_are_numbered_for_a_grid(cfg, tmp_path, monkeypatch):
    """Thirteen cameras started for the first time on Windows opened as one pile of 320x180 windows: sara
    start now gives every window that has no place its cell (--tile I/N); the others are not counted."""
    defaults, env, cs = cfg
    chosen = [c for c in cs if c.id in "abd"]

    class Store:
        def __init__(self, placed): self.placed = placed
        def read(self, h): return ("1,2,640,360", None) if h in self.placed else (None, "0,0,1,1")

    monkeypatch.setattr(cams, "window_settings", lambda: Store(set()))
    t = cams.tile_flags(chosen, {}, defaults, [], False, None)
    assert t == {"a": ["--tile", "1/3"], "b": ["--tile", "2/3"], "d": ["--tile", "3/3"]}
    assert cams.launch_argv(chosen[0], defaults, t["a"], "cameras.ini", "ctl")[-2:] == ["--tile", "1/3"]
    # a remembered place, a layout entry, a --geometry typed after start, a headless camera: no cell
    monkeypatch.setattr(cams, "window_settings", lambda: Store({cams.url_hash(chosen[1].url)}))
    assert cams.tile_flags(chosen, {}, defaults, [], False, None) == {"a": ["--tile", "1/2"], "d": ["--tile", "2/2"]}
    lay = {"cameras": {"a": {"geometry": "0,0,640,360"}}}
    assert cams.tile_flags(chosen, {}, defaults, [], False, lay) == {"d": ["--tile", "1/1"]}
    assert cams.tile_flags(chosen, {}, defaults, ["--geometry=-10,0,640,360"], False, None) == {}
    assert cams.tile_flags(chosen, {}, defaults, [], True, None) == {}                  # sara record
    # a camera that is already running is not started, so it takes no cell
    monkeypatch.setattr(cams, "window_settings", lambda: Store(set()))
    monkeypatch.setattr(cams, "alive", lambda pid: pid == 4242)
    assert cams.tile_flags(chosen, {"a": {"pid": 4242}}, defaults, [], False, None) == {"b": ["--tile", "1/2"], "d": ["--tile", "2/2"]}
    # without PySide6 for the launcher there is no store to ask: every window is numbered, and one that
    # has a place ignores its number
    monkeypatch.setattr(cams, "window_settings", lambda: None)
    assert len(cams.tile_flags(chosen, {}, defaults, [], False, None)) == 3


def test_a_camera_that_a_signal_ended_is_put_in_words():
    """A process ended by a signal wrote nothing into its log: `exited with code -4` was all a user saw
    of a numpy that the CPU could not run."""
    import signal
    assert cams.how_it_ended(0) == "exited with code 0" and cams.how_it_ended(1) == "exited with code 1"
    assert cams.how_it_ended(-signal.SIGTERM) == "was ended by SIGTERM"
    for code in (-signal.SIGILL, cams.ILLEGAL_INSTRUCTION):
        said = cams.how_it_ended(code)
        assert "illegal instruction" in said and "built for a newer CPU" in said and "sara doctor" in said, said
    assert cams.how_it_ended(-signal.SIGILL).startswith("was ended by SIGILL (")
    assert cams.how_it_ended(-250) == "was ended by signal 250"


def test_commands_that_need_qt_say_so_on_a_cpu_that_cannot_run_it(monkeypatch, capsys):
    """`sara record` on a CPU without SSE4.2 with the pinned PySide6: the launcher itself was ended by an
    illegal instruction when it read the window places, and printed nothing."""
    from sara import util
    monkeypatch.setattr(util, "cpu_message", lambda wheels=None: "this CPU has no SSE4.2, and PySide6 6.12.0 is built for it")
    for cmd in ("start", "record", "run", "restart", "layout"):
        with pytest.raises(SystemExit) as e:
            cams.main([cmd])
        assert str(e.value) == "sara: this CPU has no SSE4.2, and PySide6 6.12.0 is built for it"
    assert cams.main(["-h"]) == 0 and "sara start" in capsys.readouterr().out      # what needs no Qt still answers


def test_a_mac_starts_cameras_that_answer_for_themselves():
    """macOS 15 and later take the local network from a camera when the Terminal it was started in quits:
    the launcher starts cameras through macself.py there, as the Python.app whose signature macOS can match to
    the user's "allow", and SARA_MAC_SELF=0 keeps the old way."""
    run = ["/v/python", "-u", "/n/sara.py", "--camera", "yard"]
    copy = lambda python: ("/c/Python.app/Contents/MacOS/Python", None)
    asis = lambda python: ("", None)
    never = lambda python: (_ for _ in ()).throw(AssertionError("not to be asked"))
    assert cams.answering_for_itself(run, {}, macos=0, app=never) == (run, None)            # not a Mac
    assert cams.answering_for_itself(run, {}, macos=14, app=never) == (run, None)           # no such rule before 15
    for macos in (15, 27):
        out, why = cams.answering_for_itself(run, {}, macos=macos, app=copy)
        assert why is None and out[0] == run[0] and os.path.basename(out[1]) == "macself.py" and os.path.isfile(out[1])
        assert out[2:] == ["--venv", "/v/python", "/c/Python.app/Contents/MacOS/Python", "-u", "/n/sara.py", "--camera", "yard"]
    out, why = cams.answering_for_itself(run, {}, macos=27, app=asis)                       # a Python.app signed as itself
    assert why is None and out[2:] == run and os.path.basename(out[1]) == "macself.py"
    # no Python.app that macOS could match: answering for itself, the camera would never get a picture
    assert cams.answering_for_itself(run, {}, macos=27, app=lambda python: (None, "not a framework build")) == \
        (run, "not a framework build")
    for no in ("0", "no", "off", "False", " 0 "):
        assert cams.answering_for_itself(run, {"SARA_MAC_SELF": no}, macos=27, app=never) == (run, None)
    assert cams.answering_for_itself(run, {"SARA_MAC_SELF": "1"}, macos=27, app=copy)[0] != run
    assert (cams.mac_version("15.8.3"), cams.mac_version("27.0"), cams.mac_version(""), cams.mac_version("x.1")) == (15, 27, 0, 0)
    if sys.platform != "darwin":
        assert cams.mac_version() == 0 and cams.answering_for_itself(run, {}) == (run, None)
    assert "sara.py" in " ".join(cams.answering_for_itself(run, {}, macos=27, app=copy)[0])    # `alive` knows a camera by that


class _Mac:
    """A Python with a Python.app, and a codesign, for mac_python_app: what was run, what is signed how."""
    def __init__(self, tmp_path, signed="INS@1wxSBi", framework=True, sign_ok=True, exe=None):
        import plistlib
        self.base = tmp_path / "Python.framework" / "Versions" / "3.12"
        self.python = str(tmp_path / "venv" / "bin" / "python")
        self.exe = exe or self.python
        self.app = self.base / "Resources" / "Python.app"
        self.signed = {}
        self.sign_ok = sign_ok
        self.ran = []
        if framework:
            (self.app / "Contents" / "MacOS").mkdir(parents=True)
            (self.app / "Contents" / "MacOS" / "Python").write_bytes(b"binary")
            with open(self.app / "Contents" / "Info.plist", "wb") as f:
                plistlib.dump({"CFBundleIdentifier": "org.python.python", "CFBundleExecutable": "Python"}, f)
            self.signed[str(self.app)] = signed

    def run(self, argv, **kw):
        import types
        self.ran.append(argv[:5])
        if argv[0] == self.python:
            return types.SimpleNamespace(returncode=0, stdout=f"{self.exe}\n{self.base}\nPython\n", stderr="")
        if argv[:2] == ["codesign", "-dv"]:
            ident = self.signed.get(argv[2])
            if ident is None:
                return types.SimpleNamespace(returncode=1, stdout="", stderr=f"{argv[2]}: code object is not signed at all\n")
            return types.SimpleNamespace(returncode=0, stdout="", stderr=f"Executable={argv[2]}\nIdentifier={ident}\nSignature=adhoc\n")
        if argv[:4] == ["codesign", "--force", "--sign", "-"]:
            if not self.sign_ok:
                return types.SimpleNamespace(returncode=1, stdout="", stderr="error: The specified item could not be found in the keychain.\n")
            assert argv[4] == "--identifier"
            self.signed[argv[6]] = argv[5]
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(argv)


def test_a_mac_python_app_macos_cannot_match_is_copied_and_signed_as_itself(tmp_path):
    """MacPorts' Python.app carries the linker's signature under the name of the installer's temporary file:
    macOS lists Python as allowed and refuses the process (MacBook Pro M6, 2026-12-01).  The launcher keeps a
    copy signed under the bundle's own identifier and makes it again when the original changes."""
    mac, cache = _Mac(tmp_path), str(tmp_path / "cache")
    binary, why = cams.mac_python_app(mac.python, cache, mac.run)
    assert why is None and binary.startswith(cache) and binary.endswith(os.path.join("Python.app", "Contents", "MacOS", "Python"))
    assert open(binary, "rb").read() == b"binary"
    copy = os.path.dirname(os.path.dirname(os.path.dirname(binary)))
    assert mac.signed[copy] == "org.python.python" and mac.signed[str(mac.app)] == "INS@1wxSBi"     # the original is left alone
    signs = lambda: sum(a[:2] == ["codesign", "--force"] for a in mac.ran)
    assert signs() == 1
    assert cams.mac_python_app(mac.python, cache, mac.run) == (binary, None) and signs() == 1         # kept
    (mac.app / "Contents" / "MacOS" / "Python").write_bytes(b"a newer binary")                        # Python was upgraded
    assert cams.mac_python_app(mac.python, cache, mac.run) == (binary, None) and signs() == 2
    assert open(binary, "rb").read() == b"a newer binary"
    del mac.signed[copy]                                                                              # a copy that lost its signature
    assert cams.mac_python_app(mac.python, cache, mac.run) == (binary, None) and signs() == 3


def test_a_mac_python_app_that_fits_is_used_as_it_is_and_one_that_cannot_be_made_is_said(tmp_path):
    mac = _Mac(tmp_path, signed="org.python.python")                    # python.org's
    assert cams.mac_python_app(mac.python, str(tmp_path / "cache"), mac.run) == ("", None)
    assert not os.path.exists(tmp_path / "cache")
    mac = _Mac(tmp_path / "intel", signed=None)                         # not signed at all (MacPorts on an Intel Mac)
    binary, why = cams.mac_python_app(mac.python, str(tmp_path / "cache2"), mac.run)
    assert why is None and os.path.isfile(binary)
    mac = _Mac(tmp_path / "plain", framework=False)                     # no Python.app: nothing macOS could ask about
    binary, why = cams.mac_python_app(mac.python, str(tmp_path / "cache3"), mac.run)
    assert binary is None and "no Python.app" in why
    mac = _Mac(tmp_path / "nosign", sign_ok=False)
    binary, why = cams.mac_python_app(mac.python, str(tmp_path / "cache4"), mac.run)
    assert binary is None and "codesign did not sign" in why and "keychain" in why
    mac = _Mac(tmp_path / "wrapper", exe="/opt/local/bin/python3.12")   # [defaults] python = a script that starts Python
    binary, why = cams.mac_python_app(mac.python, str(tmp_path / "cache5"), mac.run)
    assert binary is None and "not the interpreter itself" in why


# ---------------------------------------------------------------- sara look

def sara(monkeypatch, listed):
    """`sara CMD WORDS...` of the launcher against these cameras (no cameras.ini): its exit code."""
    monkeypatch.setattr(cams, "load", lambda config, quiet=False: ({}, {}, listed))
    return lambda cmd, *words: cams.api_command(cmd, list(words), "cameras.ini")


def test_look_s_options_become_a_request():
    from sara import api
    now = 1_797_000_000.0
    look = lambda *w: cams.look_request(api.parse_cli("look", list(w), now)[0])       # noqa: E731
    assert look() == {"cmd": "look", "width": 1280}
    assert look("--at", "-10s", "--zoom", "0.5,0.5,0.25,0.25", "--width=640") == {
        "cmd": "look", "at": now - 10, "zoom": "0.5,0.5,0.25,0.25", "width": 640}
    assert look("--from", "-2m", "--to", "-1m", "--tiles", "9") == {"cmd": "look", "from": now - 120, "to": now - 60,
                                                                   "tiles": 9, "width": 1280}
    assert look("--from", "-2m")["tiles"] == 6
    assert look("--at", "now") == {"cmd": "look", "width": 1280}                     # the newest picture: nothing to say


def test_look_s_line_for_a_camera():
    still = {"ok": True, "path": "/run/x/gate.jpg", "bytes": 53648, "width": 1280, "height": 720, "age_seconds": 0.1,
             "stills": [{"t": 1.0, "time": "2026-12-12 02:13:20.4"}], "notes": []}
    assert cams.look_line("gate", 6, still, True) == "gate    02:13:20.4  1280x720  52 kB  /run/x/gate.jpg"
    old = cams.look_line("gate", 4, dict(still, age_seconds=41.3), True)
    assert old.splitlines()[1] == "      ! its newest picture is 41 s old: the camera is not sending"
    assert "\n" not in cams.look_line("gate", 4, dict(still, age_seconds=41.3), False)   # a moment asked for is as old as it is
    sheet = dict(still, stills=[{"time": "2026-12-12 02:13:15.0"}, {"time": "2026-12-12 02:13:30.1"}],
                 notes=["memory begins at 02:13:15.0: the sheet begins there, not at 02:13:00.0"])
    lines = cams.look_line("gate", 4, sheet, False).splitlines()
    assert lines[0].startswith("gate  2 stills 02:13:15.0 to 02:13:30.1  1280x720") and lines[1].startswith("      ! memory begins")
    no = {"ok": False, "camera": "gate", "error": "no_pictures", "message": "no picture yet.", "hint": None}
    assert cams.look_line("gate", 4, no, True) == "gate  no_pictures: no picture yet."


def runtime_here(tmp_path, monkeypatch):
    """The launcher's folder for the session (control sockets, stills) in this test's own: XDG_RUNTIME_DIR, and on
    Windows, which has none, the temporary folder it uses instead -> where runtime_dir() now is."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    folder = tmp_path / ("sara-" + re.sub(r"\W", "_", os.environ.get("USERNAME", "user")) if os.name == "nt" else "sara")
    assert cams.runtime_dir() == str(folder)
    return folder


def test_look_asks_every_running_camera_or_the_ones_named(tmp_path, monkeypatch, capsys):
    asked = {}

    def control(address, request, timeout=3.0):
        if request["cmd"] == "status":                      # what memory holds, whether it records: not said
            return None if address == "sock-c" else {"ok": True}
        asked[address] = (request, timeout)
        if address == "sock-c":
            return None                                     # a camera that does not answer
        open(request["path"], "wb").write(b"jpeg")
        return {"ok": True, "path": request["path"], "bytes": 4, "width": 640, "height": 360, "age_seconds": 0.0,
                "notes": [], "stills": [{"t": 1.0, "time": "2026-12-12 02:13:20.4"}]}

    pids = {"a": {"pid": 11, "control": "sock-a"}, "b": {"pid": 12, "control": "sock-b"},
            "c": {"pid": 13, "control": "sock-c"}, "gone": {"pid": 14, "control": "sock-d"}}
    monkeypatch.setattr(cams, "read_pids", lambda: pids)
    monkeypatch.setattr(cams, "alive", lambda pid: pid != 14)
    monkeypatch.setattr(cams, "control", control)
    folder = runtime_here(tmp_path, monkeypatch) / "look"
    listed = [cams.Camera(i, {"url": "rtsp://x/1"}) for i in ("a", "b", "c", "gone", "never")]
    look = lambda *words: sara(monkeypatch, listed)("look", *words)      # noqa: E731

    assert look("a", "b", "--width", "640") == 0
    out = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in out] == ["a", "b"] and set(asked) == {"sock-a", "sock-b"}
    req, timeout = asked["sock-a"]
    assert req["cmd"] == "look" and req["width"] == 640 and timeout == cams.LOOK_ANSWER_S
    assert os.path.dirname(req["path"]) == str(folder) and os.path.basename(req["path"]).startswith("a-")
    assert sorted(os.listdir(folder)) == sorted(os.path.basename(asked[s][0]["path"]) for s in ("sock-a", "sock-b"))
    if os.name != "nt":
        assert os.stat(folder).st_mode & 0o777 == 0o700     # stills are this user's own

    asked.clear()
    assert look() == 1                                      # every running camera; one does not answer
    out = capsys.readouterr().out
    assert set(asked) == {"sock-a", "sock-b", "sock-c"} and "c  timeout: c did not answer in 60 s." in out

    assert look("a", "-o", str(tmp_path / "one.jpg"), "--json") == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply["camera"] == "a" and reply["ok"] and reply["path"] == str(tmp_path / "one.jpg")
    assert look("a", "--dir", str(tmp_path / "there")) == 0 and len(os.listdir(tmp_path / "there")) == 1
    capsys.readouterr()

    # a named camera that does not run, a still of now: the launcher connects to it itself (camsource.still; here
    # a camera that refuses), one asked for a moment gets what it got before
    from sara import camsource
    from sara.recent import LookError
    connected = []

    def still(cid, url, ffmpeg="", **kw):
        connected.append((cid, url))
        raise LookError(f"{cid} refuses the connection", "failed")

    monkeypatch.setattr(camsource, "still", still)
    for words, code, exit_ in ((("gone",), "failed", 1), (("never",), "failed", 1),
                               (("gone", "--at", "-1m"), "not_running", 1), (("never", "--from", "-1m"), "not_running", 1),
                               (("nobody",), "unknown_camera", 2), (("a", "b", "-o", "x.jpg"), "bad_parameter", 2)):
        assert look(*words, "--json") == exit_
        assert json.loads(capsys.readouterr().out)["error"] == code, words
    assert connected == [("gone", "rtsp://x/1"), ("never", "rtsp://x/1")]
    monkeypatch.setattr(cams, "alive", lambda pid: False)
    assert look() == 1 and "no camera is running" in capsys.readouterr().out
    assert len(connected) == 2                              # without ids: the running cameras alone, none here


def test_a_camera_of_an_older_sara_is_told_to_be_restarted(tmp_path, monkeypatch, capsys):
    runtime_here(tmp_path, monkeypatch)                     # `look` makes its folder for stills before it asks
    monkeypatch.setattr(cams, "read_pids", lambda: {"a": {"pid": 11, "control": "s"}})
    monkeypatch.setattr(cams, "alive", lambda pid: True)
    monkeypatch.setattr(cams, "control", lambda *a, **k: {"ok": False, "error": "unknown command 'look'"})
    assert sara(monkeypatch, [cams.Camera("a", {"url": "rtsp://x/1"})])("look", "a", "--json") == 1
    r = json.loads(capsys.readouterr().out)
    assert r["error"] == "not_running" and "restart" in r["message"]
    monkeypatch.setattr(cams, "control", lambda *a, **k: {"ok": False, "error": "it went wrong"})   # its words alone
    assert sara(monkeypatch, [cams.Camera("a", {"url": "rtsp://x/1"})])("look", "a", "--json") == 1
    r = json.loads(capsys.readouterr().out)
    assert (r["error"], r["message"]) == ("failed", "it went wrong")


def test_old_stills_leave_the_launcher_s_folder(tmp_path, monkeypatch):
    expected = str(runtime_here(tmp_path, monkeypatch) / "look")
    folder = cams.look_dir()
    assert folder == expected
    old, new, other = (os.path.join(folder, n) for n in ("a-1.jpg", "a-2.jpg", "notes.txt"))
    for p in (old, new, other):
        open(p, "w").close()
    for p in (old, other):
        os.utime(p, (time.time() - cams.LOOK_KEPT_S - 60,) * 2)
    assert cams.look_dir() == folder and sorted(os.listdir(folder)) == ["a-2.jpg", "notes.txt"]
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "not" / "there"))     # another user's, kept by su: not used
    assert cams.look_dir().startswith(tempfile.gettempdir())


# ---------------------------------------------------------------- sara events, sara samples

def test_events_s_options():
    from sara import api
    now = 1_797_000_000.0
    o, _ = api.parse_cli("events", [], now)
    assert (o["from"], o["to"], o["kind"], o["follow"], o["wait"], o["json"]) == (now - 3600, None, None, False, None,
                                                                                  False)
    o, _ = api.parse_cli("events", ["--from", "-10m", "--to", "-5m", "--kind", "motion,lost", "--json"], now)
    assert (o["from"], o["to"], o["kind"], o["json"]) == (now - 600, now - 300, ["motion", "lost"], True)
    assert api.parse_cli("events", ["--wait", "30", "--json"], now)[0]["wait"] == 30.0
    assert api.parse_cli("events", ["--follow"], now)[0]["follow"]
    for bad, word in ((["--kind", "Fox"], "some of motion,sound,lost"), (["--from", "-1m", "--to", "-2m"], "comes before"),
                      (["--follow", "--wait", "5"], "not both"), (["--wait", "soon"], "number from 1"),
                      (["--wait", "0"], "number from 1"), (["--wait"], "needs a value"), (["--from", "noon"], "not a moment"),
                      (["--all"], "does not know")):
        assert word in api.parse_cli("events", bad, now)[1]["message"], bad
    # the reply says how the two were read; a time of day that is still to come was yesterday's, and it says so
    from datetime import datetime
    at = datetime(2026, 12, 12, 18, 3, 29).timestamp()
    said = api.parse_cli("events", ["gate", "--from", "17:40", "--to", "18:05"], at)[1]["message"]
    assert "2026-12-12 17:40:00.0 and 2026-12-11 18:05:00.0" in said and "yesterday's" in said
    for args in (["--from", "-1m", "--to", "-2m"], ["--from", "18:00", "--to", "17:00"]):
        said = api.parse_cli("events", ["gate"] + args, at)[1]["message"]
        assert "They were read as 2026-12-12" in said and "yesterday" not in said
    assert api.parse_cli("events", ["gate", "--from", "17:40", "--to", "18:04"], at)[1] is None     # within a minute: now


def test_events_s_line_for_each_kind_of_record():
    from sara.activity import stamp
    from sara.api import moment
    t = 1_797_000_000.0
    today = stamp(t)[:10]
    motion = {"kind": "motion", "state": "end", "t": t + 9.4, "time": stamp(t + 9.4), "from": moment(t),
              "to": moment(t + 9.4), "seconds": 9.4, "more": False, "notes": [], "peak_ratio": 8.2, "pictures": 61,
              "bytes": 140000, "base_bytes": 131}
    line = cams.event_line("gate", 5, motion, today)
    assert line == f"gate   {stamp(t)[11:]}  motion 9.4 s, found by sizes, sizes up to 8.2 times the usual 131 bytes"
    pictures = dict(motion, found_by="pictures", peak_ratio=None, pictures=0, region="0.25,0.4444,0.375,0.2222")
    assert cams.event_line("gate", 4, pictures, today).endswith("motion 9.4 s, found by pictures, region "
                                                                "0.25,0.4444,0.375,0.2222")
    assert cams.event_line("gate", 4, dict(motion, more=True), today).endswith(", goes on (cut at its longest)")
    assert cams.event_line("gate", 4, dict(motion, notes=["Sara stopped"]), today).endswith(" (Sara stopped)")
    assert stamp(t)[:10] in cams.event_line("gate", 4, motion, "2027-01-01")          # another day: with its date
    sound = {"kind": "sound", "state": "end", "t": t + 2, "from": moment(t), "seconds": 2.0, "peak_dbfs": -12.0,
             "base_dbfs": -52.4}
    assert cams.event_line("gate", 4, sound, today).endswith("sound 2.0 s, up to -12.0 dBFS (usual -52.4)")
    assert cams.event_line("gate", 4, {"kind": "motion", "state": "begin", "t": t, "time": stamp(t)}, today).endswith(
        "motion begins")
    assert cams.event_line("gate", 4, {"kind": "lost", "t": t, "time": stamp(t), "reason": "the stream ended"},
                           today).endswith("lost: the stream ended")
    assert cams.event_line("gate", 4, {"kind": "back", "t": t, "time": stamp(t), "seconds": 58.0}, today).endswith(
        "back after 58 s")


def test_a_camera_s_event_folder_comes_from_what_it_runs_with(tmp_path, monkeypatch):
    monkeypatch.setattr(cams, "DATA", str(tmp_path))       # where cameras run
    cam = lambda opts, name="Front door": cams.Camera("gate", {"url": "rtsp://x/1", "name": name, "opts": opts})  # noqa: E731
    assert cams.events_folder(cam(""), {}) is None                                  # no --events, no files
    assert cams.events_folder(cam("--events"), {}) == os.path.join(str(tmp_path), ".", "events", "Front_door")
    here = lambda *p: os.path.join(str(tmp_path), *p)      # noqa: E731  (Windows: /data is on the drive of DATA)
    assert cams.events_folder(cam("--events --output-dir /data/cams"), {}) == here("/data/cams", "events", "Front_door")
    assert cams.events_folder(cam("--events-dir=/data/ev"), {}) == here("/data/ev", "Front_door")
    assert cams.events_folder(cam(""), {"opts": "--events-dir /data/ev"}) == here("/data/ev", "Front_door")  # [defaults]
    st = {"ok": True, "activity": {"dir": "/run/it/says"}}
    assert cams.events_folder(cam(""), {}, st) == "/run/it/says"
    os.makedirs(tmp_path / "events" / "Front_door")                                 # an earlier `sara start gate --events`
    assert cams.events_folder(cam(""), {}) == os.path.join(str(tmp_path), "events", "Front_door")


def events_setup(tmp_path, monkeypatch):
    """Two cameras: gate wrote event files and is not running, yard runs without --events."""
    from sara import activity
    from test_activity import fresh, still_scene, moving
    monkeypatch.setattr(cams, "DATA", str(tmp_path))
    folder = tmp_path / "events" / "gate"
    gate = fresh(str(folder))
    t = moving(gate, still_scene(gate, 60), 2.0)
    still_scene(gate, 10, start=t)
    gate.close()                                            # (it was stopped: the minute it counted is written)
    yard = fresh()
    yard.lost("unreachable: 192.0.2.7:554 does not answer", t + 30)

    def control(address, request, timeout=3.0):
        if request["cmd"] == "status":
            return {"ok": True, "activity": yard.summary()}
        return activity.answer(yard, request)

    monkeypatch.setattr(cams, "read_pids", lambda: {"yard": {"pid": 12, "control": "sock-y"}})
    monkeypatch.setattr(cams, "alive", lambda pid: pid == 12)
    monkeypatch.setattr(cams, "control", control)
    listed = [cams.Camera(i, {"url": "rtsp://x/1"}) for i in ("gate", "yard", "porch")]
    return listed, folder


def test_events_come_from_the_files_and_from_a_running_camera_s_memory(tmp_path, monkeypatch, capsys):
    from test_activity import T0
    listed, folder = events_setup(tmp_path, monkeypatch)
    ev = lambda *words: sara(monkeypatch, listed)("events", *words)                   # noqa: E731
    assert ev("--from", str(T0), "--json") == 0
    out = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [(r["camera"], r["source"], [(e["kind"], e.get("state")) for e in r["events"]]) for r in out] == [
        ("gate", "files", [("motion", "end")]), ("yard", "memory", [("lost", None)])]
    assert ev("gate", "--from", str(T0), "--kind", "lost") == 0 and capsys.readouterr().out == ""
    assert ev("porch", "--from", str(T0)) == 1
    assert "porch  not_recorded: porch is not running and writes no event files" in capsys.readouterr().out
    assert ev("yard", "--follow", "--json") == 1
    r = json.loads(capsys.readouterr().out)
    assert r["error"] == "not_recorded" and "yard writes no event files" in r["message"] and r["camera"] == "yard"
    assert ev("nobody") == 2 and "unknown_camera" in capsys.readouterr().out


def test_a_camera_whose_event_folder_refused_is_not_followed(tmp_path, monkeypatch, capsys):
    """Seen on Windows (util.own_dirs): the folder was there and took no file; the camera named it all the same,
    and a client that followed its events waited for ever."""
    from sara import activity
    from test_activity import T0, fresh, still_scene
    monkeypatch.setattr(cams, "DATA", str(tmp_path))
    yard = fresh(str(tmp_path / "events" / "yard"))        # started with --events on its line: the folder is made

    def refused(path, data):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(activity, "append_line", refused)
    still_scene(yard, 61)
    yard.video(150, False, T0 + 70)                         # the first minute is done: its write fails
    monkeypatch.setattr(cams, "read_pids", lambda: {"yard": {"pid": 12, "control": "sock-y"}})
    monkeypatch.setattr(cams, "alive", lambda pid: pid == 12)
    monkeypatch.setattr(cams, "control", lambda address, request, timeout=3.0: (
        {"ok": True, "activity": yard.summary()} if request["cmd"] == "status" else activity.answer(yard, request)))
    listed = [cams.Camera("yard", {"url": "rtsp://x/1"})]
    assert sara(monkeypatch, listed)("events", "yard", "--follow", "--json") == 1
    r = json.loads(capsys.readouterr().out)
    assert r["error"] == "not_recorded" and "yard writes no event files" in r["message"]
    assert sara(monkeypatch, listed)("cameras", "--json") == 0
    assert json.loads(capsys.readouterr().out)["events_on_disk"] is False


def test_wait_prints_the_first_new_record_and_follow_every_one(tmp_path, monkeypatch, capsys):
    from sara import activity
    from test_activity import T0
    folder = str(tmp_path)
    path = os.path.join(folder, f"{activity.day_of(time.time())}.events.jsonl")
    with open(path, "w") as f:
        f.write(json.dumps({"kind": "lost", "t": T0, "reason": "old"}) + "\n")      # before: not new
    shown, naps = [], []

    def nap(s):                                             # the camera writes while the follower sleeps
        naps.append(s)
        with open(path, "a") as f:
            if len(naps) == 1:
                f.write(json.dumps({"kind": "sound", "state": "begin", "t": T0 + 1}) + "\n")
                f.write('{"kind": "motion", "sta')                                 # half a line
            elif len(naps) == 2:
                f.write('te": "begin", "t": 5}\n')
    rc = cams.tail_events({"gate": folder}, ["motion"], 10.0, lambda cid, r: shown.append((cid, r)), sleep=nap)
    assert rc == 0 and shown == [("gate", {"kind": "motion", "state": "begin", "t": 5})] and len(naps) == 2
    t = [0.0]
    clock = lambda: time.time() + t[0]                      # noqa: E731
    rc = cams.tail_events({"gate": folder}, None, 2.0, lambda cid, r: shown.append(r), clock=clock,
                          sleep=lambda s: t.__setitem__(0, t[0] + s))
    assert rc == 1                                          # nothing new in 2 s


def test_a_follow_of_every_camera_takes_in_one_that_comes_later(tmp_path):
    """Diane followed the cameras she had found at her start; a camera added to cameras.ini after it was watched by
    nobody, and nothing said so (2026-12-29).  Its records since the last look are new, older ones are not."""
    from sara import activity
    gate, pond = str(tmp_path / "gate"), str(tmp_path / "pond")
    os.makedirs(gate), os.makedirs(pond)
    t, asked, shown = [time.time()], [], []
    t0 = t[0]

    def joined():
        asked.append(t[0])
        return {"pond": pond} if len(asked) == 1 else {}

    def nap(s):
        t[0] += s
        if not shown and not os.listdir(pond) and t[0] - t0 > 5:            # an old event, and one of now
            with open(os.path.join(pond, f"{activity.day_of(t0)}.{activity.EVENTS}"), "w") as f:
                f.write(json.dumps({"kind": "motion", "state": "end", "t": t0 - 90, "to": {"t": t0 - 80}}) + "\n")
                f.write(json.dumps({"kind": "motion", "state": "begin", "t": t0 + 5}) + "\n")
    rc = cams.tail_events({"gate": gate}, ["motion"], 60.0, lambda cid, r: shown.append((cid, r["t"])),
                          clock=lambda: t[0], sleep=nap, joined=joined)
    assert rc == 0 and shown == [("pond", t0 + 5)] and len(asked) == 1
    assert cams.EVENTS_JOIN_S <= asked[0] - t0 < cams.EVENTS_JOIN_S + 1


def test_sara_events_follow_reads_cameras_ini_again(tmp_path, monkeypatch, capsys):
    from sara import activity
    ini = tmp_path / "cameras.ini"
    one = f"[{{}}]\nurl = rtsp://192.0.2.1/x\nopts = --events --events-dir {tmp_path}\n"
    ini.write_text(one.format("gate"))
    os.makedirs(tmp_path / "gate")
    day = f"{activity.day_of(time.time())}.{activity.EVENTS}"
    (tmp_path / "gate" / day).write_text("")
    monkeypatch.setattr(cams, "_running", lambda: {})
    monkeypatch.setattr(cams, "EVENTS_JOIN_S", 0.0)
    naps = []

    def nap(s):
        naps.append(s)
        if len(naps) == 1:
            ini.write_text("[gate\n")                                       # being edited: no end of the follow
        elif len(naps) == 2:
            ini.write_text(one.format("gate") + one.format("pond"))
            os.makedirs(tmp_path / "pond")
            (tmp_path / "pond" / day).write_text(json.dumps(
                {"kind": "motion", "state": "begin", "t": time.time(), "time": "2026-12-29 23:01:40.0"}) + "\n")
        assert len(naps) < 9
    monkeypatch.setattr(cams.time, "sleep", nap)
    assert cams.api_command("events", ["--wait", "30", "--json"], str(ini)) == 0
    assert json.loads(capsys.readouterr().out)["camera"] == "pond"


def test_samples_one_line_a_second(tmp_path, monkeypatch, capsys):
    from test_activity import T0
    listed, folder = events_setup(tmp_path, monkeypatch)
    sm = lambda *words: sara(monkeypatch, listed)("samples", *words)                  # noqa: E731
    assert sm("gate", "--from", str(T0 + 59), "--to", str(T0 + 61)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("gate  ") and lines[0].endswith("3 s") and len(lines) == 5
    assert [line.split()[1] for line in lines[2:]] == ["10", "10", "10"]
    assert sm("gate", "--from", str(T0 + 60), "--to", str(T0 + 60), "--json") == 0
    r = json.loads(capsys.readouterr().out)
    row, = r["samples"]
    assert (r["camera"], r["source"], row["t"], row["pictures"], row["other_bytes"], row["key_bytes"],
            row["sound_dbfs"]) == ("gate", "files", T0 + 60, 10, 30000, 0, None)
    assert sm("yard", "--from", str(T0)) == 0                       # running, no files: from its memory
    capsys.readouterr()
    for words, word in ((("gate", "yard", "--from", "-1m"), "one camera id"), (("porch",), "no sample files"),
                        (("gate", "--x"), "does not know")):
        assert sm(*words) in (1, 2)
        assert word in capsys.readouterr().out, words


def test_a_search_puts_what_the_camera_knows_so_far_into_the_begin_record_of_an_event_that_goes_on():
    """activity.Activity.going_on, as the camera's answer carries it; the records of the files stay as written."""
    def moment(t):
        return {"t": t, "time": "x"}
    begin = {"kind": "motion", "state": "begin", "t": 100.0, "from": moment(100.0), "found_by": "sizes", "region": None}
    done = {"kind": "motion", "state": "end", "t": 90.0, "from": moment(80.0), "to": moment(90.0), "region": None}
    sound = {"kind": "sound", "state": "begin", "t": 101.0, "from": moment(101.0)}
    note = {"kind": "plate", "t": 100.0, "from": moment(100.0), "to": moment(100.0)}
    reply = {"ok": True, "camera": "gate", "events": [done, note, begin, sound]}
    so_far = {"to": moment(106.0), "seconds": 6.0, "found_by": "both", "region": "0.5,0.2,0.2,0.3",
              "region_at": moment(105.0), "peak_ratio": 400.0, "key_pictures": 1}
    going_on = [{"kind": "motion", "from": moment(100.0), "so_far": so_far}]
    got = cams._so_far(reply, going_on)
    assert got["events"] == [done, note, dict(begin, so_far=so_far), sound] and "so_far" not in begin
    assert cams._so_far(reply, None) is reply and cams._so_far(reply, []) is reply, "a camera of an older Sara"
    assert cams._so_far(reply, [{"kind": "motion", "from": moment(80.0), "so_far": so_far}])["events"] == reply["events"]
    assert cams._so_far(reply, ["x", {"kind": "motion"}, {"kind": "motion", "from": None, "so_far": 3}]) is reply
    counted = {"ok": True, "camera": "gate", "counts": {"motion": 2}}
    assert cams._so_far(counted, going_on) is counted

