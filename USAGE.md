# Using FLAVE for Mac

A walkthrough of the editor, from a blank project to a finished file. It assumes
you have cut video before (tracks, clips, playhead, in and out points, keyframes)
and just need to learn where FLAVE keeps things.

Where the Mac version differs from the original Windows editor, this guide covers
the Mac behavior only. For the full list of gaps and gotchas, see
[MACOS-PORT.md](MACOS-PORT.md).

**Keyboard note.** Menus and this guide write shortcuts the way the code does,
for example `Ctrl+C`. On a Mac, `Ctrl` in those shortcuts is the **Command** key.

## Contents

1. [Starting the app](#1-starting-the-app)
2. [The main window](#2-the-main-window)
3. [Projects](#3-projects)
4. [Importing footage](#4-importing-footage)
5. [Sequences](#5-sequences)
6. [Putting clips on the timeline](#6-putting-clips-on-the-timeline)
7. [Playing and navigating](#7-playing-and-navigating)
8. [Editing clips](#8-editing-clips)
9. [Tracks](#9-tracks)
10. [Fades and cross dissolves](#10-fades-and-cross-dissolves)
11. [Keyframes](#11-keyframes)
12. [Text and captions](#12-text-and-captions)
13. [Preview refresh](#13-preview-refresh)
14. [In and Out points, and rendering](#14-in-and-out-points-and-rendering)
15. [Settings](#15-settings)
16. [Keyboard shortcuts](#16-keyboard-shortcuts)
17. [Troubleshooting](#17-troubleshooting)

---

## 1. Starting the app

- **The packaged app:** open `FLAVE for Mac.app` (build it with
  `packaging/build_app.sh`; the result is in `dist/`). Because the app is only
  ad hoc signed, macOS may ask you to approve it the first time: right-click
  it, choose **Open**, and confirm.
- **From source:** in the project folder, run `python project_manager.py` (see
  the README for installing the requirements; FFmpeg must be installed, for
  example with `brew install ffmpeg`).

FLAVE reopens the project you had open last, with your window layout.

## 2. The main window

Everything lives in one window:

```
+----------------------+------------------------------+
| Footage              |                              |
| (your imported       |        Player                |
|  media)              |        (with transport bar)  |
+----------------------+                              |
| Sequences            |                              |
+----------------------+------------------------------+
| Timeline tabs: one tab per open sequence            |
| (tracks, clips, ruler, track height, zoom bar)      |
+-----------------------------------------------------+
```

- **Footage** (top left) lists everything you imported.
- **Sequences** (bottom left) lists your timelines.
- **Player** (center) shows the frame at the playhead. A transport bar sits
  under it.
- **Timelines** (bottom) are tabs. Open as many sequences as you like and switch
  between them. The × on a tab closes it.
- **Render** opens as a panel on the side (File > Render, or the Mark menu).

Drag the dividers to resize panels, and drag a panel's title to move it. Your
layout is remembered. If it gets messy, use **Windows > Reset Layout**.

The menu bar changes with what is in front. The menus you will use most:

| Menu | What is in it |
|---|---|
| File | New Project, Open Project, Close Project, Import Footage, Render, Exit, About |
| Edit | Undo, Redo, then the front timeline's clip editing (copy, cut, paste, find) |
| Footage | Import, Slug (color bar or fill), Sort By (name, type, size, length) |
| Sequence | Add New Sequence |
| Tracks | Add a video, audio, image, caption, keyframe or text track |
| Transitions | Fades, Cross Dissolve, Fade Length |
| Motion | Pan and Zoom, Slide, Pop, Zoom and Shake presets, Motion Options |
| Effects | Drop Shadow, Blur, Focus In, Focus Out, Remove Blur and Shadow |
| Text | Add Title, Add Lower Third, Reveal Selected Text, Typing Speed |
| Mark | In and Out points, and Render In to Out |
| Preview | Refresh, Clear Video, Clear Audio |
| Settings | Global Settings, Project Settings |
| Windows | Show or hide the panels, Reset Layout |
| Help | About FLAVE for Mac (also in the application menu): the version and build stamp |

## 3. Projects

A project is a single `.db` file that holds your footage list, sequences, clips,
keyframes and settings. Your media files stay where they are on disk.

Each new project gets **its own folder**, the project home:

```
~/Documents/FLAVE Projects/   <- made for you the first time it is needed
  My Film/                    <- one folder per project
    My Film.db                <- the project (its undo and cache files sit beside it)
    render/                   <- every render goes here by default
  Another Film/
    ...
```

- **New Project:** File > New Project, then type a name. FLAVE creates
  `~/Documents/FLAVE Projects/<name>/` with the project and a `render` folder
  inside, and the folder `FLAVE Projects` itself if it is not there yet. To keep
  projects somewhere else (another drive, say), set the **Projects folder** in
  Global Settings; new projects then go there.
- **Open Project:** File > Open Project, and pick a project file. The dialog starts
  in the folder of the project you used last, or in the projects folder if there
  is none. Projects you made before keep their own folders.
- **Close Project:** File > Close Project.

Undo and redo work across the project: `Ctrl+Z` and `Ctrl+Y`. The undo stack
size is a setting (see [Settings](#15-settings)).

## 4. Importing footage

Three ways in:

1. Drag video, audio or image files from **Finder** onto the Footage panel.
2. File > Import Footage (or Footage > Import).
3. Drag files straight onto a timeline or the player (see the next section).
   They are imported and placed in one step.

Importing a file twice reuses the existing footage item instead of making a copy.
Importing never copies the file: the project points at it where it is.

**Slow drives get a proxy automatically.** When a file is imported, FLAVE times a short
read of it. If the drive (a network share, Wi-Fi, a slow external disk) cannot read it as
fast as the video needs to play, FLAVE makes a **50% proxy** (half the width and height,
a much lower bitrate) in the background and your clips switch to it when it is ready.
The status bar shows the progress. The proxy is only for editing and preview: **final
renders use the original file.** The proxy goes in the project's **Proxy Path** (Settings
> Project Settings; the project folder if you have not set one), so point that at a drive
with room if your Mac's disk is small. If the machine that holds the drive is one of your
**Render machines**, FLAVE asks that machine to make the proxy (it reads the file at the
drive's own speed); otherwise it reads the file once over the slow link. Turn this off
under Settings > Global Settings. When you open a project, FLAVE also checks the footage
it has not looked at yet (or that was interrupted) and makes the proxies that are needed, a
few at a time (one per drive or machine, two at most on this Mac). A proxy that was cut
off by quitting starts over the next time you open the project. You can also make one by
hand from the Footage panel (Proxies).

In the Footage list:

- **Rename:** press and hold on a row for about half a second, or right-click >
  **Rename**. This sets a display name only; the file on disk keeps its name.
- **Sort:** Footage > Sort By.
- **Columns:** the proxy, size, codec and pixel-aspect columns start hidden.
  Right-click the header to show them.
- **Slug:** Footage > Slug makes a solid color bar or color fill you can use as a
  background or a title card base.
- **Replace** (right-click) points a footage item at a different file and keeps
  its clips. Use it when media moved or a project came from another computer.
  After you pick the file, FLAVE offers to relink the other missing files that
  sit in the same place. **Remove** takes the item out of the project.

## 5. Sequences

A sequence is one timeline with its own size, frame rate and tracks.

- **Create:** Sequence > Add New Sequence, or right-click in the Sequences panel
  and choose **New Sequence**.
- **Open the timeline:** double-click it, or right-click > **Open Timeline**. It
  opens as a tab in the bottom area.
- **Rename:** right-click > Rename, or select it and press Enter or F2.
- **Settings:** right-click > Settings changes its size and frame rate.

Pick the sequence size before you start editing. Footage that is larger than the
sequence is scaled to fit when you drop it (see below).

## 6. Putting clips on the timeline

**Drop footage on the timeline.** Drag from the Footage panel, or from Finder,
onto the timeline.

- If the drop lands on a matching track, the clip goes there.
- If there is no track under the cursor, FLAVE **creates the tracks it needs**.
  A video file makes a video track and an audio track, linked together. An audio
  file makes an audio track. An image makes an image track.
- Footage bigger than the sequence is **fit-scaled** so it fits inside the frame
  (a 4K clip in a 1080p sequence shows whole, not cropped). The scale is stored
  with the clip, and you can still change it with keyframes.

**The drop preview.** While you drag over the timeline, a ghost box shows where
the clip will land, with the start timecode:

- A **white box** is where the clip (and its linked audio) will go on an existing
  track.
- A **dashed blue box** below the last track means no track is under the pointer,
  so FLAVE will create the tracks it needs ("New video track", "New audio track").
- A **red box** ("Can't drop here") means the drop would be refused: the wrong kind
  of track, or the start is inside another clip on that track.
- Dragging several files from Finder shows them one after another, as they will be
  placed.

**Drop footage on the player.** This adds the clip at the playhead.

**Double-click a footage row** to add that clip at the playhead.

Video clips with sound arrive as a linked pair. Moving or trimming one moves the
other. Right-click > **Unlink** to separate them, and **Link** to join selected
clips again.

## 7. Playing and navigating

### The transport bar

Under the player: Home, Previous edit, Play/Pause, Next edit, End. Next to those
are the timecode, the sequence length, and a **Size** dropdown that scales the
player picture (it also shows the In and Out marks when set).

The Size dropdown only changes how big the picture is drawn in the player. It
doesn't change what you render.

### Keys (with focus in the player or timeline)

| Key | Action |
|---|---|
| Space | Play / Pause |
| K / L | Pause / Play |
| Left / Right | Back / forward one frame |
| Shift+Left / Shift+Right | Back / forward ten frames |
| Up / Down | Jump to the previous / next edit |
| Home / End | Go to the start / end of the sequence |

### The timeline

- Click or drag in the **ruler** to move the playhead. Grab the handle at the top
  of the playhead to scrub.
- **Zoom:** `+` and `-`, or Alt+scroll. `+` and `-` keep the playhead where it is
  on screen (or the middle of the view when the playhead is off screen). Alt+scroll
  zooms around the mouse pointer.
- **Zoom navigator:** the bar at the bottom shows the whole sequence, with a lit
  window for the part you are looking at. Drag either end of the window to zoom:
  both ends move together, so the window shrinks toward its middle as you zoom in.
  Drag the middle of the window to move along the timeline. Click outside the window
  to jump there, and double-click to fit the whole sequence.
- **Track height:** the slider at the bottom left of the timeline makes every
  track taller or shorter. This is display only, and it is remembered.
- **Ruler marks and grid lines follow the zoom.** Zoomed out, the ruler is numbered
  in seconds (or minutes). As you zoom in, it subdivides: half-second marks with
  timecode labels, then labels every 10, 5, 2 and finally every frame, with lighter
  ticks between. The vertical grid lines in the clip area follow the same marks.
- **Snap to grid.** When you move or trim a clip, scrub the playhead in the ruler, or
  drag an In or Out mark, it jumps onto a nearby grid line (within about 6 pixels, or
  your Pixel Snap-To setting if that is larger). A white line shows what it snapped
  to. Clips also keep snapping to other clips' edges and to markers as before. Turn
  grid snapping off or on with **Edit > Snap to Grid** or the **S** key. That setting
  is for the current project; see Settings below for the global default.

## 8. Editing clips

Select a clip by clicking it. Select several with a rubber band (drag in empty
space) or by clicking several.

| To do this | Do this |
|---|---|
| Move a clip | Drag it. It snaps to neighboring clip edges and the playhead. |
| Trim a clip | Drag its left or right edge. |
| Cut (razor) | Click the **Razor** button in the tool bar above the tracks, or press `C`, then click a clip where you want to cut. The razor stays on, so you can keep cutting. Click **Select**, or press `V` or Escape (or right-click), to go back. Linked audio is cut too. Or right-click a clip > Slice. |
| Copy / Cut | `Ctrl+C` / `Ctrl+X` |
| Paste | `Ctrl+V` pastes at the playhead ("Paste To Tic"). Edit > **Paste to End**, **Paste w/New Tracks** and **Paste Insert w/New Tracks** are also there. |
| Delete | Delete key, or right-click > Delete. Leaves a gap. |
| Ripple delete | Right-click > **Ripple Delete**. Closes the gap. |
| Change speed | Right-click > **Speed...** (1 to 1000 percent). Linked clips change together. |
| Change audio gain | Right-click an audio clip > **Gain...** |
| Rename a clip | Right-click > Rename |
| Disable / Solo | Right-click > Disable (or Enable), Solo |
| Add a marker | Right-click > Marker > Add To Mouse Click, or Add to Time Tick |
| Ripple, roll or slip | Pick the tool in the tool bar or press `B`, `N` or `Y` (see below). `V` goes back to Select. |
| Detect scene cuts | Right-click a video clip > **Scene Detect (Slice)** |

Right-click on a marker to edit or delete it.

### Editing tools

The tool bar above the tracks has **Select** (`V`), **Razor** (`C`), **Ripple** (`B`),
**Roll** (`N`) and **Slip** (`Y`). Press `V` or Esc to go back to Select.

- **Ripple:** drag a clip's edge. The clip is trimmed and everything after it, on every
  track, moves by the same amount, so no gap opens and none is lost. Dragging a left
  edge keeps the clip where it is and changes what it shows. Linked audio trims with the
  video. Things that would run into a clip that can't move stop at it.
- **Roll:** drag the cut between two clips that touch. The first clip's end and the second
  clip's start move together, so the total length doesn't change. Linked audio rolls too.
  It stops when either clip would shrink to nothing or run out of source. A clip edge
  with no clip touching it can't be rolled.
- **Slip:** drag inside a video or audio clip. The clip keeps its place and length, and
  shows an earlier or later part of its source (drag right to see earlier footage). It
  stops at the start or end of the source file. Linked audio slips with the video. Text,
  image and keyframe clips have no source to slip.

All three snap to the grid like other edits, and each is one undo step.

## 9. Tracks

Add tracks from the **Tracks** menu or by right-clicking empty timeline space:

`+ Video`, `+ Video/Audio`, `+ Audio`, `+ Image`, `+ Caption`, `+ Keyframe`,
`+ WYSIWYG Text`.

Right-click a track's header for:

- Delete Track
- Move > Up, Down, To Top, To Bottom
- Disable (mute or hide it) and Solo
- Open / Collapse Selected, to show or fold tracks
- Track Display Properties
- Duplicate Track(s) > Above or Below

**Reorder tracks** by grabbing a track's name and sliding it up or down. A blue line shows
where it will land. Let go to drop it (one undo step). Move > Up / Down / To Top / To
Bottom in the right-click menu do the same. Tracks higher in the list are drawn on top of
tracks below them.

## 10. Fades and cross dissolves

All of these are in the **Transitions** menu, and in a clip's right-click menu
under **Fade**. Each one is a single undo step.

1. Select one or more clips.
2. Choose **Fade In**, **Fade Out**, or **Fade In and Out**.

Video and image clips fade in opacity. Audio clips fade in volume. The fade is a
ready-made keyframe clip on a keyframe track above the clip. You can edit it like
any keyframes ([next section](#11-keyframes)).

**Fade length:** Transitions > **Fade Length...** sets the default, in seconds.
A fade can't be longer than the clip allows. Very short clips get a shorter
fade.

**Cross dissolve:** select two clips of the same kind that **overlap in time on
different tracks**, then choose **Cross Dissolve**. Over the overlap, the upper
video clip fades in (if it starts later) or out (if it ends first). With two audio
clips, the sound crossfades. If you don't meet those conditions, FLAVE says what
to select.

## 10a. Motion presets

The **Motion** menu (and a clip's right-click > **Motion**) adds one-click
animation to the selected video, image or text clips. Like the fades, each
preset is built from ordinary keyframes on keyframe tracks above the clip, in a
single undo step, so you can open and tweak the keys afterward.

| Preset | What it does |
|---|---|
| Slide In (Left, Right, Top, Bottom) | The clip glides in from off screen to where it sits |
| Slide Out (Left, Right, Top, Bottom) | The clip glides off screen at its end |
| Pop In / Pop Out | Scales up with a slight overshoot (or shrinks away) while fading |
| Zoom In / Zoom Out (whole clip) | A slow push in or pull out of about 15 percent |
| Shake | A quick jitter that settles at the start of the clip |

**Motion > Motion Options...** sets the length in seconds (default 0.75) and the
easing (ease out, ease in, ease in and out, overshoot, or linear). Applying a
second preset to the same clip adds to its keys. If two presets overlap, the
newer one replaces the keys in the overlap.

## 10c. Pan and zoom a clip

For a shot that is too wide or off centre: zoom in and move the picture, no
keyframes needed. It is part of the clip's picture, so **the render has it too**,
exactly as the player shows it (it is not just a view setting).

1. Put the playhead on a video or image clip. Pan and zoom changes the clip you have
   selected there; if you have not selected one, it takes the top video or image clip
   under the playhead and selects it, so you can see which one it is.
2. **Pan:** grab the picture in the player and drag. The picture follows the
   mouse and stops where an edge of the picture would show.
3. **Zoom:** scroll over the picture (mouse wheel, or two fingers on a trackpad or
   Magic Mouse; up zooms in). It zooms toward the pointer, so what you point at stays
   where it is. Or use the **-** and **+** buttons next to *Zoom* under the player
   (hold to repeat; the number shows the zoom of the selected clip). **Reset** puts
   the clip back to the whole picture, centered. 100% is the clip as it sits in the
   frame; 200% shows the middle half.
4. For exact numbers: **Motion > Pan and Zoom...** (or the clip's right-click
   menu) opens a small window with Zoom, Pan X and Pan Y, which also works on
   several selected clips at once.

The **Zoom** number under the player shows the zoom of the clip it would change, or `--` when
there is none (the playhead is in a gap, or the sequence is playing). If you press `+`, `-` or
Reset then, the status bar says why. Every decision is also written to
`panzoom.log` (in `~/Library/Application Support/FLAVE for Mac/`), which helps to explain a
case where nothing seemed to happen.

Pan and zoom redraws the picture from the clip's footage (or its proxy), so that file has to be
reachable. The proxy does not have to be finished, and the preview frames you already have are only
a cache: they are redone from the footage as you change the framing. If the footage's drive is
disconnected, FLAVE says so and changes nothing, instead of leaving black preview frames.

Each drag, each scroll and each run of button presses is one undo step. Pan and zoom stay with
a clip when you slice it. They add to Motion presets and keyframes: a *Zoom In*
preset on a clip you have already zoomed starts from where you left it.

A clip is zoomed from the middle of the frame, and a zoom step keeps what you are
looking at in the middle. Pan is measured in percent of the frame (pan 10% moves the
picture a tenth of the frame width). Panning is disabled while the clip plays.

## 10b. Effects: blur and drop shadow

The **Effects** menu (and a clip's right-click > **Effects**) adds a look to the
selected video, image or text clips. Like the fades and motion presets, each effect
is made of ordinary keyframes on a keyframe track above the clip, in one undo step.

| Effect | What it does |
|---|---|
| Drop Shadow | A soft shadow behind the clip, down and to the right, for the whole clip |
| Blur... | A constant blur. You type the radius in sequence pixels (20 is a good start) |
| Focus In | The clip starts blurred and sharpens over the motion length |
| Focus Out | The clip is sharp, then blurs at its end |
| Remove Blur and Shadow | Deletes the blur and shadow keys of the selected clips |

Blur and Drop Shadow are also keyframe types ("Blur" and "Drop Shadow") in the
keyframe dialog, so you can animate them yourself: blur is a radius (0 is none),
and the shadow is a strength from 0 to 100. The shadow's offset and softness are
fixed and scale with the frame height. A shadow follows the shape of the layer, so
it shows best on text and on clips scaled smaller than the frame.

Effects take extra time on the frames where they show (roughly a tenth of a second
per effect at 1080p), so previews and renders of effect-heavy sections are slower.

## 11. Keyframes

Keyframes animate a property over time. In FLAVE they live in **keyframe clips**
on **keyframe tracks** above the clip they affect, linked to it.

1. Add a keyframe track (Tracks > + Keyframe), or right-click a clip >
   **Add Keyframe Clip After**. Right-clicking a track also offers **Add Keyframe
   Clip**.
2. Pick the property the keyframe clip controls. One keyframe clip controls one
   property, and you can change it only while it has no keys.
3. Add keys: right-click the keyframe clip > **Key > Add At Playhead** or
   **Add At Mouse Click**, then edit values in the keyframe dialog.

Properties you can animate:

| Group | Properties |
|---|---|
| Position and size | position X, position Y, move (X and Y together), scale |
| Rotation and crop | rotate, crop X, crop Y, crop XY, crop edges (top, bottom, left, right) |
| Look | opacity, gamma, brightness, contrast |
| Effects | border (outline width and color), chroma (key out a color with a tolerance) |
| Audio | volume |

Notes:

- Values hold flat before the first key and after the last, and change in a
  straight line between keys.
- **Key > Paste** puts copied keys At Mouse Click, At Playhead or At Clip Center.
- **Key > Delete Keys Beyond Event Horizon** removes keys outside the clip.
- Keyframe clips can have their speed changed like any other clip.

## 12. Text and captions

### Text clips

1. Add a `+ WYSIWYG Text` track.
2. Right-click the track > **Add Text Clip**.
3. Edit the text on the clip, then set the font, size, color and optional drop
   shadow in the text style window.

The last style you used is the style of every new text clip.

### Titles and text animation

The **Text** menu has ready-made titles and reveals. They use normal text clips
and keyframes, so you can restyle or edit anything afterward.

- **Add Title:** asks for the words, then adds them centered at the playhead,
  fading in and out (4 seconds).
- **Add Lower Third:** asks for **Line 1** and an optional **Line 2**. With one
  line you get a single name at the lower left; with two, a larger first line
  and a smaller second. The text slides in from the left and fades out at the end
  (5 seconds). Each line goes on its own text track, and new tracks are created
  on top when none is free. Restyle or edit them later like any text clip.
- **Reveal Selected Text** (also a text clip's right-click > **Text Reveal**):
  - **Typewriter:** one letter at a time (several lines reveal line by line).
  - **Word by Word:** a word at a time, with a short pause after each.
  - **Line by Line:** a line at a time, top down.
  - **Wipe In / Wipe Out:** the text uncovers (or covers up) left to right over
    about a second. Wipe Out sits at the end of the clip.
- **Typing Speed...** sets characters per second for the typewriter (default 16).

Edit the text first, then apply a reveal: the timing follows the words that are
there. If you change the text afterward, apply the reveal again.

The fades in the Transitions menu work on text clips too.

### Captions

1. Add a `+ Caption` track, then right-click > **Add Caption** to type one by
   hand.
2. Or generate them: right-click an audio or video clip > **Generate Captions**.
   This needs the optional `faster-whisper` package (`pip install faster-whisper`)
   and runs on the CPU, so it can take a while on long clips.
3. Right-click a caption > **Edit** to fix the text.
4. **Find:** `Ctrl+F` searches captions, with `F3` and `Shift+F3` for next and
   previous.

When you render, tick **Include captions** to burn them into the picture, or
**Export subtitles as .srt** to get a separate subtitle file.

## 13. Preview refresh

FLAVE builds a preview of your sequence in the background so playback is smooth.
When you change a clip, the frames it affects are marked out of date and rebuilt.

- A small status line at the bottom right of the timeline shows progress.
- **F5** (or Preview > Refresh) rebuilds anything out of date. Pressing Play on a
  sequence with out-of-date frames does the same first. A window shows the
  progress and a **Time remaining** counter; it says "calculating..." for the
  first few seconds, and the estimate follows the speed of the last minute or so.
  The window blocks the other windows until it is done; Cancel (or Esc) stops it.
- **Preview > Clear Video** and **Clear Audio** mark everything out of date so
  the next refresh rebuilds all of it. Use these if something looks stale.
- **Project Settings > Preview Size** sets how large the preview frames are.
  Smaller is faster.

The ruler shows which parts are ready.

## 14. In and Out points, and rendering

### In and Out points

Marks limit what you render.

| Key | Action |
|---|---|
| `I` | Set In at the playhead |
| `O` | Set Out at the playhead |
| `Shift+I` / `Shift+O` | Go to In / Out |
| `Alt+X` | Clear In and Out |

The marks look like halves of the playhead handle on the ruler: the In mark's
body extends to the right of its edge and the Out mark's to the left, so together
they bracket the range. **Drag** either one to move it. The
transport bar shows the marked span. The marks are saved with the sequence.

### Rendering

1. Open the sequence you want to export, then choose **File > Render** (or
   **Mark > Render In to Out**).
2. In the Render panel, set:

| Option | What it does |
|---|---|
| Output | The file to write. It defaults to the project's `render` folder (`<project home>/render/<project>_<sequence>_v01.mp4`, counting up); a bare name also lands there. |
| Codec | H.264 or H.265 |
| Output Size | The sequence size, or 1080p, 1440p or 4K UHD. Bitrate follows the size until you change it yourself. |
| Range | **Entire sequence**, or **In to Out** (only when marks are set) |
| Encoder | **Fast (hardware)** uses the Mac's video encoder (VideoToolbox). **High quality (CPU)** uses x264 or x265: slower, and generally better quality at a given bitrate. |
| Render on | **This Mac** (several workers at once), or another Mac, or both. See [rendering on more than one worker](#rendering-on-more-than-one-worker). |
| GOP, Target Mbps, Burst Mbps | Standard encoder tuning |
| Fast start (YouTube) | Puts the index at the front of the file for streaming |
| Audio | Mono or Stereo (stereo is the default) |
| Include captions / Export subtitles as .srt | See [captions](#12-text-and-captions) |

3. Start the render. A progress readout and status line show how it is going.

Speed depends on the source and output size. On the test Mac (an Intel
i7-10700K), a 4K clip at 4K output with the hardware encoder rendered around 19
frames per second; with CPU x264 it was about 10. Your Mac will differ.

Hardware encoding needs a reasonably large frame size. If it can't run at the
chosen size, FLAVE shows a warning and uses the CPU encoder instead.

### Rendering on more than one worker

A render is cut into pieces that several workers render at once, then joined. On a
Mac with many cores three workers render much faster than one. The workers run at low
priority, so you can keep editing.

- **This Mac** uses the number of workers set in **Machines...** (the button beside
  **Render on**). With 1 worker, or a very short render, FLAVE renders in one process.
- **Another Mac** can take part, or do the whole render so this Mac stays free:
  choose **<name> only**. Add it in **Machines...** (name, host, user, the folder FLAVE is
  in there, workers). It needs ssh that works without a password
  (`ssh-copy-id user@host`), FLAVE with its Python environment in that folder and the
  same version as this Mac (`git pull` there), and ffmpeg. **Test** checks all of that.
- The first render that uses a Mac copies the media it does not already have to it, in
  the background; that Mac joins the render once the copy is done (this one carries on
  without it). Later renders reuse the copy.
- If a machine fails or goes away, the others finish its pieces. **Cancel** stops
  every worker on every Mac.
- Hardware HEVC pieces from different kinds of Mac may not join; FLAVE checks, and leaves
  such a Mac out with a warning. Use H.264, or High quality (CPU), to use it.

## 14a. Which build is this?

**Help > About FLAVE for Mac** (also under the application menu) shows the version
(`0.2.0-alpha`) and the build stamp, for example `Build 19ef6ec+`. The same stamp sits at
the right end of the status bar. The code is the commit the app was built from, and a `+`
means it was built with changes that were not committed yet.

The status bar stamp also tells you when you are not current, in orange:

- **A newer build is installed:** you installed a new app while this one was open. The
  running copy keeps the code it started with, so quit and reopen FLAVE.
- **The source has changed:** the code folder this app was built from has been edited
  since. Run `packaging/build_app.sh` and install the new app.

Hover over the stamp for a sentence about it. Run from source (`python project_manager.py`),
the stamp is read from the code folder live.

## 15. Settings

**Settings > Global Settings** (applies to every project) opens as a dialog with the
everyday options up top:

- **Projects folder:** where File > New Project creates projects (empty means
  `~/Documents/FLAVE Projects`)
- Dark Mode (the theme follows it)
- Snap to timeline grid (the default for every project; a project can override it)
- Player controls alignment
- **Render machines...**: workers on this Mac and other Macs for the
  [split render](#rendering-on-more-than-one-worker)

Click **Advanced** for the fine-tuning values: footage thumbnail size, playhead tick
heights, preview JPEG quality, preview frame limit, undo history length, and the snap
distance in pixels. The defaults suit most people.

**Settings > Project Settings** (this project only): Preview Size, and **Snap to Grid**
(follow the global setting, always on, or off for this project), and the **Proxy Path**
(where proxies are written; see Importing footage).

Where FLAVE keeps its settings: from source, in `globalsettings.db` in the code
folder. In the packaged app, in `~/Library/Application Support/FLAVE for Mac`.

## 16. Keyboard shortcuts

On a Mac, read `Ctrl` as **Command**.

| Key | Action |
|---|---|
| Space | Play / Pause |
| S | Snap to Grid on / off (this project) |
| K / L | Pause / Play |
| Left / Right | Previous / next frame |
| Shift+Left / Right | Back / forward ten frames |
| Up / Down | Previous / next edit |
| Home / End | Start / end of sequence |
| + / - | Zoom in / out on the timeline |
| I / O | Set In / Out |
| Shift+I / Shift+O | Go to In / Out |
| Alt+X | Clear In and Out |
| C / V | Razor tool / Select tool |
| B / N / Y | Ripple / Roll / Slip tool |
| Delete | Delete the selected clip |
| Ctrl+C / Ctrl+X / Ctrl+V | Copy / Cut / Paste at the playhead |
| Ctrl+Z / Ctrl+Y | Undo / Redo |
| Ctrl+F | Find in captions |
| F3 / Shift+F3 | Next / previous caption match |
| F5 | Refresh preview |

## 17. Troubleshooting

**Clips show as missing, or nothing plays after moving a project between
computers.** Projects store the full path to each media file. Paths from a
Windows machine, such as `P:/footage/a.mov`, don't exist on a Mac. Right-click the
footage > **Replace**, pick the file in its new place, and accept the offer to
relink the rest. See MACOS-PORT.md.

**Playback is choppy or the preview is blank.** Wait for the preview status line
to finish, or press F5. Lower Project Settings > Preview Size. Close other
heavy apps. Playback decodes video on the CPU, so very large or heavily
compressed sources (for example 4K H.265) are the slowest.

**A frame looks wrong after an edit.** Preview > Clear Video, then F5.

**Hardware render fails or is unavailable.** Switch Encoder to **High quality
(CPU)**.

**FFmpeg not found.** Install it (`brew install ffmpeg`). The packaged app also
looks in the usual Homebrew locations.

**Generate Captions is missing or fails.** Install `faster-whisper`.

**The app asks for approval every time it starts.** The app is ad hoc signed, not
notarized. Right-click > Open once, or approve it under System Settings >
Privacy & Security.

**Something I need isn't here.** Check [MACOS-PORT.md](MACOS-PORT.md) for the
list of features the Mac version lacks (screen capture, the
screenshot button, full-screen player, and others).
