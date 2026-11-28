# build_info.py
# Which build is this, and is it current? packaging/build_app.sh writes
# build_info.json (write()) into the app: the commit and branch it was built
# from, the time, the files that were changed but not committed, and a
# fingerprint of the .py source files. Help > About and the status bar use
# status() to tell three things apart:
#   restart  a newer build has been installed over the one that is running
#            (the running copy keeps the code it started with)
#   rebuild  the source folder it was built from has changed since the build
#   ok       it is the newest build of that source (or there is no source
#            folder on this Mac to compare with)
# Run from source (python project_manager.py) nothing is stored: the state of
# the source folder is read live. ASCII only.

import hashlib
import json
import os
import subprocess
import sys
import time

FILE = "build_info.json"
# changed by every build itself: not "uncommitted work"
_IGNORE_CHANGES = ("assets/FLAVE.icns", "assets/FLAVE.png", FILE)
HERE = os.path.dirname(os.path.abspath(__file__))


def frozen():
    return bool(getattr(sys, "frozen", False))


def source_files(folder):
    try:
        return sorted(n for n in os.listdir(folder) if n.endswith(".py"))
    except OSError:
        return []


def fingerprint(folder):
    # 12 hex digits over the names and bytes of the folder's .py files; any
    # edit to the code changes it
    h = hashlib.sha256()
    names = source_files(folder)
    if not names:
        return ""
    for n in names:
        try:
            with open(os.path.join(folder, n), "rb") as f:
                data = f.read()
        except OSError:
            continue
        h.update(n.encode("utf-8", "replace") + b"\0" + data + b"\0")
    return h.hexdigest()[:12]


def _git(folder, *args, **kw):
    # stdout, stripped (kw strip=False keeps a leading space: status lines)
    try:
        r = subprocess.run(["git", "-C", folder] + list(args), capture_output=True,
                           text=True, timeout=8)
        if r.returncode != 0:
            return ""
        return r.stdout.strip() if kw.get("strip", True) else r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def collect(folder=None):
    # The facts about the source folder, now
    folder = os.path.abspath(folder or HERE)
    try:
        from version import APP_NAME, VERSION
    except Exception:
        APP_NAME, VERSION = "FLAVE for Mac", ""
    changes = []
    for line in _git(folder, "status", "--porcelain", "-uall", strip=False).splitlines():
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if path and path not in _IGNORE_CHANGES:
            changes.append(path)
    now = time.time()
    return {
        "app": APP_NAME,
        "version": VERSION,
        "built": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "built_epoch": int(now),
        "commit": _git(folder, "rev-parse", "--short", "HEAD"),
        "branch": _git(folder, "rev-parse", "--abbrev-ref", "HEAD"),
        "subject": _git(folder, "log", "-1", "--format=%s"),
        "commit_date": _git(folder, "log", "-1", "--format=%cd", "--date=format:%Y-%m-%d %H:%M"),
        "changes": changes,
        "fingerprint": fingerprint(folder),
        "source_dir": folder,
    }


def write(folder=None):
    # Called by packaging/build_app.sh before PyInstaller; the spec bundles it
    info = collect(folder)
    path = os.path.join(os.path.abspath(folder or HERE), FILE)
    with open(path, "w") as f:
        json.dump(info, f, indent=1)
    print("build info: %s%s, %d uncommitted change(s), source %s" % (
        info["commit"] or "no git", "+" if info["changes"] else "",
        len(info["changes"]), info["fingerprint"]))
    return path


def _read(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def installed():
    # build_info.json of the app as it is on disk now (None: not a built app)
    if not frozen():
        return None
    import app_paths
    return _read(app_paths.resource(FILE))


# the build this process started as (a replaced app on disk does not change it)
LAUNCH = installed()


def short(info):
    if not info:
        return "source"
    return "%s%s" % (info.get("commit") or "build", "+" if info.get("changes") else "")


def status():
    # {"state": ok / restart / rebuild / source, "info": the running build's
    # facts, "message": one sentence, "installed": the app on disk}
    if LAUNCH is None:
        live = collect(HERE)
        n = len(live["changes"])
        return {"state": "source", "info": live, "installed": None,
                "message": "Running from source%s." % (
                    " (%d file%s changed since the last commit)" % (n, "" if n == 1 else "s")
                    if n else ", no changes since the last commit")}
    now = installed()
    if now and (now.get("built_epoch") != LAUNCH.get("built_epoch")
                or now.get("fingerprint") != LAUNCH.get("fingerprint")):
        return {"state": "restart", "info": LAUNCH, "installed": now,
                "message": "A newer build (%s, built %s) is installed. Quit and reopen "
                           "FLAVE to use it." % (short(now), now.get("built", "?"))}
    src = LAUNCH.get("source_dir") or ""
    if src and os.path.isdir(src) and source_files(src):
        if fingerprint(src) != LAUNCH.get("fingerprint"):
            return {"state": "rebuild", "info": LAUNCH, "installed": now,
                    "message": "The source in %s has changed since this build. Run "
                               "packaging/build_app.sh and install the new app." % src}
        return {"state": "ok", "info": LAUNCH, "installed": now,
                "message": "This is the newest build of the source in %s." % src}
    return {"state": "ok", "info": LAUNCH, "installed": now,
            "message": "No source folder on this Mac to compare with."}
