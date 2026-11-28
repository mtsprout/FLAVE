# auto_proxy.py
# Automatic proxies for media that is slow to read (a network share, a slow
# external drive). When a file is imported, a few cheap checks decide whether
# its bitrate is more than the drive can deliver; if so a 50% proxy is made in
# the background and the clips switch to it. The final render still reads the
# original. Where the work runs: on the machine that serves the share when it
# is one of the Machines (render_farm) and ssh works, otherwise here, reading
# the file once. Any failure on the other machine falls back to this one.
#
#   schedule(project_db, footage_id)   queue a footage (called by the importer)
#   decide(project_db, footage_id)     (needed, reason) without doing anything
#
# Mac / CPU backend only (the NVIDIA path keeps proxy_manager's own generator).
# ASCII only.

import json
import os
import re
import shlex
import socket
import sqlite3
import subprocess
import sys
import threading
import time

AUTO_PERCENT = 50                 # proxy size: percent of each side
SETTING_ENABLED = "auto_proxy"    # "0" turns it off; on by default
SPEED_FACTOR = 3.0                # proxy when the drive reads < 3x the bitrate
MIN_FILE_BYTES = 100 * 1024 * 1024
SAMPLE_BYTES = 4 * 1024 * 1024    # per spot; three spots
NETWORK_TYPES = ("smbfs", "nfs", "nfs3", "nfs4", "afpfs", "webdav", "cifs", "smb3",
                 "fuse.sshfs", "sshfs", "9p", "ncpfs")
MAX_PARALLEL = 4                  # proxies made at once, all machines together
MAX_LOCAL = 2                     # of those, on this Mac (hardware encoders are shared)
STATE_RECHECK = 24 * 3600         # seconds before a "not needed" footage is timed again
FAILED_RECHECK = 3600             # ... and before a failed one is tried again
STALE_PART_SECONDS = 120          # a .part.mp4 this old belongs to an interrupted job
REMOTE_TMP = ".flave-farm/proxy"  # under the remote home
PART_SUFFIX = ".part.mp4"
HW_TEST_SECONDS = 3               # video decoded to test hardware decode on a file
HW_TEST_TIMEOUT = 20              # seconds the test may take (reading the file included)
STALL_SECONDS = 60                # an encode with no progress this long is given up


# ---------------------------------------------------------------- settings

def enabled():
    try:
        from cpu_compositor import use_cpu_backend
        if not use_cpu_backend():
            return False
        from global_settings import _get_global_setting
        return (_get_global_setting(SETTING_ENABLED, "1") or "1") != "0"
    except Exception:
        return False


# ---------------------------------------------------------------- the volume

_MOUNTS = {"at": 0.0, "rows": []}


def _mount_rows():
    # [(mount point, filesystem type, source)] cached for a few seconds
    now = time.time()
    if now - _MOUNTS["at"] < 20 and _MOUNTS["rows"]:
        return _MOUNTS["rows"]
    rows = []
    try:
        if sys.platform.startswith("linux") and os.path.isfile("/proc/mounts"):
            with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    p = line.split()
                    if len(p) >= 3:
                        mp = p[1].replace("\\040", " ")
                        rows.append((mp, p[2], p[0]))
        else:
            out = subprocess.run(["/sbin/mount"], stdout=subprocess.PIPE, timeout=10).stdout
            for line in out.decode("utf-8", "replace").splitlines():
                m = re.match(r"^(.*) on (.*) \(([^,)]+)", line)
                if m:
                    rows.append((m.group(2), m.group(3).strip(), m.group(1)))
    except Exception:
        pass
    _MOUNTS["at"], _MOUNTS["rows"] = now, rows
    return rows


def mount_of(path):
    # (mount point, filesystem type, source) of the volume holding path, or None
    try:
        real = os.path.realpath(path)
    except Exception:
        return None
    best = None
    for mp, fs, src in _mount_rows():
        if real == mp or real.startswith(mp.rstrip("/") + "/"):
            if best is None or len(mp) > len(best[0]):
                best = (mp, fs, src)
    return best


def is_network_volume(path):
    m = mount_of(path)
    return bool(m and m[1].lower() in NETWORK_TYPES)


