"""The contract of the commands a program or an AI agent uses: `sara cameras`, `sara events`, `sara samples`,
`sara look`, `sara clip`, `sara stream`, `sara note` and `sara keep`.  One table, and everything that reads it is made from it: the
launcher's parsing of these commands (and the HTTP server's reading of a query: the same function), `sara api` (the manual,
docs/agents.md), `sara api COMMAND` and `sara COMMAND --help`, `sara api --json` (the table itself) and
`sara api --openapi`.  Nothing about these commands is written a second time by hand: a new option, reply
field or error goes into this table, and the tests find one that does not.

Plain data and small helpers: no Qt, no PyAV (the launcher answers these commands in tens of milliseconds)."""
import json
import math
import re
import time

API = 1                         # the contract's version: additions keep it, a change that breaks a caller raises it
HTTP = True                     # `sara serve` answers these commands over HTTP (serve.py): the manual has its part
HTTP_PREFIX = "/v1"
HTTP_PORT = 8600                # sara serve's port unless --port says otherwise
HTTP_AT_ONCE = 32               # requests sara serve answers at a time (a long poll counts); one more is told `busy`
HTTP_FILES = HTTP_PREFIX + "/files/"    # + a name a reply's `url` gave: the JPEG or MP4 itself
MCP_PATH = "/mcp"               # `sara serve`'s MCP endpoint (mcp.py); `sara mcp` is the same on stdio
MCP_WAIT_S = 60                 # `events --wait` as a tool waits this long at most: a tool call has a time limit
MCP_WIDTH = 960                 # `look` as a tool: the JPEG's width unless asked (a model reads every pixel)
MCP_IMAGE_BYTES = 1_000_000     # a JPEG larger than this is not sent as an image block (the reply says so)


# ---------------------------------------------------------------------- moments

def stamp(t):
    """2026-12-12 02:13:20.4: a moment on this computer's clock, to the tenth of a second (rounded down)."""
    whole = math.floor(float(t) * 10) / 10
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(whole)) + f".{int(round(whole * 10)) % 10}"


def moment(t):
    """A moment in a reply: {"t": seconds since 1970, "time": its local text}; None stays None."""
    if t is None:
        return None
    # rounded up to the millisecond: given back as a WHEN it is never before the moment (`look --at` would show
    # the picture before), and `time` is the text of that same number
    t = math.ceil(float(t) * 1000 - 0.001) / 1000
    return {"t": t, "time": stamp(t)}


# ---------------------------------------------------------------------- the table's pieces

class Values(dict):
    """A request's values by name, and `given`: the names the caller gave (the others are defaults)."""
    given = frozenset()


class P:
    """A parameter: the same name on the command line (--name) and in a query (name=)."""
    def __init__(self, name, type, meaning, default=None, low=None, high=None, choices=None, cli=None,
                 http=True, required=False, many=False, suffixes=None, mcp=True, word=None, local=False):
        self.name, self.type, self.meaning, self.default = name, type, meaning, default
        # True: of the command line alone, and left out of all the doors serve (their manual, table, OpenAPI
        # document and tools), which stay as they were before it came (`look --together`)
        self.local = local
        self.word = word    # the value's word in the synopsis (`--gap PX`) where the type's own does not fit
        self.low, self.high, self.choices, self.required, self.many = low, high, choices, required, many
        self.cli = cli or (None if type == "camera" else f"--{name}")
        self.http, self.suffixes = http, suffixes
        self.mcp = mcp      # False: the command's MCP tool leaves it out; {name: value}: how the tool takes it

    def but(self, **kw):
        p = P(self.name, self.type, self.meaning)
        p.__dict__.update(self.__dict__)
        p.__dict__.update(kw)
        return p

    def range_text(self):
        if self.type == "camera":
            return "ids" if self.many else "one id"
        if self.choices:
            return (" or " if self.type == "choice" else ",").join(self.choices)
        if self.low is not None:
            return f"{self.low:g} to {self.high:g}"
        if self.type == "kinds":
            return ",".join(self.choices) + ", or a note's kind" if self.many else "a word: a-z, 0-9, _"
        if self.type == "text":
            return f"text, {self.high:g} characters at most"
        return {"when": "WHEN", "region": "rx,ry,rw,rh", "flag": "", "json": "a JSON object",
                "path": "file" if self.name == "o" else "folder", "cells": "CxR: columns x rows, 1 to 100 each",
                "geometry": "x,y,w,h", "screen": "a number from 1, a name, or primary"}.get(self.type, "")

    def as_dict(self):
        d = {"name": self.name, "cli": self.cli, "type": self.type, "meaning": self.meaning, "http": self.http}
        for k in ("default", "low", "high", "choices", "suffixes"):
            if getattr(self, k) is not None:
                d[k] = getattr(self, k)
        if self.required:
            d["required"] = True
        if self.type in ("camera", "kinds"):
            d["many"] = self.many
        if self.mcp is not True:
            d["mcp"] = self.mcp
        if self.local:
            d["local"] = True
        return d


class F:
    """A field of a reply.  `type`: string, number, integer, boolean, moment, held, or "list of X";
    `when`: where it is not in every reply of its kind; `null`: where it can be null; `varies`: a number that is
    different every time for the same request (the time it took; the size of what an encoder made); `door`:
    "http" for a field that is in the replies over HTTP alone, "cli" for one of the command line alone."""
    def __init__(self, name, type, meaning, when=None, null=False, varies=False, kinds=None, optional=False,
                 door=None):
        self.name, self.type, self.meaning, self.when = name, type, meaning, when
        self.null, self.varies, self.kinds, self.optional, self.door = null, varies, kinds, optional, door

    def as_dict(self):
        d = {"name": self.name, "type": self.type, "meaning": self.meaning}
        for k in ("when", "kinds", "door"):
            if getattr(self, k):
                d[k] = getattr(self, k)
        if self.null:
            d["null"] = True
        if self.varies:
            d["varies"] = True
        if self.optional:
            d["optional"] = True
        return d


# ---------------------------------------------------------------------- the vocabulary

VOCABULARY = [
    ("camera, ID", "The id of a camera: the name of its section in Sara's cameras.ini, as `sara cameras` lists "
                   "them. Ids are plain words beside the options (`sara look gate --json`, never `--camera`); a "
                   "command that takes several (`[ID ...]`) means every camera when given none."),
    ("WHEN", "A moment in a request (`--at`, `--from`, `--to`): `now`; a time ago, `-10s`, `-5m`, `-2h`, `-3d` (a day is 24 hours); a time "
             "of day on this computer's clock, `14:03` or `14:03:20.5` (the last time the clock showed it: today, "
             "or yesterday when today's is still to come); a day and a time, `\"2026-12-12 02:13:20\"`; seconds "
             "since 1970, `1797038000.5`. Quote a WHEN that has a space."),
    ("moment", "A moment in a reply: `{\"t\": seconds since 1970, \"time\": \"YYYY-MM-DD HH:MM:SS.d\"}`, `time` on "
               "this computer's clock, its tenths cut, not rounded. `t` can be given back as a WHEN, unchanged."),
    ("from, to", "A stretch of time: two WHENs in a request, two moments in a reply. `--to` left out means now."),
    ("time of a picture", "When its packet arrived at this computer, not the camera's own clock (cameras' clocks "
                          "step and start again)."),
    ("picture, key picture", "A picture is one frame of the video. A key picture can be decoded by itself; cameras "
                             "send one every 1 to 4 s. The pictures between hold only what changed since the one "
                             "before, so their size in bytes measures movement."),
    ("memory, held", "The packets a running camera keeps in memory, as they came: as far back as its `--recent` "
                     "option says, else since its last key picture. `held` says what it holds: `{\"from\": moment, "
                     "\"to\": moment, \"seconds\", \"bytes\"}`."),
    ("recordings, recorded", "The video files a camera that records writes to disk (its owner's option), days or "
                             "weeks of it. `look` and `clip` take a moment from memory where memory holds it, else "
                             "from the recordings, also while the camera does not run; `source` in their reply says "
                             "which. `recorded` says what the recordings hold: `{\"from\": moment, \"to\": moment, "
                             "\"seconds\", \"bytes\", \"files\"}`, with gaps where the camera did not record."),
    ("region", "A place in the picture as `rx,ry,rw,rh`: its left edge, top edge, width and height, each a "
               "fraction of the picture from 0 to 1 (`0.5,0.5,0.5,0.5` is the lower right quarter). The same text "
               "wherever a place is said: `region` in a reply and in a note, the value of `look --zoom` (which "
               "shows only that region) and of `note --region`."),
    ("width, height", "Pixels."),
    ("units", "A name says its unit: `bytes`, `seconds`, `ms` (milliseconds), `_dbfs` (a sound level in decibels "
              "below full scale: 0 is the loudest, -100 silence), `_ratio` (times the baseline), `fps` (pictures "
              "a second). A count has none (`pictures`)."),
    ("event", "A record of what happened at a camera. Sara's own: `motion`, `sound` (each a `begin` and an "
              "`end` record), `lost` (the connection went) and `back` (it came back). A **note** is a record "
              "written in from outside with `sara note`: a detector's plate, an agent's finding; its kind is its "
              "writer's word (`plate`, `fox`), never one of Sara's, and `by` says who wrote it. Sara stores and "
              "serves notes and never reads their meaning."),
]


# ---------------------------------------------------------------------- errors and the envelope

ERRORS = {
    "unknown_camera": (2, 404, "No camera has this id in cameras.ini; the message lists the ids there are."),
    "bad_parameter": (2, 400, "An option or its value is not one this command takes: the message says which (for an "
                              "option it does not know, the ones it takes) and `hint` names the command's page."),
    "not_running": (1, 409, "The camera is not running (or runs a Sara that predates this command); only its "
                            "owner starts it. (`sara look ID`, a still of now, connects to such a camera instead; "
                            "over HTTP it answers this.)"),
    "not_held": (1, 404, "Neither the camera's memory nor its recordings hold that time; `held` and `recorded` say "
                         "what they hold, `hint` asks for the nearest moment one of them has."),
    "not_recorded": (1, 404, "What was asked for is written to disk only with the camera's `--events` option, and "
                             "this camera does not write it (or not for that time); a note goes into those files, "
                             "so it needs that option too."),
    "no_pictures": (1, 409, "The camera has no picture that can be made into one yet: none has come, no key "
                            "picture yet, or its video cannot be decoded here; the message says which."),
    "busy": (1, 429, "The camera is making a clip (one at a time per camera), gives 4 streams already, or took 10 "
                     f"notes in the last second; or over HTTP the server answers {HTTP_AT_ONCE} requests already (a "
                     "held `wait` or `follow` counts). Ask again soon."),
    "timeout": (1, 504, "The camera did not answer in time, or a camera `look` connected to sent no key picture in "
                        "time (or `--wait` ended without a new record)."),
    "failed": (1, 500, "Something went wrong inside Sara, or a camera `look` connects to cannot be reached or "
                       "refuses; the message says what, the camera's log says more."),
    "unauthorized": (2, 401, "Over HTTP: the request has no header `Authorization: Bearer TOKEN` with the server's "
                             "token."),
    "not_found": (2, 404, "The manual has no such page (the message lists its pages); over HTTP also: no such "
                          "path, or a file the server no longer keeps."),
    "forbidden": (2, 403, "Over HTTP: the server takes no notes (its owner allows them by starting it with "
                          "`sara serve --notes`), or the request would set a `keep` rule, which is set on the "
                          "computer itself."),
    "no_window": (1, None, "The camera runs without a window (headless, `sara record`, on standby): nothing to "
                           "place."),
    "no_display": (1, None, "No camera window is open and this shell cannot reach the display (ssh, a service); "
                            "`hint` names it (`DISPLAY=:0 sara screens`)."),
    "refused": (1, 409, "Sara will not delete this camera's files: its folder is shared with another camera's (the "
                        "same folder, or one inside the other), or is a folder such as the home folder; the message "
                        "says which. Its owner gives the camera a folder of its own in cameras.ini."),
}
HTTP_ONLY = ("unauthorized", "forbidden")     # codes of the server alone: a command line never gets them
HTTP_ERRORS = ("unauthorized", "not_found", "busy", "failed")   # any request over HTTP can get these

ENVELOPE = [
    F("ok", "boolean", "true: the reply holds what was asked for; false: it holds why not."),
    F("camera", "string", "The camera the reply is about; null where it is about none (a wrong option, or "
                          "`--wait` over several cameras).", null=True),
]
FAILURE = [
    F("error", "string", "One code of the list below."),
    F("message", "string", "What happened, in one sentence."),
    F("hint", "string", "The call that would work, where there is one.", null=True),
    F("held", "held", "What the camera's memory holds; there only where the camera keeps pictures.",
      optional=True),
    F("recorded", "recorded", "What the camera's recordings hold; there only where it has recordings.",
      optional=True),
]

# ---------------------------------------------------------------------- shared parameters and fields

ID_MANY = P("camera", "camera", "Camera ids; without one, every camera.", many=True)
ID_ONE = P("camera", "camera", "The camera's id.", required=True)
FROM = P("from", "when", "Where the stretch begins.")
TO = P("to", "when", "Where the stretch ends.", default="now")
JSON = P("json", "flag", "One JSON object a line, as the reply tables say; without it short lines for a person.",
         http=False, mcp=False)

OK, CAMERA = ENVELOPE
OWN_KINDS = ("motion", "sound", "lost", "back", "note")     # (activity.KINDS and the word for every note)

# ---------------------------------------------------------------------- Sara's motion rule (activity.py, keypictures.py)
# Its constants: the manual states them from here and the rule uses them from here, so the two never differ.  How
# each was chosen is said where it is used.  (value, the environment variable that overrides it, or None)
# By the sizes of the pictures, one signal a second:
MOTION_RATIO = 2.0              # SARA_MOTION_RATIO: a second is active above this many times the baseline ...
MOTION_FLOOR = 300              # SARA_MOTION_FLOOR: ... and this many bytes above it
MOTION_PICTURES = 5             # a second's mean is taken over this many pictures at least (seconds back are added)
MOTION_BASE_S = 90              # SARA_MOTION_BASE_S: the baseline is taken from the last this many still seconds:
MOTION_BASE_Q = 0.9             # SARA_MOTION_BASE_Q: ... their means sorted, the one this far up (0.5: the median)
MOTION_LEARN_S = 30             # still seconds it needs before the first event
MOTION_STEADY_S = 20            # this many seconds in a row, the last active, within MOTION_STEADY_BAND of each other ...
MOTION_STEADY_BAND = 1.5        # ... (the largest at most this many times the smallest) are a new level: learned
# By the key pictures, one signal a key picture:
PICTURE_SIZE = (64, 36)         # a key picture made this small, grey, and compared with the key picture before it
PICTURE_GRID = (16, 9)          # cells of 4 x 4 of those pixels; a cell changed ...
PICTURE_CELL_LEVEL = 6.0        # SARA_MOTION_CELL_LEVEL: ... where it differs by this much on average (of 255),
PICTURE_NOISE = 8.0             # ... by this many times the median cell (a noisy picture) ...
PICTURE_JUMP = 0.1              # ... and by this much of the change of the whole picture's mean level
PICTURE_CELLS_MIN = 1           # changed cells a key picture needs to be active ...
PICTURE_CELLS_WHOLE = 72        # ... and at most this many (half the picture): more is the light, not motion
# A cell's looks (keypictures.Looks), chosen on 27-minute captures of three cameras (December 2026, replayed with
# tools/picture_replay.py): a room's string of blinking lights, 28 events by the rule without looks, is 2 with them;
# a room with pets and a gate camera keep every event at the same moments.  The lights' looks came back within 0.08
# to 0.22 of a cell's level of a remembered one, or 1.04 to 1.24 (more than two looks, barely over the level): ALIKE
# 1 left 10 events, 1.5 leaves 2.  8 looks found what 4 found; a look forgotten after 10 min left 3.
PICTURE_LOOKS = 4               # SARA_MOTION_LOOKS: a cell remembers this many of its looks; a changed cell counts
                                # only where its look is unlike all of them (0: it remembers none)
PICTURE_ALIKE = 1.5             # a look that differs from a remembered one by at most this many times a cell's level is it
PICTURE_FORGET_S = 1800         # a look not seen for this long is forgotten
PICTURE_PAD = 1                 # an event's region is this many cells wider on every side than its changed cells
PICTURES_ENV = "SARA_MOTION_PICTURES"   # =0: no key picture is decoded for motion
LOOKS_ENV = "SARA_MOTION_LOOKS"
# Both:
MOTION_QUIET_S = 5.0            # SARA_QUIET_S: an event ends this long after its last active second or key picture
MOTION_MAX_S = 300.0            # SARA_EVENT_MAX_S: an event this long is cut ("more": true), the baseline learned anew


def _g(v):
    return f"{v:g}"


def motion_rule_text():
    """The rule as the manual states it, from the constants above."""
    cells = PICTURE_GRID[0] * PICTURE_GRID[1]
    return [
        f"**Motion** is found two ways, and one thing that moved is one event. **By sizes** (no picture is "
        f"decoded): each second's mean size of the pictures that are not key pictures, without the largest of "
        f"them, from `samples`: (`other_bytes` - `largest_other_bytes`) / (`pictures` - 1, less one more where "
        f"`key_bytes` is not 0), where that leaves {MOTION_PICTURES} pictures or more; a second with fewer (a "
        f"slower camera), or with `largest_other_bytes` null, is taken whole, `other_bytes` / its pictures that are "
        f"not key pictures, with the seconds before it added until there are {MOTION_PICTURES}. So one large "
        f"picture is no motion by itself in a second of more than {MOTION_PICTURES} that are not key pictures: "
        f"a thing that moves makes several larger. The second is active above {_g(MOTION_RATIO)} times the "
        f"baseline and {MOTION_FLOOR} bytes above it; the baseline (`base_bytes`) is taken from the last "
        f"{MOTION_BASE_S} s that were not active: their values sorted, the one at {round(MOTION_BASE_Q * 100)} % "
        f"(index floor({_g(MOTION_BASE_Q)} x their number), counting from 0), so that a rhythm of the camera's "
        f"own (seconds of large pictures at a fixed beat) is part of it. "
        f"{MOTION_STEADY_S} seconds in a row, the last of them active, whose means stay within "
        f"{_g(MOTION_STEADY_BAND)} times of each other are a new level (the light went on), not motion: an event "
        f"ends where they began, and they become the baseline. **By pictures**: every key picture is made {PICTURE_SIZE[0]}x{PICTURE_SIZE[1]} grey and "
        f"compared with the one before, after a change of the whole picture's brightness is taken out; of its "
        f"{PICTURE_GRID[0]}x{PICTURE_GRID[1]} = {cells} cells, those that differ by {_g(PICTURE_CELL_LEVEL)} "
        f"levels of 255 on average changed (more in a noisy picture: {_g(PICTURE_NOISE)} times the median cell; "
        f"and {_g(PICTURE_JUMP)} times the change of the whole picture's mean level) (`changed_cells` of "
        f"`samples`). {PICTURE_CELLS_MIN} to "
        f"{PICTURE_CELLS_WHOLE} changed cells are active; more than {PICTURE_CELLS_WHOLE} (half the picture) are "
        f"the light or the camera's switch to night, not motion. An event begins at the first active second or "
        f"key picture and ends {_g(MOTION_QUIET_S)} s after the last (by pictures: 1.5 key picture intervals "
        f"when that is longer); `found_by` says which signal found it, `region` where it was (the rectangle "
        f"around the changed cells at the key picture of `region_at`, {PICTURE_PAD} cell wider on every side). "
        f"**A cell remembers its looks**: the last {PICTURE_LOOKS} it showed, each forgotten "
        f"{PICTURE_FORGET_S // 60} min after it was last seen; a changed cell counts only where its new look is "
        f"unlike every look it remembers (alike: within {_g(PICTURE_ALIKE)} times the level a change needs). So a "
        f"thing that alternates between looks it showed before (lights that blink, a screen that alternates, a "
        f"door that stands open or shut) is found the first time each look is seen and is silent after that, "
        f"until a look has not been seen for {PICTURE_FORGET_S // 60} min. A cell that changes at most key "
        f"pictures from the camera's start on (a clock written into the picture) is left out until it is still; "
        f"one that begins to change later is not left out for that (a person at a desk is motion however long). "
        f"**The camera's owner may say where to look** (`--motion-area` and `--motion-ignore`, regions as "
        f"`rx,ry,rw,rh`; `motion_area` and `motion_ignore` of `cameras`): of the cells that count, those whose "
        f"centre lies in an area (where one is given) and in no ignored region are handed on; the light (more than "
        f"{PICTURE_CELLS_WHOLE} cells) is judged on the whole picture before that, and `region` may reach a cell "
        f"into an ignored region. An event without a `region` (found by sizes alone) is not affected by them.",
        "Motion is found by the pictures' **sizes** and by **pictures** compared (the rule, to be redone from the "
        "numbers: `sara api samples`); what each can see: **sizes** see anything that changes many pictures in a row, also something that passes "
        "between two key pictures, but nothing at a camera that sends a constant bit rate (a flat `other_bytes`), "
        "and they say not where. **Pictures** see where (`region`, for `look --zoom`) also at a constant bit rate, "
        "but only what differs from one key picture to the next (one every 1 to 4 s: something that comes and goes "
        "between two is missed, and something that stops moving is no longer seen), not a thing smaller than about "
        "a cell, not what moves over more than half the picture, and not a thing that shows a cell a look it "
        f"showed in the last {PICTURE_FORGET_S // 60} min (one that comes back to where it stood, looking as it did "
        "then, can be silent; one that leaves a cell is found where it goes, not where it was). Something that "
        "moves at most key pictures from the camera's start on in the same cells is left out there until it "
        "rests; leaves in the wind that begin later are motion. An event with `found_by` `sizes` and no "
        "`region`: look at the whole picture. Where `changed_cells` is null in every second, key pictures are "
        f"not compared (the owner set {PICTURES_ENV}=0, or no decoder on the CPU takes the camera's codec): motion "
        "is then found by sizes alone.",
    ]
NOTES = F("notes", "list of string", "What was done in place of what was asked for, and why; usually empty.")
HELD = F("held", "held", "What the camera's memory holds now.", null=True)
PATH = F("path", "string", "The file written, an absolute path on this computer (not over HTTP: `url` there).",
         door="cli")
URL = F("url", "string", "Over HTTP: the path on the server to GET, with the same token, for the file itself.",
        door="http")
MS = F("ms", "integer", "How long it took to make, in milliseconds.", varies=True)
SOURCE_W = F("source_width", "integer", "The camera's picture: its width.")
SOURCE_H = F("source_height", "integer", "The camera's picture: its height.")
DECODED = F("decoded", "integer", "Pictures decoded to make it (the cost; 0 for a copy).")
SEARCHED = "a search (not the lines of --follow and --wait)"
LISTED = "a search without `--count`, and the lines of --follow and --wait"
COUNTED = "a search with `--count`"
FIRST_LINE, LAST_LINE = "the line when it begins", "the line when it ends"     # a stream's two lines

