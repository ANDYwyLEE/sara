"""sara.ptz against a made-up camera (a local HTTP server that answers as cameras tried on 2026-12-26 did): which profile
is moved, what is sent, that a movement is always ended, and what is said when the camera refuses or does not move."""
import json
import re
import socket
import threading
import time

import pytest

from sara import auth
from sara import cams
from sara import onvif
from sara import ptz
from test_auth_resolve import device                                       # noqa: F401  (a fixture)
from test_cams_launcher import home, run                                   # noqa: F401  (home: a fixture)

PROFILE = ('<trt:Profiles token="{0}" fixed="true"><tt:Name>{0}</tt:Name><tt:VideoSourceConfiguration token="v"><tt:Name>v'
           '</tt:Name><tt:SourceToken>src</tt:SourceToken></tt:VideoSourceConfiguration>{1}</trt:Profiles>')
MOVES = '<tt:PTZConfiguration token="ptz"><tt:Name>PTZ</tt:Name><tt:NodeToken>node</tt:NodeToken></tt:PTZConfiguration>'


class Cam:
    """The camera: its zoom moves with the time it is told to, and it notes the orders."""
    def __init__(self, turns=True, zooms=True, absolute=True, home=True, keeps=8, where=True, focus=True, may=True,
                 deaf=0, profiles=("main", "sub"), movable=("main", "sub"), motor=True):
        self.__dict__.update(turns=turns, zooms=zooms, absolute=absolute, home=home, keeps=keeps, where=where, focus=focus,
                             may=may, deaf=deaf, profiles=profiles, movable=movable, motor=motor)
        self.zoom, self.speed, self.since, self.orders = 0.0, 0.0, 0.0, []
        self.presets = {"1": "door", "PresetToken_007": ""}
        self.at = "0.25"                # its pan
        self.lost = {}                  # {order: how many of them get no answer}

    def place(self):
        if self.speed:
            self.zoom += self.speed * (time.monotonic() - self.since)
        self.since = time.monotonic()
        return max(0.0, min(1.0, self.zoom))

    def answer(self, h, body):
        name = re.search(r"<s:Body><(\w+)", body)[1]
        spaces = (("<tt:ContinuousPanTiltVelocitySpace/>" if self.turns else "") +
                  ("<tt:ContinuousZoomVelocitySpace/>" if self.zooms else "") +
                  ("<tt:AbsoluteZoomPositionSpace/>" if self.absolute else ""))
        asked = {
            "GetCapabilities": "".join(f"<tt:{s}><tt:XAddr>http://10.9.9.9/onvif/{s}</tt:XAddr></tt:{s}>" for s in
                                       ("Media", "Imaging") + (("PTZ",) if self.movable else ())),
            "GetProfiles": "".join(PROFILE.format(p, MOVES if p in self.movable else "") for p in self.profiles),
            "GetNodes": f'<tptz:PTZNode token="other"/><tptz:PTZNode token="node"><tt:SupportedPTZSpaces>{spaces}'
                        f"</tt:SupportedPTZSpaces><tt:MaximumNumberOfPresets>{self.keeps}</tt:MaximumNumberOfPresets>"
                        f"<tt:HomeSupported>{str(self.home).lower()}</tt:HomeSupported></tptz:PTZNode>",
            "GetMoveOptions": "<tt:Continuous><tt:Speed/></tt:Continuous>" if self.focus else "",
            "GetPresets": "".join(f'<tptz:Preset token="{t}"><tt:Name>{n}</tt:Name></tptz:Preset>'
                                  for t, n in self.presets.items()),
        }
        if name in asked:
            return self.ok(asked[name])
        token = (re.findall(r"<ProfileToken>([^<]*)", body) or [None])[0]
        if name == "GetStreamUri":
            return self.ok(f"<tt:Uri>rtsp://10.9.9.9:554/live_{token}/x?a=1&amp;b=2</tt:Uri>")
        if name == "GetStatus":
            z = self.place()
            return self.ok(f'<tt:Position><tt:PanTilt x="{self.at}" y="{'0' if self.at == '0' else '-1'}" space="s"/><tt:Zoom x="{z:.4f}"/></tt:Position>'
                           if self.where else "<tt:MoveStatus/>")
        if not self.may:
            return 400, {}, ('<s:Fault><s:Subcode><s:Value>ter:NotAuthorized</s:Value></s:Subcode><s:Text xml:lang="en">'
                             "This Account Has No Right</s:Text></s:Fault>")
        self.orders.append((name, token, body))
        if self.lost.get(name):
            self.lost[name] -= 1
            return 500, {}, ""
        if name == "ContinuousMove" and self.motor:
            self.place()
            self.speed = float((re.findall(r'<Zoom[^>]* x="([^"]*)"', body) or [0])[0])
        elif name == "Stop":
            self.place(); self.speed = 0.0
        elif name == "AbsoluteMove":
            if self.deaf:
                self.deaf -= 1
            else:
                self.zoom = float(re.search(r'<Zoom[^>]* x="([^"]*)"', body)[1])
        elif name == "SetPreset":
            return self.ok("<tptz:PresetToken>9</tptz:PresetToken>")
        return self.ok("")

    @staticmethod
    def ok(inside):
        return 200, {}, f'<?xml version="1.0"?><s:Envelope xmlns:s="x"><s:Body>{inside}</s:Body></s:Envelope>'

    def names(self):
        return [o[0] for o in self.orders]


