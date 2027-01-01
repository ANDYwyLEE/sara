"""sara.cams - the `sara` command (`pip install -e .` makes it; ./sara and sara.bat in the checkout run it too).

The launcher is driven by cameras.ini, which holds the camera URLs *with* their passwords and is
listed in .gitignore, so credentials never reach the repository.  cameras.example.ini is the
committed template.  `sara -h` prints the commands.
"""
import os
import re
import sys
import json
import secrets
import socket
import tempfile
import threading
import contextlib
import hashlib
import time
import shlex
import signal
import stat
import shutil
import subprocess
import configparser
import errno

PKG = os.path.dirname(os.path.abspath(__file__))         # the code: src/sara in the checkout
SRC = os.path.dirname(PKG)                               # on a camera's PYTHONPATH: `-m sara.camera` finds it
HERE = os.path.dirname(SRC)                              # the checkout: the code, its venv, ./sara
from . import places                                     # noqa: E402  (where the user's files are: places.py)
_AT = places.standard()
INI = _AT["config"]                                      # ~/.config/sara/cameras.ini (sara paths)
EXAMPLE = os.path.join(HERE, "cameras.example.ini")
DATA = _AT["data"]                                       # where cameras run: events/, relative paths in their options
PIDS = _AT["pids"]
PIDS_LOCK = os.path.splitext(PIDS)[0] + ".lock"
OLD_PIDS = os.path.join(HERE, ".nova-pids.json")         # the record under the name before 2.0
NOTES = True            # False in a command whose standard error a program reads (the API's): no notes there


def adopt_old_pids():
    """Cameras started before the upgrade (by `nova start`) stay known: their record takes its new name."""
    if os.path.exists(OLD_PIDS) and not os.path.exists(PIDS):
        try:
            os.replace(OLD_PIDS, PIDS)
        except OSError:
            pass
LOGDIR = _AT["logs"]
LAYOUTS = _AT["layouts"]
WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
RESERVED = ("defaults", "env")
VENV_PYTHON = (("venv/Scripts/python.exe",) if WINDOWS else ("venv/bin/python", "venv/bin/python3"))
CAMERA = ["-m", "sara.camera"]     # what a camera's Python runs, after -u (the tests put a fake script here)
HEADLESS_FLAGS = ("--headless", "--no-gui")
RECORD_FLAGS = ("-r", "--record", "--auto-record")
STREAM_FLAGS = ("-t", "--target")
GPU_FLAGS = ("--gpu",)
RECENT_FLAGS = ("--recent",)
STANDBY = "standby"         # the mode of a camera that `sara standby` started (pid file, `sara status`)
EARLY_EXIT_GRACE = 1.5      # seconds a camera must survive before `start` reports it as running ...
START_ANSWER_S = 15.0       # ... and, where it takes longer to load, until it answers on its control channel: this at most
CONTROL_STALE_S = 60.0      # a control socket nobody listens on is removed when it is older than this
LOG_ROTATE = 50 * 1024 * 1024   # a log above this size moves to ID.log.1 when the camera starts
LET_GO_S = 5.0                  # memory's oldest seconds, which it may let go of while it is asked (_covers)
LOOK_ANSWER_S = 60.0        # a still is waited for this long (a long stretch between key pictures on a small board)
STREAM_WAIT_S = 15.0        # sara stream waits this long for its reply (a camera without a key picture yet waits 10 s)
LOOK_KEPT_S = 3600.0        # stills in the launcher's own folder are removed when they are older than this
CLIP_ANSWER_S = 60.0        # a clip is waited for this long and CLIP_PER_S times the stretch asked for
CLIP_PER_S = 2.0            # (2160p HEVC --as video took 0.08 of real time on a 24-core PC, 0.3 on one core)
CLIPS_KEPT_S = 86400.0      # clips in the launcher's own folder are removed when they are older than this
CLIPS_MAX_MB = 2048         # ... and the oldest of them while together they are larger than this
CLIP_FREE_MB = 1024         # no clip into that folder while its disk has less than this free
EVENTS_JOIN_S = 20.0        # ... and for a camera that has begun to write them, this often
EVENTS_POLL_S = 0.5         # --follow and --wait look at the event files this often
EVENTS_BACK_S = 3600.0      # sara events without --from: this far back
CAMERA_KEYS = ("name", "url", "opts", "enabled", "description", "onvif")
DESCRIPTION_CHARS = 300     # a camera's `description` (the owner's line on where it is and what it is for) at most
DEFAULT_KEYS = ("opts", "python", "stagger", "camera")

USAGE = """\
sara - start and stop the Sara cameras listed in cameras.ini (template: cameras.example.ini)

  sara start  [ID ...] [camera options]   a window per camera: every enabled camera, or the given ids
  sara record [ID ...] [camera options]   the same without windows, recording from the first frame
  sara run    [ID]     [camera options]   one camera in this terminal: log on screen, Ctrl-C quits
  sara stop   [ID ...] [--timeout S]       stop cameras started by start/record (saves state like Ctrl-C)
  sara restart [ID ...] [camera options]  stop, then start again as launched (record stays record, layout stays)
  sara standby ID [ID ...]                 cameras that wait without a connection: a still, clip or stream asked of
                                           one connects it, a minute without use disconnects it (start takes it over)
  sara show   [ID ...] [--layout NAME]     a window on cameras that run without one (every one, or the given ids);
                                           the camera runs on as it is, and closing the window does not end it
  sara show   [ID ...] --toggle            the windows off the screen where one is on it, else on it (for a hotkey)
  sara hide   [ID ...]                     the windows off the screen; the cameras run on
  sara status [ID ...]                     launched cameras (or the given ones): running or exited, uptime,
                                           recording/stream state
{api_usage}
  sara ptz ID [left|right|up|down|in|out [SECONDS]] ...   move the camera itself over ONVIF: turn, zoom, focus,
                                           presets (sara ptz -h); without an order: what it can do
  sara speak ID [FILE]                     a sound file through the camera's loudspeaker, over ONVIF; without a file:
                                           whether the camera has a way for it
  sara listen ID                           the camera's microphone as plain samples on standard output, for a program
  sara list                                cameras, enabled state and options (passwords masked)
  sara find [NETWORK | ADDRESS ...]        look for cameras on the network (ONVIF, RTSP), ask for the user name and
                                           password of the ones you pick, and add them to cameras.ini
  sara doctor                              versions, drivers, FFmpeg build, masked config: paste it into a bug report
  sara paths [--json]                      where cameras.ini, the logs, events, recordings and snapshots are
  sara init                                a first cameras.ini from cameras.example.ini, where Sara reads it
  sara layout save NAME                    remember which cameras are open and where (in layouts/)
  sara layout list                         saved layouts
  sara start --layout NAME                 open exactly those cameras where they were saved
  sara layout apply NAME                   move the open windows to that layout's places now
  sara layout export NAME FORMAT           window rules that place that layout on a Wayland desktop
                                           (FORMAT: sway, kwin, hyprland = Lua 0.55+, hyprlang = 0.53-0.54)
  sara desktop install                     Linux: a desktop entry and Sara's icon in ~/.local/share, where the
                                           task bar of a Wayland desktop looks a window's icon up (and a menu entry)
  sara desktop remove                      take them away again
  sara -h                                  this text   python -m sara.camera --help   every camera option
  -c FILE                                  use FILE instead of cameras.ini (stop and restart without ids
                                           then mean the cameras launched with FILE)

Words that do not start with '-' are camera ids; everything from the first option on goes to the camera:
  sara start frontdoor -r                  window and recording
  sara record yard -t rtmp://...           headless recording plus a live stream
Options a camera should always get belong in its cameras.ini section (opts = -r).
run ID --layout NAME puts one camera at its place in that layout.
start/record detach from the terminal and write the camera's log (sara paths); run stays attached.
restart remembers each camera's mode and layout, not options typed after start: give those again.
"""

try:
    from .util import mask_url, window_title, printable, parse_geom, parse_zoom, no_display, NO_DISPLAY, parse_when, \
        display_refuses
except Exception:  # pragma: no cover - util.py missing only in a broken checkout
    def mask_url(u): return u
    def window_title(n): return f"Sara - {n}" if n else "Sara"
    def printable(t, limit=200): return str(t or "")[:limit].strip()
    def parse_geom(t): return t
    def parse_zoom(t): return t
    def no_display(env): return False
    def display_refuses(env): return None
    def parse_when(t, now=None): raise ValueError("util.py is missing")
    NO_DISPLAY = ""
from . import api                          # noqa: E402  (the five commands for programs: their lines below come from it)
USAGE = USAGE.replace("{api_usage}", api.usage())

MAX_ID_LEN = 64        # a camera id names a log file and a socket; longer ids are refused


class Camera:
    def __init__(self, cid, sec):
        self.id = cid
        self.name = printable(sec.get("name", cid)) or cid      # shown in terminals and window titles
        self.url = (sec.get("url") or "").strip()
        self.opts = sec.get("opts", "").strip()
        self.onvif = (sec.get("onvif") or "").strip()           # onvif://... with a login that may move it (onvif.py)
        # the owner's one line on where the camera is and what it is for (`sara cameras`, an agent's first look)
        self.description = printable(" ".join(str(sec.get("description") or "").split()), DESCRIPTION_CHARS) or None
        v = str(sec.get("enabled", "yes")).strip().lower()
        if v not in configparser.ConfigParser.BOOLEAN_STATES:
            sys.exit(f"[{cid}] enabled = {v!r}: use yes or no")
        self.enabled = configparser.ConfigParser.BOOLEAN_STATES[v]


def keys_of(cp, sec, known, quiet=False):
    """A section as a dict with lower-case keys (`Enabled = no` counts); unknown keys are reported,
    since a misspelt `enable = no` would otherwise start the camera anyway."""
    d = {k.lower(): v for k, v in cp[sec].items()}
    for k in d:
        if k not in known and not quiet:
            print(f"warning: [{sec}] unknown key {k!r} ignored (known: {', '.join(known)})", file=sys.stderr)
    return d


def load(path, quiet=False):
    """(defaults, env, cameras) from cameras.ini; quiet: no warnings (camera.py reads it again)."""
    if not os.path.exists(path):
        old = os.path.join(HERE, "cameras.ini")
        if os.path.abspath(path) == os.path.abspath(INI) and os.path.isfile(old):
            sys.exit(f"{shown(path)} not found. The cameras.ini in Sara's folder ({places.tilde(old)}) is from a Sara before "
                     f"2026-12-19, which kept it there: move it to {shown(path)}.")
        init = "sara init" if os.path.abspath(path) == os.path.abspath(INI) else f"sara -c {path} init"
        sys.exit(f"{shown(path)} not found.\n"
                 f"  {init}   writes it from {os.path.basename(EXAMPLE)}: then put your cameras in it.\n"
                 f"  Or let Sara look for the cameras and write it: sara find")
    if not WINDOWS and not quiet and os.stat(path).st_mode & 0o077:
        print(f"warning: {os.path.basename(path)} holds passwords but other users can read it: "
              f"chmod 600 {shown(path)}", file=sys.stderr)
    cp = configparser.ConfigParser(interpolation=None)   # keep '%' and '$' in URLs untouched
    cp.optionxform = str                                 # [env] names keep their case; see keys_of
    try:
        with open(path, encoding="utf-8-sig") as f:      # -sig: Notepad and PowerShell write a BOM
            cp.read_file(f, source=path)
    except configparser.Error as e:                      # the message quotes the line: mask its URL
        sys.exit(f"{os.path.basename(path)}: {mask_url(str(e))}")
    defaults = keys_of(cp, "defaults", DEFAULT_KEYS, quiet) if cp.has_section("defaults") else {}
    env = dict(cp["env"]) if cp.has_section("env") else {}
    from .util import old_env_names, old_names_note
    said = old_names_note(old_env_names(env), f"[env] of {os.path.basename(path)}")
    if said and not quiet and NOTES:
        print(said, file=sys.stderr)
    cams = []
    for sec in cp.sections():
        if sec in RESERVED:
            continue
        if re.search(r"[/\\\x00-\x1f\x7f]", sec) or sec.startswith(".") or len(sec.encode("utf-8")) > MAX_ID_LEN:
            if not quiet:
                print(f"warning: [{printable(sec, 40)}] skipped: a camera id names its log file, so it cannot contain "
                      f"'/' or '\\' or control characters, start with '.' or exceed {MAX_ID_LEN} bytes; "
                      f"put the display name in `name =`", file=sys.stderr)
            continue
        cam = Camera(sec, keys_of(cp, sec, CAMERA_KEYS, quiet))
        if not cam.url:
            if not quiet:
                print(f"warning: [{sec}] has no url, skipped", file=sys.stderr)
            continue
        cams.append(cam)
    return defaults, env, cams


_has_module = {}

def has_module(python, name):
    """Can the camera interpreter import `name`?  (python-dvr for xmeye:// lives outside pyproject.toml.)"""
    key = (python, name)
    if key not in _has_module:
        try:
            _has_module[key] = subprocess.run([python, "-c", f"import {name}"], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            _has_module[key] = False
    return _has_module[key]

def refusal(cam, defaults):
    """Why this camera cannot be started as configured, or None."""
    if cam.url.lower().startswith("xmeye://"):
        python = python_exe(defaults)
        if not has_module(python, "dvrip"):
            return (f"xmeye:// needs python-dvr, which {python} does not have:\n"
                    f"    {python} -m pip install python-dvr")
    return None

def python_exe(defaults):
    """`[defaults] python` if set, else the project venv next to this file, else whatever runs cams.py."""
    p = defaults.get("python") if defaults else None
    if p:
        return p if os.path.isabs(p) else os.path.join(HERE, p)
    for rel in VENV_PYTHON:
        cand = os.path.join(HERE, *rel.split("/"))
        if os.path.exists(cand):
            return cand
    return sys.executable


def url_hash(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]     # the key camera.py uses in QSettings


def window_settings():
    """Sara's per-window settings store (util.WindowStore: <settings dir>/windows/<hash>.conf), or None
    without PySide6."""
    from .util import WindowStore, settings_dir
    return WindowStore() if settings_dir() else None


def layout_names():
    return sorted(f[:-5] for f in os.listdir(LAYOUTS) if f.endswith(".json")) if os.path.isdir(LAYOUTS) else []


def layout_path(name):
    if not re.fullmatch(r"[\w.-]+", name):
        sys.exit(f"layout names use letters, digits, '.', '_' or '-': {name!r}")
    return os.path.join(LAYOUTS, f"{name}.json")


def load_layout(name):
    p = layout_path(name)
    if not os.path.exists(p):
        have = layout_names()
        sys.exit(f"no layout {name!r}" + (f"; saved layouts: {', '.join(have)}" if have
                                           else "; save one with `sara layout save NAME`"))
    try:
        with open(p, encoding="utf-8") as f:
            lay = json.load(f)
    except (OSError, ValueError) as e:
        sys.exit(f"layouts/{name}.json: {e}")
    if not isinstance(lay, dict) or not isinstance(lay.get("cameras"), dict):
        sys.exit(f"layouts/{name}.json has no \"cameras\" object")
    return lay


def layout_flags(layout, cam):
    """--geometry / --zoom for a camera from a loaded layout; [] when the layout has no entry for it."""
    e = (layout or {}).get("cameras", {}).get(cam.id) or {}
    if not isinstance(e, dict):
        print(f"warning: layout entry for {cam.id} is not an object; ignored", file=sys.stderr)
        return []
    flags = []
    for key, check in (("geometry", parse_geom), ("zoom", parse_zoom)):
        v = e.get(key)
        if not v:
            continue
        if check(v) is None:
            print(f"warning: layout entry for {cam.id}: {key} {printable(v, 60)!r} is not valid; ignored", file=sys.stderr)
            continue
        flags += [f"--{key}", str(v)]
    return flags


def tile_flags(chosen, pids, defaults, extra, record, layout):
    """{camera id: ['--tile', 'I/N']} for the cameras of this start whose window has no place yet: nothing on
    record, no layout entry, no --geometry of their own. Left to the system such windows open wherever it
    puts them, and Windows puts every one at the same spot; numbered, each opens in its cell of a grid
    (util.tile_rect). Cameras with a place are not counted, so the cells are as large as they can be."""
    try:
        store = window_settings()
    except Exception:
        store = None                    # without PySide6 here every window counts; one with a place ignores --tile
    need = []
    for cam in chosen:
        old = pids.get(cam.id)
        if old and alive(old["pid"]):
            continue
        argv = command(cam, defaults, extra, record, layout)
        window = "--show" in extra or mode_of(argv).startswith("window")       # (show: whatever the camera's opts say)
        if not window or has_flag(argv, {"--geometry", "--tile"}):
            continue
        try:
            if store is not None and store.read(url_hash(cam.url))[0]:
                continue
        except Exception:
            pass
        need.append(cam.id)
    return {cid: ["--tile", f"{i}/{len(need)}"] for i, cid in enumerate(need, 1)}


def umask():
    """077 (files for this user only) unless SARA_UMASK says otherwise, e.g. 022 when another account or
    a service (Samba, a media server, backups) reads videos/."""
    v = os.environ.get("SARA_UMASK", "077")
    try:
        return int(v, 8) & 0o777
    except ValueError:
        print(f"warning: SARA_UMASK={v!r} is not octal; using 077", file=sys.stderr)
        return 0o077


def split_opts(s):
    """An `opts =` line as arguments, with shell quoting. On Windows backslashes are path separators
    (--recording-dir D:\\videos), not escapes."""
    return shlex.split(s.replace("\\", "\\\\") if WINDOWS else s)


def camera_args(cam, defaults):
    """The options cameras.ini gives a camera: [defaults] opts, its own opts, its name and URL."""
    return (split_opts(defaults.get("opts", "") if defaults else "") + split_opts(cam.opts)
            + ["-n", cam.name, "-i", cam.url])


def command(cam, defaults, extra, record=False, layout=None):
    """The complete camera.py command line: what the camera runs with. The launcher reads mode and
    GPU from it; the process itself gets launch_argv(), which carries no URL or stream key."""
    argv = [python_exe(defaults), "-u", *CAMERA] + camera_args(cam, defaults)
    if record:
        argv += ["--headless", "-r"]
    argv += layout_flags(layout, cam)
    argv += extra
    return argv


def launch_argv(cam, defaults, extra, config, control, record=False, layout=None):
    """What the camera process is started with: its id, and camera.py reads URL, name and options from
    the config itself, because a process's command line is visible to every local user (ps)."""
    argv = [python_exe(defaults), "-u", *CAMERA,
            "--camera", cam.id, "--config", os.path.abspath(config), "--control", control]
    if record:
        argv += ["--headless", "-r"]
    return argv + layout_flags(layout, cam) + list(extra)


def doctor_child(config, environ=None):
    """(argv, env) to run `sara doctor` again as a camera would run, or None when this process already is
    that: the Python of [defaults] and the [env] section of cameras.ini. A PyAV built against a private
    FFmpeg is found through LD_LIBRARY_PATH there, Mesa's driver under WSL through GALLIUM_DRIVER: the
    report said "PyAV not importable" and "llvmpipe" about cameras that ran fine."""
    environ = os.environ if environ is None else environ
    if not os.path.exists(config):
        return None
    try:
        defaults, env, _ = load(config, quiet=True)
    except SystemExit:                               # a cameras.ini that does not parse: doctor says what it finds
        return None
    python = python_exe(defaults)
    differs = any(environ.get(k) != str(v) for k, v in env.items())
    if not differs and os.path.abspath(python) == os.path.abspath(sys.executable):
        return None
    return [python, "-m", "sara.doctor", "-c", config], child_env(env)      # the doctor itself: no way back here


def has_flag(argv, flags):
    return any(a in flags or a.split("=", 1)[0] in flags for a in argv[2 + len(CAMERA):])   # after python -u -m sara.camera


def gpu_list(env):
    """GPU indices from [env] SARA_GPU_DEVICES (or the launcher's own environment); [] if unset or invalid."""
    v = env.get("SARA_GPU_DEVICES", os.environ.get("SARA_GPU_DEVICES", ""))
    try:
        return [str(int(x)) for x in str(v).split(",") if x.strip()]
    except ValueError:
        return []


def pinned_gpu(argv):
    """The value of --gpu in argv, or None."""
    toks = argv[2 + len(CAMERA):]
    for i, a in enumerate(toks):
        if a == "--gpu" and i + 1 < len(toks):
            return toks[i + 1]
        if a.startswith("--gpu="):
            return a.split("=", 1)[1]
    return None


def assign_gpu(cam, cams, env, argv):
    """Deal the cameras over the listed GPUs in file order, so every camera always gets the same one and
    14 cameras on 0,1 become 7 + 7.  A camera with --gpu in its options keeps that; a single GPU or no
    list leaves SARA_GPU_DEVICES alone."""
    pinned = pinned_gpu(argv)
    if pinned is not None:
        return pinned
    devices = gpu_list(env)
    if len(devices) < 2:
        return None
    order = [c for c in cams if c.enabled]
    i = order.index(cam) if cam in order else cams.index(cam)
    return devices[i % len(devices)]


def process_env(env, gpu):
    e = child_env(env)
    if gpu is not None:
        e["SARA_GPU_DEVICES"] = gpu
    return e


def mac_version(text=None):
    """The macOS version's first number (15 for "15.8.3"); 0 on another system or when it cannot be read."""
    if text is None:
        if not MAC:
            return 0
        import platform
        text = platform.mac_ver()[0]
    try:
        return int(str(text).split(".")[0])
    except ValueError:
        return 0


MAC_APP_CACHE = os.path.join("~", "Library", "Caches", "sara")
MACSELF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "macself.py")    # beside this file, wherever HERE points
_mac_apps = {}


def mac_python_app(python, cache=None, run=subprocess.run):
    """macOS: (the program a camera has to be to answer for itself, None), or (None, why it cannot).

    macOS applies the user's "allow" for the local network to a process whose signature names the application
    the question was about.  Python from MacPorts fails that: its Python.app is signed by the linker under the
    name its installer's temporary file had (`Identifier=INS@1wxSBi`, Info.plist not bound; on an Intel Mac
    it is not signed at all).  Privacy & Security then lists Python with its switch on, and the system log
    says "Local network allowed by preference for Python", while every connection of the process is refused
    (MacBook Pro M6, macOS 27.0, 2026-12-01).  A copy of that Python.app signed ad hoc under its own bundle
    identifier got through at the first try.  So: the application as it is when its signature fits ("" then:
    nothing to run in its place), else such a copy under ~/Library/Caches/sara, made when the original
    changes.  A copy under another name and identifier does not do: macOS takes it for Python by the UUID of
    its binary, does not ask, and refuses it.
    Needs a framework build of Python (MacPorts, python.org, Homebrew) and `codesign` (Xcode's tools)."""
    if python in _mac_apps and cache is None:
        return _mac_apps[python]
    result = _mac_python_app(python, os.path.expanduser(MAC_APP_CACHE) if cache is None else cache, run)
    if cache is None:
        _mac_apps[python] = result
    return result


