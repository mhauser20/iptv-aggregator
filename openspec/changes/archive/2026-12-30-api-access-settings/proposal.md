# Proposal

## Why

The API is documented and ready for scripts, but it can't be controlled. It is always on, and the only way to protect it is `ADMIN_PASSWORD`, which is set in a file on the server and gives every script the full admin login. The user wants to manage API access in the web UI: switch it on or off, and create and remove keys.

## What Changes

- **New "API access" panel in Settings** with everything below.
- **API on/off switch.** Off refuses scripts and other programs and hides the API docs. The web UI, playlist, guide and streams keep working.
- **"Require an API key" switch.** On means that programs must send a key; the admin password alone is no longer enough for them. The web UI is not affected.
- **API keys**: create with a name, access and expiry; rename, change access, switch off for a while, or remove. The full key is shown once, when it is created.
- **Two access levels**: *read only* (look things up) and *full* (also change things). No key can manage keys or change the two switches.
- **Expiry**: never, 30 days, 90 days or 1 year.
- **Last used**: when each key was last used and from which address, to spot unused or unexpected ones.
- **Notice when no admin password is set**, because anyone on the network can then open the web UI itself, whatever the API settings say.
- API docs and the written guide explain keys, and `/docs` can try requests with one.

Defaults keep today's behavior: API on, no key required. Existing scripts keep working until the user changes a switch.

Not included: limits on requests per minute, allowed-address lists, a full request log, access for browser apps on other sites (CORS), and setting the admin password in the web UI.

## Capabilities

### New Capabilities

- `api-access`: who may use the HTTP API from outside the web UI, the switches that control it, and the API keys.

### Modified Capabilities

- `playlist-output`: "Access control" says that the API needs basic login when `ADMIN_PASSWORD` is set; an API key becomes an alternative.

The `http-api` capability comes from the finished `api-docs` change, which is not archived yet, so it can't be modified here. What this change adds to the docs pages is specified in `api-access`.

## Impact

- `app/main.py`: login middleware, four key operations, two new settings.
- New `app/api_keys.py`; new `api_keys` table in `app/db.py`, created automatically on update.
- `app/schemas.py`, `app/openapi.py`: key models and the key login scheme.
- `app/static/index.html`, `app.js`, `style.css`: the panel; the web UI identifies itself on its requests.
- `docs/api.md`, `README.md`, tests.
- No new dependency. The existing Update button delivers it.
