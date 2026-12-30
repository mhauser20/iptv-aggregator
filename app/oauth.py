"""Signing in through an outside provider: OpenID Connect (such as PocketID) or plain OAuth 2.0 (such as GitHub).

Authorization code flow with PKCE. The identity comes from the user info endpoint; for OpenID Connect the ID token
must agree with it. That token is read from the token endpoint over our own connection, where OpenID Connect
allows relying on the connection instead of the token's signature.
"""
import base64
import hashlib
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit, urlunsplit

import httpx

from . import db, users

log = logging.getLogger("app.oauth")

TIMEOUT = 10
KEEP_DESCRIPTION = 3600  # seconds
SIGN_IN_TIME = 600       # seconds to finish a sign-in
MOST_SIGN_INS = 1000


class SignInError(Exception):
    """`code` is one of the few that the web UI has a text for. The rest is for the log only."""

    def __init__(self, code: str, reason: str = ""):
        super().__init__(reason or code)
        self.code = code


# ---------------------------------------------------------------- settings

def _address(url: str, what: str, only_host: bool = False) -> str:
    url = url.strip()
    try:
        u = urlsplit(url)
        ok = u.scheme in ("http", "https") and u.hostname and not u.username and not u.fragment and (u.port or 1)
    except ValueError:
        ok = False
    if not ok or re.search(r"[\s\"<>\\]", url) or only_host and (u.path.strip("/") or u.query):
        example = "http://192.168.1.50:8080" if only_host else "https://id.example.com"
        raise users.Refused(400, f"{what} must look like {example}")
    return f"{u.scheme}://{u.netloc.lower()}" if only_host else url


ADDRESSES = {"provider_url": "The provider's address", "authorize_url": "The authorize address",
             "token_url": "The token address", "userinfo_url": "The user info address"}


def clean(new: dict, saved: dict) -> dict:
    """The settings after a change, checked. Raises users.Refused."""
    new = {k: v.strip() if isinstance(v, str) else v for k, v in new.items()}
    secret = new.pop("client_secret", None)
    if secret:
        new["client_secret"] = "" if secret == "clear" else secret
    for k in ("session_days", "provider_enabled", "auto_create", "provider_kind", "auto_role"):
        if new.get(k, True) is None:  # blank must not read as a choice
            new.pop(k)
    cfg = {**saved, **{k: "" if v is None else v for k, v in new.items()}}
    if cfg["app_url"]:
        cfg["app_url"] = _address(cfg["app_url"], "This app's address", only_host=True)
    for k, what in ADDRESSES.items():
        if cfg[k]:
            cfg[k] = _address(cfg[k], what)
    cfg["provider_url"] = cfg["provider_url"].removesuffix("/.well-known/openid-configuration").rstrip("/")
    if cfg["provider_enabled"]:
        need = {"provider_name": "a name for the button", "app_url": "this app's address", "client_id": "the client ID"}
        need |= {"provider_url": "the provider's address"} if cfg["provider_kind"] == "oidc" else {
            "authorize_url": "the authorize address", "token_url": "the token address",
            "userinfo_url": "the user info address", "id_field": "the field with the user's id"}
        missing = [text for k, text in need.items() if not cfg[k]]
        if missing:
            raise users.Refused(400, "To switch the provider on, fill in " + ", ".join(missing))
    return cfg


def issuer(cfg: dict) -> str:
    """What links belong to: a link counts only for the provider it was made with. For plain OAuth that includes the
    id field, because the same text means another person in another field."""
    if cfg["provider_kind"] == "oidc":
        return cfg["provider_url"]
    return f"{cfg['authorize_url']}#{cfg['id_field']}" if cfg["authorize_url"] else ""


def ready(cfg: dict) -> bool:
    return bool(cfg["enabled"] and cfg["provider_enabled"])


def callback(cfg: dict) -> str:
    return cfg["app_url"] + "/auth/callback"


# ---------------------------------------------------------------- the provider's addresses

_known: dict[str, tuple[float, dict]] = {}


def _request(method: str, url: str, **kw) -> httpx.Response:
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as c:
            return c.request(method, url, **kw)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise SignInError("provider", f"{urlsplit(url).hostname}: {type(e).__name__}")


def _json(r: httpx.Response, what: str) -> dict:
    try:
        data = r.json()
    except ValueError:
        data = None
    if r.status_code != 200 or not isinstance(data, dict):
        raise SignInError("provider", f"{what} answered {r.status_code}"
                                      f"{'' if isinstance(data, dict) else ' without a JSON object'}")
    return data


