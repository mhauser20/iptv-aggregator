"""People who use the web UI: users, passwords, open logins, and the server command for lockouts.

    python -m app.users list | set-password NAME | login-off
"""
import argparse
import base64
import getpass
import hashlib
import hmac
import logging
import math
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

from . import config, db

log = logging.getLogger("app.users")

ROLES = ("admin", "editor", "viewer")
NAME = re.compile(r"[A-Za-z0-9._@-]{1,64}")
PASSWORD_MIN, PASSWORD_MAX = 8, 200
SEEN_EVERY = 3600  # seconds between two "last seen" writes of one login


class Refused(Exception):
    """The request can't be done; main.py turns it into an answer."""

    def __init__(self, status: int, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status, self.message, self.headers = status, message, headers


def now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


# ---------------------------------------------------------------- login settings

DEFAULTS = {
    "enabled": False,
    "session_days": 30,
    # this app's address as browsers reach it; the provider sends them back there
    "app_url": "",
    "provider_enabled": False,
    "provider_kind": "oidc",  # oidc | oauth
    "provider_name": "",
    "provider_url": "",  # oidc: everything else is read from there
    "authorize_url": "", "token_url": "", "userinfo_url": "", "scope": "",  # oauth
    "id_field": "", "name_field": "",
    "client_id": "",
    "client_secret": "",
    "auto_create": False,
    "auto_role": "viewer",
}


def settings() -> dict:
    """Kept as an internal value, so /api/settings can neither show nor change it."""
    return {**DEFAULTS, **(db.setting("_login") or {})}


def save_settings(values: dict) -> None:
    with db.transaction():
        db.save_internal("_login", {**settings(), **{k: v for k, v in values.items() if k in DEFAULTS}})


# ---------------------------------------------------------------- passwords

_N, _R, _P = 2 ** 15, 8, 3  # 32 MiB per check
_hashing = threading.BoundedSemaphore(2)   # so that logins can't use up a small server's memory
_waiting = threading.BoundedSemaphore(10)  # nor all of the server's threads


class Busy(Refused):
    def __init__(self):
        super().__init__(429, "Too many logins at the same time. Try again in 5 seconds.", {"Retry-After": "5"})


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    if not _waiting.acquire(blocking=False):
        raise Busy
    try:
        with _hashing:
            return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)
    finally:
        _waiting.release()


def hash_password(password: str) -> str:
    if len(password) < PASSWORD_MIN:
        raise Refused(400, f"The password must have at least {PASSWORD_MIN} characters")
    if len(password) > PASSWORD_MAX:
        raise Refused(400, f"The password must have at most {PASSWORD_MAX} characters")
    salt = secrets.token_bytes(16)
    parts = (base64.b64encode(b).decode() for b in (salt, _scrypt(password, salt, _N, _R, _P)))
    return "$".join(("scrypt", str(_N), str(_R), str(_P), *parts))


# checked when there is no such user or password, so that both answers take equally long
_NOBODY = "$".join(("scrypt", str(_N), str(_R), str(_P), base64.b64encode(bytes(16)).decode(),
                    base64.b64encode(bytes(32)).decode()))


