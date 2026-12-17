"""In-app update: version, GitHub check, update request, and the root self-update script."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, updates
from app.main import app

ROOT = Path(__file__).resolve().parent.parent


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def install(tmp_path, monkeypatch):
    """A bare 'GitHub' repo and an install cloned from it, like /opt/iptv-aggregator."""
    origin, work, app_dir = tmp_path / "origin.git", tmp_path / "work", tmp_path / "opt"
    data = tmp_path / "data"
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    shutil.copytree(ROOT / "deploy", work / "deploy")
    (work / "requirements.txt").write_text("")
    git(work, "add", "-A"); git(work, "commit", "-qm", "first")
    git(work, "push", "-q", "origin", "HEAD:main")
    subprocess.run(["git", "clone", "-q", str(origin), str(app_dir)], check=True, capture_output=True)
    git(app_dir, "remote", "set-url", "origin", "https://github.com/someone/iptv-aggregator.git")
    git(app_dir, "config", "remote.origin.pushurl", str(origin))
    git(app_dir, "config", "url." + str(origin) + ".insteadOf", "https://github.com/someone/iptv-aggregator.git")

    unit = tmp_path / "iptv-aggregator-update.path"
    unit.write_text("")
    monkeypatch.setattr(updates, "APP_DIR", app_dir)
    monkeypatch.setattr(updates, "UPDATER_UNIT", unit)
    monkeypatch.setattr(updates, "DOCKER_MARKER", tmp_path / "no-dockerenv")
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "EPG_CACHE_DIR", data / "epg-cache")
    monkeypatch.setattr(config, "OUTPUT_DIR", data / "output")
    updates._cache.update(at=0.0, key=None, result=None)
    return {"origin": origin, "work": work, "app": app_dir, "data": data, "unit": unit, "tmp": tmp_path}


def push_commit(inst, msg):
    (inst["work"] / f"{msg}.txt").write_text(msg)
    git(inst["work"], "add", "-A"); git(inst["work"], "commit", "-qm", msg)
    git(inst["work"], "push", "-q", "origin", "HEAD:main")
    return git(inst["work"], "rev-parse", "HEAD")


@pytest.fixture
def fake_github(monkeypatch):
    """Answers the compare API from the bare repo, like GitHub would."""
    calls = []

    def get(url, **kw):
        calls.append(url)
        base, _, head = url.rsplit("/", 1)[1].partition("...")
        origin = fake_github.origin
        try:
            subprocess.run(["git", "-C", str(origin), "cat-file", "-e", base], check=True, capture_output=True)
        except subprocess.CalledProcessError:
            return httpx.Response(404, json={"message": "Not Found"}, request=httpx.Request("GET", url))
        shas = git(origin, "rev-list", "--reverse", f"{base}..{head}").split()
        commits = [{"sha": s, "commit": {"message": git(origin, "log", "-1", "--format=%B", s),
                                         "committer": {"date": "2026-12-17T00:00:00Z"}}} for s in shas]
        return httpx.Response(200, json={"ahead_by": len(shas), "commits": commits}, request=httpx.Request("GET", url))

    monkeypatch.setattr(updates.httpx, "get", get)
    fake_github.calls = calls
    return fake_github


def test_version_and_check(install, fake_github):
    fake_github.origin = install["origin"]
    loc = updates.local()
    assert loc["mode"] == "button" and loc["branch"] == "main" and loc["repo"] == "someone/iptv-aggregator"
    assert loc["commit"] == git(install["app"], "rev-parse", "HEAD")

    with TestClient(app) as client:
        u = client.get("/api/update").json()
        assert u["check"]["available"] is False and u["check"]["error"] == ""
        push_commit(install, "Add better merging")
        push_commit(install, "Fix guide")
        # cached for an hour
        assert client.get("/api/update").json()["check"]["available"] is False
        assert len(fake_github.calls) == 1
        u = client.post("/api/update/check").json()
        assert u["check"]["available"] is True and u["check"]["behind"] == 2
        assert [c["message"] for c in u["check"]["commits"]] == ["Fix guide", "Add better merging"]


def test_check_can_be_turned_off(install, fake_github):
    fake_github.origin = install["origin"]
    with TestClient(app) as client:
        client.put("/api/settings", json={"update_check": False})
        assert client.get("/api/update").json()["check"] is None
        assert fake_github.calls == []
        client.put("/api/settings", json={"update_check": True})


def test_unknown_commit_and_github_down(install, monkeypatch, fake_github):
    fake_github.origin = install["origin"]
    (install["app"] / "local.txt").write_text("x")
    git(install["app"], "add", "-A"); git(install["app"], "commit", "-qm", "local edit")
    assert "can't be compared" in updates.check(force=True)["error"]

    def down(url, **kw):
        raise httpx.ConnectError("no network")
    monkeypatch.setattr(updates.httpx, "get", down)
    assert "Couldn't reach GitHub" in updates.check(force=True)["error"]


def test_request_writes_file_and_refuses_second(install):
    with TestClient(app) as client:
        r = client.post("/api/update")
        assert r.status_code == 200 and r.json()["progress"]["state"] == "requested"
        assert (install["data"] / "update-requested").exists()
        assert client.post("/api/update").status_code == 409
        (install["data"] / "update-requested").unlink()
        (install["data"] / "update-status.json").write_text(json.dumps({"state": "running"}))
        assert client.post("/api/update").status_code == 409


def test_no_button_without_updater_or_in_docker(install, monkeypatch):
    install["unit"].unlink()
    assert updates.local()["mode"] == "setup_needed"
    with TestClient(app) as client:
        assert client.post("/api/update").status_code == 409
    marker = install["tmp"] / "dockerenv"
    marker.write_text("")
    monkeypatch.setattr(updates, "DOCKER_MARKER", marker)
    assert updates.local()["mode"] == "docker"
    shutil.rmtree(install["app"] / ".git")
    marker.unlink()
    assert updates.local()["mode"] == "manual"


def test_self_update_script(install):
    new = push_commit(install, "New feature")
    stub = install["tmp"] / "bin"
    stub.mkdir()
    (stub / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> {install["tmp"]}/systemctl.log\n')
    (stub / "systemctl").chmod(0o755)
    sysd = install["tmp"] / "systemd"
    sysd.mkdir()
    (install["data"]).mkdir(parents=True, exist_ok=True)
    (install["data"] / "update-requested").write_text("now")
    (install["data"] / "aggregator.db").write_text("keep me")
    env = {**os.environ, "APP_DIR": str(install["app"]), "DATA_DIR": str(install["data"]),
           "SYSTEMD_DIR": str(sysd), "ALLOW_NON_ROOT": "1", "PATH": f"{stub}:{os.environ['PATH']}"}
    r = subprocess.run(["bash", str(ROOT / "deploy" / "self-update.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert git(install["app"], "rev-parse", "HEAD") == new
    st = json.loads((install["data"] / "update-status.json").read_text())
    assert st["state"] == "done" and st["new_commit"] == new and st["finished"]
    assert not (install["data"] / "update-requested").exists()
    assert (install["data"] / "aggregator.db").read_text() == "keep me"
    assert sorted(p.name for p in sysd.iterdir()) == [
        "iptv-aggregator-update.path", "iptv-aggregator-update.service", "iptv-aggregator.service"]
    calls = (install["tmp"] / "systemctl.log").read_text()
    assert "daemon-reload" in calls and calls.strip().endswith("restart iptv-aggregator")
    assert updates.progress()["state"] == "done"

    # a pull that can't fast-forward fails and leaves the code alone
    (install["app"] / "New feature.txt").write_text("edited")
    git(install["app"], "commit", "-qam", "local edit")
    push_commit(install, "Another")
    before = git(install["app"], "rev-parse", "HEAD")
    r = subprocess.run(["bash", str(ROOT / "deploy" / "self-update.sh")], env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert git(install["app"], "rev-parse", "HEAD") == before
    p = updates.progress()
    assert p["state"] == "failed" and "git pull failed" in p["log"]


def test_install_from_feature_branch_moves_to_main(install, fake_github):
    """An LXC cloned from a feature branch must still get main's updates."""
    fake_github.origin = install["origin"]
    git(install["work"], "push", "-q", "origin", "HEAD:refs/heads/feat/old")
    git(install["app"], "fetch", "-q", str(install["origin"]), "feat/old:feat/old")
    git(install["app"], "checkout", "-q", "feat/old")
    new = push_commit(install, "On main only")

    loc = updates.local()
    assert loc["branch"] == "feat/old" and loc["update_branch"] == "main"
    c = updates.check(force=True)
    assert c["available"] and c["behind"] == 1
    assert "main" in fake_github.calls[-1]

    stub = install["tmp"] / "bin"
    stub.mkdir()
    (stub / "systemctl").write_text("#!/bin/sh\nexit 0\n")
    (stub / "systemctl").chmod(0o755)
    sysd = install["tmp"] / "systemd"
    sysd.mkdir()
    env = {**os.environ, "APP_DIR": str(install["app"]), "DATA_DIR": str(install["data"]),
           "SYSTEMD_DIR": str(sysd), "ALLOW_NON_ROOT": "1", "PATH": f"{stub}:{os.environ['PATH']}"}
    r = subprocess.run(["bash", str(ROOT / "deploy" / "self-update.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + (install["data"] / "update.log").read_text()
    assert git(install["app"], "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert git(install["app"], "rev-parse", "HEAD") == new
    assert "Switching from branch feat/old to main" in (install["data"] / "update.log").read_text()


def test_ui_files_are_revalidated():
    with TestClient(app) as client:
        assert client.get("/").headers["cache-control"] == "no-cache"
        assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