MOMENT = [F("t", "number", "Seconds since 1970."), F("time", "string", "The same moment as local text, "
                                                                       "YYYY-MM-DD HH:MM:SS.d.")]
HELD_FIELDS = [F("from", "moment", "Its oldest key picture: the earliest moment `look` and `clip` can show; null "
                                   "while it holds none.", null=True),
               F("to", "moment", "Its newest packet; null while it holds none.", null=True),
               F("seconds", "number", "From `from` to `to`."), F("bytes", "integer", "The packets' size.")]
# `so_far` in the begin record of an event that goes on: these fields of the end record it would get now
SO_FAR = ("to", "seconds", "found_by", "region", "region_at", "peak_ratio", "key_pictures", "peak_dbfs", "sound_frames")
EVENT = [
    F("kind", "string", "motion, sound, lost or back: Sara's; any other word: a note's."),
    F("t", "number", "The record's moment: an event's begin in its begin record, its end in its end record; a "
                     "note's `to`."),
    F("time", "string", "The same as local text."),
    F("state", "string", "begin or end.", kinds="motion, sound"),
    F("from", "moment", "When the event began; what a note is about begins.", kinds="motion, sound, notes"),
    F("to", "moment", "When it ended: the last active picture or sound frame; a note's end (its `from` for a "
                      "moment).", kinds="end records, notes"),
    F("seconds", "number", "How long the event lasted; of `back`: how long the connection was gone.",
      kinds="end records, back"),
    F("more", "boolean", "true: cut at its longest (5 min) while it went on; a new event follows.",
      kinds="end records"),
    F("notes", "list of string", "Why it ended otherwise (\"Sara stopped\"); usually empty.", kinds="end records"),
    F("so_far", "object", "In a search, while it goes on at a running camera: what its end record would say now "
                          "(`to`, `seconds`, `found_by`, `region`, `region_at`, `peak_ratio`, `key_pictures`; "
                          "sound: `peak_dbfs`, `sound_frames`).", kinds="begin records", optional=True),
    F("found_by", "string", "What found the motion: `sizes`, `pictures` or `both` (the two signals below). In a "
                            "begin record: what began it.",
      kinds="motion"),
    F("base_bytes", "integer", "The sizes' baseline when the event began (`sara api samples` says how it is made); "
                               "null while it is learned.", kinds="motion", null=True),
    F("peak_ratio", "number", "The largest second's mean size (without its largest picture) as a multiple of the "
                              "baseline; null where the sizes found nothing.", kinds="motion end", null=True),
    F("pictures", "integer", "Pictures in the seconds the sizes found active (0 where they found none).",
      kinds="motion end"),
    F("bytes", "integer", "Their bytes.", kinds="motion end"),
    F("key_pictures", "integer", "Key pictures the comparison found active (0 where it found none).",
      kinds="motion end"),
    F("base_dbfs", "number", "The room's own level: the median of each second's loudest sound frame over the "
                             "last 5 min.", kinds="sound"),
    F("peak_dbfs", "number", "The loudest sound frame.", kinds="sound end"),
    F("sound_frames", "integer", "Active sound frames in the event.", kinds="sound end"),
    F("reason", "string", "Why the connection went, as the camera's log says it.", kinds="lost"),
    F("region", "string", "Where in the picture, rx,ry,rw,rh, as `look --zoom` takes it. Of motion: the rectangle "
                          "around the cells that changed from the key picture before to the key picture of "
                          "`region_at` (cells of a sixteenth of the picture's width and a ninth of its height), "
                          f"made {PICTURE_PAD} cell wider on every side and cut at the picture's edges: it holds "
                          "the thing as that key picture shows it, where it was 1 to 4 s before, and what is "
                          "around it, so the thing fills only part of it (3x3 cells at the least away from the "
                          "edges). In an end record the smallest of the event's: `look --at` its `region_at` "
                          "`--zoom` it to see the thing whole, then zoom into the part of that still where it is "
                          "for less around it. null where the sizes alone found it. Of a note: as its writer said "
                          "(never widened); null where it said none.", kinds="motion, notes", null=True),
    F("region_at", "moment", "The moment of the key picture `region` was found in; null with no region.",
      kinds="motion", null=True),
    F("text", "string", "Its writer's text (a plate, a label), as written; null without.", kinds="notes",
      null=True),
    F("data", "object", "Its writer's JSON object, as written; null without.", kinds="notes", null=True),
    F("by", "string", "Who wrote it, in its writer's word.", kinds="notes"),
    F("written", "moment", "When it was written (a note can be about the past).", kinds="notes"),
]
SAMPLE = [
    F("t", "number", "The second's start, seconds since 1970."),
    F("time", "string", "The same as local text."),
    F("pictures", "integer", "Pictures that came in that second (0: none came)."),
    F("key_bytes", "integer", "Bytes of the key pictures among them."),
    F("other_bytes", "integer", "Bytes of the others: what changed, the number motion is found in."),
    F("largest_other_bytes", "integer", "Bytes of the largest of the others (0: none came), which the motion rule "
                                        "leaves out of the second's mean; null in seconds a Sara before "
                                        "2026-12-12 wrote.", null=True),
    F("sound_dbfs", "number", "The loudest sound frame of that second; null without sound.", null=True),
    F("changed_cells", "integer", f"Of the {PICTURE_GRID[0] * PICTURE_GRID[1]} cells ({PICTURE_GRID[0]}x{PICTURE_GRID[1]}) of the key picture of that second, how many changed "
                                  "against the key picture before: the number motion by pictures is found in "
                                  "(of a camera with `motion_area` or `motion_ignore`, the watched cells alone, "
                                  f"unless more than {PICTURE_CELLS_WHOLE} changed: that is the light, and all "
                                  "are counted). "
                                  "null where no key picture was compared (most seconds; and where key pictures "
                                  "are not decoded).", null=True),
]
RECORDED_FIELDS = [F("from", "moment", "When the oldest recording's first picture came (to about a second for a "
                                     "file of a Sara before 2026-12)."),
                   F("to", "moment", "When the newest was last written to: while the camera records, a few "
                                     "seconds ago."),
                   F("seconds", "number", "From `from` to `to`, gaps and all."),
                   F("bytes", "integer", "The files' size."), F("files", "integer", "How many files.")]
STORED_FIELDS = [F("from", "moment", "The oldest moment the files hold (a recording's first minute, a day file's "
                                    "midnight)."),
                 F("to", "moment", "When the newest of them was last written to."),
                 F("bytes", "integer", "Their size."), F("files", "integer", "How many files.")]
SOURCE = F("source", "string", "memory, files (the recordings), or camera (`look`: a connection made for this "
                               "still, the camera does not run or was on standby): where the pictures came from.")
OBJECTS = {"moment": MOMENT, "held": HELD_FIELDS, "recorded": RECORDED_FIELDS, "event": EVENT, "sample": SAMPLE,
           "stored": STORED_FIELDS}


# ---------------------------------------------------------------------- the five commands

