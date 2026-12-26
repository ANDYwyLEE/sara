"""sara.camevents against a made-up camera that answers as the ones listened to on 2026-12-26 did (a Reolink, a camera with
two lenses, an XM board): what becomes a note, what does not, and what happens when the camera goes or refuses."""
import re
import threading
import time

import pytest

from sara import activity
from sara import auth
from sara import camevents
from sara import cams
from test_auth_resolve import device                                       # noqa: F401  (a fixture)

MINE = "tns1:RuleEngine/MyRuleDetector/"


def message(topic, op="Changed", source=None, **data):
    items = lambda d: "".join(f'<tt:SimpleItem Name="{k}" Value="{v}"/>' for k, v in d.items())
    return (f'<wsnt:NotificationMessage><wsnt:Topic Dialect="d">{topic}</wsnt:Topic><wsnt:Message><tt:Message UtcTime="'
            f'2026-12-26T19:00:00Z" PropertyOperation="{op}"><tt:Source>{items(source or {"Source": "000"})}</tt:Source>'
            f"<tt:Data>{items(data)}</tt:Data></tt:Message></wsnt:Message></wsnt:NotificationMessage>")


class Cam:
    """Answers a PullMessages with the next batch of `say`, or after a moment with nothing."""
    def __init__(self, topics="<tns1:MyRuleDetector><PeopleDetect wstop:topic=\"true\"/></tns1:MyRuleDetector>", events=True):
        self.topics, self.events, self.say, self.asked, self.fail, self.refuse = topics, events, [], [], 0, False
        self.lock, self.renews = threading.Lock(), True

    def answer(self, h, body):
        name = re.search(r"<s:Body><(\w+)", body)[1]
        with self.lock:
            self.asked.append((name, h.path, body))
            batch = self.say.pop(0) if name == "PullMessages" and self.say and not self.fail else ""
        ok = lambda x: (200, {}, f'<s:Envelope xmlns:s="x"><s:Body>{x}</s:Body></s:Envelope>')
        if self.refuse and name != "GetCapabilities":
            return 401, {}, ""
        if name == "GetCapabilities":
            return ok("<tt:Media><tt:XAddr>http://10.9.9.9/onvif/media</tt:XAddr></tt:Media>" + (
                "<tt:Events><tt:XAddr>http://10.9.9.9/onvif/event</tt:XAddr></tt:Events>" if self.events else ""))
        if name == "GetEventProperties":
            return ok(f"<wstop:TopicSet>{self.topics}</wstop:TopicSet>")
        if name == "CreatePullPointSubscription":
            return ok("<tev:SubscriptionReference><wsa:Address>http://10.9.9.9:81/onvif/pull?idx=7&amp;a=1</wsa:Address>"
                      "</tev:SubscriptionReference>")
        if name == "Renew" and not self.renews:
            return 500, {}, ok("<s:Fault><s:Reason><s:Text>Action failed</s:Text></s:Reason></s:Fault>")[2]
        if name == "PullMessages":
            if self.fail:
                self.fail -= 1
                return 500, {}, ""
            if not batch:
                time.sleep(0.05)
        return ok(batch)

    def names(self):
        with self.lock:
            return [a[0] for a in self.asked]


@pytest.fixture
def listen(device, monkeypatch, tmp_path):                                  # noqa: F811
    monkeypatch.setattr(camevents, "PACE_S", 0.01)
    monkeypatch.setattr(camevents, "AGAIN_S", (0.05,))
    made = []

    def start(cam, **how):
        d = device(cam.answer)
        monkeypatch.setattr(auth, "ONVIF_PROBE_PORTS", [d.port])
        e = camevents.CameraEvents("rtsp://viewer:pw@127.0.0.1/live", lambda: None, str(tmp_path / "ev"), **how)
        made.append(e)
        e.start()
        return e
    yield start
    for e in made:
        e.stop()
        e.join(5)


