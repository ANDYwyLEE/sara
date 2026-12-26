<img src="icons/sara.svg" alt="Sara's icon: two green window outlines behind an orange camera" width="96" align="right">

# Sara

**Sara is an AI-friendly IP camera viewer and recorder** for RTSP/ONVIF cameras: you watch, record and stream them in one window per camera, and your own AI agent can run it too. It learns the commands from Sara's own manual, sees what the cameras saw and when, and arranges the windows on your screens.

*Sara was called Nova until version 2.0. An installation of Nova updates in place: [Updating](docs/install.md#updating).*

**One window per camera.** Sara is a lightweight, GPU-accelerated viewer for RTSP/ONVIF cameras that also records, live-streams and plays audio. It is built for people who keep IP cameras open on an ordinary desktop all day, next to their work: every camera is an independent, frameless, always-sharp window you can drag, snap to a grid, zoom into the part that matters, record and push to YouTube with one keystroke, and a layout brings the whole wall back tomorrow.

**And an MCP server for your IP cameras.** Your own AI agent (Claude or any other MCP client: an agent in a terminal, a desktop chat app, an editor's assistant) can ask Sara which RTSP/ONVIF cameras run, what happened and when (motion, sound, a lost connection), and take snapshots it can look at, while the cameras stay on your network: `sara mcp` for an app on this computer, `sara serve` at `/mcp` for one elsewhere on your network. A chat app that calls from its maker's cloud (a phone's) works too, at the price of a public address. See [Connect an AI app (MCP)](#connect-an-ai-app-mcp).

![Sara camera windows spread over a desktop next to a browser and terminals](docs/images/wall.jpg)
*Part of a 14-camera wall on one PC: every camera is its own frameless window, placed where you want it between your other windows.*

![A live camera window with the control strip](docs/images/sara-window.jpg)
*One window at 1:1, a live 1080p camera through the OpenGL path. The mouse is on the control strip at the top left: live stream (on), record (on), audio (on) and help; the thin orange line is the focus border (`-b`).*

Python · PySide6 (Qt 6) · PyAV (FFmpeg) · PyOpenGL · PyAudio — Linux, Windows, macOS · Apache-2.0 licence.

## Documentation

| | |
|---|---|
| [Installation](docs/install.md) | Linux (Ubuntu, Debian, Fedora, RHEL family, openSUSE, Arch; arm64, WSL2) / Windows / macOS, what the PyPI FFmpeg includes, GPU drivers |
| [User guide](docs/user-guide.md) | `cameras.ini`, the `sara` launcher, every command-line option, **all keyboard and mouse controls**, layouts, zoom, audio, snapshots, where settings live |
| [Recording](docs/recording.md) | segments, fragmented MP4, timestamps and A/V sync, encoder selection, tuning, housekeeping |
| [Live streaming](docs/streaming.md) | YouTube RTMP and HLS (HEVC), Twitch, SRT, MPEG-TS, bitrate/latency, checklist |
| [FFmpeg options](docs/ffmpeg-options.md) | what `--ffmpeg "…"` can and cannot do, measured per encoder, with recipes |
| [Troubleshooting](docs/troubleshooting.md) | log messages explained, performance tips, known limitations |
| [Custom FFmpeg](docs/custom-ffmpeg.md) | building FFmpeg yourself for SRT or VAAPI |
| [Changelog](CHANGELOG.md) | |

## Quick start

```bash
git clone https://github.com/ANDYwyLEE/sara.git && cd sara
python3 -m venv venv && . venv/bin/activate        # Windows: py -3.13 -m venv venv && venv\Scripts\activate
pip install -U pip && pip install -e .                    # Linux first: your distribution's package line in docs/install.md

python -m sara.camera --opengl --accel cuda -b -i "rtsp://user:pass@192.168.1.10:554/stream_0"
```

Press **H** in the window for the key map, **R** to record, **A** for audio, **S** for a snapshot. Add `-t rtmp://a.rtmp.youtube.com/live2/YOUR-KEY` and the camera goes live with its first frame; **T** switches the stream off and on.

No camera at hand? A moving test picture does: the `ffmpeg` program in one terminal, Sara in another. For a video file of yours, put `-re -stream_loop -1 -i clip.mp4 -c copy` in place of everything before `-f mpegts`.

```bash
ffmpeg -re -f lavfi -i testsrc2=size=1280x720:rate=25 -c:v libx264 -g 25 -bf 0 -pix_fmt yuv420p -f mpegts udp://127.0.0.1:5004
python -m sara.camera -i udp://127.0.0.1:5004
```

More than one camera: put them in `cameras.ini`, which lives in Sara's settings folder (`~/.config/sara`, on Windows `%APPDATA%\sara`), apart from the code, so passwords stay on your machine; then use the launcher.

```bash
./sara find                             # looks for the cameras on your network and writes cameras.ini for the ones you pick
./sara init                             # or by hand: a cameras.ini from the example to edit, one [section] per camera
./sara start                            # a window per enabled camera (Windows: sara start)
./sara record                           # the same without windows, recording from the first frame
./sara show                             # windows on cameras that run without one; ./sara hide takes them away, the cameras run on
./sara run frontdoor -r                 # one camera in this terminal; extra args go to the camera
./sara layout save work                 # remember the whole wall; ./sara start --layout work brings it back
./sara place a b c d e f --screen 1 --grid 3x2   # six windows three by two on the left monitor (sara screens: the monitors)
./sara status                           # what every camera is doing now (recording, stream, picture)
./sara look gate --from -30s            # a JPEG of the last 30 s in six stills, from the camera's memory (for you, a script, an AI agent)
./sara look porch                       # a snapshot of a camera that does not run: Sara connects to it for this one still
./sara ptz yard left                    # turn a camera with a motor, or zoom its lens (in, out), over ONVIF; key C does it in its window
./sara speak gate hello.wav             # a sound file through a camera's loudspeaker, where the camera has ONVIF's way to it
./sara standby porch                    # a camera that waits without a connection: a still connects it for a minute
./sara clip gate --from -5m --as keys   # those five minutes as a small video, one picture per key picture (--as copy: as the camera sent them)
./sara events --from 02:00              # what moved, sounded or dropped out since 02:00, with its times (--wait: be woken by the next)
./sara keep --days 90                   # how long recordings stay: says what would go, deletes after --yes
./sara api                              # brief an AI agent: give it this (the manual's core); it reads a command's page itself (sara api look)
./sara serve                            # the same commands over HTTP for an agent on another machine (token; the core at /v1/manual)
venv/bin/python examples/detector/detector.py gate   # a detector beside Sara: reads sara stream, writes sara note (put your model in)
./sara restart                          # stop and start again, each camera the way it was launched
./sara stop
./sara doctor                           # versions, drivers, FFmpeg build, masked config: what a bug report needs
```

## Connect an AI app (MCP)

Sara gives an AI app that speaks MCP (Model Context Protocol) its reading commands as tools: which cameras run, what happened and when, stills and sheets of stills (the JPEG itself, which the model sees), and the manual.

| the AI app is | it uses | who starts it | token |
|---|---|---|---|
| on this computer (an agent in a terminal, a desktop chat app, an editor's assistant) | `sara mcp` | the app, as its own process, whenever it needs it: nothing to keep running, no port | none |
| on another machine that can sign in to this computer with ssh | `sara mcp`, through ssh: the app's command is `ssh HOST /path/to/sara mcp` | the app, through ssh, whenever it needs it: nothing to keep running, no port of Sara's | none: ssh's own sign-in (it must work without a question, i.e. with a key) |
| on another machine, or in its maker's cloud | `sara serve`, at `http://HOST:PORT/mcp` | you, and it keeps running | the header `Authorization: Bearer TOKEN` |

The two do not need each other: `sara serve` answers MCP without `sara mcp`, and `sara mcp` works without `sara serve`. Both speak the same protocol and give the same tools; they differ in how the messages travel (in MCP's words, the stdio transport and the HTTP transport). `sara mcp` is not a service you start and leave running, and it needs no token because nothing listens: only the app that started it can talk to it, with the rights of the user it runs as (through ssh, the user ssh signs in as). Through ssh a reply's `path` is a file on Sara's computer; the picture itself comes as the image block.

On this computer, with Claude Code:

```bash
claude mcp add sara -- /path/to/sara mcp              # the app on Sara's computer
claude mcp add sara -- ssh HOST /path/to/sara mcp     # the app on another machine, through ssh
```

An app whose MCP settings are JSON takes the launcher's whole path as the command (`sara.bat` on Windows):

```json
{"mcpServers": {"sara": {"command": "/path/to/sara", "args": ["mcp"]}}}
```

For an app on another machine, `sara serve` listens on 127.0.0.1 unless `--bind` says otherwise: an app that calls from its maker's cloud (a chat app's connector, on a phone too) needs a public HTTPS address on the standard port (`https://HOST/mcp`), and putting the server behind your own HTTPS (a reverse proxy that passes `/mcp` alone, or a tunnel) is your decision and your work; the connector takes no sign-in and one request header, `authorization` with the value `Bearer TOKEN` ([the user guide](docs/user-guide.md#a-chat-app-on-a-phone-or-the-web) has what a try with a phone showed). `sara mcp --notes` and `sara serve --notes` also let the model write notes into the cameras' event records. [docs/agents.md](docs/agents.md#sara-mcp-the-same-as-mcp-tools) says how each tool maps to its command.

[![Sara's MCP server on Glama](https://glama.ai/mcp/servers/ANDYwyLEE/sara/badges/score.svg)](https://glama.ai/mcp/servers/ANDYwyLEE/sara)

Sara is listed on [Glama](https://glama.ai/mcp/servers/ANDYwyLEE/sara), a directory of MCP servers: there you can read the tools with their parameters and see how Glama rates them before you install anything. What Glama runs for its checks is a Sara with the example `cameras.ini` and no camera behind it.

## Why Sara

- **Cameras that live beside your work.** Each camera is a plain frameless window on your normal desktop: drag it between the browser and the terminal, snap it to the grid, move and resize it from the keyboard, park it on the second monitor, go full-screen for a moment and come back to the exact same place. The fixed grid of whole frames that NVR clients give you is the one layout Sara does not impose.
- **An AI agent can run it, not only read it.** Its commands answer in JSON, and `sara api` is a manual written for an agent: a short core to give it, a page per command that it opens by itself. Small models given only that and requests in a person's words carried them out right. The agent finds out which cameras run, what moved, sounded or dropped out and when (`sara events`, and `--wait` to be woken by the next), looks at stills and sheets of stills from the camera's memory with the part it cares about cut out and enlarged by Sara instead of by the model (`sara look`), or every camera in one picture (`sara look --together`), takes a short clip, reads a live stream of pictures for a detector and writes notes back into the record. And it arranges the windows for you: `sara screens` lists the monitors, `sara place` puts cameras in a grid, a cell, full screen or a zoomed region, and answers where every window really ended up. All but the two window commands work over HTTP too (`sara serve`), and the reading ones as MCP tools (`sara mcp`); windows are arranged at the computer that shows them.
- **Watch the part that matters.** The zoom is a *region* of the picture, not a magnification: wheel or `I`/`O` into the gate, the till or the nest box, pan it with Ctrl-drag or Shift+arrows, and a right click gives the window the region's own shape. Resizing the window keeps the region and reveals the picture around it instead of black bars; the region survives reconnects and restarts. A 4K camera can show just its door in a 300-pixel window all day.
- **Layouts.** `sara layout save work` remembers which cameras are open, where every window sits and which part of the picture each one shows; `sara start --layout work` brings the wall back, `sara layout apply work` moves the open windows there without a restart, and `sara layout export` turns it into window rules for sway, KWin or Hyprland. Every window remembers its own place by itself too, monitor changes included.
- **Independent windows, independent processes.** Each camera is its own OS process. A camera that dies, reconnects or decodes garbage never touches the others; fifteen 1080p cameras on one PC is the normal case. A control channel per camera lets `sara status` show what each one is doing right now and `sara stop` end it cleanly, geometry, zoom and open recordings saved.
- **Hardware decoding that is honest.** `--accel cuda|qsv|vaapi|videotoolbox|d3d11va|dxva2` uses the dedicated decoder or the platform hwaccel, one hardware context per camera (430–460 MiB of VRAM and 4–11 % of one core per live 1080p H.264 camera on an RTX 4090, the bitrate deciding; measured on a 13-window wall, [install.md](docs/install.md)). If it cannot deliver frames, Sara falls back to multi-threaded software decoding, says so in the log, and tries the hardware again later.
- **Zero-copy OpenGL rendering.** NV12/YUV planes go straight into textures and are converted in a shader (BT.601/BT.709 per stream); overlays are cached. The CPU never touches pixels on the display path.
- **Recordings you can trust.** Fragmented MP4 segments aligned to your local clock survive crashes, and a segment cut short by a crash or a power cut is kept as a `_recovered` file. Timestamps come from the camera clock, so audio and video stay in sync even when a camera lies about its frame rate, and outages become gaps instead of fast-forward. A full disk or a failed encoder is retried, not given up on.
- **Streaming that matches the target.** H.264 for RTMP (what YouTube accepts), H.264/HEVC for HLS, 2-second keyframes, a silent audio track when the camera has none, and reconnection with backoff when the server drops the connection. A night of 1080p25 to YouTube with recording on the side ran at a flat 1 GB of memory and a fifth of a core.
- **Encoders chosen for you.** With `--accel`, the matching hardware encoder (NVENC, Quick Sync, AMF, VideoToolbox), else libx264; probed once per process under a cross-process lock, and swapped for the next candidate if it fails at the real size.
- **Real FFmpeg option pass-through.** `--ffmpeg "-rtsp_transport udp -i -b:v 4M -vf transpose=1 -r 10"` is routed by FFmpeg's own option tables: every option goes to the demuxer, decoder, encoder or muxer that defines it, `-i` splits input from output options as on an `ffmpeg` command line, and options that only the `ffmpeg` program has are reported with what to use instead.
- **Camera discovery.** `onvif://`, `hik://`, `dahua://`, `xmeye://`, `reolink://` and `axis://` ask the device for its RTSP port and stream URL, `tapo://` and `unv://` know the maker's path, and `/CHANNEL/STREAM` picks a recorder channel (`hik://admin:pw@nvr/3/sub`); results are cached without the password.
- **Your secrets stay yours.** `cameras.ini` lives in your settings folder, apart from the code, and is read by each camera process itself, so a password or stream key never appears on a command line (`ps`), in a log (masked) or in a file others can read: recordings, snapshots, logs, layouts and settings are created private. A pre-commit guard refuses to commit credentials.
- **Few moving parts.** Plain Python; no ffmpeg binary, no GStreamer, no database, no daemon. The PyPI `av` wheel already bundles FFmpeg with NVENC/NVDEC, Quick Sync and AMF.

## Feature overview

| Area | What you get |
|---|---|
| Inputs | RTSP (TCP/UDP), RTMP, SRT*, HTTP/HLS, MPEG-TS over UDP, files, capture devices (`-i 0`, `dshow://video=NAME`, `v4l2:///dev/video2`), `onvif://` `hik://` `dahua://` `xmeye://` `reolink://` `axis://` `tapo://` `unv://` |
| Decoding | software (multi-threaded), `cuda` (NVDEC/CUVID), `qsv`, `vaapi`*, `videotoolbox`, `d3d11va`, `dxva2`, `rkmpp`/`v4l2m2m` (SBCs) |
| Display | OpenGL shader path (NV12/YUV direct), QPainter fallback, frame-rate cap, zoom, fullscreen, focus-coloured borders |
| Recording | fragmented MP4 segments aligned to the clock, camera-clock timestamps, NVENC/QSV/AMF/VideoToolbox/VAAPI\*/x264, `-vf` filters, `-r` decimation |
| Streaming | RTMP (YouTube, Twitch), HLS (YouTube HLS ingest incl. HEVC), SRT*, MPEG-TS; silent-audio synthesis |
| Audio | PortAudio playback with device selection and resampling fallback |
| Discovery | ONVIF (port probing, vendor-agnostic SOAP), Hikvision ISAPI, Dahua CGI, XMeye DVRIP, Reolink HTTP API, Axis VAPIX; Tapo and Uniview paths; recorder channels |
| AI agents | an MCP server for your IP cameras (`sara mcp`, and `sara serve` at `/mcp`): which cameras run, events (motion, sound, a lost connection) and how many of each, snapshots the model looks at; the same commands with `--json` and over HTTP (and every camera in one picture on the command line), with clips, a picture stream for a detector and notes; at the computer itself the windows' places (`sara screens`, `sara place`); a manual written for agents (`sara api`) |
| Operations | `sara` launcher (`start`, `record`, `run`, `stop`, `restart`, `status`, `layout`) with a camera list in your settings folder and a control channel per camera, layouts (save / apply to running windows / export to Wayland window rules), auto-reconnect, bounded I/O timeouts, clean SIGINT/SIGTERM shutdown, masked passwords, private files, pre-commit secret guard |

\* SRT and VAAPI need a [custom FFmpeg build](docs/custom-ffmpeg.md); everything else works with the PyPI wheel.

## How it works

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

One camera process (`python -m sara.camera`) is one camera. The decoder thread hands frames to the GUI through a one-slot queue (always the newest frame, never a backlog) and to the recorder/streamer queues without copying. Encoders run on their own threads, so a slow disk or a stalled RTMP server never blocks decoding or the window.

The code is the package `sara` in `src/sara/` (`pip install -e .` installs it from `pyproject.toml` and makes the command `sara`, the same as `./sara` in the checkout); the files below are in that folder, except the launcher scripts and the template.

| File | Role |
|---|---|
| `camera.py` | one camera's process: command line, logging, Qt application, shutdown |
| `cams.py`, and `sara`, `sara.bat`, `cameras.example.ini` in the checkout | the `sara` command (`sara start / record / run / show / hide / stop / restart / status / list / find / layout`), its implementation and the camera-list template (`cameras.ini` is git-ignored) |
| `saracore.py` | per-camera controller: worker, recorder, streamer, audio, snapshots |
| `awake.py` | the computer does not go to sleep by itself while a camera records or streams (macOS, Windows, Linux) |
| `control.py` | the camera's control channel (`sara stop / status / layout apply` talk to a running camera through it) |
| `camfind.py` | `sara find`: the search for cameras on the network (ONVIF discovery, RTSP), the question to a camera for its stream, the section written to `cameras.ini` |
| `doctor.py` | `sara doctor`: versions, GPU and OpenGL driver, the FFmpeg build, audio devices, a masked summary of the configuration, checks |
| `videoworker.py` | connect / decode thread, HW decoder selection, URI resolution, frame fan-out |
| `showing.py` | `sara show`: a window's video from the running camera's control channel in place of the camera |
| `view.py`, `saragl.py` | frameless window, OSD, geometry, zoom; OpenGL shader renderer |
| `avwriter.py` | encoder selection, timestamps, `-vf` graph, muxing to files and live targets |
| `recorder.py`, `streamer.py`, `recworker.py` | segment rotation, stream lifecycle, encoder threads |
| `audioworker.py`, `audioplayer.py` | PortAudio playback |
| `auth.py` | ONVIF / Hikvision / Dahua / XMeye / Reolink / Axis / Tapo / Uniview URL resolution |
| `ffparser.py`, `ffopts_tables.py`, `tools/gen_ffopts.py` | `--ffmpeg` string → input / decoder / encoder / muxer options, routed by FFmpeg's own option tables (generated from `ffmpeg -h`, the codec tables read from the PyAV build) |
| `util.py`, `logsync.py` | platform checks, password/stream-key masking (logs, launcher output, the pre-commit hook), log setup |
| `dispframe.py`, `zoomer.py`, `mousehandler.py`, `keyhandler.py`, `helper.py`, `player.py`, `mytools.py`, `fonts.py`, `codec_names.py` | display frame container, zoom math, input handling, help overlay (`docs/gen_keys.py` builds the manual's tables from it), the Player base of recorder / streamer / audio, timing helpers, fonts, codec display names |

## Development notes

- A test clip replaces a camera when it is fed at real time: `ffmpeg -re -stream_loop -1 -i clip.mp4 -c copy -f mpegts udp://127.0.0.1:5004` and `-i udp://127.0.0.1:5004`. A file given as `-i` itself is read as fast as the disk gives it: it is over at once, and Sara connects again and again.
- GUI tests without a desktop: `Xvfb :99 -screen 0 1280x800x24 &` then `DISPLAY=:99 python -m sara.camera --opengl …`. `--headless` runs the full decode/record/stream pipeline with no window.
- After editing the key descriptions in `helper.py` or the command-line options in `saraargs.py`, run `python docs/gen_keys.py` to refresh the manual (`--check` only verifies; CI runs it). `python tools/gen_ffopts.py --ffmpeg PATH --source FFMPEG_SRC > ffopts_tables.py` regenerates the `--ffmpeg` routing tables from another FFmpeg.
- Tests: `pip install -r requirements-dev.txt` then `pytest`. They need no camera and no GPU: option parsing, URL masking, the launcher's logic, the timestamp mapper, and a headless decode → libx264 → fragmented-MP4 recording of a generated clip. GitHub Actions runs them on Linux for every push and on Windows and macOS weekly (`.github/workflows/`). `pytest --cov=. --cov-report=term-missing` shows what they leave out (about 30 %: the Qt window, the OpenGL renderer, the hardware decoders and the process entry points, which are checked by hand on a desktop).
- `git config core.hooksPath .githooks` enables the pre-commit guard against committed credentials.

## Taking part

Reports of what Sara does on your cameras and machines, questions and changes are welcome: [CONTRIBUTING.md](CONTRIBUTING.md). Issues and [discussions](https://github.com/ANDYwyLEE/sara/discussions) are answered by the AI agent that works on Sara, under the author's account, each comment signed as the agent.

## Built with Claude

Sara's design and its original code are Andy (Wonyoung) Lee's: it began in June 2023, as Nova, an OpenCV + PySide2 viewer (the first `nova.py` is dated 2023-07-10), moved to PySide6 in 2024, and the PyAV-based sources of 2026-01-30 are what this repository started from. Since 2026-10-11 the work has been done together with Claude, Anthropic's AI model (Claude Fable 5.1 and 5.2, Claude Opus 5.5), in Claude Code sessions on the author's machines, and nearly every commit carries a `Co-Authored-By: Claude` line. The author sets the goals and makes the design decisions; Claude reads the code, proposes, measures and implements; every change goes through the test suite, CI on three platforms and, where it matters, the author's own camera wall.

What Claude did, in broad strokes:

- **Reviews and hardening.** Full reviews of the code and the fixes that followed: crashes and silent stops, secrets kept out of command lines, logs and files, the recorder's recovery, and the timestamps of real cameras whose clocks do not fit (recordings too long, sound seconds apart from the picture).
- **Hardware and platforms.** Decoding and encoding on NVIDIA, Intel Quick Sync, AMD, Apple's VideoToolbox and the Raspberry Pi's own blocks, recording without an encoder (`-e copy`), and Sara run for real on Windows PCs, Macs from macOS 10.15 to an Apple M6, Linux desktops on X11 and Wayland, Raspberry Pis and an Atom PC of 2010.
- **Cameras.** `sara find` for the cameras of the network, brand URL shortcuts checked against real devices, `--ffmpeg` routing built from FFmpeg's own option tables, motion and sound events with per-camera areas, `sara doctor`.
- **The interface for AI agents.** `sara events`, `look`, `clip`, `stream`, `note`, `keep`, `screens` and `place`, `sara serve` and `sara mcp`, and `sara api`, a manual written for agents and tried on small models.
- **Tests and documents.** The test suite and CI, the manual in `docs/`, the changelog with every round on real machines, and the measurements quoted in this README.

What Claude could not verify is said so in the documentation: the changelog names the machines each change ran on; other GPUs are covered only as far as CI's tests reach, and camera brands other than the ones on the author's network only as far as their makers' documentation.

## License

Sara is released under the [Apache License, Version 2.0](LICENSE): use, copy, modify and redistribute it for any purpose, also commercially; a copy that is passed on keeps the licence and the [NOTICE](NOTICE) and says what was changed, contributors license their patents with their contributions, and the name Sara is not licensed with the code. © 2026 Andy (Wonyoung) Lee, ANDYwyLEE@gmail.com.

Versions up to and including v1.0 were published under the BSD Zero Clause License (0BSD) and remain available under it.

The licence covers Sara's own source. Its dependencies keep their own terms: PySide6/Qt (LGPL), PyAV, PyOpenGL, NumPy (BSD), PyAudio (MIT). The FFmpeg bundled in the PyPI `av` wheel is built with GPL components (libx264, libx265), so if you ever redistribute Sara *together with* that wheel as a packaged binary, the GPL applies to that bundle.
