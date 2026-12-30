# Design

## Context

See proposal.md for the motivation and scope. What shapes the approach:

- One middleware (`auth` in `app/main.py`) decides on every request. `_check_admin` checks `ADMIN_PASSWORD` with HTTP basic; `_check_api` adds the API switches and keys.
- `/` carries a page token that `app.js` and `player.js` send as `X-UI-Token` on every request, video pieces included. It marks "web UI" requests, which skip the API switches.
- About 80 operations, none of which knows a user. `PUT /api/settings` is one operation for all options, including the two API switches.
- SQLite in the data directory, one process. Dependencies include `httpx`, but nothing for password hashing or JWT.
- The usual install is an LXC on `http://<ip>:8080`, sometimes behind an HTTPS proxy on another machine. Uvicorn trusts forwarded headers only from localhost, so the app can't rely on knowing its public address.

## Goals / Non-Goals

**Goals:** one place that decides on login and role; new operations closed to viewers unless opened; no change while login is off; no way to lock the owner out for good.

**Non-Goals:** protecting secrets from editors (they have Settings), protecting against someone with access to the server's files, hiding traffic on plain `http://`.

## Decisions

### 1. Tables

- `users(id, name UNIQUE COLLATE NOCASE, password_hash NULL, role CHECK, enabled, created_at, last_login_at)`
- `identities(issuer, subject, user_id → users ON DELETE CASCADE, name, created_at, PRIMARY KEY(issuer, subject), UNIQUE(user_id, issuer))`
- `sessions(token_hash PRIMARY KEY, user_id → users ON DELETE CASCADE, created_at, last_seen_at)`

All come from `CREATE TABLE IF NOT EXISTS` at start-up. `users.id` uses `AUTOINCREMENT`, so a deleted user's id, and anything saved under it, never passes to a new one.

User names: 1 to 64 letters, digits, `.`, `_`, `-`, `@`.

Login and provider settings are one internal value, `_login`, stored with `db.save_internal`. Internal values never appear in `/api/settings`, so editors and API keys can't reach them there. *Alternative:* ordinary settings; each would need an exception in both settings operations.

### 2. Passwords use `hashlib.scrypt`

