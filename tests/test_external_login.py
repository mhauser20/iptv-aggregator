"""Signing in through a (fake) outside provider: OpenID Connect and plain OAuth."""
import logging
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app import db, main, oauth, users
from app.main import app
from tests.fake_oauth import CLIENT, SECRET, FakeProvider
from tests.test_login import PW, browser, fresh, status  # noqa: F401

HERE = "http://testserver"


@pytest.fixture
def provider():
    p = FakeProvider()
    oauth._known.clear()
    oauth._open.clear()
    yield p
    p.server.shutdown()
    p.server.server_close()


@pytest.fixture(params=["oidc", "plain"])
def kind(request):
    return request.param


@pytest.fixture
def site(fresh, provider):  # noqa: F811
    """Login and PocketID are on. Returns a function that saves other login settings."""
    def save(**kw):
        users.save_settings(oauth.clean({"app_url": HERE, **kw}, users.settings()))
    save(**provider.oidc())
    users.save_settings({"enabled": True})
    return save


def go(c, provider) -> str:
    """Presses the button on the login page and signs in at the provider. Returns where the browser ends up."""
    r = c.get("/auth/start")
    assert r.status_code == 303, r.text
    return back(c, provider.answer(r.headers["location"])) if "authorize" in r.headers["location"] else \
        r.headers["location"]


def back(c, address: str) -> str:
    r = c.get(address)
    assert r.status_code == 303
    return r.headers["location"]


def link(c, provider) -> str:
    r = c.post("/api/auth/link")
    assert r.status_code == 200, r.text
    return back(c, provider.answer(r.json()["url"]))


def me(c) -> dict | None:
    r = c.get("/")
    if r.status_code != 200:
        return None
    c.headers["X-UI-Token"] = main.api_keys.ui_token()
    return c.get("/api/auth/me").json()


# ---------------------------------------------------------------- linking and signing in

def test_link_then_sign_in(site, provider, kind):
    site(**getattr(provider, kind)())
    name = {"oidc": "anna", "plain": "octo"}[kind]
    assert go(browser(), provider) == "/login?error=unlinked"
    c = browser("viewer")
    assert link(c, provider) == "/?account=linked"
    assert me(c) == {"name": "viewer", "role": "viewer", "has_password": True, "linked": True, "linked_name": name,
                     "provider": {"oidc": "PocketID", "plain": "GitHub"}[kind]}
    new = browser()
    assert go(new, provider) == "/" and me(new)["name"] == "viewer"
    assert status(new, "/api/sources") == 403  # the local role
    assert c.post("/api/auth/link").status_code == 409  # one is enough
    assert status(c, "/api/auth/link", "DELETE") == 200 and me(c)["linked"] is False
    assert go(browser(), provider) == "/login?error=unlinked"