# "mcp": True where the command is a tool of `sara mcp` and of `sara serve`'s /mcp (sara_ and its name; mcp.py), else
# why it is not one (the manual's page `mcp` says it).  A parameter's `mcp` says what the tool leaves out or changes.
COMMANDS = {
    "cameras": {
        "summary": "What cameras there are: whether each runs, its picture, what its memory and its event files "
                   "hold.",
        "http": ("GET", "/cameras"),
        "mcp": True,
        "params": [ID_MANY, JSON],
        "rules": [],
        "reply": "One line per camera.",
        "fields": [
            OK, CAMERA,
            F("name", "string", "Its name as people know it."),
            F("description", "string", "The owner's line on where the camera is and what it is for (`description` "
                                       "in cameras.ini); null where none.", null=True),
            F("running", "boolean", "Its process runs. Only a running camera has memory; `look --at` and `clip` "
                                    "reach its recordings also while it does not run."),
            F("started", "moment", "Since when this camera's process runs; null when it does not run.", null=True),
            F("playing", "boolean", "Pictures are coming now; false while it reconnects.", null=True),
            F("standby", "boolean", "It is on standby (`sara standby ID`): its process runs and holds no connection "
                                    "to the camera until a still of now, a clip or a stream is asked of it, stays "
                                    "connected while it is used and a minute after, then disconnects; `playing` is "
                                    "false and `held` null while it has no connection, and its picture's facts are "
                                    "the ones it learned at its start."),
            F("width", "integer", "Its picture's width.", null=True),
            F("height", "integer", "Its picture's height.", null=True),
            F("fps", "number", "Pictures a second over the last 10 s.", null=True),
            F("video_codec", "string", "h264, hevc, ...", null=True),
            F("audio_codec", "string", "Its sound's codec (pcm_mulaw, aac, ...); null without sound.", null=True),
            F("held", "held", "What its memory holds now; null when it does not run, or is on standby without a "
                              "connection.", null=True),
            F("recorded", "recorded", "What its recordings hold; null without any.", null=True),
            F("events_on_disk", "boolean", "It writes events and samples to disk (`--events`): `events` and "
                                           "`samples` reach back days, also while it does not run, and it takes "
                                           "notes (`sara note`). Otherwise they reach back an hour, from a running "
                                           "camera's memory."),
            F("events_since", "moment", "The oldest record on disk.", null=True),
            F("motion_area", "list of string", "Where its owner has motion by pictures looked for "
                                               "(`--motion-area`: regions as `region` has them); empty: the whole "
                                               "picture. null when it does not run, or where key pictures are not "
                                               "compared (a camera on standby).", null=True),
            F("motion_ignore", "list of string", "Where what changes is no motion by pictures (`--motion-ignore`); "
                                                 "empty: nowhere. null as `motion_area`.", null=True),
            F("overlay", "string", "What its window says while it has no picture (\"Unreachable: ...\"); null "
                                   "while pictures come.", null=True),
        ],
        "errors": ["unknown_camera", "bad_parameter"],
        "notes": [],
        "examples": [("--json", "Every camera."), ("", "The same for a person.")],
    },
    "events": {
        "summary": "What happened: motion, sound and the connection, with their times. The cheapest question, "
                   "and the first.",
        "http": ("GET", "/events"),
        "mcp": True,
        "params": [
            ID_MANY,
            FROM.but(default="-1h"),
            TO,
            P("kind", "kinds", "Only these kinds, comma-separated: Sara's (`lost` brings `back` with it), `note` "
                               "for every note, or a note's own kind (`plate`).",
              choices=["motion", "sound", "lost", "back", "note"], many=True),
            P("wait", "float", "Print the first record written from now on and end (exit 0); end with `timeout` "
                               "(exit 1) after this many seconds without one. What an agent runs in the background "
                               "to be woken. `--kind` chooses which records wake it.", low=1, high=86400,
              mcp={"high": MCP_WAIT_S, "meaning": f"Wait for the first record written from now on, at most this "
                                                  f"many seconds ({MCP_WAIT_S:g} at most: a tool call has a time limit; "
                                                  f"`timeout` means nothing came, no failure: its hint asks again). `kind` chooses which."}),
            P("limit", "int", "A search gives at most this many records per camera, the newest; `found` says how "
                              "many there were and `hint` asks for the ones before.", default=50, low=1,
              high=100000),
            P("follow", "flag", "Print every record from now on as it is written, until stopped (over HTTP: while "
                                "the connection stays open).", mcp=False),
            P("count", "flag", "How many, not what: each camera's `counts` by kind and its `last`, in place of "
                               "`events`. For several cameras or a long stretch, ask this first."),
            JSON,
        ],
        "rules": [("one_of", "wait", "follow"), ("order", "from", "to"),
                  ("apart", "count", "follow", "it answers once, how many; `--follow` goes on with every record"),
                  ("apart", "count", "wait", "`--wait` answers with the record that comes, which is not counted")],
        "reply": "A search: one line per camera, its records in `events` (with `--count`: their number by kind in "
                 "`counts`). `--follow` and `--wait`: one line per new record, in `events` alone.",
        "mcp_note": "For several cameras or a long stretch ask with `count` first, then ask for the camera that "
                    "matters.",
        "fields": [
            OK, CAMERA,
            F("from", "moment", "Where the search began: as asked, or where the camera's memory begins.",
              when=SEARCHED),
            F("to", "moment", "Where it ended.", when=SEARCHED),
            F("source", "string", "files (the camera writes them with `--events`) or memory (the last hour of a "
                                  "running camera).", when=SEARCHED),
            F("events", "list of event", "The records, oldest first. A search gives an event once: by its end "
                                         "record, or its begin record while it goes on.", when=LISTED),
            F("counts", "object", "With `--count`: how many records by kind (motion, sound, lost, back, then notes' "
                                  "kinds by name), only kinds that came; empty when nothing happened.",
              when=COUNTED),
            F("last", "moment", "With `--count`: the newest counted record's moment; null when none.",
              when=COUNTED, null=True),
            F("found", "integer", "How many records the search found: more than `events` holds when `--limit` "
                                  "left out the oldest.", when=SEARCHED),
            F("notes", "list of string", "A stretch cut to what memory holds; usually empty.", when=SEARCHED),
            F("hint", "string", "Where `--limit` left records out: the call that gives the ones before (a record "
                                "whose stretch reaches over the cut comes in both); null when all are here.",
              when=SEARCHED, null=True),
        ],
        "errors": ["unknown_camera", "bad_parameter", "not_recorded", "timeout"],
        "notes": [
            motion_rule_text()[1],
            "**Sound** is active 12 dB above the room's own level (`base_dbfs`) and above -50 dBFS.",
            "**lost** says why the connection went, once however many attempts fail; **back** how long it was gone.",
            "Sara's rule does not judge what moved (a person, a cat, the light): `look` shows it.",
            "A camera with `--events` (`events_on_disk` in `sara cameras`) answers from its files, days back, also "
            "while it does not run; any other running camera from its memory, the last hour. Without ids, a "
            "camera that neither runs nor has files is left out; named, it answers `not_recorded`. `--follow` and "
            "`--wait` read the files.",
            "**Notes** (`sara note`) come in every answer like Sara's records, by their `to`: a search finds a note "
            "whose stretch meets its own, also one written later about the past, and `--follow` and `--wait` wake "
            "for one when it is written, whatever day it is about.",
        ],
        "examples": [("--count --from -6h", "How many events each camera had in the last six hours (for a person; "
                                            "`--json` for a program): the first question about several cameras or "
                                            "a long stretch."),
                     ("gate --from 02:00 --to 03:00 --json", "What happened at the gate between 2 and 3 at night."),
                     ("yard --json", "The last hour of a camera that writes no files: from its memory.")],
    },
    "samples": {
        "summary": "The raw numbers of every second: pictures, their bytes, the sound level. For a rule of one's "
                   "own, or to see why an event was or was not found.",
        "http": ("GET", "/cameras/{camera}/samples"),
        "mcp": True,
        "params": [ID_ONE, FROM.but(default="-1m"), TO, JSON],
        "rules": [("order", "from", "to")],
        "reply": "One line, the seconds in `samples`.",
        "fields": [
            OK, CAMERA,
            F("from", "moment", "The first second given."),
            F("to", "moment", "The last second given."),
            F("source", "string", "files or memory, as for `events`."),
            F("samples", "list of sample", "One record a second, oldest first. A minute in which nothing came "
                                            "at all (the camera was off) has none."),
            NOTES,
        ],
        "errors": ["unknown_camera", "bad_parameter", "not_recorded", "timeout"],
        "notes": [motion_rule_text()[0],
                  "A minute of samples is about 60 lines: ask for the minutes around an event, not for hours."],
        "examples": [("gate --from 02:13:18 --to 02:13:24 --json", "The seconds around the gate's motion event."),
                     ("yard --from 07:19:39 --to 07:19:42", "For a person: the yard's sound event, from memory.")],
    },
    "look": {
        "summary": "Pictures as JPEG (snapshots): a still of now or of a moment memory or the recordings hold, a "
                   "sheet of several moments, or a region in the camera's own pixels; a camera that does not run is "
                   "connected to for a still of now.",
        "http": ("GET", "/cameras/{camera}/look"),
        "mcp": True,
        "mcp_note": "The picture is given to you, the model: the person you talk with may not see it, so say what "
                    "you see, and show it by your app's own means when they ask to see it.",
        "params": [
            ID_MANY.but(meaning="Camera ids; without one, every running camera.",
                        mcp={"many": False, "required": True, "meaning": "The camera's id: one a call."}),
            P("at", "when", "The moment of one still.", default="now"),
            FROM.but(meaning="Makes a sheet: several stills from this moment on, each with its time in its corner."),
            TO.but(meaning="Where the sheet ends."),
            P("tiles", "int", "Stills on a sheet.", default=6, low=2, high=36),
            P("zoom", "region", "Only this region of the picture, cut out of the camera's pixels before anything is "
                              "made smaller: the way to read a number plate."),
            P("width", "int", "Of the JPEG (of a sheet: the whole sheet); never wider than the camera's pixels it "
                              "shows: a zoomed region 134 pixels wide gives a still 134 wide, the largest there is, "
                              "whatever is asked.", default=1280, low=16, high=8192, mcp={"default": MCP_WIDTH}),
            P("o", "path", "Write the JPEG to this file (one camera).", cli="-o", http=False, suffixes=[".jpg", ".jpeg"],
              mcp=False),
            P("dir", "path", "Write the JPEGs into this folder.", http=False, mcp=False),
            P("together", "flag", "One JPEG of all the cameras asked for (without ids: every running camera), a "
                                  "still of each side by side with its camera's id in its corner, `--width` wide "
                                  "in all, and one reply line: one picture to read in place of one per camera.",
              http=False, mcp=False, local=True),
            JSON,
        ],
        "rules": [("not_with", "together", "from", "to", "tiles", "zoom"), ("one_of", "at", "from"),
                  ("needs", "to", "from"), ("needs", "tiles", "from"), ("order", "from", "to"), ("one_of", "o", "dir"),
                  ("one_camera", "o", "together")],
        "reply": "One line per camera.",
        "fields": [
            OK, CAMERA, PATH, URL, SOURCE,
            F("bytes", "integer", "The JPEG's size.", varies=True),
            F("width", "integer", "The JPEG's width."),
            F("height", "integer", "The JPEG's height."),
            F("stills", "list of moment", "The moment of each still's picture, in the sheet's order (row by row)."),
            F("columns", "integer", "Stills in a row of the sheet; 1 for a still."),
            SOURCE_W, SOURCE_H,
            F("region", "string", "The part of the camera's picture shown, rx,ry,rw,rh (on whole pixels of the "
                                  "camera's: it can differ from `--zoom` in the fourth decimal)."),
            F("age_seconds", "number", "How old the newest still's picture was when it was made: for a still of "
                                       "now, above a few seconds means the camera is not sending."),
            DECODED, MS, NOTES,
        ],
        "errors": ["unknown_camera", "bad_parameter", "not_running", "not_held", "no_pictures", "timeout",
                   "failed"],
        "notes": [
            "Without `--recent` a camera holds only the pictures since its last key picture: a still of now and "
            "nothing before. `held` and `recorded` in `sara cameras` say how far back each camera reaches.",
            "A moment memory holds comes from memory; one before it from the recordings (`source`: files), also "
            "while the camera does not run (with `--at` or `--from`). A sheet "
            "may cross files; a moment where nothing was recorded is left out, with a note. A recording's newest "
            "seconds are in memory alone while the camera records (it then holds 10 s at least): there is no gap "
            "between the two.",
            "`--at`, and each still of a sheet, gives the camera's picture of that moment: the last one that had "
            "arrived by then. From the recordings to within one picture (a recording of a Sara before 2026-12: "
            "about a second, and a note says so).",
            "A sheet spreads its stills evenly over the stretch; `--width` is the whole sheet's, rounded down to "
            "whole stills (a sheet of 6 at 1280 "
            "has stills about 420 wide). Stills at least two key picture intervals apart (camera's own, often 2 to 4 "
            "s) are key pictures, one decoded picture each: a sheet over ten minutes costs what one over ten seconds "
            "costs; closer stills decode every picture between them (`decoded`). Moments that show the same picture "
            "make one still. The time in each still's corner has tenths where the stills are less than 2 s apart.",
            "A still of now of a camera that is named, is in cameras.ini and does not run: the command connects to "
            "the camera itself (its address and the input side of its `--ffmpeg`, from cameras.ini), reads to its "
            "first key picture, makes the still of it and disconnects (`source`: camera, and a note says so); no "
            "camera is started and nothing stays behind. It takes as long as the camera takes to send its next key "
            "picture: 0.3 to 2 s for one every 2 s, as long as the interval is for a longer one (`ms`). Two askers "
            "make two connections. Without ids `look` asks the running cameras alone. Over HTTP such a camera "
            "answers `not_running`: a token gives what running cameras hold, not a connection to a camera its "
            "owner keeps off.",
            "A camera on standby (`standby` in `sara cameras`) runs without a connection: a still of now connects it "
            "(`source`: camera, with a note; as long as its next key picture takes, like a camera that does not run), "
            "and while it stays connected, a minute after its last use, stills, sheets and clips come from its memory "
            "at once. A moment before that connection is not in memory (`not_held`, or its recordings). Over HTTP, "
            "and without ids, a camera on standby is a running camera: asked for a still of now, it connects.",
        ],
        "examples": [("gate --json", "A still of now."),
                     ("gate --from -60s --tiles 4 --width 640 --json", "A sheet of the last minute."),
                     ("porch --json", "A camera that does not run: connected to for this still.")],
        # what `--together` adds, of the command line alone: the doors leave it out (their manual and table stay as
        # they were); its reply is the one line of TOGETHER_FIELDS
        "cli": {
            "when": "together",                 # the option whose replies these are
            "mark": "cameras",                  # the field that tells such a reply from the command's others
            "reply": "With `--together` the reply is one line about all the cameras, `camera` null; besides `path`, "
                     "`ms` and `notes` its fields are:",
            "fields": [OK, CAMERA,
                       F("cameras", "list of string", "The ids in the picture, in its order (row by row)."),
                       PATH,
                       F("bytes", "integer", "The picture's size.", varies=True),
                       F("width", "integer", "The picture's width: `--width`, or less where the stills came back "
                                             "narrower (a cell is never wider than the widest still)."),
                       F("height", "integer", "The picture's height."),
                       F("columns", "integer", "Stills in a row."),
                       F("stills", "list of still", "One per camera in the picture, in its order."),
                       F("missing", "list of missing", "The cameras asked for that are not in the picture, and why; "
                                                       "empty when all are there."),
                       MS, NOTES],
            "failure": [F("missing", "list of missing", "With `--together`, where no camera gave a still: each "
                                                        "camera and why.")],
            "objects": {
                "still": [F("camera", "string", "Its camera."),
                          F("t", "number", "The moment of its picture, seconds since 1970 (as for `--at`, the last "
                                           "picture that had arrived by then)."),
                          F("time", "string", "That moment as local text."),
                          F("source", "string", "Where its picture came from: memory, files or camera."),
                          F("age_seconds", "number", "How old its picture was when its still was made."),
                          F("source_width", "integer", "Its camera's picture: width."),
                          F("source_height", "integer", "Its camera's picture: height.")],
                "missing": [F("camera", "string", "The camera."),
                            F("error", "string", "Its failure's code (`not_running`, `timeout`, ...)."),
                            F("message", "string", "Its failure's message.")],
            },
            "notes": [
                "**`--together`** asks each camera for its still exactly as `sara look ID` would (the same moment for "
                "all: `--at`, default now; from memory, the recordings, or a connection for a still of now of a named "
                "camera that does not run), as wide as its cell, and puts the stills in one JPEG, row by row: three "
                "or fewer in one row, more in a grid as near a square as it comes (eleven: four in a row, `columns`). "
                "A cell is `--width` / columns wide, never wider "
                "than the widest still, and has the shape most of the stills have; a still of another shape is fitted "
                "in and centred, black beside it, and a narrower one is not enlarged. The id is written in capitals "
                "in the cell's lower left corner, left out where it does not fit; `cameras` and `stills` give the "
                "order in any case.",
                "A camera that gives no still is left out of the picture and named in `missing` and in `notes`; when "
                "none gives one the reply is `no_pictures`, with `missing`. The stills are made in Sara's own folder "
                "and removed when the picture is made: `-o FILE` and `--dir DIR` get the picture alone (named "
                "`together-` and the time where no name is given).",
            ],
            "examples": [("--together --json", "Every running camera in one JPEG: one picture to read."),
                         ("gate yard porch --together --at -30s --json",
                          "Half a minute ago: porch does not run and nothing holds its past, so it is left out.")],
        },
    },
    "clip": {
        "summary": "Video as MP4: a stretch of memory or of the recordings as it is, or made small to be read.",
        "http": ("GET", "/cameras/{camera}/clip"),
        "mcp": "No MCP client shows a model an MP4: a sheet (`sara_look` with `from`, `to` and `tiles`) is the "
               "clip a model can see.",
        "params": [
            ID_ONE,
            FROM.but(required=True),
            TO.but(meaning="Where the clip ends."),
            P("as", "choice", "copy: the camera's packets as they came: exact, as large as the camera's stream, "
                              "nothing decoded. keys: the key pictures alone (one every 1 to 4 s), scaled and "
                              "encoded as H.264: the cheapest way to see minutes. video: every picture, at most "
                              "`--fps` a second, scaled and encoded: for an event of seconds, or to see motion.",
              default="copy", choices=["copy", "keys", "video"]),
            P("width", "int", "Of the video (keys, video); never wider than the camera's pixels.", default=640,
              low=16, high=8192),
            P("fps", "float", "Pictures a second at most (video).", default=10, low=0.1, high=120),
            P("speed", "float", "Play it this many times as fast (keys, video).", default=1, low=1, high=1000),
            P("o", "path", "Write the clip to this file.", cli="-o", http=False, suffixes=[".mp4", ".mkv", ".mov"]),
            P("dir", "path", "Write the clip into this folder.", http=False),
            JSON,
        ],
        "rules": [("only_as", "width", "keys", "video"), ("only_as", "speed", "keys", "video"),
                  ("only_as", "fps", "video"), ("order", "from", "to"), ("one_of", "o", "dir")],
        "reply": "One line.",
        "fields": [
            OK, CAMERA, PATH, URL, SOURCE,
            F("bytes", "integer", "The file's size.", varies=True),
            F("as", "string", "copy, keys or video."),
            F("from", "moment", "When its first picture came (at 0 s in the file)."),
            F("to", "moment", "When its last picture came."),
            F("seconds", "number", "Its length as a player reads it."),
            F("pictures", "integer", "Pictures in the file."),
            DECODED,
            F("codec", "string", "The file's video codec."),
            F("encoder", "string", "The encoder that made its pictures: for keys and video Sara's now; for a copy "
                                   "of the recordings the one that recorded them (null: the camera's own pictures); "
                                   "null for a copy of memory.", null=True),
            F("width", "integer", "The video's width."),
            F("height", "integer", "The video's height."),
            SOURCE_W, SOURCE_H, MS, NOTES,
            F("hint", "string", "Where the clip ended before `--to` (the end of a recording's file, of the camera's "
                                "connection, or 15 minutes): the call that goes on with what holds the time after "
                                "(the next file, or memory); null when it reached `--to` or nothing holds what "
                                "comes after it (a note says so).", null=True),
        ],
        "errors": ["unknown_camera", "bad_parameter", "not_running", "not_held", "no_pictures", "busy", "timeout",
                   "failed"],
        "notes": [
            "Every way begins at the key picture before `--from` (up to 4 s earlier; `from` in the reply says when). "
            "From the recordings a clip is one file's stretch (a file is often 30 min).",
            "From memory as from the recordings when memory does not reach `--from`, also while the camera does "
            "not run (`source` says which). **Sound**: only `--as copy` of the recordings has it (the recording's "
            "own, which the recorder encoded: AAC, whatever the camera sends; a note names it); keys, video and "
            "any clip of memory are video alone.",
            "Five minutes on a 24-core PC: copy 0.06 to 0.23 s (18 to 288 MB); keys 0.2 to 0.8 s (about 2 MB, 150 "
            "pictures); video 2.2 s at 1080p and 10 pictures a second, 24 s at 2160p. Stills are made beside a clip.",
        ],
        "examples": [("gate --from -60s --as keys --json", "The last minute's key pictures, small."),
                     ("gate --from 1797041600.04 --to 1797041605.94 --json", "The gate's event of the night "
                                                                              "(its `from` and `to`): memory no "
                                                                              "longer holds it, the recordings do.")],
    },
    "stream": {
        "summary": "The camera's video live, its packets as they came, as a Matroska stream on standard output: for "
                   "a program with its own decoder that watches every picture. Not for an agent's questions "
                   "(`events`, `look`, `clip` answer those).",
        "http": ("GET", "/cameras/{camera}/stream"),
        "mcp": "A continuous video, for a program with a decoder of its own: it reads `sara stream` or the stream "
               "over HTTP.",
        "params": [
            ID_ONE,
            FROM.but(default="now", meaning="It begins with the key picture at or before this moment that memory "
                                            "holds (`now`: the newest key picture, at most a key picture interval "
                                            "ago), sends what memory holds from there as fast as it is read, then "
                                            "goes on live."),
            JSON,
        ],
        "rules": [],
        "reply": "The video on standard output, until the stream ends. **Every reply line of `stream` is on standard "
                 "error**, not standard output (that is the video): one line when it begins and one when it ends, "
                 "and a failure's one line in their place (then nothing is on standard output), with `--json` one "
                 "JSON object each. Over HTTP: the header `X-Sara-Reply` and the trailer `X-Sara-End`; a failure is "
                 "the usual JSON body.",
        "fields": [
            OK, CAMERA,
            F("start", "moment", "The stream's time 0: when its first picture (a key picture) came. A picture's "
                                 "moment is `start.t` + its timestamp in seconds.", when=FIRST_LINE),
            F("codec", "string", "The camera's video codec: h264, hevc, ...", when=FIRST_LINE),
            F("width", "integer", "The camera's picture: its width.", when=FIRST_LINE),
            F("height", "integer", "The camera's picture: its height.", when=FIRST_LINE),
            F("notes", "list of string", "Where it begins later than asked (memory begins later); usually empty.",
              when=FIRST_LINE),
            F("ended", "string", "Why it ended: `changed` (the camera's video changed at a reconnect: open it "
                                 "again), `fell_behind` (the reader was more than 10 s behind: open it again, or "
                                 "again from `to`), `stopped` (the camera was stopped: its owner starts it), "
                                 "`closed` (the reader ended it: SIGINT, SIGTERM, on Windows Ctrl-C or Ctrl-Break, "
                                 "its end of the pipe closed, or `sara serve` stopped).", when=LAST_LINE),
            F("message", "string", "The same in a sentence.", when=LAST_LINE),
            F("to", "moment", "When its last picture came; null when it sent none.", when=LAST_LINE, null=True),
            F("pictures", "integer", "Pictures it sent.", when=LAST_LINE),
        ],
        "errors": ["unknown_camera", "bad_parameter", "not_running", "no_pictures", "busy", "timeout", "failed"],
        "notes": [
            "Whatever FFmpeg opens can read it (`sara stream gate | ffplay -`, PyAV, OpenCV): a program opens it in "
            "place of the camera's address and keeps its code, and the camera keeps one connection, Sara's. One "
            "video track, nothing decoded or encoded: as many bits a second as the camera sends. \"Reading "
            "a stream\" below has a program.",
            "**Times**: a timestamp is milliseconds from the start (time base 1/1000). A picture's moment, when its "
            "packet came to Sara, is t = START_T + its timestamp: the moment `look --at t` shows. START_T is "
            "`start.t`, written in the stream as the Matroska tag `START_T` (seconds since 1970) and as its date "
            "(`creation_time`), both in whole milliseconds. A hole in the camera's stream (it reconnected) is a "
            "hole in the timestamps.",
            "**Ends**: across a reconnect of the camera the stream waits and goes on with the camera's next key "
            "picture when its video is the same, and ends with `changed` when it is not (a stream asked for during "
            "the reconnect waits for the new video's first key picture, up to 10 s, then `no_pictures`). A reader "
            "more than 10 s behind the camera (beyond where it asked to begin) ends with `fell_behind`: the camera "
            "never waits for a reader (one that then takes nothing for 30 s more is cut off, also `fell_behind`); "
            "opened again `--from` its last picture's moment, it begins with the key picture before that moment, "
            "so the pictures up to it come again (skip those). `stopped`: the camera was stopped. `closed`: the "
            "reader ended it, and `sara stream` ends quietly after a whole picture: SIGINT or SIGTERM (a SIGINT its "
            "caller ignores, as a script's background job does, stays ignored; a second signal changes nothing, as "
            "when Ctrl-C reaches a reader and its `sara stream` at once and the reader sends SIGTERM too), or the "
            "reader closed its end of the pipe. On Windows a program closes its end (Windows' SIGTERM ends a process "
            "unseen, with no last line); Ctrl-C and Ctrl-Break in its console do what SIGINT does. Every end "
            "has its last line on standard error and exit 0 (`timeout -s INT 10 sara stream ...` reads ten "
            "seconds; its exit 124 is timeout's own); nothing else is written there, and the Matroska stream ends after a whole picture (a reader sees a clean end). Only a camera's process that is killed "
            "mid-stream leaves no reason of its own: then the last line says `stopped`. A `--from` before what "
            "memory holds is no error: it begins where memory begins, with a note.",
            "On the camera's own computer it adds about 1 ms "
            "between a packet's arrival and the reader, through a pipe and over HTTP alike; a reader costs the "
            "camera's process 0.25 % of a core at 1080p and 10 pictures a second, 0.6 % at 2160p and 25.",
        ],
        "examples": [("gate --from -10s --json > gate.mkv", "The last ten seconds and then live, into a file; the "
                                                             "lines are standard error. Here the camera was stopped "
                                                             "after them.")],
    },
    "note": {
        "summary": "Writes a finding into a camera's event record: a plate a detector read, what an agent saw. "
                   "`events` gives it back beside Sara's own records, `look` and `clip` show its moment.",
        "http": ("POST", "/cameras/{camera}/note"),
        "mcp": True,
        "params": [
            ID_ONE,
            P("kind", "kinds", "What it is, one word of your own (`plate`, `fox`, `person`); never one of Sara's "
                               "kinds, nor `note`.", required=True, many=False),
            P("by", "text", "Who writes it (`detector`, `assistant`): the same word every time, to be found by.",
              required=True, high=32),
            P("at", "when", "The moment it is about: its `from` and `to`.", default="now"),
            FROM.but(meaning="Where the stretch it is about begins."),
            TO.but(meaning="Where it ends."),
            P("region", "region", "Where in the picture, as `look --zoom` takes it."),
            P("text", "text", "A short text: the plate, a label, a sentence.", high=200),
            P("data", "json", "Anything else, as a JSON object; the whole note is 4000 bytes at most."),
            JSON,
        ],
        "rules": [("one_of", "at", "from"), ("needs", "to", "from"), ("order", "from", "to")],
        "reply": "One line, the record as it was written in `note`.",
        "fields": [
            OK, CAMERA,
            F("note", "event", "The record as `sara events` gives it back."),
        ],
        "errors": ["unknown_camera", "bad_parameter", "not_recorded", "busy", "failed", "forbidden"],
        "notes": [
            "It is appended at once to the event file of the day of its `to`, the camera's own, also while the camera "
            "does not run: a camera that writes no event files (`events_on_disk` false in `sara cameras`) answers "
            "`not_recorded`; its owner turns them on with `--events`. A note is there for as long as the camera's "
            "event files are kept (30 days unless its owner says otherwise); none is changed or removed before.",
            "Sara stores a note and gives it back as it came (`text` and `data` exactly, any language) and never "
            "reads its meaning: what `kind`, `text` and `data` say is between its writer and its readers. Use the "
            "same `kind` and `by` for the same thing, and moments from Sara's replies (an event's `from` and `to`, "
            "a still's `t`), so that `look --at` and `clip` show what the note is about.",
            "A search finds a note by what it is about (`from`, `to`), not by when it was written (`written`): "
            "`sara events --kind note --from -1h` gives the notes about the last hour.",
            "Notes by `camera` are what the camera itself detects (`person`, `vehicle`, `animal`, `line` ...), written "
            "while it runs with `--camera-events`: its own judgement, at the moment it told it.",
            "A note's stretch is a day at most, and a moment that has come, within the days kept.",
            "Over HTTP it is `POST`, its options as form fields (`curl --data-urlencode`) or query parameters, and "
            "only where the owner started the server with `sara serve --notes`; otherwise `forbidden`.",
        ],
        "examples": [
            ("gate --kind plate --by detector --at 1797062352.04 --region 0.41,0.55,0.12,0.06 --text AB-123-CD "
             "--data '{\"confidence\": 0.94, \"direction\": \"in\"}' --json",
             "A detector's plate, read in the picture of 07:59:12."),
            ("gate --kind animal --by assistant --from 1797041600.04 --to 1797041605.94 --region 0.06,0.64,0.8,0.17 "
             "--text \"fox, going to the back yard\"",
             "An assistant's own finding about the gate's motion event of the night, after it looked (for a person)."),
            ("yard --kind cat --by assistant --at -5m --json", "A camera that writes no event files."),
        ],
    },
    "keep": {
        "summary": "How long recordings and event files stay: what each camera's files hold (from, to, bytes) and "
                   "its rule, which deletes older ones; it sets the rule. The one command that deletes, and only "
                   "after a confirmation.",
        "http": ("GET", "/keep"),
        "mcp": "Rules that delete are set by the owner at the computer (`sara keep`).",
        "params": [
            ID_MANY.but(meaning="Camera ids; without one, every camera (a rule given is set for each)."),
            P("days", "int", "Keep this many days of recordings and event files; older ones are deleted, now and "
                             "from then on. A week is 7, a month 30, three months 90, a year 365.", low=1, high=3650),
            P("gb", "float", "Keep at most this many gigabytes (2^30 bytes, as Sara counts them everywhere) of "
                             "recordings; the oldest go first.", low=1, high=100000),
            P("none", "flag", "Take the rule away: nothing more is deleted (event files: 30 days, as without one)."),
            P("yes", "flag", "Set a rule that deletes files now. Without it such a call sets and deletes nothing "
                             "and says what would go."),
            P("dry", "flag", "Say what the rule (this call's, else the one set) would delete now; set and delete "
                             "nothing."),
            JSON,
        ],
        "rules": [("one_of", "none", "days"), ("one_of", "none", "gb"), ("one_of", "yes", "dry"),
                  ("needs_any", "yes", "days", "gb")],
        "reply": "One line per camera.",
        "fields": [
            OK, CAMERA,
            F("step", "string", "read: nothing was asked to change. set: the rule is set (or taken away), and what "
                                "it deleted now is in the two fields `..._deleted`. confirm: NOTHING is set or "
                                "deleted: the rule would delete what those two fields say, and `hint` is the call "
                                "that does it. dry: nothing is set or deleted (`--dry`)."),
            F("days", "integer", "The rule's days: this call's (with step confirm or dry: not set yet), else the one "
                                 "in force; null: none by days.", null=True),
            F("gb", "number", "The rule's gigabytes, the same way; null: none.", null=True),
            F("recorded", "recorded", "What its recordings hold now (after this call); null without any.", null=True),
            F("event_files", "stored", "What its event files hold now: `{\"from\", \"to\", \"bytes\", "
                                       "\"files\"}`; null without any.", null=True),
            F("recordings_deleted", "stored", "Recordings the rule deleted now (step set) or would delete (confirm, "
                                              "dry), in the same form; null with step read or where there are "
                                              "none.", null=True),
            F("event_files_deleted", "stored", "Event files, the same way.", null=True),
            F("refused", "string", "Why Sara will not delete this camera's files (`refused` above): its rule is not "
                                   "enforced; null where nothing is in the way.", null=True),
            F("hint", "string", "With step confirm: the same call with `--yes`; null otherwise.", null=True),
            NOTES,
        ],
        "errors": ["unknown_camera", "bad_parameter", "refused", "failed", "forbidden"],
        "notes": [
            "**A rule**: `--days N` deletes recordings and event files whose last moment is more than N days old, "
            "counted back from the camera's newest file of that kind, or from now where that is earlier (a camera "
            "that stopped recording keeps its last N days; a clock set forward deletes nothing more). `--gb N` "
            "deletes the oldest recordings while they take more than N GB (a GB is 2^30 bytes, as in every text "
            "line of Sara). Both together: a file goes when it is past either. Without a rule recordings stay for "
            "ever and event files 30 days (removed by the running camera: event files of a camera that has not run "
            "can be older).",
            "**A person's words**: \"keep three months\" is `--days 90` (a week 7, a month 30, a year 365), \"keep "
            "500 GB\" `--gb 500`; without an id for every camera, with ids for those. \"How far back can I see, and "
            "how much disk is that?\": `sara keep --json` (`recorded`, `event_files`).",
            "**Confirm first**: a call whose rule would delete files now sets nothing and deletes nothing: `step` is "
            "confirm, `recordings_deleted` and `event_files_deleted` say what would go, and `hint` is the same call "
            "with `--yes`. Tell your person what would go and run the hint only after their yes; a yes given with "
            "the request (\"then do it\") counts when what would go is what they asked for, else ask. A rule that "
            "deletes nothing now is set at once. With several cameras nothing is set while one of them would lose "
            "a file. The `--yes` call counts again (a file may have aged past the line meanwhile) and says what "
            "went.",
            "**Who deletes, when**: Sara itself, with no scheduler: each running camera when it finishes a "
            "recording file and every hour, `sara serve` every hour for cameras that do not run, and `sara keep "
            "--yes`; never a read. When nothing of Sara runs nothing is deleted; the next start does it. Each "
            "deleted file is a line in the camera's log and in `keep.log` beside the rules.",
            "**Never deleted**: the file being written, a file written to in the last hour, a file whose name is not "
            "one the recorder gives (snapshots, clips written with `-o`, anything put there by hand), anything in "
            "a sub-folder or behind a link; nothing of a camera whose folder is shared with another camera's or is "
            "a folder such as the home folder (`refused`). A camera whose process saw the clock step waits a day.",
            "Over HTTP `keep` only reads (`dry` too); a rule is set on the computer itself: a request that would "
            "set one is `forbidden`.",
        ],
        "examples": [("drive --json", "What a camera's files hold, and its rule (none yet)."),
                     ("drive --days 90 --json", "Its person said \"keep three months\": nothing is set or deleted "
                                                "yet, the reply says what would go."),
                     ("drive --days 90 --yes", "After their yes (for a person).")],
    },
    "screens": {
        "summary": "The monitors, numbered from the left, the part of each that windows can use, and the camera "
                   "windows on it. Of the command line alone, with `place`.",
        "http": None,
        "mcp": "Windows are arranged at the computer that shows them, from its command line (`sara screens`, "
               "`sara place`): neither `sara serve` nor MCP offers them.",
        "params": [JSON],
        "rules": [],
        "reply": "One line per screen, left to right.",
        "fields": [
            OK, CAMERA,
            F("screen", "integer", "Its number, from 1: left to right, then top to bottom. `place --screen` takes it."),
            F("name", "string", "The system's name for it (`DP-2`, a display's model, `\\\\.\\DISPLAY1`)."),
            F("primary", "boolean", "The primary screen (`place` lays a grid there unless `--screen` says another)."),
            F("x", "integer", "Its left edge; negative for a monitor left of the primary one on macOS and Windows."),
            F("y", "integer", "Its top edge; negative for one above it."),
            F("width", "integer", "Its width (logical pixels)."),
            F("height", "integer", "Its height."),
            F("area", "string", "x,y,w,h: the part windows can use, without panels, the Dock, the menu bar and the "
                                "task bar (on X11 with several monitors, from the desktop's work areas, else "
                                "the whole screen). A grid is laid on this."),
            F("scale", "number", "Its own pixels per logical pixel (2 on a Retina display; 1.5 at 150 %)."),
            F("cameras", "list of string", "The camera windows whose centre is on it, in cameras.ini's order."),
        ],
        "errors": ["bad_parameter", "no_display", "timeout", "failed"],
        "notes": [
            "A running camera window answers (an ssh login reaches it as well); with none open a short process of "
            "Qt's asks the display, which needs the display's variables in this shell (else `no_display`).",
        ],
        "examples": [("--json", "Two monitors: the left one plain, the primary one on the right with a panel at its "
                                "foot (`area` leaves its 40 pixels out)."),
                     ("", "The same, for a person: a line a screen.")],
    },
    "place": {
        "summary": "Says where camera windows are, or puts them: in a grid on a screen, at an exact place, with a "
                   "zoomed region, fullscreen, in front. The reply is where each window really is afterwards and "
                   "what it overlaps. Of the command line alone, with `screens`.",
        "http": None,
        "mcp": "Windows are arranged at the computer that shows them (`sara place`).",
        "params": [
            ID_MANY.but(meaning="Camera ids; without one, every camera that has a window. They take a grid's cells "
                                "in the order named."),
            P("screen", "screen", "The monitor of `--grid` or of `--fullscreen on`, by its number in `sara "
                                  "screens` (left to right, then top to bottom). Without `--grid` (and without "
                                  "`--fullscreen`) the cameras get the grid that suits their number (one camera: "
                                  "as large as the area allows).",
              default="primary", word="S"),
            P("grid", "cells", "Lay a grid of C columns and R rows on the screen's `area`; the cameras take its "
                               "cells in reading order (left to right, then down), from `--cell`.", word="CxR"),
            P("cell", "int", "The first camera's cell, counted from 1 in reading order (`--grid 3x2 --cell 5`: the "
                             "middle of the lower row); the others take the free cells after it.", default=1, low=1,
              high=10000, word="N"),
            P("span", "cells", "The first camera takes a block of C x R cells from its cell (`--grid 3x3 --span "
                               "2x2`: one large window over cells 1, 2, 4, 5); the others take the free cells after "
                               "it.", word="CxR"),
            P("fill", "flag", "Each window takes its whole cell (the cells divide the area exactly). Without it "
                              "each window has the shape of what it shows."),
            P("gap", "int", "Free pixels between neighbours and to the area's edges (0: edge to edge).", default=0,
              low=0, high=1000, word="PX"),
            P("geometry", "geometry", "One window exactly there: its left edge, top edge, width and height, in "
                                      "the logical pixels of `sara screens`; the text of the reply's `geometry` "
                                      "and of a layout.", word="x,y,w,h"),
            P("zoom", "region", "Each window shows this region of its picture (`0,0,1,1`: the whole), keeping its "
                                "place and size (the region fills it): the text `look --zoom` takes, so a region "
                                "chosen on a still goes here unchanged."),
            P("fullscreen", "choice", "on: fullscreen on its screen (or `--screen`'s); off: back to its geometry. "
                                      "Never a toggle.", choices=["on", "off"]),
            P("front", "flag", "Raise the windows above other windows, where the desktop lets a program; no focus "
                               "is taken."),
            P("dry", "flag", "Say where the windows would go (`step` dry), move nothing."),
            JSON,
        ],
        "rules": [("not_with", "geometry", "grid", "screen", "cell", "span", "fill", "gap", "fullscreen"),
                  ("one_camera", "geometry"),
                  ("not_with", "fullscreen", "grid", "cell", "span", "fill", "gap"),
                  ("group_needs", ("cell", "span", "fill", "gap"), ("grid", "screen"))],
        "reply": "One line per camera, in the order named (else cameras.ini's).",
        "fields": [
            OK, CAMERA,
            F("step", "string", "read: nothing was asked to change, the fields say where it is. placed: done; the "
                                "fields are the window as it is now, asked of it after the move (not what was "
                                "asked for). dry: nothing done (`--dry`); the fields are what the call would set."),
            F("geometry", "string", "x,y,w,h of the window; while it is fullscreen, maximized, minimized or hidden its "
                                    "normal place, where it returns to."),
            F("zoom", "string", "The region of its picture it shows, rx,ry,rw,rh; `0,0,1,1` the whole picture."),
            F("screen", "integer", "The screen its centre is on; null where it is on none.", null=True),
            F("state", "string", "normal, fullscreen, maximized, minimized, or hidden: not shown and not minimized, "
                                 "on another workspace. A placement shows a minimized window again (`--zoom` alone "
                                 "does not); a hidden one is moved where asked and stays on its workspace."),
            F("grid", "string", "The grid it was placed by (CxR, also one `--screen` chose); null without one.",
              null=True),
            F("cells", "list of integer", "The grid's cells it took (several with `--span`); empty without a grid."),
            F("overlaps", "list of string", "The other camera windows it overlaps now, after the whole call (which "
                                            "one is in front is not known; minimized and hidden ones count for "
                                            "none): empty everywhere means none covers another."),
            F("notes", "list of string", "What was done in place of what was asked, and why: the window manager "
                                         "gave another place (asked and got), a place moved onto a screen, "
                                         "fullscreen left for the move, a minimized window shown again, a window "
                                         "not of its picture's shape; usually empty."),
        ],
        "errors": ["unknown_camera", "bad_parameter", "not_running", "no_window", "timeout", "failed"],
        "notes": [
            "**A person's words.** \"Three by two on the left monitor\": `sara screens --json` (the left one is 1), "
            "then `sara place a b c d e f --screen 1 --grid 3x2 --json`. \"The kitchen large, the rest small\": "
            "`sara place kitchen a b c d e --screen 1 --grid 3x3 --span 2x2 --json` (kitchen takes cells 1, 2, 4, "
            "5; the others 3, 6, 7, 8, 9; `cells` says which). \"All of them on the right monitor\": "
            "`sara place --screen 2 --json`. \"Zoom in on the shelf\": `sara look ID --json`, choose the region on "
            "the still, then `sara place ID --zoom rx,ry,rw,rh`. \"A little larger, more to the right, swap these "
            "two\": read `geometry` (`sara place ID --json`), change the numbers, give them back with "
            "`--geometry`, one window a call.",
            "**As it was, and the launcher.** Before rearranging windows a person arranged, keep their arrangement "
            "with `sara layout save NAME` (the open windows' places and zooms, written to `NAME.json` in "
            "Sara's layouts folder); `sara layout apply NAME` moves the open windows back there, `sara layout list` names "
            "the saved ones. These and `sara start ID ...` (starts a camera with its window), `sara stop ID ...` "
            "(ends the camera), `sara show ID ...` (a window on a camera that runs without one) and `sara hide ID ...` "
            "(the window off the screen, the camera runs on) are the launcher's commands: run them as written here; "
            "they print lines for people, take no `--json` (exit code 0 when done) and have no page of their own (`sara --help` lists them all). Start a camera only when the person asked for that camera's "
            "window, and stop only one they named. Windows also remember their own place and zoom across "
            "restarts.",
            "**The shape.** Without `--fill` a window has the shape of what it shows (its zoomed region, else the "
            "whole picture): the cells get the shape most of the cameras have, the block of cells is centred on the "
            "area, and a camera of another shape is as large as fits its cell, centred in it. A window of another "
            "shape than its picture (`--fill`, `--geometry`) shows more of the picture around a zoomed region, or "
            "bars beside the whole picture; `--zoom` then chooses what is seen.",
            "**Coordinates** are logical pixels, those of `sara screens`: on macOS and Windows a monitor left of or "
            "above the primary one has negative `x` or `y`. A window that would be on no screen is moved onto the "
            "nearest one (`notes`). `area` leaves panels out; a window may still be put over them with `--geometry`.",
            "**What may differ.** The window manager has the last word: a window can end elsewhere or larger than "
            "asked (its smallest size is 96x54), and `notes` then says what was asked and what it got. On GNOME and "
            "KDE under Wayland Sara's windows run under XWayland so that they can be placed; a window started as a "
            "native Wayland window there cannot set its own position (a note says so). `--front` is a request the "
            "desktop may refuse.",
            "**From any shell.** Running windows are reached from any shell of the same user, also an ssh login or "
            "an agent's shell without the desktop's variables; only opening a window needs the display "
            "(`DISPLAY=:0 sara start ID` on X11). A camera that does not run answers `not_running`: its window is "
            "placed once it runs (`sara start ID`). One started a moment ago is waited for until it answers, and "
            "for a grid until its first picture has come (5 s at most), so that its window has its picture's "
            "shape.",
        ],
        "examples": [("--json", "Where the windows are: as a person left them, two of them over each other."),
                     ("kitchen hall garden garage office entrance --screen 1 --grid 3x2 --json",
                      "Six windows three by two on the left monitor; `office` has a picture of another shape, so its "
                      "window is narrower, centred in its cell."),
                     ("kitchen hall garden garage --screen 2 --grid 3x3 --span 2x2 --gap 8 --dry",
                      "The kitchen large and three beside and under it on the right monitor, 8 pixels apart: what "
                      "it would do (for a person)."),
                     ("garage --zoom 0.5,0.4,0.5,0.6 --front --json", "The lower right part of the garage's "
                                                                      "picture, its window in front."),
                     ("porch gate", "A camera that does not run, and one that runs without a window (for a person).")],
    },
}

