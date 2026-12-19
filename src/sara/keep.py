"""How long a camera's recordings and event files stay (`sara keep`): a rule per camera, set by a person or an
agent, and Sara's own enforcement of it.  No scheduler is asked of anyone: the camera's process enforces its rule
when it finishes a recording file and every hour (Keeper), `sara serve` every hour for the cameras that do not
(cams.keep_unattended), and `sara keep --yes` when it sets a rule.  When nothing of Sara runs nothing is deleted;
the next start does it.

This is the one part of Sara that destroys what cannot be brought back, so it is narrow.  A file is deleted only
when all of these hold (each one is a test in tests/test_keep.py):
  1. A rule is set for the camera (`sara keep ID --days N` and/or `--gb N`, in keep.json in Sara's settings
     folder, under the cameras.ini it was set for).  Without one nothing is deleted here (event files still age out
     after SARA_EVENTS_DAYS, as before: activity.py).
  2. The camera's folders are its own: neither the same as nor inside (nor around) a folder of another camera of
     its cameras.ini, and none of them the root of a disk, the home folder or a folder above it, or Sara's own
     folder or one above it.  Otherwise the camera is refused, whole, with the reason.
  3. The file lies directly in the camera's recording folder and has a name the recorder gives (recordings.py:
     YYYYMMDD_HHMM_HHMM.ext, YYYYMMDD_HHMM_recovered.ext, with _N where a name was taken; ext one of
     recordings.EXTENSIONS), or lies directly in its events folder and is a day file (activity.py:
     YYYY-MM-DD.events.jsonl, YYYY-MM-DD.samples.jsonl).  Nothing else: not a snapshot, not a clip written with -o,
     not the file being written (NAME_output.ext), not anything in a sub-folder.
  4. It is a regular file as the folder lists it (lstat: a symbolic link is never followed and never deleted, a
     folder never), and still the same file (device, inode, size, time of change) right before it is removed, by
     its name in that folder (unlinkat on Linux and macOS).
  5. Its last moment (the later of what its name says and when it was last written to) is more than an hour ago
     and not ahead of this computer's clock.
  6. By `--days N`: that last moment is more than N days before the reference moment, which is the newest moment
     of the camera's own files of that kind (a recording's name, the file being written's last write, a day file's
     day), or now where that is earlier.  A clock set forward between two runs therefore deletes nothing more than
     the run before did; a clock set back deletes less.  By `--gb N`: among the oldest recordings, while all of the
     camera's recordings (the file being written too) take more than N x 2^30 bytes.
  7. The camera's own process has not seen this computer's clock step by more than STEP_S within the last HOLD_S
     (a clock set by hand or by a first time sync while it ran): it waits that long before it deletes again, and
     says so in its log.  The step is measured against a count of seconds that goes on while the computer sleeps
     (steady()), so that a night's sleep is no step: time.monotonic stands still there on Linux and macOS, and a
     computer that sleeps every day would never delete.
Every deleted file is one line in the log (what, how large, which stretch, why); a file that cannot be removed is
said once per process and the others go on.  One process enforces at a time (a lock beside keep.json); a file
another process removed first is passed over.

No Qt, no PyAV: the launcher, sara serve and the camera's own thread run this."""
import contextlib
import datetime
import errno
import json
import logging
import os
import re
import stat
import threading
import time

from . import recordings
from .activity import _DAY_FILE, append_line

RULES = "keep.json"             # in Sara's settings folder (util.config_dir): {"rules": {cameras.ini: {id: rule}}}
LOCK = "keep.lock"              # beside it: one enforcement at a time, across processes
LOG = "keep.log"                # beside it: every file any Sara process deleted, one line each
DAY_S = 86400.0
GB = 1 << 30                    # a gigabyte as Sara counts it everywhere (`sara cameras`, `df -h`)
MIN_DAYS, MAX_DAYS = 1, 3650    # the table's range (api.py): a day to ten years
MIN_GB, MAX_GB = 1, 100000      # a gigabyte to 100 TB
YOUNG_S = 3600.0                # a file written to (or named) within this is never deleted
HOUR_S = 3600.0                 # a camera's process and sara serve enforce this often (and a camera at each file)
STEP_S = 600.0                  # a step of the clock this large against the monotonic clock ...
HOLD_S = DAY_S                  # ... holds a camera's deletions this long (Keeper)
LOCK_WAIT_S = 30.0              # a run that cannot have the lock in this time is left for the next


