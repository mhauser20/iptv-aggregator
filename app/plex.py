"""Connects this app to a Plex server as a TV tuner and keeps Plex's channel map up to date.

Plex answers 200 to channel maps it ignores and switches off every channel a map leaves out, so
each push sends the complete map and only counts when reading it back shows the same channels.
Only our own tuner and the DVR that holds it are ever changed.
"""
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urlencode, urlsplit

import httpx
from lxml import etree

from . import db, tuner
from .sources import now_iso

log = logging.getLogger(__name__)

PLEX_TV = "https://plex.tv/api/v2"
AUTH_PAGE = "https://app.plex.tv/auth#?"
PRODUCT = "IPTV Aggregator"
GUIDE_EVERY = timedelta(hours=3)  # shortest time between two pushes for guide changes alone
CHECK_EVERY = 60  # minutes between checks when all is well; also the longest pause after failures
READ_BACK = (0, 2, 3, 5)  # seconds to wait before each look at the result


class PlexError(Exception):
    pass


# ---------------------------------------------------------------- stored state

def state() -> dict:
    """Identity and sync results. Kept apart from the options, and never returned as a whole."""
    st = db.setting("_plex_state")
    if not st:
        st = {"secret": secrets.token_urlsafe(18), "device_id": secrets.token_hex(4).upper(),
              "client_id": secrets.token_hex(16)}
        db.run("INSERT OR IGNORE INTO settings(key, value) VALUES('_plex_state', ?)", (json.dumps(st),))
        st = db.setting("_plex_state")
    return st


def remember(**values) -> None:
    state()
    with db.transaction() as conn:
        st = json.loads(conn.execute("SELECT value FROM settings WHERE key='_plex_state'").fetchone()[0])
        st.update(values)
        conn.execute("UPDATE settings SET value=? WHERE key='_plex_state'", (json.dumps(st),))


def base_path() -> str:
    return f"/plex/{state()['secret']}"


def tuner_url() -> str:
    app = (db.setting("plex_app_url") or "").rstrip("/")
    return app + base_path() if app else ""


def is_ours(secret: str) -> bool:
    return bool(db.setting("plex_enabled")) and secrets.compare_digest(secret.encode(), state()["secret"].encode())


# ---------------------------------------------------------------- talking to Plex

def _headers(token: str = "") -> dict:
    h = {"Accept": "application/json", "X-Plex-Product": PRODUCT, "X-Plex-Client-Identifier": state()["client_id"]}
    return h | ({"X-Plex-Token": token} if token else {})


def _xml(el) -> dict:
    out: dict = dict(el.attrib)
    for child in el:
        out.setdefault(child.tag, []).append(_xml(child))
    return out


def _parse(body: bytes) -> dict:
    """The MediaContainer, from JSON or XML; {} when Plex sent something else, such as an empty page."""
    try:
        data = json.loads(body)
        return data.get("MediaContainer") or {} if isinstance(data, dict) else {}
    except ValueError:
        pass
    try:
        root = etree.fromstring(body, etree.XMLParser(resolve_entities=False))
        return _xml(root) if root.tag == "MediaContainer" else {}
    except (etree.XMLSyntaxError, ValueError):
        return {}


def _list(v) -> list[dict]:
    return v if isinstance(v, list) else [v] if v else []


def _call(url: str, token: str, method: str, path: str, params: dict | None = None, timeout: float = 30) -> dict:
    try:
        r = httpx.request(method, url.rstrip("/") + path, params=params, headers=_headers(token), timeout=timeout)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise PlexError(f"Can't reach Plex at {url}: {e or type(e).__name__}")
    if r.status_code in (401, 403):
        raise PlexError("Plex refused the login. Sign in again with the account that owns the server.")
    if r.status_code >= 400:
        raise PlexError(f"Plex answered {r.status_code} to {method} {path.split('?')[0]}")
    box = _parse(r.content)
    if str(box.get("status", "")) == "-1":  # an error dressed as 200
        raise PlexError(f"Plex says: {box.get('message') or 'unknown error'}")
    return box


