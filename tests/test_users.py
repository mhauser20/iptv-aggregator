"""Users, passwords, open logins, the guessing limit and the server command, without the web server."""
import os
import subprocess
import sys
from datetime import timedelta

import pytest

from app import config, db, users
from tests.conftest import ROOT


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "aggregator.db")
    monkeypatch.setattr(config, "EPG_CACHE_DIR", tmp_path / "epg-cache")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(users, "guesses", users.Guesses())
    monkeypatch.setattr(users, "_N", 2 ** 4)  # fast; test_password_form checks the real strength
    db.init()
    yield
    db.close_thread_connection()


@pytest.fixture
def clock(monkeypatch):
    """Moves the time that logins are compared with."""
    real, shift = users.now, [timedelta()]
    monkeypatch.setattr(users, "now", lambda: real() + shift[0])

    def move(**kw):
        shift[0] += timedelta(**kw)
    return move


def refused(status: int, fn, *args) -> str:
    with pytest.raises(users.Refused) as e:
        fn(*args)
    assert e.value.status == status, e.value.message
    return e.value.message


def login(name: str, password: str = "password-1") -> dict:
    return users.session(users.log_in(name, password, "ip"))


# ---------------------------------------------------------------- users and passwords

def test_names():
    uid = users.create(" Anna ", "password-1", "editor")
    assert users.get(uid)["name"] == "Anna"
    assert "taken" in refused(409, users.create, "anna", "password-1", "viewer")
    other = users.create("bob@home.example", "password-1", "viewer")
    assert "taken" in refused(409, users.update, other, {"name": "ANNA"})
    users.update(uid, {"name": "anna"})  # only the case of one's own name
    for bad in ("", "  ", "a b", "x" * 65, "Ünal", "<b>", "a\n"[:1] + "\nb"):
        refused(400, users.create, bad, "password-1", "viewer")
    assert login("ANNA")["name"] == "anna"


def test_ids_are_never_used_again():
    uid = users.create("a", "password-1", "viewer")
    users.delete(uid)
    assert users.create("b", "password-1", "viewer") > uid


def test_password_length():
    uid = users.create("anna", "password-1", "admin")
    assert "8" in refused(400, users.update, uid, {"password": "seven77"})
    assert "200" in refused(400, users.update, uid, {"password": "x" * 201})
    refused(400, users.create, "bob", "seven77", "viewer")
    assert login("anna") and len(users.list_users()) == 1
    users.update(uid, {"password": "ü" * 200})
    assert login("anna", "ü" * 200)
    refused(401, users.log_in, "anna", "ü" * 201, "ip")


def test_password_form(monkeypatch):
    monkeypatch.undo()
    stored = users.hash_password("correct horse")
    assert stored.startswith("scrypt$32768$8$3$") and users.hash_password("correct horse") != stored
    assert users._matches("correct horse", stored) and not users._matches("correct horsf", stored)
    assert not users._matches("", None)


def test_parameters_can_be_raised_later(monkeypatch):
    users.create("anna", "password-1", "admin")
    monkeypatch.setattr(users, "_N", 2 ** 5)
    assert login("anna")


def test_no_password_in_the_database():
    uid = users.create("anna", "first-5ecret", "admin")
    users.update(uid, {"password": "second-5ecret"})
    login("anna", "second-5ecret")
    assert "5ecret" not in str(users.list_users())
    for f in config.DB_PATH.parent.glob("aggregator.db*"):
        assert b"5ecret" not in f.read_bytes()


def test_last_admin():
    a, b = users.create("a", "password-1", "admin"), users.create("b", "password-1", "admin")
    users.save_settings({"enabled": True})
    db.run("UPDATE users SET password_hash=NULL WHERE id=?", (b,))  # can't log in when the provider is down
    for change in ({"role": "editor"}, {"enabled": False}, {"role": "viewer", "name": "z"}):
        assert "last admin" in refused(409, users.update, a, change)
    refused(409, users.delete, a)
    assert users.get(a) | {"created_at": 0} == {"id": a, "name": "a", "role": "admin", "enabled": 1, "created_at": 0,
                                                "last_login_at": None, "has_password": True, "linked": False,
                                                "linked_name": None}
    users.update(b, {"password": "password-1"})
    users.update(a, {"role": "editor"})
    refused(409, users.delete, b)
    users.save_settings({"enabled": False})
    users.delete(b)


def test_unknown_user():
    for fn, args in ((users.update, (9, {"name": "x"})), (users.delete, (9,)), (users.get, (9,))):
        refused(404, fn, *args)


# ---------------------------------------------------------------- logins

