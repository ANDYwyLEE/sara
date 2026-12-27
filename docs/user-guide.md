# User guide

- [The camera list: cameras.ini](#the-camera-list-camerasini)
- [The launcher: sara](#the-launcher-sara)
- [Layouts](#layouts)
- [Command-line options](#command-line-options)
- [The window](#the-window)
- [Keyboard](#keyboard)
- [Mouse](#mouse)
- [Zoom](#zoom)
- [Audio](#audio)
- [Snapshots](#snapshots)
- [For programs and AI agents](#for-programs-and-ai-agents)
- [Stills: sara look](#stills-sara-look)
- [Clips: sara clip](#clips-sara-clip)
- [What happened: sara events and sara samples](#what-happened-sara-events-and-sara-samples)
- [How long footage stays: sara keep](#how-long-footage-stays-sara-keep)
- [Where Sara keeps your files](#where-sara-keeps-your-files)
- [Environment variables](#environment-variables)
- [Logs](#logs)

## The camera list: cameras.ini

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

## Finding cameras: sara find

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

- **Where it looks**: every address of this machine's networks, a network of up to 1022 addresses (a /22) each. A network of 254 addresses takes about four seconds and one of 1022 about nine, on Windows two more (Windows tells of a refused connection later than Linux and macOS do, and the search waits for it: a refusal is how it knows that an address is there and looks at its other RTSP ports); the first line says how long. A virtual machine program's networks are this machine's too (VMware's VMnet1 and VMnet8 on a Windows laptop: 1527 addresses, 14 s); naming the real one leaves them out. Most of that time is a pace the search keeps on purpose, 170 addresses a second: a machine that has not talked to an address yet asks the whole network who has it, and of a thousand such questions at once not all reach the cameras on Wi-Fi (a machine new to the network listed five of seven devices that way, and all seven at this pace). Another network, a part of a larger one or single addresses are named: `sara find 192.168.2.0/24 10.0.0.15`. A range must be a private one; a single address can be anywhere.
- **What counts as a camera**: a device that answers the ONVIF discovery probe as a video device, or an RTSP server on port 554, 8554, 10554, 5554 or 7447. The probe goes to every address by itself as well as to the multicast group: a firewall lets in the answer to a packet it saw leave, and drops the answers to a multicast probe (with firewalld's default zone five cameras answered on the wire and none reached Sara). The search sends no password and needs none. An RTSP server is not always a camera: a router or a television box may answer too. One that is known by its name is shown as such and is not among the new ones (`no camera: a Freebox's television channels`, the RTSP server a Freebox has for its TV channels: nothing to switch off there); any other is listed like a camera, and the name its server gives is the hint. A camera that `cameras.ini` already has is shown with its id; one whose port 554 takes the connection and does not answer within four seconds (a busy RTSP server) is listed as `port 554 open, no answer to RTSP yet` and can be picked all the same.
- **The user name and password** are asked once for the cameras you picked and go to those addresses only; the password is not shown, and is asked again for a camera that refuses it. Sara tries nothing you did not type: no default passwords, no guessing. A refusal is the last question to a camera with that password, and after three refusals the camera is left out, because cameras count failed logins and lock the account.
- **How the stream is found**: first the camera's own answer (its ONVIF service: the first profile, which is the main stream), for an XMeye device the form its URL has, then the main-stream paths of the makers in [Camera brands](#camera-brands) and of some others, asked of the camera's RTSP server one after the other, and last an ONVIF service on the usual ports for a camera that did not answer the probe. A path counts when the server offers a stream there to your user; what it sends is shown beside the URL (`H.265, sound G.711 A-law`). A camera whose server takes a second to refuse each wrong path needs some seconds for this.
- **What is written**: one section at the end of `cameras.ini` per camera (`[id]`, `name`, `url` with the `rtsp://` URL that was found); the rest of the file stays byte for byte. Without a `cameras.ini` the file is made from `cameras.example.ini`, with its `[defaults]` and `[env]` and without its example cameras, readable by you only, and with the preset under `[defaults]` that fits this machine in use: VideoToolbox on a Mac (whatever its GPU), NVIDIA's decoder where an NVIDIA card has NVIDIA's driver, Direct3D 11 on other Windows machines, and otherwise decoding on the CPU (Quick Sync and VA-API need packages or a build first: their presets are there to be taken). The line that says the file was made names the `opts` it has, as on a Mac: `added [cam7] to cameras.ini (made from cameras.example.ini; for this machine its [defaults] has opts = --opengl --accel videotoolbox -f 30 -l ERROR: the other presets are there as comments)`. A URL or a name that comes from a device is written only when it is one line without control characters.
- **A recorder** (NVR, DVR) is added with its first channel. Its other channels are one more section each, written by hand with a shortcut: `xmeye://user:pw@192.168.1.11/2` ([Camera brands](#camera-brands)).
- Run outside a terminal (a pipe, a script) it prints the list and asks nothing.

## Camera brands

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

`./sara` on Linux and macOS, `sara` on Windows (`sara.bat`). Both use the project `venv` automatically, so nothing needs activating; `pip install -e .` makes the same command in the venv (`venv/bin/sara`, Windows `venv\Scripts\sara`), to link where the shell finds it (`ln -s "$PWD/venv/bin/sara" ~/.local/bin/sara`). `src/sara/cams.py` is the implementation.

```
sara start  [ID ...] [options]       a window per camera: every enabled camera, or the given ids
sara record [ID ...] [options]       the same without windows, recording from the first frame
sara run    [ID]     [options]       one camera in this terminal: log on screen, Ctrl-C quits
sara stop   [ID ...] [--timeout S]   stop cameras started by start/record (saves state like Ctrl-C)
sara restart [ID ...] [options]      stop, then start again as launched (record stays record, layout stays)
sara standby ID [ID ...]             cameras that wait without a connection: a still, clip or stream connects one
sara show   [ID ...] [--layout NAME] a window on cameras that run without one; the cameras run on as they are
sara show   [ID ...] --toggle        the windows off the screen where one is on it, else on it (for a hotkey)
sara hide   [ID ...]                 the windows off the screen; the cameras run on
sara status [ID ...]                 launched cameras (or the given ones): running or exited, uptime, what each is doing now
sara screens                         the monitors, numbered from the left, and the camera windows on each
sara place [ID ...] [options]        where the windows are, or put them: a grid on a screen, a place, a zoom, fullscreen
sara cameras [ID ...]                what cameras there are, whether each runs, what its memory, recordings and event files hold
sara events [ID ...] [options]       what happened: motion, sound, a lost connection, with their times
sara samples ID [options]            one line a second: pictures, their bytes, the sound level
sara look   [ID ...] [options]       a still (snapshot) of each running camera, or of a moment its memory or recordings hold, as a JPEG
sara clip   ID --from WHEN [options] a video file of a stretch its memory or recordings hold: as it came, or made small
sara api [PAGE] [--all]              the manual of those commands for programs and AI agents: its core, a command's page, all
sara serve [--bind A] [--port P]     those five over HTTP, for a program or an agent on another machine (also as MCP tools)
sara mcp [--notes]                   those commands as MCP tools on standard input and output, for an AI app on this computer
sara ptz ID [ORDER]                  move the camera itself over ONVIF: turn, zoom, focus, presets; without an order what it can do
sara speak ID [FILE]                 a sound file through the camera's loudspeaker, over ONVIF; without a file whether there is a way to it
sara list                            cameras, enabled state and options (passwords masked)
sara find [NETWORK | ADDRESS ...]    look for cameras on the network and add the ones you pick to cameras.ini
sara doctor                          versions, drivers, the FFmpeg build, cameras.ini summary: paste it into a bug report
sara paths [--json]                  where cameras.ini, the logs, events, recordings and snapshots are
sara init                            a first cameras.ini, from cameras.example.ini, where Sara reads it
sara desktop install                 Linux: a desktop entry and Sara's icon in ~/.local/share (the icon on a Wayland task bar)
sara desktop remove                  take them away again
sara -h                              help; `python -m sara.camera --help` lists the camera options
sara -c FILE <command>               use FILE instead of cameras.ini
```

- Words that do not start with `-` are camera ids; everything from the first option on is passed to the camera: `sara start frontdoor -r` shows the window and records, `sara record yard -t rtmp://…` records without a window and streams.
- Options a camera should always get belong in its `cameras.ini` section (`opts = -r`), so a plain `sara start` does the right thing per camera.
- **The icon on the task bar (Linux)**: an X11 panel is handed the icon by the window itself. The task bar of a Wayland desktop is told an application id and looks for a desktop entry of that name; without one Sara's windows have a blank icon there (seen on the Raspberry Pi's desktop). `sara desktop install` writes `sara.desktop`, `sara.wayland.desktop` (the id of a native Wayland window) and the icon into `~/.local/share` (`$XDG_DATA_HOME`). Windows opened after that have the icon, and the desktop's menu has Sara, which runs `sara start`. The entry names this folder: run the command again after moving it. `sara desktop remove` deletes those files and nothing else; `sara doctor` names the command on a Wayland desktop that has no entry.
- `start` and `record` detach from the terminal, write each camera's output to `ID.log` in the logs folder (`~/.local/state/sara/logs` on Linux; moved to `ID.log.1` at a start once it passes 50 MB) and remember the process ids in the pid record beside it (`pids.json`). A camera that exits within the first seconds is reported with the end of its log instead of being called "running".
- A launched camera gets only its id on the command line (`python -m sara.camera --camera ID --config cameras.ini`) and reads URL, name and options from `cameras.ini` itself: a process's command line is visible to every user of the machine (`ps`), its passwords and stream keys are not.
- Each camera has a **control channel**, a socket only you can open (in `$XDG_RUNTIME_DIR/sara/`; a named pipe on Windows). `stop`, `status` and `layout apply` use it; cameras started by an older Sara are still stopped with a signal. A camera removes its socket when it ends. One that was killed cannot (`kill -9`, the kernel when memory ran out): `sara status` lists it as `exited`, and the next `sara start` or `sara stop` removes every socket there that nobody listens on.
- `sara status` also says when a camera does not run on what it was given: under the camera, a line that begins with `!` for an `--accel` that is not in use (`! --accel cuda is not in use (h264_cuvid: …): decoded on the CPU`) and for an encoder that is not the one named by `-e` or the one that goes with `--accel` (`! recording with libx264 on the CPU in place of -e h264_nvenc (…)`; the same for `-e copy` where the camera's stream cannot be written as it comes), each with the reason. Sara falls back where what was asked for does not open or gives no picture, so that the camera shows and records; the log's line about it is a warning, which a camera started with `-l ERROR` or `-l CRITICAL` does not write. `sara status` shows it whatever the camera's `-l` is, for as long as it is so.
- With more than one configuration file (`-c`), `stop` and `restart` without ids are about the cameras that were launched with the file in use, and say which others they left alone; `status` lists those under the file that launched them, and an id given by name is stopped whichever file launched it. (Until November 2026 `sara -c test.ini stop` stopped every launched camera.)
- Launcher commands that start or stop cameras take turns (a lock), and a pid entry only counts while that process is a Sara camera, so an entry left over from a reboot or crash is ignored instead of stopping whatever program got that pid.
- A camera without a window that neither records nor streams can neither be seen nor controlled, so `start --headless` without `-r` or `-t` is refused; `record` is the shorthand for `--headless -r`. With `--recent TIME` it has something to do and is started: it keeps its last pictures for [`sara look`](#stills-sara-look).
- `stop` only touches processes it started and waits for them to exit cleanly (window geometry, zoom and open recordings are saved); `--timeout` defaults to 2 × `SARA_TIMEOUT` + 5 s (25 s with the example config), the longest a camera needs while its stream is stalled, and 30 s more for cameras with a stream target (one caught in the stream's connect).
- `restart` stops the launched cameras (or the given ids) and starts them again the way they were launched: a camera from `record` stays headless, a window keeps its layout (`--layout NAME` switches), and the options from `cameras.ini` apply as always. Options typed after `start` are not remembered, so give them again. A camera that is not running is simply started; a missing layout ends the command before anything is stopped.
- `status` lists every camera the launcher started: pid, running or exited, uptime, mode as launched (window / headless, rec, stream), GPU and layout, and below it what the camera reports right now: video size, recording and stream `on` / `waiting` (reconnecting) / `off`, and the overlay message while it has no picture (`Unreachable: …`).
- **`show`** opens a window on a camera that already runs without one (`sara record`, `sara start --headless --recent 10m`), without a second connection to it: the camera's process goes on as it is, and the window is a process of its own that shows the running camera's stream (as `sara stream` gives it) with the camera's place, zoom and window options (`--opengl`, `--accel`, `--border` ...). Without ids it shows every running camera, except one on standby (a window would keep it connected: name it). It never starts a camera: for one that does not run it names `sara start ID`. Closing the window, `hide`, a logout or a lost display end the window and not the camera; `stop` ends both; after a `restart` the window goes on by itself (it waits a minute for a camera that ended, then closes). A camera without a picture is shown with what it says of it (`Unreachable: …`).
- **R** and **T** in such a window switch the camera's own recording and live stream (`-t`), with the camera's options (`-e`, `--recording-dir` ...), and the icons show what the camera does, whoever switched it. What was switched on goes on when the window closes (`sara status` says `record on`, `sara hide` says it too) until it is switched off or the camera is stopped or restarted. A camera without a window that only keeps its packets decodes nothing; while it records without `-e copy` it decodes and encodes. **A** plays the camera's sound in that window: the running camera hands it over for as long as it is on, and after a `restart` it comes back by itself. For a camera that sends no sound the window says so. Snapshots (**S**), zoom, moving and fullscreen work as in any window. `sara place`, `sara screens` and `sara layout` are about these windows too; every other command (`look`, `clip`, `events`, `stop` ...) is answered by the camera, whatever its window shows. The window's log is `ID.window.log`, beside the camera's.
- **`hide`** closes the windows `show` opened. The window of a camera started with one (`sara start ID`) stays in its process, unseen, and `show` brings it back where it was. `sara show --toggle` does the one or the other: put it on a key in the desktop's keyboard settings (with the full path, as `/home/you/sara/sara show --toggle`). It needs a program that runs on the desktop: from an ssh login name the display (`DISPLAY=:0 sara show`), and with nobody logged in there is none, which it says.
- `find` is described under [Finding cameras](#finding-cameras-sara-find); it works without a `cameras.ini` and writes the first one.
- `paths` lists where this installation keeps each of your files ([Where Sara keeps your files](#where-sara-keeps-your-files)); `--json` gives them to a program. `init` writes a first `cameras.ini` from `cameras.example.ini` there, readable by you alone, and never over one that exists.
- `doctor` prints what this machine runs Sara with, on one screen: Sara, Python, Qt and PyAV versions, the FFmpeg build inside PyAV and what it was built with, the desktop session and the OpenGL driver Sara's windows get, hardware decoders and encoders, GPUs, audio devices, a summary of `cameras.ini` (passwords and stream keys masked), where settings and recordings live and how much space is left, the last warnings in the logs, and a few checks with a verdict. It is what a bug report needs; `python -m sara doctor` does the same without the launcher.
- **`standby`** starts each named camera's process without a connection to its camera (ids are required; it takes no camera options). At its start the process connects once, learns the camera's codec, size, frame rate and sound, and disconnects; `sara standby` says what it learned, or that the camera could not be reached (exit 1; the process waits all the same, for a camera that comes later). A still of now (`sara look ID`), a clip or a stream connects it, and the first key picture answers the still (`source: camera`, `! ID was on standby: connected for this still`); it then stays connected while it is used and a minute after (`SARA_STANDBY_IDLE_S`, 60 s), so that the next stills, sheets of the last seconds and clips come from its memory at once, and disconnects and empties its memory. A camera that goes away meanwhile is not called again until the next request. `sara cameras` shows it as running with `standby`, its picture's facts and, while connected, what memory holds; `status`, `cameras`, `events` and `samples` do not connect it. Whatever its `opts` say (`-r`, `-e`, `-t rtmp://…`, `--events`, `--accel`), a camera on standby shows, records, streams and encodes nothing, writes no events (`sara note` answers `not_recorded`), looks for no motion (a `--motion-area` or `--motion-ignore` in its opts is checked as `sara start` checks it, and does nothing), uses no GPU and does not keep the computer awake: of `cameras.ini` it takes its source, the input side of its `--ffmpeg`, its name, `-l`, its folders and `[env]`. `sara start ID` (or `record`) takes a camera on standby over: it is stopped and started as those commands start it; `sara restart ID` puts it on standby again; `sara stop` stops it like any camera.
- `run` keeps one camera in the foreground: the log appears in the terminal (`sara run ID -l DEBUG` for diagnosis) and Ctrl-C quits. Without an id it runs `[defaults] camera`, or the first enabled camera.

## Layouts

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

- Arrange the windows, then `sara layout save work`. The cameras can stay open: every window writes its geometry and zoom to Sara's settings within 2 s of a change, and `save` reads them from there. With no camera open, the enabled cameras' last positions are used.
- `sara start --layout away` opens the cameras listed in the layout (`enabled` does not apply) and gives each its saved `--geometry` / `--zoom`. From then on the windows remember their places as usual, so a plain `sara start` afterwards brings the `away` arrangement back; `sara start --layout work` switches again.
- The file is plain JSON, camera id → `"geometry": "x,y,w,h"` and `"zoom": "rx,ry,rw,rh"` (fractions of the picture; `0,0,1,1` is the whole picture). Edit it by hand if you like: an entry that is not `x,y,w,h` with a positive size, or a zoom that is not inside the picture, is ignored with a warning. `layouts/` is git-ignored, like `cameras.ini`.
- `--geometry x,y,w,h` and `--zoom rx,ry,rw,rh` also work directly on `python -m sara.camera`.
- **Wayland**: a compositor does not let a window place itself, so on a Wayland session Sara runs under XWayland (it sets `QT_QPA_PLATFORM=xcb` when both `WAYLAND_DISPLAY` and `DISPLAY` are set, also over a `QT_QPA_PLATFORM` the desktop exports for every application, as Xfce's Wayland session does). GNOME, KDE and Xfce (labwc) honour X11 positions, so there everything works as on X11 without further setup. `QT_QPA_PLATFORM = wayland` in `[env]` gives native Wayland windows (`SARA_QT_PLATFORM=wayland` when running `python -m sara.camera` directly); on GNOME and KDE `--geometry` then sets only the size and the compositor decides the place (it centres the window); on sway and Hyprland Sara places native windows like XWayland ones (below). Checked with nested compositors on Ubuntu 26.04, and in real logins:
  - **GNOME** (Mutter 50): no window rules; XWayland, the default, places and moves windows exactly as on X11 (also checked in a real GNOME Wayland login, two monitors, NVIDIA: every window at its saved place to the pixel).
  - **KDE Plasma** (KWin 6.6): XWayland works the same way; `sara layout export work kwin` additionally gives a `.kwinrule` file (System Settings › Window Management › Window Rules › Import) that places native Wayland windows too (also checked in a real Plasma 6.6 Wayland login). The rules match only native windows (window class `sara.wayland`; an XWayland window's class is `sara`), so the default XWayland windows keep placing themselves: at their remembered place with `sara start`, at the layout's with `--layout NAME`.
  - **Xfce** (4.20, Wayland session on labwc 0.9): XWayland windows open and move exactly as on X11, labwc's own maximize leaves the remembered place alone; checked in a real login (two monitors). The session needs the `labwc` package (without it, it returns to the login screen). A native window is placed by labwc itself.
  - **Cinnamon** (6.4, the experimental Wayland session on muffin): XWayland windows open and move exactly as on X11, Cinnamon's own maximize leaves the remembered place alone; checked in a real login (two monitors on one NVIDIA GPU). It needs Xwayland 24.1.11 or later: with Ubuntu 26.04's 24.1.10 the session ends in a black screen ([troubleshooting](troubleshooting.md#display)).
  - **sway**: sway ignores every position a window asks for, XWayland or native, so Sara places its window through sway's IPC (`$SWAYSOCK`, used only when the socket belongs to the session's own compositor: sway leaves the variable in systemd's user environment for later logins): it makes the window floating and borderless and moves it, at open, on the arrow keys and on `sara layout apply`. No rules are needed, and everything works as on X11: the remembered place with `sara start`, the layout's with `--layout NAME`, the keyboard moves and resizes, a window whose monitor is missing pulled onto a visible one with its place kept, and native windows remember where they are. Checked in a real sway 1.11 login (NVIDIA, two monitors). `SARA_WM_IPC = 0` in `[env]` turns this off; then sway tiles Sara's windows unless rules from `sara layout export work sway` (`for_window` lines for `~/.config/sway/config`) float and place them. i3 itself (X11) honours positions and needs neither.
  - **Hyprland**: the same as sway, through Hyprland's request socket (`$HYPRLAND_INSTANCE_SIGNATURE`): Sara floats its window and places it, no rules needed; Hyprland's own fullscreen and maximize leave the remembered place alone, native windows included. With several monitors a window joins the workspace shown on the monitor it is placed on (a floating window otherwise stays on the workspace it was opened on), so F and Hyprland's fullscreen fill the monitor the window is on, and the window stays when another monitor changes workspace. Checked in a real Hyprland 0.53 login (NVIDIA, two monitors). With `SARA_WM_IPC = 0` Hyprland tiles Sara's windows unless rules place them: `sara layout export work hyprlang` for 0.53–0.54 (`windowrule { }` blocks; Ubuntu 26.04 ships 0.53), `hyprland` for 0.55 and later (Lua, `hl.window_rule`). Hyprland's `move` is monitor-local; with several monitors subtract the monitor's position.

  The rules match the window title `Sara - NAME` (the camera's name from `cameras.ini` / `-n`), so they keep working across restarts; the positions are the absolute coordinates Sara saved. Under a rule an XWayland window still remembers where you drag it, as usual. Where Sara cannot place a native window itself (GNOME, KDE), it cannot learn where it is either, so it keeps the saved place on record and remembers only its size; there the arrow keys cannot move the window, and Ctrl/Alt+Arrow grow or shrink it on the right or bottom edge whichever arrow is pressed.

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

## Command-line options

`python -m sara.camera -i URL [options]`. Generated from the in-app help:

<!-- generated:args -->
| Option | Meaning |
|---|---|
| `-i, --input` | Video source: rtsp/rtmp/srt URL; a brand shortcut that finds the RTSP URL (onvif://, hik://, dahua://, xmeye://, reolink://, axis://, tapo://, unv:// followed by user:pw@host[:port][/CHANNEL][/STREAM]); a capture device ('0' = /dev/video0 or avfoundation 0, 'dshow://video=NAME' on Windows). |
| `-n, --name, --camera-name` | Camera name: the window title becomes 'Sara - NAME', recordings go to the folder NAME in the recordings folder and snapshots are named NAME_<time>.png. |
| `--opengl` | Render with OpenGL shaders (zero-copy NV12/YUV upload; recommended). Needs OpenGL 2.1: where the GPU's driver offers less, the window is drawn without it and the log says so. |
| `--accel` | Hardware decoding backend (cuda, qsv, vaapi, videotoolbox, d3d11va, dxva2, rkmpp, v4l2m2m, drm ...). |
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

## Keyboard

<!-- generated:keys -->
| Key | Action |
|---|---|
| `H / F1` | Show or hide the help/controls overlay. |
| `F / F11` | Toggle fullscreen mode. |
| `A / F5` | Enable or disable audio playback. |
| `R / F7` | Toggle video recording to disk. |
| `T / F8` | Toggle transmitting live stream (e.g. YouTube, Twitch). |
| `S` | Save a snapshot to disk. |
| `B` | Toggle the window border on or off. |
| `C` | Move the camera itself (ONVIF): arrows turn, I and O zoom with its lens, PgUp and PgDn focus, Home, 1 to 9 its presets; C or ESC ends it. |
| `P` | Print the stream URL (the password only to a terminal, masked in a log file). |
| `ESC` | Reset the zoom; leave fullscreen. |
| `Home` | Reset to the video’s original 1:1 size, centred on screen. |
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

## Mouse

<!-- generated:mouse -->
| Mouse | Action |
|---|---|
| `Wheel` | Zoom in (push the wheel away) or out (pull it toward you) around the cursor; a trackpad pinch on macOS too. |
| `Double Click` | Toggle fullscreen mode. |
| `Right Click` | Fit the window to the video (or the zoomed region). |
| `Middle Click` | Make what the window shows the zoomed region (unzoomed: cut the video to the window shape). |
| `Drag` | Move the window. |
| `Border Drag` | Resize the window. |
| `Top-Left Corner` | Show the control strip (stream, record, audio, help). |
<!-- /generated:mouse -->

A double-click on a control-strip icon counts as one click (it no longer also toggles fullscreen). Where the platform cannot move or resize a window itself (border resize on macOS, X11 without a window manager), Sara follows the mouse.

## Zoom

Pushing the wheel away zooms in and pulling it toward you zooms out, 10 % per notch, around the cursor (high-resolution wheels and touchpads by the fraction of a notch they report); **I**/**O** (or **+**/**−**) zoom around the centre. On macOS, "natural scrolling" is taken into account so the hand's movement means the same, and a trackpad pinch zooms by exactly what the fingers do. `SARA_WHEEL_INVERT = 1` in `[env]` reverses the wheel. The zoomed region is a crop of the decoded frame, rendered at full window resolution, and it is remembered per camera (see [settings](#window-places)). **Esc** resets it.

The zoom is a *region* of the picture, not a magnification. Resizing the window keeps the region and shows it at the new size; where the window is wider or taller than the region, the picture around the region fills the extra space instead of black bars (the region itself is always shown whole; black appears only where the frame runs out). Narrowing the window back shows exactly the region again, so a window can be moved, enlarged to full screen and shrunk again without touching the zoom. **Ctrl-drag** and **Shift+Arrow** move the region inside the window; the wheel, **I**/**O** and these act on what is shown, so after a resize the surroundings that came into view become part of the region. Middle-click makes what is shown the region (unzoomed: cuts the video to the window's shape); right-click resizes the window to the region's own aspect ratio.

Recording and streaming always use the full frame, never the zoomed view.

## Moving the camera: sara ptz and key C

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

## Speaking through a camera: sara speak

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

## Audio

**A** (or `-a` at start) plays the camera's audio through PortAudio. Sara opens the device at the camera's sample rate and channel count and falls back when the device refuses: first to 48 kHz with resampling (most devices refuse the 8 kHz of G.711), then to stereo with the camera's mono doubled (WASAPI shared mode, some HDMI outputs), then to the default device. On Linux, PipeWire/Pulse devices are preferred; `SARA_AUDIO_DEVICE_INDEX` forces a device (`-l TRACE` lists them at start). Playback is best-effort live audio: it is not lip-synced to the display, but recordings and streams are.

What cameras send is decoded by the FFmpeg inside PyAV: G.711 µ-law and A-law, G.722, G.726 (16 to 40 kbit/s), AAC-LC at any rate and channel count (also as MP4A-LATM), Opus, MP2/MP3 and L16 PCM were checked over RTP; G.723.1, G.729, AMR-NB/WB, iLBC and Speex decoders are in the build too. G.722.1 has no decoder in FFmpeg: a camera set to it (or to a codec name FFmpeg does not know, as a Hikvision's *PCM*) is shown and recorded without sound, and the log says so; G.711 or AAC in the camera's own settings has it. The log says what a camera sends (`[VideoWorker] audio: pcm_alaw 8000 Hz mono`) and `sara status` shows it next to the video size. Recordings and streams carry the audio re-encoded to AAC at the camera's rate (`--ffmpeg "-ar 48000"` resamples it, `-ac 2` makes it stereo, `-an` drops it); a stream of audio packets the decoder keeps rejecting is dropped for that connection with a warning, the picture is not affected.

## Snapshots

**S** saves the current frame as `<camera>_YYYYMMDD_HHMMSS.png` in the snapshots folder (`~/Pictures/Sara`; `--snapshot-dir` / `--output-dir` change it). The PNG is encoded off the GUI thread; the full frame is saved regardless of zoom.

## For programs and AI agents

Five commands read what the running cameras hold and never change a camera: `sara cameras` (what there is), `sara events` (what happened), `sara samples` (the raw numbers of every second), `sara look` (stills) and `sara clip` (video); a sixth, `sara stream`, hands a program the camera's video live; and `sara note` writes: a program or an agent leaves what it found (a plate it read, "a fox in the back yard") in the camera's event record ([below](#notes-from-programs-and-agents-sara-note)); `sara keep` says how long each camera's recordings and event files stay, and is the one command that deletes, after you confirmed ([below](#how-long-footage-stays-sara-keep)). They answer a person in short lines and a program, with `--json`, in one JSON object a line, every one with `ok` and `camera`, and a failure with an error code, a sentence and the call that would work. The exit code is 0 when all went well, 2 when the request itself is wrong, 1 when a camera gave nothing. They use the same words everywhere (a moment is `t` and `time`, a region of the picture `rx,ry,rw,rh`), and they import neither Qt nor PyAV, so the launcher answers in tens of milliseconds (PyAV is loaded where a command reads files or connects to a camera itself: `sara look` of the recordings, or of a camera that does not run).

**[docs/agents.md](agents.md) is their exact contract**: every option with its values and default, every field of every reply, every error, and examples that are Sara's real output. It is written for an AI model that has never seen Sara, and it comes in two tiers, because a model pays for every line it reads at every start. **To brief an agent, give it what `sara api` prints**: the core (about 150 lines, 4,000 tokens), which has every command's whole synopsis, the words, the replies and errors and a way of working, and tells the agent to read a command's page before it first uses it: `sara api look` (the same as `sara look --help`), which has that command's options, reply fields, notes and examples. An agent elsewhere gets the same from `sara serve`: `GET /v1/manual` (the core), `/v1/manual/look` (a page). `sara api --all` (`/v1/manual?all=1`) prints everything as one document, which docs/agents.md is; `sara api --json` the table it is all made from, and `sara api --openapi` the same as an OpenAPI 3.1 document of `sara serve`'s requests. Two more commands of the same kind, `sara screens` and `sara place`, arrange the camera windows on this computer's monitors ([above](#placing-windows-from-the-command-line-sara-screens-and-sara-place)); they are in the manual too, and are not offered over HTTP or MCP. The sections below describe the commands for people. `sara cameras --json` also says since when each camera's process runs (`started`) and the line of its `description`.

```
$ sara cameras
gate   running  1920x1080 h264 10 fps + pcm_mulaw  memory 02:03:20.4 to 02:13:20.4 (0:10:00, 23 MB)  recordings 2026-11-28 00:00 to 2026-12-12 02:13 (687 files, 412.3 GB)  events on disk since 2026-12-01 00:00
       Drive gate, seen from the house: who comes in
yard   running  2560x1440 hevc 15 fps  memory 02:13:18.1 to 02:13:20.3 (0:00:02, 1 MB)
porch  not running
```

## Over the network: sara serve

`sara serve` answers the same commands over HTTP, for a program or an AI agent on another machine. It runs in the foreground until Ctrl-C and writes one line per request to standard error (time, client, request, status, milliseconds):

```
$ sara serve
sara serve: http://127.0.0.1:8600/v1  (the cameras of /home/me/sara/cameras.ini)
  token: made now and kept in /home/me/.config/sara/serve-token (send it as "Authorization: Bearer TOKEN")
  give an agent the address, the token and the manual: http://127.0.0.1:8600/v1/manual
```

**Give an agent three things**: the address, the token (the one line of that file) and the manual's address. With these and curl it can work: the manual's part "Over HTTP" says how, and its examples are the server's real answers. Every request needs the token; one without it gets status 401. The token is made at the first start, in a file only you can read (`%APPDATA%\sara\serve-token` on Windows), and is never printed or logged; to change it, delete the file and start the server again.

- **This computer alone, unless you say otherwise.** By default the server listens on 127.0.0.1, which only programs on this computer reach. `--bind 0.0.0.0` (or one of the machine's addresses) lets every computer that reaches this one ask, and the token is what keeps them out; without `--cert FILE --key FILE` (a certificate and its key, PEM) the token, the pictures and the videos cross the network unencrypted, and the server says so when it starts. An SSH tunnel is the other way: `ssh -L 8600:127.0.0.1:8600 ME@SARA-MACHINE` on the agent's machine, and the agent uses `http://127.0.0.1:8600` there.
- **It only reads, unless you start it with `--notes`.** No request starts, stops or changes a camera; `-o` and `--dir` are refused over HTTP; a JPEG or MP4 is fetched by the name the server gave in its reply (`url`), nothing else on the disk can be asked for. No reply carries a camera's address, password or options. `sara serve --notes` also takes notes (`POST /v1/cameras/ID/note`, [below](#notes-from-programs-and-agents-sara-note)): whoever has the token can then add records to the event files of the cameras that write them, and nothing else; without it a note is refused with `forbidden` (status 403), and the reply tells the agent that you decide. The server says at its start which it does.
- **It is light and does not hold the cameras up.** It loads neither Qt nor PyAV and asks the camera processes as `sara look` does: 31 MB idle, 35 MB after 125 requests on the Linux machine. Each request has a thread of its own: a clip that takes seconds holds only itself. It answers 32 requests at a time (a held `wait` counts); one more is told `busy`.
- `--port PORT` (8600). It reads cameras.ini at every request: cameras added or started later are there.


## An AI app on this computer: sara mcp

`sara mcp` is an MCP server (Model Context Protocol) for an AI app on this computer: the app starts it as a process of its own and talks to it on its standard input and output, and its model gets the reading commands as tools: `sara_cameras`, `sara_events`, `sara_samples`, `sara_look` (the JPEG itself, which the model sees) and `sara_manual` (this manual's agent part, a page at a time). | the AI app is | it uses | who starts it | token |
|---|---|---|---|
| on this computer (an agent in a terminal, a desktop chat app, an editor's assistant) | `sara mcp` | the app, as its own process, whenever it needs it: nothing to keep running, no port | none |
| on another machine that can sign in to this computer with ssh | `sara mcp`, through ssh: the app's command is `ssh HOST /path/to/sara mcp` | the app, through ssh, whenever it needs it: nothing to keep running, no port of Sara's | none: ssh's own sign-in (it must work without a question, i.e. with a key) |
| on another machine, or in its maker's cloud | `sara serve`, at `http://HOST:PORT/mcp` | you, and it keeps running | the header `Authorization: Bearer TOKEN` |

The two do not need each other: `sara serve` answers MCP without `sara mcp`, and `sara mcp` works without `sara serve`. Both speak the same protocol and give the same tools; they differ in how the messages travel (in MCP's words, the stdio transport and the HTTP transport). `sara mcp` is not a service you start and leave running, and it needs no token because nothing listens: only the app that started it can talk to it, with the rights of the user it runs as (through ssh, the user ssh signs in as). Through ssh a reply's `path` is a file on Sara's computer; the picture itself comes as the image block.

`sara mcp --notes` adds `sara_note`. With Claude Code, `claude mcp add sara -- /path/to/sara mcp`; an app whose settings are JSON takes the launcher's whole path as its `command` and `["mcp"]` as its `args` (on Windows `sara.bat`). It does what the command line does (a still of a camera that does not run connects to it). Nothing but the protocol's messages goes to its standard output; its log lines go to standard error, and it ends when the app closes its input.

At `sara serve`'s `/mcp` a tool call is a request over HTTP (a camera that does not run answers `not_running`). [docs/agents.md](agents.md#sara-mcp-the-same-as-mcp-tools) has the tools, what each leaves out and why.

### A chat app on a phone or the web

Such an app reaches Sara through its connector for a remote MCP server, and the calls come from the app maker's cloud, not from your phone. **Ask first whether you need it.** Your server then stands on the internet behind one token, and what the model is shown passes through that cloud. An agent that runs on your own network gets the same from `sara mcp` or `sara serve` with nothing opened, and that is what Sara's MCP is for in the first place: your cameras, your network, your agent. The connector is for the other cases: a camera that is meant to be seen, whose address and token you hand to someone, or no agent of your own. What it takes, as tried with Claude's phone app and a wall of real cameras:

- **The address is public HTTPS on the standard port**, `https://NAME/mcp`, with a certificate the public trusts. An address with another port (`https://NAME:8600/mcp`) was never called: the app said it could not reach it, and no request arrived.
- **A reverse proxy of yours in front of `sara serve`** does that: it holds the certificate and passes `/mcp` alone to `http://SARA-MACHINE:8600/mcp`, so nothing else of the server (videos, streams, notes) is reachable from outside. It leaves the `Authorization` header as it came, adds no `Origin`, waits more than 60 s for an answer and opens a new connection for each request (Sara answers and closes). The path between the proxy and Sara is plain HTTP: keep it inside your own network, or give `sara serve` its own `--cert` and `--key`.
- **In the connector: no sign-in, and one request header**, its name `authorization`, its value `Bearer TOKEN` (the word, a blank, the token). The app's check asks without the token, gets Sara's 401 and proposes a sign-in: Sara has none, the token is its key. While a sign-in is chosen the app does not take `authorization` as a header's name.
- **What the model gets, you may not see.** A still goes to the model as a picture; the app showed it to its user only when the model was asked to share it. The events of twelve cameras for one hour were 62 kB of text: ask for one camera or a shorter time.

Whoever has the address and the token sees what your cameras see. To end it, take the proxy's path away; to change the token, delete its file and start the server again, then remove the connector and add it with the new token.

## Stills: sara look

Every running camera keeps the video it was sent last in memory, as it came, and a camera that records has its files on disk; `sara look` makes stills of either: for a person at a terminal, a script, or an AI agent that watches the cameras with you and should not be sent video. A moment memory holds is asked of the camera's process over its control channel, so it takes no second connection to the camera, and it works for a camera in a window, one that records, and one that does neither. An older moment comes from the recordings (below).

```
sara look                               a still of every running camera, as it is now
sara look gate yard                     of these cameras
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

- **How far back it reaches**: `--recent TIME` on a camera (`opts = --recent 10m` in `cameras.ini`) keeps that much. Without it a camera keeps what it was sent since its last key picture, which is enough for the still of now and nothing before. What it costs is the size of the camera's stream and nothing else: four 1080p cameras at 10 pictures a second sent 0.10 to 0.51 Mbit/s, 4 to 19 MB for five minutes; a 2160p camera at 8 Mbit/s takes 60 MB a minute. `SARA_RECENT_MB` (512) limits one camera, whatever time was asked for, and the log says when it does. `sara status` shows what a camera holds (`last 0:10:00 in memory (23 MB)`).
- **A moment is the time of this computer's clock** at which the camera's packet arrived, not the camera's own clock. A moment that neither memory nor the recordings hold is answered with what they hold (`neither memory nor the recordings hold 2026-12-12 01:00:00.0: memory holds 02:03:20.1 to 02:13:20.4; the recordings reach from ...`) and the call for the nearest moment that can be shown; a sheet that begins before them begins where they begin and says so.
- **From the recordings**: a moment before what memory holds is read from the camera's recording files (`source: files` in `--json`), by the process that asks (the launcher, or `sara serve`), so it works while the camera does not run too, without connecting to anything. Nothing is written, moved or removed there. A sheet may cross files; its moments where nothing was recorded are left out with a note. A camera that records holds 10 s in memory at least, since the file being written can be read only up to its last fragment (up to a key picture interval of the recording behind, and an encoder's delay: 4 s for a 1080p camera with libx264): there is no moment between the two that neither holds. The recorder writes the moment the file's first picture came into the file's `date` (what players show as the recording's date; nothing else in the file changes), and a picture's moment is that plus its time in the file: to within one picture of what memory says, measured for `-e copy` and libx264 recordings with pictures that show their number. A camera whose clock runs fast or slow moves a file's later pictures by as much, since a file follows the camera's own times. A file of an older Sara has no `date`: its start is when it was last written to less its length, held inside the minute its name says, which came within 0.18 s of the exact start for 32 files of the test cameras; such a still says it is right to about a second. Only a fragmented MP4 (the recorder's own) and MPEG-TS can be read while they are written; where `--ffmpeg` chose another container or movflags, the file being written is read when it is finished, and a reply that does not find a moment says so.
- **What it costs from the files** (on a 24-core PC with an NVMe disk): a still at a random moment of a one-hour file took 0.22 to 0.28 s from asking to the JPEG for a 1080p camera at 10 pictures a second, 0.31 to 0.80 s for a 2160p HEVC camera at 25 (the launcher loads PyAV to read a file, about 0.2 s of it); a sheet of 12 over the hour 0.47 s and 0.75 s. Finding the file among 5000 reads their names: 47 ms.
- **Nothing is decoded until a still is asked for.** A still is made from the key picture before its moment on, by a software decoder of its own, on a thread beside the camera's: the window and the recording go on. The decoder runs on one thread: more threads made a 2160p still twice as fast and left 30 to 160 MB more with the camera's process for good. On a 24-core PC a still of now took 19 to 30 ms for a 1080p camera at 10 pictures a second, 27 to 95 ms at 25, and 130 to 590 ms for a 2160p HEVC camera at 25 (the more pictures since the last key picture, the longer; a key picture every 2 s). A sheet of nine key pictures took 50 ms (1080p) and 220 ms (2160p); a sheet over the last 10 to 30 s, whose stills are closer than two key picture intervals and so decode every picture between them, 125 ms at 10 pictures a second, 360 to 480 ms at 25 and 1.6 to 2.3 s for the 2160p camera. `sara look` for five cameras at once took 0.29 to 0.69 s.
- **A sheet** spreads its stills evenly from `--from` to `--to` (now, when it is not given), row by row, each with the time of its picture in its lower left corner; `--tiles` is their count, 6 unless given, 36 at most. Stills that are at least two key picture intervals apart are key pictures, one decoded picture each: a sheet over ten minutes costs what one over ten seconds costs, and each still's time says which picture it is. Moments at which the camera showed the same picture make one still.
- **`--zoom rx,ry,rw,rh`** is a region as fractions of the picture, as for a window (`0.5,0.4,0.2,0.2`: a fifth of the width and of the height, from the middle rightwards). It is cut out of the decoded picture before anything is made smaller, so a region of a 2160p camera is a still of up to its own pixels where the whole picture at that width would show a tenth of them. This is the way to read a number plate or look into a nest box: ask for the region, not for a larger picture.
- **A camera that does not run**: `sara look ID` of a camera that is in `cameras.ini` and does not run connects to the camera itself for a still of now (its address and the input side of its `--ffmpeg`; nothing of its recording or streaming), reads to its next key picture, makes the still as from memory and disconnects; no camera is started, and the still says `! ID is not running: connected for this still`. It takes as long as the camera takes to send its next key picture: on a 24-core PC the whole command took 0.3 to 2.3 s for cameras with a key picture every 2 s (1080p H.264 and 2160p HEVC; FFmpeg's own `ffmpeg -i URL -frames:v 1` took 3.3 to 4.9 s for the same still), and up to 20 s for one with a key picture every 20 s. A camera that cannot be reached or refuses is said in words (`failed`); one that sends no key picture within 60 s is a `timeout`. `sara look` without ids asks the running cameras alone, `--at` and `--from` read the recordings, and over `sara serve` such a camera answers `not_running`.
- **A camera for stills alone**: `sara start ID --headless --recent 10m` (or those options in the camera's `opts`) keeps the packets and decodes nothing: a 1080p camera at 10 pictures a second took 0.5 % of a core that way and a 2160p HEVC camera at 8 Mbit/s 2.4 %. The log says `not decoded: its packets are kept for sara look`. With `-r` or `-t` beside it the camera is decoded or copied as ever.
- **The files** go to a folder of the session that only you can read (`$XDG_RUNTIME_DIR/sara/look` on Linux, which is memory; the temporary folder elsewhere), and stills older than an hour are removed from it at the next `sara look`. Files named with `-o` or `--dir` are yours to keep.
- **`--json`** prints one line per camera, which says what the still shows: the moment of each picture on it, where it came from (`source`), the region of the camera's picture, how old the newest picture was, what it cost; a camera that gave none says why, with what its memory and its recordings hold. The fields are in [docs/agents.md](agents.md#sara-look). The exit code is 1 when a camera gave none.
- **The newest picture is old** (`! its newest picture is 41 s old: the camera is not sending`): the camera's stream has stopped or is reconnecting; the still is the last picture that came.
- An AV1 camera on an FFmpeg build that decodes AV1 only through a GPU (the custom build's, [docs/custom-ffmpeg.md](custom-ffmpeg.md)) has no stills yet, and neither has a capture device that sends uncompressed pictures; the reply says so.

## Clips: sara clip

`sara clip` writes a stretch of what a camera holds in memory, or of its recordings, to a video file: for a person who wants the minute in which something happened, a script, or an AI agent that has found a moment with `sara events` and `sara look` and now wants to see what went on. Like `sara look` it asks the camera's process for what memory holds, which writes the file, and reads the recordings itself for what memory no longer holds (`source` says which); nothing connects to the camera a second time. A copy of five minutes is made in a fraction of a second; whoever cannot read the camera's own video, or has no time to, asks for it made small.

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

- **`--as copy`** (the default): the camera's packets as they came, from the key picture before `--from` on, written the way `-e copy` records ([docs/recording.md](recording.md#recording-without-an-encoder)). Nothing is decoded or encoded: the file is as sharp as the camera, as large as its stream, and made at the speed of the disk. Every player begins it with a picture.
- **`--as keys`**: the key pictures alone, each decoded, made `--width` wide (640 unless given; never wider than the camera's pictures) and encoded as H.264, each shown for as long as it was the camera's last key picture. A camera that sends one every two seconds gives 150 pictures for five minutes, whatever its resolution and rate: the cheapest way to see a stretch. `--speed N` plays it N times as fast.
- **`--as video`**: every picture decoded, at most `--fps` of them a second kept (10 unless given), made `--width` wide and encoded: full motion in a small file, for the cost of a decoder and an encoder over the stretch. `--speed` works here too.
- **What they cost**: five minutes of the day's test cameras (an RTSP server on the same machine, a key picture every 2 s) on a 24-core PC, the time from asking to the file, its size, and how much more memory the camera's process held afterwards:

  | camera | `--as copy` | `--as keys` | `--as video` (10 a second, 640x360) |
  |---|---|---|---|
  | H.264 1080p, 10 a second | 0.06 s, 18 MB | 0.2 s, 2.0 MB | 2.2 s, 10 MB |
  | H.264 1080p, 25 a second | 0.15 s, 144 MB | 0.2 s, 2.2 MB | 4.8 s, 11 MB |
  | HEVC 2160p, 25 a second, 8 Mbit/s | 0.23 s, 288 MB | 0.8 s, 2.1 MB | 24 s, 8.8 MB |

  A copy costs the disk. A clip that is encoded is decoded on four threads (a quarter of the cores at most) and takes most of its time there: the 2160p camera's five minutes took 90 s on one. The 1080p cameras' processes held 3 and 6 MB more after three clips, the 2160p camera's 31 MB more after five; while a 2160p clip is made the process holds 130 to 280 MB more for its decoder.
- **A clip's times** are the camera's own, as in a recording of the same packets: a camera whose clock steps makes no holes, packets that came in bursts are not bunched. Its first picture is at 0; `from` and `to` in the reply say when that picture and the last came, by this computer's clock, the moments `sara look` and `sara events` speak of.
- **A clip is one connection, or one recording's file**: a stretch over a reconnect ends where the connection ended, and one from the recordings where the file ends (often 30 minutes, `--record-interval`), and says so (`! the recording's file ends at 02:30:00.0: the clip ends there`); `hint` in `--json` is the call that goes on with the next file or memory. A clip is 15 minutes at most.
- **Sound**: `--as copy` of the recordings carries the recording's own sound (the reply says `with the recording's sound (aac)`); a copy of a recording made with `-e copy` is the camera's packets, one made by an encoder its pictures (`encoder` says which). Keys, video and any clip of memory are video alone. From a one-hour file, five minutes `--as keys` took 0.46 s (1080p) and 1.1 s (2160p) from asking to the file, `--as copy` 0.35 s (48 MB) and 0.49 s (301 MB).
- **One clip at a time per camera.** A second one asked for while one is made is refused at once with what runs (`a clip of this camera is being made (--as video from 02:08:20.2, begun 12 s ago)`); stills are made beside it. The camera's window and recording go on: the clip is written on a thread of its own. The 1080p camera at 25 a second recorded with `-e copy` while each kind of clip of it was made, `--as video` with one thread and with four: its recording had every picture, one every 40 ms without a gap.
- **The files** go to `~/.cache/sara/clips` (`$XDG_CACHE_HOME`; `~/Library/Caches/sara/clips` on a Mac, `%LOCALAPPDATA%\sara\cache\clips` on Windows), on disk: the folder of the stills is memory on Linux, and five minutes of an 8 Mbit/s camera are 300 MB. At every `sara clip` that writes there, clips older than a day are removed, then the oldest while the others take more than 2 GB, and no clip is written there while the disk has less than 1 GB free. Files named with `-o` or `--dir` are yours to keep.
- **`--json`** prints one line: the file, when its first and last picture came, its length, its pictures and how many were decoded, its codec and size, and why there is none where there is none; the fields are in [docs/agents.md](agents.md#sara-clip). The exit code is 1 without one. The launcher waits a minute and two seconds for every second asked for.
- **How far back** is what `--recent` keeps (see `sara look`); a copy of a camera that keeps only its last key picture interval is a clip of a second or two.

## Live video for a program: sara stream

`sara stream ID` writes a running camera's video to standard output as it comes, the camera's packets as they were sent (nothing decoded, nothing encoded), in a Matroska stream: for a program that watches every picture with a decoder of its own, such as an object detector. It opens Sara's stream where it opened the camera's address and keeps its code; the camera then has one connection, Sara's, and Sara's reconnects. A person or an AI agent asking what happened uses `events`, `look` and `clip` instead: a stream is every picture, as many megabits a second as the camera sends.

```
sara stream gate | ffplay -                       watch it (any FFmpeg program reads it)
sara stream gate --from -30s > gate.mkv           what memory holds of the last 30 s, then live, into a file
sara stream gate --json 2>lines.txt | my-detector  its first and last line as JSON, on standard error
```

- **It begins** with the camera's newest key picture (at most a key picture interval back), or with the key picture before `--from` that memory holds (`--recent`), sends what memory holds from there as fast as it is read, and goes on live until the reader stops reading. Over HTTP it is `GET /v1/cameras/ID/stream` (`sara serve`).
- **Times**: a picture's timestamp is milliseconds from the stream's start, and the start is in the stream (the tag `START_T`, seconds since 1970, and the Matroska date) and in the first line: start + timestamp is the moment the picture's packet came to Sara, the moment `sara look --at` takes, to the millisecond. A hole in the camera's stream is a hole in the timestamps.
- **The camera never waits for a reader**: its decoder's thread puts each packet into the reader's queue and goes on, and a thread of the reader's own writes it. A reader that falls 10 s behind (beyond where it asked to begin) is dropped and told so (`fell_behind`); its queue is emptied at once. The 1080p camera at 25 pictures a second recorded with `-e copy` while two readers stopped reading: its recording had every picture, its pictures a second and its memory stayed as they were.
- **Across a reconnect** the stream waits and goes on with the camera's next key picture when its video is the same; it ends (`changed`) when the video's codec or size changed, and when the camera is stopped (`stopped`): the last line says why, and the reader opens it again.
- **What it costs**, on a 24-core PC with the cameras on the same machine: about 1 ms between a packet's arrival and the reader, through a pipe and over HTTP alike; a reader 0.25 % of a core in the camera's process at 1080p and 10 pictures a second, 0.6 % at 2160p and 25, and its launcher 0.07 % and 0.17 %. Four streams per camera at once; one more is told `busy`. NVIDIA's `h264_cuvid` and `hevc_cuvid` decode it as they decode a camera.
- A program in Python reads it with PyAV: [docs/agents.md](agents.md#reading-a-stream) has one, and every field of the two lines. Give its pipe `bufsize=0`: a buffered pipe hands FFmpeg 32 kB at a time, which held a camera at 10 pictures a second 0.3 s back. Not on Windows yet; video alone.

## What happened: sara events and sara samples

Every running camera writes down what happens while it happens, from what it is sent anyway: the size of each picture the camera compressed (a picture that is not a key picture is as large as what changed since the one before), the level of the sound it decodes, and its connection; and it compares each key picture with the one before, made small, to see what changed and where. This is the first thing a person or an AI agent asks when it searches a stretch of time ("did anything move at the gate between 2 and 3?"), and what wakes an agent that waits for something to happen; `sara look` then shows what it was (`--zoom` with the event's `region` shows only that part).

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

`--count` answers how many, not what: a line a camera (`gate  motion 5, sound 45  (last 21:06:12)`, or `nothing`), and with `--json` each camera's `counts` by kind and the moment of its `last` record in place of the records themselves. Ask it first when the question is about many cameras or many hours (twelve cameras for an hour were 62 kB of records), then ask for the records of the camera that matters. It answers once, so it does not go with `--follow` or `--wait`.

- **Samples**, one a second: the pictures that came, the bytes of the key pictures and of the others, the loudest sound in that second in dBFS (the RMS level of a sound frame; none without sound), and in a second with a key picture the number of cells that changed in it. A second in which nothing came has 0 pictures. They are the raw numbers: Sara's rule below can be redone from them, and whatever it misses, a program can find in them by a rule of its own. Without `--from`, `sara samples` gives the last minute.
- **Motion** is found two ways, and something that moved is one `motion` event whichever found it; its `found_by` says which: `sizes`, `pictures`, or `both` when they found it at the same time.
- **By sizes**: each second's mean size of the pictures that are not key pictures, without the largest of them (where that leaves five pictures at least; a camera slower than that has its seconds taken whole, with the seconds before added up to five pictures). The baseline is taken from that mean over the last 90 seconds that were not active: not their median but the one 90 % of the way up, and it needs 30 of them before the first event. A second is active above twice the baseline and 300 bytes above it. A mean over a second, not single pictures: some cameras send their pictures in a rhythm of small and large ones (one of the cameras Sara was tried on: 1.6 kB, 4.9 kB, ..., a larger one every 20th) that is no motion, and a camera whose packets come in bursts does not look active; key pictures never count. A baseline of 90 s follows a dawn, when a camera's sizes can rise a hundredfold in twenty minutes. The largest picture is left out and the baseline sits high because cameras also have rhythms of whole seconds: one sends a key picture every 3 s, by turns large and small, then a second of tiny pictures after the large one and seconds of very large ones after the small one; a median fell between the two and the large seconds were called motion every 6 s. One large picture alone is no motion: a thing that moves makes several larger.
- **By pictures**: every key picture (one every 1 to 4 s on most cameras) is decoded, made 64x36 grey and compared with the key picture before it, after a change of the whole picture's brightness is taken out (the light, the camera's exposure, its switch to night). Of its 16x9 = 144 cells, those that differ by 6 levels of 255 on average changed; 1 to 72 changed cells are active, more than half the picture is the light, not motion. This finds motion at a camera that sends a constant bit rate too (its sizes are flat whatever moves), and it says where: the event's `region` is the rectangle around the cells that changed at one of its key pictures, `rx,ry,rw,rh` as `sara look --zoom` takes it, and `region_at` that key picture's moment. The rectangle holds the thing as that key picture shows it and where it was at the key picture before; the end record has the smallest of the event's, and the rectangle is one cell wider on every side than the cells that changed (cut at the picture's edges), so `sara look ID --at REGION_AT --zoom REGION` shows the whole thing and what is around it (a cell is a sixteenth of the picture's width and a ninth of its height); a zoom into the part of that still where it is shows it alone. Each cell remembers the last 4 looks it showed (a look not seen for 30 minutes is forgotten), and a changed cell counts only where its new look is unlike all of them: lights that blink, a screen that alternates, a door that stands open or shut are found the first time each of their looks is seen and are silent after that. Something that comes back to where it stood within 30 minutes, looking as it did then, can be silent too. A cell that changes at most key pictures from the camera's start on (a clock written into the picture) is left out until it is still; one that begins to change later is not (a person at a desk is motion however long). It cannot see what comes and goes between two key pictures, what is smaller than about a cell (a sixteenth of the picture's width), or what fills more than half the picture; the sizes see those. The lamp that lights one corner is a local change and is found like motion there.
- **Where to look: `--motion-area` and `--motion-ignore`**. Some scenes have a place that changes all day and is never what you look for: a string of small blinking lights on a shelf, a screen, a flag. The camera's options `--motion-ignore R` (what changes there is no motion) and `--motion-area R` (motion is looked for there only) take a region `R` = `rx,ry,rw,rh`, ratios of the picture as `--zoom` and an event's `region` have them; each may be given several times, and an ignored region wins over an area. A region holds the cells whose centre lies inside it (one too small for any centre holds the cell its own centre is in). They choose which of the changed cells count, after everything above: the light is still judged on the whole picture (a lamp switched on is not motion in a small area), and each cell still remembers its looks. An event's `region` may reach one cell into an ignored region: it says where to look. Motion found by sizes alone (no `region`) is not affected, and neither are recordings, sound and the connection's events. The recipe: find the place in the events that are not motion (`sara events ID --json`, their `region`) or by eye; see what a region holds with `sara look ID --zoom R`; put `--motion-ignore R` into the camera's `opts` in `cameras.ini`; `sara restart ID`. The camera's log says how many of the 144 cells it watches, and `sara cameras --json` lists the regions. To try a region before that, replay a recording with it: `tools/picture_replay.py FILE --ignore R` (below). The limit, in plain words: what moves only inside an ignored region makes no event. At a camera with a string of blinking lights on a shelf (a tenth of the picture), 21.9 hours of its recordings replayed made 461 motion events (the camera itself had written 467 in those hours), 442 of them wholly in the shelf's 12 cells; with `--ignore` on the shelf 19 were left. The 4 events of more than one key picture that reached outside the shelf stayed as they were; the 5 that lay wholly in front of it were gone.
- An event begins at the first active second or key picture and ends five seconds after the last (one and a half key picture intervals where that is longer). The record of its end says when it began and ended, `found_by`, the `region` and `region_at` (where pictures found it), the largest second as a multiple of the baseline, the pictures and bytes of the active seconds, the active key pictures, and the baseline in bytes.
- **A level that stays** (the light goes on and stays): twenty seconds in a row, the last of them active, whose means are within 1.5 times of each other are the picture now: the event ends where they began, and they are the baseline. **A change that stays and keeps moving** is cut after five minutes (`"more": true`), and the baseline is then learned from the last minute.
- **What it costs**: comparing key pictures decodes one picture every key picture interval on a thread of its own; the camera's window, recording and memory never wait for it (a key picture that comes while the last is still being compared is skipped, and `sara status` counts them). Where the camera is decoded anyway (a window shows it, a recording encodes it), its own decoded key pictures are used and no second decoder runs. On a 24-core PC it cost a 1080p H.264 camera 0.8 % of a core and a 2160p HEVC camera 2.7 % (a key picture every 2 s), and no memory worth naming. `SARA_MOTION_PICTURES=0` switches it off: motion is then found by sizes alone and the samples' changed cells are none.
- **Sound**: a sound frame is active 12 dB above the room's own level (the median of each second's loudest frame over five minutes, which it needs 30 seconds of) and above -50 dBFS; two active frames within a second begin a `sound` event, which ends as a motion event does, with the loudest frame and the room's level in dBFS. The level comes from the sound Sara decodes anyway; G.711, most cameras' sound, is decoded with everything else.
- **`lost`** says why the connection went or the camera could not be reached, once for a loss however many attempts fail after it; **`back`** says when the first packet came again and how long it was gone.
- **Begin and end are two records.** `--follow` and `--wait` print a `begin` as soon as it is written (by sizes when the first active second is over, by pictures some milliseconds after the key picture), so whoever waits is woken when it begins; a search prints an event once, by its end, and an event that has not ended by its begin. A program reads the keys it knows and leaves the others: later versions add to the records. Every field of a record is in [docs/agents.md](agents.md#sara-events).
- **A camera that sends key pictures only** (MJPEG) has no motion by sizes; a camera whose codec this build decodes only on a GPU (AV1) has none by pictures.
- The constants can be set for all cameras in the environment (`[env]` in `cameras.ini`): `SARA_MOTION_RATIO` (2), `SARA_MOTION_FLOOR` (300 bytes), `SARA_MOTION_BASE_S` (90), `SARA_MOTION_BASE_Q` (0.9; 0.5: the median), `SARA_MOTION_CELL_LEVEL` (6), `SARA_QUIET_S` (5), `SARA_EVENT_MAX_S` (300), `SARA_SOUND_DB` (12), `SARA_MOTION_PICTURES` (0: no key picture is compared) and `SARA_MOTION_LOOKS` (4; 0: a cell remembers no looks). `tools/motion_replay.py` runs the rule over the samples cameras wrote, with other constants if asked (`--ratio`, `--floor`, `--base-s`, `--base-q`, `--steady-s`, `--quiet`; `--plain` for the size rule before 2026-12-12), and prints the events per camera and hour: what a change would have done, without running the cameras again. Samples written by an older Sara have no largest picture; the tool says so and their seconds count by the plain mean.
- `tools/picture_replay.py FILE` runs the rule by pictures over a video file of your own (a recording, a capture of `sara stream`, any file FFmpeg opens) and prints the motion events it makes of the file's key pictures, one a line (`--json`: as `sara events --json` gives them): what a camera would have written had it sent that video. Before relying on the rule at a camera, record a stretch of what it sees and replay it: a thing it calls motion again and again that is not, or something it misses, shows there. `--start WHEN` gives times as moments, `--cells` prints every key picture's changed cells, `--looks`, `--alike`, `--forget`, `--pad`, `--cell-level` and `--quiet` try other constants, `--old` the rule before cells remembered their looks, `--area R` and `--ignore R` a camera's `--motion-area` and `--motion-ignore`. Several files (a camera's recordings, in the order given) are replayed as one camera that ran through them: the cells' looks and an open event go on from one file to the next, and the times are moments, from each file's `date` tag (Sara's recordings have one). `--sizes` adds the rule by sizes, from the file's packets, and `--sizes-only` runs it alone without decoding anything (minutes of video in seconds), with the size rule's options as `tools/motion_replay.py` takes them. So: samples a camera wrote -> `motion_replay.py`; a video file -> `picture_replay.py`, both signals.
- **In memory and on disk**: every camera keeps the last hour in memory, which costs nothing worth naming (about 5 µs a packet on a 24-core PC). `--events` (in the camera's `opts`) writes it to disk as well, into `events/NAME/` (in Sara's data folder, under `--output-dir` where one is given; `--events-dir DIR` names the folder and implies `--events`): `YYYY-MM-DD.samples.jsonl`, one line a minute with arrays of 60, and `YYYY-MM-DD.events.jsonl`, one line a record. The files are this user's own, and days older than `SARA_EVENTS_DAYS` (30) are removed by the camera, or by the camera's [keep rule](#how-long-footage-stays-sara-keep) where it has one by days. They answer when the camera is not running; for a running camera without `--events`, `sara events` and `sara samples` ask the camera for its last hour. `--follow` and `--wait` read the files and need `--events`.
- `sara status` counts the last hour's events under each camera (`events of the last hour: motion 3 sound 1 lost 0 (on disk)`). When a write into the events folder fails (a full disk, a folder that refuses), the camera goes on in memory alone and the line says so until the camera is started again: `(NOT on disk: FILE: Permission denied)`.
- A search gives the newest 50 records per camera (`--limit N` for more or fewer); the reply says how many there were, and its hint is the command that gives the ones before.

## Notes from programs and agents: sara note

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
- **Over HTTP** only where you started `sara serve --notes` ([above](#over-the-network-sara-serve)): that is your decision, since the token then lets its holder write. `SARA_NOTES_PER_S` (10) changes the rate for all cameras.

### What the camera itself detects: --camera-events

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

## A detector beside Sara: examples/detector

Object detection, plate reading and any other model live outside Sara, as programs of their own that use its commands: they read a camera's pictures from `sara stream` and write what they found with `sara note`, and every other program and AI agent then finds it with `sara events`. A model keeps its own licence, libraries and GPU, changes as fast as it likes, and can crash or be restarted while Sara goes on recording; the camera keeps one connection, Sara's.

[examples/detector](../examples/detector/) is that shape in one file (Python, PyAV and numpy): it reads the stream as the manual says a reader must (the first and last line, every end and what to do after it, SIGINT and SIGTERM), finds "something changed here" with a stand-in for a model (the grey difference between pictures a few tenths of a second apart), and writes one note per thing, not per picture, with the moment and the region `sara look --at T --zoom REGION` shows it with. Its README says where a real model goes (one function), how an agent reads the notes, and what a real detector adds (a tracker, a rate, its own log).

```
venv/bin/python examples/detector/detector.py gate --dry      # print the notes it would write
sara events gate --kind change                               # the notes it wrote
```

## How long footage stays: sara keep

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

## Where Sara keeps your files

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

### Window places

Per camera (keyed by a hash of the `-i` URL): window geometry and the zoom region. They are written within 2 s of every move, resize or zoom change, and once more when the window closes, on Ctrl-C and on `sara stop`. A fullscreen or maximized window keeps its normal place on record, and a camera reconnect never changes the zoom. When a monitor is unplugged or drops out while asleep, the windows keep their places on record and go back once the monitor returns (unless you moved them meanwhile); a remembered place that is on no screen (its monitor is not connected, or the monitors were rearranged) opens on the nearest screen. A place is a place on its monitor: when that monitor's corner moves among the screens while Sara runs (a laptop's lid closed beside a second monitor, which then begins at 0,0; monitors arranged anew), the window stays where it is on that monitor and the numbers on record follow it, and a window whose monitor has gone waits where the system puts it until that monitor is back, also when its numbers now lie on another monitor. A layout (`sara layout save`) is a named snapshot of these values in `layouts/NAME.json`.

| OS | Location |
|---|---|
| Linux, macOS | `~/.config/sara/windows/<hash>.conf`, one file per camera window |
| Windows | `%APPDATA%\sara\windows\<hash>.conf` |

`sara serve`'s token is `serve-token` in the same folder (`~/.config/sara`, `%APPDATA%\sara`), readable by you alone; [`sara keep`](#how-long-footage-stays-sara-keep)'s rules are `keep.json` there, and the files it removed are listed in `keep.log`.

One file per window, because windows that close at the same moment (`sara stop`, a logout) must not wait for one another: Qt retries a shared settings file's lock with sleeps doubling from 0.1 s to 5 s, and thirteen windows closing on one file took up to 45 s to exit.

Resolved shortcut URLs (`onvif://`, `hik://`, `dahua://`, `xmeye://`, `reolink://`, `axis://`: [Camera brands](#camera-brands)) are cached for one day in `uri_cache.json` in Sara's cache folder (above), without the password. Only URLs built from the device's own answer are cached (`tapo://` and `unv://` need no cache), and a camera that gives no picture three times in a row is asked again. A password may contain `@` (`user:pa@ss@ip` works) or be percent-encoded.

Everything Sara and the launcher write (recordings, snapshots, logs, layouts, the pid file, the settings file) is created readable by you only (umask 077 on Linux and macOS): footage and logs are private on a shared machine. Files from older versions keep their permissions; `chmod -R go-rwx` on the folders `sara paths` lists tightens them. If another account or a service (Samba, a media server, backups) reads the recordings, set `SARA_UMASK = 022` in `[env]` (and in the shell that runs `./sara`). Keep `cameras.ini` at `chmod 600`; the launcher warns when others can read it.

## Environment variables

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
| `SARA_WHEEL_INVERT` | `1` reverses the wheel's zoom direction (default: pushing the wheel away zooms in) |
| `SARA_MIN_RECORD_INTERVAL` | the shortest `--record-interval` in seconds (default 60; the test suite lowers it) |
| `SARA_MAC_SELF` | `0`: on macOS 15 and later `sara start` and `sara record` start the cameras as before December 2026, as processes the Terminal (or the ssh login) answers for. macOS then asks nothing about Python and the local network, and every camera loses the network for good when that Terminal quits. Without it each camera answers for itself, as a copy of Python's application signed so that macOS can match it to the user's answer: allowed once under Privacy & Security, Local Network, the wall outlives Terminal ([install guide](install.md#macos)) |
| `SARA_KEEP_AWAKE` | `0`: Sara does not ask the system to stay awake. Without it a computer does not go to sleep by itself while a camera records or streams; the lid and the menu's Sleep sleep it either way (see [Recording](recording.md#starting-and-stopping)) |
| `SARA_UMASK` | permissions for new files, octal (default `077`: this user only; `022` lets other accounts read recordings and logs) |
| `SARA_AV_LOG` | FFmpeg's own log threshold, raw: `panic fatal error warning info verbose debug trace quiet` (default: matched to `-l`, with known noise demoted; see Logs) |
| `SARA_WM_IPC` | `0`: on sway and Hyprland do not place the window through the compositor's IPC; the compositor then tiles it unless window rules place it |
| `QT_QPA_PLATFORM` | `offscreen` is set automatically for `--headless`; on a Wayland session Sara sets `xcb` (XWayland) itself, over any value the desktop exports; in `[env]`, `wayland` asks for a native window |
| `SARA_QT_PLATFORM` | the window's Qt platform on a Wayland session (`wayland` = native); the launcher sets it from `QT_QPA_PLATFORM` in `[env]`, set it yourself when running `python -m sara.camera` directly |

## Logs

`-l` sets the level: `CRITICAL ERROR WARNING INFO VERBOSE DEBUG TRACE` (or a number). `INFO` shows connections, decoder/encoder choices and saved files; `DEBUG` adds the FFmpeg negotiation; `TRACE` adds ONVIF SOAP bodies, XMeye DVRIP packets and audio device lists.

FFmpeg's own messages come through at the matching level: its FATAL at `CRITICAL`, ERROR at `ERROR`, WARNING at `WARNING`, INFO at `INFO` and `VERBOSE`, VERBOSE at `DEBUG`, DEBUG at `TRACE`. A few that FFmpeg writes for every live camera are demoted to `DEBUG` (the errors of joining a stream between two keyframes, `non-existing PPS` / `no frame!` and their H.265 equivalents; the private NAL units some cameras send; the AAC encoder's statistics and FLV's header warnings on close) and the one-line-per-NAL-unit output is dropped; the list, with the source of each, is `AV_NOISE` in `logsync.py`. `SARA_AV_LOG=verbose` (or `panic … trace`, `quiet`) sets FFmpeg's threshold directly and switches those rules off, for a bug report. Passwords and stream keys are masked in every log line, traceback and launcher output (`user:***@`, `password=***`, the last part of an `rtmp://` URL, SRT passphrase and streamid). `sara start` and `sara record` write each camera to `ID.log` in the logs folder ([where](#where-sara-keeps-your-files)).
