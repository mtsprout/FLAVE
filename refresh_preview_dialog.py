# refresh_preview_dialog.py
# "Refreshing Preview" window for F5 / Refresh Preview on the
# Sequence Timeline. Two rows: the preview frames (percent from the preview
# worker's progress, done when its explicit refresh pass finishes) and the
# audio mix (busy bar while the mix job runs; the mix reports no percent).
# Polls on the GUI thread; closes itself when both are done.
# Application-modal and always on top (above every FLAVE window
# the Sequence Player included), so nothing else takes input while it is
# open; the work runs on its own threads and the event loop keeps running
# (no exec). Cancel, Esc and the title bar X all cancel the refresh: a
# pending Play start is dropped, the explicit refresh pass stops (frames
# already built stay clean, the rest stay dirty) and a running audio mix is
# cancelled. ASCII only.
# A refresh pass the worker aborted for lack of GPU memory
# (sequence_preview_worker.take_refresh_abort) closes this window, stops
# a pending Play start and shows the message (show_refresh_abort).

import time
from collections import deque

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QDialog, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QVBoxLayout)

INF = float("inf")


class EtaEstimator(object):
    # Seconds remaining for the preview frames, from the moments the worker's
    # "frames done" count changed. The worker commits about a second of video
    # at a time, so the count moves in steps; the rate is (frames gained) /
    # (seconds between two such moments) over the last WINDOW seconds, which
    # does not depend on where a poll happens to fall inside a step. The
    # shown value counts down by itself between updates and is nudged toward
    # each new estimate, so it ticks down smoothly. If a step is overdue the
    # wait counts against the rate (the estimate grows); no step at all for
    # a whole window is "waiting". No Qt; the time is passed in.
    WINDOW = 90.0       # seconds of recent history the rate comes from
    WARMUP = 10.0       # seconds between first and last step before a number
    NUDGE = 0.15        # share of a new estimate taken in per update
    RECALC = 1.0        # seconds between estimates when nothing changed

    def __init__(self):
        self.reset()

    def reset(self):
        self._steps = deque()       # (time, done) when the count changed
        self._last_done = None
        self._eta = None            # seconds left, as of self._eta_t
        self._eta_t = 0.0
        self._calc_t = -1e9
        self._stalled = False

    def _shown(self, t):
        if self._stalled:
            return INF
        if self._eta is None:
            return None
        return max(0.0, self._eta - (t - self._eta_t))

    def update(self, t, done, total):
        # Seconds remaining; None while it cannot tell yet; INF when no
        # step came for a whole window
        st = self._steps
        if self._last_done is None or done < self._last_done:
            self.reset()            # first call, or the count went back
            self._last_done = done
            return None
        step = done > self._last_done
        if step:
            self._last_done = done
            st.append((t, done))
            while len(st) > 2 and st[1][0] <= t - self.WINDOW:
                st.popleft()
        elif t - self._calc_t < self.RECALC:
            return self._shown(t)
        self._calc_t = t
        if len(st) < 2:
            return self._shown(t)
        (t0, d0), (t1, d1) = st[0], st[-1]
        if t1 - t0 < self.WARMUP:
            return self._shown(t)
        idle = t - t1
        mean = (t1 - t0) / (len(st) - 1)
        overdue = idle > 2.0 * mean + 5.0
        if overdue and idle >= self.WINDOW:
            self._stalled = True
            return INF
        self._stalled = False
        # the wait so far counts against the rate when a step is overdue
        rate = (d1 - d0) / ((t - t0) if overdue else (t1 - t0))
        new = max(0, total - d1) / rate - (0.0 if overdue else idle)
        new = max(0.0, new)
        cur = self._shown(t)
        self._eta = new if cur is None else cur + self.NUDGE * (new - cur)
        self._eta_t = t
        return self._eta


def format_remaining(sec):
    # "Time remaining: m:ss" (h:mm:ss from an hour up); ASCII
    if sec is None:
        return "Time remaining: calculating..."
    if sec == INF:
        return "Time remaining: waiting for progress..."
    n = int(round(sec))
    h, rest = divmod(n, 3600)
    m, s = divmod(rest, 60)
    if h:
        return "Time remaining: %d:%02d:%02d" % (h, m, s)
    return "Time remaining: %d:%02d" % (m, s)


def show_refresh_abort(timeline, text):
    # GUI thread: the refresh pass was aborted for lack of GPU
    # memory. Drop a pending Play start (it would wait for frames that
    # will not come), put the text on the status bar and show it in a
    # non-modal message box over the timeline.
    try:
        timeline._stop_play()
    except Exception as e:
        print(f"Refresh abort (play) failed: {e}")
    try:
        timeline.status_bar.showMessage(text, 15000)
    except Exception:
        pass
    try:
        box = QMessageBox(QMessageBox.Warning, "Preview", text,
                          QMessageBox.Ok, timeline)
        box.setWindowModality(Qt.NonModal)
        box.setAttribute(Qt.WA_DeleteOnClose, True)
        box.show()
        timeline._vram_abort_box = box
    except Exception as e:
        print(f"Refresh abort message failed: {e}")