def notes(tmp_path):
    return [r for r in activity.read_events(str(tmp_path / "ev")) if "by" in r] if (tmp_path / "ev").exists() else []


def until(what, s=5):
    end = time.time() + s
    while time.time() < end:
        if what():
            return True
        time.sleep(0.02)
    return False


def test_a_person_the_camera_saw_is_a_note(listen, tmp_path):
    cam = Cam()
    cam.say = [message(MINE + "PeopleDetect", "Initialized", State="false") +
               message("tns1:RuleEngine/CellMotionDetector/Motion", "Initialized", IsMotion="true"),
               message(MINE + "PeopleDetect", source={"Source": "000", "Rule": "a &amp; b"}, State="true")]
    e = listen(cam)
    assert until(lambda: notes(tmp_path))
    time.sleep(0.1)
    (n,) = notes(tmp_path)
    assert (n["kind"], n["by"], n["text"], n["region"]) == ("person", "camera", None, None)
    assert n["data"] == {"topic": MINE + "PeopleDetect", "rule": "a & b"} and abs(n["t"] - time.time()) < 5
    assert e.trouble_note() is None
    pull = next(a for a in cam.asked if a[0] == "PullMessages")
    assert pull[1] == "/onvif/pull?idx=7&a=1" and "PullMessagesRequest</a:Action>" in pull[2]       # (the host that answers)


def heard(tmp_path, *said):
    """The kinds noted of (seconds, topic, data) messages."""
    now = [time.time() - 1000]
    e = camevents.CameraEvents("rtsp://h/", lambda: None, str(tmp_path / "ev"), clock=lambda: now[0])
    t0 = now[0]
    for s, topic, data, *source in said:
        now[0] = t0 + s
        e.heard(topic, source[0] if source else {}, data)
    return [(round(n["t"] - t0), n["kind"]) for n in notes(tmp_path)]


def test_one_note_for_one_appearance(tmp_path):
    P, V = MINE + "PeopleDetect", MINE + "VehicleDetect"
    on, off = {"State": "true"}, {"State": "false"}
    assert heard(tmp_path, (0, P, off), (1, P, on), (2, P, on), (3, V, on), (10, P, off), (20, P, on), (100, P, off),
                 (110, P, on), (111, P, off), (150, P, on)) == [(1, "person"), (3, "vehicle"), (150, "person")]


def test_the_words_of_onvif_itself_and_what_is_left_out(tmp_path):
    line, field = "tns1:RuleEngine/LineDetector/Crossed", "tns1:RuleEngine/FieldDetector/ObjectsInside"
    assert heard(tmp_path, (0, line, {"ObjectId": "5"}), (3, line, {"ObjectId": "6"}), (40, line, {"ObjectId": "7"}),
                 (41, field, {"IsInside": "true"}), (42, "tns1:RuleEngine/TamperDetector/Tamper", {"IsTamper": "true"}),
                 (43, "tns1:RuleEngine/CellMotionDetector/Motion", {"IsMotion": "true"}),
                 (44, "tns1:VideoSource/MotionAlarm", {"State": "true"}), (45, "tns1:Monitoring/ProcessorUsage", {"Value": "9"}),
                 ) == [(0, "line"), (40, "line"), (41, "zone"), (42, "tamper")]


def test_what_is_there_still_after_a_lost_subscription_is_not_noted_again(listen, tmp_path, monkeypatch):
    monkeypatch.setattr(camevents, "SAME_S", 0.0)
    cam = Cam()
    there = message(MINE + "PeopleDetect", "Initialized", State="true")
    cam.say = [there]
    e = listen(cam)
    assert until(lambda: notes(tmp_path))
    cam.say = [there]
    cam.fail = 2                                                            # (one is asked again on the same subscription)
    assert until(lambda: cam.names().count("CreatePullPointSubscription") == 2 and not cam.say)
    time.sleep(0.1)
    assert len(notes(tmp_path)) == 1
    assert until(lambda: e.trouble_note() is None)
    cam.fail = 10 ** 6
    assert until(lambda: "HTTP 500" in (e.trouble_note() or ""))