def read_speed(path):
    # bytes per second of a cold read: three spots in the file (not the
    # start, so a fresh header read does not flatter it). None if unreadable.
    try:
        size = os.path.getsize(path)
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return None
    try:
        if sys.platform == "darwin":
            try:
                import fcntl
                fcntl.fcntl(fd, 48, 1)          # F_NOCACHE
            except Exception:
                pass
        spots = [0.31, 0.57, 0.83] if size > 8 * SAMPLE_BYTES else [0.5]
        got, t0 = 0, time.perf_counter()
        for frac in spots:
            off = max(0, int(size * frac) - SAMPLE_BYTES)
            os.lseek(fd, off, os.SEEK_SET)
            want = SAMPLE_BYTES
            while want > 0:
                b = os.read(fd, min(want, 1 << 20))
                if not b:
                    break
                got += len(b)
                want -= len(b)
                if time.perf_counter() - t0 > 3.0:      # slow: enough to know
                    break
            if time.perf_counter() - t0 > 3.0:
                break
        dt = time.perf_counter() - t0
        return got / dt if got and dt > 0 else None
    except OSError:
        return None
    finally:
        os.close(fd)


# ---------------------------------------------------------------- the decision

def _footage_row(project_db, footage_id):
    conn = sqlite3.connect(project_db)
    try:
        return conn.execute(
            "SELECT original_path, size_bytes, duration, width, height, fps "
            "FROM footage WHERE id = ?", (int(footage_id),)).fetchone()
    finally:
        conn.close()


def _has_proxy(project_db, footage_id, percent):
    conn = sqlite3.connect(project_db)
    try:
        return conn.execute(
            "SELECT 1 FROM Proxies WHERE footage_id = ? AND percentage = ? LIMIT 1",
            (int(footage_id), int(percent))).fetchone() is not None
    finally:
        conn.close()


def decide(project_db, footage_id):
    # (needed, reason). Reads a little of the file to time the drive.
    try:
        row = _footage_row(project_db, footage_id)
    except Exception as e:
        return False, "no footage row (%s)" % e
    if not row:
        return False, "no footage row"
    path, size, dur, w, h, fps = row
    from proxy_manager import is_video_path
    if not path or not is_video_path(path) or not os.path.isfile(path):
        return False, "not a video file"
    if not (w and h):
        return False, "size unknown"
    if min(int(w), int(h)) < 480:
        return False, "already small"
    try:
        size = int(size or os.path.getsize(path))
        dur = float(dur or 0)
    except (TypeError, ValueError):
        return False, "no duration"
    if dur <= 0 or size < MIN_FILE_BYTES:
        return False, "small file"
    if _has_proxy(project_db, footage_id, AUTO_PERCENT):
        return False, "has a proxy"
    need = size / dur                              # bytes per second to play it
    speed = read_speed(path)
    if speed is None:
        return False, "could not read the file"
    net = is_network_volume(path)
    reason = "%s, needs %.1f MB/s, reads %.1f MB/s" % (
        "network volume" if net else "local volume", need / 1e6, speed / 1e6)
    return speed < SPEED_FACTOR * need, reason


# ---------------------------------------------------------------- the encode

def proxy_bitrate(w, h, fps):
    # bits per second of a proxy: about 0.1 bit per pixel and frame, 3 to 30 Mbit/s
    return int(min(30e6, max(3e6, w * h * float(fps or 30.0) * 0.1)))


def hw_decode_ok(src, runner=None):
    # Can the hardware decoder (VideoToolbox) decode this file? Decodes its
    # first seconds and throws the pictures away. Hardware decode is fastest,
    # but it fails on some streams (Apple's decoder answers "bad data" for
    # every picture of some cameras' H.264) and ffmpeg then keeps running
    # without producing anything, so a file is only decoded in hardware after
    # it passed this. Any message at all from ffmpeg counts as a failure: the
    # price is speed, never a wrong proxy. runner turns the command into the
    # real argv (ssh to another machine); a machine without VideoToolbox
    # fails at once.
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
           "-hwaccel", "videotoolbox", "-t", str(HW_TEST_SECONDS), "-i", src,
           "-map", "0:V:0", "-an", "-f", "null", "-"]
    try:
        p = subprocess.Popen(runner(cmd) if runner else cmd, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except OSError:
        return False
    import select
    deadline = time.monotonic() + HW_TEST_TIMEOUT
    try:
        # the first message is the answer: do not wait for the rest of the test
        while time.monotonic() < deadline:
            if select.select([p.stderr], [], [], 0.1)[0]:
                if p.stderr.readline().strip():
                    return False
                if p.poll() is not None:
                    break                   # closed with nothing said
            elif p.poll() is not None:
                break
        else:
            return False                    # too slow to tell: not trusted
        return p.wait(timeout=5) == 0 and not p.stderr.read().strip()
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
        p.stderr.close()


def plan_chain(src, out, w, h, fps=None, duration=None, hw_decode=True):
    # The commands to try, best first. Progress goes to stdout (-progress). The
    # same lists run here and over ssh.
    #   hardware decode + hardware encode   (only if hw_decode: see hw_decode_ok)
    #   software decode + hardware encode   (the decoder is what most often fails)
    #   software decode + x264              (machines without VideoToolbox)
    vf = "scale=%d:%d,format=yuv420p" % (int(w), int(h))
    head = ["ffmpeg", "-y", "-hide_banner", "-nostdin", "-loglevel", "error",
            "-progress", "pipe:1", "-nostats"]
    body = ["-map", "0:V:0", "-an", "-sn", "-dn", "-vf", vf]
    vt = ["-c:v", "h264_videotoolbox", "-b:v", str(proxy_bitrate(w, h, fps)),
          "-g", "15", "-movflags", "+faststart", out]
    x264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "15",
            "-movflags", "+faststart", out]
    chain = []
    if hw_decode:
        chain.append(head + ["-hwaccel", "videotoolbox", "-i", src] + body + vt)
    chain.append(head + ["-i", src] + body + vt)
    chain.append(head + ["-i", src] + body + x264)
    return chain


