# How Sara is built

For whoever changes the code: how a camera's process works inside, how to test without a camera, and which pages and tables are generated. What a contribution needs is in [CONTRIBUTING.md](../CONTRIBUTING.md).

- [One camera, one process](#one-camera-one-process)
- [Where things are](#where-things-are)
- [Trying it without a camera](#trying-it-without-a-camera)
- [Tests](#tests)
- [Generated pages and tables](#generated-pages-and-tables)

## One camera, one process

```mermaid
flowchart LR
    CAM[("RTSP / ONVIF<br/>camera")] -->|av.open| VW["VideoWorker<br/>QThread: demux + decode"]
    VW -->|"DisplayFrame, newest frame only"| GL["SaraGL / Sara<br/>QOpenGLWindow"]
    VW -->|"frames, zero-copy"| RQ[rec_q] --> REC["AVRecWorker<br/>AVWriter: MP4 segments"]
    VW -->|frames| SQ[stream_q] --> STR["AVRecWorker<br/>AVWriter: RTMP / HLS / SRT"]
    VW -->|PCM| AQ[audio_q] --> AUD["AudioWorker<br/>PortAudio"]
    GL -->|"keys, mouse"| CORE["SaraCore<br/>signals, toggles, snapshots"]
    CORE --> REC & STR & AUD
```

One camera process (`python -m sara.camera`) is one camera. The decoder thread hands pictures to the window through a one-slot queue (always the newest, never a backlog) and to the recorder's and streamer's queues without copying them. Encoders run on threads of their own, so a slow disk or a stalled server never blocks the decoder or the window.

`sara` (the launcher) starts these processes and talks to a running one over its control channel: `status`, `stop`, `look`, `clip`, `show` and the others are questions to that channel, so no command opens a second connection to a camera that runs.

## Where things are

The code is the package `sara` in `src/sara/`; every file says at its top what it is for. The way in:

- `cams.py`: the `sara` command. `api.py`: what the commands promise, and the manual that `sara api` prints.
- `camera.py` starts a camera's process, `saracore.py` holds its parts together, `videoworker.py` connects and decodes, `control.py` answers the launcher.
- `view.py` and `saragl.py`: the window. `avwriter.py`, `recorder.py`, `streamer.py`: files and live targets.
- `activity.py` and `keypictures.py`: motion and sound. `auth.py` and `camfind.py`: the cameras' makers, and the search on the network.
- `ffparser.py` sorts the options of `--ffmpeg` with FFmpeg's own tables (`ffopts_tables.py`).

## Trying it without a camera

- A test clip replaces a camera when it is fed at real time: `ffmpeg -re -stream_loop -1 -i clip.mp4 -c copy -f mpegts udp://127.0.0.1:5004` and `-i udp://127.0.0.1:5004`. A file given as `-i` itself is read as fast as the disk gives it: it is over at once, and Sara connects again and again.
- A window without a desktop: `Xvfb :99 -screen 0 1280x800x24 &`, then `DISPLAY=:99 python -m sara.camera --opengl …`. `--headless` runs everything but the window.
- `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME` set to a scratch folder keep a trial away from your own cameras and settings.

## Tests

`pip install -r requirements-dev.txt`, then `pytest`. They need no camera and no GPU: option parsing, the masking of passwords, the launcher's logic, timestamps, and real recordings of generated clips. GitHub runs them on Linux for every push and on Windows and macOS weekly, and runs the installation guide's Linux lines as written in fresh images of every distribution it names. What they leave out (the window on a real desktop, the hardware decoders) is checked by hand, and the [changelog](../CHANGELOG.md) names the machines.

`git config core.hooksPath .githooks` turns on the guard that refuses a commit with credentials in it.

## Generated pages and tables

| what | from | written by |
|---|---|---|
| the tables of keys, mouse actions and options in the [user guide](user-guide.md) | `helper.py`, `saraargs.py` | `python docs/gen_keys.py` |
| [docs/agents.md](agents.md), the manual for programs and AI agents | `api.py` | `python docs/gen_api.py` |
| the option tables behind `--ffmpeg` | an FFmpeg and its source | `python tools/gen_ffopts.py --ffmpeg PATH --source FFMPEG_SRC > src/sara/ffopts_tables.py` |

The first two take `--check`, which only verifies; GitHub runs it for every push.
