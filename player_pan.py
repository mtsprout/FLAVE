# player_pan.py
# Grab and drag the picture in the Sequence Player to pan the selected clip
# (sequence_player.py forwards its mouse events here, after the text clip
# editing of player_text_edit.py has had its turn).
#
# Target: the selected video / image clips that cover the playhead, while
# the player is paused (clip_view.ViewController.targets). The cursor is an
# open hand over the picture when there is a target, a closed hand while
# dragging. The picture follows the mouse: a move of 1% of the picture's
# width is a pan of 1% of the frame (clips.pan_x_percent), live (the preview
# frames of the clip are redone as you drag), and the pan stops where an
# edge of the picture would show. Release = one undo step ("Pan and zoom").
# A press that does not move more than DRAG_START_PX is a plain click and
# changes nothing. Zoom is the - / + buttons in the transport bar.
#
# While the mouse is held the picture is composed right here (LiveCompose):
# the same compositor as the preview and the render, on a composer of its own
# whose decoder is warmed when the drag starts, so a frame costs a few ms
# (the preview worker needs about 200 ms per edit, which is too slow to feel
# like grabbing). The preview worker is left alone until the release; then
# the usual refresh redoes the clip's frames and the stored picture takes
# over. Only the docked CPU player has it; any other player falls back to the
# preview worker's pace. ASCII only.

import math
import threading

from PySide6.QtCore import Qt, QTimer


def displayed_rect(player):
    # (left, top, width, height) of the picture as drawn, in the player's
    # logical px. The docked CPU player draws it inside a small margin
    # (sequence_player_cpu.paint_picture); same math.
    from player_text_edit import picture_rect
    win_w, win_h = float(player.width()), float(player.height())
    seq_w, seq_h = player.seq_w, player.seq_h
    pct = getattr(player, "_playback_pct", 100)
    margin = 0.0
    if hasattr(player, "paint_picture"):
        try:
            from sequence_player_cpu import PICTURE_MARGIN
            margin = float(PICTURE_MARGIN)
        except Exception:
            margin = 0.0
    if margin and (win_w - 2 * margin < 16.0 or win_h - 2 * margin < 16.0):
        margin = 0.0
    left, top, w, h = picture_rect(win_w - 2 * margin, win_h - 2 * margin,
                                   seq_w, seq_h, pct)
    return (left + margin, top + margin, w, h)


class LiveCompose(object):
    TICK_MS = 16            # at most ~60 pictures a second, only when changed
    KEEP_MS = 6000          # the warm decoder is kept this long after a drag

    def __init__(self, player):
        self.player = player
        self.comp = None
        self.ready = False          # decoder warm for self._frame
        self.failed = False
        self.pending = False        # the views changed since the last picture
        self._frame = None
        self._tick = QTimer()
        self._tick.setInterval(self.TICK_MS)
        self._tick.timeout.connect(self.tick)
        self._idle = QTimer()
        self._idle.setSingleShot(True)
        self._idle.setInterval(self.KEEP_MS)
        self._idle.timeout.connect(self.close)

    def begin(self):
        # A drag starts: make sure a composer has the playhead frame decoded
        self._idle.stop()
        tl = self.player.timeline
        try:
            frame = int(tl.current_frame)
            if self.comp is None or self.comp.closed:
                from cpu_compositor import new_cpu_composer
                self.comp = new_cpu_composer(tl._project_db(), tl.sequence_id)
                self.ready = False
            if self._frame != frame:
                self.ready = False
            self.failed = False
            if not self.ready:
                from sequence_player import timeline_snapshot
                snap = timeline_snapshot(tl)
                threading.Thread(target=self._warm, args=(self.comp, frame, snap),
                                 daemon=True).start()
        except Exception as e:
            print("Live pan could not start: %s" % e)
            self.failed = True
            return False
        self.pending = True
        self._tick.start()
        return True

    def _warm(self, comp, frame, snap):
        # Background: the first composite decodes the source frame (the only
        # slow part); later ones reuse it
        try:
            with comp.lock:
                comp.frames_rgb([frame], snap)
            if comp is self.comp:
                self._frame = frame
                self.ready = True
        except Exception as e:
            print("Live pan warm-up failed: %s" % e)
            self.failed = True

    def mark(self):
        self.pending = True

    def tick(self):
        if not self.pending or not self.ready or self.failed:
            return
        comp, tl, pl = self.comp, self.player.timeline, self.player
        if comp is None or comp.closed or pl.closed:
            return
        frame = int(tl.current_frame)
        if frame != self._frame:
            self.ready = False              # the playhead moved: not warm
            return
        if not comp.lock.acquire(False):    # still decoding: try again
            return
        try:
            from sequence_player import timeline_snapshot
            raw = comp.frames_rgb([frame], timeline_snapshot(tl))[0]
            import numpy as np
            from PySide6.QtGui import QImage
            a = np.frombuffer(raw, np.uint8).reshape(comp.out_h, comp.out_w, 3)
            img = QImage(a.data, comp.out_w, comp.out_h, comp.out_w * 3,
                         QImage.Format_RGB888).copy()
        except Exception as e:
            print("Live pan picture failed: %s" % e)
            self.failed = True
            return
        finally:
            comp.lock.release()
        self.pending = False
        pl._img = img
        try:
            pl._present(getattr(pl, "_dark", True), True)
        except Exception as e:
            print("Live pan draw failed: %s" % e)

    def end(self):
        # The release: the last state is drawn, then the timer rests
        self.tick()
        self._tick.stop()
        self._idle.start()

    def close(self):
        self._tick.stop()
        comp, self.comp = self.comp, None
        self.ready = False
        if comp is not None:
            try:
                comp.close()
            except Exception:
                pass


