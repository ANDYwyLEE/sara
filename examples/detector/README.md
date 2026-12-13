# An example detector beside Sara

`detector.py` watches one camera's pictures and writes what it finds back into the camera's event record, where
every other program and AI agent finds it. It is the shape of a detector that lives beside Sara, in one file of
about 300 lines with comments: no model, no GPU, nothing of Sara's imported. Its "model" is a stand-in (the grey
difference between two pictures a few tenths of a second apart, and the box around what changed); a real one
goes in its place.

## Why a detector lives outside Sara

Sara records and remembers cameras; what a picture shows is somebody else's work. A detector (objects, number
plates, faces, any model) is a separate program that uses only Sara's commands:

```
camera ──RTSP──▶ Sara (one connection per camera) ──sara stream──▶ detector
                   ▲                                                  │
                   └────────────────────── sara note ◀────────────────┘
                   │
                   └──sara events / look / clip──▶ any program, an AI agent, a person
```

- **Licences**: a model and its framework come with their own (some are AGPL); a program beside Sara keeps both
  apart.
- **Weight**: a model wants gigabytes of libraries and often a GPU; Sara runs on a Raspberry Pi. A detector runs
  where it pays: on the same machine, or on another one over `sara serve`.
- **Pace**: a model changes every few months, a recorder should not. A detector can be swapped, restarted or
  stopped while Sara goes on recording, and a crash in it costs no picture.
- **One connection**: the camera keeps one connection, Sara's, with Sara's reconnects; the detector reads Sara's
  copy of the packets (`sara stream`) and never loads the camera.

## Running it

It needs Python 3 with PyAV and numpy, which Sara's own environment has, and a camera that Sara runs with
`--events` (notes go into the camera's event files; without it the example says so and stops):

```
venv/bin/python examples/detector/detector.py gate                 # notes for the camera gate
venv/bin/python examples/detector/detector.py gate --dry           # print the notes, write none
venv/bin/python examples/detector/detector.py gate --fps 2         # look at 2 pictures a second (default 5)
venv/bin/python examples/detector/detector.py gate --sara "/opt/sara/sara -c /etc/sara/cameras.ini"
```

It prints a line for each note it writes, and on standard error why a stream ended and what it does about it.
Ctrl-C or SIGTERM stops it (exit 0) after it has written the note of what it was watching. It reads `sara stream`
as `sara api stream` says a reader must: the first line on standard error, the pictures with their moments
(`start.t` + timestamp), the last line and its reason: `fell_behind` opens the stream again from its last
picture, `changed` again from now, `busy`, `no_pictures` and `timeout` again after 5 s, and `stopped` or
`not_running` give up (exit 1: start it again when the camera's owner has; a service manager can do that). A
note told `busy` is written again a second later; `not_recorded` stops it with what to switch on. Not on Windows
yet, as `sara stream` is not.

## One note per thing

A picture that shows something opens a **thing**, and the pictures after it that show the same kind go on it.
The thing ends when no picture looked at has shown it for `QUIET_S` (1 s), when the stream ends, or after
`LONGEST_S` (60 s, so that something that never stops is still noted, a piece at a time). A thing seen in fewer
than `FEWEST` (2) pictures is no note. Each thing makes one note:

```
sara note gate --kind change --by example-detector --at 1797086229.933 --region 0.025,0.3667,0.1688,0.3111 \
     --text 'something changed' --data '{"confidence": 0.85, "from": 1797086229.933, "to": 1797086235.822, "seconds": 5.9, "pictures": 24}'
```

`--at` is the moment of the picture the thing was seen best in and `--region` where it was in that picture, so
`sara look --at` that moment `--zoom` that region shows it; `data` says from when to when it was seen, for
`sara clip --from --to`. Notes are written in a thread of their own: each `sara note` is a process (tens of
milliseconds), and a reader that falls 10 s behind the camera is dropped.

## Putting a real model in

Three places in `detector.py`:

1. **`detect(picture)`**, between the two lines that mark the model's place: call the model and give back a
   list of `(kind, region, confidence, text)`. `picture` is the camera's picture at full size as rows of BGR
   pixels (what OpenCV and most models take); `region` is `(left, top, width, height)` as fractions of the
   picture; `kind` a word of `a-z`, `0-9` and `_` that is not one of Sara's own (`motion`, `sound`, `lost`,
   `back`, `note`). `forget()` beside it is called when a stream begins anew: a tracker forgets its tracks there.
2. **The constants** at the top: `BY` (the name your notes are found by), `QUIET_S`, `FEWEST`, `LONGEST_S` (when
   a thing has ended, what is too little to note) and `--fps` (how many pictures a second the model can take).
3. **The note**, `Notes.command()`: what goes into `--text` (a plate, a label) and `--data` (a JSON object up to
   4000 bytes with the rest: scores, a direction, a track's id).

## How an agent reads the notes

```
sara events gate --kind change --json                    the notes of the last hour (--from for more)
sara events gate --kind note --from -24h                 every note of the last day, any writer
sara events gate --kind change --wait 3600 --json        be woken by the next one
sara look gate --at 1797086229.933 --zoom 0.025,0.3667,0.1688,0.3111 --json      what the note is about
sara clip gate --from 1797086229.933 --to 1797086235.822 --as keys --json        and the stretch it was seen
```

A note comes back exactly as it was written (`kind`, `by`, `region`, `text`, `data`) beside Sara's own motion
and sound events, and `sara events --follow` or `--wait` wakes for it within a second. Over HTTP the same is
`GET /v1/events?camera=gate&kind=change` from `sara serve` (`sara api http`).

## What a real detector adds

- **A tracker** (ByteTrack, a Kalman filter): two things of one kind at once are two notes, a thing that stops
  for a moment stays the same thing, and a direction (in, out) can be said.
- **A rate of its own**: repeat suppression (the parked car is not noted every minute), zones of the picture
  that count, hours that are muted. Sara takes at most 10 notes a second per camera and answers `busy` beyond.
- **Its own log and its own outputs**: what it saw and why, the best picture of each thing (`sara look` makes
  one on request), a message to a phone. Sara keeps the note; the rest is the detector's.
- **Health**: a check that its stream reads pictures, and a service manager that starts it again after `stopped`.
