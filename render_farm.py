# render_farm.py
# Split render: one render cut into segments that several workers render at
# once (processes on this Mac, and on other Macs over ssh), then joined.
#
# Why: the compositor is one thread per render, so a render uses a fraction of
# a many-core Mac; and a second, idle machine can take part of the work without
# slowing the Mac the editing is done on.
#
# The process (RenderFarm._render)
#   1. the app saves a render package (timeline snapshot + settings) and starts
#      mixing the audio
#   2. every remote machine is checked (ssh works, same code, media present;
#      missing media is copied once, the project database is copied), then
#      workers (render_worker.py) start there and here
#   3. the range is cut into segments; each worker takes the next free one,
#      renders video only, and a remote segment is copied back
#   4. when all segments exist their stream settings are compared, then they are
#      joined without re-encoding, together with the audio and captions
# A worker or machine that fails hands its segment back to the others; if
# every remote machine fails the render finishes on this Mac. Cancel stops
# every process. Nothing here needs Qt. ASCII only.

import hashlib
import json
import math
import os
import queue
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import app_paths

SETTING_WORKERS = "farm_local_workers"
SETTING_LOW_PRIORITY = "farm_low_priority"
SETTING_REMOTES = "farm_remotes"
SETTING_WHERE = "farm_render_where"

MIN_SEGMENT_SECONDS = 4
MAX_SEGMENT_SECONDS = 12
SEGMENTS_PER_WORKER = 3
READY_TIMEOUT = 90.0            # a worker starting up (Python, Qt, project)
STALL_TIMEOUT = 60.0            # no word from a worker rendering a piece
MAX_ATTEMPTS = 3                # a segment is tried this often, then the render fails
REMOTE_ROOT = ".flave-farm"     # under the remote home
LOW_PRIORITY_NICE = "10"
SSH_STAGGER = 0.4               # seconds between ssh logins to one machine
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
            "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]
REMOTE_PATH = "export PATH=/opt/homebrew/bin:/usr/local/bin:$PATH; "


class FarmError(Exception):
    pass


# media copies to remote machines that outlive the render that started them
_BG_COPIES = {}
_BG_LOCK = threading.Lock()


# ---------------------------------------------------------------- settings

def _get(key, default=None):
    from global_settings import _get_global_setting
    return _get_global_setting(key, default)


def _set(key, value):
    from global_settings import _set_global_setting
    _set_global_setting(key, value)


