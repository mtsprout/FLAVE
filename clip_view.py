# clip_view.py
# Pan and zoom of a timeline clip (video and image clips): the picture is
# enlarged and shifted inside the frame, for a shot that is too wide or off
# centre. No keyframes needed: three numbers per clip in clips.zoom_percent,
# clips.pan_x_percent and clips.pan_y_percent (NULL = untouched).
#   zoom  percent of the clip as it sits (100 = as dropped: oversized footage
#         already fits the frame, clip_fit.py). 200 shows the middle half.
#   pan   how far the picture is moved, in percent of the frame width (X,
#         positive = to the right) and height (Y, positive = down).
# The timeline keeps {clip id: (zoom, pan_x, pan_y)} for the clips that have
# one (tl._clip_views, load_clip_views); the player snapshot copies it
# (snapshot[37]) and sequence_player._layer_items uses it: zoom multiplies
# the clip's base scale (a scale keyframe is a percent of that, so Motion
# presets still work on top), pan adds to the position offsets. The preview
# diff (sequence_preview_diff) has it in the layer descriptor, so an edit
# refreshes only that clip's frames. Older project files get the columns on
# first load.
#
# Three ways to change it, all on the selected video / image clips under the
# playhead: the Pan and Zoom... dialog (Motion menu, clip right-click), the
# - / + / Reset buttons in the transport bar, and a drag on the picture in the
# player (player_pan.py). The buttons and the drag go through ViewController:
# the picture follows live (the clips' preview frames are redone, at most
# every THROTTLE_MS), the pan is held so the picture keeps covering the frame,
# and one gesture (a drag, a run of button presses) is one undo step. It is
# part of the clip's picture, so the final render has it too. ASCII only.

import os
import sqlite3

ZOOM_COLUMN = "zoom_percent"
PAN_X_COLUMN = "pan_x_percent"
PAN_Y_COLUMN = "pan_y_percent"
COLUMNS = (ZOOM_COLUMN, PAN_X_COLUMN, PAN_Y_COLUMN)

ZOOM_MIN = 10.0
ZOOM_MAX = 1000.0
PAN_MAX = 200.0            # percent of the frame
NEUTRAL = (100.0, 0.0, 0.0)


def clamp_view(zoom, pan_x, pan_y):
    # (zoom, pan_x, pan_y) as floats inside their ranges
    def f(v, lo, hi, default):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return default
        if v != v:
            return default
        return max(lo, min(hi, v))
    return (round(f(zoom, ZOOM_MIN, ZOOM_MAX, 100.0), 3),
            round(f(pan_x, -PAN_MAX, PAN_MAX, 0.0), 3),
            round(f(pan_y, -PAN_MAX, PAN_MAX, 0.0), 3))


def is_neutral(view):
    return view is None or tuple(view) == NEUTRAL


def _add_columns(conn):
    for col in COLUMNS:
        try:
            conn.execute("ALTER TABLE clips ADD COLUMN %s REAL" % col)
        except sqlite3.OperationalError:
            pass                    # already there
    try:
        conn.commit()
    except sqlite3.Error:
        pass


def load_clip_views(conn, sequence_id):
    # {clip id: (zoom, pan_x, pan_y)} of this sequence's clips that have a
    # view. Adds the columns to a project file made before they existed.
    sql = ("SELECT c.id, c.%s, c.%s, c.%s FROM clips c JOIN tracks t ON "
           "t.id = c.track_id WHERE t.sequence_id = ? AND (c.%s IS NOT NULL "
           "OR c.%s IS NOT NULL OR c.%s IS NOT NULL)" % (COLUMNS + COLUMNS))
    try:
        rows = conn.execute(sql, (sequence_id,)).fetchall()
    except sqlite3.OperationalError:
        _add_columns(conn)
        return {}
    out = {}
    for cid, z, px, py in rows:
        view = clamp_view(100.0 if z is None else z,
                          0.0 if px is None else px, 0.0 if py is None else py)
        if not is_neutral(view):
            out[int(cid)] = view
    return out