def _matches(password: str, stored: str | None) -> bool:
    _, n, r, p, salt, digest = (stored or _NOBODY).split("$")
    found = _scrypt(password[:PASSWORD_MAX + 1], base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(found, base64.b64decode(digest)) and stored is not None


# ---------------------------------------------------------------- guessing limit

class Guesses:
    """Failed logins in a row, per user name and address. In memory: a restart forgets them."""
    FREE = 5             # tries before the first wait
    FORGET = 900         # seconds without a failure, and the longest wait
    MOST = 10_000        # entries

    def __init__(self, clock=time.monotonic):
        self.clock, self.lock = clock, threading.Lock()
        self.tries: dict[tuple[str, str], tuple[int, float, float, str]] = {}  # count, last, blocked until, stamp

    def begin(self, name: str, address: str, stamp: str = ""):
        """Counts a try as failed before the password is checked, so that parallel tries can't get around the limit.
        `stamp` is the stored password: a new one starts from zero, so a reset password works at once."""
        key, t = (name.lower(), address), self.clock()
        with self.lock:
            before = self.tries.get(key)
            if before and (t - before[1] >= self.FORGET or before[3] != stamp):
                before = None
            if before and t < before[2]:
                left = math.ceil(before[2] - t)
                wait = f"{left} seconds" if left <= 90 else f"{math.ceil(left / 60)} minutes"
                raise Refused(429, f"Too many failed logins. Try again in {wait}.", {"Retry-After": str(left)})
            count = (before[0] if before else 0) + 1
            wait = min(60 * 2 ** (count - self.FREE), self.FORGET) if count >= self.FREE else 0
            self.tries.pop(key, None)  # keeps the oldest first
            self.tries[key] = (count, t, t + wait, stamp)
            while len(self.tries) > self.MOST:
                del self.tries[next(iter(self.tries))]
        return key, before

    def forget(self, key, before=None) -> None:
        """After a success, or back to `before` when the password could not be checked."""
        with self.lock:
            self.tries.pop(key, None)
            if before:
                self.tries[key] = before


guesses = Guesses()


def check_password(name: str, password: str, address: str) -> dict | None:
    """The user's row when the password is right, whether or not the user is switched on."""
    row = db.one("SELECT * FROM users WHERE name=?", (name,))
    stored = row["password_hash"] if row else None
    key, before = guesses.begin(name, address, stored or "")
    try:
        ok = _matches(password, stored)
    except Busy:
        guesses.forget(key, before)
        raise
    if not ok or not row["enabled"]:
        return None
    guesses.forget(key)
    return row


# ---------------------------------------------------------------- users

def _clean_name(name: str) -> str:
    name = name.strip()
    if not NAME.fullmatch(name):
        raise Refused(400, "A user name has 1 to 64 letters (a to z), digits or the characters . _ - @")
    return name


def _need(uid: int) -> dict:
    row = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not row:
        raise Refused(404, f"user {uid} not found")
    return row


def working_admins() -> int:
    """Admins who can log in with a password."""
    return db.one("SELECT COUNT(*) AS n FROM users WHERE role='admin' AND enabled=1 AND password_hash IS NOT NULL")["n"]


def _keep_an_admin() -> None:
    """Call inside the transaction, after the change: raising undoes it."""
    if settings()["enabled"] and not working_admins():
        raise Refused(409, "This is the last admin who can log in with a password. "
                           "Make someone else an admin first, or switch login off.")


def _out(row: dict) -> dict:
    return {k: row[k] for k in ("id", "name", "role", "enabled", "created_at", "last_login_at")} | {
        "has_password": row["password_hash"] is not None, "linked": row["linked"] is not None,
        "linked_name": row["linked"]}


_LIST = """SELECT u.*, (SELECT COALESCE(i.name, '') FROM identities i WHERE i.user_id=u.id AND i.issuer=?) AS linked
           FROM users u"""


def list_users(issuer: str = "") -> list[dict]:
    """`issuer` is the provider in use: only links made with it count."""
    return [_out(r) for r in db.q(f"{_LIST} ORDER BY u.name", (issuer,))]


def get(uid: int, issuer: str = "") -> dict:
    row = db.one(f"{_LIST} WHERE u.id=?", (issuer, uid))
    if not row:
        raise Refused(404, f"user {uid} not found")
    return _out(row)


def create(name: str, password: str, role: str) -> int:
    name, hashed = _clean_name(name), hash_password(password)
    try:
        return db.run("INSERT INTO users(name, password_hash, role, created_at) VALUES(?,?,?,?)",
                      (name, hashed, role, _stamp(now()))).lastrowid
    except sqlite3.IntegrityError:
        raise Refused(409, f"The name {name} is taken")


def update(uid: int, values: dict) -> None:
    """name, role, enabled, password. A new password or switching off ends the user's logins."""
    vals = {k: values[k] for k in ("name", "role", "enabled") if values.get(k) is not None}
    if "name" in vals:
        vals["name"] = _clean_name(vals["name"])
    if values.get("password"):
        vals["password_hash"] = hash_password(values["password"])
    with db.transaction() as conn:
        _need(uid)
        if not vals:
            return
        try:
            conn.execute(f"UPDATE users SET {','.join(f'{k}=?' for k in vals)} WHERE id=?", [*vals.values(), uid])
        except sqlite3.IntegrityError:
            raise Refused(409, f"The name {vals.get('name')} is taken")
        _keep_an_admin()
        if "password_hash" in vals or not vals.get("enabled", True):
            conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))


def delete(uid: int) -> None:
    with db.transaction() as conn:
        _need(uid)
        conn.execute("DELETE FROM users WHERE id=?", (uid,))  # with links and logins
        conn.execute("DELETE FROM settings WHERE key=?", (f"_player_view:{uid}",))
        _keep_an_admin()


def change_own_password(user: dict, current: str | None, new: str, address: str) -> None:
    """`user` comes from `session()`. Ends the user's other logins."""
    row = _need(user["id"])
    if row["password_hash"] and not check_password(row["name"], current or "", address):
        raise Refused(400, "The current password is wrong")
    hashed = hash_password(new)
    with db.transaction() as conn:
        done = conn.execute("UPDATE users SET password_hash=? WHERE id=? AND password_hash IS ?",
                            (hashed, row["id"], row["password_hash"])).rowcount
        if not done:
            raise Refused(409, "The password was changed meanwhile. Try again.")
        conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (row["id"], user["session"]))


# ---------------------------------------------------------------- logins

def _hash(token: str) -> str:
    # the token is 256 random bits, so a plain hash can't be guessed back
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def _oldest() -> str:
    return _stamp(now() - timedelta(days=settings()["session_days"]))