def _server(method: str, path: str, params: dict | None = None, timeout: float = 30) -> dict:
    return _call(db.setting("plex_url"), db.setting("plex_token"), method, path, params, timeout)


def _plex_tv(method: str, path: str, token: str = "", **kw):
    try:
        r = httpx.request(method, PLEX_TV + path, headers=_headers(token), timeout=20, **kw)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise PlexError(f"plex.tv did not answer as expected: {e or type(e).__name__}")


# ---------------------------------------------------------------- sign in and connect

def sign_in() -> str:
    """Start a sign-in; returns the page to open."""
    pin = _plex_tv("POST", "/pins", params={"strong": "true"})
    remember(pin=pin["id"], account_token="")
    return AUTH_PAGE + urlencode({"clientID": state()["client_id"], "code": pin["code"],
                                  "context[device][product]": PRODUCT})


def check_sign_in() -> bool:
    st = state()
    if st.get("account_token"):
        return True
    if not st.get("pin"):
        return False
    token = _plex_tv("GET", f"/pins/{st['pin']}").get("authToken")
    if token:
        remember(pin=None, account_token=token)
    return bool(token)


def _resources() -> list[dict]:
    token = state().get("account_token")
    if not token:
        raise PlexError("Sign in with Plex first.")
    return [r for r in _plex_tv("GET", "/resources", token, params={"includeHttps": 1})
            if "server" in (r.get("provides") or "").split(",") and r.get("owned")]


def servers() -> list[dict]:
    return [{"id": r["clientIdentifier"], "name": r.get("name") or "Plex server",
             "online": bool(r.get("presence", True))} for r in _resources()]


def _addresses(resource: dict) -> list[str]:
    """Local addresses first, and plain http before Plex's certificate names, which some routers block."""
    out: list[str] = []
    for c in sorted((c for c in resource.get("connections") or [] if not c.get("relay")),
                    key=lambda c: not c.get("local")):
        host = f"[{c['address']}]" if ":" in str(c.get("address")) else c.get("address")
        for url in ((f"http://{host}:{c.get('port')}" if c.get("local") else None), c.get("uri")):
            if url and url not in out:
                out.append(url)
    return out


def _web_address(value: str, what: str) -> str:
    value = (value or "").strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise PlexError(f"{what} must look like http://192.168.1.50:8080")
    return value


def connect(app_url: str, server_id: str = "", url: str = "", token: str = "") -> None:
    """Check the server and save it. Raises PlexError and saves nothing when it can't be used."""
    app_url = _web_address(app_url, "This app's address")
    if server_id:
        res = next((r for r in _resources() if r["clientIdentifier"] == server_id), None)
        if not res:
            raise PlexError("That server is not in your Plex account.")
        token, name, url = res.get("accessToken") or state()["account_token"], res.get("name"), ""
        for candidate in _addresses(res):
            try:
                if _call(candidate, "", "GET", "/identity", timeout=5).get("machineIdentifier") == server_id:
                    url = candidate
                    break
            except PlexError as e:
                log.info("%s", e)
        if not url:
            raise PlexError(f"This app can't reach {name}. Check that Plex is running and on the same network, or "
                            "enter its address by hand.")
    else:
        url = _web_address(url, "The Plex address")
        token = (token or "").strip() or db.setting("plex_token")
        if not token:
            raise PlexError("A Plex token is needed.")
        name = ""
    _call(url, token, "GET", "/media/grabbers/devices")  # refused for anyone but the owner
    db.set_settings({"plex_url": url, "plex_token": token, "plex_app_url": app_url, "plex_enabled": True})
    remember(server_name=name, account_token="", pin=None, fails=0, next_try=None, error=None, pushed_at=None,
             last_sync=None)


# ---------------------------------------------------------------- sync

def _is_our_device(d: dict) -> bool:
    ours = state()["device_id"].lower()
    return ours in (str(d.get("deviceId", "")).lower(), str(d.get("uuid", "")).lower().rsplit("/", 1)[-1])


def _find_device() -> dict | None:
    return next((d for d in _list(_server("GET", "/media/grabbers/devices").get("Device")) if _is_our_device(d)), None)


