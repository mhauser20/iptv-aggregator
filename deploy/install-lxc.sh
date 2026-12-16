#!/usr/bin/env bash
# Install or update IPTV Aggregator inside a Debian 12/13 or Ubuntu 22.04+ LXC (or VM).
# Run as root inside the container:
#   bash install-lxc.sh            # installs from the current checkout, or clones REPO_URL
#   bash install-lxc.sh update     # git pull + restart
set -euo pipefail

APP_DIR=/opt/iptv-aggregator
DATA_DIR=/var/lib/iptv-aggregator
REPO_URL=${REPO_URL:-https://github.com/mhauser20/iptv-aggregator.git}
PORT=${PORT:-8080}

if [[ $EUID -ne 0 ]]; then echo "Run as root"; exit 1; fi

if [[ "${1:-}" == "update" ]]; then
  git -C "$APP_DIR" pull --ff-only
  "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
  systemctl restart iptv-aggregator
  echo "Updated."; exit 0
fi

echo "==> Installing packages"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv python3-pip ffmpeg git ca-certificates curl >/dev/null

echo "==> Getting the code"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "$SRC_DIR/app/main.py" && "$SRC_DIR" != "$APP_DIR" ]]; then
  mkdir -p "$APP_DIR"
  cp -a "$SRC_DIR/." "$APP_DIR/"
elif [[ ! -d "$APP_DIR/.git" ]]; then
  # private repo: set REPO_URL=https://<token>@github.com/mhauser20/iptv-aggregator.git
  git clone -q "$REPO_URL" "$APP_DIR"
fi

echo "==> Python environment"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

echo "==> Service user and data dir"
id iptvagg >/dev/null 2>&1 || useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin iptvagg
mkdir -p "$DATA_DIR"
chown -R iptvagg:iptvagg "$DATA_DIR"
chown -R root:root "$APP_DIR"

if [[ ! -f /etc/iptv-aggregator.env ]]; then
  cat > /etc/iptv-aggregator.env <<ENV
PORT=$PORT
# ADMIN_PASSWORD=change-me
ENV
  chmod 600 /etc/iptv-aggregator.env
fi

install -m 644 "$APP_DIR/deploy/iptv-aggregator.service" /etc/systemd/system/iptv-aggregator.service
systemctl daemon-reload
systemctl enable --now iptv-aggregator
sleep 2
systemctl --no-pager --lines=0 status iptv-aggregator || true

IP=$(hostname -I | awk '{print $1}')
echo
echo "IPTV Aggregator is running: http://$IP:$PORT"
echo "Settings: /etc/iptv-aggregator.env   Data: $DATA_DIR   Logs: journalctl -u iptv-aggregator -f"
