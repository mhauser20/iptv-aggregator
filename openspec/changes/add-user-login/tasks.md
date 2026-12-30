# Tasks

## 1. Users, passwords and sessions

- [x] 1.1 Add the `users`, `identities` and `sessions` tables and `app/users.py` with user names, scrypt passwords and the last-admin rule; verify with unit tests for each `user-accounts` scenario on names, password length and the last admin, and that no password is in the database file
- [x] 1.2 Add sessions (create, check, end, unused limit, hourly last use); verify with tests that only the hash is stored and that switching off, deleting and password changes end the right sessions
- [x] 1.3 Add the guessing limit; verify with tests using a fake clock for the sixth try, growing waits, another address and an unknown name
- [x] 1.4 Add the server command `python -m app.users`; verify with tests for `list`, `set-password` and `login-off` against a database that the app has open

## 2. Login and roles on the server

- [x] 2.1 Add the internal login settings and the order of checks from design decision 5; verify with a test of every table row, with and without `ADMIN_PASSWORD` and a required key, and that `tests/test_api_access.py` passes unchanged while login is off
- [x] 2.2 Add the role table; verify with a test that lists the minimum role of every route, tries each role on it, and fails for an unlisted route
- [x] 2.3 Limit what viewers get from the status, channel list and player, and refuse the API switches from editors; verify with tests for the scenarios in "What viewers can see" and "Editor role"
- [x] 2.4 Add the login, own-account, user and login-settings operations with models and descriptions, refused for API keys; verify with tests for the `user-login` and `user-accounts` scenarios and that `tests/test_api_docs.py` passes with them included
- [x] 2.5 Keep the Watch layout per user; verify with player tests for two users, the first visit and a deleted user
- [x] 2.6 Extend `tests/test_restart.py` with a user, a link and an open session; verify that all three survive
- [ ] 2.7 Update the API introduction, `docs/api.md` and the README's configuration table for login, roles, programs and recovery; verify by running each new example, and the recovery command as written for the LXC and Docker

## 3. Login page and Settings panel

- [x] 3.1 Add the login page; verify in a browser logging in, a wrong password, the waiting message, and that nothing is loaded from another host
- [x] 3.2 Add the account menu with password change and log out, and the return to the same tab after a 401; verify in a browser by ending the session on the server while the Channels tab is open
- [x] 3.3 Show only the tabs, panels and buttons of the user's role; verify in a browser that each role opens all of its tabs with no failed request or console error
- [x] 3.4 Add the "Users and login" panel with the switch, login length and users, and update the notices in the API access panel; verify in a browser from no users, through creating an admin and switching login on, to a second browser seeing the login page

## 4. Outside provider

- [x] 4.1 Add a fake provider for tests (OpenID Connect and plain OAuth) and `app/oauth.py` with discovery, the code exchange and the identity checks; verify with tests that a wrong issuer, audience, nonce, expiry or mismatching `sub` is refused
- [x] 4.2 Add `/auth/start` and `/auth/callback` for signing in and linking; verify with tests for the `external-login` scenarios, including replay, another browser, cancelling, an identity already linked, a matching name and a provider that is down
- [x] 4.3 Add automatic creation; verify with tests for the default refusal, both roles, a taken name and an unusable name
- [x] 4.4 Add the provider part of the panel (both kinds, callback address with Copy, Test, the warning before changing provider), the login button and linking in the account menu; verify in a browser against the fake provider
- [x] 4.5 Describe the setup for PocketID and GitHub in the README; verify by following the PocketID steps against a real PocketID

## 5. Integration check

- [x] 5.1 With login on, load the playlist, guide, a channel and the Plex tuner with their existing links and use a script with a key; verify that all work and that a script without a key gets 401
- [x] 5.2 Update a copy of a database from the current version; verify that login is off and the web UI and API behave as before
- [ ] 5.3 Run the full test suite and `openspec validate add-user-login --strict`; verify both pass
