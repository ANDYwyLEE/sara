"""Where Sara keeps what is yours, apart from its code: the places each system has for them.

                                     Linux                    macOS                             Windows
  cameras.ini, layouts/   settings   ~/.config/sara           ~/.config/sara                    %APPDATA%\\sara
  events/ (cameras run    data       ~/.local/share/sara      ~/Library/Application Support/sara %LOCALAPPDATA%\\sara
  in this folder)
  logs/, the pid record   state      ~/.local/state/sara      (data)                            (data)
  recordings              videos     ~/Videos/Sara            ~/Movies/Sara                     Videos\\Sara
  snapshots               pictures   ~/Pictures/Sara          ~/Pictures/Sara                   Pictures\\Sara
  clips, the address      cache      ~/.cache/sara            ~/Library/Caches/sara             %LOCALAPPDATA%\\sara
  cache (made again)

XDG_CONFIG_HOME, XDG_DATA_HOME, XDG_STATE_HOME, XDG_CACHE_HOME, XDG_VIDEOS_DIR and XDG_PICTURES_DIR name other
folders on Linux and macOS; on Linux the videos and pictures folders are the desktop's own (user-dirs.dirs, which
names them in the user's language), on Windows the system's (where OneDrive may have moved them).

A checkout that holds a cameras.ini of its own (Sara before 2026-12-19 kept everything in its folder) keeps all of
it there, as before, until `sara migrate` moves it: then the checkout is the place of every row above."""
import os
import re
import sys

CODE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the checkout: src/sara/ is the code
WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
INI_NAME = "cameras.ini"


def _home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def _xdg(name, *fallback):
    v = os.environ.get(name)
    return v if v and os.path.isabs(v) else _home(*fallback)


def config():
    """Sara's settings folder (util.config_dir's, where the window places, sara serve's token and sara keep's
    rules are too)."""
    if WINDOWS:
        return os.path.join(os.environ.get("APPDATA") or _home(), "sara")
    return os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), "sara")


def data():
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA") or _home("AppData", "Local"), "sara")
    if MAC and not os.environ.get("XDG_DATA_HOME"):
        return _home("Library", "Application Support", "sara")
    return os.path.join(_xdg("XDG_DATA_HOME", ".local", "share"), "sara")


def state():
    if WINDOWS or (MAC and not os.environ.get("XDG_STATE_HOME")):
        return data()
    return os.path.join(_xdg("XDG_STATE_HOME", ".local", "state"), "sara")


def cache():
    """For what can be made again: on disk, not in memory (a clip is hundreds of MB). On Windows a folder of its own
    in the data folder, so that what may be thrown away is never mixed with the logs and the pid record."""
    if WINDOWS:
        return os.path.join(data(), "cache")
    if MAC and not os.environ.get("XDG_CACHE_HOME"):
        return _home("Library", "Caches", "sara")
    return os.path.join(_xdg("XDG_CACHE_HOME", ".cache"), "sara")


_KNOWN = {"VIDEOS": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}", "PICTURES": "{33E28130-4E1E-4676-835A-98395C3BC3BB}"}


def _windows_folder(name):
    """The system's own Videos or Pictures folder (SHGetKnownFolderPath), None where it does not say."""
    try:
        import ctypes
        import uuid
        guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(_KNOWN[name]).bytes_le)
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) != 0:
            return None
        try:
            return out.value
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except (OSError, AttributeError, ValueError):
        return None


def in_cloud(path):
    """Is this folder one that OneDrive keeps in step with the cloud: inside the folder its variables name, or
    inside one called OneDrive or "OneDrive - Organisation" (a service's environment may lack the variables)."""
    p = os.path.normcase(os.path.normpath(path))
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        v = os.environ.get(var)
        if v and os.path.isabs(v):
            r = os.path.normcase(os.path.normpath(v))
            if p == r or p.startswith(r + os.sep):
                return True
    return any(part == "onedrive" or part.startswith("onedrive - ") for part in p.lower().split(os.sep))


