#!/usr/bin/env python3
"""Build a small project for testing renders (split render, benchmarks).

    python tools/make_test_project.py FOLDER [--seconds 20] [--4k]

Makes FOLDER/Test.db with one 1920x1080 / 30 fps sequence: a clip on video
track 1 (3840x2160 with --4k, else 1080p, shown scaled), a 1080p clip on
video track 2, a title on a text track and a tone on an audio track. The
media (ffmpeg testsrc2, a sine) goes in FOLDER/media. Prints the .db path.
"""
import os
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

FPS = 30


def ff(*args):
    subprocess.check_call(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"] + list(args))


def build(folder, seconds=20, big=False):
    folder = os.path.abspath(folder)
    media = os.path.join(folder, "media")
    os.makedirs(media, exist_ok=True)
    n = int(seconds * FPS)
    w1, h1 = (3840, 2160) if big else (1920, 1080)
    a = os.path.join(media, "main.mp4")
    b = os.path.join(media, "overlay.mp4")
    t = os.path.join(media, "tone.wav")
    ff("-f", "lavfi", "-i", "testsrc2=size=%dx%d:rate=%d:duration=%d" % (w1, h1, FPS, seconds),
       "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-pix_fmt", "yuv420p", a)
    ff("-f", "lavfi", "-i", "smptebars=size=1920x1080:rate=%d:duration=%d" % (FPS, seconds),
       "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-pix_fmt", "yuv420p", b)
    ff("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=%d" % seconds, t)

    import new_project
    db = os.path.join(folder, "Test.db")
    if os.path.exists(db):
        os.remove(db)
    new_project.create_project_db(db)
    c = sqlite3.connect(db)
    cur = c.cursor()
    cur.execute("INSERT INTO sequences (name, width, height, fps) VALUES ('Seq 1', 1920, 1080, ?)",
                (FPS,))
    seq = cur.lastrowid

    def footage(path, kind, w=None, h=None, has_audio=0):
        cur.execute("INSERT INTO footage (original_path, filename, duration, width, height, fps, "
                    "has_audio, size_bytes, file_type) VALUES (?,?,?,?,?,?,?,?,?)",
                    (path, os.path.basename(path), float(seconds), w, h, float(FPS),
                     has_audio, os.path.getsize(path), kind))
        return cur.lastrowid

    def track(name, kind, order):
        cur.execute("INSERT INTO tracks (sequence_id, name, track_type, sort_order, language) "
                    "VALUES (?,?,?,?,'')", (seq, name, kind, order))
        return cur.lastrowid

    def clip(tid, fid, start, length, fit=None):
        cur.execute("INSERT INTO clips (track_id, footage_id, start_frame, length_frames, "
                    "in_frame, fit_percent) VALUES (?,?,?,?,0,?)", (tid, fid, start, length, fit))
        return cur.lastrowid

    t_text = track("Text 1", "text", 0)
    t_v2 = track("Video 2", "video", 1)
    t_v1 = track("Video 1", "video", 2)
    t_a1 = track("Audio 1", "audio", 3)
    fa = footage(a, "video", w1, h1)
    fb = footage(b, "video", 1920, 1080)
    ft = footage(t, "audio", has_audio=1)
    clip(t_v1, fa, 0, n, fit=(100.0 * 1920 / w1) if big else None)
    clip(t_v2, fb, n // 4, n // 2)
    clip(t_a1, ft, 0, n)
    cur.execute("INSERT INTO text_clips (sequence_id, track_id, start_frame, length_frames, text, "
                "font_size, x, y) VALUES (?,?,?,?,?,?,?,?)",
                (seq, t_text, FPS, 4 * FPS, "Split render test", 120, 960, 540))
    c.commit()
    c.close()
    return db, seq


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    if not args:
        sys.exit(__doc__)
    secs = 20
    if "--seconds" in sys.argv:
        secs = int(sys.argv[sys.argv.index("--seconds") + 1])
        args = [x for x in args if x != str(secs)]
    path, seq = build(args[0], secs, "--4k" in sys.argv)
    print(path, "sequence", seq)
