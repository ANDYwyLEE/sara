# Recording

- [Starting and stopping](#starting-and-stopping)
- [Files and segments](#files-and-segments)
- [Why fragmented MP4](#why-fragmented-mp4)
- [Timestamps and A/V sync](#timestamps-and-av-sync)
- [Which encoder is used](#which-encoder-is-used)
- [Recording without an encoder](#recording-without-an-encoder)
- [Tuning](#tuning)
- [Disk usage and housekeeping](#disk-usage-and-housekeeping)

## Starting and stopping

- **R** (or F7, or the camera icon in the control strip) toggles recording.
- `-r` starts recording as soon as the first frame arrives; put it in a camera's `opts` in `cameras.ini` to record that camera permanently.
- `sara record [ID ...]` records without a window (`--headless -r`), every enabled camera in `cameras.ini` or the given ones.
- Stopping Sara (window close, Ctrl-C, `sara stop`) closes the current segment cleanly.
- **A failure does not end recording.** When the disk is full, the folder becomes unwritable or the encoder fails, the segment is closed and recording starts again after 5, 10, 20, 40 s and then every 60 s for as long as it is switched on; meanwhile the camera icon is gray and `sara status` shows `record waiting`. Free the space and the next attempt picks it up.
- **Sound that stops is fetched again.** Some cameras stop sending the audio of a connection after minutes or hours while the video goes on, and send it again to a new connection. When audio that was flowing has been missing for 30 s, Sara reconnects (`no audio for 31 s while video keeps flowing; reconnecting` in the log; the picture pauses for a few seconds and the segment continues). A camera that drops its audio again soon after every connect is asked less and less often, up to once an hour. `SARA_AUDIO_STALL` sets the wait in seconds, `0` leaves such recordings silent. A segment that got no sound at all is named in the log. One make of camera does this by the clock, every 3 h 18 min 50 s, when its 32-bit clock starts again: Sara sees its timestamps go back and reconnects after 5 s.
- **A computer that records or streams does not go to sleep by itself.** While a recording or a stream is switched on, Sara asks the system to hold off the sleep it falls into when nobody has touched it for a while, and gives that back when the last of them is switched off, with a line in the log each time. Nothing else is asked for: the lid, the menu's Sleep and the power button sleep the computer as before, the display goes dark and the screen locks when the system says so, and a window that only shows a camera asks for nothing. `SARA_KEEP_AWAKE=0`, in the environment or under `[env]`, leaves the system alone. What holds it can be looked up: `pmset -g assertions` on a Mac, `powercfg /requests` on Windows, `systemd-inhibit --list` on Linux. Three Linux desktops treat the request in a way of their own:
  - **KDE**: after the recording stops, Plasma 6.6 mostly goes back to its automatic suspend only at the next key press or mouse movement, if its display went dark meanwhile.
  - **Xfce** has one switch for both: as long as a camera records or streams, the display stays on as well.
  - **Cinnamon 6.4 where systemd is 257 or later** would lock Suspend and Shut Down in its menu, so it gets the request back after three seconds: on such a computer switch "suspend when inactive" off in its power settings.
- One process records into a camera's folder at a time (a lock file, `.sara-recording.lock`): a second Sara for the same camera (e.g. `sara run X` while `sara start` runs X) logs `not recording: … another Sara process (pid N)` and waits instead of writing into the same file.

## Files and segments

```
<camera name>/YYYYMMDD_HHMM_HHMM.mp4      start and end time, local clock
<camera name>/<camera name>_output.mp4    the segment being written right now
<camera name>/YYYYMMDD_HHMM_recovered.mp4 a segment left by a crash (power loss, kill -9), kept
<camera name>/<camera name>_output_1.mp4  only while an earlier segment could not be renamed
<camera name>/.sara-recording.lock        held by the process that records this camera
```

- `--record-interval` (default `30m`; `10m`, `1h`, `3600s`) sets the segment length. Segments are aligned to the local clock: with 30 minutes, files start at :00 and :30, so the first segment after starting is shorter; intervals of a day or more start at local midnight, and daylight-saving changes are followed (on the night clocks go back, `1h` segments start at 02:00 twice). A segment cut by an outage is named by its last frame.
- The folder is `--recording-dir`, else `--output-dir`, else the recordings folder of the system (`~/Videos/Sara`, macOS `~/Movies/Sara`, Windows `Videos\Sara`; `sara paths` prints it); the camera name comes from `-n` / `name` in `cameras.ini`, else the host (and port) of the URL.
- A segment nothing was written to (camera never connected, or the file could not be started) is deleted instead of being renamed; a segment that only got audio is kept. A name collision (two segments ending in the same minute) gets a `_1` suffix rather than overwriting.

## Why fragmented MP4

Segments are written with `movflags +frag_keyframe+empty_moov`: the index is written per fragment (every key picture, 2 s on most cameras) instead of once at the end, and each fragment is handed to the system as soon as it is complete (`flush_packets 1`). If Sara is killed or crashes, everything up to the last complete fragment plays, and the next start keeps that file as `YYYYMMDD_HHMM_recovered.mp4` (named after its last write) instead of overwriting it: only the current fragment is lost. If the machine loses power, what the system had not yet written to the disk is lost as well: Linux writes it within about half a minute. VLC, ffmpeg, browsers and current players handle fragmented MP4; a very old player that needs a classic index can be served with

```bash
ffmpeg -i 20261011_1500_1530.mp4 -c copy -movflags +faststart classic.mp4
```

or record classic files from the start with `--ffmpeg "-movflags +faststart"` (then a crash loses the whole segment).

## Timestamps and A/V sync

Sara stamps every frame from the camera's own clock (RTP timestamps), not by counting frames. The consequences:

- A camera that announces 25 fps but delivers 12 produces a file that plays at the right speed, with audio in sync.
- Dropped or missing frames become short freezes, not a sped-up timeline.
- A reconnect (network outage, camera reboot) re-anchors the stream to wall time (or to the point the file has reached, where that is later): the gap is preserved in the file and audio/video stay aligned. The new connection's audio arrives ahead of its first keyframe and goes into the segment whose time it falls in: past a boundary it waits for the video frame that opens the next segment.
- **Timestamps that step are not written as gaps.** Some cameras send clock reports that do not fit their own timestamps, so the timestamps step forward and back every few seconds while the pictures and the sound arrive complete and on time. Written as they come, such a recording is longer than the time it covers, has holes, and sound and picture drift apart. Sara notices timestamps that step back while the stream goes on, and from then on gives that camera a gap in the file only where the *arrival* of its packets shows one. A jump far ahead, and a camera whose clock starts again, are treated the same way. The log names such a camera once (`the source's timestamps step back and forth while its stream goes on`); a camera that never steps back is not touched, and `SARA_TIMESTAMP_STEPS=keep` writes every step as it comes.
- Audio and video from the same camera share one clock inside each segment; the camera's audio is resampled when the encoder needs a different rate, and when its format changes after a reconnect.
- Whether a file gets an audio track is decided by the camera's first audio frame: the writer holds up to 2 s of video for it (not at all for a camera without an audio stream).

## Which encoder is used

Encoders are probed once per process, in this order, and the first that opens is used:

| output | preferred families |
|---|---|
| `.mp4` / `.mov` / `.mkv` | the camera's own codec family first (H.264 camera → H.264 file), then H.264, HEVC, AV1 |
| RTMP (`flv`) | H.264 only |
| HLS / MPEG-TS | H.264, HEVC |

`-e copy` is no encoder at all: [the next section](#recording-without-an-encoder). Order otherwise: `-e` / `-c:v` (only if the output can carry that codec: `-e hevc_nvenc` is ignored with a warning for RTMP), then with `--accel` the matching hardware encoders (`cuda` → NVENC, `qsv` → Quick Sync, `vaapi` → the VAAPI encoders of a custom FFmpeg build, `videotoolbox`, AMF, and on Windows last the GPU's Media Foundation encoder: `h264_mf` with `hw_encoding=1`, at 0.1 bit per pixel and frame unless you give `-b:v`) for each allowed family, then `libx264` and the other software encoders (`libx265`, `libsvtav1`). Without `--accel` only software encoders are used. An encoder that passed the probe but does not open at the real size (NVENC's session limit, a GPU fault) is skipped for an hour and the writer continues with the next one, so no frame is lost (`X does not open at WxH; using Y`); an audio encoder that cannot open leaves the audio track out. A hardware encoder that rejects your `--ffmpeg` options is skipped with a warning (`h264_nvenc rejects your --ffmpeg options …`). An encoder you asked for with `-e` that does not open on this machine is named too (`-e hevc_nvenc does not open here (…); using libx264`): without that line a recording could go to the CPU unnoticed.

The recording keeps the camera's colours: its range (limited, or full as with `yuvj420p` cameras) and, where the camera names them, its matrix, primaries and transfer are written into the file, and the sample values are not rescaled. `--ffmpeg "-color_range tv"` and the like override that.

Defaults applied unless you override them: keyframe interval 2 s (`-g`), `hvc1` tag for HEVC in MP4, pixel format `nv12` for hardware encoders and `yuv420p` for software ones, and no B-frames for Quick Sync (`-bf 0`): its encoders work out each packet's decode time from the nominal frame rate, which does not fit a camera's real frame times. With `-bf 2` they still record (a decode time that would run backwards is moved, with one warning), at the price of a frame shown a few milliseconds off now and then.

## Recording without an encoder

`-e copy` (or `--ffmpeg "-c:v copy"`: it is FFmpeg's word) writes the camera's video into the file as it comes. No encoder runs, and the pictures in the file are the camera's own, bit for bit: what the file is like is then set in the camera, its resolution, frame rate, bit rate and codec.

```bash
python -m sara.camera -i rtsp://... -r -e copy            # watched in a window, recorded as the camera sends it
sara record cam1 cam2 -e copy                      # recorders without a window: read and written, nothing more
```

- **What it costs.** Encoding is the expensive half of a recording, and it is gone. Without a window (`--headless -r`, `sara record`) decoding is gone as well: nothing shows the pictures and nothing encodes them, so the camera is read and written, and no decoder is held for it, a GPU's or a board's least of all. The log says so once per connection: `From here on (h264 1920x1080) not decoded: -e copy writes the camera's packets, and no window shows its pictures` after the first picture (which starts the recording), and `First packet (…) not decoded` for every connection after that. Measured with 1080p cameras, in percent of one core:

  | machine | camera | `-e copy`, no window | encoded, no window |
  |---|---|---|---|
  | Raspberry Pi 4 | 10 fps H.264, with sound | 3.8 % | 22 % with the board's encoder, 235 % with `libx264` |
  | Raspberry Pi 4 | six cameras | 28 % together | the board's encoder has room for two |
  | Raspberry Pi 5 | five cameras (four at 10 fps, one at 20) | 6.4 % together | |
  | MacBook Pro, Apple M6 | 10 fps H.264, with sound | 1.1 % | 2.4 % with `h264_videotoolbox`, 41 % with `libx264` |

  In a window the camera is decoded for the window as ever, and the recording adds a percent or two to it.
- **The sound is encoded as ever**, to AAC (an MP4 does not carry a camera's G.711), and on a small board that is most of what such a recorder costs. Sara gives FFmpeg's AAC encoder its fast coder, which takes a third of the CPU of FFmpeg's default for the same likeness to the camera's sound; `--ffmpeg "-aac_coder twoloop"` brings the default back, `--ffmpeg "-an"` records no sound.
- **A file begins with a key picture.** Recording that is switched on begins with the camera's next key picture (the cameras here send one every 2 s); one switched on before the connection's second key picture came, as `-r` and `sara record` switch it on a moment after the first picture, begins with the connection's first (Sara keeps its packets until the second comes). A segment ends with the picture before the first key picture past its boundary: `…_1000_1030.mp4` runs a moment past 10:30:00, and no picture is missing between it and the next file.
- **What the camera changes, changes the file.** A new connection of the same stream goes on in the same file, with its gap, as in every recording. A camera that sends another codec, another size or other parameter sets gets a new file from that key picture on.
- **An encoder's options have nothing to act on**: `-b:v`, `-g`, `-preset`, `-vf`, `-s`, `-r` and the like are named once in the log (`-e copy writes the camera's pictures as they come: -b 4M is not used`) and left out. The audio options, `-movflags`, `-metadata` and `-tag:v` work as ever, and so do the segments, their names and the timestamps of the section above.
- **Where it cannot be done, the recording is encoded, and says so.** A container that does not carry what the camera sends (an RTMP server takes H.264, a file `.mp4` H.264, HEVC and AV1 and what FFmpeg's MP4 writer takes besides), or a source that sends no compressed stream (a webcam's raw pictures): one line in the log, `-e copy is not possible here: flv carries h264 only, and the camera sends hevc. The stream is encoded in its place`, and a `!` line under the camera in `sara status` for as long as it lasts (`! streaming with libx264 on the CPU in place of -e copy (…)`). That is decided where a file or a stream begins, for the codec the camera sends then: a recording that runs is never moved from one way to the other, and it is asked again when the camera sends another codec or recording is switched on again.
- **What the encoder did besides.** A decoder repairs what it can of a damaged picture, and an encoded recording holds the repaired one. With `-e copy` the file holds what came: a packet lost on the way (RTSP over UDP, a machine too busy to read its network in time) is a damaged stretch up to the next key picture, as it is in the camera's own stream. Packets the recorder itself could not take in time (`recorder cannot keep up: N frame(s) dropped`, a disk that stalls) are not written half: the file goes on with the next key picture, and the log says `N packet(s) of the camera's video left out`.

## Tuning

All of these go into `--ffmpeg "…"` (details and the full table: [ffmpeg-options.md](ffmpeg-options.md)):

```bash
-b:v 4M -maxrate 4M -bufsize 8M     # capped bitrate (every encoder)
-crf 23 -preset veryfast            # libx264 quality mode
-rc vbr -cq 28 -preset p5           # NVENC quality mode
-global_quality 28                  # Quick Sync quality mode (a higher number: smaller file)
-g 50 -bf 0                         # keyframe every 50 frames, no B-frames
-r 10                               # keep 10 frames per second (drops frames, audio untouched)
-s 1280x720                         # downscale before encoding
-vf transpose=1                     # rotate a camera mounted sideways
-pix_fmt yuv444p                    # 4:4:4 if the encoder supports it
-ac 1 -ar 16000 -b:a 32k            # small mono audio track
-an                                 # no audio track
-metadata title=Lounge              # container metadata
```

Examples:

```bash
# everyday archive at 10 fps, 1 Mbit/s, 1-hour files
python -m sara.camera -i rtsp://... -r --record-interval 1h --ffmpeg "-r 10 -b:v 1M"
# HEVC with NVENC
python -m sara.camera -i rtsp://... -r -e hevc_nvenc
# Intel Quick Sync at about 2 Mbit/s, whatever the scene
python -m sara.camera -i rtsp://... --accel qsv -r --ffmpeg "-b:v 2M"
```

### Quick Sync: how large the files get

Without a rate option the Quick Sync encoders keep the quantizer constant (FFmpeg says so at every start: `Using the constant quantization parameter (CQP) by default`). The quality is then fixed and the size follows the scene: one outdoor 1080p25 camera wrote 12.6 Mbit/s in the afternoon and 0.9 Mbit/s after dark, a quiet indoor 1080p10 camera 1.3 to 1.8 Mbit/s. For a size you can plan with, give a bitrate; for a constant but lower quality, a quality number. The same pictures through each setting at once (Intel UHD 620, November 2026):

| `--ffmpeg "…"` | Quick Sync mode | indoor 1080p10 | outdoor 1080p25, at night |
|---|---|---|---|
| nothing | constant quantizer (CQP) | 1.29 Mbit/s | 0.85 Mbit/s |
| `-global_quality 23` | constant quality (ICQ) | 1.11 | 3.06 |
| `-global_quality 26` | ICQ | 0.89 | 1.46 |
| `-global_quality 30` | ICQ | 0.67 | 0.63 |
| `-b:v 2M` | variable bitrate | 1.95 | 1.84 |
| `-b:v 4M` | variable bitrate | 3.94 | 3.77 |
| `-b:v 4M -maxrate 4M -bufsize 8M` | constant bitrate | 3.99 | 3.96 |
| `-e hevc_qsv` | CQP | 1.48 | 1.00 |
| `-e hevc_qsv --ffmpeg "-global_quality 26"` | ICQ | 0.98 | 0.71 |

A bitrate is used up even where the scene needs less (the indoor camera's own stream is 0.5 Mbit/s), so pick it per camera: `opts = --ffmpeg "-b:v 1M"` in that camera's section of `cameras.ini`, or in `[defaults]` for all of them.

## Disk usage and housekeeping

Size ≈ bitrate × time: 4 Mbit/s is about 1.8 GB per hour and 43 GB per day per camera; `-b:v`/`-cq`/`-global_quality` and `-r` are the levers. What you get without any of them depends on the encoder, by an order of magnitude. The same indoor 1080p camera at 10 fps, recorded with each one's defaults (November 2026):

| encoder | writes | CPU, decoding included |
|---|---|---|
| `h264_nvenc` (RTX 4090) | 11 to 12 Mbit/s | 5 % of a core |
| `h264_qsv` (Intel UHD 770 / 620) | 1.3 to 1.8 Mbit/s | 4 % / 8 % |
| `h264_vaapi` (Intel UHD 770, custom FFmpeg build) | 1.8 Mbit/s | 5 % |
| `h264_vaapi` (AMD Radeon of a Ryzen 9 9955HX, custom FFmpeg build) | 2.0 Mbit/s | 2 % |
| `libx264` | 2.0 Mbit/s | 47 % |
| `h264_amf` (AMD Radeon, Ryzen 5900HX) | 7.3 Mbit/s | 4 % |
| `h264_mf` (Windows Media Foundation) | 2.1 Mbit/s: Sara asks for 0.1 bit per pixel and frame, the encoder has no default | |
| `-e copy` ([no encoder](#recording-without-an-encoder)) | what the camera sends: 0.1 to 0.5 Mbit/s for these cameras, by the scene | 2 % without a window (nothing is decoded then) |

So on an NVIDIA machine `--ffmpeg "-b:v 2M"` cuts the disk use to a sixth (on an AMD one to a quarter), and `libx264` wants `-preset veryfast` when many cameras record on the CPU. How long recordings stay is a rule per camera that Sara enforces itself: `sara keep --days 14` (or `--gb 500`) asks first, showing what would go, and `sara keep --days 14 --yes` sets it ([User guide](user-guide.md#how-long-footage-stays-sara-keep)). Without a rule Sara deletes no recording.
