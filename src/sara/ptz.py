"""sara.ptz - moving a camera over ONVIF: pan, tilt, zoom, focus and presets (`sara ptz ID ...`, key C in a window).

A camera's answer is no proof that it moved.  Cameras without a motor say yes to a pan (a Dahua and a Hikvision with a
zoom lens alone, tried 2026-12-26), one kind of board lists 127 presets whether any was ever saved, and a Dahua says
yes to an order that comes while it still focuses, and stays where it is.  So the position is read before and after
where the camera tells one, and what comes back says so when it did not change.
"""
import collections
import html
import logging
import math
import queue
import re
import threading
import time
from urllib.parse import unquote, urlsplit

import requests

from . import auth

NS_DEVICE = "http://www.onvif.org/ver10/device/wsdl"
NS_MEDIA = "http://www.onvif.org/ver10/media/wsdl"
NS_PTZ = "http://www.onvif.org/ver20/ptz/wsdl"
NS_IMAGING = "http://www.onvif.org/ver20/imaging/wsdl"
NS_SCHEMA = "http://www.onvif.org/ver10/schema"
ANSWER_S = 6.0              # a camera is waited for this long
SPEED = 0.5                 # of the camera's fastest, where none is given
MOVE_S = 0.5                # `sara ptz ID left` moves this long
MOVE_MAX_S = 30.0
SETTLE_S = 12.0             # an absolute move is followed for this long
REPEAT_S = 1.5              # ... and asked again when nothing moved for this long (a camera that was still focusing)
NUMBERED = 32               # more presets than this called by their number: an XM board's list.  It says yes to a new name,
                            # and `preset` with that name leaves it where it is (tried 2026-12-26)
NEAR = 0.02                 # positions closer than this are the same (a lens stops on its own steps)
_REFUSED = re.compile(r"NotAuthorized|OperationProhibited|not authori[sz]ed|no right|no authority|no permission", re.I)

DIRECTIONS = {"left": (-1, 0, 0), "right": (1, 0, 0), "up": (0, 1, 0), "down": (0, -1, 0), "in": (0, 0, 1), "out": (0, 0, -1)}


class PtzError(Exception):
    """Why the camera could not be moved, in words for its owner.  refused: this login may not; asked: it was asked and
    gave no answer or a strange one, so it may do it all the same."""
    def __init__(self, text, refused=False, asked=False):
        super().__init__(text)
        self.refused, self.asked = refused, asked


def _all(xml, name):
    return [html.unescape(v).strip() for v in re.findall(rf"<(?:[\w-]+:)?{name}(?:\s[^>]*)?>([^<]*)<", xml)]


def _first(xml, name):
    return next(iter(_all(xml, name)), None)


def _blocks(xml, name):
    """[(attributes, inside)] of every element called `name` (none of them holds another of its name)."""
    return re.findall(rf"<(?:[\w-]+:)?{name}(\s[^>]*)?>(.*?)</(?:[\w-]+:)?{name}>", xml, re.S)


def _attr(attrs, name):
    m = re.search(rf'\b{name}="([^"]*)"', attrs or "")
    return html.unescape(m.group(1)) if m else None