def _mac_python_app(python, cache, run):
    import plistlib
    import shutil
    try:
        asked = run([python, "-c", "import sys, sysconfig; print(sys.executable); print(sys.base_prefix); "
                                   "print(sysconfig.get_config_var('PYTHONFRAMEWORK') or '')"],
                    capture_output=True, text=True, timeout=60)
        exe, base, framework = (asked.stdout.splitlines() + ["", "", ""])[:3]
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"{python} did not say what it is ({e})"
    if os.path.abspath(exe) != os.path.abspath(python):
        return None, f"{os.path.basename(python)} is not the interpreter itself but something that starts it"
    app = os.path.join(base, "Resources", "Python.app")
    info = os.path.join(app, "Contents", "Info.plist")
    try:
        with open(info, "rb") as f:
            plist = plistlib.load(f)
        ident, name = plist["CFBundleIdentifier"], plist["CFBundleExecutable"]
    except (OSError, KeyError, ValueError) as e:
        return None, (f"this Python has no Python.app ({'a framework build' if framework else 'not a framework build'}; "
                      f"{type(e).__name__})")
    binary = os.path.join(app, "Contents", "MacOS", name)

    def signed_as(path):
        try:
            out = run(["codesign", "-dv", path], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r"^Identifier=(.+)$", out.stderr or "", re.M)
        return m.group(1).strip() if out.returncode == 0 and m else None

    if signed_as(app) == ident:
        return "", None                             # python.org's: the question and the process agree
    try:
        st = os.stat(binary)
    except OSError as e:
        return None, f"{binary}: {e.strerror}"
    stamp = f"{binary}\n{st.st_size}\n{st.st_mtime_ns}\n{ident}\n"
    home = os.path.join(cache, "python-" + hashlib.sha256(binary.encode()).hexdigest()[:12])
    copy = os.path.join(home, "Python.app")
    ours = os.path.join(copy, "Contents", "MacOS", name)
    try:
        with open(os.path.join(home, "made-from"), encoding="utf-8") as f:
            fresh = f.read() == stamp
    except OSError:
        fresh = False
    if fresh and os.path.isfile(ours) and signed_as(copy) == ident:
        return ours, None
    try:
        shutil.rmtree(home, ignore_errors=True)
        os.makedirs(home, exist_ok=True)
        shutil.copytree(app, copy, symlinks=True)
        done = run(["codesign", "--force", "--sign", "-", "--identifier", ident, copy],
                   capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError, shutil.Error) as e:
        return None, f"no signed copy of Python.app could be made ({e})"
    if done.returncode != 0 or signed_as(copy) != ident:
        return None, ("codesign did not sign a copy of Python.app"
                      + (f" ({(done.stderr or '').strip().splitlines()[-1]})" if (done.stderr or "").strip() else ""))
    with open(os.path.join(home, "made-from"), "w", encoding="utf-8") as f:
        f.write(stamp)
    return ours, None


def answering_for_itself(run, environ, macos=None, app=mac_python_app):
    """(the command a camera is started with on macOS 15 and later, None), or (run as it is, why).

    Through macself.py, which turns into the camera's process and has macOS take that process, not the Terminal
    or the ssh login `sara start` was typed in, as the one it asks about the local network.  Started the plain
    way, every camera lost its pictures ten seconds after Terminal had quit, for good (macOS 27.0 on a MacBook
    Pro M6; after an ssh session's end also macOS 15.8 on an Intel iMac).  The price: macOS asks the user once
    whether Python may reach the local network.  A process that answers for itself with a signature macOS
    cannot match to that answer would never get a picture (mac_python_app), so without a Python.app that fits
    the camera is started as before, and `sara start` says why.
    SARA_MAC_SELF=0, in the environment or under [env], starts cameras as before: no question, and a wall that
    lasts as long as its Terminal."""
    macos = mac_version() if macos is None else macos
    if macos < 15 or str(environ.get("SARA_MAC_SELF", "")).strip().lower() in ("0", "no", "off", "false"):
        return run, None
    binary, why = app(run[0])
    if binary is None:
        return run, why
    if not binary:
        return [run[0], MACSELF] + list(run), None
    return [run[0], MACSELF, "--venv", run[0], binary] + list(run[1:]), None


def mode_of(argv):
    parts = ["headless" if has_flag(argv, HEADLESS_FLAGS) else "window"]
    if has_flag(argv, RECORD_FLAGS):
        parts.append("rec")
    if has_flag(argv, STREAM_FLAGS):
        parts.append("stream")
    return "+".join(parts)


def child_env(env):
    e = os.environ.copy()
    e.update({k: str(v) for k, v in env.items()})
    # On a Wayland session camera.py picks the window's Qt platform itself and ignores a QT_QPA_PLATFORM the
    # desktop exports for every application (util.window_platform); one set in cameras.ini [env] is the user's.
    if "QT_QPA_PLATFORM" in env and "SARA_QT_PLATFORM" not in env:
        e["SARA_QT_PLATFORM"] = str(env["QT_QPA_PLATFORM"])
    e["PYTHONPATH"] = os.pathsep.join([SRC] + [p for p in e.get("PYTHONPATH", "").split(os.pathsep) if p and p != SRC])
    return e


def read_pids():
    try:
        with open(PIDS, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        # "no cameras" would make start launch every camera a second time
        sys.exit(f"{os.path.basename(PIDS)} is unreadable ({e}); check `ps` for running sara.camera, then delete it")
    return {k: (v if isinstance(v, dict) else {"pid": int(v), "mode": "?"}) for k, v in raw.items()}


def write_pids(d, path=None):
    path = path or PIDS
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"                  # replace, never truncate: a reader must not see a half-written file
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, path)


def shown_path():
    """The record of the windows `sara show` opened, beside the pid file: {camera id: its window's process}, entries
    like the pid file's.  A file of its own: every entry of the pid file is a camera."""
    return os.path.join(os.path.dirname(PIDS), "windows.json")


def read_shown():
    """The windows of `sara show` that are open: {camera id: entry}, each with mode `window`."""
    try:
        with open(shown_path(), encoding="utf-8") as f:
            raw = json.load(f)
        return {k: dict(v, mode="window") for k, v in raw.items() if window_runs(v)}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}                        # (a window more than one is no harm; a camera started twice is)


def window_runs(entry):
    """Is this entry of windows.json a window that runs?  The record outlives a reboot, after which its process ids are
    others': a camera may have got one, and `sara hide` must not end that camera."""
    pid = int(entry["pid"])
    if not alive(pid):
        return False
    if not WINDOWS:
        return "--show" in (cmdline(pid) or "").split()
    return (time.time() - entry.get("started", 0) < START_ANSWER_S                      # (it may still be loading)
            or control(entry.get("control"), {"cmd": "status"}, timeout=1.0) is not None)


def with_windows(entries):
    """Entries of running cameras, for the commands that are about windows: where `sara show` opened a window on a
    camera, the entry of that window's process in place of the camera's (`place`, `screens`, `layout`).  Every other
    command goes to the camera."""
    return {**entries, **{k: v for k, v in read_shown().items() if k in entries}}


@contextlib.contextmanager
def pids_locked():
    """One launcher command at a time may change the pid file: two parallel `start`s used to launch a
    camera twice and lose one of the pids."""
    os.makedirs(os.path.dirname(PIDS_LOCK), exist_ok=True)
    with open(PIDS_LOCK, "a+") as f:
        if WINDOWS:
            import msvcrt
            f.seek(0)
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)    # retries for 10 s, then raises
                    break
                except OSError:
                    print("waiting for another sara command ...", file=sys.stderr)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("waiting for another sara command ...", file=sys.stderr)
                fcntl.flock(f, fcntl.LOCK_EX)
            yield                                                    # closing the file releases the lock


NO_CMDLINE = "(no command line)"


def cmdline(pid):
    """pid's command line; None if there is no such process, '' if it cannot be read here. A process
    that has none (a kernel thread, a program in the middle of exec) gives NO_CMDLINE: read, and not
    Sara's. Taken for unreadable, a camera's old pid that a kernel thread got after a reboot counted as
    the camera still running, and `sara start` skipped it."""
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/stat", "rb") as f:
                if f.read().rsplit(b")", 1)[-1].split()[:1] == [b"Z"]:
                    return None                  # exited, not yet reaped by its parent
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                return f.read().replace(b"\0", b" ").decode("utf-8", "replace") or NO_CMDLINE
        except FileNotFoundError:
            return None
        except OSError:
            return ""
    try:
        r = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() or None


def alive(pid):
    """pid runs and is a Sara camera. The pid file outlives reboots and crashes, and a recycled pid of
    another program must neither be stopped nor make `start` skip the camera."""
    if WINDOWS:
        # read as bytes: with no such process tasklist prints a sentence in Windows' language and the console's
        # code page, and Python in UTF-8 mode (PYTHONUTF8=1; the default from 3.15 on) cannot read it as text:
        # the output came back as None, and stop and start ended in a traceback
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True).stdout
        return str(pid).encode() in (out or b"")
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass                                 # someone else's process: its command line still tells
    cl = cmdline(pid)
    return cl is not None and (cl == "" or "sara.camera" in cl or "sara.py" in cl)     # sara.py: one started before the package


def control_address(cid):
    """Where a camera's control channel listens: a socket in the user's private runtime directory, or a
    named pipe on Windows. The launcher picks it and records it in the pid file. Unique per launch:
    another Sara with the same camera id (a test checkout, `sara run` next to `sara start`) must not
    receive this one's stop."""
    tag = f"{re.sub(r'[^\w.-]', '_', cid)}-{secrets.token_hex(4)}"
    if WINDOWS:
        user = re.sub(r"\W", "_", os.environ.get("USERNAME", "user"))
        return f"sara-{user}-{tag}"
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base or not os.access(base, os.W_OK | os.X_OK):
        # unset (ssh without a session), or another user's, kept by `su`, `sudo -u` and `runuser`:
        # the camera died on PermissionError when it made its socket there
        base = os.path.join(tempfile.gettempdir(), f"sara-{os.getuid()}")
    path = os.path.join(base, "sara", f"{tag}.sock")
    if len(path.encode()) > 100:                    # sun_path holds 104 bytes on macOS, 108 on Linux
        path = os.path.join("/tmp", f"sara-{os.getuid()}", f"{tag[-40:]}.sock")
    return path


def control(address, request, timeout=3.0):
    """Send one request to a camera's control channel (control.py); its reply as a dict, None if no
    camera answers there (not running, or started before the channel existed)."""
    if not address:
        return None
    line = (json.dumps(request) + "\n").encode()
    try:
        if WINDOWS:
            box = []

            def talk():                                 # a pipe read has no timeout: bound it with a thread
                try:
                    with open("\\\\.\\pipe\\" + address, "r+b", buffering=0) as f:
                        f.write(line)
                        got = b""
                        while not got.endswith(b"\n"):
                            c = f.read(1)
                            if not c:
                                break
                            got += c
                        box.append(got)
                except OSError:
                    pass                                # no such pipe: no camera listens there

            t = threading.Thread(target=talk, daemon=True)
            t.start()
            t.join(timeout)
            buf = box[0] if box else b""
        else:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(address)
                s.sendall(line)
                buf = b""
                while not buf.endswith(b"\n"):
                    c = s.recv(4096)
                    if not c:
                        break
                    buf += c
        return json.loads(buf.decode("utf-8")) if buf.strip() else None
    except (OSError, ValueError):
        return None


def control_stream(address, request, timeout=STREAM_WAIT_S):
    """Ask a camera's control channel for a request that does not end (`stream`, control.py) -> (its reply as a
    dict, a binary file to read the rest from) or (None, None) where no camera answers there.  The reply is waited
    for `timeout` s (a camera that has had no key picture yet waits for one); the rest has no time limit."""
    if not address:
        return None, None
    if WINDOWS:
        return _pipe_stream(address, request, timeout)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(address)
        s.sendall((json.dumps(request) + "\n").encode())
        f = s.makefile("rb")
        line = f.readline()
        s.settimeout(None)
        reply = json.loads(line.decode("utf-8")) if line.strip() else None
    except (OSError, ValueError):
        s.close()
        return None, None
    if reply is None or not reply.get("ok"):
        s.close()
        return reply, None
    return reply, _Owned(f, s)


def _pipe_stream(address, request, timeout):
    """control_stream on Windows: the camera's named pipe, read as a file; the reply line waited for on a thread (a
    pipe's read has no time limit), the rest read here."""
    try:
        f = open("\\\\.\\pipe\\" + address, "r+b", buffering=0)
    except OSError:
        return None, None
    box = []

    def first():
        try:
            f.write((json.dumps(request) + "\n").encode())
            got = b""
            while not got.endswith(b"\n"):
                c = f.read(1)
                if not c:
                    break
                got += c
            box.append(got)
        except OSError:
            pass

    t = threading.Thread(target=first, daemon=True)
    t.start()
    t.join(timeout)
    try:
        reply = json.loads(box[0].decode("utf-8")) if box and box[0].strip() else None
    except ValueError:
        reply = None
    if reply is None or not reply.get("ok"):
        with contextlib.suppress(OSError):
            f.close()
        return reply, None
    return reply, _Owned(f, None)


class _Owned:
    """A file read from a socket that closes the socket with it (Windows: the named pipe's file alone, s None)."""
    def __init__(self, f, s):
        self.f, self.s = f, s

    def read(self, n):
        return self.f.read(n)

    def close(self):
        for c in (self.f, self.s):
            if c is not None:
                with contextlib.suppress(OSError):
                    c.close()


def survived(p, address, t0):
    """Did the camera started at `t0` get through its start?  It has to live EARLY_EXIT_GRACE seconds.
    On a slow machine Python and Qt take longer than that to load, and a camera that died while loading
    (a library that is missing, a package the CPU cannot run) was reported as running: so the wait goes
    on until the camera answers on its control channel, which it opens when everything is loaded."""
    try:
        p.wait(timeout=max(t0 + EARLY_EXIT_GRACE - time.time(), 0.01))
        return False
    except subprocess.TimeoutExpired:
        pass
    while time.time() - t0 < START_ANSWER_S and control(address, {"cmd": "status"}, timeout=1.0) is None:
        try:
            p.wait(timeout=0.2)
            return False
        except subprocess.TimeoutExpired:
            pass
    return p.poll() is None


def forget_control(entry):
    """Remove the socket of a camera that is gone (a clean exit removes it itself, a crash does not)."""
    a = entry.get("control")
    if a and os.path.isabs(a):
        try:
            os.remove(a)
        except OSError:
            pass


def listening(path, timeout=0.5):
    """Does a process listen on the socket at `path`?  None when that cannot be told."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
        return True
    except (ConnectionRefusedError, FileNotFoundError):
        return False
    except OSError:
        return None


def sweep_controls(pids):
    """Remove the sockets nobody listens on any more; how many that were.  A camera removes its own
    when it ends.  One that was killed cannot (kill -9, the kernel when memory ran out, the power), and
    once the camera is started again no entry of the pid file names its old socket: 13 cameras killed
    and started left 13 files that nothing would ever remove.  Other checkouts and `sara run` keep
    their sockets in the same folder: one that answers is somebody's camera and stays, and so does
    one made a moment ago (a camera that is starting binds it before it listens)."""
    if WINDOWS:
        return 0                                    # named pipes: they go with their process
    folders = {os.path.dirname(control_address("x"))}
    folders.update(os.path.dirname(e["control"]) for e in pids.values()
                   if e.get("control") and os.path.isabs(e["control"]))
    removed = 0
    for folder in folders:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                st = os.lstat(path)
                if not (name.endswith(".sock") and stat.S_ISSOCK(st.st_mode) and st.st_uid == os.getuid()):
                    continue
                if time.time() - st.st_mtime < CONTROL_STALE_S or listening(path) is not False:
                    continue
                os.remove(path)
                removed += 1
            except OSError:
                pass
    return removed


def interrupt(pid, address=None):
    """Ask a camera to quit the way Ctrl-C would (window geometry and recordings are saved): through its
    control channel, else with a signal (cameras started before the channel existed)."""
    reply = control(address, {"cmd": "stop"})
    if reply and reply.get("ok"):
        return
    if WINDOWS:
        os.kill(pid, signal.CTRL_BREAK_EVENT)
    else:
        os.kill(pid, signal.SIGINT)


def shown(path):
    """A path to show a person: inside the checkout relative to it (logs/yard.log, as before), else with ~."""
    try:
        if os.path.commonpath([HERE, path]) == HERE:
            return os.path.relpath(path, HERE).replace(os.sep, "/")
    except ValueError:                  # (Windows: other drives)
        pass
    return places.tilde(path)


def log_shown(cid):
    return shown(os.path.join(LOGDIR, f"{cid}.log"))


def open_log(cid):
    """logs/ID.log for appending; a log above LOG_ROTATE moves to ID.log.1 first (one generation)."""
    path = os.path.join(LOGDIR, f"{cid}.log")
    try:
        if os.path.getsize(path) > LOG_ROTATE:
            os.replace(path, path + ".1")
    except OSError:
        pass
    return open(path, "ab")


LIVE_OPEN_TIMEOUT = 30.0        # avwriter: how long a stream's connect may take


def stop_timeout(env, streaming=False):
    """Default --timeout of stop/restart: a camera stopped while its stream is stalled needs up to
    2 x SARA_TIMEOUT (the blocked write, then closing the dead connection; see avwriter._net_timeouts),
    and one caught in a stream's connect another LIVE_OPEN_TIMEOUT."""
    try:
        t = int(env.get("SARA_TIMEOUT", os.environ.get("SARA_TIMEOUT", "10000000"))) / 1_000_000
    except ValueError:
        t = 10.0
    return max(15.0, 2 * t + 5 + (LIVE_OPEN_TIMEOUT if streaming else 0))


ILLEGAL_INSTRUCTION = 0xC000001D        # Windows' exit code for what Linux and macOS end with SIGILL


def how_it_ended(code):
    """A camera process's exit code in words.  One that a signal ended wrote nothing into its log, so
    the launcher's line is all there is: the signal's name, and for an illegal instruction what it means."""
    illegal = ("illegal instruction: one of the Python packages was built for a newer CPU than this one; "
               "`sara doctor` says which")
    if code == ILLEGAL_INSTRUCTION:
        return f"exited with code {code:#x} ({illegal})"
    if code is None or code >= 0:
        return f"exited with code {code}"
    try:
        name = signal.Signals(-code).name
    except ValueError:
        return f"was ended by signal {-code}"
    return f"was ended by {name}" + (f" ({illegal})" if name == "SIGILL" else "")


def log_tail(cid, n=5):
    try:
        with open(os.path.join(LOGDIR, f"{cid}.log"), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 4000))
            lines = f.read().decode("utf-8", "replace").splitlines()
        return [l for l in lines if l.strip()][-n:]
    except OSError:
        return []


