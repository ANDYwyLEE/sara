"""sara.onvif - talking ONVIF with a camera: which service answers where, one question at a time, and why one was refused.
ptz.py moves a camera with it, camevents.py listens to what the camera itself detects.  (auth.py has its own small client
for onvif:// addresses: it only looks up a stream.)
"""
import html
import math
import queue
import re
import threading
import uuid
from urllib.parse import unquote, urlsplit

import requests

from . import auth

NS_DEVICE = "http://www.onvif.org/ver10/device/wsdl"
NS_MEDIA = "http://www.onvif.org/ver10/media/wsdl"
NS_PTZ = "http://www.onvif.org/ver20/ptz/wsdl"
NS_IMAGING = "http://www.onvif.org/ver20/imaging/wsdl"
NS_EVENTS = "http://www.onvif.org/ver10/events/wsdl"
NS_SCHEMA = "http://www.onvif.org/ver10/schema"
NS_ADDRESSING = "http://www.w3.org/2005/08/addressing"
ANSWER_S = 6.0              # a camera is waited for this long
REFUSED = re.compile(r"NotAuthorized|OperationProhibited|not authori[sz]ed|no right|no authority|no permission", re.I)


class OnvifError(Exception):
    """Why the camera did not do what it was asked, in words for its owner.  refused: this login may not; asked: it was asked and
    gave no answer or a strange one, so it may do it all the same."""
    def __init__(self, text, refused=False, asked=False):
        super().__init__(text)
        self.refused, self.asked = refused, asked


def every(xml, name):
    return [html.unescape(v).strip() for v in re.findall(rf"<(?:[\w-]+:)?{name}(?:\s[^>]*)?>([^<]*)<", xml)]


def first(xml, name):
    return next(iter(every(xml, name)), None)


def blocks(xml, name):
    """[(attributes, inside)] of every element called `name` (none of them holds another of its name)."""
    return re.findall(rf"<(?:[\w-]+:)?{name}(\s[^>]*)?>(.*?)</(?:[\w-]+:)?{name}>", xml, re.S)


def attr(attrs, name):
    m = re.search(rf'\b{name}="([^"]*)"', attrs or "")
    return html.unescape(m.group(1)) if m else None


