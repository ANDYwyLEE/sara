# Nova for programs and AI agents

API version 1. This page is printed by `nova api` and is the exact contract of these commands; `nova api COMMAND` (the same as `nova COMMAND --help`) prints one command's part, `nova api --json` the table it is made from. An agent on another machine asks the same over HTTP: each command line below is a request there ("Over HTTP" near the end, and this page is `GET /v1/manual`).

Nova shows, records and remembers IP cameras on this computer. Each running camera keeps its last minutes of video
in memory and writes down, as it happens, what moved, what was loud and when its connection went. Five commands
read that (`cameras`, `events`, `samples`, `look`, `clip`), `stream` reads the video live, and `note` writes: it
adds a finding of yours to a camera's event record, where `events` gives it back. `keep` says how long recordings
and event files stay and sets that rule: the one command that deletes (old files, by the rule, after a
confirmation). None starts, stops or changes a camera:

| command | what it gives |
|---|---|
| `nova cameras` | What cameras there are: whether each runs, its picture, what its memory and its event files hold. |
| `nova events` | What happened: motion, sound and the connection, with their times. |
| `nova samples` | The raw numbers of every second: pictures, their bytes, the sound level. |
| `nova look` | Pictures as JPEG: a still of now or of a moment memory or the recordings hold, a sheet of several moments, or a region in the camera's own pixels. |
| `nova clip` | Video as MP4: a stretch of memory or of the recordings as it is, or made small to be read. |
| `nova stream` | The camera's video live, its packets as they came, as a Matroska stream on standard output: for a program with its own decoder that watches every picture. |
| `nova note` | Writes a finding into a camera's event record: a plate a detector read, what an agent saw. |
| `nova keep` | How long recordings and event files stay: what each camera's files hold (from, to, bytes) and its rule, which deletes older ones; it sets the rule. |

Nova records what happened and serves it. What a picture shows (a person, a fox, the light) is for the caller to
judge: Nova's own rule only measures sizes and levels; a caller that has judged can leave its finding as a note.

## Words