@pytest.fixture
def cam(device, monkeypatch):                                               # noqa: F811
    def make(url="rtsp://viewer:pw@127.0.0.1:554/live_main", onvif_url="", **how):
        c = Cam(**how)
        d = device(c.answer)
        monkeypatch.setattr(auth, "ONVIF_PROBE_PORTS", [d.port])
        return ptz.Ptz(url, onvif_url.replace("PORT", str(d.port))), c
    return make


def test_the_login_is_the_url_s_or_the_onvif_line_s():
    a = onvif.address("rtsp://viewer:p%40w@10.0.0.5:554/live/main?x=1")
    assert a == ("10.0.0.5", None, "viewer", "p@w", None, "/live/main")
    assert onvif.address("rtsp://10.0.0.5/user=admin&password=pw&channel=1&stream=0")[2:4] == ("admin", "pw")
    assert onvif.address("hik://admin:pw@10.0.0.5")[:5] == ("10.0.0.5", None, "admin", "pw", None)
    assert onvif.address("onvif://u:pw@10.0.0.5:8899/1")[:5] == ("10.0.0.5", 8899, "u", "pw", 1)
    own = onvif.address("rtsp://viewer:pw@10.0.0.5/a", "onvif://boss:s%2Fx@10.0.0.6:81")
    assert own == ("10.0.0.6", 81, "boss", "s/x", None, "/a")
    assert onvif.address("rtsp://viewer:pw@10.0.0.5/a", "onvif://boss:x@10.0.0.6/2")[4] == 2
    for url, line in (("0", ""), ("video.mp4", ""), ("rtsp://u:p@h/a", "rtsp://u:p@h"), ("rtsp://u:p@h/a", "onvif://h")):
        with pytest.raises(ptz.PtzError) as e:
            onvif.address(url, line)
        assert "u:p" not in str(e.value)


def test_a_nudge_moves_and_always_stops(cam):
    p, c = cam()
    out, words = ptz.run(p, ["in", "0.2"])
    assert c.names() == ["ContinuousMove", "Stop"] and c.speed == 0
    assert out["moved"] is True and out["position"]["zoom"] > 0.05 and "stands at" in words
    name, token, body = c.orders[0]
    assert token == "main" and 'x="0.5"' in body and "PanTilt" not in body and re.search(r"<Timeout>PT[12]S<", body)
    c.orders.clear()
    ptz.run(p, ["left", "0.1"], speed=1)
    assert '<PanTilt xmlns="http://www.onvif.org/ver10/schema" x="-1" y="0"/>' in c.orders[0][2]


def test_a_stop_that_is_not_answered_is_asked_again(cam):
    p, c = cam()
    c.lost["Stop"] = 1
    ptz.run(p, ["in", "0.1"])
    assert c.names() == ["ContinuousMove", "Stop", "Stop"] and c.speed == 0
    c.orders.clear(); c.lost["ContinuousMove"] = 1          # it may move although its answer was lost
    with pytest.raises(ptz.PtzError):
        ptz.run(p, ["in", "0.1"])
    assert c.names() == ["ContinuousMove", "Stop"]


def test_a_camera_that_says_yes_and_does_not_move_is_told_as_that(cam):
    p, c = cam(motor=False)
    out, words = ptz.run(p, ["in", "0.1"])
    assert out["moved"] is False and "did not change" in words
    c.at = "0"                                              # an XM board turned, and told 0, 0, 0 before and after
    out, words = ptz.run(p, ["left", "0.1"])
    assert out["moved"] is None and "stays 0" in words
    p, c = cam(where=False)
    out, words = ptz.run(p, ["in", "0.1"])
    assert out == {"moved": None, "position": None} and "does not tell" in words


