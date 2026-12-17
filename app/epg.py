"""XMLTV guide sources: download, index, match to channels, and build one merged guide."""
import bisect
import gzip
import json
import logging
import shutil
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

import httpx
from lxml import etree

from . import config, db
from .normalize import normalize, normalize_tvg_id
from .parsers import DEFAULT_UA
from .sources import now_iso

log = logging.getLogger(__name__)


def cache_path(epg_source_id: int) -> Path:
    return config.EPG_CACHE_DIR / f"{epg_source_id}.xml"


def _open_xml(path: Path):
    with open(path, "rb") as f:
        magic = f.read(2)
    return gzip.open(path, "rb") if magic == b"\x1f\x8b" else open(path, "rb")


def download(epg_source_id: int) -> None:
    src = db.one("SELECT * FROM epg_sources WHERE id=?", (epg_source_id,))
    if not src:
        raise ValueError("EPG source not found")
    config.ensure_dirs()
    tmp = cache_path(epg_source_id).with_suffix(".tmp")
    url = src["url"]
    if url.startswith("file://"):
        shutil.copyfile(url[7:], tmp)
    else:
        with httpx.Client(headers={"User-Agent": DEFAULT_UA}, follow_redirects=True, verify=False,
                          timeout=httpx.Timeout(600, connect=20)) as c:
            with c.stream("GET", url) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_raw():
                        f.write(chunk)
    # httpx iter_raw keeps Content-Encoding: gzip bodies compressed; _open_xml sniffs either way
    tmp.replace(cache_path(epg_source_id))


def index(epg_source_id: int) -> dict:
    path = cache_path(epg_source_id)
    channels = []
    programmes = 0
    with _open_xml(path) as f:
        for _, el in etree.iterparse(f, events=("end",), tag=("channel", "programme"),
                                     recover=True, huge_tree=True):
            if el.tag == "channel":
                names = [d.text.strip() for d in el.findall("display-name") if d.text]
                icon = el.find("icon")
                channels.append((el.get("id") or "", names, icon.get("src", "") if icon is not None else ""))
            else:
                programmes += 1
            el.clear()
            while el.getprevious() is not None:
                del el.getparent()[0]
    with db.transaction() as conn:
        conn.execute("DELETE FROM epg_channels WHERE epg_source_id=?", (epg_source_id,))
        conn.executemany(
            "INSERT OR IGNORE INTO epg_channels(epg_source_id, xml_id, display_names, icon) VALUES(?,?,?,?)",
            [(epg_source_id, cid, json.dumps(names), icon) for cid, names, icon in channels if cid],
        )
        conn.execute(
            "UPDATE epg_sources SET channel_count=?, programme_count=?, last_refresh=?, last_error=NULL WHERE id=?",
            (len(channels), programmes, now_iso(), epg_source_id),
        )
    return {"channels": len(channels), "programmes": programmes}


def refresh_epg_source(epg_source_id: int) -> dict:
    try:
        download(epg_source_id)
        return {"ok": True, **index(epg_source_id)}
    except Exception as e:
        log.warning("EPG source %s failed: %s", epg_source_id, e)
        db.run("UPDATE epg_sources SET last_error=?, last_refresh=? WHERE id=?",
               (str(e)[:500], now_iso(), epg_source_id))
        return {"ok": False, "error": str(e)}


METHOD_RANK = {"tvg-own": 0, "tvg": 1, "name": 2, "loose": 3}


