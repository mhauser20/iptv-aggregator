"""SQLite storage. One connection per thread, WAL mode so the web UI can read
while background jobs write."""
import json
import sqlite3
import threading
from typing import Any

from . import config

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('m3u', 'xtream')),
    url TEXT NOT NULL,
    username TEXT DEFAULT '',
    password TEXT DEFAULT '',
    user_agent TEXT DEFAULT '',
    xtream_output TEXT DEFAULT 'ts',
    max_connections INTEGER DEFAULT 1,
    priority INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1,
    refresh_hours REAL DEFAULT 12,
    new_groups_enabled INTEGER DEFAULT 1,
    last_refresh TEXT,
    last_error TEXT,
    stream_count INTEGER DEFAULT 0,
    epg_url TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    stream_count INTEGER DEFAULT 0,
    UNIQUE (source_id, name)
);

CREATE TABLE IF NOT EXISTS channels (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    auto_name TEXT DEFAULT '',
    name_override INTEGER DEFAULT 0,
    group_title TEXT DEFAULT '',
    group_override INTEGER DEFAULT 0,
    logo TEXT DEFAULT '',
    logo_override INTEGER DEFAULT 0,
    number INTEGER,
    enabled INTEGER DEFAULT 1,
    epg_source_id INTEGER,
    epg_channel_id TEXT,
    epg_manual INTEGER DEFAULT 0,
    epg_match TEXT,  -- how auto_match found the guide: tvg | name | loose
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- normalized name / tvg-id keys that resolve to a merged channel
CREATE TABLE IF NOT EXISTS channel_keys (
    key TEXT PRIMARY KEY,
    channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS streams (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    ext_id TEXT NOT NULL,
    name TEXT NOT NULL,
    tvg_id TEXT DEFAULT '',
    logo TEXT DEFAULT '',
    group_title TEXT DEFAULT '',
    url TEXT NOT NULL,
    headers TEXT DEFAULT '{}',
    catchup TEXT DEFAULT '',
    channel_id INTEGER REFERENCES channels(id) ON DELETE SET NULL,
    pinned_channel_id INTEGER REFERENCES channels(id) ON DELETE SET NULL,
    preference INTEGER DEFAULT 0,
    active INTEGER DEFAULT 1,
    seen_at TEXT,
    status TEXT DEFAULT 'unknown',
    width INTEGER,
    height INTEGER,
    fps REAL,
    vcodec TEXT,
    acodec TEXT,
    bitrate INTEGER,
    checked_at TEXT,
    check_error TEXT,
    fail_count INTEGER DEFAULT 0,
    UNIQUE (source_id, ext_id)
);
CREATE INDEX IF NOT EXISTS idx_streams_channel ON streams(channel_id);

CREATE TABLE IF NOT EXISTS epg_sources (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    priority INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1,
    refresh_hours REAL DEFAULT 12,
    origin_source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
    last_refresh TEXT,
    last_error TEXT,
    channel_count INTEGER DEFAULT 0,
    programme_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS epg_channels (
    epg_source_id INTEGER NOT NULL REFERENCES epg_sources(id) ON DELETE CASCADE,
    xml_id TEXT NOT NULL,
    display_names TEXT DEFAULT '[]',
    icon TEXT DEFAULT '',
    PRIMARY KEY (epg_source_id, xml_id)
);

-- ranked guide matches per channel; rank 0 is mirrored into channels.epg_*
CREATE TABLE IF NOT EXISTS channel_epg (
    channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
    rank INTEGER NOT NULL,
    epg_source_id INTEGER NOT NULL REFERENCES epg_sources(id) ON DELETE CASCADE,
    xml_id TEXT NOT NULL,
    how TEXT,  -- tvg | name | loose | NULL for manual
    PRIMARY KEY (channel_id, rank)
);

CREATE TABLE IF NOT EXISTS name_filters (
    id INTEGER PRIMARY KEY,
    pattern TEXT NOT NULL,
    enabled INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- map provider categories to output groups; first match by position wins
CREATE TABLE IF NOT EXISTS category_rules (
    id INTEGER PRIMARY KEY,
    position INTEGER NOT NULL DEFAULT 0,
    source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
    match_type TEXT NOT NULL DEFAULT 'exact' CHECK (match_type IN ('exact', 'regex')),
    pattern TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT 'map' CHECK (action IN ('map', 'drop')),
    target_group TEXT DEFAULT ''
);

-- AI assistant suggestions waiting for review (or kept as history)
CREATE TABLE IF NOT EXISTS ai_suggestions (
    id INTEGER PRIMARY KEY,
    action TEXT NOT NULL CHECK (action IN ('hide', 'merge', 'group', 'rename')),
    channel_ids TEXT NOT NULL,  -- JSON list; merge target first
    value TEXT DEFAULT '',
    reason TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | applied | dismissed | stale
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- AI chat conversation (one row, provider message list as JSON)
CREATE TABLE IF NOT EXISTS ai_chat (
    id INTEGER PRIMARY KEY,
    value TEXT NOT NULL
);

-- old values of channels the AI chat changed, per reply, for Undo
CREATE TABLE IF NOT EXISTS ai_changes (
    id INTEGER PRIMARY KEY,
    turn INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    field TEXT NOT NULL,  -- enabled | name | group
    old_value TEXT,
    old_override INTEGER
);

-- keys for programs that use the HTTP API; the key itself is never stored
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    prefix TEXT NOT NULL,
    access TEXT NOT NULL DEFAULT 'read' CHECK (access IN ('read', 'full')),
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    last_used_at TEXT,
    last_used_ip TEXT
);

-- people who use the web UI; see users.py. AUTOINCREMENT: a deleted user's id is never given out again
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT,  -- NULL: can only sign in through the outside provider
    role TEXT NOT NULL CHECK (role IN ('admin', 'editor', 'viewer')),
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_login_at TEXT
);

-- accounts at an outside provider that are linked to a user
CREATE TABLE IF NOT EXISTS identities (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (issuer, subject),
    UNIQUE (user_id, issuer)
);

-- open logins; the cookie's token itself is never stored
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

-- channel numbers in Plex; kept while a channel is hidden, so mappings and recordings stay right
CREATE TABLE IF NOT EXISTS plex_channels (
    channel_id INTEGER PRIMARY KEY REFERENCES channels(id) ON DELETE CASCADE,
    number INTEGER NOT NULL UNIQUE,
    active INTEGER NOT NULL DEFAULT 1  -- 1 = in the lineup now
);

-- user's order of output groups in the playlist
CREATE TABLE IF NOT EXISTS group_order (
    name TEXT PRIMARY KEY,
    position INTEGER NOT NULL
);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    # how the playlist points at streams: redirect | proxy | direct
    "output_mode": "redirect",
    # public base URL used inside the playlist, e.g. http://192.168.1.50:8080
    "base_url": "",
    "output_token": "",
    "merge_by_tvg_id": True,
    # merge channels whose guide match is the same guide channel
    "merge_by_epg": True,
    "strip_country_prefix": True,
    "hide_dead_channels": False,
    "new_channels_enabled": True,
    "test_interval_hours": 24,
    "test_workers": 4,
    "test_timeout_seconds": 20,
    "epg_days_past": 1,
    "epg_days_future": 7,
    "number_start": 1,
    # look on GitHub for a newer version when the web UI opens (cached for an hour)
    "update_check": True,
    # HTTP API for programs other than the web UI; see main.auth
    "api_enabled": True,
    "api_key_required": False,
    # web player: height of converted video, and how many conversions may run at once (0 = never convert)
    "player_convert_height": 720,
    "player_max_conversions": 2,
    # AI assistant: "" (off) | anthropic | openai (any OpenAI-compatible server, e.g. Ollama)
    "ai_provider": "",
    "ai_base_url": "",
    "ai_model": "",
    # never returned by the settings API; see main.get_settings
    "ai_api_key": "",
    "ai_batch_size": 300,
    # model context window in tokens; 0 = unknown/large. Learned from "too long" errors.
    "ai_context_tokens": 0,
    # most channels one AI chat reply may change
    "ai_chat_max_changes": 500,
    # Plex Live TV; see plex.py and tuner.py
    "plex_enabled": False,
    "plex_url": "",
    # never returned by the settings API
    "plex_token": "",
    # this app's address as Plex reaches it, set when connecting
    "plex_app_url": "",
    # playlist groups to send; empty = all
    "plex_groups": [],
    "plex_max_channels": 480,
    # tuners announced to Plex; 0 = all connections of the enabled sources
    "plex_tuners": 0,
}


def connect() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        config.ensure_dirs()
        conn = sqlite3.connect(config.DB_PATH, timeout=60, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=60000")
        _local.conn = conn
    return conn


def close_thread_connection() -> None:
    conn = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
        _local.conn = None


# columns added after the first release: (table, column, definition)
_ADDED_COLUMNS = [
    ("channels", "epg_match", "TEXT"),
]


def init() -> None:
    conn = connect()
    conn.executescript(SCHEMA)
    for table, column, definition in _ADDED_COLUMNS:
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    # databases from before ranked guide matches: copy the single match to rank 0
    have = {r["name"] for r in conn.execute("PRAGMA table_info(channels)")}
    if {"epg_source_id", "epg_channel_id", "epg_match"} <= have and \
            conn.execute("SELECT COUNT(*) FROM channel_epg").fetchone()[0] == 0:
        conn.execute(
            """INSERT OR IGNORE INTO channel_epg(channel_id, rank, epg_source_id, xml_id, how)
               SELECT c.id, 0, c.epg_source_id, c.epg_channel_id, c.epg_match FROM channels c
               JOIN epg_sources s ON s.id = c.epg_source_id
               WHERE c.epg_channel_id IS NOT NULL""")


def set_channel_guides(conn, channel_id: int, guides: list[tuple[int, str, str | None]]) -> None:
    """Replace a channel's ranked guide list [(epg_source_id, xml_id, how)] and mirror
    rank 0 into channels.epg_source_id / epg_channel_id / epg_match."""
    conn.execute("DELETE FROM channel_epg WHERE channel_id=?", (channel_id,))
    conn.executemany(
        "INSERT INTO channel_epg(channel_id, rank, epg_source_id, xml_id, how) VALUES(?,?,?,?,?)",
        [(channel_id, i, src, xml, how) for i, (src, xml, how) in enumerate(guides)],
    )
    first = guides[0] if guides else (None, None, None)
    conn.execute("UPDATE channels SET epg_source_id=?, epg_channel_id=?, epg_match=? WHERE id=?",
                 (first[0], first[1], first[2], channel_id))


def sync_primary_guides(conn) -> None:
    """Re-mirror each channel's first remaining guide (after guide sources are deleted)."""
    conn.execute(
        """UPDATE channels SET
             epg_source_id = (SELECT e.epg_source_id FROM channel_epg e WHERE e.channel_id=channels.id
                              ORDER BY e.rank LIMIT 1),
             epg_channel_id = (SELECT e.xml_id FROM channel_epg e WHERE e.channel_id=channels.id
                               ORDER BY e.rank LIMIT 1),
             epg_match = (SELECT e.how FROM channel_epg e WHERE e.channel_id=channels.id
                          ORDER BY e.rank LIMIT 1)""")


def q(sql: str, params: tuple | list | dict = ()) -> list[dict]:
    return [dict(r) for r in connect().execute(sql, params).fetchall()]


def one(sql: str, params: tuple | list | dict = ()) -> dict | None:
    r = connect().execute(sql, params).fetchone()
    return dict(r) if r else None


def run(sql: str, params: tuple | list | dict = ()) -> sqlite3.Cursor:
    return connect().execute(sql, params)


class transaction:
    """BEGIN IMMEDIATE ... COMMIT/ROLLBACK as a context manager."""

    def __enter__(self):
        self.conn = connect()
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.conn.execute("COMMIT")
        else:
            self.conn.execute("ROLLBACK")
        return False


def get_settings() -> dict[str, Any]:
    out = dict(DEFAULT_SETTINGS)
    for row in q("SELECT key, value FROM settings"):
        try:
            out[row["key"]] = json.loads(row["value"])
        except ValueError:
            out[row["key"]] = row["value"]
    return out


def setting(key: str) -> Any:
    row = one("SELECT value FROM settings WHERE key=?", (key,))
    if row is None:
        return DEFAULT_SETTINGS.get(key)
    return json.loads(row["value"])


def set_settings(values: dict[str, Any]) -> None:
    for k, v in values.items():
        if k not in DEFAULT_SETTINGS:
            continue
        run(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (k, json.dumps(v)),
        )


def save_internal(key: str, value: Any) -> None:
    """Store something the app remembers that is not an option; the settings API never shows these."""
    assert key.startswith("_")
    run("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)))
