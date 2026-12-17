"""Catalogs of free public XMLTV guides the user can add as guide sources in one click."""
import html
import logging
import re
import threading
import time

import httpx

from .parsers import DEFAULT_UA

log = logging.getLogger(__name__)

CACHE_SECONDS = 6 * 3600

OPEN_EPG_PAGE = "https://www.open-epg.com/app/guides.php"
OPEN_EPG_FILE = "https://www.open-epg.com/files/{slug}.xml.gz"
EPGENIUS_API = "https://epgenius.org/api/public/playlists"
EPGENIUS_FILE = "https://github.com/ferteque/Curated-M3U-Repository/raw/refs/heads/main/epg{id}.xml.gz"
# EPGenius keeps its guide files in this public GitHub repo; its file list is the fallback catalog.
EPGENIUS_REPO_LIST = "https://api.github.com/repos/ferteque/Curated-M3U-Repository/contents/?ref=main"

# Known EPGenius guides (id -> IPTV service, list owner), used for labels and as the last-resort list.
EPGENIUS_KNOWN = {
    1: ("Strong 8k", "Ferteque"), 2: ("Strong 8k", "jams"), 6: ("Strong 8k", "GanjaRelease"),
    9: ("Trex", "GanjaRelease"), 13: ("Strong 8k", "Ferteque"), 14: ("Strong 8k", "tropaz"),
    15: ("Trex", "tropaz"), 28: ("Eagle 4k / Dream 4k", "z06tim"), 29: ("B1G", "z06tim"),
    31: ("Strong 8k", "Safinn"), 32: ("Strong 8k", "riaba-aggr"), 37: ("Magnum / Golden", "diZMunky"),
    38: ("Strong 8k", "Koalamanx"), 41: ("Dream 4k / Eagle 4k", "SemperSolus"),
    42: ("Strong 8k", "Koalamanx"), 43: ("Strong 8k", "gtbinh"), 47: ("Strong 8k", "Pietro395"),
}

# Country guides listed on the Open-EPG Guides page (December 2026). Used when the page can't be read.
OPEN_EPG_COUNTRIES = (
    "Albania, Argentina, Australia, Austria, Barbados, Belgium, Bolivia, Bosnia, Brazil, Bulgaria, "
    "Canada, Chile, China, Colombia, Costa Rica, Croatia, Cyprus, Czech, Denmark, Dominican, Ecuador, "
    "Egypt, El Salvador, Estonia, Finland, France, Georgia, Germany, Ghana, Greece, Guatemala, Honduras, "
    "Hong Kong, Hungary, Iceland, India, Indonesia, Ireland, Israel, Italy, Ivory Coast, Jamaica, Japan, "
    "Kenya, Korea, Latvia, Lithuania, Luxembourg, Macau, Macedonia, Madagascar, Malawi, Malaysia, Malta, "
    "Mauritius, Mexico, Moldova, Mongolia, Montenegro, Morocco, Mozambique, Namibia, Netherlands, "
    "New Caledonia, New Zealand, Nigeria, Norway, Pakistan, Palestine, Panama, Paraguay, Peru, "
    "Philippines, Poland, Portugal, Puerto Rico, Qatar, Reunion, Romania, Russia, Saudi Arabia, Senegal, "
    "Serbia, Singapore, Slovakia, Slovenia, South Africa, Spain, Sweden, Switzerland, Taiwan, Tanzania, "
    "Thailand, Trinidad, Turkey, UAE, Uganda, Ukraine, United Kingdom, United States, Uruguay, Uzbekistan, "
    "Venezuela, Vietnam, Zambia, Zimbabwe"
).split(", ")

_SPECIAL_NAMES = {"uae": "UAE"}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _name_from_slug(slug: str) -> str:
    if slug in _SPECIAL_NAMES:
        return _SPECIAL_NAMES[slug]
    for n in OPEN_EPG_COUNTRIES:
        if _slug(n) == slug:
            return n
    return slug.capitalize()


def _get(url: str) -> httpx.Response:
    with httpx.Client(headers={"User-Agent": DEFAULT_UA}, follow_redirects=True,
                      timeout=httpx.Timeout(30, connect=10)) as c:
        r = c.get(url)
        r.raise_for_status()
        return r


