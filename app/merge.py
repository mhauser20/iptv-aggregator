"""Group streams from every source into merged channels.

Streams are the same channel when their normalized names match, or (optionally)
when they carry the same tvg-id. After guide matching, channels matched to the
same guide channel can also be merged (merge_by_guide). A stream the user moved by hand is pinned to its
channel and skips matching. Channels keep their id across rebuilds through the
channel_keys table, so renames, numbers and EPG choices stick.
"""
import logging
import re
from collections import Counter, defaultdict

from . import categories, db
from .normalize import clean_display_name, normalize, normalize_tvg_id

log = logging.getLogger(__name__)


class _DSU:
    def __init__(self):
        self.parent: dict[int, int] = {}

    def find(self, x: int) -> int:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def compiled_name_filters() -> list[re.Pattern]:
    out = []
    for f in db.q("SELECT pattern FROM name_filters WHERE enabled=1"):
        try:
            out.append(re.compile(f["pattern"], re.I))
        except re.error:
            log.warning("bad name filter %r ignored", f["pattern"])
    return out


def eligible_streams() -> list[dict]:
    rows = db.q(
        """SELECT s.id, s.name, s.tvg_id, s.logo, s.group_title, s.pinned_channel_id,
                  src.priority AS source_priority, src.id AS source_id
           FROM streams s
           JOIN sources src ON src.id = s.source_id AND src.enabled = 1
           LEFT JOIN groups g ON g.source_id = s.source_id AND g.name = s.group_title
           WHERE s.active = 1 AND COALESCE(g.enabled, 1) = 1"""
    )
    filters = compiled_name_filters()
    if filters:
        rows = [r for r in rows if not any(f.search(r["name"]) for f in filters)]
    # category rules: map provider categories to output groups, or drop them
    rules = categories.load()
    out = []
    for r in rows:
        g = rules.resolve(r["source_id"], r["group_title"])
        if g is categories.DROP:
            continue
        r["out_group"] = g
        out.append(r)
    return out


def _pick(values: list[tuple[int, str]]) -> str:
    """Most common non-empty value; ties go to the higher-priority source."""
    vals = [(p, v) for p, v in values if v]
    if not vals:
        return ""
    counts = Counter(v for _, v in vals)
    best_prio = {}
    for p, v in vals:
        best_prio[v] = max(best_prio.get(v, -10**9), p)
    return max(counts, key=lambda v: (counts[v], best_prio[v], any(c.islower() for c in v)))


def rebuild_channels() -> dict:
    settings = db.get_settings()
    strip = bool(settings["strip_country_prefix"])
    by_tvg = bool(settings["merge_by_tvg_id"])
    streams = eligible_streams()

    existing_channels = {r["id"] for r in db.q("SELECT id FROM channels")}
    dsu = _DSU()
    key_owner: dict[str, int] = {}  # key -> first stream id that had it
    stream_keys: dict[int, list[str]] = {}
    pinned: dict[int, int] = {}

    for s in streams:
        if s["pinned_channel_id"] and s["pinned_channel_id"] in existing_channels:
            pinned[s["id"]] = s["pinned_channel_id"]
            continue
        keys = ["n:" + normalize(s["name"], strip)]
        t = normalize_tvg_id(s["tvg_id"]) if by_tvg else ""
        if t:
            keys.append("t:" + t)
        stream_keys[s["id"]] = keys
        dsu.find(s["id"])
        for k in keys:
            if k in key_owner:
                dsu.union(s["id"], key_owner[k])
            else:
                key_owner[k] = s["id"]

    components: dict[int, list[int]] = defaultdict(list)
    for sid in stream_keys:
        components[dsu.find(sid)].append(sid)

    by_id = {s["id"]: s for s in streams}
    key_map = {r["key"]: r["channel_id"] for r in db.q("SELECT key, channel_id FROM channel_keys")}
    new_enabled = 1 if settings["new_channels_enabled"] else 0
    assignment: dict[int, int] = dict(pinned)
    created = 0

    with db.transaction() as conn:
        for members in components.values():
            keys = {k for sid in members for k in stream_keys[sid]}
            votes = Counter(key_map[k] for k in keys if k in key_map)
            if votes:
                channel_id = max(votes, key=lambda c: (votes[c], -c))
            else:
                prio_names = [(by_id[m]["source_priority"], clean_display_name(by_id[m]["name"], strip))
                              for m in members]
                name = _pick(prio_names) or by_id[members[0]]["name"]
                cur = conn.execute(
                    "INSERT INTO channels(name, auto_name, enabled) VALUES(?,?,?)",
                    (name, name, new_enabled),
                )
                channel_id = cur.lastrowid
                created += 1
            for k in keys:
                if k not in key_map:
                    key_map[k] = channel_id
                    conn.execute("INSERT OR IGNORE INTO channel_keys(key, channel_id) VALUES(?,?)",
                                 (k, channel_id))
            for m in members:
                assignment[m] = channel_id

        conn.execute("UPDATE streams SET channel_id=NULL")
        conn.executemany("UPDATE streams SET channel_id=? WHERE id=?",
                         [(c, s) for s, c in assignment.items()])

        # refresh auto-derived channel attributes
        members_by_channel: dict[int, list[dict]] = defaultdict(list)
        for sid, cid in assignment.items():
            members_by_channel[cid].append(by_id[sid])
        for cid, members in members_by_channel.items():
            name = _pick([(m["source_priority"], clean_display_name(m["name"], strip)) for m in members])
            group = _pick([(m["source_priority"], m["out_group"]) for m in members])
            logo = _pick([(m["source_priority"], m["logo"]) for m in members])
            conn.execute(
                """UPDATE channels SET auto_name=?,
                       name=CASE WHEN name_override=1 THEN name ELSE ? END,
                       group_title=CASE WHEN group_override=1 THEN group_title ELSE ? END,
                       logo=CASE WHEN logo_override=1 THEN logo ELSE ? END
                   WHERE id=?""",
                (name, name, group, logo, cid),
            )

    result = {"streams": len(streams), "channels": len(set(assignment.values())), "created": created}
    log.info("rebuilt channels: %s", result)
    return result