def test_only_the_hash_of_a_login_is_stored():
    users.create("anna", "password-1", "viewer")
    token = users.log_in("anna", "password-1", "ip")
    assert len(token) >= 43 and users.session(token)["role"] == "viewer"
    for f in config.DB_PATH.parent.glob("aggregator.db*"):
        assert token.encode() not in f.read_bytes()
    row = db.one("SELECT * FROM sessions")
    assert users.session(row["token_hash"]) is None and users.session(None) is None and users.session("\ud800") is None
    assert users.list_users()[0]["last_login_at"]
    users.close_session(token)
    assert users.session(token) is None


def test_what_ends_logins():
    uid = users.create("anna", "password-1", "admin")
    users.create("bob", "password-1", "admin")
    bob = users.log_in("bob", "password-1", "ip")

    def tokens():
        return [users.log_in("anna", "password-1", "ip") for _ in range(2)]
    old = tokens()
    users.update(uid, {"role": "viewer"})
    assert users.session(old[0])["role"] == "viewer"  # applies at once, without a new login
    users.update(uid, {"enabled": False})
    assert not any(map(users.session, old))
    assert refused(401, users.log_in, "anna", "password-1", "ip") == refused(401, users.log_in, "anna", "nope", "ip") \
        == refused(401, users.log_in, "nobody", "password-1", "ip")
    users.update(uid, {"enabled": True})
    assert not any(map(users.session, old))  # they don't come back
    old = tokens()
    users.update(uid, {"password": "password-1"})
    assert not any(map(users.session, old))
    here, there = tokens()
    me = users.session(here)
    assert "wrong" in refused(400, users.change_own_password, me, "nope", "password-2", "ip")
    refused(400, users.change_own_password, me, None, "password-2", "ip")
    refused(400, users.change_own_password, me, "password-1", "short", "ip")
    assert users.session(there)
    users.change_own_password(me, "password-1", "password-2", "ip")
    assert users.session(here) and not users.session(there)
    users.delete(uid)
    assert not users.session(here) and users.session(bob)
    assert db.one("SELECT COUNT(*) AS n FROM sessions")["n"] == 1


def test_first_password_needs_no_current_one():
    uid = users.create("anna", "password-1", "viewer")
    token = users.log_in("anna", "password-1", "ip")
    db.run("UPDATE users SET password_hash=NULL")
    assert not users.session(token)["has_password"]
    refused(401, users.log_in, "anna", "", "ip")
    users.change_own_password(users.session(token), None, "password-2", "ip")
    assert login("anna", "password-2") and users.get(uid)["has_password"]


def test_password_changed_while_logging_in():
    uid = users.create("anna", "password-1", "admin")
    checked = users.check_password("anna", "password-1", "ip")
    users.update(uid, {"password": "password-2"})
    refused(401, users.open_session, checked)


def test_unused_login_ends(clock):
    users.create("anna", "password-1", "admin")
    users.save_settings({"session_days": 7})
    token = users.log_in("anna", "password-1", "ip")
    for _ in range(3):  # used now and then, it goes on
        clock(days=6)
        users.note_seen(users.session(token))
    clock(days=8)
    assert users.session(token) is None
    users.log_in("anna", "password-1", "ip")
    assert db.one("SELECT COUNT(*) AS n FROM sessions")["n"] == 1  # the old one is cleaned up


def test_last_use_is_due_once_an_hour(clock):
    users.create("anna", "password-1", "admin")
    token = users.log_in("anna", "password-1", "ip")
    clock(minutes=59)
    assert not users.seen_is_due(users.session(token))
    clock(minutes=2)
    assert users.seen_is_due(users.session(token))
    users.note_seen(users.session(token))
    assert not users.seen_is_due(users.session(token))


def test_switching_on_needs_an_admin():
    users.create("anna", "password-1", "admin")
    users.create("ed", "password-1", "editor")
    off = users.create("off", "password-1", "admin")
    users.update(off, {"enabled": False})
    left = users.log_in("ed", "password-1", "ip")
    for name, pw in (("anna", "nope"), ("ed", "password-1"), ("off", "password-1"), ("nobody", "password-1")):
        refused(400, users.switch_login_on, name, pw, "ip")
        assert not users.settings()["enabled"]
    token = users.switch_login_on("anna", "password-1", "ip")
    assert users.settings()["enabled"] and users.session(token)["name"] == "anna"
    assert users.session(left) is None  # every other browser sees the login page


# ---------------------------------------------------------------- guessing

@pytest.fixture
def tries(monkeypatch):
    t = [1000.0]
    g = users.Guesses(clock=lambda: t[0])
    monkeypatch.setattr(users, "guesses", g)
    users.create("anna", "password-1", "admin")

    def fail(n=1, name="anna", address="ip"):
        for _ in range(n):
            refused(401, users.log_in, name, "nope", address)
    return g, t, fail


