"""Running version, update checks against GitHub, and update requests for the root updater.

The service runs as an unprivileged user, so it never updates itself. It writes
DATA_DIR/update-requested; the systemd path unit iptv-aggregator-update.path then runs
deploy/self-update.sh as root, which reports back in update-status.json and update.log.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from . import __version__, config

log = logging.getLogger("updates")

APP_DIR = Path(os.environ.get("APP_DIR", Path(__file__).resolve().parent.parent))
UPDATER_UNIT = Path(os.environ.get("UPDATER_UNIT", "/etc/systemd/system/iptv-aggregator-update.path"))
DOCKER_MARKER = Path("/.dockerenv")
GITHUB_API = os.environ.get("GITHUB_API", "https://api.github.com")
DEFAULT_REPO = "mhauser20/iptv-aggregator"
# updates always follow this branch, whatever branch the install was cloned from
UPDATE_BRANCH = os.environ.get("UPDATE_BRANCH", "") or "main"
CACHE_SECONDS = 3600
# a request the root updater hasn't picked up within this time is reported as stuck
STALE_REQUEST_SECONDS = 120

_cache: dict[str, Any] = {"at": 0.0, "key": None, "result": None}


def _request_file() -> Path:
    return config.DATA_DIR / "update-requested"


def _status_file() -> Path:
    return config.DATA_DIR / "update-status.json"


def _log_file() -> Path:
    return config.DATA_DIR / "update.log"


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", "-c", f"safe.directory={APP_DIR}", "-C", str(APP_DIR), *args],
        capture_output=True, text=True, timeout=10,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f"git {' '.join(args)} failed")
    return out.stdout.strip()


def _repo_slug(url: str) -> str:
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url or "")
    return m.group(1) if m else DEFAULT_REPO


def local() -> dict[str, Any]:
    """What is running and how this install can be updated."""
    info: dict[str, Any] = {"version": __version__, "commit": "", "branch": "", "repo": DEFAULT_REPO,
                            "committed": "", "update_branch": UPDATE_BRANCH}
    if (APP_DIR / ".git").exists():
        try:
            info["commit"] = _git("rev-parse", "HEAD")
            info["committed"] = _git("log", "-1", "--format=%cI")
            branch = _git("rev-parse", "--abbrev-ref", "HEAD")
            info["branch"] = "" if branch == "HEAD" else branch
            try:
                info["repo"] = _repo_slug(_git("config", "--get", "remote.origin.url"))
            except RuntimeError:
                pass
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            log.warning("could not read git version: %s", e)
    if DOCKER_MARKER.exists():
        mode = "docker"
    elif not info["commit"]:
        mode = "manual"
    elif not UPDATER_UNIT.exists():
        mode = "setup_needed"
    else:
        mode = "button"
    info["mode"] = mode
    return info


def check(force: bool = False) -> dict[str, Any]:
    """Compare the running commit with the branch head on GitHub (cached for an hour)."""
    loc = local()
    if not loc["commit"]:
        return {"checked": None, "error": "This install isn't a git checkout, so its version can't be compared.",
                "available": False, "behind": 0, "commits": []}
    branch = UPDATE_BRANCH
    key = (loc["commit"], loc["repo"], branch)
    if not force and _cache["key"] == key and time.time() - _cache["at"] < CACHE_SECONDS:
        return _cache["result"]
    result: dict[str, Any] = {"checked": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "error": "", "available": False, "behind": 0, "commits": [], "latest": ""}
    try:
        r = httpx.get(f"{GITHUB_API}/repos/{loc['repo']}/compare/{loc['commit']}...{branch}",
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "iptv-aggregator"},
                      timeout=15, follow_redirects=True)
        if r.status_code == 404:
            result["error"] = (f"GitHub doesn't know the running commit {loc['commit'][:7]} or branch {branch}, "
                               "so it can't be compared.")
        elif r.status_code != 200:
            msg = ""
            try:
                msg = r.json().get("message", "")
            except ValueError:
                pass
            result["error"] = f"GitHub answered {r.status_code} {msg}".strip()
        else:
            data = r.json()
            behind = int(data.get("ahead_by", 0))
            commits = data.get("commits") or []
            result.update(
                # on another branch (e.g. installed from a feature branch) moving to main is an update too
                available=behind > 0 or (loc["branch"] != branch and data.get("status") != "identical"),
                behind=behind,
                latest=(commits[-1]["sha"] if commits else loc["commit"]),
                commits=[{"sha": c["sha"][:7],
                          "message": (c.get("commit", {}).get("message") or "").splitlines()[0][:200],
                          "date": c.get("commit", {}).get("committer", {}).get("date", "")}
                         for c in reversed(commits[-50:])],
            )
    except httpx.HTTPError as e:
        result["error"] = f"Couldn't reach GitHub: {e}"
    _cache.update(at=time.time(), key=key, result=result)
    return result


def cached_check() -> dict[str, Any] | None:
    loc = local()
    key = (loc["commit"], loc["repo"], UPDATE_BRANCH)
    if _cache["key"] == key and time.time() - _cache["at"] < CACHE_SECONDS:
        return _cache["result"]
    return None


def progress() -> dict[str, Any]:
    """State of the last or current update, as written by self-update.sh."""
    st: dict[str, Any] = {"state": "idle"}
    try:
        st = json.loads(_status_file().read_text())
    except (OSError, ValueError):
        pass
    req = _request_file()
    if req.exists() and st.get("state") != "running":
        age = time.time() - req.stat().st_mtime
        st = {"state": "requested" if age < STALE_REQUEST_SECONDS else "stuck",
              "message": "Waiting for the updater to start" if age < STALE_REQUEST_SECONDS else
              "The updater didn't pick up the request. Is iptv-aggregator-update.path enabled?"}
    try:
        st["log"] = _log_file().read_text(errors="replace")[-8000:]
    except OSError:
        st["log"] = ""
    return st


def request() -> dict[str, Any]:
    """Ask the root updater to run. Raises ValueError when it can't or is already running."""
    loc = local()
    if loc["mode"] != "button":
        raise ValueError({"docker": "Docker installs are updated by rebuilding the image.",
                          "manual": "This install isn't a git checkout; update it by hand.",
                          "setup_needed": "The updater isn't installed yet; run the update once from the console."}
                         [loc["mode"]])
    if progress()["state"] in ("running", "requested"):
        raise ValueError("An update is already running.")
    config.ensure_dirs()
    _request_file().write_text(datetime.now(timezone.utc).isoformat(timespec="seconds") + "\n")
    _cache.update(at=0.0, key=None, result=None)
    return progress()
