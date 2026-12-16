"""Refresh playlist sources into the streams/groups tables."""
import json
import logging
from datetime import datetime, timezone

from . import db, parsers

log = logging.getLogger(__name__)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def fetch_source(src: dict) -> parsers.ParsedPlaylist:
    if src["type"] == "xtream":
        return parsers.fetch_xtream(
            src["url"], src["username"], src["password"], src["user_agent"], src["xtream_output"]
        )
    return parsers.fetch_m3u(src["url"], src["user_agent"])


def refresh_source(source_id: int) -> dict:
    src = db.one("SELECT * FROM sources WHERE id=?", (source_id,))
    if not src:
        raise ValueError(f"source {source_id} not found")
    try:
        pl = fetch_source(src)
    except Exception as e:  # network, auth or parse failure: keep the old streams
        log.warning("refresh of source %s failed: %s", src["name"], e)
        db.run("UPDATE sources SET last_error=?, last_refresh=? WHERE id=?",
               (str(e)[:500], now_iso(), source_id))
        return {"ok": False, "error": str(e)}

    ts = now_iso()
    with db.transaction() as conn:
        existing_groups = {
            r["name"] for r in conn.execute("SELECT name FROM groups WHERE source_id=?", (source_id,))
        }
        group_counts: dict[str, int] = {}
        for s in pl.streams:
            group_counts[s.group_title] = group_counts.get(s.group_title, 0) + 1
        for g, n in group_counts.items():
            if g in existing_groups:
                conn.execute("UPDATE groups SET stream_count=? WHERE source_id=? AND name=?",
                             (n, source_id, g))
            else:
                conn.execute(
                    "INSERT INTO groups(source_id, name, enabled, stream_count) VALUES(?,?,?,?)",
                    (source_id, g, src["new_groups_enabled"], n),
                )
        conn.execute(
            "UPDATE groups SET stream_count=0 WHERE source_id=? AND name NOT IN (%s)"
            % ",".join("?" * len(group_counts) or ["''"]),
            (source_id, *group_counts.keys()),
        )
        for s in pl.streams:
            conn.execute(
                """INSERT INTO streams(source_id, ext_id, name, tvg_id, logo, group_title, url,
                                       headers, catchup, active, seen_at)
                   VALUES(?,?,?,?,?,?,?,?,?,1,?)
                   ON CONFLICT(source_id, ext_id) DO UPDATE SET
                     name=excluded.name, tvg_id=excluded.tvg_id, logo=excluded.logo,
                     group_title=excluded.group_title, url=excluded.url, headers=excluded.headers,
                     catchup=excluded.catchup, active=1, seen_at=excluded.seen_at""",
                (source_id, s.ext_id, s.name, s.tvg_id, s.logo, s.group_title, s.url,
                 json.dumps(s.headers), s.catchup, ts),
            )
        # streams the provider no longer lists
        conn.execute(
            "UPDATE streams SET active=0 WHERE source_id=? AND (seen_at IS NULL OR seen_at<>?)",
            (source_id, ts),
        )
        conn.execute(
            "UPDATE sources SET last_refresh=?, last_error=NULL, stream_count=?, epg_url=? WHERE id=?",
            (ts, len(pl.streams), pl.epg_url, source_id),
        )
        # the provider's own guide becomes an EPG source automatically
        if pl.epg_url:
            ep = conn.execute("SELECT id, url FROM epg_sources WHERE origin_source_id=?",
                              (source_id,)).fetchone()
            if ep is None:
                conn.execute(
                    "INSERT INTO epg_sources(name, url, origin_source_id, priority) VALUES(?,?,?,?)",
                    (f"{src['name']} guide", pl.epg_url, source_id, src["priority"]),
                )
            elif ep["url"] != pl.epg_url:
                conn.execute("UPDATE epg_sources SET url=? WHERE id=?", (pl.epg_url, ep["id"]))
    return {"ok": True, "streams": len(pl.streams), "skipped_vod": pl.skipped_vod}
