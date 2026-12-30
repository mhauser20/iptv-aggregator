"""A provider to sign in with: OpenID Connect, and plain OAuth 2.0 the way GitHub does it.

Run it to try the web UI by hand: python -m tests.fake_oauth 9000
"""
import base64
import hashlib
import json
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, parse_qsl, unquote_plus, urlencode, urlsplit

CLIENT, SECRET = "app-client", "s3cret+/ %"


class FakeProvider:
    def __init__(self, port: int = 0):
        self.user = {"sub": "id-1", "preferred_username": "anna", "email": "anna@example.com"}
        self.github = {"id": 583231, "login": "octo", "email": None}
        self.claims: dict = {}          # overrides in the ID token
        self.description: dict = {}     # overrides in the provider's description
        self.cancel = self.down = self.no_id_token = False
        self.codes: dict[str, dict] = {}
        self.requests: list[str] = []
        self.auth_seen: list[str] = []  # how the client secret arrived
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, data, code=200):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urlsplit(self.path)
                outer.requests.append(u.path)
                if outer.down:
                    return self._json({"secret": "provider text"}, 503)
                if u.path == "/.well-known/openid-configuration":
                    return self._json({"issuer": outer.url, "authorization_endpoint": outer.url + "/authorize?x=1",
                                       "token_endpoint": outer.url + "/token",
                                       "userinfo_endpoint": outer.url + "/userinfo"} | outer.description)
                if u.path in ("/authorize", "/gh/authorize"):  # a browser: signs in without asking
                    if "redirect_uri" not in u.query:
                        return self._json({"error": "invalid_request"}, 400)
                    self.send_response(302)
                    self.send_header("Location", outer.answer(self.path))
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                if u.path == "/userinfo" and self.headers.get("Authorization") == "Bearer token-1":
                    return self._json(outer.user)
                if u.path == "/gh/user" and self.headers.get("Authorization") == "Bearer token-1":
                    return self._json(outer.github)
                self._json({"error": "nope"}, 404 if u.path != "/gh/user" else 401)

            def do_POST(self):
                path = urlsplit(self.path).path
                outer.requests.append(path)
                form = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
                if outer.down:
                    return self._json({}, 503)
                basic = self.headers.get("Authorization", "")
                if basic.startswith("Basic "):
                    cid, _, sec = base64.b64decode(basic[6:]).decode().partition(":")
                    cid, sec = unquote_plus(cid), unquote_plus(sec)
                    outer.auth_seen.append("basic")
                else:
                    cid, sec = form.get("client_id"), form.get("client_secret")
                    outer.auth_seen.append("form" if sec else "none")
                asked = outer.codes.pop(form.get("code"), None)
                challenge = base64.urlsafe_b64encode(
                    hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
                good = asked and cid == CLIENT and sec in (SECRET, None) and form["grant_type"] == "authorization_code" \
                    and form["redirect_uri"] == asked["redirect_uri"] and challenge == asked["code_challenge"]
                if path == "/gh/token":  # GitHub answers 200 with an error, and only JSON when asked
                    ok = good and self.headers.get("Accept") == "application/json"
                    return self._json({"access_token": "token-1"} if ok else {"error": "bad_verification_code"})
                if not good:
                    return self._json({"error": "invalid_grant"}, 400)
                claims = {"iss": outer.url, "aud": CLIENT, "exp": time.time() + 300, "nonce": asked.get("nonce"),
                          "sub": outer.user["sub"]} | outer.claims
                part = [base64.urlsafe_b64encode(json.dumps(x).encode()).rstrip(b"=").decode()
                        for x in ({"alg": "RS256"}, claims)]
                self._json({"access_token": "token-1", "token_type": "Bearer"}
                           | ({} if outer.no_id_token else {"id_token": ".".join([*part, "signature"])}))

        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def answer(self, address: str) -> str:
        """What the provider's page does: the address that it sends the browser back to."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(address).query).items()}
        if self.cancel:
            back = {"error": "access_denied", "error_description": "<b>provider text</b>"}
        else:
            code = secrets.token_hex(8)
            self.codes[code] = q
            back = {"code": code}
        return q["redirect_uri"] + "?" + urlencode(back | {"state": q["state"]})

    def oidc(self, **kw) -> dict:
        return {"provider_enabled": True, "provider_kind": "oidc", "provider_name": "PocketID", "provider_url": self.url,
                "client_id": CLIENT, "client_secret": SECRET} | kw

    def plain(self, **kw) -> dict:
        gh = self.url + "/gh"
        return {"provider_enabled": True, "provider_kind": "oauth", "provider_name": "GitHub", "id_field": "id",
                "authorize_url": gh + "/authorize", "token_url": gh + "/token", "userinfo_url": gh + "/user",
                "name_field": "login", "scope": "read:user", "client_id": CLIENT, "client_secret": SECRET} | kw


if __name__ == "__main__":
    p = FakeProvider(int(sys.argv[1]))
    print(p.url, CLIENT, SECRET, flush=True)
    threading.Event().wait()