def test_one_lost_answer_does_not_end_the_subscription(listen, tmp_path):
    cam = Cam()
    e = listen(cam)
    assert until(lambda: "PullMessages" in cam.names())
    cam.fail = 1
    cam.say = [message(MINE + "VehicleDetect", State="true")]
    assert until(lambda: notes(tmp_path)) and cam.names().count("CreatePullPointSubscription") == 1
    assert cam.fail == 0 and e.trouble_note() is None


def test_a_subscription_is_renewed(listen, monkeypatch):
    monkeypatch.setattr(camevents, "RENEW_S", 0.1)
    cam = Cam()
    listen(cam)
    assert until(lambda: cam.names().count("Renew") >= 2) and cam.names().count("CreatePullPointSubscription") == 1
    asked = [body for name, _, body in cam.asked if name == "Renew"]        # (two cameras renew nothing without these)
    numbers = {re.search(r">urn:uuid:([\w-]{36})</a:MessageID>", body)[1] for body in asked}
    assert len(numbers) == len(asked) and all("/anonymous</a:Address></a:ReplyTo>" in body for body in asked)


def test_a_camera_that_renews_nothing_is_subscribed_to_again_at_once(listen, monkeypatch, tmp_path):
    monkeypatch.setattr(camevents, "RENEW_S", 0.1)
    monkeypatch.setattr(camevents, "AGAIN_S", (60.0,))
    cam = Cam()
    cam.renews = False
    e = listen(cam)
    assert until(lambda: cam.names().count("CreatePullPointSubscription") >= 3) and e.trouble_note() is None
    cam.say = [message(MINE + "PeopleDetect", State="true")]
    assert until(lambda: notes(tmp_path))


MOTION = "<tns1:CellMotionDetector><Motion/></tns1:CellMotionDetector>"


def test_a_camera_with_nothing_to_tell_is_left_alone_and_said(listen, monkeypatch):
    monkeypatch.setattr(camevents, "LEARN_S", 0.3)
    for cam in (Cam(topics=MOTION), Cam(events=False)):
        cam.say = [message("tns1:RuleEngine/CellMotionDetector/Motion", IsMotion="false")] * 99
        e = listen(cam)
        e.join(5)
        assert not e.is_alive() and e.trouble_note().startswith("--camera-events: the camera's ONVIF")


def test_a_camera_whose_list_leaves_out_what_it_tells_is_heard(listen, monkeypatch, tmp_path):
    """The Reolink: motion alone in the list, and the state of people, vehicles and animals first of all."""
    monkeypatch.setattr(camevents, "LEARN_S", 0.3)
    cam = Cam(topics=MOTION)
    cam.say = [message(MINE + "PeopleDetect", "Initialized", State="false")]
    e = listen(cam)
    time.sleep(0.6)
    cam.say = [message(MINE + "PeopleDetect", State="true")]
    assert until(lambda: notes(tmp_path)) and e.is_alive() and e.trouble_note() is None


def test_a_refused_login_is_not_tried_again_soon(listen):
    cam = Cam()
    cam.refuse = True
    e = listen(cam)
    assert until(lambda: e.trouble_note())
    n = len(cam.names())
    time.sleep(0.4)
    assert "onvif = onvif://" in e.trouble_note() and len(cam.names()) == n == 2


def test_the_option_makes_the_event_files(tmp_path, monkeypatch):
    monkeypatch.setattr(cams, "DATA", str(tmp_path))
    cam = cams.Camera("gate", {"url": "rtsp://h/a", "opts": "--camera-events"})
    assert cams.note_folder(cam, {}) and cams.note_folder(cams.Camera("gate", {"url": "rtsp://h/a"}), {}) is None