# ---------------------------------------------------------------------- the rules

def rules_path():
    from .util import config_dir
    return os.path.join(config_dir(), RULES)


def log_path():
    return os.path.join(os.path.dirname(rules_path()), LOG)


def _audit(text):
    """One line into keep.log (whole, beside other processes' lines: activity.append_line); a disk that takes
    nothing more loses the line, not the deletion (the process's own log has it too)."""
    with contextlib.suppress(OSError):
        os.makedirs(os.path.dirname(log_path()), mode=0o700, exist_ok=True)
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n"
        append_line(log_path(), line.encode("utf-8", "backslashreplace"))


def config_key(config):
    """The cameras.ini a rule belongs to, as one text whichever way it was named."""
    return os.path.normcase(os.path.realpath(os.path.abspath(config)))


def valid(rule):
    """A rule as stored -> {"days": int or None, "gb": number or None, "set": t} or None: anything else (a value
    out of range, a file edited by hand) is no rule, and deletes nothing."""
    if not isinstance(rule, dict):
        return None
    days, gb = rule.get("days"), rule.get("gb")
    if days is not None and not (isinstance(days, int) and not isinstance(days, bool) and MIN_DAYS <= days <= MAX_DAYS):
        return None
    if gb is not None and not (isinstance(gb, (int, float)) and not isinstance(gb, bool) and MIN_GB <= gb <= MAX_GB):
        return None
    if days is None and gb is None:
        return None
    return {"days": days, "gb": gb, "set": rule.get("set")}


def read_rules(path=None):
    """The whole file: {"rules": {config key: {camera id: rule}}}; an empty one where it cannot be read."""
    try:
        with open(path or rules_path(), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"rules": {}}
    except (OSError, ValueError) as e:
        logging.warning(f"[Keep] {path or rules_path()} cannot be read ({e}): no rule is enforced until it can")
        return {"rules": {}}
    if not isinstance(data, dict) or not isinstance(data.get("rules"), dict):
        return {"rules": {}}
    return data


def rule_of(config, cid, path=None):
    """The camera's rule (valid), or None."""
    return valid(read_rules(path)["rules"].get(config_key(config), {}).get(cid))


def write_rules(config, changes, now=None, path=None):
    """Set or take away rules: changes {camera id: {"days", "gb"} or None}.  Written whole (a file beside it,
    then renamed over it), under the lock, so two writers never lose each other's rules.  Raises OSError."""
    path = path or rules_path()
    now = time.time() if now is None else now
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with locked(path, wait_s=LOCK_WAIT_S) as got:
        if not got:
            raise OSError(errno.EBUSY, "another Sara process holds the rules' lock")
        data = read_rules(path)
        mine = data["rules"].setdefault(config_key(config), {})
        for cid, rule in changes.items():
            if rule is None:
                mine.pop(cid, None)
            else:
                mine[cid] = {"days": rule.get("days"), "gb": rule.get("gb"), "set": round(now, 3)}
        if not mine:
            data["rules"].pop(config_key(config), None)
        part = f"{path}.part"
        with open(part, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, path)


@contextlib.contextmanager
def locked(rules=None, wait_s=LOCK_WAIT_S):
    """The lock beside keep.json, held while the block runs -> True; False when another process held it all of
    wait_s.  Where the lock file cannot be made at all (a full disk, a folder that cannot be written) the block
    runs without it: removing is safe twice over (a file gone already is passed over), and a full disk is when
    deleting matters most."""
    path = os.path.join(os.path.dirname(rules or rules_path()), LOCK)
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    except OSError as e:
        logging.debug(f"[Keep] no lock ({e}): going on without it")
        yield True
        return
    deadline = time.monotonic() + wait_s
    got = False
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        yield got
    finally:
        if got:
            with contextlib.suppress(OSError):
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