def test_a_place_of_the_lens_is_asked_again_while_the_camera_ignores_it(cam, monkeypatch):
    monkeypatch.setattr(ptz, "REPEAT_S", 0.2)
    p, c = cam(deaf=1)
    out, words = ptz.run(p, ["zoom", "0.5"])
    assert out == {"moved": True, "zoom": 0.5} and c.names() == ["AbsoluteMove"] * 2
    monkeypatch.setattr(ptz, "SETTLE_S", 0.7)
    c.deaf = 99
    assert ptz.run(p, ["zoom", "0"])[0] == {"moved": False, "zoom": 0.5}


def test_the_profile_is_the_one_whose_stream_the_url_has(cam):
    p, _ = cam(url="rtsp://v:pw@127.0.0.1/live_sub")
    assert p.connect().profile == "sub"
    p, _ = cam(url="rtsp://v:pw@127.0.0.1/live_main", movable=("sub",))
    assert p.connect().profile == "sub"                                 # one that can be moved goes first
    p, _ = cam(onvif_url="onvif://a:b@127.0.0.1:PORT/1")
    assert p.connect().profile == "sub"
    p, _ = cam(onvif_url="onvif://a:b@127.0.0.1:PORT/5")
    with pytest.raises(ptz.PtzError, match="2 ONVIF"):
        p.connect()


def test_a_user_who_may_not_is_told_of_the_onvif_line_once(cam):
    p, _ = cam(may=False)
    with pytest.raises(ptz.PtzError, match="onvif = onvif://") as e:
        ptz.run(p, ["in"])
    assert e.value.refused
    p, _ = cam(may=False, onvif_url="onvif://a:b@127.0.0.1:PORT")
    with pytest.raises(ptz.PtzError) as e:
        ptz.run(p, ["in"])
    assert e.value.refused and "cameras.ini" not in str(e.value)


def test_what_a_camera_cannot_is_said_before_anything_is_sent(cam):
    p, c = cam(turns=False, absolute=False, home=False, focus=False)
    for order, why in ((["left"], "not turn"), (["zoom", "1"], "takes no place"), (["home"], "use a preset"), (["far"], "focus")):
        with pytest.raises(ptz.PtzError, match=why):
            ptz.run(p, order)
    p2, c2 = cam(movable=(), focus=False)
    assert "cannot be moved" in ptz.run(p2, [])[1]
    with pytest.raises(ptz.PtzError, match="cannot be moved"):
        ptz.run(p2, ["left"])
    for order in (["left", "0"], ["left", "x"], ["left", "1", "2"], ["zoom"], ["zoom", "2"], ["preset"], ["fly"], ["stop", "1"]):
        with pytest.raises(ValueError):
            ptz.run(p, order)
    assert c.names() == c2.names() == []


def test_presets_by_name_token_and_number(cam):
    p, c = cam()
    for name, token in (("door", "1"), ("DOOR", "1"), ("1", "1"), ("7", "PresetToken_007")):
        assert ptz.run(p, ["preset", name])[0] == {"preset": token}
    with pytest.raises(ptz.PtzError, match="no preset"):
        ptz.run(p, ["preset", "70"])
    c.orders.clear()
    assert ptz.run(p, ["save", "a<b"])[0] == {"preset": "9", "overwritten": False}
    assert "<PresetName>a&lt;b</PresetName>" in c.orders[0][2]
    assert ptz.run(p, ["save", "door"])[0] == {"preset": "1", "overwritten": True}
    assert "<PresetToken>1</PresetToken>" in c.orders[1][2]
    p, c = cam(keeps=255)
    c.presets = {str(n): str(n) for n in range(127)}        # an XM board: a new name is answered with yes and is no place
    with pytest.raises(ptz.PtzError, match="numbers"):
        ptz.run(p, ["save", "gate"])
    assert c.names() == [] and ptz.run(p, ["save", "48"])[0] == {"preset": "48", "overwritten": True}


def test_the_command_and_its_replies(home, cam, capsys):                     # noqa: F811
    _, c = cam()
    port = auth.ONVIF_PROBE_PORTS[0]
    ini = home / "cameras.ini"
    ini.write_text(f"[yard]\nurl = rtsp://viewer:S3cret@127.0.0.1/live_main\nonvif = onvif://boss:T0psecret@127.0.0.1:{port}\n")
    assert run(home, "ptz", "yard", "in", "0.1", "--speed", "1", "--json") == 0
    out, err = capsys.readouterr()
    said = json.loads(out)
    assert said["ok"] and said["camera"] == "yard" and said["moved"] and "<Username>boss<" in c_requests(c)
    assert run(home, "ptz", "yard") == 0
    assert "yard: says it can turn, zoom, focus, go home; stands at pan 0.25" in capsys.readouterr().out
    for bad, error in ((["yard", "fly"], "bad_request"), (["gone"], "unknown_camera"), (["yard", "--spede", "1"], "bad_request"),
                       (["yard", "in", "--speed", "7"], "bad_request"), (["yard", "preset", "99"], "ptz_failed")):
        assert run(home, "ptz", *bad, "--json") == 1
        assert json.loads(capsys.readouterr().out)["error"] == error
    c.may = False
    assert run(home, "ptz", "yard", "in") == 1
    out, err = capsys.readouterr()
    assert "does not let this user" in err and "secret" not in (out + err).lower()
    run(home, "list")
    assert "T0psecret" not in capsys.readouterr().out
    assert cams.onvif_of(str(ini), "yard").endswith(f"127.0.0.1:{port}") and cams.onvif_of(str(home / "none.ini"), "yard") is None


