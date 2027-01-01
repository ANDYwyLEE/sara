# User guide

**Your cameras**: [cameras.ini](#the-camera-list-camerasini) · [finding cameras](#finding-cameras-sara-find) · [camera brands](#camera-brands)

**The launcher**: [commands](#the-launcher-sara) · [start, stop, status](#start-stop-status) · [show and hide](#windows-on-running-cameras-sara-show-and-sara-hide) · [standby](#cameras-that-wait-sara-standby)

**The window**: [control strip](#the-window) · [keyboard](#keyboard) · [mouse](#mouse) · [zoom](#zoom) · [audio](#audio) · [snapshots](#snapshots)

**Arranging windows**: [layouts](#layouts) · [placing windows by command](#placing-windows-from-the-command-line-sara-screens-and-sara-place) · [Wayland](#wayland)

**The camera itself**: [moving it](#moving-the-camera-sara-ptz-and-key-c) · [speaking through it](#speaking-through-a-camera-sara-speak) · [its microphone](#a-cameras-microphone-sara-listen)

**Looking back**: [stills](#stills-sara-look) · [clips](#clips-sara-clip) · [what happened](#what-happened-sara-events-and-sara-samples) · [what the camera itself detects](#what-the-camera-itself-detects---camera-events) · [how long footage stays](#how-long-footage-stays-sara-keep)

**Programs and AI agents**: [briefing an agent](#for-programs-and-ai-agents) · [notes](#notes-from-programs-and-agents-sara-note) · [live video](#live-video-for-a-program-sara-stream) · [a detector](#a-detector-beside-sara-examplesdetector) · [an AI app on this computer (MCP)](#an-ai-app-on-this-computer-sara-mcp) · [over the network](#over-the-network-sara-serve) · [a chat app on a phone](#a-chat-app-on-a-phone-or-the-web)

**Reference**: [command-line options](#command-line-options) · [where your files are](#where-sara-keeps-your-files) · [environment variables](#environment-variables) · [logs](#logs)

Recording and live streaming have pages of their own: [Recording](recording.md), [Live streaming](streaming.md).

## Your cameras

### The camera list: cameras.ini

`cameras.ini` is the only file you edit. It lives in Sara's settings folder (`~/.config/sara/cameras.ini`, on Windows `%APPDATA%\sara\cameras.ini`; `sara paths` prints where), apart from the code, so the camera passwords in it never reach the repository. `cameras.example.ini` in Sara's folder is the template: `sara init` copies it there for you to edit (readable by you alone), and `sara find` writes the camera sections for you ([Finding cameras](#finding-cameras-sara-find)).

```ini
[defaults]
; options given to every camera - the template lists presets per OS / GPU / log level
opts = --opengl --accel cuda -f 30 -b -l CRITICAL
; camera = frontdoor          `sara run` without an id starts this camera
; stagger = 0.5               seconds between starts

[env]
; environment for the camera processes
SARA_TIMEOUT = 10000000
; SARA_GPU_DEVICES = 0,1     two GPUs: `sara start` deals the cameras over them in turn

; one section per camera; the section name is the id you type on the command line
[frontdoor]
name = Front door
description = Front door, from above: who rings and what is left on the step
url = rtsp://admin:password@192.168.1.10:554/stream_0

[yard]
url = rtsp://192.168.1.11:554/user=admin&password=password&channel=1&stream=0
; per-camera options are appended to the defaults
opts = -r --record-interval 1h
; skipped by `start`
enabled = no
```

| Key | Meaning |
|---|---|
| `url` | anything FFmpeg can open: `rtsp://`, `rtmp://`, `srt://`, `http(s)://`, `udp://`, a file; a brand shortcut that finds the RTSP URL for you: `onvif://user:pw@ip[:port][/N]`, `hik://`, `dahua://`, `xmeye://`, `reolink://`, `axis://`, `tapo://`, `unv://` ([Camera brands](#camera-brands)); `0` / `v4l2:///dev/video2` / `dshow://video=NAME` / `avfoundation://0` for capture devices |
| `name` | window title, the folder of its recordings (in `~/Videos/Sara`) and the start of snapshot file names (default: the section name; characters other than letters, digits, `.`, `_`, `-` become `_`) |
| `opts` | any camera options (`python -m sara.camera --help`); appended to `[defaults] opts` |
| `enabled` | `no` keeps the camera out of `start` (it can still be started by id) |
| `description` | your one line on where the camera is and what it is for (`Drive gate, seen from the house: who comes in`); `sara cameras` shows it, and an AI agent reads it before it picks a camera. Blanks are tidied, control characters dropped, 300 characters at most |
| `onvif` | `onvif://USER:PASSWORD@HOST[:PORT][/PROFILE]`, the login for what goes over ONVIF where the one in `url` may not: [moving the camera](#moving-the-camera-sara-ptz-and-key-c), [speaking through it](#speaking-through-a-camera-sara-speak), what it detects itself |

A section name is the camera id: it names the log file and the control socket, so it may not contain `/`, `\` or control characters, start with `.`, or exceed 64 bytes (such a section is skipped with a warning; the display name goes in `name =`). Terminal escape sequences and control characters in a `name` are dropped before it reaches a window title or a terminal.

Comments are whole lines starting with `;` or `#`. A `;` after a value is part of the value.

### Finding cameras: sara find

`sara find` looks for the cameras on the networks this machine is on and writes the `cameras.ini` sections of the ones you pick, so that no address, port or RTSP path has to be known:

```
$ ./sara find
Looking for cameras on 192.168.1.0/24 (253 addresses, about 4 s) ...
4 found in 4 s:

   #  address          what answers                                cameras.ini
   1  192.168.1.10     ONVIF "Front door", RTSP "Rtsp Server/3.0"  frontdoor
   2  192.168.1.11     RTSP "H264DVR 1.0", XMeye                   new
   3  192.168.1.12     ONVIF "IPC-B2", RTSP                        new
   4  192.168.1.14     RTSP on 8554                                new

Add which to cameras.ini? Numbers ("all" for the 3 new; Enter: none): 2 3
User name for these 2 cameras [admin]:
Password (not shown; a camera that refuses it is asked for its own):

192.168.1.11  RTSP "H264DVR 1.0", XMeye
  found: rtsp://admin:***@192.168.1.11/user=admin&password=***&channel=1&stream=0.sdp?real_stream  (H.264, sound G.711 A-law)
  id, as typed after sara start [cam11]: yard
  name of the window [yard]: Back yard
  added [yard] to cameras.ini

192.168.1.12  ONVIF "IPC-B2", RTSP
  asking its ONVIF service ...
  the camera refused this user name and password
  its own user name (Enter: leave this camera out): viewer
  its password:
  asking its ONVIF service ...
  found: rtsp://viewer:***@192.168.1.12/stream_0  (H.265)
  id, as typed after sara start [cam12]:
  name of the window [IPC-B2]:
  added [cam12] to cameras.ini

2 added. sara start yard opens the first; sara list has them all.
```

- **Where it looks**: every address of this machine's networks, up to a /22 (1022 addresses) each; the first line says how long it takes (about four seconds for 254 addresses, nine for 1022). The pace is kept on purpose: asked faster, cameras on Wi-Fi are missed. Another network, a part of a larger one or single addresses are named: `sara find 192.168.2.0/24 10.0.0.15`. A range must be a private one; a single address can be anywhere.
- **What counts as a camera**: a device that answers the ONVIF discovery probe as a video device, or an RTSP server on port 554, 8554, 10554, 5554 or 7447. The search sends no password and needs none. An RTSP server is not always a camera (a router or a television box may answer too): the name its server gives is the hint. A camera that `cameras.ini` already has is shown with its id; one that takes the connection and is too busy to answer is listed as `port 554 open, no answer to RTSP yet` and can be picked all the same.
- **The user name and password** are asked once for the cameras you picked and go to those addresses only; the password is not shown, and is asked again for a camera that refuses it. Sara tries nothing you did not type: no default passwords, no guessing. A refusal is the last question to a camera with that password, and after three refusals the camera is left out, because cameras count failed logins and lock the account.
- **How the stream is found**: first the camera's own answer (its ONVIF service: the first profile, which is the main stream), for an XMeye device the form its URL has, then the main-stream paths of the makers in [Camera brands](#camera-brands) and of some others, asked of the camera's RTSP server one after the other, and last an ONVIF service on the usual ports for a camera that did not answer the probe. A path counts when the server offers a stream there to your user; what it sends is shown beside the URL (`H.265, sound G.711 A-law`). A camera whose server takes a second to refuse each wrong path needs some seconds for this.
- **What is written**: one section at the end of `cameras.ini` per camera (`[id]`, `name`, `url` with the `rtsp://` URL that was found); the rest of the file stays byte for byte. Without a `cameras.ini` the file is made from `cameras.example.ini`, with its `[defaults]` and `[env]` and without its example cameras, readable by you only, and with the preset under `[defaults]` that fits this machine in use: VideoToolbox on a Mac (whatever its GPU), NVIDIA's decoder where an NVIDIA card has NVIDIA's driver, Direct3D 11 on other Windows machines, and otherwise decoding on the CPU (Quick Sync and VA-API need packages or a build first: their presets are there to be taken). The line that says the file was made names the `opts` it has, as on a Mac: `added [cam7] to cameras.ini (made from cameras.example.ini; for this machine its [defaults] has opts = --opengl --accel videotoolbox -f 30 -l ERROR: the other presets are there as comments)`. A URL or a name that comes from a device is written only when it is one line without control characters.
- **A recorder** (NVR, DVR) is added with its first channel. Its other channels are one more section each, written by hand with a shortcut: `xmeye://user:pw@192.168.1.11/2` ([Camera brands](#camera-brands)).
- Run outside a terminal (a pipe, a script) it prints the list and asks nothing.

### Camera brands

The RTSP path differs by maker and the port by setup. For the brands below, write a shortcut instead of an `rtsp://` URL: Sara asks the device for its port and stream, or builds the URL from the maker's documented form.

```
scheme://user:password@host[:port][/CHANNEL][/STREAM]
```

`CHANNEL` is the recorder channel (1 = the first; leave it out for a camera), `STREAM` is `0`/`main`, `1`/`sub` or `2`/`third` (default: main). `hik://admin:pw@nvr/3/sub` is the sub stream of channel 3 of a Hikvision NVR; `dahua://admin:pw@cam/1` the sub stream of a camera.

| Shortcut | Also for | What Sara asks, and where | RTSP URL it builds |
|---|---|---|---|
| `onvif://` | any ONVIF camera | the ONVIF service on `:port` (25 common ports probed when none is given): the media profiles and the stream URI | the device's own answer; `/N` picks the N-th profile (0 = the first) |
| `hik://` | Annke (`annke://`), HiLook (`hilook://`), HiWatch | ISAPI on `:80` (HTTP Digest): the channel list and the RTSP port | `/Streaming/Channels/<CHANNEL><1\|2\|3>` |
| `dahua://` | Amcrest (`amcrest://`), EmpireTech and other Dahua OEM lines | the CGI on `:80` (HTTP Digest): the RTSP port; a firmware without the CGI (HTTP 404) is taken to have the usual one, 554 | `/cam/realmonitor?channel=<CHANNEL>&subtype=<0\|1\|2>` |
| `xmeye://` | cameras and DVRs set up with the XMeye, ICSee or VMS app (XiongMai firmware) | DVRIP on `:34567`: the channel count, the RTSP port and whether the RTSP server is on | `/user=…&password=…&channel=<CHANNEL>&stream=<0\|1>.sdp?real_stream` |
| `reolink://` | Reolink cameras and NVRs (battery models have no API). A new camera has HTTPS and RTSP switched off: turn both on in the Reolink app, Settings > Network > Advanced > Port Settings | the HTTP API, HTTPS `:443` first, then HTTP `:80` with a warning: login, the ports (and whether RTSP is on), the channel count, the device's own stream URL | the device's answer; older firmware `/h264Preview_<CHANNEL>_<main\|sub>` (`h265` when the stream is H.265) |
| `axis://` | Axis | VAPIX on `:80` (HTTP Digest): the RTSP port | `/axis-media/media.amp` (`?camera=<CHANNEL>` when a channel is written; no numbered sub stream: write a stream profile into an `rtsp://` URL yourself, or the codec: `rtsp://user:pw@ip/axis-media/media.amp?videocodec=av1` on a model that has AV1) |
| `tapo://` | TP-Link Tapo (the camera account from the Tapo app, not the cloud login) | nothing: `:port` is the RTSP port | `/stream1` or `/stream2` |
| `unv://` | Uniview | nothing: `:port` is the RTSP port | camera `/media/video<1\|2\|3>`; with a channel written, recorder `/unicast/c<CHANNEL>/s<0\|1\|2>/live` |

What a device answers is checked before the password is attached: the stream must be `rtsp`/`rtsps` on the device's own address with a valid port, a reported port must be a number (never `554@other-host`), and the password only ever goes to the address you wrote (Digest for HTTP, never Basic). A device that reports RTSP switched off gets a warning in the log naming the setting to turn on. For other brands, the maker's manual or the camera's web page gives the RTSP URL, `onvif://` works for most, and `-l DEBUG` shows every answer with credentials masked.

## The launcher: sara

`./sara` in Sara's folder on Linux and macOS, `sara` on Windows (`sara.bat`), or `sara` everywhere once the venv's command is linked ([installation](install.md)). It uses the project's `venv` by itself, so nothing needs activating.

```
Cameras on and off
  sara start  [ID ...] [options]       a window per camera: every enabled camera, or the given ids
  sara record [ID ...] [options]       the same without windows, recording from the first frame
  sara run    [ID]     [options]       one camera in this terminal: log on screen, Ctrl-C quits
  sara stop   [ID ...] [--timeout S]   stop cameras started by start/record (saves state like Ctrl-C)
  sara restart [ID ...] [options]      stop, then start again as launched (record stays record, layout stays)
  sara standby ID [ID ...]             cameras that wait without a connection: a still, clip or stream connects one
  sara status [ID ...]                 launched cameras: running or exited, uptime, what each is doing now
Windows
  sara show   [ID ...] [--layout NAME] a window on cameras that run without one; the cameras run on as they are
  sara show   [ID ...] --toggle        the windows off the screen where one is on it, else on it (for a hotkey)
  sara hide   [ID ...]                 the windows off the screen; the cameras run on
  sara layout save|list|apply|export   the whole wall under a name; sara start --layout NAME opens it
  sara screens                         the monitors, numbered from the left, and the camera windows on each
  sara place [ID ...] [options]        where the windows are, or put them: a grid on a screen, a place, a zoom
The camera itself
  sara ptz ID [ORDER]                  turn, zoom, focus, presets over ONVIF; without an order what it can do
  sara speak ID [FILE]                 a sound file through its loudspeaker; without a file whether there is a way to it
  sara listen ID                       its microphone as plain samples on standard output, for a program
Looking back
  sara cameras [ID ...]                what cameras there are, what their memory, recordings and event files hold
  sara events [ID ...] [options]       what happened: motion, sound, a lost connection, notes, with their times
  sara samples ID [options]            one line a second: pictures, their bytes, the sound level
  sara look   [ID ...] [options]       a still of each running camera, or of a moment memory or recordings hold
  sara clip   ID --from WHEN [options] a video file of a stretch that memory or recordings hold
  sara keep   [ID ...] [options]       how long recordings and event files stay
For programs and AI agents
  sara api [PAGE] [--all]              the manual of these commands: its core, a command's page, all
  sara note   ID --kind K --by WHO ... write down what a program or an agent found, among the camera's events
  sara stream ID [options]             the camera's live video on standard output, for a program
  sara mcp [--notes]                   the reading commands as MCP tools, for an AI app on this computer
  sara serve [--bind A] [--port P]     the same commands over HTTP, for a program or an agent on another machine
Setting up
  sara find [NETWORK | ADDRESS ...]    look for cameras on the network and add the ones you pick to cameras.ini
  sara init                            a first cameras.ini, from cameras.example.ini, where Sara reads it
  sara list                            cameras, enabled state and options (passwords masked)
  sara paths [--json]                  where cameras.ini, the logs, events, recordings and snapshots are
  sara doctor                          versions, drivers, the FFmpeg build, checks: what a bug report needs
  sara desktop install | remove        Linux: a desktop entry and Sara's icon (the icon on a Wayland task bar)
  sara -h                              help; `python -m sara.camera --help` lists the camera options
  sara -c FILE <command>               use FILE instead of cameras.ini
```

Words that do not start with `-` are camera ids; everything from the first option on is passed to the camera: `sara start frontdoor -r` shows the window and records, `sara record yard -t rtmp://…` records without a window and streams. Options a camera should always get belong in its `cameras.ini` section (`opts = -r`).

### Start, stop, status

- **`start` and `record`** detach from the terminal and write each camera's output to `ID.log` in the logs folder ([where](#where-sara-keeps-your-files)). A camera that exits within the first seconds is reported with the end of its log. A camera without a window that neither records, streams nor keeps its last pictures (`--recent`) would do nothing, so `start --headless` alone is refused.
- **`run`** keeps one camera in the foreground: the log appears in the terminal (`sara run ID -l DEBUG` for diagnosis) and Ctrl-C quits. Without an id it runs `[defaults] camera`, or the first enabled camera.
- **`stop`** waits for the cameras to exit cleanly, with window places, zoom and open recordings saved. That takes up to `--timeout` seconds where a stream is stalled (by default 2 × `SARA_TIMEOUT` + 5 s, and 30 s more for a camera with a stream target).
- **`restart`** starts the cameras again the way they were launched: a camera from `record` stays headless, a window keeps its layout, and the options from `cameras.ini` apply. Options typed after `start` are not remembered: give them again. A camera that is not running is simply started.
- **`status`** lists every camera the launcher started: pid, running or exited, uptime, mode as launched, GPU and layout, and below it what the camera reports now: video size, recording and stream `on`, `waiting` (reconnecting) or `off`, and why it has no picture (`Unreachable: …`). **A line that begins with `!`** says that a camera does not run on what it was given, and why: `! --accel cuda is not in use (…): decoded on the CPU`, `! recording with libx264 on the CPU in place of -e h264_nvenc (…)`. Sara falls back so that the camera shows and records; `status` says so whatever the camera's log level is.
- **`doctor`** prints on one screen what this machine runs Sara with: versions, the FFmpeg build inside PyAV, the desktop session and OpenGL driver, hardware decoders and encoders, audio devices, a masked summary of `cameras.ini`, disk space, the last warnings in the logs, and a few checks with a verdict.
- **Several lists** (`-c FILE`): `stop` and `restart` without ids are about the cameras launched with the file in use, and say which others they left alone; `status` lists those under their file. An id given by name is stopped whichever file launched it.
- **Passwords stay off the command line**: a launched camera gets only its id and reads the rest from `cameras.ini` itself, since every user of the machine can see a process's command line (`ps`). Each camera answers on a control socket only you can open (in `$XDG_RUNTIME_DIR/sara/`; a named pipe on Windows).
- **The icon on a Wayland task bar**: such a desktop looks an application up by a desktop entry, and shows a blank icon without one. `sara desktop install` writes the entry and the icon into `~/.local/share`; windows opened after that have it, and the menu has Sara. The entry names this folder: run it again after moving the folder.

### Windows on running cameras: sara show and sara hide

`sara show` opens a window on a camera that already runs without one (`sara record`, `sara start --headless --recent 10m`), without a second connection to it. The window is a process of its own; the camera goes on as it is, and closing the window does not end it.

- Without ids it shows every running camera, except one on standby (name it). It never starts a camera: for one that does not run it names `sara start ID`.
- **R** and **T** in such a window switch the camera's own recording and live stream, and what was switched on goes on when the window closes, until it is switched off or the camera stops. **A** plays the camera's sound. Everything else works as in any window, `sara place` and `sara layout` included.
- `hide`, closing the window or a logout end the window alone; `stop` ends both. After a `restart` of the camera the window goes on by itself.
- The window of a camera that was started with one (`sara start ID`) stays in its process, unseen, when it is hidden, and `show` brings it back where it was.
- `sara show --toggle` does the one or the other: put it on a key in the desktop's keyboard settings, with the full path (`/home/you/sara/sara show --toggle`). From an ssh login name the display: `DISPLAY=:0 sara show`.
- The window's log is `ID.window.log`, beside the camera's.

### Cameras that wait: sara standby

`sara standby ID` starts a camera's process without keeping a connection: for a camera you look at only now and then. It connects once to learn what the camera sends, says so, and disconnects. A still of now (`sara look ID`), a clip or a stream then connects it; it stays connected while it is used and a minute after (`SARA_STANDBY_IDLE_S`), and disconnects.

- On standby a camera shows, records, streams and encodes nothing, writes no events and uses no GPU, whatever its `opts` say. `status`, `cameras`, `events` and `samples` do not connect it.
- `sara start ID` or `record` takes it over as an ordinary camera; `sara restart ID` keeps it on standby; `sara stop ID` ends it.

## The window

Each camera is a frameless window titled `Sara - NAME` (its name in `cameras.ini`, or the one given with `-n`). The border colour (with `-b`) shows focus: orange = focused, green = not focused. A minimized window, or one on another workspace, is not painted until it is back; decoding, recording and streaming go on meanwhile. The control strip appears when the mouse enters the top-left corner:

![Control strip](images/sara-window.jpg)

| Icon | Meaning |
|---|---|
| LIVE | streaming to the `-t` target (shown only when a target is configured); gray while it waits to reconnect |
| camera | recording; gray while it waits to retry after a failure |
| speaker | audio playback |
| ? | help overlay (same as **H**) |

Status text in the window ("Connecting…", "Failed: …", "Stream error: …") comes from the decoder thread; Sara reconnects on its own every few seconds. "Rendering failed (OpenGL)" means the OpenGL renderer gave up after rebuilding its state once (the log has the error): `sara restart ID`, or run that camera without `--opengl`.

![Help overlay](images/sara-help.png)

### Keyboard

<!-- generated:keys -->
| Key | Action |
|---|---|
| `H / F1` | Show or hide the help/controls overlay. |
| `F / F11` | Toggle fullscreen mode, on the monitor that holds most of the window. |
| `Shift+F / Shift+F11` | The picture over all the monitors together, as on a video wall, and back (X11). |
| `Z` | What fills the window beside the picture: nothing (fit), the picture cut (fill) or stretched; in a window, fullscreen and over all monitors. |
| `A / F5` | Enable or disable audio playback. |
| `R / F7` | Toggle video recording to disk. |
| `T / F8` | Toggle transmitting live stream (e.g. YouTube, Twitch). |
| `S` | Save a snapshot to disk. |
| `B` | Toggle the window border on or off. |
| `C` | Move the camera itself (ONVIF): arrows turn, I and O zoom with its lens, PgUp and PgDn focus, Home, 1 to 9 its presets; C or ESC ends it. |
| `P` | Print the stream URL (the password only to a terminal, masked in a log file). |
| `ESC` | Reset the zoom; leave fullscreen. |
| `Home` | The whole video at its original 1:1 size, centred on screen (resets the zoom). |
| `Up/Down/Left/Right` | Move the window by one grid step. |
| `Ctrl + Arrow` | Grow the window on that edge by one grid step. |
| `Alt + Arrow` | Shrink the window on that edge by one grid step. |
| `Shift + Arrow` | Move the zoomed region inside the window (a tenth of the view per step). |
| `PgUp / PgDown` | Shrink / enlarge the window by 10% (keeps the top-left corner). |
| `I / + / =` | Zoom in (Ctrl: enlarge the window around its centre). |
| `O / - / _` | Zoom out (Ctrl: shrink the window around its centre). |
| `Ctrl + Mouse Drag` | Move the zoomed region inside the window. |
| `Ctrl-C` | Exit the program (both terminal and GUI). |
<!-- /generated:keys -->

On a Mac, **Ctrl** in this table and the next is the Command key (⌘), and the help overlay there says `Cmd` throughout (`Cmd-C` closes the window; in the terminal it stays Ctrl-C): macOS keeps Control+Arrow for Mission Control and Spaces, and Control+click is a right click.

Window moves and resizes happen in grid steps (`-g`, default 20 px) and are clamped to the virtual desktop, so a window can sit on a second monitor left of or above the primary one. A held key repeats only moves, resizes and zoom; toggles (R, T, A, F, H, S, P …) act once per press.

### Mouse

<!-- generated:mouse -->
| Mouse | Action |
|---|---|
| `Wheel` | Zoom in (push the wheel away) or out (pull it toward you) around the cursor; a trackpad pinch on macOS too. |
| `Double Click` | Toggle fullscreen mode. |
| `Right Click` | Cut the bars beside the picture off the window; what is shown stays. |
| `Middle Click` | Cut the picture to the window’s shape: the bars go, and what is shown becomes the zoomed region. |
| `Drag` | Move the window. |
| `Border Drag` | Resize the window. |
| `Top-Left Corner` | Show the control strip (stream, record, audio, help). |
<!-- /generated:mouse -->

Where the platform cannot move or resize a window itself (border resize on macOS, X11 without a window manager), Sara follows the mouse.

### Fullscreen, and a wall of monitors

**F** makes the window fullscreen on the monitor that holds most of it. **Shift+F** spreads the camera over all the monitors together, as on a video wall: to have one camera large for a moment. The same keys, **F** or **Esc** return the window to its place.

The whole picture is shown, with the desktop faintly beside it where the wall has another shape: a 16:9 camera fills a wall of 2x2 or 3x3 monitors of 16:9, and the middle four of 4x2. Zoomed in, the picture around the region fills the rest of the wall too. The wall is the rectangle around all the monitors; what lies between monitors of different sizes is not seen.

This needs an X11 window and a window manager that knows `_NET_WM_FULLSCREEN_MONITORS` (Cinnamon, GNOME, KDE and Xfce do; under GNOME's Wayland session it works as well). Elsewhere, on Windows and macOS too, the window is fullscreen on one monitor and says so.

### Zoom

Pushing the wheel away zooms in and pulling it toward you zooms out, 10 % per notch, around the cursor (high-resolution wheels and touchpads by the fraction of a notch they report); **I**/**O** (or **+**/**−**) zoom around the centre. On macOS, "natural scrolling" is taken into account so the hand's movement means the same, and a trackpad pinch zooms by exactly what the fingers do. `SARA_WHEEL_INVERT = 1` in `[env]` reverses the wheel. The zoomed region is a crop of the decoded frame, rendered at full window resolution, and it is remembered per camera (see [settings](#window-places)). **Esc** resets it.

The zoom is a *region* of the picture, not a magnification. Resizing the window keeps the region and shows it at the new size; where the window is wider or taller than the region, the picture around the region fills the extra space instead of black bars (the region itself is always shown whole; black appears only where the frame runs out). Narrowing the window back shows exactly the region again, so a window can be moved, enlarged to full screen and shrunk again without touching the zoom. **Ctrl-drag** and **Shift+Arrow** move the region inside the window; the wheel, **I**/**O** and these act on what is shown, so after a resize the surroundings that came into view become part of the region. Middle-click makes what is shown the region, cut to the window's shape where there are bars; **Home** and **Esc** show the whole picture again.

### Fit, fill, stretch

Where the picture has not the window's shape, **Z** goes round three ways, in a window, fullscreen (**F**) and over all the monitors (**Shift+F**) alike:

| | The picture | Its proportions |
|---|---|---|
| **fit** (the default) | whole, with the desktop faintly beside it | kept |
| **fill** | cut until nothing is left beside it; **Ctrl-drag** and **Shift+Arrow** move the cut | kept |
| **stretch** | whole, pulled to the window's shape | not kept |

A 16:9 camera on a 21:9 monitor loses a quarter of its height with *fill*, a time stamp in a corner perhaps too, and becomes a third wider with *stretch*. The way is remembered per camera, as its window's place is (a saved layout keeps place and zoom). To take the bars away for once: middle-click cuts the picture to the window, right-click cuts the window to the picture.

Recording and streaming always use the full frame, never the zoomed view.

### Audio

**A** (or `-a` at start) plays the camera's audio through PortAudio. Sara opens the device at the camera's sample rate and channel count and falls back when the device refuses: first to 48 kHz with resampling (most devices refuse the 8 kHz of G.711), then to stereo with the camera's mono doubled (WASAPI shared mode, some HDMI outputs), then to the default device. On Linux, PipeWire/Pulse devices are preferred; `SARA_AUDIO_DEVICE_INDEX` forces a device (`-l TRACE` lists them at start). Playback is best-effort live audio: it is not lip-synced to the display, but recordings and streams are.

What cameras send is decoded by the FFmpeg inside PyAV: G.711 µ-law and A-law, G.722, G.726 (16 to 40 kbit/s), AAC-LC at any rate and channel count (also as MP4A-LATM), Opus, MP2/MP3 and L16 PCM were checked over RTP; G.723.1, G.729, AMR-NB/WB, iLBC and Speex decoders are in the build too. G.722.1 has no decoder in FFmpeg: a camera set to it (or to a codec name FFmpeg does not know, as a Hikvision's *PCM*) is shown and recorded without sound, and the log says so; G.711 or AAC in the camera's own settings has it. The log says what a camera sends (`[VideoWorker] audio: pcm_alaw 8000 Hz mono`) and `sara status` shows it next to the video size. Recordings and streams carry the audio re-encoded to AAC at the camera's rate (`--ffmpeg "-ar 48000"` resamples it, `-ac 2` makes it stereo, `-an` drops it); a stream of audio packets the decoder keeps rejecting is dropped for that connection with a warning, the picture is not affected.

### Snapshots

**S** saves the current frame as `<camera>_YYYYMMDD_HHMMSS.png` in the snapshots folder (`~/Pictures/Sara`; `--snapshot-dir` / `--output-dir` change it). The PNG is encoded off the GUI thread; the full frame is saved regardless of zoom.

## Arranging windows

### Layouts

Every window remembers its own place. A window that has none yet (a camera started for the first time) opens in a grid: `sara start` numbers such windows (`--tile I/N`) and each takes its cell on the primary screen, as large as the count allows up to a third of the screen's height, one grid step (`-g`, 20 px) away from its neighbours and from the screen's edges; from then on it stays where you put it. A layout remembers the whole wall: which cameras are open, where each window sits, how big it is and which part of the picture it shows. Keep as many as you like (`work`, `away`, `one-monitor`, …).

```
sara layout save NAME        write the open cameras' windows to NAME.json in the layouts folder (sara paths)
sara layout list             saved layouts and their cameras
sara start --layout NAME     open exactly the cameras of that layout, where they were saved
sara layout apply NAME       move the open windows to that layout's places now (no restart)
sara run ID --layout NAME    one camera at its place in that layout
sara layout export NAME FORMAT   window rules that place the layout on a Wayland desktop
                                 (FORMAT: sway, kwin, hyprland = Lua config 0.55+, hyprlang = 0.53-0.54)
```

- Arrange the windows, then `sara layout save work`. The cameras can stay open: `save` takes each window's place and zoom as they are now. With no camera open, the enabled cameras' last positions are used.
- `sara start --layout away` opens the cameras listed in the layout (`enabled` does not apply) and gives each its saved `--geometry` / `--zoom`. From then on the windows remember their places as usual, so a plain `sara start` afterwards brings the `away` arrangement back; `sara start --layout work` switches again.
- The file is plain JSON, camera id → `"geometry": "x,y,w,h"` and `"zoom": "rx,ry,rw,rh"` (fractions of the picture; `0,0,1,1` is the whole picture). Edit it by hand if you like: an entry that is not `x,y,w,h` with a positive size, or a zoom that is not inside the picture, is ignored with a warning.
- `--geometry x,y,w,h` and `--zoom rx,ry,rw,rh` also work directly on `python -m sara.camera`.

### Placing windows from the command line: sara screens and sara place

What you do with the mouse and the keys, a script or an AI agent at this computer can do with two commands, and is told where each window ended up. `sara screens` lists the monitors, numbered from the left (the left one is 1, whichever is the primary one), with the part of each that windows can use (without panels, the Dock, the menu bar, the task bar) and the camera windows on it. `sara place` without options says where each window is; with them it moves the windows and answers with where each one really is afterwards, read from the window once the window manager has moved it, and which windows overlap.

```
$ sara screens
1  HDMI-1  1920x1080 at 0,0  usable 0,0,1920,1080  cameras: kitchen, hall, garden
2  DP-1  2560x1440 at 1920,0  primary  usable 1920,0,2560,1400  cameras: garage, office, entrance
$ sara place kitchen hall garden garage office entrance --screen 1 --grid 3x2
$ sara place kitchen hall garden garage --screen 2 --grid 3x3 --span 2x2 --gap 8
$ sara place garage --zoom 0.5,0.4,0.5,0.6 --front
$ sara place kitchen --geometry 100,100,960,540
$ sara place kitchen --fullscreen on --screen 2
```

- `--grid CxR` lays C columns and R rows on a screen's usable part (`--screen N`, else the primary screen), and the cameras take the cells in the order named, left to right and down, from `--cell N`. `--span CxR` gives the first camera a block of cells, and the others take the free cells after it. `--screen N` without `--grid` chooses the grid for the number of cameras. Each window keeps the shape of what it shows, as large as fits its cell (`--fill`: the whole cell); `--gap PX` keeps pixels free between them.
- `--geometry x,y,w,h` puts one window exactly there, `--zoom rx,ry,rw,rh` sets the region it shows (as `sara look --zoom` takes it), `--fullscreen on|off` and `--front` do what F and a click would, and `--dry` says where the windows would go without moving them.
- The window manager has the last word: where it gives a window another place than asked, the reply says both. `--json` gives one JSON object a camera; [docs/agents.md](agents.md#sara-place) has every option and field. Neither command is offered over HTTP or MCP: windows are arranged at the computer that shows them, from any shell of your user there (also over ssh; only opening a window needs the display).
- Before rearranging, `sara layout save NAME` keeps the arrangement you have; `sara layout apply NAME` brings it back.

### Wayland

A Wayland compositor does not let a window place itself, so on a Wayland session Sara runs under XWayland by default, also where the desktop exports `QT_QPA_PLATFORM=wayland` for every application. On most desktops nothing needs setting up:

| desktop | what to know |
|---|---|
| **GNOME, KDE Plasma, Xfce** (labwc) | windows open and move exactly as on X11. (Xfce's Wayland session needs the `labwc` package) |
| **Cinnamon** (experimental Wayland session) | the same, with Xwayland 24.1.11 or later: with Ubuntu 26.04's 24.1.10 the session ends in a black screen ([troubleshooting](troubleshooting.md#display)) |
| **sway, Hyprland** | they ignore the place a window asks for, so Sara puts its windows there through the compositor's own IPC: floating, borderless, at their remembered place or the layout's, moved by the arrow keys as elsewhere. No rules are needed. On Hyprland a window joins the workspace shown on the monitor it is placed on |

All of them were checked in real logins with two monitors.

- **Native Wayland windows**: `QT_QPA_PLATFORM = wayland` in `[env]` (`SARA_QT_PLATFORM=wayland` with `python -m sara.camera`). On GNOME and KDE the compositor then decides the place, Sara remembers only the size, and the arrow keys cannot move the window; on sway and Hyprland nothing changes.
- **Window rules** place windows where Sara cannot: `sara layout export NAME kwin` writes a `.kwinrule` file for native windows on KDE (System Settings › Window Management › Window Rules › Import). With `SARA_WM_IPC = 0` in `[env]` Sara leaves sway and Hyprland alone, and they tile its windows unless rules from `sara layout export NAME sway`, `hyprlang` (Hyprland 0.53 and 0.54) or `hyprland` (0.55 and later, Lua) float and place them. Hyprland's `move` counts from the monitor's corner: with several monitors subtract the monitor's position. The rules match the window's title, `Sara - NAME`.

## The camera itself

### Moving the camera: sara ptz and key C

A camera with a motor or a motorised lens is moved over ONVIF, by a command or from its window.

```
sara ptz yard                 what the camera says it can do, where it stands, the presets it keeps
sara ptz yard left 1          turn it for a second (left, right, up, down; half a second where no time is given)
sara ptz yard in              zoom with its lens (in, out); zoom 0.4 goes to a place, 0 = wide, 1 = near
sara ptz yard near            its focus (near, far)
sara ptz yard save gate       the place it stands at becomes the preset "gate"
sara ptz yard preset gate     back to it, from anywhere (a camera that lists its presets by number takes a number: save 48)
sara ptz yard home | stop
```

`--speed 0.1` to `1` is a part of the camera's fastest (0.5 without it); `--json` gives the answer to a program. The camera need not run in Sara for the command.

**In the window**, **C** gives the keys to the camera, and a blue frame with the letters PTZ says so as long as it lasts: the arrows turn it while they are down, **I** and **O** and the wheel zoom with its lens, **PgUp** and **PgDn** move the focus, **Home** sends it home and **1** to **9** to its presets. **C** or **Esc** ends it. Ctrl, Alt and Shift with an arrow and all other keys do what they always do. The camera stops when the key is let go, when the window loses the keyboard and when it closes.

- **The login.** Sara takes the one in the camera's `url`. Many cameras let only an administrator move them, and that is a good arrangement: keep the view-only user in `url` and write the other one on a line of its own in the camera's section, `onvif = onvif://USER:PASSWORD@HOST[:PORT][/PROFILE]`. It is used for what goes over ONVIF (moving the camera, [`--camera-events`](#what-the-camera-itself-detects---camera-events)) and never for the picture. The port is found when it is left out (naming it saves a second). `PROFILE` is the number of the ONVIF profile, from 0; without it Sara takes the one whose stream is most like the camera's `url`, so each lens of a camera with two has its own.
- **ONVIF has to be on in the camera.** A Hikvision has it switched off and wants a user of its own for it (Network > Advanced > Integration Protocol).
- **What a camera says is not always so.** Some boards answer that they turn and zoom and list 127 presets with no motor in the housing, and a camera with a zoom lens says yes to `left`. Where the camera tells its position, `sara ptz` compares it and says when nothing moved; where it tells none, the picture shows it (`sara look yard`).
- **A camera that moved shows something else.** `--motion-area`, a zoomed region and a program that knows the picture go with the place it stood at, and its turning counts as motion. Save that place as a preset first and send the camera back to it.
- The commands for programs over the network (`sara serve`) and the MCP tools do not move cameras.

### Speaking through a camera: sara speak

```
sara speak yard               whether the camera has a way to its loudspeaker; nothing is heard
sara speak yard hello.wav     the sound of a file through it: WAV, MP3, a video, whatever FFmpeg reads, at most a minute
```

The command returns when the sound has been played (`--json` gives the answer to a program); the camera need not run in Sara, and its picture runs on. For words, let a speech program write the file: `espeak-ng -w hello.wav "Please close the door"`, or [Piper](https://github.com/OHF-Voice/piper1-gpl) for a voice that sounds like a person's.

- **The camera needs ONVIF's audio back channel** (part of ONVIF's Profile T). Many cameras with a loudspeaker do not have it: they speak in their maker's app alone, and Sara cannot reach them. `sara speak ID` tells which kind yours is.
- **A way is not yet a loudspeaker.** A camera with a socket for one (`audio out`, line level) says yes with nothing plugged in, and takes the sound without a word.
- **How loud** it is, is a setting of the camera (its web page: audio, output volume).
- **The login** is the one in `url`, or that of the camera's [`onvif` line](#moving-the-camera-sara-ptz-and-key-c) where the user in `url` may not speak.
- The commands for programs over the network (`sara serve`) and the MCP tools do not speak.

### A camera's microphone: sara listen

```
sara listen yard | aplay -r 16000 -f S16_LE         hear it (Linux)
sara listen yard | my-program                       plain samples on its standard input: 16-bit, mono, 16000 a second
```

The sound alone, for a program: speech recognition, a detector of alarms or breaking glass. It is a connection of its own to the camera, without the picture; the camera need not run in Sara, and Sara keeps none of it. (A camera that sends no sound without its picture is asked for both, about 12 seconds later; the picture is thrown away.) It goes on until the camera ends it or the program does; with `--json` the first line, and the reason of the end, stand on standard error.

- **The microphone** is switched on in the camera's own settings: many come with it off. The command says so when the camera sends no sound; some send plain silence instead (every sample zero).
- **The law comes first.** In many countries recording or listening to people is forbidden where a picture is allowed: in France, for one, a security camera in a place open to the public may not record sound. Know what holds where the camera hangs. For a recording without sound, give the camera [`-an`](ffmpeg-options.md#audio-encoder).
- The commands for programs over the network (`sara serve`) and the MCP tools do not listen.

## Looking back

Every running camera keeps the video it was sent last in memory, as it came, writes down what happens while it happens, and, when it records, has its files on disk. Four commands read that: `sara events` says when something happened, `sara look` shows a moment as a still, `sara clip` writes a stretch to a video file, `sara samples` gives the raw numbers. None of them opens a second connection to a running camera, starts one or changes one. A moment is named the same way everywhere (`-10s`, `-2m`, `-3d`, `14:03:20`, `"2026-12-12 02:13:20"`), by this computer's clock, and so is a region of the picture (`rx,ry,rw,rh`, fractions from the top left).

Two options in a camera's `opts` decide how far back they reach: **`--recent 10m`** keeps that much video in memory (without it, only what came since the last key picture), and **`--events`** writes the events to disk (without it, the last hour is in memory). A key picture, or keyframe, is one that a camera sends whole, every 1 to 4 seconds on most; the pictures between hold only what changed.

```
$ sara cameras
gate   running  1920x1080 h264 10 fps + pcm_mulaw  memory 02:03:20.4 to 02:13:20.4 (0:10:00, 23 MB)  recordings 2026-11-28 00:00 to 2026-12-12 02:13 (687 files, 412.3 GB)  events on disk since 2026-12-01 00:00
       Drive gate, seen from the house: who comes in
yard   running  2560x1440 hevc 15 fps  memory 02:13:18.1 to 02:13:20.3 (0:00:02, 1 MB)
porch  not running
```

### Stills: sara look

```
sara look                               a still of every running camera, as it is now
sara look gate yard                     of these cameras
sara look --together                    every running camera in one JPEG, each with its id
sara look porch                         a camera that does not run: Sara connects to it for this one still
sara look gate --at -10s                as it was ten seconds ago (-2m, -3d, 14:03:20, "2026-12-12 02:13:20")
sara look gate --from -30s --tiles 6    one JPEG with six stills from then to now, each with its time
sara look gate --from 02:13:10 --to 02:13:40 --tiles 9
sara look gate --at "2026-12-11 23:40"  from the recordings, where memory does not reach back that far
sara look gate --from -8h --tiles 12    the night in twelve stills, across the recordings' files
sara look gate --zoom 0.5,0.4,0.2,0.2   that region of the picture, in the camera's own pixels
sara look gate --width 640              a smaller JPEG (default 1280; never larger than the camera's pixels)
sara look gate -o gate.jpg              into this file; --dir DIR for a folder; --json for a program
```

```
$ sara look gate yard
gate  02:13:20.4  1280x720  52 kB  /run/user/1000/sara/look/gate-20261212-021320-417.jpg
yard  02:13:20.3  1280x720  61 kB  /run/user/1000/sara/look/yard-20261212-021320-417.jpg
```

- **How far back**: what `--recent` keeps, then the recordings, however old. What the memory costs is the size of the camera's stream: a 1080p camera at 10 pictures a second takes a few MB for five minutes, a 2160p one at 8 Mbit/s 60 MB a minute. `SARA_RECENT_MB` (512) limits one camera. `sara status` shows what a camera holds (`last 0:10:00 in memory (23 MB)`). A moment that neither holds is answered with what they hold, and with the call for the nearest one.
- **From the recordings**: read by the command itself, so it works while the camera does not run too; nothing there is written, moved or removed. A sheet may cross files, and leaves out moments at which nothing was recorded, with a note. A picture's moment is right to within one picture; in a file of an older Sara, to about a second, and the reply says so. Where `--ffmpeg` chose a container other than fragmented MP4 or MPEG-TS, the file being written is read when it is finished.
- **What it costs**: nothing is decoded until a still is asked for, and then on a thread beside the camera's, so window and recording go on. A still takes a small part of a second, the longer the larger the picture. For a camera that is there for stills alone, `sara start ID --headless --recent 10m` keeps the packets and decodes nothing.
- **A sheet** spreads its stills evenly from `--from` to `--to` (now, when it is not given), row by row, each with the time of its picture in its lower left corner; `--tiles` is their count, 6 unless given, 36 at most. Stills that are at least two key picture intervals apart are key pictures, one decoded picture each: a sheet over ten minutes costs what one over ten seconds costs, and each still's time says which picture it is. Moments at which the camera showed the same picture make one still.
- **`--zoom rx,ry,rw,rh`** is a region as fractions of the picture, as for a window (`0.5,0.4,0.2,0.2`: a fifth of the width and of the height, from the middle rightwards). It is cut out of the decoded picture before anything is made smaller, so a region of a 2160p camera is a still of up to its own pixels where the whole picture at that width would show a tenth of them. This is the way to read a number plate or look into a nest box: ask for the region, not for a larger picture.
- **A camera that does not run**: Sara connects to it for a still of now, reads to its next key picture (mostly within two or three seconds) and disconnects; the still says `! ID is not running: connected for this still`. No camera is started. `sara look` without ids asks the running cameras alone, and over `sara serve` such a camera answers `not_running`.
- **The files** go to a folder of the session that only you can read (`$XDG_RUNTIME_DIR/sara/look` on Linux, which is memory; the temporary folder elsewhere), and stills older than an hour are removed from it at the next `sara look`. Files named with `-o` or `--dir` are yours to keep.
- **`--json`** prints one line per camera, which says what the still shows: the moment of each picture on it, where it came from (`source`), the region of the camera's picture, how old the newest picture was, what it cost; a camera that gave none says why, with what its memory and its recordings hold. The fields are in [docs/agents.md](agents.md#sara-look). The exit code is 1 when a camera gave none.
- **The newest picture is old** (`! its newest picture is 41 s old: the camera is not sending`): the camera's stream has stopped or is reconnecting; the still is the last picture that came.
- An AV1 camera on an FFmpeg build that decodes AV1 only through a GPU (the custom build's, [docs/custom-ffmpeg.md](custom-ffmpeg.md)) has no stills yet, and neither has a capture device that sends uncompressed pictures; the reply says so.

### Clips: sara clip

`sara clip` writes a stretch of what a camera's memory or its recordings hold to a video file: the minute in which something happened, for a person, a script or an AI agent.

```
sara clip gate --from -5m               the last five minutes as the camera sent them (--as copy)
sara clip gate --from 02:13:10 --to 02:15:00
sara clip gate --from -5m --as keys     its key pictures alone, each shown until the next, 640 wide
sara clip gate --from -5m --as keys --speed 10   the same in a tenth of the time
sara clip gate --from -5m --as video    every picture decoded, at most 10 a second kept, 640 wide
sara clip gate --from -1m --as video --fps 25 --width 1280
sara clip gate --from -5m -o gate.mp4   into this file (.mp4, .mkv, .mov); --dir DIR for a folder; --json for a program
```

```
$ sara clip gate --from -5m --as keys
gate  keys  02:08:20.2 to 02:13:21.2  301.1 s  152 pictures  640x360 h264  2.0 MB  0.2 s to make  /home/me/.cache/sara/clips/gate-20261212-021320-417-keys.mp4
      ! video only: a clip of memory has no sound
```

- **`--as copy`** (the default): the camera's packets as they came, from the key picture before `--from` on. Nothing is decoded or encoded: as sharp as the camera, as large as its stream, made in a fraction of a second.
- **`--as keys`**: the key pictures alone, each shown until the next, `--width` wide (640 unless given), as H.264: the cheapest way to see a stretch, about 2 MB for five minutes. `--speed N` plays it N times as fast.
- **`--as video`**: every picture decoded, at most `--fps` of them a second kept (10 unless given): full motion in a small file, for the cost of a decoder and an encoder. Five minutes of a 1080p camera take a few seconds to make, of a 2160p one half a minute. `--speed` works here too.
- **A clip's times** are the camera's own, as in a recording of the same packets: a camera whose clock steps makes no holes, packets that came in bursts are not bunched. Its first picture is at 0; `from` and `to` in the reply say when that picture and the last came, by this computer's clock, the moments `sara look` and `sara events` speak of.
- **A clip is one connection, or one recording's file**: a stretch over a reconnect ends where the connection ended, and one from the recordings where the file ends (often 30 minutes, `--record-interval`), and says so (`! the recording's file ends at 02:30:00.0: the clip ends there`); `hint` in `--json` is the call that goes on with the next file or memory. A clip is 15 minutes at most.
- **Sound**: a copy of a recording carries the recording's sound; keys, video and any clip of memory are video alone.
- **One clip at a time per camera.** A second one asked for meanwhile is refused at once with what runs. The camera's window and recording go on.
- **The files** go to `~/.cache/sara/clips` (`$XDG_CACHE_HOME`; `~/Library/Caches/sara/clips` on a Mac, `%LOCALAPPDATA%\sara\cache\clips` on Windows). At every `sara clip` that writes there, clips older than a day are removed, then the oldest while the others take more than 2 GB, and none is written while the disk has less than 1 GB free. Files named with `-o` or `--dir` are yours to keep.
- **`--json`** prints one line; its fields are in [docs/agents.md](agents.md#sara-clip). The exit code is 1 without a clip.

### What happened: sara events and sara samples

A running camera writes down motion, sound and a lost connection as they happen, from what it is sent anyway. This is the first thing to ask of a stretch of time ("did anything move at the gate between 2 and 3?"), and what wakes a program that waits for something; `sara look` then shows what it was.

```
sara events                             what happened at every camera in the last hour
sara events gate --from 02:00 --to 03:00
sara events --kind motion,lost          only these kinds (sound is the third; back comes with lost)
sara events --follow                    every new record as it is written (Ctrl-C ends it)
sara events gate --wait 600             the first new record, then exit 0; exit 1 after ten minutes without one
sara events --count --from -24h         how many of each kind, a line a camera: the first question for many cameras or a long stretch
sara samples gate --from -5m            one line a second
sara events --json                      one JSON object a line, for a program (as does sara samples --json)
```

```
$ sara events --from 02:00
gate   02:13:20.0  motion 6.0 s, found by both, sizes up to 10.7 times the usual 263 bytes, region 0.0625,0.6667,0.25,0.1111
yard   02:20:02.1  sound 1.9 s, up to -27.1 dBFS (usual -52.4)
porch  02:41:07.9  lost: no picture for 10 s; reconnecting
porch  02:41:19.0  back after 11 s
```

- **`--count`** answers how many, not what: a line a camera. Ask it first when the question is about many cameras or many hours, then ask for the records of the camera that matters.
- **A search** gives the newest 50 records per camera (`--limit N`); the reply says how many there were and how to get the ones before.
- **An event has a begin and an end.** `--follow` and `--wait` print the begin as soon as it is written, so whoever waits is woken when it begins; a search prints an event once, by its end. An event ends five seconds after the last motion or sound, and one that goes on is cut after five minutes (`"more": true`).
- **`lost`** says why the connection went or the camera could not be reached, once for a loss; **`back`** says when the first packet came again and how long it was gone.
- **On disk or in memory**: with `--events` in the camera's `opts` the events go into day files in `events/NAME/` in Sara's data folder (`--events-dir DIR` names another), stay 30 days (`SARA_EVENTS_DAYS`, or the camera's [keep rule](#how-long-footage-stays-sara-keep)), and answer when the camera is not running too. Without it a running camera answers for its last hour. `--follow` and `--wait` need `--events`. `sara status` counts the last hour's events and says when they cannot be written (`NOT on disk: …`).
- **Samples** are the raw numbers, one line a second: the pictures that came, their bytes, the loudest sound, and the changed cells of a key picture. Whatever Sara's rule misses, a program can find in them by a rule of its own.

#### How motion is found

In two ways, and something that moved is one event whichever found it (`found_by`: `sizes`, `pictures` or `both`):

- **By sizes**: a picture between two key pictures is as large as what changed. A second whose pictures are more than twice the usual size of the last 90 seconds is active. This needs half a minute after the start to learn what is usual, sees small and short things, and does not say where. A camera set to a constant bit rate has flat sizes and shows nothing here.
- **By pictures**: each key picture is made small and compared with the one before, in 16x9 cells. This says **where**: the event's `region` is the rectangle around what changed, and `region_at` its moment, so `sara look ID --at REGION_AT --zoom REGION` shows the thing itself. A change of the whole picture is the light, not motion. A cell that shows a look it had within the last half hour stays silent, so blinking lights, a screen that alternates or a door that opens and shuts are found once and not again. It misses what comes and goes between two key pictures, what is smaller than a sixteenth of the picture's width, and what fills more than half of it.

**Sound** is active 12 dB above the room's own level and above -50 dBFS, twice within a second.

What the rule misses and what it finds too often depends on the scene, and no setting suits every camera. To change it at one camera:

- **Leave a place out**: a string of blinking lights, a screen, a flag. `--motion-ignore R` (what changes there is no motion) and `--motion-area R` (motion is looked for there only) take a region of the picture, may be given several times, and an ignored region wins over an area. Find the place in the events that are not motion (`sara events ID --json`, their `region`), see what a region holds with `sara look ID --zoom R`, put `--motion-ignore R` into the camera's `opts` and `sara restart ID`. The limit, in plain words: what moves only inside an ignored region makes no event. Motion found by sizes alone is not affected.
- **Try it on your own video first**: `tools/picture_replay.py FILE --ignore R` prints the events a recording would have made, and `tools/motion_replay.py` does the same with the samples cameras wrote, for the rule by sizes; both take other constants too (`--help`).
- **Change the constants** for all cameras with the `SARA_MOTION_…` [environment variables](#environment-variables).

A camera that sends key pictures only (MJPEG) has no motion by sizes, and one whose codec this build decodes only on a GPU (AV1) none by pictures. Comparing the key pictures takes about 1 % of a core for a 1080p camera, and nothing of the camera waits for it. The exact rule, and every field of a record: [docs/agents.md](agents.md#sara-events).

#### What the camera itself detects: --camera-events

Many cameras tell people, vehicles and animals apart by themselves. With `--camera-events` in a camera's `opts`, Sara asks the camera over ONVIF what it detects and writes each appearance down as a note by `camera`, beside its own events:

```
$ sara events yard --from 07:00
yard   07:12:03.4  motion 41.0 s, found by both, sizes up to 9.2 times the usual 310 bytes, region 0.1250,0.4444,0.3125,0.4444
yard   07:12:05.1  person by camera
$ sara events yard --kind person --wait          # wakes when the camera sees the next one
```

- **The kinds**: `person`, `vehicle`, `animal`, `face`, `package`, `visitor` (a doorbell), and where such a rule is set up in the camera `line` (one was crossed), `zone` (something is inside) and `tamper`. `data` holds the camera's own word for it (`topic`) and its rule's name.
- **One note for one appearance**, at the moment the camera said it. None while the thing stays, none when it goes, and none when it is back within 30 seconds.
- **It is the camera's judgement**, as good as the camera is: Sara writes it down and does not check it. The camera's own motion is left out, for Sara has [its own](#what-happened-sara-events-and-sara-samples).
- It implies `--events` (a note lives in the event files) and costs next to nothing: one question that the camera answers when something changed. The login is the one in `url`, or the camera's `onvif` line.
- **When nothing can be heard** (ONVIF switched off, a login that may not, a camera that detects none of these), a line under the camera in `sara status` says why. A camera with two lenses may not say which of them saw it (the one tried names one source for both): give the option to one of its two sections.

### How long footage stays: sara keep

Without a rule Sara keeps every recording for ever and a camera's event files 30 days (`SARA_EVENTS_DAYS`). `sara keep` sets, per camera, how long they stay, and Sara removes what is older by itself; no cron job or scheduled task is needed.

```
$ sara keep
gate   no rule (recordings stay, event files 30 days)  recordings 2026-06-15 00:00 to 2026-12-12 00:00 (180 files, 318.5 GB)
$ sara keep gate --days 90
gate   a rule of 90 days: would delete recordings 2026-06-15 00:00 to 2026-09-13 00:00 (90 files, 159.3 GB). Nothing is set or deleted yet; to do it: sara keep gate --days 90 --yes
$ sara keep gate --days 90 --yes
gate   keeps 90 days (set now): deleted recordings 2026-06-15 00:00 to 2026-09-13 00:00 (90 files, 159.3 GB)  recordings 2026-09-13 00:00 to 2026-12-12 00:00 (90 files, 159.3 GB)
```

- **A rule** is `--days N` (1 to 3650; three months is 90, a year 365), `--gb N` (1 to 100000: the recordings past that size go, oldest first), or both (whatever is past either goes). `--days` counts for the recordings and the event files (`events/NAME/`), `--gb` for the recordings alone. Without camera ids the rule is set for every camera in `cameras.ini`. `sara keep` alone shows each camera's rule and what its recordings and event files hold (from, to, how many, how large); `--json` gives the same as one JSON object a camera.
- **Confirm first**: a rule that would delete something now deletes nothing and sets nothing: it says what would go (files, bytes, oldest and newest), and the same call with `--yes` sets it and deletes that. A rule that deletes nothing now is set at once. `--dry` only says what a rule would delete. `--none` takes a camera's rule away (recordings stay again, event files 30 days).
- **Where rules live**: in `keep.json` in Sara's settings folder (`~/.config/sara`, `%APPDATA%\sara`), under the full path of the `cameras.ini` they were set for, so another `cameras.ini` (a test, a second installation) has rules of its own. Every file removed is one line in the camera's log and in `keep.log` beside it: when, which file, why.
- **When it is enforced**: by the running camera when it closes a recording file and every hour; by [`sara serve`](#over-the-network-sara-serve), every hour, for cameras that are not running; and by `sara keep ... --yes`. Never by a command that reads (`sara keep`, `sara cameras`, `sara status`). When nothing of Sara runs, nothing is removed; the next start catches up.
- **What is never touched**: snapshots, clips and stills (`-o`, the snapshots folder), and anything in the camera's folders that the recorder did not name (`YYYYMMDD_HHMM_HHMM.mp4` and the other extensions, `..._recovered.mp4`) or that is not a day file of its events (`YYYY-MM-DD.events.jsonl`, `.samples.jsonl`). Only files directly in the camera's folder: never a sub-folder, never through a link (a camera folder that is itself a link to another disk is fine), never a folder. Never the file being written (`NAME_output.mp4`) and never a file written to in the last hour. Never a file dated ahead of the computer's clock.
- **Refused**: a camera whose recording or events folder is the same as another camera's, or inside it (two cameras with the same `name`, or one's `--recording-dir` within another's folder): Sara cannot tell their files apart, so it deletes nothing for either and says which camera it shares with (`sara keep` shows `REFUSED: ...`); give each camera a folder of its own. Also refused: a folder that is not set, a disk's root, your home folder or anything above it, and Sara's own folder.
- **A clock that is wrong**: days are counted back from the camera's newest recording (or event file), or from now where that is earlier: a computer whose clock jumps a year ahead deletes nothing because of it, and one set back deletes nothing either. A running camera that sees its clock step by more than 10 minutes holds its deletions for a day.
- **Over HTTP** (`sara serve`) `keep` only reads, and `dry=1` says what a rule would delete; a rule is set on the computer itself, where you run `sara keep`.

## For programs and AI agents

Every command above that reads answers a person in short lines and a program, with `--json`, in one JSON object a line, with `ok` and `camera` in each, and a failure with an error code, a sentence and the call that would work. The exit code is 0 when all went well, 2 when the request itself is wrong, 1 when a camera gave nothing.

**To brief an agent, give it what `sara api` prints**: the core of the manual (about 150 lines), written for a model that has never seen Sara. It has every command's synopsis, the replies and errors and a way of working, and tells the agent to read a command's page before it first uses it (`sara api look`, the same as `sara look --help`). `sara api --all` prints everything as one document, which **[docs/agents.md](agents.md)** is; `--json` and `--openapi` give the same as a table and as an OpenAPI 3.1 document.

How the agent reaches the commands depends on where it runs:

| the agent is | it uses |
|---|---|
| on this computer, with a shell | the commands themselves |
| an app on this computer that speaks MCP | [`sara mcp`](#an-ai-app-on-this-computer-sara-mcp), which the app starts itself |
| on another machine | [`sara serve`](#over-the-network-sara-serve): HTTP and MCP behind a token; or `sara mcp` through ssh |

Moving a camera, speaking through it and arranging windows are for the command line alone.

### Notes from programs and agents: sara note

Sara's own events say that something moved or was loud; what it was is for whoever looks. `sara note` lets a program or an AI agent write down what it found, into the camera's event record, beside Sara's own records: a detector that reads number plates leaves each plate it read, an assistant that looked at last night's motion leaves "fox, going to the back yard". Afterwards one `sara events` gives all of it in one timeline, `sara events --kind plate` finds the plates, `sara events --kind note` every note, and `--follow`/`--wait` wake for a note as for an event (also for one about an earlier day, within a second). `sara look --at` and `sara clip` show a note's moment as they show an event's.

```
$ sara note gate --kind plate --by detector --at 07:59:12 --region 0.41,0.55,0.12,0.06 --text AB-123-CD
written: gate  07:59:12.0  plate by detector: AB-123-CD  region 0.41,0.55,0.12,0.06
$ sara events gate --from 07:59
gate   07:59:10.0  motion 4.0 s, found by both, sizes up to 11.8 times the usual 217 bytes, region 0.0625,0.6667,0.25,0.1111
gate   07:59:12.0  plate by detector: AB-123-CD  region 0.41,0.55,0.12,0.06
```

- **Where notes live**: in the camera's event files (`events/NAME/YYYY-MM-DD.events.jsonl`), one line each, in the file of the day the note is about. So only a camera that writes event files (`--events` or `--events-dir` in its `opts`) takes notes; any other answers `not_recorded` and says so. The camera need not be running. A note ages out with the events: days older than `SARA_EVENTS_DAYS` (30), or than the camera's [keep rule](#how-long-footage-stays-sara-keep) by days, are removed, notes and all; a note about a day older than that is refused. Notes are never changed or removed by Sara before that, and no command changes or removes one.
- **Sara does not interpret a note.** Its `kind` is its writer's word (lower-case letters, digits and `_`), never one of Sara's own (`motion`, `sound`, `lost`, `back`, or `note`), so a note is never taken for an event of Sara's; `by` says who wrote it, `text` (200 characters) and `data` (a JSON object) are stored and given back exactly, in any language. Nothing in a note is run, used as a file name or logged.
- **Bounds**: a note is at most 4000 bytes, its stretch at most a day, its moment one that has come; at most 10 notes a second per camera (counted across every program that writes them; one more is told `busy`), so a program that runs away cannot fill the disk faster than that. Every note is written whole: notes from several programs and the camera's own records go into the same file at the same time without a line being cut or mixed with another (the file is opened to append and locked while a line is written, on Linux, macOS and Windows).
- **Over HTTP** only where you started `sara serve --notes` ([below](#over-the-network-sara-serve)): that is your decision, since the token then lets its holder write. `SARA_NOTES_PER_S` (10) changes the rate for all cameras.

### Live video for a program: sara stream

`sara stream ID` writes a running camera's video to standard output as it comes, nothing decoded and nothing encoded, in a Matroska stream: for a program that watches every picture with a decoder of its own, such as an object detector. It opens Sara's stream where it opened the camera's address; the camera then has one connection, Sara's. (Sending a camera to YouTube is another thing: [Live streaming](streaming.md).)

```
sara stream gate | ffplay -                       watch it (any FFmpeg program reads it)
sara stream gate --from -30s > gate.mkv           what memory holds of the last 30 s, then live, into a file
sara stream gate --json 2>lines.txt | my-detector  its first and last line as JSON, on standard error
```

- **It begins** with the camera's newest key picture (at most a key picture interval back), or with the key picture before `--from` that memory holds (`--recent`), sends what memory holds from there as fast as it is read, and goes on live until the reader stops reading. Over HTTP it is `GET /v1/cameras/ID/stream` (`sara serve`).
- **Times**: a picture's timestamp is milliseconds from the stream's start, and the start is in the stream (the tag `START_T`, seconds since 1970, and the Matroska date) and in the first line: start + timestamp is the moment the picture's packet came to Sara, the moment `sara look --at` takes, to the millisecond. A hole in the camera's stream is a hole in the timestamps.
- **The camera never waits for a reader.** One that falls 10 s behind is dropped and told so (`fell_behind`).
- **Across a reconnect** the stream waits and goes on with the camera's next key picture when its video is the same; it ends (`changed`) when the video's codec or size changed, and when the camera is stopped (`stopped`): the last line says why, and the reader opens it again.
- **Cost**: next to nothing in the camera's process, and about a millisecond from a packet's arrival to the reader. Four streams per camera at once; one more is told `busy`. NVIDIA's `h264_cuvid` and `hevc_cuvid` decode it as they decode a camera.
- A program in Python reads it with PyAV: [docs/agents.md](agents.md#reading-a-stream) has one, and every field of the two lines. Give its pipe `bufsize=0`: a buffered pipe hands FFmpeg 32 kB at a time, which held a camera at 10 pictures a second 0.3 s back. Not on Windows yet; video alone.

### A detector beside Sara: examples/detector

Object detection, plate reading and any other model live outside Sara, as programs of their own that use its commands: they read a camera's pictures from `sara stream` and write what they found with `sara note`, and every other program and AI agent then finds it with `sara events`. A model keeps its own licence, libraries and GPU, changes as fast as it likes, and can crash or be restarted while Sara goes on recording; the camera keeps one connection, Sara's.

[examples/detector](../examples/detector/) is that shape in one file (Python, PyAV and numpy): it reads the stream as the manual says a reader must (the first and last line, every end and what to do after it, SIGINT and SIGTERM), finds "something changed here" with a stand-in for a model (the grey difference between pictures a few tenths of a second apart), and writes one note per thing, not per picture, with the moment and the region `sara look --at T --zoom REGION` shows it with. Its README says where a real model goes (one function), how an agent reads the notes, and what a real detector adds (a tracker, a rate, its own log).

```
venv/bin/python examples/detector/detector.py gate --dry      # print the notes it would write
sara events gate --kind change                               # the notes it wrote
```

### An AI app on this computer: sara mcp

`sara mcp` is an MCP server (Model Context Protocol) for an AI app on this computer: the app starts it as a process of its own whenever it needs it, and its model gets the reading commands as tools: `sara_cameras`, `sara_events`, `sara_samples`, `sara_look` (the JPEG itself, which the model sees) and `sara_manual`. Nothing listens and nothing keeps running, so it needs no token: only the app that started it can talk to it, with the rights of the user it runs as.

- With Claude Code: `claude mcp add sara -- /path/to/sara mcp`. An app whose settings are JSON takes the launcher's whole path as its `command` and `["mcp"]` as its `args` (on Windows `sara.bat`).
- From another machine that signs in to this one with an ssh key, the app's command is `ssh HOST /path/to/sara mcp`. A reply's `path` is then a file on Sara's computer; the picture itself comes with the reply.
- `sara mcp --notes` adds `sara_note`.

`sara serve` gives the same tools at `/mcp` for an app elsewhere (below); neither needs the other. [docs/agents.md](agents.md#sara-mcp-the-same-as-mcp-tools) has the tools, what each leaves out and why.

### Over the network: sara serve

`sara serve` answers the same commands over HTTP, for a program or an AI agent on another machine. It runs in the foreground until Ctrl-C and writes one line per request to standard error (time, client, request, status, milliseconds):

```
$ sara serve
sara serve: http://127.0.0.1:8600/v1  (the cameras of /home/me/.config/sara/cameras.ini)
  token: made now and kept in /home/me/.config/sara/serve-token (send it as "Authorization: Bearer TOKEN")
  give an agent the address, the token and the manual: http://127.0.0.1:8600/v1/manual
```

**Give an agent three things**: the address, the token (the one line of that file) and the manual's address. With these and curl it can work: the manual's part "Over HTTP" says how, and its examples are the server's real answers. Every request needs the token; one without it gets status 401. The token is made at the first start, in a file only you can read (`%APPDATA%\sara\serve-token` on Windows), and is never printed or logged; to change it, delete the file and start the server again.

- **This computer alone, unless you say otherwise.** By default the server listens on 127.0.0.1, which only programs on this computer reach. `--bind 0.0.0.0` (or one of the machine's addresses) lets every computer that reaches this one ask, and the token is what keeps them out; without `--cert FILE --key FILE` (a certificate and its key, PEM) the token, the pictures and the videos cross the network unencrypted, and the server says so when it starts. An SSH tunnel is the other way: `ssh -L 8600:127.0.0.1:8600 ME@SARA-MACHINE` on the agent's machine, and the agent uses `http://127.0.0.1:8600` there.
- **It only reads, unless you start it with `--notes`.** No request starts, stops or changes a camera; `-o` and `--dir` are refused over HTTP; a JPEG or MP4 is fetched by the name the server gave in its reply (`url`), nothing else on the disk can be asked for. No reply carries a camera's address, password or options. `sara serve --notes` also takes notes (`POST /v1/cameras/ID/note`, [above](#notes-from-programs-and-agents-sara-note)): whoever has the token can then add records to the event files of the cameras that write them, and nothing else; without it a note is refused with `forbidden` (status 403), and the reply tells the agent that you decide. The server says at its start which it does.
- **It is light and does not hold the cameras up**: it asks the camera processes as `sara look` does, and a clip that takes seconds holds only its own request. It answers 32 requests at a time (a held `wait` counts); one more is told `busy`.
- `--port PORT` (8600). It reads cameras.ini at every request: cameras added or started later are there.
- An app that speaks MCP uses `http://HOST:PORT/mcp`, with the header `Authorization: Bearer TOKEN`.

#### A chat app on a phone or the web

Such an app reaches Sara through its connector for a remote MCP server, and the calls come from the app maker's cloud, not from your phone. **Ask first whether you need it.** Your server then stands on the internet behind one token, and what the model is shown passes through that cloud. An agent that runs on your own network gets the same from `sara mcp` or `sara serve` with nothing opened, and that is what Sara's MCP is for in the first place: your cameras, your network, your agent. The connector is for the other cases: a camera that is meant to be seen, whose address and token you hand to someone, or no agent of your own. What it takes, as tried with Claude's phone app and a wall of real cameras:

- **The address is public HTTPS on the standard port**, `https://NAME/mcp`, with a certificate the public trusts. An address with another port (`https://NAME:8600/mcp`) was never called: the app said it could not reach it, and no request arrived.
- **A reverse proxy of yours in front of `sara serve`** does that: it holds the certificate and passes `/mcp` alone to `http://SARA-MACHINE:8600/mcp`, so nothing else of the server (videos, streams, notes) is reachable from outside. It leaves the `Authorization` header as it came, adds no `Origin`, waits more than 60 s for an answer and opens a new connection for each request (Sara answers and closes). The path between the proxy and Sara is plain HTTP: keep it inside your own network, or give `sara serve` its own `--cert` and `--key`.
- **In the connector: no sign-in, and one request header**, its name `authorization`, its value `Bearer TOKEN` (the word, a blank, the token). The app's check asks without the token, gets Sara's 401 and proposes a sign-in: Sara has none, the token is its key. While a sign-in is chosen the app does not take `authorization` as a header's name.
- **What the model gets, you may not see.** A still goes to the model as a picture; the app showed it to its user only when the model was asked to share it. The events of twelve cameras for one hour were 62 kB of text: ask for one camera or a shorter time.

Whoever has the address and the token sees what your cameras see. To end it, take the proxy's path away; to change the token, delete its file and start the server again, then remove the connector and add it with the new token.

## Reference

### Command-line options

`python -m sara.camera -i URL [options]`. Generated from the in-app help:

<!-- generated:args -->
| Option | Meaning |
|---|---|
| `-i, --input` | Video source: rtsp/rtmp/srt URL; a brand shortcut that finds the RTSP URL (onvif://, hik://, dahua://, xmeye://, reolink://, axis://, tapo://, unv:// followed by user:pw@host[:port][/CHANNEL][/STREAM]); a capture device ('0' = /dev/video0 or avfoundation 0, 'dshow://video=NAME' on Windows). |
| `-n, --name, --camera-name` | Camera name: the window title becomes 'Sara - NAME', recordings go to the folder NAME in the recordings folder and snapshots are named NAME_<time>.png. |
| `--opengl` | Render with OpenGL shaders (zero-copy NV12/YUV upload; recommended). Needs OpenGL 2.1: where the GPU's driver offers less, the window is drawn without it and the log says so. |
| `--accel` | Hardware decoding backend (cuda, qsv, vaapi, videotoolbox, d3d11va, dxva2, v4l2m2m, drm, v4l2request, rkmpp ...). |
| `--gpu` | GPU index for hardware decoding/encoding (e.g. 1; a list 0,1 picks one at random). Default: SARA_GPU_DEVICES, else 0. It counts NVIDIA cards for cuda and NVENC, DRM render nodes for vaapi (N is /dev/dri/renderD(128+N); without --gpu, the first node that is not an NVIDIA card) and, on Windows, the GPUs in the order sara doctor lists them for d3d11va and d3d12va (0 is the GPU of the main display, which decodes without --gpu) and the monitors for dxva2. An NVIDIA or Windows index that does not open falls back to 0. Quick Sync and AMF use their maker's GPU whatever it says. |
| `-f, --fps` | Target display frame rate. Default: 30. |
| `-b, --border` | Enable the colored window border. |
| `-g, --grid-size` | Grid size for window alignment in pixels. Default: 20. |
| `--geometry` | Initial window placement x,y,w,h; overrides the remembered one (sara start --layout uses it). |
| `--zoom` | Initial zoom region as ratios rx,ry,rw,rh of the picture (0,0,1,1 = whole picture). |
| `--tile` | Where a window without a remembered place opens: cell I of N in a grid on the primary screen (sara start gives it to such windows). |
| `-a, --audio, --enable-audio` | Enable audio playback automatically on startup. |
| `--headless, --no-gui` | Run in headless mode without showing the visual camera window. |
| `-r, --record, --auto-record` | Start recording automatically on startup. |
| `-e, --encoder` | Explicitly specify video encoder (e.g., h264_nvenc, hevc_nvenc, libx264). copy: no encoder, the camera's video is recorded and streamed as it comes, and with --headless it is not decoded either (docs/recording.md). |
| `--record-interval` | Recording segment length (e.g. 10m, 1h, 3600s). Default: 30m. |
| `--output-dir` | Base directory for snapshots and recordings. |
| `--snapshot-dir` | Directory for snapshots (overrides --output-dir for snapshots). |
| `--recording-dir` | Directory for recorded videos (overrides --output-dir for recordings). |
| `--recent` | Keep the camera's last TIME of video in memory (e.g. 90s, 5m, 1h), as it came: `sara look` makes stills of any moment in it, `sara clip` video files of any stretch. Without it the pictures since the last key picture are kept, enough for the still of now. SARA_RECENT_MB (512) limits the memory of one camera. |
| `--events` | Write what happens at the camera to disk: numbers for every second (picture bytes, sound level) and motion, sound and connection events by Sara's simple rule, in events/NAME/ (under --output-dir), for `sara events` and `sara samples`. Without it the last hour is kept in memory. SARA_EVENTS_DAYS (30) days are kept, or what the camera's `sara keep` rule by days says. |
| `--camera-events` | Note what the camera itself detects and tells over ONVIF (a person, a vehicle, an animal, a crossed line ...) among the camera's events, as `sara note` does, by `camera`; implies --events. The login is the one of its address, or of its `onvif` line in cameras.ini. |
| `--motion-area` | Motion by pictures is looked for in this region only: ratios rx,ry,rw,rh of the picture, as --zoom has them (0,0,1,1 = whole picture); may be given several times. The cells whose centre lies inside count. |
| `--motion-ignore` | What changes in this region (rx,ry,rw,rh, as --motion-area) is no motion by pictures (a string of blinking lights, a screen); may be given several times, and wins over --motion-area. The light is still judged on the whole picture; motion found by sizes alone is not affected. |
| `--events-dir` | Directory for the event files (implies --events; overrides --output-dir for them). |
| `--ffmpeg` | FFmpeg options as on an ffmpeg command line, e.g. "-rtsp_transport udp -b:v 4M -g 60 -movflags +faststart"; an -i may separate input from output options (docs/ffmpeg-options.md). |
| `-t, --target` | Live stream URL (e.g. YouTube, Twitch) or output path. |
| `-l, --log-level` | Logging level (NAME or NUMBER; e.g., DEBUG, INFO, 5, 10). Default: INFO. |
| `--camera` | Read URL, name and options of camera ID from cameras.ini (what the sara launcher passes). |
| `--config` | The cameras.ini that --camera reads. |
<!-- /generated:args -->

Notes:

- `--opengl` is the recommended renderer. Decoded NV12/YUV planes go straight to textures and the colour conversion runs in a shader; software-decoded streams are uploaded the same way. Without it, QPainter draws RGBA frames converted on the CPU, and `--accel` saves little or nothing then, since the conversion is most of the work (three windows on an AMD Vega 8 took 32, 27 and 14 % of a core with `--accel vaapi` alone, 32, 29 and 13 % with neither option, 22, 19 and 10 % with both). The shaders are written for OpenGL 3.3 and run from OpenGL 2.1 on: a Raspberry Pi 4 and 5 offer 3.1, a Raspberry Pi 3 and Intel graphics of 2010 offer 2.1, and Sara puts the shaders into the language each of them reads (in OpenGL 2.x without mipmaps: a picture shown much smaller than it is is a little less smooth there). A window normally has an alpha channel (what the picture does not cover is black at 80 %); where the desktop puts the screen together on the CPU (`WLR_RENDERER=pixman`: a Raspberry Pi 3) or the GPU stops at OpenGL 2.x, it has none, because blending it cost such a desktop a core for one full-screen camera. Where the GPU's driver stops below 2.1 or offers OpenGL ES only (some remote desktops and VMs), the window is drawn by QPainter all the same and the log says `--opengl needs OpenGL 2.1, and the GPU's driver here offers OpenGL 2.0`. `sara doctor` says it before a camera is started.
- `--accel` picks a dedicated decoder where one exists (`h264_cuvid`, `hevc_qsv`, …) or attaches the platform hwaccel (`vaapi`, `videotoolbox`, `d3d11va`, `dxva2`) to the standard decoder. If neither delivers frames, software decoding takes over and the log says so.
- `-f` caps the *display* rate; decoding always runs at the camera's rate so recordings and streams are complete.
- `-g` is the grid for snapping and keyboard moves. Windows snap when you release the mouse.

### Where Sara keeps your files

Apart from its code, in the places each system has for them; `sara paths` prints this installation's, `sara paths --json` gives them to a program.

| What | Linux | macOS | Windows |
|---|---|---|---|
| `cameras.ini`, `layouts/`, window places, `sara serve`'s token, `sara keep`'s rules | `~/.config/sara` | `~/.config/sara` | `%APPDATA%\sara` |
| `events/` (the cameras run in this folder) | `~/.local/share/sara` | `~/Library/Application Support/sara` | `%LOCALAPPDATA%\sara` |
| `logs/`, the pid record (`pids.json`) | `~/.local/state/sara` | as above | as above |
| recordings, a folder per camera | `~/Videos/Sara` | `~/Movies/Sara` | `Videos\Sara` |
| snapshots | `~/Pictures/Sara` | `~/Pictures/Sara` | `Pictures\Sara` |
| clips, what camera shortcuts resolved to | `~/.cache/sara` | `~/Library/Caches/sara` | `%LOCALAPPDATA%\sara\cache` |

On Linux the videos and pictures folders are the desktop's own, in your language (`xdg-user-dir VIDEOS`); on Windows the system's, wherever OneDrive or you moved them. `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME`, `XDG_VIDEOS_DIR` and `XDG_PICTURES_DIR` name other folders on Linux and macOS. `--recording-dir`, `--snapshot-dir`, `--events-dir` and `--output-dir` in a camera's `opts` choose its own; a relative path there is under the data folder, where the cameras run.

**Windows with OneDrive.** Where OneDrive's backup of folders has moved Pictures or Videos into OneDrive, what is put there is uploaded. Sara's recordings and snapshots then go to `Videos\Sara` and `Pictures\Sara` in your user folder on the PC instead (`C:\Users\you\Videos\Sara`), and `sara doctor` says so in a line. To have them in OneDrive all the same, name the folder: `--recording-dir`, `--snapshot-dir`.

#### Window places

Per camera (keyed by a hash of the `-i` URL): window geometry and the zoom region. They are written within 2 s of every move, resize or zoom change, and once more when the window closes, on Ctrl-C and on `sara stop`. A fullscreen or maximized window keeps its normal place on record, and a camera reconnect never changes the zoom. When a monitor is unplugged or drops out while asleep, the windows keep their places on record and go back once the monitor returns (unless you moved them meanwhile); a remembered place that is on no screen (its monitor is not connected, or the monitors were rearranged) opens on the nearest screen. A place is a place on its monitor: when that monitor's corner moves among the screens while Sara runs (a laptop's lid closed beside a second monitor, which then begins at 0,0; monitors arranged anew), the window stays where it is on that monitor and the numbers on record follow it, and a window whose monitor has gone waits where the system puts it until that monitor is back, also when its numbers now lie on another monitor. A layout (`sara layout save`) is a named snapshot of these values in `layouts/NAME.json`.

| OS | Location |
|---|---|
| Linux, macOS | `~/.config/sara/windows/<hash>.conf`, one file per camera window |
| Windows | `%APPDATA%\sara\windows\<hash>.conf` |

`sara serve`'s token is `serve-token` in the same folder (`~/.config/sara`, `%APPDATA%\sara`), readable by you alone; [`sara keep`](#how-long-footage-stays-sara-keep)'s rules are `keep.json` there, and the files it removed are listed in `keep.log`.

Resolved shortcut URLs (`onvif://`, `hik://`, `dahua://`, `xmeye://`, `reolink://`, `axis://`: [Camera brands](#camera-brands)) are cached for one day in `uri_cache.json` in Sara's cache folder (above), without the password. Only URLs built from the device's own answer are cached (`tapo://` and `unv://` need no cache), and a camera that gives no picture three times in a row is asked again. A password may contain `@` (`user:pa@ss@ip` works) or be percent-encoded.

Everything Sara and the launcher write (recordings, snapshots, logs, layouts, the pid file, the settings file) is created readable by you only (umask 077 on Linux and macOS): footage and logs are private on a shared machine. Files from older versions keep their permissions; `chmod -R go-rwx` on the folders `sara paths` lists tightens them. If another account or a service (Samba, a media server, backups) reads the recordings, set `SARA_UMASK = 022` in `[env]` (and in the shell that runs `./sara`). Keep `cameras.ini` at `chmod 600`; the launcher warns when others can read it.

### Environment variables

Set them under `[env]` in `cameras.ini`, for all cameras.

| Variable | Meaning |
|---|---|
| `SARA_TIMEOUT` | socket / read timeout in microseconds (default 5 s for camera input and 10 s for a stream target; `cameras.example.ini` sets 10 s). Also bounds how long shutdown can take while a camera answers but stalls in the RTSP handshake; a camera that is down is detected by a TCP probe first and stops at once. For a network stream target (`-t rtmp://…`, SRT, HLS) it is the write deadline: a connection that accepts nothing for that long ends the stream (connecting may take up to 30 s). |
| `SARA_GPU_DEVICES` | GPU index, or a comma list (`0,1`). With a list, `sara start` / `sara run` deal the cameras over the GPUs in file order, so a camera always lands on the same one (14 cameras on `0,1` → 7 + 7); `--gpu N` in a camera's `opts` pins it. A bare `python -m sara.camera` given a list picks one at random |
| `SARA_AUDIO_DEVICE_INDEX` | force a PortAudio output device |
| `SARA_AUDIO_STALL` | seconds without audio, on a connection that had it and while video keeps coming, after which Sara reconnects to get the sound back (default 30; only while the sound is played, recorded or streamed; `0` never reconnects for it). Some cameras stop sending the audio of a long connection |
| `SARA_TIMESTAMP_STEPS` | `keep` writes every step of a camera's timestamps into recordings and streams as it comes, as Sara did until November 2026. Without it, timestamps that step back while the stream goes on are not taken for a new connection, and a camera that has done so gets a gap in the file only where the arrival of its packets shows one ([Recording](recording.md#timestamps-and-av-sync)) |
| `SARA_STANDBY_IDLE_S` | seconds a camera on standby stays connected after its last use (default 60; [the launcher](#the-launcher-sara)) |
| `SARA_RECENT_MB` | megabytes one camera's memory of its last video may take at most (default 512), whatever `--recent` asks for ([sara look](#stills-sara-look)) |
| `SARA_NOTES_PER_S` | notes a camera takes a second at most, from every program that writes them together (default 10; one more is told `busy`) ([sara note](#notes-from-programs-and-agents-sara-note)) |
| `SARA_EVENTS_DAYS` | days a camera's event files stay (default 30), unless its `sara keep` rule says otherwise |
| `SARA_MOTION_RATIO`, `SARA_MOTION_FLOOR`, `SARA_MOTION_BASE_S`, `SARA_MOTION_BASE_Q` | motion by sizes: how many times the usual size a second must be (2) and how many bytes above it (300); how many seconds the usual size is learned from (90) and where in them it sits (0.9; 0.5: the median) |
| `SARA_MOTION_PICTURES`, `SARA_MOTION_CELL_LEVEL`, `SARA_MOTION_LOOKS` | motion by pictures: `0` switches it off; how much a cell must differ (6 levels of 255); how many looks a cell remembers (4; 0: none) |
| `SARA_SOUND_DB`, `SARA_QUIET_S`, `SARA_EVENT_MAX_S` | how far above the room's level a sound is (12 dB); how long after the last motion or sound an event ends (5 s); after how long one that goes on is cut (300 s) |
| `SARA_WHEEL_INVERT` | `1` reverses the wheel's zoom direction (default: pushing the wheel away zooms in) |
| `SARA_MIN_RECORD_INTERVAL` | the shortest `--record-interval` in seconds (default 60; the test suite lowers it) |
| `SARA_MAC_SELF` | `0`: on macOS 15 and later the cameras are started as processes the Terminal (or the ssh login) answers for, and lose the network for good when it quits; without it each answers for itself ([install guide](install.md#macos)) |
| `SARA_KEEP_AWAKE` | `0`: Sara does not ask the system to stay awake. Without it a computer does not go to sleep by itself while a camera records or streams; the lid and the menu's Sleep sleep it either way (see [Recording](recording.md#starting-and-stopping)) |
| `SARA_UMASK` | permissions for new files, octal (default `077`: this user only; `022` lets other accounts read recordings and logs) |
| `SARA_AV_LOG` | FFmpeg's own log threshold, raw: `panic fatal error warning info verbose debug trace quiet` (default: matched to `-l`, with known noise demoted; see Logs) |
| `SARA_WM_IPC` | `0`: on sway and Hyprland do not place the window through the compositor's IPC; the compositor then tiles it unless window rules place it |
| `QT_QPA_PLATFORM` | `offscreen` is set automatically for `--headless`; on a Wayland session Sara sets `xcb` (XWayland) itself, over any value the desktop exports; in `[env]`, `wayland` asks for a native window |
| `SARA_QT_PLATFORM` | the window's Qt platform on a Wayland session (`wayland` = native); the launcher sets it from `QT_QPA_PLATFORM` in `[env]`, set it yourself when running `python -m sara.camera` directly |

### Logs

`-l` sets the level: `CRITICAL ERROR WARNING INFO VERBOSE DEBUG TRACE` (or a number). `INFO` shows connections, decoder/encoder choices and saved files; `DEBUG` adds the FFmpeg negotiation; `TRACE` adds ONVIF SOAP bodies, XMeye DVRIP packets and audio device lists.

FFmpeg's own messages come through at the matching level: its FATAL at `CRITICAL`, ERROR at `ERROR`, WARNING at `WARNING`, INFO at `INFO` and `VERBOSE`, VERBOSE at `DEBUG`, DEBUG at `TRACE`. A few that FFmpeg writes for every live camera are demoted to `DEBUG` (the errors of joining a stream between two keyframes, `non-existing PPS` / `no frame!` and their H.265 equivalents; the private NAL units some cameras send; the AAC encoder's statistics and FLV's header warnings on close) and the one-line-per-NAL-unit output is dropped; the list, with the source of each, is `AV_NOISE` in `logsync.py`. `SARA_AV_LOG=verbose` (or `panic … trace`, `quiet`) sets FFmpeg's threshold directly and switches those rules off, for a bug report. Passwords and stream keys are masked in every log line, traceback and launcher output (`user:***@`, `password=***`, the last part of an `rtmp://` URL, SRT passphrase and streamid). `sara start` and `sara record` write each camera to `ID.log` in the logs folder ([where](#where-sara-keeps-your-files)).
