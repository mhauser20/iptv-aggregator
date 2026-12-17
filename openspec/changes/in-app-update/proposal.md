# Proposal

## Why

Updating today means opening the LXC console and running `bash /opt/iptv-aggregator/deploy/install-lxc.sh update`. Mike wants to see from the web UI when a new version is out and install it with one button.

## What Changes

- The app knows which version it runs: the git commit of `/opt/iptv-aggregator`, shown in the UI.
- It checks GitHub for newer commits on the branch it was installed from and shows "Update available" with the list of changes. Checks run when the UI opens (cached for an hour) and on demand with "Check now". A new setting, on by default, turns the automatic check off.
- An "Update now" button on a new Updates panel in Settings installs the update: pulls the code, installs Python packages, refreshes the systemd units and restarts the service. The page shows progress and reloads when the new version is up.
- The service runs as the unprivileged `iptvagg` user, so it cannot update root-owned code itself. A root systemd path unit watches for a request file in the data directory and runs `deploy/self-update.sh`, which writes its progress and log back to the data directory.
- `install-lxc.sh` installs the updater units on install and on every update. `install-lxc.sh update` runs the same `self-update.sh`, so console and button updates behave the same.
- Docker installs show the version and update check, and say how to update with Docker instead of offering the button.

## Capabilities

### New Capabilities

- `app-updates`: show the running version, check for updates, install them from the UI.

### Modified Capabilities

(none)

## Impact

- New `app/updates.py`, endpoints under `/api/update`, an Updates panel and header badge in the UI.
- New `deploy/self-update.sh`, `deploy/iptv-aggregator-update.service`, `deploy/iptv-aggregator-update.path`; `install-lxc.sh` changed.
- One new setting `update_check` in SQLite. Data in `/var/lib/iptv-aggregator` is untouched by updates.
- Existing installs need one console update after this lands (the old `install-lxc.sh update` doesn't install the new units); the UI shows the command until the updater is installed.
- Outbound call to `api.github.com` (unauthenticated, 60 requests an hour; the one-hour cache keeps us far under).
