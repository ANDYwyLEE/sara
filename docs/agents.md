# Sara for programs and AI agents

Sara shows, records and remembers IP cameras on this computer. Each running camera keeps its last minutes of video
in memory, may record to disk, and writes down as it happens what moved, what was loud and when its connection
went. Sara measures sizes and levels; what a picture shows (a person, a fox, the light) is for you to judge, and
what you found you can leave with the camera as a note.

This is the core of the manual, API version 1. **Before a command's first use, read its page: `sara api CMD`**
(the same text as `sara CMD --help`): what each option and reply field means, its errors, notes and real examples.
`sara api http` is the page for an agent on another machine; `sara api --all` prints the core and every page as one
document, `sara api --json` the table they are made from.

## Commands

- `sara cameras [ID ...] [--json]`: What cameras there are: whether each runs, its picture, what its memory and its event files hold.
- `sara events [ID ...] [--from WHEN] [--to WHEN] [--kind KIND,...] [--wait S] [--limit LIMIT] [--follow] [--count] [--json]`: What happened: motion, sound and the connection, with their times.
- `sara samples ID [--from WHEN] [--to WHEN] [--json]`: The raw numbers of every second: pictures, their bytes, the sound level.
- `sara look [ID ...] [--at WHEN] [--from WHEN] [--to WHEN] [--tiles TILES] [--zoom rx,ry,rw,rh] [--width WIDTH] [-o FILE] [--dir DIR] [--together] [--json]`: Pictures as JPEG (snapshots): a still of now or of a moment memory or the recordings hold, a sheet of several moments, or a region in the camera's own pixels; a camera that does not run is connected to for a still of now.
- `sara clip ID --from WHEN [--to WHEN] [--as copy|keys|video] [--width WIDTH] [--fps FPS] [--speed SPEED] [-o FILE] [--dir DIR] [--json]`: Video as MP4: a stretch of memory or of the recordings as it is, or made small to be read.
- `sara stream ID [--from WHEN] [--json]`: The camera's video live, its packets as they came, as a Matroska stream on standard output: for a program with its own decoder that watches every picture.
- `sara note ID --kind KIND --by BY [--at WHEN] [--from WHEN] [--to WHEN] [--region rx,ry,rw,rh] [--text TEXT] [--data JSON] [--json]`: Writes a finding into a camera's event record: a plate a detector read, what an agent saw.
- `sara keep [ID ...] [--days DAYS] [--gb GB] [--none] [--yes] [--dry] [--json]`: How long recordings and event files stay: what each camera's files hold (from, to, bytes) and its rule, which deletes older ones; it sets the rule.
- `sara screens [--json]`: The monitors, numbered from the left, the part of each that windows can use, and the camera windows on it.
- `sara place [ID ...] [--screen S] [--grid CxR] [--cell N] [--span CxR] [--fill] [--gap PX] [--geometry x,y,w,h] [--zoom rx,ry,rw,rh] [--fullscreen on|off] [--front] [--dry] [--json]`: Says where camera windows are, or puts them: in a grid on a screen, at an exact place, with a zoomed region, fullscreen, in front.

None of these commands starts, stops or changes a camera (the owner does, with the launcher: `sara start`), and no
reply carries a camera's address or password. `note` only adds a record. Only a `keep` rule deletes: whole files
older than it, and a rule that would delete files now is confirmed first. `screens` and `place` arrange the windows
of running cameras on this computer's monitors: of its command line alone, not over HTTP or MCP.

## Words

