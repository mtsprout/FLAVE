#!/usr/bin/env bash
# prep_ubuntu_worker.sh: make an Ubuntu machine (26.04 LTS; 22.04 and later
# should do) a FLAVE render worker for the split render (render_farm.py).
#
#   bash prep_ubuntu_worker.sh [--idle-shutdown MINUTES] [--app-dir DIR]
#
# Run it on the worker, as the normal user (it uses sudo), or from a Mac with
# tools/setup_workers.sh, which also copies the code over. Safe to run again.
#
# It installs: Python 3 + venv, ffmpeg (with x264 / x265), rsync, fonts, the
# libraries Qt needs to draw text with no display, and a venv in
# DIR/.venv (default ~/projects/FLAVE/.venv) with PySide6, numpy, pillow. The
# FLAVE code itself is not installed here: it is copied to DIR by
# setup_workers.sh (rsync) so both sides run exactly the same files.
#
# --idle-shutdown MINUTES (default 120; 0 turns it off): a timer that stops
# this machine (shutdown -h; an EC2 instance then goes to "stopped" and stops
# billing for compute) when for that long there was no ssh login, no
# render_worker, no ffmpeg and no rsync. It is a guard against a forgotten
# instance, not part of the render.
set -euo pipefail

IDLE_MIN=120
APP_DIR="${FLAVE_APP_DIR:-$HOME/projects/FLAVE}"
while [ $# -gt 0 ]; do
  case "$1" in
    --idle-shutdown) IDLE_MIN="${2:?minutes needed}"; shift 2 ;;
    --app-dir) APP_DIR="${2:?folder needed}"; shift 2 ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

# ---- system
. /etc/os-release
[ "${ID:-}" = "ubuntu" ] || warn "this is ${PRETTY_NAME:-not Ubuntu}; the script is written for Ubuntu"
echo "machine: ${PRETTY_NAME:-?}, $(uname -m), $(nproc) vCPU, $(awk '/MemTotal/ {printf "%.0f", $2/1048576}' /proc/meminfo) GB RAM"

step "Installing packages"
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
$SUDO apt-get update -qq
# these must install
$SUDO apt-get install -y -qq python3 python3-venv python3-pip ffmpeg rsync \
  ca-certificates fontconfig
# these are wanted but a name may differ between releases: take what exists
OPTIONAL=(fonts-dejavu-core fonts-liberation2 fonts-noto-core
          libegl1 libgl1 libopengl0 libxkbcommon0 libdbus-1-3 libfontconfig1
          libfreetype6 libglib2.0-0t64 libglib2.0-0 htop)
have=()
for p in "${OPTIONAL[@]}"; do
  if apt-cache show "$p" >/dev/null 2>&1; then have+=("$p"); fi
done
$SUDO apt-get install -y -qq "${have[@]}"
$SUDO fc-cache -f >/dev/null 2>&1 || true

# ---- ffmpeg must have the software encoders (there is no VideoToolbox here)
# (capture first: grep -q closing the pipe early would fail under pipefail)
ENCODERS="$(ffmpeg -hide_banner -encoders 2>/dev/null || true)"
for enc in libx264 libx265; do
  if ! grep -q "$enc" <<<"$ENCODERS"; then
    echo "ffmpeg here has no $enc" >&2
    exit 1
  fi
done

# ---- Python environment
step "Python environment in $APP_DIR/.venv"
mkdir -p "$APP_DIR" "$HOME/.flave-farm"
if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
  python3 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/python" -m pip install --quiet --upgrade pip
"$APP_DIR/.venv/bin/python" -m pip install --quiet PySide6 numpy pillow
"$APP_DIR/.venv/bin/python" --version

# ---- idle guard
if [ "$IDLE_MIN" -gt 0 ]; then
  step "Idle guard: stop this machine after $IDLE_MIN minutes unused"
  echo "$IDLE_MIN" | $SUDO tee /etc/flave-idle-minutes >/dev/null
  $SUDO tee /usr/local/sbin/flave-idle-check >/dev/null <<'EOF'
#!/bin/bash
# Stops the machine after /etc/flave-idle-minutes of no ssh login, render_worker,
# ffmpeg or rsync. Run every 5 minutes by flave-idle.timer.
MIN=$(cat /etc/flave-idle-minutes 2>/dev/null || echo 0)
[ "$MIN" -gt 0 ] || exit 0
F=/run/flave-idle-since
busy=0
pgrep -f render_worker.py >/dev/null && busy=1
pgrep -x ffmpeg >/dev/null && busy=1
pgrep -x rsync >/dev/null && busy=1
[ -n "$(who)" ] && busy=1
ss -Htn state established '( sport = :22 )' | grep -q . && busy=1
now=$(date +%s)
if [ "$busy" = 1 ] || [ ! -f "$F" ]; then echo "$now" > "$F"; exit 0; fi
if [ $(( (now - $(cat "$F")) / 60 )) -ge "$MIN" ]; then
  logger -t flave-idle "idle for $MIN minutes: shutting down"
  shutdown -h now
fi
EOF
  $SUDO chmod 755 /usr/local/sbin/flave-idle-check
  $SUDO tee /etc/systemd/system/flave-idle.service >/dev/null <<'EOF'
[Unit]
Description=FLAVE idle check

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/flave-idle-check
EOF
  $SUDO tee /etc/systemd/system/flave-idle.timer >/dev/null <<'EOF'
[Unit]
Description=FLAVE idle check every 5 minutes

[Timer]
OnBootSec=5min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
EOF
  $SUDO systemctl daemon-reload
  $SUDO systemctl enable --now flave-idle.timer >/dev/null
else
  echo "(idle guard off: remember to stop this machine yourself)"
  $SUDO systemctl disable --now flave-idle.timer >/dev/null 2>&1 || true
fi

# ---- check that it all works
step "Checking"
"$APP_DIR/.venv/bin/python" - <<'PY'
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import numpy
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor, QFont, QImage, QPainter
app = QApplication([])
img = QImage(240, 60, QImage.Format_RGBA8888)
img.fill(QColor(0, 0, 0, 0))
p = QPainter(img)
p.setFont(QFont("Helvetica Neue", 24))
p.setPen(QColor("white"))
p.drawText(10, 40, "Title")
p.end()
inked = sum(1 for y in range(60) for x in range(240) if img.pixelColor(x, y).alpha() > 0)
print("Qt (no display) draws text: %d pixels" % inked)
sys.exit(0 if inked > 50 else 1)
PY
ffmpeg -hide_banner -loglevel error -f lavfi -i testsrc2=size=1920x1080:rate=30 -t 1 \
  -c:v libx264 -f null - && echo "ffmpeg libx264 encodes"
if [ -f "$APP_DIR/render_farm.py" ]; then
  (cd "$APP_DIR" && .venv/bin/python -c \
    "import render_farm; print('FLAVE code:', render_farm.compat_token())")
else
  echo "FLAVE code is not here yet: copy it with tools/setup_workers.sh (or rsync the .py files to $APP_DIR)"
fi

vcpu=$(nproc)
step "Ready"
cat <<EOF
In FLAVE (Render > Machines...) add this machine with:
  Host:         <this machine's address>
  User:         $(id -un)
  FLAVE folder: ~/projects/FLAVE
  Workers:      $(( vcpu / 4 > 0 ? vcpu / 4 : 1 ))   (about one per 4 vCPU; software encoding is heavy)
Until the Render panel can pick an encoder per machine, choose
"High quality (CPU)" as the Encoder for renders that use this machine.
EOF