| word | meaning |
|---|---|
| camera | The id of a camera: the name of its section in Nova's cameras.ini, as `nova cameras` lists them. A command that takes several ids takes them as words beside its options; without an id it means every camera. |
| WHEN | A moment in a request (`--at`, `--from`, `--to`): `now`; a time ago, `-10s`, `-5m`, `-2h`; a time of day on this computer's clock, `14:03` or `14:03:20.5` (the last time the clock showed it: today, or yesterday when today's is still to come); a day and a time, `"2026-12-12 02:13:20"`; seconds since 1970, `1797038000.5`. Quote a WHEN that has a space. |
| moment | A moment in a reply: `{"t": seconds since 1970, "time": "YYYY-MM-DD HH:MM:SS.d"}`, `time` on this computer's clock, its tenths cut, not rounded. `t` can be given back as a WHEN, unchanged. |
| from, to | A stretch of time: two WHENs in a request, two moments in a reply. `to` left out means now. |
| time of a picture | When its packet arrived at this computer, not the camera's own clock (cameras' clocks step and start again). |
| picture, key picture | A picture is one frame of the video. A key picture can be decoded by itself; cameras send one every 1 to 4 s. The pictures between hold only what changed since the one before, so their size in bytes measures movement. |
| memory, held | The packets a running camera keeps in memory, as they came: as far back as its `--recent` option says, else since its last key picture. `held` says what it holds: `{"from": moment, "to": moment, "seconds", "bytes"}`. |
| recordings, recorded | The video files a camera that records writes to disk (its owner's option), days or weeks of it. `look` and `clip` take a moment from memory where memory holds it, else from the recordings, also while the camera does not run; `source` in their reply says which. `recorded` says what the recordings hold: `{"from": moment, "to": moment, "seconds", "bytes", "files"}`, with gaps where the camera did not record. |
| region | A place in the picture as `rx,ry,rw,rh`: its left edge, top edge, width and height, each a fraction of the picture from 0 to 1 (`0.5,0.5,0.5,0.5` is the lower right quarter). The same text wherever a place is said: `region` in a reply and in a note, the value of `look --zoom` (which shows only that region) and of `note --region`. |
| width, height | Pixels. |
| units | A name says its unit: `bytes`, `seconds`, `ms` (milliseconds), `_dbfs` (a sound level in decibels below full scale: 0 is the loudest, -100 silence), `_ratio` (times the baseline), `fps` (pictures a second). A count has none (`pictures`). |
| event | A record of what happened at a camera. Nova's own: `motion`, `sound` (each a `begin` and an `end` record), `lost` (the connection went) and `back` (it came back). A **note** is a record written in from outside with `nova note`: a detector's plate, an agent's finding; its kind is its writer's word (`plate`, `fox`), never one of Nova's, and `by` says who wrote it. Nova stores and serves notes and never reads their meaning. |

## Replies and errors

With `--json` every line a command prints is one JSON object (more lines come where a table says so), and every object has `ok` and `camera`. A reader keeps the fields it knows: later versions add fields, never take one away. Without `--json` the same reply comes as short lines for a person. A reply that has nothing has `ok: false` and:

| field | type | meaning |
|---|---|---|
| `error` | string | One code of the list below. |
| `message` | string | What happened, in one sentence. |
| `hint` | string or null | The call that would work, where there is one. |
| `held` | held | What the camera's memory holds; there only where the camera keeps pictures. |
| `recorded` | recorded | What the camera's recordings hold; there only where it has recordings. |

| error | exit | HTTP | meaning |
|---|---|---|---|
| `unknown_camera` | 2 | 404 | No camera has this id in cameras.ini. |
| `bad_parameter` | 2 | 400 | An option or its value is not one this command takes; the message says which. |
| `not_running` | 1 | 409 | The camera is not running (or runs a Nova that predates this command); only its owner starts it. |
| `not_held` | 1 | 404 | Neither the camera's memory nor its recordings hold that time; `held` and `recorded` say what they hold, `hint` asks for the nearest moment one of them has. |
| `not_recorded` | 1 | 404 | What was asked for is written to disk only with the camera's `--events` option, and this camera does not write it (or not for that time); a note goes into those files, so it needs that option too. |
| `no_pictures` | 1 | 409 | The camera has no picture that can be made into one yet: none has come, no key picture yet, or its video cannot be decoded here; the message says which. |
| `busy` | 1 | 429 | The camera is making a clip (one at a time), has all the streams it gives, or has taken 10 notes in the last second; or over HTTP the server is answering all the requests it takes at once. Ask again when it is done. |
| `timeout` | 1 | 504 | The camera did not answer in time (or `--wait` ended without a new record). |
| `failed` | 1 | 500 | Something went wrong inside Nova; the message says what, the camera's log says more. |
| `unauthorized` |  | 401 | Over HTTP: the request has no header `Authorization: Bearer TOKEN` with the server's token. |
| `not_found` |  | 404 | Over HTTP: no such path, or a file the server no longer keeps (stills an hour, clips a day). |
| `forbidden` |  | 403 | Over HTTP: the server takes no notes (its owner allows them by starting it with `nova serve --notes`), or the request would set a `keep` rule, which is set on the computer itself. |
| `refused` | 1 | 409 | Nova will not delete this camera's files: its folder is shared with another camera's (the same folder, or one inside the other), or is a folder such as the home folder; the message says which. Its owner gives the camera a folder of its own in cameras.ini. |

The exit code is 0 when every reply is ok, 2 when the request itself is wrong, else 1. Every reply goes to standard output, but `stream`'s (standard error: its standard output is the video). Over HTTP the status says the same (below).

Objects inside replies:

`held`:

| field | type | meaning |
|---|---|---|
| `from` | moment or null | Its oldest key picture: the earliest moment `look` and `clip` can show; null while it holds none. |
| `to` | moment or null | Its newest packet; null while it holds none. |
| `seconds` | number | From `from` to `to`. |
| `bytes` | integer | The packets' size. |

`event`:

| field | type | in | meaning |
|---|---|---|---|
| `kind` | string | all | motion, sound, lost or back: Nova's; any other word: a note's. |
| `t` | number | all | The record's moment: an event's begin in its begin record, its end in its end record; a note's `to`. |
| `time` | string | all | The same as local text. |
| `state` | string | motion, sound | begin or end. |
| `from` | moment | motion, sound, notes | When the event began; what a note is about begins. |
| `to` | moment | end records, notes | When it ended: the last active picture or sound frame; a note's end (its `from` for a moment). |
| `seconds` | number | end records, back | How long the event lasted; of `back`: how long the connection was gone. |
| `more` | boolean | end records | true: cut at its longest (5 min) while it went on; a new event follows. |
| `notes` | list of string | end records | Why it ended otherwise ("Nova stopped"); usually empty. |
| `found_by` | string | motion | What found the motion: `sizes` (the pictures' sizes), `pictures` (the key pictures compared) or `both` (the two at the same time). In a begin record: what began it. |
| `base_bytes` | integer or null | motion | The baseline of the sizes: of each second's mean size of a picture that is not a key picture (without the second's largest), over the last 90 s that were not active, the one 90 % of the way up when sorted; null while it is learned. |
| `peak_ratio` | number or null | motion end | The largest second's mean size (without its largest picture) as a multiple of the baseline; null where the sizes found nothing. |
| `pictures` | integer | motion end | Pictures in the seconds the sizes found active (0 where the sizes found none: what the key pictures found is in `key_pictures`). |
| `bytes` | integer | motion end | Their bytes. |
| `key_pictures` | integer | motion end | Key pictures the comparison found active (0 where it found none). |
| `base_dbfs` | number | sound | The room's own level: the median of each second's loudest sound frame over the last 5 min. |
| `peak_dbfs` | number | sound end | The loudest sound frame. |
| `sound_frames` | integer | sound end | Active sound frames in the event. |
| `reason` | string | lost | Why the connection went, as the camera's log says it. |
| `region` | string or null | motion, notes | Where in the picture, rx,ry,rw,rh, as `look --zoom` takes it. Of motion: the rectangle around the cells that changed from the key picture before to the key picture of `region_at` (cells of a sixteenth of the picture's width and a ninth of its height), made 1 cell wider on every side and cut at the picture's edges: it holds the thing as that key picture shows it, where it was 1 to 4 s before, and what is around it, so the thing fills only part of it (3x3 cells at the least away from the edges). In an end record the smallest of the event's: `look --at` its `region_at` `--zoom` it to see the thing whole, then zoom into the part of that still where it is for less around it. null where the sizes alone found it. Of a note: as its writer said (never widened); null where it said none. |
| `region_at` | moment or null | motion | The moment of the key picture `region` was found in; null with no region. |
| `text` | string or null | notes | Its writer's text (a plate, a label), as written; null without. |
| `data` | object or null | notes | Its writer's JSON object, as written; null without. |
| `by` | string | notes | Who wrote it, in its writer's word. |
| `written` | moment | notes | When it was written (a note can be about the past). |

`sample`:

| field | type | meaning |
|---|---|---|
| `t` | number | The second's start, seconds since 1970. |
| `time` | string | The same as local text. |
| `pictures` | integer | Pictures that came in that second (0: none came). |
| `key_bytes` | integer | Bytes of the key pictures among them. |
| `other_bytes` | integer | Bytes of the others: what changed, the number motion is found in. |
| `largest_other_bytes` | integer or null | Bytes of the largest of the others (0: none came), which the motion rule leaves out of the second's mean; null in seconds a Nova before 2026-12-12 wrote. |
| `sound_dbfs` | number or null | The loudest sound frame of that second; null without sound. |
| `changed_cells` | integer or null | Of the 144 cells (16x9) of the key picture of that second, how many changed against the key picture before: the number motion by pictures is found in. null where no key picture was compared (most seconds; and where key pictures are not decoded). |

## A way of working, cheapest first

1. `nova cameras --json`: which cameras run, how far back each one's memory (`held`), its recordings
   (`recorded`) and its event files (`events_since`) reach. About 50 ms.
2. `nova events --from WHEN --json`: what happened, with moments. About 50 ms for a day of files. No pictures.
   The latest motion: `nova events ID --kind motion --limit 1 --json` (a `begin` record: it is still going on).
3. `nova samples ID --from WHEN --to WHEN --json`: the numbers of every second around a moment, where an event
   is doubtful or missing.
4. `nova look ID --from WHEN --to WHEN --tiles N --width W --json`: a sheet of stills over an event's stretch,
   one JPEG. 50 ms to 2 s.
5. `nova look ID --at WHEN --zoom rx,ry,rw,rh --json`: one still, a region in the camera's own pixels. 20 to
   600 ms. For a motion event with a `region`: `--at` its `region_at` and `--zoom` its `region` show what moved.
6. `nova clip ID --from WHEN --to WHEN --as keys --json`: video, made small. 0.2 to 1 s for five minutes;
   `--as copy` is exact and large, `--as video` full motion and slower.

A JPEG or a video's picture of W x H pixels costs a model about W x H / 784 tokens (1280x720: about 1200;
640x360: about 300; a sheet is one picture). Read the file a reply's `path` names (over HTTP: GET its `url`);
ask for the width that is enough. An event's `from` and `to` go straight into `look` and `clip` as `--from` and
`--to`, as numbers (`t`).

Memory reaches back minutes or less (`held` in `nova cameras`), event files days, and a camera that records
has its recordings (`recorded`): there an event of last night can still be seen, from the files (`source`), as
fast as from memory for a still, where `recorded` reaches back that far (event files may reach further). A camera that does not record can show an event only while memory holds it:
look at a fresh event at once, and ask `events` for the stretch since your last question rather than for
hours.

## nova cameras

What cameras there are: whether each runs, its picture, what its memory and its event files hold.

```
nova cameras [ID ...] [--json]
```

Over HTTP: `GET /v1/cameras`, the options as query parameters.

| option | values | default | meaning |
|---|---|---|---|
| ID ... | ids |  | Camera ids; without one, every camera. |
| `--json` |  |  | One JSON object a line, as the reply tables say; without it short lines for a person. (command line alone) |

**Reply.** One line per camera. Besides `ok` and `camera`:

| field | type | meaning |
|---|---|---|
| `name` | string | Its name as people know it. |
| `running` | boolean | Its process runs. Only a running camera has memory; `look --at` and `clip` reach its recordings also while it does not run. |
| `playing` | boolean or null | Pictures are coming now; false while it reconnects. |
| `width` | integer or null | Its picture's width. |
| `height` | integer or null | Its picture's height. |
| `fps` | number or null | Pictures a second over the last 10 s. |
| `video_codec` | string or null | h264, hevc, ... |
| `audio_codec` | string or null | Its sound's codec (pcm_mulaw, aac, ...); null without sound. |
| `held` | held or null | What its memory holds now; null when it does not run. |
| `recorded` | recorded or null | What its recordings hold; null without any. |
| `events_on_disk` | boolean | It writes events and samples to disk (`--events`): `events` and `samples` reach back days, also while it does not run, and it takes notes (`nova note`). Otherwise they reach back an hour, from a running camera's memory. |
| `events_since` | moment or null | The oldest record on disk. |
| `overlay` | string or null | What its window says while it has no picture ("Unreachable: ..."); null while pictures come. |

**Errors:** `unknown_camera`, `bad_parameter`.

- Cameras are configured and started by the computer's owner; no command here starts, stops or changes one.

Every camera.

```
$ nova cameras --json
{"ok": true, "camera": "gate", "name": "Front gate", "running": true, "playing": true, "width": 640, "height": 360, "fps": 10.0, "video_codec": "h264", "audio_codec": null, "held": {"from": {"t": 1797062280.04, "time": "2026-12-12 07:58:00.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 119.9, "bytes": 245340}, "recorded": {"from": {"t": 1797041520.04, "time": "2026-12-12 02:12:00.0"}, "to": {"t": 1797041700.04, "time": "2026-12-12 02:15:00.0"}, "seconds": 180.0, "bytes": 388762, "files": 1}, "events_on_disk": true, "events_since": {"t": 1797041520.0, "time": "2026-12-12 02:12:00.0"}, "overlay": null}
{"ok": true, "camera": "yard", "name": "yard", "running": true, "playing": true, "width": 640, "height": 360, "fps": 10.0, "video_codec": "h264", "audio_codec": "aac", "held": {"from": {"t": 1797062280.04, "time": "2026-12-12 07:58:00.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 119.9, "bytes": 245340}, "recorded": null, "events_on_disk": false, "events_since": null, "overlay": null}
{"ok": true, "camera": "porch", "name": "porch", "running": false, "playing": null, "width": null, "height": null, "fps": null, "video_codec": null, "audio_codec": null, "held": null, "recorded": null, "events_on_disk": false, "events_since": null, "overlay": null}
{"ok": true, "camera": "drive", "name": "drive", "running": false, "playing": null, "width": null, "height": null, "fps": null, "video_codec": null, "audio_codec": null, "held": null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": 180}, "events_on_disk": false, "events_since": null, "overlay": null}
```

The same for a person.

```
$ nova cameras
gate   running  640x360 h264 10 fps  memory 07:58:00.0 to 07:59:59.9 (0:01:59, 240 kB)  recordings 2026-12-12 02:12 to 02:15 (1 files, 1 MB)  events on disk since 2026-12-12 02:12  (Front gate)
yard   running  640x360 h264 10 fps + aac  memory 07:58:00.0 to 07:59:59.9 (0:01:59, 240 kB)
porch  not running
drive  not running  recordings 2026-06-15 00:00 to 2026-12-12 00:00 (180 files, 318.5 GB)
```

## nova events

What happened: motion, sound and the connection, with their times. The cheapest question, and the first.

```
nova events [ID ...] [--from WHEN] [--to WHEN] [--kind KIND,...] [--wait S] [--limit LIMIT] [--follow] [--json]
```

Over HTTP: `GET /v1/events`, the options as query parameters.

| option | values | default | meaning |
|---|---|---|---|
| ID ... | ids |  | Camera ids; without one, every camera. |
| `--from` | WHEN | `-1h` | Where the stretch begins. |
| `--to` | WHEN | `now` | Where the stretch ends. |
| `--kind` | motion,sound,lost,back,note |  | Only these kinds, comma-separated: Nova's (`lost` brings `back` with it), `note` for every note, or a note's own kind (`plate`). |
| `--wait` | 1 to 86400 |  | Print the first record written from now on and end (exit 0); end with `timeout` (exit 1) after this many seconds without one. What an agent runs in the background to be woken. `--kind` chooses which records wake it. |
| `--limit` | 1 to 100000 | `50` | A search gives at most this many records per camera, the newest; `found` says how many there were and `hint` asks for the ones before. |
| `--follow` |  |  | Print every record from now on as it is written, until stopped (over HTTP: while the connection stays open). |
| `--json` |  |  | One JSON object a line, as the reply tables say; without it short lines for a person. (command line alone) |

Give `--wait` or `--follow`, not both. `--from` comes before `--to`.

**Reply.** A search: one line per camera, its records in `events`. `--follow` and `--wait`: one line per new record, in `events` alone. Besides `ok` and `camera`:

| field | type | meaning |
|---|---|---|
| `from` | moment | Where the search began: as asked, or where the camera's memory begins. In a search. |
| `to` | moment | Where it ended. In a search. |
| `source` | string | files (the camera writes them with `--events`) or memory (the last hour of a running camera). In a search. |
| `events` | list of event | The records, oldest first. A search gives an event once: by its end record, or its begin record while it goes on. |
| `found` | integer | How many records the search found: more than `events` holds when `--limit` left out the oldest. In a search. |
| `notes` | list of string | A stretch cut to what memory holds; usually empty. In a search. |
| `hint` | string or null | Where `--limit` left records out: the call that gives the ones before (a record whose stretch reaches over the cut comes in both); null when all are here. In a search. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_recorded`, `timeout`.

- **Motion** is found two ways, and one thing that moved is one event. **By sizes** (no picture is decoded): each second's mean size of the pictures that are not key pictures, without the largest of them, from `samples`: (`other_bytes` - `largest_other_bytes`) / (`pictures` - 1, less one more where `key_bytes` is not 0), where that leaves 5 pictures or more; a second with fewer (a slower camera), or with `largest_other_bytes` null, is taken whole, `other_bytes` / its pictures that are not key pictures, with the seconds before it added until there are 5. So one large picture is no motion by itself in a second of more than 5 that are not key pictures: a thing that moves makes several larger. The second is active above 2 times the baseline and 300 bytes above it; the baseline (`base_bytes`) is taken from the last 90 s that were not active: their values sorted, the one at 90 % (index floor(0.9 x their number), counting from 0), so that a rhythm of the camera's own (seconds of large pictures at a fixed beat) is part of it. 20 seconds in a row, the last of them active, whose means stay within 1.5 times of each other are a new level (the light went on), not motion: an event ends where they began, and they become the baseline. **By pictures**: every key picture is made 64x36 grey and compared with the one before, after a change of the whole picture's brightness is taken out; of its 16x9 = 144 cells, those that differ by 6 levels of 255 on average changed (more in a noisy picture: 8 times the median cell; and 0.1 times the change of the whole picture's mean level) (`changed_cells` of `samples`). 1 to 72 changed cells are active; more than 72 (half the picture) are the light or the camera's switch to night, not motion. An event begins at the first active second or key picture and ends 5 s after the last (by pictures: 1.5 key picture intervals when that is longer); `found_by` says which signal found it, `region` where it was (the rectangle around the changed cells at the key picture of `region_at`, 1 cell wider on every side). **A cell remembers its looks**: the last 4 it showed, each forgotten 30 min after it was last seen; a changed cell counts only where its new look is unlike every look it remembers (alike: within 1.5 times the level a change needs). So a thing that alternates between looks it showed before (lights that blink, a screen that alternates, a door that stands open or shut) is found the first time each look is seen and is silent after that, until a look has not been seen for 30 min. A cell that changes at most key pictures from the camera's start on (a clock written into the picture) is left out until it is still; one that begins to change later is not left out for that (a person at a desk is motion however long).
- What each can see: **sizes** see anything that changes many pictures in a row, also something that passes between two key pictures, but nothing at a camera that sends a constant bit rate (a flat `other_bytes`), and they say not where. **Pictures** see where (`region`, for `look --zoom`) also at a constant bit rate, but only what differs from one key picture to the next (one every 1 to 4 s: something that comes and goes between two is missed, and something that stops moving is no longer seen), not a thing smaller than about a cell, not what moves over more than half the picture, and not a thing that shows a cell a look it showed in the last 30 min (one that comes back to where it stood, looking as it did then, can be silent; one that leaves a cell is found where it goes, not where it was). Something that moves at most key pictures from the camera's start on in the same cells is left out there until it rests; leaves in the wind that begin later are motion. An event with `found_by` `sizes` and no `region`: look at the whole picture. Where `changed_cells` is null in every second, key pictures are not compared (the owner set NOVA_MOTION_PICTURES=0, or no decoder on the CPU takes the camera's codec): motion is then found by sizes alone.
- **Sound** is active 12 dB above the room's own level (`base_dbfs`) and above -50 dBFS.
- **lost** says why the connection went, once however many attempts fail; **back** how long it was gone.
- Nova's rule does not judge what moved (a person, a cat, the light): `look` shows it. The rule can be redone from `samples`.
- A camera with `--events` (`events_on_disk` in `nova cameras`) answers from its files, days back, also while it does not run; any other running camera from its memory, the last hour. Without ids, a camera that neither runs nor has files is left out; named, it answers `not_recorded`. `--follow` and `--wait` read the files.
- **Notes** (`nova note`) come in every answer like Nova's records, by their `to`: a search finds a note whose stretch meets its own, also one written later about the past, and `--follow` and `--wait` wake for one when it is written, whatever day it is about.

What happened at the gate between 2 and 3 at night.

```
$ nova events gate --from 02:00 --to 03:00 --json
{"ok": true, "camera": "gate", "from": {"t": 1797040800.0, "time": "2026-12-12 02:00:00.0"}, "to": {"t": 1797044400.0, "time": "2026-12-12 03:00:00.0"}, "source": "files", "events": [{"kind": "animal", "t": 1797041605.94, "time": "2026-12-12 02:13:25.9", "from": {"t": 1797041600.04, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041605.94, "time": "2026-12-12 02:13:25.9"}, "region": "0.06,0.64,0.8,0.17", "text": "fox, going to the back yard", "data": null, "by": "assistant", "written": {"t": 1797060600.0, "time": "2026-12-12 07:30:00.0"}}, {"kind": "motion", "state": "end", "t": 1797041606.0, "time": "2026-12-12 02:13:26.0", "from": {"t": 1797041600.044, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041606.0, "time": "2026-12-12 02:13:26.0"}, "seconds": 6.0, "more": false, "notes": [], "found_by": "both", "base_bytes": 227, "region": "0,0.5556,0.375,0.3333", "region_at": {"t": 1797041600.044, "time": "2026-12-12 02:13:20.0"}, "peak_ratio": 11.2, "pictures": 60, "bytes": 145170, "key_pictures": 3}], "found": 2, "notes": [], "hint": null}
```

The last hour of a camera that writes no files: from its memory.

```
$ nova events yard --json
{"ok": true, "camera": "yard", "from": {"t": 1797058800.0, "time": "2026-12-12 07:00:00.0"}, "to": {"t": 1797062400.0, "time": "2026-12-12 08:00:00.0"}, "source": "memory", "events": [{"kind": "sound", "state": "end", "t": 1797059981.96, "time": "2026-12-12 07:19:41.9", "from": {"t": 1797059980.0, "time": "2026-12-12 07:19:40.0"}, "to": {"t": 1797059981.96, "time": "2026-12-12 07:19:41.9"}, "seconds": 2.0, "more": false, "notes": [], "base_dbfs": -50.1, "peak_dbfs": -20.3, "sound_frames": 50}], "found": 1, "notes": [], "hint": null}
```

## nova samples

The raw numbers of every second: pictures, their bytes, the sound level. For a rule of one's own, or to see why an event was or was not found.

```
nova samples ID [--from WHEN] [--to WHEN] [--json]
```

Over HTTP: `GET /v1/cameras/{camera}/samples`, the options as query parameters.

| option | values | default | meaning |
|---|---|---|---|
| ID | one id | required | The camera's id. |
| `--from` | WHEN | `-1m` | Where the stretch begins. |
| `--to` | WHEN | `now` | Where the stretch ends. |
| `--json` |  |  | One JSON object a line, as the reply tables say; without it short lines for a person. (command line alone) |

`--from` comes before `--to`.

**Reply.** One line, the seconds in `samples`. Besides `ok` and `camera`:

| field | type | meaning |
|---|---|---|
| `from` | moment | The first second given. |
| `to` | moment | The last second given. |
| `source` | string | files or memory, as for `events`. |
| `samples` | list of sample | One record a second, oldest first. A minute in which nothing came at all (the camera was off) has none. |
| `notes` | list of string | What was done in place of what was asked for, and why; usually empty. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_recorded`, `timeout`.

- A minute of samples is about 60 lines: ask for the minutes around an event, not for hours.

The seconds around the gate's motion event.

```
$ nova samples gate --from 02:13:18 --to 02:13:24 --json
{"ok": true, "camera": "gate", "from": {"t": 1797041598.0, "time": "2026-12-12 02:13:18.0"}, "to": {"t": 1797041604.0, "time": "2026-12-12 02:13:24.0"}, "source": "files", "samples": [{"t": 1797041598, "time": "2026-12-12 02:13:18.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 2046, "largest_other_bytes": 258, "sound_dbfs": null, "changed_cells": 0}, {"t": 1797041599, "time": "2026-12-12 02:13:19.0", "pictures": 10, "key_bytes": 0, "other_bytes": 2157, "largest_other_bytes": 259, "sound_dbfs": null, "changed_cells": null}, {"t": 1797041600, "time": "2026-12-12 02:13:20.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 22965, "largest_other_bytes": 2696, "sound_dbfs": null, "changed_cells": 3}, {"t": 1797041601, "time": "2026-12-12 02:13:21.0", "pictures": 10, "key_bytes": 0, "other_bytes": 25465, "largest_other_bytes": 2692, "sound_dbfs": null, "changed_cells": null}, {"t": 1797041602, "time": "2026-12-12 02:13:22.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 23025, "largest_other_bytes": 2688, "sound_dbfs": null, "changed_cells": 3}, {"t": 1797041603, "time": "2026-12-12 02:13:23.0", "pictures": 10, "key_bytes": 0, "other_bytes": 25665, "largest_other_bytes": 2684, "sound_dbfs": null, "changed_cells": null}, {"t": 1797041604, "time": "2026-12-12 02:13:24.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 22785, "largest_other_bytes": 2676, "sound_dbfs": null, "changed_cells": 3}], "notes": []}
```

For a person: the yard's sound event, from memory.

```
$ nova samples yard --from 07:19:39 --to 07:19:42
yard  2026-12-12 07:19:39.0 to 07:19:42.0  4 s
time        pictures  key bytes  other bytes  largest    dBFS  cells
07:19:39.0        10          0         2078      238   -50.1
07:19:40.0        10       9000         2006      247   -20.3
07:19:41.0        10          0         2194      260   -20.3
07:19:42.0        10       9000         1907      250   -50.2
```

## nova look

Pictures as JPEG: a still of now or of a moment memory or the recordings hold, a sheet of several moments, or a region in the camera's own pixels.

```
nova look [ID ...] [--at WHEN] [--from WHEN] [--to WHEN] [--tiles TILES] [--zoom rx,ry,rw,rh] [--width WIDTH] [-o FILE] [--dir DIR] [--json]
```

Over HTTP: `GET /v1/cameras/{camera}/look`, the options as query parameters.

| option | values | default | meaning |
|---|---|---|---|
| ID ... | ids |  | Camera ids; without one, every running camera. |
| `--at` | WHEN | `now` | The moment of one still. |
| `--from` | WHEN |  | Makes a sheet: several stills from this moment on, each with its time in its corner. |
| `--to` | WHEN | `now` | Where the sheet ends. |
| `--tiles` | 2 to 36 | `6` | Stills on a sheet. |
| `--zoom` | rx,ry,rw,rh |  | Only this region of the picture, cut out of the camera's pixels before anything is made smaller: the way to read a number plate. |
| `--width` | 16 to 8192 | `1280` | Of the JPEG (of a sheet: the whole sheet); never wider than the camera's pixels it shows: a zoomed region 134 pixels wide gives a still 134 wide, the largest there is, whatever is asked. |
| `-o` | file |  | Write the JPEG to this file (one camera). (command line alone) |
| `--dir` | folder |  | Write the JPEGs into this folder. (command line alone) |
| `--json` |  |  | One JSON object a line, as the reply tables say; without it short lines for a person. (command line alone) |

Give `--at` or `--from`, not both. `--to` needs `--from`. `--tiles` needs `--from`. `--from` comes before `--to`. Give `-o` or `--dir`, not both. `-o` takes one camera id.

**Reply.** One line per camera. Besides `ok` and `camera`:

| field | type | meaning |
|---|---|---|
| `path` | string | The file written, an absolute path on this computer (not over HTTP: `url` there). |
| `url` | string | Over HTTP: the path on the server to GET, with the same token, for the file itself. |
| `source` | string | memory or files (the recordings): where the pictures came from. |
| `bytes` | integer | The JPEG's size. |
| `width` | integer | The JPEG's width. |
| `height` | integer | The JPEG's height. |
| `stills` | list of moment | The moment of each still's picture, in the sheet's order (row by row). |
| `columns` | integer | Stills in a row of the sheet; 1 for a still. |
| `source_width` | integer | The camera's picture: its width. |
| `source_height` | integer | The camera's picture: its height. |
| `region` | string | The part of the camera's picture shown, rx,ry,rw,rh (on whole pixels of the camera's: it can differ from `--zoom` in the fourth decimal). |
| `age_seconds` | number | How old the newest still's picture was when it was made: for a still of now, above a few seconds means the camera is not sending. |
| `decoded` | integer | Pictures decoded to make it (the cost; 0 for a copy). |
| `ms` | integer | How long it took to make, in milliseconds. |
| `notes` | list of string | What was done in place of what was asked for, and why; usually empty. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_running`, `not_held`, `no_pictures`, `timeout`, `failed`.

- Without `--recent` a camera holds only the pictures since its last key picture: a still of now and nothing before. `held` and `recorded` in `nova cameras` say how far back each camera reaches.
- A moment memory holds comes from memory; one before it from the recordings (`source`: files), also while the camera does not run (then `--at` or `--from` is needed: there is no still of now). A sheet may cross files; a moment where nothing was recorded is left out, with a note. A recording's newest seconds are in memory alone while the camera records (it then holds 10 s at least): there is no gap between the two.
- `--at`, and each still of a sheet, gives the camera's picture of that moment: the last one that had arrived by then. From the recordings to within one picture (a recording of a Nova before 2026-12: about a second, and a note says so).
- A sheet spreads its stills evenly over the stretch; `--width` is the whole sheet's, rounded down to whole stills (a sheet of 6 at 1280 has stills about 420 wide). Stills at least two key picture intervals apart (camera's own, often 2 to 4 s) are key pictures, one decoded picture each: a sheet over ten minutes costs what one over ten seconds costs; closer stills decode every picture between them (`decoded`). Moments that show the same picture make one still. The time in each still's corner has tenths where the stills are less than 2 s apart.
- A picture of W x H pixels costs a model about W x H / 784 tokens: 1280x720 about 1200, 640x360 about 300. Ask for the width you need, and for `--zoom` where a detail matters.

A still of now.

```
$ nova look gate --json
{"ok": true, "camera": "gate", "path": "/run/user/1000/nova/look/gate-20261212-080000-000.jpg", "source": "memory", "bytes": 5375, "width": 640, "height": 360, "stills": [{"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}], "columns": 1, "source_width": 640, "source_height": 360, "region": "0,0,1,1", "age_seconds": 0.1, "decoded": 20, "ms": 10, "notes": []}
```

A sheet of the last minute.

```
$ nova look gate --from -60s --tiles 4 --width 640 --json
{"ok": true, "camera": "gate", "path": "/run/user/1000/nova/look/gate-20261212-080000-000.jpg", "source": "memory", "bytes": 13870, "width": 640, "height": 360, "stills": [{"t": 1797062340.04, "time": "2026-12-12 07:59:00.0"}, {"t": 1797062360.04, "time": "2026-12-12 07:59:20.0"}, {"t": 1797062380.04, "time": "2026-12-12 07:59:40.0"}, {"t": 1797062398.04, "time": "2026-12-12 07:59:58.0"}], "columns": 2, "source_width": 640, "source_height": 360, "region": "0,0,1,1", "age_seconds": 2.0, "decoded": 4, "ms": 12, "notes": []}
```

A camera that does not run.

```
$ nova look porch --json
{"ok": false, "camera": "porch", "error": "not_running", "message": "porch is not running (its owner starts it).", "hint": "nova cameras"}
(exit 1)
```

## nova clip

Video as MP4: a stretch of memory or of the recordings as it is, or made small to be read.

```
nova clip ID --from WHEN [--to WHEN] [--as copy|keys|video] [--width WIDTH] [--fps FPS] [--speed SPEED] [-o FILE] [--dir DIR] [--json]
```

Over HTTP: `GET /v1/cameras/{camera}/clip`, the options as query parameters.

| option | values | default | meaning |
|---|---|---|---|
| ID | one id | required | The camera's id. |
| `--from` | WHEN | required | Where the stretch begins. |
| `--to` | WHEN | `now` | Where the clip ends. |
| `--as` | copy or keys or video | `copy` | copy: the camera's packets as they came: exact, as large as the camera's stream, nothing decoded. keys: the key pictures alone (one every 1 to 4 s), scaled and encoded as H.264: the cheapest way to see minutes. video: every picture, at most `--fps` a second, scaled and encoded: for an event of seconds, or to see motion. |
| `--width` | 16 to 8192 | `640` | Of the video (keys, video); never wider than the camera's pixels. |
| `--fps` | 0.1 to 120 | `10` | Pictures a second at most (video). |
| `--speed` | 1 to 1000 | `1` | Play it this many times as fast (keys, video). |
| `-o` | file |  | Write the clip to this file. (command line alone) |
| `--dir` | folder |  | Write the clip into this folder. (command line alone) |
| `--json` |  |  | One JSON object a line, as the reply tables say; without it short lines for a person. (command line alone) |

`--width` is for `--as keys` and `--as video`. `--speed` is for `--as keys` and `--as video`. `--fps` is for `--as video`. `--from` comes before `--to`. Give `-o` or `--dir`, not both.

**Reply.** One line. Besides `ok` and `camera`:

| field | type | meaning |
|---|---|---|
| `path` | string | The file written, an absolute path on this computer (not over HTTP: `url` there). |
| `url` | string | Over HTTP: the path on the server to GET, with the same token, for the file itself. |
| `source` | string | memory or files (the recordings): where the pictures came from. |
| `bytes` | integer | The file's size. |
| `as` | string | copy, keys or video. |
| `from` | moment | When its first picture came (at 0 s in the file). |
| `to` | moment | When its last picture came. |
| `seconds` | number | Its length as a player reads it. |
| `pictures` | integer | Pictures in the file. |
| `decoded` | integer | Pictures decoded to make it (the cost; 0 for a copy). |
| `codec` | string | The file's video codec. |
| `encoder` | string or null | The encoder that made its pictures: for keys and video Nova's now; for a copy of the recordings the one that recorded them (null: the camera's own pictures); null for a copy of memory. |
| `width` | integer | The video's width. |
| `height` | integer | The video's height. |
| `source_width` | integer | The camera's picture: its width. |
| `source_height` | integer | The camera's picture: its height. |
| `ms` | integer | How long it took to make, in milliseconds. |
| `notes` | list of string | What was done in place of what was asked for, and why; usually empty. |
| `hint` | string or null | Where the clip ended before `--to` (the end of a recording's file, of the camera's connection, or 15 minutes): the call that goes on with what holds the time after (the next file, or memory); null when it reached `--to` or nothing holds what comes after it (a note says so). |

**Errors:** `unknown_camera`, `bad_parameter`, `not_running`, `not_held`, `no_pictures`, `busy`, `timeout`, `failed`.

- Every way begins at the key picture before `--from` (up to 4 s earlier; `from` in the reply says when). A clip is 15 min at most and one connection; from the recordings it is one file's stretch (a file is often 30 min). Where it ends before `--to`, `hint` is the call that goes on.
- From memory as from the recordings when memory does not reach `--from`, also while the camera does not run (`source` says which). **Sound**: only `--as copy` of the recordings has it (the recording's own, which the recorder encoded: AAC, whatever the camera sends; a note names it); keys, video and any clip of memory are video alone.
- Five minutes on a 24-core PC: copy 0.06 to 0.23 s (18 to 288 MB); keys 0.2 to 0.8 s (about 2 MB, 150 pictures); video 2.2 s at 1080p and 10 pictures a second, 24 s at 2160p.
- One clip at a time per camera; stills are made beside it.

The last minute's key pictures, small.

```
$ nova clip gate --from -60s --as keys --json
{"ok": true, "camera": "gate", "path": "/home/me/.cache/nova/clips/gate-20261212-080000-000-keys.mp4", "source": "memory", "bytes": 25717, "as": "keys", "from": {"t": 1797062338.04, "time": "2026-12-12 07:58:58.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 62.0, "pictures": 32, "decoded": 31, "codec": "h264", "encoder": "libx264", "width": 640, "height": 360, "source_width": 640, "source_height": 360, "ms": 19, "notes": ["video only: a clip of memory has no sound"], "hint": null}
```

The gate's event of the night (its `from` and `to`): memory no longer holds it, the recordings do.

```
$ nova clip gate --from 1797041600.04 --to 1797041605.94 --json
{"ok": true, "camera": "gate", "path": "/home/me/.cache/nova/clips/gate-20261212-080000-000-copy.mp4", "source": "files", "bytes": 13356, "as": "copy", "from": {"t": 1797041600.04, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041605.94, "time": "2026-12-12 02:13:25.9"}, "seconds": 6.0, "pictures": 60, "decoded": 0, "codec": "h264", "encoder": null, "width": 640, "height": 360, "source_width": 640, "source_height": 360, "ms": 2, "notes": [], "hint": null}
```

## nova stream

The camera's video live, its packets as they came, as a Matroska stream on standard output: for a program with its own decoder that watches every picture. Not for an agent's questions (`events`, `look`, `clip` answer those).

```
nova stream ID [--from WHEN] [--json]
```

Over HTTP: `GET /v1/cameras/{camera}/stream`, the options as query parameters.

| option | values | default | meaning |
|---|---|---|---|
| ID | one id | required | The camera's id. |
| `--from` | WHEN | `now` | It begins with the key picture at or before this moment that memory holds (`now`: the newest key picture, at most a key picture interval ago), sends what memory holds from there as fast as it is read, then goes on live. |
| `--json` |  |  | One JSON object a line, as the reply tables say; without it short lines for a person. (command line alone) |

**Reply.** The video on standard output, until the stream ends. **Every reply line of `stream` is on standard error**, not standard output (that is the video): one line when it begins and one when it ends, and a failure's one line in their place (then nothing is on standard output), with `--json` one JSON object each. Over HTTP: the header `X-Nova-Reply` and the trailer `X-Nova-End`; a failure is the usual JSON body. Besides `ok` and `camera`:

| field | type | meaning |
|---|---|---|
| `start` | moment | The stream's time 0: when its first picture (a key picture) came. A picture's moment is `start.t` + its timestamp in seconds. In the first line. |
| `codec` | string | The camera's video codec: h264, hevc, ... In the first line. |
| `width` | integer | The camera's picture: its width. In the first line. |
| `height` | integer | The camera's picture: its height. In the first line. |
| `notes` | list of string | Where it begins later than asked (memory begins later); usually empty. In the first line. |
| `ended` | string | Why it ended: `changed` (the camera's video changed at a reconnect: open it again), `fell_behind` (the reader was more than 10 s behind: open it again, or again from `to`), `stopped` (the camera was stopped: its owner starts it), `closed` (the reader ended it: SIGINT, SIGTERM, its end of the pipe closed, or `nova serve` stopped). In the last line. |
| `message` | string | The same in a sentence. In the last line. |
| `to` | moment or null | When its last picture came; null when it sent none. In the last line. |
| `pictures` | integer | Pictures it sent. In the last line. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_running`, `no_pictures`, `busy`, `timeout`, `failed`.

- Whatever FFmpeg opens can read it (`nova stream gate | ffplay -`, PyAV, OpenCV): a program opens it in place of the camera's address and keeps its code, and the camera keeps one connection, Nova's. One video track, nothing decoded or encoded: as many bits a second as the camera sends. "Reading a stream" below has a program.
- **Times**: a timestamp is milliseconds from the start (time base 1/1000). A picture's moment, when its packet came to Nova, is t = START_T + its timestamp: the moment `look --at t` shows. START_T is `start.t`, written in the stream as the Matroska tag `START_T` (seconds since 1970) and as its date (`creation_time`), both in whole milliseconds. A hole in the camera's stream (it reconnected) is a hole in the timestamps.
- **Ends**: across a reconnect of the camera the stream waits and goes on with the camera's next key picture when its video is the same, and ends with `changed` when it is not (a stream asked for during the reconnect waits for the new video's first key picture, up to 10 s, then `no_pictures`). A reader more than 10 s behind the camera (beyond where it asked to begin) ends with `fell_behind`: the camera never waits for a reader (one that then takes nothing for 30 s more is cut off, also `fell_behind`). `stopped`: the camera was stopped. `closed`: the reader ended it, and `nova stream` ends quietly after a whole picture: SIGINT or SIGTERM (a SIGINT its caller ignores, as a script's background job does, stays ignored), or the reader closed its end of the pipe. Every end has its last line on standard error and exit 0; nothing else is written there, and the Matroska stream ends after a whole picture (a reader sees a clean end). Only a camera's process that is killed mid-stream leaves no reason of its own: then the last line says `stopped`. A `--from` before what memory holds is no error: it begins where memory begins, with a note.
- Four streams per camera at once (one more: `busy`). On the camera's own computer it adds about 1 ms between a packet's arrival and the reader, through a pipe and over HTTP alike; a reader costs the camera's process 0.25 % of a core at 1080p and 10 pictures a second, 0.6 % at 2160p and 25.

The last ten seconds and then live, into a file; the lines are standard error. Here the camera was stopped after them.

```
$ nova stream gate --from -10s --json > gate.mkv
{"ok": true, "camera": "gate", "start": {"t": 1797062388.04, "time": "2026-12-12 07:59:48.0"}, "codec": "h264", "width": 640, "height": 360, "notes": []}
{"ok": true, "camera": "gate", "ended": "stopped", "message": "the camera was stopped (its owner starts it again)", "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "pictures": 120}
```

## nova note

Writes a finding into a camera's event record: a plate a detector read, what an agent saw. `events` gives it back beside Nova's own records, `look` and `clip` show its moment.

```
nova note ID --kind KIND --by BY [--at WHEN] [--from WHEN] [--to WHEN] [--region rx,ry,rw,rh] [--text TEXT] [--data JSON] [--json]
```

Over HTTP: `POST /v1/cameras/{camera}/note`, the options as form fields or query parameters.

| option | values | default | meaning |
|---|---|---|---|
| ID | one id | required | The camera's id. |
| `--kind` | a word: a-z, 0-9, _ | required | What it is, one word of your own (`plate`, `fox`, `person`); never one of Nova's kinds, nor `note`. |
| `--by` | text, 32 characters at most | required | Who writes it (`detector`, `assistant`): the same word every time, to be found by. |
| `--at` | WHEN | `now` | The moment it is about: its `from` and `to`. |
| `--from` | WHEN |  | Where the stretch it is about begins. |
| `--to` | WHEN | `now` | Where it ends. |
| `--region` | rx,ry,rw,rh |  | Where in the picture, as `look --zoom` takes it. |
| `--text` | text, 200 characters at most |  | A short text: the plate, a label, a sentence. |
| `--data` | a JSON object |  | Anything else, as a JSON object; the whole note is 4000 bytes at most. |
| `--json` |  |  | One JSON object a line, as the reply tables say; without it short lines for a person. (command line alone) |

Give `--at` or `--from`, not both. `--to` needs `--from`. `--from` comes before `--to`.

**Reply.** One line, the record as it was written in `note`. Besides `ok` and `camera`:

| field | type | meaning |
|---|---|---|
| `note` | event | The record as `nova events` gives it back. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_recorded`, `busy`, `failed`, `forbidden`.

- It is appended at once to the event file of the day of its `to`, the camera's own, also while the camera does not run: a camera that writes no event files (`events_on_disk` false in `nova cameras`) answers `not_recorded`; its owner turns them on with `--events`. A note is there for as long as the camera's event files are kept (30 days unless its owner says otherwise); none is changed or removed before.
- Nova stores a note and gives it back as it came (`text` and `data` exactly, any language) and never reads its meaning: what `kind`, `text` and `data` say is between its writer and its readers. Use the same `kind` and `by` for the same thing, and moments from Nova's replies (an event's `from` and `to`, a still's `t`), so that `look --at` and `clip` show what the note is about.
- A search finds a note by what it is about (`from`, `to`), not by when it was written (`written`): `nova events --kind note --from -1h` gives the notes about the last hour.
- At most 10 notes a second per camera (one more: `busy`); `text` 200 characters, `by` 32, a stretch of a day; a moment that has come, within the days kept.
- Over HTTP it is `POST`, its options as form fields (`curl --data-urlencode`) or query parameters, and only where the owner started the server with `nova serve --notes`; otherwise `forbidden`.

A detector's plate, read in the picture of 07:59:12.

```
$ nova note gate --kind plate --by detector --at 1797062352.04 --region 0.41,0.55,0.12,0.06 --text AB-123-CD --data '{"confidence": 0.94, "direction": "in"}' --json
{"ok": true, "camera": "gate", "note": {"kind": "plate", "t": 1797062352.04, "time": "2026-12-12 07:59:12.0", "from": {"t": 1797062352.04, "time": "2026-12-12 07:59:12.0"}, "to": {"t": 1797062352.04, "time": "2026-12-12 07:59:12.0"}, "region": "0.41,0.55,0.12,0.06", "text": "AB-123-CD", "data": {"confidence": 0.94, "direction": "in"}, "by": "detector", "written": {"t": 1797062400.0, "time": "2026-12-12 08:00:00.0"}}}
```

An assistant's own finding about the gate's motion event of the night, after it looked (for a person).

```
$ nova note gate --kind animal --by assistant --from 1797041600.04 --to 1797041605.94 --region 0.06,0.64,0.8,0.17 --text "fox, going to the back yard"
written: gate  02:13:20.0  animal by assistant, 5.9 s: fox, going to the back yard  region 0.06,0.64,0.8,0.17
```

A camera that writes no event files.

```
$ nova note yard --kind cat --by assistant --at -5m --json
{"ok": false, "camera": "yard", "error": "not_recorded", "message": "yard writes no event files, and a note goes into them: its owner turns them on with --events in its opts.", "hint": "nova cameras"}
(exit 1)
```

## nova keep

How long recordings and event files stay: what each camera's files hold (from, to, bytes) and its rule, which deletes older ones; it sets the rule. The one command that deletes, and only after a confirmation.

```
nova keep [ID ...] [--days DAYS] [--gb GB] [--none] [--yes] [--dry] [--json]
```

Over HTTP: `GET /v1/keep`, the options as query parameters.

| option | values | default | meaning |
|---|---|---|---|
| ID ... | ids |  | Camera ids; without one, every camera (a rule given is set for each). |
| `--days` | 1 to 3650 |  | Keep this many days of recordings and event files; older ones are deleted, now and from then on. A week is 7, a month 30, three months 90, a year 365. |
| `--gb` | 1 to 100000 |  | Keep at most this many gigabytes (2^30 bytes, as Nova counts them everywhere) of recordings; the oldest go first. |
| `--none` |  |  | Take the rule away: nothing more is deleted (event files: 30 days, as without one). |
| `--yes` |  |  | Set a rule that deletes files now. Without it such a call sets and deletes nothing and says what would go. |
| `--dry` |  |  | Say what the rule (this call's, else the one set) would delete now; set and delete nothing. |
| `--json` |  |  | One JSON object a line, as the reply tables say; without it short lines for a person. (command line alone) |

Give `--none` or `--days`, not both. Give `--none` or `--gb`, not both. Give `--yes` or `--dry`, not both. `--yes` needs `--days` or `--gb`.

**Reply.** One line per camera. Besides `ok` and `camera`:

| field | type | meaning |
|---|---|---|
| `step` | string | read: nothing was asked to change. set: the rule is set (or taken away), and what it deleted now is in the two fields `..._deleted`. confirm: NOTHING is set or deleted: the rule would delete what those two fields say, and `hint` is the call that does it. dry: nothing is set or deleted (`--dry`). |
| `days` | integer or null | The rule's days: this call's (with step confirm or dry: not set yet), else the one in force; null: none by days. |
| `gb` | number or null | The rule's gigabytes, the same way; null: none. |
| `recorded` | recorded or null | What its recordings hold now (after this call); null without any. |
| `event_files` | stored or null | What its event files hold now: `{"from", "to", "bytes", "files"}`; null without any. |
| `recordings_deleted` | stored or null | Recordings the rule deleted now (step set) or would delete (confirm, dry), in the same form; null with step read or where there are none. |
| `event_files_deleted` | stored or null | Event files, the same way. |
| `refused` | string or null | Why Nova will not delete this camera's files (`refused` above): its rule is not enforced; null where nothing is in the way. |
| `hint` | string or null | With step confirm: the same call with `--yes`; null otherwise. |
| `notes` | list of string | What was done in place of what was asked for, and why; usually empty. |

**Errors:** `unknown_camera`, `bad_parameter`, `refused`, `failed`, `forbidden`.

- **A rule**: `--days N` deletes recordings and event files whose last moment is more than N days old, counted back from the camera's newest file of that kind, or from now where that is earlier (a camera that stopped recording keeps its last N days; a clock set forward deletes nothing more). `--gb N` deletes the oldest recordings while they take more than N GB (a GB is 2^30 bytes, as in every text line of Nova). Both together: a file goes when it is past either. Without a rule recordings stay for ever and event files 30 days (removed by the running camera: event files of a camera that has not run can be older).
- **A person's words**: "keep three months" is `--days 90` (a week 7, a month 30, a year 365), "keep 500 GB" `--gb 500`; without an id for every camera, with ids for those. "How far back can I see, and how much disk is that?": `nova keep --json` (`recorded`, `event_files`).
- **Confirm first**: a call whose rule would delete files now sets nothing and deletes nothing: `step` is confirm, `recordings_deleted` and `event_files_deleted` say what would go, and `hint` is the same call with `--yes`. Tell your person what would go and run the hint only after their yes; a yes given with the request ("then do it") counts when what would go is what they asked for, else ask. A rule that deletes nothing now is set at once. With several cameras nothing is set while one of them would lose a file. The `--yes` call counts again (a file may have aged past the line meanwhile) and says what went.
- **Who deletes, when**: Nova itself, with no scheduler: each running camera when it finishes a recording file and every hour, `nova serve` every hour for cameras that do not run, and `nova keep --yes`; never a read. When nothing of Nova runs nothing is deleted; the next start does it. Each deleted file is a line in the camera's log and in `keep.log` beside the rules.
- **Never deleted**: the file being written, a file written to in the last hour, a file whose name is not one the recorder gives (snapshots, clips written with `-o`, anything put there by hand), anything in a sub-folder or behind a link; nothing of a camera whose folder is shared with another camera's or is a folder such as the home folder (`refused`). A camera whose process saw the clock step waits a day.
- Over HTTP `keep` only reads (`dry` too); a rule is set on the computer itself: a request that would set one is `forbidden`.

What a camera's files hold, and its rule (none yet).

```
$ nova keep drive --json
{"ok": true, "camera": "drive", "step": "read", "days": null, "gb": null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": 180}, "event_files": null, "recordings_deleted": null, "event_files_deleted": null, "refused": null, "hint": null, "notes": []}
```

Its person said "keep three months": nothing is set or deleted yet, the reply says what would go.

```
$ nova keep drive --days 90 --json
{"ok": true, "camera": "drive", "step": "confirm", "days": 90, "gb": null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": 180}, "event_files": null, "recordings_deleted": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1789257600.0, "time": "2026-09-13 00:00:00.0"}, "bytes": 171000000000, "files": 90}, "event_files_deleted": null, "refused": null, "hint": "nova keep drive --days 90 --yes", "notes": []}
```

After their yes (for a person).

```
$ nova keep drive --days 90 --yes
drive  keeps 90 days (set now): deleted recordings 2026-06-15 00:00 to 2026-09-13 00:00 (90 files, 159.3 GB)  recordings 2026-09-13 00:00 to 2026-12-12 00:00 (90 files, 159.3 GB)
```

## Reading a stream

A program reads `nova stream` as it would read a camera, here with PyAV. The video is standard output, **the reply
lines are standard error**: the first says where it begins (or, alone, why there is none), the last why it ended:

```python
import json, subprocess, time, av

def watch(camera, since=None):                      # -> (why it ended, the moment of the last picture read)
    cmd = ["nova", "stream", camera, "--json"] + (["--from", f"{since:.3f}"] if since else [])
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)  # bufsize=0: no wait
    first = json.loads(p.stderr.readline())         # the first line, from standard error
    why, last = first.get("error"), since           # (no stream: this line alone, nothing on standard output)
    if first["ok"]:
        with av.open(p.stdout, format="matroska") as c:
            v = c.streams.video[0]
            for frame in c.decode(v):
                last = first["start"]["t"] + float(frame.pts * v.time_base)  # when it came: a WHEN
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
end it with SIGTERM or SIGINT or by closing its standard output (last line `closed`, exit 0). Over HTTP, the lines
are the header `X-Nova-Reply` and the trailer `X-Nova-End`, and PyAV opens the stream itself:
`av.open(f"{NOVA}/v1/cameras/gate/stream", options={"headers": f"Authorization: Bearer {TOKEN}\r\n"})`.

## Being woken

`nova events --wait S` prints the first record written after it starts and ends with exit 0; after S seconds
without one it prints a `timeout` reply and ends with exit 1. Run it in the background, read its line when it
ends, then look; run it again to wait for the next. A motion event's `begin` record is written about a second after
movement began, its `end` record 5 s after it stopped: the first record can be the end of an event that began
before you waited; to see one begin, wait again until a record has `"state": "begin"`. `--kind motion` wakes for
motion alone, `--kind note` for notes alone. `--wait` and `--follow` read the event files: they need a
camera that writes them (`events_on_disk` in `nova cameras`); for others, ask `nova events ID --from -1m` now and
then. Over HTTP the same is `GET /v1/events?wait=S`: the request is held until the record comes.

## Over HTTP

`nova serve`, started by the computer's owner, answers the same commands over HTTP: an agent on another
machine needs the server's address, its token and an HTTP client such as curl. Below, `$NOVA` is the address the
owner gave (`http://127.0.0.1:8600` on the computer itself) and `$TOKEN` the token.

| request | is |
|---|---|
| `GET /v1/cameras` | `nova cameras` |
| `GET /v1/events` | `nova events` |
| `GET /v1/cameras/{camera}/samples` | `nova samples` |
| `GET /v1/cameras/{camera}/look` | `nova look` |
| `GET /v1/cameras/{camera}/clip` | `nova clip` |
| `GET /v1/cameras/{camera}/stream` | `nova stream` |
| `POST /v1/cameras/{camera}/note` | `nova note` |
| `GET /v1/keep` | `nova keep` |
| `GET /v1/files/NAME` | the JPEG or MP4 a reply's `url` names |
| `GET /v1` | `nova api --json`: the table this page is made from |
| `GET /v1/manual` | this page |
| `GET /v1/openapi.json` | `nova api --openapi`: an OpenAPI 3.1 document of these requests |

- Every request has the header `Authorization: Bearer $TOKEN`. Every one is a GET but `note`, a POST, which the
  server takes only where its owner started it with `nova serve --notes` (otherwise `forbidden`, HTTP 403).
  `keep` only reads over HTTP: a rule is set on the computer itself.
- A query parameter is the option's name without its dashes (`from=-10m&width=640`), a flag `follow=1`, several
  cameras `camera=gate&camera=yard`; options marked (command line alone) are refused. Quote the URL for the shell;
  a space in a WHEN is `%20`. A POST takes the same names as form fields (`curl --data-urlencode "text=..."`).
- The body is the `--json` reply, every line one JSON object (`application/x-ndjson`; `samples`, `look` and `clip`
  give one line). `look` and `clip` add `url`: GET it with the same token for the JPEG or the MP4. A `hint` is the
  request that would work.
- The status is 200 when a camera answered (with several cameras each line says its own), else the error's (the
  table above; `(HTTP 404)` under an example). `/v1/files/NAME` serves only names a reply gave, while Nova keeps
  the file.
- `wait=S` holds the request until the first new record, or a `timeout` reply after S s; `follow=1` sends each new
  record as a line while the connection stays open (`curl -sN`).
- `stream` answers with the video itself (`video/x-matroska`, chunked, until the caller leaves); its first line is
  the header `X-Nova-Reply`, its last the trailer `X-Nova-End` (a failure before it begins is a JSON reply, as
  always). FFmpeg reads it as it is:
  `ffplay -headers "Authorization: Bearer $TOKEN"$'\r\n' "$NOVA/v1/cameras/gate/stream"`.

`nova events gate --from 02:00 --to 03:00 --json` over HTTP.

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$NOVA/v1/events?camera=gate&from=02:00&to=03:00"
{"ok": true, "camera": "gate", "from": {"t": 1797040800.0, "time": "2026-12-12 02:00:00.0"}, "to": {"t": 1797044400.0, "time": "2026-12-12 03:00:00.0"}, "source": "files", "events": [{"kind": "animal", "t": 1797041605.94, "time": "2026-12-12 02:13:25.9", "from": {"t": 1797041600.04, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041605.94, "time": "2026-12-12 02:13:25.9"}, "region": "0.06,0.64,0.8,0.17", "text": "fox, going to the back yard", "data": null, "by": "assistant", "written": {"t": 1797060600.0, "time": "2026-12-12 07:30:00.0"}}, {"kind": "motion", "state": "end", "t": 1797041606.0, "time": "2026-12-12 02:13:26.0", "from": {"t": 1797041600.044, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041606.0, "time": "2026-12-12 02:13:26.0"}, "seconds": 6.0, "more": false, "notes": [], "found_by": "both", "base_bytes": 227, "region": "0,0.5556,0.375,0.3333", "region_at": {"t": 1797041600.044, "time": "2026-12-12 02:13:20.0"}, "peak_ratio": 11.2, "pictures": 60, "bytes": 145170, "key_pictures": 3}], "found": 2, "notes": [], "hint": null}
```

A sheet of the last minute: its `url` is the JPEG.

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$NOVA/v1/cameras/gate/look?from=-60s&tiles=4&width=640"
{"ok": true, "camera": "gate", "url": "/v1/files/gate-20261212-080000-000.jpg", "source": "memory", "bytes": 13870, "width": 640, "height": 360, "stills": [{"t": 1797062340.04, "time": "2026-12-12 07:59:00.0"}, {"t": 1797062360.04, "time": "2026-12-12 07:59:20.0"}, {"t": 1797062380.04, "time": "2026-12-12 07:59:40.0"}, {"t": 1797062398.04, "time": "2026-12-12 07:59:58.0"}], "columns": 2, "source_width": 640, "source_height": 360, "region": "0,0,1,1", "age_seconds": 2.0, "decoded": 4, "ms": 12, "notes": []}
```

The JPEG itself, with the same token.

```
$ curl -s -H "Authorization: Bearer $TOKEN" -o sheet.jpg "$NOVA/v1/files/gate-20261212-080000-000.jpg"
(HTTP 200, image/jpeg, into sheet.jpg)
```

A failure: the status says it too, and `hint` is the request that would work.

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$NOVA/v1/cameras/yard/clip?from=02:13:20&to=02:13:26"
{"ok": false, "camera": "yard", "error": "not_held", "message": "nothing in memory from that time: it holds 07:58:00.0 to 07:59:59.9 (120 s; a longer --recent, its owner's option, keeps more)", "hint": "GET /v1/cameras/yard/clip?from=1797062280.0", "held": {"from": {"t": 1797062280.04, "time": "2026-12-12 07:58:00.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 119.9, "bytes": 245340}}
(HTTP 404)
```

Waiting to be woken: nothing new came within the second.

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$NOVA/v1/events?camera=gate&wait=1"
{"ok": false, "camera": "gate", "error": "timeout", "message": "no new record in 1 s.", "hint": "GET /v1/events?camera=gate&wait=1"}
(HTTP 504)
```

A note, from a detector on another machine (`nova note gate --kind plate ...`).

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$NOVA/v1/cameras/gate/note" \
    --data-urlencode kind=plate \
    --data-urlencode by=detector \
    --data-urlencode at=1797062352.04 \
    --data-urlencode region=0.41,0.55,0.12,0.06 \
    --data-urlencode text=AB-123-CD \
    --data-urlencode 'data={"confidence": 0.94, "direction": "in"}'
{"ok": true, "camera": "gate", "note": {"kind": "plate", "t": 1797062352.04, "time": "2026-12-12 07:59:12.0", "from": {"t": 1797062352.04, "time": "2026-12-12 07:59:12.0"}, "to": {"t": 1797062352.04, "time": "2026-12-12 07:59:12.0"}, "region": "0.41,0.55,0.12,0.06", "text": "AB-123-CD", "data": {"confidence": 0.94, "direction": "in"}, "by": "detector", "written": {"t": 1797062400.0, "time": "2026-12-12 08:00:00.0"}}}
```

What a rule of 90 days would delete (without `dry` it would set one: `forbidden` over HTTP).

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$NOVA/v1/keep?camera=drive&days=90&dry=1"
{"ok": true, "camera": "drive", "step": "dry", "days": 90, "gb": null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": 180}, "event_files": null, "recordings_deleted": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1789257600.0, "time": "2026-09-13 00:00:00.0"}, "bytes": 171000000000, "files": 90}, "event_files_deleted": null, "refused": null, "hint": null, "notes": []}
```

The stream: the video itself (here the camera was stopped after ten seconds of it); its first line came in the header `X-Nova-Reply`.

```
$ curl -s -H "Authorization: Bearer $TOKEN" -o gate.mkv "$NOVA/v1/cameras/gate/stream?from=-10s"
(HTTP 200, video/x-matroska, into gate.mkv)
```

Without the token.

```
$ curl -s "$NOVA/v1/cameras"
{"ok": false, "camera": null, "error": "unauthorized", "message": "This server needs the header `Authorization: Bearer TOKEN` with its token; its owner has it.", "hint": null}
(HTTP 401)
```

## Limits

- Nova does not know what a picture shows; its events are sizes and levels. Wind in a tree, rain, headlights and
  the change from day to night (an event cut at 5 min, `"more": true`) are motion to it.
- `look` and `clip` reach back as far as memory (`held`) or the recordings (`recorded`) do; a camera that does
  not record cannot show what memory no longer holds.
- One clip at a time per camera; a clip is one connection or one recording's file, 15 min at most; only a copy of
  the recordings has sound.
- These commands never start, stop or change a camera, and no reply carries a camera's address or password. `note`
  only adds a record: it cannot change or remove one, Nova's or a note. Only a `keep` rule removes anything: whole
  files older than it, confirmed first.
- `stream` is live from memory on: it begins at most as far back as memory holds, four at a time per camera, video
  alone; not yet on Windows.
- Files Nova writes without `-o`/`--dir` are removed by it: stills after an hour, clips after a day.
- `nova serve` answers 32 requests at a time (a held `wait` or `follow` counts); one more is told `busy`.

## Version

`api: 1`. Fields and options are added without changing it; one that is renamed or removed raises it.
