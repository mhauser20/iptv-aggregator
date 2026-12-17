"""Read live channels out of M3U playlists and Xtream Codes accounts."""
import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlencode, urlsplit

import httpx

DEFAULT_UA = "VLC/3.0.20 LibVLC/3.0.20"
VIDEO_EXT_RE = re.compile(r"\.(mp4|mkv|avi|mov|wmv|flv|webm|m4v|mpg|mpeg|divx)(\?|$)", re.I)
_ATTR_RE = re.compile(r'([\w\-]+)="([^"]*)"')


@dataclass
class ParsedStream:
    ext_id: str
    name: str
    url: str
    tvg_id: str = ""
    logo: str = ""
    group_title: str = ""
    headers: dict = field(default_factory=dict)
    catchup: str = ""


@dataclass
class ParsedPlaylist:
    streams: list[ParsedStream]
    epg_url: str = ""
    skipped_vod: int = 0


def _ext_id_for_url(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def is_vod(url: str, attrs: dict, group: str) -> bool:
    t = attrs.get("tvg-type", "").lower()
    if t in ("movie", "series", "vod"):
        return True
    if t == "live":
        return False
    path = urlsplit(url).path.lower()
    if "/movie/" in path or "/series/" in path:
        return True
    if VIDEO_EXT_RE.search(path) and not attrs.get("tvg-chno"):
        return True
    return False


def parse_m3u(text: str, include_vod: bool = False) -> ParsedPlaylist:
    lines = text.splitlines()
    if not lines or not lines[0].lstrip("﻿").startswith("#EXTM3U"):
        raise ValueError("Not an M3U playlist (missing #EXTM3U header)")
    header_attrs = dict(_ATTR_RE.findall(lines[0]))
    epg_url = header_attrs.get("url-tvg") or header_attrs.get("x-tvg-url") or ""
    epg_url = epg_url.split(",")[0].strip()

    streams: list[ParsedStream] = []
    skipped = 0
    info: str | None = None
    extgrp = ""
    vlcopts: dict[str, str] = {}
    seen: set[str] = set()

    for raw in lines[1:]:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            info, extgrp, vlcopts = line, "", {}
            continue
        if line.startswith("#EXTGRP:"):
            extgrp = line[8:].strip()
            continue
        if line.startswith("#EXTVLCOPT:"):
            k, _, v = line[11:].partition("=")
            k = k.strip().lower()
            if k == "http-user-agent":
                vlcopts["User-Agent"] = v.strip()
            elif k in ("http-referrer", "http-referer"):
                vlcopts["Referer"] = v.strip()
            elif k == "http-origin":
                vlcopts["Origin"] = v.strip()
            continue
        if line.startswith("#"):
            continue
        if info is None:
            continue
        url, headers = line, dict(vlcopts)
        if "|" in url:
            url, _, hdr = url.partition("|")
            for part in hdr.split("&"):
                k, _, v = part.partition("=")
                if k:
                    headers[k.strip()] = unquote(v.strip())
        attrs_part, _, name = info.partition(",")
        # names can contain commas; the title is everything after the first comma
        # that is outside the attribute quotes
        attrs = dict(_ATTR_RE.findall(info))
        m = re.search(r'"\s*,(.*)$', info)
        if m:
            name = m.group(1)
        name = name.strip() or attrs.get("tvg-name", "") or url
        group = attrs.get("group-title", "") or extgrp
        if not include_vod and is_vod(url, attrs, group):
            skipped += 1
            info = None
            continue
        catchup = ""
        if attrs.get("catchup") or attrs.get("catchup-source"):
            catchup = attrs.get("catchup", "default")
        ext_id = _ext_id_for_url(url)
        if ext_id in seen:
            info = None
            continue
        seen.add(ext_id)
        streams.append(
            ParsedStream(
                ext_id=ext_id,
                name=name,
                url=url,
                tvg_id=attrs.get("tvg-id", "").strip(),
                logo=attrs.get("tvg-logo", "").strip(),
                group_title=group.split(";")[0].strip(),
                headers=headers,
                catchup=catchup,
            )
        )
        info = None
    return ParsedPlaylist(streams=streams, epg_url=epg_url, skipped_vod=skipped)


def _client(user_agent: str = "", timeout: float = 60) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": user_agent or DEFAULT_UA},
        timeout=httpx.Timeout(timeout, connect=15),
        follow_redirects=True,
        verify=False,  # IPTV providers commonly serve broken or self-signed certs
    )


def fetch_m3u(url: str, user_agent: str = "") -> ParsedPlaylist:
    if url.startswith("file://"):
        with open(url[7:], encoding="utf-8", errors="replace") as f:
            return parse_m3u(f.read())
    with _client(user_agent, timeout=180) as c:
        r = c.get(url)
        r.raise_for_status()
        return parse_m3u(r.text)


def xtream_base(server: str) -> str:
    server = server.strip().rstrip("/")
    if not re.match(r"^https?://", server):
        server = "http://" + server
    # people paste get.php / player_api.php links; keep scheme://host:port
    parts = urlsplit(server)
    return f"{parts.scheme}://{parts.netloc}"


def xtream_epg_url(server: str, username: str, password: str) -> str:
    return f"{xtream_base(server)}/xmltv.php?" + urlencode({"username": username, "password": password})


def fetch_xtream(server: str, username: str, password: str, user_agent: str = "",
                 output: str = "ts") -> ParsedPlaylist:
    base = xtream_base(server)
    api = f"{base}/player_api.php"
    auth = {"username": username, "password": password}
    with _client(user_agent, timeout=180) as c:
        r = c.get(api, params=auth)
        r.raise_for_status()
        info = r.json()
        user_info = info.get("user_info", {}) if isinstance(info, dict) else {}
        if str(user_info.get("auth", "1")) == "0":
            raise ValueError("Xtream login rejected (auth=0)")
        if user_info.get("status") and user_info["status"].lower() not in ("active",):
            raise ValueError(f"Xtream account status: {user_info['status']}")
        cats = c.get(api, params={**auth, "action": "get_live_categories"}).json() or []
        cat_names = {str(x.get("category_id")): x.get("category_name", "") for x in cats}
        live = c.get(api, params={**auth, "action": "get_live_streams"}).json() or []

    ext = "m3u8" if output == "m3u8" else "ts"
    streams = []
    for s in live:
        sid = s.get("stream_id")
        if sid is None:
            continue
        streams.append(
            ParsedStream(
                ext_id=str(sid),
                name=(s.get("name") or "").strip(),
                url=f"{base}/live/{username}/{password}/{sid}.{ext}",
                tvg_id=(s.get("epg_channel_id") or "").strip(),
                logo=(s.get("stream_icon") or "").strip(),
                group_title=cat_names.get(str(s.get("category_id")), ""),
                catchup="xc" if str(s.get("tv_archive", "0")) == "1" else "",
            )
        )
    return ParsedPlaylist(streams=streams, epg_url=xtream_epg_url(server, username, password))
