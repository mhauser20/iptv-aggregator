# API guide

Everything the web UI does goes through an HTTP API, so scripts and home automation can use it too.
Your install documents it itself:

| Page | For |
|---|---|
| `http://<host>:8080/docs` | Swagger UI: look up and **try** every operation. It acts on your real install, including deletes. |
| `http://<host>:8080/redoc` | ReDoc: the same information laid out for reading. |
| `http://<host>:8080/openapi.json` | The machine-readable description (OpenAPI 3.1), for Postman, code generators and so on. |

All three work without internet access. The examples below need `curl` and `jq`. Set your address first:

```bash
HOST=http://192.168.1.50:8080
```

## Login

**API and web UI.** If `ADMIN_PASSWORD` is set, use HTTP basic login with the user `admin`:

```bash
curl -s -u "admin:$ADMIN_PASSWORD" $HOST/api/status
```

**While login is on** (Settings → Users and login), programs always need an [API key](#api-keys) or, unless a key is
required, `ADMIN_PASSWORD` as above. A user's own name and password only work on the login page, and nobody's role
applies to programs: a key can do what its access allows. `/api/auth/...` only works from the web UI.

```bash
curl -s $HOST/api/status                         # login on, no key: 401
curl -s -H "X-API-Key: $KEY" $HOST/api/status    # works
```

Without a password, and with login off, the API is open to everyone who can reach the server, unless you require a key (see
[API keys](#api-keys)). The examples below leave out the login; add `-u` or a key header where you need it.
Basic login sends the password unencrypted over `http://`, so keep the app on your own network or put it
behind an HTTPS proxy.

**Playlist, guide and stream links.** These don't use the password, because IPTV players can't send one.
If an access token is set, add it to the link instead: `$HOST/playlist.m3u?token=<token>`.
Create one in the Settings tab, or with:

```bash
curl -s -X PUT $HOST/api/settings -H 'Content-Type: application/json' \
  -d '{"output_token": "generate"}' | jq -r .output_token
```

After that, update the link in your player. `GET /healthz` never needs a login.

## API keys

A key lets a program in without your admin password, and you can remove it without changing anything else.
Manage keys in the web UI under **Settings → API access**, or with the admin login:

```bash
KEY=$(curl -s -X POST $HOST/api/keys -H 'Content-Type: application/json' \
  -d '{"name": "Home Assistant", "access": "read", "expires_in_days": 90}' | jq -r .key)
```

The full key is in this answer only. Send it in a header:

```bash
curl -s -H "X-API-Key: $KEY" $HOST/api/status
```

`Authorization: Bearer <key>` works too. Keys are not accepted in the address, where they would end up in logs.

- **Read only** keys can send `GET` requests. They can still see stream links, which may contain your provider
  login, and the playlist access token. **Full access** keys can do everything except what follows.
- No key can manage keys, users or the login settings, or change the two switches below.
- A key that is unknown, switched off or expired is refused, even when the API is open.
- The list shows when a key was last used and from which address. Behind a reverse proxy that is usually the
  proxy's address.

The same panel has two switches:

| Switch | Setting | Effect |
|---|---|---|
| Allow programs to use the API | `api_enabled` | Off: programs get 403, and `/docs`, `/redoc` and `/openapi.json` are closed. |
| Require an API key | `api_key_required` | On: programs need a key; the admin password alone gets 401. |

Neither affects the web UI, or the player's playlist, guide and stream links. **They don't protect the web UI:** with
login off and without `ADMIN_PASSWORD`, anyone who can reach the server can open it and do everything there.

## Users

Users and the login settings can be managed with `ADMIN_PASSWORD`, but not with a key. To add a viewer:

```bash
curl -s -u "admin:$ADMIN_PASSWORD" -X POST $HOST/api/users -H 'Content-Type: application/json' \
  -d '{"name": "anna", "password": "example-password", "role": "viewer"}'
```

Switching login on needs the name and password of an admin, as proof that somebody can log in
(`POST /api/login-settings/enable`). Switching it off:

```bash
curl -s -u "admin:$ADMIN_PASSWORD" -X PUT $HOST/api/login-settings -H 'Content-Type: application/json' \
  -d '{"enabled": false}' | jq .enabled
```

If nobody can log in any more, use the [commands on the server](../README.md#locked-out).

## Watching a channel

The Watch tab uses these operations; your own page or script can too. A session gives HLS video that browsers and
players such as VLC understand, and uses one of the provider's connections until you stop it:

```bash
S=$(curl -s -X POST $HOST/api/player/sessions -H 'Content-Type: application/json' -d '{"channel_id": 10}' | jq -r .id)
curl -s $HOST/api/player/sessions/$S | jq '{state, message, playlist}'   # repeat until state is "playing"
curl -s -X DELETE $HOST/api/player/sessions/$S
```

A session ends by itself after 90 seconds without a request. For an ordinary IPTV player, use the playlist instead.

The TV tuner for Plex (`/plex/<secret>/...`) is not part of the API: it has its own secret address and ignores these
switches, keys and the password. `GET /api/plex` returns that address, so a read-only key can see it.

## Background jobs

Refreshing sources, testing streams and rebuilding the playlist take a while, so the API answers first
and does the work afterwards, one job at a time. `GET /api/status` shows the progress. Nothing is left to do
when `job.pending` is empty:

```bash
until [ "$(curl -s $HOST/api/status | jq '.job.pending | length')" = 0 ]; do sleep 2; done
```

`{"queued": false}` means that the same job was already waiting or running.

## Errors

Failed requests answer with `detail`, a sentence that says what is wrong. When the request itself was not
valid, `errors` lists each problem:

```json
{"detail": "ids.0: Input should be a valid integer, unable to parse string as an integer",
 "errors": [{"field": "ids.0", "message": "Input should be a valid integer, unable to parse string as an integer"}]}
```

| Status | Meaning |
|---|---|
| 400 | The request body can't be used |
| 401 | Wrong or missing password, API key or token |
| 403 | The API is switched off, or your key or role is not allowed to do this |
| 404 | No such channel, stream, job or catalog |
| 409 | Not possible right now, for example an update is already running |
| 422 | A value in the address is not valid |
| 429 | Too many failed logins; `Retry-After` has the seconds to wait |
| 502 | None of the channel's streams could be opened (`/proxy/...`), or the outside login provider doesn't answer |

Changing or deleting an id that does not exist usually answers normally and changes nothing; an operation
that answers 404 instead says so in the docs.

## Examples

### Add a source

An Xtream Codes account:

```bash
curl -s -X POST $HOST/api/sources -H 'Content-Type: application/json' -d '{
  "name": "My provider", "type": "xtream", "url": "http://provider.example:8080",
  "username": "alice", "password": "example-password", "max_connections": 1}'
```

For a playlist link, use `"type": "m3u"` and put the link in `url`. The answer is the new id. The channels
appear when the background jobs are done.

### Find a channel and hide it

```bash
curl -s "$HOST/api/channels?search=cnn" | jq '.items[] | {id, name, group_title, enabled}'
```

```bash
CHANNEL=10
curl -s -X PUT $HOST/api/channels/$CHANNEL -H 'Content-Type: application/json' -d '{"enabled": false}'
```

Only the fields you send change. The same request can set `name`, `group_title`, `logo` and `number`.
For many channels at once, use `POST /api/channels/bulk`, for example to hide a whole group:

```bash
curl -s -X POST $HOST/api/channels/bulk -H 'Content-Type: application/json' \
  -d '{"all_in_group": "Adult", "enabled": false}'
```

### Test streams and list the dead ones

```bash
curl -s -X POST "$HOST/api/jobs/test_streams?scope=enabled"
```

Wait for the job as shown above, then:

```bash
curl -s "$HOST/api/channels?health=dead&size=1000" | jq -r '.items[].name'
```

### Refresh everything now

```bash
curl -s -X POST $HOST/api/jobs/refresh_all
```

### Read the playlist and guide

`/api/status` has the finished links, with the token if one is set:

```bash
curl -s "$(curl -s $HOST/api/status | jq -r .urls.playlist)" | head
```

## Good to know

- Channel details (`GET /api/channels/{cid}`) contain your provider's stream links, which often include your
  login. Don't share those answers.
- Flags in answers are `0` or `1`. Requests take `true` and `false` as well.
- The API has no version number of its own. New fields can appear at any time, so ignore ones you don't know.
