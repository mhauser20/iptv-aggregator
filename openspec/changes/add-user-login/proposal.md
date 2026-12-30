# Proposal

## Why

The web UI has one shared password (`ADMIN_PASSWORD`), set in a file on the server, or none at all. Everyone who gets in can change everything. The user wants a real login page, people with different rights, and sign-in through PocketID or another OAuth provider, all managed on the Settings page.

## What Changes

- **Login page** with user name and password, in place of the browser's password popup, plus an account menu with "Log out".
- **Login is optional and off by default.** After the update nothing changes until someone creates an admin and switches login on in Settings.
- **Local users with one of three roles:**

  | Role | Can do |
  |---|---|
  | Admin | Everything |
  | Editor | Everything, including Settings, except users, login settings, API access and app updates |
  | Viewer | Dashboard and Watch tab only, without the playlist links, stream links or provider logins |

- **Link an outside account.** Each local user can link their PocketID identity from the account menu and then sign in with it. Any OpenID Connect provider works from its address; plain OAuth 2.0 providers such as GitHub work by entering their addresses by hand. One provider at a time.
- **Unlinked identities are refused.** A switch, off by default, creates a local user automatically instead, with the viewer or editor role.
- **New "Users and login" panel in Settings**, for admins: the login switch, how long a login lasts, users, and the provider.
- **Lockout protection:** login can only be switched on by proving an admin password works, the last admin can't be removed, password login always stays available, and a command on the server resets a password or switches login off.
- **While login is on, the API is no longer open.** Programs need an API key or `ADMIN_PASSWORD`. Only installs that switch login on are affected.
- Each user gets their own Watch tab layout while login is on.

The playlist, guide and stream links, the Plex tuner and `/healthz` work as before.

Not included: two-factor login and passkeys (PocketID offers them), password reset by email, several providers at once, taking roles from provider groups, logging out at the provider, turning off password login, per-user channel lists, API keys per user, and a log of who changed what.

## Capabilities

### New Capabilities

- `user-accounts`: local users, the three roles and what each may do, and managing users.
- `user-login`: the login switch, login page, sessions, protection against guessing, and recovery from a lockout.
- `external-login`: the OAuth provider settings, linking identities to local users, and optional automatic creation.

### Modified Capabilities

- `api-access`: what programs need while login is on, keys can't manage users or login, and when the "open web UI" notice shows.
- `http-api`: the docs pages follow the new login, and the login pages are not listed as operations.
- `playlist-output`: "Access control" covers the new login.
- `web-player`: the remembered view is per user while login is on.

## Impact

- `app/main.py`: login check, role check, new operations and pages.
- New `app/users.py` (users, passwords, sessions, server command) and `app/oauth.py` (provider sign-in); new tables in `app/db.py`, created automatically on update.
- `app/player.py`: view per user. `app/schemas.py`, `app/openapi.py`: new models and login description.
- `app/static/`: new `login.html` and `login.js`; panel, account menu and role-dependent tabs in `index.html`, `app.js`, `player.js`, `style.css`.
- `README.md`, `docs/api.md`, tests including a fake OAuth provider.
- No new dependency. The existing Update button delivers it.