# The objects a reply can hold, those of the replies of the command line alone too (`still`, `missing` of
# `look --together`): OBJECTS alone are the doors' (the OpenAPI document's schemas, the table they serve).
ALL_OBJECTS = dict(OBJECTS)
for _c in COMMANDS.values():
    ALL_OBJECTS.update(_c.get("cli", {}).get("objects", {}))

ORDER = ("cameras", "events", "samples", "look", "clip", "stream", "note", "keep", "screens", "place")
HTTP_COMMANDS = tuple(c for c in ORDER if COMMANDS[c]["http"])     # the others are of the command line alone


# ---------------------------------------------------------------------- reading a request

def param(cmd, name):
    for p in COMMANDS[cmd]["params"]:
        if p.name == name:
            return p
    return None


def params(cmd, remote=False):
    """A command's parameters; `remote`: as the doors' manual and table list them (without the local ones)."""
    return [p for p in COMMANDS[cmd]["params"] if not (remote and p.local)]


def rules(cmd, remote=False):
    """A command's rules; `remote`: without those of an option the doors leave out."""
    return [r for r in COMMANDS[cmd]["rules"] if not (remote and param(cmd, r[1]) is not None and param(cmd, r[1]).local)]


def cli_part(cmd, remote=False):
    """What the command line alone adds to a command (its "cli": a reply of its own, notes, examples); {} where
    nothing, and for the doors."""
    return {} if remote else COMMANDS[cmd].get("cli", {})


def notes(cmd, remote=False):
    return COMMANDS[cmd]["notes"] + cli_part(cmd, remote).get("notes", [])


def examples(cmd, remote=False):
    """A command's examples, (arguments, why): those of the command line alone too unless `remote`."""
    return COMMANDS[cmd]["examples"] + cli_part(cmd, remote).get("examples", [])


def reply_fields(cmd, reply):
    """The fields a reply of `cmd` has by the table: a failure's, the command's, or those of its reply of the
    command line alone (`look --together`), which its own field marks."""
    extra = cli_part(cmd)
    if not reply.get("ok"):
        return ENVELOPE + FAILURE + [f for f in extra.get("failure", []) if f.name in reply]
    if extra and extra["mark"] in reply:
        return extra["fields"]
    return COMMANDS[cmd]["fields"]


def flag_text(p):
    return p.cli or p.name


def rule_text(cmd, rule, remote=False):
    """A rule between options as one sentence (the manual's and the error message's; `remote`: as the doors' manual
    says it, without the options of the command line alone that they leave out)."""
    kind, *names = rule
    f = lambda n: f"`{flag_text(param(cmd, n))}`"      # noqa: E731
    if kind == "one_of":
        return f"Give {f(names[0])} or {f(names[1])}, not both."
    if kind == "needs":
        return f"{f(names[0])} needs {f(names[1])}."
    if kind == "order":
        return f"{f(names[0])} comes before {f(names[1])}."
    if kind == "one_camera":                    # (names: the option, and one that lets it take several)
        but = "" if len(names) < 2 or remote and param(cmd, names[1]).local else f" (any number with {f(names[1])})"
        return f"{f(names[0])} takes one camera id{but}."
    if kind == "only_as":
        return f"{f(names[0])} is for " + " and ".join(f"`--as {v}`" for v in names[1:]) + "."
    if kind == "needs_any":
        return f"{f(names[0])} needs " + " or ".join(f(n) for n in names[1:]) + "."
    if kind == "apart":                         # (names: the two, and why)
        return f"{f(names[0])} does not go with {f(names[1])}: {names[2]}."
    if kind == "not_with":                      # (names: one, and those it does not go with)
        return f"{f(names[0])} does not go with " + _either([f(n) for n in names[1:]], "or") + "."
    if kind == "group_needs":                   # (names: those that need, and those one of which they need)
        return _either([f(n) for n in names[0]], "and") + " need " + _either([f(n) for n in names[1]], "or") + "."
    raise ValueError(kind)


def _either(words, conj):
    """`a`, `b` or `c`."""
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + f" {conj} {words[-1]}"


def failure(code, message, camera=None, hint=None, **facts):
    """A reply that says why there is nothing: the envelope with a code of ERRORS."""
    if code not in ERRORS:
        raise ValueError(f"not an error code of the table: {code}")
    return {"ok": False, "camera": camera, "error": code, "message": message, "hint": hint, **facts}


def exit_code(replies):
    """0 when every reply is ok; 2 when one says the request itself is wrong; else 1."""
    codes = [ERRORS[r["error"]][0] for r in replies if r and not r.get("ok")]
    return max(codes) if codes else 0


def _bad(cmd, message):
    return failure("bad_parameter", message, hint=f"sara api {cmd}")


def _value(cmd, p, text, now):
    """The value of parameter p from its text -> (value, None) or (None, failure)."""
    name = f"`{flag_text(p)}`"
    if p.type == "flag":
        if text not in (None, True, "", "1", "true", "yes"):
            return None, _bad(cmd, f"{name} takes no value.")
        return True, None
    if text is None or text is True or text == "":
        return None, _bad(cmd, f"{name} needs a value ({p.range_text() or p.type}).")
    text = str(text)
    if p.type == "when":
        from .util import parse_when
        try:
            t = parse_when(text, now)
        except ValueError as e:
            return None, _bad(cmd, f"{name}: {e}.")
        return (now if t is None and p.name != "at" else t), None
    if p.type in ("int", "float"):
        try:
            v = int(text) if p.type == "int" else float(text)
            if not (p.low <= v <= p.high) or v != v:
                raise ValueError
        except ValueError:
            return None, _bad(cmd, f"{name} takes a{'' if p.type == 'float' else ' whole'} number from {p.low:g} "
                                   f"to {p.high:g}, not {text!r}.")
        return v, None
    if p.type == "choice":
        if text not in p.choices:
            return None, _bad(cmd, f"{name} is {' or '.join(p.choices)}, not {text!r}.")
        return text, None
    if p.type == "kinds":
        kinds = [k.strip() for k in text.split(",") if k.strip()]
        word = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
        if not p.many:
            if len(kinds) != 1 or not word.match(kinds[0]):
                return None, _bad(cmd, f"{name} is one word of lower-case letters a-z, digits and _, beginning with "
                                       f"a letter, 32 characters at most (`plate`), not {text[:40]!r}.")
            if kinds[0] in OWN_KINDS:
                return None, _bad(cmd, f"{name} {kinds[0]!r} is one of Sara's own kinds ({', '.join(OWN_KINDS[:-1])}"
                                       f"; `note` means every note): a note takes a word of its own, such as `plate` "
                                       f"or `fox`.")
            return kinds[0], None
        if not kinds or not all(word.match(k) for k in kinds):
            return None, _bad(cmd, f"{name} takes some of {','.join(p.choices)} or a note's kind (lower-case words), "
                                   f"comma-separated, not {text[:40]!r}.")
        return kinds, None
    if p.type == "text":
        if len(text) > p.high:
            return None, _bad(cmd, f"{name} is {p.high:g} characters at most, not {len(text)}.")
        return text, None
    if p.type == "json":
        return text, None
    if p.type == "region":
        from .util import parse_zoom
        z = parse_zoom(text)
        if z is None:
            return None, _bad(cmd, f"{name} is rx,ry,rw,rh, fractions of the picture from 0 to 1 "
                                   f"(0.5,0.5,0.5,0.5 is the lower right quarter), not {text!r}.")
        return region_text(z), None
    if p.type == "cells":
        from .util import parse_cells
        cr = parse_cells(text)
        if cr is None:
            return None, _bad(cmd, f"{name} is CxR, columns x rows from 1 to 100 (`3x2`: three columns, two rows), "
                                   f"not {text!r}.")
        return f"{cr[0]}x{cr[1]}", None
    if p.type == "geometry":
        from .util import parse_geom, geom_text
        g = parse_geom(text)
        if g is None:
            return None, _bad(cmd, f"{name} is x,y,w,h in whole pixels, the width and height above 0 "
                                   f"(`0,0,1280,720`), not {text!r}.")
        return geom_text(g), None
    if p.type == "screen":
        if not re.fullmatch(r"[\w .:\\-]{1,64}", text):
            return None, _bad(cmd, f"{name} is a screen's number from 1, its name or `primary` (`sara screens`), not "
                                   f"{text[:40]!r}.")
        return text, None
    if p.type == "path":
        if p.suffixes and not text.lower().endswith(tuple(p.suffixes)):
            return None, _bad(cmd, f"{name} names a {' or '.join(p.suffixes)} file, not {text!r}.")
        return text, None
    raise ValueError(p.type)


def region_text(z):
    """(rx, ry, rw, rh) -> "rx,ry,rw,rh", four decimals at most."""
    return ",".join(f"{round(float(v), 4):g}" for v in z)


def parse(cmd, pairs, now=None, door="cli", params=None):
    """The request of one of the five commands from (name, text) pairs, as the command line and a query string
    both give them -> (values, None) or (None, a bad_parameter failure).  values: {name: value} for what was
    given and the defaults, "camera" a list of ids.  `door`: "cli", "http" or "mcp" (options for one door alone
    are refused at the other); `params`: the parameters as that door takes them (a tool's: tool_params), else the
    table's."""
    now = time.time() if now is None else now
    spec = COMMANDS[cmd]
    params = spec["params"] if params is None else params
    by_name = {p.name: p for p in params}
    given, ids, texts = {}, [], {}
    for name, text in pairs:
        p = by_name.get(name)
        if p is None and name == "camera" and door == "cli":
            return None, _bad(cmd, f"sara {cmd} takes no camera id, not {str(text)[:40]!r}; it takes "
                                   + ", ".join(f"`{flag_text(q)}`" for q in params) + ".")
        if p is None:
            if door != "cli":
                known = ", ".join(f"`{q.name}`" for q in params if q.http) or "nothing"
            else:
                ids = ["one ID (a plain word)" if q.required else "IDs (plain words)" for q in params
                       if q.type == "camera"]
                known = ", ".join(ids + [f"`{flag_text(q)}`" for q in params if q.type != "camera"])
            what = f"`{name}`" if door != "cli" else f"`{name if str(name).startswith('-') else '--' + name}`"
            return None, _bad(cmd, f"sara {cmd} does not know {what}; it takes {known}.")
        if p.type == "camera":
            if door != "cli" and text is not None and str(text).startswith("-"):
                return None, _bad(cmd, f"{text!r} is not a camera id.")
            ids.append(str(text))
            continue
        if door != "cli" and not p.http:
            return None, _bad(cmd, f"`{flag_text(p)}` is for the command line alone.")
        v, bad = _value(cmd, p, text, now)
        if bad:
            return None, bad
        given[name] = v
        texts[name] = str(text).strip()
    idp = by_name.get("camera")
    if idp is not None:
        if idp.required and len(ids) != 1:
            return None, _bad(cmd, f"sara {cmd} takes one camera id" + (f", not {len(ids)}." if ids else "."))
        given["camera"] = ids
    for p in params:
        if p.required and p.type != "camera" and given.get(p.name) is None:
            return None, _bad(cmd, f"sara {cmd} needs `{flag_text(p)}` ({p.range_text()}).")
    for rule in spec["rules"]:
        kind, *names = rule
        a = given.get(names[0])
        broken = False
        if kind in ("one_of", "apart"):
            broken = a is not None and given.get(names[1]) is not None
        elif kind == "needs":
            broken = a is not None and given.get(names[1]) is None
        elif kind == "order":
            b = given.get(names[1])
            broken = a is not None and b is not None and a > b
        elif kind == "one_camera":
            broken = a is not None and len(ids) != 1 and not (len(names) > 1 and given.get(names[1]))
        elif kind == "only_as":
            broken = a is not None and given.get("as", param(cmd, "as").default) not in names[1:]
        elif kind == "needs_any":
            broken = a is not None and all(given.get(n) is None for n in names[1:])
        elif kind == "not_with":
            broken = a is not None and any(given.get(n) is not None for n in names[1:])
        elif kind == "group_needs":
            broken = (any(given.get(n) is not None for n in names[0])
                      and all(given.get(n) is None for n in names[1]))
        if broken:
            text = rule_text(cmd, rule)
            if kind == "order":
                # how the two were read: a time of day that is still to come is yesterday's (`--to 18:05` at 18:03)
                text = f"{text} They were read as {moment(a)['time']} and {moment(b)['time']}."
                if (re.fullmatch(r"\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?", texts.get(names[1], ""))
                        and time.localtime(b)[:3] != time.localtime(now)[:3]):
                    text += (f" A time of day that is still to come is yesterday's: leave "
                             f"`{flag_text(param(cmd, names[1]))}` out for now.")
            return None, _bad(cmd, text)
    values = Values(given)
    values.given = frozenset(given) - {"camera"}
    for p in params:
        if p.name not in values and p.default is not None and p.type != "camera":
            if p.type == "when":
                v = None if p.default == "now" else _value(cmd, p, p.default, now)[0]
                if v is not None:
                    values[p.name] = v
            else:
                values[p.name] = p.default
    for p in spec["params"]:                    # (one a door leaves out is there too: not given)
        values.setdefault(p.name, False if p.type == "flag" else None)
    return values, None


def cli_pairs(cmd, tokens):
    """A command line's words -> (name, text) pairs: words that do not begin with '-' and are no option's value
    are camera ids; `--name value`, `--name=value`, `-o value`; a flag has no value."""
    by_cli = {p.cli: p for p in COMMANDS[cmd]["params"] if p.cli}
    pairs, i = [], 0
    tokens = list(tokens)
    while i < len(tokens):
        t = tokens[i]
        i += 1
        if t == "--":
            pairs += [("camera", x) for x in tokens[i:]]
            break
        if not t.startswith("-") or t == "-":
            pairs.append(("camera", t))
            continue
        name, eq, text = t.partition("=")
        p = by_cli.get(name)
        if p is None:
            pairs.append((name, text if eq else None))
            continue
        if p.type == "flag":
            pairs.append((p.name, text if eq else None))
        elif eq:
            pairs.append((p.name, text))
        elif i < len(tokens):
            pairs.append((p.name, tokens[i]))
            i += 1
        else:
            pairs.append((p.name, None))
    return pairs


def parse_cli(cmd, tokens, now=None):
    return parse(cmd, cli_pairs(cmd, tokens), now)


def wants_json(cmd, tokens):
    """Did the command line ask for JSON?  (Also when the rest of it is wrong: its error comes as JSON then.)"""
    return any(name == "json" for name, _ in cli_pairs(cmd, tokens))


def parse_query(cmd, query, camera=None, now=None):
    """An HTTP request's query string (and the camera id of its path) -> the same as parse_cli."""
    from urllib.parse import parse_qsl
    try:
        pairs = parse_qsl(query or "", keep_blank_values=True, strict_parsing=bool(query))
    except ValueError:
        return None, _bad(cmd, f"the query {query!r} cannot be read.")
    if camera is not None:
        if any(name == "camera" for name, _ in pairs):
            return None, _bad(cmd, f"the camera is named in the path ({http_path(cmd, '{camera}')}), not in the "
                                   f"query.")
        pairs = [("camera", camera)] + pairs
    return parse(cmd, pairs, now, door="http")


# ---------------------------------------------------------------------- the same over HTTP

def http_path(cmd, camera=None):
    """`/v1/cameras/gate/look`: where a command is asked over HTTP (`{camera}` filled in where given)."""
    from urllib.parse import quote
    path = HTTP_PREFIX + COMMANDS[cmd]["http"][1]
    return path if camera is None else path.replace("{camera}", camera if camera == "{camera}" else
                                                    quote(camera, safe=""))