def _open_epg() -> tuple[list[dict], str | None]:
    entries: dict[str, dict] = {}
    error = None
    try:
        page = _get(OPEN_EPG_PAGE).text
        for m in re.finditer(r"files/([a-z0-9_-]+)\.xml\.gz", page):
            slug = m.group(1)
            entries.setdefault(slug, {"id": slug, "name": _name_from_slug(slug)})
        if not entries:
            error = "Open-EPG page had no guide links; showing the built-in list"
    except Exception as e:  # site down, blocked, or layout change
        error = f"Couldn't read Open-EPG ({e}); showing the built-in list"
    if not entries:
        entries = {_slug(n): {"id": _slug(n), "name": n} for n in OPEN_EPG_COUNTRIES}
    out = []
    for e in entries.values():
        e["detail"] = "Country guide, refreshed daily"
        e["url"] = OPEN_EPG_FILE.format(slug=e["id"])
        out.append(e)
    out.sort(key=lambda e: e["name"].lower())
    return out, error


def _text(v) -> str:
    if isinstance(v, list):
        return ", ".join(str(x) for x in v if x)
    return html.unescape(str(v or "")).strip()


def _epgenius_entry(pid: str, url: str = "", service: str = "", owner: str = "", detail: str = "") -> dict:
    known = EPGENIUS_KNOWN.get(int(pid)) if pid.isdigit() else None
    if known:
        service, owner = service or known[0], owner or known[1]
    name = " · ".join(x for x in (f"Guide {pid}", service, owner) if x)
    return {"id": pid, "name": name, "detail": detail, "url": url or EPGENIUS_FILE.format(id=pid)}


def _epgenius_api() -> list[dict]:
    data = _get(EPGENIUS_API).json()
    if isinstance(data, dict):  # tolerate {"playlists": [...]}
        data = next((v for v in data.values() if isinstance(v, list)), [])
    out = []
    for p in data if isinstance(data, list) else []:
        if not isinstance(p, dict) or p.get("id") in (None, ""):
            continue
        url = _text(p.get("github_epg_url"))
        if url and not url.startswith(("http://", "https://")):
            continue
        detail = " · ".join(x for x in (_text(p.get("countries")), _text(p.get("main_categories"))) if x)
        out.append(_epgenius_entry(str(p["id"]), url, _text(p.get("service_name") or p.get("service")),
                                   _text(p.get("owner")), detail))
    return out


def _epgenius_repo() -> list[dict]:
    files = _get(EPGENIUS_REPO_LIST).json()
    ids = {m.group(1) for f in files if isinstance(f, dict)
           for m in [re.fullmatch(r"epg(\d+)\.xml\.gz", str(f.get("name", "")))] if m}
    return [_epgenius_entry(i) for i in ids]


def _epgenius() -> tuple[list[dict], str | None]:
    """EPGenius's own list when it answers, else the guide files in its GitHub repo, else a built-in list."""
    out, errors = [], []
    for fetch, label in ((_epgenius_api, "EPGenius"), (_epgenius_repo, "the EPGenius guide repo on GitHub")):
        try:
            out = fetch()
        except Exception as e:
            errors.append(f"Couldn't read {label} ({e})")
            continue
        if out:
            break
        errors.append(f"{label} listed no guides")
    error = None
    if not out:
        out = [_epgenius_entry(str(i)) for i in EPGENIUS_KNOWN]
        error = "; ".join(errors) + ". Showing the built-in list."
    for e in out:
        e["detail"] = e["detail"] or "Community guide, updated several times a day"
    out.sort(key=lambda e: int(e["id"]) if e["id"].isdigit() else 1 << 30)
    return out, error


CATALOGS = {
    "open-epg": {
        "title": "Open-EPG", "homepage": "https://www.open-epg.com/", "refresh_hours": 24,
        "note": "Free country guides from open-epg.com. Big countries are large "
                "(United States is about 38 MB compressed) and take a few minutes to index.",
        "fetch": _open_epg,
    },
    "epgenius": {
        "title": "EPGenius", "homepage": "https://epgenius.org/", "refresh_hours": 12,
        "note": "Community guides from epgenius.org, each made for a curated playlist of one IPTV "
                "service. They match by channel name too, so they help even with other providers.",
        "fetch": _epgenius,
    },
}

_cache: dict[str, tuple[float, list[dict], str | None]] = {}
_lock = threading.Lock()


def catalog(key: str, refresh: bool = False) -> tuple[list[dict], str | None]:
    """Entries [{id, name, detail, url}] and an error/notice string (or None)."""
    if key not in CATALOGS:
        raise KeyError(key)
    with _lock:
        hit = _cache.get(key)
    if hit and not refresh and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1], hit[2]
    entries, error = CATALOGS[key]["fetch"]()
    if entries or not hit:
        with _lock:
            _cache[key] = (time.time(), entries, error)
        return entries, error
    return hit[1], error  # keep the last good list when a refresh fails


def clear_cache() -> None:
    with _lock:
        _cache.clear()