def default_local_workers():
    # three workers about doubled a 12-core Mac's 4K render; more gained little
    return max(1, min(3, (os.cpu_count() or 4) // 4))


def local_workers():
    try:
        n = int(_get(SETTING_WORKERS, "") or default_local_workers())
    except (TypeError, ValueError):
        n = default_local_workers()
    return max(1, min(16, n))


def low_priority():
    # workers yield to whatever else the machine is doing
    return (_get(SETTING_LOW_PRIORITY, "1") or "1") != "0"


def load_remotes():
    # [{name, host, user, app_dir, workers, enabled}] from the settings
    try:
        rows = json.loads(_get(SETTING_REMOTES, "[]") or "[]")
    except ValueError:
        rows = []
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or not str(r.get("host", "")).strip():
            continue
        host = str(r["host"]).strip()
        try:
            workers = max(1, min(16, int(r.get("workers", 2))))
        except (TypeError, ValueError):
            workers = 2
        out.append({"name": str(r.get("name") or host).strip() or host, "host": host,
                    "user": str(r.get("user", "")).strip(),
                    "app_dir": str(r.get("app_dir") or "~/projects/FLAVE").strip(),
                    "workers": workers, "enabled": bool(r.get("enabled", True))})
    return out


def save_remotes(remotes):
    _set(SETTING_REMOTES, json.dumps(list(remotes)))


# ---------------------------------------------------------------- code check

def compat_token():
    # Same value on two machines = same code. From source: the version and a
    # hash of the .py files; a packaged app has no sources, so its version only.
    from version import VERSION
    if app_paths.bundled():
        return VERSION + ":app"
    h = hashlib.sha1()
    for name in sorted(os.listdir(app_paths.APP_DIR)):
        if name.endswith(".py"):
            h.update(name.encode())
            with open(os.path.join(app_paths.APP_DIR, name), "rb") as f:
                h.update(f.read())
    return VERSION + ":" + h.hexdigest()[:12]


def tokens_match(a, b):
    if a.endswith(":app") or b.endswith(":app"):
        return a.split(":")[0] == b.split(":")[0]
    return a == b


# ---------------------------------------------------------------- streams

def is_hevc(encoder):
    e = str(encoder or "")
    return "hevc" in e or "265" in e


def param_sets_hash(path, hevc, ffmpeg="ffmpeg"):
    # A hash of the stream's parameter sets (H.264 SPS / PPS, HEVC VPS / SPS /
    # PPS). Pieces joined without re-encoding must agree on them: two Macs'
    # hardware HEVC encoders write different ones, and the joined file then
    # plays wrong from the second piece on.
    bsf, fmt = ("hevc_mp4toannexb", "hevc") if hevc else ("h264_mp4toannexb", "h264")
    out = subprocess.run(
        [ffmpeg, "-v", "error", "-i", path, "-c:v", "copy", "-bsf:v", bsf,
         "-frames:v", "1", "-f", fmt, "-"], stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL).stdout
    keep = []
    for nal in re.split(b"\x00\x00\x01", out)[1:]:
        if not nal:
            continue
        t = ((nal[0] >> 1) & 0x3f) if hevc else (nal[0] & 0x1f)
        if t in ((32, 33, 34) if hevc else (7, 8)):
            keep.append(nal.rstrip(b"\x00"))
    return hashlib.md5(b"|".join(keep)).hexdigest()[:12] if keep else "none"


def make_probe(params, out_path):
    # Encode a short clip (the same moving pattern on every machine) with the
    # job's encoder settings; returns the hash of its parameter sets
    import numpy as np
    import render_manager as rm
    w, h = int(params["width"]), int(params["height"])
    ffmpeg = params.get("ffmpeg", "ffmpeg")
    cmd = rm.build_ffmpeg_cmd(out_path, w, h, params["fps"], params["encoder"],
                              params["gop"], params["target_mbps"],
                              params["burst_mbps"], False, None, True,
                              None, None, ffmpeg)
    ramp = ((np.arange(h, dtype=np.uint16)[:, None] * 3 + np.arange(w, dtype=np.uint16)[None, :] * 5)
            % 256).astype(np.uint8)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for i in range(10):
            frame = np.empty((h, w, 3), np.uint8)
            frame[..., 0] = np.roll(ramp, i * 13, axis=1)
            frame[..., 1] = 255 - frame[..., 0]
            frame[..., 2] = ramp
            frame[h // 4:h // 2, (i * w // 12):(i * w // 12) + w // 8] = 235
            p.stdin.write(frame.tobytes())
        p.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    err = p.stderr.read().decode("utf-8", "replace")
    if p.wait() != 0 or not os.path.isfile(out_path):
        raise FarmError("the encoder did not start: %s" % err.strip()[-200:])
    return param_sets_hash(out_path, is_hevc(params["encoder"]), ffmpeg)


def _frame_md5s(path, ffmpeg):
    out = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-f", "framemd5", "-pix_fmt",
                          "yuv420p", "-"], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL).stdout.decode()
    return [l.split(",")[-1].strip() for l in out.splitlines() if l and not l.startswith("#")]


def streams_compatible(a, b, ffmpeg="ffmpeg"):
    # True if clips a and b, joined without re-encoding (either way round),
    # decode to exactly the frames they decode to on their own. Two Macs'
    # H.264 hardware encoders pass; their HEVC ones do not.
    want_ab = _frame_md5s(a, ffmpeg) + _frame_md5s(b, ffmpeg)
    want_ba = _frame_md5s(b, ffmpeg) + _frame_md5s(a, ffmpeg)
    if not want_ab or len(want_ab) != len(want_ba):
        return False
    with tempfile.TemporaryDirectory() as d:
        for first, second, want in ((a, b, want_ab), (b, a, want_ba)):
            lst = os.path.join(d, "l.txt")
            with open(lst, "w", encoding="utf-8") as f:
                f.write("file '%s'\nfile '%s'\n" % (first, second))
            joined = os.path.join(d, "j.mp4")
            r = subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i",
                                lst, "-c", "copy", joined], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            if r.returncode != 0 or _frame_md5s(joined, ffmpeg) != want:
                return False
    return True


