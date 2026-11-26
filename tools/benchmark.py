#!/usr/bin/env python3
"""FLAVE for Mac benchmark: the same test on every Mac, results to JSON.

    python tools/benchmark.py                 run, write benchmarks/<host>.json
    python tools/benchmark.py --quick         shorter run (about a minute)
    python tools/benchmark.py compare A.json B.json

Needs only ffmpeg on PATH and the project's venv (numpy). Each stage uses the
app's own code where it can (blend_layer, build_ffmpeg_cmd), so the numbers
track what a render does. Close other apps first and keep the Mac on power;
the median of several runs is reported.
"""
import json
import os
import platform
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.setdefault("FLAVE_BACKEND", "cpu")

import numpy as np  # noqa: E402

QUICK = "--quick" in sys.argv


def sh(cmd):
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return ""


def sysctl(name):
    return sh(["sysctl", "-n", name])


def system_info():
    hw = sh(["system_profiler", "SPHardwareDataType"])

    def pick(key):
        m = re.search(r"^\s*%s:\s*(.+)$" % key, hw, re.M)
        return m.group(1).strip() if m else ""
    ff = sh(["ffmpeg", "-version"]).splitlines()[:1]
    return {
        "host": socket.gethostname().split(".")[0],
        "model": pick("Model Name") or pick("Model Identifier"),
        "chip": sysctl("machdep.cpu.brand_string") or pick("Chip"),
        "arch": platform.machine(),
        "cores": int(sysctl("hw.ncpu") or 0),
        "ram_gb": round(int(sysctl("hw.memsize") or 0) / 2 ** 30),
        "macos": platform.mac_ver()[0],
        "python": platform.python_version(),
        "numpy": np.__version__,
        "ffmpeg": ff[0] if ff else "missing",
        "power": "battery" if "Battery Power" in sh(["pmset", "-g", "batt"]) else "ac",
        "quick": QUICK,
    }


def median_of(fn, runs):
    return statistics.median([fn() for _ in range(runs)])


# --- stages ------------------------------------------------------------

def bench_memory():
    # memory bandwidth, one thread, numpy copy of 1 GiB (read + write)
    a = np.ones(2 ** 30 // 8, dtype=np.float64)
    b = np.empty_like(a)

    def once():
        t = time.perf_counter()
        np.copyto(b, a)
        return 2 * a.nbytes / (time.perf_counter() - t) / 1e9
    return {"copy_GBps": round(median_of(once, 5), 1)}


def make_source(path, w, h, secs, fps=30):
    # the same synthetic clip on every machine (testsrc2 is deterministic)
    subprocess.check_call(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
         "testsrc2=size=%dx%d:rate=%d:duration=%d" % (w, h, fps, secs),
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path])


def bench_decode(src, w, h, frames, scale_to=None):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", src]
    ow, oh = w, h
    if scale_to:
        ow, oh = scale_to
        cmd += ["-vf", "scale=%d:%d" % scale_to]
    cmd += ["-frames:v", str(frames), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    fb = ow * oh * 3
    t = time.perf_counter()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = 0
    while len(p.stdout.read(fb)) == fb:
        n += 1
    p.wait()
    return n / (time.perf_counter() - t)


def bench_composite(W, H, src_w, src_h, runs):
    import cpu_compositor as cc
    rng = np.random.default_rng(1)
    src = rng.integers(0, 255, (src_h, src_w, 3), dtype=np.uint8)
    cases = {
        "1:1 opaque": dict(scale=100, orig_size=(src_w, src_h)),
        "scaled+opacity": dict(scale=50, pos_dx=40, pos_dy=-30,
                               orig_size=(src_w, src_h), opacity=0.7),
        "rotate+crop+colour": dict(scale=60, orig_size=(src_w, src_h), rotate=7.0,
                                   crop_x=20, crop_y=10, brightness=0.05, contrast=1.1),
    }
    out = {}
    for name, kw in cases.items():
        dst = np.zeros((H, W, 3), dtype=np.uint8)
        cc.blend_layer(dst, src, **kw)                       # warm up

        def once(kw=kw, dst=dst):
            t = time.perf_counter()
            cc.blend_layer(dst, src, **kw)
            return (time.perf_counter() - t) * 1000
        out[name + " ms"] = round(median_of(once, runs), 1)
    return out


def encoder_available(name):
    return name in sh(["ffmpeg", "-hide_banner", "-encoders"])


def raw_frames(w, h, n):
    # moving content so the encoder has real work
    rng = np.random.default_rng(2)
    base = rng.integers(0, 255, (h, w, 3), dtype=np.uint8) // 4
    base = (base + np.linspace(0, 190, w, dtype=np.uint8)[None, :, None]).astype(np.uint8)
    return [np.roll(base, i * 7, axis=1).tobytes() for i in range(n)]


def bench_encode(encoder, w, h, frames, mbps):
    import render_manager as rm
    data = raw_frames(w, h, 24)
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "o.mp4")
        cmd = rm.build_ffmpeg_cmd(out, w, h, 30, encoder, 30, mbps, mbps * 2, True)
        t = time.perf_counter()
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        for i in range(frames):
            p.stdin.write(data[i % len(data)])
        p.stdin.close()
        p.wait()
        return frames / (time.perf_counter() - t)