N=2^15, r=8, p=3 (32 MiB per check, one of OWASP's equivalent choices), random salt, parameters stored with the hash so they can be raised later. An unknown name or a user without a password is checked against a dummy hash, so the timing doesn't reveal which names exist. Hashing runs in a worker thread, two at a time, so login attempts can't use up a small LXC's memory. *Alternative:* argon2 or bcrypt, a compiled dependency for little gain here.

### 3. Sessions are random tokens in a cookie

256 random bits; the database stores only the SHA-256. The user's row is read on each request, so role changes and switching off apply at once. `last_seen_at` is written at most once an hour, after the answer, as `api_keys.note_use` does. An open page counts as use because it polls the status.

The cookie is `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` when the request came over HTTPS (directly or by `X-Forwarded-Proto`). Its name ends in a few characters derived from this install, because cookies ignore the port and two installs on one host would log each other out. *Alternative:* signed tokens without a table; they can't be ended early.

### 4. The page token also stops forged requests

The session cookie counts for `/api/...` only together with the page token, which other sites can't read or send. Without it the request is treated as a program's, so `/docs` keeps testing keys as today. The exception is reading `/`, `/docs`, `/redoc`, `/openapi.json` and `/static/`, where the cookie is enough.

### 5. Order of checks while login is on

| Request | Result |
|---|---|
| player outputs, `/healthz`, `/plex/` | as today |
| `/login`, `/auth/start`, `/auth/callback`, `POST /api/auth/login`, `/static/style.css`, `/static/login.js` | open |
| `/`, `/docs`, `/redoc`, other `/static/` | session, else 303 to `/login` (401 for static files); viewers get 403 on the docs |
| `/api/...` with the page token | session, else 401; then the role, else 403 |
| other `/api/...` and `/openapi.json` | API switch, key and "key required" as today; then `ADMIN_PASSWORD` if set, else 401. `/openapi.json` also takes a session |

With login off, `_check_admin` and `_check_api` run unchanged, and `/login` leads to `/`. When the API is switched off, `/docs`, `/redoc` and `/openapi.json` still answer 403. The 401 for web UI requests has no `WWW-Authenticate`, so no browser popup appears.

`ADMIN_PASSWORD` stays valid for programs because it already is the admin login of existing scripts, and "Require an API key" turns it off. It never opens the page while login is on.

### 6. Roles are one table next to the middleware

- Viewer: a short list of allowed method and path pairs: `GET /api/status`, `GET /api/channels`, `GET /api/channels/{cid}/listings`, `GET /api/channel-groups`, player sessions (not the list of all sessions), player view, and the own-account operations.
- Editor: everything except `/api/keys`, `/api/users`, `/api/login-settings` and `POST /api/update*`.
- Admin: everything.

The middleware puts the user in `request.state.user`. Four handlers look at it: `GET /api/status` blanks links and log for viewers, the channel list and `POST /api/player/sessions` limit viewers to switched-on channels, and `PUT /api/settings` refuses the two API switches from editors as it already does from keys.

A test lists every route with its expected minimum role and fails for one that isn't in the list, so a new operation needs a conscious choice. *Alternative:* a `Depends` on each of the 80 handlers; one forgotten line would open an operation.

### 7. Operations

| Operation | Who |
|---|---|
| `POST /api/auth/login`, `POST /api/auth/logout` | open; any user |
| `GET /api/auth/me`, `PUT /api/auth/password` | any user |
| `POST /api/auth/link` (returns the address to open), `DELETE /api/auth/link` | any user |
| `GET, POST /api/users`, `PUT, DELETE /api/users/{uid}`, `DELETE /api/users/{uid}/link` | admin |
| `GET, PUT /api/login-settings`, `POST /api/login-settings/enable`, `POST /api/login-settings/test` | admin |

`enable` takes an admin's name and password, checks them, switches login on and sets the session cookie. `PUT` can only switch login off. API keys are refused on all of these paths. While login is off, own-account operations answer 409.

The last-admin check and the change it guards run in one `db.transaction`.

### 8. One sign-in flow for OpenID Connect and plain OAuth

Authorization code flow with PKCE (S256), then the user info endpoint for the identity:

1. `/auth/start` (login) or `POST /api/auth/link` (link) stores state, nonce, PKCE verifier, purpose and user id in memory for 10 minutes, at most 1000 entries, and sets a short-lived cookie that ties them to the browser.
2. `/auth/callback` takes the entry out of memory, so it works once, and compares the cookie. For linking, the current session must be the same user.
3. It exchanges the code and reads user info with the access token. The id is `sub`, or the configured field for plain OAuth.
4. For OpenID Connect it also checks the ID token's `iss`, `aud`, `exp` and `nonce`, and that its `sub` equals the one from user info.

The ID token comes straight from the token endpoint, where OpenID Connect allows relying on the connection instead of the signature. That avoids a JWT library. *Alternatives:* Authlib (needs session middleware and brings `cryptography`); trusting only headers from a proxy (not a link to local users).

The provider's own addresses come from `<address>/.well-known/openid-configuration`, whose `issuer` must match the address, and are cached for an hour. They are fetched when needed, never while rendering the login page. For plain OAuth the "issuer" stored with a link is the authorize address plus the id field, because the same text in another field can be another person. The client secret is sent by HTTP basic or in the form, as the provider's description says; plain OAuth uses the form. Requests time out after 10 seconds and don't follow redirects.

Failures go back to `/login?error=<code>` or `/?account=<code>` with one of a few fixed codes; details go to the log without codes, tokens or secrets.

### 9. The callback address is a setting

`app_url` in the login settings, prefilled with the address the admin is using, gives `<app_url>/auth/callback`, shown with a Copy button. If a user starts signing in at another address of the same install, `/auth/start` first sends them to `app_url`, once, because the cookie must be set where the callback arrives. Linking from another address is refused with a message naming the right one. *Alternative:* take it from the request; that breaks behind a proxy on another machine.

### 10. Automatic creation can't make admins or take over names

Roles offered are viewer and editor. The name comes from `preferred_username` (or the configured field), then the part of the email before `@`, then `user`; unusable characters are dropped and a number is added if it is taken. Names and emails never lead to an existing user, since many providers let people choose them.

### 11. Guessing limits are kept in memory

Counted per user name and client address, for unknown names too, and dropped after 15 minutes without a failure or on success; at most 10,000 entries. `enable` and the current-password check count as well. *Alternative:* locking the account everywhere, which lets anyone lock the owner out.

### 12. Server command

`python -m app.users list | set-password NAME | login-off`, working on the same database while the app runs. It asks for the password without showing it. `set-password` also switches the user on and ends their sessions. In the LXC it must run as `iptvagg`, so that database files keep their owner.

### 13. Web UI

- `login.html` and `login.js`, plain like the rest. The server fills in the provider name, escaped.
- `/` gets the user's name and role in `meta` tags beside the page token. `app.js` removes tabs and panels the role can't use and skips their requests. This is convenience; the server decides.
- `api()`, `uiFetch` and `quietApi` go to `/login` on a 401 while login is on, keeping the `#tab` part of the address, which `login.js` puts back afterwards.
- The "Users and login" panel comes right after the general settings. For linking, admins and others use the account menu.

### 14. Watch layout per user

`_player_view:<user id>` while login is on, falling back to today's `_player_view`; removed with the user.

## Risks / Trade-offs

- [Passwords and cookies are readable on plain `http://`] → The panel and README say so and recommend an HTTPS proxy. Same as `ADMIN_PASSWORD` today.
- [Editors have Settings, so they can read the access token and could point the AI server address at their own machine to catch the saved AI key] → Follows from the chosen rights; the role choice says "for people you trust with your provider logins".
- [Switching login on closes an API that was open] → The confirmation says so and names the API key panel.
- [`ADMIN_PASSWORD` remains a second way in for programs, without the guessing limit] → The panel says when it is set and how to turn it off.
- [Behind a proxy all users share one address, so someone could block a name for up to 15 minutes] → Accepted; existing logins keep working, and a restart clears it.
- [An unfinished provider sign-in is lost on restart] → The user presses the button again.
- [Rolling back to an older version ignores login and opens the web UI again] → Noted in the README.

## Migration Plan

Merge, then use the Update button. Tables appear at start-up and login stays off. To adopt it: create an admin, switch login on, create API keys for scripts, then optionally set up PocketID. To undo it: switch login off in the panel or with the server command.
