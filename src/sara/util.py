"""Platform checks, password and stream-key masking for logs and terminals, small parsers shared by the
launcher and the camera (geometry, zoom, intervals), and short forms of FFmpeg's error texts."""
import glob
import os
import re
import sys
import platform


_system = platform.system().lower()
_machine = platform.machine().lower()

LINUX = (_system == "linux")
WINDOWS = (_system == "windows")
MAC = (_system == "darwin")
X86 = _machine in ("x86_64", "amd64", "i386", "i686", "x86")
SOLARIS = (_system in ["sunos", "solaris"])
AIX = (_system == "aix")
HPUX = (_system == "hp-ux")

def own_dirs(path):
    """Make a folder for this user's own files, with its parents; nothing when it is there.
    Linux and macOS: mode 0700. Windows: no mode at all. A folder under the user's profile already inherits
    that it is open to that user, SYSTEM and the administrators alone; and since Python 3.13 a mode of 0o700
    writes an access list of its own there, which names the folder's owner. Made from a raised process (an
    administrator's ssh login, "Run as administrator") the owner is the Administrators group, and the same
    user's ordinary processes can no longer write in the folder: a camera started from the desktop wrote no
    event files into the folder its first start over ssh had made (2026-12-19). Such a folder is mended with
    `icacls FOLDER /reset /T`."""
    if WINDOWS:
        os.makedirs(path, exist_ok=True)
    else:
        os.makedirs(path, mode=0o700, exist_ok=True)


def utf8_stdio():
    """stdout and stderr in UTF-8 when they go to a file or a pipe (and on Windows always). Windows
    writes those in the ANSI code page (cp1252, cp949), which has no emoji: under `sara start` every
    log line with one was lost behind a "--- Logging error ---" traceback in logs/ID.log, and
    `sara doctor > report.txt` died at its first check mark. A Windows console is UTF-8 already."""
    for s in (sys.stdout, sys.stderr):
        if s is None or not hasattr(s, "reconfigure"):
            continue
        enc = (s.encoding or "").lower().replace("-", "").replace("_", "")
        try:
            if enc != "utf8" and (os.name == "nt" or not s.isatty()):
                s.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (OSError, ValueError):
            pass


def is_wsl():
    if "WSL_DISTRO_NAME" in os.environ or "WSL_INTEROP" in os.environ: return True
    try:
        if os.path.exists("/proc/sys/kernel/osrelease"):
            with open("/proc/sys/kernel/osrelease") as f:
                if "microsoft" in f.read().lower(): return True
    except: pass
    try:
        if os.path.exists("/proc/version"):
            with open("/proc/version") as f:
                if "microsoft" in f.read().lower(): return True
    except: pass
    return False
WSL = is_wsl()

# The app id of a native Wayland window. Distinct from the XWayland window's class ("sara") so that
# window rules from `sara layout export NAME kwin` place native windows only: XWayland windows place
# themselves (their remembered place, or the layout's with --layout) and a rule would override that.
NATIVE_APP_ID = "sara.wayland"


def window_platform(env):
    """(the Qt platform for a camera window, a line for the log) on a Linux Wayland session that has XWayland;
    (None, None) anywhere else, where QT_QPA_PLATFORM is left as it is.

    A Wayland compositor does not let a window place itself; under XWayland GNOME, KDE and labwc (Xfce) put it
    where Sara asks, and on sway and Hyprland Sara places it through their IPC. So the platform is Sara's
    choice: XWayland. A QT_QPA_PLATFORM the desktop exports for every application (startxfce4 --wayland sets
    "wayland") is ignored, or every camera opened native, wherever the compositor liked. Another platform is
    asked for with SARA_QT_PLATFORM, which the launcher sets from QT_QPA_PLATFORM in cameras.ini [env]."""
    if not LINUX or not env.get("WAYLAND_DISPLAY") or not env.get("DISPLAY"):
        return None, None
    want = env.get("SARA_QT_PLATFORM", "").strip()
    if want:
        return want, f"Wayland session: Qt platform {want} (SARA_QT_PLATFORM)"
    session = env.get("QT_QPA_PLATFORM", "").strip()
    note = (f"; the desktop's QT_QPA_PLATFORM={session} is for other applications" if session and session != "xcb"
            else "")
    return "xcb", f"Wayland session: running under XWayland{note} (QT_QPA_PLATFORM = wayland in [env] for a native window)"

def no_display(env):
    """True when a camera window cannot open in this environment: Linux with neither DISPLAY nor
    WAYLAND_DISPLAY (an ssh login, a service, cron) and no Qt platform asked for that draws without them
    (eglfs, linuxfb, vnc, offscreen). Qt then aborts with advice about libxcb-cursor0 and reinstalling."""
    if not LINUX or env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        return False
    platform = (env.get("SARA_QT_PLATFORM") or env.get("QT_QPA_PLATFORM") or "").split(":")[0].strip()
    return platform in ("", "xcb", "wayland", "wayland-egl")


NO_DISPLAY = ("no display in this session (DISPLAY and WAYLAND_DISPLAY are not set): a camera window cannot open. "
              "`sara record` (a camera with --headless) runs cameras without windows; a window on the machine's own "
              "screen is started from its desktop session, or with that session's display named: "
              "`DISPLAY=:0 sara start ID` on X11 (`echo $DISPLAY` in a terminal of the desktop says its name). "
              "Windows that run are reached from any shell (`sara place`, `sara screens`).")


DISPLAY_ANSWER_S = 5.0      # an X server that takes a connection and stays silent is not waited for longer


def display_refuses(env):
    """Why a window cannot open on the display that `env` names, or None: it can, or that cannot be told (another
    platform, no libxcb).  A DISPLAY outlives its desktop (a tmux or ssh shell after a logout), and one may be another
    user's; Qt then aborts with the advice to install the application again."""
    if not LINUX:
        return None
    platform = (window_platform(env)[0] or env.get("SARA_QT_PLATFORM") or env.get("QT_QPA_PLATFORM") or "")
    platform = platform.split(":")[0].strip()
    if not env.get("DISPLAY"):
        name = env.get("WAYLAND_DISPLAY")
        if not name or platform not in ("", "wayland", "wayland-egl") or wayland_answers(env, name):
            return None
        return _refusal(name, "WAYLAND_DISPLAY")
    if platform not in ("", "xcb"):
        return None
    if env.get("XAUTHORITY") != os.environ.get("XAUTHORITY"):
        return None                     # libxcb reads this process's own
    box = []

    def ask():
        import ctypes
        try:
            xcb = ctypes.CDLL("libxcb.so.1")
            xcb.xcb_connect.restype = ctypes.c_void_p
            xcb.xcb_connect.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
            xcb.xcb_connection_has_error.argtypes = xcb.xcb_disconnect.argtypes = [ctypes.c_void_p]
            c = xcb.xcb_connect(os.fsencode(env["DISPLAY"]), None)
            box.append(xcb.xcb_connection_has_error(c) != 0)
            xcb.xcb_disconnect(c)
        except (OSError, AttributeError):
            pass                        # no such library: Qt says what it finds

    import threading
    t = threading.Thread(target=ask, daemon=True)
    t.start()
    t.join(DISPLAY_ANSWER_S)
    if not box or not box[0]:
        return None
    return _refusal(env["DISPLAY"], "DISPLAY")


def wayland_answers(env, name):
    """Does a compositor take a connection on the Wayland socket of this name?"""
    import socket
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(DISPLAY_ANSWER_S)
            s.connect(os.path.join(env.get("XDG_RUNTIME_DIR") or "", name))     # (a whole path stays as it is)
        return True
    except OSError:
        return False


def _refusal(display, variable):
    return (f"the display {display} cannot be opened: no desktop session answers there now, or it does not let "
            f"this login in. A camera window needs the display of a desktop session that is logged in "
            f"(`echo ${variable}` in one of its terminals says its name)")


def is_msys():
    # MSYS2, Cygwin, Git Bash 등을 탐지
    term = os.environ.get("MSYSTEM", "").lower()
    if term: return True
    if "cygwin" in _system or "msys" in _system: return True
    return False
MSYS = is_msys()

def is_pi_series(tree="/proc/device-tree"):
    """A small ARM board by its name, or by its chip: a Radxa ROCK 5B has only "rockchip,rk3588" to tell it by."""
    if not LINUX: return False
    for name in ("model", "compatible"):
        try:
            with open(f"{tree}/{name}", encoding="utf-8", errors="replace") as f:
                said = f.read().lower()
        except OSError:
            continue
        if any(p in said for p in ("raspberry pi", "orange pi", "banana pi", "rockchip", "sunxi")):
            return True
    return False          # not every ARM Linux is a Pi: Jetson boards and ARM servers have other encoders

IS_PI = is_pi_series()


def get_os_type():
    if IS_PI: return "SBC(Pi/Rockchip)"
    if WSL: return "Linux(WSL)"
    if MSYS: return "Windows(MSYS2)"
    if WINDOWS: return "Windows"
    if MAC: return "macOS"
    if LINUX: return "Linux"
    if SOLARIS: return "Solaris"
    if AIX: return "AIX"
    if HPUX: return "HP-UX"
    return "Unknown"


# --record-interval, Recording segment length (e.g. 10m, 1h, 3600s; default: 30m)
# FFmpeg's scaler (libswscale) converts a picture on as many threads as the machine has cores unless it is
# told a number.  Measured for 1080p to RGBA, the conversion of every picture of a window without --opengl:
# a Raspberry Pi 5 (four cores) takes 2.5 ms and 8.0 ms of CPU for it that way, 2.2 ms and 2.2 ms on one
# thread (its memory is what limits it; at 4K 8.6 ms / 28.7 ms against 8.4 / 8.4); a 32-thread x86 0.1 to
# 0.5 ms and 0.9 to 5.0 ms of CPU against 1.3 to 2.1 ms on one.  A wall is many cameras side by side: what
# counts is the CPU they take together, and a millisecond more for a picture is not seen.
# One thread is also what gives the right picture everywhere.  The scaler cuts a picture into a strip for
# every thread, and FFmpeg 9.0.2's arm64 converter for nv12 (what VideoToolbox delivers) gives every second
# row of a strip that begins on an odd row the colours of the wrong line: with a thread per core an Apple
# M6 (13 strips) shows that at 1440 rows (strips of 111) and not at 1080 (strips of 84).  FFmpeg 9.0.3 and 9.1
# have it right (its ticket 24266: the strips are cut at the chroma rows); PyAV 19.0.2's wheel has 9.0.2.
CONV_THREADS = 1