def plan_cmds(src, out, w, h, fps=None, duration=None, runner=None):
    # (first command, last-resort command, note) for callers that run one
    # attempt and one retry (the Proxy Manager window): the best command for
    # this file (hardware decode only if it passed hw_decode_ok) and x264.
    chain = plan_chain(src, out, w, h, fps, duration, hw_decode_ok(src, runner))
    return chain[0], chain[-1], ""


class Cancelled(Exception):
    pass


def _run_with_progress(cmd, total_seconds, on_progress, should_stop, runner=None):
    # runs cmd (a list; runner turns it into the real argv, e.g. over ssh).
    # Returns (exit code, stderr text). on_progress(fraction 0..1). Gives up
    # (exit code -1) when the encoded time has not advanced for STALL_SECONDS:
    # ffmpeg reports progress twice a second, so silence means it is stuck (a
    # decoder that fails on every picture, a share that stopped answering).
    argv = runner(cmd) if runner else cmd
    err = subprocess_tempfile()
    try:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=err)
    except OSError as e:
        err.close()
        return None, str(e)
    _CURRENT.append(p)
    stalled = False
    try:
        best = 0.0
        advanced = time.monotonic()
        for raw in iter(p.stdout.readline, b""):
            if should_stop():
                p.terminate()
                break
            line = raw.decode("ascii", "replace").strip()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    secs = float(line.split("=", 1)[1]) / 1e6
                except ValueError:
                    secs = None                 # "N/A" until the first picture
                if secs is not None and secs > best + 0.001:
                    best = secs
                    advanced = time.monotonic()
                    if total_seconds and on_progress:
                        on_progress(max(0.0, min(1.0, secs / total_seconds)))
            if time.monotonic() - advanced > STALL_SECONDS:
                stalled = True
                p.terminate()
                break
        try:
            code = p.wait(timeout=10) if stalled else p.wait()
        except subprocess.TimeoutExpired:
            p.kill()
            code = p.wait()
        err.seek(0)
        text = err.read().decode("utf-8", "replace")
        if stalled:
            return -1, "no progress for %d seconds\n%s" % (STALL_SECONDS, text[-600:])
        return code, text
    finally:
        try:
            _CURRENT.remove(p)
        except ValueError:
            pass
        err.close()


def subprocess_tempfile():
    import tempfile
    return tempfile.TemporaryFile()


_CURRENT = []


def _stop_all():
    for p in list(_CURRENT):
        try:
            p.terminate()
        except Exception:
            pass


import atexit
atexit.register(_stop_all)


def make_proxy_file(src, out, w, h, fps, duration, on_progress=None, should_stop=None,
                    runner=None, remote=None):
    # Encodes src to out through <out>.part.mp4 (the proxy only exists once it is
    # complete). The best way first (plan_chain), the next when it fails or makes
    # no progress for STALL_SECONDS. With remote (a Machines
    # entry) and runner, the encode, the checks and the rename happen on that
    # machine. Returns (ok, message).
    should_stop = should_stop or (lambda: False)
    part = out[:-4] + PART_SUFFIX
    chain = plan_chain(src, part, w, h, fps, duration, hw_decode_ok(src, runner))
    if should_stop():
        return False, "cancelled"
    msgs = []
    for cmd in chain:
        code, err = _run_with_progress(cmd, duration, on_progress, should_stop, runner)
        if should_stop():
            _rm(part, remote)
            return False, "cancelled"
        if code == 0 and _finish_part(part, out, remote):
            return True, out
        _rm(part, remote)
        msgs.append("\n".join((err or "").strip().splitlines()[-6:]) or "exit %s" % code)
    return False, "ffmpeg failed: " + " | ".join(msgs)