def test_sixth_try_has_to_wait(tries):
    g, t, fail = tries
    fail(5)
    with pytest.raises(users.Refused) as e:
        users.log_in("Anna", "password-1", "ip")
    assert e.value.status == 429 and e.value.headers == {"Retry-After": "60"} and "60 seconds" in e.value.message
    assert users.log_in("anna", "password-1", "another ip")
    t[0] += 59
    refused(429, users.log_in, "anna", "password-1", "ip")
    t[0] += 1
    assert users.log_in("anna", "password-1", "ip")
    fail(4)  # a success starts from zero
    assert users.log_in("anna", "password-1", "ip")


def test_waits_grow_to_15_minutes(tries):
    g, t, fail = tries
    fail(4)
    for wait in (60, 120, 240, 480, 900):
        fail()
        t[0] += wait - 1
        refused(429, users.log_in, "anna", "password-1", "ip")
        t[0] += 1
    fail(5)  # 15 minutes without a failure: forgotten
    refused(429, users.log_in, "anna", "password-1", "ip")


def test_unknown_names_are_treated_alike(tries):
    g, t, fail = tries
    fail(5, name="nobody")
    refused(429, users.log_in, "nobody", "password-1", "ip")


def test_new_password_ends_the_wait(tries):
    g, t, fail = tries
    fail(5)
    users.update(1, {"password": "password-2"})
    assert users.log_in("anna", "password-2", "ip")


def test_own_password_and_switching_on_count_too(tries):
    g, t, fail = tries
    me = users.session(users.log_in("anna", "password-1", "ip"))
    for _ in range(3):
        refused(400, users.change_own_password, me, "nope", "password-2", "ip")
        refused(400, users.switch_login_on, "ed", "nope", "ip")
    refused(400, users.switch_login_on, "anna", "nope", "ip")
    refused(400, users.switch_login_on, "anna", "nope", "ip")
    refused(429, users.change_own_password, me, "password-1", "password-2", "ip")
    refused(429, users.switch_login_on, "anna", "password-1", "ip")


def test_entries_are_limited(tries, monkeypatch):
    g, t, fail = tries
    monkeypatch.setattr(users.Guesses, "MOST", 10)
    for i in range(15):
        fail(name=f"n{i}")
    assert len(g.tries) == 10


def test_too_many_at_once_is_not_a_failed_login(tries, monkeypatch):
    g, t, fail = tries
    fail(4)
    monkeypatch.setattr(users, "_waiting", users.threading.BoundedSemaphore(1))
    users._waiting.acquire()
    for _ in range(3):
        assert "same time" in refused(429, users.log_in, "anna", "password-1", "ip")
    users._waiting.release()
    assert users.log_in("anna", "password-1", "ip")


# ---------------------------------------------------------------- the server command

def command(*args, typed: str = "") -> subprocess.CompletedProcess:
    # getpass wants a terminal: the child reads the passwords from its input instead
    code = "import getpass, sys; getpass.getpass = lambda p: input(); from app import users; " \
           "sys.exit(users._command(sys.argv[1:]))"
    how = ["-c", code] if typed else ["-m", "app.users"]
    return subprocess.run([sys.executable, *how, *args], cwd=ROOT, input=typed, capture_output=True, text=True,
                          env={**os.environ, "DATA_DIR": str(config.DATA_DIR)})


def test_command_while_the_app_runs():
    uid = users.create("anna", "password-1", "admin")
    token = users.switch_login_on("anna", "password-1", "ip")
    r = command("list")
    assert r.returncode == 0 and "Login is on. 1 user." in r.stdout and "anna  admin  on  password" in r.stdout
    users.create("spare", "password-1", "admin")
    users.update(uid, {"enabled": False})

    r = command("set-password", "Anna", typed="password-2\npassword-2\n")
    assert r.returncode == 0 and "anna (admin) can log in" in r.stdout, r.stderr
    assert "password-2" not in r.stdout + r.stderr
    assert login("anna", "password-2")  # this process is the app: no restart
    assert users.session(token) is None
    for typed, why in (("password-3\npassword-4\n", "differ"), ("short\nshort\n", "at least 8")):
        r = command("set-password", "anna", typed=typed)
        assert r.returncode == 1 and why in r.stderr
    assert command("set-password", "nobody", typed="x\nx\n").returncode == 1
    assert login("anna", "password-2")

    assert command("login-off").returncode == 0
    assert users.settings()["enabled"] is False


def test_command_needs_the_right_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "elsewhere")
    r = command("list")
    assert r.returncode == 1 and "DATA_DIR" in r.stderr