def open_session(user: dict) -> str:
    """A token for the browser's cookie. `user` is the row that was checked; if it was switched off or got
    another password since then, that wins."""
    token, t = secrets.token_urlsafe(32), _stamp(now())
    with db.transaction() as conn:
        if not conn.execute("UPDATE users SET last_login_at=? WHERE id=? AND enabled=1 AND password_hash IS ?",
                            (t, user["id"], user["password_hash"])).rowcount:
            raise Refused(401, "Wrong user name or password")
        conn.execute("DELETE FROM sessions WHERE last_seen_at<?", (_oldest(),))
        conn.execute("INSERT INTO sessions(token_hash, user_id, created_at, last_seen_at) VALUES(?,?,?,?)",
                     (_hash(token), user["id"], t, t))
    return token


def session(token: str | None) -> dict | None:
    """The user behind a cookie, as they are now, or None."""
    if not token:
        return None
    row = db.one("""SELECT u.id, u.name, u.role, u.password_hash IS NOT NULL AS has_password,
                           s.token_hash AS session, s.last_seen_at AS seen
                    FROM sessions s JOIN users u ON u.id=s.user_id
                    WHERE s.token_hash=? AND u.enabled=1 AND s.last_seen_at>=?""", (_hash(token), _oldest()))
    return row


def seen_is_due(user: dict) -> bool:
    return now() - datetime.fromisoformat(user["seen"]) >= timedelta(seconds=SEEN_EVERY)


def note_seen(user: dict) -> None:
    """Runs after the answer was sent; losing one is harmless."""
    try:
        db.run("UPDATE sessions SET last_seen_at=? WHERE token_hash=?", (_stamp(now()), user["session"]))
    except Exception as e:
        log.warning("could not store the last use of a login: %s", e)


def close_session(token: str | None) -> None:
    if token:
        db.run("DELETE FROM sessions WHERE token_hash=?", (_hash(token),))


def log_in(name: str, password: str, address: str) -> str:
    """A token for the cookie. The same message for every reason, so it doesn't tell which names exist."""
    row = check_password(name.strip(), password, address)
    if not row:
        raise Refused(401, "Wrong user name or password")
    return open_session(row)


def switch_login_on(name: str, password: str, address: str) -> str:
    """Needs a working admin login, so nobody locks themselves out. Returns a token for this browser."""
    row = check_password(name.strip(), password, address)
    if not row or row["role"] != "admin":
        raise Refused(400, "That is not the name and password of an admin who is switched on")
    with db.transaction() as conn:
        db.save_internal("_login", {**settings(), "enabled": True})
        _keep_an_admin()
        conn.execute("DELETE FROM sessions")  # left from an earlier time with login on
    return open_session(row)


# ---------------------------------------------------------------- the server command

def _command(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.users", description="Get back in when nobody can log in.")
    sub = ap.add_subparsers(dest="do", required=True)
    sub.add_parser("list", help="show all users")
    sub.add_parser("set-password", help="set a user's password, switch the user on, end their logins").add_argument("name")
    sub.add_parser("login-off", help="open the web UI without a login again")
    args = ap.parse_args(argv)

    if not config.DB_PATH.exists():
        print(f"There is no database at {config.DB_PATH}. Set DATA_DIR to the app's data directory.", file=sys.stderr)
        return 1
    owner = config.DB_PATH.stat().st_uid
    if hasattr(os, "geteuid") and os.geteuid() != owner:
        # files that SQLite creates would belong to the wrong user, and the app could no longer write
        print(f"Run this as the user that owns {config.DB_PATH} (uid {owner}).", file=sys.stderr)
        return 1
    db.init()

    if args.do == "list":
        rows = list_users()
        print(f"Login is {'on' if settings()['enabled'] else 'off'}. {len(rows)} user{'' if len(rows) == 1 else 's'}.")
        for u in rows:
            print(f"  {u['name']}  {u['role']}  {'on' if u['enabled'] else 'off'}  "
                  f"{'password' if u['has_password'] else 'no password'}  last login: {u['last_login_at'] or 'never'}")
    elif args.do == "login-off":
        save_settings({"enabled": False})
        print("Login is off. The web UI opens again as before.")
    else:
        row = db.one("SELECT id, name, role FROM users WHERE name=?", (args.name,))
        if not row:
            print(f"There is no user {args.name}.", file=sys.stderr)
            return 1
        password = getpass.getpass(f"New password for {row['name']}: ")
        if password != getpass.getpass("The same again: "):
            print("The two passwords differ. Nothing was changed.", file=sys.stderr)
            return 1
        try:
            update(row["id"], {"password": password, "enabled": True})
        except Refused as e:
            print(f"{e.message}. Nothing was changed.", file=sys.stderr)
            return 1
        print(f"Done. {row['name']} ({row['role']}) can log in with the new password now.")
    return 0


if __name__ == "__main__":
    sys.exit(_command(sys.argv[1:]))