def merge_channels(target_id: int, source_ids: list[int]) -> None:
    """Fold channels into target: their streams and match keys move over."""
    with db.transaction() as conn:
        for sid in source_ids:
            if sid == target_id:
                continue
            conn.execute("UPDATE channel_keys SET channel_id=? WHERE channel_id=?", (target_id, sid))
            conn.execute("UPDATE streams SET pinned_channel_id=? WHERE pinned_channel_id=?",
                         (target_id, sid))
            conn.execute("UPDATE streams SET channel_id=? WHERE channel_id=?", (target_id, sid))
            conn.execute("DELETE FROM channels WHERE id=?", (sid,))


_FEED_WORDS = {"east", "west", "pacific", "mountain", "central"}
_TIMESHIFT_RE = re.compile(r"(?:\+|\bplus\s*)(\d+)\b", re.I)


def _feed_variant(name: str) -> tuple:
    """Timeshift (+1) and regional feed words that make a channel a different
    feed of the same guide channel."""
    n = (name or "").lower()
    shift = tuple(sorted(set(_TIMESHIFT_RE.findall(n))))
    feeds = tuple(sorted(_FEED_WORDS & set(re.split(r"[^a-z]+", n))))
    return shift, feeds


def merge_by_guide() -> dict:
    """Merge channels whose guide match is the same guide channel.

    Only confident matches count (tvg-id, exact name, or chosen by hand); loose
    name matches never merge. Different feeds (+1, East/West) stay apart, and a
    channel the user built by hand (all streams pinned) is left alone. Uses
    merge_channels, so match keys move and the merge holds across rebuilds.
    """
    if not db.setting("merge_by_epg"):
        return {"merged": 0}
    rows = db.q(
        """SELECT c.id, c.name, c.auto_name, c.enabled, c.name_override, c.epg_manual,
                  c.epg_source_id, c.epg_channel_id,
                  COUNT(s.id) AS streams, COUNT(s.pinned_channel_id) AS pinned
           FROM channels c JOIN streams s ON s.channel_id = c.id
           WHERE c.epg_source_id IS NOT NULL AND c.epg_channel_id IS NOT NULL
             AND (c.epg_manual = 1 OR c.epg_match IN ('tvg', 'name'))
           GROUP BY c.id"""
    )
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        if r["pinned"] == r["streams"]:
            continue  # hand-built by the user
        variant = _feed_variant(r["auto_name"] or r["name"])
        groups[(r["epg_source_id"], r["epg_channel_id"].strip().lower(), variant)].append(r)

    merged = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        target = min(members, key=lambda c: (-c["enabled"], -max(c["name_override"], c["epg_manual"]), c["id"]))
        others = [c["id"] for c in members if c["id"] != target["id"]]
        merge_channels(target["id"], others)
        merged += len(others)
        log.info("merged channels %s into %s (same guide channel %s)",
                 others, target["id"], target["epg_channel_id"])
    return {"merged": merged}


def detach_stream(stream_id: int, new_channel_name: str | None = None) -> int:
    """Split one stream out into its own channel (pinned so it stays split)."""
    s = db.one("SELECT * FROM streams WHERE id=?", (stream_id,))
    if not s:
        raise ValueError("stream not found")
    strip = bool(db.setting("strip_country_prefix"))
    name = new_channel_name or clean_display_name(s["name"], strip)
    group = categories.load().resolve(s["source_id"], s["group_title"])
    group = s["group_title"] if group is categories.DROP else group
    with db.transaction() as conn:
        cid = conn.execute(
            "INSERT INTO channels(name, auto_name, name_override, group_title, logo, enabled) "
            "VALUES(?,?,?,?,?,1)",
            (name, name, 1 if new_channel_name else 0, group, s["logo"]),
        ).lastrowid
        conn.execute("UPDATE streams SET pinned_channel_id=?, channel_id=? WHERE id=?",
                     (cid, cid, stream_id))
    return cid


def move_stream(stream_id: int, channel_id: int) -> None:
    db.run("UPDATE streams SET pinned_channel_id=?, channel_id=? WHERE id=?",
           (channel_id, channel_id, stream_id))


def delete_empty_channels() -> int:
    cur = db.run("DELETE FROM channels WHERE id NOT IN "
                 "(SELECT DISTINCT channel_id FROM streams WHERE channel_id IS NOT NULL)")
    return cur.rowcount