def _num(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def address(url, ptz_url=None):
    """(host, port or None, user, password, profile index or None, path of the picture) to move a camera by: its
    `ptz` line where it has one, else the login of its `url`."""
    if ptz_url:
        info = auth.parse_uri(ptz_url, None) if auth.shortcut_scheme(ptz_url) == "onvif" else None
        if not info:
            raise PtzError("ptz needs onvif://USER:PASSWORD@HOST[:PORT][/N] (N: the number of the ONVIF profile, from 0)")
        profile = info["stream_idx"] if ptz_url.rpartition("@")[2].partition("/")[2] else None
        return info["ip"], info["port"], info["user"], info["pwd"], profile, _path(url)
    if auth.shortcut_scheme(url):
        info = auth.parse_uri(url, None)
        if info:
            onvif = auth.shortcut_scheme(url) == "onvif"
            return info["ip"], info["port"] if onvif else None, info["user"], info["pwd"], info["stream_idx"] if onvif else None, ""
    try:
        u = urlsplit(url or "")
        host = u.hostname
    except ValueError:
        host = None
    if not host or not u.scheme.lower().startswith(("rtsp", "http", "rtmp")):
        raise PtzError("its address names no camera on the network")
    told = dict(re.findall(r"\b(user|password)=([^&/?]*)", f"{u.path}?{u.query}"))     # (some boards have the login there)
    return (host, None, unquote(u.username or told.get("user") or ""), unquote(u.password or told.get("password") or ""),
            None, _path(url))


def _path(url):
    try:
        return urlsplit(url or "").path if "://" in (url or "") and not auth.shortcut_scheme(url) else ""
    except ValueError:
        return ""


def _alike(a, b):
    """How many characters two paths have in common from their beginning."""
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


class Ptz:
    """One camera's ONVIF services for moving it.  Every call asks the camera and may take ANSWER_S; PtzError says why
    it could not.  Not for two threads at once."""
    def __init__(self, url, ptz_url=None):
        self.host, self.port, self.user, self.pwd, self.index, self.path = address(url, ptz_url)
        self.own_login = bool(ptz_url)
        self.at = {}                # service -> its address
        self.profile = None         # the profile that is moved
        self.source = None          # its picture's source, by which the focus goes
        self.can = {}               # what the camera says it can: pan_tilt, zoom, zoom_to, home, presets (at most), focus
        self.http = requests.Session()

    def close(self):
        self.http.close()

    # -------------------------------------------------------------- asking
    def _ask(self, service, ns, name, inside="", port=None):
        client = auth.ONVIFClient(self.host, port or self.port, self.user, self.pwd, True)
        client.close()                                  # (its header is what is wanted: every one is good for once)
        envelope = (f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Header>{client.get_auth_xml()}'
                    f'</s:Header><s:Body><{name} xmlns="{ns}">{inside}</{name}></s:Body></s:Envelope>')
        try:
            http = requests if port else self.http
            resp = http.post(self.at.get(service) or client.device_url, data=envelope.encode(), timeout=ANSWER_S,
                                  stream=True, headers={"Connection": "close", "Content-Type":
                                                        f'application/soap+xml; charset=utf-8; action="{ns}/{name}"'})
            text = auth._body(resp).decode(resp.encoding or "utf-8", "replace")
        except Exception as e:
            raise PtzError(f"the camera did not answer ({auth._net_error(e, ANSWER_S)})", asked=True) from None
        if resp.status_code != 200 or re.search(r"<(?:[\w-]+:)?Fault\b", text):
            why = _first(text, "Text") or _first(text, "faultstring") or f"HTTP {resp.status_code}"
            if resp.status_code in (401, 403) or _REFUSED.search(text):
                raise PtzError(f"the camera does not let this user do that ({why[:80]})" + (
                    "" if self.own_login else ": a line `ptz = onvif://USER:PASSWORD@HOST` in the camera's section of "
                    "cameras.ini gives a login that may, such as the camera's administrator"), refused=True)
            raise PtzError(f"the camera refused: {why[:120]}", asked=True)
        return text

    def connect(self):
        """Find the camera's services and the profile to move; once."""
        if self.profile is not None:
            return self
        try:
            ports = [self.port] if self.port else auth._open_ports(self.host, auth.ONVIF_PROBE_PORTS)
        except OSError as e:                            # (a name that is not known)
            raise PtzError(f"the camera did not answer ({auth._net_error(e, ANSWER_S)})") from None
        found = self._find(ports)
        for service in ("Media", "PTZ", "Imaging"):
            for _, inside in _blocks(found, service):
                path = urlsplit(_first(inside, "XAddr") or "").path
                if path:                                # the camera's own idea of its address may be another network's
                    self.at[service.lower()] = f"http://{auth._url_host(self.host)}:{self.port}{path}"
        if "media" not in self.at:
            raise PtzError("the camera's ONVIF names no media service")
        profiles = [(_attr(a, "token"), inside) for a, inside in
                    _blocks(self._ask("media", NS_MEDIA, "GetProfiles"), "Profiles")]
        profiles = [p for p in profiles if p[0]]
        if not profiles:
            raise PtzError("the camera's ONVIF lists no profile")
        movable = [p for p in profiles if "PTZConfiguration" in p[1]]
        token, inside = self._choose(profiles, movable)
        self.source = _first(inside, "SourceToken")
        self.can = {"pan_tilt": False, "zoom": False, "zoom_to": False, "home": False, "presets": 0,
                    "focus": self._can_focus()}
        if "ptz" in self.at and movable:
            nodes = self._ask("ptz", NS_PTZ, "GetNodes")
            node = _first(inside, "NodeToken")
            for attrs, one in _blocks(nodes, "PTZNode"):
                if node in (None, _attr(attrs, "token")):
                    nodes = one
                    break
            self.can.update(pan_tilt="ContinuousPanTiltVelocitySpace" in nodes, zoom="ContinuousZoomVelocitySpace" in nodes,
                            zoom_to="AbsoluteZoomPositionSpace" in nodes, home=_first(nodes, "HomeSupported") == "true",
                            presets=int(_num(_first(nodes, "MaximumNumberOfPresets")) or 0))
        self.profile = token
        return self

    def _find(self, ports):
        """What the device service says, on the first of the ports to answer; self.port becomes that one.  All are asked
        at once: a port that is open and speaks something else can keep silent for the whole ANSWER_S."""
        answers = queue.SimpleQueue()

        def ask(port):
            try:
                answers.put((port, self._ask("device", NS_DEVICE, "GetCapabilities", "<Category>All</Category>", port), None))
            except PtzError as e:
                answers.put((port, "", e))
        for port in ports:              # (daemons: a process that has its answer does not wait for the silent ones)
            threading.Thread(target=ask, args=(port,), name="ptz-port", daemon=True).start()
        why = None
        for _ in ports:
            port, found, e = answers.get()
            if e is None and (self.port or _blocks(found, "Media")):        # (a web page answers with 200 too)
                self.port = port
                return found
            if e is not None and (e.refused or self.port):
                why = why or e
        raise why or PtzError("no ONVIF service answers there (it may be switched off in the camera)")

    def _choose(self, profiles, movable):
        """The profile that is moved: the one the owner's address names, else the one whose stream is the most like the
        camera's `url` (a camera with two lenses has a profile for each, and one of them moves)."""
        if self.index is not None:
            if self.index >= len(profiles):
                raise PtzError(f"the camera has {len(profiles)} ONVIF profile(s): /{self.index} is none of them")
            return profiles[self.index]
        some = movable or profiles
        if len(some) == 1 or not self.path:
            return some[0]
        ways = []
        for token, _ in some:
            try:
                said = self._ask("media", NS_MEDIA, "GetStreamUri",
                                 f'<StreamSetup><Stream xmlns="{NS_SCHEMA}">RTP-Unicast</Stream><Transport xmlns="{NS_SCHEMA}">'
                                 f"<Protocol>RTSP</Protocol></Transport></StreamSetup>{self._token(token)}")
                ways.append(_alike(self.path, urlsplit(_first(said, "Uri") or "").path))
            except (PtzError, ValueError):
                ways.append(-1)
        return some[ways.index(max(ways))]

    def _can_focus(self):
        if "imaging" not in self.at or not self.source:
            return False
        try:
            return "Continuous" in self._ask("imaging", NS_IMAGING, "GetMoveOptions", self._source())
        except PtzError:
            return False

    @staticmethod
    def _token(token):
        return f"<ProfileToken>{auth._xml_escape(token)}</ProfileToken>"

    def _source(self):
        return f"<VideoSourceToken>{auth._xml_escape(self.source)}</VideoSourceToken>"

    def _ptz(self, name, inside=""):
        self.connect()
        if "ptz" not in self.at or not (self.can["pan_tilt"] or self.can["zoom"]):
            raise PtzError("the camera says it cannot be moved (its ONVIF has no PTZ)")
        return self._ask("ptz", NS_PTZ, name, self._token(self.profile) + inside)

    # -------------------------------------------------------------- moving
    def move(self, pan=0.0, tilt=0.0, zoom=0.0, hold_s=10.0):
        """Begin to move, each -1 to 1 (right, up and in are more than 0).  A camera ends it by itself after hold_s,
        should stop() never reach it; some do not (sonoff-hack's ONVIF server reads no Timeout)."""
        self.connect()
        if (pan or tilt) and not self.can["pan_tilt"] and self.can["zoom"]:
            raise PtzError("the camera says it can zoom and not turn")
        if zoom and not self.can["zoom"] and self.can["pan_tilt"]:
            raise PtzError("the camera says it can turn and not zoom")
        what = f'<PanTilt xmlns="{NS_SCHEMA}" x="{pan:g}" y="{tilt:g}"/>' if pan or tilt else ""
        what += f'<Zoom xmlns="{NS_SCHEMA}" x="{zoom:g}"/>' if zoom else ""
        self._ptz("ContinuousMove", f"<Velocity>{what}</Velocity><Timeout>PT{max(1, math.ceil(hold_s))}S</Timeout>")

    def stop(self):
        """End a movement; asked twice where the first is not answered, for a camera may turn until it is told."""
        for again in (True, False):
            try:
                self._ptz("Stop", "<PanTilt>true</PanTilt><Zoom>true</Zoom>")
                return
            except PtzError as e:
                if e.refused or not again:
                    raise

    def nudge(self, pan=0.0, tilt=0.0, zoom=0.0, seconds=MOVE_S):
        """Move for so long, and stop."""
        t0 = time.monotonic()
        try:
            self.move(pan, tilt, zoom, hold_s=seconds + 1)
        except PtzError as e:
            if e.asked:
                self.stop()
            raise
        try:
            time.sleep(max(0.0, seconds - (time.monotonic() - t0)))
        finally:
            self.stop()

    def zoom_to(self, z):
        """To a place of the lens, 0 (wide) to 1 (near), and wait until it is there.  The place it reached, or None
        where the camera does not tell."""
        self.connect()
        if not self.can["zoom_to"]:
            raise PtzError("the camera's lens takes no place, only `in` and `out`")
        inside = f'<Position><Zoom xmlns="{NS_SCHEMA}" x="{z:g}"/></Position>'
        self._ptz("AbsoluteMove", inside)
        end, last, since = time.monotonic() + SETTLE_S, None, time.monotonic()
        while time.monotonic() < end:
            time.sleep(0.3)
            now = (self.position() or {}).get("zoom")
            if now is None or abs(now - z) <= NEAR:
                return now
            if now != last:
                last, since = now, time.monotonic()
            elif time.monotonic() - since >= REPEAT_S:
                self._ptz("AbsoluteMove", inside)
                since = time.monotonic()
        return last

    def position(self):
        """{"pan", "tilt", "zoom"} in the camera's own numbers, each None where it tells none; None: it tells nothing."""
        try:
            said = self._ptz("GetStatus")
        except PtzError as e:
            if e.refused:
                raise
            return None
        turn = re.search(r"<(?:[\w-]+:)?PanTilt\b(?=[^>]*\bx=)([^>]*)>", said)
        near = re.search(r"<(?:[\w-]+:)?Zoom\b(?=[^>]*\bx=)([^>]*)>", said)
        out = {"pan": _num(_attr(turn and turn.group(1), "x")), "tilt": _num(_attr(turn and turn.group(1), "y")),
               "zoom": _num(_attr(near and near.group(1), "x"))}
        return out if any(v is not None for v in out.values()) else None

    # -------------------------------------------------------------- places the camera keeps
    def presets(self):
        """[(token, name)], [] where the camera keeps none."""
        self.connect()
        if not self.can["presets"]:
            return []
        return [(_attr(a, "token"), _first(inside, "Name") or "") for a, inside in _blocks(self._ptz("GetPresets"), "Preset")
                if _attr(a, "token")]

    def _preset(self, which):
        """The token of the preset called `which`: a name first, then a token, then a number as the camera counts."""
        have = self.presets()
        for test in (lambda t, n: n == which, lambda t, n: t == which, lambda t, n: n.lower() == which.lower(),
                     lambda t, n: which.isdigit() and re.fullmatch(rf"\D*0*{int(which)}", t)):
            for token, name in have:
                if test(token, name):
                    return token
        return None

    def go(self, which):
        token = self._preset(which)
        if token is None:
            raise PtzError(f"the camera has no preset {which!r}")
        self._ptz("GotoPreset", f"<PresetToken>{auth._xml_escape(token)}</PresetToken>")
        return token

    def save(self, which):
        """The place the camera stands at becomes the preset `which`: the one it has of that name or number, else a new
        one.  (its token, whether it was there before)"""
        self.connect()
        if not self.can["presets"]:
            raise PtzError("the camera keeps no presets")
        token = self._preset(which)
        if token is None and sum(n == t for t, n in self.presets()) > NUMBERED:
            raise PtzError("the camera numbers its presets and lists them whether saved or not: `save` takes one of its "
                           "numbers, such as 48")
        inside = f"<PresetToken>{auth._xml_escape(token)}</PresetToken>" if token else f"<PresetName>{auth._xml_escape(which)}</PresetName>"
        said = self._ptz("SetPreset", inside)
        return token or _first(said, "PresetToken"), token is not None

    def home(self):
        self.connect()
        if not self.can["home"]:
            raise PtzError("the camera knows no home position" + (": use a preset" if self.can["presets"] else ""))
        self._ptz("GotoHomePosition")

    # -------------------------------------------------------------- focus
    def focus(self, speed):
        """Begin to move the focus: more than 0 is farther; 0 stops it."""
        self.connect()
        if not self.can["focus"]:
            raise PtzError("the camera says its focus cannot be moved")
        if not speed:
            self._ask("imaging", NS_IMAGING, "Stop", self._source())
            return
        self._ask("imaging", NS_IMAGING, "Move", f'{self._source()}<Focus><Continuous xmlns="{NS_SCHEMA}"><Speed>{speed:g}'
                                                 f"</Speed></Continuous></Focus>")


# ------------------------------------------------------------------ key C in a window
HOLD_S = 10.0       # a key held down: the camera ends the movement by itself after this, should the window be gone
RENEW_S = 6.0       # ... and is told again after this
TAP_S = 0.15        # the shortest movement: a tap on a key


class Steering:
    """A window's keys move the camera.  The window's thread gives orders, a thread of this carries them out one after
    the other (each takes a camera 10 to 200 ms); told(words) and ended(self) are called from that thread."""
    def __init__(self, url, ptz_url, told, ended):
        self.ptz = Ptz(url, ptz_url)
        self.told, self.ended = told, ended
        self.orders, self.new = collections.deque(maxlen=4), threading.Condition()     # (more: the oldest are dropped)
        self.turn, self.focus = (0, 0, 0), 0
        self.thread = threading.Thread(target=self._run, name="ptz", daemon=True)
        self.thread.start()

    def order(self, what, *more):
        """hold (pan, tilt, zoom) FOCUS: what the keys that are down ask for, each -1, 0 or 1; nudge (pan, tilt, zoom);
        preset NAME; home; end."""
        with self.new:
            self.orders.append((what, *more))
            self.new.notify()

    def end(self, wait_s=0.0):
        self.order("end")
        if wait_s:
            self.thread.join(wait_s)

    def keys(self):
        can = self.ptz.can
        return "\n".join(["The keys move the camera:"] + [t for t, k in (
            ("arrows      turn", "pan_tilt"), ("I / O       zoom", "zoom"), ("PgUp / PgDn focus far / near", "focus"),
            ("Home        home position", "home"), ("1 - 9       presets", "presets")) if can[k]] + ["C / Esc     end"])

    def _run(self):
        try:
            can = self.ptz.connect().can
            if not (can["pan_tilt"] or can["zoom"] or can["focus"]):
                raise PtzError("the camera says it cannot be moved")
            self.told(self.keys())
            while self._next():
                pass
        except PtzError as e:
            logging.warning(f"[PTZ] {e}")
            self.told(f"PTZ: {e}")
        finally:
            for still in (any(self.turn) and self.ptz.stop, self.focus and (lambda: self.ptz.focus(0))):
                try:
                    still and still()
                except PtzError:
                    pass
            self.ptz.close()
            self.ended(self)

    def _next(self):
        with self.new:
            if not self.orders:
                self.new.wait(RENEW_S if any(self.turn) else None)
            what, *more = self.orders.popleft() if self.orders else ("hold", self.turn, self.focus)
        if what == "end":
            return False
        try:
            if what == "hold":
                self._hold(*more)
            elif what == "nudge":
                self.ptz.nudge(*(SPEED * d for d in more[0]), seconds=TAP_S)
            elif what == "preset":
                self.ptz.go(more[0])
            elif what == "home":
                self.ptz.home()
        except PtzError as e:
            if e.refused:
                raise
            logging.warning(f"[PTZ] {what}: {e}")
            self.told(f"PTZ: {e}")
        return True

    def _hold(self, want, focus):
        was, self.turn = self.turn, want                # (before it is asked: an answer that is lost may have moved it)
        if any(w and not v for w, v in zip(was, want)):
            time.sleep(TAP_S)
            self.ptz.stop()                             # a direction left out goes on as it was (ONVIF)
        if any(want):
            self.ptz.move(*(SPEED * d for d in want), hold_s=HOLD_S)
        if focus != self.focus:
            old, self.focus = self.focus, focus
            if old:
                time.sleep(TAP_S)
                self.ptz.focus(0)
            if focus:
                self.ptz.focus(SPEED * focus)


# ------------------------------------------------------------------ sara ptz
HELP = """\
sara ptz ID                       what the camera can do, where it stands and the presets it keeps
sara ptz ID left|right|up|down [SECONDS]   turn it (half a second where none is given)
sara ptz ID in|out [SECONDS]      zoom with its lens
sara ptz ID zoom Z                its lens to a place, 0 (wide) to 1 (near), where the camera takes one
sara ptz ID near|far [SECONDS]    its focus
sara ptz ID preset NAME           to a place the camera keeps, by name or number
sara ptz ID save NAME             the place it stands at becomes that preset (one it has is overwritten)
sara ptz ID home                  to its home position
sara ptz ID stop
  --speed S                       0.1 to 1, of its fastest (0.5)
  --json                          the answer for a program

It speaks ONVIF with the camera itself, with the login of its `url`. A camera that lets only its administrator move it
gets a line of its own in its section of cameras.ini: ptz = onvif://USER:PASSWORD@HOST[:PORT][/PROFILE]"""


def _where(p):
    return ", ".join(f"{k} {v:g}" for k, v in (p or {}).items() if v is not None) or None


def run(ptz, tokens, speed=SPEED):
    """One order of `sara ptz ID`: (the answer as a dict, the same in words).  ValueError: it cannot be read."""
    what, rest = (tokens[0].lower(), tokens[1:]) if tokens else ("", [])
    if not what:
        ptz.connect()
        can, at = ptz.can, ptz.position() if ptz.can["pan_tilt"] or ptz.can["zoom"] else None
        keeps = ptz.presets() if can["presets"] else []
        out = {**can, "presets": [{"token": t, "name": n} for t, n in keeps], "position": at, "profile": ptz.profile,
               "port": ptz.port}
        able = [w for w, k in (("turn", "pan_tilt"), ("zoom", "zoom"), ("focus", "focus"), ("go home", "home")) if can[k]]
        names = [n or t for t, n in keeps]
        words = [f"says it can {', '.join(able)}" if able else "says it cannot be moved"]
        words += [f"stands at {_where(at)}"] if _where(at) else []
        words += [f"{len(names)} preset{'s' * (len(names) != 1)}: {', '.join(names[:12])}{', ...' if len(names) > 12 else ''}"] if names else []
        return out, "; ".join(words)

    def seconds():
        if len(rest) > 1:
            raise ValueError(f"{what} takes one time in seconds")
        s = _num(rest[0]) if rest else MOVE_S
        if s is None or not 0 < s <= MOVE_MAX_S:
            raise ValueError(f"{what} takes a time in seconds, more than 0 and at most {MOVE_MAX_S:g}, not {rest[0]!r}")
        return s

    def one(name):
        if len(rest) != 1 or not rest[0].strip():
            raise ValueError(f"{what} needs {name}")
        return rest[0].strip()

    if what in DIRECTIONS:
        s, before = seconds(), ptz.position()
        ptz.nudge(*(speed * d for d in DIRECTIONS[what]), seconds=s)
        after = ptz.position()
        blank = before == after and not any((after or {}).values())     # (0, 0, 0 for ever: a board that knows no place)
        moved = None if blank or before is None or after is None else before != after
        words = f"{what} for {s:g} s" + (f"; stands at {_where(after)}" if moved else "")
        if not moved:
            words += ("; the camera said yes, but the position it tells did not change. The picture shows whether it moved "
                      "(sara look)" if moved is False else
                      "; the position it tells stays 0, as with a camera that does not know it: the picture shows it "
                      "(sara look)" if after else
                      "; the camera does not tell its position: the picture shows it (sara look)")
        return {"moved": moved, "position": after}, words
    if what in ("near", "far"):
        s = seconds()
        ptz.focus(speed if what == "far" else -speed)
        try:
            time.sleep(s)
        finally:
            ptz.focus(0)
        return {}, f"focus {what} for {s:g} s"
    if what == "zoom":
        z = _num(one("a place from 0 (wide) to 1 (near)"))
        if z is None or not 0 <= z <= 1:
            raise ValueError(f"zoom takes a place from 0 (wide) to 1 (near), not {rest[0]!r}")
        got = ptz.zoom_to(z)
        there = None if got is None else abs(got - z) <= NEAR
        return {"moved": there, "zoom": got}, (f"zoom {got:g}" if there else "zoom: the camera said yes and does not tell its place"
                                               if got is None else f"zoom: the camera said yes and stands at {got:g}")
    if what == "preset":
        name = one("the name or number of a preset")
        return {"preset": ptz.go(name)}, f"on its way to preset {name}"
    if what == "save":
        name = one("a name for the place")
        token, old = ptz.save(name)
        return {"preset": token, "overwritten": old}, f"preset {name} is {'now ' if old else ''}where the camera stands"
    if what in ("home", "stop"):
        if rest:
            raise ValueError(f"{what} takes nothing more")
        ptz.home() if what == "home" else ptz.stop()
        return {}, "on its way home" if what == "home" else "stopped"
    raise ValueError(f"unknown order {what!r}")