def count_packets(path, ffmpeg="ffmpeg"):
    probe = os.path.join(os.path.dirname(ffmpeg), "ffprobe") if os.path.dirname(ffmpeg) else "ffprobe"
    out = subprocess.run(
        [probe, "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode().strip()
    try:
        return int(out.split(",")[0])
    except ValueError:
        return -1


# ---------------------------------------------------------------- planning

def plan_segments(start, total, fps, slots):
    # [(first frame, frame count)] covering start .. start + total - 1. About
    # three pieces per worker, each 4 to 12 s long, so a faster worker takes
    # more of them and none is left running alone at the end.
    lo = max(1, int(round(fps * MIN_SEGMENT_SECONDS)))
    hi = max(lo, int(round(fps * MAX_SEGMENT_SECONDS)))
    seg = max(lo, min(hi, int(math.ceil(total / float(max(1, slots) * SEGMENTS_PER_WORKER)))))
    out, f = [], 0
    while f < total:
        n = min(seg, total - f)
        if total - (f + n) < seg // 3:           # a stub at the end joins this piece
            n = total - f
        out.append((start + f, n))
        f += n
    return out


def worth_splitting(total, fps, slots):
    return slots >= 2 and total >= 2 * int(round(fps * MIN_SEGMENT_SECONDS))


def media_files(project_db, snapshot):
    # Every file the render may read: the footage the project's clips use, and
    # the proxies the snapshot names
    paths = set()
    conn = sqlite3.connect(project_db)
    try:
        for (p,) in conn.execute(
                "SELECT DISTINCT f.original_path FROM footage f "
                "JOIN clips c ON c.footage_id = f.id WHERE f.original_path IS NOT NULL"):
            paths.add(p)
    finally:
        conn.close()
    try:
        prox = snapshot[6]
        if isinstance(prox, dict):
            paths.update(v for v in prox.values() if isinstance(v, str))
    except (IndexError, TypeError):
        pass
    return sorted(p for p in paths if p and os.path.isfile(p))


# ---------------------------------------------------------------- ssh

def target_of(remote):
    return ("%s@%s" % (remote["user"], remote["host"])) if remote.get("user") else remote["host"]


def run_ssh(remote, command, timeout=40, stdin=None):
    # (returncode, stdout, stderr) of a command on the remote machine
    try:
        p = subprocess.run(["ssh"] + SSH_OPTS + [target_of(remote), REMOTE_PATH + command],
                           input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return 255, "", "timed out"
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def rq(path):
    # a path for the remote shell; a leading ~/ is expanded there
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)


def remote_python(remote):
    return "%s/.venv/bin/python" % remote["app_dir"].rstrip("/")


_REMOTE_CHECK = (
    "echo HOME=$HOME; cd %(app)s 2>/dev/null || { echo ERR=folder; exit 0; }; "
    "test -x %(py)s || { echo ERR=venv; exit 0; }; "
    "%(py)s -c 'import render_farm,sys;print(\"TOKEN=\"+render_farm.compat_token());"
    "print(\"ARCH=\"+__import__(\"platform\").machine())' 2>&1 || echo ERR=code")

# Run on the remote machine, fed [[path, size, mirror path], ...]: per file 0 =
# there at the same path, 1 = in the mirror folder, 2 = missing (or another size)
_REMOTE_MISSING = (
    "import json,os,sys\n"
    "rows=json.load(sys.stdin)\n"
    "ok=lambda p,s: os.path.isfile(p) and os.path.getsize(p)==s\n"
    "print(json.dumps([0 if ok(p,s) else 1 if ok(m,s) else 2 for p,s,m in rows]))\n")


def check_remote(remote):
    # {'home', 'token', 'arch'} or FarmError saying what to fix
    name = remote["name"]
    app = remote["app_dir"]
    rc, out, err = run_ssh(remote, _REMOTE_CHECK % {
        "app": rq(app), "py": rq(remote_python(remote))})
    if rc != 0:
        raise FarmError("Could not reach %s over ssh (%s). Check that 'ssh %s' works "
                        "without a password." % (name, (err.strip().splitlines() or ["no answer"])[-1],
                                                target_of(remote)))
    info = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    if info.get("ERR") == "folder":
        raise FarmError("%s has no FLAVE folder at %s." % (name, app))
    if info.get("ERR") == "venv":
        raise FarmError("%s has no Python environment at %s/.venv." % (name, app))
    if info.get("ERR") == "code" or "TOKEN" not in info:
        raise FarmError("%s is running an older FLAVE without the split render: update it "
                        "(git pull in %s)." % (name, app))
    if not tokens_match(info["TOKEN"], compat_token()):
        raise FarmError("%s runs a different version of FLAVE. Update it (git pull in %s) so "
                        "both Macs run the same code." % (name, app))
    return {"home": info.get("HOME", ""), "token": info["TOKEN"], "arch": info.get("ARCH", "")}


# ---------------------------------------------------------------- the render

class _Segment(object):
    def __init__(self, idx, start, count):
        self.idx, self.start, self.count = idx, start, count
        self.attempts = 0
        self.path = None            # the local file once it has arrived
        self.done_frames = 0
        self.finished = False
        self.owners = 0             # workers rendering it now (two at most)
        self.owner_ids = set()


class _Proc(object):
    # A worker process (local, or over ssh) with its output read on a thread
    def __init__(self, cmd, log_path):
        self.log = open(log_path, "wb")
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=self.log, bufsize=0)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, name="farm-read", daemon=True).start()

    def _read(self):
        try:
            for raw in iter(self.p.stdout.readline, b""):
                self.lines.put(raw.decode("utf-8", "replace").rstrip("\n"))
        except Exception:
            pass
        self.lines.put(None)

    def send(self, text):
        try:
            self.p.stdin.write((text + "\n").encode("utf-8"))
            self.p.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def get(self, timeout):
        # next line; None when the process ended; "" on timeout
        try:
            return self.lines.get(timeout=timeout)
        except queue.Empty:
            return ""

    def stop(self):
        try:
            self.send("QUIT")
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(timeout=5)
        except Exception:
            self.kill()
        try:
            self.log.close()
        except Exception:
            pass

    def kill(self):
        try:
            self.p.kill()
        except Exception:
            pass

    def tail(self):
        try:
            with open(self.log.name, "rb") as f:
                lines = f.read().decode("utf-8", "replace").strip().splitlines()
            return "\n".join(lines[-4:])
        except OSError:
            return ""


