"""sara.camevents - what the camera itself detects (--camera-events): a person, a vehicle, an animal, a crossed line.

The camera is asked over ONVIF (a pull-point subscription: it answers when something changed, or after PULL_S), and each
thing that appears becomes a note by `camera` in the camera's event files, as `sara note` writes them: `sara events`
gives it beside Sara's own records, `--wait` and `--follow` wake for it.  Sara stores the camera's word and does not judge
it.  The camera's own motion is left out: Sara has a rule of its own for motion (activity.py), and some boards tell of
theirs every second whether anything moves or not.
"""
import json
import logging
import re
import threading
import time

from . import activity
from .onvif import NS_EVENTS, Device, OnvifError, attr, blocks, first

NS_WSN = "http://docs.oasis-open.org/wsn/b-2"
MANAGER = "http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager"
BY = "camera"
# the last word of a topic -> the note's kind.  The first six are Reolink's names (RuleEngine/MyRuleDetector/...), which
# other makers' cameras send too; the last three are ONVIF's own
KINDS = {"PeopleDetect": "person", "VehicleDetect": "vehicle", "DogCatDetect": "animal", "FaceDetect": "face",
         "Package": "package", "Visitor": "visitor", "Crossed": "line", "ObjectsInside": "zone", "Tamper": "tamper"}
PULL_S = 20                 # the camera holds its answer this long while nothing changes ...
LATE_S = 5.0                # ... or this much longer (a camera that was asked for 20 s and took 25)
LEASE_S = 120               # a subscription ends by itself after this, unless it is renewed ...
RENEW_S = 50                # ... which it is after this
LEARN_S = 20.0              # a camera whose list names none of KINDS is listened to this long: a Reolink lists its motion alone
                            # and begins every subscription with the state of its people, vehicles and animals
PACE_S = 0.5                # between two questions: some boards always have something to say
SAME_S = 30.0               # what is there again after a shorter absence is the same appearance
AGAIN_S = (5.0, 15.0, 60.0)     # after a failure; the last for all that follow
REFUSED_S = 600.0           # after a refused login (cameras lock an account that is tried too often)


def messages(xml):
    """[(topic, {source items}, {data items})] of a PullMessages answer."""
    out = []
    for _, one in blocks(xml, "NotificationMessage"):
        items = [{attr(a, "Name"): attr(a, "Value") for _, part in blocks(one, name)
                  for a in re.findall(r"<(?:[\w-]+:)?SimpleItem\b([^>]*)>", part)} for name in ("Source", "Data")]
        out.append((first(one, "Topic") or "", *items))
    return out


def state_of(data):
    """True or False where the message says a state, None where it only says that something happened."""
    words = [str(v).strip().lower() for v in data.values()]
    return True if "true" in words else False if "false" in words else None


