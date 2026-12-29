"""A stand-in for plex.tv and a Plex server, with the behavior other projects report:
maps are full replacements, can be ignored with a 200, and errors can hide in a 200."""
import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit
from xml.sax.saxutils import quoteattr

TOKEN = "owner-token"


def antenna() -> dict:
    return {"key": "7", "uuid": "device://tv.plex.grabbers.hdhomerun/1053C0CA", "deviceId": "1053C0CA",
            "uri": "http://10.0.0.5", "ChannelMapping": [
                {"deviceIdentifier": "5.1", "channelKey": "a", "lineupIdentifier": "5", "enabled": "1"}]}


class FakePlex:
    def __init__(self, port: int = 0, probe: bool = False):
        self.devices = {"7": antenna()}
        self.dvrs = {"8": {"key": "8", "lineup": "lineup://tv.plex.providers.epg.onconnect/USA", "device": "7"}}
        self.calls: list[tuple[str, str, dict]] = []
        self.probe = probe  # really open the tuner address, as Plex does
        self.approved = False
        self.ignore_map = self.down = self.xml = False
        self.srv = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def ours(self) -> dict | None:
        return next((d for d in self.devices.values() if d["key"] != "7"), None)

    def enabled(self) -> set[str]:
        return {m["deviceIdentifier"] for m in (self.ours() or {}).get("ChannelMapping", []) if m["enabled"] == "1"}

    def writes(self) -> list[tuple[str, str, dict]]:
        return [c for c in self.calls if c[0] != "GET"]

    def answer(self, method: str, path: str, q: dict, token: str):
        port = self.srv.server_port
        if path == "/pins":
            return {"id": 1, "code": "abcd", "authToken": None}
        if path == "/pins/1":
            return {"id": 1, "authToken": "account-token" if self.approved else None}
        if path == "/resources":
            return [{"name": "Home", "clientIdentifier": "srv1", "provides": "server", "owned": True, "presence": True,
                     "accessToken": TOKEN, "connections": [
                         {"address": "127.0.0.1", "port": 1, "local": True, "uri": "http://127.0.0.1:1"},
                         {"address": "127.0.0.1", "port": port, "local": True, "uri": f"http://127.0.0.1:{port}"}]},
                    {"name": "Friend", "clientIdentifier": "srv2", "provides": "server", "owned": False}]
        if self.down:
            return 503
        if path == "/identity":
            return {"MediaContainer": {"machineIdentifier": "srv1"}}
        if token != TOKEN:
            return 401
        self.calls.append((method, path, q))
        parts = path.strip("/").split("/")
        if path in ("/media/grabbers/devices", "/media/grabbers/tv.plex.grabbers.hdhomerun/devices"):
            if method == "POST":
                info = {"DeviceID": q["uri"].rsplit("/", 1)[-1]}
                if self.probe:
                    info = json.load(urllib.request.urlopen(q["uri"] + "/discover.json", timeout=5))
                    json.load(urllib.request.urlopen(info["LineupURL"], timeout=5))
                else:
                    from app import plex
                    info = {"DeviceID": plex.state()["device_id"]}
                d = self.ours() or {"key": "20", "ChannelMapping": []}
                d |= {"deviceId": info["DeviceID"], "uri": q["uri"],
                      "uuid": f"device://tv.plex.grabbers.hdhomerun/{info['DeviceID']}"}
                self.devices[d["key"]] = d
            return {"MediaContainer": {"Device": list(self.devices.values())}}
        if parts[:3] == ["media", "grabbers", "devices"]:
            if method == "DELETE":
                self.devices.pop(parts[3])
            elif parts[-1] == "channelmap" and not self.ignore_map:
                on = q["channelsEnabled"].split(",")
                self.devices[parts[3]]["ChannelMapping"] = [
                    {"deviceIdentifier": n, "channelKey": q[f"channelMappingByKey[{n}]"],
                     "lineupIdentifier": q[f"channelMapping[{n}]"], "enabled": "1"} for n in on]
            return {}
        if path == "/livetv/dvrs":
            if method == "POST":
                dev = next(d for d in self.devices.values() if d["uuid"] == q["device"])
                self.dvrs["30"] = {"key": "30", "lineup": unquote(q["lineup"]), "device": dev["key"]}
            return {"MediaContainer": {"Dvr": [
                {"key": v["key"], "lineup": v["lineup"], "Device": [self.devices[v["device"]]]}
                for v in self.dvrs.values()]}}
        if parts[:2] == ["livetv", "dvrs"]:
            if parts[-1] == "lineups":
                if method == "PUT":
                    self.dvrs[parts[2]]["lineup"] = unquote(q["lineup"])
            elif method == "DELETE":
                self.dvrs.pop(parts[2])
            return {}
        return 404

    def _handler(fake):  # noqa: N805
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def handle_any(self):
                u = urlsplit(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                out = fake.answer(self.command, u.path, q, self.headers.get("X-Plex-Token", ""))
                code, body = (out, b"") if isinstance(out, int) else (200, json.dumps(out).encode())
                if fake.xml and code == 200 and isinstance(out, dict) and "MediaContainer" in out:
                    body = _xml("MediaContainer", out["MediaContainer"]).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_DELETE = handle_any
        return H


def _xml(tag: str, d: dict) -> str:
    attrs = "".join(f" {k}={quoteattr(str(v))}" for k, v in d.items() if not isinstance(v, list))
    return f"<{tag}{attrs}>" + "".join(_xml(k, x) for k, v in d.items() if isinstance(v, list) for x in v) + f"</{tag}>"
