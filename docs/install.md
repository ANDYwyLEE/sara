# Installation

Three steps on every system: a few system packages, a Python environment (`venv`) with `pip install -e .`, and your cameras in `cameras.ini`. Sara needs **Python 3.12 or newer** and nothing else: the `av` package from PyPI ships its own FFmpeg, and the GPU is used through the driver you already have.

- [Linux](#linux): Ubuntu, Debian, Mint, Fedora, RHEL/Rocky/Alma, openSUSE, Arch
  - [Graphics cards on Linux](#graphics-cards-on-linux): NVIDIA, Intel, AMD
  - [Wayland, WSL2, servers](#wayland-wsl2-servers)
  - [Older systems and machines](#older-systems-and-machines)
- [Raspberry Pi and other arm64 boards](raspberry-pi.md)
- [Windows](#windows)
- [macOS](#macos); macOS 10.15 has [a page of its own](macos-catalina.md)
- [Updating](#updating)
- [What the PyPI FFmpeg can do](#what-the-pypi-ffmpeg-can-do), and when to [build your own](custom-ffmpeg.md)
- [What has run on real hardware](#what-has-run-on-real-hardware)

After the install, `sara doctor` looks at the machine and says what is missing. `pip install -e .` also makes the command `sara` in the venv (`venv/bin/sara`, Windows `venv\Scripts\sara`), the same as `./sara` in the folder; `ln -s "$PWD/venv/bin/sara" ~/.local/bin/sara` calls it from anywhere.

## Linux

Ubuntu 24.04 and 26.04, Debian 13, Linux Mint 22:

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-dev build-essential portaudio19-dev \
    libgl1 libegl1 libglib2.0-0 libdbus-1-3 libfontconfig1 libxkbcommon-x11-0 libxcb-cursor0 \
    libxcb-icccm4 libxcb-keysyms1 libxcb-shape0

git clone https://github.com/ANDYwyLEE/sara.git && cd sara
python3 -m venv venv && . venv/bin/activate         # 24.04: Python 3.12, 26.04: 3.13/3.14 - same av wheel
pip install -U pip && pip install -e .

python -m sara.camera --help
./sara find                                 # looks for your cameras and writes cameras.ini
./sara start                                # a window per enabled camera; ./sara -h lists the commands
```

To write `cameras.ini` by hand instead of `./sara find`: `./sara init` copies the example. Its `opts` line under `[defaults]` is for an NVIDIA card: take the line for your machine in its place (the file has one for each; on a [Raspberry Pi](raspberry-pi.md#which-options) `opts = --opengl`), then put your cameras in ([user guide](user-guide.md#the-launcher-sara)).

**Other distributions**: the same steps, with these packages in place of the two `apt` lines.

- **Fedora**

  ```bash
  sudo dnf install -y git python3 python3-devel gcc portaudio-devel mesa-libGL mesa-libEGL \
      glib2 dbus-libs fontconfig libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-keysyms
  ```
- **RHEL 10, Rocky Linux 10, AlmaLinux 10**: Fedora's packages, with EPEL for PortAudio's headers.

  ```bash
  sudo dnf install -y epel-release
  sudo dnf install -y git python3 python3-devel gcc portaudio-devel mesa-libGL mesa-libEGL \
      glib2 dbus-libs fontconfig libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-keysyms
  ```
- **RHEL 9, Rocky Linux 9, AlmaLinux 9**: `python3` there is 3.9, so Python 3.12 by name, and `python3.12 -m venv venv` in place of `python3 -m venv venv`.

  ```bash
  sudo dnf install -y epel-release
  sudo dnf install -y git python3.12 python3.12-devel gcc portaudio-devel mesa-libGL mesa-libEGL \
      glib2 dbus-libs fontconfig libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-keysyms
  ```
- **openSUSE Tumbleweed and Leap 16**

  ```bash
  sudo zypper install -y git python3 python3-devel gcc portaudio-devel Mesa-libGL1 Mesa-libEGL1 \
      libglib-2_0-0 libgthread-2_0-0 krb5 libdbus-1-3 libfontconfig1 libxkbcommon-x11-0 \
      libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0
  ```
- **Arch Linux** (Manjaro and EndeavourOS take the same packages)

  ```bash
  sudo pacman -Syu --needed git python base-devel portaudio libglvnd glib2 dbus fontconfig \
      libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-keysyms
  ```

**Which Python**: 3.12 or newer, whatever the distribution calls it. Ubuntu 24.04, Mint 22 and RHEL 10 have 3.12, Debian 13, openSUSE and Raspberry Pi OS 13 have 3.13, Ubuntu 26.04, Fedora and Arch have 3.14; 3.15 works as well.

- **Debian 12, Ubuntu 22.04, Linux Mint 21** (their `python3` is 3.11 or 3.10): the `apt` lines above, and a newer Python from [uv](https://docs.astral.sh/uv/), which puts it into the home folder and leaves the system's Python alone:

  ```bash
  sudo apt install -y curl
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ~/.local/bin/uv venv --seed --python 3.13 venv && . venv/bin/activate     # in place of the `python3 -m venv venv` line
  ```

  Then `pip install …` and the rest as above. On Ubuntu 22.04 the deadsnakes PPA is another way: `sudo add-apt-repository ppa:deadsnakes/ppa`, then `python3.12 python3.12-venv python3.12-dev` in place of the three `python3…` packages, and `python3.12 -m venv venv`. A venv made with an older Python is answered by `pip` with `Package 'sara' requires a different Python` and by `./sara` with `Sara needs Python 3.12 or newer`.

**What the packages are for.** PyAudio has no Linux wheel and is compiled during `pip install`: hence the compiler, Python's headers and PortAudio's (without them: `No such file or directory: 'x86_64-linux-gnu-gcc'`). The `lib…` packages are what Qt loads at run time; a desktop has most of them, a server or a container does not (`ImportError: libglib-2.0.so.0`, or `Could not load the Qt platform plugin "xcb"`). `sara doctor` names a library that is missing.

### Graphics cards on Linux

Every card draws Sara's windows (`--opengl`). To let it decode and encode the video as well:

| card | `--accel` | what it needs |
|---|---|---|
| NVIDIA | `cuda` | NVIDIA's own driver, **570.0 or newer** for recording with it (an older one records on the CPU). The CUDA toolkit is not needed |
| Intel, 11th generation and newer | `qsv` | two packages, below |
| Intel before that, and AMD | `vaapi` | a [custom FFmpeg](custom-ffmpeg.md): the wheel has no VA-API |
| none, or none of these | leave it out | nothing: the CPU decodes |

`cameras.example.ini` has a preset line for each. Where `sara find` makes `cameras.ini`, it picks `cuda` on a machine with NVIDIA's driver, and else no `--accel` on Linux: the other two are yours to choose, once their packages are there.

- **NVIDIA**: Ubuntu 26.04 ships a driver that is new enough; on 24.04 pick `nvidia-driver-570` or newer rather than the 535 or 550 series. With an older one the log says `The minimum required Nvidia driver for nvenc is 570.0`.
- **Intel**: the driver with the encoders, and the Quick Sync runtime:

  | | |
  |---|---|
  | Ubuntu, Debian (non-free) | `sudo apt install intel-media-va-driver-non-free libmfx-gen1.2` |
  | Fedora | `sudo dnf install intel-media-driver intel-vpl-gpu-rt`, the driver from RPM Fusion's nonfree repository |
  | openSUSE | `sudo zypper install intel-media-driver libmfx-gen1_2` |
  | Arch | `sudo pacman -S intel-media-driver vpl-gpu-rt` |

  It has to be these builds: Ubuntu's plain `intel-media-va-driver` and Fedora's own `libva-intel-media-driver` lack the encoders. `sara doctor` lists the Intel GPU, says whether Quick Sync starts, and names the packages for your distribution. On a GPU older than the 11th generation the packages install and no session starts (`Error creating a MFX session: -9`): that GPU takes `--accel vaapi`. An integrated Intel GPU beside an NVIDIA card can decode and record while the NVIDIA card draws the desktop. `--gpu` and `SARA_GPU_DEVICES` do not apply to Quick Sync.
- **AMD, and older Intel GPUs**: `--accel vaapi` decodes and records through the VA driver that is part of Mesa, at a small part of what the CPU would take. Without `--gpu`, Sara takes the first GPU that is not an NVIDIA card. On an older Intel GPU the choice of VA driver decides whether it pays: [custom build, notes](custom-ffmpeg.md#linux-ubuntu-2604-nvidia--srt--vaapi).

### Wayland, WSL2, servers

- **Wayland** needs nothing set up. Sara's windows run under XWayland, where GNOME, KDE and Xfce let them place themselves; on sway and Hyprland Sara places them through the compositor. Each desktop in detail: [user guide, Wayland](user-guide.md#wayland).
- **WSL2**: the Ubuntu lines as they are; windows go through WSLg. Mesa may draw with its software renderer there (`sara doctor` says so): `GALLIUM_DRIVER = d3d12` in the `[env]` section of `cameras.ini` makes it use the GPU. Quick Sync and VA-API cannot decode under WSL; Sara on Windows itself ([below](#windows)) decodes on any GPU.
- **A server without a desktop**: `sara record` (or `--headless`) needs no display. NVIDIA works from any login; an Intel or AMD GPU is opened through `/dev/dri/renderD*`, which an ssh login or a service may not: put the user in its group (`sudo usermod -aG render $USER`, then log in again). `sara doctor` says when a GPU is closed to the user.

### Older systems and machines

- **Older systems** (a C library before glibc 2.34: Debian 11, Ubuntu 20.04, RHEL 8): `pip install -e .` takes by itself the newest PySide6 that has a wheel for them, 6.9.3, with a Python from uv as above (RHEL 8 has `python3.12` by name, and takes RHEL 9's package line). Where `pip` would compile a package, `pip install --prefer-binary -e .` takes the newest wheel instead. On arm64 the limit is glibc 2.39, and `pip` takes PySide6 6.8.0.2 ([arm64](raspberry-pi.md)). It worked on Debian 11, Ubuntu 20.04 and Rocky Linux 8 in November 2026; most of these systems are past their support, and so is this.
- **A CPU without SSE4.2** (Intel before the Core i series, Atoms before 2013, AMD before the FX series; `grep -c sse4_2 /proc/cpuinfo` prints 0): the newest wheels of PySide6 and numpy are built for a newer CPU and end with `Illegal instruction`. Sara looks before it imports them and names what to install instead: `pip install PySide6_Essentials==6.9.3 numpy==2.3.5` after `pip install -e .` (for Python up to 3.13). One thread may be too little for a camera's stream there: [Performance tips](troubleshooting.md#performance-tips).
- **An old NVIDIA card** (GeForce 8 to 300 series, ION; NVIDIA's driver for them ended with the 340 series): `--accel cuda` is not for these cards, and Sara says so once and decodes on the CPU. The card can still decode H.264 through VA-API or VDPAU with a [custom FFmpeg](custom-ffmpeg.md) (`libva-dev` and `libvdpau-dev` installed before it is built). Tried on an NVIDIA ION of 2010:
  - **on `nouveau`** the card needs its video firmware: the nouveau project's [VideoAcceleration](https://nouveau.freedesktop.org/VideoAcceleration.html) page has the steps. `vainfo` then lists `VAProfileH264High`, and `--accel vaapi` or `--accel vdpau` decode; without the firmware the log has `No support for codec h264 profile 77`.
  - **on NVIDIA's 340.108 driver**, which no distribution of today packages, `--accel vdpau` decodes; there is no VA-API with it.

  Expect little: `--accel vaapi` on `nouveau` took a quarter less CPU than software decoding for one 1080p camera at 10 fps, a second camera or one at 25 fps is beyond the card, and with a newer Mesa (Debian 13) its decoders opened only at times. Where one of the two fails, the other is worth a try; Sara decodes on the CPU meanwhile. VDPAU needs an X display and refuses a full-range stream (`Unsupported sw format: yuvj420p`). There is no encoder: recordings go through `libx264`.

## Windows

### Option A: python.org CPython and PyPI wheels (recommended)

```bat
git clone https://github.com/ANDYwyLEE/sara.git
cd sara
py -3.13 -m venv venv
venv\Scripts\activate
python -m pip install -U pip
pip install -e .
python -m sara.camera --help
sara find
sara start
```

`sara find` looks for your cameras and writes `cameras.ini`; by hand it is `sara init`, then the `opts` line for your graphics card under `[defaults]`. `sara.bat` uses the venv by itself, so `sara start` works later from a plain command prompt without activating it.

- **Use Python 3.13, not the newest.** PyAudio has Windows wheels for Python 3.8 to 3.13; with a newer Python `pip` tries to compile it and stops at `Microsoft Visual C++ 14.0 or greater is required`. Get 3.13 from python.org, with `py install 3.13` or `winget install Python.Python.3.13`; a plain `py -m venv venv` would take the newest Python on the machine.
- **`python -m pip`, not `pip`, for pip itself**: on Windows a running `pip.exe` cannot replace itself, and the script would end there.
- **Which `--accel`**: `cuda` for an NVIDIA card, `qsv` for an Intel GPU, `d3d11va` for an AMD one or any other. All need nothing but the card's driver, and the matching encoder records (`h264_nvenc`, `h264_qsv`, `h264_amf`). `dxva2`, `d3d12va` and AMD's own `amf` are there too; what does not open falls back to software.
- **On an NVIDIA card not `d3d11va`**: its Direct3D 11 driver keeps the CPU busy while each picture is copied, several times what `cuda` or `dxva2` take. `sara doctor` says so where a `cameras.ini` asks for it.
- **Two GPUs in one PC**: without `--gpu`, the Direct3D ways decode on the GPU of the main display. `--gpu N` names another: for `d3d11va` and `d3d12va` N counts the GPUs as `sara doctor` lists them, for `dxva2` the monitors, for `cuda` and NVENC the NVIDIA cards. An index that does not open is answered with GPU 0, and the log says so. `amf` works on an AMD GPU without a monitor too.
- **Without a desktop** (ssh, a service) `qsv`, `d3d11va` and `d3d12va` still decode, and Quick Sync and AMF still record; `dxva2` needs a desktop session.

### Option B: MSYS2 UCRT64

MSYS2's Python cannot use PyPI binary wheels, so `av` is compiled against MSYS2's own FFmpeg package (which ships NVENC, QSV, AMF and SRT):

```bash
pacman -Syu      # a fresh MSYS2 first: twice, the first run updates the core and closes the window
pacman -S --needed git make pkgconf \
    mingw-w64-ucrt-x86_64-{gcc,python-pip,python-wheel,cython,python-setuptools,python-numpy,python-requests,portaudio,pyside6,python-pyopengl,ffmpeg}
cd sara
python -m venv --system-site-packages venv && . venv/bin/activate
pip install xmltodict filelock PyOpenGL_accelerate
pip install --no-binary av av --no-cache-dir
```

Create the venv as `venv` itself: `./sara` runs `venv/bin/python`, and MSYS2's `ln -s` copies a directory (unless `MSYS=winsymlinks:nativestrict`), so a `venv` linked to another venv before the `pip install`s would lack everything installed after.

PyAudio's `setup.py` takes every Windows Python for one built with Microsoft's compiler and gives gcc its settings (`gcc: error: /MT: linker input file not found`). One line keeps them for those Pythons; MSYS2's gcc finds PortAudio in `/ucrt64` by itself:

```bash
pip download pyaudio --no-binary :all: --no-deps && tar xzf PyAudio-*.tar.gz && cd PyAudio-*/
sed -i "s/sys.platform == 'win32':/sys.platform == 'win32' and 'MSC' in sys.version:/" setup.py
pip install --no-build-isolation . && cd ..
pip install --no-deps -e .       # Sara itself; its packages are MSYS2's and the ones above, which pip would look for on PyPI
```

**Smart App Control stops this option.** A fresh Windows 11 has Smart App Control in evaluation mode and may switch it on by itself; from then on Windows loads only program files that are signed or widely known, and MSYS2's are not signed. On the test PC that happened nine days after the install: every camera ended with `ImportError: DLL load failed while importing QtCore: An Application Control policy has blocked this file` (PySide6, numpy and the compiled `av` alike), and MSYS2's own `sleep` with `Permission denied`. Option A ran on with it on. `sara doctor` shows the state in its OS line (`Smart App Control evaluation`, `on`) and says on MSYS2 what is coming. It is switched off in Windows Security, under App & browser control.

## macOS

| your macOS | |
|---|---|
| 14 Sonoma or later, Intel or Apple Silicon | the lines below as they are |
| 11 Big Sur, 12 Monterey, 13 Ventura | the same lines: `pip` takes the newest PySide6 that this macOS can run |
| 10.15 Catalina | the lines up to the venv, then a script in place of `pip`: [macOS 10.15 Catalina](macos-catalina.md) |

```bash
xcode-select --install                         # 1. Xcode's command line tools (the compiler, git), from Apple
xcode-select -p                                #    when that is done: /Library/Developer/CommandLineTools
# 2. MacPorts, a separate install: its .pkg for your macOS version from https://www.macports.org/install.php, opened
export PATH=/opt/local/bin:/opt/local/sbin:$PATH   # MacPorts' folder: `port` and `python3.12` are there
sudo port selfupdate && port version          # MacPorts' list of ports brought up to date; it says its version
sudo port install portaudio python312          # MacPorts (any python3xx >= 3.12)
git clone https://github.com/ANDYwyLEE/sara.git && cd sara
python3.12 -m venv venv && . venv/bin/activate
pip install -U pip
CFLAGS="-I/opt/local/include" LDFLAGS="-L/opt/local/lib" pip install -e .   # PyAudio builds against MacPorts' PortAudio
python -m sara.camera --opengl --accel videotoolbox -i rtsp://...
./sara find                    # writes cameras.ini with the macOS preset; or ./sara init and take that preset under [defaults]
./sara start                   # ./sara -h lists the commands
```

- **MacPorts and the `PATH`.** `xcode-select --install` opens a window and downloads Apple's tools; the next line is for when that is done. MacPorts has an installer of its own for every macOS version, and puts everything into `/opt/local`. The `export` line makes `port` known in the window it is typed in, and the install needs no more: Sara runs from its venv afterwards. For `port` in every new window: `echo 'export PATH=/opt/local/bin:/opt/local/sbin:$PATH' >> ~/.zprofile`.
- **On macOS 11** make the venv with `python3.12`, as above: the PySide6 for it (6.7.3) is for Python up to 3.12.
- **What VideoToolbox accelerates** is decided by the Mac: H.264 on every one, HEVC on Apple Silicon and on Intel Macs from 2016 on. The log says `HW decoder:` or `software decoder`. On an older Mac HEVC is decoded by the CPU, in a process of macOS's own (`VTDecoderXPCService`) beside Sara's.
- **"python3.12" would like to find devices on the local network** (macOS 15 and later): allow it, or no camera answers and the windows say `Unreachable: … No route to host`. macOS asks once; the switch is under System Settings, Privacy & Security, Local Network. The question names Python and not Terminal because `sara start` starts every camera as a process that answers for itself, so that the wall plays on when Terminal is quit. For that it keeps a small signed copy of Python's application under `~/Library/Caches/sara`; `SARA_MAC_SELF=0` starts the cameras the old way, and they lose the network when their Terminal ends ([troubleshooting](troubleshooting.md#connection-and-decoding)).
- **"Do you want the application "python3.12" to accept incoming network connections?"** (the firewall): Allow and Deny both do. Only `sara find` gets such packets, and it finds the same cameras either way; windows, recording and streaming only connect out.
- **The Dock** shows one Sara icon per open window, since every camera is a process of its own; their name there is Python, the program that runs them.

## Updating

```bash
cd sara && git pull
. venv/bin/activate && pip install -e .
```

**From a Sara before 2026-12-19**, which kept `cameras.ini`, the logs, layouts, events and recordings in its own folder: Sara now keeps them in the places of your system (the user guide's [Where Sara keeps your files](user-guide.md#where-sara-keeps-your-files)) and no longer looks in its folder. Stop the cameras, then move `cameras.ini` by hand to where `sara paths` says, and whatever else you want to keep (`layouts/`, `videos/`, `events/`) to the places it names for them; until `cameras.ini` is there, Sara says where it goes. A folder option in `cameras.ini` with a relative path (`--recording-dir rec`) is now under the data folder: write it as a full path to keep the folder it named.

**From Nova, the name before 2.0**: the same two lines, in the folder you have (it may keep its name `nova`; the command in it is `./sara` afterwards). Your settings and the windows' places come along by themselves, and variables named `NOVA_…` are still read; the [changelog](../CHANGELOG.md) entry of 2026-12-13 lists the few things to rename by hand.

The second line is the same on every system (it takes a package that is new in `pyproject.toml`, and the newest PySide6 a macOS 11 to 13 can run). On macOS 10.15, run `tools/catalina/macos-catalina.sh` again: it installs what is new and skips what it has built.

`pyproject.toml` names for each package the lowest version that has run, not a pin: `pip` takes the newest release that has a wheel for the system (`sara doctor` lists what was taken). `pip install -U av` takes a newer FFmpeg. A source-built `av` (MSYS2, [custom FFmpeg](custom-ffmpeg.md)) is kept by `pip install -e .`, and replaced with the newest wheel by `pip install -U`: build the new release from source instead.

## What the PyPI FFmpeg can do

The `av` wheel bundles its own FFmpeg (9.0.2 in `av` 19.0.1 and 19.0.2), so nothing below depends on the distribution's ffmpeg package. One wheel per platform serves Python 3.12 and newer.

| included in the wheel | not included |
|---|---|
| `h264_nvenc`, `hevc_nvenc`, `av1_nvenc`, `*_cuvid` (NVIDIA decode/encode) | SRT protocol (`srt://`) |
| `*_qsv` via libvpl (Intel), `*_amf` (AMD) | VAAPI (Intel/AMD on Linux without NVIDIA) |
| libx264, libx265, libsvtav1, libvpx, aac, opus | `drawtext` filter (no libfreetype) |
| rtmps / https / tls (gnutls) | anything newer than the wheel's FFmpeg |
| VideoToolbox on macOS: hwaccel decode plus `h264_videotoolbox`, `hevc_videotoolbox`, `prores_videotoolbox` encoders (in the wheel since `av` 12.3.0, July 2024; verified on CI) | |

Verify your own installation:

```bash
python -c "import av; from av.codec.hwaccel import hwdevices_available as h; print(h()); \
  print(sorted(n for n in av.codecs_available if any(k in n for k in ('nvenc','cuvid','qsv','amf','videotoolbox','vaapi'))))"
python -c "import av; av.open('srt://127.0.0.1:1', timeout=0.3)"    # 'Protocol not found' = no SRT
```

If you need SRT or VAAPI, build FFmpeg yourself: [custom-ffmpeg.md](custom-ffmpeg.md).

## What has run on real hardware

Every combination below was run with real cameras, most of them recording several at once; anything not listed has only been through the tests on GitHub's runners, which have no GPU. The Linux package lines above are also run as written, each week, in a fresh image of every distribution named there.

| system | GPU | install | decoding (`--accel`) | recording |
|---|---|---|---|---|
| Ubuntu 26.04 | NVIDIA RTX 4090 (drivers 595, 615 and 620), RTX 4060 (driver 615) | wheel | `cuda` | `h264_nvenc`, `hevc_nvenc`, `av1_nvenc` |
| Ubuntu 26.04 | Intel UHD 770 (13th generation) | wheel + two packages | `qsv` | `h264_qsv`, `hevc_qsv` |
| Ubuntu 26.04 | Intel UHD 770 | [custom FFmpeg](custom-ffmpeg.md) | `vaapi` | `h264_vaapi`, `hevc_vaapi` |
| Ubuntu 26.04 | AMD Radeon (Ryzen 9 9955HX, Mesa 26) | [custom FFmpeg](custom-ffmpeg.md) | `vaapi` | `h264_vaapi`, `hevc_vaapi` |
| Ubuntu 26.04, a GNOME login on Wayland | AMD Radeon Vega 8 (Ryzen 5 3550H, 2019; Mesa 26) | wheel; [custom FFmpeg](custom-ffmpeg.md) | software with the wheel; `vaapi` for H.264 and HEVC cameras | `libx264`; `h264_vaapi`, `hevc_vaapi` |
| Ubuntu 26.04, a GNOME login on Wayland | Intel UHD Graphics 600 (Celeron J4125, 2019) | wheel; [custom FFmpeg](custom-ffmpeg.md) with the `i965` VA driver | software with the wheel; `vaapi` for H.264 and HEVC cameras | `libx264`; `h264_vaapi`, `hevc_vaapi` |
| Windows 11 | Intel UHD 620 (8th generation; drivers of 2020 and 2022) | Option A and Option B | `qsv`, `d3d11va`, `dxva2`, `d3d12va` | `h264_qsv`, `hevc_qsv` |
| Windows 11 | AMD Radeon (Ryzen 9 5900HX) | Option A and Option B | `d3d11va`, `dxva2`, `amf` | `h264_amf`, `h264_mf` |
| Windows 11 | NVIDIA RTX 4090 (driver 621.24) in the same PC, both monitors on it, the Radeon beside it | Option A and Option B | `cuda`, `dxva2`, `d3d12va`, `d3d11va` (which costs more CPU on this card: [Windows](#windows)); on the Radeon `amf` and `d3d11va --gpu 1` | `h264_nvenc`, `hevc_nvenc`, `av1_nvenc`, `h264_mf`; `h264_amf` on the Radeon |
| macOS 11 | MacBook Air 2013 (Intel HD Graphics 5000) | MacPorts, PySide6 6.7.3 ([older macOS](#macos)) | `videotoolbox` | `h264_videotoolbox` |
| macOS 10.15 | MacBook Pro 2013 (Intel HD Graphics 4000, NVIDIA GeForce GT 650M) | MacPorts, [a script of its own](macos-catalina.md): FFmpeg, PyAV and two libraries of PySide6 6.4.3 built from source | `videotoolbox` (H.265 on the CPU: no hardware for it) | `h264_videotoolbox` |
| macOS 15 | Intel iMac 2019 (Radeon Pro 555X) | MacPorts | `videotoolbox` | `h264_videotoolbox` |
| macOS 27 | MacBook Pro with an Apple M6 (its own screen and an external one) | MacPorts | `videotoolbox` for H.264 and HEVC cameras, and for an AV1 stream | `h264_videotoolbox`, `hevc_videotoolbox` |
| any of them | none | wheel | software | `libx264` |
| Debian 11 | NVIDIA ION (2010, `nouveau`) on an Atom D525 | wheel, PySide6 6.9.3 and numpy 2.3.5 ([older systems](#older-systems-and-machines)) | software, on up to four threads | `libx264` with `-preset ultrafast` |
| Debian 11 | the same card: `nouveau` with its firmware, and NVIDIA's driver 340.108 | [custom FFmpeg](custom-ffmpeg.md) ([an old NVIDIA card](#older-systems-and-machines)) | `vaapi` and `vdpau` on `nouveau`, `vdpau` on NVIDIA's driver | `libx264` (the card has no encoder) |
| Debian 13 | the same machine after two release upgrades: `nouveau` (Mesa 25) with its firmware | wheel with PySide6 6.9.3 and numpy 2.3.5; [custom FFmpeg](custom-ffmpeg.md) | software; `vdpau` (`vaapi` not for every camera) | `libx264` |
| Raspberry Pi OS 13 | Raspberry Pi 5 (8 GB; Mesa's V3D driver, OpenGL 3.1) | wheel ([arm64](raspberry-pi.md)) | software (the board decodes HEVC only, and not with the wheel: next line) | `libx264` (it has no encoder) |
| Raspberry Pi OS 13 | the same board, its HEVC decoder | [custom FFmpeg](custom-ffmpeg.md#raspberry-pi-5-the-boards-hevc-decoder) (Raspberry Pi's branch) | `drm` for HEVC cameras (H.265 and H.265+); H.264 cameras in software | `libx264` |
| Raspberry Pi OS 13 | Raspberry Pi 4 B (4 GB; V3D, OpenGL 3.1) | wheel ([arm64](raspberry-pi.md)) | software; `v4l2m2m` (the board's H.264 decoder) where the stream is heavy: [arm64](raspberry-pi.md) | `h264_v4l2m2m`, the board's encoder (with `gpu_mem=256`: [arm64](raspberry-pi.md)); `libx264` |
| Raspberry Pi OS 13 | Raspberry Pi 3 B+ (1 GB; VC4, OpenGL 2.1) | wheel ([arm64](raspberry-pi.md)) | software; `v4l2m2m` for a stream at 25 fps: [arm64](raspberry-pi.md) | `h264_v4l2m2m`, the board's encoder, for two cameras |
| Armbian 26.11 or Orange Pi's own image (both Ubuntu 26.04), a GNOME login on Wayland | Orange Pi 5 Plus (Rockchip RK3588, 6 GB; Mali-G610, OpenGL 3.1) | wheel ([arm64](raspberry-pi.md#orange-pi-5-plus)) | software | `libx264` (no encoder for this kernel) |
| the same two | the same board, its decoders | [custom FFmpeg](custom-ffmpeg.md#rockchip-boards-the-rk3588s-decoders) | `v4l2request` for H.264 and HEVC cameras up to 3840x2160 | `libx264` |

**AV1**: no AV1 camera has been here yet. Decoding was run with a test stream, in hardware with `cuda` (RTX 4090), `qsv` and `vaapi` (UHD 770), `videotoolbox` (M6) and `v4l2request` (RK3588); a GPU without an AV1 decoder leaves it to the CPU and the log says why. AV1 encoding was run on NVIDIA alone.