def store_views(cur, clip_ids, view):
    # Same view on every clip id; a neutral view clears the columns
    if is_neutral(view):
        vals = (None, None, None)
    else:
        vals = clamp_view(*view)
    for cid in clip_ids:
        cur.execute("UPDATE clips SET %s = ?, %s = ?, %s = ? WHERE id = ?"
                    % COLUMNS, vals + (int(cid),))


def copy_view(cur, src_id, dst_id):
    # A new clip made from another (slice) keeps its pan and zoom
    try:
        cur.execute(
            "UPDATE clips SET %s = (SELECT %s FROM clips WHERE id = ?), "
            "%s = (SELECT %s FROM clips WHERE id = ?), "
            "%s = (SELECT %s FROM clips WHERE id = ?) WHERE id = ?"
            % tuple(x for c in COLUMNS for x in (c, c)),
            (int(src_id), int(src_id), int(src_id), int(dst_id)))
    except sqlite3.OperationalError:
        pass


def layer_scale_and_pan(view, fit, seq_w, seq_h):
    # (base scale percent, pan dx px, pan dy px) of a layer: the base scale is
    # the fit scale (or 100) times the zoom; the pan is in sequence pixels.
    # sequence_player._layer_items adds keyframes on top of both.
    base = float(fit or 100.0)
    if view is None:
        return base, 0.0, 0.0
    return (base * float(view[0]) / 100.0,
            float(view[1]) * float(seq_w) / 100.0,
            float(view[2]) * float(seq_h) / 100.0)


def cover_limits(seq_w, seq_h, pic_w, pic_h, fit, zoom):
    # The largest |pan| (percent of the frame) per axis that still leaves the
    # picture covering the whole frame: (limit_x, limit_y), None for an axis
    # on which the picture is smaller than the frame (nothing to keep).
    try:
        seq_w, seq_h = float(seq_w), float(seq_h)
        w = float(pic_w) * float(fit or 100.0) / 100.0 * float(zoom) / 100.0
        h = float(pic_h) * float(fit or 100.0) / 100.0 * float(zoom) / 100.0
    except (TypeError, ValueError):
        return None, None
    if seq_w <= 0 or seq_h <= 0:
        return None, None
    lx = max(0.0, (w - seq_w) / 2.0 / seq_w * 100.0) if w >= seq_w - 0.5 else None
    ly = max(0.0, (h - seq_h) / 2.0 / seq_h * 100.0) if h >= seq_h - 0.5 else None
    return lx, ly


def clamp_pan_to_cover(pan_x, pan_y, limits):
    lx, ly = limits
    if lx is not None:
        pan_x = max(-lx, min(lx, pan_x))
    if ly is not None:
        pan_y = max(-ly, min(ly, pan_y))
    return pan_x, pan_y


def media_offline(tl, clips):
    # Names of the clips' source files that cannot be read right now (the
    # clip's proxy counts when it is in use). A drive that dropped off leaves
    # the preview with nothing to redraw from, and the preview would store
    # black pictures as finished; so nothing is changed while this is not empty.
    import os
    names = []
    try:
        from sequence_player import timeline_snapshot
        proxies = (getattr(tl, "_preview_snapshot", None) or timeline_snapshot(tl))[6]
    except Exception:
        proxies = {}
    conn = None
    try:
        conn = sqlite3.connect(tl._project_db())
        for c in clips:
            pr = proxies.get(c[0])
            if pr and os.path.isfile(pr[0]):
                continue
            row = conn.execute("SELECT original_path FROM footage WHERE id = ?",
                               (c[1],)).fetchone()
            path = row[0] if row else None
            if not path or not os.path.isfile(path):
                names.append(os.path.basename(path or "") or "?")
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()
    return sorted(set(names))


def offline_text(names):
    return ("Pan and zoom needs the clip's source file, which is not available: %s. "
            "Is its drive connected? Nothing was changed." % ", ".join(names))


_DIAG = {"last": "", "at": 0.0}