def http_request(cmd, words):
    """A command line's words of `cmd` -> the same request over HTTP, `GET /v1/...?...`; None where it has a part
    HTTP does not take."""
    from urllib.parse import quote
    if not COMMANDS[cmd]["http"]:
        return None                             # (a command of the command line alone)
    pairs = cli_pairs(cmd, words)
    ids = [v for n, v in pairs if n == "camera"]
    camera = None
    if "{camera}" in COMMANDS[cmd]["http"][1]:
        if len(ids) != 1:
            return None                         # over HTTP these ask one camera a request
        camera, ids = ids[0], ids[1:]
    query = [("camera", i) for i in ids]
    for name, text in pairs:
        p = param(cmd, name)
        if name == "camera":
            continue
        if p is None or not p.http:
            return None
        query.append((name, "1" if p.type == "flag" else text))
    q = "&".join(f"{n}={quote(str(v), safe=':,')}" for n, v in query)
    return f"{COMMANDS[cmd]['http'][0]} {http_path(cmd, camera)}" + (f"?{q}" if q else "")


def http_hint(hint):
    """A failure's hint (`sara look gate --at 1797062280.0`) as the request over HTTP that would work."""
    if str(hint or "").startswith(("GET ", "POST ")):
        return hint
    words = str(hint or "").split()
    if len(words) < 2 or words[0] != "sara" or "..." in words:
        return None
    if words[1] == "api":
        return f"GET {HTTP_PREFIX}/manual" + (f"/{words[2]}" if len(words) > 2 and words[2] in REMOTE_PAGES
                                              else "")
    if words[1] not in COMMANDS:
        return None
    return http_request(words[1], words[2:])


def http_status(replies):
    """The status of an HTTP reply of these lines: 200 when one is ok (each line says its own); else the first
    failure's, a request that is wrong (exit 2) before a camera that gave nothing."""
    bad = [r for r in replies if r and not r.get("ok")]
    if not replies or len(bad) < len(replies) and not any(ERRORS[r["error"]][0] == 2 for r in bad):
        return 200
    return ERRORS[sorted(bad, key=lambda r: -ERRORS[r["error"]][0])[0]["error"]][1]


# ---------------------------------------------------------------------- checking a reply against the table

def _type_ok(value, type_, null, problems, where):
    if value is None:
        if not null:
            problems.append(f"{where} is null")
        return
    if type_.startswith("list of "):
        if not isinstance(value, list):
            problems.append(f"{where} is not a list")
            return
        for i, v in enumerate(value):
            _type_ok(v, type_[8:], False, problems, f"{where}[{i}]")
        return
    if type_ in ALL_OBJECTS:
        if not isinstance(value, dict):
            problems.append(f"{where} is not an object")
            return
        problems += check_fields(value, ALL_OBJECTS[type_], where, event=type_ == "event")
        return
    ok = {"string": lambda v: isinstance(v, str), "boolean": lambda v: isinstance(v, bool),
          "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
          "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
          "object": lambda v: isinstance(v, dict)}[type_](value)
    if not ok:
        problems.append(f"{where} is {type(value).__name__}, not {type_}")


def _event_has(field, rec):
    """Does an event record of this kind and state carry this field (EVENT's `kinds`)?"""
    if not field.kinds:
        return True
    kind, state = rec.get("kind"), rec.get("state")
    note = "by" in rec and kind not in OWN_KINDS
    for k in field.kinds.split(", "):
        if k == "end records" and state == "end" or k == "notes" and note:
            return True
        words = k.split()
        if words[0] == kind and (len(words) == 1 or words[1] == state):
            return True
    return False


def check_fields(obj, fields, where="reply", event=False, searched=True, http=False, line=None, counted=False):
    """What is wrong with an object by its fields: one that is not in the table, one that is missing, a type.
    `line`: FIRST_LINE or LAST_LINE of a stream; `counted`: a search with --count."""
    problems = [f"{where}.{k} is not in the table" for k in obj if k not in {f.name for f in fields}]
    for f in fields:
        if event:
            expected = _event_has(f, obj)
        elif f.door:
            expected = http == (f.door == "http")
        elif f.when == SEARCHED:
            expected = searched
        elif f.when == LISTED:
            expected = not counted
        elif f.when == COUNTED:
            expected = counted
        elif f.when in (FIRST_LINE, LAST_LINE):
            expected = line == f.when
        else:
            expected = None if f.optional else True
        if f.name not in obj:
            if expected:
                problems.append(f"{where}.{f.name} is missing")
            continue
        if expected is False:
            problems.append(f"{where}.{f.name} does not belong here")
        _type_ok(obj[f.name], f.type, f.null, problems, f"{where}.{f.name}")
    return problems


def check_reply(cmd, reply, searched=True, http=False):
    """What is wrong with a reply of `cmd` by the table: [] when nothing.  `http`: a reply over HTTP (its fields
    of that door, and the errors any request there can get)."""
    if not isinstance(reply, dict):
        return ["the reply is not an object"]
    if reply.get("ok") is False:
        problems = check_fields(reply, reply_fields(cmd, reply))
        if reply.get("error") not in COMMANDS[cmd]["errors"] + (list(HTTP_ERRORS) if http else []):
            problems.append(f"error {reply.get('error')!r} is not one of sara {cmd}'s errors")
        return problems
    line = (LAST_LINE if "ended" in reply else FIRST_LINE) if cmd == "stream" else None
    return check_fields(reply, reply_fields(cmd, reply), searched=searched, http=http, line=line,
                        counted=cmd == "events" and "counts" in reply)


# ---------------------------------------------------------------------- the table as JSON

def table(remote=False):
    """The table itself: what `sara api --json` prints; with `remote` what `GET /v1` gives, without the commands
    of the command line alone and their errors."""
    return {
        "api": API,
        "vocabulary": [{"term": t, "meaning": m} for t, m in VOCABULARY],
        "envelope": [f.as_dict() for f in ENVELOPE],
        "failure": [f.as_dict() for f in FAILURE],
        # (an error whose http is None comes from a command of the command line alone)
        "errors": [{"error": c, "exit": None if c in HTTP_ONLY else e, "http": h, "meaning": m}
                   for c, (e, h, m) in errors(remote)],
        "http": {"manual": f"GET {HTTP_PREFIX}/manual", "table": f"GET {HTTP_PREFIX}",
                 "openapi": f"GET {HTTP_PREFIX}/openapi.json", "files": f"GET {HTTP_FILES}NAME",
                 "token": "header Authorization: Bearer TOKEN", "errors_of_every_request": list(HTTP_ERRORS),
                 "at_once": HTTP_AT_ONCE},
        "objects": {k: [f.as_dict() for f in v] for k, v in OBJECTS.items()},
        "commands": {c: {"summary": COMMANDS[c]["summary"], "cli": synopsis(c, remote),
                         "http": (f"{COMMANDS[c]['http'][0]} {HTTP_PREFIX}{COMMANDS[c]['http'][1]}"
                                  if COMMANDS[c]["http"] else None),
                         "params": [p.as_dict() for p in params(c, remote)],
                         "rules": [rule_text(c, r, remote) for r in rules(c, remote)],
                         "reply": COMMANDS[c]["reply"],
                         "fields": [f.as_dict() for f in COMMANDS[c]["fields"]],
                         **_cli_table(c, remote),
                         "errors": COMMANDS[c]["errors"], "notes": notes(c, remote),
                         "examples": [{"cli": f"sara {c} {a}".strip(), "why": why, "output": example_output(c, a)}
                                      for a, why in examples(c, remote)]}
                     for c in commands(remote)},
        "http_examples": [{"request": http_example_key(ex), "token": ex[2] != "no token", "why": ex[1],
                           **({"form": dict(ex[3])} if len(ex) > 3 else {}),
                           "output": EXAMPLES.get(http_example_key(ex))} for ex in HTTP_EXAMPLES],
    }


def _cli_table(cmd, remote):
    """The reply of the command line alone in the table (`sara api --json`; the doors' has none)."""
    extra = cli_part(cmd, remote)
    if not extra:
        return {}
    return {"cli_reply": {"when": flag_text(param(cmd, extra["when"])), "reply": extra["reply"],
                          "fields": [f.as_dict() for f in extra["fields"]],
                          "failure": [f.as_dict() for f in extra["failure"]],
                          "objects": {k: [f.as_dict() for f in v] for k, v in extra["objects"].items()}}}


# ---------------------------------------------------------------------- the manual

def synopsis(cmd, remote=False):
    """`sara look [ID ...] [--at WHEN] ...`: the command's line (`remote`: as the doors' manual has it)."""
    return " ".join(_synopsis_parts(cmd, remote))


def _synopsis_parts(cmd, remote=False):
    parts = [f"sara {cmd}"]
    for p in params(cmd, remote):
        if p.type == "camera":
            parts.append("ID" if p.required else "[ID ...]")
            continue
        word = p.word or {"when": "WHEN", "int": p.name.upper(), "float": p.name.upper(), "region": "rx,ry,rw,rh",
                "path": "FILE" if p.name == "o" else "DIR", "kinds": "KIND,..." if p.many else "KIND",
                "choice": "|".join(p.choices or []), "text": p.name.upper(), "json": "JSON"}.get(p.type)
        if p.name == "wait":
            word = "S"
        text = p.cli if p.type == "flag" else f"{p.cli} {word}"
        parts.append(text if p.required else f"[{text}]")
    return parts


def usage(indent=2, width=118):
    """The lines of `sara -h` for these commands: each one's line, wrapped, and what it gives."""
    import textwrap
    out = []
    for c in ORDER:
        line = " " * indent
        for part in _synopsis_parts(c):
            if len(line) + len(part) + 1 > width and line.strip():
                out.append(line.rstrip())
                line = " " * (indent + 12)
            line += part + " "
        out.append(line.rstrip())
        out += textwrap.wrap(short(c), width,
                             initial_indent=" " * (indent + 12), subsequent_indent=" " * (indent + 12))
    out.append(" " * indent + "sara api [PAGE] [--all | --json | --openapi]  these commands' manual, for programs "
                              "and AI agents: its core, a command's page, all (docs/agents.md)")
    out.append(" " * indent + "sara serve [--bind ADDRESS] [--port PORT] [--cert FILE --key FILE] [--notes]  the same "
                              "but screens and place, over HTTP (REST and MCP), for an agent elsewhere")
    out.append(" " * indent + "sara mcp [--notes]".ljust(41) + "the reading commands as MCP tools, for an AI app on "
                              "this computer")
    return "\n".join(out)


def _md(text):
    return str(text).replace("|", "\\|")


# The manual in two tiers.  Every reader pays every line it reads at every start, so `sara api` prints the core
# (what Sara is, every command's whole synopsis, the words, replies and errors, a way of working, the limits) and
# `sara api CMD` a command's page (its options, reply fields, errors, notes and examples), read before the
# command's first use.  `sara api --all` (docs/agents.md) is the core and the pages one after the other, and each
# sentence is in one of them alone (tests/test_api.py proves it): a thing said for every command is said once, in
# the core, and a page lists what the core says only by name.
PAGES = ORDER + ("http", "mcp")
REMOTE_PAGES = HTTP_COMMANDS + ("http", "mcp")  # the pages a door serves: `sara serve`'s and `sara mcp`'s manual


def commands(remote=False):
    """The commands of the manual: all, or (`remote`) those a door serves."""
    return HTTP_COMMANDS if remote else ORDER


def pages(remote=False):
    return REMOTE_PAGES if remote else PAGES


def errors(remote=False):
    """ERRORS' items; with `remote` without the codes of the command line alone (no HTTP status, not the server's)."""
    return [(c, v) for c, v in ERRORS.items() if not remote or v[1] is not None or c in HTTP_ONLY]
CORE_RULES = (("order", "from", "to"), ("one_of", "o", "dir"), ("one_of", "at", "from"), ("needs", "to", "from"))
                                                # rules of several commands: said in the core, once
CORE_PARAMS = (ID_MANY, ID_ONE, TO, JSON)       # these very objects: the core's words say them (camera, from/to)
OBJECT_OF = {"cameras": "held", "events": "event", "samples": "sample"}     # an object's table: on this page


def short(cmd):
    """A command's summary, its first sentence: the core's line and `sara -h`'s."""
    return COMMANDS[cmd]["summary"].split(". ")[0].rstrip(".") + "."


def shared_fields(remote=False):
    """Reply fields that are the same object in two commands or more (besides `ok` and `camera`): the core says
    what they mean, the pages name them."""
    seen = {}
    for c in commands(remote):
        for f in COMMANDS[c]["fields"]:
            if f not in ENVELOPE:
                seen.setdefault(id(f), [f, 0])[1] += 1
    return [f for f, n in seen.values() if n > 1]


def _param_rows(cmd, remote=False):
    shown = [p for p in params(cmd, remote) if not any(p is q for q in CORE_PARAMS)]
    if not shown:
        return []
    rows = ["| option | values | default | meaning |", "|---|---|---|---|"]
    for p in shown:
        opt = "ID" if p.type == "camera" else f"`{p.cli}`"
        if p.type == "camera" and p.many:
            opt = "ID ..."
        default = "required" if p.required else ("" if p.default is None else f"`{p.default}`")
        door = "" if p.http or not HTTP or not COMMANDS[cmd]["http"] else " (command line alone)"
        rows.append(f"| {opt} | {_md(p.range_text())} | {default} | {_md(p.meaning)}{door} |")
    return rows + [""]


def _field_rows(fields, kinds=False):
    head = "| field | type | meaning |" if not kinds else "| field | type | in | meaning |"
    rows = [head, "|---|---|---|" if not kinds else "|---|---|---|---|"]
    for f in fields:
        t = f.type + (" or null" if f.null else "")
        extra = {SEARCHED: " In a search.", FIRST_LINE: " In the first line.", LAST_LINE: " In the last line."
                 }.get(f.when, "")
        if kinds:
            rows.append(f"| `{f.name}` | {t} | {f.kinds or 'all'} | {_md(f.meaning)}{extra} |")
        else:
            rows.append(f"| `{f.name}` | {t} | {_md(f.meaning)}{extra} |")
    return rows


def _examples(cmd, remote=False):
    out = []
    for args, why in examples(cmd, remote):
        o = example_output(cmd, args)
        out += [f"{why}", "", "```", f"$ sara {cmd} {args}".rstrip()]
        if o is not None:
            out += o.get("stdout", o.get("stderr", "")).rstrip("\n").splitlines()
            if o["exit"]:
                out.append(f"(exit {o['exit']})")
        out += ["```", ""]
    return out


def core_rules(remote=False):
    """The rules several commands share, each once with the commands it binds: the core's sentences."""
    out = []
    for rule in CORE_RULES:
        cmds = [c for c in commands(remote) if rule in COMMANDS[c]["rules"]]
        if cmds:
            out.append(rule_text(cmds[0], rule).rstrip(".") + f" ({', '.join(cmds)}).")
    return " ".join(out)


def frame(cmd, remote=False):
    """The lines a page puts around what the table says: its heading, synopsis and summary's first sentence (the
    core's line of the command), its reply's and errors' lead-ins.  The rest of a page is said there alone."""
    c = COMMANDS[cmd]
    named = [f"`{f.name}`" for f in c["fields"] if any(f is s for s in shared_fields())]
    return {"heading": f"## sara {cmd}", "synopsis": synopsis(cmd, remote), "short": short(cmd),
            "reply": f"**Reply.** {c['reply']}" + (f" Its fields besides the core's ({', '.join(named)}):" if named
                                                   else " Its fields:"),
            "errors": "**Errors:** " + ", ".join(f"`{e}`" for e in c["errors"]) + "."}


def command_text(cmd, level=2, remote=False):
    """A command's page: `sara api CMD`, `sara CMD --help`, `GET /v1/manual/CMD` (`remote`: as the doors serve
    it, without what is of the command line alone and new there)."""
    c = COMMANDS[cmd]
    h = "#" * level
    shared = shared_fields()
    head = frame(cmd, remote)
    out = [head["heading"].replace("## ", h + " "), "", "```", head["synopsis"], "```", "", c["summary"], ""]
    out += _param_rows(cmd, remote)
    own_rules = [r for r in rules(cmd, remote) if r not in CORE_RULES]
    if own_rules:
        out += [" ".join(rule_text(cmd, r, remote) for r in own_rules), ""]
    own = [f for f in c["fields"] if f not in ENVELOPE and not any(f is s for s in shared)]
    out += [head["reply"], ""]
    out += _field_rows(own) + [""]
    if cmd in OBJECT_OF:
        name = OBJECT_OF[cmd]
        out += [f"`{name}`:", ""] + _field_rows(OBJECTS[name], kinds=name == "event") + [""]
    extra = cli_part(cmd, remote)
    if extra:                                   # (`look --together`: a reply of its own, its objects)
        out += [extra["reply"], ""]
        out += _field_rows([f for f in extra["fields"] if f not in ENVELOPE and not any(f is s for s in shared)])
        out += [""]
        for name, fields in extra["objects"].items():
            out += [f"`{name}`:", ""] + _field_rows(fields) + [""]
    out += [head["errors"], ""]
    out += [f"- {n}" for n in notes(cmd, remote)] + ([""] if notes(cmd, remote) else [])
    out += _examples(cmd, remote)
    if cmd in AFTER:
        out += [AFTER[cmd].replace("\n## ", "\n" + h + "# ").replace("## ", h + "# ", 1), ""]
    return "\n".join(out).rstrip("\n") + "\n"


def page(name, remote=False):
    """A page of the manual: a command's, `http` or `mcp` (with `remote`, as a door serves it)."""
    if name in ("http", "mcp"):
        return (http_text() if name == "http" else mcp_text(remote)) + "\n"
    return command_text(name, remote=remote)


INTRO = """\
Sara shows, records and remembers IP cameras on this computer. Each running camera keeps its last minutes of video
in memory, may record to disk, and writes down as it happens what moved, what was loud and when its connection
went. Sara measures sizes and levels; what a picture shows (a person, a fox, the light) is for you to judge, and
what you found you can leave with the camera as a note.

This is the core of the manual, API version {api}. **Before a command's first use, read its page: `sara api CMD`**
(the same text as `sara CMD --help`): what each option and reply field means, its errors, notes and real examples.
`sara api http` is the page for an agent on another machine; `sara api --all` prints the core and every page as one
document, `sara api --json` the table they are made from."""

COMMANDS_AFTER = """\
No command starts, stops or changes a camera (the computer's owner does that), and no reply carries a camera's
address or password. `note` only adds a record. Only a `keep` rule deletes: whole files older than it, and a rule
that would delete files now is confirmed first."""

# The command line's core says more: two commands that arrange windows, which are not offered over HTTP or MCP,
# and that a camera is started by the launcher (`sara start`), which the page `place` describes.
COMMANDS_AFTER_CLI = """\
None of these commands starts, stops or changes a camera (the owner does, with the launcher: `sara start`), and no
reply carries a camera's address or password. `note` only adds a record. Only a `keep` rule deletes: whole files
older than it, and a rule that would delete files now is confirmed first. `screens` and `place` arrange the windows
of running cameras on this computer's monitors: of its command line alone, not over HTTP or MCP."""

WAY = """\
## A way of working, cheapest first

1. `sara cameras --json`: which cameras run, how far back each one's memory (`held`), its recordings
   (`recorded`) and its event files (`events_since`) reach. About 50 ms.
2. `sara events --from WHEN --json`: what happened, with moments. About 50 ms for a day of files. No pictures.
   The latest motion: `sara events ID --kind motion --limit 1 --json` (a `begin` record: it is still going on).
3. `sara samples ID --from WHEN --to WHEN --json`: the numbers of every second around a moment, where an event
   is doubtful or missing.
4. `sara look ID --from WHEN --to WHEN --tiles N --width W --json`: a sheet of stills over an event's stretch,
   one JPEG. 50 ms to 2 s.
5. `sara look ID --at WHEN --zoom rx,ry,rw,rh --json`: one still, a region in the camera's own pixels. 20 to
   600 ms. For a motion event with a `region`: `--at` its `region_at` and `--zoom` its `region` show what moved.
6. `sara clip ID --from WHEN --to WHEN --as keys --json`: video, made small. 0.2 to 1 s for five minutes;
   `--as copy` is exact and large, `--as video` full motion and slower.

To be woken by what happens next: `sara events ID --wait S --json` in the background ends with the first new
record (page `events`, "Being woken").

A JPEG or a video's picture of W x H pixels costs a model about W x H / 784 tokens (1280x720: about 1200;
640x360: about 300; a sheet is one picture). Read the file a reply's `path` names (over HTTP: GET its `url`);
ask for the width that is enough, and for `--zoom` where a detail matters. An event's `from` and `to` go straight
into `look` and `clip` as `--from` and `--to`, as numbers (`t`).

Memory reaches back minutes or less (`held`), event files days, and a camera that records has its recordings
(`recorded`): there an event of last night can still be seen, from the files (`source`), as fast as from memory
for a still, where `recorded` reaches back that far. A camera that does not record can show an event only while
memory holds it: look at a fresh event at once, and ask `events` for the stretch since your last question rather
than for hours."""

# The command line's way of working has a step more, every camera in one picture (`look --together`, which the
# doors do not offer), and two more facts on what a picture costs; the doors serve WAY as it was (way(remote)).
WAY_TOGETHER = """\
4. `sara look --together --json`: every running camera in one JPEG, each still with its id: one picture to read,
   not one per camera; then `look ID` at the one that matters."""
COST = """\
ask for the width that is enough, and for `--zoom` where a detail matters. An event's `from` and `to` go straight
into `look` and `clip` as `--from` and `--to`, as numbers (`t`)."""
COST_CLI = """\
ask for the width that is enough, and for `--zoom` where a detail matters. A model shrinks a picture larger than
its limit first (Claude's models: one to four million pixels): beyond it a wider `--width` shows no more, `--zoom`
does. A still under about 200 pixels wide shows little: fewer stills, or a wider sheet. An event's `from` and
`to` go straight into `look` and `clip` as `--from` and `--to`, as numbers (`t`)."""


def way(remote=False):
    """The core's way of working: the command line's, or (`remote`) the doors'."""
    if remote:
        return WAY
    assert COST in WAY and "\n4. `sara look ID --from" in WAY, "WAY changed: way() needs its new text"
    text = WAY.replace(COST, COST_CLI)
    for n, start in ((6, "`sara clip ID"), (5, "`sara look ID --at"), (4, "`sara look ID --from")):
        text = text.replace(f"\n{n}. {start}", f"\n{n + 1}. {start}")
    text = text.replace("\n5. `sara look ID --from", "\n" + WAY_TOGETHER + "\n5. `sara look ID --from")
    return text


ARRANGE = """\
To arrange windows: `sara screens --json` (the monitors), then
`sara place ID ... --screen S --grid CxR --json`; its reply is where each window ended up, and `overlaps` empty
everywhere means none covers another. Before changing a person's arrangement, `sara layout save NAME` (`sara layout
apply NAME` brings it back)."""