def _finish_part(part, out, remote):
    # the finished .part file becomes the proxy (True if it was there and not empty)
    if remote is None:
        if os.path.isfile(part) and os.path.getsize(part) > 0:
            os.replace(part, out)
            return True
        return False
    import render_farm as rf
    rc, o, _e = rf.run_ssh(remote, "test -s %s && mv -f %s %s && echo MOVED"
                           % (rf.rq(part), rf.rq(part), rf.rq(out)))
    return rc == 0 and "MOVED" in o


def _rm(path, remote):
    if remote is None:
        _remove(path)
    else:
        import render_farm as rf
        rf.run_ssh(remote, "rm -f %s" % rf.rq(path))


def _remove(path):
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------- another machine

def _norm_host(h):
    h = (h or "").strip().lower().rstrip(".")
    for suffix in ("._smb._tcp.local", "._afpovertcp._tcp.local", "._nfs._tcp.local", ".local"):
        if h.endswith(suffix):
            h = h[:-len(suffix)]
    return h


def server_of(mount):
    # (host, share or export path) the volume is mounted from, or (None, None)
    mp, fs, source = mount
    s = source
    if s.startswith("//"):                       # //user@host/share
        s = s[2:]
        host, _, share = s.partition("/")
        host = host.rsplit("@", 1)[-1]
        return _norm_host(host), share.split("/")[0]
    if ":" in s and not s.startswith("/"):        # host:/export (NFS)
        host, _, export = s.partition(":")
        return _norm_host(host), export
    return None, None


def _addresses(host):
    out = set()
    for name in (host, host + ".local"):
        try:
            for info in socket.getaddrinfo(name, None, socket.AF_INET):
                out.add(info[4][0])
        except OSError:
            pass
    return out


def find_machine(host):
    # the enabled Machines entry that is this host, or None
    if not host:
        return None
    try:
        import render_farm
        remotes = [r for r in render_farm.load_remotes() if r.get("enabled", True)]
    except Exception:
        return None
    want = _addresses(host)
    for r in remotes:
        names = {_norm_host(r.get("host")), _norm_host(r.get("name"))}
        if host in names:
            return r
        if want and _addresses(_norm_host(r.get("host"))) & want:
            return r
    return None


def remote_path_of(remote, mount, local_path, size=None):
    # where the machine sees local_path (a file, checked by size, or a folder),
    # found by looking: the share mounted at /Volumes/<share> (macOS) or the
    # like, or an NFS export path. None if it is not there.
    import render_farm as rf
    mp, fs, source = mount
    host, share = server_of(mount)
    rel = os.path.relpath(os.path.realpath(local_path), mp)
    rel = "" if rel == "." else rel
    cands = []
    if fs.lower() in ("nfs", "nfs3", "nfs4") and share:
        cands.append(share.rstrip("/") + ("/" + rel if rel else ""))
    elif share:
        for base in ("/Volumes/" + share, "/mnt/" + share, "/srv/" + share,
                     "/media/" + share):
            cands.append(base + ("/" + rel if rel else ""))
    _LAST_ERR[0] = ""
    for c in cands:
        if size is not None:
            # the size must match and one byte must be readable (a Mac can stat a
            # file on an external drive for ssh yet be forbidden to read it)
            cmd = ("s=$(stat -f%%z %s 2>/dev/null || stat -c%%s %s 2>/dev/null); "
                   "r=$(head -c 1 %s 2>&1 >/dev/null); echo \"READ=${r:-ok}\"; echo SIZE=$s"
                   % (rf.rq(c), rf.rq(c), rf.rq(c)))
            want = "SIZE=%d" % size
        else:
            cmd = "test -d %s && echo SIZE=dir" % rf.rq(c)
            want = "SIZE=dir"
        rc, out, err = rf.run_ssh(remote, cmd)
        if "not permitted" in (out + (err or "")).lower():
            _LAST_ERR[0] = "denied"
            continue
        if rc == 0 and out.strip().endswith(want) and "READ=ok" in out or (
                rc == 0 and size is None and out.strip().endswith(want)):
            return c
    return None


_LAST_ERR = [""]