class PlayerPan(object):
    # One per SequencePlayer (made on first mouse event)
    DRAG_START_PX = 3

    def __init__(self, player):
        self.player = player
        self._press = None          # (x, y) of the press while it is held
        self._dragging = False
        self._hand = False          # we set the open-hand cursor
        self._live = None           # LiveCompose, made on the first drag
        self._live_on = False

    def _ctl(self):
        from clip_view import view_controller
        return view_controller(self.player.timeline)

    def _inside(self, pos):
        left, top, w, h = displayed_rect(self.player)
        return left <= pos.x() <= left + w and top <= pos.y() <= top + h

    def _set_cursor(self, shape):
        try:
            if shape is None:
                self.player.unsetCursor()
            else:
                self.player.setCursor(shape)
        except Exception:
            pass

    # ---- the player's mouse events; True = handled here
    def press(self, pos):
        p = self.player
        if p.closed or not self._inside(pos):
            return False
        ctl = self._ctl()
        if not ctl.targets():
            from clip_view import diag
            diag("drag ignored: %s" % ctl.why_none())
            return False
        if ctl.active():
            ctl.commit()            # a scroll or button gesture still waiting to be saved
        if not ctl.begin():
            return False
        self._press = (pos.x(), pos.y())
        self._dragging = False
        return True

    def move(self, pos):
        if self._press is None:
            # hover: an open hand over the picture when a clip can be panned
            want = (not self.player.closed and self._inside(pos)
                    and bool(self._ctl().targets()))
            if want != self._hand:
                self._hand = want
                self._set_cursor(Qt.OpenHandCursor if want else None)
            return False
        dx, dy = pos.x() - self._press[0], pos.y() - self._press[1]
        if not self._dragging:
            if math.hypot(dx, dy) < self.DRAG_START_PX:
                return True
            self._dragging = True
            self._set_cursor(Qt.ClosedHandCursor)
            self._start_live()
        _left, _top, w, h = displayed_rect(self.player)
        self._ctl().pan_to(dx / max(1.0, w) * 100.0, dy / max(1.0, h) * 100.0)
        return True

    def release(self, pos):
        if self._press is None:
            return False
        dragging = self._dragging
        self._press, self._dragging = None, False
        self._hand = self._inside(pos) and bool(self._ctl().targets())
        self._set_cursor(Qt.OpenHandCursor if self._hand else None)
        self._stop_live()
        if dragging:
            self._ctl().commit()
        else:
            self._ctl().abort()         # a click: nothing was changed
        return True

    def _start_live(self):
        # Draw the picture here while the mouse is held (docked CPU player)
        p = self.player
        if not hasattr(p, "paint_picture"):
            return
        if self._live is None:
            self._live = LiveCompose(p)
        if self._live.begin():
            self._live_on = True
            p._live_hold = True
            self._ctl().on_live = self._live.mark

    def _stop_live(self):
        if not self._live_on:
            return
        self._live_on = False
        self._ctl().on_live = None
        try:
            self._live.end()
        finally:
            self.player._live_hold = False

    WHEEL_STEP = 1.1        # zoom per wheel notch (120 units); smooth on a trackpad
    WHEEL_MAX = 1.5         # most a single event may zoom by

    def wheel(self, event):
        # Scroll wheel, or two fingers on a trackpad / Magic Mouse: zoom the
        # selected clip's picture toward the pointer (up = in). The macOS
        # coasting after the fingers lift is ignored, so it does not run on.
        p = self.player
        if p.closed or self._press is not None:
            return False
        pos = event.position()
        if not self._inside(pos):
            return False
        try:
            if event.phase() == Qt.ScrollMomentum:
                return True
        except Exception:
            pass
        delta = event.angleDelta().y()
        if not delta:
            return False
        ctl = self._ctl()
        if not ctl.targets():
            from clip_view import diag
            diag("scroll ignored: %s" % ctl.why_none())
            return False
        factor = self.WHEEL_STEP ** (delta / 120.0)
        factor = max(1.0 / self.WHEEL_MAX, min(self.WHEEL_MAX, factor))
        left, top, w, h = displayed_rect(p)
        anchor = ((pos.x() - left) / max(1.0, w) * 100.0 - 50.0,
                  (pos.y() - top) / max(1.0, h) * 100.0 - 50.0)
        if not ctl.active():
            if not ctl.begin():
                return False
            self._start_live()              # draw the picture here, as in a drag
            ctl.on_end = self._stop_live    # and let go just before the save
        ctl.zoom_by(factor, anchor)
        return True

    def leave(self):
        if self._press is None and self._hand:
            self._hand = False
            self._set_cursor(None)