def fmt_uptime(seconds):
    s = int(max(0, seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return (f"{d}d " if d else "") + f"{h}:{m:02d}:{s:02d}"


class Args:
    """A parsed command line: camera ids, extra options for camera.py, --layout, --timeout, run's id."""
    def __init__(self, ids=(), extra=(), layout=None, timeout=None, id=None, config=INI):
        self.ids, self.extra, self.layout, self.timeout, self.id = list(ids), list(extra), layout, timeout, id
        self.config = config
        self.toggle = False                             # sara show --toggle


def stop_entries(pids, targets, timeout):
    """Interrupt the running processes among targets (id -> pid-file entry), wait up to timeout seconds
    and drop the finished ones from pids.  Returns the ids that are still running."""
    for cid, e in targets.items():
        if alive(e["pid"]):
            try:
                interrupt(e["pid"], e.get("control"))
                print(f"{cid}: stopping (pid {e['pid']})")
            except Exception as ex:
                print(f"{cid}: could not signal pid {e['pid']}: {ex}")
        else:
            print(f"{cid}: not running")
    timeout = 15.0 if timeout is None else timeout
    deadline = time.time() + float(timeout)
    while time.time() < deadline and any(alive(e["pid"]) for e in targets.values()):
        time.sleep(0.25)
    stuck = []
    for cid, e in targets.items():
        if alive(e["pid"]):
            print(f"{cid}: still running after {timeout}s (pid {e['pid']}); kill it manually if needed")
            stuck.append(cid)
        else:
            pids.pop(cid, None)
            forget_control(e)
    write_pids(pids)
    return stuck


def restart_groups(ids, entries, layout):
    """How to launch each camera again, (record, layout, headless) -> ids: a camera that `record` started
    stays headless and recording, one that `start --headless` started stays headless, a window keeps its
    layout unless one is given now, one never launched opens as a window."""
    groups = {}
    for cid in ids:
        e = entries.get(cid) or {}
        mode = str(e.get("mode", ""))
        record = mode.startswith("headless+rec")
        headless = mode.startswith("headless") and not record
        window_layout = None if (record or headless) else (layout or e.get("layout"))
        groups.setdefault((record, window_layout, headless), []).append(cid)
    return groups


# ---------------------------------------------------------------- layout export (Wayland window rules)
EXPORT_FORMATS = ("sway", "kwin", "hyprland", "hyprlang")


def re_literal(s):
    """s as a regular expression matching exactly s (only the metacharacters escaped, so names stay readable)."""
    return re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", s)


def parse_geometry(s):
    x, y, w, h = (int(float(v)) for v in str(s).split(","))
    return x, y, w, h


def export_rules(layout, name, cams, fmt):
    """Window rules that give a Wayland compositor the layout's placement, since there Sara cannot place
    its own windows.  The rules match the window title, 'Sara - NAME'; KWin's also the class of a native
    window (util.NATIVE_APP_ID), since KDE honours the places XWayland windows give themselves."""
    from .util import NATIVE_APP_ID
    if fmt not in EXPORT_FORMATS:
        sys.exit(f"unknown format {fmt!r}; one of: {', '.join(EXPORT_FORMATS)}")
    stamp = f"Sara layout '{name}', exported {time.strftime('%Y-%m-%d %H:%M')} by `sara layout export`."
    c = "--" if fmt == "hyprland" else "#"
    notes = {
        "sway": ["Append to ~/.config/sway/config and reload (swaymsg reload).  Positions are absolute",
                 "(over all outputs), as Sara saved them.  Also works for i3 without `absolute`."],
        "hyprland": ["Hyprland >= 0.55 (Lua config): add to your config; 0.53-0.54 need `hyprlang` instead.",
                     "`move` is monitor-local in Hyprland: with more than one monitor subtract the monitor's",
                     "position (hyprctl monitors)."],
        "hyprlang": ["Hyprland 0.53-0.54 (hyprland.conf; Ubuntu 26.04 ships 0.53): add to your config, 0.55 and",
                     "later use Lua (`hyprland`).  `move` is monitor-local in Hyprland: with more than one",
                     "monitor subtract the monitor's position (hyprctl monitors)."],
        "kwin": ["Import in System Settings > Window Management > Window Rules > Import.  Positions apply",
                 "when a window opens (positionrule=3); you can still drag the windows afterwards.",
                 f"The rules match native Wayland windows only (window class {NATIVE_APP_ID}): KDE lets Sara's",
                 "default XWayland windows place themselves, at their remembered place or the layout's."],
    }[fmt]
    out = [f"{c} {stamp}"] + [f"{c} {n}" for n in notes] + [""]
    byid = {cam.id: cam for cam in cams}
    for cid, e in layout.get("cameras", {}).items():
        cam = byid.get(cid)
        if cam is None or not e.get("geometry"):
            continue
        try:
            x, y, w, h = parse_geometry(e["geometry"])
        except ValueError:
            continue
        title = window_title(cam.name)
        if fmt == "sway":
            sway_title = re_literal(title).replace('"', '.')   # sway's config parser takes no quote escape
            out.append(f'for_window [title="^{sway_title}$"] floating enable, border none, '
                       f'resize set {w} {h}, move absolute position {x} {y}')
        elif fmt == "hyprland":
            lua = re_literal(title).replace("\\", "\\\\").replace('"', '\\"')
            out.append(f'hl.window_rule({{ match = {{ title = "^{lua}$" }}, float = true, border_size = 0, '
                       f'size = {{{w}, {h}}}, move = {{{x}, {y}}} }})')
        elif fmt == "hyprlang":
            out += ["windowrule {", f"    name = sara-{re.sub(r'[^\w-]', '_', cid)}",
                    f"    match:title = ^{re_literal(title).replace('#', '##')}$",
                    "    float = yes", f"    move = {x} {y}", f"    size = {w} {h}", "    border_size = 0", "}", ""]
        else:
            out += [f"[sara-{cid}]", f"Description={title}", f"title={title}", "titlematch=1",
                    f"wmclass={NATIVE_APP_ID}", "wmclassmatch=1",
                    f"position={x},{y}", "positionrule=3", f"size={w},{h}", "sizerule=3",
                    "noborder=true", "noborderrule=2", ""]
    return "\n".join(out).rstrip() + "\n"


def select(cams, ids, only_enabled):
    if ids:
        by_id = {c.id: c for c in cams}
        missing = [i for i in ids if i not in by_id]
        if missing:
            sys.exit(f"unknown camera id(s): {', '.join(missing)}  (see: sara list)")
        return [by_id[i] for i in ids]
    return [c for c in cams if c.enabled or not only_enabled]


# ------------------------------------------------------------------ commands
def cmd_list(defaults, env, cams, args):
    w = max([len(c.id) for c in cams] + [2])
    gpus = len(gpu_list(env)) > 1
    print(f"{'id':<{w}}  on   {'gpu  ' if gpus else ''}name                     url")
    for c in cams:
        g = assign_gpu(c, cams, env, command(c, defaults, [])) if gpus else None
        print(f"{c.id:<{w}}  {'yes' if c.enabled else 'no ':<3}  {(g or '-') + '    ' if gpus else ''}"
              f"{c.name[:24]:<24} {mask_url(c.url)}"
              + (f"\n{'':<{w}}       opts: {mask_url(c.opts)}" if c.opts else "")
              + (f"\n{'':<{w}}       onvif: {mask_url(c.onvif)}" if c.onvif else ""))
    if defaults and defaults.get("opts"):
        print(f"\ndefault opts: {mask_url(defaults.get('opts'))}")
    if env:
        print("env: " + " ".join(f"{k}={v}" for k, v in env.items()))
    print(f"python: {python_exe(defaults)}")


def launch(argv, log_name, what, env):
    """Start a camera's process, or the window's of `sara show`, apart from this terminal, its output in the log
    `log_name` under the line `what` -> (the process, on macOS: why it depends on this terminal, or None)."""
    with open_log(log_name) as log:
        log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} {what} =====\n".encode())
        log.flush()
        kw = {"cwd": DATA, "env": env, "stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
        argv, why = answering_for_itself(argv, env)
        if WINDOWS:
            # no console of its own: closing the terminal no longer takes the cameras with it;
            # stop goes through the control channel
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            kw["start_new_session"] = True
        return subprocess.Popen(argv, **kw), why


def log_end(log_name):
    """How a process that ended right after its start says why: where its log is, and the last lines of it."""
    return f"{log_shown(log_name)} ends with:" + "".join(f"\n    {line}" for line in log_tail(log_name))


def cmd_start(defaults, env, cams, args, record=False, standby=False):
    """`sara start`, `sara record` and `sara standby` (standby: the cameras wait without a connection, standby.py)."""
    os.makedirs(LOGDIR, exist_ok=True)
    os.makedirs(DATA, exist_ok=True)
    pids = read_pids()
    sweep_controls(pids)
    stagger = float(defaults.get("stagger", 0.5)) if defaults else 0.5
    launched, failed, mac_said, no_window = [], 0, False, None
    layout = load_layout(args.layout) if args.layout else None
    if layout and not args.ids:
        # a layout says which cameras are open, `enabled` does not apply
        known = {c.id: c for c in cams}
        missing = [i for i in layout["cameras"] if i not in known]
        if missing:
            print(f"layout {args.layout}: not in cameras.ini, skipped: {', '.join(missing)}")
        chosen = [known[i] for i in layout["cameras"] if i in known]
    else:
        chosen = select(cams, args.ids, only_enabled=True)
    tiles = {} if standby else tile_flags(chosen, pids, defaults, args.extra, record, layout)
    for cam in chosen:
        old = pids.get(cam.id)
        if old and alive(old["pid"]) and old.get("mode") == STANDBY and not standby:
            # `start` and `record` take a camera on standby over: it is stopped, then started as they start it
            if stop_entries(pids, {cam.id: old}, stop_timeout(env)):
                failed += 1
                continue
            old = None
        if old and alive(old["pid"]):
            print(f"{cam.id}: already running (pid {old['pid']}, {old['mode']})"
                  + (f"; `sara show {cam.id}` opens a window on it" if str(old["mode"]).startswith("headless")
                     and not standby and not record and not has_flag(["", "", *CAMERA, *args.extra], HEADLESS_FLAGS)
                     else ""))
            continue
        if old:
            forget_control(old)             # it ended without a `sara stop`: its entry is replaced below
        extra = list(args.extra) + tiles.get(cam.id, []) + (["--standby"] if standby else [])
        argv = command(cam, defaults, extra, record, layout)
        mode = STANDBY if standby else mode_of(argv)
        if mode == "headless" and not has_flag(argv, RECENT_FLAGS):
            print(f"{cam.id}: refused - headless without -r or -t would neither show nor save anything "
                  f"(use `sara record`, or add -t URL; --recent TIME keeps its last pictures for `sara look`)")
            failed += 1
            continue
        why = refusal(cam, defaults)
        if not why and mode.startswith("window"):
            if no_window is None:
                no_window = window_refusal(env)                          # (asked once for all of them)
            why = no_window[1 if failed else 0] if no_window else None          # (the long form once)
        if why:
            print(f"{cam.id}: refused - {why}")
            failed += 1
            continue
        gpu = None if standby else assign_gpu(cam, cams, env, argv)        # (on standby nothing uses a GPU)
        address = control_address(cam.id)
        run = launch_argv(cam, defaults, extra, args.config, address, record, layout)
        verb = "standby" if standby else "record" if record else "start"
        p, why = launch(run, cam.id, f"sara {verb} {cam.id} ({mode})", process_env(env, gpu))
        if why and not mac_said:
            mac_said = True
            print(f"macOS: the cameras depend on this Terminal (or ssh login) for the local network and lose "
                  f"their pictures when it ends: {why}")
        pids[cam.id] = {"pid": p.pid, "mode": mode, "gpu": gpu, "layout": args.layout, "started": int(time.time()),
                        "control": address, "config": os.path.abspath(args.config)}
        write_pids(pids)
        tags = mode + (f", gpu {gpu}" if gpu is not None else "") + (f", layout {args.layout}" if layout else "")
        if not standby:
            print(f"{cam.id}: starting (pid {p.pid}, {tags}) -> {log_shown(cam.id)}")
        launched.append((cam, p, time.time(), address))
        time.sleep(stagger)
    # A camera that dies at its start did not start: say so instead of "started".
    for cam, p, t0, address in launched:
        if survived(p, address, t0):
            continue
        failed += 1
        pids.pop(cam.id, None)
        print(f"{cam.id}: {how_it_ended(p.returncode)} right after start; {log_end(cam.id)}")
    write_pids(pids)
    if standby:
        return standby_report(launched, failed)
    ok = sum(1 for _, p, _, _ in launched if p.returncode is None)
    if not launched and not failed:
        print("nothing started")
    else:
        print(f"{ok} running" + (f", {failed} failed" if failed else ""))
    return 1 if failed else 0


def cmd_standby(defaults, env, cams, args):
    """`sara standby ID [ID ...]`: each camera's process waits without a connection to its camera (standby.py)."""
    return cmd_start(defaults, env, cams, args, standby=True)


STANDBY_LEARN_S = 20.0      # `sara standby` waits this long for each camera's first connection, where its facts are learned


def standby_report(launched, failed):
    """What `sara standby` says once each camera's process has made its first connection: the facts it learned and
    disconnected, or why the camera could not be reached (its process waits on standby all the same: the camera
    may come later).  Exit 1 where a camera failed to start or could not be reached."""
    from .standby import facts_text
    alive_ones = [(cam, p, t0, address) for cam, p, t0, address in launched if p.returncode is None]
    states = {}

    def wait(cam, p, t0, address):
        st = None
        while time.time() - t0 < STANDBY_LEARN_S and p.poll() is None:
            st = control(address, {"cmd": "status"}, timeout=1.0)
            learning = ((st or {}).get("standby") or {}).get("learning") or {}
            if learning.get("state") in ("learned", "failed"):
                break
            time.sleep(0.1)
        states[cam.id] = (st, time.time() - t0)

    threads = [threading.Thread(target=wait, args=item, daemon=True) for item in alive_ones]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    unreached = 0
    for cam, p, _, _ in alive_ones:
        st, took = states[cam.id]
        sb = (st or {}).get("standby") or {}
        learning = sb.get("learning") or {}
        head = f"{cam.id}: on standby (pid {p.pid}) -> {log_shown(cam.id)}"
        if learning.get("state") == "learned":
            print(f"{head}\n    {facts_text(sb.get('facts'))}; learned in {learning.get('seconds', 0):.1f} s, "
                  f"disconnected (back {took:.1f} s after its start)")
        elif learning.get("state") == "failed":
            unreached += 1
            print(f"{head}\n    could not be reached at its start: {learning.get('message')} It waits, and is "
                  f"connected to when a picture is asked of it.")
        else:
            print(f"{head}\n    its first connection has not ended in {STANDBY_LEARN_S:.0f} s: `sara cameras "
                  f"{cam.id}` says when its facts are known")
    if not launched and not failed:
        print("nothing put on standby")
    else:
        print(f"{len(alive_ones)} on standby" + (f", {unreached} not reached" if unreached else "")
              + (f", {failed} failed" if failed else ""))
    return 1 if failed or unreached else 0


def cmd_record(defaults, env, cams, args):
    return cmd_start(defaults, env, cams, args, record=True)


def launched_with(entry, config):
    """Was this camera launched with this configuration file?  (An entry written by an older version
    names none: that was cameras.ini.)"""
    theirs = entry.get("config") or INI
    try:
        return os.path.samefile(theirs, config)
    except OSError:
        return os.path.abspath(theirs) == os.path.abspath(config)


def left_alone(pids, config):
    """The cameras another configuration launched, as lines for the user: `stop` and `restart` without
    ids are about the cameras of the configuration in use.  A stop of a test configuration's cameras
    used to stop every launched camera, the wall included."""
    by = {}
    for cid, e in pids.items():
        if not launched_with(e, config):
            by.setdefault(e.get("config") or INI, []).append(cid)
    return [f"left alone, launched with another configuration: {', '.join(ids)}  (sara -c {path} ...)"
            for path, ids in by.items()]


def cmd_stop(defaults, env, cams, args):
    pids = read_pids()
    sweep_controls(pids)
    close_windows([k for k, v in read_shown().items() if (k in args.ids if args.ids else launched_with(v, args.config))])
    targets = {k: v for k, v in pids.items() if (k in args.ids if args.ids else launched_with(v, args.config))}
    notes = [] if args.ids else left_alone(pids, args.config)
    if not targets:
        print("\n".join(["no launched cameras (use `sara start` or `sara record`)"] + notes))
        return
    rc = 1 if stop_entries(pids, targets, default_timeout(args, env, targets)) else 0
    if notes:
        print("\n".join(notes))
    return rc


def default_timeout(args, env, targets):
    """--timeout as given, else what the slowest of these cameras may need to stop."""
    if args.timeout is not None:
        return args.timeout
    return stop_timeout(env, any("stream" in str(e.get("mode", "")) for e in targets.values()))


def cmd_restart(defaults, env, cams, args):
    pids = read_pids()
    ids = args.ids or [k for k, v in pids.items() if launched_with(v, args.config)]
    notes = [] if args.ids else left_alone(pids, args.config)
    if not ids:
        print("\n".join(["no launched cameras (use `sara start` or `sara record`)"] + notes))
        return 1
    select(cams, ids, only_enabled=False)                   # unknown ids end here
    targets = {cid: pids[cid] for cid in ids if cid in pids}
    for _, layout, _ in restart_groups(ids, targets, args.layout):
        if layout:
            load_layout(layout)                             # a missing layout ends here, before any stop
    stuck = stop_entries(pids, targets, default_timeout(args, env, targets)) if targets else []
    if stuck:
        print(f"not restarted (still running): {', '.join(stuck)}; `sara restart {' '.join(stuck)}` once they exit")
    rc = 1 if stuck else 0
    again = [i for i in ids if i not in stuck]
    on_standby = [i for i in again if (targets.get(i) or {}).get("mode") == STANDBY]
    if on_standby:                                          # as it was: on standby (it takes no camera options)
        if args.extra:
            print(f"on standby again without the options given ({' '.join(map(mask_url, args.extra))}): "
                  f"{', '.join(on_standby)}")
        rc = cmd_start(defaults, env, cams, Args(on_standby, [], config=args.config), standby=True) or rc
    for (record, layout, headless), group in restart_groups([i for i in again if i not in on_standby], targets,
                                                            args.layout).items():
        extra = list(args.extra)
        if headless and not has_flag(extra, HEADLESS_FLAGS):
            extra.append("--headless")                      # launched headless: stays headless
        rc = cmd_start(defaults, env, cams, Args(group, extra, layout, config=args.config), record=record) or rc
    if notes:
        print("\n".join(notes))
    return rc


def window_refusal(env):
    """Why no camera window can open from here: (in full, in short), or () where one can."""
    e = child_env(env)
    if no_display(e):
        return NO_DISPLAY, "no display in this session"
    why = display_refuses(e)
    return (why, f"the display {e.get('DISPLAY') or e.get('WAYLAND_DISPLAY')} cannot be opened") if why else ()


def window_log(cid):
    """The name of a window's log among the cameras' (log_shown, open_log): ID.window.log."""
    return f"{cid}.window"


SHOW_STAGGER_S = 0.1        # between the windows of one `sara show`: they ask nothing of the cameras' network


def close_windows(ids, timeout=10.0):
    """Close the windows `sara show` opened on these cameras and wait until they have gone -> the ids that had one.
    The cameras run on."""
    shown = read_shown()
    mine = {cid: shown[cid] for cid in ids if cid in shown}
    if not mine:
        return []
    for cid, e in mine.items():
        with contextlib.suppress(OSError):
            interrupt(e["pid"], e.get("control"))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and any(alive(e["pid"]) for e in mine.values()):
        time.sleep(0.1)
    for cid, e in mine.items():
        if alive(e["pid"]):                             # nothing is lost with it: the camera is another process
            with contextlib.suppress(OSError):
                os.kill(e["pid"], signal.SIGTERM if WINDOWS else signal.SIGKILL)
        forget_control(e)
        shown.pop(cid, None)
    write_pids(shown, shown_path())
    return list(mine)


def cmd_show(defaults, env, cams, args):
    """`sara show`: a window on cameras that run already.  One that runs without a window gets a process of its own
    that shows the running camera's stream (showing.py); a window that `sara hide` put away comes back.  No camera
    is started or stopped by it."""
    running = {k: v for k, v in read_pids().items() if alive(v["pid"])}
    layout = load_layout(args.layout) if args.layout else None
    if args.ids:
        chosen = select(cams, args.ids, only_enabled=False)
    else:
        chosen = [c for c in cams if c.id in running and launched_with(running[c.id], args.config)
                  and (not layout or c.id in layout["cameras"])]
        waiting = [c.id for c in chosen if running[c.id].get("mode") == STANDBY and not layout]
        chosen = [c for c in chosen if c.id not in waiting]
        if waiting and not args.toggle:         # a window would keep it connected, which standby is there to avoid
            print(f"on standby, shown only by name: {', '.join(waiting)}")
        if not chosen:
            print("no camera runs that could be shown" + (f" from layout {args.layout}" if layout else "")
                  + " (`sara start` starts cameras with their windows)")
            return 1
    if args.toggle and _on_screen([c.id for c in chosen], running):
        return cmd_hide(defaults, env, cams, Args([c.id for c in chosen], config=args.config))
    os.makedirs(LOGDIR, exist_ok=True)
    os.makedirs(DATA, exist_ok=True)
    shown, failed, launched, refused = read_shown(), 0, [], None
    tiles = tile_flags([c for c in chosen if c.id in running and c.id not in shown], {}, defaults, ["--show"], False,
                       layout)
    for cam in chosen:
        cid, camera = cam.id, running.get(cam.id)
        if camera is None:
            print(f"{cid}: not running; `sara start {cid}` starts it with its window")
            failed += 1
            continue
        own = str(camera.get("mode", "")).startswith("window")
        if own or cid in shown:
            entry = camera if own else shown[cid]
            place = ((layout or {}).get("cameras") or {}).get(cid)
            if isinstance(place, dict):
                control(entry.get("control"), {"cmd": "place", "geometry": place.get("geometry"), "zoom": place.get("zoom")})
            reply = control(entry.get("control"), {"cmd": "show"})
            if reply and reply.get("ok"):
                print(f"{cid}: its window is on the screen, in front")
            else:
                print(f"{cid}: its window does not answer" + ("" if own else f" (`sara hide {cid}` ends it)")
                      if reply is None else
                      f"{cid}: its window was started by an older Sara: `sara restart {cid}`, then show and hide work")
                failed += 1
            continue
        if refused is None:
            refused = window_refusal(env)
            if refused:
                print(refused[0].replace("sara start ID", "sara show ID"))
        if refused:
            print(f"{cid}: no window - {refused[1]}; the camera runs on")
            failed += 1
            continue
        address = control_address(window_log(cid))
        argv = launch_argv(cam, defaults, ["--show"] + tiles.get(cid, []), args.config, address, layout=layout)
        p, _ = launch(argv, window_log(cid), f"sara show {cid}", process_env(env, camera.get("gpu")))
        shown[cid] = {"pid": p.pid, "started": int(time.time()), "control": address, "layout": args.layout,
                      "config": os.path.abspath(args.config)}
        write_pids(shown, shown_path())
        launched.append((cid, p, time.time(), address))
        time.sleep(SHOW_STAGGER_S)
    for cid, p, t0, address in launched:
        if survived(p, address, t0):
            print(f"{cid}: window open (pid {p.pid}); the camera runs on when it is closed")
            continue
        failed += 1
        shown.pop(cid, None)
        print(f"{cid}: the window {how_it_ended(p.returncode)} right after its start, the camera runs on; "
              f"{log_end(window_log(cid))}")
    if launched:
        write_pids(shown, shown_path())
    return 1 if failed else 0


def _on_screen(ids, running):
    """Is a window of one of these cameras on the screen (`sara show --toggle`)?  Not one that is minimized, and not
    one that `sara hide` put away."""
    shown = read_shown()
    doors = {cid: running[cid] for cid in ids
             if cid in running and str(running[cid].get("mode", "")).startswith("window")}
    doors.update({cid: shown[cid] for cid in ids if cid in shown and cid in running})
    for cid, st in _ask_windows(doors, {"cmd": "window"}).items():
        state = (st or {}).get("state")
        if state != "minimized" and (cid in shown or state != "hidden"):
            return True             # (a window of `sara show` that is hidden is on another workspace)
    return False


def cmd_hide(defaults, env, cams, args):
    """`sara hide`: camera windows off the screen; the cameras run on.  A window `sara show` opened closes; the window
    of a camera started with one stays in its process, unseen, until `sara show`."""
    if args.ids:
        select(cams, args.ids, only_enabled=False)          # unknown ids end here
    running = {k: v for k, v in read_pids().items() if alive(v["pid"])}
    shown = read_shown()
    ids = args.ids or [k for k in {**running, **shown}
                       if launched_with(running.get(k) or shown[k], args.config)]
    closed, rc, said = close_windows(ids), 0, 0
    records = {cid for cid, st in _ask_windows({c: running[c] for c in closed if c in running}, {"cmd": "status"}).items()
               if (st or {}).get("record") in ("on", "waiting")}        # (R in the window began it, and it goes on)
    for cid in ids:
        own = cid in running and str(running[cid].get("mode", "")).startswith("window")
        if cid in closed:
            print(f"{cid}: window closed" + (", the camera runs on" if cid in running else "")
                  + (" and records" if cid in records else ""))
        elif own:
            reply = control(running[cid].get("control"), {"cmd": "hide"})
            if reply and reply.get("ok"):
                print(f"{cid}: window hidden, the camera runs on (`sara show {cid}` brings it back)")
            else:
                print(f"{cid}: its window does not answer" if reply is None else
                      f"{cid}: its window was started by an older Sara: `sara restart {cid}`, then show and hide work")
                rc = 1
        elif args.ids:
            print(f"{cid}: no window is open" if cid in running else f"{cid}: not running")
        else:
            continue
        said += 1
    if not said:
        print("no camera window is open")
    return rc


def cmd_status(defaults, env, cams, args):
    pids, idle = read_pids(), []
    if args.ids:                                     # those cameras alone; an id that is no camera is said, not skipped
        unknown = [i for i in args.ids if i not in pids and i not in {c.id for c in cams}]
        if unknown:
            sys.exit(f"unknown camera id(s): {', '.join(unknown)}  (see: sara list)")
        idle = list(dict.fromkeys(i for i in args.ids if i not in pids))
        pids = {k: v for k, v in pids.items() if k in args.ids}
    elif not pids:
        print("no launched cameras (use `sara start` or `sara record`)")
        return
    w = max((len(k) for k in pids), default=0)
    windows = read_shown()
    groups = {None: {k: v for k, v in pids.items() if launched_with(v, args.config)}}
    for k, v in pids.items():
        if k not in groups[None]:
            groups.setdefault(v.get("config") or INI, {})[k] = v
    for config, entries in groups.items():
        if config:
            print(f"launched with another configuration ({config}):")
        for cid, e in entries.items():
            running = alive(e["pid"])
            state = "running" if running else "exited "
            up = f"up {fmt_uptime(time.time() - e['started'])}" if running and e.get("started") else ""
            gpu = f"gpu {e['gpu']}" if e.get("gpu") is not None else ""
            lay = f"layout {e['layout']}" if e.get("layout") else ""
            st = control(e.get("control"), {"cmd": "status"}) if running else None
            live = live_state(st)
            win = windows.get(cid) if running else None
            print(f"{cid:<{w}}  pid {e['pid']:<8} {state}  {up:<14} {e['mode']:<16} {gpu:<6} {lay:<18} {log_shown(cid)}"
                  + (f"\n{'':<{w}}  {live}" if live else "")
                  + (f"\n{'':<{w}}  window open (`sara show`): pid {win['pid']}, up "
                     f"{fmt_uptime(time.time() - win.get('started', time.time()))}, {log_shown(window_log(cid))}" if win else "")
                  + "".join(f"\n{'':<{w}}  ! {note}" for note in status_notes(st)))
    for cid in idle:
        print(f"{cid}: not launched")


def status_notes(st):
    """The lines under a camera for what runs in place of what was asked for (--accel that is not in use,
    another encoder than the one named): the camera says them whatever its -l, where its log would not."""
    if not st or not st.get("ok"):
        return []
    return [" ".join(str(n).split()) for n in st.get("notes") or [] if n]


def live_state(st):
    """One line from a camera's status reply: what it is doing now, not how it was launched."""
    if not st or not st.get("ok"):
        return ""
    sb = st.get("standby")
    if sb:
        from .standby import facts_text
        held = st.get("held") or {}
        now = (f"connected, last {fmt_uptime(held['seconds'])} in memory, unused for {sb.get('unused_seconds', 0):.0f} s"
               if sb.get("connected") and held.get("from") else "connecting" if sb.get("connected") else
               "not connected")
        learning = sb.get("learning") or {}
        known = (facts_text(sb.get("facts")) if sb.get("facts") else
                 f"not reached at its start: {str(learning.get('message')).rstrip('.')}"
                 if learning.get("state") == "failed" else
                 "learning its facts")
        return f"standby, {now}; {known}; {sb.get('connections', 0)} connections since its start"
    parts = [f"video {st['video']}" if st.get("video") else "no video yet"]
    if st.get("video") and st.get("audio_codec"):
        parts.append(f"audio {st['audio_codec']}")
    for k in ("record", "stream"):
        if st.get(k) not in (None, "off", "n/a"):
            parts.append(f"{k} {st[k]}")
    held = st.get("held") or {}
    if st.get("recent_seconds") and held.get("from"):
        parts.append(f"last {fmt_uptime(held['seconds'])} in memory ({held.get('bytes', 0) / 1048576:.0f} MB)")
    act = st.get("activity")
    if act:
        counts = " ".join(f"{k} {act.get(k, 0)}" for k in ("motion", "sound", "lost"))
        disk = " (on disk)" if act.get("dir") else f" (NOT on disk: {act['refused']})" if act.get("refused") else ""
        parts.append(f"events of the last hour: {counts}{disk}")
    rule = st.get("keep") or {}
    if rule.get("days") is not None or rule.get("gb") is not None:
        parts.append(_rule_text(rule) + (f" (refused: {rule['refused']})" if rule.get("refused") else ""))
    kp = st.get("key_pictures")
    if kp and (kp.get("compared") or kp.get("skipped")):
        parts.append(f"key pictures compared {kp['compared']}" + (f", skipped {kp['skipped']}" if kp.get("skipped") else ""))
    if st.get("status"):
        parts.append(" ".join(str(st["status"]).split()))
    if st.get("hidden"):
        parts.append("window hidden (`sara show` brings it back)")
    return ", ".join(parts)


def runtime_dir():
    """This user's private folder for what lives as long as the session: control sockets, stills."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if WINDOWS or not base or not os.access(base, os.W_OK | os.X_OK):
        # unset (ssh without a session), or another user's, kept by `su`, `sudo -u` and `runuser`
        user = re.sub(r"\W", "_", os.environ.get("USERNAME", "user")) if WINDOWS else os.getuid()
        return os.path.join(tempfile.gettempdir(), f"sara-{user}")
    return os.path.join(base, "sara")


# ------------------------------------------------------------------ cameras, events, samples, look, clip
# The commands a program or an AI agent uses.  Their options, replies and errors are api.py's table: they are read
# by api.parse_cli (the HTTP server will read a query with the same function), every reply has `ok` and `camera`,
# and a failure has an error code of api.ERRORS with a message and a hint.  None of them imports Qt or PyAV here.

def _ordered(cmd, reply):
    """A reply's fields in the order of the table (what is not in it last, where the tests find it)."""
    from . import api
    names = [f.name for f in api.reply_fields(cmd, reply)]
    out = {k: reply[k] for k in names if k in reply}
    out.update((k, v) for k, v in reply.items() if k not in out)
    return out


# Where a reply goes instead of standard output: sara serve (serve.py) sets `emit(cmd, reply)` for the thread that
# answers a request, and `sleep(seconds)` for the waits of --wait and --follow (it ends them when the caller left);
# `sara mcp` (mcp.py) sets them too, and `local`: its caller is on this computer, as a command line's is.
DOOR = threading.local()


def _put(cmd, reply, as_json, text=None):
    """Print one reply: a JSON line, or for a person its text (`text(reply)`; a failure has a line of its own)."""
    emit = getattr(DOOR, "emit", None)
    if emit is not None:
        emit(cmd, _ordered(cmd, reply))
        return
    out = sys.stderr if cmd == "stream" else sys.stdout     # (sara stream's standard output is the video)
    if as_json:
        print(json.dumps(_ordered(cmd, reply)), file=out, flush=True)
    elif not reply.get("ok"):
        print(failure_line(reply), file=out, flush=True)
    elif text is not None:
        print(text(reply), file=out, flush=True)


def failure_line(reply, w=0):
    who = reply.get("camera") or "sara"
    line = f"{who:<{w}}  {reply['error']}: {reply['message']}"
    return line + (f"\n{'':<{max(w, len(who))}}  hint: {reply['hint']}" if reply.get("hint") else "")


def _arg(v):
    """A WHEN in a hint: the moment's seconds, which every shell passes as they are."""
    return f"{v:.1f}" if isinstance(v, float) else str(v)


def _hint(cmd, cid, code, values, held=None):
    """The call that would work after this error, where there is one."""
    span = held and held.get("from") and held.get("to")
    if code in ("unknown_camera", "not_running"):
        return "sara cameras"
    if code == "not_held" and span:
        if cmd == "look" and values.get("at") is not None:
            near = held["from"] if values["at"] < held["from"]["t"] else held["to"]
            return f"sara look {cid} --at {_arg(near['t'])}"
        if cmd == "look":
            return f"sara look {cid} --from {_arg(held['from']['t'])} --to {_arg(held['to']['t'])}"
        as_ = values.get("as") or "copy"
        return f"sara clip {cid} --from {_arg(held['from']['t'])}" + ("" if as_ == "copy" else f" --as {as_}")
    if code == "busy" and cmd == "stream":
        return f"sara stream {cid}"
    if code == "busy":
        return f"sara {cmd} {cid} " + " ".join(f"--{k} {_arg(values[k])}" for k in ("from", "to", "as")
                                               if values.get(k) is not None)
    if code == "timeout":
        return "sara cameras"
    if code == "not_recorded":
        return f"sara {cmd} {cid} --from {'-1m' if cmd == 'samples' else '-10m'}" if cid else "sara cameras"
    if code == "bad_parameter":                     # (one the camera's process found: the command's page helps)
        return f"sara api {cmd}"
    return None


def _from_camera(cmd, cid, reply, values, waited):
    """A camera process's reply as the launcher gives it on: with `camera`, and a failure with its hint."""
    from . import api
    if reply is None:
        return api.failure("timeout", f"{cid} did not answer in {waited:.0f} s.", cid, hint=_hint(cmd, cid, "timeout",
                                                                                                   values))
    if reply.get("ok"):
        return {"ok": True, "camera": cid, **{k: v for k, v in reply.items() if k not in ("ok", "camera")}}
    code, message = reply.get("error"), reply.get("message")
    if code == "unknown_command" or str(code).startswith("unknown command"):
        code, message = "not_running", f"{cid} runs a Sara without `sara {cmd}`; its owner has to restart it."
    elif code not in api.ERRORS:                        # a Sara of before the table: its error is a sentence
        code, message = "failed", str(code or message or "no reason given")
    facts = {"held": reply["held"]} if "held" in reply else {}
    return api.failure(code, message, cid, hint=_hint(cmd, cid, code, values, reply.get("held")), **facts)


def _not_running(cmd, cid, values, rec=None, http=False):
    """A camera that does not run; one with recordings is told how to ask them.  (A still of now is the
    command line's, which connects to the camera for it: _from_source.  Over HTTP (`http`) there is none.)"""
    from . import api
    if cmd == "look" and values.get("at") is None and values.get("from") is None and http:
        return api.failure("not_running", f"{cid} is not running (its owner starts it): over HTTP a still comes from "
                                          f"a running camera only (`sara look {cid}` on Sara's computer connects to "
                                          f"the camera for one).", cid,
                           hint=_hint(cmd, cid, "not_running", values))
    if rec:
        from . import recordings
        summary = recordings.summary(recordings.index(rec))
        if summary:
            last = summary["to"]["t"] - 5.0
            return api.failure("not_running", f"{cid} is not running (its owner starts it): there is no still of now, "
                                              f"its recordings reach to {summary['to']['time']}.", cid,
                               hint=f"sara {cmd} {cid} {'--at' if cmd == 'look' else '--from'} {_arg(last)}",
                               recorded=summary)
    if cmd == "look" and not http:                  # a moment asked for: nothing holds it, a still of now can be made
        return api.failure("not_running", f"{cid} is not running and has no recordings: nothing holds its past; a "
                                          f"still of now connects to it.", cid, hint=f"sara look {cid}")
    return api.failure("not_running", f"{cid} is not running (its owner starts it).", cid,
                       hint=_hint(cmd, cid, "not_running", values))


def _over_http():
    """Is this command answering a request of sara serve (serve.py sets DOOR.emit for it, on the thread that runs
    the command: ask there, not on a thread of the command's own)?  `sara mcp`'s requests are a command line's."""
    return getattr(DOOR, "emit", None) is not None and not getattr(DOOR, "local", False)


def _from_source(cid, cam, defaults, env, values, path):
    """`sara look ID` of a camera that does not run, a still of now: this process connects to the camera's source
    itself, reads to its first key picture, makes the still and disconnects (camsource.still).  The camera's
    source and the input side of its --ffmpeg come from cameras.ini, SARA_TIMEOUT also from its [env]; none of
    its recording, streaming, events, window or decoder options are used.  Only here are PyAV and numpy
    imported."""
    from . import api
    from . import camsource
    from .recent import LookError
    from .util import short_err
    try:
        url, ffmpeg = camsource.source_of(camera_args(cam, defaults))
        data, info, _ = camsource.still(cid, url, ffmpeg, zoom=_zoom(values.get("zoom")), width=values.get("width"),
                                        limit=LOOK_ANSWER_S, environ={**os.environ, **env})
        write_file(path, data)
    except LookError as e:
        return api.failure(e.code, camsource.without_address(str(e)), cid)
    except ValueError as e:                             # (its options in cameras.ini)
        return api.failure("failed", f"{cid}'s options in cameras.ini cannot be read: "
                                     f"{camsource.without_address(str(e))}.", cid,
                           hint="sara list")
    except OSError as e:
        return api.failure("bad_parameter", f"cannot write {path}: {e.strerror or e}.", cid)
    except Exception as e:
        return api.failure("failed", f"{type(e).__name__}: {camsource.without_address(short_err(e))}", cid)
    return {"ok": True, "camera": cid, "source": "camera", "path": path, "bytes": len(data), **info}


def recordings_folder(cam, defaults, st=None):
    """The folder of a camera's recordings: the one the running camera says it records into, else the one its
    options in cameras.ini name (camera.py: --recording-dir, else --output-dir, else videos/, and in it the
    folder of its name, as SaraCore makes it); None where there is none."""
    from .activity import folder_name
    if st and st.get("recordings"):
        return st["recordings"] if os.path.isdir(st["recordings"]) else None
    tokens = camera_args(cam, defaults)
    base = option_value(tokens, "--recording-dir") or option_value(tokens, "--output-dir") or places.videos()
    folder = os.path.join(DATA, base, folder_name(cam.name))       # (DATA: where cameras run)
    return folder if os.path.isdir(folder) else None


def _from_files(cmd, cid, folder, values, path, st=None):
    """A look or a clip of a camera's recordings (recordings.py), read by this process: the launcher, or sara
    serve.  The camera need not run."""
    from . import api
    from . import recordings
    from .recent import LookError
    src = recordings.Source(folder)
    held = (st or {}).get("held")
    try:
        if not src:
            raise LookError(f"{cid} has no recordings", "not_held")
        if cmd == "look":
            data, info = recordings.look(src, at=values.get("at"), start=values.get("from"), end=values.get("to"),
                                         tiles=values.get("tiles"), zoom=_zoom(values.get("zoom")),
                                         width=values.get("width"))
            write_file(path, data)
            info = {"path": path, "bytes": len(data), **info}
        else:
            info = recordings.clip(src, cid, path, values["from"], values.get("to"), as_=values["as"],
                                   width=values["width"], fps=values["fps"], speed=values["speed"])
    except LookError as e:
        facts = {"held": held} if held else {}
        if e.code == "not_held":
            asked = values.get("at") if values.get("at") is not None else values.get("from")
            summary = recordings.summary(src.segments)
            near = src.nearest(asked)
            if held and held.get("from"):
                for m in (held["from"]["t"], held["to"]["t"]):
                    if near is None or abs(m - asked) < abs(near - asked):
                        near = m
            what = f"memory holds {held['from']['time'][11:]} to {held['to']['time'][11:]}; " if held and \
                held.get("from") else ""
            message = (f"neither memory nor the recordings hold {api.stamp(asked)}: {what}the recordings reach from "
                       f"{summary['from']['time']} to {summary['to']['time']} ({summary['files']} files), with gaps "
                       f"where the camera did not record{src.why_not()}" if summary else f"{cid} has no recordings: {str(e)}")
            hint = None
            if near is not None:
                hint = (f"sara look {cid} --at {_arg(near)}" if cmd == "look" and values.get("at") is not None else
                        f"sara {cmd} {cid} --from {_arg(near)}" + (f" --as {values['as']}" if cmd == "clip" and
                                                                    values["as"] != "copy" else ""))
            return api.failure("not_held", message, cid, hint=hint, **facts,
                               **({"recorded": summary} if summary else {}))
        return api.failure(e.code, str(e), cid, hint=_hint(cmd, cid, e.code, values), **facts)
    except OSError as e:
        return api.failure("bad_parameter", f"cannot write {path}: {e.strerror or e}.", cid)
    except Exception as e:
        return api.failure("failed", f"{type(e).__name__}: {e}", cid)
    goes_on = info.pop("goes_on", None)
    reply = {"ok": True, "camera": cid, "source": "files", **info}
    if cmd == "clip":
        nxt = None
        if goes_on is not None:     # on with what holds the time after the file: the next file, else memory
            nxt = src.after(goes_on)
            if held and held.get("from") and held["from"]["t"] > goes_on and (nxt is None or held["from"]["t"] < nxt):
                nxt = max(goes_on, held["from"]["t"])
            to = values.get("to")
            if nxt is not None and to is not None and nxt >= to:
                nxt = None
        reply["hint"] = _goes_on(cid, values, nxt)
        if goes_on is not None and nxt is None:
            reply["notes"] = [*reply.get("notes", []), "nothing holds what comes after it up to --to: the camera did "
                              "not record and memory does not reach back that far"]
    return reply


def _goes_on(cid, values, t):
    """The hint of a clip that ended before --to: the same request from where it ended."""
    if t is None:
        return None
    return (f"sara clip {cid} --from {_arg(float(t))}" + (f" --to {_arg(values['to'])}" if values.get("to") else "")
            + (f" --as {values['as']}" if values["as"] != "copy" else ""))


def _zoom(z):
    from .util import parse_zoom
    return parse_zoom(z) if z else None


def write_file(path, data):
    """A file written whole or not at all (a reader never sees half of it)."""
    part = f"{path}.part"
    with open(part, "wb") as f:
        f.write(data)
    os.replace(part, path)


def _statuses(entries):
    """{camera id: its status reply, or None} for {id: pid-file entry} of running cameras, asked side by side."""
    out = {}

    def ask(cid, entry):
        st = control(entry.get("control"), {"cmd": "status"})
        out[cid] = st if st and st.get("ok") else None

    threads = [threading.Thread(target=ask, args=item, daemon=True) for item in entries.items()]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return out


def _running():
    return {k: v for k, v in read_pids().items() if alive(v["pid"])}


_NAMES = {"last": 0}                # the last moment _name_now gave, in milliseconds since 1970
_NAMES_LOCK = threading.Lock()


def _clock_name(ms):
    """'YYYYmmdd-HHMMSS-mmm' of a moment in milliseconds since 1970 (this computer's clock)."""
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(ms / 1000)) + f"-{ms % 1000:03d}"


def _name_now():
    """The name of a file made now: 'YYYYmmdd-HHMMSS-mmm', never given twice by this process, the names
    increasing: where the clock gives a moment not later than the last name's, one millisecond after that (two
    stills of one camera asked in the same millisecond, threads of `sara serve` or `sara mcp`, had one name and one
    file).  Two processes of the command line in the same millisecond are not told apart."""
    with _NAMES_LOCK:
        ms = max(int(time.time() * 1000), _NAMES["last"] + 1)
        _NAMES["last"] = ms
    return _clock_name(ms)


def _folder(values, default):
    """The folder a file goes to: --dir (made if need be), else default(); (folder, None) or (None, failure)."""
    from . import api
    if values.get("dir"):
        try:
            os.makedirs(values["dir"], exist_ok=True)
        except OSError as e:
            return None, api.failure("bad_parameter", f"cannot make {values['dir']}: {e.strerror or e}.")
        return values["dir"], None
    return default()


# ------------------------------------------------------------------ sara cameras

def events_since(folder):
    """The moment of the oldest record in a camera's event files; None without any."""
    from . import activity
    found = []
    for what in (activity.EVENTS, activity.SAMPLES):
        files = activity.day_files(folder, what) if folder else []
        if files:
            found += [r["t"] for r in activity.read_lines(files[0])[:1] if isinstance(r.get("t"), (int, float))]
    return min(found) if found else None


def camera_line(r, w):
    """What `sara cameras` prints for one camera."""
    from .api import stamp
    parts = [f"{r['camera']:<{w}}", "running" if r["running"] else "not running"]
    if r["running"]:
        if r.get("width"):
            parts.append(f"{r['width']}x{r['height']} {r.get('video_codec') or '?'}"
                         + (f" {r['fps']:g} fps" if r.get("fps") else "")
                         + (f" + {r['audio_codec']}" if r.get("audio_codec") else ""))
        held = r.get("held") or {}
        if r.get("standby"):
            parts.append("standby" + ("" if held.get("from") else ", not connected"))
        if held.get("from"):
            size = (f"{held['bytes'] / 1048576:.0f} MB" if held["bytes"] >= 1048576 else
                    f"{max(1, round(held['bytes'] / 1024))} kB")
            parts.append(f"memory {held['from']['time'][11:]} to {held['to']['time'][11:]} "
                         f"({fmt_uptime(held['seconds'])}, {size})")
        if r.get("playing") is False and not r.get("standby"):
            parts.append("no picture: " + (r.get("overlay") or "?"))
    rec = r.get("recorded")
    if rec:
        size = f"{rec['bytes'] / 1073741824:.1f} GB" if rec["bytes"] >= 1073741824 else \
            f"{max(1, round(rec['bytes'] / 1048576))} MB"
        a, b = rec["from"]["time"], rec["to"]["time"]
        parts.append(f"recordings {a[:16]} to {b[11:16] if a[:10] == b[:10] else b[:16]} ({rec['files']} files, "
                     f"{size})")
    if r.get("events_on_disk"):
        since = r.get("events_since")
        parts.append("events on disk" + (f" since {stamp(since['t'])[:16]}" if since else ""))
    line = "  ".join(parts) + (f"  ({r['name']})" if r.get("name") and r["name"] != r["camera"] else "")
    return line + (f"\n{'':<{w}}  {r['description']}" if r.get("description") else "")


def _recorded(cam, defaults, st):
    """`recorded` of sara cameras: the camera's recording folder by its files' names (none is opened)."""
    folder = recordings_folder(cam, defaults, st)
    if not folder:
        return None
    from . import recordings
    return recordings.summary(recordings.index(folder))


def _started(entry, st):
    """When a camera's process began: the launcher wrote it into the pid file when it started the process (every
    version since 2026-10, also of a camera on standby); else what the process says of its uptime; None where it
    does not run or neither says."""
    if not entry:
        return None
    if isinstance(entry.get("started"), (int, float)) and entry["started"] > 0:
        return float(entry["started"])
    if st and isinstance(st.get("uptime"), (int, float)):
        return time.time() - st["uptime"]
    return None


def overlay_text(status):
    """What a camera's window says, on one line and without the camera's address ("Connecting...\nrtsp://..."
    shows it to the person at the window; no reply carries it, masked or not)."""
    text = re.sub(r"\b[a-z][a-z0-9+.-]*://\S*", "", str(status or ""), flags=re.I)
    return " ".join(text.split()) or None


def cmd_cameras(values, defaults, env, cams, as_json):
    from . import activity
    from .api import moment
    chosen = [c for i in values["camera"] for c in cams if c.id == i] if values["camera"] else list(cams)
    running = _running()
    states = _statuses({c.id: running[c.id] for c in chosen if c.id in running})
    w = max([len(c.id) for c in chosen] or [1])
    for cam in chosen:
        st = states.get(cam.id)
        folder = events_folder(cam, defaults, st)
        since = events_since(folder)
        size = str((st or {}).get("video") or "")
        wh = [int(v) for v in size.split("x")] if re.fullmatch(r"\d+x\d+", size) else [None, None]
        playing = st.get("playing") if st else None
        reply = {"ok": True, "camera": cam.id, "name": cam.name, "description": cam.description,
                 "running": cam.id in running, "started": moment(_started(running.get(cam.id), st)),
                 "playing": playing, "width": wh[0], "height": wh[1], "fps": (st or {}).get("fps"),
                 "video_codec": (st or {}).get("video_codec"),
                 "audio_codec": (str(st["audio_codec"]).split()[0] if st and st.get("audio_codec") else None),
                 "held": (st or {}).get("held"),
                 "recorded": _recorded(cam, defaults, st),
                 "events_on_disk": bool(((st or {}).get("activity") or {}).get("dir") or
                                        (folder and activity.day_files(folder, activity.SAMPLES))
                                        or since is not None),
                 "events_since": moment(since),
                 "motion_area": (st or {}).get("motion_area"),
                 "motion_ignore": (st or {}).get("motion_ignore"),
                 "overlay": overlay_text(st.get("status")) if st and not playing else None,
                 "standby": bool(st and st.get("standby"))}
        _put("cameras", reply, as_json, lambda r: camera_line(r, w))
    return 0


# ------------------------------------------------------------------ sara look

def look_dir():
    """Where `sara look` writes when no place is named: memory on Linux, and gone with the session.  What is
    older than LOOK_KEPT_S there is removed, so a program that asks every minute does not fill it."""
    d = os.path.join(runtime_dir(), "look")
    from .util import own_dirs
    own_dirs(d)
    now = time.time()
    with contextlib.suppress(OSError):
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if name.endswith((".jpg", ".part")) and now - os.path.getmtime(p) > LOOK_KEPT_S:
                with contextlib.suppress(OSError):
                    os.remove(p)
    return d


def look_line(cid, w, reply, asked_now):
    """What `sara look` prints for one camera."""
    if not reply.get("ok"):
        return failure_line(reply, w)
    pics = reply.get("stills") or []
    when = (pics[0]["time"][11:] if len(pics) == 1 else
            f"{len(pics)} stills {pics[0]['time'][11:]} to {pics[-1]['time'][11:]}") if pics else "?"
    lines = [f"{cid:<{w}}  {when}  {reply.get('width')}x{reply.get('height')}  "
             f"{max(1, round(reply.get('bytes', 0) / 1024))} kB  {reply.get('path')}"]
    if asked_now and (reply.get("age_seconds") or 0) >= 5:
        lines.append(f"{'':<{w}}  ! its newest picture is {reply['age_seconds']:.0f} s old: the camera is not sending")
    lines += [f"{'':<{w}}  ! {note}" for note in reply.get("notes") or []]
    return "\n".join(lines)


def look_request(values):
    req = {"cmd": "look", "width": values["width"]}
    for k in ("at", "from", "to", "zoom"):
        if values.get(k) is not None:
            req[k] = values[k]
    if values.get("from") is not None:
        req["tiles"] = values["tiles"]
    return req


def _covers(values, held):
    """Does memory (`held`) hold what a look or clip asks for: the moment, or the stretch's beginning?  A still
    of now always.  Asked of a camera that records: a moment memory may have let go of by the time the camera
    is asked (it lets go of a key picture interval at a time) is the recordings' (memory would answer with its
    oldest picture, a little later than the moment)."""
    first = ((held or {}).get("from") or {}).get("t")
    asked = values.get("from") if values.get("from") is not None else values.get("at")
    if asked is None:
        return True
    return first is not None and asked >= first + LET_GO_S


def cmd_look(values, defaults, env, cams, as_json):
    from . import api
    running = _running()
    ids = values["camera"] or [c.id for c in cams if c.id in running]
    if not ids:
        _put("look", api.failure("not_running", "no camera is running (their owner starts them).",
                                 hint="sara cameras"), as_json)
        return 1
    by_id = {c.id: c for c in cams}
    targets = {cid: running[cid] for cid in ids if cid in running}
    states = _statuses(targets)
    asked = values.get("at") is not None or values.get("from") is not None
    replies, folder = {}, None
    if not values.get("o"):
        folder, bad = _folder(values, lambda: (look_dir(), None))
        if bad:
            _put("look", bad, as_json)
            return 2
    together, began = values.get("together"), time.monotonic()
    if together:
        # each camera is asked as `sara look ID` asks it, for a still as wide as its cell, written into Sara's own
        # folder whatever -o and --dir say (they get the picture made of them); recent and PyAV on this path alone
        from . import recent
        whole, values = values, api.Values(values)
        values.given = whole.given
        values["width"] = max(16, whole["width"] // recent._columns(len(ids)))
        parts = look_dir()
    req, name = look_request(values), _name_now()
    http = _over_http()                 # (DOOR is the thread's: asked here, not in ask's threads)

    def ask(cid):
        path = os.path.abspath(os.path.join(parts, f"together-{name}-{cid}.jpg") if together else
                               values.get("o") or os.path.join(folder, f"{cid}-{name}.jpg"))
        st = states.get(cid)
        rec = recordings_folder(by_id[cid], defaults, st)
        if cid in targets and (st is None or not rec or _covers(values, st.get("held"))):
            r = _from_camera("look", cid, control(targets[cid].get("control"), dict(req, path=path),
                                                  timeout=LOOK_ANSWER_S), values, LOOK_ANSWER_S)
            if r["ok"] or r["error"] != "not_held" or not rec:
                # (a camera on standby that connected for this still says so itself: source camera)
                replies[cid] = dict(r, source=r.get("source") or "memory") if r["ok"] else r
                return
        if rec and asked:
            replies[cid] = _from_files("look", cid, rec, values, path, st)
        elif cid not in targets and values["camera"] and not asked and not http:
            replies[cid] = _from_source(cid, by_id[cid], defaults, env, values, path)
        else:
            replies[cid] = _not_running("look", cid, values, rec, http)

    threads = [threading.Thread(target=ask, args=(cid,), daemon=True) for cid in ids]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if together:
        reply = _together(ids, replies, whole, os.path.abspath(whole.get("o") or
                                                               os.path.join(folder, f"together-{name}.jpg")), began)
        _put("look", reply, as_json, lambda r: together_line(r, not asked))
        return api.exit_code([reply])
    w = max(len(k) for k in ids)
    asked_now = not asked
    for cid in ids:
        _put("look", replies[cid], as_json, lambda r: look_line(cid, w, r, asked_now))
    return api.exit_code(replies.values())


def _together(ids, replies, values, path, began):
    """`sara look --together`: the one reply, and the one JPEG at `path`, made of the stills the cameras gave
    (replies by id); a camera that gave none is in `missing`.  Their files are removed, also on a failure."""
    from . import api
    from . import recent
    stills, missing, notes = [], [], []
    try:
        for cid in ids:
            r = replies[cid]
            if r.get("ok"):
                try:
                    stills.append((cid, r, recent.read_jpeg(r["path"])))
                except Exception as e:          # (a file that cannot be read: that camera's failure)
                    r = api.failure("failed", f"its still could not be read: {type(e).__name__}: {e}", cid)
            if not r.get("ok"):
                missing.append({"camera": cid, "error": r["error"], "message": r["message"]})
                continue
            # a camera's own notes, its id before them (where a note begins with it already, as it is)
            notes += [n if n.startswith(f"{cid} ") else f"{cid}: {n}" for n in r.get("notes") or []]
        notes += [f"{m['camera']}: {m['error']}" for m in missing]
        if not stills:
            return api.failure("no_pictures", "No camera gave a still: " + ", ".join(
                f"{m['camera']} {m['error']}" for m in missing) + ".", hint="sara cameras", missing=missing)
        rgb, cols, _ = recent.together([(rgb, cid) for cid, _, rgb in stills], values["width"])
        data = recent.jpeg(rgb)
        try:
            with open(f"{path}.part", "wb") as f:
                f.write(data)
            os.replace(f"{path}.part", path)
        except OSError as e:
            with contextlib.suppress(OSError):
                os.remove(f"{path}.part")
            return api.failure("bad_parameter", f"cannot write {path}: {e.strerror or e}.", missing=missing)
    finally:
        for r in replies.values():
            if r.get("ok") and r.get("path"):
                with contextlib.suppress(OSError):
                    os.remove(r["path"])
    return {"ok": True, "camera": None, "cameras": [cid for cid, _, _ in stills], "path": path, "bytes": len(data),
            "width": int(rgb.shape[1]), "height": int(rgb.shape[0]), "columns": cols,
            "stills": [{"camera": cid, **r["stills"][-1], "source": r.get("source"), "age_seconds": r.get("age_seconds"),
                        "source_width": r.get("source_width"), "source_height": r.get("source_height")}
                       for cid, r, _ in stills],
            "missing": missing, "ms": int((time.monotonic() - began) * 1000), "notes": notes}


def together_line(reply, asked_now):
    """What `sara look --together` prints for a person: one line, then a line for what is to be known."""
    if not reply.get("ok"):
        lines = [failure_line(reply)]
    else:
        n, pics = len(reply["cameras"]), reply["stills"]
        when = max(p["time"] for p in pics)[11:]
        lines = [f"{n} camera{'s' if n != 1 else ''}  {when}  {reply['width']}x{reply['height']}  "
                 f"{max(1, round(reply['bytes'] / 1024))} kB  {reply['path']}"]
        if asked_now:
            lines += [f"! {p['camera']}: its newest picture is {p['age_seconds']:.0f} s old: the camera is not sending"
                      for p in pics if (p.get("age_seconds") or 0) >= 5]
        said = {f"{m['camera']}: {m['error']}" for m in reply["missing"]}
        lines += [f"! {note}" for note in reply["notes"] if note not in said]
    lines += [f"! {m['camera']}: {m['error']}: {m['message']}" for m in reply.get("missing") or []]
    return "\n".join(lines)


# ------------------------------------------------------------------ sara clip

def cache_dir():
    """This user's folder for what can be made again: on disk, not in memory (a clip is hundreds of MB)."""
    return places.cache()


def clip_dir(now=None):
    """Where `sara clip` writes when no place is named -> (folder, None), or (None, why not): the user's cache
    folder on disk ($XDG_RUNTIME_DIR, where stills go, is memory on Linux, and a five-minute copy of an 8 Mbit/s
    camera is 300 MB).  Clips older than CLIPS_KEPT_S are removed there, then the oldest while the others take
    more than CLIPS_MAX_MB, and no clip is made while the disk has less than CLIP_FREE_MB free: a program that
    asks for clips all day does not fill the machine."""
    from . import api
    d = os.path.join(cache_dir(), "clips")
    from .util import own_dirs
    own_dirs(d)
    now = time.time() if now is None else now
    files = []
    with contextlib.suppress(OSError):
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if not name.endswith((".mp4", ".mkv", ".mov", ".part")):
                continue
            with contextlib.suppress(OSError):
                st = os.stat(p)
                if now - st.st_mtime > CLIPS_KEPT_S:
                    os.remove(p)
                else:
                    files.append((st.st_mtime, st.st_size, p))
    total = sum(f[1] for f in files)
    for _, size, p in sorted(files):
        if total <= CLIPS_MAX_MB << 20:
            break
        with contextlib.suppress(OSError):
            os.remove(p)
            total -= size
    with contextlib.suppress(OSError):
        free = shutil.disk_usage(d).free
        if free < CLIP_FREE_MB << 20:
            return None, api.failure("bad_parameter", f"{d} has {free >> 20} MB free: no clip is written there below "
                                                      f"{CLIP_FREE_MB} MB.", hint="sara clip ... -o FILE or --dir DIR")
    return d, None


def clip_wait(req, now=None):
    """Seconds the launcher waits for a clip: more for a longer stretch."""
    now = time.time() if now is None else now
    span = (req.get("to") or now) - req["from"]
    return CLIP_ANSWER_S + CLIP_PER_S * min(max(0.0, span), 900.0)


def clip_line(cid, reply):
    """What `sara clip` prints."""
    if not reply.get("ok"):
        return failure_line(reply)
    a, b = reply["from"]["time"][11:], reply["to"]["time"][11:]
    lines = [f"{cid}  {reply.get('as')}  {a} to {b}  {reply.get('seconds', 0):.1f} s  {reply.get('pictures')} pictures  "
             f"{reply.get('width')}x{reply.get('height')} {reply.get('codec')}  "
             f"{reply.get('bytes', 0) / 1048576:.1f} MB  {reply.get('ms', 0) / 1000:.1f} s to make  {reply.get('path')}"]
    lines += [f"{'':<{len(cid)}}  ! {note}" for note in reply.get("notes") or []]
    return "\n".join(lines)


def clip_request(values):
    req = {"cmd": "clip", "from": values["from"], "as": values["as"]}
    if values.get("to") is not None:
        req["to"] = values["to"]
    if values["as"] != "copy":
        req.update(width=values["width"], speed=values["speed"])
    if values["as"] == "video":
        req["fps"] = values["fps"]
    return req


def cmd_clip(values, defaults, env, cams, as_json):
    from . import api
    cid = values["camera"][0]
    cam = next(c for c in cams if c.id == cid)
    entry = _running().get(cid)
    st = _statuses({cid: entry})[cid] if entry else None
    rec = recordings_folder(cam, defaults, st)
    folder, reply = (None, None) if values.get("o") or not (entry or rec) else _folder(values, clip_dir)
    if reply is None and not (entry or rec):
        reply = _not_running("clip", cid, values)
    elif reply is None:
        req = clip_request(values)
        path = os.path.abspath(values.get("o") or os.path.join(folder, f"{cid}-{_name_now()}-{req['as']}.mp4"))
        if entry and (st is None or not rec or _covers(values, st.get("held"))):
            wait = clip_wait(req)
            reply = _from_camera("clip", cid, control(entry.get("control"), dict(req, path=path), timeout=wait),
                                 values, wait)
            if reply["ok"]:
                goes_on = reply.pop("goes_on", None)
                reply = {**reply, "source": "memory", "hint": _goes_on(cid, values, goes_on)}
            elif reply["error"] == "not_held" and rec:
                reply = None
        if reply is None:
            reply = _from_files("clip", cid, rec, values, path, st)
    _put("clip", reply, as_json, lambda r: clip_line(cid, r))
    return api.exit_code([reply])


# ------------------------------------------------------------------ sara events, sara samples

def option_value(tokens, name):
    """The last value of `name V` / `name=V` in a command line; None without one."""
    value = None
    for i, t in enumerate(tokens):
        if t == name and i + 1 < len(tokens):
            value = tokens[i + 1]
        elif t.startswith(name + "="):
            value = t.split("=", 1)[1]
    return value


def events_folder(cam, defaults, st=None):
    """The folder of a camera's event files: what the running camera says it writes to, else what its options
    in cameras.ini say (camera.py: --events-dir, or events/ under --output-dir or Sara's data folder), else the
    default folder where one is there from an earlier run; None where there is none."""
    from .activity import folder_name
    act = (st or {}).get("activity") or {}
    if act.get("dir"):
        return act["dir"]
    tokens = camera_args(cam, defaults)
    base = option_value(tokens, "--events-dir")
    if base is None and ("--events" in tokens or "--camera-events" in tokens):
        base = os.path.join(option_value(tokens, "--output-dir") or ".", "events")
    folder = os.path.join(DATA, base or "events", folder_name(cam.name))       # (DATA: where cameras run)
    return folder if base or os.path.isdir(folder) else None


def event_line(cid, w, rec, today=None):
    """What `sara events` prints for one record."""
    from . import activity
    today = today or time.strftime("%Y-%m-%d", time.localtime(time.time()))    # time.time: the clock a test sets
    kind, state = rec.get("kind"), rec.get("state")
    when = str(rec.get("time") or "")
    if activity.is_note(rec):
        # a note's words are its writer's: never a control character or an escape sequence into a terminal
        begin = activity.begin_of(rec)
        when = activity.stamp(begin) if isinstance(begin, (int, float)) else when
        when = when[11:] if when.startswith(today) else when
        what = f"{printable(kind, 32)} by {printable(rec.get('by'), 32)}"
        if isinstance(begin, (int, float)) and rec.get("t", begin) - begin >= 0.05:
            what += f", {rec['t'] - begin:.1f} s"
        if rec.get("text"):
            what += f": {printable(rec['text'], 200)}"
        if rec.get("region"):
            what += f"  region {printable(rec['region'], 40)}"
        if rec.get("data"):
            what += f"  {printable(json.dumps(rec['data'], ensure_ascii=False), 200)}"
        return f"{cid:<{w}}  {when}  {what}"
    if state == "end":
        when = activity.stamp(activity.begin_of(rec) or rec.get("t", 0))
    when = when[11:] if when.startswith(today) else when
    if kind == "lost":
        what = f"lost: {rec.get('reason')}"
    elif kind == "back":
        what = f"back after {rec.get('seconds', 0):.0f} s"
    elif state == "begin":
        what = f"{kind} begins"
    elif kind == "motion":
        what = f"motion {rec.get('seconds', 0):.1f} s, found by {rec.get('found_by') or 'sizes'}"
        if rec.get("peak_ratio") is not None:
            what += f", sizes up to {rec['peak_ratio']} times the usual {rec.get('base_bytes')} bytes"
        if rec.get("region"):
            what += f", region {printable(rec['region'], 40)}"
    else:
        what = f"sound {rec.get('seconds', 0):.1f} s, up to {rec.get('peak_dbfs')} dBFS (usual {rec.get('base_dbfs')})"
    if rec.get("more"):
        what += ", goes on (cut at its longest)"
    for note in rec.get("notes") or []:
        what += f" ({note})"
    return f"{cid:<{w}}  {when}  {what}"


def _memory_from(st, now):
    """Where a running camera's memory of events begins: an hour ago, or its start."""
    from . import activity
    return max(now - activity.HOUR_S, now - float(st.get("uptime") or activity.HOUR_S))


def _has_files(folder):
    from . import activity
    return bool(folder and (activity.day_files(folder, activity.EVENTS) or activity.day_files(folder, activity.SAMPLES)))


def cmd_events(values, defaults, env, cams, as_json, config=None):
    from . import api
    from . import activity
    named = values["camera"]
    chosen = [c for i in named for c in cams if c.id == i] if named else list(cams)
    running = _running()
    states = _statuses({c.id: running[c.id] for c in chosen if c.id in running})
    folders = {c.id: events_folder(c, defaults, states.get(c.id)) for c in chosen}
    w = max([len(c.id) for c in chosen] or [1])
    now, kinds, to = time.time(), values["kind"], values["to"]
    tail = values["follow"] or values["wait"] is not None
    if tail:
        have = {cid: f for cid, f in folders.items()
                if f and (_has_files(f) or ((states.get(cid) or {}).get("activity") or {}).get("dir"))}
        missing = [cid for cid in folders if cid not in have]
        if (named and missing) or not have:
            cid = missing[0] if named and len(missing) == 1 else None
            reply = api.failure("not_recorded", (f"{', '.join(missing)} write{'s' if len(missing) == 1 else ''} no "
                                                 f"event files" if named else "no camera writes event files")
                                + ": --follow and --wait read them, and a camera writes them with --events.", cid,
                                hint=_hint("events", cid, "not_recorded", values) if cid else "sara cameras")
            _put("events", reply, as_json)
            return 1
        folders = have
    replies = []
    if not tail or "from" in values.given:
        start = values["from"]
        for cam in chosen:
            cid, st, folder = cam.id, states.get(cam.id), folders.get(cam.id)
            if _has_files(folder):
                reply = {"ok": True, "camera": cid, "from": api.moment(start), "to": api.moment(to or now),
                         "source": "files", "events": activity.read_events(folder, start, to, kinds), "notes": []}
                reply = _limited(reply, values)
                if st is not None and any(r.get("state") == "begin" for r in reply.get("events") or []):
                    # an event goes on: its begin record is in the file, what is known of it since in the camera
                    asked = control(running[cid].get("control"), {"cmd": "events", "from": now, "to": now})
                    reply = _so_far(reply, (asked or {}).get("going_on"))
            elif st is not None:
                begins = _memory_from(st, now)
                if (to or now) < begins:
                    reply = api.failure("not_recorded", f"{cid} writes no event files (--events), and its memory holds "
                                                        f"events since {api.stamp(begins)} only.", cid,
                                        hint=_hint("events", cid, "not_recorded", values))
                elif kinds and not set(kinds) & set(activity.KINDS):
                    # notes alone: memory holds Sara's own records, never a note (and a camera of an older Sara
                    # would refuse a kind it does not know)
                    reply = _limited({"ok": True, "camera": cid, "from": api.moment(max(start, begins)),
                                      "to": api.moment(to or now), "source": "memory", "events": [], "notes": []},
                                     values)
                else:
                    own = [k for k in kinds if k in activity.KINDS] if kinds else None
                    asked = control(running[cid].get("control"),
                                    {"cmd": "events", "from": start, "to": to, "kinds": own})
                    reply = _from_camera("events", cid, asked, values, 3)
                    if reply["ok"]:
                        notes = [] if start >= begins - 60 else [
                            f"{cid} writes no event files (--events): its memory holds events since "
                            f"{api.stamp(begins)} (an hour at most); nothing before that can be searched"]
                        reply = _so_far(_limited({"ok": True, "camera": cid, "from": api.moment(max(start, begins)),
                                                  "to": api.moment(to or now), "source": "memory",
                                                  "events": reply.get("events") or [], "notes": notes}, values),
                                        reply.get("going_on"))
            elif cid in running:
                reply = api.failure("timeout", f"{cid} runs and does not answer.", cid, hint="sara cameras")
            elif named:
                reply = api.failure("not_recorded", f"{cid} is not running and writes no event files (--events).", cid,
                                    hint="sara cameras")
            else:
                continue
            replies.append(reply)
        if as_json:
            for r in replies:
                _put("events", r, True)
        elif values.get("count"):
            for r in replies:
                print(count_line(r, w) if r["ok"] else failure_line(r, w))
                for note in (r.get("notes") or []) if r["ok"] else []:
                    print(f"{r['camera']:<{w}}  ! {note}")
        else:
            found = sorted(((rec["t"], r["camera"], rec) for r in replies if r["ok"] for rec in r["events"]),
                           key=lambda x: (x[0], x[1]))
            for _, cid, rec in found:
                print(event_line(cid, w, rec), flush=True)
            for r in replies:
                if not r["ok"]:
                    print(failure_line(r, w))
                else:
                    for note in r["notes"]:
                        print(f"{r['camera']:<{w}}  ! {note}")
                    if r.get("hint"):
                        print(f"{r['camera']:<{w}}  ! {r['found'] - len(r['events'])} older records left out "
                              f"(--limit {values['limit']}): {r['hint']}")
        if not tail:
            return api.exit_code(replies)

    def show(cid, rec):
        _put("events", {"ok": True, "camera": cid, "events": [rec]}, as_json, lambda r: event_line(cid, w, rec))

    def joined():
        """Every camera that writes event files now, also one put into cameras.ini since this began."""
        try:
            defaults, _, cams = load(config, quiet=True)
        except SystemExit:                              # (being edited: the next look reads it)
            return {}
        running = _running()
        states = _statuses({c.id: running[c.id] for c in cams if c.id in running and c.id not in folders})
        found = {c.id: events_folder(c, defaults, states.get(c.id)) for c in cams if c.id not in folders}
        return {cid: f for cid, f in found.items() if _has_files(f)}

    try:
        rc = tail_events(folders, kinds, values["wait"], show, sleep=getattr(DOOR, "sleep", None) or time.sleep,
                         joined=None if named or config is None else joined)
    except KeyboardInterrupt:
        return 0
    if rc:
        cid = named[0] if len(named) == 1 else None
        # the hint is the same question again: the cameras and the kinds as asked (as given: `lost` still means
        # `back` too), and the wait
        again = ["sara events", *named] + ([f"--kind {','.join(kinds)}"] if kinds else []) + [f"--wait {values['wait']:g}"]
        _put("events", api.failure("timeout", f"no new record in {values['wait']:g} s.", cid, hint=" ".join(again)),
             as_json)
    return rc


def _so_far(reply, going_on):
    """A search's reply with `so_far` in the begin record of each event that still goes on: what the running camera
    knows of it now (activity.Activity.going_on; a camera of an older Sara tells none, and the records stay as
    they are)."""
    known = {(g.get("kind"), (g.get("from") or {}).get("t")): g.get("so_far")
             for g in going_on or [] if isinstance(g, dict) and isinstance(g.get("so_far"), dict)}
    if not known or "events" not in reply:
        return reply

    def with_it(rec):
        got = known.get((rec.get("kind"), (rec.get("from") or {}).get("t"))) if rec.get("state") == "begin" else None
        return dict(rec, so_far=got) if got else rec
    return dict(reply, events=[with_it(r) for r in reply["events"]])


def _limited(reply, values):
    """A search's reply with at most --limit records, the newest (an agent asks for the latest; the ones before
    are a call away): `found` says how many there were, `hint` is the call that gives the ones before (records
    of the same moment are kept together, so nothing falls between the two calls)."""
    recs, limit = reply["events"], values.get("limit") or len(reply["events"]) or 1
    reply = dict(reply, found=len(recs), hint=None)
    if values.get("count"):
        return _counted(reply)
    if len(recs) > limit:
        cut = recs[-limit]["t"]
        kept = [r for r in recs if r["t"] >= cut]
        reply["events"] = kept
        words = [f"sara events {reply['camera']}", f"--from {values['from']:.3f}", f"--to {cut - 0.001:.3f}"]
        if values.get("kind"):
            words.append(f"--kind {','.join(values['kind'])}")
        if "limit" in values.given:
            words.append(f"--limit {values['limit']}")
        reply["hint"] = " ".join(words)
    return reply


def _counted(reply):
    """`--count`: how many, not what: `counts` by kind (Sara's four first, then notes' kinds by name; only kinds
    that came) and `last`, the newest counted record's moment, in place of `events`."""
    from . import api
    from . import activity
    recs = reply.pop("events")
    counts = {}
    for r in recs:
        counts[r.get("kind")] = counts.get(r.get("kind"), 0) + 1
    order = list(activity.KINDS) + sorted(k for k in counts if k not in activity.KINDS)
    reply["counts"] = {k: counts[k] for k in order if k in counts}
    reply["last"] = api.moment(max(r["t"] for r in recs)) if recs else None
    return reply


def count_line(r, w):
    """What `sara events --count` prints for one camera."""
    counts = ", ".join(f"{k} {n}" for k, n in r["counts"].items()) or "nothing"
    return f"{r['camera']:<{w}}  {counts}" + (f"  (last {r['last']['time'][11:19]})" if r.get("last") else "")


def tail_events(folders, kinds, wait, show, clock=time.time, sleep=time.sleep, joined=None):
    """Print the records appended to the camera's event files from now on.  `wait`: None to go on until
    Ctrl-C (--follow); else return 0 after the first record, 1 when `wait` seconds (0: no end) have gone
    by without one.  Every day's file is watched, and one that comes later from its first line: a record is filed
    under the day of its own time, the end of an event is written seconds after it (activity.QUIET_S), and a
    note can be about any day (one about yesterday goes into yesterday's file).  `joined()`, asked every
    EVENTS_JOIN_S: the folders of cameras that have come since; what they wrote since the last time it was asked is
    new too.  Without it a camera added while a program followed them all was never heard of (Diane, 2026-12-29)."""
    from . import activity

    def paths(now):
        found = {(cid, path) for cid, f in folders.items() for path in activity.day_files(f, activity.EVENTS)}
        return found | {(cid, os.path.join(f, f"{activity.day_of(now)}.{activity.EVENTS}")) for cid, f in folders.items()}

    t0 = clock()
    pos = {}
    for key in paths(t0):
        try:
            pos[key] = os.path.getsize(key[1])
        except OSError:
            pos[key] = 0
    asked, since = t0, {}                       # since: {a camera that came later: its records from then on are new}
    while True:
        if joined and clock() - asked >= EVENTS_JOIN_S:
            for cid, folder in joined().items():
                folders[cid], since[cid] = folder, asked
            asked = clock()
        for key in sorted(paths(clock())):
            cid, path = key
            off = pos.setdefault(key, 0)
            try:
                with open(path, "rb") as f:
                    f.seek(off)
                    data = f.read()
            except OSError:
                continue
            done = data.rfind(b"\n") + 1           # a line still being written is read next time
            pos[key] = off + done
            for line in data[:done].splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if (rec.get("to") or rec).get("t", 0) < since.get(cid, 0):
                    continue
                if activity.wants(rec, kinds):
                    show(cid, rec)
                    if wait is not None:
                        return 0
        if wait and clock() - t0 >= wait:
            return 1
        sleep(EVENTS_POLL_S)


def sample_lines(r):
    """What `sara samples` prints."""
    rows = r["samples"]
    if not rows:
        return f"{r['camera']}  no samples from {r['from']['time']} to {r['to']['time'][11:]}"
    out = [f"{r['camera']}  {rows[0]['time']} to {rows[-1]['time'][11:]}  {len(rows)} s",
           f"{'time':<10}  {'pictures':>8}  {'key bytes':>9}  {'other bytes':>11}  {'largest':>7}  {'dBFS':>6}  "
           f"{'cells':>5}"]
    for s in rows:
        a = "" if s.get("sound_dbfs") is None else f"{s['sound_dbfs']:.1f}"
        c = "" if s.get("changed_cells") is None else str(s["changed_cells"])
        big = "" if s.get("largest_other_bytes") is None else str(s["largest_other_bytes"])
        out.append(f"{s['time'][11:]:<10}  {s['pictures']:>8}  {s['key_bytes']:>9}  {s['other_bytes']:>11}  "
                   f"{big:>7}  {a:>6}  {c:>5}".rstrip())
    out += [f"! {note}" for note in r["notes"]]
    return "\n".join(out)


def cmd_samples(values, defaults, env, cams, as_json):
    from . import api
    from . import activity
    cid = values["camera"][0]
    cam = next(c for c in cams if c.id == cid)
    entry = _running().get(cid)
    st = _statuses({cid: entry})[cid] if entry else None
    folder = events_folder(cam, defaults, st)
    on_disk = bool(folder and activity.day_files(folder, activity.SAMPLES))
    now, start, to = time.time(), values["from"], values["to"]
    reply, notes = None, []
    if not on_disk and entry and st is None:
        reply = api.failure("timeout", f"{cid} runs and does not answer.", cid, hint="sara cameras")
    elif not on_disk and st is None:
        reply = api.failure("not_recorded", f"{cid} is not running and writes no sample files (--events).", cid,
                            hint="sara cameras")
    else:
        rows = activity.read_samples(folder, start, to) if on_disk else []
        if not on_disk and (to or now) < _memory_from(st, now):
            reply = api.failure("not_recorded", f"{cid} writes no sample files (--events), and its memory holds the "
                                                f"seconds since {api.stamp(_memory_from(st, now))} only.", cid,
                                hint=_hint("samples", cid, "not_recorded", values))
        elif st is not None:
            # a running camera's memory: the minute it is counting is in no file yet (one line a minute)
            asked = _from_camera("samples", cid, control(entry.get("control"), {"cmd": "samples", "from": start,
                                                                              "to": to}), values, 3)
            if asked["ok"]:
                got = {r["t"]: r for r in rows}
                got.update({r["t"]: r for r in asked.get("samples") or []})
                rows = [got[t] for t in sorted(got)]
                if not on_disk and start < _memory_from(st, now) - 60:
                    notes.append(f"{cid} writes no sample files (--events): its memory holds the seconds since "
                                 f"{api.stamp(_memory_from(st, now))} (an hour at most)")
            elif not on_disk:
                reply = asked
        if reply is None:
            reply = {"ok": True, "camera": cid, "from": api.moment(rows[0]["t"] if rows else start),
                     "to": api.moment(rows[-1]["t"] if rows else (to or now)),
                     "source": "files" if on_disk else "memory", "samples": rows, "notes": notes}
    _put("samples", reply, as_json, sample_lines)
    return api.exit_code([reply])


# ------------------------------------------------------------------ sara stream

def stream_line(cid, reply):
    """What `sara stream` says on standard error for a person: when it begins and when it ends."""
    if not reply.get("ok"):
        return failure_line(reply)
    if "ended" in reply:
        last = (reply.get("to") or {}).get("time") or "-"
        return f"{cid}  stream ended ({reply['ended']}) after {reply['pictures']} pictures, the last of {last}: " \
               f"{reply['message']}"
    s = reply["start"]
    lines = [f"{cid}  stream from {s['time']}  {reply['codec']} {reply['width']}x{reply['height']}  "
             f"(a picture's t = {s['t']:.3f} + its timestamp)"]
    return "\n".join(lines + [f"{cid}  ! {note}" for note in reply.get("notes") or []])


CLOSED = "the reader closed its end of the stream"


class _Leave(Exception):
    """sara stream is to end now: its reader told it so (SIGINT, SIGTERM)."""


class _Closed(Exception):
    """The reader closed its end of sara stream's standard output."""


def start_apart(thread):
    """Start a thread that takes none of the signals `sara stream` is ended with -> the thread.  Python answers a
    signal in the main thread, but the system hands one that was sent to the process to any thread that does not
    block it, and a main thread that waits for the camera's next picture is not woken by a signal another thread
    took: the stream went on until the camera sent something.  (Two signals at once: the main thread is given the
    first, a second thread the other, and the one that runs first takes both.  4 of 16 Linux jobs on GitHub's
    runners left a stream open that way, and 13 of 40 runs on a busy two-core machine, 2026-12-13.)  A thread
    starts with the mask of the one that starts it."""
    if not hasattr(signal, "pthread_sigmask"):
        thread.start()
        return thread
    old = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM, signal.SIGALRM})
    try:
        thread.start()
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)
    return thread