# ---------------------------------------------------------------------- whose folders

def _resolved(folder):
    """The folder's real path as the disk spells it (the files of a plan are named under it)."""
    real = os.path.realpath(os.path.abspath(folder))
    if os.name == "nt":                 # \\?\C:\x is C:\x, \\?\UNC\host\share is \\host\share (realpath keeps a prefix given)
        if real[:8].upper() == "\\\\?\\UNC\\":
            real = "\\\\" + real[8:]
        elif real.startswith("\\\\?\\"):
            real = real[4:]
    return real


def _real(folder):
    """The folder's real path for comparing (Windows: in one case, as the disk compares names)."""
    return os.path.normcase(_resolved(folder))


def _inside(a, b):
    """Is real path a the same as b or inside it?"""
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:                  # (Windows: other drives)
        return False


HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # the checkout (src/sara/ is the code)


def unsafe(folder, what="folder"):
    """Why Sara will not delete in this folder (a sentence without the path: it can go over HTTP), or None."""
    if not folder or not str(folder).strip():
        return f"its {what} is not set"
    real = _real(folder)
    if os.path.dirname(real) == real:
        return f"its {what} is the root of a disk"
    home = _real(os.path.expanduser("~"))
    if _inside(home, real):
        return f"its {what} is the home folder or a folder above it"
    if _inside(_real(HERE), real):
        return f"its {what} is Sara's own folder or a folder above it"
    from . import places
    at = places.standard()
    for root, name in ((places.config(), "Sara's settings folder"), (places.data(), "Sara's data folder"),
                       (os.path.dirname(at["logs"]), "Sara's state folder"),
                       (at["recordings"], "the folder of Sara's recordings"), (at["snapshots"], "the folder of Sara's snapshots")):
        if _inside(_real(root), real):
            return f"its {what} is {name} or a folder above it"
    return None


def refusal(cid, mine, others):
    """Why this camera's files are not Sara's to delete, or None.  mine: {"recording folder": path, "events
    folder": path or None}; others: {camera id: the same} for every other camera of its cameras.ini."""
    for what, folder in mine.items():
        if not folder and what != "recording folder":
            continue
        why = unsafe(folder, what)
        if why:
            return why
    for what, folder in mine.items():
        if not folder:
            continue
        a = _real(folder)
        for other, theirs in sorted(others.items()):
            if other == cid:
                continue
            for their_what, g in theirs.items():
                if not g:
                    continue
                b = _real(g)
                if _inside(a, b) or _inside(b, a):
                    same = "the same folder" if a == b else "one inside the other"
                    return (f"its {what} and {other}'s {their_what} are {same}: Sara deletes nothing where two "
                            f"cameras' files can meet; give each camera a folder of its own (its name or "
                            f"--recording-dir / --events-dir in cameras.ini)")
    return None


# ---------------------------------------------------------------------- what a folder holds

class Item:
    """A file of the camera's that a rule may delete: its name in its folder, what it is and holds."""
    __slots__ = ("folder", "name", "kind", "bytes", "first", "last", "st")

    def __init__(self, folder, name, kind, size, first, last, st):
        self.folder, self.name, self.kind, self.bytes = folder, name, kind, size
        self.first, self.last, self.st = first, last, st

    @property
    def path(self):
        return os.path.join(self.folder, self.name)

    def __repr__(self):
        return f"Item({self.name}, {self.last:.0f})"


def _entries(folder):
    """(name, lstat) of the regular files directly in a folder; [] where it cannot be listed."""
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    # (Windows: a listing's stat has no file id and no device, which remove() compares; lstat has)
                    st = os.lstat(e.path) if os.name == "nt" else e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):        # (a link, a folder, anything else: never)
                    out.append((e.name, st))
    except OSError:
        pass
    return out