HTTP_CORE = """\
## Over HTTP

`sara serve`, started by the computer's owner, answers the same commands to an agent on another machine: one
request a command line (`GET {prefix}/cameras/gate/look?at=-10s&width=640`), the options' names as query
parameters, the `--json` reply as the body, the owner's token in every request. Its page: `sara api http`. Over
HTTP this core is `GET {prefix}/manual`, a page `GET {prefix}/manual/CMD`, everything `GET {prefix}/manual?all=1`.
`sara mcp` gives an AI app these commands as MCP tools (`sara serve` at `/mcp` too); its page: `sara api mcp`."""

LIMITS = """\
## Limits

- Sara does not know what a picture shows; its events measure sizes, changed cells and levels. Wind in a tree,
  rain, headlights, a lamp that goes on, the shadows of branches in the sun and reflections are motion to it;
  what a change is (a car, a person) is a detector's to say.
- Small lights that blink are no motion in steady light (their cells remember them), but while daylight comes or
  goes and in a camera's night mode they begin event after event with `key_pictures` 1, `seconds` 0 and nearly the
  same `region` (a string of lights on a shelf: 450 in 22 hours). Such a run is a place that changes, not something
  that came; the camera's owner can leave the place out (`--motion-ignore`: `motion_ignore` of `cameras`).
- A clip is one connection or one recording's file, 15 min at most."""

WOKEN = """\
## Being woken

`sara events --wait S` prints the first record written after it starts and ends with exit 0; after S seconds
without one it prints a `timeout` reply and ends with exit 1. Run it in the background, read its line when it
ends, then look; run it again to wait for the next. A motion event's `begin` record is written about a second after
movement began, its `end` record 5 s after it stopped: the first record can be the end of an event that began
before you waited; to see one begin, wait again until a record has `"state": "begin"`. `--kind motion` wakes for
motion alone, `--kind note` for notes alone. `--wait` and `--follow` read the event files: they need a
camera that writes them (`events_on_disk` in `sara cameras`); for others, ask `sara events ID --from -1m` now and
then. Over HTTP the same is `GET /v1/events?wait=S`: the request is held until the record comes. Over MCP the
`timeout` is an answer, not a failed call."""

STREAM_TEXT = """\
## Reading a stream

A program reads `sara stream` as it would read a camera, here with PyAV. The video is standard output, **the reply
lines are standard error**: the first says where it begins (or, alone, why there is none), the last why it ended:

```python
import json, shutil, subprocess, time, types, av

def watch(camera, since=None):                      # -> (why it ended, the moment of the last picture read)
    sara = shutil.which("sara")                     # (Windows: sara.bat, which Popen finds by its whole name)
    cmd = [sara, "stream", camera, "--json"] + (["--from", f"{since:.3f}"] if since else [])
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)  # bufsize=0: no wait
    first = json.loads(p.stderr.readline())         # the first line, from standard error
    why, last = first.get("error"), since           # (no stream: this line alone, nothing on standard output)
    if first["ok"]:
        video = types.SimpleNamespace(read=p.stdout.read)   # read alone: Windows' pipes say they can seek
        with av.open(video, format="matroska") as c:
            v = c.streams.video[0]
            for frame in c.decode(v):
                t = first["start"]["t"] + float(frame.pts * v.time_base)  # when it came: a WHEN
                if since and round(t, 3) <= round(since, 3):
                    continue                        # (again from `since`: from the key picture before it)
                last = t
                picture = frame.to_ndarray(format="bgr24")  # rows of pixels, for a model
        why = json.loads(p.stderr.readline())["ended"]  # the last line: why it ended
    p.wait()
    return why, last

since = None
while True:
    why, last = watch("gate", since)
    if why in ("fell_behind", "changed"):   # too slow: again from the last picture; other video: from now
        since = last if why == "fell_behind" else None
    elif why in ("busy", "no_pictures", "timeout"): # its streams are taken, or no picture yet: soon again
        time.sleep(5)
    else:   # stopped, not_running (its owner starts it), closed (we ended it), unknown_camera, failed: give up
        break
```

`bufsize=0`: a buffered pipe hands FFmpeg 32 kB at a time, 0.3 s late. Read on (a reader 10 s behind is dropped);
end it with SIGTERM or SIGINT or by closing its standard output (on Windows by closing it; last line `closed`, exit 0). Over HTTP, the lines
are the header `X-Sara-Reply` and the trailer `X-Sara-End`, and PyAV opens the stream itself:
`av.open(f"{SARA}/v1/cameras/gate/stream", options={"headers": f"Authorization: Bearer {TOKEN}\\r\\n"})`."""

HTTP_TEXT = """\
## sara serve: the same over HTTP

An agent on another machine needs the server's address, its token and an HTTP client such as curl. Below, `$SARA` is the address the
owner gave (`http://127.0.0.1:{port}` on the computer itself) and `$TOKEN` the token.

| request | is |
|---|---|
{rows}

- Every request has the header `Authorization: Bearer $TOKEN`. Every one is a GET but `note`, a POST, which the
  server takes only where its owner started it with `sara serve --notes` (otherwise `forbidden`, HTTP 403).
  `keep` only reads over HTTP: a rule is set on the computer itself.
- A query parameter is the option's name without its dashes (`from=-10m&width=640`), a flag `follow=1`, several
  cameras `camera=gate&camera=yard`; options marked (command line alone) are refused. Quote the URL for the shell;
  a space in a WHEN is `%20`. A POST takes the same names as form fields (`curl --data-urlencode "text=..."`), its
  body with its Content-Length or in chunks.
- The body is the `--json` reply, every line one JSON object (`application/x-ndjson`; `samples`, `look` and `clip`
  give one line). `look` and `clip` add `url`: GET it with the same token for the JPEG or the MP4. A `hint` is the
  request that would work.
- The status is 200 when a camera answered (with several cameras each line says its own), else the error's (the
  core's table of errors; `(HTTP 404)` under an example). `{files}NAME` serves only names a reply gave, while Sara keeps
  the file.
- `wait=S` holds the request until the first new record, or a `timeout` reply after S s; `follow=1` sends each new
  record as a line while the connection stays open (`curl -sN`).
- `stream` answers with the video itself (`video/x-matroska`, chunked, until the caller leaves); its first line is
  the header `X-Sara-Reply`, its last the trailer `X-Sara-End` (a failure before it begins is a JSON reply, as
  always). FFmpeg reads it as it is:
  `ffplay -headers "Authorization: Bearer $TOKEN"$'\\r\\n' "$SARA/v1/cameras/gate/stream"`."""



AFTER = {"events": WOKEN, "stream": STREAM_TEXT}       # a part of the manual that belongs to one command's page


def core(remote=False):
    """The core of the manual: `sara api`; with `remote`, as a door serves it (`GET /v1/manual`, `sara_manual`):
    without the commands of the command line alone, their errors and their step."""
    out = ["# Sara for programs and AI agents", "", INTRO.format(api=API), "", "## Commands", ""]
    out += [f"- `{synopsis(c, remote)}`: {short(c)}" for c in commands(remote)]
    out += ["", COMMANDS_AFTER if remote else COMMANDS_AFTER_CLI, "", "## Words", "", "| word | meaning |", "|---|---|"]
    out += [f"| {t} | {_md(m)} |" for t, m in VOCABULARY]
    rules = core_rules(remote)
    out += ["", "## Replies and errors", "",
            "Every command takes `--json`: each line it prints is then one JSON object (more lines come where its "
            "page says so), and every object has `ok` and `camera`; without it the same reply comes as short lines "
            "for a person. A reader keeps the fields it knows: later versions add fields, never take one away. "
            "Every reply goes to standard output, but `stream`'s (standard error: its standard output is the "
            f"video). {rules} `-o FILE` and `--dir DIR` write a file where you say; without them Sara chooses the "
            "place and removes stills after an hour, clips after a day.", "",
            "Fields of several replies (a page names them):", ""]
    out += _field_rows(shared_fields(remote)) + ["", "A reply that has nothing has `ok: false` and:", ""]
    out += _field_rows(FAILURE) + [""]
    out += ["| error | exit | HTTP | meaning |", "|---|---|---|---|"]
    out += [f"| `{c}` | {'' if c in HTTP_ONLY else e} | {h or ''} | {_md(m)} |" for c, (e, h, m) in errors(remote)]
    out += ["", "The exit code is 0 when every reply is ok, 2 when the request itself is wrong, else 1." +
            ("" if remote else " A code without an exit code comes over HTTP alone, one without an HTTP status on "
                               "the command line alone."), "",
            way(remote) + ("" if remote else "\n\n" + ARRANGE), "", HTTP_CORE.format(prefix=HTTP_PREFIX), "", LIMITS, "", "## Version", "",
            f"`api: {API}`. Fields and options are added without changing it; one that is renamed or removed "
            f"raises it.", ""]
    return "\n".join(out).rstrip("\n") + "\n"


def manual(remote=False):
    """The whole manual: the core and every page, one after the other (`sara api --all`, docs/agents.md; with
    `remote`, as a door serves it: `GET /v1/manual?all=1`)."""
    return core(remote) + "".join("\n" + page(p, remote) for p in pages(remote))


# The examples over HTTP, in this order against one server (the file of the third is fetched by the fourth):
# (path and query, why, how[, form]): how is "" (with the token), "-o FILE" (the file written, the body not shown)
# or "no token"; form, where given, the fields of a POST.  Their output is stored in EXAMPLES under "GET path"
# (a POST: "POST path") by docs/gen_api.py --examples; the server takes notes (`sara serve --notes`).
HTTP_EXAMPLES = [
    ("/v1/cameras/gate/samples?from=02:13:20&to=02:13:21", "`sara samples gate --from 02:13:20 --to 02:13:21 "
                                                            "--json` over HTTP.", ""),
    ("/v1/cameras/gate/look?from=-60s&tiles=4&width=640", "A sheet of the last minute: its `url` is the JPEG.", ""),
    ("/v1/files/gate-20261212-080000-000.jpg", "The JPEG itself, with the same token.", "-o sheet.jpg"),
    ("/v1/cameras/yard/clip?from=02:13:20&to=02:13:26", "A failure: the status says it too, and `hint` is the "
                                                         "request that would work.", ""),
    ("/v1/events?camera=gate&wait=1", "Waiting to be woken: nothing new came within the second.", ""),
    ("/v1/cameras/gate/note", "A note, from a detector on another machine (`sara note gate --kind plate ...`).", "",
     [("kind", "plate"), ("by", "detector"), ("at", "1797062375.04"), ("region", "0.4,0.52,0.13,0.07"),
      ("text", "XY-987-ZT"), ("data", '{"confidence": 0.88, "direction": "out"}')]),
    ("/v1/keep?camera=drive&days=90&dry=1", "What a rule of 90 days would delete (without `dry` it would set one: "
                                             "`forbidden` over HTTP).", ""),
    ("/v1/cameras/gate/stream?from=-10s", "The stream: the video itself (here the camera was stopped after ten "
                                          "seconds of it); its first line came in the header `X-Sara-Reply`.",
     "-o gate.mkv"),
    ("/v1/cameras/porch/look", "A camera that does not run: over HTTP no still (the command line connects to it "
                               "for one).", ""),
    ("/v1/cameras", "Without the token.", "no token"),
]


def http_example_key(example):
    """Where an example over HTTP keeps its output in EXAMPLES: "GET path", "POST path"."""
    return f"{'POST' if len(example) > 3 else 'GET'} {example[0]}"


def curl_line(path, how, form=None):
    """The curl command of an example over HTTP (a POST: its fields, one --data-urlencode each, on lines of their
    own)."""
    auth = "" if how == "no token" else '-H "Authorization: Bearer $TOKEN" '
    out = f"{how} " if how.startswith("-o") else ""
    fields = "".join(f" \\\n    --data-urlencode {_shell(f'{k}={v}')}" for k, v in form or [])
    return f'$ curl -s {auth}{out}"$SARA{path}"{fields}'


def _shell(word):
    """A word for the shell, quoted where it has to be."""
    import shlex
    return shlex.quote(word)


def http_text():
    """The manual's part on `sara serve`."""
    rows = [f"| `{COMMANDS[c]['http'][0]} {http_path(c)}` | `sara {c}` |" for c in ORDER if COMMANDS[c]["http"]]
    rows += [f"| `GET {HTTP_FILES}NAME` | the JPEG or MP4 a reply's `url` names |",
             f"| `GET {HTTP_PREFIX}` | `sara api --json`: the table the manual is made from |",
             f"| `GET {HTTP_PREFIX}/manual` | `sara api`: the core; `/manual/CMD` a page (`sara api CMD`), "
             f"`/manual?all=1` all (`sara api --all`) |",
             f"| `GET {HTTP_PREFIX}/openapi.json` | `sara api --openapi`: an OpenAPI 3.1 document of these requests |",
             f"| `POST {MCP_PATH}` | these commands as MCP tools (page `mcp`) |"]
    out = [HTTP_TEXT.format(port=HTTP_PORT, rows="\n".join(rows), files=HTTP_FILES), ""]
    for ex in HTTP_EXAMPLES:
        path, why, how = ex[:3]
        o = EXAMPLES.get(http_example_key(ex))
        out += [why, "", "```", curl_line(path, how, ex[3] if len(ex) > 3 else None)]
        if o is not None:
            out += o["stdout"].rstrip("\n").splitlines()
            if how.startswith("-o"):
                out.append(f"(HTTP {o['status']}, {o['type']}, into {how.split()[1]})")
            elif o["status"] != 200:
                out.append(f"(HTTP {o['status']})")
        out += ["```", ""]
    return "\n".join(out).rstrip("\n")


MCP_TEXT = """\
## sara mcp: the same as MCP tools

`sara mcp` is an MCP server (Model Context Protocol) on standard input and output: an AI app on Sara's computer
starts it as a process of its own, and its model calls these commands as tools.

| the AI app is | it uses | who starts it | token |
|---|---|---|---|
| on this computer (an agent in a terminal, a desktop chat app, an editor's assistant) | `sara mcp` | the app, as \
its own process, whenever it needs it: nothing to keep running, no port | none |
| on another machine that can sign in to this computer with ssh | `sara mcp`, through ssh: the app's command is \
`ssh HOST /path/to/sara mcp` | the app, through ssh, whenever it needs it: nothing to keep running, no port \
of Sara's | none: ssh's own sign-in (it must work without a question, i.e. with a key) |
| on another machine, or in its maker's cloud | `sara serve`, at `http://HOST:PORT{path}` | you, and it keeps \
running | the header `Authorization: Bearer TOKEN` |

The two do not need each other: `sara serve` answers MCP without `sara mcp` (at `POST {path}`, beside `/v1`, behind
the same token), and `sara mcp` works without `sara serve`. Both speak the same protocol and give the same tools;
they differ in how the messages travel (in MCP's words, the stdio transport and the HTTP transport). `sara mcp` is
not a service you start and leave running, and it needs no token because nothing listens: only the app that
started it can talk to it, with the rights of the user it runs as (through ssh, the user ssh signs in as). Through
ssh a reply's `path` is a file on Sara's computer; the picture itself comes as the image block. Where Sara's
computer is a Windows PC whose ssh login shell is PowerShell, the command is
`ssh HOST "cmd /c C:\\path\\to\\sara.bat mcp"` (tried with a batch file started this way).
A tool is a command of this manual:

| tool | is | what it leaves out or changes |
|---|---|---|
{rows}

Not tools:

{nots}

- **Arguments** are the options' names without dashes, as over HTTP: `{{"camera": "gate", "from": "-60s", "tiles":
  4}}`. `camera` is a list where the command takes several ids, a string where it takes one; a flag is `true`; a WHEN
  a string, or a number (a reply's `t`); `kind` of `events` a list, `data` of `note` an object. There is no `json`:
  every result is the `--json` reply. The table's rules hold as on the command line, and a wrong argument is the
  command's `bad_parameter` reply.
- **Results**: `structuredContent` is the reply, or `{{"replies": [...]}}` where the tool takes several cameras
  (one line each); a `text` block carries the same JSON. `sara_look` puts the JPEG first, as an `image` block
  (`image/jpeg`); one above {image} bytes is not sent, and a note says so. `isError` is true where the reply has
  nothing (as its HTTP status would say).
- **A hint is a tool call**: `sara_look {{"camera": "gate", "at": "1797062280.0"}}`, `sara_manual {{"page":
  "look"}}`.
- **Two doors.** Through `sara mcp` a command is a command line's on Sara's computer: a still has its `path`, and a
  still of now of a camera that does not run connects to it. Through `{path}` it is a request over HTTP: a still has
  its `url` (GET it with the token) and such a camera answers `not_running`.
- **Connecting an app.** Claude Code: `claude mcp add sara -- /path/to/sara mcp`. An app whose MCP settings are JSON:
  `{{"mcpServers": {{"sara": {{"command": "/path/to/sara", "args": ["mcp"]}}}}}}`, the launcher's whole path (on Windows
  `sara.bat`). An app elsewhere: `sara serve` behind its owner's own HTTPS, the address `https://HOST{path}` and
  the header `Authorization: Bearer TOKEN`.
- **The protocol**: version {modern} (stateless: the version in every request's `_meta`, and
  `server/discover`) and, after `initialize`, {legacy}. Tools alone: no resources, prompts, sessions or
  sampling. At `{path}` each request (its body with its Content-Length or in chunks) is answered with one JSON
  object, a notification with 202, GET and DELETE with 405. A request that names an `Origin` (a browser does; an
  app as a rule does not) is answered only where that origin is this computer (`localhost`, a loopback address,
  any port) or the address and port `sara serve` listens on, else with 403: a web page elsewhere cannot use
  `{path}`, behind the owner's reverse proxy too, and this version has no option for it."""


def _tool_changes(cmd, remote=False):
    """What a command's tool leaves out or changes, in words (the page `mcp`)."""
    out = [f"`{p.name}`" for p in params(cmd, remote) if p.mcp is False and p.name != "json"]
    for p in COMMANDS[cmd]["params"]:
        if isinstance(p.mcp, dict):
            words = {"many": "one id a call", "high": f"{p.mcp.get('high', 0):g} at most",
                     "default": f"{p.mcp.get('default')} unless asked"}
            out.append(f"`{p.name}` " + ", ".join(words[k] for k in p.mcp if k in words))
    if cmd == "note":
        out.append("only where the owner allows notes (`sara mcp --notes`, `sara serve --notes`)")
    return "; ".join(out)


def mcp_text(remote=False):
    """The manual's page on `sara mcp` and `sara serve`'s /mcp (`remote`: as a door serves it)."""
    rows = [f"| `{tool_name(c)}` | `sara {c}` | {_md(_tool_changes(c, remote))} |" for c in MCP_TOOLS]
    rows.append(f"| `{MANUAL_TOOL}` | `sara api [PAGE]` | `page`: a page of this manual; without it the core |")
    nots = "\n".join(f"- `sara {c}`. {COMMANDS[c]['mcp']}" for c in commands(remote)
                     if COMMANDS[c]["mcp"] is not True)
    from . import mcp
    return MCP_TEXT.format(path=MCP_PATH, rows="\n".join(rows), nots=nots, image=MCP_IMAGE_BYTES,
                           modern=", ".join(mcp.MODERN), legacy=", ".join(mcp.LEGACY[:-1]) + " and " + mcp.LEGACY[-1])


# ---------------------------------------------------------------------- OpenAPI

def _schema(type_, null=False):
    if type_.startswith("list of "):
        s = {"type": "array", "items": _schema(type_[8:])}
    elif type_ in OBJECTS:
        s = {"$ref": f"#/components/schemas/{type_}"}
    else:
        s = {"type": type_}
    if null:
        s = {"anyOf": [s, {"type": "null"}]} if "$ref" in s else {**s, "type": [s["type"], "null"]}
    return s


def _object_schema(fields, required=True):
    props = {f.name: {**_schema(f.type, f.null), "description": f.meaning} for f in fields}
    req = [f.name for f in fields if not f.when and not f.kinds and not f.optional] if required else []
    return {"type": "object", "properties": props, "required": req}


QUERY_EXAMPLE = {"when": "-10m", "region": "0.25,0.25,0.5,0.5", "kinds": "motion,sound", "camera": "gate",
                 "text": "AB-123-CD", "json": "{\"confidence\": 0.94}"}


def _query_schema(p):
    """A parameter's schema in a query: what sara serve takes for it."""
    if p.type in ("int", "float"):
        sch = {"type": "integer" if p.type == "int" else "number", "minimum": p.low, "maximum": p.high}
    elif p.type == "choice":
        sch = {"type": "string", "enum": p.choices}
    elif p.type == "flag":
        sch = {"type": "boolean"}
    else:
        sch = {"type": "string"}
        if p.type == "text":
            sch["maxLength"] = int(p.high)
        example = "plate" if p.type == "kinds" and not p.many else "detector" if p.name == "by" else \
            QUERY_EXAMPLE.get(p.type)
        if example:
            sch["examples"] = [example]
    if p.default is not None:
        sch["default"] = p.default
    return sch


def _failures(codes):
    out = {}
    for e in codes:
        r = out.setdefault(str(ERRORS[e][1]), {"description": "", "content": {
            "application/x-ndjson": {"schema": {"$ref": "#/components/schemas/failure"}}}})
        r["description"] = ", ".join(x for x in (r["description"], e) if x)
    return out