def cpu_idle(stat="/proc/stat"):
    """Seconds of CPU time this machine's cores have had nothing to do since it started, all cores
    together (Linux: idle and iowait of the first line of /proc/stat).  None where that cannot be read."""
    if not LINUX:
        return None
    try:
        with open(stat) as f:
            fields = f.readline().split()
        return (int(fields[4]) + int(fields[5])) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def parse_time(value):
    if isinstance(value, int): return value
    if not isinstance(value, str):
        raise ValueError(f"invalid interval: {value}")
    s = value.strip().lower()
    if s.isdigit(): return int(s)
    m = re.fullmatch(r"(\d+)([smh])", s)
    if not m:
        raise ValueError(f"invalid interval format: {value}")
    n, unit = int(m.group(1)), m.group(2)
    if unit == "s": return n
    if unit == "m": return n * 60
    if unit == "h": return n * 3600
    raise ValueError(f"unsupported interval unit: {unit}")


_AGO = re.compile(r"-(\d+(?:\.\d+)?)\s*([smhd]?)")
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?")
_AGO_UNIT = {"": 1.0, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}     # (a day: 24 hours)

def parse_when(text, now=None):
    """A moment, as `sara look --at` takes it -> seconds as time.time() counts them; None for "now".
      -10, -10s, -2m, -1h, -3d that long ago (a day is 24 hours)
      14:03, 14:03:20.5        the last time the clock here showed that (today's, or yesterday's)
      2026-12-12 02:13:20      a day and a time, with a space or a T between them
      1797038000.5             seconds since 1970, as a program has them
    ValueError for anything else."""
    import time
    from datetime import datetime, timedelta
    now = time.time() if now is None else now
    s = str(text).strip().lower()
    if s in ("now", "-0", "0"):
        return None
    m = _AGO.fullmatch(s)
    if m:
        return now - float(m.group(1)) * _AGO_UNIT[m.group(2)]
    m = _CLOCK.fullmatch(s)
    if m:
        h, mi, sec = int(m.group(1)), int(m.group(2)), float(m.group(3) or 0)
        if h > 23 or mi > 59 or sec >= 60:
            raise ValueError(f"no such time of day: {text}")
        day = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        t = (day + timedelta(hours=h, minutes=mi, seconds=sec)).timestamp()
        return t if t <= now + 60 else (day - timedelta(days=1) + timedelta(hours=h, minutes=mi, seconds=sec)).timestamp()
    try:
        return datetime.fromisoformat(str(text).strip()).timestamp()
    except ValueError:
        pass
    try:
        t = float(s)
    except ValueError:
        t = 0.0
    if t >= 1e9:
        return t
    raise ValueError(f"not a moment: {text} (-10s, -2m, -3d, 14:03:20, 2026-12-12 02:13:20)")


_ERR_HEAD = re.compile(r'^\[[^\]]+\]\s*([^:]+)')

def short_err(e) -> str:
    """The first clause of an FFmpeg / PyAV error ('[Errno 5] Input/output error: ...' -> 'Input/output
    error'), for one-line log messages."""
    m = _ERR_HEAD.search(str(e))
    return m.group(1).strip() if m else str(e)


_SECRET_KEYS = r'(?:password|passwd|passphrase|passwort|pwd|psw|pass|streamid|secret|token)'
# userinfo up to the LAST '@' of the authority, as FFmpeg reads it: 'admin:Admin@123@host' is user
# 'admin' with password 'Admin@123'
_RE_USERINFO = re.compile(r'://([^/:\s?#]*):([^/\s?#]*)@')
_RE_SRT_SECRET = re.compile(r'(?i)(?<![a-z0-9_])(streamid|passphrase)=([^&\s\'"]*)')   # SRT: streamid=#!::r=x,m=publish
_RE_QUERY_PWD = re.compile(r'(?i)(?<![a-z0-9_])(' + _SECRET_KEYS + r')=([^&/?#\s\'"]*)')
_RE_XM_PWD = re.compile(r'(?i)(_' + _SECRET_KEYS + r')=([^_&/?#\s\'"]*)')    # XM: user=admin_password=X_channel=1
_RE_DICT_PWD = re.compile(r'(?i)([\'"]-?' + _SECRET_KEYS + r'[\'"]\s*[:,]\s*[\'"])([^\'"]*)')  # {'password': 'x'}, ['-passphrase', 'x']
_RE_OPT_PWD = re.compile(r'(?i)((?<![\w-])-' + _SECRET_KEYS + r'\s+)([^\s\'"]+)')   # --ffmpeg "-passphrase x"
_RE_RTMP_KEY = re.compile(r'(?i)(rtmps?://[^/\s\'"]+(?:/[^/\s\'"?#]+)+/)([^/\s\'"?#]+)')   # rtmp://host/app/KEY
_RE_STREAM_KEY = re.compile(r'(/live2(?:\?[^/\s\'"]*)?/)([^\s\'"?#]+)')   # rtmp://host/live2/KEY, live2?backup=1/KEY
_RE_HLS_CID = re.compile(r'([?&]cid=)([^&\s\'"]+)')              # YouTube HLS ingest key
# applied in this order; group 2 of each is the secret (also what the pre-commit hook looks for)
_SECRET_PATTERNS = (_RE_USERINFO, _RE_SRT_SECRET, _RE_QUERY_PWD, _RE_XM_PWD, _RE_DICT_PWD, _RE_OPT_PWD,
                    _RE_STREAM_KEY, _RE_RTMP_KEY, _RE_HLS_CID)

_RE_URL = re.compile(r'([a-z][a-z0-9+.-]*://)([^\s\'"<>]+)', re.I)

def _mask_userinfo(m):
    """user:password@ up to the LAST '@' of a URL: a password with '@' or '/' in it (unencoded, as
    typed in cameras.ini) has no other visible end."""
    scheme, rest = m.group(1), m.group(2)
    at = rest.rfind("@")
    if at < 0:
        return m.group(0)
    user, colon, pwd = rest[:at].partition(":")
    if not colon or pwd == "***" or "/" in user:
        return m.group(0)
    return f"{scheme}{user}:***{rest[at:]}"

def _star(m):
    s, a, b = m.group(0), m.start(2) - m.start(0), m.end(2) - m.start(0)
    return s[:a] + "***" + s[b:]

def find_secrets(text):
    """The passwords and stream keys mask_url would hide in text (used by .githooks/pre-commit)."""
    return [m.group(2) for pat in _SECRET_PATTERNS for m in pat.finditer(str(text)) if m.group(2)]

def mask_url(url) -> str:
    """Hide passwords and stream keys for logs/overlays; works on whole log lines, not only on bare URLs.
    Handles 'scheme://user:pwd@host' (an '@' inside the password included), password=/pwd=/psw=/
    passphrase=/streamid= in queries and XM-style paths ('&' or '_' separated), dict and argv forms
    ('password': 'x', '-passphrase', 'x'), the last path element of rtmp(s) URLs (the stream key on
    YouTube, Twitch, Facebook, Kick, Restream ...) and YouTube HLS ?cid=."""
    if not url: return url or ""
    s = _RE_URL.sub(_mask_userinfo, str(url))
    for pat in _SECRET_PATTERNS:
        s = pat.sub(_star, s)
    return s

def display_url(url) -> str:
    """Short, credential-free form for the on-screen status overlay."""
    if not url: return ""
    s = str(url)
    if s.isdigit(): return f"camera {s}"
    tail = s.split("@")[-1] if "://" in s else s
    return mask_url(tail)



_ANSI_SEQ = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[ -/]*[0-~]")   # CSI, OSC, other ESC
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]")

def printable(text, limit=200):
    """A name as it may appear in a window title, a terminal or a log: terminal escape sequences and
    control characters (newlines included) removed, at most `limit` characters."""
    return _CONTROL_CHARS.sub("", _ANSI_SEQ.sub("", str(text or "")))[:limit].strip()

DRM_ROOT = "/sys/class/drm"


# hardware decoding APIs FFmpeg knows by name, whether the build in use was made with them or not
# An --opengl window asks for OpenGL 3.3 core ('#version 330 core' shaders) and draws from 2.1 on, with the
# same shaders in GLSL 1.40 (saragl.glsl_140: a Raspberry Pi 4 and 5 offer OpenGL 3.1) or in GLSL 1.20
# (saragl.glsl_120: a Raspberry Pi 3 offers 2.1).
# A window hands its picture over without waiting for the screen's vertical sync.  Qt waits for it inside the
# buffer swap, on the window's thread, and that swap is reached through Sara's own event handler: Python's
# interpreter lock is held for as long as it waits, and the decoder's thread, which needs the lock after
# every picture, waits with it.  Measured inside a camera on a Raspberry Pi 3 B+ (its desktop puts the
# screen together on the CPU, and a window that fills it waited 140 ms a picture): the window's thread
# stood in its event handler for 97 % of the time, a decode call took 85 ms by the clock for 25 ms of work,
# and with a recorder beside it the decoder fell behind for good (a reconnection, 6 to 15 s missing in the
# file, six runs of six).  Without the wait: 24 ms a decode call, every picture, five runs of five.  On a
# Raspberry Pi 4, an NVIDIA desktop and an iMac the swap did not wait, and nothing changed.  A desktop's
# compositor shows whole pictures either way; an X server without one may show a picture's upper and lower
# part a refresh apart.
SWAP_INTERVAL = 0

OPENGL_NEEDED = (2, 1)


def opengl_shortfall(major, minor, es=False):
    """What an OpenGL context of this version is called when it is not enough for an --opengl window
    ('OpenGL 2.0', 'OpenGL ES 3.1': a GPU from before 2006, a driver that offers OpenGL ES only), else
    None."""
    if es:
        return f"OpenGL ES {major}.{minor}"
    if (major, minor) < OPENGL_NEEDED:
        return f"OpenGL {major}.{minor}"
    return None


def opaque_windows(gl=None, environ=None):
    """Should a camera's window do without an alpha channel?  It asks for one (what the picture does not
    cover is black at 80 %), and a compositor that draws the screen on the CPU then blends every pixel of
    the window for every picture.  On a Raspberry Pi 3 B+, whose desktop Raspberry Pi OS starts with
    WLR_RENDERER=pixman, labwc took 97 % of a core for one 1080p camera at full screen and the pictures
    came late; a window without alpha goes to the screen as it is, and labwc took under 2 %.  True where
    the environment names that renderer, and for an OpenGL 2.x context (`gl`: the version it has), the
    GPUs desktops do not composite with.  A Raspberry Pi 4's compositor uses the GPU: no difference there."""
    env = os.environ if environ is None else environ
    return env.get("WLR_RENDERER", "").strip().lower() == "pixman" or (gl is not None and tuple(gl) < (3, 0))