def auto_match() -> dict:
    """Give every channel without a manual guide choice a ranked list of guide channels.

    Each enabled guide source contributes at most one candidate, found by exact
    tvg-id of any of the channel's streams, then normalized display name, then a
    loose name. The list is ordered by how confident the match is (tvg-id from the
    stream's own provider guide, other tvg-id, name, loose) and then by guide priority.
    """
    strip = bool(db.setting("strip_country_prefix"))
    srcs = db.q("SELECT id, priority, origin_source_id FROM epg_sources WHERE enabled=1 "
                "ORDER BY priority DESC, id")
    order = {s["id"]: i for i, s in enumerate(srcs)}
    origin = {s["id"]: s["origin_source_id"] for s in srcs}
    by_id: dict[str, list[tuple[int, str]]] = defaultdict(list)
    by_name: dict[str, list[tuple[int, str]]] = defaultdict(list)
    by_loose: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for r in db.q("SELECT e.epg_source_id, e.xml_id, e.display_names FROM epg_channels e "
                  "JOIN epg_sources s ON s.id=e.epg_source_id WHERE s.enabled=1"):
        item = (r["epg_source_id"], r["xml_id"])
        by_id[r["xml_id"].strip().lower()].append(item)
        for n in json.loads(r["display_names"]):
            k = normalize(n, strip)
            if k:
                by_name[k].append(item)
            k = normalize(n, strip, loose=True)
            if k:
                by_loose[k].append(item)

    streams_by_channel: dict[int, list[dict]] = defaultdict(list)
    for s in db.q("SELECT channel_id, source_id, tvg_id, name FROM streams "
                  "WHERE channel_id IS NOT NULL AND active=1"):
        streams_by_channel[s["channel_id"]].append(s)

    lists: dict[int, list[tuple[int, str, str]]] = {}
    matched = 0
    for ch in db.q("SELECT id, name FROM channels WHERE epg_manual=0"):
        streams = streams_by_channel.get(ch["id"], [])
        best: dict[int, tuple[int, str, str]] = {}  # epg source -> (method rank, xml_id, how)

        def offer(src_id: int, xml_id: str, method: str) -> None:
            cur = best.get(src_id)
            if cur is None or METHOD_RANK[method] < cur[0]:
                best[src_id] = (METHOD_RANK[method], xml_id, "tvg" if method == "tvg-own" else method)

        for s in streams:
            t = normalize_tvg_id(s["tvg_id"])
            for src_id, xml_id in by_id.get(t, []) if t else []:
                offer(src_id, xml_id, "tvg-own" if origin.get(src_id) == s["source_id"] else "tvg")
        raw = [ch["name"]] + [s["name"] for s in streams]
        for index_, method in ((by_name, "name"), (by_loose, "loose")):
            for n in {normalize(x, strip, loose=(method == "loose")) for x in raw}:
                for src_id, xml_id in index_.get(n, []):
                    offer(src_id, xml_id, method)

        ranked = sorted(best.items(), key=lambda kv: (kv[1][0], order[kv[0]], kv[0]))
        lists[ch["id"]] = [(src_id, xml_id, how) for src_id, (_, xml_id, how) in ranked]
        if ranked:
            matched += 1
    with db.transaction() as conn:
        for cid, guides in lists.items():
            db.set_channel_guides(conn, cid, guides)
    return {"matched": matched, "channels": len(lists)}


def channel_guides(channel_ids: list[int] | None = None) -> dict[int, list[tuple[int, str]]]:
    """channel id -> [(epg_source_id, xml_id)] in rank order (enabled guide sources only)."""
    rows = db.q("SELECT e.channel_id, e.epg_source_id, e.xml_id FROM channel_epg e "
                "JOIN epg_sources s ON s.id=e.epg_source_id AND s.enabled=1 ORDER BY e.channel_id, e.rank")
    out: dict[int, list[tuple[int, str]]] = defaultdict(list)
    wanted = set(channel_ids) if channel_ids is not None else None
    for r in rows:
        if wanted is None or r["channel_id"] in wanted:
            out[r["channel_id"]].append((r["epg_source_id"], r["xml_id"]))
    return out


def _parse_xmltv_time(s: str) -> datetime | None:
    s = (s or "").strip()
    try:
        base = datetime.strptime(s[:14], "%Y%m%d%H%M%S")
    except ValueError:
        return None
    tz = s[14:].strip()
    if tz and (tz[0] in "+-") and len(tz) >= 5:
        sign = 1 if tz[0] == "+" else -1
        off = timedelta(hours=int(tz[1:3]), minutes=int(tz[3:5])) * sign
        return (base - off).replace(tzinfo=timezone.utc)
    return base.replace(tzinfo=timezone.utc)


OVERLAP_TOLERANCE = timedelta(seconds=60)


MAX_PROGRAMME = timedelta(hours=24)