def _encode_on_machine(remote, rpath, src, out, w, h, fps, duration, on_progress,
                       should_stop, status, mount=None):
    # Returns (ok, message). When the proxy folder is on the same share, the machine
    # writes the proxy there directly (it is the drive's own disk); otherwise the
    # output goes to a temp folder on the machine and is copied back (it is small).
    # The only things needed on the machine are ssh and ffmpeg.
    import render_farm as rf
    rc, o, _e = rf.run_ssh(remote, "command -v ffmpeg >/dev/null && echo ok")
    if rc != 0 or "ok" not in o:
        return False, "no ffmpeg on %s" % remote["name"]
    rc, home, _e = rf.run_ssh(remote, "echo $HOME")
    home = home.strip()
    name = os.path.basename(out)
    direct = None
    omount = mount_of(os.path.dirname(out))
    if mount and omount and omount[0] == mount[0] and omount[2] == mount[2]:
        d = remote_path_of(remote, mount, os.path.dirname(out))
        if d:
            direct = "%s/%s" % (d, name)
    tmpdir = "%s/%s" % (home, REMOTE_TMP)
    if direct is None:
        rf.run_ssh(remote, "mkdir -p %s" % rf.rq(tmpdir))
    rout = direct or "%s/%s" % (tmpdir, name)

    def runner(cmd):
        return ["ssh"] + rf.SSH_OPTS + [rf.target_of(remote),
                                         rf.REMOTE_PATH + " ".join(shlex.quote(c) for c in cmd)]
    status("on %s" % remote["name"])
    ok, msg = make_proxy_file(rpath, rout, w, h, fps, duration, on_progress, should_stop,
                              runner, remote)
    if not ok:
        rf.run_ssh(remote, "rm -f %s %s" % (rf.rq(rout), rf.rq(rout[:-4] + PART_SUFFIX)))
        return False, msg
    if direct:
        return (True, out) if os.path.isfile(out) else (False, "the proxy did not appear on the share")
    status("copying the proxy from %s" % remote["name"])
    part = out[:-4] + PART_SUFFIX
    cp = ["rsync", "-a", "--partial", "-e", "ssh " + " ".join(rf.SSH_OPTS),
          "%s:%s" % (rf.target_of(remote), rout), part]
    r = subprocess.run(cp, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    rf.run_ssh(remote, "rm -f %s" % rf.rq(rout))
    if should_stop():
        _remove(part)
        return False, "cancelled"
    if r.returncode != 0 or not os.path.isfile(part):
        _remove(part)
        return False, "could not copy the proxy: %s" % r.stderr.decode("utf-8", "replace")[-200:]
    os.replace(part, out)
    return True, out


# ---------------------------------------------------------------- what was decided

# One row per footage in the project database: state is none (checked, no proxy
# needed), queued (wanted, not finished: a job interrupted by quitting stays so
# and is picked up again at the next open), done or failed. Undo does not touch it.
def _state_conn(db):
    conn = sqlite3.connect(db, timeout=30)
    conn.execute("CREATE TABLE IF NOT EXISTS AutoProxy ("
                 "footage_id INTEGER PRIMARY KEY, state TEXT, checked_at REAL, "
                 "file_size INTEGER, file_mtime REAL, note TEXT)")
    return conn


def set_state(db, fid, state, path=None, note=""):
    try:
        size, mtime = None, None
        if path and os.path.isfile(path):
            st = os.stat(path)
            size, mtime = st.st_size, st.st_mtime
        conn = _state_conn(db)
        try:
            conn.execute("INSERT OR REPLACE INTO AutoProxy VALUES (?, ?, ?, ?, ?, ?)",
                         (int(fid), state, time.time(), size, mtime, (note or "")[:300]))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        print("auto proxy: state not saved: %s" % e)


def _states(db):
    # {footage_id: (state, checked_at, file_size, file_mtime)}
    try:
        conn = _state_conn(db)
        try:
            return {r[0]: r[1:] for r in conn.execute(
                "SELECT footage_id, state, checked_at, file_size, file_mtime FROM AutoProxy")}
        finally:
            conn.close()
    except Exception:
        return {}


def _worth_checking(state, path):
    # False when the last check still stands: same file, checked recently
    if not state:
        return True
    st, at, fsize, fmtime = state
    try:
        stat = os.stat(path)
    except OSError:
        return False                                   # offline: nothing to do now
    age = time.time() - (at or 0)
    if st == "done":
        return False
    if st == "none":
        return not (stat.st_size == fsize and abs(stat.st_mtime - (fmtime or 0)) < 1
                    and age < STATE_RECHECK)
    if st == "failed":
        return age >= FAILED_RECHECK
    return True                                        # queued / running: interrupted


# ---------------------------------------------------------------- the queue

def _make_state():
    lock = threading.Lock()
    return {"lock": lock, "cond": threading.Condition(lock), "todo": [], "ready": [],
            "seen": set(), "busy": set(), "local_active": 0, "jobs": {}, "parts": set(),
            "threads": [], "gen": 0, "bridge": None, "last_msg": 0.0, "next_id": 0}


_S = _make_state()

_AWAKE = {"proc": None}


def _keep_awake(on):
    # While proxies are being made the Mac must not go to sleep: a sleep stops
    # the encode and the network drive it reads is let go (an encode that was
    # 75% done ended that way). -i holds off idle sleep, but not the
    # "Maintenance Sleep" that ends a dark wake (a Mac that slept while nobody
    # was there wakes now and then, and is put back to sleep): -s (on AC power,
    # which is where a long encode runs) does. The display may still sleep.
    # -w makes it end when this app does. Lock held.
    if sys.platform != "darwin":
        return
    p = _AWAKE["proc"]
    if on:
        if p is None or p.poll() is not None:
            try:
                _AWAKE["proc"] = subprocess.Popen(
                    ["/usr/bin/caffeinate", "-i", "-s", "-w", str(os.getpid())],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL)
            except OSError:
                _AWAKE["proc"] = None
    elif p is not None:
        _AWAKE["proc"] = None
        try:
            p.terminate()
        except OSError:
            pass


def _bridge():
    # a QObject living in the GUI thread: its signals carry messages and the
    # finish step (which touches widgets) to it
    if _S["bridge"] is None:
        from PySide6.QtCore import QObject, QThread, Signal
        from PySide6.QtWidgets import QApplication

        class Bridge(QObject):
            message = Signal(str)
            finished = Signal(str, int, str)

        b = Bridge()
        app = QApplication.instance()
        if app is not None and QThread.currentThread() is not app.thread():
            b.moveToThread(app.thread())
        b.finished.connect(_finish_in_gui)
        _S["bridge"] = b
    return _S["bridge"]


def connect_status(callback):
    # callback(text) is called in the GUI thread with progress lines
    _bridge().message.connect(callback)


def _say(text):
    try:
        _bridge().message.emit(text)
    except Exception:
        pass


def _report(force=False):
    # one status line for all the proxies in progress
    now = time.time()
    with _S["lock"]:
        if not force and now - _S["last_msg"] < 1.5:
            return
        _S["last_msg"] = now
        jobs = list(_S["jobs"].values())
        waiting = len(_S["todo"]) + len(_S["ready"])
    if not jobs:
        return
    if len(jobs) == 1:
        j = jobs[0]
        text = "Making proxy of %s %s: %d%%" % (j["name"], j["where"], int(j["frac"] * 100))
    else:
        text = "Making %d proxies: %s" % (len(jobs), ", ".join(
            "%s %d%%" % (j["name"], int(j["frac"] * 100)) for j in jobs[:3]))
    if waiting:
        text += " (%d waiting)" % waiting
    _say(text)


def _ensure_threads():
    # caller holds the lock; the planner and the workers start on first use
    alive = [t for t in _S["threads"] if t.is_alive()]
    if len(alive) >= 1 + MAX_PARALLEL:
        return
    _bridge()
    _S["threads"] = alive
    if not any(t.name == "auto-proxy-plan" for t in alive):
        t = threading.Thread(target=_planner, name="auto-proxy-plan", daemon=True)
        _S["threads"].append(t)
        t.start()
    have = sum(1 for t in alive if t.name == "auto-proxy-run")
    for _ in range(MAX_PARALLEL - have):
        t = threading.Thread(target=_runner, name="auto-proxy-run", daemon=True)
        _S["threads"].append(t)
        t.start()


def schedule(project_db, footage_id):
    # Queue a footage for a proxy if it needs one. Returns at once.
    if not enabled():
        return
    key = (os.path.abspath(project_db), int(footage_id))
    with _S["cond"]:
        if key in _S["seen"]:
            return
        _S["seen"].add(key)
        _S["todo"].append(key)
        _ensure_threads()
        _S["cond"].notify_all()


def scan_project(project_db):
    # At project open: queue the footage that has no proxy and has not been
    # checked lately (new, interrupted, failed long enough ago). Footage the
    # timeline uses goes first. Runs in a thread: it touches the drives.
    if not project_db or not enabled():
        return
    _bridge()                                          # made here, in the GUI thread
    threading.Thread(target=_scan, args=(project_db,), name="auto-proxy-scan",
                     daemon=True).start()


def _scan(db):
    try:
        from proxy_manager import get_proxy_path, is_video_path
        conn = sqlite3.connect(db, timeout=30)
        try:
            rows = conn.execute(
                "SELECT f.id, f.original_path, f.width, f.height FROM footage f").fetchall()
            used = dict(conn.execute(
                "SELECT footage_id, COUNT(*) FROM clips GROUP BY footage_id").fetchall())
            have = {r[0] for r in conn.execute(
                "SELECT footage_id FROM Proxies WHERE percentage = ?", (AUTO_PERCENT,))}
        finally:
            conn.close()
        _clean_parts(get_proxy_path(db))
        states = _states(db)
        todo = []
        for fid, path, w, h in rows:
            if fid in have or not path or not is_video_path(path) or not (w and h):
                continue
            if _worth_checking(states.get(fid), path):
                todo.append((used.get(fid, 0), fid))
        for _n, fid in sorted(todo, key=lambda t: -t[0]):
            schedule(db, fid)
        if todo:
            print("auto proxy: %d footage to check at project open" % len(todo))
    except Exception as e:
        print("auto proxy: project scan failed: %s" % e)


def _clean_parts(proxy_dir):
    # half-written proxies of an interrupted run (never used: they are not rows)
    try:
        now = time.time()
        for name in os.listdir(proxy_dir):
            if not name.endswith(PART_SUFFIX):
                continue
            path = os.path.join(proxy_dir, name)
            with _S["lock"]:
                if path in _S["parts"]:
                    continue
            if now - os.path.getmtime(path) > STALE_PART_SECONDS:
                _remove(path)
    except OSError:
        pass


def cancel_all():
    with _S["cond"]:
        _S["gen"] += 1
        _S["todo"].clear()
        _S["ready"].clear()
        _S["seen"].clear()
        _S["cond"].notify_all()
    _stop_all()


# ---- stage 1: decide, and choose where the work runs (one thread)

def _planner():
    while True:
        with _S["cond"]:
            while not _S["todo"]:
                _S["cond"].wait()
            db, fid = _S["todo"].pop(0)
            gen = _S["gen"]
        try:
            plan = _plan(db, fid)
        except Exception as e:
            print("auto proxy: %s" % e)
            plan = None
            set_state(db, fid, "failed", note=str(e))
        with _S["cond"]:
            if plan is not None and gen == _S["gen"]:
                _S["ready"].append(plan)
            else:
                _S["seen"].discard((db, fid))
            _S["cond"].notify_all()


def _plan(db, fid):
    row = _footage_row(db, fid)
    if not row or not os.path.isfile(row[0] or ""):
        return None
    src, size, dur, w, h, fps = row
    name = os.path.basename(src)
    need, why = decide(db, fid)
    print("auto proxy: %s: %s -> %s" % (name, why, "proxy" if need else "none"))
    if not need:
        if why != "has a proxy":
            set_state(db, fid, "none", src, why)
        return None
    set_state(db, fid, "queued", src, why)
    from proxy_manager import get_proxy_path, scaled_size, video_proxy_path
    pw, ph = scaled_size(w, h, AUTO_PERCENT)
    proxy_dir = get_proxy_path(db)
    os.makedirs(proxy_dir, exist_ok=True)
    out = video_proxy_path(proxy_dir, src, AUTO_PERCENT)
    plan = {"db": db, "fid": int(fid), "src": src, "name": name, "fps": fps, "dur": dur,
            "pw": pw, "ph": ph, "out": out, "mount": mount_of(src), "remote": None,
            "rpath": None, "key": None}
    mount = plan["mount"]
    if mount and mount[1].lower() in NETWORK_TYPES:
        host, share = server_of(mount)
        remote = find_machine(host) if host else None
        if remote is not None:
            rpath = remote_path_of(remote, mount, src, os.path.getsize(src))
            if not rpath and _LAST_ERR[0] == "denied":
                _say("%s cannot read that drive over ssh. On a Mac: System Settings > Privacy "
                     "& Security > Full Disk Access > add /usr/libexec/sshd-keygen-wrapper "
                     "there. Reading the file here instead." % remote["name"])
                print("auto proxy: %s denied reading the share over ssh (macOS privacy)"
                      % remote["name"])
            if rpath:
                plan["remote"], plan["rpath"] = remote, rpath
    _set_key(plan)
    return plan


def _set_key(plan):
    # what the job occupies: a whole remote machine, or the drive it reads here
    # (two reads of one slow drive only slow each other down)
    if plan["remote"] is not None:
        plan["key"] = ("machine", plan["remote"]["name"])
    else:
        m = plan["mount"]
        plan["key"] = ("drive", m[2] if m else "local")


# ---- stage 2: encode (up to MAX_PARALLEL threads)

def _take():
    # the first ready job whose machine / drive is free; marks it busy. Lock held.
    for i, plan in enumerate(_S["ready"]):
        local = plan["remote"] is None
        if plan["key"] in _S["busy"] or (local and _S["local_active"] >= MAX_LOCAL):
            continue
        _S["ready"].pop(i)
        _S["busy"].add(plan["key"])
        if local:
            _S["local_active"] += 1
        return plan
    return None


def _runner():
    while True:
        with _S["cond"]:
            plan = _take()
            while plan is None:
                _S["cond"].wait()
                plan = _take()
            gen = _S["gen"]
            _S["next_id"] += 1
            jid = _S["next_id"]
            _S["jobs"][jid] = {"name": plan["name"], "where": "", "frac": 0.0}
            _keep_awake(True)
            took_local, took_key = plan["remote"] is None, plan["key"]
        again = False
        try:
            again = _run_plan(plan, jid, gen)
        except Exception as e:
            print("auto proxy: %s" % e)
            _say("Proxy not made: %s" % e)
            set_state(plan["db"], plan["fid"], "failed", plan["src"], str(e))
        finally:
            with _S["cond"]:
                _S["jobs"].pop(jid, None)
                if not _S["jobs"]:
                    _keep_awake(False)
                _S["busy"].discard(took_key)
                if took_local:
                    _S["local_active"] -= 1
                if again and gen == _S["gen"]:
                    _set_key(plan)
                    _S["ready"].append(plan)           # redone here
                else:
                    _S["seen"].discard((plan["db"], plan["fid"]))
                _S["cond"].notify_all()


def _run_plan(plan, jid, gen):
    # Returns True when the job must be queued again (the other machine failed;
    # it now runs here).
    db, fid, src, out, name = plan["db"], plan["fid"], plan["src"], plan["out"], plan["name"]
    job = _S["jobs"][jid]
    t0 = time.time()

    def status(text):
        job["where"] = text
        _report(True)

    def progress(frac):
        job["frac"] = frac
        _report()

    def stop():
        return _S["gen"] != gen

    part = out[:-4] + PART_SUFFIX
    ok, msg = False, ""
    if plan["remote"] is not None:
        remote = plan["remote"]
        status("on %s" % remote["name"])
        ok, msg = _encode_on_machine(remote, plan["rpath"], src, out, plan["pw"], plan["ph"],
                                     plan["fps"], plan["dur"], progress, stop, status,
                                     plan["mount"])
        if not ok and msg != "cancelled":
            print("auto proxy: %s failed (%s); doing it here" % (remote["name"], msg))
            plan["remote"] = None
            return True
    else:
        status("here (reading the file once)")
        with _S["lock"]:
            _S["parts"].add(part)
        try:
            ok, msg = make_proxy_file(src, out, plan["pw"], plan["ph"], plan["fps"],
                                      plan["dur"], progress, stop)
        finally:
            with _S["lock"]:
                _S["parts"].discard(part)
    if not ok:
        if msg == "cancelled":
            return False                               # stays "queued" for the next open
        print("auto proxy failed: %s" % msg)
        _say("Proxy of %s failed: %s" % (name, msg.splitlines()[0][:120]))
        set_state(db, fid, "failed", src, msg)
        return False
    from proxy_manager import probe_rate_frames, save_proxy_row
    pfps, pframes = probe_rate_frames(out)
    save_proxy_row(db, fid, out, AUTO_PERCENT, "normal", pfps, pframes,
                   float(plan["fps"]) if plan["fps"] else None)
    set_state(db, fid, "done", src)
    print("auto proxy: %s done in %.0fs" % (os.path.basename(out), time.time() - t0))
    _bridge().finished.emit(db, int(fid), out)
    return False


def _finish_in_gui(db, fid, out):
    # in the GUI thread: the clips of this footage use the proxy, timelines reload
    try:
        import proxy_manager as pm
        pm.set_default_after_generate(db, fid, AUTO_PERCENT, True, out)
        pm.set_all_clips_proxy(db, fid, AUTO_PERCENT)
        pm.refresh_open_timelines(db, "Proxy ready")
    except Exception as e:
        print("auto proxy: could not apply the proxy: %s" % e)
    _say("Proxy ready: %s" % os.path.basename(out))