def opengl_needs(have):
    """The sentence for `have` (opengl_shortfall), the same in the log and in sara doctor."""
    return (f"--opengl needs OpenGL {OPENGL_NEEDED[0]}.{OPENGL_NEEDED[1]}, and the GPU's driver here offers "
            f"{have}")


UNKNOWN_DEVICE = "type"         # and its number: the name of a device type that PyAV does not know


def _unknown_device(cls, value):
    member = int.__new__(cls, value)
    member._name_, member._value_ = f"{UNKNOWN_DEVICE}{value}", value
    return member


def hw_devices():
    """The device types of this FFmpeg build, by FFmpeg's names.  An FFmpeg with patches has one more than
    FFmpeg itself (V4L2's request API: "v4l2request"), and PyAV's enumeration of them (19.1) is a fixed
    one: "15 is not a valid HWDeviceType" came from its hwdevices_available() and from every decoder that
    lists the device, and no camera started.  The enumeration gets a member for such a number here; the
    number is all that PyAV asks of it."""
    from av.codec import hwaccel
    hwaccel.HWDeviceType._missing_ = classmethod(_unknown_device)
    return [str(x) for x in hwaccel.hwdevices_available()]


KNOWN_HWACCELS = ("cuda", "vaapi", "vdpau", "qsv", "d3d11va", "dxva2", "d3d12va", "videotoolbox", "drm",
                  "opencl", "mediacodec", "vulkan", "amf", "v4l2request")
DRM_VENDORS = {"0x8086": "Intel", "0x1002": "AMD", "0x10de": "NVIDIA"}
NVIDIA_ACCELS = ("cuda", "cuvid", "nvdec")      # --accel values that decode through NVIDIA's driver
ADAPTER_ACCELS = ("d3d11va", "d3d12va", "dxva2")    # Windows' decoders: --gpu N is one of Windows' adapters
NVIDIA_VENDOR = 0x10DE


def dxgi_adapters():
    """[(name, PCI vendor id)] of the GPUs Windows has, in the order DXGI lists them: the order --gpu N
    counts with --accel d3d11va and d3d12va (FFmpeg hands N to EnumAdapters), the one that drives the main
    display first.  Without the "Microsoft Basic Render Driver", which is a software adapter and always
    the last.  [] on another system, or when DXGI does not answer."""
    if not (WINDOWS or MSYS):
        return []
    try:
        import ctypes
        from ctypes import wintypes as W

        class GUID(ctypes.Structure):
            _fields_ = [("d1", W.DWORD), ("d2", W.WORD), ("d3", W.WORD), ("d4", ctypes.c_ubyte * 8)]

        class DESC1(ctypes.Structure):                       # DXGI_ADAPTER_DESC1
            _fields_ = [("Description", W.WCHAR * 128), ("VendorId", W.UINT), ("DeviceId", W.UINT),
                        ("SubSysId", W.UINT), ("Revision", W.UINT), ("DedicatedVideoMemory", ctypes.c_size_t),
                        ("DedicatedSystemMemory", ctypes.c_size_t), ("SharedSystemMemory", ctypes.c_size_t),
                        ("LuidLow", W.DWORD), ("LuidHigh", W.LONG), ("Flags", W.UINT)]

        def method(obj, index, restype, *argtypes):          # a COM object's method by its place in the vtable
            vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])

        iid = GUID(0x770aae78, 0xf26f, 0x4dba, (ctypes.c_ubyte * 8)(0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87))
        create = ctypes.WinDLL("dxgi").CreateDXGIFactory1    # IDXGIFactory1
        create.argtypes, create.restype = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)], ctypes.c_long
        factory = ctypes.c_void_p()
        if create(ctypes.byref(iid), ctypes.byref(factory)) < 0 or not factory:
            return []
        found = []
        try:
            for i in range(16):
                adapter = ctypes.c_void_p()
                enum = method(factory, 12, ctypes.c_long, W.UINT, ctypes.POINTER(ctypes.c_void_p))     # EnumAdapters1
                if enum(factory, i, ctypes.byref(adapter)) < 0 or not adapter:
                    break
                try:
                    d = DESC1()
                    if method(adapter, 10, ctypes.c_long, ctypes.POINTER(DESC1))(adapter, ctypes.byref(d)) >= 0 \
                            and not d.Flags & 2:             # GetDesc1; DXGI_ADAPTER_FLAG_SOFTWARE
                        found.append((d.Description.strip(), int(d.VendorId)))
                finally:
                    method(adapter, 2, W.ULONG)(adapter)     # Release
        finally:
            method(factory, 2, W.ULONG)(factory)
        return found
    except Exception:
        return []


def drm_gpus(root="/sys/class/drm"):
    """[(vendor, 'vvvv:dddd', kernel driver, render node)] of the GPUs the Linux kernel has: the integrated
    one next to the NVIDIA cards too, which nvidia-smi does not list."""
    out = []
    for card in sorted(glob.glob(os.path.join(root, "card[0-9]*"))):
        if "-" in os.path.basename(card):                 # card1-HDMI-A-1: a connector, not a GPU
            continue
        dev = os.path.join(card, "device")
        try:
            with open(os.path.join(dev, "vendor")) as f: vendor = f.read().strip()
            with open(os.path.join(dev, "device")) as f: device = f.read().strip()
        except OSError:
            continue
        try:
            driver = os.path.basename(os.readlink(os.path.join(dev, "driver")))
        except OSError:
            driver = "no driver"
        node = next((os.path.basename(n) for n in sorted(glob.glob(os.path.join(dev, "drm", "renderD*")))), "no render node")
        out.append((DRM_VENDORS.get(vendor, vendor), f"{vendor[2:]}:{device[2:]}", driver, node))
    return out


def pci_gpus(root="/sys/bus/pci/devices"):
    """[(vendor, 'vvvv:dddd', kernel driver)] of the display controllers on the PCI bus.  Unlike drm_gpus
    this does not depend on a driver having made a DRM device: a server whose NVIDIA cards only compute
    has none for them."""
    out = []
    for dev in sorted(glob.glob(os.path.join(root, "*"))):
        try:
            with open(os.path.join(dev, "class")) as f:
                if not f.read().strip().lower().startswith("0x03"):
                    continue
            with open(os.path.join(dev, "vendor")) as f: vendor = f.read().strip().lower()
            with open(os.path.join(dev, "device")) as f: device = f.read().strip().lower()
        except OSError:
            continue
        try:
            driver = os.path.basename(os.readlink(os.path.join(dev, "driver")))
        except OSError:
            driver = "no driver"
        out.append((DRM_VENDORS.get(vendor, vendor), f"{vendor[2:]}:{device[2:]}", driver))
    return out