def cloud_folders():
    """Windows: {"VIDEOS": path, "PICTURES": path} for each of the system's two folders that OneDrive uploads
    (its backup of folders moves Pictures, and Videos where asked, into OneDrive). Sara does not put recordings
    and snapshots there by itself: they would leave the PC and fill the account."""
    if not WINDOWS:
        return {}
    out = {}
    for name in ("VIDEOS", "PICTURES"):
        v = None if os.environ.get(f"XDG_{name}_DIR") else _windows_folder(name)
        if v and in_cloud(v):
            out[name] = v
    return out


def _desktop_folder(name):
    """XDG_<NAME>_DIR from user-dirs.dirs (`XDG_VIDEOS_DIR="$HOME/Videos"`, in the user's language), None where
    it is not set or names the home folder itself (the desktop's way of turning a folder off)."""
    try:
        with open(os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), "user-dirs.dirs"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    m = re.search(rf'^\s*XDG_{name}_DIR\s*=\s*"([^"]*)"', text, re.M)
    if not m:
        return None
    v = m.group(1).replace("$HOME", os.path.expanduser("~"))
    return os.path.normpath(v) if os.path.isabs(v) and os.path.normpath(v) != os.path.normpath(_home()) else None


def _user_folder(name, english):
    v = os.environ.get(f"XDG_{name}_DIR")
    if v and os.path.isabs(v):
        return v
    if WINDOWS:                 # the system's own folder, unless OneDrive uploads it: then the one in the user's folder
        v = _windows_folder(name)
        return v if v and not in_cloud(v) else os.path.join(os.environ.get("USERPROFILE") or _home(), english)
    if MAC:
        return _home("Movies" if name == "VIDEOS" else english)
    return _desktop_folder(name) or _home(english)


def standard():
    """{what: path} of the places above, for this user."""
    return {"config": os.path.join(config(), INI_NAME), "layouts": os.path.join(config(), "layouts"),
            "data": data(), "events": os.path.join(data(), "events"),
            "logs": os.path.join(state(), "logs"), "pids": os.path.join(state(), "pids.json"),
            "recordings": os.path.join(_user_folder("VIDEOS", "Videos"), "Sara"),
            "snapshots": os.path.join(_user_folder("PICTURES", "Pictures"), "Sara"),
            "uri_cache": os.path.join(cache(), "uri_cache.json"), "cache": cache()}


def in_checkout(code=CODE):
    """{what: path} of the same things in a checkout that keeps them (Sara before 2026-12-19)."""
    return {"config": os.path.join(code, INI_NAME), "layouts": os.path.join(code, "layouts"),
            "data": code, "events": os.path.join(code, "events"),
            "logs": os.path.join(code, "logs"), "pids": os.path.join(code, ".sara-pids.json"),
            "recordings": os.path.join(code, "videos"), "snapshots": os.path.join(code, "snapshots"),
            "uri_cache": os.path.join(code, ".uri_cache.json"), "cache": cache()}


def kept_in_checkout(code=CODE):
    """Does the checkout keep Sara's files: a cameras.ini there, and none in the settings folder.
    SARA_CHECKOUT_FILES=0 says no whatever lies there (the test suite: it never touches a checkout's own files)."""
    if os.environ.get("SARA_CHECKOUT_FILES") == "0":
        return False
    return (os.path.isfile(os.path.join(code, INI_NAME))
            and not os.path.isfile(os.path.join(config(), INI_NAME)))


def current(code=CODE):
    """{what: path} as this installation has them now, with "checkout": True where the checkout keeps them."""
    if kept_in_checkout(code):
        return {**in_checkout(code), "checkout": True}
    return {**standard(), "checkout": False}


def videos(code=CODE):
    """The recordings' folder of a camera without --recording-dir or --output-dir (in it, one per camera)."""
    return current(code)["recordings"]


def pictures(code=CODE):
    """The snapshots' folder of a camera without --snapshot-dir or --output-dir."""
    return current(code)["snapshots"]


def tilde(path):
    """A path to show a person: the home folder as ~."""
    home = os.path.expanduser("~")
    try:
        if os.path.commonpath([home, path]) == home:
            return "~" + path[len(home):]
    except ValueError:                  # (Windows: other drives)
        pass
    return path