def c_requests(c):
    return " ".join(o[2] if len(o) > 2 else "" for o in c.orders) or ""


def test_a_window_s_keys(cam, monkeypatch):
    """hold and let go, a tap, two directions of which one ends, and the end of the mode while a key is down."""
    p, c = cam()
    said, over = [], []
    s = ptz.Steering("rtsp://v:pw@127.0.0.1/live_main", None, said.append, over.append)

    def wait(n):
        end = time.time() + 5
        while len(c.orders) < n and time.time() < end:
            time.sleep(0.01)
        return c.names()
    s.order("hold", (0, 0, 1), 0); s.order("hold", (0, 0, 0), 0)
    assert wait(2) == ["ContinuousMove", "Stop"]
    assert "arrows" in said[0] and "presets" in said[0]
    s.order("hold", (1, 1, 0), 0)
    wait(3)
    s.order("hold", (1, 0, 0), 0)                       # up is let go: a stop between, for ONVIF leaves it going
    assert wait(5)[2:] == ["ContinuousMove", "Stop", "ContinuousMove"]
    s.order("hold", (1, 0, 0), -1)
    wait(7)
    s.end(wait_s=5)
    assert c.names()[-2:] == ["Stop", "Stop"] and over == [s]                # what still moves and the focus
    assert not s.thread.is_alive()


def test_a_window_s_key_held_long_is_told_again(cam, monkeypatch):
    monkeypatch.setattr(ptz, "RENEW_S", 0.1)
    p, c = cam()
    s = ptz.Steering("rtsp://v:pw@127.0.0.1/live_main", None, lambda t: None, lambda s: None)
    s.order("hold", (0, 0, 1), 0)
    end = time.time() + 5
    while len(c.orders) < 3 and time.time() < end:
        time.sleep(0.01)
    s.end(wait_s=5)
    assert c.names()[:3] == ["ContinuousMove"] * 3 and c.names()[-1] == "Stop" and c.speed == 0


def test_a_window_s_mode_ends_by_itself_where_the_camera_cannot_or_refuses(cam):
    for how in ({"movable": (), "focus": False}, {"may": False}):
        cam(**how)
        said, over = [], []
        s = ptz.Steering("rtsp://v:pw@127.0.0.1/live_main", None, said.append, over.append)
        s.order("hold", (0, 0, 1), 0)
        s.thread.join(5)
        assert over == [s] and said[-1].startswith("PTZ: the camera ")


def test_ports_that_keep_silent_do_not_hold_up_the_one_that_answers(device, monkeypatch):       # noqa: F811
    c = Cam()
    slow = device(lambda h, b: (time.sleep(3), (404, {}, ""))[1])
    page = device(lambda h, b: (200, {}, "<html>the camera's web page</html>"))
    d = device(lambda h, b: (time.sleep(0.2), c.answer(h, b))[1])
    monkeypatch.setattr(auth, "ONVIF_PROBE_PORTS", [slow.port, page.port, d.port])
    p = ptz.Ptz("rtsp://v:pw@127.0.0.1/live_main")
    t = time.time()
    assert p.connect().port == d.port and time.time() - t < 2.5


def test_no_question_goes_on_a_connection_that_had_an_answer():
    """A camera that closes its connection after an answer and does not say so: the next question on it is lost."""
    s = socket.create_server(("127.0.0.1", 0))
    s.settimeout(5)
    kept = []

    def serve():
        for _ in range(3):
            c, _ = s.accept()
            kept.append(c)
            c.recv(65536)
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n<ok/>")
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    d = onvif.Device("", f"onvif://a:b@127.0.0.1:{s.getsockname()[1]}")
    try:
        assert [d.ask("device", onvif.NS_DEVICE, "GetScopes") for _ in range(3)] == ["<ok/>"] * 3
    finally:
        s.close()
        for c in kept:
            c.close()
