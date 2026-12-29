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

Without a password the API is open to everyone who can reach the server. The examples below leave out `-u`.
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
| 401 | Wrong or missing password or token |
| 404 | No such channel, stream, job or catalog |
| 409 | Not possible right now, for example an update is already running |
| 422 | A value in the address is not valid |
| 502 | None of the channel's streams could be opened (`/proxy/...` only) |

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