def _overlaps(start: datetime, stop: datetime, taken: list[tuple[datetime, datetime]]) -> bool:
    """taken is sorted by start. Overlaps shorter than OVERLAP_TOLERANCE don't count.
    Programmes longer than MAX_PROGRAMME are assumed not to exist in real guides."""
    j = bisect.bisect_left(taken, (stop - OVERLAP_TOLERANCE, stop)) - 1
    while j >= 0:
        a, b = taken[j]
        if a < start - MAX_PROGRAMME:
            break
        if b > start + OVERLAP_TOLERANCE:
            return True
        j -= 1
    return False


def merge_ranked(cands: list[tuple]) -> tuple[list[tuple], int | None]:
    """Gap-fill one channel's candidates: (rank, start, stop, payload) tuples.

    Every programme of the best rank that has any is kept; lower ranks only fill
    time that is still free. Returns (accepted sorted by start, that best rank).
    """
    if not cands:
        return [], None
    cands = sorted(cands, key=lambda c: (c[0], c[1]))
    top = cands[0][0]
    taken: list[tuple[datetime, datetime]] = []
    accepted = []
    for c in cands:
        rank, start, stop = c[0], c[1], c[2]
        if rank != top and _overlaps(start, stop, taken):
            continue
        bisect.insort(taken, (start, stop))
        accepted.append(c)
    accepted.sort(key=lambda a: a[1])
    return accepted, top


_CHUNK = 4 << 20
_END = b"</programme>"


def _programme_fragments(path: Path, xml_ids: set[str]):
    """Yield (xml_id, bytes of one <programme> element) for the given guide channels.

    Searches the raw text for channel="id" instead of parsing every element, which
    is many times faster on big provider guides; only the hits are parsed.
    """
    needles: dict[bytes, str] = {}
    for x in xml_ids:
        for q in ('"', "'"):
            esc = xml_escape(x, {q: "&quot;" if q == '"' else "&apos;"})
            needles[f"channel={q}{esc}{q}".encode()] = x
    tail = b""
    with _open_xml(path) as f:
        while True:
            chunk = f.read(_CHUNK)
            buf = tail + chunk
            if chunk:
                cut = buf.rfind(_END)
                if cut < 0:
                    tail = buf
                    continue
                cut += len(_END)
                head, tail = buf[:cut], buf[cut:]
            else:
                head, tail = buf, b""
            for needle, xml_id in needles.items():
                pos = head.find(needle)
                while pos >= 0:
                    a = head.rfind(b"<programme", 0, pos)
                    if a >= 0 and head.find(b">", a, pos) < 0:  # needle is inside the opening tag
                        b = head.find(_END, pos)
                        if b >= 0:
                            yield xml_id, head[a:b + len(_END)]
                    pos = head.find(needle, pos + 1)
            if not chunk:
                return


_RECOVER = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
_listing_cache: dict[tuple, list[dict]] = {}


def listings(epg_source_id: int, xml_id: str, lo: datetime, hi: datetime) -> list[dict]:
    """Programmes of one guide channel overlapping [lo, hi], sorted by start.

    Each item: start, stop (datetimes, UTC), title, subtitle, desc. Results are
    cached in memory per guide file version; nothing here is a setting.
    """
    path = cache_path(epg_source_id)
    if not path.exists():
        return []
    key = (epg_source_id, xml_id, path.stat().st_mtime_ns, lo.replace(minute=0, second=0, microsecond=0), hi - lo)
    hit = _listing_cache.get(key)
    if hit is not None:
        return hit
    out, seen = [], set()
    for _, frag in _programme_fragments(path, {xml_id}):
        el = etree.fromstring(frag, _RECOVER)
        if el is None:
            continue
        start = _parse_xmltv_time(el.get("start"))
        stop = _parse_xmltv_time(el.get("stop")) or start
        if not start or stop < lo or start > hi or (start, el.findtext("title")) in seen:
            continue
        seen.add((start, el.findtext("title")))
        out.append({"start": start, "stop": stop, "title": (el.findtext("title") or "").strip(),
                    "subtitle": (el.findtext("sub-title") or "").strip(),
                    "desc": (el.findtext("desc") or "").strip()[:400]})
    out.sort(key=lambda p: p["start"])
    if len(_listing_cache) > 200:
        _listing_cache.clear()
    _listing_cache[key] = out
    return out