def describe(cfg: dict, fresh: bool = False) -> dict:
    """The provider's addresses: {authorize, token, userinfo, issuer, basic}."""
    if cfg["provider_kind"] == "oauth":
        return {"authorize": cfg["authorize_url"], "token": cfg["token_url"], "userinfo": cfg["userinfo_url"],
                "issuer": "", "basic": False}
    base = cfg["provider_url"]
    at, d = _known.get(base, (0, None))
    if d and not fresh and time.monotonic() - at < KEEP_DESCRIPTION:
        return d
    data = _json(_request("GET", base + "/.well-known/openid-configuration"), "the provider's description")
    if str(data.get("issuer", "")).rstrip("/") != base:
        raise SignInError("provider", "the provider's description belongs to another address")
    d = {"issuer": data["issuer"], "authorize": data.get("authorization_endpoint"), "token": data.get("token_endpoint"),
         "userinfo": data.get("userinfo_endpoint"),
         "basic": "client_secret_basic" in (data.get("token_endpoint_auth_methods_supported")
                                            or ["client_secret_basic"])}
    for k in ("authorize", "token", "userinfo"):
        if not isinstance(d[k], str) or not d[k].startswith(("https://", "http://")):
            raise SignInError("provider", f"the provider's description has no {k} address")
    _known.clear()  # only one provider at a time
    _known[base] = (time.monotonic(), d)
    return d


def test(cfg: dict) -> str | None:
    """None when the provider answers, else what is wrong, in words for the admin."""
    if cfg["provider_kind"] == "oidc":
        if not cfg["provider_url"]:
            return "Fill in the provider's address first."
        try:
            describe(cfg, fresh=True)
        except SignInError as e:
            log.info("provider test: %s", e)
            if "another address" in str(e):
                return "The description found there belongs to another address. Use the exact address (issuer) that " \
                       "the provider shows."
            return f"The provider's description could not be read from {cfg['provider_url']}. Check the address."
        return None
    for k in ("authorize_url", "token_url", "userinfo_url"):
        if not cfg[k]:
            return "Fill in all three addresses first."
        try:
            r = _request("GET", cfg[k])
        except SignInError:
            return f"{ADDRESSES[k]} doesn't answer."
        if r.status_code == 404 and k != "token_url" or r.status_code >= 500:  # some hide a token address from GET
            return f"{ADDRESSES[k]} answered with error {r.status_code}."
    return None


# ---------------------------------------------------------------- signing in

_lock = threading.Lock()
_open: dict[str, dict] = {}  # state -> what we need to know when the browser comes back; oldest first


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def begin(cfg: dict, user_id: int | None = None) -> tuple[str, str]:
    """(address at the provider, value for a short-lived cookie). `user_id` to link instead of logging in."""
    where = describe(cfg)
    state, nonce, verifier, browser = (secrets.token_urlsafe(32) for _ in range(4))
    with _lock:
        for old in [k for k, v in _open.items() if time.monotonic() - v["at"] > SIGN_IN_TIME]:
            del _open[old]
        while len(_open) >= MOST_SIGN_INS:
            del _open[next(iter(_open))]
        _open[state] = {"at": time.monotonic(), "nonce": nonce, "verifier": verifier, "browser": browser,
                        "user_id": user_id, "cfg": cfg}
    u = urlsplit(where["authorize"])
    query = {"response_type": "code", "client_id": cfg["client_id"], "redirect_uri": callback(cfg), "state": state,
             "code_challenge": _challenge(verifier), "code_challenge_method": "S256"}
    if cfg["provider_kind"] == "oidc":
        query |= {"scope": "openid profile email", "nonce": nonce}
    elif cfg["scope"]:
        query["scope"] = cfg["scope"]
    query = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k not in query] + list(query.items())
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode(query), "")), browser


def take(state: str, browser: str | None) -> dict:
    """The sign-in that this answer belongs to. It is gone afterwards, so an answer counts only once."""
    with _lock:
        entry = _open.pop(state, None)
    if not entry or time.monotonic() - entry["at"] > SIGN_IN_TIME:
        raise SignInError("expired", "unknown, used or expired sign-in")
    if not browser or not secrets.compare_digest(browser.encode(), entry["browser"].encode()):
        raise SignInError("expired", "answer in another browser")
    return entry


def _claims(token) -> dict:
    try:
        part = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (AttributeError, IndexError, ValueError):
        data = None
    if not isinstance(data, dict):
        raise SignInError("failed", "no readable ID token")
    return data