class _Stopper:
    """SIGINT and SIGTERM end `sara stream` as its reader means them: between two pictures, never inside one (a
    reader of the Matroska stream sees it end after a whole picture), with its last line.  A signal that comes
    while a picture is being written lets that write finish; one that the reader does not take within LEAVE_S
    (it has stopped reading) is cut off then.  A SIGINT that the caller had ignored (a background job of a
    script) stays ignored.  Signals after the first change nothing: Ctrl-C in a terminal reaches a reader and its
    `sara stream` at once, and a reader that ends its stream with SIGTERM then sends a second.
    Windows has no such signals: Ctrl-C and Ctrl-Break (CTRL_C_EVENT, CTRL_BREAK_EVENT) do the same there, taken
    by a console handler of its own (it runs on a thread of the system's, also while the reading thread waits in a
    read or a write, which a Python signal handler would wait for); its SIGTERM is TerminateProcess, which no
    program sees."""
    LEAVE_S = 2.0

    def __init__(self):
        self.asked, self.message, self.writing, self.old, self.done = None, "", False, {}, False
        self.f, self.thread, self._console = None, threading.get_native_id(), None
        # Windows: deciding to cancel the main thread's I/O and the cancel are one step against the main thread's
        # changes of `done` and `writing` (CancelSynchronousIo hits whatever I/O that thread is in at the moment:
        # after restore() its next write or open, in a picture's write a part of it).  Never held across an I/O or
        # a sleep: a cancel must reach the read it is meant for.
        self.lock = threading.Lock()

    def set_writing(self, value):
        """(The main thread) a picture's write begins (True) or has ended (False)."""
        with self.lock:
            self.writing = value

    def leave(self, f, message):
        """End the stream after the picture being written: no more is read from the camera (`f`, the stream's
        connection: its read ends)."""
        self.asked, self.message = "leave", message
        self._stop_reading(f)

    def _stop_reading(self, f):
        with contextlib.suppress(OSError, AttributeError, ValueError):
            if f.s is not None:
                f.s.shutdown(socket.SHUT_RD)
        if WINDOWS and f is not None:
            # a read that waits is not ended by a shutdown there: its I/O is cancelled, again until the stream has
            # ended (a cancel that comes between two reads finds none)
            start_apart(threading.Thread(target=self._cancel_reads, args=(f,), daemon=True))

    def _cancel_reads(self, f):
        while True:
            with self.lock:
                if self.done:
                    return
                if not self.writing:            # (a picture being written is written whole)
                    _win_cancel(self.thread, f.s.fileno() if f.s is not None else _handle_of(f.f))
            time.sleep(0.25)

    def when(self, event, f, message):
        """(A thread of its own) sara serve: when `event` (its stop) is set, the stream ends."""
        while not self.done:
            if event.wait(0.25):
                return self.leave(f, message)

    def watch(self, fd, f):
        """(A thread of its own) a reader that closes its end of the pipe ends the stream at once, also while the
        camera sends nothing (a reconnect): it would hold one of the camera's few streams until the next picture.
        poll() reports it on Linux; macOS' poll() does not (its kqueue does: EV_EOF); Windows tells the pipe's state
        (closing) to whoever asks; where none is, the next write does."""
        import select
        if WINDOWS:
            return self._watch_windows(fd, f)
        if hasattr(select, "kqueue"):
            return self._watch_kqueue(fd, f)
        if not hasattr(select, "poll"):
            return
        p = select.poll()
        p.register(fd, 0)                       # (POLLERR and POLLHUP come without being asked for)
        while not self.done:
            try:
                ready = p.poll(250)
            except (OSError, ValueError):
                return
            if any(ev & (select.POLLERR | select.POLLHUP | select.POLLNVAL) for _, ev in ready):
                return self.leave(f, CLOSED)

    def _watch_kqueue(self, fd, f):
        import select
        try:
            kq = select.kqueue()
            # (EV_CLEAR: told when the pipe's state changes, not all the time it can be written)
            changes = [select.kevent(fd, filter=select.KQ_FILTER_WRITE, flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR)]
        except (OSError, ValueError):
            return
        try:
            while not self.done:
                try:
                    events, changes = kq.control(changes, 4, 0.25), None
                except (OSError, ValueError):
                    return
                if any(e.flags & (select.KQ_EV_EOF | select.KQ_EV_ERROR) for e in events):
                    return self.leave(f, CLOSED)
        finally:
            kq.close()

    def _watch_windows(self, fd, f):
        h = _handle_of_fd(fd)
        if h is None or _pipe_closing(h) is None:      # (not a pipe: a file, which no reader closes)
            return
        while not self.done:
            if _pipe_closing(h):
                return self.leave(f, CLOSED)
            time.sleep(0.25)

    def install(self):
        if threading.current_thread() is not threading.main_thread():
            return self
        if WINDOWS:
            return self._install_console()
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM):
            old = signal.getsignal(sig)
            if sig == signal.SIGINT and old == signal.SIG_IGN:
                continue
            self.old[sig] = old
            signal.signal(sig, self._signal)
        return self

    def _signal(self, sig, frame):
        if sig == signal.SIGALRM:
            if self.writing:
                raise _Leave()
            return
        if self.asked:      # a second one (a terminal's Ctrl-C reaches the reader and sara stream, and the reader
            return          # sends SIGTERM too): the first ends the stream (a traceback and no last line, 2026-12-12)
        self.asked = signal.Signals(sig).name
        self.message = f"the reader ended the stream ({self.asked})"
        if not self.writing:
            raise _Leave()
        signal.setitimer(signal.ITIMER_REAL, self.LEAVE_S)

    def _install_console(self):
        """Windows: Ctrl-C and Ctrl-Break as SIGINT and SIGTERM elsewhere (a Ctrl-C the caller had turned off, as
        CREATE_NEW_PROCESS_GROUP does, stays off: the system does not send it)."""
        import ctypes
        from ctypes import wintypes
        names = {0: "SIGINT", 1: "SIGBREAK"}            # CTRL_C_EVENT, CTRL_BREAK_EVENT

        def handler(kind):
            if kind not in names:
                return False                            # (closing the console, logging off: as before)
            if not self.asked and not self.done:
                self.asked = names[kind]
                self.message = f"the reader ended the stream ({self.asked})"
                if self.writing:
                    threading.Timer(self.LEAVE_S, self._cut_write).start()
                elif self.f is not None:
                    self._stop_reading(self.f)
            return True                                 # (taken: no KeyboardInterrupt, no end of the process)

        self._console = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(handler)
        if not ctypes.windll.kernel32.SetConsoleCtrlHandler(self._console, True):
            self._console = None
        return self

    def _cut_write(self):
        """Windows, LEAVE_S after a Ctrl-C that came while a picture was being written: the reader took nothing
        since, and the write is cancelled."""
        with self.lock:
            if self.writing and not self.done:
                _win_cancel(self.thread)

    def check(self):
        if self.asked:
            raise _Leave(self.message)

    def restore(self):
        with self.lock:                         # (a cancel in flight ends first; none begins after this)
            self.done = True
        if getattr(signal, "SIGALRM", None) in self.old:
            signal.setitimer(signal.ITIMER_REAL, 0)
        for sig, old in self.old.items():
            # after a reader's signal, one more until the process has ended would kill it before its last line
            signal.signal(sig, signal.SIG_IGN if self.asked in ("SIGINT", "SIGTERM") and sig != signal.SIGALRM
                          else old)
        self.old = {}
        # (Windows: the console handler stays until the process has ended, and takes a second Ctrl-C as the first)