def windows_gpus():
    """pci_gpus' list on Windows: the display controllers Plug and Play has on the PCI bus now, each with
    its driver's service ('nvlddmkm', 'amdwddmg', 'BasicDisplay'), and after them the adapters DXGI lists
    whose maker is not among those (a virtual machine's share of its host's card is no PCI device).  A
    card that was taken out is in neither, though its driver, nvidia-smi and its registry entries stay
    (a PC whose RTX 4090 had left, November 2026); one that only computes is on the bus, and DXGI does
    not list it.  [] on another system, or when Windows does not answer."""
    if not (WINDOWS or MSYS):
        return []
    found = []
    try:
        import ctypes
        cm = ctypes.WinDLL("cfgmgr32")
        present = 0x1 | 0x100                                # CM_GETIDLIST_FILTER_ENUMERATOR | ..._PRESENT
        size = ctypes.c_ulong()
        if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "PCI", present) or not size.value:
            return []
        buf = ctypes.create_unicode_buffer(size.value)
        if cm.CM_Get_Device_ID_ListW("PCI", buf, size.value, present):
            return []
        ids = buf[:size.value]

        def prop(node, which):                               # a device's property; NULs between its strings
            text, n = ctypes.create_unicode_buffer(2048), ctypes.c_ulong(4096)
            if cm.CM_Get_DevNode_Registry_PropertyW(node, which, None, text, ctypes.byref(n), 0):
                return ""
            return text[:n.value // 2].strip("\0")

        for dev in filter(None, ids.split("\0")):
            m = re.match(r"PCI\\VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})", dev.upper())
            node = ctypes.c_ulong()
            if not m or cm.CM_Locate_DevNodeW(ctypes.byref(node), dev, 0):
                continue
            if "&CC_03" not in prop(node, 2).upper():        # CM_DRP_HARDWAREID: ...&CC_030000 = display controller
                continue
            vendor = "0x" + m.group(1).lower()
            found.append((DRM_VENDORS.get(vendor, vendor), f"{m.group(1)}:{m.group(2)}".lower(),
                          prop(node, 5) or "no driver"))     # CM_DRP_SERVICE
    except Exception:
        return []                                            # the bus was not read: DXGI's list alone is no ground
    makers = {g[0] for g in found}
    for _, vendor_id in dxgi_adapters():
        vendor = f"0x{vendor_id:04x}"
        if DRM_VENDORS.get(vendor, vendor) not in makers:
            makers.add(DRM_VENDORS.get(vendor, vendor))
            found.append((DRM_VENDORS.get(vendor, vendor), f"{vendor_id:04x}:----", "DXGI"))
    return found


# What FFmpeg's ..._v4l2m2m decoders hand to the kernel: the camera's stream as it comes.  A device takes it
# on its OUTPUT queue under one of these names.  A stateless decoder (a Raspberry Pi 5's for HEVC: 'S265')
# wants the stream taken apart first, which this FFmpeg has no part for.
V4L2_STREAM_FORMATS = {"H264": "h264", "HEVC": "hevc", "MPG1": "mpeg1video", "MPG2": "mpeg2video",
                       "MPG4": "mpeg4", "H263": "h263", "VC1G": "vc1", "VP80": "vp8", "VP90": "vp9"}
# A stateless decoder's names for the same: slices or whole frames, taken apart by FFmpeg's V4L2 request
# code (--accel v4l2request: Rockchip's; --accel drm: a Raspberry Pi's), which the wheels are built without.
V4L2_REQUEST_FORMATS = {"S264": "h264", "S265": "hevc", "AV1F": "av1", "VP9F": "vp9", "VP8F": "vp8",
                        "MG2S": "mpeg2video"}
_VIDIOC_QUERYCAP, _VIDIOC_ENUM_FMT = 0x80685600, 0xC0405602
_V4L2_M2M = 0x4000 | 0x8000             # V4L2_CAP_VIDEO_M2M_MPLANE, V4L2_CAP_VIDEO_M2M
_V4L2_OUTPUT_QUEUES = (10, 2)           # V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE, V4L2_BUF_TYPE_VIDEO_OUTPUT


def v4l2_decoders(pattern="/dev/video*", formats=V4L2_STREAM_FORMATS):
    """The codecs (FFmpeg's names) a V4L2 decoder of this machine takes as a stream, sorted: what
    --accel v4l2m2m can decode here (with V4L2_REQUEST_FORMATS: what its stateless decoders decode).  None
    where that cannot be asked (not Linux, or a device that this user may not open)."""
    if not LINUX:
        return None
    try:
        import fcntl
        import struct
    except ImportError:
        return None
    found = set()
    for dev in sorted(glob.glob(pattern)):
        try:
            fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
        except PermissionError:
            return None
        except OSError:
            continue
        try:
            cap = bytearray(104)
            fcntl.ioctl(fd, _VIDIOC_QUERYCAP, cap)
            caps, device_caps = struct.unpack_from("II", cap, 84)
            if not (device_caps if caps & 0x80000000 else caps) & _V4L2_M2M:
                continue
            for queue in _V4L2_OUTPUT_QUEUES:
                for i in range(64):
                    fmt = bytearray(64)
                    struct.pack_into("II", fmt, 0, i, queue)
                    try:
                        fcntl.ioctl(fd, _VIDIOC_ENUM_FMT, fmt)
                    except OSError:
                        break
                    codec = formats.get(bytes(fmt[44:48]).decode("ascii", "replace"))
                    if codec:
                        found.add(codec)
        except OSError:
            pass
        finally:
            os.close(fd)
    return sorted(found)


def v4l2_obstacle(decoders, model="", stateless=()):
    """The sentence for a machine whose V4L2 devices decode no stream (`decoders`: v4l2_decoders());
    None when one does, or when nothing is known.  `stateless`: the codecs its stateless decoders have."""
    if decoders is None or decoders:
        return None
    why = ""
    if "raspberry pi 5" in model.lower():
        why = (" (a Raspberry Pi 5 has no H.264 decoder, and its HEVC decoder is of the stateless kind: that one "
               "is --accel drm's, with an FFmpeg built for it)")
    elif stateless:
        why = (f" (its decoders, for {', '.join(stateless)}, are of the stateless kind: those are "
               f"--accel v4l2request's, with an FFmpeg built for it)")
    return f"this machine has no V4L2 decoder that takes a camera's stream{why}"


def listed(names):
    """'hevc', 'hevc and h264', 'hevc, h264 and vp9'"""
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def v4l2_stateless():
    """The codecs this machine's stateless V4L2 decoders decode, sorted; empty where there is none to ask."""
    return v4l2_decoders(formats=V4L2_REQUEST_FORMATS) or []


def board_model(path="/proc/device-tree/model"):
    """What an ARM board calls itself ('Raspberry Pi 5 Model B Rev 1.1'), '' elsewhere."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip("\x00 \n")
    except OSError:
        return ""


# --accel values that are one GPU maker's, and the sentence for a machine without a GPU of that maker
ACCEL_MAKER = {**{a: "NVIDIA" for a in NVIDIA_ACCELS}, "qsv": "Intel", "amf": "AMD"}
NO_GPU_OF = {"NVIDIA": "this machine has no NVIDIA GPU",
             "Intel": "this machine has no Intel GPU, and Quick Sync is Intel's",
             "AMD": "this machine has no AMD GPU, and AMF is AMD's"}


def accel_obstacle(accel, gpus=None):
    """What stands between --accel and this machine whatever is installed in Python, in words for the log
    and for sara doctor; None when nothing is known to (always on a Mac; for a GPU's API also where the
    system shows no display controller at all: a container, an ARM board).  `gpus`: pci_gpus(), on
    Windows windows_gpus()."""
    a = (accel or "").lower()
    if a == "v4l2m2m":
        return v4l2_obstacle(v4l2_decoders(), board_model(), v4l2_stateless())
    maker = ACCEL_MAKER.get(a)
    if not maker:
        return None
    if gpus is None:
        gpus = pci_gpus() if LINUX and not WSL else windows_gpus()      # WSL reaches the GPU through /dev/dxg
    if not gpus:
        return None
    theirs = [g for g in gpus if g[0] == maker]
    if not theirs:
        return NO_GPU_OF[maker]
    if maker == "NVIDIA" and all(g[2] == "nouveau" for g in theirs):
        return ("the NVIDIA card runs on the nouveau driver, and NVIDIA's decoder (NVDEC) comes with "
                "NVIDIA's own driver only")
    return None


def nvidia_driver_missing(gpus=None):
    """The sentence for a Linux machine whose NVIDIA cards are on the PCI bus with no kernel driver at all:
    NVIDIA's driver is not installed, or its module is not loaded (none built for the kernel an update
    brought; one that Secure Boot refuses because the firmware does not hold its key, as after a new
    mainboard or a BIOS update).  None when a card has a driver, or where that cannot be asked.  FFmpeg's
    own words for it are "Generic error in an external library" (the decoder) and "Unknown error occurred"
    (NVENC).  To be asked after a decoder or an encoder did not open, never in place of trying: on a
    machine where nothing has needed the card yet (a server without a desktop) the module is loaded by
    the first program that opens CUDA, and until then the card looks the same.  For that reason it is not
    one of accel_obstacle's cases either, and a camera asks again.  `gpus`: pci_gpus()."""
    if gpus is None:
        gpus = pci_gpus() if LINUX and not WSL else []
    nvidia = [g for g in gpus if g[0] == "NVIDIA"]
    if not nvidia or any(g[2] != "no driver" for g in nvidia):
        return None
    return ("the NVIDIA card has no kernel driver: NVIDIA's driver is not installed, or its module is not "
            "loaded; sara doctor says which")


_ERR_LOG = re.compile(r"last error log:\s*(?:\[[^\]]*\]\s*)?(.+)$", re.S)
# FFmpeg's words when a GPU maker's library is not on the machine, and ours for it
_ERR_MEANS = (
    (("Cannot load libnvcuvid", "Failed loading nvcuvid", "Cannot load libcuda", "Could not dynamically load CUDA",
      "Cannot load nvcuvid", "Cannot load nvcuda", "Cannot load cu"), "NVIDIA's driver is not installed, or is too old for this FFmpeg"),
    (("Cannot load libnvidia-encode", "Cannot load nvEncodeAPI"), "NVIDIA's driver is not installed, or is too old for this FFmpeg"),
)


def hw_err(e) -> str:
    """short_err for a hardware decoder or encoder that did not open: FFmpeg's own last line belongs to
    it ('Operation not permitted' alone was all the log had of a missing NVIDIA library), and what that
    line means where it is one of the usual ones."""
    text = str(e)
    head = re.sub(r"\s+returned -?\d+$", "", short_err(text.split("; last error log")[0]))
    m = _ERR_LOG.search(text)
    last = " ".join(m.group(1).split()).rstrip(".") if m else ""
    if not last:
        return head
    for needles, meaning in _ERR_MEANS:
        if any(n in last for n in needles):
            return f"{head}: {last} ({meaning})"
    return f"{head}: {last}"


# Windows' error 4551, as an ImportError carries it: "DLL load failed while importing QtCore: An Application
# Control policy has blocked this file."  Smart App Control of Windows 11, or a policy an administrator set,
# loads only program files that are signed or that Microsoft's service knows, and what MSYS2 packages or a
# compiler on the PC made is neither.  Seen 2026-11-20: a fresh Windows 11 had it in evaluation mode and
# switched it on by itself nine days later; from then on Option B ended at its first import, and MSYS2's own
# `sleep` with "Permission denied".  Option A (python.org's Python, wheels from PyPI) ran on as before.
_POLICY_BLOCK = "Application Control policy has blocked"
POLICY_HELP = ("Windows refused the file: Smart App Control (Windows Security, App & browser control) or a policy "
               "of an administrator loads only program files that are signed or widely known, and what MSYS2 "
               "packages or a compiler on this PC made is neither. Sara on python.org's Python with the wheels "
               "from PyPI (docs/install.md, Option A) runs with Smart App Control on")


def policy_block(e, local=None):
    """True when `e` (an exception or its text) says that Windows' application control refused a file.
    A Windows in another language words error 4551 its own way: `local` is that sentence."""
    text = str(e)
    if _POLICY_BLOCK in text:
        return True
    if local is None and WINDOWS:
        try:
            import ctypes
            local = ctypes.FormatError(4551)
        except (OSError, AttributeError, ValueError):
            local = ""
    local = (local or "").strip().rstrip(".")
    return bool(local) and local in text


def smart_app_control(read=None):
    """"on", "evaluation" or "off" for Windows 11's Smart App Control; None on another system, on a Windows
    without it, and where the registry does not say.  In evaluation mode Windows decides by itself, some
    days after the install, whether it switches it on."""
    if read is None:
        if not WINDOWS:
            return None

        def read():
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\CI\Policy") as key:
                return winreg.QueryValueEx(key, "VerifiedAndReputablePolicyState")[0]
    try:
        return {0: "off", 1: "on", 2: "evaluation"}.get(read())
    except (OSError, ImportError):
        return None


def answers_for(pid=None, ask=None):
    """macOS: (pid, program name) of the process that answers for this one where the system asks whose a
    process is: the Terminal a command was typed in, the ssh login, or the process itself (the launcher
    starts cameras that way on macOS 15 and later, macself.py).  None on another system and where the call
    (a private one of libSystem) is not there.

    macOS 15 and later keep a process off the local network once that other program has ended, and a process
    that answers for itself until the user has allowed it: every connection to a camera then fails at once
    with "No route to host".  Asked after the other program's end, the call names the asking process (macOS
    27.0 on an M6: Terminal 1323, then the Python process's own pid), so a camera process asks when it starts
    and looks later whether that pid still lives (`process_gone`)."""
    if ask is None:
        if not MAC:
            return None

        def ask(pid):
            import ctypes
            libc = ctypes.CDLL(None)
            call = libc.responsibility_get_pid_responsible_for_pid
            call.argtypes, call.restype = [ctypes.c_int], ctypes.c_int
            owner = call(pid)
            path = ctypes.create_string_buffer(4096)        # proc_name() refuses root's sshd-session, this does not
            n = libc.proc_pidpath(owner, path, len(path)) if owner > 1 else 0
            return owner, os.path.basename(os.fsdecode(path.value)) if n > 0 else ""
    pid = os.getpid() if pid is None else pid
    try:
        owner, name = ask(pid)
    except (OSError, AttributeError, ValueError, TypeError):
        return None
    return (owner, name) if owner > 1 else None