def recording_items(folder):
    """(the recorder's finished files [Item], oldest first; the bytes of all its files, the one being written too;
    the newest moment its files' own names and writes say, or None)."""
    items, total, newest = [], 0, None
    for name, st in _entries(folder):
        stem, ext = os.path.splitext(name)
        if ext.lower() not in recordings.EXTENSIONS:
            continue
        minute = recordings.name_minute(stem)
        if minute is None:
            if recordings.TEMP_SUFFIX in stem:      # being written (or a crash's, until the camera records again)
                total += st.st_size
                newest = max(newest or st.st_mtime, st.st_mtime)
            continue
        lo, hi = minute
        end = (hi if hi is not None else lo) + 60.0  # (a recovered file: the minute it was last written to)
        first = lo if hi is not None else end - 60.0
        last = max(end, st.st_mtime)                # (a file of 24 h is named 0000_0000: its write says the end)
        total += st.st_size
        newest = max(newest or last, last)
        items.append(Item(folder, name, "recording", st.st_size, first, last, st))
    items.sort(key=lambda i: (i.first, i.last, i.name))
    return items, total, newest


def _midnight(day):
    """The local moment a YYYY-MM-DD begins; None for a day that is not one."""
    try:
        return time.mktime(datetime.datetime.strptime(day, "%Y-%m-%d").timetuple())
    except (ValueError, OverflowError):
        return None


def event_items(folder):
    """(the day files [Item], oldest first; the bytes of all of them; the newest day's end, or None)."""
    items, total, newest = [], 0, None
    if not folder:
        return items, total, newest
    for name, st in _entries(folder):
        m = _DAY_FILE.match(name)
        if not m:
            continue
        first = _midnight(m.group(1))
        if first is None:
            continue
        nxt = datetime.datetime.strptime(m.group(1), "%Y-%m-%d") + datetime.timedelta(days=1)
        end = time.mktime(nxt.timetuple())
        total += st.st_size
        last = max(end, st.st_mtime)
        newest = max(newest or last, last)
        items.append(Item(folder, name, "events", st.st_size, first, last, st))
    items.sort(key=lambda i: (i.first, i.name))
    return items, total, newest


def plan(rule, rec_folder, ev_folder, now=None):
    """What the rule deletes now: [(Item, why)], oldest first, recordings then event files.  Reads names and the
    system's facts alone; nothing is opened, nothing removed."""
    now = time.time() if now is None else now
    rule = valid(rule)
    if rule is None:
        return []
    out = []
    old = lambda i: now - i.last >= YOUNG_S         # noqa: E731  (and never one ahead of the clock: negative)
    rec = _resolved(rec_folder) if rec_folder else None
    items, total, newest = recording_items(rec) if rec else ([], 0, None)
    chosen = set()
    if rule["days"] is not None and items:
        ref = min(now, newest) if newest is not None else now
        cut = ref - rule["days"] * DAY_S
        for i in items:
            if old(i) and i.last <= cut:
                chosen.add(i.name)
                out.append((i, f"older than the rule's {rule['days']} days (counted back from "
                               f"{_text(ref)})"))
    if rule["gb"] is not None and items:
        limit = rule["gb"] * GB
        left = total - sum(i.bytes for i, _ in out)
        for i in items:
            if left <= limit:
                break
            if i.name in chosen or not old(i):
                continue
            chosen.add(i.name)
            out.append((i, f"the recordings took {left / GB:.1f} GB, the rule's {rule['gb']:g} GB"))
            left -= i.bytes
    out.sort(key=lambda x: (x[0].first, x[0].name))
    if rule["days"] is not None and ev_folder:
        days, _, newest = event_items(_resolved(ev_folder))
        ref = min(now, newest) if newest is not None else now
        cut = ref - rule["days"] * DAY_S
        out += [(i, f"older than the rule's {rule['days']} days") for i in days if old(i) and i.last <= cut]
    return out


