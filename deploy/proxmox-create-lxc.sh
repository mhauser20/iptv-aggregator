#!/usr/bin/env bash
# Run on the Proxmox host. Creates an unprivileged Debian 12 LXC and installs IPTV Aggregator in it.
#   bash proxmox-create-lxc.sh
# Override any of these: CTID=150 CT_HOSTNAME=iptv STORAGE=local-lvm BRIDGE=vmbr0 bash proxmox-create-lxc.sh
# BRANCH=feat/x installs a branch instead of main.
# For a private repo pass a token: REPO_URL=https://<token>@github.com/mhauser20/iptv-aggregator.git
set -euo pipefail

CTID=${CTID:-$(pvesh get /cluster/nextid)}
CT_HOSTNAME=${CT_HOSTNAME:-iptv-aggregator}
STORAGE=${STORAGE:-local-lvm}
TEMPLATE_STORAGE=${TEMPLATE_STORAGE:-local}
BRIDGE=${BRIDGE:-vmbr0}
CORES=${CORES:-2}
MEMORY=${MEMORY:-1024}
DISK=${DISK:-8}
IP=${IP:-dhcp}          # or e.g. 192.168.1.50/24,gw=192.168.1.1
REPO_URL=${REPO_URL:-https://github.com/mhauser20/iptv-aggregator.git}
BRANCH=${BRANCH:-main}

command -v pct >/dev/null || { echo "Run this on the Proxmox host"; exit 1; }

echo "==> Finding Debian 12 template"
pveam update >/dev/null
TEMPLATE=$(pveam available --section system | awk '/debian-12-standard/ {print $2}' | sort -V | tail -1)
if ! pveam list "$TEMPLATE_STORAGE" | grep -q "$TEMPLATE"; then
  pveam download "$TEMPLATE_STORAGE" "$TEMPLATE"
fi

if [[ "$IP" == "dhcp" ]]; then NET="name=eth0,bridge=$BRIDGE,ip=dhcp"; else NET="name=eth0,bridge=$BRIDGE,ip=${IP}"; fi

echo "==> Creating CT $CTID"
pct create "$CTID" "$TEMPLATE_STORAGE:vztmpl/$TEMPLATE" \
  --hostname "$CT_HOSTNAME" --cores "$CORES" --memory "$MEMORY" --swap 512 \
  --rootfs "$STORAGE:$DISK" --net0 "$NET" \
  --unprivileged 1 --features nesting=1 --onboot 1 --start 1

echo "==> Waiting for network"
for _ in $(seq 1 30); do
  pct exec "$CTID" -- getent hosts github.com >/dev/null 2>&1 && break
  sleep 2
done

pct exec "$CTID" -- bash -c "apt-get update -qq && apt-get install -y -qq git ca-certificates >/dev/null"
pct exec "$CTID" -- git clone -q -b "$BRANCH" "$REPO_URL" /opt/iptv-aggregator
pct exec "$CTID" -- bash /opt/iptv-aggregator/deploy/install-lxc.sh
