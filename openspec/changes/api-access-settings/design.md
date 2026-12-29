# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- One middleware (`auth` in `app/main.py`) decides on every request. Player outputs use the token, `/healthz` is open, everything else goes through `_check_admin`.
- The web UI is static files that call the same `/api/...` paths as any script. Today the server can't tell them apart, so a plain "off" switch would lock the user out of the page that turns it on again.
- `ADMIN_PASSWORD` is optional and comes from the environment.
- `PUT /api/settings` queues a rebuild unless only `ai_` options changed. Names starting with `_` in the settings table are internal and never returned.
- Job transactions can hold SQLite's write lock for seconds, and the middleware runs on the event loop, so it must not write there.

## Goals / Non-Goals

**Goals:** one place that decides, no way to lock yourself out of the web UI, unchanged behavior until a switch is used.

**Non-Goals:**

- Several users or roles for the web UI.
- Keeping someone who can open the web UI away from the API. Whoever can load the page can do everything it does; only `ADMIN_PASSWORD` protects the page.

## Decisions

1. **The web UI identifies itself with a page token.** The server keeps a random `_ui_token` in the settings table and writes it into `index.html` when it serves `/`. `app.js` sends it as `X-UI-Token` on every `/api` call. A request with the right token counts as "web UI", which skips the two switches but still needs the admin password if one is set. It is stored, so open pages survive a restart. *Alternatives:* a cookie (shared between two installs on one host with different ports, and sent by `/docs` too); `Referer`/`Sec-Fetch-Site` (any script can send them, and proxies strip them); separate `/ui-api` paths (doubles 70 routes).

2. **Order of checks for `/api/...`:**

   | Request | Result |
   |---|---|
   | valid page token | admin password if set, then allowed |
   | API off | 403 |
   | key sent | must be valid, else 401; read-only and key-management rules, else 403 |
   | no key, key required | 401 |
   | no key, not required | admin password if set (as today) |

   A key that is sent is always judged, so a typo is noticed on an open API too. `/docs`, `/redoc` and `/openapi.json` answer 403 while the API is off; otherwise they need the password as today, and `/openapi.json` also takes a key, for code generators. `/` and `/static/` never take keys: a read-only key could otherwise fetch the page token.

3. **Random keys, stored as SHA-256.** `iptv_` plus `secrets.token_urlsafe(32)`. With that much randomness a plain hash can't be guessed back, and a slow password hash would only delay every request. The first 10 characters are stored for recognising a key. *Alternative:* store keys readable, like the playlist token. Rejected because a backup would then hand out full access.

4. **Headers only.** `X-API-Key` or `Authorization: Bearer`. No `?key=`, since addresses end up in logs and browser history. `Basic` headers keep their meaning.

5. **Read only means GET and HEAD.** No GET operation in the API changes user data. This needs no list to maintain when operations are added.

6. **Table** `api_keys(id, name, key_hash UNIQUE, prefix, access 'read'|'full', enabled, created_at, expires_at, last_used_at, last_used_ip)`, created by the existing `CREATE TABLE IF NOT EXISTS` start-up step.

7. **Operations**, in a new "API keys" group: `GET /api/keys`, `POST /api/keys` (`name`, `access` default `read`, `expires_in_days` or null), `PUT /api/keys/{kid}` (`name`, `access`, `enabled`), `DELETE /api/keys/{kid}`. The middleware refuses requests made with a key on these paths; `PUT /api/settings` refuses them when `api_enabled` or `api_key_required` is in the body. An expired key is replaced, not extended.

8. **Settings** `api_enabled` (true) and `api_key_required` (false). `null` or blank is ignored rather than read as "off". `api_` options don't queue a rebuild. `GET /api/settings` gains `admin_password_set` for the notice.

9. **Last use is written after the answer**, as a background task in a worker thread, at most once a minute per key. A failed write is logged and ignored.

10. **One panel, "API access", in Settings**: the switches save when clicked, with a confirmation before turning the API off or requiring a key while none is usable. Below are the key table and a one-line form to create a key. The new key appears in a highlighted row with Copy. It is separate from "AI assistant → API key", which is the key this app uses to call an AI.

## Risks / Trade-offs

- [Without `ADMIN_PASSWORD`, a script can load `/` and copy the page token] → Unavoidable while the page is open to all; the panel says so and points to the password setting.
- [A web UI tab from before the update sends no page token] → It works until a switch is turned on, and reloading fixes it; the Update button already reloads the page.
- [Requiring a key breaks scripts that use the password] → Off by default, and the switch's text says so.
- [Behind a reverse proxy the recorded address is the proxy's] → The guide mentions it.
- [Reading exposes provider logins in stream links] → Stated next to the access choice and in the guide.

## Migration Plan

Merge, then use the Update button. The table and settings appear at start-up with today's behavior. An older version ignores them, so rolling back opens the API again as it was.