class CameraEvents(threading.Thread):
    def __init__(self, url, onvif_line, folder, clock=time.time):
        """onvif_line(): the camera's `onvif` line in cameras.ini as it is now, or None."""
        super().__init__(name="camera-events", daemon=True)
        self.url, self.onvif_line, self.folder, self.clock = url, onvif_line, folder, clock
        self.over = threading.Event()
        self.trouble = None         # why nothing is heard, for `sara status`
        self.there = {}             # (topic, its source) -> whether the camera says it is there now
        self.tells = False          # it said something of KINDS, be it that nothing is there
        self.seen = {}              # kind -> when it was last there

    def stop(self):
        self.over.set()             # (a question on its way ends with the process; the subscription after LEASE_S)

    def trouble_note(self):
        return f"--camera-events: {self.trouble}" if self.trouble else None

    # -------------------------------------------------------------- listening
    def run(self):
        failed = 0
        while not self.over.is_set():
            began = time.monotonic()
            try:
                if not self._listen(Device(self.url, self.onvif_line())):
                    return
                failed, wait = 0, PACE_S
            except OnvifError as e:
                failed = 0 if time.monotonic() - began > LEASE_S else failed + 1
                if failed > 1 or e.refused:             # (once: a camera that restarts, a lost packet)
                    self._say(str(e))
                wait = REFUSED_S if e.refused else AGAIN_S[min(failed, len(AGAIN_S) - 1)]
            except Exception as e:                      # a listener's fault never reaches the camera's picture
                logging.warning(f"[Events] the camera's own events: {type(e).__name__}: {e}", exc_info=True)
                self.trouble, wait = f"{type(e).__name__}", REFUSED_S
            self.over.wait(wait)

    def _say(self, why):
        if why != self.trouble:
            logging.warning(f"[Events] nothing is heard of what the camera itself detects: {why}")
        self.trouble = why

    def _listen(self, device):
        """Subscribe, and note what comes until something fails (OnvifError).  False: there is nothing to hear;
        True: the camera ends subscriptions and does not renew them, so another one is needed."""
        device.services()
        if "events" not in device.at:
            self._say("the camera's ONVIF has no event service")
            return False
        try:
            told = device.ask("events", NS_EVENTS, "GetEventProperties")
        except OnvifError as e:
            if e.refused:
                raise
            told = ""
        self.tells = self.tells or any(re.search(rf"<(?:[\w-]+:)?{word}[\s/>]", told) for word in KINDS)
        answer = device.ask("events", NS_EVENTS, "CreatePullPointSubscription",
                            f"<InitialTerminationTime>PT{LEASE_S}S</InitialTerminationTime>", to=device.at["events"],
                            action=f"{NS_EVENTS}/EventPortType/CreatePullPointSubscriptionRequest")
        to = next((device.here(first(inside, "Address")) for _, inside in blocks(answer, "SubscriptionReference")), None)
        if to is None:
            raise OnvifError("the camera's answer to a subscription names no address")
        began, renewed, missed = time.monotonic(), time.monotonic(), False
        while not self.over.is_set():
            if not self.tells and time.monotonic() - began > LEARN_S:
                self._say("the camera's ONVIF tells of no person, vehicle, animal, line, zone or tampering")
                return False
            asked = time.monotonic()
            hold = PULL_S if self.tells else 5
            try:
                answer = device.ask("events", NS_EVENTS, "PullMessages", f"<Timeout>PT{hold}S</Timeout><MessageLimit>50"
                                    "</MessageLimit>", to=to, more_s=hold + LATE_S,
                                    action=f"{NS_EVENTS}/PullPointSubscription/PullMessagesRequest")
            except OnvifError as e:
                if e.refused or missed:
                    raise
                logging.debug(f"[Events] asked again: {e}")     # (a connection the camera dropped: the subscription is
                missed = True                                   # there still, and what happened meanwhile waits in it)
                self.over.wait(PACE_S)
                continue
            missed = False
            if self.trouble:
                logging.info("[Events] the camera's own events are heard again")
                self.trouble = None
            for topic, source, data in messages(answer):
                self.heard(topic, source, data)
            if time.monotonic() - renewed > RENEW_S:
                try:
                    device.ask("events", NS_WSN, "Renew", f"<TerminationTime>PT{LEASE_S}S</TerminationTime>", to=to,
                               action=f"{MANAGER}/RenewRequest")
                except OnvifError as e:
                    logging.debug(f"[Events] not renewed: {e}")
                    return True
                renewed = time.monotonic()
            self.over.wait(max(0.0, PACE_S - (time.monotonic() - asked)))
        return False

    # -------------------------------------------------------------- noting
    def heard(self, topic, source, data):
        """One message.  A note when its thing appears; none while it stays, when it goes, or when it is back at once."""
        kind = KINDS.get(re.split(r"[/:]", topic)[-1])
        if kind is None:
            return
        self.tells = True
        now, state, key = self.clock(), state_of(data), (topic, tuple(sorted(source.items())))
        was, self.there[key] = self.there.get(key, False), bool(state)
        if state is False and not was:
            return
        last, self.seen[kind] = self.seen.get(kind), now
        if state is False or was or (last is not None and now - last < SAME_S):
            return
        more = {"topic": topic[:200]}
        if source.get("Rule"):
            more["rule"] = source["Rule"][:200]
        rec, why = activity.make_note(kind, BY, now, now, now, data=json.dumps(more))
        if rec is not None:
            why = activity.write_note(self.folder, rec)
        if why:
            logging.warning(f"[Events] a {kind} the camera saw was not noted: {why}")