def compare(guides: list[tuple[int, str]], lo: datetime, hi: datetime) -> dict:
    """Listings of each guide (in rank order) and the gap-filled result the player gets."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as ex:
        per = list(ex.map(lambda g: listings(g[0], g[1], lo, hi), guides))
    cands = [(rank, p["start"], p["stop"], p) for rank, progs in enumerate(per) for p in progs]
    accepted, _ = merge_ranked(cands)
    merged = [{**p, "rank": rank} for rank, _, _, p in accepted]
    return {"guides": per, "merged": merged}


def build(output_channels: list[dict], out_path: Path | None = None) -> dict:
    """Write the merged guide for the channels in the output playlist.

    output_channels: dicts with id, tvg_id (id written to the playlist), name, logo.
    Each channel's guides come from channel_epg in rank order. All programmes of
    the first guide are kept; later guides only fill time the earlier ones leave
    empty. Every guide file is read once.
    """
    config.ensure_dirs()
    out_path = out_path or (config.OUTPUT_DIR / "epg.xml")
    days_past = float(db.setting("epg_days_past") or 1)
    days_future = float(db.setting("epg_days_future") or 7)
    now = datetime.now(timezone.utc)
    lo, hi = now - timedelta(days=days_past), now + timedelta(days=days_future)

    guides = channel_guides([ch["id"] for ch in output_channels])
    # (epg source, xml id) -> [(playlist tvg id, rank)]
    wanted: dict[int, dict[str, list[tuple[str, int]]]] = defaultdict(lambda: defaultdict(list))
    for ch in output_channels:
        lst = guides.get(ch["id"])
        if not lst and ch.get("epg_source_id") and ch.get("epg_channel_id"):
            lst = [(ch["epg_source_id"], ch["epg_channel_id"])]  # set outside the ranked list
        for rank, (src_id, xml_id) in enumerate(lst or []):
            wanted[src_id][xml_id].append((ch["tvg_id"], rank))

    # playlist tvg id -> [(rank, start, stop, xml bytes)]
    candidates: dict[str, list[tuple[int, datetime, datetime, bytes]]] = defaultdict(list)
    for src_id, idmap in wanted.items():
        path = cache_path(src_id)
        if not path.exists():
            continue
        try:
            with _open_xml(path) as f:
                for _, el in etree.iterparse(f, events=("end",), tag="programme",
                                             recover=True, huge_tree=True):
                    targets = idmap.get(el.get("channel", ""))
                    if targets:
                        start = _parse_xmltv_time(el.get("start"))
                        stop = _parse_xmltv_time(el.get("stop")) or start
                        if start and stop and stop >= lo and start <= hi:
                            el.tail = None
                            for tvg_id, rank in targets:
                                el.set("channel", tvg_id)
                                candidates[tvg_id].append(
                                    (rank, start, stop, etree.tostring(el, encoding="UTF-8")))
                    el.clear()
                    while el.getprevious() is not None:
                        del el.getparent()[0]
        except etree.XMLSyntaxError as e:
            log.warning("EPG source %s unreadable: %s", src_id, e)

    tmp = out_path.with_suffix(".tmp")
    written = filled = 0
    with open(tmp, "wb") as out:
        out.write(b'<?xml version="1.0" encoding="UTF-8"?>\n'
                  b'<tv generator-info-name="iptv-aggregator">\n')
        for ch in output_channels:
            el = etree.Element("channel", id=ch["tvg_id"])
            etree.SubElement(el, "display-name").text = ch["name"]
            if ch.get("logo"):
                etree.SubElement(el, "icon", src=ch["logo"])
            out.write(etree.tostring(el, encoding="UTF-8") + b"\n")
        for ch in output_channels:
            cands = candidates.pop(ch["tvg_id"], [])
            if not cands:
                continue
            accepted, top = merge_ranked(cands)
            for _, _, _, xml in accepted:
                out.write(xml + b"\n")
            written += len(accepted)
            filled += sum(1 for a in accepted if a[0] != top)
        out.write(b"</tv>\n")
    tmp.replace(out_path)
    with open(out_path, "rb") as fi, gzip.open(str(out_path) + ".gz.tmp", "wb", compresslevel=6) as fo:
        shutil.copyfileobj(fi, fo)
    Path(str(out_path) + ".gz.tmp").replace(str(out_path) + ".gz")
    return {"channels": len(output_channels), "programmes": written, "gap_filled": filled}