def bench_render(src, encoder, W, H, frames, mbps, chunk=8):
    # a render in miniature, like render_manager's loop: decode the 4K source,
    # composite two layers per frame in chunks, pipe to the encoder
    import cpu_compositor as cc
    import render_manager as rm
    sw, sh_ = 3840, 2160
    fb = sw * sh_ * 3
    dec = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", src, "-frames:v", str(frames),
         "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], stdout=subprocess.PIPE)
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "o.mp4")
        enc = subprocess.Popen(
            rm.build_ffmpeg_cmd(out, W, H, 30, encoder, 30, mbps, mbps * 2, True),
            stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        t0 = time.perf_counter()
        t_dec = t_comp = t_pipe = 0.0
        done = 0
        while done < frames:
            batch = []
            a = time.perf_counter()
            for _ in range(min(chunk, frames - done)):
                buf = dec.stdout.read(fb)
                if len(buf) < fb:
                    break
                batch.append(np.frombuffer(buf, np.uint8).reshape(sh_, sw, 3))
            t_dec += time.perf_counter() - a
            if not batch:
                break
            b = time.perf_counter()
            raws = []
            for s in batch:
                dst = np.zeros((H, W, 3), dtype=np.uint8)
                cc.blend_layer(dst, s, scale=100.0 * W / sw, orig_size=(sw, sh_))
                cc.blend_layer(dst, s, scale=30.0 * W / sw, pos_dx=W // 4, pos_dy=H // 4,
                               orig_size=(sw, sh_), opacity=0.8)
                raws.append(dst.tobytes())
            c = time.perf_counter()
            t_comp += c - b
            for r in raws:
                enc.stdin.write(r)
            t_pipe += time.perf_counter() - c
            done += len(batch)
        enc.stdin.close()
        enc.wait()
        dec.wait()
        el = time.perf_counter() - t0
    return {"fps": round(done / el, 1), "decode ms/f": round(1000 * t_dec / done, 1),
            "composite ms/f": round(1000 * t_comp / done, 1),
            "pipe ms/f": round(1000 * t_pipe / done, 1)}


def run():
    info = system_info()
    print("FLAVE benchmark on %(host)s: %(chip)s, %(cores)d threads, %(ram_gb)d GB, %(arch)s"
          % info)
    if info["ffmpeg"] == "missing":
        sys.exit("ffmpeg not found on PATH")
    res = {"info": info}
    runs = 3 if QUICK else 7
    nfr = 90 if QUICK else 240

    def stage(name, fn):
        print("  %-34s" % name, end="", flush=True)
        t = time.perf_counter()
        res[name] = fn()
        print(json.dumps(res[name]), "(%.0fs)" % (time.perf_counter() - t), flush=True)

    stage("memory", bench_memory)
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "src4k.mp4")
        make_source(src, 3840, 2160, 10 if QUICK else 12)
        stage("decode 4K fps", lambda: {
            "native": round(bench_decode(src, 3840, 2160, 300), 1),
            "to 1080p": round(bench_decode(src, 3840, 2160, 300, (1920, 1080)), 1)})
        stage("composite 1080p", lambda: bench_composite(1920, 1080, 3840, 2160, runs))
        stage("composite 4K", lambda: bench_composite(3840, 2160, 3840, 2160, runs))
        encs = [e for e in ("h264_videotoolbox", "hevc_videotoolbox", "libx264", "libx265")
                if encoder_available(e)]
        for e in encs:
            stage("encode 1080p " + e,
                  lambda e=e: {"fps": round(bench_encode(e, 1920, 1080, nfr, 20), 1)})
            stage("encode 4K " + e,
                  lambda e=e: {"fps": round(bench_encode(e, 3840, 2160, nfr // 2, 50), 1)})
        for e in [x for x in ("hevc_videotoolbox", "libx264") if x in encs]:
            stage("render 1080p " + e, lambda e=e: bench_render(
                src, e, 1920, 1080, 120 if QUICK else 240, 20))
            stage("render 4K " + e, lambda e=e: bench_render(
                src, e, 3840, 2160, 60 if QUICK else 120, 50))
    out_dir = os.path.join(ROOT, "benchmarks")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "%s.json" % info["host"])
    with open(path, "w") as f:
        json.dump(res, f, indent=2)
    print("saved", path)


def flat(res):
    rows = {}
    for stage, vals in res.items():
        if stage != "info":
            for k, v in vals.items():
                rows["%s / %s" % (stage, k)] = v
    return rows


def compare(pa, pb):
    a, b = [json.load(open(p)) for p in (pa, pb)]
    for tag, r in (("A", a), ("B", b)):
        i = r["info"]
        print("%s = %s: %s, %d GB, %s" % (tag, i["host"], i["chip"], i["ram_gb"], i["arch"]))
    fa, fb = flat(a), flat(b)
    print("\n%-58s %9s %9s %8s" % ("", "A", "B", "A vs B"))
    for k in fa:
        if k in fb and fa[k] and fb[k]:
            lower_better = k.split(" / ")[-1].endswith("ms") or "ms/f" in k
            r = fb[k] / fa[k] if lower_better else fa[k] / fb[k]
            print("%-58s %9s %9s %7.2fx" % (k, fa[k], fb[k], r))
    print("\nAbove 1.00x means A is faster.")


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    if len(args) == 3 and args[0] == "compare":
        compare(args[1], args[2])
    else:
        run()