class RenderFarm(object):
    # params: what RenderJob takes (project_db, sequence_id, out_path, width,
    # height, fps, total_frames, start_frame, gop, codec, target_mbps,
    # burst_mbps, faststart, stereo, captions_on, export_srt, captions,
    # languages, chunk) plus "encoder" (resolved by the caller). snapshot: the
    # timeline snapshot. local: worker processes on this Mac; remotes: the
    # machines to use (load_remotes entries).
    def __init__(self, params, snapshot, local, remotes, on_done):
        self.p = dict(params)
        self.snapshot = snapshot
        self.local = int(local)
        self.remotes = list(remotes)
        self.on_done = on_done              # on_done(ok, message), any thread
        self.on_progress = None             # on_progress(done, total), any thread
        self.on_warn = None                 # on_warn(text)
        self.on_status = None               # on_status(text)
        self.cancelled = False
        self.thread = None
        self.tmp = None
        self.fatal = None
        self.lock = threading.RLock()
        self.segments = []
        self.todo = queue.Queue()
        self.remaining = 0
        self.procs = []
        self.aux = []                       # rsync / scp running
        self.remote_jobs = []               # (remote, remote job dir) to delete
        self.ref = None                     # (parameter-set hash, probe file)
        self.ok_hashes = set()              # stream settings known to join
        self.ref_event = threading.Event()
        self.local_tried = False
        self.winding_down = False
        self._names = __import__("itertools").count()
        self.dead_remotes = set()
        self.usage = {}                     # machine -> segments rendered
        self._progress_t = 0.0

    # ---- control
    def start(self):
        self.thread = threading.Thread(target=self._run, name="RenderFarm", daemon=True)
        self.thread.start()

    def cancel(self):
        self.cancelled = True
        for pr in list(self.procs):
            pr.kill()
        for a in list(self.aux):
            try:
                a.kill()
            except Exception:
                pass

    def _status(self, text):
        if self.on_status:
            try:
                self.on_status(text)
            except Exception:
                pass

    def _warn(self, text):
        if self.on_warn:
            try:
                self.on_warn(text)
            except Exception:
                pass

    def _progress(self, force=False):
        cb = self.on_progress
        if cb is None:
            return
        now = time.perf_counter()
        if not force and now - self._progress_t < 0.1:
            return
        self._progress_t = now
        total = int(self.p["total_frames"])
        done = sum(min(s.count, s.done_frames) for s in self.segments)
        try:
            cb(min(done, total), total)
        except Exception:
            pass

    def _run(self):
        t0 = time.perf_counter()
        try:
            ok, msg = self._render(t0)
        except FarmError as e:
            ok, msg = False, str(e)
        except Exception as e:
            ok, msg = False, "Split render failed: %s" % e
        try:
            self._cleanup()
        except Exception:
            pass
        if self.cancelled and not ok:
            msg = "Render cancelled."
        try:
            self.on_done(ok, msg)
        except Exception:
            pass

    # ---- the render
    def _render(self, t0):
        import render_manager as rm
        p = self.p
        total, start = int(p["total_frames"]), int(p.get("start_frame", 0))
        out_path = p["out_path"]
        if total <= 0:
            return False, "The sequence is empty (length 0 frames)."
        d = os.path.dirname(out_path)
        if d and not os.path.isdir(d):
            return False, "Output folder does not exist:\n%s" % d
        self._progress_busy()
        self.tmp = tempfile.mkdtemp(prefix="flave_farm_")
        self.pkg_path = os.path.join(self.tmp, "render.pkl")
        keep = ("sequence_id", "width", "height", "fps", "gop", "codec", "target_mbps",
                "burst_mbps", "encoder", "chunk", "ffmpeg", "faststart", "stereo")
        import pickle
        with open(self.pkg_path, "wb") as f:
            pickle.dump({"params": {k: p[k] for k in keep if k in p},
                         "snapshot": self.snapshot}, f, protocol=4)
        self.base_name = os.path.splitext(os.path.basename(p.get("project_db") or "FLAVE"))[0]
        # the audio mixes while the video renders
        self.audio = {"wav": None, "has": False, "error": None}
        audio_thread = threading.Thread(target=self._mix_audio, name="farm-audio", daemon=True)
        audio_thread.start()

        slots = self.local + sum(r["workers"] for r in self.remotes)
        self.segments = [_Segment(i, s, n) for i, (s, n)
                         in enumerate(plan_segments(start, total, p["fps"], slots))]
        for s in self.segments:
            self.todo.put(s)
        self.remaining = len(self.segments)
        self._status("Rendering %d pieces on %s" % (len(self.segments), self._describe()))
        self._wait(self._start_workers(self.local, self.remotes))
        # workers that stopped hand their pieces back; this Mac finishes them
        # (pieces that keep failing end the render: MAX_ATTEMPTS)
        for _round in range(2):
            if not self.remaining or self.cancelled or self.fatal:
                break
            self._warn("Some workers stopped; finishing on this Mac.")
            self._status("Finishing on this Mac")
            self._wait(self._start_workers(max(1, local_workers()), []))
        if self.cancelled:
            return False, "Render cancelled."
        if self.fatal:
            raise FarmError(self.fatal)
        if self.remaining:
            raise FarmError("The render stopped with %d of %d pieces unfinished."
                            % (self.remaining, len(self.segments)))
        audio_thread.join()
        if self.audio["error"]:
            raise FarmError(self.audio["error"])
        return self._join(t0, rm)

    def _wait(self, threads):
        # Until the workers are done, or every piece exists: a machine still
        # getting ready (copying media) then has nothing left to do, so its
        # work is stopped and the render does not wait for it
        while any(t.is_alive() for t in threads):
            if self.remaining <= 0 or self.cancelled or self.fatal:
                break
            time.sleep(0.05)
        if self.remaining <= 0:
            self.winding_down = True
            for a in list(self.aux):
                try:
                    a.kill()
                except Exception:
                    pass
            for pr in list(self.procs):
                pr.kill()
        for t in threads:
            t.join(timeout=3)

    def _progress_busy(self):
        import render_manager as rm
        if self.on_progress:
            try:
                self.on_progress(rm.PROGRESS_BUSY, int(self.p["total_frames"]))
            except Exception:
                pass

    def _describe(self):
        parts = []
        if self.local:
            parts.append("this Mac x%d" % self.local)
        parts += ["%s x%d" % (r["name"], r["workers"]) for r in self.remotes]
        return ", ".join(parts)

    def _mix_audio(self):
        try:
            import render_manager as rm
            p = self.p
            if p.get("mono_pcm") is not None:
                pcm, has = p["mono_pcm"], bool(p["mono_pcm"])
            else:
                pcm, has = rm.mix_mono_pcm(p["project_db"], p["sequence_id"], p["fps"],
                                           int(p["total_frames"]), int(p.get("start_frame", 0)))
            if has:
                self.audio["wav"] = rm.write_wav(
                    os.path.join(self.tmp, self.base_name + "_RenderAudio.wav"), pcm, p["stereo"])
            self.audio["has"] = bool(has)
        except Exception as e:
            self.audio["error"] = "The audio mix failed: %s" % e

    # ---- workers
    def _start_workers(self, local, remotes):
        threads = []
        if local:
            self.local_tried = True
        db_copy = None
        if remotes:
            db_copy = os.path.join(self.tmp, "project.db")
            self._copy_db(db_copy)
        for i in range(local):
            threads.append(threading.Thread(target=self._slot_main, args=(None, i, None),
                                            name="farm-local-%d" % i, daemon=True))
        for r in remotes:
            ctx = {"remote": r, "job": None, "error": None, "db_copy": db_copy,
                   "lock": threading.Lock(), "prepared": False}
            for i in range(r["workers"]):
                threads.append(threading.Thread(target=self._slot_main, args=(r, i, ctx),
                                                name="farm-%s-%d" % (r["name"], i), daemon=True))
        for t in threads:
            t.start()
        return threads

    def _copy_db(self, dest):
        # a consistent copy of the project database (the app may be writing it)
        src = sqlite3.connect(self.p["project_db"])
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

    def _prepare_remote(self, ctx):
        # once per machine: check, copy media + database + package. Returns the
        # remote job folder. Raises FarmError.
        r = ctx["remote"]
        name = r["name"]
        self._status("Checking %s" % name)
        info = check_remote(r)
        root = "%s/%s" % (info["home"].rstrip("/"), REMOTE_ROOT)
        job = "%s/jobs/%s" % (root, uuid.uuid4().hex[:12])
        rc, _o, err = run_ssh(r, "mkdir -p %s" % shlex.quote(job))
        if rc != 0:
            raise FarmError("Could not make a work folder on %s: %s" % (name, err.strip()))
        self.remote_jobs.append((r, job))
        # media: used where it already is, otherwise copied once to a mirror
        files = media_files(self.p["project_db"], self.snapshot)
        mapping = {}
        if files:
            mirror = root + "/media"
            rows = [[f, os.path.getsize(f), mirror + f] for f in files]
            rc, out, err = run_ssh(r, "%s -c %s" % (rq(remote_python(r)), shlex.quote(_REMOTE_MISSING)),
                                   timeout=60, stdin=json.dumps(rows).encode())
            if rc != 0:
                raise FarmError("Could not check the media on %s: %s" % (name, err.strip()[-200:]))
            codes = json.loads(out.strip().splitlines()[-1])
            missing = [f for f, c in zip(files, codes) if c == 2]
            if missing:
                self._copy_media(r, missing, mirror)
            mapping = {f: mirror + f for f, c in zip(files, codes) if c != 0}
        up = os.path.join(self.tmp, "up_%s" % hashlib.md5(name.encode()).hexdigest()[:6])
        os.makedirs(up, exist_ok=True)
        map_path = os.path.join(up, "map.json")
        with open(map_path, "w", encoding="utf-8") as f:
            json.dump(mapping, f)
        self._run_aux(["scp", "-q"] + SSH_OPTS + [self.pkg_path, ctx["db_copy"], map_path,
                                                  "%s:%s/" % (target_of(r), job)],
                      "Copying the project to %s failed" % name)
        return job

    def _copy_media(self, r, missing, mirror):
        # Missing media is copied to a mirror folder on the remote machine
        # (rsync, which resumes). The copy is not part of this render: it goes
        # on after the render ends, and the machine takes part once it is
        # complete (a later render). Raises FarmError until then.
        name = r["name"]
        with _BG_LOCK:
            running = _BG_COPIES.get(name)
            if running is not None and running.poll() is None:
                raise FarmError("media is still being copied to %s; it will join in a later render"
                                % name)
        self._status("Copying %d media file(s) to %s (first time only)" % (len(missing), name))
        lst = tempfile.NamedTemporaryFile("w", prefix="flave_media_", suffix=".txt", delete=False,
                                          encoding="utf-8")
        lst.write("\n".join(m.lstrip("/") for m in missing) + "\n")
        lst.close()
        run_ssh(r, "mkdir -p %s" % shlex.quote(mirror))
        cmd = ("rsync -a --partial --files-from=%s -e %s / %s; rm -f %s" % (
            shlex.quote(lst.name), shlex.quote("ssh " + " ".join(SSH_OPTS)),
            shlex.quote("%s:%s/" % (target_of(r), mirror)), shlex.quote(lst.name)))
        proc = subprocess.Popen(["sh", "-c", cmd], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        with _BG_LOCK:
            _BG_COPIES[name] = proc
        while proc.poll() is None:
            if self.cancelled or self.winding_down:
                raise FarmError("Render cancelled.")
            time.sleep(0.2)
        if proc.returncode != 0:
            raise FarmError("Copying media to %s failed." % name)

    def _run_aux(self, cmd, what):
        if self.cancelled or self.winding_down:
            raise FarmError("Render cancelled.")
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.aux.append(p)
        try:
            _out, err = p.communicate()
        finally:
            if p in self.aux:
                self.aux.remove(p)
        if p.returncode != 0:
            raise FarmError("%s: %s" % (what, err.decode("utf-8", "replace").strip()[-200:]))

    def _worker_cmd(self, remote, job):
        nice = low_priority()
        if remote is None:
            base = ([sys.executable, "--render-worker"] if app_paths.bundled()
                    else [sys.executable, os.path.join(app_paths.APP_DIR, "render_worker.py")])
            cmd = base + ["--package", self.pkg_path, "--db", self.p["project_db"]]
            return (["nice", "-n", LOW_PRIORITY_NICE] if nice else []) + cmd
        remote_cmd = "cd %s && exec %s%s render_worker.py --package %s --db %s --map %s" % (
            rq(remote["app_dir"].rstrip("/")), ("nice -n %s " % LOW_PRIORITY_NICE) if nice else "",
            rq(remote_python(remote)),
            shlex.quote(job + "/render.pkl"), shlex.quote(job + "/project.db"),
            shlex.quote(job + "/map.json"))
        return ["ssh"] + SSH_OPTS + [target_of(remote), REMOTE_PATH + remote_cmd]

    def _slot_main(self, remote, index, ctx):
        label = remote["name"] if remote else "this Mac"
        proc = None
        try:
            job = None
            if remote is not None:
                with ctx["lock"]:
                    if not ctx["prepared"] and not ctx["error"]:
                        try:
                            ctx["job"] = self._prepare_remote(ctx)
                            ctx["prepared"] = True
                        except FarmError as e:
                            ctx["error"] = str(e)
                            if not (self.cancelled or self.winding_down):
                                self._warn("%s will not be used: %s" % (remote["name"], e))
                    if ctx["error"]:
                        self.dead_remotes.add(remote["name"])
                        return
                    job = ctx["job"]
                    # sshd drops logins that arrive in a burst (MaxStartups: 10 at
                    # once on Ubuntu), so a machine with many workers gets them
                    # one by one while the lock is held
                    if ctx.get("launched"):
                        time.sleep(SSH_STAGGER)
                    ctx["launched"] = True
            proc = _Proc(self._worker_cmd(remote, job),
                         os.path.join(self.tmp, "worker_%s_%d.log" % (
                             hashlib.md5(label.encode()).hexdigest()[:6], index)))
            self.procs.append(proc)
            if not self._await_ready(proc, label):
                raise FarmError("The worker on %s did not start.%s" % (
                    label, ("\n" + proc.tail()) if proc.tail() else ""))
            self._check_streams(proc, label, remote, job, index)
            self._serve(proc, remote, label, job, (label, index))
        except Exception as e:
            if remote is not None:
                self.dead_remotes.add(remote["name"])
            if not (self.cancelled or self.winding_down):
                self._warn("%s stopped: %s" % (label, e))
        finally:
            if proc is not None:
                proc.stop()

    def _await_ready(self, proc, label):
        end = time.time() + READY_TIMEOUT
        while time.time() < end and not self.cancelled:
            line = proc.get(0.5)
            if line is None:
                return False
            if line == "READY":
                return True
        return False

    def _check_streams(self, proc, label, remote, job, index):
        # Each worker encodes a short probe clip. This Mac's (else the first
        # machine's) is the reference; another machine's must join with it
        # without re-encoding and decode to the same frames, or it is not used
        # (see streams_compatible).
        ffmpeg = self.p.get("ffmpeg", "ffmpeg")
        tag = hashlib.md5(label.encode()).hexdigest()[:6]
        name = "probe_%s_%d.mp4" % (tag, index)
        out = (job + "/" + name) if remote is not None else os.path.join(self.tmp, name)
        if not proc.send("PROBE %s" % out):
            raise FarmError("the worker closed")
        h = None
        end = time.time() + 90
        while time.time() < end and not self.cancelled:
            line = proc.get(0.5)
            if line is None:
                raise FarmError("the worker ended during the encoder check")
            if line.startswith("PROBE "):
                h = line[6:]
                break
        if h is None or h.startswith("error:"):
            raise FarmError("the encoder check failed on %s" % label)
        path = out
        if remote is not None:
            path = os.path.join(self.tmp, name)
            self._run_aux(["scp", "-q"] + SSH_OPTS + ["%s:%s" % (target_of(remote), out), path],
                          "Fetching the encoder check from %s failed" % label)
        is_local = remote is None
        with self.lock:
            if self.ref is None and (is_local or not self.local):
                self.ref = (h, path)
                self.ok_hashes.add(h)
                self.ref_event.set()
        if not self.ref_event.wait(timeout=90):
            raise FarmError("no reference encoder settings to compare with")
        if h in self.ok_hashes:
            return
        if streams_compatible(self.ref[1], path, ffmpeg):
            with self.lock:
                self.ok_hashes.add(h)
            return
        if is_local:
            self.fatal = ("The machines' encoders write streams that cannot be joined. Render again "
                          "with H.264 or High quality (CPU).")
        raise FarmError("its %s encoder writes a stream that cannot be joined with the other "
                        "machines' pieces. Use H.264, or High quality (CPU), to use it."
                        % self.p.get("encoder"))

    def _next(self, owner):
        # The next piece for a worker: a fresh one, else (when none is left) a
        # second copy of the slowest piece still being rendered by someone
        # else, so a slow machine holding the last piece does not hold up the
        # render. Whichever copy finishes first is used.
        while not self.cancelled and not self.fatal:
            if self.remaining <= 0:
                return None
            try:
                seg = self.todo.get(timeout=0.2)
            except queue.Empty:
                with self.lock:
                    busy = [s for s in self.segments if not s.finished and s.owners
                            and owner not in s.owner_ids and len(s.owner_ids) < 2]
                    if busy:
                        seg = min(busy, key=lambda s: s.done_frames / float(s.count))
                        seg.owners += 1
                        seg.owner_ids.add(owner)
                        return seg
                continue
            with self.lock:
                if seg.finished:
                    continue
                seg.owners += 1
                seg.owner_ids.add(owner)
            return seg
        return None

    def _serve(self, proc, remote, label, job, owner):
        while True:
            if remote is not None and remote["name"] in self.dead_remotes:
                return
            seg = self._next(owner)
            if seg is None:
                return
            ok, why, path = self._do_segment(proc, remote, label, job, seg)
            with self.lock:
                seg.owners -= 1
                seg.owner_ids.discard(owner)
                if ok and not seg.finished:
                    seg.finished = True
                    seg.path = path
                    seg.done_frames = seg.count
                    self.remaining -= 1
                    self.usage[label] = self.usage.get(label, 0) + 1
                    ok_first = True
                else:
                    ok_first = False
                still_wanted = not seg.finished and seg.owners == 0
                if not ok and still_wanted:
                    seg.attempts += 1
                    seg.done_frames = 0
            if ok:
                if not ok_first:
                    try:
                        os.remove(path)          # the other copy won
                    except OSError:
                        pass
                self._progress(True)
                continue
            if self.cancelled or seg.finished:
                return
            if still_wanted:
                if seg.attempts >= MAX_ATTEMPTS:
                    self.fatal = "Piece %d failed %d times: %s" % (seg.idx + 1, seg.attempts, why)
                    return
                self.todo.put(seg)            # another worker takes it
            raise FarmError("a piece failed (%s)" % why)

    def _do_segment(self, proc, remote, label, job, seg):
        # (ok, why, local file)
        name = "seg_%04d_%d.mp4" % (seg.idx, next(self._names))
        out = (job + "/" + name) if remote is not None else os.path.join(self.tmp, name)
        if not proc.send("SEG %d %d %d %s" % (seg.idx, seg.start, seg.count, out)):
            return False, "the worker closed", None
        last = time.time()
        while True:
            line = proc.get(0.5)
            if self.cancelled:
                return False, "cancelled", None
            if seg.finished:                 # the other copy of this piece won
                proc.kill()
                return False, "not needed", None
            if line is None:
                return False, "the worker ended. " + proc.tail(), None
            if line == "":
                if time.time() - last > STALL_TIMEOUT:
                    proc.kill()
                    return False, "no answer for %d s. %s" % (STALL_TIMEOUT, proc.tail()), None
                continue
            last = time.time()
            parts = line.split(" ", 3)
            if parts[0] == "PROG" and len(parts) >= 4 and int(parts[1]) == seg.idx:
                seg.done_frames = max(seg.done_frames, int(parts[2]))
                self._progress()
            elif parts[0] == "DONE" and len(parts) >= 3 and int(parts[1]) == seg.idx:
                if parts[2] != "1":
                    import base64
                    msg = base64.b64decode(parts[3]).decode("utf-8", "replace") if len(parts) > 3 else ""
                    return False, msg.strip()[-200:], None
                break
        if remote is not None:
            dest = os.path.join(self.tmp, name)
            try:
                self._run_aux(["scp", "-q"] + SSH_OPTS + ["%s:%s" % (target_of(remote), out), dest],
                              "Fetching a piece from %s failed" % label)
            except FarmError as e:
                return False, str(e), None
            return True, "", dest
        return True, "", out

    # ---- joining
    def _join(self, t0, rm):
        p = self.p
        ffmpeg = p.get("ffmpeg", "ffmpeg")
        self._status("Joining %d pieces" % len(self.segments))
        hevc = is_hevc(p["encoder"])
        hashes = {param_sets_hash(s.path, hevc, ffmpeg) for s in self.segments}
        if not hashes <= self.ok_hashes:
            raise FarmError("The rendered pieces have stream settings that were not checked, so "
                            "they cannot be joined without re-encoding.")
        lst = os.path.join(self.tmp, "pieces.txt")
        with open(lst, "w", encoding="utf-8") as f:
            for s in self.segments:
                f.write("file '%s'\n" % s.path.replace("'", "'\\''"))
        srt = lang = None
        if p.get("captions_on"):
            text, n = rm.srt_text(p.get("captions", []), p["fps"])
            if n:
                srt = os.path.join(self.tmp, self.base_name + "_RenderCaptions.srt")
                with open(srt, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
                lang = rm.language_tag(p.get("languages", []))
        out_path = p["out_path"]
        cmd = rm.build_join_cmd(lst, out_path, p["faststart"], self.audio["wav"], p["stereo"],
                                srt, lang, hevc, ffmpeg)
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if r.returncode != 0 or not os.path.isfile(out_path):
            rm._remove(out_path)
            raise FarmError("Joining the pieces failed:\n%s" % r.stderr.decode("utf-8", "replace")[-400:])
        total = int(p["total_frames"])
        got = count_packets(out_path, ffmpeg)
        if got >= 0 and got != total:
            rm._remove(out_path)
            raise FarmError("The joined video has %d frames, expected %d." % (got, total))
        parts = ["%d frames" % total, p["encoder"],
                 ("stereo" if p["stereo"] else "mono") if self.audio["wav"] else "no audio"]
        if srt:
            parts.append("captions" + (" (%s)" % lang if lang else ""))
        if p.get("export_srt"):
            try:
                side, _n = rm.write_srt_export(out_path, p.get("captions") or [], p["fps"],
                                               enabled=True)
            except OSError:
                parts.append("srt not written")
            else:
                parts.append("srt" if side else "no srt cues")
        els = time.perf_counter() - t0
        with _BG_LOCK:
            copying = [n for n, pr in _BG_COPIES.items() if pr.poll() is None]
        who = ", ".join("%s %d" % (k, v) for k, v in sorted(self.usage.items()))
        note = ""
        if copying:
            note = "\nMedia is still being copied to %s, ready for the next render." % ", ".join(copying)
        return True, "Rendered %s\n%s, %.1f s (%d pieces: %s)%s" % (
            out_path, ", ".join(parts), els, len(self.segments), who, note)

    def _cleanup(self):
        for pr in list(self.procs):
            pr.kill()
        for r, job in self.remote_jobs:
            try:
                if "/jobs/" in job:
                    run_ssh(r, "rm -rf %s" % shlex.quote(job), timeout=20)
            except Exception:
                pass
        if self.tmp and os.path.isdir(self.tmp):
            shutil.rmtree(self.tmp, ignore_errors=True)


# ---------------------------------------------------------------- choices

def where_choices():
    # [(label, use_local, [remote names])] for the Render on menu
    remotes = [r for r in load_remotes() if r["enabled"]]
    out = [("This Mac", True, [])]
    for r in remotes:
        out.append(("This Mac + %s" % r["name"], True, [r["name"]]))
        out.append(("%s only" % r["name"], False, [r["name"]]))
    if len(remotes) > 1:
        names = [r["name"] for r in remotes]
        out.append(("This Mac + all machines", True, names))
        out.append(("All remote machines only", False, names))
    return out
