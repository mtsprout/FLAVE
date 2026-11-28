# FLAVE for Mac: port notes

What differs from the main (Windows + NVIDIA) version of FLAVE: the feature
gaps, the behaviour changes, the Mac-only additions and the gotchas. Read this
before assuming the Mac version behaves like the original.

Status: **0.2.0-alpha**. Developed and tested on an Intel iMac (Core
i7-10700K, AMD Radeon Pro 5700, macOS 26) and an Apple Silicon Mac mini (M6,
arm64, macOS 27; a native arm64 venv and `.app`). Nothing here was tested on
Windows.

- The code lives on the branch `macos-cpu-backend` of the fork
  `mtsprout/FLAVE`. The original is `filmladd-sys/FLAVE` (see
  [Staying in step with the original](#staying-in-step-with-the-original)).
- The original is not Mac-aware, and its README says it is not promising a
  Mac port. This is an independent port; nothing in it has been submitted
  to the original.

## Contents

1. [How the Mac version is selected](#how-the-mac-version-is-selected)
2. [What replaces what](#what-replaces-what)
3. [Feature gaps](#feature-gaps)
4. [Behaviour that is different on purpose](#behaviour-that-is-different-on-purpose)
5. [Mac-only additions](#mac-only-additions)
6. [Gotchas](#gotchas)
7. [Project files](#project-files)
8. [Performance](#performance)
9. [Split render](#split-render)
10. [Not verified](#not-verified)
11. [Staying in step with the original](#staying-in-step-with-the-original)
12. [Running, building, data locations](#running-building-data-locations)

## How the Mac version is selected

There is one code base. Two switches decide which half runs:

| Switch | Values | Effect |
|---|---|---|
| `FLAVE_BACKEND` | `cpu` / `cuda` | `cpu` is the default on macOS: no CUDA, NVDEC, nvJPEG or OpenGL is touched. `cuda` forces the original GPU path (only meaningful on Windows / Linux with NVIDIA). |
| `FLAVE_UI` | `windows` | The Mac build uses one main window (`workspace.py`). `FLAVE_UI=windows` brings back the original separate windows. |
| `FLAVE_DATA_DIR` | a folder | Where settings and caches go (see the end of this file). |
| `FLAVE_SNAPSHOT_BUTTON` | `1` | Turns the title-bar screenshot button on (off on macOS, see gaps). |

Mac-only code is gated on `cpu_compositor.use_cpu_backend()` (compositing,
decode, preview, encode) and `workspace.enabled()` (UI). With
`FLAVE_BACKEND=cuda FLAVE_UI=windows` the original behaviour is meant to be
intact; that is a design intent, not a tested claim.

## What replaces what

| Original (Windows + NVIDIA) | Mac version |
|---|---|
| CUDA kernels in PTX (`sequence_player_gpu.py`) composite every layer | numpy compositor, `cpu_compositor.py` (`blend_layer`, the same rules as the kernel) |
| NVDEC via PyNvVideoCodec | ffmpeg decoding through a pipe (`cpu_decoder.py`, frame-accurate seek, fast input seek for constant-frame-rate files) |
| nvJPEG for preview frames | Qt (or Pillow) JPEG encode and decode |
| OpenGL Sequence Player window with CUDA interop | `sequence_player_cpu.py`: a QImage painted in a panel of the main window |
| NVENC render (`h264_nvenc`, `hevc_nvenc`) | Apple VideoToolbox (`h264_videotoolbox`, `hevc_videotoolbox`, default) or x264 / x265 on the CPU |
| Preview refresh planned around VRAM | F5 refresh is an ordinary pass over all frames; no VRAM plan |
| Separate windows for every tool | One main window with docked panels |
| Dark title bar through DWM | Not applicable; the Mac appearance and `theme.py` |

## Feature gaps

Things the main version does that this one does not (or does differently in a
way that matters).

1. **Proxies are made differently.** The main version uses `hevc_nvenc` and
   `scale_cuda`. Here proxies are H.264 made with VideoToolbox (hardware decode and
   encode), or x264 when that fails; see "Automatic proxies" below. The Proxies and
   Proxy Default columns in the Footage panel are hidden by default (header
   right-click turns them on). Proxy files from a Windows project are decoded
   through ffmpeg like any footage, if their paths resolve.
2. **Screen capture.** `flave_capture.py` (ddagrab, Win32 monitor calls,
   WASAPI loopback) is a standalone Windows tool; nothing in the app starts
   it. It does nothing on a Mac.
3. **Title-bar screenshot button.** The camera button over every window's
   title bar is placed with Windows title-bar geometry and drifts on
   macOS, so it is not installed. Use Cmd+Shift+4, then Space.
   `FLAVE_SNAPSHOT_BUTTON=1` turns it back on.
4. **Full-screen player (F11).** The player is a panel, not a window, so it
   cannot be made full screen on its own. The whole app can be full screen
   (the green button). Playback Size (Fit / 75 / 50 / 25 %) is a dropdown in
   the transport bar.
5. **GPU memory settings do nothing.** Global Settings values that tune VRAM
   use (Preview Frame Cap, GPU batch size for the preview) do not apply to
   the CPU backend. The render chunk size still uses `previewGpuBatchFrames`.
6. **Captions run on the CPU only** (faster-whisper, int8). There is no CUDA
   cuBLAS / cuDNN setup. Generating captions is much slower than on a GPU.
7. **Replace footage works here** (`relink.py`); in the original it is a stub.
   It is the fix for the first gotcha below.
8. **Not bit-exact with the GPU.** The compositor follows the PTX kernel's
   rules (nearest-pixel sampling, crop, rotate, chroma, colour, outline) but
   rounding can differ in single pixels. A render from the Mac version is not
   guaranteed identical to one from the CUDA version of the same project.

## Behaviour that is different on purpose

- **Opening a timeline:** double-click a sequence (Enter or F2, or the
  right-click Rename, renames it; a press-and-hold also renames).
- **Footage panel:** double-click a footage row to add it at the playhead.
  Rename (F2 or press-and-hold) gives an item its own display name; the file
  name is not changed. Height, Width, Codec, PxA and the proxy columns are
  hidden by default.
- **Timeline:** the Type column is hidden, track rows default to 60% of
  their saved height (slider at the bottom left changes the display only).
- **New clips larger than the sequence** are dropped scaled to fit. Clips
  already in a project keep the old 1:1 centre crop.
- **Dropping footage where there is no track** creates the track or tracks
  it needs. Dropping onto a track of the wrong type is still refused.
- **Menus:** the per-window menu bars are gone. Everything is in the one
  macOS menu bar (File, Edit, Footage, Sequence, Transitions, Mark, Tracks,
  Preview, Settings, Windows). Ctrl shortcuts are Cmd on the Mac; Alt is
  Option (Option+X clears In and Out).
- **Dark mode** follows macOS (and the old Dark Mode setting still forces
  dark).
- **Settings and caches** are in a different folder when running as an app
  (see the end of this file).

## Mac-only additions

None of these exist in the original.

- One main window (Footage and Sequences left, player centre, timelines
  along the bottom as tabs, Render as a side panel); the layout is
  remembered; Windows > Reset Layout.
- A theme (`theme.py`), a transport bar with a fixed-width timecode,
  frame stepping on the arrow keys, K / L pause / play, up and down jump to
  edits, and a Playback Size dropdown.
- Drag and drop from Finder onto the Footage panel, the timeline or the player.
- Footage display names, compact Footage rows and timeline labels, a track
  height slider, a zoom navigator under the tracks, vertical grid lines at the
  ruler's timecodes.
- Fades (in, out, in and out) and cross dissolves in one click
  (`fades.py`: Transitions menu and the clip right-click menu), with a Fade
  Length setting.
- One folder per new project (`project_dirs.py`): File > New Project asks for a name
  only and makes `<projects root>/<Name>/` holding `<Name>.db` (with its undo, audio cache and
  preview files) and a `render/` folder. Every render defaults to
  `PROJECT_HOME/render/<Name>_<Sequence>_vNN.mp4`; a relative Output path also
  lands there. Existing projects keep their folder as PROJECT_HOME and get
  `render/` the first time they render. Media is referenced, not copied. The projects
  root is `~/Documents/FLAVE Projects`, created on first use; Global Settings >
  Projects folder (`projects_root`) overrides it, and Open Project starts there when no
  project was opened before. (Windows / CUDA path: unchanged, folder browser and all.)
- Replace footage (`relink.py`): relinks a footage item to another file,
  keeping its clips, and offers the other missing files in the same place.
- Text animation (`text_anim.py`: Text menu and a text clip's right-click
  menu): Typewriter, Word by Word, Line by Line, Wipe In / Out reveals (crop
  keyframes on the text layer, so no compositor change), and Add Title / Add
  Lower Third templates. Fades (`fades.py`) now also work on text clips.
- Drop preview (`sequence_timeline_droppreview.py`, extended): ghost boxes also
  for Finder drags (probed with ffprobe), dashed boxes for tracks the drop will
  create, red boxes where it would be refused, and a timecode label.
- Effects (`effects.py`, `cpu_effects.py`): Drop Shadow, Blur, Focus In / Out and
  Remove, from the Effects menu or the clip right-click menu. They are two new
  keyframe types (`blur`, `shadow`). The CPU compositor draws the layer on black
  and on white to recover its exact colour and alpha, then blurs and shadows
  that. **The Windows GPU kernel does not draw these**; a project using them
  opened in the original shows the keyframe clips but no effect.
- Zoom-aware ruler marks and grid snapping (`ruler_grid.py`): the ruler and grid
  lines subdivide into half-second and frame marks with timecode labels as you
  zoom in; clips, the playhead and In / Out marks snap to the grid lines. On by
  default; the global setting `Snap to Grid` (Global Settings) can be
  overridden per project (`GridSnap` in the project's `settings` table; Project
  Settings, Edit > Snap to Grid, the S key). Extra rows in `settings` are ignored
  by the original.
- Timeline tool bar (`timeline_tools.py`): Select (V), Razor (C), Ripple (B), Roll
  (N) and Slip (Y) buttons above the tracks (`edit_tools.py` holds the last three,
  built on the existing edge-drag code). In this UI the razor stays on after a cut
  (the original leaves slice mode after one). Grab a track name and slide it to
  reorder tracks (`track_drag.py`).
- Motion presets (`motion.py`: Motion menu and the clip right-click menu):
  slide in / out, pop, zoom, shake on video, image and text clips, with
  easing baked into ordinary keyframes (so projects stay readable by the
  original). Length and easing are settings (`motion_seconds`, `motion_ease`).
- Pan and zoom (`clip_view.py`, `player_pan.py`): `clips.zoom_percent`,
  `pan_x_percent`, `pan_y_percent` (percent of the frame; NULL = none; older
  project files get the columns on first load). They are the clip's base scale
  (times `fit_percent`) and position offset in `sequence_player._layer_items`
  (snapshot slot 37), so keyframes and Motion presets add on top, the preview diff
  sees them (`sequence_preview_diff`: in the layer descriptor), a slice keeps them and
  Undo restores them. The render takes the same snapshot and compositor, so it is
  baked into the output. Controls: drag the picture in the player (grab), the scroll wheel / two-finger
  scroll over it (zoom toward the pointer; macOS coasting is ignored), - / + / Reset in
  the transport bar, and Motion > Pan and Zoom... (a dialog with numbers).
  While the mouse is held the player composes the frame itself (`LiveCompose`; a
  frame is about 3 ms once the decoder is warm, against ~130 ms through the preview
  worker), then the usual refresh takes over on release. The pan is held where the
  picture still covers the frame. With the clip's source (or proxy) unreadable all three
  controls refuse with a message (`media_offline`): the preview worker would otherwise store
  black frames as finished (a missing file is just skipped by the compositor).
- Pan and zoom target: the selected video / image clips that cover the playhead; with none, the top
  video / image clip under the playhead (`clip_under_playhead`), which `begin()` then selects so the
  edit shows. Diagnostics: the transport buttons stay enabled and say, in the status bar, why they
  did nothing (`ViewController.explain`: no clip under the playhead / playing); `clip_view.diag` writes each decision to `panzoom.log` in the data folder
  (about 200 KB at most, repeats within 3 s dropped).
- Build info (`build_info.py`): commit, branch, time, uncommitted files and a source fingerprint are
  written into the app by `build_app.sh`. Help > About shows only the version and the build stamp
  (`Build 19ef6ec+`); the status-bar stamp is the same and turns orange when not current. Three states: *restart* (the installed app's file differs from what this process started
  with), *rebuild* (the source folder it was built from has changed) and *ok*. From source it
  reads git live. (`counter.txt` is the upstream build counter and no longer shown.)
- In and Out points (`marks.py`): I and O set them, Shift+I / Shift+O go to
  them, Option+X clears. They show on the ruler as halves of the playhead
  marker and can be dragged. The Render panel can render In to Out only
  (video, audio and captions cut to the range).
- Render: an Encoder choice (Fast with the Mac's video hardware, or High
  quality on the CPU), and bitrates that grow with the Output Size
  (the original has a single resolution: the sequence's).
- Render Output Size: composite at 1080p, 1440p or 4K UHD from a smaller
  sequence (positions, scales and text grow with it).
- Split render (`render_farm.py`, `render_worker.py`, `render_farm_ui.py`): the
  Render panel's **Render on** menu cuts a render into pieces that several
  workers render at once, on this Mac and on other Macs over ssh
  ([Split render](#split-render)).
- A bigger, grabbable playhead handle.
- An application icon, an About box, and a packaged `.app`.

## Gotchas

1. **Windows paths do not resolve.** Project files store the full path of
   every media file. A project made on Windows (`P:/Flave/clip.mp4`) opens on
   a Mac with every clip offline. Fix it with right-click > Replace in the
   Footage panel: pick the new file, and FLAVE offers to relink the other
   missing files that sit in the same place relative to it.
2. **ffmpeg and ffprobe must be installed** (`brew install ffmpeg`). The app
   adds `/opt/homebrew/bin` and `/usr/local/bin` to its PATH, so Finder
   launches find them, but it does not bundle them.
3. **The hardware encoder is picky about size.** The H.264 hardware encoder
   refuses very small frames (it failed at 256 x 144). The Render panel
   tests the real output size first and falls back to the CPU encoder with a
   message. Hardware encoders usually give lower quality than x264 at the
   same bitrate (the two were not compared side by side here); choose High
   quality (CPU) for final output.
4. **Hardware or CPU, the default bitrate is 5 Mbps** until you choose an
   Output Size above the sequence size, then it scales with the pixel count
   (20 Mbps at 4K UHD). Once you type a bitrate it stops changing.
5. **4K sources in a 1080p sequence are slow on the CPU.** Clips dropped
   from now on are scaled to fit, which helps; a clip already in a project at
   100% crops the centre of the 4K picture and is the slow case (upscaling
   at 4K output).
6. **A project is touched when you open it.** Opening a project adds columns
   (see Project files). Keep a copy before moving a project between the
   Mac and Windows versions.
7. **Undo does not cover In / Out changes** (they are saved the moment you
   set them).
8. **The `.app` starts with no project and its own settings.** It does not
   read the settings of a `python project_manager.py` session. Use File >
   Open Project.
9. **The macOS menu bar says "Python"** when run from source unless pyobjc is
   installed (`pip install pyobjc-framework-Cocoa`); the packaged app has
   the right name from its Info.plist.
10. **The ad hoc signed app is blocked by Gatekeeper on other Macs.**
    Right-click, Open, or `xattr -dr com.apple.quarantine "FLAVE for Mac.app"`.
11. **Python 3.11 or newer** is needed for fast preview audio reads (as in the
    original); 3.14 is what this was built and tested on.
12. **Pillow is optional but recommended.** Playback decodes preview JPEGs on
    background threads; with Pillow the decode does not hold the GIL.

## Project files

The Mac version adds three optional pieces of data to a project database.
Older projects get them automatically the first time they are opened.

| Table.column | Meaning |
|---|---|
| `clips.fit_percent` | Fit scale of a clip dropped when larger than the sequence |
| `footage.display_name` | The footage item's own name (the file name is unchanged) |
| `sequences.mark_in`, `sequences.mark_out` | In and Out points (frames, inclusive) |

Fades and dissolves are ordinary keyframe clips (opacity and volume), so the
original version treats them as it treats any keyframe clip.

What to expect, in each direction (reasoned from the code, not tested on
Windows):

- **Original -> Mac:** opens; columns are added. Media paths may need fixing
  (gotcha 1).
- **Mac -> original:** the extra columns are ignored by the original, so fit
  scaling, display names and marks are not seen there (a clip with a fit scale
  shows at 100% in the original). Keyframe fades work.

## Performance

Measured on the machine above; your numbers will differ.

| Task | Result |
|---|---|
| Preview build, 1080p sequence, 4K source | about 15 fps (it was 4.6 fps before the compositor fast paths) |
| Playback from the preview cache | steady 30 fps; median gap 30 ms, 2% of frames over 50 ms |
| 4K UHD render of a 4K clip, hardware encoder | about 19 fps (10.5 fps with x264) |
| 4K UHD render of the same clip, upscaled from a 1:1 crop | about 12 fps |

Where the time goes: at 4K the encoder was the wall with x264 (15 fps alone);
with the hardware encoder the render thread is the limit (about 20 ms of
compositing in isolation, 36 ms inside a live render because it competes with
ffmpeg for memory bandwidth). Faster would mean moving less data per frame
(an ffmpeg-filter fast path for plain-cut timelines, or compositing several
stretches at once), not a lower-level language.

## Split render

One render cut into pieces, rendered by several workers at once, joined without
re-encoding. Two reasons: the compositor is one thread per render, so one render
uses a fraction of a many-core Mac; and a second Mac that is otherwise idle can
render part, or all, of it without slowing the Mac you edit on.

**Render on** (Render panel, Mac only): **This Mac**, **This Mac + <machine>**,
**<machine> only**, and the same for all machines when there are several. **Machines...**
(also Settings > Global Settings > Render machines...) sets the number of workers on
this Mac (default: cores / 4, at most 3; 1 means the old one-process render), whether
workers run at low priority (default yes: `nice 10`, so editing stays responsive), and
the other Macs (name, host, user, FLAVE folder, workers). A render shorter than about
8 seconds, or with one worker and no machine, is not split.

The process (`RenderFarm._render`):

1. The app saves a render package (the timeline snapshot, which is plain data, and the
   render settings) and starts mixing the audio.
2. Each other Mac is checked: ssh without a password, a FLAVE folder with a `.venv`, the
   same code (a hash of the `.py` files; a packaged app compares versions only). Media
   that is not at the same path there is copied once to `~/.flave-farm/media` (rsync,
   resumes, runs in the background, so the first render does not wait for it and the
   machine joins a later render). The project database is copied (sqlite backup).
3. Workers start (`render_worker.py`, one process each, a line protocol on stdin / stdout).
   Each encodes a short probe clip; a machine whose clip does not join with this Mac's
   and decode to identical frames is not used (see below).
4. The range is cut into pieces of 4 to 12 seconds, about 3 per worker. Each worker
   takes the next free piece and renders video only; a remote piece is copied back. When
   no fresh piece is left, an idle worker renders a second copy of the slowest piece and
   the first copy to finish wins, so a slow machine holding the last piece does not hold
   up the render.
5. The pieces are joined (`ffmpeg -f concat -c copy`) with the audio and captions, and
   the frame count is checked.

A failed worker hands its piece back; if every remote machine fails, this Mac
finishes (a piece that fails three times ends the render with the reason). Cancel
stops every process, on both Macs. Working files are removed from both. Remote machines
run from source (code folder + `.venv`), not from the packaged app; this Mac can be either.

Measured (Mac mini M6 12 cores 32 GB, iMac i7-10700K 8c/16t 64 GB; synthetic 2 minute
project, 4K source, 1080p output, H.264 hardware encoder; `tools/make_test_project.py`):

| Render | Time |
|---|---|
| This Mac, one process (the old way) | 35.5 s |
| This Mac, 3 workers | 22.8 s |
| This Mac + iMac | 22 to 28 s (the iMac is about 4 times slower here; it helps little on a short job) |
| iMac only | 86 to 97 s, this Mac idle |

Scaling of 4K renders on the M6 (the benchmark's mini render run N times at once): 1
worker 28 fps, 2 workers 48, 3 workers 58, 6 workers 60 (HEVC hardware); x264 24, 37, 46,
50. More than 3 workers gains little.

Gotchas:

- **Hardware HEVC does not mix across these two Macs.** The iMac's hardware HEVC encoder
  writes different stream settings from the M6's; the joined file loses frames in Apple's
  decoder. The probe catches it and the iMac is left out (with a warning). Hardware H.264
  from the two Macs does join and decode identically (checked frame by frame with ffmpeg
  and Apple's hardware decoder); so do x264 and x265. HEVC with **High quality (CPU)**
  also mixes. Two Apple Silicon Macs were not tried.
- Pieces from different machines are not bit-identical (different encoder, a little
  rounding in the compositor): 44 dB PSNR between the same project rendered on each Mac.
- The media copy is rsync over ssh: on Wi-Fi a large project takes a while the first time.
  Media already at the same path on both Macs (a shared volume) is not copied.
- The remote Mac must run the same code: `git pull` there after changing the code here.
- Remote jobs live in `~/.flave-farm/jobs/` while they run; the media mirror
  `~/.flave-farm/media` stays (delete it to reclaim the space).

Tools: `tools/benchmark.py` times decode, compositing, encoding and a mini render
(`--quick` for a shorter run; `compare A.json B.json` prints two machines side by side;
results go to `benchmarks/`, which git ignores). `tools/make_test_project.py` builds a
small generated project to render.

Ubuntu workers (tried, not a goal): `tools/setup_workers.sh -i KEY.pem user@host ...` prepares
Ubuntu 26.04 machines (`tools/prep_ubuntu_worker.sh`: ffmpeg, a Python venv, an idle
shutdown guard) and copies the code; the machine is then added in Machines... like a Mac,
and the Encoder must be **High quality (CPU)** (the Linux box has no VideoToolbox; per-machine
encoder choice is not built). Tested on three EC2 instances (4, 4 and 48 vCPU): renders
join correctly, but they were **not faster** than this Mac: a 2-minute 4K project took 28 s
(x264) / 48 s (x265) on the M6 with 3 workers and 60 s / 65 s on the 48-vCPU instance
(its CPUs were fully busy: per-core speed, not a bottleneck), and media first has to
cross the uplink. Offloading pays off for keeping a Mac free, not for speed, unless the
instance is much bigger than that. Many workers on one machine are started 0.4 s apart
because sshd drops bursts of logins.

## Automatic proxies

`auto_proxy.py`. Importing a file only records its path (nothing is copied), so on a slow
drive the viewer stalls on every seek. `footage_importer.import_footage` now calls
`auto_proxy.schedule`, which returns at once; a background thread decides and works.

- **Decision** (`decide`): video, at least 100 MB, short side at least 480 px, no 50% proxy
  yet; the bitrate it needs is `size_bytes / duration` (already in the footage row); a
  cold timed read of three spots in the file (F_NOCACHE, at most 3 s) gives the drive's
  speed. A proxy is made when the drive reads less than 3 times the bitrate. The
  filesystem type (`mount`: smbfs, nfs, afpfs, ...) is reported but the measurement
  decides, so a slow USB disk is caught and fast network storage is left alone.
- **Where it runs:** if the volume's server (from the mount source) is one of the Render
  machines and ssh works, the proxy is made there with plain ssh + ffmpeg (no FLAVE code
  needed on it) and copied back, or written straight onto the same share when the
  Proxy Path is on it. Otherwise, and on any failure there, it is made here (one read of
  the file). A Mac that serves the share must let ssh read external drives: Full Disk
  Access for `/usr/libexec/sshd-keygen-wrapper`; without it the code says so and
  reads the file here.
- **The proxy:** 50% (`scaled_size`), H.264, GOP 15, bitrate about 0.1 bit per pixel and
  frame (3 to 30 Mbit/s), written as `<name>.50.mp4.part.mp4` and renamed when complete.
  A 40 s 4K clip took 4 s here and 21 s on the Intel iMac. A row goes in `Proxies`, the
  footage default and its clips are set to 50%, and the open timelines reload.
- **When the hardware decoder cannot read a file.** Apple's decoder refuses some streams
  (it answered "bad data" for every picture of one camera's 4K H.264), and ffmpeg then
  keeps running for hours without writing anything. So each file first has its opening
  seconds decoded in hardware (`hw_decode_ok`, under a second; the first message from
  ffmpeg counts as a failure), and only a file that passes is decoded in hardware. The
  order is hardware decode + hardware encode, software decode + hardware encode (4.5x
  real time on that camera's 4K), software decode + x264. An encode whose time does not
  advance for 60 seconds (`STALL_SECONDS`) is stopped and the next way is tried. ffmpeg
  runs with `-loglevel error`, so this is the only place the failure shows.
- **Settings:** Global Settings > "Make proxies automatically ..." (`auto_proxy`, on by
  default); the Proxy Path is back in Project Settings; the Proxy Manager window's
  Generate now works on the Mac with the same encoder.
- **At project open** (`scan_project`, in a thread): footage with no 50% proxy is queued
  unless its last check still stands. The project database keeps one row per footage in
  an `AutoProxy` table (none / queued / done / failed, with the file's size and time;
  undo ignores it). "None" is trusted for a day while the file is unchanged, "failed" for an
  hour, "done" always; "queued" means interrupted, so the next open resumes it (from the
  start: ffmpeg does not resume). Footage that clips use goes first. Half-written
  `*.part.mp4` files older than two minutes in the proxy folder are deleted.
- **Sleep:** while a proxy job runs the app holds `caffeinate -i -s -w <its pid>` (`_keep_awake`), so
  the Mac does not go to sleep mid-encode (a sleep stopped one 75% of the way, and the network
  drive it read was let go). `-i` alone is not enough: it does not stop the Maintenance Sleep that
  ends a dark wake, `-s` does (on AC power). It ends with the last job or with the app; the
  display may still sleep.
- **Several at once:** a planner thread decides and chooses where each job runs; up to 4
  workers encode. One job per machine and one per source drive (two reads of one slow drive
  only slow each other down), at most 2 on this Mac. A remote that fails hands its job to
  this Mac. The status bar shows one line for all of them ("Making 2 proxies: a 16%, b 28%
  (1 waiting)"). Quitting or cancelling stops them all; `cancel_all` leaves them "queued".
- **Not done:** an encode cannot resume where it stopped; the full 21.7 GB over Wi-Fi case
  was measured (about 12 MB/s) but a whole proxy of it was not run; the proxy written
  straight onto a share by the machine that serves it was not run (macOS blocked ssh from
  reading the external drive there).

## Not verified

- The CUDA path on this branch (nobody here has an NVIDIA machine).
- Opening Mac-saved projects in the original, and the reverse.
- Text clips rendered at an Output Size other than the sequence size
  (written, never exercised).
- The on-player text move / edit overlay in the docked player.
- The Dock icon and the application-menu name from source on every macOS
  version; the packaged app is the reliable way.
- Multi-monitor layouts, Retina scaling of the player on external displays,
  live switching between light and dark appearance.
- Very long projects and many-layer timelines.
- Split render: a remote Mac on Wi-Fi, a remote
  Apple Silicon Mac, a project whose media is on a shared volume, the packaged app as
  a remote machine, and text clips at another Output Size. Tested with two Macs on a
  wired network.
- There is no automated test suite; checks were run headless (Qt offscreen)
  against small generated projects.

## Staying in step with the original

The original keeps changing; this port has to be merged forward regularly.

- Remote setup: `origin` is the fork, `upstream` is the original and is
  read-only (its push address is disabled on purpose).
- Routine: `git fetch upstream`, then merge `upstream/main` into
  `macos-cpu-backend`; small and often. `counter.txt` (the build number)
  conflicts every time: take the original's.
- Mac-only code sits behind seams so shared files stay close to the original:
  `cpu_compositor.py`, `sequence_player_cpu.py`, `workspace.py`, `theme.py`,
  `transport.py`, `timeline_scale.py`, `footage_drop.py`, `footage_names.py`,
  `clip_fit.py`, `fades.py`, `marks.py`, `app_paths.py`, `version.py`,
  `packaging/`, `assets/`.
- Shared files this port edited (merge-conflict hot spots): `render_manager.py`,
  `sequence_timeline.py`, `sequence_timeline_sql.py`,
  `sequence_timeline_ruler.py`, `sequence_timeline_clips.py`,
  `sequence_player.py`, `sequence_player_preview.py`,
  `sequence_preview_worker.py`, `project_manager.py`, `footage_manager.py`,
  `footage_manager_display.py`, `sequence_manager.py`, `new_project.py`,
  `global_settings.py`, `cuda_context.py`, `window_snapshot.py`,
  `cpu_decoder.py`.
- After a merge: a new window or tool must be hooked into the main window
  (`workspace.embed`, the menus), and a new GPU effect or a change to the
  PTX kernel or `SequencePlayer._blend` must be ported to
  `cpu_compositor.blend_layer`. Every effect in the original at the time of
  writing is ported.
- Nothing is sent to the original repository from here.

## Running, building, data locations

- Run from source: `python project_manager.py` in a venv with
  `PySide6 numpy pillow` (and optionally `pyobjc-framework-Cocoa`), with
  ffmpeg installed. Apple Silicon: use Homebrew under `/opt/homebrew`
  (`brew install python@3.14 ffmpeg`) and a venv made with that Python; an
  Intel Homebrew venv (`/usr/local`) does not run there. Nothing in the code
  depends on the architecture.
- Build the app: `packaging/build_app.sh` makes `dist/FLAVE for Mac.app`
  (about 155 MB, ad hoc signed). `packaging/README.md` covers Developer ID
  signing and notarization (not done).
- Data: from source, `globalsettings.db` and the Whisper `models` folder sit
  next to the `.py` files, as in the original. As an app, they are in
  `~/Library/Application Support/FLAVE for Mac/`. `FLAVE_DATA_DIR` overrides
  both.
- Project files, preview caches (`*_Preview.db`), audio caches and undo files
  sit beside the project, as in the original.

### Daily upstream check

`tools/upstream_watch.sh` runs every day at 07:00 through a launch agent
(`~/Library/LaunchAgents/io.github.mtsprout.flave-upstream-watch.plist`; the
source copy is in `tools/`). It only runs `git fetch upstream`. If the
original's `main` has new commits, a read-only Claude run writes a triage
report to `upstream-reports/YYYY-MM-DD.md` (what changed, whether it applies,
port work needed, merge forecast) and a macOS notification appears. It never
merges or pushes. The log is `upstream-reports/watch.log`. Run it by hand with
`tools/upstream_watch.sh --force`. The Mac must be awake; a missed run happens
at the next wake. Stop it with
`launchctl bootout gui/$(id -u)/io.github.mtsprout.flave-upstream-watch`.