class RefreshPreviewDialog(QDialog):
    def __init__(self, timeline):
        super().__init__(timeline)
        self._timeline = timeline
        self._video_pct = 0
        self.setWindowTitle("Refreshing Preview")
        # Blocking and on top; flags set before the first show
        self.setWindowModality(Qt.ApplicationModal)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self._finished = False      # True when it closes itself (work done)
        self.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        self._video_label = QLabel("Preview frames")
        self._video_bar = QProgressBar()
        self._video_bar.setRange(0, 100)
        # Time remaining for the preview frames (the audio mix reports no
        # progress, so it has none)
        self._eta_label = QLabel(" ")
        self._eta = EtaEstimator()
        self._frames = None         # (frames done, total) from the worker
        self._audio_label = QLabel("Audio")
        self._audio_bar = QProgressBar()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        for w in (self._video_label, self._video_bar, self._eta_label,
                  self._audio_label, self._audio_bar, cancel_btn):
            lay.addWidget(w)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._poll)

    def start(self):
        # (Re)start for a new refresh request
        self._video_pct = 0
        self._finished = False
        self._eta.reset()
        self._frames = None
        self._poll()
        if self._finished:
            return          # nothing to wait for: closed itself already
        self._timer.start()
        self.show()
        # Above a maximized / full-screen Sequence Player too
        self.raise_()
        self.activateWindow()

    def reject(self):
        # Cancel, Esc and the title bar X (QDialog's closeEvent calls this)
        # all end here; it also hides the window when the work is done
        self._timer.stop()
        if not self._finished:
            self._cancel_refresh()
        super().reject()

    def _cancel_refresh(self):
        # User cancel: stop what this window waits for
        tl = self._timeline
        try:
            tl._stop_play()
        except Exception as e:
            print(f"Refresh cancel (play) failed: {e}")
        try:
            from sequence_preview_worker import set_refresh_all
            set_refresh_all(False)
        except Exception as e:
            print(f"Refresh cancel (frames) failed: {e}")
        try:
            from sequence_preview_audio import cancel_mix
            cancel_mix(tl._project_db(), tl.sequence_id)
        except Exception as e:
            print(f"Refresh cancel (audio) failed: {e}")
        try:
            tl.status_bar.showMessage("Refresh preview cancelled", 3000)
        except Exception:
            pass

    def _video_state(self):
        # (done, percent) for the explicit refresh pass
        try:
            import sequence_preview_worker as spw
        except Exception:
            return True, 100
        if not spw._refresh_all[0]:
            return True, 100
        w = spw._worker
        prog = getattr(w, "progress", None)
        if prog is not None and prog[1] == self._timeline.sequence_id and prog[3] > 0:
            _p, _s, clean0, total = prog
            done = min(total, clean0 + w._done)
            pct = int((done * 100) // total)
            self._video_pct = max(0, min(99, pct))
            self._frames = (done, total)
        return False, self._video_pct

    def _poll(self):
        # GUI heartbeat for the refresh pass (it naps briefly
        # when this poll has not run for a while, so the window updates)
        try:
            import sequence_preview_worker as spw
            spw._gui_beat[0] = time.perf_counter()
        except Exception:
            pass
        # Refresh aborted for lack of GPU memory: close, then
        # the message (not under this application-modal window)
        try:
            from sequence_preview_worker import take_refresh_abort
            text = take_refresh_abort(self._timeline.sequence_id)
        except Exception:
            text = None
        if text:
            self._finished = True
            self._timer.stop()
            self.close()
            show_refresh_abort(self._timeline, text)
            return
        v_done, v_pct = self._video_state()
        self._video_bar.setValue(v_pct)
        self._video_label.setText("Preview frames: done" if v_done
                                  else "Preview frames: generating")
        if v_done:
            self._eta_label.setText(" ")
        elif self._frames is None:
            self._eta_label.setText(format_remaining(None))
        else:
            done, total = self._frames
            self._eta_label.setText(format_remaining(
                self._eta.update(time.perf_counter(), done, total)))
        job = getattr(self._timeline, "_audio_mix_job", None)
        a_done = job is None or job.done
        if a_done:
            self._audio_bar.setRange(0, 100)
            self._audio_bar.setValue(100)
            self._audio_label.setText("Audio: done")
        else:
            self._audio_bar.setRange(0, 0)       # busy indicator
            self._audio_label.setText("Audio: mixing")
        if v_done and a_done:
            self._finished = True
            self.close()