def _check_id_token(claims: dict, entry: dict, issuer_: str, subject: str) -> None:
    client = entry["cfg"]["client_id"]
    aud = claims.get("aud")
    aud = aud if isinstance(aud, list) else [aud]
    exp = claims.get("exp")
    for wrong, what in (
            (claims.get("iss") != issuer_, "issuer"),
            (client not in aud or len(aud) > 1 and claims.get("azp") != client, "audience"),
            (not isinstance(exp, (int, float)) or exp < time.time() - 60, "expiry"),
            (claims.get("nonce") != entry["nonce"], "nonce"),
            (claims.get("sub") != subject, "subject")):
        if wrong:
            raise SignInError("failed", f"the ID token has the wrong {what}")


def finish(entry: dict, code: str) -> dict:
    """Who signed in: {issuer, subject, name, names}. `names` are suggestions for a new user, best first."""
    cfg = entry["cfg"]
    where = describe(cfg)
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": callback(cfg),
            "code_verifier": entry["verifier"]}
    headers = {"Accept": "application/json"}
    if cfg["client_secret"] and where["basic"]:
        login = f"{quote_plus(cfg['client_id'])}:{quote_plus(cfg['client_secret'])}"
        headers["Authorization"] = "Basic " + base64.b64encode(login.encode()).decode()
    else:
        form["client_id"] = cfg["client_id"]
        if cfg["client_secret"]:
            form["client_secret"] = cfg["client_secret"]
    answer = _json(_request("POST", where["token"], data=form, headers=headers), "the token address")
    token = answer.get("access_token")
    if not isinstance(token, str) or not token:
        raise SignInError("failed", "the provider gave no access token")  # GitHub reports a wrong secret this way
    info = _json(_request("GET", where["userinfo"], headers={"Accept": "application/json",
                                                             "Authorization": f"Bearer {token}"}),
                 "the user info address")

    oidc = cfg["provider_kind"] == "oidc"
    subject = info.get("sub" if oidc else cfg["id_field"])
    if isinstance(subject, int) and not isinstance(subject, bool) and not oidc:
        subject = str(subject)
    if not isinstance(subject, str) or not 0 < len(subject) <= 255:
        raise SignInError("failed", "the user info has no usable id")
    if oidc:
        _check_id_token(_claims(answer.get("id_token")), entry, where["issuer"], subject)
    email = info.get("email")
    names = [info.get("preferred_username" if oidc else cfg["name_field"]),
             email.split("@")[0] if isinstance(email, str) else None]
    names = [n for n in names if isinstance(n, str) and n]
    return {"issuer": issuer(cfg), "subject": subject, "name": names[0][:100] if names else "", "names": names}


# ---------------------------------------------------------------- linked accounts

def _add_link(conn, uid: int, who: dict) -> None:
    conn.execute("INSERT INTO identities(issuer, subject, user_id, name, created_at) VALUES(?,?,?,?,?)",
                 (who["issuer"], who["subject"], uid, who["name"], users._stamp(users.now())))


def _linked_user(who: dict) -> dict | None:
    return db.one("""SELECT u.* FROM users u JOIN identities i ON i.user_id=u.id WHERE i.issuer=? AND i.subject=?""",
                  (who["issuer"], who["subject"]))


def link(uid: int, who: dict) -> None:
    with db.transaction() as conn:
        owner = _linked_user(who)
        if owner:
            if owner["id"] == uid:
                return
            raise SignInError("taken", "the account is linked to another user")
        try:
            _add_link(conn, uid, who)
        except sqlite3.IntegrityError:
            raise SignInError("failed", "the user is gone or already has a link")


def unlink(uid: int) -> None:
    """All of the user's links, also those of an earlier provider, so that none can come back to life."""
    db.run("DELETE FROM identities WHERE user_id=?", (uid,))


def user_for(cfg: dict, who: dict) -> dict:
    """The user to log in. A name or email address never leads to an existing user: many providers let people choose
    them freely."""
    with db.transaction() as conn:
        row = _linked_user(who)
        if row:
            if not row["enabled"]:
                raise SignInError("refused", "the user is switched off")
            return row
        if not cfg["auto_create"]:
            raise SignInError("unlinked", "the account is not linked to a user")
        name = _free_name(who["names"])
        uid = conn.execute("INSERT INTO users(name, role, created_at) VALUES(?,?,?)", (
            name, cfg["auto_role"], users._stamp(users.now()))).lastrowid
        _add_link(conn, uid, who)
        log.info("created the user %s (%s) for a new account at the provider", name, cfg["auto_role"])
        return db.one("SELECT * FROM users WHERE id=?", (uid,))


def _free_name(names: list[str]) -> str:
    cleaned = (re.sub(r"[^A-Za-z0-9._@-]", "", n)[:58] for n in names)
    base = next((n for n in cleaned if re.search(r"[A-Za-z0-9]", n)), "user")
    name, i = base, 1
    while db.one("SELECT id FROM users WHERE name=?", (name,)):
        i += 1
        name = f"{base}{i}"
    return name
