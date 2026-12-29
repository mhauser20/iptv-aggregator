"""API keys and the rules for who may use the HTTP API from outside the web UI."""
import hashlib
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone

from . import config, db

log = logging.getLogger("app.keys")

PREFIX = "iptv_"
SHOWN = 10  # characters kept readable, to recognise a key in the list
USE_EVERY = 60  # seconds between two "last used" writes of one key
_COLUMNS = "id, name, prefix, access, enabled, created_at, expires_at, last_used_at, last_used_ip"
_noted: dict[int, float] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(key: str) -> str:
    # the key is 256 random bits, so a plain hash can't be guessed back
    return hashlib.sha256(key.encode()).hexdigest()


def _expired(row: dict) -> bool:
    return bool(row["expires_at"]) and datetime.fromisoformat(row["expires_at"]) <= _now()


def _out(row: dict) -> dict:
    return {**row, "expired": _expired(row)}


def list_keys() -> list[dict]:
    return [_out(r) for r in db.q(f"SELECT {_COLUMNS} FROM api_keys ORDER BY id")]


def get(kid: int) -> dict | None:
    row = db.one(f"SELECT {_COLUMNS} FROM api_keys WHERE id=?", (kid,))
    return _out(row) if row else None


def create(name: str, access: str, days: int | None) -> dict:
    """The new key's row, plus the full key: the only time it exists in readable form."""
    key = PREFIX + secrets.token_urlsafe(32)
    now = _now()
    expires = (now + timedelta(days=days)).isoformat(timespec="seconds") if days else None
    kid = db.run("INSERT INTO api_keys(name, key_hash, prefix, access, created_at, expires_at) VALUES(?,?,?,?,?,?)",
                 (name, _hash(key), key[:SHOWN], access, now.isoformat(timespec="seconds"), expires)).lastrowid
    _noted.pop(kid, None)  # SQLite gives a removed key's id to the next one
    return {**get(kid), "key": key}


def update(kid: int, values: dict) -> None:
    vals = {k: values[k] for k in ("name", "access", "enabled") if k in values}
    if vals:
        db.run(f"UPDATE api_keys SET {','.join(f'{k}=?' for k in vals)} WHERE id=?", [*vals.values(), kid])


def delete(kid: int) -> bool:
    return db.run("DELETE FROM api_keys WHERE id=?", (kid,)).rowcount > 0


def check(key: str) -> tuple[dict | None, str]:
    """(row, "") for a usable key, else (None, why not)."""
    row = db.one(f"SELECT {_COLUMNS} FROM api_keys WHERE key_hash=?", (_hash(key),))
    if not row:
        return None, "Unknown API key"
    if not row["enabled"]:
        return None, "This API key is switched off"
    if _expired(row):
        return None, "This API key has expired"
    return row, ""


def use_is_due(kid: int) -> bool:
    """True at most once a minute per key, so that busy scripts don't cause constant writes."""
    now = time.monotonic()
    if now - _noted.get(kid, -USE_EVERY) < USE_EVERY:
        return False
    _noted[kid] = now
    return True


def note_use(kid: int, ip: str) -> None:
    """Runs after the answer was sent; losing one is harmless."""
    try:
        db.run("UPDATE api_keys SET last_used_at=?, last_used_ip=? WHERE id=?",
               (_now().isoformat(timespec="seconds"), ip, kid))
    except Exception as e:
        log.warning("could not store the last use of API key %s: %s", kid, e)


def ui_token() -> str:
    """Tells the web UI's own requests apart from other programs. Stored, so open pages survive a restart."""
    token = db.setting("_ui_token")
    if not token:
        db.run("INSERT OR IGNORE INTO settings(key, value) VALUES('_ui_token', ?)",
               (f'"{secrets.token_urlsafe(32)}"',))
        token = db.setting("_ui_token")
    return token


def same(a: str, b: str) -> bool:
    return secrets.compare_digest(a.encode(), b.encode())


def password_set() -> bool:
    return bool(config.ADMIN_PASSWORD)