def diag(msg):
    # One line in <data folder>/panzoom.log (kept under ~200 KB): what pan and
    # zoom decided, so "it did nothing" can be explained afterwards. The same
    # message within 3 s is not repeated (scrolling would flood it).
    import time
    now = time.time()
    if msg == _DIAG["last"] and now - _DIAG["at"] < 3.0:
        return
    _DIAG["last"], _DIAG["at"] = msg, now
    try:
        import app_paths
        path = os.path.join(app_paths.data_dir(), "panzoom.log")
        if os.path.isfile(path) and os.path.getsize(path) > 200000:
            with open(path, "rb") as f:
                f.seek(-100000, 2)
                tail = f.read().split(b"\n", 1)[-1]
            with open(path, "wb") as f:
                f.write(tail)
        with open(path, "a") as f:
            f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


HINTS = {
    "playing": "Pan and zoom is off while playing. Pause first.",
    "no clip here": "Pan and zoom: put the playhead on a video or image clip.",
}


def refresh_preview(tl):
    # tl._clip_views changed in memory: the clips' preview frames are marked
    # stale and redone (the diff of the timeline snapshot), and the player
    # asks for the playhead frame again: it holds the old picture and swaps in
    # the new one when the worker has it (request_frame retries until then).
    tl._retarget_preview(force=True)
    try:
        tl._update_player()
    except Exception as e:
        print("Pan and zoom player update failed: %s" % e)


# ---------------------------------------------------------------- the dialog

def can_edit(tl, clip):
    # A footage clip on a video or image track (not keyframe, caption, text or
    # nested sequence clips)
    try:
        from keyframe import is_keyframe_clip_id
        from text_clip import is_text_clip_id
        from sequence_timeline_captions import is_caption_id
        if (is_keyframe_clip_id(clip[0]) or is_text_clip_id(clip[0])
                or is_caption_id(clip[0]) or clip[1] is None):
            return False
        if clip[0] in (getattr(tl, "_seq_refs", None) or {}):
            return False
        return tl._track_type(tl._clip_track_id(clip)) in ("video", "image")
    except Exception:
        return False


def clip_under_playhead(tl, frame):
    # The top video / image clip (enabled, on an enabled track) at frame: what
    # pan and zoom acts on when no clip of that kind is selected. The snapshot's
    # rows run from the top track down, as on the timeline.
    try:
        from sequence_player import timeline_snapshot
        rows = (getattr(tl, "_preview_snapshot", None) or timeline_snapshot(tl))[0]
    except Exception:
        return None
    for track_id, enabled, _solo, kind in rows:
        if not enabled or kind not in ("video", "image"):
            continue
        for c in tl.clips_by_track.get(track_id, []):
            if c[5] and int(c[2]) <= frame < int(c[2]) + int(c[3]) and can_edit(tl, c):
                return c
    return None


def target_clips(tl, clip):
    # The clips the dialog changes: the selected editable clips, plus the
    # right-clicked one
    out = [c for c in tl._selected_clips() if can_edit(tl, c)]
    if clip is not None and can_edit(tl, clip) and all(c[0] != clip[0] for c in out):
        out.append(clip)
    return out


def _picture_size(project_db, footage_id):
    import sqlite3 as _sq
    try:
        conn = _sq.connect(project_db)
        try:
            row = conn.execute("SELECT width, height FROM footage WHERE id = ?",
                               (footage_id,)).fetchone()
        finally:
            conn.close()
        return (float(row[0]), float(row[1])) if row and row[0] and row[1] else None
    except Exception:
        return None


