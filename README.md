<img src="src/sara/icons/sara.svg" alt="Sara's icon: two green window outlines behind an orange camera" width="96" align="right">

# Sara

**Sara is an AI-friendly IP camera viewer and recorder** for RTSP/ONVIF cameras: you watch, record and stream them in one window per camera, and your own AI agent can run it too. It learns the commands from Sara's own manual, sees what the cameras saw and when, and arranges the windows on your screens.

It is built for people who keep cameras open on an ordinary desktop all day, next to their work. Every camera is an independent, frameless, always-sharp window that you drag, snap to a grid, zoom into the part that matters, record or stream with one key; a layout brings the whole wall back tomorrow. It runs on Linux, Windows and macOS, on a PC with a big graphics card as on a Raspberry Pi.

[Quick start](#quick-start) · [What Sara does](#what-sara-does) · [Commands](#commands-at-a-glance) · [AI apps (MCP)](#connect-an-ai-app-mcp) · [Documentation](#documentation)

![Sara camera windows spread over a desktop next to a browser and terminals](docs/images/wall.jpg)
*Part of a 14-camera wall on one PC: every camera is its own frameless window, placed where you want it between your other windows.*

![A live camera window with the control strip](docs/images/sara-window.jpg)
*One window at 1:1. The mouse is on the control strip at the top left: live stream (on), record (on), audio (on) and help; the thin orange line is the focus border (`-b`).*

*Sara was called Nova until version 2.0. An installation of Nova updates in place: [Updating](docs/install.md#updating).*

## Quick start

**Install.** Python 3.12 or newer, and on Linux and macOS a few packages first. On Ubuntu, Debian 13 or Mint:

```bash
sudo apt install -y git python3 python3-venv python3-dev build-essential portaudio19-dev \
    libgl1 libegl1 libglib2.0-0 libdbus-1-3 libfontconfig1 libxkbcommon-x11-0 libxcb-cursor0 \
    libxcb-icccm4 libxcb-keysyms1 libxcb-shape0
git clone https://github.com/ANDYwyLEE/sara.git && cd sara
python3 -m venv venv && . venv/bin/activate
pip install -U pip && pip install -e .
```

Another Linux, [Windows](docs/install.md#windows) and [macOS](docs/install.md#macos) have their own lines in the [installation guide](docs/install.md).

**Find your cameras and open them.**

```bash
./sara find            # looks for the cameras on your network, asks for their password, writes cameras.ini
./sara start           # a window per camera
./sara status          # what each one is doing now
./sara stop
```

On Windows, and wherever `sara` is on the `PATH`, the command is `sara` without the `./`; the documentation writes it that way. The camera list, `cameras.ini`, lives in your settings folder, apart from the code (`sara paths` says where); to write it by hand, `sara init` makes one from the example. To open one address without a list: `venv/bin/python -m sara.camera --opengl -i "rtsp://user:pass@192.168.1.10:554/PATH"`.

**In the window**, press **H** for the key map, **R** to record, **A** for sound, **S** for a snapshot, **F** for full screen, and turn the wheel to zoom into a part of the picture.

**No camera at hand?** A moving test picture does. For this alone you need the `ffmpeg` program (`sudo apt install ffmpeg`): it runs in one terminal, Sara in another, both in the folder `sara` (Windows: `venv\Scripts\python`).

```bash
ffmpeg -re -f lavfi -i testsrc2=size=1280x720:rate=25 -c:v libx264 -g 25 -bf 0 -pix_fmt yuv420p -f mpegts udp://127.0.0.1:5004
venv/bin/python -m sara.camera -i udp://127.0.0.1:5004
```

Something does not work: `sara doctor` checks the machine and says what is missing, and [Troubleshooting](docs/troubleshooting.md) explains the log's messages.

## Why Sara

- **Cameras that live beside your work.** Plain windows on your normal desktop, each where you want it, instead of the fixed grid of whole frames an NVR client gives you. Every window remembers its place, also when a monitor comes and goes.
- **Watch the part that matters.** The zoom is a *region* of the picture: the gate, the till, the nest box. It stays through resizing, reconnects and restarts, so a 4K camera can show just its door in a small window all day.
- **An AI agent can run it, not only read it.** Commands that answer in JSON, and a manual written for an agent (`sara api`), tried on small models. It asks what moved and when, looks at stills, takes a clip, and puts the windows where you say.
- **Each camera is its own process.** One that dies, reconnects or sends garbage never touches the others.
- **Recordings you can trust.** They survive a crash and a power cut, keep sound and picture together when a camera's clock lies, and go on by themselves after a full disk.
- **It says what it does.** Where the graphics card cannot decode, the log and `sara status` say why, and the camera plays on in software.
- **Your secrets stay yours.** A password or stream key never appears on a command line, in a log or in a file others can read.
- **Few moving parts.** Plain Python: no database, no daemon, no ffmpeg to install.

## What Sara does

| Area | What you get |
|---|---|
| Cameras | `sara find` looks for them on the network; `onvif://`, `hik://`, `dahua://`, `xmeye://`, `reolink://`, `axis://`, `tapo://` and `unv://` find the stream's address for you, a recorder's channels too; also plain RTSP, RTMP, SRT\*, HTTP/HLS, MPEG-TS, files and capture devices |
| Watching | a frameless window per camera, zoomed regions, snapping, full screen, sound; layouts that bring a wall back and work on Wayland desktops too; windows arranged by command (`sara place`), and opened on or taken off a running camera (`sara show`, `sara hide`) |
| Decoding and drawing | software, NVIDIA (`cuda`), Intel (`qsv`), Windows (`d3d11va`, `d3d12va`, `dxva2`), AMD on Windows (`amf`), macOS (`videotoolbox`), `vaapi`\*, `vdpau`\*, the Raspberry Pi's own (`v4l2m2m`, `drm`\*) and Rockchip boards' (`v4l2request`\*); H.264, HEVC, AV1, MJPEG; with `--opengl` the graphics card converts and scales the pictures |
| Recording | MP4 files by the clock, encoded by the graphics card or the CPU, or the camera's own video as it comes (`-e copy`); how long it stays, per camera (`sara keep`) |
| Live streaming | RTMP (YouTube, Twitch), HLS with H.264 or HEVC, SRT\*, MPEG-TS; reconnects by itself, adds a silent sound track where the camera has none |
| Looking back | stills (`sara look`) and clips (`sara clip`) of any moment that memory or the recordings hold; what happened and when (`sara events`): motion, sound, a lost connection, and what the camera itself detects (`--camera-events`) |
| The camera itself | turn, zoom, focus and presets over ONVIF (`sara ptz`, key **C**); a sound file through its loudspeaker (`sara speak`), its microphone for a program (`sara listen`) |
| AI agents and programs | the commands with `--json`, over HTTP (`sara serve`) and as MCP tools (`sara mcp`); the camera's live video for a detector (`sara stream`), whose findings go back into the record (`sara note`) |
| Fine tuning | FFmpeg's own options through `--ffmpeg "…"`, each handed to the demuxer, decoder, encoder or muxer that knows it |

\* needs a [custom FFmpeg build](docs/custom-ffmpeg.md); everything else works with the packages `pip` installs.

## Commands at a glance

| | |
|---|---|
| **Cameras on and off** | `sara start`, `sara stop`, `sara restart`, `sara status` · without windows, recording: `sara record` · one in this terminal: `sara run ID` · waiting without a connection: `sara standby ID` |
| **Windows** | `sara layout save work`, then `sara start --layout work` · `sara place a b c d e f --screen 1 --grid 3x2` · `sara screens` · `sara show`, `sara hide` |
| **Looking back** | `sara events --from 02:00` · `sara look --together` (every camera in one picture) · `sara look gate --from -30s` (the last 30 seconds in six stills) · `sara clip gate --from -5m` |
| **The camera itself** | `sara ptz yard left` · `sara speak gate hello.wav` |
| **Keeping** | `sara keep --days 90` (says what would go, deletes after `--yes`) |
| **For an AI agent** | `sara api` (give it this) · `sara mcp` · `sara serve` |
| **Setting up** | `sara find`, `sara init`, `sara list`, `sara paths`, `sara doctor` |

What each does, with its options: the [user guide](docs/user-guide.md#the-launcher-sara).

## Connect an AI app (MCP)

Sara is an MCP server for your IP cameras: Claude or any other MCP client asks which cameras run, what happened and when, and gets stills it can look at, while the cameras stay on your network. The app starts it by itself; nothing keeps running and no port is open.

```bash
claude mcp add sara -- /path/to/sara mcp              # Claude Code on Sara's computer
claude mcp add sara -- ssh HOST /path/to/sara mcp     # on another machine that signs in to it with an ssh key
```

An app whose MCP settings are JSON takes the launcher's whole path as the command (`sara.bat` on Windows):

```json
{"mcpServers": {"sara": {"command": "/path/to/sara", "args": ["mcp"]}}}
```

For an app elsewhere on your network, `sara serve` answers the same tools at `/mcp`, behind a token. The tools read; with `--notes` the model may also write notes into the cameras' event records. More: [the user guide](docs/user-guide.md#an-ai-app-on-this-computer-sara-mcp), with what a [chat app on a phone](docs/user-guide.md#a-chat-app-on-a-phone-or-the-web) takes, and [docs/agents.md](docs/agents.md#sara-mcp-the-same-as-mcp-tools), which maps each tool to its command. An agent that works in a terminal needs no MCP: give it what `sara api` prints.

[![Sara's MCP server on Glama](https://glama.ai/mcp/servers/ANDYwyLEE/sara/badges/score.svg)](https://glama.ai/mcp/servers/ANDYwyLEE/sara)

On [Glama](https://glama.ai/mcp/servers/ANDYwyLEE/sara), a directory of MCP servers, you can read the tools with their parameters before you install anything.

## Documentation

| Start and use | |
|---|---|
| [Installation](docs/install.md) | Linux, Windows, macOS, graphics cards, updating; [Raspberry Pi and other arm64 boards](docs/raspberry-pi.md); [macOS 10.15 Catalina](docs/macos-catalina.md) |
| [User guide](docs/user-guide.md) | `cameras.ini`, every command, option, key and mouse action, layouts, looking back, where your files are |
| [Recording](docs/recording.md) | files, timestamps and sound, encoders, recording without one, disk use |
| [Live streaming](docs/streaming.md) | YouTube, Twitch, HLS, SRT, bit rates, a checklist |
| [Troubleshooting](docs/troubleshooting.md) | the log's messages, performance, known limitations |
| **For agents and programs** | |
| [Sara for programs and AI agents](docs/agents.md) | the manual `sara api` prints: every command, reply and error |
| [A detector beside Sara](examples/detector/README.md) | a program that watches a camera and writes notes; put your model in |
| **Going deeper** | |
| [FFmpeg options](docs/ffmpeg-options.md) | what `--ffmpeg "…"` can and cannot do, with recipes |
| [Custom FFmpeg](docs/custom-ffmpeg.md) | building it for SRT, VA-API, VDPAU, a Raspberry Pi 5's decoder or a Rockchip board's |
| [How Sara is built](docs/development.md) | the threads and queues of a camera, the tests, the generated pages |
| [Changelog](CHANGELOG.md) | what changed, and on which machines it was tried |

## Taking part

Reports of what Sara does on your cameras and machines, questions and changes are welcome: [CONTRIBUTING.md](CONTRIBUTING.md). Issues and [discussions](https://github.com/ANDYwyLEE/sara/discussions) are answered by the AI agent that works on Sara, under the author's account, each comment signed as the agent.

## Built with Claude

Sara's design and its original code are Andy (Wonyoung) Lee's: it began in June 2023, as Nova, an OpenCV + PySide2 viewer, moved to PySide6 in 2024, and the PyAV-based sources of January 2026 are what this repository started from. Since October 2026 the work has been done together with Claude, Anthropic's AI model, in Claude Code sessions on the author's machines, and nearly every commit carries a `Co-Authored-By: Claude` line. The author sets the goals and makes the design decisions; Claude reads the code, proposes, measures, implements, and writes the tests and these documents. Every change goes through the test suite, CI on three platforms and, where it matters, the author's own camera wall.

What could not be tried is said so: the changelog names the machines each change ran on; other GPUs are covered only as far as the tests reach, and camera brands other than those on the author's network only as far as their makers' documentation.

## License

Sara is released under the [Apache License, Version 2.0](LICENSE): use, copy, modify and redistribute it for any purpose, also commercially; a copy that is passed on keeps the licence and the [NOTICE](NOTICE) and says what was changed, contributors license their patents with their contributions, and the name Sara is not licensed with the code. © 2026 Andy (Wonyoung) Lee, ANDYwyLEE@gmail.com.

Versions up to and including v1.0 were published under the BSD Zero Clause License (0BSD) and remain available under it.

The licence covers Sara's own source. Its dependencies keep their own terms: PySide6/Qt (LGPL), PyAV, PyOpenGL, NumPy (BSD), PyAudio (MIT). The FFmpeg bundled in the PyPI `av` wheel is built with GPL components (libx264, libx265), so if you ever redistribute Sara *together with* that wheel as a packaged binary, the GPL applies to that bundle.
