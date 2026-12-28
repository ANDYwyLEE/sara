# Raspberry Pi and other arm64 boards

Sara runs on a Raspberry Pi 3 B+, 4 and 5 with a 64-bit system, and on other arm64 boards and servers: `av`, numpy and PySide6 have wheels for them (32-bit ARM systems have none). What a board can carry differs a lot, so this page says what to expect of each.

- [Install](#install)
- [Which options](#which-options)
- [Raspberry Pi 5](#raspberry-pi-5)
- [Raspberry Pi 4](#raspberry-pi-4)
- [Raspberry Pi 3 B+](#raspberry-pi-3-b)
- [Memory](#memory)

## Install

The Ubuntu and Debian lines of the [installation guide](install.md#linux), as they are. The options below go into the `opts` line, under `[defaults]` of `cameras.ini` for every camera or in a camera's own section (`sara paths` says where the file is). It takes a few minutes, most of them `pip` compiling PyAudio and PyOpenGL-accelerate: under two on a Pi 5, nine on a Pi 3 B+.

**A system before glibc 2.39** (Raspberry Pi OS 12, Debian 12) needs a newer Python from uv, as the installation guide says for Debian 12; `pip install -e .` then takes PySide6 6.8.0.2 by itself, the newest that runs there (for Python up to 3.13).

## Which options

| | Pi 5 | Pi 4 | Pi 3 B+ |
|---|---|---|---|
| a window | `--opengl` | `--opengl` | `--opengl` |
| H.264 cameras | no `--accel`: the CPU decodes | no `--accel`; `--accel v4l2m2m` for a heavy stream (25 fps, 15 Mbit/s) | the same; `v4l2m2m` from 25 fps on |
| HEVC cameras | `--accel drm`, with a [custom FFmpeg](custom-ffmpeg.md#raspberry-pi-5-the-boards-hevc-decoder) | the same | the CPU, which one camera fills: better H.264 |
| recording | `-e copy`, else `libx264` with `--ffmpeg "-preset veryfast"` | `-e copy`, else `-e h264_v4l2m2m` | `-e copy`, else `-e h264_v4l2m2m` |
| in `config.txt` | | `gpu_mem=256` | `gpu_mem=128` |

- **`--opengl`** makes the board's GPU convert and scale the pictures. Without it the CPU does, which costs as much as decoding them.
- **`-e copy`** records what the camera sends, without an encoder, and is the cheapest by far ([Recording without an encoder](recording.md#recording-without-an-encoder)).
- **`gpu_mem`** is the memory the board keeps for its video decoder and encoder. As a Pi 4 or 3 B+ comes (76 MB) it is room for two 1080p cameras between the two; every camera after that is decoded and encoded by the CPU. With this line at the end of `/boot/firmware/config.txt` (under `[all]`) and a restart, a Pi 4 decoded and recorded five cameras at once:

  ```ini
  gpu_mem=256
  ```

  `vcgencmd get_mem gpu` prints the value in use. `sara status` shows under each camera whether it got the decoder and the encoder it asked for (a line that begins with `!` where it did not).

The figures below are percent of **one** of the board's four cores, measured with 1080p H.264 cameras (November and December 2026).

## Raspberry Pi 5

A machine for a wall of cameras: thirteen windows (eleven of them at 10 fps) took two thirds of the board.

| | with `--opengl` | without |
|---|---|---|
| a camera at 10 fps in a window | 9 % | 14 % |
| at 20 fps | 20 % | 28 % |
| at 25 fps, 15 Mbit/s | 41 % | 51 % |
| six cameras at once | 110 % | 264 % |

- **Recording** a 10 fps camera with `libx264` takes 93 % at the default preset, 46 % with `-preset veryfast`, 30 % with `ultrafast` (whose files are twice the size); with `-e copy` 1 %.
- **HEVC** decoded by the CPU costs about twice what H.264 does. The board's own decoder brings a 2160p stream at 20 fps from 122 % to 29 %, and a 1080p camera at 25 fps from 22 % to 12 %. An H.264 camera that is given `--accel drm` is decoded by the CPU, with one line that says so.
- `--accel v4l2m2m` is not for this board: it has no H.264 decoder and no encoder at all.

## Raspberry Pi 4

About twice the cost of a Pi 5: four cameras at 10 fps take a quarter of the board.

| | with `--opengl` | without |
|---|---|---|
| a camera at 10 fps in a window | 21 % | 25 % |
| at 20 fps | 43 % | 50 % |
| an HEVC camera at 25 fps | 45 % | 56 % |
| four cameras at 10 fps | 99 % | |

- **Recording** a 10 fps camera without a window: 4 % with `-e copy` (six cameras at once 28 %), 22 % through the board's encoder, 235 % with `libx264` at its default preset. The board's encoder writes 2 Mbit/s for it unless you give `-b:v`. Four cameras shown and recorded through the encoder took four fifths of the board.
- **`--accel v4l2m2m`** decodes with next to no CPU, but fetching each picture from the decoder's memory costs 14 ms. So it saves a lot for a heavy stream (a camera at 25 fps and 15 Mbit/s: 60 % in place of 142 %) and nothing for a light one. Give it to the cameras that need it, not to all of them in `[defaults]`.
- **HEVC cameras** can use the board's decoder, as on the Pi 5: 34 % in place of 47 % for a 1080p camera at 25 fps.
- A camera that finds the decoder or the encoder full gets one line in its log (`h264_v4l2m2m has not answered …`, `h264_v4l2m2m opens and takes no picture …`) and goes on with the CPU, which a busy Pi 4 does not keep up with when it has to encode.

## Raspberry Pi 3 B+

One camera at full screen, or two or three in windows, with `--opengl`.

| | |
|---|---|
| a 10 fps camera, in a window or at full screen | 37 to 40 % (68 % without `--opengl`) |
| two of them / three | 88 % / 174 %, and most of the board's memory |
| a 25 fps H.264 camera at full screen | 71 % with `--accel v4l2m2m`, 141 to 185 % without |
| a 25 fps HEVC camera at full screen | 216 to 299 %: set it to H.264 for this board |

- **Recording** without a window: 6 % with `-e copy` (four cameras 26 %), 47 % through the board's encoder.
- The desktop of this board puts the screen together on the CPU, so Sara's windows ask for no transparency there: what a picture does not cover is plain black.
- Its GPU's textures end at 2048 pixels: a camera with a wider picture says so in its window, and is started without `--opengl`, or with its second stream.

## Memory

Every camera is a process of its own: 230 to 260 MB in a window, up to 470 MB when it also records through an encoder, 140 MB recording with `-e copy` and no window. Thirteen windows took 3.3 GB on a Pi 5; a board with 1 GB has room for three.
