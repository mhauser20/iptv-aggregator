"""Build the playlist IPTV Deck reads, and pick the best stream for each channel."""
import json
from collections import defaultdict
from urllib.parse import quote

from . import categories, db
from .normalize import slug

STATUS_RANK = {"ok": 0, "unknown": 1, "dead": 2}


def stream_sort_key(s: dict):
    """Lower sorts first: manual preference, then health, resolution, fps, source priority."""
    return (
        -(s.get("preference") or 0),
        STATUS_RANK.get(s.get("status") or "unknown", 1),
        min(s.get("fail_count") or 0, 5),
        -(s.get("height") or 0),
        -(s.get("fps") or 0),
        -(s.get("source_priority") or 0),
        s["id"],
    )


def channel_streams(channel_id: int) -> list[dict]:
    rows = db.q(
        """SELECT s.*, src.name AS source_name, src.priority AS source_priority,
                  src.user_agent AS source_ua
           FROM streams s JOIN sources src ON src.id=s.source_id
           WHERE s.channel_id=? AND s.active=1 AND src.enabled=1""",
        (channel_id,),
    )
    return sorted(rows, key=stream_sort_key)


def stream_headers(s: dict) -> dict:
    h = json.loads(s.get("headers") or "{}")
    if s.get("source_ua") and not any(k.lower() == "user-agent" for k in h):
        h["User-Agent"] = s["source_ua"]
    return h


def output_channels() -> list[dict]:
    """Enabled channels that have at least one usable stream, numbered and sorted."""
    settings = db.get_settings()
    hide_dead = bool(settings["hide_dead_channels"])
    channels = db.q("SELECT * FROM channels WHERE enabled=1")
    streams_by_channel: dict[int, list[dict]] = defaultdict(list)
    for s in db.q(
        """SELECT s.*, src.priority AS source_priority, src.user_agent AS source_ua
           FROM streams s JOIN sources src ON src.id=s.source_id
           WHERE s.channel_id IS NOT NULL AND s.active=1 AND src.enabled=1"""
    ):
        streams_by_channel[s["channel_id"]].append(s)

    out = []
    for ch in channels:
        sts = sorted(streams_by_channel.get(ch["id"], []), key=stream_sort_key)
        if not sts:
            continue
        if hide_dead and all(s["status"] == "dead" for s in sts):
            continue
        ch = dict(ch)
        ch["streams"] = sts
        out.append(ch)

    # numbering: fixed numbers stay, the rest fill in by group then name
    taken = {c["number"] for c in out if c["number"]}
    gpos = categories.group_positions()
    out.sort(key=lambda c: (c["number"] is None, c["number"] or 0,
                            gpos.get(c["group_title"] or "", 10**6), (c["group_title"] or "").lower(),
                            c["name"].lower()))
    n = int(settings["number_start"] or 1)
    used_ids: set[str] = set()
    for c in out:
        if not c["number"]:
            while n in taken:
                n += 1
            c["number"] = n
            n += 1
        base = c["epg_channel_id"] or slug(c["name"])
        tid, i = base, 2
        while tid in used_ids:
            tid, i = f"{base}.{i}", i + 1
        used_ids.add(tid)
        c["tvg_id"] = tid
    out.sort(key=lambda c: c["number"])
    return out


def _attr(v) -> str:
    return str(v or "").replace('"', "'").replace("\n", " ")


def _direct_url(s: dict) -> str:
    h = stream_headers(s)
    if not h:
        return s["url"]
    return s["url"] + "|" + "&".join(f"{k}={quote(v, safe='')}" for k, v in h.items())


def build_playlist(base_url: str, token: str = "") -> tuple[str, list[dict]]:
    settings = db.get_settings()
    mode = settings["output_mode"]
    base_url = (settings["base_url"] or base_url).rstrip("/")
    tq = f"?token={quote(token)}" if token else ""
    chans = output_channels()
    lines = [f'#EXTM3U url-tvg="{base_url}/epg.xml.gz{tq}" x-tvg-url="{base_url}/epg.xml.gz{tq}"']
    for c in chans:
        best = c["streams"][0]
        if mode == "direct":
            url = _direct_url(best)
        else:
            path = "proxy" if mode == "proxy" else "play"
            ext = ".m3u8" if ".m3u8" in best["url"].lower() and mode != "proxy" else ".ts"
            url = f"{base_url}/{path}/{c['id']}{ext}{tq}"
        attrs = [
            f'tvg-id="{_attr(c["tvg_id"])}"',
            f'tvg-name="{_attr(c["name"])}"',
            f'tvg-chno="{c["number"]}"',
            'tvg-type="live"',
        ]
        if c["logo"]:
            attrs.append(f'tvg-logo="{_attr(c["logo"])}"')
        attrs.append(f'group-title="{_attr(c["group_title"] or "Uncategorized")}"')
        lines.append(f'#EXTINF:-1 {" ".join(attrs)},{c["name"]}')
        lines.append(url)
    return "\n".join(lines) + "\n", chans