def process_gone(pid):
    """True when no process has this pid any more (one of another user's that lives is not gone).  Never
    True on Windows, where os.kill(pid, 0) is no question but a Ctrl+C sent to that process group."""
    if WINDOWS:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def av_import_help(e):
    """What to tell a user whose `import av` raised `e`.  PyAV that is not installed is one thing; one
    that is installed and cannot load is a build of one's own whose FFmpeg has lost a system library
    (a distribution upgrade brings a new libx264, libx265 ...), and `pip install -e .`,
    which the message used to recommend, answers that the requirement is satisfied."""
    text = " ".join(str(e).split())
    if isinstance(e, ModuleNotFoundError) and getattr(e, "name", "") in ("av", None, ""):
        return "av (PyAV) is required. Run 'pip install -e .' in Sara's folder"
    if policy_block(e):
        return f"av (PyAV) is installed but does not load ({text[:200]}). {POLICY_HELP}"
    lib = re.search(r"(lib[\w.+-]+\.so[\w.]*): cannot open shared object file", text)
    what = (f"cannot load {lib.group(1)}: the FFmpeg it was built against has lost a system library "
            f"(a distribution upgrade replaces libx264, libx265 and others), or LD_LIBRARY_PATH in [env] of "
            f"cameras.ini no longer leads to that FFmpeg") if lib else f"does not load ({text[:200]})"
    return (f"av (PyAV) is installed but {what}. A build of your own: build it again (docs/custom-ffmpeg.md); "
            f"the wheel from PyPI: pip install --force-reinstall av")


# Wheels from PyPI that are built for x86-64-v2 (SSE4.2, POPCNT): from which release on, and the newest that
# still runs on an older CPU. Seen on an Atom D525: the newer ones end the process with an illegal
# instruction at import, before Python can say a word (PySide6: in libshiboken6).
CPU_V2_WHEELS = (("PySide6", (6, 10), "6.9.3"), ("numpy", (2, 4), "2.3.5"))
# The distribution pip knows a package by, where that is not the package's name: pyproject.toml asks for
# PySide6_Essentials (the Qt modules Sara uses: QtCore, QtGui, QtNetwork, QtOpenGL, QtSvg), not for the PySide6 that
# brings Qt's add-ons and its web engine along (350 MB more to download, which a board with 1 GB of memory
# could not even hold in its /tmp while pip worked: Raspberry Pi 3 B+).
WHEEL_DISTRIBUTIONS = {"PySide6": "PySide6_Essentials"}