| word | meaning |
|---|---|
| camera, ID | The id of a camera: the name of its section in Sara's cameras.ini, as `sara cameras` lists them. Ids are plain words beside the options (`sara look gate --json`, never `--camera`); a command that takes several (`[ID ...]`) means every camera when given none. |
| WHEN | A moment in a request (`--at`, `--from`, `--to`): `now`; a time ago, `-10s`, `-5m`, `-2h`, `-3d` (a day is 24 hours); a time of day on this computer's clock, `14:03` or `14:03:20.5` (the last time the clock showed it: today, or yesterday when today's is still to come); a day and a time, `"2026-12-12 02:13:20"`; seconds since 1970, `1797038000.5`. Quote a WHEN that has a space. |
| moment | A moment in a reply: `{"t": seconds since 1970, "time": "YYYY-MM-DD HH:MM:SS.d"}`, `time` on this computer's clock, its tenths cut, not rounded. `t` can be given back as a WHEN, unchanged. |
| from, to | A stretch of time: two WHENs in a request, two moments in a reply. `--to` left out means now. |
| time of a picture | When its packet arrived at this computer, not the camera's own clock (cameras' clocks step and start again). |
| picture, key picture | A picture is one frame of the video. A key picture can be decoded by itself; cameras send one every 1 to 4 s. The pictures between hold only what changed since the one before, so their size in bytes measures movement. |
| memory, held | The packets a running camera keeps in memory, as they came: as far back as its `--recent` option says, else since its last key picture. `held` says what it holds: `{"from": moment, "to": moment, "seconds", "bytes"}`. |
| recordings, recorded | The video files a camera that records writes to disk (its owner's option), days or weeks of it. `look` and `clip` take a moment from memory where memory holds it, else from the recordings, also while the camera does not run; `source` in their reply says which. `recorded` says what the recordings hold: `{"from": moment, "to": moment, "seconds", "bytes", "files"}`, with gaps where the camera did not record. |
| region | A place in the picture as `rx,ry,rw,rh`: its left edge, top edge, width and height, each a fraction of the picture from 0 to 1 (`0.5,0.5,0.5,0.5` is the lower right quarter). The same text wherever a place is said: `region` in a reply and in a note, the value of `look --zoom` (which shows only that region) and of `note --region`. |
| width, height | Pixels. |
| units | A name says its unit: `bytes`, `seconds`, `ms` (milliseconds), `_dbfs` (a sound level in decibels below full scale: 0 is the loudest, -100 silence), `_ratio` (times the baseline), `fps` (pictures a second). A count has none (`pictures`). |
| event | A record of what happened at a camera. Sara's own: `motion`, `sound` (each a `begin` and an `end` record), `lost` (the connection went) and `back` (it came back). A **note** is a record written in from outside with `sara note`: a detector's plate, an agent's finding; its kind is its writer's word (`plate`, `fox`), never one of Sara's, and `by` says who wrote it. Sara stores and serves notes and never reads their meaning. |

## Replies and errors

Every command takes `--json`: each line it prints is then one JSON object (more lines come where its page says so), and every object has `ok` and `camera`; without it the same reply comes as short lines for a person. A reader keeps the fields it knows: later versions add fields, never take one away. Every reply goes to standard output, but `stream`'s (standard error: its standard output is the video). `--from` comes before `--to` (events, samples, look, clip, note). Give `-o` or `--dir`, not both (look, clip). Give `--at` or `--from`, not both (look, note). `--to` needs `--from` (look, note). `-o FILE` and `--dir DIR` write a file where you say; without them Sara chooses the place and removes stills after an hour, clips after a day.

Fields of several replies (a page names them):

| field | type | meaning |
|---|---|---|
| `notes` | list of string | What was done in place of what was asked for, and why; usually empty. |
| `path` | string | The file written, an absolute path on this computer (not over HTTP: `url` there). |
| `url` | string | Over HTTP: the path on the server to GET, with the same token, for the file itself. |
| `source` | string | memory, files (the recordings), or camera (`look`: a connection made for this still, the camera does not run or was on standby): where the pictures came from. |
| `source_width` | integer | The camera's picture: its width. |
| `source_height` | integer | The camera's picture: its height. |
| `decoded` | integer | Pictures decoded to make it (the cost; 0 for a copy). |
| `ms` | integer | How long it took to make, in milliseconds. |

A reply that has nothing has `ok: false` and:

| field | type | meaning |
|---|---|---|
| `error` | string | One code of the list below. |
| `message` | string | What happened, in one sentence. |
| `hint` | string or null | The call that would work, where there is one. |
| `held` | held | What the camera's memory holds; there only where the camera keeps pictures. |
| `recorded` | recorded | What the camera's recordings hold; there only where it has recordings. |

| error | exit | HTTP | meaning |
|---|---|---|---|
| `unknown_camera` | 2 | 404 | No camera has this id in cameras.ini; the message lists the ids there are. |
| `bad_parameter` | 2 | 400 | An option or its value is not one this command takes: the message says which (for an option it does not know, the ones it takes) and `hint` names the command's page. |
| `not_running` | 1 | 409 | The camera is not running (or runs a Sara that predates this command); only its owner starts it. (`sara look ID`, a still of now, connects to such a camera instead; over HTTP it answers this.) |
| `not_held` | 1 | 404 | Neither the camera's memory nor its recordings hold that time; `held` and `recorded` say what they hold, `hint` asks for the nearest moment one of them has. |
| `not_recorded` | 1 | 404 | What was asked for is written to disk only with the camera's `--events` option, and this camera does not write it (or not for that time); a note goes into those files, so it needs that option too. |
| `no_pictures` | 1 | 409 | The camera has no picture that can be made into one yet: none has come, no key picture yet, or its video cannot be decoded here; the message says which. |
| `busy` | 1 | 429 | The camera is making a clip (one at a time per camera), gives 4 streams already, or took 10 notes in the last second; or over HTTP the server answers 32 requests already (a held `wait` or `follow` counts). Ask again soon. |
| `timeout` | 1 | 504 | The camera did not answer in time, or a camera `look` connected to sent no key picture in time (or `--wait` ended without a new record). |
| `failed` | 1 | 500 | Something went wrong inside Sara, or a camera `look` connects to cannot be reached or refuses; the message says what, the camera's log says more. |
| `unauthorized` |  | 401 | Over HTTP: the request has no header `Authorization: Bearer TOKEN` with the server's token. |
| `not_found` | 2 | 404 | The manual has no such page (the message lists its pages); over HTTP also: no such path, or a file the server no longer keeps. |
| `forbidden` |  | 403 | Over HTTP: the server takes no notes (its owner allows them by starting it with `sara serve --notes`), or the request would set a `keep` rule, which is set on the computer itself. |
| `no_window` | 1 |  | The camera runs without a window (headless, `sara record`, on standby): nothing to place. |
| `no_display` | 1 |  | No camera window is open and this shell cannot reach the display (ssh, a service); `hint` names it (`DISPLAY=:0 sara screens`). |
| `refused` | 1 | 409 | Sara will not delete this camera's files: its folder is shared with another camera's (the same folder, or one inside the other), or is a folder such as the home folder; the message says which. Its owner gives the camera a folder of its own in cameras.ini. |

The exit code is 0 when every reply is ok, 2 when the request itself is wrong, else 1. A code without an exit code comes over HTTP alone, one without an HTTP status on the command line alone.

## A way of working, cheapest first

1. `sara cameras --json`: which cameras run, how far back each one's memory (`held`), its recordings
   (`recorded`) and its event files (`events_since`) reach. About 50 ms.
2. `sara events --from WHEN --json`: what happened, with moments. About 50 ms for a day of files. No pictures.
   The latest motion: `sara events ID --kind motion --limit 1 --json` (a `begin` record: it is still going on).
3. `sara samples ID --from WHEN --to WHEN --json`: the numbers of every second around a moment, where an event
   is doubtful or missing.
4. `sara look --together --json`: every running camera in one JPEG, each still with its id: one picture to read,
   not one per camera; then `look ID` at the one that matters.
5. `sara look ID --from WHEN --to WHEN --tiles N --width W --json`: a sheet of stills over an event's stretch,
   one JPEG. 50 ms to 2 s.
6. `sara look ID --at WHEN --zoom rx,ry,rw,rh --json`: one still, a region in the camera's own pixels. 20 to
   600 ms. For a motion event with a `region`: `--at` its `region_at` and `--zoom` its `region` show what moved.
7. `sara clip ID --from WHEN --to WHEN --as keys --json`: video, made small. 0.2 to 1 s for five minutes;
   `--as copy` is exact and large, `--as video` full motion and slower.

To be woken by what happens next: `sara events ID --wait S --json` in the background ends with the first new
record (page `events`, "Being woken").

A JPEG or a video's picture of W x H pixels costs a model about W x H / 784 tokens (1280x720: about 1200;
640x360: about 300; a sheet is one picture). Read the file a reply's `path` names (over HTTP: GET its `url`);
ask for the width that is enough, and for `--zoom` where a detail matters. A model shrinks a picture larger than
its limit first (Claude's models: one to four million pixels): beyond it a wider `--width` shows no more, `--zoom`
does. A still under about 200 pixels wide shows little: fewer stills, or a wider sheet. An event's `from` and
`to` go straight into `look` and `clip` as `--from` and `--to`, as numbers (`t`).

Memory reaches back minutes or less (`held`), event files days, and a camera that records has its recordings
(`recorded`): there an event of last night can still be seen, from the files (`source`), as fast as from memory
for a still, where `recorded` reaches back that far. A camera that does not record can show an event only while
memory holds it: look at a fresh event at once, and ask `events` for the stretch since your last question rather
than for hours.

To arrange windows: `sara screens --json` (the monitors), then
`sara place ID ... --screen S --grid CxR --json`; its reply is where each window ended up, and `overlaps` empty
everywhere means none covers another. Before changing a person's arrangement, `sara layout save NAME` (`sara layout
apply NAME` brings it back).

## Over HTTP

`sara serve`, started by the computer's owner, answers the same commands to an agent on another machine: one
request a command line (`GET /v1/cameras/gate/look?at=-10s&width=640`), the options' names as query
parameters, the `--json` reply as the body, the owner's token in every request. Its page: `sara api http`. Over
HTTP this core is `GET /v1/manual`, a page `GET /v1/manual/CMD`, everything `GET /v1/manual?all=1`.
`sara mcp` gives an AI app these commands as MCP tools (`sara serve` at `/mcp` too); its page: `sara api mcp`.

## Limits

- Sara does not know what a picture shows; its events measure sizes, changed cells and levels. Wind in a tree,
  rain, headlights, a lamp that goes on, the shadows of branches in the sun and reflections are motion to it;
  what a change is (a car, a person) is a detector's to say.
- Small lights that blink are no motion in steady light (their cells remember them), but while daylight comes or
  goes and in a camera's night mode they begin event after event with `key_pictures` 1, `seconds` 0 and nearly the
  same `region` (a string of lights on a shelf: 450 in 22 hours). Such a run is a place that changes, not something
  that came; the camera's owner can leave the place out (`--motion-ignore`: `motion_ignore` of `cameras`).
- A clip is one connection or one recording's file, 15 min at most.

## Version

`api: 1`. Fields and options are added without changing it; one that is renamed or removed raises it.

## sara cameras

```
sara cameras [ID ...] [--json]
```

What cameras there are: whether each runs, its picture, what its memory and its event files hold.

**Reply.** One line per camera. Its fields:

| field | type | meaning |
|---|---|---|
| `name` | string | Its name as people know it. |
| `description` | string or null | The owner's line on where the camera is and what it is for (`description` in cameras.ini); null where none. |
| `running` | boolean | Its process runs. Only a running camera has memory; `look --at` and `clip` reach its recordings also while it does not run. |
| `started` | moment or null | Since when this camera's process runs; null when it does not run. |
| `playing` | boolean or null | Pictures are coming now; false while it reconnects. |
| `standby` | boolean | It is on standby (`sara standby ID`): its process runs and holds no connection to the camera until a still of now, a clip or a stream is asked of it, stays connected while it is used and a minute after, then disconnects; `playing` is false and `held` null while it has no connection, and its picture's facts are the ones it learned at its start. |
| `width` | integer or null | Its picture's width. |
| `height` | integer or null | Its picture's height. |
| `fps` | number or null | Pictures a second over the last 10 s. |
| `video_codec` | string or null | h264, hevc, ... |
| `audio_codec` | string or null | Its sound's codec (pcm_mulaw, aac, ...); null without sound. |
| `held` | held or null | What its memory holds now; null when it does not run, or is on standby without a connection. |
| `recorded` | recorded or null | What its recordings hold; null without any. |
| `events_on_disk` | boolean | It writes events and samples to disk (`--events`): `events` and `samples` reach back days, also while it does not run, and it takes notes (`sara note`). Otherwise they reach back an hour, from a running camera's memory. |
| `events_since` | moment or null | The oldest record on disk. |
| `motion_area` | list of string or null | Where its owner has motion by pictures looked for (`--motion-area`: regions as `region` has them); empty: the whole picture. null when it does not run, or where key pictures are not compared (a camera on standby). |
| `motion_ignore` | list of string or null | Where what changes is no motion by pictures (`--motion-ignore`); empty: nowhere. null as `motion_area`. |
| `overlay` | string or null | What its window says while it has no picture ("Unreachable: ..."); null while pictures come. |

`held`:

| field | type | meaning |
|---|---|---|
| `from` | moment or null | Its oldest key picture: the earliest moment `look` and `clip` can show; null while it holds none. |
| `to` | moment or null | Its newest packet; null while it holds none. |
| `seconds` | number | From `from` to `to`. |
| `bytes` | integer | The packets' size. |

**Errors:** `unknown_camera`, `bad_parameter`.

Every camera.

```
$ sara cameras --json
{"ok": true, "camera": "gate", "name": "Front gate", "description": "The drive's gate, seen from the house: who comes in", "running": true, "started": {"t": 1797055200.0, "time": "2026-12-12 06:00:00.0"}, "playing": true, "standby": false, "width": 640, "height": 360, "fps": 10.0, "video_codec": "h264", "audio_codec": null, "held": {"from": {"t": 1797062280.04, "time": "2026-12-12 07:58:00.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 119.9, "bytes": 245340}, "recorded": {"from": {"t": 1797041520.04, "time": "2026-12-12 02:12:00.0"}, "to": {"t": 1797041700.04, "time": "2026-12-12 02:15:00.0"}, "seconds": 180.0, "bytes": 388762, "files": 1}, "events_on_disk": true, "events_since": {"t": 1797041520.0, "time": "2026-12-12 02:12:00.0"}, "motion_area": [], "motion_ignore": ["0.75,0,0.25,0.1111"], "overlay": null}
{"ok": true, "camera": "yard", "name": "yard", "description": null, "running": true, "started": {"t": 1797055200.0, "time": "2026-12-12 06:00:00.0"}, "playing": true, "standby": false, "width": 640, "height": 360, "fps": 10.0, "video_codec": "h264", "audio_codec": "aac", "held": {"from": {"t": 1797062280.04, "time": "2026-12-12 07:58:00.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 119.9, "bytes": 245340}, "recorded": null, "events_on_disk": false, "events_since": null, "motion_area": [], "motion_ignore": [], "overlay": null}
{"ok": true, "camera": "porch", "name": "porch", "description": null, "running": false, "started": null, "playing": null, "standby": false, "width": null, "height": null, "fps": null, "video_codec": null, "audio_codec": null, "held": null, "recorded": null, "events_on_disk": false, "events_since": null, "motion_area": null, "motion_ignore": null, "overlay": null}
{"ok": true, "camera": "drive", "name": "drive", "description": null, "running": false, "started": null, "playing": null, "standby": false, "width": null, "height": null, "fps": null, "video_codec": null, "audio_codec": null, "held": null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": 180}, "events_on_disk": false, "events_since": null, "motion_area": null, "motion_ignore": null, "overlay": null}
```

The same for a person.

```
$ sara cameras
gate   running  640x360 h264 10 fps  memory 07:58:00.0 to 07:59:59.9 (0:01:59, 240 kB)  recordings 2026-12-12 02:12 to 02:15 (1 files, 1 MB)  events on disk since 2026-12-12 02:12  (Front gate)
       The drive's gate, seen from the house: who comes in
yard   running  640x360 h264 10 fps + aac  memory 07:58:00.0 to 07:59:59.9 (0:01:59, 240 kB)
porch  not running
drive  not running  recordings 2026-06-15 00:00 to 2026-12-12 00:00 (180 files, 318.5 GB)
```

## sara events

```
sara events [ID ...] [--from WHEN] [--to WHEN] [--kind KIND,...] [--wait S] [--limit LIMIT] [--follow] [--count] [--json]
```

What happened: motion, sound and the connection, with their times. The cheapest question, and the first.

| option | values | default | meaning |
|---|---|---|---|
| `--from` | WHEN | `-1h` | Where the stretch begins. |
| `--kind` | motion,sound,lost,back,note |  | Only these kinds, comma-separated: Sara's (`lost` brings `back` with it), `note` for every note, or a note's own kind (`plate`). |
| `--wait` | 1 to 86400 |  | Print the first record written from now on and end (exit 0); end with `timeout` (exit 1) after this many seconds without one. What an agent runs in the background to be woken. `--kind` chooses which records wake it. |
| `--limit` | 1 to 100000 | `50` | A search gives at most this many records per camera, the newest; `found` says how many there were and `hint` asks for the ones before. |
| `--follow` |  |  | Print every record from now on as it is written, until stopped (over HTTP: while the connection stays open). |
| `--count` |  |  | How many, not what: each camera's `counts` by kind and its `last`, in place of `events`. For several cameras or a long stretch, ask this first. |

Give `--wait` or `--follow`, not both. `--count` does not go with `--follow`: it answers once, how many; `--follow` goes on with every record. `--count` does not go with `--wait`: `--wait` answers with the record that comes, which is not counted.

**Reply.** A search: one line per camera, its records in `events` (with `--count`: their number by kind in `counts`). `--follow` and `--wait`: one line per new record, in `events` alone. Its fields:

| field | type | meaning |
|---|---|---|
| `from` | moment | Where the search began: as asked, or where the camera's memory begins. In a search. |
| `to` | moment | Where it ended. In a search. |
| `source` | string | files (the camera writes them with `--events`) or memory (the last hour of a running camera). In a search. |
| `events` | list of event | The records, oldest first. A search gives an event once: by its end record, or its begin record while it goes on. |
| `counts` | object | With `--count`: how many records by kind (motion, sound, lost, back, then notes' kinds by name), only kinds that came; empty when nothing happened. |
| `last` | moment or null | With `--count`: the newest counted record's moment; null when none. |
| `found` | integer | How many records the search found: more than `events` holds when `--limit` left out the oldest. In a search. |
| `notes` | list of string | A stretch cut to what memory holds; usually empty. In a search. |
| `hint` | string or null | Where `--limit` left records out: the call that gives the ones before (a record whose stretch reaches over the cut comes in both); null when all are here. In a search. |

`event`:

| field | type | in | meaning |
|---|---|---|---|
| `kind` | string | all | motion, sound, lost or back: Sara's; any other word: a note's. |
| `t` | number | all | The record's moment: an event's begin in its begin record, its end in its end record; a note's `to`. |
| `time` | string | all | The same as local text. |
| `state` | string | motion, sound | begin or end. |
| `from` | moment | motion, sound, notes | When the event began; what a note is about begins. |
| `to` | moment | end records, notes | When it ended: the last active picture or sound frame; a note's end (its `from` for a moment). |
| `seconds` | number | end records, back | How long the event lasted; of `back`: how long the connection was gone. |
| `more` | boolean | end records | true: cut at its longest (5 min) while it went on; a new event follows. |
| `notes` | list of string | end records | Why it ended otherwise ("Sara stopped"); usually empty. |
| `so_far` | object | begin records | In a search, while it goes on at a running camera: what its end record would say now (`to`, `seconds`, `found_by`, `region`, `region_at`, `peak_ratio`, `key_pictures`; sound: `peak_dbfs`, `sound_frames`). |
| `found_by` | string | motion | What found the motion: `sizes`, `pictures` or `both` (the two signals below). In a begin record: what began it. |
| `base_bytes` | integer or null | motion | The sizes' baseline when the event began (`sara api samples` says how it is made); null while it is learned. |
| `peak_ratio` | number or null | motion end | The largest second's mean size (without its largest picture) as a multiple of the baseline; null where the sizes found nothing. |
| `pictures` | integer | motion end | Pictures in the seconds the sizes found active (0 where they found none). |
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

**Errors:** `unknown_camera`, `bad_parameter`, `not_recorded`, `timeout`.

- Motion is found by the pictures' **sizes** and by **pictures** compared (the rule, to be redone from the numbers: `sara api samples`); what each can see: **sizes** see anything that changes many pictures in a row, also something that passes between two key pictures, but nothing at a camera that sends a constant bit rate (a flat `other_bytes`), and they say not where. **Pictures** see where (`region`, for `look --zoom`) also at a constant bit rate, but only what differs from one key picture to the next (one every 1 to 4 s: something that comes and goes between two is missed, and something that stops moving is no longer seen), not a thing smaller than about a cell, not what moves over more than half the picture, and not a thing that shows a cell a look it showed in the last 30 min (one that comes back to where it stood, looking as it did then, can be silent; one that leaves a cell is found where it goes, not where it was). Something that moves at most key pictures from the camera's start on in the same cells is left out there until it rests; leaves in the wind that begin later are motion. An event with `found_by` `sizes` and no `region`: look at the whole picture. Where `changed_cells` is null in every second, key pictures are not compared (the owner set SARA_MOTION_PICTURES=0, or no decoder on the CPU takes the camera's codec): motion is then found by sizes alone.
- **Sound** is active 12 dB above the room's own level (`base_dbfs`) and above -50 dBFS.
- **lost** says why the connection went, once however many attempts fail; **back** how long it was gone.
- Sara's rule does not judge what moved (a person, a cat, the light): `look` shows it.
- A camera with `--events` (`events_on_disk` in `sara cameras`) answers from its files, days back, also while it does not run; any other running camera from its memory, the last hour. Without ids, a camera that neither runs nor has files is left out; named, it answers `not_recorded`. `--follow` and `--wait` read the files.
- **Notes** (`sara note`) come in every answer like Sara's records, by their `to`: a search finds a note whose stretch meets its own, also one written later about the past, and `--follow` and `--wait` wake for one when it is written, whatever day it is about.

How many events each camera had in the last six hours (for a person; `--json` for a program): the first question about several cameras or a long stretch.

```
$ sara events --count --from -6h
gate   motion 2, lost 1, back 1, animal 1  (last 07:59:14)
yard   sound 1  (last 07:19:41)
yard   ! yard writes no event files (--events): its memory holds events since 2026-12-12 07:00:00.0 (an hour at most); nothing before that can be searched
```

What happened at the gate between 2 and 3 at night.

```
$ sara events gate --from 02:00 --to 03:00 --json
{"ok": true, "camera": "gate", "from": {"t": 1797040800.0, "time": "2026-12-12 02:00:00.0"}, "to": {"t": 1797044400.0, "time": "2026-12-12 03:00:00.0"}, "source": "files", "events": [{"kind": "animal", "t": 1797041605.94, "time": "2026-12-12 02:13:25.9", "from": {"t": 1797041600.04, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041605.94, "time": "2026-12-12 02:13:25.9"}, "region": "0.06,0.64,0.8,0.17", "text": "fox, going to the back yard", "data": null, "by": "assistant", "written": {"t": 1797060600.0, "time": "2026-12-12 07:30:00.0"}}, {"kind": "motion", "state": "end", "t": 1797041606.0, "time": "2026-12-12 02:13:26.0", "from": {"t": 1797041600.044, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041606.0, "time": "2026-12-12 02:13:26.0"}, "seconds": 6.0, "more": false, "notes": [], "found_by": "both", "base_bytes": 227, "region": "0,0.5556,0.375,0.3333", "region_at": {"t": 1797041600.044, "time": "2026-12-12 02:13:20.0"}, "peak_ratio": 11.2, "pictures": 60, "bytes": 145170, "key_pictures": 3}], "found": 2, "notes": [], "hint": null}
```

The last hour of a camera that writes no files: from its memory.

```
$ sara events yard --json
{"ok": true, "camera": "yard", "from": {"t": 1797058800.0, "time": "2026-12-12 07:00:00.0"}, "to": {"t": 1797062400.0, "time": "2026-12-12 08:00:00.0"}, "source": "memory", "events": [{"kind": "sound", "state": "end", "t": 1797059981.96, "time": "2026-12-12 07:19:41.9", "from": {"t": 1797059980.0, "time": "2026-12-12 07:19:40.0"}, "to": {"t": 1797059981.96, "time": "2026-12-12 07:19:41.9"}, "seconds": 2.0, "more": false, "notes": [], "base_dbfs": -50.1, "peak_dbfs": -20.3, "sound_frames": 50}], "found": 1, "notes": [], "hint": null}
```

### Being woken

`sara events --wait S` prints the first record written after it starts and ends with exit 0; after S seconds
without one it prints a `timeout` reply and ends with exit 1. Run it in the background, read its line when it
ends, then look; run it again to wait for the next. A motion event's `begin` record is written about a second after
movement began, its `end` record 5 s after it stopped: the first record can be the end of an event that began
before you waited; to see one begin, wait again until a record has `"state": "begin"`. `--kind motion` wakes for
motion alone, `--kind note` for notes alone. `--wait` and `--follow` read the event files: they need a
camera that writes them (`events_on_disk` in `sara cameras`); for others, ask `sara events ID --from -1m` now and
then. Over HTTP the same is `GET /v1/events?wait=S`: the request is held until the record comes. Over MCP the
`timeout` is an answer, not a failed call.

## sara samples

```
sara samples ID [--from WHEN] [--to WHEN] [--json]
```

The raw numbers of every second: pictures, their bytes, the sound level. For a rule of one's own, or to see why an event was or was not found.

| option | values | default | meaning |
|---|---|---|---|
| `--from` | WHEN | `-1m` | Where the stretch begins. |

**Reply.** One line, the seconds in `samples`. Its fields besides the core's (`notes`):

| field | type | meaning |
|---|---|---|
| `from` | moment | The first second given. |
| `to` | moment | The last second given. |
| `source` | string | files or memory, as for `events`. |
| `samples` | list of sample | One record a second, oldest first. A minute in which nothing came at all (the camera was off) has none. |

`sample`:

| field | type | meaning |
|---|---|---|
| `t` | number | The second's start, seconds since 1970. |
| `time` | string | The same as local text. |
| `pictures` | integer | Pictures that came in that second (0: none came). |
| `key_bytes` | integer | Bytes of the key pictures among them. |
| `other_bytes` | integer | Bytes of the others: what changed, the number motion is found in. |
| `largest_other_bytes` | integer or null | Bytes of the largest of the others (0: none came), which the motion rule leaves out of the second's mean; null in seconds a Sara before 2026-12-12 wrote. |
| `sound_dbfs` | number or null | The loudest sound frame of that second; null without sound. |
| `changed_cells` | integer or null | Of the 144 cells (16x9) of the key picture of that second, how many changed against the key picture before: the number motion by pictures is found in (of a camera with `motion_area` or `motion_ignore`, the watched cells alone, unless more than 72 changed: that is the light, and all are counted). null where no key picture was compared (most seconds; and where key pictures are not decoded). |

**Errors:** `unknown_camera`, `bad_parameter`, `not_recorded`, `timeout`.

- **Motion** is found two ways, and one thing that moved is one event. **By sizes** (no picture is decoded): each second's mean size of the pictures that are not key pictures, without the largest of them, from `samples`: (`other_bytes` - `largest_other_bytes`) / (`pictures` - 1, less one more where `key_bytes` is not 0), where that leaves 5 pictures or more; a second with fewer (a slower camera), or with `largest_other_bytes` null, is taken whole, `other_bytes` / its pictures that are not key pictures, with the seconds before it added until there are 5. So one large picture is no motion by itself in a second of more than 5 that are not key pictures: a thing that moves makes several larger. The second is active above 2 times the baseline and 300 bytes above it; the baseline (`base_bytes`) is taken from the last 90 s that were not active: their values sorted, the one at 90 % (index floor(0.9 x their number), counting from 0), so that a rhythm of the camera's own (seconds of large pictures at a fixed beat) is part of it. 20 seconds in a row, the last of them active, whose means stay within 1.5 times of each other are a new level (the light went on), not motion: an event ends where they began, and they become the baseline. **By pictures**: every key picture is made 64x36 grey and compared with the one before, after a change of the whole picture's brightness is taken out; of its 16x9 = 144 cells, those that differ by 6 levels of 255 on average changed (more in a noisy picture: 8 times the median cell; and 0.1 times the change of the whole picture's mean level) (`changed_cells` of `samples`). 1 to 72 changed cells are active; more than 72 (half the picture) are the light or the camera's switch to night, not motion. An event begins at the first active second or key picture and ends 5 s after the last (by pictures: 1.5 key picture intervals when that is longer); `found_by` says which signal found it, `region` where it was (the rectangle around the changed cells at the key picture of `region_at`, 1 cell wider on every side). **A cell remembers its looks**: the last 4 it showed, each forgotten 30 min after it was last seen; a changed cell counts only where its new look is unlike every look it remembers (alike: within 1.5 times the level a change needs). So a thing that alternates between looks it showed before (lights that blink, a screen that alternates, a door that stands open or shut) is found the first time each look is seen and is silent after that, until a look has not been seen for 30 min. A cell that changes at most key pictures from the camera's start on (a clock written into the picture) is left out until it is still; one that begins to change later is not left out for that (a person at a desk is motion however long). **The camera's owner may say where to look** (`--motion-area` and `--motion-ignore`, regions as `rx,ry,rw,rh`; `motion_area` and `motion_ignore` of `cameras`): of the cells that count, those whose centre lies in an area (where one is given) and in no ignored region are handed on; the light (more than 72 cells) is judged on the whole picture before that, and `region` may reach a cell into an ignored region. An event without a `region` (found by sizes alone) is not affected by them.
- A minute of samples is about 60 lines: ask for the minutes around an event, not for hours.

The seconds around the gate's motion event.

```
$ sara samples gate --from 02:13:18 --to 02:13:24 --json
{"ok": true, "camera": "gate", "from": {"t": 1797041598.0, "time": "2026-12-12 02:13:18.0"}, "to": {"t": 1797041604.0, "time": "2026-12-12 02:13:24.0"}, "source": "files", "samples": [{"t": 1797041598, "time": "2026-12-12 02:13:18.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 2046, "largest_other_bytes": 258, "sound_dbfs": null, "changed_cells": 0}, {"t": 1797041599, "time": "2026-12-12 02:13:19.0", "pictures": 10, "key_bytes": 0, "other_bytes": 2157, "largest_other_bytes": 259, "sound_dbfs": null, "changed_cells": null}, {"t": 1797041600, "time": "2026-12-12 02:13:20.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 22965, "largest_other_bytes": 2696, "sound_dbfs": null, "changed_cells": 3}, {"t": 1797041601, "time": "2026-12-12 02:13:21.0", "pictures": 10, "key_bytes": 0, "other_bytes": 25465, "largest_other_bytes": 2692, "sound_dbfs": null, "changed_cells": null}, {"t": 1797041602, "time": "2026-12-12 02:13:22.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 23025, "largest_other_bytes": 2688, "sound_dbfs": null, "changed_cells": 3}, {"t": 1797041603, "time": "2026-12-12 02:13:23.0", "pictures": 10, "key_bytes": 0, "other_bytes": 25665, "largest_other_bytes": 2684, "sound_dbfs": null, "changed_cells": null}, {"t": 1797041604, "time": "2026-12-12 02:13:24.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 22785, "largest_other_bytes": 2676, "sound_dbfs": null, "changed_cells": 3}], "notes": []}
```

For a person: the yard's sound event, from memory.

```
$ sara samples yard --from 07:19:39 --to 07:19:42
yard  2026-12-12 07:19:39.0 to 07:19:42.0  4 s
time        pictures  key bytes  other bytes  largest    dBFS  cells
07:19:39.0        10          0         2078      238   -50.1
07:19:40.0        10       9000         2006      247   -20.3
07:19:41.0        10          0         2194      260   -20.3
07:19:42.0        10       9000         1907      250   -50.2
```

## sara look

```
sara look [ID ...] [--at WHEN] [--from WHEN] [--to WHEN] [--tiles TILES] [--zoom rx,ry,rw,rh] [--width WIDTH] [-o FILE] [--dir DIR] [--together] [--json]
```

Pictures as JPEG (snapshots): a still of now or of a moment memory or the recordings hold, a sheet of several moments, or a region in the camera's own pixels; a camera that does not run is connected to for a still of now.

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
| `--together` |  |  | One JPEG of all the cameras asked for (without ids: every running camera), a still of each side by side with its camera's id in its corner, `--width` wide in all, and one reply line: one picture to read in place of one per camera. (command line alone) |

`--together` does not go with `--from`, `--to`, `--tiles` or `--zoom`. `--tiles` needs `--from`. `-o` takes one camera id (any number with `--together`).

**Reply.** One line per camera. Its fields besides the core's (`path`, `url`, `source`, `source_width`, `source_height`, `decoded`, `ms`, `notes`):

| field | type | meaning |
|---|---|---|
| `bytes` | integer | The JPEG's size. |
| `width` | integer | The JPEG's width. |
| `height` | integer | The JPEG's height. |
| `stills` | list of moment | The moment of each still's picture, in the sheet's order (row by row). |
| `columns` | integer | Stills in a row of the sheet; 1 for a still. |
| `region` | string | The part of the camera's picture shown, rx,ry,rw,rh (on whole pixels of the camera's: it can differ from `--zoom` in the fourth decimal). |
| `age_seconds` | number | How old the newest still's picture was when it was made: for a still of now, above a few seconds means the camera is not sending. |

With `--together` the reply is one line about all the cameras, `camera` null; besides `path`, `ms` and `notes` its fields are:

| field | type | meaning |
|---|---|---|
| `cameras` | list of string | The ids in the picture, in its order (row by row). |
| `bytes` | integer | The picture's size. |
| `width` | integer | The picture's width: `--width`, or less where the stills came back narrower (a cell is never wider than the widest still). |
| `height` | integer | The picture's height. |
| `columns` | integer | Stills in a row. |
| `stills` | list of still | One per camera in the picture, in its order. |
| `missing` | list of missing | The cameras asked for that are not in the picture, and why; empty when all are there. |

`still`:

| field | type | meaning |
|---|---|---|
| `camera` | string | Its camera. |
| `t` | number | The moment of its picture, seconds since 1970 (as for `--at`, the last picture that had arrived by then). |
| `time` | string | That moment as local text. |
| `source` | string | Where its picture came from: memory, files or camera. |
| `age_seconds` | number | How old its picture was when its still was made. |
| `source_width` | integer | Its camera's picture: width. |
| `source_height` | integer | Its camera's picture: height. |

`missing`:

| field | type | meaning |
|---|---|---|
| `camera` | string | The camera. |
| `error` | string | Its failure's code (`not_running`, `timeout`, ...). |
| `message` | string | Its failure's message. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_running`, `not_held`, `no_pictures`, `timeout`, `failed`.

- Without `--recent` a camera holds only the pictures since its last key picture: a still of now and nothing before. `held` and `recorded` in `sara cameras` say how far back each camera reaches.
- A moment memory holds comes from memory; one before it from the recordings (`source`: files), also while the camera does not run (with `--at` or `--from`). A sheet may cross files; a moment where nothing was recorded is left out, with a note. A recording's newest seconds are in memory alone while the camera records (it then holds 10 s at least): there is no gap between the two.
- `--at`, and each still of a sheet, gives the camera's picture of that moment: the last one that had arrived by then. From the recordings to within one picture (a recording of a Sara before 2026-12: about a second, and a note says so).
- A sheet spreads its stills evenly over the stretch; `--width` is the whole sheet's, rounded down to whole stills (a sheet of 6 at 1280 has stills about 420 wide). Stills at least two key picture intervals apart (camera's own, often 2 to 4 s) are key pictures, one decoded picture each: a sheet over ten minutes costs what one over ten seconds costs; closer stills decode every picture between them (`decoded`). Moments that show the same picture make one still. The time in each still's corner has tenths where the stills are less than 2 s apart.
- A still of now of a camera that is named, is in cameras.ini and does not run: the command connects to the camera itself (its address and the input side of its `--ffmpeg`, from cameras.ini), reads to its first key picture, makes the still of it and disconnects (`source`: camera, and a note says so); no camera is started and nothing stays behind. It takes as long as the camera takes to send its next key picture: 0.3 to 2 s for one every 2 s, as long as the interval is for a longer one (`ms`). Two askers make two connections. Without ids `look` asks the running cameras alone. Over HTTP such a camera answers `not_running`: a token gives what running cameras hold, not a connection to a camera its owner keeps off.
- A camera on standby (`standby` in `sara cameras`) runs without a connection: a still of now connects it (`source`: camera, with a note; as long as its next key picture takes, like a camera that does not run), and while it stays connected, a minute after its last use, stills, sheets and clips come from its memory at once. A moment before that connection is not in memory (`not_held`, or its recordings). Over HTTP, and without ids, a camera on standby is a running camera: asked for a still of now, it connects.
- **`--together`** asks each camera for its still exactly as `sara look ID` would (the same moment for all: `--at`, default now; from memory, the recordings, or a connection for a still of now of a named camera that does not run), as wide as its cell, and puts the stills in one JPEG, row by row: three or fewer in one row, more in a grid as near a square as it comes (eleven: four in a row, `columns`). A cell is `--width` / columns wide, never wider than the widest still, and has the shape most of the stills have; a still of another shape is fitted in and centred, black beside it, and a narrower one is not enlarged. The id is written in capitals in the cell's lower left corner, left out where it does not fit; `cameras` and `stills` give the order in any case.
- A camera that gives no still is left out of the picture and named in `missing` and in `notes`; when none gives one the reply is `no_pictures`, with `missing`. The stills are made in Sara's own folder and removed when the picture is made: `-o FILE` and `--dir DIR` get the picture alone (named `together-` and the time where no name is given).

A still of now.

```
$ sara look gate --json
{"ok": true, "camera": "gate", "path": "/run/user/1000/sara/look/gate-20261212-080000-000.jpg", "source": "memory", "bytes": 5375, "width": 640, "height": 360, "stills": [{"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}], "columns": 1, "source_width": 640, "source_height": 360, "region": "0,0,1,1", "age_seconds": 0.1, "decoded": 20, "ms": 8, "notes": []}
```

A sheet of the last minute.

```
$ sara look gate --from -60s --tiles 4 --width 640 --json
{"ok": true, "camera": "gate", "path": "/run/user/1000/sara/look/gate-20261212-080000-000.jpg", "source": "memory", "bytes": 13870, "width": 640, "height": 360, "stills": [{"t": 1797062340.04, "time": "2026-12-12 07:59:00.0"}, {"t": 1797062360.04, "time": "2026-12-12 07:59:20.0"}, {"t": 1797062380.04, "time": "2026-12-12 07:59:40.0"}, {"t": 1797062398.04, "time": "2026-12-12 07:59:58.0"}], "columns": 2, "source_width": 640, "source_height": 360, "region": "0,0,1,1", "age_seconds": 2.0, "decoded": 4, "ms": 7, "notes": []}
```

A camera that does not run: connected to for this still.

```
$ sara look porch --json
{"ok": true, "camera": "porch", "path": "/run/user/1000/sara/look/porch-20261212-080000-000.jpg", "source": "camera", "bytes": 5343, "width": 640, "height": 360, "stills": [{"t": 1797062400.0, "time": "2026-12-12 08:00:00.0"}], "columns": 1, "source_width": 640, "source_height": 360, "region": "0,0,1,1", "age_seconds": 0.0, "decoded": 1, "ms": 42, "notes": ["porch is not running: connected for this still"]}
```

Every running camera in one JPEG: one picture to read.

```
$ sara look --together --json
{"ok": true, "camera": null, "cameras": ["gate", "yard"], "path": "/run/user/1000/sara/look/together-20261212-080000-000.jpg", "bytes": 12308, "width": 1280, "height": 360, "columns": 2, "stills": [{"camera": "gate", "t": 1797062399.94, "time": "2026-12-12 07:59:59.9", "source": "memory", "age_seconds": 0.1, "source_width": 640, "source_height": 360}, {"camera": "yard", "t": 1797062399.94, "time": "2026-12-12 07:59:59.9", "source": "memory", "age_seconds": 0.1, "source_width": 640, "source_height": 360}], "missing": [], "ms": 20, "notes": []}
```

Half a minute ago: porch does not run and nothing holds its past, so it is left out.

```
$ sara look gate yard porch --together --at -30s --json
{"ok": true, "camera": null, "cameras": ["gate", "yard"], "path": "/run/user/1000/sara/look/together-20261212-080000-000.jpg", "bytes": 8701, "width": 852, "height": 240, "columns": 2, "stills": [{"camera": "gate", "t": 1797062369.94, "time": "2026-12-12 07:59:29.9", "source": "memory", "age_seconds": 30.1, "source_width": 640, "source_height": 360}, {"camera": "yard", "t": 1797062369.94, "time": "2026-12-12 07:59:29.9", "source": "memory", "age_seconds": 30.1, "source_width": 640, "source_height": 360}], "missing": [{"camera": "porch", "error": "not_running", "message": "porch is not running and has no recordings: nothing holds its past; a still of now connects to it."}], "ms": 16, "notes": ["porch: not_running"]}
```

## sara clip

```
sara clip ID --from WHEN [--to WHEN] [--as copy|keys|video] [--width WIDTH] [--fps FPS] [--speed SPEED] [-o FILE] [--dir DIR] [--json]
```

Video as MP4: a stretch of memory or of the recordings as it is, or made small to be read.

| option | values | default | meaning |
|---|---|---|---|
| `--from` | WHEN | required | Where the stretch begins. |
| `--to` | WHEN | `now` | Where the clip ends. |
| `--as` | copy or keys or video | `copy` | copy: the camera's packets as they came: exact, as large as the camera's stream, nothing decoded. keys: the key pictures alone (one every 1 to 4 s), scaled and encoded as H.264: the cheapest way to see minutes. video: every picture, at most `--fps` a second, scaled and encoded: for an event of seconds, or to see motion. |
| `--width` | 16 to 8192 | `640` | Of the video (keys, video); never wider than the camera's pixels. |
| `--fps` | 0.1 to 120 | `10` | Pictures a second at most (video). |
| `--speed` | 1 to 1000 | `1` | Play it this many times as fast (keys, video). |
| `-o` | file |  | Write the clip to this file. (command line alone) |
| `--dir` | folder |  | Write the clip into this folder. (command line alone) |

`--width` is for `--as keys` and `--as video`. `--speed` is for `--as keys` and `--as video`. `--fps` is for `--as video`.

**Reply.** One line. Its fields besides the core's (`path`, `url`, `source`, `decoded`, `source_width`, `source_height`, `ms`, `notes`):

| field | type | meaning |
|---|---|---|
| `bytes` | integer | The file's size. |
| `as` | string | copy, keys or video. |
| `from` | moment | When its first picture came (at 0 s in the file). |
| `to` | moment | When its last picture came. |
| `seconds` | number | Its length as a player reads it. |
| `pictures` | integer | Pictures in the file. |
| `codec` | string | The file's video codec. |
| `encoder` | string or null | The encoder that made its pictures: for keys and video Sara's now; for a copy of the recordings the one that recorded them (null: the camera's own pictures); null for a copy of memory. |
| `width` | integer | The video's width. |
| `height` | integer | The video's height. |
| `hint` | string or null | Where the clip ended before `--to` (the end of a recording's file, of the camera's connection, or 15 minutes): the call that goes on with what holds the time after (the next file, or memory); null when it reached `--to` or nothing holds what comes after it (a note says so). |

**Errors:** `unknown_camera`, `bad_parameter`, `not_running`, `not_held`, `no_pictures`, `busy`, `timeout`, `failed`.

- Every way begins at the key picture before `--from` (up to 4 s earlier; `from` in the reply says when). From the recordings a clip is one file's stretch (a file is often 30 min).
- From memory as from the recordings when memory does not reach `--from`, also while the camera does not run (`source` says which). **Sound**: only `--as copy` of the recordings has it (the recording's own, which the recorder encoded: AAC, whatever the camera sends; a note names it); keys, video and any clip of memory are video alone.
- Five minutes on a 24-core PC: copy 0.06 to 0.23 s (18 to 288 MB); keys 0.2 to 0.8 s (about 2 MB, 150 pictures); video 2.2 s at 1080p and 10 pictures a second, 24 s at 2160p. Stills are made beside a clip.

The last minute's key pictures, small.

```
$ sara clip gate --from -60s --as keys --json
{"ok": true, "camera": "gate", "path": "/home/me/.cache/sara/clips/gate-20261212-080000-000-keys.mp4", "source": "memory", "bytes": 25717, "as": "keys", "from": {"t": 1797062338.04, "time": "2026-12-12 07:58:58.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 62.0, "pictures": 32, "decoded": 31, "codec": "h264", "encoder": "libx264", "width": 640, "height": 360, "source_width": 640, "source_height": 360, "ms": 18, "notes": ["video only: a clip of memory has no sound"], "hint": null}
```

The gate's event of the night (its `from` and `to`): memory no longer holds it, the recordings do.

```
$ sara clip gate --from 1797041600.04 --to 1797041605.94 --json
{"ok": true, "camera": "gate", "path": "/home/me/.cache/sara/clips/gate-20261212-080000-000-copy.mp4", "source": "files", "bytes": 13356, "as": "copy", "from": {"t": 1797041600.04, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041605.94, "time": "2026-12-12 02:13:25.9"}, "seconds": 6.0, "pictures": 60, "decoded": 0, "codec": "h264", "encoder": null, "width": 640, "height": 360, "source_width": 640, "source_height": 360, "ms": 2, "notes": [], "hint": null}
```

## sara stream

```
sara stream ID [--from WHEN] [--json]
```

The camera's video live, its packets as they came, as a Matroska stream on standard output: for a program with its own decoder that watches every picture. Not for an agent's questions (`events`, `look`, `clip` answer those).

| option | values | default | meaning |
|---|---|---|---|
| `--from` | WHEN | `now` | It begins with the key picture at or before this moment that memory holds (`now`: the newest key picture, at most a key picture interval ago), sends what memory holds from there as fast as it is read, then goes on live. |

**Reply.** The video on standard output, until the stream ends. **Every reply line of `stream` is on standard error**, not standard output (that is the video): one line when it begins and one when it ends, and a failure's one line in their place (then nothing is on standard output), with `--json` one JSON object each. Over HTTP: the header `X-Sara-Reply` and the trailer `X-Sara-End`; a failure is the usual JSON body. Its fields:

| field | type | meaning |
|---|---|---|
| `start` | moment | The stream's time 0: when its first picture (a key picture) came. A picture's moment is `start.t` + its timestamp in seconds. In the first line. |
| `codec` | string | The camera's video codec: h264, hevc, ... In the first line. |
| `width` | integer | The camera's picture: its width. In the first line. |
| `height` | integer | The camera's picture: its height. In the first line. |
| `notes` | list of string | Where it begins later than asked (memory begins later); usually empty. In the first line. |
| `ended` | string | Why it ended: `changed` (the camera's video changed at a reconnect: open it again), `fell_behind` (the reader was more than 10 s behind: open it again, or again from `to`), `stopped` (the camera was stopped: its owner starts it), `closed` (the reader ended it: SIGINT, SIGTERM, on Windows Ctrl-C or Ctrl-Break, its end of the pipe closed, or `sara serve` stopped). In the last line. |
| `message` | string | The same in a sentence. In the last line. |
| `to` | moment or null | When its last picture came; null when it sent none. In the last line. |
| `pictures` | integer | Pictures it sent. In the last line. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_running`, `no_pictures`, `busy`, `timeout`, `failed`.

- Whatever FFmpeg opens can read it (`sara stream gate | ffplay -`, PyAV, OpenCV): a program opens it in place of the camera's address and keeps its code, and the camera keeps one connection, Sara's. One video track, nothing decoded or encoded: as many bits a second as the camera sends. "Reading a stream" below has a program.
- **Times**: a timestamp is milliseconds from the start (time base 1/1000). A picture's moment, when its packet came to Sara, is t = START_T + its timestamp: the moment `look --at t` shows. START_T is `start.t`, written in the stream as the Matroska tag `START_T` (seconds since 1970) and as its date (`creation_time`), both in whole milliseconds. A hole in the camera's stream (it reconnected) is a hole in the timestamps.
- **Ends**: across a reconnect of the camera the stream waits and goes on with the camera's next key picture when its video is the same, and ends with `changed` when it is not (a stream asked for during the reconnect waits for the new video's first key picture, up to 10 s, then `no_pictures`). A reader more than 10 s behind the camera (beyond where it asked to begin) ends with `fell_behind`: the camera never waits for a reader (one that then takes nothing for 30 s more is cut off, also `fell_behind`); opened again `--from` its last picture's moment, it begins with the key picture before that moment, so the pictures up to it come again (skip those). `stopped`: the camera was stopped. `closed`: the reader ended it, and `sara stream` ends quietly after a whole picture: SIGINT or SIGTERM (a SIGINT its caller ignores, as a script's background job does, stays ignored; a second signal changes nothing, as when Ctrl-C reaches a reader and its `sara stream` at once and the reader sends SIGTERM too), or the reader closed its end of the pipe. On Windows a program closes its end (Windows' SIGTERM ends a process unseen, with no last line); Ctrl-C and Ctrl-Break in its console do what SIGINT does. Every end has its last line on standard error and exit 0 (`timeout -s INT 10 sara stream ...` reads ten seconds; its exit 124 is timeout's own); nothing else is written there, and the Matroska stream ends after a whole picture (a reader sees a clean end). Only a camera's process that is killed mid-stream leaves no reason of its own: then the last line says `stopped`. A `--from` before what memory holds is no error: it begins where memory begins, with a note.
- On the camera's own computer it adds about 1 ms between a packet's arrival and the reader, through a pipe and over HTTP alike; a reader costs the camera's process 0.25 % of a core at 1080p and 10 pictures a second, 0.6 % at 2160p and 25.

The last ten seconds and then live, into a file; the lines are standard error. Here the camera was stopped after them.

```
$ sara stream gate --from -10s --json > gate.mkv
{"ok": true, "camera": "gate", "start": {"t": 1797062388.04, "time": "2026-12-12 07:59:48.0"}, "codec": "h264", "width": 640, "height": 360, "notes": []}
{"ok": true, "camera": "gate", "ended": "stopped", "message": "the camera was stopped (its owner starts it again)", "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "pictures": 120}
```

### Reading a stream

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
`av.open(f"{SARA}/v1/cameras/gate/stream", options={"headers": f"Authorization: Bearer {TOKEN}\r\n"})`.

## sara note

```
sara note ID --kind KIND --by BY [--at WHEN] [--from WHEN] [--to WHEN] [--region rx,ry,rw,rh] [--text TEXT] [--data JSON] [--json]
```

Writes a finding into a camera's event record: a plate a detector read, what an agent saw. `events` gives it back beside Sara's own records, `look` and `clip` show its moment.

| option | values | default | meaning |
|---|---|---|---|
| `--kind` | a word: a-z, 0-9, _ | required | What it is, one word of your own (`plate`, `fox`, `person`); never one of Sara's kinds, nor `note`. |
| `--by` | text, 32 characters at most | required | Who writes it (`detector`, `assistant`): the same word every time, to be found by. |
| `--at` | WHEN | `now` | The moment it is about: its `from` and `to`. |
| `--from` | WHEN |  | Where the stretch it is about begins. |
| `--to` | WHEN | `now` | Where it ends. |
| `--region` | rx,ry,rw,rh |  | Where in the picture, as `look --zoom` takes it. |
| `--text` | text, 200 characters at most |  | A short text: the plate, a label, a sentence. |
| `--data` | a JSON object |  | Anything else, as a JSON object; the whole note is 4000 bytes at most. |

**Reply.** One line, the record as it was written in `note`. Its fields:

| field | type | meaning |
|---|---|---|
| `note` | event | The record as `sara events` gives it back. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_recorded`, `busy`, `failed`, `forbidden`.

- It is appended at once to the event file of the day of its `to`, the camera's own, also while the camera does not run: a camera that writes no event files (`events_on_disk` false in `sara cameras`) answers `not_recorded`; its owner turns them on with `--events`. A note is there for as long as the camera's event files are kept (30 days unless its owner says otherwise); none is changed or removed before.
- Sara stores a note and gives it back as it came (`text` and `data` exactly, any language) and never reads its meaning: what `kind`, `text` and `data` say is between its writer and its readers. Use the same `kind` and `by` for the same thing, and moments from Sara's replies (an event's `from` and `to`, a still's `t`), so that `look --at` and `clip` show what the note is about.
- A search finds a note by what it is about (`from`, `to`), not by when it was written (`written`): `sara events --kind note --from -1h` gives the notes about the last hour.
- Notes by `camera` are what the camera itself detects (`person`, `vehicle`, `animal`, `line` ...), written while it runs with `--camera-events`: its own judgement, at the moment it told it.
- A note's stretch is a day at most, and a moment that has come, within the days kept.
- Over HTTP it is `POST`, its options as form fields (`curl --data-urlencode`) or query parameters, and only where the owner started the server with `sara serve --notes`; otherwise `forbidden`.

A detector's plate, read in the picture of 07:59:12.

```
$ sara note gate --kind plate --by detector --at 1797062352.04 --region 0.41,0.55,0.12,0.06 --text AB-123-CD --data '{"confidence": 0.94, "direction": "in"}' --json
{"ok": true, "camera": "gate", "note": {"kind": "plate", "t": 1797062352.04, "time": "2026-12-12 07:59:12.0", "from": {"t": 1797062352.04, "time": "2026-12-12 07:59:12.0"}, "to": {"t": 1797062352.04, "time": "2026-12-12 07:59:12.0"}, "region": "0.41,0.55,0.12,0.06", "text": "AB-123-CD", "data": {"confidence": 0.94, "direction": "in"}, "by": "detector", "written": {"t": 1797062400.0, "time": "2026-12-12 08:00:00.0"}}}
```

An assistant's own finding about the gate's motion event of the night, after it looked (for a person).

```
$ sara note gate --kind animal --by assistant --from 1797041600.04 --to 1797041605.94 --region 0.06,0.64,0.8,0.17 --text "fox, going to the back yard"
written: gate  02:13:20.0  animal by assistant, 5.9 s: fox, going to the back yard  region 0.06,0.64,0.8,0.17
```

A camera that writes no event files.

```
$ sara note yard --kind cat --by assistant --at -5m --json
{"ok": false, "camera": "yard", "error": "not_recorded", "message": "yard writes no event files, and a note goes into them: its owner turns them on with --events in its opts.", "hint": "sara cameras"}
(exit 1)
```

## sara keep

```
sara keep [ID ...] [--days DAYS] [--gb GB] [--none] [--yes] [--dry] [--json]
```

How long recordings and event files stay: what each camera's files hold (from, to, bytes) and its rule, which deletes older ones; it sets the rule. The one command that deletes, and only after a confirmation.

| option | values | default | meaning |
|---|---|---|---|
| ID ... | ids |  | Camera ids; without one, every camera (a rule given is set for each). |
| `--days` | 1 to 3650 |  | Keep this many days of recordings and event files; older ones are deleted, now and from then on. A week is 7, a month 30, three months 90, a year 365. |
| `--gb` | 1 to 100000 |  | Keep at most this many gigabytes (2^30 bytes, as Sara counts them everywhere) of recordings; the oldest go first. |
| `--none` |  |  | Take the rule away: nothing more is deleted (event files: 30 days, as without one). |
| `--yes` |  |  | Set a rule that deletes files now. Without it such a call sets and deletes nothing and says what would go. |
| `--dry` |  |  | Say what the rule (this call's, else the one set) would delete now; set and delete nothing. |

Give `--none` or `--days`, not both. Give `--none` or `--gb`, not both. Give `--yes` or `--dry`, not both. `--yes` needs `--days` or `--gb`.

**Reply.** One line per camera. Its fields besides the core's (`notes`):

| field | type | meaning |
|---|---|---|
| `step` | string | read: nothing was asked to change. set: the rule is set (or taken away), and what it deleted now is in the two fields `..._deleted`. confirm: NOTHING is set or deleted: the rule would delete what those two fields say, and `hint` is the call that does it. dry: nothing is set or deleted (`--dry`). |
| `days` | integer or null | The rule's days: this call's (with step confirm or dry: not set yet), else the one in force; null: none by days. |
| `gb` | number or null | The rule's gigabytes, the same way; null: none. |
| `recorded` | recorded or null | What its recordings hold now (after this call); null without any. |
| `event_files` | stored or null | What its event files hold now: `{"from", "to", "bytes", "files"}`; null without any. |
| `recordings_deleted` | stored or null | Recordings the rule deleted now (step set) or would delete (confirm, dry), in the same form; null with step read or where there are none. |
| `event_files_deleted` | stored or null | Event files, the same way. |
| `refused` | string or null | Why Sara will not delete this camera's files (`refused` above): its rule is not enforced; null where nothing is in the way. |
| `hint` | string or null | With step confirm: the same call with `--yes`; null otherwise. |

**Errors:** `unknown_camera`, `bad_parameter`, `refused`, `failed`, `forbidden`.

- **A rule**: `--days N` deletes recordings and event files whose last moment is more than N days old, counted back from the camera's newest file of that kind, or from now where that is earlier (a camera that stopped recording keeps its last N days; a clock set forward deletes nothing more). `--gb N` deletes the oldest recordings while they take more than N GB (a GB is 2^30 bytes, as in every text line of Sara). Both together: a file goes when it is past either. Without a rule recordings stay for ever and event files 30 days (removed by the running camera: event files of a camera that has not run can be older).
- **A person's words**: "keep three months" is `--days 90` (a week 7, a month 30, a year 365), "keep 500 GB" `--gb 500`; without an id for every camera, with ids for those. "How far back can I see, and how much disk is that?": `sara keep --json` (`recorded`, `event_files`).
- **Confirm first**: a call whose rule would delete files now sets nothing and deletes nothing: `step` is confirm, `recordings_deleted` and `event_files_deleted` say what would go, and `hint` is the same call with `--yes`. Tell your person what would go and run the hint only after their yes; a yes given with the request ("then do it") counts when what would go is what they asked for, else ask. A rule that deletes nothing now is set at once. With several cameras nothing is set while one of them would lose a file. The `--yes` call counts again (a file may have aged past the line meanwhile) and says what went.
- **Who deletes, when**: Sara itself, with no scheduler: each running camera when it finishes a recording file and every hour, `sara serve` every hour for cameras that do not run, and `sara keep --yes`; never a read. When nothing of Sara runs nothing is deleted; the next start does it. Each deleted file is a line in the camera's log and in `keep.log` beside the rules.
- **Never deleted**: the file being written, a file written to in the last hour, a file whose name is not one the recorder gives (snapshots, clips written with `-o`, anything put there by hand), anything in a sub-folder or behind a link; nothing of a camera whose folder is shared with another camera's or is a folder such as the home folder (`refused`). A camera whose process saw the clock step waits a day.
- Over HTTP `keep` only reads (`dry` too); a rule is set on the computer itself: a request that would set one is `forbidden`.

What a camera's files hold, and its rule (none yet).

```
$ sara keep drive --json
{"ok": true, "camera": "drive", "step": "read", "days": null, "gb": null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": 180}, "event_files": null, "recordings_deleted": null, "event_files_deleted": null, "refused": null, "hint": null, "notes": []}
```

Its person said "keep three months": nothing is set or deleted yet, the reply says what would go.

```
$ sara keep drive --days 90 --json
{"ok": true, "camera": "drive", "step": "confirm", "days": 90, "gb": null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": 180}, "event_files": null, "recordings_deleted": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1789257600.0, "time": "2026-09-13 00:00:00.0"}, "bytes": 171000000000, "files": 90}, "event_files_deleted": null, "refused": null, "hint": "sara keep drive --days 90 --yes", "notes": []}
```

After their yes (for a person).

```
$ sara keep drive --days 90 --yes
drive  keeps 90 days (set now): deleted recordings 2026-06-15 00:00 to 2026-09-13 00:00 (90 files, 159.3 GB)  recordings 2026-09-13 00:00 to 2026-12-12 00:00 (90 files, 159.3 GB)
```

## sara screens

```
sara screens [--json]
```

The monitors, numbered from the left, the part of each that windows can use, and the camera windows on it. Of the command line alone, with `place`.

**Reply.** One line per screen, left to right. Its fields:

| field | type | meaning |
|---|---|---|
| `screen` | integer | Its number, from 1: left to right, then top to bottom. `place --screen` takes it. |
| `name` | string | The system's name for it (`DP-2`, a display's model, `\\.\DISPLAY1`). |
| `primary` | boolean | The primary screen (`place` lays a grid there unless `--screen` says another). |
| `x` | integer | Its left edge; negative for a monitor left of the primary one on macOS and Windows. |
| `y` | integer | Its top edge; negative for one above it. |
| `width` | integer | Its width (logical pixels). |
| `height` | integer | Its height. |
| `area` | string | x,y,w,h: the part windows can use, without panels, the Dock, the menu bar and the task bar (on X11 with several monitors, from the desktop's work areas, else the whole screen). A grid is laid on this. |
| `scale` | number | Its own pixels per logical pixel (2 on a Retina display; 1.5 at 150 %). |
| `cameras` | list of string | The camera windows whose centre is on it, in cameras.ini's order. |

**Errors:** `bad_parameter`, `no_display`, `timeout`, `failed`.

- A running camera window answers (an ssh login reaches it as well); with none open a short process of Qt's asks the display, which needs the display's variables in this shell (else `no_display`).

Two monitors: the left one plain, the primary one on the right with a panel at its foot (`area` leaves its 40 pixels out).

```
$ sara screens --json
{"ok": true, "camera": null, "screen": 1, "name": "HDMI-1", "primary": false, "x": 0, "y": 0, "width": 1920, "height": 1080, "area": "0,0,1920,1080", "scale": 1.0, "cameras": ["kitchen", "hall", "garden"]}
{"ok": true, "camera": null, "screen": 2, "name": "DP-1", "primary": true, "x": 1920, "y": 0, "width": 2560, "height": 1440, "area": "1920,0,2560,1400", "scale": 1.0, "cameras": ["garage", "office", "entrance"]}
```

The same, for a person: a line a screen.

```
$ sara screens
1  HDMI-1  1920x1080 at 0,0  usable 0,0,1920,1080  cameras: kitchen, hall, garden
2  DP-1  2560x1440 at 1920,0  primary  usable 1920,0,2560,1400  cameras: garage, office, entrance
```

## sara place

```
sara place [ID ...] [--screen S] [--grid CxR] [--cell N] [--span CxR] [--fill] [--gap PX] [--geometry x,y,w,h] [--zoom rx,ry,rw,rh] [--fullscreen on|off] [--front] [--dry] [--json]
```

Says where camera windows are, or puts them: in a grid on a screen, at an exact place, with a zoomed region, fullscreen, in front. The reply is where each window really is afterwards and what it overlaps. Of the command line alone, with `screens`.

| option | values | default | meaning |
|---|---|---|---|
| ID ... | ids |  | Camera ids; without one, every camera that has a window. They take a grid's cells in the order named. |
| `--screen` | a number from 1, a name, or primary | `primary` | The monitor of `--grid` or of `--fullscreen on`, by its number in `sara screens` (left to right, then top to bottom). Without `--grid` (and without `--fullscreen`) the cameras get the grid that suits their number (one camera: as large as the area allows). |
| `--grid` | CxR: columns x rows, 1 to 100 each |  | Lay a grid of C columns and R rows on the screen's `area`; the cameras take its cells in reading order (left to right, then down), from `--cell`. |
| `--cell` | 1 to 10000 | `1` | The first camera's cell, counted from 1 in reading order (`--grid 3x2 --cell 5`: the middle of the lower row); the others take the free cells after it. |
| `--span` | CxR: columns x rows, 1 to 100 each |  | The first camera takes a block of C x R cells from its cell (`--grid 3x3 --span 2x2`: one large window over cells 1, 2, 4, 5); the others take the free cells after it. |
| `--fill` |  |  | Each window takes its whole cell (the cells divide the area exactly). Without it each window has the shape of what it shows. |
| `--gap` | 0 to 1000 | `0` | Free pixels between neighbours and to the area's edges (0: edge to edge). |
| `--geometry` | x,y,w,h |  | One window exactly there: its left edge, top edge, width and height, in the logical pixels of `sara screens`; the text of the reply's `geometry` and of a layout. |
| `--zoom` | rx,ry,rw,rh |  | Each window shows this region of its picture (`0,0,1,1`: the whole), keeping its place and size (the region fills it): the text `look --zoom` takes, so a region chosen on a still goes here unchanged. |
| `--fullscreen` | on or off |  | on: fullscreen on its screen (or `--screen`'s); off: back to its geometry. Never a toggle. |
| `--front` |  |  | Raise the windows above other windows, where the desktop lets a program; no focus is taken. |
| `--dry` |  |  | Say where the windows would go (`step` dry), move nothing. |

`--geometry` does not go with `--grid`, `--screen`, `--cell`, `--span`, `--fill`, `--gap` or `--fullscreen`. `--geometry` takes one camera id. `--fullscreen` does not go with `--grid`, `--cell`, `--span`, `--fill` or `--gap`. `--cell`, `--span`, `--fill` and `--gap` need `--grid` or `--screen`.

**Reply.** One line per camera, in the order named (else cameras.ini's). Its fields:

| field | type | meaning |
|---|---|---|
| `step` | string | read: nothing was asked to change, the fields say where it is. placed: done; the fields are the window as it is now, asked of it after the move (not what was asked for). dry: nothing done (`--dry`); the fields are what the call would set. |
| `geometry` | string | x,y,w,h of the window; while it is fullscreen, maximized, minimized or hidden its normal place, where it returns to. |
| `zoom` | string | The region of its picture it shows, rx,ry,rw,rh; `0,0,1,1` the whole picture. |
| `screen` | integer or null | The screen its centre is on; null where it is on none. |
| `state` | string | normal, fullscreen, maximized, minimized, or hidden: not shown and not minimized, on another workspace. A placement shows a minimized window again (`--zoom` alone does not); a hidden one is moved where asked and stays on its workspace. |
| `grid` | string or null | The grid it was placed by (CxR, also one `--screen` chose); null without one. |
| `cells` | list of integer | The grid's cells it took (several with `--span`); empty without a grid. |
| `overlaps` | list of string | The other camera windows it overlaps now, after the whole call (which one is in front is not known; minimized and hidden ones count for none): empty everywhere means none covers another. |
| `notes` | list of string | What was done in place of what was asked, and why: the window manager gave another place (asked and got), a place moved onto a screen, fullscreen left for the move, a minimized window shown again, a window not of its picture's shape; usually empty. |

**Errors:** `unknown_camera`, `bad_parameter`, `not_running`, `no_window`, `timeout`, `failed`.

- **A person's words.** "Three by two on the left monitor": `sara screens --json` (the left one is 1), then `sara place a b c d e f --screen 1 --grid 3x2 --json`. "The kitchen large, the rest small": `sara place kitchen a b c d e --screen 1 --grid 3x3 --span 2x2 --json` (kitchen takes cells 1, 2, 4, 5; the others 3, 6, 7, 8, 9; `cells` says which). "All of them on the right monitor": `sara place --screen 2 --json`. "Zoom in on the shelf": `sara look ID --json`, choose the region on the still, then `sara place ID --zoom rx,ry,rw,rh`. "A little larger, more to the right, swap these two": read `geometry` (`sara place ID --json`), change the numbers, give them back with `--geometry`, one window a call.
- **As it was, and the launcher.** Before rearranging windows a person arranged, keep their arrangement with `sara layout save NAME` (the open windows' places and zooms, written to `NAME.json` in Sara's layouts folder); `sara layout apply NAME` moves the open windows back there, `sara layout list` names the saved ones. These and `sara start ID ...` (starts a camera with its window), `sara stop ID ...` (ends the camera), `sara show ID ...` (a window on a camera that runs without one) and `sara hide ID ...` (the window off the screen, the camera runs on) are the launcher's commands: run them as written here; they print lines for people, take no `--json` (exit code 0 when done) and have no page of their own (`sara --help` lists them all). Start a camera only when the person asked for that camera's window, and stop only one they named. Windows also remember their own place and zoom across restarts.
- **The shape.** Without `--fill` a window has the shape of what it shows (its zoomed region, else the whole picture): the cells get the shape most of the cameras have, the block of cells is centred on the area, and a camera of another shape is as large as fits its cell, centred in it. A window of another shape than its picture (`--fill`, `--geometry`) shows more of the picture around a zoomed region, or bars beside the whole picture; `--zoom` then chooses what is seen.
- **Coordinates** are logical pixels, those of `sara screens`: on macOS and Windows a monitor left of or above the primary one has negative `x` or `y`. A window that would be on no screen is moved onto the nearest one (`notes`). `area` leaves panels out; a window may still be put over them with `--geometry`.
- **What may differ.** The window manager has the last word: a window can end elsewhere or larger than asked (its smallest size is 96x54), and `notes` then says what was asked and what it got. On GNOME and KDE under Wayland Sara's windows run under XWayland so that they can be placed; a window started as a native Wayland window there cannot set its own position (a note says so). `--front` is a request the desktop may refuse.
- **From any shell.** Running windows are reached from any shell of the same user, also an ssh login or an agent's shell without the desktop's variables; only opening a window needs the display (`DISPLAY=:0 sara start ID` on X11). A camera that does not run answers `not_running`: its window is placed once it runs (`sara start ID`). One started a moment ago is waited for until it answers, and for a grid until its first picture has come (5 s at most), so that its window has its picture's shape.

Where the windows are: as a person left them, two of them over each other.

```
$ sara place --json
{"ok": true, "camera": "kitchen", "step": "read", "geometry": "40,40,640,360", "zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": null, "cells": [], "overlaps": ["hall"], "notes": []}
{"ok": true, "camera": "hall", "step": "read", "geometry": "600,200,640,360", "zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": null, "cells": [], "overlaps": ["kitchen"], "notes": []}
{"ok": true, "camera": "garden", "step": "read", "geometry": "1300,40,560,315", "zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": null, "cells": [], "overlaps": [], "notes": []}
{"ok": true, "camera": "garage", "step": "read", "geometry": "2000,60,960,540", "zoom": "0,0,1,1", "screen": 2, "state": "normal", "grid": null, "cells": [], "overlaps": [], "notes": []}
{"ok": true, "camera": "office", "step": "read", "geometry": "3000,60,640,480", "zoom": "0,0,1,1", "screen": 2, "state": "normal", "grid": null, "cells": [], "overlaps": [], "notes": []}
{"ok": true, "camera": "entrance", "step": "read", "geometry": "2000,700,640,360", "zoom": "0.25,0.25,0.5,0.5", "screen": 2, "state": "normal", "grid": null, "cells": [], "overlaps": [], "notes": []}
```

Six windows three by two on the left monitor; `office` has a picture of another shape, so its window is narrower, centred in its cell.

```
$ sara place kitchen hall garden garage office entrance --screen 1 --grid 3x2 --json
{"ok": true, "camera": "kitchen", "step": "placed", "geometry": "0,180,640,360", "zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": "3x2", "cells": [1], "overlaps": [], "notes": []}
{"ok": true, "camera": "hall", "step": "placed", "geometry": "640,180,640,360", "zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": "3x2", "cells": [2], "overlaps": [], "notes": []}
{"ok": true, "camera": "garden", "step": "placed", "geometry": "1280,180,640,360", "zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": "3x2", "cells": [3], "overlaps": [], "notes": []}
{"ok": true, "camera": "garage", "step": "placed", "geometry": "0,540,640,360", "zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": "3x2", "cells": [4], "overlaps": [], "notes": []}
{"ok": true, "camera": "office", "step": "placed", "geometry": "720,540,480,360", "zoom": "0,0,1,1", "screen": 1, "state": "normal", "grid": "3x2", "cells": [5], "overlaps": [], "notes": []}
{"ok": true, "camera": "entrance", "step": "placed", "geometry": "1280,540,640,360", "zoom": "0.25,0.25,0.5,0.5", "screen": 1, "state": "normal", "grid": "3x2", "cells": [6], "overlaps": [], "notes": []}
```

The kitchen large and three beside and under it on the right monitor, 8 pixels apart: what it would do (for a person).

```
$ sara place kitchen hall garden garage --screen 2 --grid 3x3 --span 2x2 --gap 8 --dry
kitchen  screen 2  cells 1,2,4,5 of 3x3  1977,8,1628,920  (dry: not moved)
hall     screen 2  cell 3 of 3x3  3613,8,810,456  (dry: not moved)
garden   screen 2  cell 6 of 3x3  3613,472,810,456  (dry: not moved)
garage   screen 2  cell 7 of 3x3  1977,936,810,456  (dry: not moved)
```

The lower right part of the garage's picture, its window in front.

```
$ sara place garage --zoom 0.5,0.4,0.5,0.6 --front --json
{"ok": true, "camera": "garage", "step": "placed", "geometry": "0,540,640,360", "zoom": "0.5,0.4,0.5,0.6", "screen": 1, "state": "normal", "grid": null, "cells": [], "overlaps": [], "notes": []}
```

A camera that does not run, and one that runs without a window (for a person).

```
$ sara place porch gate
porch  not_running: porch is not running: its window is placed once it runs.
       hint: sara start porch
gate  no_window: gate has no window (it runs headless, as `sara record` starts it): there is nothing to place; `sara show gate` opens a window on it.
(exit 1)
```

## sara serve: the same over HTTP

An agent on another machine needs the server's address, its token and an HTTP client such as curl. Below, `$SARA` is the address the
owner gave (`http://127.0.0.1:8600` on the computer itself) and `$TOKEN` the token.

| request | is |
|---|---|
| `GET /v1/cameras` | `sara cameras` |
| `GET /v1/events` | `sara events` |
| `GET /v1/cameras/{camera}/samples` | `sara samples` |
| `GET /v1/cameras/{camera}/look` | `sara look` |
| `GET /v1/cameras/{camera}/clip` | `sara clip` |
| `GET /v1/cameras/{camera}/stream` | `sara stream` |
| `POST /v1/cameras/{camera}/note` | `sara note` |
| `GET /v1/keep` | `sara keep` |
| `GET /v1/files/NAME` | the JPEG or MP4 a reply's `url` names |
| `GET /v1` | `sara api --json`: the table the manual is made from |
| `GET /v1/manual` | `sara api`: the core; `/manual/CMD` a page (`sara api CMD`), `/manual?all=1` all (`sara api --all`) |
| `GET /v1/openapi.json` | `sara api --openapi`: an OpenAPI 3.1 document of these requests |
| `POST /mcp` | these commands as MCP tools (page `mcp`) |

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
  core's table of errors; `(HTTP 404)` under an example). `/v1/files/NAME` serves only names a reply gave, while Sara keeps
  the file.
- `wait=S` holds the request until the first new record, or a `timeout` reply after S s; `follow=1` sends each new
  record as a line while the connection stays open (`curl -sN`).
- `stream` answers with the video itself (`video/x-matroska`, chunked, until the caller leaves); its first line is
  the header `X-Sara-Reply`, its last the trailer `X-Sara-End` (a failure before it begins is a JSON reply, as
  always). FFmpeg reads it as it is:
  `ffplay -headers "Authorization: Bearer $TOKEN"$'\r\n' "$SARA/v1/cameras/gate/stream"`.

`sara samples gate --from 02:13:20 --to 02:13:21 --json` over HTTP.

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$SARA/v1/cameras/gate/samples?from=02:13:20&to=02:13:21"
{"ok": true, "camera": "gate", "from": {"t": 1797041600.0, "time": "2026-12-12 02:13:20.0"}, "to": {"t": 1797041601.0, "time": "2026-12-12 02:13:21.0"}, "source": "files", "samples": [{"t": 1797041600, "time": "2026-12-12 02:13:20.0", "pictures": 10, "key_bytes": 9000, "other_bytes": 22965, "largest_other_bytes": 2696, "sound_dbfs": null, "changed_cells": 3}, {"t": 1797041601, "time": "2026-12-12 02:13:21.0", "pictures": 10, "key_bytes": 0, "other_bytes": 25465, "largest_other_bytes": 2692, "sound_dbfs": null, "changed_cells": null}], "notes": []}
```

A sheet of the last minute: its `url` is the JPEG.

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$SARA/v1/cameras/gate/look?from=-60s&tiles=4&width=640"
{"ok": true, "camera": "gate", "url": "/v1/files/gate-20261212-080000-000.jpg", "source": "memory", "bytes": 13870, "width": 640, "height": 360, "stills": [{"t": 1797062340.04, "time": "2026-12-12 07:59:00.0"}, {"t": 1797062360.04, "time": "2026-12-12 07:59:20.0"}, {"t": 1797062380.04, "time": "2026-12-12 07:59:40.0"}, {"t": 1797062398.04, "time": "2026-12-12 07:59:58.0"}], "columns": 2, "source_width": 640, "source_height": 360, "region": "0,0,1,1", "age_seconds": 2.0, "decoded": 4, "ms": 13, "notes": []}
```

The JPEG itself, with the same token.

```
$ curl -s -H "Authorization: Bearer $TOKEN" -o sheet.jpg "$SARA/v1/files/gate-20261212-080000-000.jpg"
(HTTP 200, image/jpeg, into sheet.jpg)
```

A failure: the status says it too, and `hint` is the request that would work.

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$SARA/v1/cameras/yard/clip?from=02:13:20&to=02:13:26"
{"ok": false, "camera": "yard", "error": "not_held", "message": "nothing in memory from that time: it holds 07:58:00.0 to 07:59:59.9 (120 s; a longer --recent, its owner's option, keeps more)", "hint": "GET /v1/cameras/yard/clip?from=1797062280.0", "held": {"from": {"t": 1797062280.04, "time": "2026-12-12 07:58:00.0"}, "to": {"t": 1797062399.94, "time": "2026-12-12 07:59:59.9"}, "seconds": 119.9, "bytes": 245340}}
(HTTP 404)
```

Waiting to be woken: nothing new came within the second.

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$SARA/v1/events?camera=gate&wait=1"
{"ok": false, "camera": "gate", "error": "timeout", "message": "no new record in 1 s.", "hint": "GET /v1/events?camera=gate&wait=1"}
(HTTP 504)
```

A note, from a detector on another machine (`sara note gate --kind plate ...`).

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$SARA/v1/cameras/gate/note" \
    --data-urlencode kind=plate \
    --data-urlencode by=detector \
    --data-urlencode at=1797062375.04 \
    --data-urlencode region=0.4,0.52,0.13,0.07 \
    --data-urlencode text=XY-987-ZT \
    --data-urlencode 'data={"confidence": 0.88, "direction": "out"}'
{"ok": true, "camera": "gate", "note": {"kind": "plate", "t": 1797062375.04, "time": "2026-12-12 07:59:35.0", "from": {"t": 1797062375.04, "time": "2026-12-12 07:59:35.0"}, "to": {"t": 1797062375.04, "time": "2026-12-12 07:59:35.0"}, "region": "0.4,0.52,0.13,0.07", "text": "XY-987-ZT", "data": {"confidence": 0.88, "direction": "out"}, "by": "detector", "written": {"t": 1797062400.0, "time": "2026-12-12 08:00:00.0"}}}
```

What a rule of 90 days would delete (without `dry` it would set one: `forbidden` over HTTP).

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$SARA/v1/keep?camera=drive&days=90&dry=1"
{"ok": true, "camera": "drive", "step": "dry", "days": 90, "gb": null, "recorded": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1797033600.0, "time": "2026-12-12 00:00:00.0"}, "seconds": 15552000.0, "bytes": 342000000000, "files": 180}, "event_files": null, "recordings_deleted": {"from": {"t": 1781481600.0, "time": "2026-06-15 00:00:00.0"}, "to": {"t": 1789257600.0, "time": "2026-09-13 00:00:00.0"}, "bytes": 171000000000, "files": 90}, "event_files_deleted": null, "refused": null, "hint": null, "notes": []}
```

The stream: the video itself (here the camera was stopped after ten seconds of it); its first line came in the header `X-Sara-Reply`.

```
$ curl -s -H "Authorization: Bearer $TOKEN" -o gate.mkv "$SARA/v1/cameras/gate/stream?from=-10s"
(HTTP 200, video/x-matroska, into gate.mkv)
```

A camera that does not run: over HTTP no still (the command line connects to it for one).

```
$ curl -s -H "Authorization: Bearer $TOKEN" "$SARA/v1/cameras/porch/look"
{"ok": false, "camera": "porch", "error": "not_running", "message": "porch is not running (its owner starts it): over HTTP a still comes from a running camera only (`sara look porch` on Sara's computer connects to the camera for one).", "hint": "GET /v1/cameras"}
(HTTP 409)
```

Without the token.

```
$ curl -s "$SARA/v1/cameras"
{"ok": false, "camera": null, "error": "unauthorized", "message": "This server needs the header `Authorization: Bearer TOKEN` with its token; its owner has it.", "hint": null}
(HTTP 401)
```

## sara mcp: the same as MCP tools

`sara mcp` is an MCP server (Model Context Protocol) on standard input and output: an AI app on Sara's computer
starts it as a process of its own, and its model calls these commands as tools.

| the AI app is | it uses | who starts it | token |
|---|---|---|---|
| on this computer (an agent in a terminal, a desktop chat app, an editor's assistant) | `sara mcp` | the app, as its own process, whenever it needs it: nothing to keep running, no port | none |
| on another machine that can sign in to this computer with ssh | `sara mcp`, through ssh: the app's command is `ssh HOST /path/to/sara mcp` | the app, through ssh, whenever it needs it: nothing to keep running, no port of Sara's | none: ssh's own sign-in (it must work without a question, i.e. with a key) |
| on another machine, or in its maker's cloud | `sara serve`, at `http://HOST:PORT/mcp` | you, and it keeps running | the header `Authorization: Bearer TOKEN` |

The two do not need each other: `sara serve` answers MCP without `sara mcp` (at `POST /mcp`, beside `/v1`, behind
the same token), and `sara mcp` works without `sara serve`. Both speak the same protocol and give the same tools;
they differ in how the messages travel (in MCP's words, the stdio transport and the HTTP transport). `sara mcp` is
not a service you start and leave running, and it needs no token because nothing listens: only the app that
started it can talk to it, with the rights of the user it runs as (through ssh, the user ssh signs in as). Through
ssh a reply's `path` is a file on Sara's computer; the picture itself comes as the image block. Where Sara's
computer is a Windows PC whose ssh login shell is PowerShell, the command is
`ssh HOST "cmd /c C:\path\to\sara.bat mcp"` (tried with a batch file started this way).
A tool is a command of this manual:

| tool | is | what it leaves out or changes |
|---|---|---|
| `sara_cameras` | `sara cameras` |  |
| `sara_events` | `sara events` | `follow`; `wait` 60 at most |
| `sara_samples` | `sara samples` |  |
| `sara_look` | `sara look` | `o`; `dir`; `together`; `camera` one id a call; `width` 960 unless asked |
| `sara_note` | `sara note` | only where the owner allows notes (`sara mcp --notes`, `sara serve --notes`) |
| `sara_manual` | `sara api [PAGE]` | `page`: a page of this manual; without it the core |

Not tools:

- `sara clip`. No MCP client shows a model an MP4: a sheet (`sara_look` with `from`, `to` and `tiles`) is the clip a model can see.
- `sara stream`. A continuous video, for a program with a decoder of its own: it reads `sara stream` or the stream over HTTP.
- `sara keep`. Rules that delete are set by the owner at the computer (`sara keep`).
- `sara screens`. Windows are arranged at the computer that shows them, from its command line (`sara screens`, `sara place`): neither `sara serve` nor MCP offers them.
- `sara place`. Windows are arranged at the computer that shows them (`sara place`).

- **Arguments** are the options' names without dashes, as over HTTP: `{"camera": "gate", "from": "-60s", "tiles":
  4}`. `camera` is a list where the command takes several ids, a string where it takes one; a flag is `true`; a WHEN
  a string, or a number (a reply's `t`); `kind` of `events` a list, `data` of `note` an object. There is no `json`:
  every result is the `--json` reply. The table's rules hold as on the command line, and a wrong argument is the
  command's `bad_parameter` reply.
- **Results**: `structuredContent` is the reply, or `{"replies": [...]}` where the tool takes several cameras
  (one line each); a `text` block carries the same JSON. `sara_look` puts the JPEG first, as an `image` block
  (`image/jpeg`); one above 1000000 bytes is not sent, and a note says so. `isError` is true where the reply has
  nothing (as its HTTP status would say).
- **A hint is a tool call**: `sara_look {"camera": "gate", "at": "1797062280.0"}`, `sara_manual {"page":
  "look"}`.
- **Two doors.** Through `sara mcp` a command is a command line's on Sara's computer: a still has its `path`, and a
  still of now of a camera that does not run connects to it. Through `/mcp` it is a request over HTTP: a still has
  its `url` (GET it with the token) and such a camera answers `not_running`.
- **Connecting an app.** Claude Code: `claude mcp add sara -- /path/to/sara mcp`. An app whose MCP settings are JSON:
  `{"mcpServers": {"sara": {"command": "/path/to/sara", "args": ["mcp"]}}}`, the launcher's whole path (on Windows
  `sara.bat`). An app elsewhere: `sara serve` behind its owner's own HTTPS, the address `https://HOST/mcp` and
  the header `Authorization: Bearer TOKEN`.
- **The protocol**: version 2026-07-28 (stateless: the version in every request's `_meta`, and
  `server/discover`) and, after `initialize`, 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05. Tools alone: no resources, prompts, sessions or
  sampling. At `/mcp` each request (its body with its Content-Length or in chunks) is answered with one JSON
  object, a notification with 202, GET and DELETE with 405. A request that names an `Origin` (a browser does; an
  app as a rule does not) is answered only where that origin is this computer (`localhost`, a loopback address,
  any port) or the address and port `sara serve` listens on, else with 403: a web page elsewhere cannot use
  `/mcp`, behind the owner's reverse proxy too, and this version has no option for it.