def _dvrs() -> list[dict]:
    box = _server("GET", "/livetv/dvrs")
    return _list(box.get("Dvr") or box.get("DVR"))  # Plex's docs and its servers spell it differently


def _find_dvr() -> dict | None:
    return next((v for v in _dvrs()
                 if any(_is_our_device(d) for d in _list(v.get("Device")))), None)


def _ensure_device() -> dict:
    uri = tuner_url()
    dev = _find_device()
    if dev and (dev.get("uri") or uri).rstrip("/") == uri:
        return dev
    problem = ""
    # the first path checks the address on current servers; the second is the documented one
    for path in ("/media/grabbers/tv.plex.grabbers.hdhomerun/devices", "/media/grabbers/devices"):
        try:
            _server("POST", path, {"uri": uri})
        except PlexError as e:
            problem = f" ({e})"
        dev = _find_device()
        if dev and (dev.get("uri") or uri).rstrip("/") == uri:
            return dev
    raise PlexError(f"Plex could not add this app as a tuner. Check that the Plex server can open "
                    f"{db.setting('plex_app_url')}{problem}")


def _guide_lineup() -> str:
    return f"lineup://tv.plex.providers.epg.xmltv/{quote(tuner_url() + '/guide.xml', safe='')}#{quote(PRODUCT)}"


def _lineups(dvr: dict) -> list[str]:
    return [x for x in [dvr.get("lineup"), *(v.get("id") or v.get("lineup") for v in _list(dvr.get("Lineup")))] if x]


def _ensure_dvr(dev: dict) -> tuple[dict, bool]:
    guide = tuner_url() + "/guide.xml"
    dvr = _find_dvr()
    if not dvr:
        _server("POST", "/livetv/dvrs", {"language": "eng", "device": dev["uuid"], "lineup": _guide_lineup(),
                                         "lineupTitle": PRODUCT}, timeout=120)
        dvr = _find_dvr()
        if not dvr:
            raise PlexError("Plex did not create the Live TV setup. Is Plex Pass active on the server's account?")
        return dvr, True
    old = [x for x in _lineups(dvr) if guide not in unquote(x)]
    if len(old) == len(_lineups(dvr)) and old:  # this app's address changed
        _server("PUT", f"/livetv/dvrs/{dvr['key']}/lineups", {"lineup": _guide_lineup()}, timeout=120)
        for x in old:
            if "/plex/" + state()["secret"] in unquote(x):
                _server("DELETE", f"/livetv/dvrs/{dvr['key']}/lineups", {"lineup": x})
        dvr = _find_dvr() or dvr
        if not any(guide in unquote(x) for x in _lineups(dvr)):
            raise PlexError("Plex still uses this app's old address for the guide. Remove the app from Plex here "
                            "and connect it again.")
        return dvr, True
    return dvr, False


def _enabled() -> set[str]:
    """The channels that are on in Plex, by our number."""
    dev = _find_device() or {}
    if "ChannelMapping" not in dev:
        dev = next((d for d in _list((_find_dvr() or {}).get("Device")) if _is_our_device(d)), {})
    return {str(m.get("deviceIdentifier")) for m in _list(dev.get("ChannelMapping"))
            if str(m.get("enabled")).lower() in ("1", "true")}


def _push(dev: dict, dvr: dict, numbers: list[str]) -> None:
    params = {"channelsEnabled": ",".join(numbers)}
    for n in numbers:  # tuner and guide use the same number, see tuner.py
        params[f"channelMapping[{n}]"] = params[f"channelMappingByKey[{n}]"] = n
    _server("PUT", f"/media/grabbers/devices/{dev['key']}/channelmap", params, timeout=180)
    for wait in READ_BACK:
        time.sleep(wait)
        if _enabled() == set(numbers):
            break
    else:
        raise PlexError("Plex has not taken over the channels yet. A new setup needs a few minutes to read the "
                        "guide; this is tried again automatically.")
    try:
        _server("POST", f"/livetv/dvrs/{dvr['key']}/reloadGuide", timeout=60)
    except PlexError as e:
        log.info("guide reload: %s", e)  # the map push already makes Plex read the guide