def openapi():
    """The table as an OpenAPI 3.1 document of what `sara serve` takes and answers, for agent frameworks."""
    comps = {k: _object_schema(v) for k, v in OBJECTS.items()}
    comps["failure"] = _object_schema(ENVELOPE + FAILURE)
    paths = {}
    for c in HTTP_COMMANDS:
        spec = COMMANDS[c]
        method, path = spec["http"]
        params = []
        for p in spec["params"]:
            if not p.http:
                continue
            if p.type == "camera" and "{camera}" in path:
                params.append({"name": "camera", "in": "path", "required": True, "schema": {"type": "string"},
                               "description": p.meaning})
                continue
            q = {"name": p.name, "in": "query", "required": bool(p.required), "schema": _query_schema(p),
                 "description": p.meaning + (f" ({p.range_text()})" if p.type in ("when", "kinds", "region") else "")}
            if p.many:
                q.update(schema={"type": "array", "items": {"type": "string", "examples": ["gate"]}},
                         explode=True, style="form")
            params.append(q)
        reply = _object_schema([f for f in spec["fields"] if f.door != "cli"])
        if any(p.type == "camera" and p.many and p.http for p in spec["params"]):
            # several cameras: a line of one that gave nothing is a failure in a reply that is 200
            reply = {"anyOf": [reply, {"$ref": "#/components/schemas/failure"}]}
        responses = {"200": {"description": spec["reply"], "content": {"application/x-ndjson": {"schema": reply}}}}
        if c == "stream":
            # the video itself; its first line in a header, its last in a trailer of the chunked reply
            lines = {h: {"description": f"The {w} (JSON, one line).", "schema": {"type": "string"}}
                     for h, w in (("X-Sara-Reply", FIRST_LINE), ("X-Sara-End", LAST_LINE))}
            responses = {"200": {"description": spec["reply"], "headers": lines,
                                 "content": {"video/x-matroska": {}}}}
        responses.update(_failures(list(spec["errors"]) + [e for e in HTTP_ERRORS if e not in spec["errors"]]))
        op = {"operationId": c, "summary": spec["summary"], "description": " ".join(spec["notes"]),
              "parameters": params, "responses": responses}
        if method == "POST":
            # the same parameters as form fields of the body (what curl --data-urlencode sends), or in the query
            form = [q for q in params if q["in"] == "query"]
            op["requestBody"] = {"required": False, "content": {"application/x-www-form-urlencoded": {"schema": {
                "type": "object", "properties": {q["name"]: {**q["schema"], "description": q["description"]}
                                                 for q in form},
                "required": [q["name"] for q in form if q["required"]]}}}}
            for q in form:
                q["required"] = False           # (each is in the body or the query: the body's schema says which)
        paths[HTTP_PREFIX + path] = {method.lower(): op}
    paths[HTTP_FILES + "{name}"] = {"get": {
        "operationId": "file", "summary": "The JPEG or MP4 a reply of look or clip names in `url`.",
        "description": "Only names this server gave in a reply, while Sara keeps the file (stills an hour, clips "
                       "a day).",
        "parameters": [{"name": "name", "in": "path", "required": True, "schema": {"type": "string"}}],
        "responses": {"200": {"description": "The file.", "content": {"image/jpeg": {}, "video/mp4": {}}},
                      **_failures(HTTP_ERRORS)}}}
    manual_all = {"name": "all", "in": "query", "required": False, "schema": {"type": "boolean"},
                  "description": "1: the whole manual (sara api --all) in place of its core."}
    page_name = {"name": "page", "in": "path", "required": True, "schema": {"type": "string", "enum": list(REMOTE_PAGES)},
                 "description": "A command's page (sara api CMD), or http."}
    for path, op, kind, what, params in (
            ("", "table", "application/json", "The table of these commands (sara api --json).", []),
            ("/manual", "manual", "text/markdown", "The core of the manual (sara api), Markdown.", [manual_all]),
            ("/manual/{page}", "manual_page", "text/markdown", "A page of the manual (sara api CMD), Markdown.",
             [page_name]),
            ("/openapi.json", "openapi", "application/json", "This document.", [])):
        paths[HTTP_PREFIX + path] = {"get": {"operationId": op, "summary": what, "parameters": params,
                                             "responses": {"200": {"description": what, "content": {kind: {}}},
                                                           **_failures(HTTP_ERRORS)}}}
    return {"openapi": "3.1.0",
            "info": {"title": "Sara", "version": str(API),
                     "description": "Cameras, events, samples, stills and clips of the cameras Sara runs. The "
                                    f"manual: GET {HTTP_PREFIX}/manual."},
            "security": [{"bearer": []}],
            "paths": paths,
            "components": {"schemas": comps, "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}}}


# ---------------------------------------------------------------------- MCP tools

MCP_TOOLS = tuple(c for c in ORDER if COMMANDS[c]["mcp"] is True)       # the commands that are tools, in order
MANUAL_TOOL = "sara_manual"                                             # `sara api [PAGE]` as a tool
WHEN_TEXT = ("A WHEN is `now`, a time ago (`-10s`, `-5m`, `-2h`, `-3d`), a time of day (`14:03`, `14:03:20.5`), "
             "`2026-12-12 02:13:20`, or seconds since 1970 (a reply's `t`, also as a number).")


def tool_name(cmd):
    return f"sara_{cmd}"


def tool_params(cmd):
    """A command's parameters as its tool takes them: those it leaves out gone, those it changes changed."""
    return [p.but(**p.mcp) if isinstance(p.mcp, dict) else p for p in COMMANDS[cmd]["params"] if p.mcp is not False]


def _tool_schema(p):
    """A parameter's JSON Schema in a tool's inputSchema."""
    if p.type == "camera":
        sch = {"type": "array", "items": {"type": "string"}} if p.many else {"type": "string"}
    elif p.type in ("int", "float"):
        sch = {"type": "integer" if p.type == "int" else "number", "minimum": p.low, "maximum": p.high}
    elif p.type == "choice":
        sch = {"type": "string", "enum": p.choices}
    elif p.type == "flag":
        sch = {"type": "boolean"}
    elif p.type == "kinds" and p.many:
        sch = {"type": "array", "items": {"type": "string"}}
    elif p.type == "json":
        sch = {"type": "object"}
    else:
        sch = {"type": "string"}
        if p.type == "text":
            sch["maxLength"] = int(p.high)
    sch["description"] = (p.meaning.rstrip(".") + f" ({p.range_text()})." if p.type in ("kinds", "region")
                          else p.meaning)
    if p.default is not None:
        sch["default"] = p.default
    return sch


def tool_title(cmd):
    """A tool's title: its command's summary to the first colon or full stop."""
    return re.split(r"[:.] ", COMMANDS[cmd]["summary"], maxsplit=1)[0].rstrip(".")


def tools(notes=False):
    """The tools of `sara mcp` and of `sara serve`'s /mcp, in the table's order and the manual last (`notes`: the
    owner takes notes, and sara_note is one of them)."""
    out = []
    for cmd in MCP_TOOLS:
        if cmd == "note" and not notes:
            continue
        params = tool_params(cmd)
        desc = COMMANDS[cmd]["summary"]
        if COMMANDS[cmd].get("mcp_note"):       # (what a model is to know that a person at a terminal is not told)
            desc += " " + COMMANDS[cmd]["mcp_note"]
        if any(p.type == "when" for p in params):
            desc += " " + WHEN_TEXT
        desc += f" More: `{MANUAL_TOOL}` with page \"{cmd}\"."
        schema = {"type": "object", "properties": {p.name: _tool_schema(p) for p in params},
                  "additionalProperties": False}
        required = [p.name for p in params if p.required]
        if required:
            schema["required"] = required
        hints = {"title": tool_title(cmd), "readOnlyHint": cmd != "note", "openWorldHint": False}
        if cmd == "note":                       # (the two hints that mean something where a tool writes)
            hints.update(destructiveHint=False, idempotentHint=False)
        out.append({"name": tool_name(cmd), "title": tool_title(cmd), "description": desc, "inputSchema": schema,
                    "annotations": hints})
    out.append({"name": MANUAL_TOOL, "title": "Sara's manual",
                "description": "The manual of these tools, in Markdown. Without `page`, its core: what Sara is, the "
                               "words, the replies and errors, a way of working. A page: one command's options, "
                               "reply fields, errors and examples; page \"mcp\" says how the manual's commands are "
                               "these tools.",
                "inputSchema": {"type": "object", "properties": {"page": {
                    "type": "string", "enum": list(REMOTE_PAGES), "description": "A page; without it, the core."}},
                    "additionalProperties": False},
                "annotations": {"title": "Sara's manual", "readOnlyHint": True, "openWorldHint": False}})
    return out


def tool_pairs(cmd, args):
    """A tool's arguments -> the (name, text) pairs api.parse reads, as a command line's or a query's."""
    pairs = []
    for name, v in args.items():
        if v is None or v is False:
            continue
        if isinstance(v, list) and name == "camera":
            pairs += [("camera", x) for x in v]
        elif isinstance(v, list):
            pairs.append((name, ",".join(str(x) for x in v)))
        elif v is True:
            pairs.append((name, None))
        elif isinstance(v, dict):
            pairs.append((name, json.dumps(v)))
        else:
            pairs.append((name, str(v)))
    return pairs


def _tool_value(p, text):
    if p.type == "flag":
        return True
    if p.type in ("int", "float"):
        v = float(text)
        return int(v) if v.is_integer() else v
    if p.type == "kinds" and p.many:
        return text.split(",")
    if p.type == "json":
        return json.loads(text)
    return text


def tool_hint(hint):
    """A failure's hint (`sara look gate --at 1797062280.0`) as the tool call that would work, `sara_look
    {"camera": "gate", "at": "1797062280.0"}`; None where no tool does it."""
    words = str(hint or "").split()
    if len(words) < 2 or words[0] != "sara" or "..." in words:
        return None
    if words[1] == "api":
        page = words[2] if len(words) > 2 and words[2] in REMOTE_PAGES else None
        return f"{MANUAL_TOOL} " + json.dumps({"page": page} if page else {})
    if words[1] not in MCP_TOOLS:
        return None
    cmd, args = words[1], {}
    params = {p.name: p for p in tool_params(cmd)}
    try:
        for name, text in cli_pairs(cmd, words[2:]):
            p = params.get(name)
            if p is None:
                return None
            if p.type == "camera" and p.many:
                args.setdefault("camera", []).append(text)
            else:
                args[name] = _tool_value(p, text)
    except ValueError:
        return None
    return f"{tool_name(cmd)} " + json.dumps(args)


# ---------------------------------------------------------------------- examples
# The output of every example above, run by `python docs/gen_api.py --examples` with a fixed clock (UTC) against
# the cameras of tests/api_world.py; tests/test_api.py runs them again and compares (fields that vary, such as
# `ms`, aside).  Written by that script: do not edit by hand.
# <examples>
EXAMPLES = {'GET /v1/cameras': {'status': 401,
                     'stdout': '{"ok": false, "camera": null, "error": "unauthorized", "message": "This server '
                               'needs the header `Authorization: Bearer TOKEN` with its token; its owner has it.", '
                               '"hint": null}\n',
                     'type': 'application/x-ndjson'},
 'GET /v1/cameras/gate/look?from=-60s&tiles=4&width=640': {'status': 200,
                                                           'stdout': '{"ok": true, "camera": "gate", "url": '
                                                                     '"/v1/files/gate-20261212-080000-000.jpg", '
                                                                     '"source": "memory", "bytes": 13870, "width": '
                                                                     '640, "height": 360, "stills": [{"t": '
                                                                     '1797062340.04, "time": "2026-12-12 '
                                                                     '07:59:00.0"}, {"t": 1797062360.04, "time": '
                                                                     '"2026-12-12 07:59:20.0"}, {"t": '
                                                                     '1797062380.04, "time": "2026-12-12 '
                                                                     '07:59:40.0"}, {"t": 1797062398.04, "time": '
                                                                     '"2026-12-12 07:59:58.0"}], "columns": 2, '
                                                                     '"source_width": 640, "source_height": 360, '
                                                                     '"region": "0,0,1,1", "age_seconds": 2.0, '
                                                                     '"decoded": 4, "ms": 13, "notes": []}\n',
                                                           'type': 'application/x-ndjson'},
 'GET /v1/cameras/gate/samples?from=02:13:20&to=02:13:21': {'status': 200,
                                                            'stdout': '{"ok": true, "camera": "gate", "from": '
                                                                      '{"t": 1797041600.0, "time": "2026-12-12 '
                                                                      '02:13:20.0"}, "to": {"t": 1797041601.0, '
                                                                      '"time": "2026-12-12 02:13:21.0"}, "source": '
                                                                      '"files", "samples": [{"t": 1797041600, '
                                                                      '"time": "2026-12-12 02:13:20.0", '
                                                                      '"pictures": 10, "key_bytes": 9000, '
                                                                      '"other_bytes": 22965, '
                                                                      '"largest_other_bytes": 2696, "sound_dbfs": '
                                                                      'null, "changed_cells": 3}, {"t": '
                                                                      '1797041601, "time": "2026-12-12 '
                                                                      '02:13:21.0", "pictures": 10, "key_bytes": '
                                                                      '0, "other_bytes": 25465, '
                                                                      '"largest_other_bytes": 2692, "sound_dbfs": '
                                                                      'null, "changed_cells": null}], "notes": '
                                                                      '[]}\n',
                                                            'type': 'application/x-ndjson'},
 'GET /v1/cameras/gate/stream?from=-10s': {'status': 200, 'stdout': '', 'type': 'video/x-matroska'},
 'GET /v1/cameras/porch/look': {'status': 409,
                                'stdout': '{"ok": false, "camera": "porch", "error": "not_running", "message": '
                                          '"porch is not running (its owner starts it): over HTTP a still comes '
                                          "from a running camera only (`sara look porch` on Sara's computer "
                                          'connects to the camera for one).", "hint": "GET /v1/cameras"}\n',
                                'type': 'application/x-ndjson'},
 'GET /v1/cameras/yard/clip?from=02:13:20&to=02:13:26': {'status': 404,
                                                         'stdout': '{"ok": false, "camera": "yard", "error": '
                                                                   '"not_held", "message": "nothing in memory from '
                                                                   'that time: it holds 07:58:00.0 to 07:59:59.9 '
                                                                   "(120 s; a longer --recent, its owner's option, "
                                                                   'keeps more)", "hint": "GET '
                                                                   '/v1/cameras/yard/clip?from=1797062280.0", '
                                                                   '"held": {"from": {"t": 1797062280.04, "time": '
                                                                   '"2026-12-12 07:58:00.0"}, "to": {"t": '
                                                                   '1797062399.94, "time": "2026-12-12 '
                                                                   '07:59:59.9"}, "seconds": 119.9, "bytes": '
                                                                   '245340}}\n',
                                                         'type': 'application/x-ndjson'},
 'GET /v1/events?camera=gate&wait=1': {'status': 504,
                                       'stdout': '{"ok": false, "camera": "gate", "error": "timeout", "message": '
                                                 '"no new record in 1 s.", "hint": "GET '
                                                 '/v1/events?camera=gate&wait=1"}\n',
                                       'type': 'application/x-ndjson'},
 'GET /v1/files/gate-20261212-080000-000.jpg': {'status': 200, 'stdout': '', 'type': 'image/jpeg'},
 'GET /v1/keep?camera=drive&days=90&dry=1': {'status': 200,
                                             'stdout': '{"ok": true, "camera": "drive", "step": "dry", "days": 90, '
                                                       '"gb": null, "recorded": {"from": {"t": 1781481600.0, '
                                                       '"time": "2026-06-15 00:00:00.0"}, "to": {"t": '
                                                       '1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": '
                                                       '15552000.0, "bytes": 342000000000, "files": 180}, '
                                                       '"event_files": null, "recordings_deleted": {"from": {"t": '
                                                       '1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": '
                                                       '{"t": 1789257600.0, "time": "2026-09-13 00:00:00.0"}, '
                                                       '"bytes": 171000000000, "files": 90}, '
                                                       '"event_files_deleted": null, "refused": null, "hint": '
                                                       'null, "notes": []}\n',
                                             'type': 'application/x-ndjson'},
 'POST /v1/cameras/gate/note': {'status': 200,
                                'stdout': '{"ok": true, "camera": "gate", "note": {"kind": "plate", "t": '
                                          '1797062375.04, "time": "2026-12-12 07:59:35.0", "from": {"t": '
                                          '1797062375.04, "time": "2026-12-12 07:59:35.0"}, "to": {"t": '
                                          '1797062375.04, "time": "2026-12-12 07:59:35.0"}, "region": '
                                          '"0.4,0.52,0.13,0.07", "text": "XY-987-ZT", "data": {"confidence": 0.88, '
                                          '"direction": "out"}, "by": "detector", "written": {"t": 1797062400.0, '
                                          '"time": "2026-12-12 08:00:00.0"}}}\n',
                                'type': 'application/x-ndjson'},
 'cameras': {'exit': 0,
             'stdout': 'gate   running  640x360 h264 10 fps  memory 07:58:00.0 to 07:59:59.9 (0:01:59, 240 kB)  '
                       'recordings 2026-12-12 02:12 to 02:15 (1 files, 1 MB)  events on disk since 2026-12-12 '
                       '02:12  (Front gate)\n'
                       "       The drive's gate, seen from the house: who comes in\n"
                       'yard   running  640x360 h264 10 fps + aac  memory 07:58:00.0 to 07:59:59.9 (0:01:59, 240 '
                       'kB)\n'
                       'porch  not running\n'
                       'drive  not running  recordings 2026-06-15 00:00 to 2026-12-12 00:00 (180 files, 318.5 '
                       'GB)\n'},
 'cameras --json': {'exit': 0,
                    'stdout': '{"ok": true, "camera": "gate", "name": "Front gate", "description": "The drive\'s '
                              'gate, seen from the house: who comes in", "running": true, "started": {"t": '
                              '1797055200.0, "time": "2026-12-12 06:00:00.0"}, "playing": true, "standby": false, '
                              '"width": 640, "height": 360, "fps": 10.0, "video_codec": "h264", "audio_codec": '
                              'null, "held": {"from": {"t": 1797062280.04, "time": "2026-12-12 07:58:00.0"}, "to": '
                              '{"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 119.9, "bytes": '
                              '245340}, "recorded": {"from": {"t": 1797041520.04, "time": "2026-12-12 '
                              '02:12:00.0"}, "to": {"t": 1797041700.04, "time": "2026-12-12 02:15:00.0"}, '
                              '"seconds": 180.0, "bytes": 388762, "files": 1}, "events_on_disk": true, '
                              '"events_since": {"t": 1797041520.0, "time": "2026-12-12 02:12:00.0"}, '
                              '"motion_area": [], "motion_ignore": ["0.75,0,0.25,0.1111"], "overlay": null}\n'
                              '{"ok": true, "camera": "yard", "name": "yard", "description": null, "running": '
                              'true, "started": {"t": 1797055200.0, "time": "2026-12-12 06:00:00.0"}, "playing": '
                              'true, "standby": false, "width": 640, "height": 360, "fps": 10.0, "video_codec": '
                              '"h264", "audio_codec": "aac", "held": {"from": {"t": 1797062280.04, "time": '
                              '"2026-12-12 07:58:00.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 '
                              '07:59:59.9"}, "seconds": 119.9, "bytes": 245340}, "recorded": null, '
                              '"events_on_disk": false, "events_since": null, "motion_area": [], "motion_ignore": '
                              '[], "overlay": null}\n'
                              '{"ok": true, "camera": "porch", "name": "porch", "description": null, "running": '
                              'false, "started": null, "playing": null, "standby": false, "width": null, "height": '
                              'null, "fps": null, "video_codec": null, "audio_codec": null, "held": null, '
                              '"recorded": null, "events_on_disk": false, "events_since": null, "motion_area": '
                              'null, "motion_ignore": null, "overlay": null}\n'
                              '{"ok": true, "camera": "drive", "name": "drive", "description": null, "running": '
                              'false, "started": null, "playing": null, "standby": false, "width": null, "height": '
                              'null, "fps": null, "video_codec": null, "audio_codec": null, "held": null, '
                              '"recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": '
                              '{"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, '
                              '"bytes": 342000000000, "files": 180}, "events_on_disk": false, "events_since": '
                              'null, "motion_area": null, "motion_ignore": null, "overlay": null}\n'},
 'clip gate --from -60s --as keys --json': {'exit': 0,
                                            'stdout': '{"ok": true, "camera": "gate", "path": '
                                                      '"/home/me/.cache/sara/clips/gate-20261212-080000-000-keys.mp4", '
                                                      '"source": "memory", "bytes": 25717, "as": "keys", "from": '
                                                      '{"t": 1797062338.04, "time": "2026-12-12 07:58:58.0"}, '
                                                      '"to": {"t": 1797062399.94, "time": "2026-12-12 '
                                                      '07:59:59.9"}, "seconds": 62.0, "pictures": 32, "decoded": '
                                                      '31, "codec": "h264", "encoder": "libx264", "width": 640, '
                                                      '"height": 360, "source_width": 640, "source_height": 360, '
                                                      '"ms": 18, "notes": ["video only: a clip of memory has no '
                                                      'sound"], "hint": null}\n'},
 'clip gate --from 1797041600.04 --to 1797041605.94 --json': {'exit': 0,
                                                              'stdout': '{"ok": true, "camera": "gate", "path": '
                                                                        '"/home/me/.cache/sara/clips/gate-20261212-080000-000-copy.mp4", '
                                                                        '"source": "files", "bytes": 13356, "as": '
                                                                        '"copy", "from": {"t": 1797041600.04, '
                                                                        '"time": "2026-12-12 02:13:20.0"}, "to": '
                                                                        '{"t": 1797041605.94, "time": "2026-12-12 '
                                                                        '02:13:25.9"}, "seconds": 6.0, "pictures": '
                                                                        '60, "decoded": 0, "codec": "h264", '
                                                                        '"encoder": null, "width": 640, "height": '
                                                                        '360, "source_width": 640, '
                                                                        '"source_height": 360, "ms": 2, "notes": '
                                                                        '[], "hint": null}\n'},
 'events --count --from -6h': {'exit': 0,
                               'stdout': 'gate   motion 2, lost 1, back 1, animal 1  (last 07:59:14)\n'
                                         'yard   sound 1  (last 07:19:41)\n'
                                         'yard   ! yard writes no event files (--events): its memory holds events '
                                         'since 2026-12-12 07:00:00.0 (an hour at most); nothing before that can '
                                         'be searched\n'},
 'events gate --from 02:00 --to 03:00 --json': {'exit': 0,
                                                'stdout': '{"ok": true, "camera": "gate", "from": {"t": '
                                                          '1797040800.0, "time": "2026-12-12 02:00:00.0"}, "to": '
                                                          '{"t": 1797044400.0, "time": "2026-12-12 03:00:00.0"}, '
                                                          '"source": "files", "events": [{"kind": "animal", "t": '
                                                          '1797041605.94, "time": "2026-12-12 02:13:25.9", "from": '
                                                          '{"t": 1797041600.04, "time": "2026-12-12 02:13:20.0"}, '
                                                          '"to": {"t": 1797041605.94, "time": "2026-12-12 '
                                                          '02:13:25.9"}, "region": "0.06,0.64,0.8,0.17", "text": '
                                                          '"fox, going to the back yard", "data": null, "by": '
                                                          '"assistant", "written": {"t": 1797060600.0, "time": '
                                                          '"2026-12-12 07:30:00.0"}}, {"kind": "motion", "state": '
                                                          '"end", "t": 1797041606.0, "time": "2026-12-12 '
                                                          '02:13:26.0", "from": {"t": 1797041600.044, "time": '
                                                          '"2026-12-12 02:13:20.0"}, "to": {"t": 1797041606.0, '
                                                          '"time": "2026-12-12 02:13:26.0"}, "seconds": 6.0, '
                                                          '"more": false, "notes": [], "found_by": "both", '
                                                          '"base_bytes": 227, "region": "0,0.5556,0.375,0.3333", '
                                                          '"region_at": {"t": 1797041600.044, "time": "2026-12-12 '
                                                          '02:13:20.0"}, "peak_ratio": 11.2, "pictures": 60, '
                                                          '"bytes": 145170, "key_pictures": 3}], "found": 2, '
                                                          '"notes": [], "hint": null}\n'},
 'events yard --json': {'exit': 0,
                        'stdout': '{"ok": true, "camera": "yard", "from": {"t": 1797058800.0, "time": "2026-12-12 '
                                  '07:00:00.0"}, "to": {"t": 1797062400.0, "time": "2026-12-12 08:00:00.0"}, '
                                  '"source": "memory", "events": [{"kind": "sound", "state": "end", "t": '
                                  '1797059981.96, "time": "2026-12-12 07:19:41.9", "from": {"t": 1797059980.0, '
                                  '"time": "2026-12-12 07:19:40.0"}, "to": {"t": 1797059981.96, "time": '
                                  '"2026-12-12 07:19:41.9"}, "seconds": 2.0, "more": false, "notes": [], '
                                  '"base_dbfs": -50.1, "peak_dbfs": -20.3, "sound_frames": 50}], "found": 1, '
                                  '"notes": [], "hint": null}\n'},
 'keep drive --days 90 --json': {'exit': 0,
                                 'stdout': '{"ok": true, "camera": "drive", "step": "confirm", "days": 90, "gb": '
                                           'null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 '
                                           '00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 '
                                           '00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": '
                                           '180}, "event_files": null, "recordings_deleted": {"from": {"t": '
                                           '1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": '
                                           '1789257600.0, "time": "2026-09-13 00:00:00.0"}, "bytes": 171000000000, '
                                           '"files": 90}, "event_files_deleted": null, "refused": null, "hint": '
                                           '"sara keep drive --days 90 --yes", "notes": []}\n'},
 'keep drive --days 90 --yes': {'exit': 0,
                                'stdout': 'drive  keeps 90 days (set now): deleted recordings 2026-06-15 00:00 to '
                                          '2026-09-13 00:00 (90 files, 159.3 GB)  recordings 2026-09-13 00:00 to '
                                          '2026-12-12 00:00 (90 files, 159.3 GB)\n'},
 'keep drive --json': {'exit': 0,
                       'stdout': '{"ok": true, "camera": "drive", "step": "read", "days": null, "gb": null, '
                                 '"recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": '
                                 '{"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, '
                                 '"bytes": 342000000000, "files": 180}, "event_files": null, "recordings_deleted": '
                                 'null, "event_files_deleted": null, "refused": null, "hint": null, "notes": '
                                 '[]}\n'},
 'look --together --json': {'exit': 0,
                            'stdout': '{"ok": true, "camera": null, "cameras": ["gate", "yard"], "path": '
                                      '"/run/user/1000/sara/look/together-20261212-080000-000.jpg", "bytes": '
                                      '12308, "width": 1280, "height": 360, "columns": 2, "stills": [{"camera": '
                                      '"gate", "t": 1797062399.94, "time": "2026-12-12 07:59:59.9", "source": '
                                      '"memory", "age_seconds": 0.1, "source_width": 640, "source_height": 360}, '
                                      '{"camera": "yard", "t": 1797062399.94, "time": "2026-12-12 07:59:59.9", '
                                      '"source": "memory", "age_seconds": 0.1, "source_width": 640, '
                                      '"source_height": 360}], "missing": [], "ms": 20, "notes": []}\n'},
 'look gate --from -60s --tiles 4 --width 640 --json': {'exit': 0,
                                                        'stdout': '{"ok": true, "camera": "gate", "path": '
                                                                  '"/run/user/1000/sara/look/gate-20261212-080000-000.jpg", '
                                                                  '"source": "memory", "bytes": 13870, "width": '
                                                                  '640, "height": 360, "stills": [{"t": '
                                                                  '1797062340.04, "time": "2026-12-12 '
                                                                  '07:59:00.0"}, {"t": 1797062360.04, "time": '
                                                                  '"2026-12-12 07:59:20.0"}, {"t": 1797062380.04, '
                                                                  '"time": "2026-12-12 07:59:40.0"}, {"t": '
                                                                  '1797062398.04, "time": "2026-12-12 '
                                                                  '07:59:58.0"}], "columns": 2, "source_width": '
                                                                  '640, "source_height": 360, "region": "0,0,1,1", '
                                                                  '"age_seconds": 2.0, "decoded": 4, "ms": 7, '
                                                                  '"notes": []}\n'},
 'look gate --json': {'exit': 0,
                      'stdout': '{"ok": true, "camera": "gate", "path": '
                                '"/run/user/1000/sara/look/gate-20261212-080000-000.jpg", "source": "memory", '
                                '"bytes": 5375, "width": 640, "height": 360, "stills": [{"t": 1797062399.94, '
                                '"time": "2026-12-12 07:59:59.9"}], "columns": 1, "source_width": 640, '
                                '"source_height": 360, "region": "0,0,1,1", "age_seconds": 0.1, "decoded": 20, '
                                '"ms": 8, "notes": []}\n'},
 'look gate yard porch --together --at -30s --json': {'exit': 0,
                                                      'stdout': '{"ok": true, "camera": null, "cameras": ["gate", '
                                                                '"yard"], "path": '
                                                                '"/run/user/1000/sara/look/together-20261212-080000-000.jpg", '
                                                                '"bytes": 8701, "width": 852, "height": 240, '
                                                                '"columns": 2, "stills": [{"camera": "gate", "t": '
                                                                '1797062369.94, "time": "2026-12-12 07:59:29.9", '
                                                                '"source": "memory", "age_seconds": 30.1, '
                                                                '"source_width": 640, "source_height": 360}, '
                                                                '{"camera": "yard", "t": 1797062369.94, "time": '
                                                                '"2026-12-12 07:59:29.9", "source": "memory", '
                                                                '"age_seconds": 30.1, "source_width": 640, '
                                                                '"source_height": 360}], "missing": [{"camera": '
                                                                '"porch", "error": "not_running", "message": '
                                                                '"porch is not running and has no recordings: '
                                                                'nothing holds its past; a still of now connects '
                                                                'to it."}], "ms": 16, "notes": ["porch: '
                                                                'not_running"]}\n'},
 'look porch --json': {'exit': 0,
                       'stdout': '{"ok": true, "camera": "porch", "path": '
                                 '"/run/user/1000/sara/look/porch-20261212-080000-000.jpg", "source": "camera", '
                                 '"bytes": 5343, "width": 640, "height": 360, "stills": [{"t": 1797062400.0, '
                                 '"time": "2026-12-12 08:00:00.0"}], "columns": 1, "source_width": 640, '
                                 '"source_height": 360, "region": "0,0,1,1", "age_seconds": 0.0, "decoded": 1, '
                                 '"ms": 42, "notes": ["porch is not running: connected for this still"]}\n'},
 'note gate --kind animal --by assistant --from 1797041600.04 --to 1797041605.94 --region 0.06,0.64,0.8,0.17 --text "fox, going to the back yard"': {'exit': 0,
                                                                                                                                                     'stdout': 'written: '
                                                                                                                                                               'gate  '
                                                                                                                                                               '02:13:20.0  '
                                                                                                                                                               'animal '
                                                                                                                                                               'by '
                                                                                                                                                               'assistant, '
                                                                                                                                                               '5.9 '
                                                                                                                                                               's: '
                                                                                                                                                               'fox, '
                                                                                                                                                               'going '
                                                                                                                                                               'to '
                                                                                                                                                               'the '
                                                                                                                                                               'back '
                                                                                                                                                               'yard  '
                                                                                                                                                               'region '
                                                                                                                                                               '0.06,0.64,0.8,0.17\n'},
 'note gate --kind plate --by detector --at 1797062352.04 --region 0.41,0.55,0.12,0.06 --text AB-123-CD --data \'{"confidence": 0.94, "direction": "in"}\' --json': {'exit': 0,
                                                                                                                                                                     'stdout': '{"ok": '
                                                                                                                                                                               'true, '
                                                                                                                                                                               '"camera": '
                                                                                                                                                                               '"gate", '
                                                                                                                                                                               '"note": '
                                                                                                                                                                               '{"kind": '
                                                                                                                                                                               '"plate", '
                                                                                                                                                                               '"t": '
                                                                                                                                                                               '1797062352.04, '
                                                                                                                                                                               '"time": '
                                                                                                                                                                               '"2026-12-12 '
                                                                                                                                                                               '07:59:12.0", '
                                                                                                                                                                               '"from": '
                                                                                                                                                                               '{"t": '
                                                                                                                                                                               '1797062352.04, '
                                                                                                                                                                               '"time": '
                                                                                                                                                                               '"2026-12-12 '
                                                                                                                                                                               '07:59:12.0"}, '
                                                                                                                                                                               '"to": '
                                                                                                                                                                               '{"t": '
                                                                                                                                                                               '1797062352.04, '
                                                                                                                                                                               '"time": '
                                                                                                                                                                               '"2026-12-12 '
                                                                                                                                                                               '07:59:12.0"}, '
                                                                                                                                                                               '"region": '
                                                                                                                                                                               '"0.41,0.55,0.12,0.06", '
                                                                                                                                                                               '"text": '
                                                                                                                                                                               '"AB-123-CD", '
                                                                                                                                                                               '"data": '
                                                                                                                                                                               '{"confidence": '
                                                                                                                                                                               '0.94, '
                                                                                                                                                                               '"direction": '
                                                                                                                                                                               '"in"}, '
                                                                                                                                                                               '"by": '
                                                                                                                                                                               '"detector", '
                                                                                                                                                                               '"written": '
                                                                                                                                                                               '{"t": '
                                                                                                                                                                               '1797062400.0, '
                                                                                                                                                                               '"time": '
                                                                                                                                                                               '"2026-12-12 '
                                                                                                                                                                               '08:00:00.0"}}}\n'},
 'note yard --kind cat --by assistant --at -5m --json': {'exit': 1,
                                                         'stdout': '{"ok": false, "camera": "yard", "error": '
                                                                   '"not_recorded", "message": "yard writes no '
                                                                   'event files, and a note goes into them: its '
                                                                   'owner turns them on with --events in its '
                                                                   'opts.", "hint": "sara cameras"}\n'},
 'place --json': {'exit': 0,
                  'stdout': '{"ok": true, "camera": "kitchen", "step": "read", "geometry": "40,40,640,360", '
                            '"zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": null, "cells": [], '
                            '"overlaps": ["hall"], "notes": []}\n'
                            '{"ok": true, "camera": "hall", "step": "read", "geometry": "600,200,640,360", "zoom": '
                            '"0,0,1,1", "screen": 1, "state": "normal", "grid": null, "cells": [], "overlaps": '
                            '["kitchen"], "notes": []}\n'
                            '{"ok": true, "camera": "garden", "step": "read", "geometry": "1300,40,560,315", '
                            '"zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": null, "cells": [], '
                            '"overlaps": [], "notes": []}\n'
                            '{"ok": true, "camera": "garage", "step": "read", "geometry": "2000,60,960,540", '
                            '"zoom": "0,0,1,1", "screen": 2, "state": "normal", "grid": null, "cells": [], '
                            '"overlaps": [], "notes": []}\n'
                            '{"ok": true, "camera": "office", "step": "read", "geometry": "3000,60,640,480", '
                            '"zoom": "0,0,1,1", "screen": 2, "state": "normal", "grid": null, "cells": [], '
                            '"overlaps": [], "notes": []}\n'
                            '{"ok": true, "camera": "entrance", "step": "read", "geometry": "2000,700,640,360", '
                            '"zoom": "0.25,0.25,0.5,0.5", "screen": 2, "state": "normal", "grid": null, "cells": '
                            '[], "overlaps": [], "notes": []}\n'},
 'place garage --zoom 0.5,0.4,0.5,0.6 --front --json': {'exit': 0,
                                                        'stdout': '{"ok": true, "camera": "garage", "step": '
                                                                  '"placed", "geometry": "0,540,640,360", "zoom": '
                                                                  '"0.5,0.4,0.5,0.6", "screen": 1, "state": '
                                                                  '"normal", "grid": null, "cells": [], '
                                                                  '"overlaps": [], "notes": []}\n'},
 'place kitchen hall garden garage --screen 2 --grid 3x3 --span 2x2 --gap 8 --dry': {'exit': 0,
                                                                                     'stdout': 'kitchen  screen 2  '
                                                                                               'cells 1,2,4,5 of '
                                                                                               '3x3  '
                                                                                               '1977,8,1628,920  '
                                                                                               '(dry: not moved)\n'
                                                                                               'hall     screen 2  '
                                                                                               'cell 3 of 3x3  '
                                                                                               '3613,8,810,456  '
                                                                                               '(dry: not moved)\n'
                                                                                               'garden   screen 2  '
                                                                                               'cell 6 of 3x3  '
                                                                                               '3613,472,810,456  '
                                                                                               '(dry: not moved)\n'
                                                                                               'garage   screen 2  '
                                                                                               'cell 7 of 3x3  '
                                                                                               '1977,936,810,456  '
                                                                                               '(dry: not '
                                                                                               'moved)\n'},
 'place kitchen hall garden garage office entrance --screen 1 --grid 3x2 --json': {'exit': 0,
                                                                                   'stdout': '{"ok": true, '
                                                                                             '"camera": "kitchen", '
                                                                                             '"step": "placed", '
                                                                                             '"geometry": '
                                                                                             '"0,180,640,360", '
                                                                                             '"zoom": "0,0,1,1", '
                                                                                             '"screen": 1, '
                                                                                             '"state": "normal", '
                                                                                             '"grid": "3x2", '
                                                                                             '"cells": [1], '
                                                                                             '"overlaps": [], '
                                                                                             '"notes": []}\n'
                                                                                             '{"ok": true, '
                                                                                             '"camera": "hall", '
                                                                                             '"step": "placed", '
                                                                                             '"geometry": '
                                                                                             '"640,180,640,360", '
                                                                                             '"zoom": "0,0,1,1", '
                                                                                             '"screen": 1, '
                                                                                             '"state": "normal", '
                                                                                             '"grid": "3x2", '
                                                                                             '"cells": [2], '
                                                                                             '"overlaps": [], '
                                                                                             '"notes": []}\n'
                                                                                             '{"ok": true, '
                                                                                             '"camera": "garden", '
                                                                                             '"step": "placed", '
                                                                                             '"geometry": '
                                                                                             '"1280,180,640,360", '
                                                                                             '"zoom": "0,0,1,1", '
                                                                                             '"screen": 1, '
                                                                                             '"state": "normal", '
                                                                                             '"grid": "3x2", '
                                                                                             '"cells": [3], '
                                                                                             '"overlaps": [], '
                                                                                             '"notes": []}\n'
                                                                                             '{"ok": true, '
                                                                                             '"camera": "garage", '
                                                                                             '"step": "placed", '
                                                                                             '"geometry": '
                                                                                             '"0,540,640,360", '
                                                                                             '"zoom": "0,0,1,1", '
                                                                                             '"screen": 1, '
                                                                                             '"state": "normal", '
                                                                                             '"grid": "3x2", '
                                                                                             '"cells": [4], '
                                                                                             '"overlaps": [], '
                                                                                             '"notes": []}\n'
                                                                                             '{"ok": true, '
                                                                                             '"camera": "office", '
                                                                                             '"step": "placed", '
                                                                                             '"geometry": '
                                                                                             '"720,540,480,360", '
                                                                                             '"zoom": "0,0,1,1", '
                                                                                             '"screen": 1, '
                                                                                             '"state": "normal", '
                                                                                             '"grid": "3x2", '
                                                                                             '"cells": [5], '
                                                                                             '"overlaps": [], '
                                                                                             '"notes": []}\n'
                                                                                             '{"ok": true, '
                                                                                             '"camera": '
                                                                                             '"entrance", "step": '
                                                                                             '"placed", '
                                                                                             '"geometry": '
                                                                                             '"1280,540,640,360", '
                                                                                             '"zoom": '
                                                                                             '"0.25,0.25,0.5,0.5", '
                                                                                             '"screen": 1, '
                                                                                             '"state": "normal", '
                                                                                             '"grid": "3x2", '
                                                                                             '"cells": [6], '
                                                                                             '"overlaps": [], '
                                                                                             '"notes": []}\n'},
 'place porch gate': {'exit': 1,
                      'stdout': 'porch  not_running: porch is not running: its window is placed once it runs.\n'
                                '       hint: sara start porch\n'
                                'gate  no_window: gate has no window (it runs headless, as `sara record` starts '
                                'it): there is nothing to place; `sara show gate` opens a window on it.\n'},
 'samples gate --from 02:13:18 --to 02:13:24 --json': {'exit': 0,
                                                       'stdout': '{"ok": true, "camera": "gate", "from": {"t": '
                                                                 '1797041598.0, "time": "2026-12-12 02:13:18.0"}, '
                                                                 '"to": {"t": 1797041604.0, "time": "2026-12-12 '
                                                                 '02:13:24.0"}, "source": "files", "samples": '
                                                                 '[{"t": 1797041598, "time": "2026-12-12 '
                                                                 '02:13:18.0", "pictures": 10, "key_bytes": 9000, '
                                                                 '"other_bytes": 2046, "largest_other_bytes": 258, '
                                                                 '"sound_dbfs": null, "changed_cells": 0}, {"t": '
                                                                 '1797041599, "time": "2026-12-12 02:13:19.0", '
                                                                 '"pictures": 10, "key_bytes": 0, "other_bytes": '
                                                                 '2157, "largest_other_bytes": 259, "sound_dbfs": '
                                                                 'null, "changed_cells": null}, {"t": 1797041600, '
                                                                 '"time": "2026-12-12 02:13:20.0", "pictures": 10, '
                                                                 '"key_bytes": 9000, "other_bytes": 22965, '
                                                                 '"largest_other_bytes": 2696, "sound_dbfs": null, '
                                                                 '"changed_cells": 3}, {"t": 1797041601, "time": '
                                                                 '"2026-12-12 02:13:21.0", "pictures": 10, '
                                                                 '"key_bytes": 0, "other_bytes": 25465, '
                                                                 '"largest_other_bytes": 2692, "sound_dbfs": null, '
                                                                 '"changed_cells": null}, {"t": 1797041602, '
                                                                 '"time": "2026-12-12 02:13:22.0", "pictures": 10, '
                                                                 '"key_bytes": 9000, "other_bytes": 23025, '
                                                                 '"largest_other_bytes": 2688, "sound_dbfs": null, '
                                                                 '"changed_cells": 3}, {"t": 1797041603, "time": '
                                                                 '"2026-12-12 02:13:23.0", "pictures": 10, '
                                                                 '"key_bytes": 0, "other_bytes": 25665, '
                                                                 '"largest_other_bytes": 2684, "sound_dbfs": null, '
                                                                 '"changed_cells": null}, {"t": 1797041604, '
                                                                 '"time": "2026-12-12 02:13:24.0", "pictures": 10, '
                                                                 '"key_bytes": 9000, "other_bytes": 22785, '
                                                                 '"largest_other_bytes": 2676, "sound_dbfs": null, '
                                                                 '"changed_cells": 3}], "notes": []}\n'},
 'samples yard --from 07:19:39 --to 07:19:42': {'exit': 0,
                                                'stdout': 'yard  2026-12-12 07:19:39.0 to 07:19:42.0  4 s\n'
                                                          'time        pictures  key bytes  other bytes  '
                                                          'largest    dBFS  cells\n'
                                                          '07:19:39.0        10          0         2078      238   '
                                                          '-50.1\n'
                                                          '07:19:40.0        10       9000         2006      247   '
                                                          '-20.3\n'
                                                          '07:19:41.0        10          0         2194      260   '
                                                          '-20.3\n'
                                                          '07:19:42.0        10       9000         1907      250   '
                                                          '-50.2\n'},
 'screens': {'exit': 0,
             'stdout': '1  HDMI-1  1920x1080 at 0,0  usable 0,0,1920,1080  cameras: kitchen, hall, garden\n'
                       '2  DP-1  2560x1440 at 1920,0  primary  usable 1920,0,2560,1400  cameras: garage, office, '
                       'entrance\n'},
 'screens --json': {'exit': 0,
                    'stdout': '{"ok": true, "camera": null, "screen": 1, "name": "HDMI-1", "primary": false, "x": '
                              '0, "y": 0, "width": 1920, "height": 1080, "area": "0,0,1920,1080", "scale": 1.0, '
                              '"cameras": ["kitchen", "hall", "garden"]}\n'
                              '{"ok": true, "camera": null, "screen": 2, "name": "DP-1", "primary": true, "x": '
                              '1920, "y": 0, "width": 2560, "height": 1440, "area": "1920,0,2560,1400", "scale": '
                              '1.0, "cameras": ["garage", "office", "entrance"]}\n'},
 'stream gate --from -10s --json > gate.mkv': {'exit': 0,
                                               'stderr': '{"ok": true, "camera": "gate", "start": {"t": '
                                                         '1797062388.04, "time": "2026-12-12 07:59:48.0"}, '
                                                         '"codec": "h264", "width": 640, "height": 360, "notes": '
                                                         '[]}\n'
                                                         '{"ok": true, "camera": "gate", "ended": "stopped", '
                                                         '"message": "the camera was stopped (its owner starts it '
                                                         'again)", "to": {"t": 1797062399.94, "time": "2026-12-12 '
                                                         '07:59:59.9"}, "pictures": 120}\n'}}
# </examples>


def example_output(cmd, args):
    """The stored output of `sara CMD ARGS` ({"stdout", "exit"}), or of an example over HTTP, cmd "GET" and args
    its path ({"stdout": the body, "status", "type": its Content-Type})."""
    return EXAMPLES.get(f"{cmd} {args}".strip())


# ---------------------------------------------------------------------- `sara api`

def main(tokens):
    """`sara api [PAGE] [--all | --json | --openapi]`."""
    tokens = [t for t in tokens if t not in ("-h", "--help")]          # (`sara api --help`: the core, as `sara api`)
    flags = [t for t in tokens if t in ("--all", "--json", "--openapi")]
    rest = [t for t in tokens if t not in flags]
    if len(flags) > 1 or len(rest) > 1 or any(t.startswith("-") for t in rest) or rest and flags[:1] in (
            ["--all"], ["--openapi"]):
        print(json.dumps(failure("bad_parameter", f"sara api takes a page ({', '.join(PAGES)}) or one of --all, "
                                                  f"--json, --openapi; not {' '.join(tokens)!r}.", hint="sara api")))
        return 2
    if rest and rest[0] not in PAGES:
        reply = no_page(rest[0])
        print(json.dumps(reply))
        return exit_code([reply])
    if flags == ["--openapi"]:
        print(json.dumps(openapi(), indent=1))
    elif flags == ["--json"]:
        t = table()
        print(json.dumps((t["http"] if rest[0] == "http" else t["commands"][rest[0]]) if rest else t, indent=1))
    else:
        print(manual() if flags == ["--all"] else page(rest[0]) if rest else core(), end="")
    return 0


LAUNCHER_PAGES = ("start", "stop", "restart", "record", "standby", "status", "layout", "run", "list")


def no_page(name, remote=False):
    """The reply to a page the manual does not have (`sara api NAME`; with `remote` GET /v1/manual/NAME and
    `sara_manual`, which serve a door's pages)."""
    import difflib
    have = pages(remote)
    near = difflib.get_close_matches(str(name).lower(), have, 1, 0.6)
    launcher = "" if remote or str(name).lower() not in LAUNCHER_PAGES else (
        f" `sara {str(name).lower()}` is the launcher's, for people (`sara --help`; page `place` names those that go "
        f"with placing windows).")
    return failure("not_found", f"The manual has no page {str(name)[:40]!r}; its pages are {', '.join(have)}."
                   + launcher, hint="sara --help" if launcher else f"sara api {near[0]}" if near else "sara api")