def _text(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def held(items):
    """{"from", "to", "bytes", "files"} of some Items (api.py's `stored`): `to` when the newest was last written
    to; None for none."""
    from .api import moment
    if not items:
        return None
    return {"from": moment(min(i.first for i in items)), "to": moment(max(i.st.st_mtime for i in items)),
            "bytes": sum(i.bytes for i in items), "files": len(items)}


# ---------------------------------------------------------------------- removing

_said = set()                   # files whose removal failed, said once per process
_said_lock = threading.Lock()


def _dir_fd(folder):
    """A descriptor of the folder, opened without following a link, where the system removes by it; None."""
    if os.name == "nt" or os.unlink not in os.supports_dir_fd or os.stat not in os.supports_dir_fd:
        return None
    try:
        return os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None


def remove(chosen, who, log=None):
    """Remove the files of plan() -> (the Items removed, the Items that could not be).  Each removal is one line in
    the log; a file that changed since it was listed (written to, replaced, a link put in its place) is left."""
    log = log or logging.getLogger()
    gone, failed = [], []
    fds = {}
    try:
        for item, why in chosen:
            if item.folder not in fds:
                fds[item.folder] = _dir_fd(item.folder)
            fd = fds[item.folder]
            try:
                st = os.stat(item.name, dir_fd=fd, follow_symlinks=False) if fd is not None else os.lstat(item.path)
            except FileNotFoundError:
                continue                            # another process removed it first
            except OSError as e:
                _fail(item, e, who, log, failed)
                continue
            was = item.st
            if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino, st.st_size, st.st_mtime) != \
                    (was.st_dev, was.st_ino, was.st_size, was.st_mtime):
                log.info(f"[Keep] {who}: {item.path} changed since it was looked at: left")
                continue
            try:
                if fd is not None:
                    os.unlink(item.name, dir_fd=fd)
                else:
                    os.unlink(item.path)
            except FileNotFoundError:
                continue
            except OSError as e:
                _fail(item, e, who, log, failed)
                continue
            gone.append(item)
            line = f"{who}: deleted {item.path} ({_size(item.bytes)}, {_text(item.first)} to {_text(item.last)}): {why}"
            log.info(f"[Keep] {line}")
            _audit(line)
    finally:
        for fd in fds.values():
            if fd is not None:
                os.close(fd)
    return gone, failed


def _fail(item, e, who, log, failed):
    failed.append(item)
    with _said_lock:
        if item.path in _said:
            return
        _said.add(item.path)
    line = f"{who}: cannot delete {item.path}: {e.strerror or e}; the others go on (said once)"
    log.warning(f"[Keep] {line}")
    _audit(line)


def _size(n):
    return f"{n / GB:.1f} GB" if n >= GB else f"{n / (1 << 20):.1f} MB" if n >= 1 << 20 else f"{n} bytes"


# ---------------------------------------------------------------------- one run

class Run:
    """What one enforcement did: `refused` (why not, or None), `gone` and `failed` Items, `rule`."""
    def __init__(self, rule=None, refused=None, gone=(), failed=(), chosen=()):
        self.rule, self.refused = rule, refused
        self.gone, self.failed, self.chosen = list(gone), list(failed), list(chosen)


_refused_said = set()


def enforce(config, cid, folders, others, now=None, rule=None, who=None, log=None, dry=False, rules=None):
    """Enforce the camera's rule (the one stored, or `rule`) once -> Run.  folders: {"recording folder": path,
    "events folder": path or None}; others: every other camera's of the same cameras.ini (refusal)."""
    log = log or logging.getLogger()
    who = who or cid
    rule = valid(rule) if rule is not None else rule_of(config, cid, rules)
    if rule is None:
        return Run()
    why = refusal(cid, folders, others)
    if why:
        if (config_key(config), cid, why) not in _refused_said:
            _refused_said.add((config_key(config), cid, why))
            log.warning(f"[Keep] {who}: its rule is not enforced: {why}")
        return Run(rule, refused=why)
    with locked(rules) as got:
        if not got:
            log.info(f"[Keep] {who}: another Sara process is enforcing rules; this run is left for the next")
            return Run(rule)
        chosen = plan(rule, folders.get("recording folder"), folders.get("events folder"), now)
        if dry or not chosen:
            return Run(rule, chosen=chosen)
        gone, failed = remove(chosen, who, log)
    return Run(rule, gone=gone, failed=failed, chosen=chosen)


