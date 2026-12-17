#!/usr/bin/env bash
# Update the code in APP_DIR to the latest commit of its branch and restart the service.
# Run as root. Started by iptv-aggregator-update.service when the web UI asks for an
# update (it writes $DATA_DIR/update-requested), or by `install-lxc.sh update`.
# Progress goes to $DATA_DIR/update-status.json and $DATA_DIR/update.log for the UI.
set -uo pipefail

APP_DIR=${APP_DIR:-/opt/iptv-aggregator}
DATA_DIR=${DATA_DIR:-/var/lib/iptv-aggregator}
SERVICE=${SERVICE:-iptv-aggregator}
SYSTEMD_DIR=${SYSTEMD_DIR:-/etc/systemd/system}
# updates follow this branch (set UPDATE_BRANCH in /etc/iptv-aggregator.env to pin another)
BRANCH=${UPDATE_BRANCH:-main}
REQUEST="$DATA_DIR/update-requested"
STATUS="$DATA_DIR/update-status.json"
LOG="$DATA_DIR/update.log"

if [[ $EUID -ne 0 && -z "${ALLOW_NON_ROOT:-}" ]]; then echo "Run as root"; exit 1; fi

rm -f "$REQUEST"
mkdir -p "$DATA_DIR"
: > "$LOG"
chmod 644 "$LOG"

git_() { git -c safe.directory="$APP_DIR" -C "$APP_DIR" "$@"; }
OLD=$(git_ rev-parse HEAD 2>/dev/null || echo "")
STARTED=$(date -u +%Y-%m-%dT%H:%M:%SZ)

status() {  # state, message, [new commit]
  printf '{"state": "%s", "message": "%s", "old_commit": "%s", "new_commit": "%s", "started": "%s", "finished": "%s"}\n' \
    "$1" "$2" "$OLD" "${3:-}" "$STARTED" "$( [[ $1 == running ]] || date -u +%Y-%m-%dT%H:%M:%SZ )" > "$STATUS.tmp"
  chmod 644 "$STATUS.tmp"
  mv -f "$STATUS.tmp" "$STATUS"
}

step() { echo "==> $*" >> "$LOG"; }
fail() { echo "FAILED: $1" >> "$LOG"; status failed "$1"; echo "Update failed: $1 (log: $LOG)" >&2; exit 1; }

status running "Updating"

step "Fetching new code from $BRANCH"
git_ fetch origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" >> "$LOG" 2>&1 || fail "git fetch of $BRANCH failed"
CURRENT=$(git_ rev-parse --abbrev-ref HEAD)
if [[ "$CURRENT" == "$BRANCH" ]]; then
  git_ merge --ff-only "origin/$BRANCH" >> "$LOG" 2>&1 || fail "git pull failed (local changes or diverged branch?)"
else
  step "Switching from branch $CURRENT to $BRANCH"
  git_ checkout -B "$BRANCH" --track "origin/$BRANCH" >> "$LOG" 2>&1 || fail "could not switch to $BRANCH (local changes?)"
fi
NEW=$(git_ rev-parse HEAD)

step "Installing Python packages"
if [[ -x "$APP_DIR/.venv/bin/pip" ]]; then
  "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt" >> "$LOG" 2>&1 || fail "pip install failed"
fi

step "Installing service units"
for unit in iptv-aggregator.service iptv-aggregator-update.service iptv-aggregator-update.path; do
  install -m 644 "$APP_DIR/deploy/$unit" "$SYSTEMD_DIR/$unit" >> "$LOG" 2>&1 || fail "could not install $unit"
done
systemctl daemon-reload >> "$LOG" 2>&1
systemctl enable --now iptv-aggregator-update.path >> "$LOG" 2>&1 || fail "could not enable the updater"

if [[ "$OLD" == "$NEW" ]]; then
  step "Already up to date (${NEW:0:7})"
else
  step "Updated ${OLD:0:7} -> ${NEW:0:7}"
fi
status done "Updated" "$NEW"
step "Restarting $SERVICE"
systemctl restart "$SERVICE" >> "$LOG" 2>&1 || fail "service restart failed"
echo "Updated to ${NEW:0:7}."