def cpu_has_sse42(cpuinfo="/proc/cpuinfo"):
    """False when Linux says of an x86 CPU that it lacks SSE4.2 or POPCNT; True when it has them, and
    wherever nothing is known (another system, another architecture)."""
    if not LINUX or platform.machine().lower() not in ("x86_64", "amd64"):
        return True
    try:
        with open(cpuinfo, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("flags"):
                    return {"sse4_2", "popcnt"} <= set(line.split(":", 1)[1].split())
    except (OSError, IndexError):
        pass
    return True


def wheels_too_new_for_cpu(cpuinfo="/proc/cpuinfo", installed=None):
    """[(package, its version, the newest version that runs here)] of the installed packages this CPU
    cannot run.  Nothing is imported for it: importing them is what ends the process."""
    if cpu_has_sse42(cpuinfo):
        return []
    if installed is None:
        from importlib import metadata

        def installed(name):
            try:
                return metadata.version(name)
            except Exception:
                return None
    out = []
    for name, first, last in CPU_V2_WHEELS:
        have = installed(WHEEL_DISTRIBUTIONS.get(name, name)) or installed(name)
        if have and tuple(int(x) for x in re.findall(r"\d+", have)[:2]) >= first:
            out.append((name, have, last))
    return out


def cpu_message(wheels=None):
    """One line for a user whose CPU cannot run what is installed, or None."""
    wheels = wheels_too_new_for_cpu() if wheels is None else wheels
    if not wheels:
        return None
    have = " and ".join(f"{n} {v}" for n, v, _ in wheels)
    pip = " ".join(f"{WHEEL_DISTRIBUTIONS.get(n, n)}=={last}" for n, _, last in wheels)
    return (f"this CPU has no SSE4.2, and {have} {'are' if len(wheels) > 1 else 'is'} built for it "
            f"(an `Illegal instruction` ends whatever imports {'them' if len(wheels) > 1 else 'it'}): "
            f"{sys.executable} -m pip install {pip}   (docs/install.md, A CPU without SSE4.2)")


def driver_own_libgl():
    """A system whose libGL.so.1 is the GPU driver's own (NVIDIA's legacy 340 series, older than libglvnd)
    still has libglvnd's libGLX.so.0, and PyOpenGL takes that one first.  Loaded for everyone to see, it
    answered Qt's GLX calls too, with Mesa behind it (`Could not initialize GLX`, and the window was gone),
    and PyOpenGL asked it for a current context that the driver's library had made (`no valid context`).
    PyOpenGL is given the driver's library for OpenGL and GLX alike.  True when that was done.  To be
    called before OpenGL.GL is imported, for a GLX window on Linux."""
    if not LINUX:
        return False
    try:
        import ctypes
        gl = ctypes.CDLL("libGL.so.1", mode=ctypes.RTLD_GLOBAL)
        with open("/proc/self/maps") as f:
            if "libGLdispatch" in f.read():
                return False                    # libglvnd's libGL: what PyOpenGL chooses by itself is right
        import OpenGL.platform as platform      # this loads libGLX.so.0 and takes its glXGetCurrentContext
        current = gl.glXGetCurrentContext
        current.restype = ctypes.c_void_p
        impl = platform.PLATFORM
        impl.GL = impl.GLX = gl
        impl.GetCurrentContext = impl.CurrentContextIsValid = current
        platform.GetCurrentContext = platform.CurrentContextIsValid = current
        return True
    except Exception:
        return False


def vaapi_node(gpu_idx=None, root=None):
    """The DRM render node --accel vaapi and the *_vaapi encoders use.  An index (--gpu N, or the launcher's
    SARA_GPU_DEVICES) names /dev/dri/renderD(128+N).  None, nothing asked for, is the first node that is
    not an NVIDIA card, whose driver has no VAAPI: next to NVIDIA cards the integrated Intel or AMD GPU is
    renderD128 on one machine and renderD129 on the next.  renderD128 when the kernel tells nothing."""
    try:
        if gpu_idx is not None:
            return f"/dev/dri/renderD{128 + int(gpu_idx)}"
    except (TypeError, ValueError):
        pass
    nodes = []
    for p in glob.glob(os.path.join(root or DRM_ROOT, "renderD[0-9]*")):
        try:
            with open(os.path.join(p, "device", "vendor")) as f:
                nodes.append((int(os.path.basename(p)[7:]), f.read().strip().lower()))
        except (OSError, ValueError):
            continue
    for n, vendor in sorted(nodes):
        if vendor != "0x10de":
            return f"/dev/dri/renderD{n}"
    return "/dev/dri/renderD128"


def parse_geom(text):
    """'x,y,w,h' (a --geometry value, a layout entry, a control message) -> (x, y, w, h), w and h
    positive and every value within what a window can have; None for anything else."""
    try:
        x, y, w, h = (int(v) for v in str(text).split(","))
    except (TypeError, ValueError):
        return None
    if not (0 < w <= 100_000 and 0 < h <= 100_000 and -1_000_000 <= x <= 1_000_000 and -1_000_000 <= y <= 1_000_000):
        return None
    return x, y, w, h

def parse_zoom(text):
    """'rx,ry,rw,rh' (a --zoom value, a layout entry, a control message) -> ratios of the picture, each
    finite, the origin inside the picture, the size positive and at most the picture; None otherwise."""
    try:
        rx, ry, rw, rh = (float(v) for v in str(text).split(","))
    except (TypeError, ValueError):
        return None
    if any(v != v or abs(v) == float("inf") for v in (rx, ry, rw, rh)):       # NaN / inf
        return None
    if not (0.0 <= rx < 1.0 and 0.0 <= ry < 1.0 and 0.0 < rw <= 1.0 and 0.0 < rh <= 1.0):
        return None
    return rx, ry, rw, rh

def parse_tile(text):
    """'I/N' (a --tile value: cell I of N, counted from 1) -> (I, N); None for anything else."""
    try:
        i, n = (int(v) for v in str(text).split("/"))
    except (TypeError, ValueError):
        return None
    return (i, n) if 1 <= i <= n <= 10_000 else None


def tile_rect(i, n, area, grid=20, ratio=16 / 9):
    """(x, y, w, h) of cell i of n (from 1, row by row) in a grid of equal windows on area = (x, y, w, h),
    the screen without its panels. The columns are the count that gives the largest windows of the given
    shape; one grid step stays free between neighbours and to the area's edges, a window is at most a
    third of the area high (two cameras do not take over the screen), its height a multiple of the grid
    step as the keyboard resizing keeps it, and the block of cells is centred."""
    ax, ay, aw, ah = area
    gap = g = max(1, int(grid))
    best = None
    for cols in range(1, n + 1):
        rows = -(-n // cols)
        h = min((ah - gap * (rows + 1)) / rows, (aw - gap * (cols + 1)) / cols / ratio)
        if best is None or h > best[0]:
            best = (h, cols, rows)
    h, cols, rows = best
    h = min(h, ah / 3)
    h = max(g, int(h // g) * g) if h >= g else max(1, int(h))       # more windows than the area holds: tiny
    w = max(1, round(h * ratio))
    x0 = ax + max(0, (aw - (cols * w + (cols - 1) * gap)) // 2)
    y0 = ay + max(0, (ah - (rows * h + (rows - 1) * gap)) // 2)
    r, c = divmod(i - 1, cols)
    return x0 + c * (w + gap), y0 + r * (h + gap), w, h


# ---- screens and grids for `sara screens` and `sara place` (no Qt here but in qt_screens) ----------------------

def geom_text(r):
    """(x, y, w, h) -> "x,y,w,h"."""
    return ",".join(str(int(v)) for v in r)


def number_screens(screens):
    """Screens as dicts with x, y, width, height -> the same, sorted left to right, then top to bottom (by x, then y),
    each with its number from 1 in "screen": "the left monitor" is 1.  The one numbering of the window and the
    launcher."""
    out = sorted((dict(s) for s in screens), key=lambda s: (s["x"], s["y"]))
    for n, s in enumerate(out, 1):
        s["screen"] = n
    return out


def screen_at(rect, screens):
    """The number of the screen the centre of rect = (x, y, w, h) is on (numbered screens), else None."""
    if not rect:
        return None
    cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    for s in screens:
        if s["x"] <= cx < s["x"] + s["width"] and s["y"] <= cy < s["y"] + s["height"]:
            return s["screen"]
    return None


def overlap(a, b):
    """Do two rectangles (x, y, w, h) cover a common area (not only an edge)?"""
    return (a and b and min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0])
            and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1]))


def parse_cells(text):
    """'3x2' (columns x rows) -> (3, 2); None for anything else."""
    m = re.fullmatch(r"\s*(\d{1,3})\s*[xX×]\s*(\d{1,3})\s*", str(text))
    if not m:
        return None
    c, r = int(m.group(1)), int(m.group(2))
    return (c, r) if 1 <= c <= 100 and 1 <= r <= 100 else None


def grid_cells(cols, rows, n, first=1, span=(1, 1)):
    """The cells of n cameras on a grid of cols x rows, counted from 1 in reading order: the first camera takes
    cell `first` (with a block of span = (columns, rows) cells from there), the others the cells after it that are
    free, in reading order -> [[cells] per camera].  ValueError with the reason where they do not fit."""
    total = cols * rows
    if not 1 <= first <= total:
        raise ValueError(f"the grid {cols}x{rows} has cells 1 to {total}, not {first}")
    r0, c0 = divmod(first - 1, cols)
    sc, sr = span
    if c0 + sc > cols or r0 + sr > rows:
        raise ValueError(f"a block of {sc}x{sr} from cell {first} leaves the grid {cols}x{rows} (it would reach "
                         f"column {c0 + sc} and row {r0 + sr})")
    block = [(r0 + r) * cols + c0 + c + 1 for r in range(sr) for c in range(sc)]
    free = [k for k in range(first + 1, total + 1) if k not in block]
    if n - 1 > len(free):
        raise ValueError(f"{n} cameras and {len(free) + 1} places from cell {first} of the grid {cols}x{rows}"
                         + (f" (the first takes {len(block)} cells)" if len(block) > 1 else ""))
    return [block] + [[k] for k in free[:n - 1]]


def _cell_size(aw, ah, cols, rows, ratio, fill, gap):
    """(cell width, cell height, block's left, block's top offsets) on an area aw x ah."""
    if fill:
        return (aw - gap * (cols + 1)) / cols, (ah - gap * (rows + 1)) / rows, gap, gap
    h = max(1.0, min((ah - gap * (rows + 1)) / rows, (aw - gap * (cols + 1)) / cols / ratio))
    w = h * ratio
    return w, h, (aw - cols * w - (cols - 1) * gap) / 2, (ah - rows * h - (rows - 1) * gap) / 2


def picture_size(aw, ah, cols, rows, ratio, fill=False, gap=0):
    """How large a picture of this shape is in one cell (its height): what a grid is chosen by."""
    cw, ch, _, _ = _cell_size(aw, ah, cols, rows, ratio, fill, gap)
    return min(ch, cw / ratio)


def choose_grid(area, n, ratio, fill=False, gap=0, span=(1, 1)):
    """Columns and rows for n cameras on area (x, y, w, h), the first with a block of `span`: the grid whose
    pictures are largest (as tile_rect chooses, without its limit of a third of the height), among those the
    cameras fit -> (cols, rows)."""
    need = n + span[0] * span[1] - 1
    found = []
    for cols in range(1, need + 1):
        rows = -(-need // cols)
        for r in (rows, rows + 1):              # (a block can need one row more)
            try:
                grid_cells(cols, r, n, 1, span)
            except ValueError:
                continue
            # among grids of pictures as large (to the pixel), the one with fewer cells, then more columns on a wide
            # area (3x2 rather than 2x3 on a 16:9 monitor) and more rows on a tall one
            found.append((-round(picture_size(area[2], area[3], cols, r, ratio, fill, gap)), cols * r,
                          -cols if area[2] >= area[3] else cols, cols, r))
            break
    if not found:
        return span[0], span[1] + n - 1
    return min(found)[3:]


def grid_rects(area, cols, rows, cells, ratios, fill=False, gap=0, ratio=None):
    """The window of each camera on a grid of cols x rows over area = (x, y, w, h): cells as grid_cells gives them,
    ratios the shape (width / height) of what each shows -> [(x, y, w, h)].  With `fill` each takes its whole cell
    (block); else the cells have the shape `ratio` (default: the one most of them have) and one size in whole
    pixels, the block of cells is centred on the area, and each window takes its block where its shape is the
    block's within 1 %, else is as large as its picture fits its block, centred in it.  `gap` pixels stay free
    between neighbours and to the area's edges."""
    ax, ay, aw, ah = area
    if ratio is None:
        counts = {}
        for r in ratios:
            counts[round(r, 2)] = counts.get(round(r, 2), 0) + 1
        best = max(counts.values())
        ratio = next(r for r in ratios if counts[round(r, 2)] == best)
    cw, ch, ox, oy = _cell_size(aw, ah, cols, rows, ratio, fill, gap)
    if not fill:            # one whole-pixel cell for the grid, the block of cells centred with what is left over:
        cw, ch = max(1, int(cw)), max(1, int(ch))       # windows of one shape one size, edges in line
        ox, oy = (aw - cols * cw - (cols - 1) * gap) // 2, (ah - rows * ch - (rows - 1) * gap) // 2
    out = []
    for block, r in zip(cells, ratios):
        rs = [(k - 1) // cols for k in block]
        cs = [(k - 1) % cols for k in block]
        x0, y0 = ax + ox + min(cs) * (cw + gap), ay + oy + min(rs) * (ch + gap)
        x1 = x0 + (max(cs) - min(cs) + 1) * cw + (max(cs) - min(cs)) * gap
        y1 = y0 + (max(rs) - min(rs) + 1) * ch + (max(rs) - min(rs)) * gap
        left, top, right, bottom = round(x0), round(y0), round(x1), round(y1)
        bw, bh = max(1, right - left), max(1, bottom - top)
        if fill:
            out.append((left, top, bw, bh))
            continue
        if abs(r - bw / bh) < 0.01 * bw / bh:          # (its block's shape within 1 %: the whole block, on the
            out.append((left, top, bw, bh))             # grid's lines)
            continue
        if bw / bh > r:
            w, h = max(1, round(bh * r)), bh
        else:
            w, h = bw, max(1, round(bw / r))
        out.append((left + (bw - w) // 2, top + (bh - h) // 2, w, h))
    return out


def _cut(r, s):
    """The part of rectangle r (x, y, w, h) inside s, or None where they do not overlap."""
    x0, y0 = max(r[0], s[0]), max(r[1], s[1])
    x1, y1 = min(r[0] + r[2], s[0] + s[2]), min(r[1] + r[3], s[1] + s[3])
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


def pick_workareas(wholes, gtk=None, net=None, desktop=0):
    """The usable part of each screen (wholes: [(x, y, w, h)]) from the X root window's properties: `gtk` the
    values of _GTK_WORKAREAS_D<desktop> (x, y, w, h a monitor, as Mutter and Muffin write them), else `net` those
    of _NET_WORKAREA (x, y, w, h a desktop: one rectangle for all monitors), cut to each screen -> [(x, y, w, h)
    or None where neither says it]."""
    out = []
    for whole in wholes:
        found = None
        if gtk and len(gtk) >= 4:
            cuts = [c for c in (_cut(tuple(gtk[i:i + 4]), whole) for i in range(0, len(gtk) - 3, 4)) if c]
            found = max(cuts, key=lambda c: c[2] * c[3]) if cuts else None
        if found is None and net and len(net) >= 4 * (desktop + 1):
            found = _cut(tuple(net[4 * desktop:4 * desktop + 4]), whole)
        out.append(found)
    return out


class X11:
    """A connection of its own to the X server ($DISPLAY) through libxcb with ctypes (Qt's xcb platform loads it
    anyway), for what Qt does not tell or ask: `with X11() as x:`.  OSError without a server."""
    def __enter__(self):
        import ctypes as C
        import ctypes.util

        class Cookie(C.Structure):
            _fields_ = [("sequence", C.c_uint)]

        class Iter(C.Structure):
            _fields_ = [("data", C.c_void_p), ("rem", C.c_int), ("index", C.c_int)]

        self.C, self.Cookie, self.Iter, self.conn = C, Cookie, Iter, None
        self.xcb = xcb = C.CDLL(ctypes.util.find_library("xcb") or "libxcb.so.1")
        self.libc = C.CDLL(None)
        vp, ui, u8 = C.c_void_p, C.c_uint32, C.c_uint8
        self.libc.free.argtypes = [vp]
        for name, result, args in (
                ("connect", vp, [C.c_char_p, C.POINTER(C.c_int)]), ("connection_has_error", C.c_int, [vp]),
                ("disconnect", None, [vp]), ("get_setup", vp, [vp]), ("setup_roots_iterator", Iter, [vp]),
                ("screen_next", None, [C.POINTER(Iter)]),
                ("intern_atom", Cookie, [vp, u8, C.c_uint16, C.c_char_p]), ("intern_atom_reply", vp, [vp, Cookie, vp]),
                ("get_property", Cookie, [vp, u8, ui, ui, ui, ui, ui]), ("get_property_reply", vp, [vp, Cookie, vp]),
                ("get_property_value", vp, [vp]), ("get_property_value_length", C.c_int, [vp]),
                ("get_atom_name", Cookie, [vp, ui]), ("get_atom_name_reply", vp, [vp, Cookie, vp]),
                ("get_atom_name_name", vp, [vp]), ("get_atom_name_name_length", C.c_int, [vp])):
            f = getattr(xcb, "xcb_" + name)
            f.restype, f.argtypes = result, args
        num = C.c_int(0)
        self.conn = xcb.xcb_connect(None, C.byref(num))
        it = Iter() if xcb.xcb_connection_has_error(self.conn) else \
            xcb.xcb_setup_roots_iterator(xcb.xcb_get_setup(self.conn))
        for _ in range(max(0, num.value)):
            xcb.xcb_screen_next(C.byref(it))
        if not it.data:
            self.__exit__()
            raise OSError("no X server")
        self.root = C.cast(it.data, C.POINTER(ui))[0]       # (xcb_screen_t begins with its root window)
        return self

    def __exit__(self, *_):
        if self.conn:
            self.xcb.xcb_disconnect(self.conn)
            self.conn = None

    def atom(self, name):
        """The atom's number, 0 where the server does not know the name."""
        raw = name.encode()
        reply = self.xcb.xcb_intern_atom_reply(self.conn, self.xcb.xcb_intern_atom(self.conn, 1, len(raw), raw), None)
        if not reply:
            return 0
        value = self.C.cast(reply, self.C.POINTER(self.C.c_uint32))[2]      # (type, pad, sequence: 4 bytes; length; atom)
        self.libc.free(reply)
        return value

    def atom_name(self, atom):
        xcb = self.xcb
        reply = xcb.xcb_get_atom_name_reply(self.conn, xcb.xcb_get_atom_name(self.conn, atom), None)
        if not reply:
            return ""
        raw = self.C.string_at(xcb.xcb_get_atom_name_name(reply), xcb.xcb_get_atom_name_name_length(reply))
        self.libc.free(reply)
        return raw.decode("utf-8", "replace")

    def numbers(self, window, atom):
        """A 32-bit property's values, unsigned; None where it is not there."""
        C, xcb = self.C, self.xcb
        reply = xcb.xcb_get_property_reply(self.conn, xcb.xcb_get_property(self.conn, 0, window, atom, 0, 0, 4096), None)
        if not reply:
            return None
        try:
            fmt = C.cast(reply, C.POINTER(C.c_uint8))[1]                    # (response type, format, ...)
            n = xcb.xcb_get_property_value_length(reply) // 4               # (bytes)
            if fmt != 32 or n <= 0:
                return None
            return C.cast(xcb.xcb_get_property_value(reply), C.POINTER(C.c_uint32))[:n]
        finally:
            self.libc.free(reply)

    def monitors(self):
        """[(name, (x, y, w, h))] of the monitors that show a part of the desktop now (RandR 1.5), in the server's
        own order; None where it cannot say."""
        C = self.C

        class Info(C.Structure):
            _fields_ = [("name", C.c_uint32), ("primary", C.c_uint8), ("automatic", C.c_uint8), ("outputs", C.c_uint16),
                        ("x", C.c_int16), ("y", C.c_int16), ("w", C.c_uint16), ("h", C.c_uint16),
                        ("mm_w", C.c_uint32), ("mm_h", C.c_uint32)]
        import ctypes.util
        rr, vp = C.CDLL(ctypes.util.find_library("xcb-randr") or "libxcb-randr.so.0"), C.c_void_p
        ask, answer = rr.xcb_randr_get_monitors, rr.xcb_randr_get_monitors_reply
        ask.restype, ask.argtypes = self.Cookie, [vp, C.c_uint32, C.c_uint8]
        answer.restype, answer.argtypes = vp, [vp, self.Cookie, vp]
        first, after = rr.xcb_randr_get_monitors_monitors_iterator, rr.xcb_randr_monitor_info_next
        first.restype, first.argtypes = self.Iter, [vp]
        after.restype, after.argtypes = None, [C.POINTER(self.Iter)]
        reply = answer(self.conn, ask(self.conn, self.root, 1), None)
        if not reply:
            return None
        out, it = [], first(reply)
        while it.rem > 0:
            i = C.cast(it.data, C.POINTER(Info)).contents
            out.append((i.name, (i.x, i.y, i.w, i.h)))
            after(C.byref(it))
        self.libc.free(reply)
        return [(self.atom_name(name), box) for name, box in out]

    def heads(self):
        """[(x, y, w, h)] of the monitors in the order of the Xinerama extension, by whose numbers window managers go;
        None where it cannot say.  It is not always RandR's order: with two NVIDIA cards the lower two of four monitors
        stood the other way round (January 2027).  Asked through libxcb alone: libxcb-xinerama is not everywhere."""
        C, xcb = self.C, self.xcb

        class Extension(C.Structure):
            _fields_ = [("name", C.c_char_p), ("id", C.c_int)]

        class Request(C.Structure):
            _fields_ = [("count", C.c_size_t), ("ext", C.POINTER(Extension)), ("opcode", C.c_uint8), ("isvoid", C.c_uint8)]

        class Part(C.Structure):
            _fields_ = [("base", C.c_void_p), ("len", C.c_size_t)]
        self._xinerama = extension = Extension(b"XINERAMA", 0)         # (libxcb keeps its number in it)
        xcb.xcb_send_request.restype = C.c_uint
        xcb.xcb_send_request.argtypes = [C.c_void_p, C.c_int, C.c_void_p, C.POINTER(Request)]
        xcb.xcb_wait_for_reply.restype = C.c_void_p
        xcb.xcb_wait_for_reply.argtypes = [C.c_void_p, C.c_uint, C.POINTER(C.c_void_p)]
        head, error = (C.c_uint8 * 4)(), C.c_void_p()
        parts = (Part * 3)()                # (two before the request are libxcb's own)
        parts[2].base, parts[2].len = C.addressof(head), 4
        number = xcb.xcb_send_request(self.conn, 1, C.byref(parts, 2 * C.sizeof(Part)),       # 1: errors come with the reply
                                      C.byref(Request(1, C.pointer(extension), 5, 0)))         # 5: XineramaQueryScreens
        reply = xcb.xcb_wait_for_reply(self.conn, number, C.byref(error)) if number else None
        if error.value:
            self.libc.free(error)
        if not reply:
            return None
        n = C.cast(reply, C.POINTER(C.c_uint32))[2]                     # (32 bytes, then x, y, width, height of each)
        out = [(C.cast(reply + 32 + 8 * i, C.POINTER(C.c_int16))[:2], C.cast(reply + 36 + 8 * i, C.POINTER(C.c_uint16))[:2])
               for i in range(n)]
        self.libc.free(reply)
        return [(*at, *size) for at, size in out] or None

    def tell_window_manager(self, window, atom, data):
        """A client message about the window (five numbers) to the window manager, there when this returns."""
        C, xcb = self.C, self.xcb

        class Message(C.Structure):
            _fields_ = [("type", C.c_uint8), ("format", C.c_uint8), ("sequence", C.c_uint16), ("window", C.c_uint32),
                        ("atom", C.c_uint32), ("data", C.c_uint32 * 5)]
        xcb.xcb_send_event.restype = self.Cookie
        xcb.xcb_send_event.argtypes = [C.c_void_p, C.c_uint8, C.c_uint32, C.c_uint32, C.c_void_p]
        message = Message(33, 32, 0, window, atom, (C.c_uint32 * 5)(*data))         # 33: ClientMessage
        # to the root window, for who has SubstructureNotify | SubstructureRedirect there
        xcb.xcb_send_event(self.conn, 0, self.root, 0x80000 | 0x100000, C.byref(message))
        self.atom("_NET_SUPPORTED")         # (an answer: what was sent before it has arrived)


def x11_properties(names, window=None, atoms=()):
    """32-bit properties (CARDINAL, ATOM, WM_STATE, ...) of the X display's root window ($DISPLAY), or of `window`
    (an X window id) -> {name: [int, ...]} for those that are there (the work areas' values signed, the others as
    they are), and {"atom:NAME": number} for each name of `atoms` the server knows; {} on any failure."""
    import ctypes
    out = {}
    try:
        with X11() as x:
            for name in names:
                atom = x.atom(name)
                values = x.numbers(int(window) if window else x.root, atom) if atom else None
                if values:
                    signed = name.startswith(("_NET_WORKAREA", "_GTK_WORKAREAS"))
                    out[name] = [ctypes.c_int32(v).value if signed else v for v in values]
            for name in atoms:
                if atom := x.atom(name):
                    out[f"atom:{name}"] = atom
        return out
    except Exception:                           # (whatever it is, Qt's own value stands)
        return {}


def x11_monitors():
    """[(name, (x, y, w, h))] of the monitors as the X server has them now (X11.monitors); None where it cannot say."""
    try:
        with X11() as x:
            return x.monitors()
    except Exception:
        return None


def outermost(boxes):
    """The numbers of the monitors at the top, bottom, left and right edge of them all together."""
    at = range(len(boxes))
    return [min(at, key=lambda i: boxes[i][1]), max(at, key=lambda i: boxes[i][1] + boxes[i][3]),
            min(at, key=lambda i: boxes[i][0]), max(at, key=lambda i: boxes[i][0] + boxes[i][2])]


def fullscreen_edges(monitors, heads, name=None):
    """The four numbers of _NET_WM_FULLSCREEN_MONITORS (top, bottom, left, right) for the monitor of that name, or for all
    of them together: numbers of `heads` (X11.heads), the monitors [(name, box)] found there by their place.  None where
    the monitor is not among them."""
    heads = heads or [box for _, box in monitors]
    if name is None:
        return outermost(heads)
    box = dict(monitors).get(name)
    return [heads.index(box)] * 4 if box in heads else None


def x11_fullscreen_over(window, monitor=None):
    """Tell the X11 window manager which monitors the window (its X id) covers when it is fullscreen: the one named
    `monitor`, or all of them together (_NET_WM_FULLSCREEN_MONITORS).  True when it was told; False where there is
    one monitor or no such name, or the window manager does not know that message."""
    try:
        with X11() as x:
            atom, monitors = x.atom("_NET_WM_FULLSCREEN_MONITORS"), x.monitors() or []
            if len(monitors) < 2 or not atom or atom not in (x.numbers(x.root, x.atom("_NET_SUPPORTED")) or ()):
                return False
            edges = fullscreen_edges(monitors, x.heads(), monitor)
            if edges is None:
                return False
            x.tell_window_manager(window, atom, edges + [1])            # 1: an application asks
            return True
    except Exception:
        return False


def qt_monitors():
    """[(QScreen or None, name, whole, usable)] of the monitors, the rectangles as (x, y, w, h), the primary one first.
    Qt's own list, but on X11 the X server's where the two differ: Qt 6 reads the monitors anew only when the size
    of them all together changes, and one that is switched off in the middle of a wall stays in its list."""
    from PySide6.QtGui import QGuiApplication
    primary, box = QGuiApplication.primaryScreen(), lambda r: (r.x(), r.y(), r.width(), r.height())
    screens = sorted(QGuiApplication.screens(), key=lambda s: s is not primary)
    out = [(s, s.name(), box(s.geometry()), box(s.availableGeometry())) for s in screens]
    if QGuiApplication.platformName() == "xcb" and len(out) > 1 and all(s.devicePixelRatio() == 1 for s in screens):
        now = x11_monitors()                # (X's numbers are device pixels: where they are Qt's own, else Qt's list)
        if now and sorted(now) != sorted((name, whole) for _, name, whole, _ in out):
            known = {name: s for s, name, _, _ in out}
            order = list(known)
            now.sort(key=lambda m: order.index(m[0]) if m[0] in known else len(order))
            return [(known.get(name), name, whole, whole) for name, whole in now]
    return out


def x11_workareas(wholes):
    """The usable part of each screen on X11 with several monitors, where Qt's xcb platform gives the whole
    screen (the desktop's one _NET_WORKAREA cannot say it per monitor): pick_workareas from the root window ->
    [(x, y, w, h) or None]."""
    desktop = (x11_properties(["_NET_CURRENT_DESKTOP"]).get("_NET_CURRENT_DESKTOP") or [0])[0]
    gtk = f"_GTK_WORKAREAS_D{max(0, desktop)}"
    props = x11_properties([gtk, "_NET_WORKAREA"])
    return pick_workareas(wholes, props.get(gtk), props.get("_NET_WORKAREA"), max(0, desktop))


def other_workspace(mine=None, now=None, wm_state=None, net_state=None, supported=None, hidden=None):
    """Whether a window is on another workspace than the one in view, from its X properties (lists of numbers, None
    where absent): where the root names the current desktop (`now`, _NET_CURRENT_DESKTOP), the window's
    _NET_WM_DESKTOP (`mine`) differs from it and is not every desktop's (0xFFFFFFFF), as Muffin and Xfwm4 have it;
    where it names none (GNOME's XWayland), the window is iconic (WM_STATE 3) without _NET_WM_STATE_HIDDEN
    (atom `hidden`) in its _NET_WM_STATE, which a window manager sets on a minimized window alone, provided the
    root's _NET_SUPPORTED lists that atom; else False."""
    if now:
        return bool(mine) and mine[0] != 0xFFFFFFFF and mine[0] != now[0]
    if not hidden or hidden not in (supported or []):
        return False
    return bool(wm_state) and wm_state[0] == 3 and hidden not in (net_state or [])


def x11_other_workspace(window):
    """Whether the X window `window` is on another workspace than the one in view (other_workspace, from the
    window's and the root's properties); False where that is not known."""
    win = x11_properties(["_NET_WM_DESKTOP", "WM_STATE", "_NET_WM_STATE"], window, atoms=["_NET_WM_STATE_HIDDEN"])
    root = x11_properties(["_NET_CURRENT_DESKTOP", "_NET_SUPPORTED"])
    return other_workspace(win.get("_NET_WM_DESKTOP"), root.get("_NET_CURRENT_DESKTOP"), win.get("WM_STATE"),
                           win.get("_NET_WM_STATE"), root.get("_NET_SUPPORTED"), win.get("atom:_NET_WM_STATE_HIDDEN"))


def qt_screens():
    """The screens as Qt sees them in this process (a QGuiApplication runs; qt_monitors), numbered (number_screens):
    name, primary, the whole screen (x, y, width, height), the usable part (`area`, "x,y,w,h": without panels, the
    Dock, the menu bar, the task bar) and the scale (device pixels per logical pixel), in Qt's logical pixels."""
    from PySide6.QtGui import QGuiApplication
    monitors = qt_monitors()
    areas = [None] * len(monitors)
    scale = [1.0 if s is None else float(s.devicePixelRatio()) for s, _, _, _ in monitors]
    if QGuiApplication.platformName() == "xcb" and len(monitors) > 1 and set(scale) == {1.0}:
        areas = x11_workareas([whole for _, _, whole, _ in monitors])       # (X's numbers are Qt's own there)
    out = []
    for n, ((s, name, g, a), x_area) in enumerate(zip(monitors, areas)):
        out.append({"name": name or (s.model() if s else "") or "", "primary": n == 0, "x": g[0], "y": g[1],
                    "width": g[2], "height": g[3], "area": geom_text(x_area or a), "scale": round(scale[n], 3)})
    return number_screens(out)


def print_screens():
    """`sara screens` with no camera window open: a process of its own opens Qt on the display, prints the
    screens (qt_screens) as one JSON line and ends."""
    import json
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication([sys.argv[0]])        # noqa: F841  (the screens are known once it exists)
    print(json.dumps(qt_screens()), flush=True)


def window_title(name):
    """Title of a camera window: 'Sara - NAME' (NAME as given with -n).  Unique per camera, so the
    taskbar tells the windows apart and compositor rules (sara layout export) can match them."""
    name = printable(name)
    return f"Sara - {name}" if name else "Sara"


# ---- Sara was called Nova until 2.0 ---------------------------------------------------------------------------
# What an installation under the old name left is taken over, so that an upgrade changes nothing for its user:
# the settings folder (copied once, below), variables that begin NOVA_ (old_env_names), the launcher's record of running
# cameras (cams.PIDS). Nothing of the old name is removed: a Nova that still runs goes on using its own.
OLD_NAME = "nova"


def old_env_names(env=None):
    """A variable under its name before 2.0 (NOVA_ and a name) counts as the same name after SARA_ where that is not set itself
    -> the old names taken over, sorted (the launcher names them once)."""
    env = os.environ if env is None else env
    taken = []
    for old in [k for k in env if k.startswith(OLD_NAME.upper() + "_")]:
        new = "SARA_" + old[len(OLD_NAME) + 1:]
        if new not in env:
            env[new] = env[old]
            taken.append(old)
    return sorted(taken)


OLD_ENV = old_env_names()           # at the first import: before a module reads its SARA_ variable


def old_names_note(names, where="the environment"):
    """The line that says which old names were read, or None."""
    if not names:
        return None
    return (f"note: {', '.join(names)} in {where} "
            f"{'is' if len(names) == 1 else 'are'} read as SARA_... (Sara was called Nova until 2.0): rename "
            f"{'it' if len(names) == 1 else 'them'}")


_ADOPTED = set()


def adopt_old_folder(old, new, files=(), say=True):
    """Copy the folder an installation under the old name left (`old`) to `new`, once, when `new` is not there;
    `files` are (old name, new name) inside it. The old folder stays: a Nova that still runs reads it.
    `say` False: without the line on standard error (a command whose standard error a program reads).
    -> True when it was copied now."""
    if new in _ADOPTED:
        return False
    _ADOPTED.add(new)
    if os.path.lexists(new) or not os.path.isdir(old):
        return False
    import shutil
    tmp = f"{new}.{os.getpid()}.tmp"
    try:
        shutil.copytree(old, tmp, symlinks=True)
        for a, b in files:
            if os.path.exists(os.path.join(tmp, a)) and not os.path.exists(os.path.join(tmp, b)):
                os.replace(os.path.join(tmp, a), os.path.join(tmp, b))
        os.rename(tmp, new)                     # another Sara that started with this one may have made it first
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        if not os.path.isdir(new):
            print(f"sara: the settings in {old} (the name before 2.0) were not taken over: {e}", file=sys.stderr)
        return False
    if say:
        print(f"sara: settings taken over from {old} (Sara was called Nova until 2.0); that folder is no longer "
              f"read and can be removed", file=sys.stderr)
    return True


def config_dir(say=True):
    """Sara's configuration folder of this user, where its window settings are too (settings_dir, which asks Qt;
    the launcher and the server do not load Qt): ~/.config/sara on Linux and macOS (XDG_CONFIG_HOME),
    %APPDATA%\\sara on Windows.  sara serve's token and sara keep's rules live here. A folder left under the
    old name (nova) is copied to it the first time."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser(os.path.join("~", ".config"))
    path = os.path.join(base, "sara")
    adopt_old_folder(os.path.join(base, OLD_NAME), path,
                     [(f"{OLD_NAME}.conf", "sara.conf"), (f"{OLD_NAME}.ini", "sara.ini")], say)
    return path


def settings_dir():
    """Where Sara keeps its per-window files: the folder Qt gives user settings (~/.config/sara on Linux
    and macOS, %APPDATA%\\sara on Windows), always config_dir()'s (on Windows Qt is told to follow the APPDATA
    variable, where it would ask the system); None without PySide6."""
    try:
        from PySide6.QtCore import QSettings
    except ImportError:
        return None
    config_dir()                                # a folder left under the old name is taken over before Qt reads
    if os.name == "nt" and os.environ.get("APPDATA"):
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, os.environ["APPDATA"])
    return os.path.dirname(QSettings(QSettings.IniFormat, QSettings.UserScope, "sara", "sara").fileName())


class WindowStore:
    """A camera window's place, zoom and fit (zoomer.FITS) on record: one small INI file per window, named by the hash of the
    camera URL, under <settings_dir>/windows.  One file per window because processes that close at the
    same moment must not wait for one another: QSettings locks its file and retries with sleeps doubling
    from 0.1 s to 5 s, and thirteen windows closing on one shared file took up to 45 s to exit."""
    def __init__(self, base=None):
        self.base = base or settings_dir()
        self.dir = os.path.join(self.base, "windows") if self.base else None

    def path(self, h):
        return os.path.join(self.dir, f"{h}.conf")

    @staticmethod
    def _text(v):
        return None if v in (None, "") else str(v)

    def read(self, h):
        """(geometry, zoom, fit) as 'x,y,w,h' / 'rx,ry,rw,rh' / 'fill' strings, each None when not on record."""
        from PySide6.QtCore import QSettings
        p = self.path(h)
        if not os.path.exists(p):
            return None, None, None
        s = QSettings(p, QSettings.IniFormat)
        return tuple(self._text(s.value(key)) for key in ("geometry", "zoom", "fit"))

    def write(self, h, geometry, zoom, fit=None):
        """Write the values (a None removes that value); the file is created on first use."""
        from PySide6.QtCore import QSettings
        os.makedirs(self.dir, exist_ok=True)
        s = QSettings(self.path(h), QSettings.IniFormat)
        for key, v in (("geometry", geometry), ("zoom", zoom), ("fit", fit)):
            if v is None: s.remove(key)
            else: s.setValue(key, str(v))
        s.sync()
        return s.status() == QSettings.Status.NoError

    def remove(self, h):
        try: os.remove(self.path(h))
        except OSError: pass

    def hashes(self):
        """The hashes that have a file."""
        try:
            return sorted(f[:-5] for f in os.listdir(self.dir) if f.endswith(".conf"))
        except OSError:
            return []


if __name__ == "__main__":
    print(f'system: {_system}, WSL:{WSL}')
    print(mask_url("rtsp://admin:secret@192.168.1.2:554/user=admin&password=secret&channel=1"))