# ---------------------------------------------------------------------- a camera's own process

def steady():
    """Seconds that go on while the computer sleeps, for telling a stepped clock from a sleep (rule 7).
    time.monotonic does not count the sleep on Linux and macOS; CLOCK_BOOTTIME does on Linux, and macOS'
    CLOCK_MONOTONIC does (its mach_continuous_time).  On Windows time.monotonic counts it."""
    import sys
    name = "CLOCK_BOOTTIME" if sys.platform.startswith("linux") else "CLOCK_MONOTONIC" if sys.platform == "darwin" \
        else None
    clock_id = getattr(time, name, None) if name else None
    if clock_id is not None:
        try:
            return time.clock_gettime(clock_id)
        except OSError:
            pass
    return time.monotonic()


class Keeper:
    """The camera's process enforces its own rule: once at its start, when the recorder has finished a file
    (poke), and every HOUR_S, on a thread of its own (the window and the recording never wait for it).  It reads
    keep.json each time, so a rule set or taken away while it runs counts from its next run.  It holds its
    deletions for HOLD_S after it saw this computer's clock step by more than STEP_S (rule 7 above)."""

    def __init__(self, config, cid, folders, others_fn, activity=None, clock=time.time, mono=steady,
                 log=None):
        self.config, self.cid, self.folders, self.others_fn = config, cid, folders, others_fn
        self.activity, self.clock, self.mono = activity, clock, mono
        self.log = log or logging.getLogger()
        self.rule = rule_of(config, cid)
        self.checked = None             # the last run's moment
        self.refused = None
        self._offset = None             # clock - steady count at the run before
        self._hold_until = None         # (on the steady count)
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._tell_activity()

    def _tell_activity(self):
        """Event files go by the rule's days where it has them; else the camera's own SARA_EVENTS_DAYS."""
        if self.activity is not None:
            self.activity.rule_days = self.rule["days"] if self.rule else None

    def start(self):
        self._thread = threading.Thread(target=self._loop, name="keep", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def poke(self):
        """The recorder finished a file: enforce now (on the keeper's thread)."""
        self._wake.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as e:      # never the camera's end: said, and tried again at the next run
                self.log.error(f"[Keep] {self.cid}: {type(e).__name__}: {e}")
            self._wake.wait(HOUR_S)
            self._wake.clear()

    def clock_stepped(self):
        """Has the clock stepped against the steady count since the last run?  Holds deletions if so."""
        offset = self.clock() - self.mono()
        stepped = self._offset is not None and abs(offset - self._offset) > STEP_S
        if stepped:
            self._hold_until = self.mono() + HOLD_S
            self.log.warning(f"[Keep] {self.cid}: this computer's clock moved by {offset - self._offset:+.0f} s "
                             f"while the camera ran: nothing is deleted for {HOLD_S / 3600:.0f} h (the rule counts "
                             f"from the clock)")
        self._offset = offset
        return self._hold_until is not None and self.mono() < self._hold_until

    def run_once(self):
        self.rule = rule_of(self.config, self.cid)
        self._tell_activity()
        holding = self.clock_stepped()
        if self.rule is None or holding:
            return None
        others = self.others_fn()
        if others is None:
            return None                 # cameras.ini cannot be read: whose folders are whose is not known
        run = enforce(self.config, self.cid, self.folders, others, now=self.clock(), rule=self.rule, log=self.log)
        self.checked, self.refused = self.clock(), run.refused
        return run

    def state(self):
        """For the camera's status reply: its rule, its last run, why it is refused."""
        r = self.rule or {}
        return {"days": r.get("days"), "gb": r.get("gb"), "checked": self.checked, "refused": self.refused}
