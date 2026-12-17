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


def _epgenius() -> tuple[list[dict], str | None]:
    try:
        data = _get(EPGENIUS_API).json()
    except Exception as e:
        return [], f"Couldn't read EPGenius ({e})"
    if isinstance(data, dict):  # tolerate {"playlists": [...]}
        data = next((v for v in data.values() if isinstance(v, list)), [])
    out = []
    for p in data if isinstance(data, list) else []:
        if not isinstance(p, dict) or p.get("id") in (None, ""):
            continue
        pid = str(p["id"])
        url = _text(p.get("github_epg_url")) or EPGENIUS_FILE.format(id=pid)
        if not url.startswith(("http://", "https://")):
            continue
        owner, service = _text(p.get("owner")), _text(p.get("service_name") or p.get("service"))
        name = " · ".join(x for x in (f"#{pid}", service, owner) if x)
        detail = " · ".join(x for x in (_text(p.get("countries")), _text(p.get("main_categories"))) if x)
        out.append({"id": pid, "name": name, "detail": detail, "url": url})
    out.sort(key=lambda e: int(e["id"]) if e["id"].isdigit() else 1 << 30)
    return out, None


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
