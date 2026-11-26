# render_worker.py
# One worker of a split render (render_farm.py). It loads a render package (the
# timeline snapshot and the render settings, saved by the app), opens the
# project database and renders video-only segments on request, on this Mac or
# on another one over ssh. No window is shown.
#
#   python render_worker.py --package P.pkl --db Project.db [--map map.json]
#
# Talks over stdin / stdout, one line each way (stdout carries only these):
#   in   PROBE <out>                    encode a short test clip to <out> with the
#                                       job's encoder; the coordinator checks
#                                       that clips of different machines join
#   in   SEG <n> <start> <count> <out>  render frames start .. start+count-1
#   in   QUIT                           (end of input does the same)
#   out  READY | PROBE <hash> | PROG <n> <done> <count> | DONE <n> <1|0> <text>
# Text is base64 so it stays on one line. Closing stdin (the ssh link or the
# app went away) cancels the segment in progress and exits. ASCII only.

import base64
import os
import pickle
import sys
import threading

os.environ.setdefault("FLAVE_BACKEND", "cpu")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_OUT = sys.stdout
_OUT_LOCK = threading.Lock()


def emit(*parts):
    with _OUT_LOCK:
        _OUT.write(" ".join(str(p) for p in parts) + "\n")
        _OUT.flush()


def _b64(text):
    return base64.b64encode(str(text).encode("utf-8", "replace")).decode("ascii")


def _argval(argv, name):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def apply_path_map(db_path, snapshot, mapping):
    # mapping {local path: path on this machine}. The database copy is
    # rewritten in place; the snapshot's proxy paths (snapshot[6]) are mapped
    # too. Returns the snapshot.
    if not mapping:
        return snapshot
    import sqlite3
    conn = sqlite3.connect(db_path)
    try:
        for src, dst in mapping.items():
            conn.execute("UPDATE footage SET original_path = ? WHERE original_path = ?",
                         (dst, src))
        conn.commit()
    finally:
        conn.close()
    snap = list(snapshot)
    prox = snap[6] if len(snap) > 6 else None
    if isinstance(prox, dict):
        snap[6] = {k: (mapping.get(v, v) if isinstance(v, str) else v)
                   for k, v in prox.items()}
    return tuple(snap)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    global _OUT
    _OUT = sys.stdout
    sys.stdout = sys.stderr          # stray prints must not break the protocol
    import app_paths
    app_paths.ensure_tool_path()
    pkg_path, db = _argval(argv, "--package"), _argval(argv, "--db")
    map_path = _argval(argv, "--map")
    if not pkg_path or not db:
        sys.stderr.write("usage: render_worker.py --package P --db DB [--map FILE]\n")
        return 2
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])      # noqa: F841
    with open(pkg_path, "rb") as f:
        pkg = pickle.load(f)
    params, snapshot = dict(pkg["params"]), pkg["snapshot"]
    mapping = {}
    if map_path and os.path.isfile(map_path):
        import json
        with open(map_path, "r", encoding="utf-8") as f:
            mapping = json.load(f)
    snapshot = apply_path_map(db, snapshot, mapping)
    params["project_db"] = db
    from cpu_compositor import new_cpu_composer
    comp = new_cpu_composer(db, params["sequence_id"],
                            (params["width"], params["height"]))

    import queue
    import render_manager as rm
    import render_farm as rf
    cmds = queue.Queue()
    state = {"job": None, "quit": False}

    def reader():
        try:
            for line in sys.stdin:
                cmds.put(line.strip())
        except Exception:
            pass
        state["quit"] = True
        job = state["job"]
        if job is not None:
            job.cancel()
        cmds.put(None)
    threading.Thread(target=reader, name="stdin", daemon=True).start()

    def segment(n, start, count, out):
        p = dict(params)
        p.update(out_path=out, total_frames=int(count), start_frame=int(start),
                 mono_pcm=b"", captions_on=False, export_srt=False, captions=[],
                 languages=[], cuda=False)
        done = threading.Event()
        res = []

        def finished(ok, msg):
            res.append((bool(ok), str(msg)))
            done.set()
        job = rm.RenderJob(p, lambda frames: comp.frames_rgb(frames, snapshot), finished)
        job.on_progress = lambda d, t: emit("PROG", n, d, t) if d >= 0 else None
        state["job"] = job
        if state["quit"]:
            return
        job.start()
        done.wait()
        state["job"] = None
        ok, msg = res[0] if res else (False, "no result")
        emit("DONE", n, 1 if ok else 0, _b64(msg))

    def probe(out):
        try:
            emit("PROBE", rf.make_probe(params, out))
        except Exception as e:
            emit("PROBE", "error:" + _b64(e))

    emit("READY")
    while True:
        line = cmds.get()
        if line is None or line == "QUIT":
            break
        parts = line.split(" ", 4)
        if parts[0] == "PROBE" and len(parts) >= 2:
            probe(line.split(" ", 1)[1])
        elif parts[0] == "SEG" and len(parts) == 5:
            segment(int(parts[1]), int(parts[2]), int(parts[3]), parts[4])
    try:
        comp.close()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