def num(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def address(url, onvif_url=None):
    """(host, port or None, user, password, profile index or None, path of the picture) of a camera's ONVIF: its
    `onvif` line where it has one, else the login of its `url`."""
    if onvif_url:
        info = auth.parse_uri(onvif_url, None) if auth.shortcut_scheme(onvif_url) == "onvif" else None
        if not info:
            raise OnvifError("the `onvif` line needs onvif://USER:PASSWORD@HOST[:PORT][/N] (N: the number of the ONVIF profile, from 0)")
        profile = info["stream_idx"] if onvif_url.rpartition("@")[2].partition("/")[2] else None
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
        raise OnvifError("its address names no camera on the network")
    told = dict(re.findall(r"\b(user|password)=([^&/?]*)", f"{u.path}?{u.query}"))     # (some boards have the login there)
    return (host, None, unquote(u.username or told.get("user") or ""), unquote(u.password or told.get("password") or ""),
            None, _path(url))


def _path(url):
    try:
        return urlsplit(url or "").path if "://" in (url or "") and not auth.shortcut_scheme(url) else ""
    except ValueError:
        return ""


class Device:
    """One camera's ONVIF services.  Every call asks the camera and may take ANSWER_S; OnvifError says why it could not.
    Not for two threads at once."""
    def __init__(self, url, onvif_url=None):
        self.host, self.port, self.user, self.pwd, self.index, self.path = address(url, onvif_url)
        self.own_login = bool(onvif_url)
        self.at = {}                # service -> its address

    def ask(self, service, ns, name, inside="", port=None, to=None, action=None, more_s=0.0):
        """The answer's XML.  to: an address of its own in place of the service's (a subscription's), said in the header
        with the `action`, as those need it; more_s: longer than ANSWER_S is waited."""
        client = auth.ONVIFClient(self.host, port or self.port, self.user, self.pwd, True)
        client.close()                                  # (its header is what is wanted: every one is good for once)
        at, action = to or self.at.get(service) or client.device_url, action or f"{ns}/{name}"
        said = "".join(f'<a:{k} xmlns:a="{NS_ADDRESSING}">{v}</a:{k}>' for k, v in (    # (two makes renew nothing without the
            ("Action", action), ("MessageID", f"urn:uuid:{uuid.uuid4()}"),              # number and the place to answer to)
            ("ReplyTo", f"<a:Address>{NS_ADDRESSING}/anonymous</a:Address>"), ("To", auth._xml_escape(at)))) if to else ""
        envelope = (f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Header>{client.get_auth_xml()}{said}'
                    f'</s:Header><s:Body><{name} xmlns="{ns}">{inside}</{name}></s:Body></s:Envelope>')
        try:
            # (a connection of its own for every question: some cameras close it after an answer without saying so)
            resp = requests.post(at, data=envelope.encode(), timeout=ANSWER_S + more_s, stream=True, headers={
                "Connection": "close", "Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"'})
            text = auth._body(resp).decode(resp.encoding or "utf-8", "replace")
        except Exception as e:
            raise OnvifError(f"the camera did not answer ({auth._net_error(e, ANSWER_S + more_s)})", asked=True) from None
        if resp.status_code != 200 or re.search(r"<(?:[\w-]+:)?Fault\b", text):
            why = first(text, "Text") or first(text, "faultstring") or f"HTTP {resp.status_code}"
            if resp.status_code in (401, 403) or REFUSED.search(text):
                raise OnvifError(f"the camera does not let this user do that ({why[:80]})" + (
                    "" if self.own_login else ": a line `onvif = onvif://USER:PASSWORD@HOST` in the camera's section of "
                    "cameras.ini gives a login that may, such as the camera's administrator"), refused=True)
            raise OnvifError(f"the camera refused: {why[:120]}", asked=True)
        return text

    def services(self):
        """Find the camera's services; what it said of them."""
        try:
            ports = [self.port] if self.port else auth._open_ports(self.host, auth.ONVIF_PROBE_PORTS)
        except OSError as e:                            # (a name that is not known)
            raise OnvifError(f"the camera did not answer ({auth._net_error(e, ANSWER_S)})") from None
        found = self._find(ports)
        for service in ("Media", "PTZ", "Imaging", "Events"):
            for _, inside in blocks(found, service):
                at = self.here(first(inside, "XAddr"))
                if at:
                    self.at[service.lower()] = at
        return found

    def here(self, address):
        """An address the camera gave, on the host and port that answer: its own idea of them may be another network's."""
        try:
            u = urlsplit(address or "")
        except ValueError:
            return None
        return f"http://{auth._url_host(self.host)}:{self.port}{u.path}{'?' + u.query if u.query else ''}" if u.path else None

    def _find(self, ports):
        """What the device service says, on the first of the ports to answer; self.port becomes that one.  All are asked
        at once: a port that is open and speaks something else can keep silent for the whole ANSWER_S."""
        answers = queue.SimpleQueue()

        def ask(port):
            try:
                answers.put((port, self.ask("device", NS_DEVICE, "GetCapabilities", "<Category>All</Category>", port), None))
            except OnvifError as e:
                answers.put((port, "", e))
        for port in ports:              # (daemons: a process that has its answer does not wait for the silent ones)
            threading.Thread(target=ask, args=(port,), name="onvif-port", daemon=True).start()
        why = None
        for _ in ports:
            port, found, e = answers.get()
            if e is None and (self.port or blocks(found, "Media")):        # (a web page answers with 200 too)
                self.port = port
                return found
            if e is not None and (e.refused or self.port):
                why = why or e
        raise why or OnvifError("no ONVIF service answers there (it may be switched off in the camera)")
