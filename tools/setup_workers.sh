#!/bin/bash
# setup_workers.sh: prepare Ubuntu machines as FLAVE render workers, from this Mac.
#
#   tools/setup_workers.sh [-i KEY.pem] [--idle-shutdown MINUTES] user@host [user@host ...]
#
# For each machine: copies and runs tools/prep_ubuntu_worker.sh (packages, ffmpeg,
# a Python environment), copies this Mac's FLAVE code (the top-level .py files,
# about 2 MB) to ~/projects/FLAVE, and checks that both sides run the same code.
# Run it again after changing the code here: the render refuses a machine whose
# code differs. Needs ssh access (an EC2 key pair, or ssh-copy-id'd keys).
#
# Example:  tools/setup_workers.sh -i ~/.ssh/aws-flave.pem ubuntu@3.91.10.20 ubuntu@54.12.9.8
set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
KEY=""
IDLE=120
HOSTS=()
usage() { sed -n '2,13p' "$0"; exit "${1:-2}"; }
while [ $# -gt 0 ]; do
  case "$1" in
    -i) KEY="$2"; shift 2 ;;
    --idle-shutdown) IDLE="$2"; shift 2 ;;
    -h|--help) usage 0 ;;
    -*) echo "unknown option: $1" >&2; usage ;;
    *) HOSTS+=("$1"); shift ;;
  esac
done
[ ${#HOSTS[@]} -gt 0 ] || usage

# accept-new: a machine seen for the first time is remembered, so the app's own
# ssh (which never asks questions) can reach it afterwards
SSH_OPTS="-o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 -o ServerAliveInterval=15"
[ -n "$KEY" ] && SSH_OPTS="$SSH_OPTS -i $KEY"

LOCAL_TOKEN=""
if [ -x "$ROOT/.venv/bin/python" ]; then
  LOCAL_TOKEN="$(cd "$ROOT" && .venv/bin/python -c 'import render_farm; print(render_farm.compat_token())' 2>/dev/null || true)"
fi
FAILED=()

for h in "${HOSTS[@]}"; do
  echo
  echo "################ $h"
  if ! ssh $SSH_OPTS "$h" 'mkdir -p ~/projects/FLAVE'; then
    echo "cannot reach $h over ssh"; FAILED+=("$h"); continue
  fi
  scp -q $SSH_OPTS "$ROOT/tools/prep_ubuntu_worker.sh" "${h}:prep_ubuntu_worker.sh"
  if ! ssh $SSH_OPTS "$h" "bash ~/prep_ubuntu_worker.sh --idle-shutdown $IDLE"; then
    echo "preparing $h failed (output above)"; FAILED+=("$h"); continue
  fi
  echo "==> Copying the FLAVE code"
  rsync -a --include='*.py' --exclude='*' -e "ssh $SSH_OPTS" "$ROOT/" "${h}:projects/FLAVE/"
  REMOTE_TOKEN="$(ssh $SSH_OPTS "$h" 'cd ~/projects/FLAVE && .venv/bin/python -c "import render_farm; print(render_farm.compat_token())"' 2>&1 | tail -1)"
  if [ -n "$LOCAL_TOKEN" ] && [ "$REMOTE_TOKEN" = "$LOCAL_TOKEN" ]; then
    echo "code matches this Mac ($REMOTE_TOKEN)"
  else
    echo "CODE CHECK: here '$LOCAL_TOKEN', there '$REMOTE_TOKEN'"; FAILED+=("$h")
  fi
done

echo
if [ -n "$KEY" ]; then
  echo "FLAVE's ssh cannot take a key option: tell ssh about the key in ~/.ssh/config, e.g."
  for h in "${HOSTS[@]}"; do
    echo "  Host ${h#*@}"
    echo "    User ${h%@*}"
    echo "    IdentityFile $KEY"
  done
  echo
fi
if [ ${#FAILED[@]} -gt 0 ]; then
  echo "NEEDS ATTENTION: ${FAILED[*]}"
  exit 1
fi
echo "All machines ready. Add each in FLAVE: Render > Machines... > Add (User and host as above,"
echo "FLAVE folder ~/projects/FLAVE), then Test."