def _handle_of(f):
    """Windows: the handle of a file object; None."""
    try:
        return _handle_of_fd(f.fileno())
    except (OSError, ValueError, AttributeError):
        return None


def _handle_of_fd(fd):
    try:
        import msvcrt
        return msvcrt.get_osfhandle(fd)
    except (OSError, ValueError, ImportError):
        return None


def _win_cancel(thread_id=None, handle=None):
    """Windows: cancel the I/O a thread waits in (CancelSynchronousIo), and the I/O of a handle (CancelIoEx: a
    socket's)."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if handle is not None:
        k32.CancelIoEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        k32.CancelIoEx(handle, None)
    if thread_id is not None:
        k32.OpenThread.restype = wintypes.HANDLE
        k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CancelSynchronousIo.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        t = k32.OpenThread(0x0001, False, thread_id)      # THREAD_TERMINATE: what CancelSynchronousIo needs
        if t:
            k32.CancelSynchronousIo(t)
            k32.CloseHandle(t)


def _pipe_closing(handle):
    """Windows: has the reader of this pipe closed its end -> True/False; None where the handle is no pipe or
    cannot be asked (NtQueryInformationFile, FilePipeLocalInformation: its NamedPipeState)."""
    import ctypes
    from ctypes import wintypes

    class IoStatus(ctypes.Structure):
        _fields_ = [("status", ctypes.c_void_p), ("information", ctypes.c_void_p)]
    info = (wintypes.ULONG * 10)()      # FILE_PIPE_LOCAL_INFORMATION: ten ULONGs, NamedPipeState the ninth
    io = IoStatus()
    nt = ctypes.WinDLL("ntdll")
    nt.NtQueryInformationFile.restype = ctypes.c_long
    nt.NtQueryInformationFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG,
                                          ctypes.c_int]
    status = nt.NtQueryInformationFile(handle, ctypes.byref(io), info, ctypes.sizeof(info), 24)
    if status != 0:
        # STATUS_PIPE_DISCONNECTED, STATUS_PIPE_CLOSING, STATUS_PIPE_BROKEN: the reader went; anything else (not a
        # pipe, no right to ask) says nothing
        return True if (status & 0xFFFFFFFF) in (0xC00000B0, 0xC00000B1, 0xC000014B) else None
    return info[8] in (1, 4)            # FILE_PIPE_DISCONNECTED_STATE, FILE_PIPE_CLOSING_STATE


def _fileno(f):
    try:
        return f.fileno()
    except (OSError, ValueError, AttributeError):
        return None


def _cut_off(cid):
    """The end of a stream the camera gave no reason for: its process went, or it runs and cut the stream off (a
    reader that took nothing for relay.SEND_S, 30 s, after it fell behind)."""
    if cid in _running():
        return {"ended": "fell_behind", "message": "the camera cut the stream off: its reader took nothing for 30 s; "
                                                   "open the stream again"}
    return {"ended": "stopped", "message": "the camera's process ended"}


def cmd_stream(values, defaults, env, cams, as_json):
    """The camera's video on standard output (or where DOOR.video writes: sara serve), its first and last line
    on standard error (or DOOR.emit).  However it ends, it ends with its last line and exit 0: the camera ended it
    (its reason), or its reader did (`closed`: SIGINT, SIGTERM, or the reader closed its end of the pipe)."""
    from . import api
    from . import relay
    cid = values["camera"][0]
    out = getattr(DOOR, "video", None)

    def say(reply):
        _put("stream", reply, as_json, lambda r: stream_line(cid, r))

    stdout = out is None
    if stdout:
        out = sys.stdout.buffer
        if out.isatty():
            say(api.failure("bad_parameter", "sara stream writes video to standard output: give it to a program "
                                             "(`sara stream ID | ffplay -`) or a file (`> ID.mkv`), not a terminal.",
                            cid, hint=f"sara api stream"))
            return 2
    stop = _Stopper().install() if stdout else _Stopper()
    f, end, start, pictures, last_ms = None, None, None, 0, None
    try:
        try:
            entry = _running().get(cid)
            if not entry:
                say(_not_running("stream", cid, values))
                return 1
            req = {"cmd": "stream"}
            if values.get("from") is not None:
                req["from"] = values["from"]
            reply, f = control_stream(entry.get("control"), req)
            if f is None:
                reply = _from_camera("stream", cid, reply, values, STREAM_WAIT_S)
                say(reply)
                return api.exit_code([reply])
            stop.f = f
            start = reply["start"]
            say({"ok": True, "camera": cid, "start": api.moment(start),
                 **{k: reply[k] for k in ("codec", "width", "height", "notes")}})
            stopping = getattr(DOOR, "stopping", None)
            if stopping is not None:            # sara serve: its stop ends the stream as a reader's signal does
                start_apart(threading.Thread(target=stop.when, args=(stopping, f, "sara serve was stopped"),
                                             daemon=True))
            elif stdout and _fileno(out) is not None:
                start_apart(threading.Thread(target=stop.watch, args=(_fileno(out), f), daemon=True))
            first = True
            for kind, body in relay.read_pieces(f):
                if kind == "E":
                    end = body
                    break
                stop.set_writing(True)
                try:
                    out.write(body)
                    out.flush()
                except (OSError, ValueError):
                    if stop.asked:              # (Windows: a write cut off LEAVE_S after a Ctrl-C)
                        raise _Leave(stop.message)
                    raise _Closed()
                stop.set_writing(False)
                if first:
                    first = False                       # (the first piece is the header)
                else:
                    pictures += 1
                    last_ms = relay.cluster_ms(body)
                stop.check()
            if stop.asked:
                raise _Leave(stop.message)
            if end is None:
                end = _cut_off(cid)
        except _Leave as e:
            stop.set_writing(False)
            end = {"ended": "closed", "message": str(e) or stop.message}
        except _Closed:
            stop.set_writing(False)
            end = {"ended": "closed", "message": CLOSED}
        except KeyboardInterrupt:               # (Windows: Ctrl-C, where _Stopper has no signals to take)
            end = {"ended": "closed", "message": "the reader ended the stream (SIGINT)"}
        except (ValueError, OSError):           # (the camera's side: its process went, or it cut the stream off)
            end = {"ended": "closed", "message": stop.message} if stop.asked else _cut_off(cid)
    finally:
        stop.restore()
        if f is not None:
            f.close()
    if stdout:
        with contextlib.suppress(OSError, ValueError):
            # the pipe is closed here (the reader sees the stream's end at once), and Python's own flush at exit
            # finds nothing to say "Broken pipe" about
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, sys.stdout.fileno())
            if null != sys.stdout.fileno():
                os.close(null)
    if end.get("to") is None and last_ms is not None and start is not None:
        end["to"] = start + last_ms / 1000.0
    if end["ended"] != "closed" and "pictures" in end:
        pictures = end["pictures"]
    with contextlib.suppress(OSError, ValueError):      # (standard error may have gone with the reader)
        say({"ok": True, "camera": cid, "ended": end["ended"], "message": end["message"],
             "to": api.moment(end.get("to")), "pictures": pictures})
    return 0


# ------------------------------------------------------------------ sara note

def note_folder(cam, defaults, st=None):
    """The folder a note of this camera goes into: the one the running camera writes its events to, else the one
    its options in cameras.ini make it write to (--events, --events-dir); None where it writes none (a folder an
    earlier run left is no permission to write: the owner turned the files off)."""
    act = (st or {}).get("activity") or {}
    if act.get("dir"):
        return act["dir"]
    tokens = camera_args(cam, defaults)
    if option_value(tokens, "--events-dir") is None and not {"--events", "--camera-events"} & set(tokens):
        return None
    return events_folder(cam, defaults)


def note_line(cid, reply):
    """What `sara note` prints for a person: the record as `sara events` prints it."""
    return "written: " + event_line(cid, len(cid), reply["note"]).strip()


def cmd_note(values, defaults, env, cams, as_json, config=None):
    from . import api
    from . import activity
    from . import keep
    cid = values["camera"][0]
    cam = next(c for c in cams if c.id == cid)
    entry = _running().get(cid)
    st = _statuses({cid: entry})[cid] if entry else None
    if (entry or {}).get("mode") == STANDBY:
        reply = api.failure("not_recorded", f"{cid} is on standby and writes no event files, and a note goes into "
                                            f"them: a camera that runs with --events in its opts takes notes.", cid,
                            hint="sara cameras")
        _put("note", reply, as_json)
        return api.exit_code([reply])
    folder = note_folder(cam, defaults, st)
    now = time.time()
    if not folder:
        reply = api.failure("not_recorded", f"{cid} writes no event files, and a note goes into them: its owner turns "
                                            f"them on with --events in its opts.", cid, hint="sara cameras")
        _put("note", reply, as_json)
        return api.exit_code([reply])
    if values["at"] is not None:
        start = end = values["at"]
    elif values["from"] is not None:
        start, end = values["from"], values["to"] if values["to"] is not None else now
    else:
        start = end = now
    rule = keep.rule_of(config, cid) if config else None          # (a rule by days keeps the event files)
    rec, why = activity.make_note(values["kind"], values["by"], start, end, now, region=values["region"],
                                  text=values["text"], data=values["data"], days=(rule or {}).get("days"))
    if rec is None:
        reply = api.failure("bad_parameter", why[0].upper() + why[1:] + ".", cid, hint="sara api note")
    else:
        trouble = activity.write_note(folder, rec)
        if trouble == "busy":
            reply = api.failure("busy", f"{cid} has taken {activity.notes_per_s()} notes in the last second, all it "
                                        f"takes; ask again in a second.", cid)
        elif trouble:
            reply = api.failure("failed", f"the note could not be written into {cid}'s event files: {trouble}.", cid)
        else:
            reply = {"ok": True, "camera": cid, "note": rec}
    _put("note", reply, as_json, lambda r: note_line(cid, r))
    return api.exit_code([reply])


# ------------------------------------------------------------------ sara keep

def keep_folders(cam, defaults, st=None):
    """{"recording folder": path, "events folder": path or None} of a camera, absolute, there or not yet: what the
    running camera says it uses, else what camera.py makes of its options in cameras.ini (recordings_folder,
    events_folder).  What `sara keep` and its rule act on (keep.py)."""
    from .activity import folder_name
    rec = (st or {}).get("recordings")
    if not rec:
        tokens = camera_args(cam, defaults)
        base = option_value(tokens, "--recording-dir") or option_value(tokens, "--output-dir") or places.videos()
        rec = os.path.join(DATA, base, folder_name(cam.name))         # (DATA: where cameras run)
    ev = events_folder(cam, defaults, st)
    return {"recording folder": os.path.abspath(rec), "events folder": os.path.abspath(ev) if ev else None}


def _stored_text(what, s):
    if not s:
        return ""
    a, b = s["from"]["time"][:16], s["to"]["time"][:16]
    return f"{what} {a} to {b[11:] if a[:10] == b[:10] else b} ({s['files']} files, {_bytes_text(s['bytes'])})"


def _bytes_text(n):
    """As `sara cameras` says it (gigabytes and megabytes of 2^30 and 2^20 bytes, keep.GB)."""
    return f"{n / 1073741824:.1f} GB" if n >= 1073741824 else f"{n / 1048576:.1f} MB" if n >= 1048576 else \
        f"{max(1, round(n / 1024))} kB"


def _rule_text(r):
    parts = ([f"{r['days']} days"] if r.get("days") is not None else []) + \
            ([f"at most {r['gb']:g} GB"] if r.get("gb") is not None else [])
    return "keeps " + ", ".join(parts) if parts else "no rule (recordings stay, event files 30 days)"


def keep_line(cid, w, r):
    """What `sara keep` prints for a person."""
    gone = ", ".join(x for x in (_stored_text("recordings", r.get("recordings_deleted")),
                                 _stored_text("event files", r.get("event_files_deleted"))) if x)
    step = r["step"]
    rule = _rule_text(r)
    head = f"{cid:<{w}}  " + (f"a rule of {rule[6:]}" if step in ("confirm", "dry") and rule.startswith("keeps ")
                              else rule)
    if step == "confirm":
        out = f"{head}: would delete {gone or 'nothing here'}. Nothing is set or deleted yet; to do it: {r['hint']}"
    elif step == "dry":
        out = f"{head}: would delete {gone or 'nothing now'} (--dry: nothing set or deleted)"
    else:
        out = head + (f" (set now): deleted {gone}" if step == "set" and gone else " (set now)" if step == "set" else "")
        held = "  ".join(x for x in (_stored_text("recordings", r.get("recorded")),
                                     _stored_text("event files", r.get("event_files"))) if x)
        out += f"  {held}" if held else ""
    if r.get("refused"):
        out += f"  REFUSED: {r['refused']}"
    return out + "".join(f"  ({n})" for n in r.get("notes") or [])


def keep_hint(values):
    """The same call with --yes (what a confirm's hint says)."""
    from . import api
    words = ["sara", "keep", *values["camera"]]
    for name in ("days", "gb"):
        if values[name] is not None:
            words += [api.flag_text(api.param("keep", name)), f"{values[name]:g}"]
    return " ".join(words + [api.flag_text(api.param("keep", "yes"))])


def _event_files(folder):
    """`event_files` of sara keep: what a camera's day files hold."""
    from . import keep
    items = keep.event_items(keep._real(folder))[0] if folder else []
    s = keep.held(items)
    since = events_since(folder) if items else None
    if s and since is not None:
        from .api import moment
        s["from"] = moment(max(since, s["from"]["t"]))
    return s


def cmd_keep(values, defaults, env, cams, as_json, config=None):
    from . import api
    from . import keep
    from . import recordings
    config = config or INI
    chosen = [c for i in values["camera"] for c in cams if c.id == i] if values["camera"] else list(cams)
    running = {k: v for k, v in _running().items() if launched_with(v, config)}   # (not one of another file)
    states = _statuses({c.id: running[c.id] for c in cams if c.id in running})
    folders = {c.id: keep_folders(c, defaults, states.get(c.id)) for c in cams}
    setting = values["days"] is not None or values["gb"] is not None or bool(values["none"])
    asked = None if values["none"] else {"days": values["days"], "gb": values["gb"]}
    now = time.time()
    w = max([len(c.id) for c in chosen] or [1])
    lines = []
    for cam in chosen:
        f = folders[cam.id]
        others = {k: v for k, v in folders.items() if k != cam.id}
        why = keep.refusal(cam.id, f, others)
        rule = (keep.valid(asked) if asked else None) if setting else keep.rule_of(config, cam.id)
        if setting and why and not values["none"]:
            lines.append(api.failure("refused", f"Sara will not delete {cam.id}'s files: {why}; no rule is set.",
                                     cam.id, hint="sara keep"))
            continue
        todo = keep.plan(rule, f["recording folder"], f["events folder"], now) \
            if rule and not why and (setting or values["dry"]) else []
        lines.append({"camera": cam.id, "rule": rule, "why": why, "folders": f, "todo": todo, "others": others})
    ok = [x for x in lines if "rule" in x]
    confirm = setting and not values["yes"] and any(x["todo"] for x in ok)
    step = "read" if not setting and not values["dry"] else "dry" if values["dry"] else \
        "confirm" if confirm else "set"
    if step == "set" and ok:
        err = _write_rules(config, ok, asked, now)
        if err is not None and err.errno == errno.ENOSPC and any(x["todo"] for x in ok):
            for x in ok:                    # a full disk: the room first (the deletion was asked for), then the rule
                if x["todo"]:
                    x["todo"] = _deleted(config, x, now)
            err = _write_rules(config, ok, asked, now)
        if err is not None:
            for i, x in enumerate(lines):
                if "rule" in x:
                    went = len(x["todo"]) if x.get("done") else 0
                    lines[i] = api.failure("failed", f"the rule could not be written to {keep.rules_path()}: "
                                                     f"{err.strerror or err}" + (f"; {went} files were deleted to "
                                                     f"make room" if went else "; nothing was deleted") + ".",
                                           x["camera"])
            ok = []
        for x in ok:
            if x["todo"] and not x.get("done"):
                x["todo"] = _deleted(config, x, now)
    for n, x in enumerate(lines):
        if "rule" not in x:
            _put("keep", x, as_json)
            continue
        f, rule, todo = x["folders"], x["rule"], x["todo"]
        recs = [i for i, _ in todo if i.kind == "recording"]
        days = [i for i, _ in todo if i.kind == "events"]
        notes = list(x.get("notes", []))
        if rule and rule.get("days") is None:
            notes.append("event files are kept 30 days (SARA_EVENTS_DAYS) without a rule by days")
        reply = {"ok": True, "camera": x["camera"], "step": step,
                 "days": (rule or {}).get("days"), "gb": (rule or {}).get("gb"),
                 "recorded": recordings.summary(recordings.index(f["recording folder"])),
                 "event_files": _event_files(f["events folder"]),
                 "recordings_deleted": keep.held(recs) if step != "read" else None,
                 "event_files_deleted": keep.held(days) if step != "read" else None,
                 "refused": x["why"], "hint": keep_hint(values) if step == "confirm" else None, "notes": notes}
        _put("keep", reply, as_json, lambda r: keep_line(r["camera"], w, r))
        lines[n] = reply
    return api.exit_code(lines)


def _write_rules(config, ok, asked, now):
    """keep.write_rules for the cameras of a call -> None, or the OSError."""
    from . import keep
    try:
        keep.write_rules(config, {x["camera"]: asked for x in ok}, now)
    except OSError as e:
        return e
    return None


def _deleted(config, x, now):
    """Enforce a rule just set, for `sara keep --yes`: [(Item, why)] of what went (failures in the notes)."""
    from . import keep
    run = keep.enforce(config, x["camera"], x["folders"], x["others"], now=now, rule=x["rule"],
                       who=f"sara keep: {x['camera']}")
    x["done"] = True
    if run.failed:
        x.setdefault("notes", []).append(f"{len(run.failed)} files could not be deleted: {keep.LOG} says why")
    if run.refused:
        x["why"] = run.refused
    gone = {id(i) for i in run.gone}
    return [(i, w) for i, w in run.chosen if id(i) in gone]


def keep_unattended(config, now=None, log=None):
    """sara serve's hourly run: every rule of this cameras.ini whose camera does not enforce it itself (it does not
    run, or runs a Sara before `sara keep`) -> {camera id: keep.Run}."""
    from . import keep
    try:
        defaults, env, cams = load(config, quiet=True)
    except SystemExit:
        return {}                       # cameras.ini cannot be read: nothing is deleted (its owner sees why)
    rules = keep.read_rules()["rules"].get(keep.config_key(config), {})
    if not rules:
        return {}
    running = {k: v for k, v in _running().items() if launched_with(v, config)}   # (not one of another file)
    states = _statuses({c.id: running[c.id] for c in cams if c.id in running})
    folders = {c.id: keep_folders(c, defaults, states.get(c.id)) for c in cams}
    out = {}
    for cam in cams:
        if cam.id not in rules or (states.get(cam.id) or {}).get("keep") is not None:
            continue
        out[cam.id] = keep.enforce(config, cam.id, folders[cam.id],
                                   {k: v for k, v in folders.items() if k != cam.id}, now=now,
                                   who=f"sara serve: {cam.id}", log=log)
    return out


# ------------------------------------------------------------------ sara screens, sara place
# The camera windows on this computer's monitors, of the command line alone (api.py: "http" None).  The launcher
# asks the windows over their control channels (control.py: `window`, `screens`, `place`); the arithmetic of the
# grids and the screens' numbering is util's, the same for the window and here.

SCREENS_HELPER_S = 15.0     # the process that asks Qt for the screens while no window is open: this long at most
PLACE_SETTLE_S = 0.15       # after a move, a window is asked again this long after, until two answers agree ...
PLACE_SETTLE_MAX_S = 1.5    # ... or this long has passed (window managers move windows when they get to it)
PICTURE_WAIT_S = 5.0        # a grid of shapes waits this long at most for the first picture of a window ...
PICTURE_WAIT_RECENT_S = 20.0    # ... whose camera started at most this long ago (one that ran longer has none to come)


def _window_cameras(cams, running):
    """Ids of the running cameras that have a window, in cameras.ini's order (`running`: with_windows())."""
    return [c.id for c in cams if c.id in running and str(running[c.id].get("mode", "window")).startswith("window")]


def _ask_window(cid, entry, request):
    """A camera window's reply to one request; a camera started a moment ago that does not answer yet is waited
    for until START_ANSWER_S after its start (`sara start a b c` and `sara place a b c` run one after the other)."""
    reply = control(entry.get("control"), request)
    started = entry.get("started")
    if reply is None and isinstance(started, (int, float)):
        deadline = time.monotonic() + START_ANSWER_S - (time.time() - started)
        while reply is None and time.monotonic() < deadline:
            time.sleep(0.25)
            reply = control(entry.get("control"), request)
    return reply


def _wait_pictures(running, ids, states):
    """`sara start a b c` then at once `sara place a b c --grid ...`: the windows of cameras started a moment ago
    that have no picture yet are asked again, all together every quarter second, until each has its picture's size
    or PICTURE_WAIT_S has passed; `states` gets their new answers."""
    def lacking():
        return [c for c in ids if (states.get(c) or {}).get("ok") and not states[c].get("video")
                and isinstance(running[c].get("started"), (int, float))
                and time.time() - running[c]["started"] < PICTURE_WAIT_RECENT_S]
    deadline = time.monotonic() + PICTURE_WAIT_S
    waiting = lacking()
    while waiting and time.monotonic() < deadline:
        time.sleep(0.25)
        for cid, reply in _ask_windows({c: running[c] for c in waiting}, {"cmd": "window"}).items():
            if reply and reply.get("ok"):
                states[cid] = reply
        waiting = lacking()


def _ask_windows(entries, request):
    """{id: reply or None} of each {id: pid-file entry}, asked side by side; `request` the same for each, or {id:
    its own}."""
    out = {}

    def ask(cid, entry):
        out[cid] = _ask_window(cid, entry, request.get(cid) if "cmd" not in request else request)

    threads = [threading.Thread(target=ask, args=item, daemon=True) for item in entries.items()]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return out


def _no_answer(cmd, cid, reply):
    """A window's reply that is no answer, as the command's failure."""
    from . import api
    if reply and reply.get("error") == "no_window":
        return api.failure("no_window", f"{cid} has no window ({str(reply.get('message')).split(': ', 1)[-1]}): there "
                                        f"is nothing to place; `sara show {cid}` opens a window on it.", cid)
    return _from_camera(cmd, cid, reply, {}, 3)


def _helper_screens(defaults, env):
    """The screens from a process of its own that opens Qt on the display (util.print_screens): `sara screens`
    while no window is open -> (screens, None) or (None, failure)."""
    from . import api
    from .util import window_platform
    e = child_env(env)
    if no_display(e):
        return None, api.failure("no_display", "No camera window is open, and this shell has no display to ask "
                                               "(DISPLAY and WAYLAND_DISPLAY are not set): name the desktop's display "
                                               "(`echo $DISPLAY` in its terminal), or open a window first.",
                                 hint="DISPLAY=:0 sara screens")
    platform, _ = window_platform(e)             # the platform a window would have: the same coordinates
    if platform and e.get("QT_QPA_PLATFORM") != "offscreen":      # (the tests' screens are no display's)
        e["QT_QPA_PLATFORM"] = platform
    try:
        r = subprocess.run([python_exe(defaults), "-c", "from sara import util; util.print_screens()"], cwd=HERE, env=e,
                           capture_output=True, text=True, timeout=SCREENS_HELPER_S, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, api.failure("timeout", f"Qt did not say what screens there are in {SCREENS_HELPER_S:.0f} s.",
                                 hint="sara screens")
    except OSError as e_:
        return None, api.failure("failed", f"cannot run {python_exe(defaults)}: {e_}.")
    for line in reversed(r.stdout.splitlines()):
        try:
            got = json.loads(line)
        except ValueError:
            continue
        if isinstance(got, list) and got:
            return got, None
    why = " ".join((r.stderr or "").strip().splitlines()[-1:])[:200] or f"exit {r.returncode}"
    return None, api.failure("failed", f"Qt could not say what screens there are: {why}.")


def _screens_now(defaults, env, windows, running):
    """The screens, asked of the first camera window that answers, else of a process of Qt's own -> (screens,
    None) or (None, failure)."""
    for cid in windows:
        reply = control(running[cid].get("control"), {"cmd": "screens"})
        if reply and reply.get("ok") and reply.get("screens"):
            return reply["screens"], None
    return _helper_screens(defaults, env)


def _rect(text):
    return parse_geom(text) if text else None


def screens_line(r):
    """What `sara screens` prints for one screen."""
    head = f"{r['screen']}  {r['name'] or '?'}  {r['width']}x{r['height']} at {r['x']},{r['y']}"
    tags = (["primary"] if r["primary"] else []) + [f"usable {r['area']}"] + \
        ([f"scale {r['scale']:g}"] if r["scale"] != 1 else [])
    return f"{head}  {'  '.join(tags)}  cameras: {', '.join(r['cameras']) or 'none'}"


def cmd_screens(values, defaults, env, cams, as_json):
    from . import api
    running = with_windows(_running())
    windows = _window_cameras(cams, running)
    screens, bad = _screens_now(defaults, env, windows, running)
    if bad:
        _put("screens", bad, as_json)
        return api.exit_code([bad])
    states = _ask_windows({c: running[c] for c in windows}, {"cmd": "window"})
    from .util import screen_at
    on = {}
    for cid in windows:
        st = states.get(cid) or {}
        n = screen_at(_rect(st.get("shown") or st.get("geometry")), screens) if st.get("ok") else None
        on.setdefault(n, []).append(cid)
    for s in screens:
        reply = {"ok": True, "camera": None, **{k: s.get(k) for k in ("screen", "name", "primary", "x", "y", "width",
                                                                       "height", "area", "scale")},
                 "cameras": on.get(s["screen"], [])}
        _put("screens", reply, as_json, screens_line)
    return 0


def _which_screen(text, screens):
    """--screen's text -> the numbered screen it names, or None."""
    t = str(text).strip()
    if t.lower() == "primary":
        return next((s for s in screens if s.get("primary")), screens[0])
    if t.isdigit():
        return next((s for s in screens if s["screen"] == int(t)), None)
    return next((s for s in screens if str(s.get("name", "")).lower() == t.lower()), None)


def _ratio(state, zoom=None):
    """The shape (width / height) of what a window shows: its zoomed region of its picture; None before its first
    picture."""
    video = state.get("video")
    z = parse_zoom(zoom or state.get("zoom") or "0,0,1,1") or (0.0, 0.0, 1.0, 1.0)
    if not video or not video[0] or not video[1]:
        return None
    return (z[2] * video[0]) / (z[3] * video[1])


def _bars(state):
    """The note for a window put by `--geometry` in another shape than its whole picture: which bars it shows and
    the size that fits; None where it fits (to two pixels), shows a zoomed region, or has no picture yet."""
    g, video = parse_geom(state.get("geometry") or ""), state.get("video")
    if not g or not video or not video[0] or not video[1] or (state.get("zoom") or "0,0,1,1") != "0,0,1,1":
        return None
    w, h, r = g[2], g[3], video[0] / video[1]
    if abs(round(w / r) - h) > 2 and h > w / r:
        where, fit = "above and below", f"{w}x{round(w / r)}"
    elif abs(round(h * r) - w) > 2 and w > h * r:
        where, fit = "left and right", f"{round(h * r)}x{h}"
    else:
        return None
    return (f"its picture is {video[0]}x{video[1]}: in {w}x{h} it has bars {where}, the picture is no larger; "
            f"{fit} fits it")


def place_line(r, w):
    """What `sara place` prints for one camera."""
    parts = [f"{r['camera']:<{w}}", f"screen {r['screen'] if r['screen'] is not None else '-'}"]
    if r["cells"]:
        c = r["cells"]
        parts.append(f"cell{'s' if len(c) > 1 else ''} {','.join(map(str, c))} of {r['grid']}")
    parts.append(r["geometry"])
    if r["state"] != "normal":
        parts.append(r["state"])
    if r["zoom"] not in ("0,0,1,1",):
        parts.append(f"zoom {r['zoom']}")
    if r["overlaps"]:
        parts.append(f"overlaps {', '.join(r['overlaps'])}")
    if r["step"] == "dry":
        parts.append("(dry: not moved)")
    return "  ".join(parts) + "".join(f"\n{'':<{w}}  note: {n}" for n in r["notes"])


def _settled(entries, ids):
    """{id: window reply} of the windows just moved, asked again until two answers in a row agree for each (or
    PLACE_SETTLE_MAX_S passed) -> (replies, ids that were still moving)."""
    last, t0 = {}, time.monotonic()
    pending = list(ids)
    while True:
        time.sleep(PLACE_SETTLE_S)
        got = _ask_windows({c: entries[c] for c in pending}, {"cmd": "window"})
        keys = ("geometry", "shown", "zoom", "state")
        still = []
        for cid in pending:
            now = got.get(cid)
            if now is None or not now.get("ok") or cid not in last or \
                    any(now.get(k) != last[cid].get(k) for k in keys):
                still.append(cid)
            if now is not None:
                last[cid] = now
        pending = still
        if not pending or time.monotonic() - t0 >= PLACE_SETTLE_MAX_S:
            return last, pending


def cmd_place(values, defaults, env, cams, as_json):
    from . import api
    from .util import screen_at, overlap, grid_cells, choose_grid, grid_rects, geom_text
    running = with_windows(_running())
    windows = _window_cameras(cams, running)
    named = list(dict.fromkeys(values["camera"]))
    ids = named or windows
    w = max([len(c) for c in ids] or [1])
    if not ids:
        bad = api.failure("not_running", "No camera has a window open: `sara cameras` says which run; a window is "
                                         "placed once its camera runs (`sara start ID`).", hint="sara cameras")
        _put("place", bad, as_json)
        return api.exit_code([bad])
    out = {}
    for cid in ids:
        if cid not in running:
            out[cid] = api.failure("not_running", f"{cid} is not running: its window is placed once it runs.", cid,
                                   hint=f"sara start {cid}")
    asked = [c for c in ids if c not in out]
    others = [c for c in windows if c not in asked]
    states = _ask_windows({c: running[c] for c in asked + others}, {"cmd": "window"})
    for cid in asked:
        st = states.get(cid)
        if not st or not st.get("ok"):
            out[cid] = _no_answer("place", cid, st)
    have = [c for c in asked if c not in out]             # the named windows that answered, in the order named
    given = values.given
    moving = bool(given & {"screen", "grid", "geometry", "zoom", "fullscreen", "front"})
    screens = None
    if have:
        screens, bad = _screens_now(defaults, env, have, running)
        if bad:
            for cid in have:
                out[cid] = dict(bad, camera=cid)
            have = []
    targets = {cid: {} for cid in have}       # id -> the request's parts
    cells, grid, notes = {}, None, {cid: [] for cid in have}
    target_screen = None
    if have and moving:
        if "screen" in given or "grid" in given:
            target_screen = _which_screen(values["screen"], screens)
            if target_screen is None:
                listed = ", ".join(f"{s['screen']} ({s['name'] or '?'}, {s['width']}x{s['height']})" for s in screens)
                bad = api.failure("bad_parameter", f"there is no screen {values['screen']!r}: there are {listed}.",
                                  hint="sara screens")
                _put("place", bad, as_json)
                return 2
        if values["fullscreen"] == "off" and "screen" in given:
            bad = api.failure("bad_parameter", "`--fullscreen off` returns each window to its own geometry: `--screen` "
                                               "does not go with it (to move windows to a screen: `--screen S` "
                                               "alone).", hint="sara api place")
            _put("place", bad, as_json)
            return 2
        laid = "grid" in given or ("screen" in given and values["fullscreen"] is None)
        if laid:
            if not values["fill"]:              # (the shapes are needed: the first pictures of new windows)
                _wait_pictures(running, have, states)
            ratios = []
            for cid in have:
                r = _ratio(states[cid], values["zoom"])
                if r is None:
                    r = 16 / 9
                    notes[cid].append("its picture's size is not known yet (no picture has come): its window has the "
                                      "shape 16:9")
                ratios.append(r)
            span = tuple(int(v) for v in values["span"].split("x")) if values["span"] else (1, 1)
            ax, ay, aw, ah = parse_geom(target_screen["area"])
            if "grid" in given:
                cols, rows = (int(v) for v in values["grid"].split("x"))
            else:
                keys = [round(r, 2) for r in ratios]          # (the shape most of them have, as grid_rects takes it)
                share = ratios[keys.index(max(set(keys), key=keys.count))]
                cols, rows = choose_grid((ax, ay, aw, ah), len(have), share, values["fill"], values["gap"], span)
            try:
                blocks = grid_cells(cols, rows, len(have), values["cell"], span)
            except ValueError as e:
                bad = api.failure("bad_parameter", f"{e}: name fewer cameras, or give a larger `--grid` or another "
                                                   f"`--cell`.", hint="sara api place")
                _put("place", bad, as_json)
                return 2
            grid = f"{cols}x{rows}"
            rects = grid_rects((ax, ay, aw, ah), cols, rows, blocks, ratios, values["fill"], values["gap"])
            for cid, block, rect in zip(have, blocks, rects):
                cells[cid] = block
                targets[cid]["geometry"] = geom_text(rect)
        if values["geometry"]:
            targets[have[0]]["geometry"] = values["geometry"]
        for cid in have:
            if values["zoom"]:
                targets[cid]["zoom"] = values["zoom"]
            if values["fullscreen"]:
                targets[cid]["fullscreen"] = values["fullscreen"]
                if values["fullscreen"] == "on" and target_screen is not None:
                    s = target_screen
                    targets[cid]["screen"] = geom_text((s["x"], s["y"], s["width"], s["height"]))
            if values["front"]:
                targets[cid]["front"] = True
    step = "read" if not moving else "dry" if values["dry"] else "placed"
    after = {c: states[c] for c in asked + others if states.get(c) and states[c].get("ok")}
    if step == "placed":
        sent = _ask_windows({c: running[c] for c in have}, {c: {"cmd": "place", **targets[c]} for c in have})
        for cid in have:                        # (all are asked first, then read back: six windows, one wait)
            reply = sent.get(cid)
            if not reply or not reply.get("ok"):
                out[cid] = _no_answer("place", cid, reply)
                continue
            notes[cid] += reply.get("notes") or []
        moved = [c for c in have if c not in out]
        settled, unsettled = _settled(running, moved) if moved else ({}, [])
        for cid in moved:
            if settled.get(cid) and settled[cid].get("ok"):
                after[cid] = settled[cid]
            if cid in unsettled:
                notes[cid].append(f"it was still moving {PLACE_SETTLE_MAX_S:g} s after the call: the reply is where it "
                                  f"was then")
            want = targets[cid].get("geometry")
            got = after[cid].get("geometry")
            if want and got != want and not any(f"put at {got} " in n for n in notes[cid]) and \
                    after[cid].get("state") == "normal":
                notes[cid].append(f"asked {want}, got {got}: the window manager's choice, or the window's smallest "
                                  f"size (96x54)")
    elif step == "dry":
        for cid in have:
            st = dict(after[cid])
            if "geometry" in targets[cid]:
                st["geometry"] = targets[cid]["geometry"]
                if st.get("state") != "hidden":         # (on another workspace it stays there)
                    st["shown"], st["state"] = targets[cid]["geometry"], "normal"
            if "zoom" in targets[cid]:
                st["zoom"] = targets[cid]["zoom"]
            if targets[cid].get("fullscreen") == "on":
                s = target_screen or next((x for x in screens if x["screen"] == screen_at(_rect(st.get("shown")),
                                                                                         screens)), None)
                st["state"] = "fullscreen"
                if s:
                    st["shown"] = geom_text((s["x"], s["y"], s["width"], s["height"]))
            elif targets[cid].get("fullscreen") == "off":
                st["state"], st["shown"] = "normal", st["geometry"]
            after[cid] = st
    if values["geometry"] and not values["fill"] and have[0] not in out:
        bars = _bars(after.get(have[0]) or {})
        if bars:
            notes[have[0]].append(bars)
    shown = {c: _rect(st.get("shown")) for c, st in after.items()
             if st.get("state") not in ("minimized", "hidden")}
    for cid in ids:
        if cid in out:
            _put("place", out[cid], as_json, lambda r: place_line(r, w))
            continue
        st = after[cid]
        reply = {"ok": True, "camera": cid, "step": step, "geometry": st.get("geometry"),
                 "zoom": st.get("zoom") or "0,0,1,1",
                 "screen": screen_at(_rect(st.get("shown") or st.get("geometry")), screens),
                 "state": st.get("state") or "normal", "grid": grid if cid in cells else None,
                 "cells": cells.get(cid, []),
                 "overlaps": [o for o in after if o != cid and overlap(shown.get(cid), shown.get(o))],
                 "notes": notes[cid]}
        _put("place", reply, as_json, lambda r: place_line(r, w))
    return api.exit_code([out[c] for c in out])


API_COMMANDS = {"cameras": cmd_cameras, "events": cmd_events, "samples": cmd_samples, "look": cmd_look,
                "clip": cmd_clip, "stream": cmd_stream, "note": cmd_note, "keep": cmd_keep, "screens": cmd_screens,
                "place": cmd_place}
WITH_CONFIG = ("note", "keep", "events")    # (the rules of this cameras.ini: keep.py; cameras that come later)


def api_command(cmd, tokens, config):
    """`sara cameras|events|samples|look|clip ...`: read the request by the table, then run it."""
    from . import api
    if any(t in ("-h", "--help") for t in tokens):
        print(api.command_text(cmd), end="")
        return 0
    values, bad = api.parse_cli(cmd, tokens)
    as_json = api.wants_json(cmd, tokens)
    if bad:
        _put(cmd, bad, as_json)
        return 2
    return answer(cmd, values, config, as_json)


def answer(cmd, values, config, as_json=True):
    """Run a request read by the table (api.parse_cli, or api.parse_query in sara serve) -> its exit code; the
    replies go to standard output, or where DOOR.emit sends them."""
    from . import api
    defaults, env, cams = load(config, quiet=True)
    known = {c.id for c in cams}
    for cid in values.get("camera") or []:
        if cid not in known:
            _put(cmd, api.failure("unknown_camera", f"no camera has the id {cid!r}; there are: "
                                                    f"{', '.join(c.id for c in cams) or 'none'}.", cid,
                                  hint="sara cameras"), as_json)
            return 2
    extra = {"config": config} if cmd in WITH_CONFIG else {}
    return API_COMMANDS[cmd](values, defaults, env, cams, as_json, **extra)


def cmd_run(defaults, env, cams, args):
    cid = args.id or (defaults.get("camera") if defaults else None)
    if cid:
        cam = select(cams, [cid], only_enabled=False)[0]
    else:
        enabled = [c for c in cams if c.enabled]
        if not enabled:
            sys.exit("no enabled camera in cameras.ini")
        cam = enabled[0]
    layout = load_layout(args.layout) if args.layout else None
    why = refusal(cam, defaults)
    if why:
        sys.exit(f"{cam.id}: refused - {why}")
    argv = command(cam, defaults, args.extra, layout=layout)
    gpu = assign_gpu(cam, cams, env, argv)
    address = control_address(cam.id)
    print(f"running {cam.id}" + (f" on gpu {gpu}" if gpu is not None else "") + ": "
          + " ".join(mask_url(a) for a in argv[2:]), file=sys.stderr)
    os.makedirs(DATA, exist_ok=True)
    p = subprocess.Popen(launch_argv(cam, defaults, args.extra, args.config, address, layout=layout),
                         cwd=DATA, env=process_env(env, gpu))
    try:
        code = p.wait()
        if code < 0 or code == ILLEGAL_INSTRUCTION:       # a signal: camera.py could not say anything itself
            print(f"{cam.id}: {how_it_ended(code)}", file=sys.stderr)
        return code
    except KeyboardInterrupt:
        # Ctrl-C from the terminal reaches camera.py as well; a SIGINT aimed only at the launcher is
        # forwarded.  Either way camera.py gets time to save its state (subprocess.call would kill it
        # after 0.25 s).
        if p.poll() is None:
            try:
                interrupt(p.pid, address)
            except OSError:
                pass
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            p.terminate()
        return 130


# ------------------------------------------------------------------ desktop entry (Linux)
# A window hands its icon to an X11 panel itself.  The task bar of a Wayland desktop (and GNOME's dash) is
# told an application id and looks the icon up in a desktop entry of that name: without one Sara's windows
# had a blank icon on a Raspberry Pi's desktop, and Qt logged "Failed to register with host portal ... App
# info not found for 'sara'" at every start.  The ids are those of camera.py (util.NATIVE_APP_ID).
DESKTOP_IDS = (("sara", False), ("sara.wayland", True))      # (application id, hidden from the menu)
DESKTOP_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)          # icons/sara-N.png


def data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")


def _exec_arg(text):
    """`text` as one argument of a desktop entry's Exec line: in double quotes, with a backslash before
    the four characters the specification names; every backslash doubled, as in any string of such a
    file; % doubled, which would start a field code."""
    quoted = re.sub(r'(["`$\\])', r"\\\1", text)
    return '"' + quoted.replace("\\", "\\\\").replace("%", "%%") + '"'


def desktop_entry(app_id, hidden):
    lines = ["[Desktop Entry]", "Type=Application", "Version=1.0", "Name=Sara",
             "Comment=Camera windows: every enabled camera of cameras.ini",
             f"Exec={_exec_arg(os.path.join(HERE, 'sara'))} start", "Icon=sara", "Terminal=false",
             "Categories=AudioVideo;Video;", f"StartupWMClass={app_id}"]
    if hidden:
        lines.append("NoDisplay=true")
    return "\n".join(lines) + "\n"


def desktop_files(home=None):
    """{file under the user's data folder: its text, or the file in icons/ it is a copy of}."""
    home = home or data_home()
    files = {os.path.join(home, "applications", f"{app_id}.desktop"): desktop_entry(app_id, hidden)
             for app_id, hidden in DESKTOP_IDS}
    icons = os.path.join(PKG, "icons")
    for size in DESKTOP_ICON_SIZES:
        files[os.path.join(home, "icons", "hicolor", f"{size}x{size}", "apps", "sara.png")] = \
            os.path.join(icons, f"sara-{size}.png")
    files[os.path.join(home, "icons", "hicolor", "scalable", "apps", "sara.svg")] = os.path.join(icons, "sara.svg")
    return files


def desktop_installed(home=None):
    return os.path.exists(os.path.join(home or data_home(), "applications", f"{DESKTOP_IDS[0][0]}.desktop"))


def old_desktop_files(files):
    """The same files under the name before 2.0 (nova.desktop, nova.png ...) that are there: `sara desktop`
    takes them away, their menu entry starts a launcher that no longer exists."""
    old = []
    for path in files:
        folder, name = os.path.split(path)
        if name.startswith("sara"):
            p = os.path.join(folder, "nova" + name[4:])
            if os.path.lexists(p):
                old.append(p)
    return old


# ------------------------------------------------------------------ sara paths, sara init

def paths_now(config=None):
    """{what: path} of this installation (places.py), as `sara paths --json` gives it."""
    from . import util
    return {"config": os.path.abspath(config or INI), "layouts": LAYOUTS, "logs": LOGDIR,
            "events": os.path.join(DATA, "events"), "recordings": places.videos(), "snapshots": places.pictures(),
            "pids": PIDS, "data": DATA, "cache": places.cache(), "settings": util.config_dir(say=False),
            "code": HERE}


def cmd_paths(tokens, config):
    """`sara paths [--json]`: where this installation keeps what is the user's."""
    if [t for t in tokens if t != "--json"]:
        sys.exit("paths takes only --json")
    at = paths_now(config)
    if "--json" in tokens:
        print(json.dumps({"ok": True, **at}, ensure_ascii=False))
        return 0
    rows = (("cameras.ini", at["config"], ""), ("layouts", at["layouts"], ""), ("logs", at["logs"], ""),
            ("events", at["events"], "cameras without --events-dir"),
            ("recordings", at["recordings"], "cameras without --recording-dir or --output-dir"),
            ("snapshots", at["snapshots"], "cameras without --snapshot-dir or --output-dir"),
            ("pid record", at["pids"], ""), ("cache", at["cache"], "clips, what camera shortcuts resolved to"),
            ("settings", at["settings"], "window places, sara serve's token, sara keep's rules"),
            ("code", at["code"], ""))
    show = lambda p: places.tilde(p) if p == at["code"] else shown(p)       # noqa: E731  (the checkout itself: not ".")
    w = max(len(show(p)) for _, p, _ in rows)
    for name, path, note in rows:
        print((f"{name:<12} {show(path):<{w}}   ({note})" if note else f"{name:<12} {show(path)}"))
    return 0


def cmd_init(tokens, config):
    """`sara init`: a first cameras.ini, from cameras.example.ini, where Sara reads it."""
    if tokens:
        sys.exit("init takes nothing")
    if os.path.exists(config):
        print(f"{shown(config)} is there already: put your cameras in it, or let `sara find` add them")
        return 0
    try:
        with open(EXAMPLE, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        sys.exit(f"{EXAMPLE} is not there: Sara runs from its folder (git clone, then `pip install -e .` in it); "
                 f"`sara find` writes cameras.ini without the example")
    os.makedirs(os.path.dirname(os.path.abspath(config)), exist_ok=True)
    with os.fdopen(os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    print(f"wrote {shown(config)} from {os.path.basename(EXAMPLE)}: put your cameras in it"
          + ("" if WINDOWS else " (only you can read it: it holds their passwords)"))
    return 0


def cmd_desktop(tokens):
    import shutil
    sub = tokens[0] if tokens else ""
    if sub not in ("install", "remove") or len(tokens) > 1:
        sys.exit("usage: sara desktop install | remove")
    if not sys.platform.startswith("linux"):
        sys.exit("sara desktop is for Linux desktops: on Windows and macOS the task bar and the Dock take the "
                 "icon from the window itself")
    files = desktop_files()
    shown = data_home().replace(os.path.expanduser("~"), "~", 1)
    if sub == "remove":
        gone = 0
        for path in list(files) + old_desktop_files(files):
            with contextlib.suppress(FileNotFoundError):
                os.remove(path)
                gone += 1
        print(f"removed {gone} file(s) of Sara's desktop entry and icon from {shown}" if gone else
              f"nothing of Sara's in {shown}")
        return 0
    for path, source in files.items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.isfile(source):
            shutil.copyfile(source, path)
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(source)
        os.chmod(path, 0o644)
    old = old_desktop_files(files)
    for path in old:
        with contextlib.suppress(OSError):
            os.remove(path)
    if old:
        print(f"removed {len(old)} file(s) of the entry under the old name (Nova)")
    print(f"wrote {shown}/applications/{DESKTOP_IDS[0][0]}.desktop (and {DESKTOP_IDS[1][0]}.desktop for native "
          f"Wayland windows) and the icon under {shown}/icons/hicolor.\n"
          f"Windows opened from now on have Sara's icon on the task bar; the menu has Sara, which runs `sara start`.\n"
          f"`sara desktop remove` takes them away. They name this folder: run install again after moving it.")
    return 0


def cmd_layout(defaults, env, cams, args):
    sub = args.ids[0] if args.ids else "list"
    if sub == "list" and len(args.ids) <= 1:
        names = layout_names()
        if not names:
            print("no layouts yet: arrange the windows, then `sara layout save NAME`")
            return
        for n in names:
            lay = load_layout(n)
            ids = list(lay["cameras"])
            print(f"{n:<20} {len(ids):>2} cameras  saved {str(lay.get('saved', '?'))[:16]}  {', '.join(ids)}"[:200])
        return
    if sub == "apply":
        if len(args.ids) != 2:
            sys.exit("usage: sara layout apply NAME")
        return layout_apply(load_layout(args.ids[1]), args.ids[1])
    if sub == "export":
        if len(args.ids) != 3:
            sys.exit(f"usage: sara layout export NAME {'|'.join(EXPORT_FORMATS)}")
        sys.stdout.write(export_rules(load_layout(args.ids[1]), args.ids[1], cams, args.ids[2]))
        return
    if sub != "save" or len(args.ids) != 2:
        sys.exit("usage: sara layout save NAME | sara layout list | sara layout apply NAME"
                 " | sara layout export NAME sway|kwin|hyprland|hyprlang")
    name = args.ids[1]
    path = layout_path(name)
    qs = window_settings()
    if qs is None:
        sys.exit("layout save needs PySide6: run it as ./sara (or sara.bat) so the project venv is used")
    pids = with_windows(read_pids())
    running = [c for c in cams if c.id in pids and alive(pids[c.id]["pid"])
               and not pids[c.id].get("mode", "").startswith("headless")]
    chosen = running or [c for c in cams if c.enabled]
    source = "open cameras" if running else "enabled cameras (none open: positions are from their last exit)"
    _ask_windows({c.id: pids[c.id] for c in running}, {"cmd": "window"})    # a window asked writes its place first
    entries, missing = {}, []
    for c in chosen:
        geom, zoom = qs.read(url_hash(c.url))
        if not geom:
            missing.append(c.id)
            continue
        entries[c.id] = {"geometry": str(geom), **({"zoom": str(zoom)} if zoom else {})}
    if not entries:
        sys.exit("no window positions on record yet: open the cameras once (sara start), then save")
    os.makedirs(LAYOUTS, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"saved": time.strftime("%Y-%m-%dT%H:%M:%S"), "cameras": entries}, f, indent=2)
    print(f"layout {name!r}: {len(entries)} {source} -> layouts/{name}.json")
    for cid, e in entries.items():
        print(f"  {cid:<20} {e['geometry']}" + (f"  zoom {e['zoom']}" if e.get("zoom") not in (None, "0.0,0.0,1.0,1.0") else ""))
    if missing:
        print(f"  skipped, never shown a window: {', '.join(missing)}")


def layout_apply(layout, name):
    """Move the open windows to the layout's places (and zoom) without restarting them."""
    pids = with_windows(read_pids())
    moved, rc = 0, 0
    for cid, e in layout["cameras"].items():
        entry = pids.get(cid)
        if not entry or not alive(entry["pid"]) or entry.get("mode", "").startswith("headless"):
            print(f"  {cid:<20} not open")
            continue
        reply = control(entry.get("control"), {"cmd": "place", "geometry": e.get("geometry"), "zoom": e.get("zoom")})
        if reply and reply.get("ok"):
            moved += 1
            print(f"  {cid:<20} {e.get('geometry')}")
        else:
            rc = 1
            why = (reply or {}).get("message") or (reply or {}).get("error") or \
                "no control channel (started by an older Sara: restart it)"
            print(f"  {cid:<20} not moved: {why}")
    print(f"layout {name!r}: {moved} window(s) moved")
    return rc


COMMANDS = {"list": cmd_list, "start": cmd_start, "record": cmd_record, "stop": cmd_stop, "restart": cmd_restart,
            "status": cmd_status, "run": cmd_run, "layout": cmd_layout, "standby": cmd_standby, "show": cmd_show,
            "hide": cmd_hide}


def take_option(extra, name):
    """Remove `--name VALUE` / `--name=VALUE` from extra (launcher option, not for camera.py); return VALUE or None."""
    for i, t in enumerate(extra):
        if t == name:
            if i + 1 >= len(extra):
                sys.exit(f"{name} needs a value")
            return extra.pop(i + 1), extra.pop(i)
        if t.startswith(name + "="):
            extra.pop(i)
            return t.split("=", 1)[1], None
    return None, None


def onvif_of(config, camera_id):
    """The `onvif` line of a camera as cameras.ini has it now; None: none, or the file cannot be read."""
    try:
        return next((c.onvif for c in load(config, quiet=True)[2] if c.id == camera_id), None) or None
    except (SystemExit, OSError, UnicodeError):
        return None


def cmd_ptz(tokens, config):
    """`sara ptz ID [ORDER ...]`: ptz.py over the login in cameras.ini."""
    from . import ptz
    if not tokens or "-h" in tokens or "--help" in tokens:
        print(ptz.HELP)
        return 0
    as_json, rest = "--json" in tokens, [t for t in tokens if t != "--json"]
    camera = None

    def no(error, text):
        if as_json:
            print(json.dumps({"ok": False, "camera": camera, "error": error, "message": text}, ensure_ascii=False))
        else:
            print(f"{camera or 'sara ptz'}: {text}", file=sys.stderr)
        return 1

    given, _ = take_option(rest, "--speed")
    speed = ptz.SPEED if given is None else ptz.num(given)
    if speed is None or not 0.1 <= speed <= 1:
        return no("bad_request", f"--speed takes 0.1 to 1, not {given!r}")
    strange = [t for t in rest if t.startswith("--")]
    if strange or not rest:
        return no("bad_request", f"unknown option {strange[0]} (sara ptz -h)" if strange else "which camera? (sara ptz -h)")
    cams = load(config, quiet=as_json)[2]
    cam = next((c for c in cams if c.id == rest[0]), None)
    if cam is None:
        return no("unknown_camera", f"no camera {printable(rest[0], 40)!r} in cameras.ini (see: sara list)")
    camera = cam.id
    try:
        out, words = ptz.run(ptz.Ptz(cam.url, cam.onvif), rest[1:], speed)
    except ValueError as e:
        return no("bad_request", f"{e} (sara ptz -h)")
    except ptz.PtzError as e:
        return no("ptz_refused" if e.refused else "ptz_failed", str(e))
    print(json.dumps({"ok": True, "camera": camera, **out}, ensure_ascii=False) if as_json else f"{camera}: {words}")
    return 0


def cmd_speak(tokens, config):
    """`sara speak ID [FILE]`: speak.py over the login in cameras.ini."""
    from . import speak
    if not tokens or "-h" in tokens or "--help" in tokens:
        print(speak.HELP)
        return 0
    as_json, rest = "--json" in tokens, [t for t in tokens if t != "--json"]
    strange = [t for t in rest if t.startswith("--")]
    cam = None
    try:
        if strange or not 1 <= len(rest) <= 2:
            raise speak.SpeakError(f"unknown option {strange[0]} (sara speak -h)" if strange else
                                   "one camera and one sound file (sara speak -h)", "bad_request")
        cam = next((c for c in load(config, quiet=as_json)[2] if c.id == rest[0]), None)
        if cam is None:
            raise speak.SpeakError(f"no camera {printable(rest[0], 40)!r} in cameras.ini (see: sara list)", "unknown_camera")
        out, words = speak.run(cam.url, cam.onvif, *rest[1:])
    except speak.SpeakError as e:
        if as_json:
            print(json.dumps({"ok": False, "camera": cam and cam.id, "error": e.error, "message": str(e)}, ensure_ascii=False))
        else:
            print(f"{cam.id if cam else 'sara speak'}: {e}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, "camera": cam.id, **out}, ensure_ascii=False) if as_json else f"{cam.id}: {words}")
    return 0


def cmd_listen(tokens, config):
    """`sara listen ID`: listen.py; the samples on standard output, words on standard error."""
    from . import listen
    if not tokens or "-h" in tokens or "--help" in tokens:
        print(listen.HELP)
        return 0
    as_json, rest = "--json" in tokens, [t for t in tokens if t != "--json"]
    cam, out = None, sys.stdout.buffer

    def say(row, words):
        print(json.dumps({**row, "camera": cam and cam.id}, ensure_ascii=False) if as_json else words, file=sys.stderr, flush=True)
    try:
        if len(rest) != 1 or rest[0].startswith("-"):
            raise listen.ListenError("one camera (sara listen -h)", "bad_request")
        cam = next((c for c in load(config, quiet=as_json)[2] if c.id == rest[0]), None)
        if cam is None:
            raise listen.ListenError(f"no camera {printable(rest[0], 40)!r} in cameras.ini (see: sara list)", "unknown_camera")
        if out.isatty():
            raise listen.ListenError("it writes samples: give them to a program or a file, not a terminal (sara listen -h)",
                                     "bad_request")
        for piece in listen.samples(cam.url, lambda: as_json and say({"ok": True, "format": "s16le", "channels": 1,
                                                                       "rate": listen.RATE}, "")):
            try:
                out.write(piece)
                out.flush()
            except (OSError, ValueError):                   # its reader has gone: that is how it ends
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())      # (nothing is left to say at the exit)
                return 0
        raise listen.ListenError("the camera ended the sound", "ended")
    except KeyboardInterrupt:
        return 0
    except listen.ListenError as e:
        say({"ok": False, "error": e.error, "message": str(e)}, f"{cam.id if cam else 'sara listen'}: {e}")
        return 1


def split_ids(tokens):
    """Leading words that do not start with '-' are camera ids; the rest (or everything after a
    literal --) is passed to camera.py untouched."""
    ids, extra = [], []
    for i, t in enumerate(tokens):
        if t == "--":
            extra = tokens[i + 1:]; break
        if t.startswith("-"):
            extra = tokens[i:]; break
        ids.append(t)
    return ids, extra


def main(argv=None):
    from . import util
    util.utf8_stdio()        # log tails and `sara doctor` print emoji and check marks, also into a file or pipe
    adopt_old_pids()
    if not WINDOWS:
        os.umask(umask())        # logs, pid file and layouts are the user's own (camera.py does the same)
    argv = list(sys.argv[1:] if argv is None else argv)
    config = INI
    while argv and argv[0] in ("-c", "--config"):
        if len(argv) < 2:
            sys.exit("-c needs a file")
        config = argv[1]; argv = argv[2:]
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE.rstrip()); return 0
    cmd, tokens = argv[0], argv[1:]
    # What an installation under the old name left is taken over before a camera starts; the notes about it go
    # to a person, never into the standard error of a command a program reads (sara stream's reply lines).
    global NOTES
    NOTES = cmd not in API_COMMANDS and cmd not in ("serve", "api", "mcp")
    util.config_dir(say=NOTES)
    if NOTES and util.OLD_ENV:
        print(util.old_names_note(util.OLD_ENV), file=sys.stderr)
    if cmd == "doctor":
        child = doctor_child(config)
        if child:                                    # the machine as the cameras see it: [env], [defaults] python
            try:
                return subprocess.call(child[0], env=child[1])
            except OSError as e:                     # `python =` in [defaults] names a Python that is not there
                print(f"note: cannot run {child[0][0]} ({e}); the report below is from {sys.executable}, "
                      f"without the [env] of {os.path.basename(config)}\n")
        from . import doctor                                # works without cameras.ini, so before load()
        sys.stdout.write(doctor.report(config if config != INI or os.path.exists(INI) else INI))
        return 0
    if cmd == "desktop":
        return cmd_desktop(tokens)
    if cmd == "serve":                               # the commands below over HTTP (serve.py)
        from . import serve
        return serve.main(tokens, config)
    if cmd == "mcp":                                 # the commands below as MCP tools, on stdin and stdout (mcp.py)
        from . import mcp
        return mcp.main(tokens, config)
    if cmd == "api":                                 # the manual of the commands below: no cameras.ini needed
        from . import api
        return api.main(tokens)
    if cmd in ("paths", "init", "find") and ("-h" in tokens or "--help" in tokens):
        print(USAGE.rstrip()); return 0              # (sara find took it for a host's name)
    if cmd == "paths":
        return cmd_paths(tokens, config)
    if cmd == "init":
        return cmd_init(tokens, config)
    if cmd in API_COMMANDS:
        return api_command(cmd, tokens, config)
    if cmd in ("ptz", "speak", "listen"):            # with the camera itself: it need not run
        return {"ptz": cmd_ptz, "speak": cmd_speak, "listen": cmd_listen}[cmd](tokens, config)
    if cmd == "find":                                # works without cameras.ini: it can write the first one
        from . import camfind
        cams = load(config, quiet=True)[2] if os.path.exists(config) else []
        return camfind.main(config, tokens, cams, EXAMPLE)
    if cmd not in COMMANDS:
        sys.exit(f"unknown command '{cmd}'\n\n{USAGE.rstrip()}")
    if cmd in ("start", "record", "run", "restart", "layout", "standby", "show") and util.cpu_message():
        # the launcher reads window places through PySide6, and every camera would end as this would
        sys.exit("sara: " + util.cpu_message())
    head = tokens[:tokens.index("--")] if "--" in tokens else tokens
    if "-h" in head or "--help" in head:
        # `sara record --help` used to hand --help to every camera: each one printed camera.py's help into
        # its log and exited. Help is asked of the launcher here; camera.py --help lists the camera options.
        print(USAGE.rstrip()); return 0

    args = Args(*split_ids(tokens), config=config)
    if cmd in ("stop", "restart"):
        t, _ = take_option(args.extra, "--timeout")
        if t is not None:
            try:
                args.timeout = float(t)
            except ValueError:
                sys.exit(f"--timeout needs seconds, not {t!r}")
    if cmd in ("start", "run", "record", "restart"):
        args.layout, _ = take_option(args.extra, "--layout")
        if cmd == "record" and args.layout:
            print("note: --layout is ignored by record (no windows)"); args.layout = None
    if cmd in ("show", "hide"):
        if cmd == "show":
            args.layout, _ = take_option(args.extra, "--layout")
            args.toggle = "--toggle" in args.extra
            args.extra = [t for t in args.extra if t != "--toggle"]
        if args.extra:
            sys.exit(f"{cmd} takes camera ids" + (", --layout NAME and --toggle" if cmd == "show" else "") +
                     f", and no camera options (not {' '.join(map(mask_url, args.extra))})"
                     + (": the camera runs with its own; `sara place ID` moves and zooms a window" if cmd == "show" else ""))
    if cmd == "status" and args.extra:
        sys.exit(f"status takes camera ids and no options (not {' '.join(map(mask_url, args.extra))}); the same as "
                 f"JSON, for a program: `sara cameras [ID ...] --json`")
    if cmd == "run":
        if len(args.ids) > 1:
            sys.exit("run takes one camera id")
        args.id = args.ids[0] if args.ids else None
    if cmd == "standby":
        if not args.ids:
            sys.exit("standby needs the ids of the cameras to put on standby (sara standby ID [ID ...]): it never "
                     "means every camera")
        if args.extra:
            sys.exit(f"standby takes camera ids and no camera options (not {' '.join(map(mask_url, args.extra))}): a camera on "
                     f"standby shows, records, streams, encodes and decodes nothing, writes no events and uses no "
                     f"GPU; its source and the input side of its --ffmpeg come from cameras.ini")

    defaults, env, cams = load(config)
    if cmd in ("start", "record", "stop", "restart", "standby", "show", "hide"):
        with pids_locked():
            return COMMANDS[cmd](defaults, env, cams, args)
    return COMMANDS[cmd](defaults, env, cams, args)


if __name__ == "__main__":
    sys.exit(main() or 0)