def _sync() -> dict:
    numbers = [str(n) for n in tuner.numbers()]
    if not numbers or not tuner.guide_path().exists():
        raise PlexError("There are no channels to send to Plex. Check the groups chosen here.")
    dev = _ensure_device()
    dvr, new = _ensure_dvr(dev)
    now, st = datetime.now(timezone.utc), state()
    before = _enabled()
    pushed = datetime.fromisoformat(st["pushed_at"]) if st.get("pushed_at") else None
    guide = st.get("guide_rev") != st.get("pushed_rev") and (not pushed or now - pushed >= GUIDE_EVERY)
    if new or guide or before != set(numbers):
        _push(dev, dvr, numbers)
        remember(pushed_at=now.isoformat(), pushed_rev=st.get("guide_rev"))
        return {"pushed": True, "added": len(set(numbers) - before), "removed": len(before - set(numbers))}
    return {"pushed": False, "added": 0, "removed": 0}


def _next_try(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def sync() -> dict | None:
    """Bring Plex in line with the lineup. None when Plex is off. The outcome is stored for the panel."""
    if not db.setting("plex_enabled") or not db.setting("plex_url"):
        return None
    try:
        res = _sync()
    except Exception as e:
        if not isinstance(e, PlexError):
            log.exception("Plex sync failed")
        fails = min(20, (state().get("fails") or 0) + 1)
        remember(error=str(e) or type(e).__name__, fails=fails, next_try=_next_try(min(CHECK_EVERY, 2 ** (fails - 1))))
        return {"error": str(e) or type(e).__name__}
    remember(error=None, fails=0, last_sync=now_iso(), next_try=_next_try(CHECK_EVERY))
    return res


def due() -> bool:
    if not db.setting("plex_enabled") or not db.setting("plex_url"):
        return False
    t = state().get("next_try")
    return not t or datetime.fromisoformat(t) <= datetime.now(timezone.utc)


def refresh(chans: list[dict]) -> None:
    """After a rebuild: new lineup and guide."""
    res = tuner.refresh(chans)
    changes = {"left_out": res["left_out"]}
    if res["guide_changed"]:
        changes["guide_rev"] = secrets.token_hex(4)
    remember(**changes)


def remove(forget: bool = False) -> None:
    """Delete our tuner and DVR in Plex, then disconnect. `forget` disconnects even when that fails."""
    try:
        if db.setting("plex_url"):
            if dvr := _find_dvr():
                others = [d for d in _list(dvr.get("Device")) if not _is_our_device(d)]
                if others:  # someone added a second tuner to it: leave that one alone
                    dev = next(d for d in _list(dvr.get("Device")) if _is_our_device(d))
                    _server("DELETE", f"/livetv/dvrs/{dvr['key']}/devices/{dev['key']}")
                else:
                    _server("DELETE", f"/livetv/dvrs/{dvr['key']}")
            if dev := _find_device():
                _server("DELETE", f"/media/grabbers/devices/{dev['key']}")
    except PlexError:
        if not forget:
            raise
    db.set_settings({"plex_enabled": False, "plex_url": "", "plex_token": ""})
    remember(server_name=None, error=None, fails=0, next_try=None, last_sync=None, pushed_at=None, pushed_rev=None)


def status() -> dict:
    st, url = state(), tuner_url()
    on = bool(db.setting("plex_enabled"))
    return {"enabled": on, "connected": bool(on and db.setting("plex_url")),
            "server_name": st.get("server_name") or None, "server_url": db.setting("plex_url") or "",
            "tuner_url": url, "guide_url": url + "/guide.xml" if url else "",
            "channels": len(tuner.numbers()), "left_out": st.get("left_out") or 0,
            "tuners": tuner.tuner_count(), "watching": tuner.watching,
            "last_sync": st.get("last_sync"), "error": st.get("error"),
            "next_sync": st.get("next_try") if on else None, "signed_in": bool(st.get("account_token"))}