def test_what_is_sent_to_the_provider(site, provider, kind):
    site(**getattr(provider, kind)())
    r = browser().get("/auth/start")
    u = urlsplit(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert q["redirect_uri"] == HERE + "/auth/callback" and q["client_id"] == CLIENT and q["response_type"] == "code"
    assert q["code_challenge_method"] == "S256" and len(q["state"]) >= 43 and SECRET not in r.headers["location"]
    if kind == "oidc":
        assert q["x"] == "1" and "openid" in q["scope"] and q["nonce"]
    else:
        assert q["scope"] == "read:user" and "nonce" not in q
    cookie = r.headers["set-cookie"]
    assert all(x in cookie for x in ("HttpOnly", "SameSite=lax", "Path=/auth", "Max-Age=600"))


def test_how_the_secret_is_sent(site, provider):
    go(browser(), provider)
    provider.description = {"token_endpoint_auth_methods_supported": ["client_secret_post"]}
    oauth._known.clear()
    assert go(browser(), provider) == "/login?error=unlinked"
    site(client_secret="clear")
    assert go(browser(), provider) == "/login?error=unlinked"
    site(**provider.plain())
    go(browser(), provider)
    assert provider.auth_seen == ["basic", "form", "none", "form"]
    site(client_secret="wrong")
    assert go(browser(), provider) == "/login?error=failed"


def test_identity_of_somebody_else(site, provider):
    assert link(browser("viewer"), provider) == "/?account=linked"
    c = browser("editor")
    assert link(c, provider) == "/?account=taken" and me(c)["linked"] is False
    new = browser()
    go(new, provider)
    assert me(new)["name"] == "viewer"


def test_same_name_is_not_the_same_person(site, provider):
    provider.user.update(preferred_username="admin", email="admin@example.com")
    c = browser()
    assert go(c, provider) == "/login?error=unlinked" and me(c) is None
    site(auto_create=True)
    assert go(c, provider) == "/" and me(c)["name"] == "admin2" and me(c)["role"] == "viewer"


def test_switched_off_user(site, provider):
    c = browser("viewer")
    link(c, provider)
    users.update(next(u["id"] for u in users.list_users() if u["name"] == "viewer"), {"enabled": False})
    c = browser()
    assert go(c, provider) == "/login?error=refused" and me(c) is None


def test_user_without_password_keeps_the_link(site, provider):
    site(auto_create=True)
    c = browser()
    go(c, provider)
    assert me(c)["has_password"] is False
    r = c.delete("/api/auth/link")
    assert r.status_code == 409 and "Set a password first" in r.json()["detail"]
    assert status(c, "/api/auth/password", "PUT", json={"new_password": "password-2"}) == 200
    assert status(c, "/api/auth/link", "DELETE") == 200


def test_admin_removes_a_link(site, provider):
    link(browser("viewer"), provider)
    a = browser("admin")
    row = next(u for u in a.get("/api/users").json() if u["name"] == "viewer")
    assert row["linked"] is True and a.get("/api/login-settings").json()["links"] == 1
    assert status(a, f"/api/users/{row['id']}/link", "DELETE") == 200
    assert go(browser(), provider) == "/login?error=unlinked"


def test_link_does_not_count_for_another_provider(site, provider):
    link(browser("admin"), provider)
    other = FakeProvider()  # happens to use the same id
    site(**other.oidc())
    assert go(browser(), other) == "/login?error=unlinked"
    assert not any(u["linked"] for u in browser("admin").get("/api/users").json())
    other.server.shutdown()
    site(**provider.oidc())
    assert go(browser(), provider) == "/"
    # with plain OAuth the same text in another field is another person
    site(**provider.plain())
    link(browser("viewer"), provider)
    provider.github.update(id=1, login="583231")
    site(id_field="login")
    assert go(browser(), provider) == "/login?error=unlinked"


# ---------------------------------------------------------------- new users

def test_automatic_creation(site, provider, kind):
    site(**getattr(provider, kind)(), auto_create=True, auto_role="editor")
    c = browser()
    assert go(c, provider) == "/"
    assert (me(c)["name"], me(c)["role"]) == ({"oidc": "anna", "plain": "octo"}[kind], "editor")
    assert go(browser(), provider) == "/" and len(users.list_users()) == 4  # the next time it is the same user


@pytest.mark.parametrize("info, name", [
    ({"preferred_username": "Admin"}, "Admin2"),
    ({"preferred_username": "Jörg <b>"}, "Jrgb"),
    ({"preferred_username": "日本", "email": "nihon@example.com"}, "nihon"),
    ({"preferred_username": "日本", "email": None}, "user"),
    ({"preferred_username": ["x"], "email": 5}, "user"),
    ({"preferred_username": "...", "email": "@"}, "user"),
    ({"preferred_username": "x" * 300}, "x" * 58),
])
def test_names_of_new_users(site, provider, info, name):
    site(auto_create=True)
    provider.user.update(info)
    c = browser()
    assert go(c, provider) == "/" and me(c)["name"] == name


def test_admin_role_cannot_be_given_automatically(site, provider):
    assert browser("admin").put("/api/login-settings", json={"auto_role": "admin"}).status_code == 400


# ---------------------------------------------------------------- bad answers

@pytest.mark.parametrize("claims", [
    {"iss": "https://evil.example"}, {"aud": "other"}, {"aud": [CLIENT, "other"]}, {"aud": None}, {"nonce": "x"},
    {"nonce": None}, {"exp": time.time() - 120}, {"exp": None}, {"sub": "id-2"}, {"sub": None}])
def test_wrong_id_token(site, provider, claims):
    c = browser("viewer")
    link(c, provider)
    provider.claims = claims
    new = browser()
    assert go(new, provider) == "/login?error=failed" and me(new) is None


def test_missing_or_odd_identity(site, provider):
    site(auto_create=True)
    provider.no_id_token = True
    assert go(browser(), provider) == "/login?error=failed"
    provider.no_id_token = False
    for sub in ("", None, 5, "x" * 256):
        provider.user["sub"] = sub
        assert go(browser(), provider) == "/login?error=failed"
    site(**provider.plain())
    for i in (None, "", True, {"a": 1}):
        provider.github["id"] = i
        assert go(browser(), provider) == "/login?error=failed"
    assert len(users.list_users()) == 3


def test_answer_counts_once_and_only_here(site, provider):
    link(browser("viewer"), provider)
    c = browser()
    address = provider.answer(c.get("/auth/start").headers["location"])
    victim = browser()
    assert back(victim, address) == "/login?error=expired" and me(victim) is None
    assert back(c, address) == "/login?error=expired" and me(c) is None  # gone by now
    address = provider.answer(c.get("/auth/start").headers["location"])
    assert back(c, address) == "/" and me(c)
    c.post("/api/auth/logout")
    assert back(c, address) == "/login?error=expired" and me(c) is None  # nor a second time
    assert back(browser(), "/auth/callback") == "/login?error=expired"
    # another website sends a logged-in browser its own answer, to link its account there
    e, evil = browser("editor"), browser("viewer")
    evil.delete("/api/auth/link")
    assert back(e, provider.answer(evil.post("/api/auth/link").json()["url"])) == "/?account=expired" and me(e)["linked"] is False


def test_link_only_while_the_same_user_is_logged_in(site, provider):
    c = browser("viewer")
    url = c.post("/api/auth/link").json()["url"]
    c.post("/api/auth/login", json={"name": "editor", "password": PW})
    assert back(c, provider.answer(url)) == "/?account=expired"
    url = c.post("/api/auth/link").json()["url"]
    c.post("/api/auth/logout")
    assert back(c, provider.answer(url)) == "/login?error=expired"
    assert db.q("SELECT * FROM identities") == []


def test_too_late(site, provider, monkeypatch):
    c = browser()
    address = provider.answer(c.get("/auth/start").headers["location"])
    real = time.monotonic
    monkeypatch.setattr(oauth.time, "monotonic", lambda: real() + 601)
    assert back(c, address) == "/login?error=expired"


def test_open_sign_ins_are_limited(site, provider, monkeypatch):
    monkeypatch.setattr(oauth, "MOST_SIGN_INS", 5)
    for _ in range(9):
        browser().get("/auth/start")
    assert len(oauth._open) == 5


def test_cancelled(site, provider, caplog):
    provider.cancel = True
    assert go(browser(), provider) == "/login?error=failed"
    assert link(browser("viewer"), provider) == "/?account=failed"
    assert "provider text" not in caplog.text


def test_provider_changed_meanwhile(site, provider):
    link(browser("viewer"), provider)
    c = browser()
    address = provider.answer(c.get("/auth/start").headers["location"])
    site(**provider.plain())
    assert back(c, address) == "/login?error=expired"
    site(provider_enabled=False)
    assert c.get("/auth/start").headers["location"] == "/login"
    assert browser("editor").post("/api/auth/link").status_code == 409


def test_answer_from_another_provider(site, provider):
    c = browser()
    address = provider.answer(c.get("/auth/start").headers["location"])
    assert back(c, address + "&iss=https%3A%2F%2Fevil.example") == "/login?error=failed"


def test_provider_is_down(site, provider, monkeypatch):
    monkeypatch.setattr(oauth, "TIMEOUT", 1)
    link(browser("viewer"), provider)
    provider.down = True
    c = browser()
    assert go(c, provider) == "/login?error=provider"  # the addresses are still known
    oauth._known.clear()
    provider.requests.clear()
    assert "PocketID" in c.get("/login").text and provider.requests == []
    assert go(c, provider) == "/login?error=provider"
    assert browser("editor").post("/api/auth/link").status_code == 502
    site(provider_url="http://127.0.0.1:1")
    assert go(c, provider) == "/login?error=provider"
    assert status(c, "/api/auth/login", "POST", json={"name": "viewer", "password": PW}) == 200


def test_nothing_secret_is_logged(site, provider, caplog):
    caplog.set_level(logging.DEBUG, logger="app")
    provider.claims = {"nonce": "x"}
    c = browser()
    address = provider.answer(c.get("/auth/start").headers["location"])
    back(c, address)
    mine = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    q = parse_qs(urlsplit(address).query)
    assert "nonce" in mine and not any(x in mine for x in (q["code"][0], q["state"][0], SECRET, "token-1"))
    record = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("1.2.3.4", "GET", "/auth/callback?code=abc", "1.1", 303), None)
    assert all(f.filter(record) for f in logging.getLogger("uvicorn.access").filters)
    assert "abc" not in record.getMessage() and "/auth/callback" in record.getMessage()


