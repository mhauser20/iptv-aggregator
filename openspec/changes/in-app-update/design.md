# Design

## Context

The LXC install keeps code in `/opt/iptv-aggregator` (a git clone, owned by root) and data in `/var/lib/iptv-aggregator` (owned by `iptvagg`). The service runs as `iptvagg`. The repo is public, so the GitHub REST API answers without a token.

## Goals / Non-Goals

**Goals:**
- Show running version and whether a newer one exists, with the commit list.
- One-button update on the LXC install, with visible progress and failure output.
- Keep the service user unprivileged.

**Non-Goals:**
- Updating Docker installs from the UI (the container can't replace its own image).
- Rolling back from the UI. A failed `git pull --ff-only` leaves the old code in place; the log says why.
- Release tags or channels.

## Decisions

**1. Version = git commit.** `git rev-parse HEAD` and the branch name from the checkout (with `safe.directory` set, since the service user doesn't own the repo). `__version__` is still shown next to it.

**2. Check with the GitHub compare API.** `GET /repos/{owner}/{repo}/compare/{local}...{branch}` gives `ahead_by` and the commit messages in one call. Owner/repo come from `remote.origin.url`. Results are cached in memory for an hour; "Check now" bypasses the cache. A cache is not an option, so keeping it in memory is fine under the persistence spec. A failed check shows the error and never blocks the UI.

**3. Privilege hand-off by a systemd path unit.** The app writes `DATA_DIR/update-requested`. `iptv-aggregator-update.path` (`PathExists=`) starts `iptv-aggregator-update.service` (root, oneshot), which runs `deploy/self-update.sh`. Alternatives: sudoers rule (more moving parts, sudo not installed on Debian LXC templates) or running the service as root (no).

**4. `self-update.sh` reports through files.** It removes the request file first (so the path unit doesn't fire again), writes `update-status.json` (`running` → `done`/`failed`, old and new commit, time) and `update.log`, both world-readable in `DATA_DIR`, and restarts the app last. The app reads those files; the UI polls `/api/update` every 2 s while running and reloads when the commit changes.

**5. Updater availability.** The button is offered when the code is a git checkout and `/etc/systemd/system/iptv-aggregator-update.path` exists. Without the unit on a git checkout, the UI shows the one-time console command. In Docker (`/.dockerenv`) it shows Docker instructions.

**6. Setting `update_check`** (default on) controls the automatic check on page load. Stored in SQLite like every other option and covered by the restart test.

**7. Updates follow `main`, not the checked-out branch.** The first LXC was cloned from `feat/initial-app` while PR 1 was open, so pulling its own branch never reached main. The check compares against `UPDATE_BRANCH` (default `main`, settable in `/etc/iptv-aggregator.env`), and `self-update.sh` switches the checkout to that branch when it differs. The UI says when the install is on another branch.

**8. UI files are revalidated.** `/` and `/static/*` are served with `Cache-Control: no-cache`, so a browser shows the new UI after an update without a hard refresh.

## Risks / Trade-offs

- A restart during an update cuts off running jobs; the scheduler resumes them (persistence spec). The UI warns before updating.
- `git pull` replaces `self-update.sh` while it runs. Git writes new files rather than editing in place, so bash keeps reading the old one.
- An install whose local commit isn't on GitHub (local edits committed) gets a compare 404; the UI says the version can't be compared.