def edit_pan_zoom(tl, clip=None):
    # Pan and Zoom... : a small dialog over the timeline. The picture in the
    # player changes while you move the controls (the clips' preview frames
    # are redone); OK keeps it as one undo step, Cancel puts it back.
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (
        QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout,
        QLabel, QMessageBox, QPushButton, QSlider, QVBoxLayout)
    project_db = tl._project_db()
    clips = target_clips(tl, clip)
    if not project_db or not clips:
        try:
            tl.status_bar.showMessage(
                "Select a video or image clip for Pan and Zoom", 5000)
        except Exception:
            pass
        return
    gone = media_offline(tl, clips)
    if gone:
        QMessageBox.information(tl, "Pan and Zoom", offline_text(gone))
        return
    if getattr(tl, "_clip_views", None) is None:
        tl._clip_views = {}
    views = tl._clip_views
    ids = [int(c[0]) for c in clips]
    saved = dict((i, views.get(i)) for i in ids)      # to put back on Cancel
    first = views.get(ids[0]) or NEUTRAL
    try:
        seq_w, seq_h = tl._sequence_size()
    except Exception:
        seq_w, seq_h = 1920, 1080
    fits = getattr(tl, "_clip_fits", None) or {}
    sizes = dict((int(c[0]), _picture_size(project_db, c[1])) for c in clips)

    dlg = QDialog(tl)
    dlg.setWindowTitle("Pan and Zoom")
    lay = QVBoxLayout(dlg)
    names = ("this clip" if len(clips) == 1 else "%d clips" % len(clips))
    info = QLabel("Zoom in and shift the picture of %s. The player shows the "
                  "change as you go." % names)
    info.setWordWrap(True)
    lay.addWidget(info)
    grid = QGridLayout()
    lay.addLayout(grid)

    rows = {}

    def add_row(r, label, lo, hi, slider_lo, slider_hi, value, suffix, tip):
        grid.addWidget(QLabel(label), r, 0)
        sl = QSlider(Qt.Horizontal)
        sl.setRange(int(slider_lo * 10), int(slider_hi * 10))
        sp = QDoubleSpinBox()
        sp.setDecimals(1)
        sp.setRange(lo, hi)
        sp.setSuffix(suffix)
        sp.setSingleStep(1.0)
        sp.setToolTip(tip)
        sl.setToolTip(tip)
        grid.addWidget(sl, r, 1)
        grid.addWidget(sp, r, 2)
        rows[label] = (sl, sp)
        sp.setValue(value)
        sl.setValue(int(round(value * 10)))
        return sl, sp

    z_sl, z_sp = add_row(0, "Zoom", ZOOM_MIN, ZOOM_MAX, 10, 400, first[0], " %",
                         "100 = as it sits in the frame; 200 = twice as big")
    x_sl, x_sp = add_row(1, "Pan X", -PAN_MAX, PAN_MAX, -100, 100, first[1], " %",
                         "Percent of the frame width. Positive moves the picture right")
    y_sl, y_sp = add_row(2, "Pan Y", -PAN_MAX, PAN_MAX, -100, 100, first[2], " %",
                         "Percent of the frame height. Positive moves the picture down")
    cover = QCheckBox("Keep the picture covering the frame")
    cover.setChecked(True)
    cover.setToolTip("Stops the pan where an edge of the picture would show")
    lay.addWidget(cover)
    note = QLabel("")
    note.setWordWrap(True)
    lay.addWidget(note)
    reset = QPushButton("Reset")
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.addButton(reset, QDialogButtonBox.ResetRole)
    lay.addWidget(buttons)

    def limits_for(cid, zoom):
        sz = sizes.get(cid)
        if not cover.isChecked() or sz is None:
            return None, None
        return cover_limits(seq_w, seq_h, sz[0], sz[1], fits.get(cid), zoom)

    def current_for(cid):
        # this clip's view from the controls, the pan held inside the frame
        zoom, px, py = z_sp.value(), x_sp.value(), y_sp.value()
        px, py = clamp_pan_to_cover(px, py, limits_for(cid, zoom))
        return clamp_view(zoom, px, py)

    timer = QTimer(dlg)
    timer.setSingleShot(True)
    timer.setInterval(120)

    def apply_live():
        for cid in ids:
            v = current_for(cid)
            if is_neutral(v):
                views.pop(cid, None)
            else:
                views[cid] = v
        try:
            refresh_preview(tl)
        except Exception as e:
            print("Pan and zoom preview failed: %s" % e)

    timer.timeout.connect(apply_live)

    def sync(sl, sp, from_slider):
        # slider and number box follow each other without echoing
        for w in (sl, sp):
            w.blockSignals(True)
        if from_slider:
            sp.setValue(sl.value() / 10.0)
        else:
            sl.setValue(int(round(sp.value() * 10)))
        for w in (sl, sp):
            w.blockSignals(False)

    def refresh_note():
        sz = sizes.get(ids[0])
        if cover.isChecked() and sz is not None:
            lx, ly = limits_for(ids[0], z_sp.value())
            bits = []
            if lx is not None:
                bits.append("X +-%.1f %%" % lx)
            if ly is not None:
                bits.append("Y +-%.1f %%" % ly)
            note.setText("Pan reach at this zoom: " + (", ".join(bits) if bits
                         else "the picture is smaller than the frame") + ".")
        else:
            note.setText("")

    def changed(sl, sp, from_slider):
        sync(sl, sp, from_slider)
        # a zoom change can shrink the allowed pan: pull the pan back in now
        px, py = clamp_pan_to_cover(x_sp.value(), y_sp.value(),
                                    limits_for(ids[0], z_sp.value()))
        for sl2, sp2, v in ((x_sl, x_sp, px), (y_sl, y_sp, py)):
            if abs(sp2.value() - v) > 1e-9:
                sp2.blockSignals(True)
                sp2.setValue(v)
                sp2.blockSignals(False)
                sync(sl2, sp2, False)
        refresh_note()
        timer.start()

    for sl, sp in ((z_sl, z_sp), (x_sl, x_sp), (y_sl, y_sp)):
        sl.valueChanged.connect(lambda _v, a=sl, b=sp: changed(a, b, True))
        sp.valueChanged.connect(lambda _v, a=sl, b=sp: changed(a, b, False))
    cover.toggled.connect(lambda _on: changed(z_sl, z_sp, False))

    def do_reset():
        for sl, sp, v in ((z_sl, z_sp, 100.0), (x_sl, x_sp, 0.0), (y_sl, y_sp, 0.0)):
            sp.blockSignals(True)
            sp.setValue(v)
            sp.blockSignals(False)
            sync(sl, sp, False)
        refresh_note()
        timer.start()

    reset.clicked.connect(do_reset)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    refresh_note()

    # the live preview needs the playhead over a clip it changes
    try:
        frame = int(tl.current_frame)
        if not any(int(c[2]) <= frame < int(c[2]) + int(c[3]) for c in clips):
            tl.set_current_frame(int(clips[0][2]) + int(clips[0][3]) // 2)
    except Exception:
        pass

    accepted = dlg.exec() == QDialog.Accepted
    timer.stop()
    if not accepted:
        for cid, v in saved.items():
            if v is None:
                views.pop(cid, None)
            else:
                views[cid] = v
        try:
            refresh_preview(tl)
        except Exception:
            pass
        return
    final = dict((cid, current_for(cid)) for cid in ids)
    if all(is_same(final[cid], saved[cid]) for cid in ids):
        return                          # nothing changed
    save_views(tl, final)


def save_views(tl, final, label="Pan and zoom"):
    # {clip id: view} written to the project as one undo step, then the
    # timeline reloads (which also redoes the preview). Returns True if saved.
    project_db = tl._project_db()
    from undo import push_undo
    push_undo(project_db, label)
    try:
        conn = sqlite3.connect(project_db)
        try:
            _add_columns(conn)
            cur = conn.cursor()
            for cid, view in final.items():
                store_views(cur, [cid], view)
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        try:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(tl, "Pan and Zoom", "Could not save: %s" % e)
        except Exception:
            print("Pan and zoom not saved: %s" % e)
        return False
    first = next(iter(final.values()))
    z, px, py = (first if first is not None else NEUTRAL)
    tl._after_clip_change("Pan and zoom: %.0f %%, %.1f / %.1f %%" % (z, px, py))
    return True


def is_same(a, b):
    a = NEUTRAL if a is None else tuple(a)
    b = NEUTRAL if b is None else tuple(b)
    return all(abs(x - y) < 1e-6 for x, y in zip(a, b))


# ------------------------------------------------- buttons and drag (mouse)

def view_controller(tl):
    # One ViewController per timeline
    ctl = getattr(tl, "_view_ctl", None)
    if ctl is None:
        ctl = tl._view_ctl = ViewController(tl)
    return ctl


class ViewController(object):
    # Changes the pan and zoom of the selected clips under the playhead from
    # the player's mouse and the transport buttons. A session starts at the
    # first change, remembers the views it began with, changes tl._clip_views
    # in memory (the preview follows through tl._retarget_preview, at most
    # every THROTTLE_MS) and ends with commit(): one undo step and the db.
    # Zoom steps scale the pan with the zoom, so the middle of what you look
    # at stays in the middle. The pan is held inside the picture's reach (no
    # edge showing) wherever the picture is bigger than the frame.
    ZOOM_STEP = 1.1
    THROTTLE_MS = 70
    COMMIT_MS = 300        # after the last button press

    def __init__(self, tl):
        from PySide6.QtCore import QTimer
        self.tl = tl
        self._before = None         # {clip id: view or None} at session start
        self._ids = []
        self._clips = {}
        self._sizes = {}
        # on_live: set during a drag by player_pan.LiveCompose, which draws the
        # picture itself; the preview is then left to it (no flush per move)
        self.on_live = None
        self.on_end = None          # runs once just before commit() (player_pan)
        self._flush_timer = QTimer()
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(self.THROTTLE_MS)
        self._flush_timer.timeout.connect(self._flush)
        self._commit_timer = QTimer()
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(self.COMMIT_MS)
        self._commit_timer.timeout.connect(self.commit)

    # ---- who is changed
    def _find(self):
        # (clips, picked): the selected video / image clips that cover the
        # playhead; with none of those, the top clip under the playhead
        # (picked=True: begin() then selects it, so what is being edited shows).
        # Nothing while playing.
        tl = self.tl
        try:
            from player_text_edit import is_playing
            if tl.sequence_id is None or is_playing(tl):
                return [], False
            frame = int(tl.current_frame)
            sel = [c for c in target_clips(tl, None)
                   if int(c[2]) <= frame < int(c[2]) + int(c[3])]
            if sel:
                return sel, False
            under = clip_under_playhead(tl, frame)
            return ([under], True) if under is not None else ([], False)
        except Exception:
            return [], False

    def targets(self):
        return self._find()[0]

    def why_none(self):
        # Why targets() is empty: a key of HINTS
        try:
            from player_text_edit import is_playing
            if is_playing(self.tl):
                return "playing"
        except Exception:
            pass
        return "no clip here"

    def explain(self):
        # A gesture that cannot act: say why (status bar) and note it
        why = self.why_none()
        diag("nothing to change: %s (frame %s)" % (why, getattr(self.tl, "current_frame", "?")))
        try:
            self.tl.status_bar.showMessage(HINTS[why], 8000)
        except Exception:
            pass

    def current_view(self):
        # The first target's (zoom, pan_x, pan_y), or None without target
        ts = self.targets()
        if not ts:
            return None
        return (getattr(self.tl, "_clip_views", None) or {}).get(int(ts[0][0])) or NEUTRAL

    # ---- a session
    def active(self):
        return self._before is not None

    def begin(self):
        # Start a session on the current targets (False when there are none)
        if self._before is not None:
            return True
        ts, picked = self._find()
        if not ts:
            return False
        gone = media_offline(self.tl, ts)
        if gone:
            diag("refused, source offline: %s" % ", ".join(gone))
            try:
                self.tl.status_bar.showMessage(offline_text(gone), 15000)
            except Exception:
                pass
            return False
        if getattr(self.tl, "_clip_views", None) is None:
            self.tl._clip_views = {}
        self._ids = [int(c[0]) for c in ts]
        self._clips = dict((int(c[0]), c) for c in ts)
        self._before = dict((i, self.tl._clip_views.get(i)) for i in self._ids)
        diag("start on clip(s) %s at frame %s%s" % (
            self._ids, getattr(self.tl, "current_frame", "?"),
            " (nothing was selected: the clip under the playhead)" if picked else ""))
        if picked:
            try:
                self.tl._select_clip(ts[0], "normal")
            except Exception as e:
                diag("could not select the clip: %s" % e)
        return True

    def _limits(self, cid, zoom):
        clip = self._clips[cid]
        if clip[1] not in self._sizes:
            self._sizes[clip[1]] = _picture_size(self.tl._project_db(), clip[1])
        sz = self._sizes[clip[1]]
        if sz is None:
            return None, None
        try:
            seq_w, seq_h = self.tl._sequence_size()
        except Exception:
            return None, None
        fit = (getattr(self.tl, "_clip_fits", None) or {}).get(cid)
        return cover_limits(seq_w, seq_h, sz[0], sz[1], fit, zoom)

    def _put(self, cid, zoom, px, py):
        zoom, px, py = clamp_view(zoom, px, py)
        px, py = clamp_pan_to_cover(px, py, self._limits(cid, zoom))
        view = clamp_view(zoom, px, py)
        if is_neutral(view):
            self.tl._clip_views.pop(cid, None)
        else:
            self.tl._clip_views[cid] = view

    def _changed(self, commit_later):
        if self.on_live is not None:
            self.on_live()
        elif not self._flush_timer.isActive():
            self._flush_timer.start()
        if commit_later:
            self._commit_timer.start()

    def _flush(self):
        try:
            refresh_preview(self.tl)
        except Exception as e:
            print("Pan and zoom preview failed: %s" % e)

    # ---- the changes
    def zoom_by(self, factor, anchor=None):
        # anchor: (x, y) in percent of the frame from its middle (the mouse
        # pointer): the point of the picture under it stays under it. Without
        # one the middle of the frame stays put (the - / + buttons).
        if not self.begin():
            if anchor is None and not self.targets():
                self.explain()          # a button press: say why nothing happened
            return
        qx, qy = anchor if anchor is not None else (0.0, 0.0)
        for cid in self._ids:
            z, px, py = self.tl._clip_views.get(cid) or NEUTRAL
            z2 = max(ZOOM_MIN, min(ZOOM_MAX, round(z * factor, 3)))
            k = z2 / z
            self._put(cid, z2, px * k + qx * (1.0 - k), py * k + qy * (1.0 - k))
        self._changed(True)

    def reset(self):
        if not self.begin():
            if not self.targets():
                self.explain()
            return
        for cid in self._ids:
            self._put(cid, 100.0, 0.0, 0.0)
        self._changed(True)

    def pan_to(self, dx_percent, dy_percent):
        # Pan = what it was when the session began + this move (percent of
        # the frame), so dragging past the edge and back is smooth
        if not self.begin():
            return
        for cid in self._ids:
            z, px, py = self._before.get(cid) or NEUTRAL
            self._put(cid, z, px + dx_percent, py + dy_percent)
        self._changed(False)

    # ---- the end of a session
    def commit(self):
        # Keep it: one undo step and the project file; nothing if unchanged
        self._commit_timer.stop()
        hook, self.on_end = self.on_end, None
        if hook is not None:
            hook()
        if self._before is None:
            return
        self._flush_timer.stop()
        before, ids = self._before, self._ids
        self._before, self._ids, self._clips = None, [], {}
        final = dict((i, self.tl._clip_views.get(i)) for i in ids)
        if all(is_same(final[i], before[i]) for i in ids):
            diag("nothing changed")
            return
        diag("saving %s" % dict((i, final[i]) for i in ids))
        save_views(self.tl, final)

    def abort(self):
        # Put the views back as they were
        self._commit_timer.stop()
        self._flush_timer.stop()
        if self._before is None:
            return
        moved = False
        for cid, v in self._before.items():
            if not is_same(self.tl._clip_views.get(cid), v):
                moved = True
            if v is None:
                self.tl._clip_views.pop(cid, None)
            else:
                self.tl._clip_views[cid] = v
        self._before, self._ids, self._clips = None, [], {}
        if moved:
            self._flush()