# ---------------------------------------------------------------- the callback address

def test_other_address_of_the_same_install(site, provider):
    site(app_url="http://iptv.example:8080/")
    c = browser()
    r = c.get("/auth/start")
    assert r.headers["location"] == "http://iptv.example:8080/auth/start?here=1" and "set-cookie" not in r.headers
    assert "/authorize" in c.get("/auth/start?here=1").headers["location"]  # only once
    r = browser("viewer").post("/api/auth/link")
    assert r.status_code == 409 and "http://iptv.example:8080" in r.json()["detail"]
    there = TestClient(app, base_url="http://iptv.example:8080", follow_redirects=False)
    assert "/authorize" in there.get("/auth/start").headers["location"]


def test_proxy_that_does_not_mention_https(site, provider):
    site(app_url="https://testserver")
    c = browser("viewer")
    assert c.post("/api/auth/link").status_code == 409
    assert c.post("/api/auth/link", headers={"Origin": "https://testserver"}).status_code == 200


# ---------------------------------------------------------------- settings

def test_settings(site, provider):
    c = browser("admin")
    s = c.get("/api/login-settings").json()
    assert s["client_secret"] == "" and s["client_secret_set"] is True and SECRET not in str(s)

    def put(**kw):
        return c.put("/api/login-settings", json=kw)
    assert put(client_secret="", provider_name="<b>&").status_code == 200
    assert users.settings()["client_secret"] == SECRET
    assert "Log in with &lt;b&gt;&amp;</a>" in browser().get("/login").text
    assert put(client_secret="clear").json()["client_secret_set"] is False
    for bad in ({"provider_url": "id.example.com"}, {"provider_url": "javascript:alert(1)"}, {"provider_url": "http://"},
                {"app_url": "http://a:1/path"}, {"app_url": "http://u:p@a"}, {"authorize_url": "http://a b"},
                {"provider_url": "http://a:99999"}, {"client_id": ""}, {"provider_name": " "}, {"app_url": ""},
                {"provider_url": ""}, {"provider_kind": "oauth"}):
        r = c.put("/api/login-settings", json=bad)
        assert r.status_code == 400, bad
    assert users.settings()["provider_url"] == provider.url
    r = put(provider_url=provider.url + "/.well-known/openid-configuration", app_url="HTTP://TestServer/").json()
    assert (r["provider_url"], r["app_url"]) == (provider.url, HERE)


def test_provider_test(site, provider):
    c = browser("admin")

    def test(**kw):
        r = c.post("/api/login-settings/test", json=kw)
        assert r.status_code == 200, r.text
        return r.json()["error"]
    assert test() is None and test(**provider.plain()) is None
    assert f"could not be read from {provider.url}/x" in test(provider_url=provider.url + "/x")
    assert "token address" in test(**provider.plain(token_url="http://127.0.0.1:1/t"))
    assert "three" in test(provider_kind="oauth")
    provider.description = {"issuer": "https://evil.example"}
    assert "another address" in test()
    provider.description = {"token_endpoint": None}
    assert "could not be read" in test()
    provider.down = True
    assert "provider text" not in test()
    assert users.settings()["provider_url"] == provider.url  # nothing was saved


def test_removing_the_provider_keeps_users(site, provider):
    site(auto_create=True)
    go(browser(), provider)
    site(provider_enabled=False, provider_url="", client_id="")
    assert len(users.list_users()) == 4 and browser("viewer")
    assert 'id="provider" hidden' in browser().get("/login").text
