# Tasks

## 1. Updater on the host

- [x] 1.1 `deploy/self-update.sh`: clear request, write status/log, pull, pip install, install units, restart
- [x] 1.2 `deploy/iptv-aggregator-update.path` and `.service`
- [x] 1.3 `install-lxc.sh`: install units on install; `update` runs `self-update.sh`

## 2. App

- [x] 2.1 `app/updates.py`: local version, GitHub compare with 1 h cache, request file, status/log reading, install mode
- [x] 2.2 `GET /api/update`, `POST /api/update/check`, `POST /api/update`; `update_check` setting
- [x] 2.3 UI: Updates panel in Settings, header badge, progress polling and reload

## 3. Tests and docs

- [x] 3.1 Tests with a fake git checkout and mocked GitHub: up to date, update available, request file written, refused while running, Docker/manual modes; `update_check` in restart test
- [x] 3.2 Script test: run `self-update.sh` against a local bare repo with systemctl stubbed
- [x] 3.3 README; `openspec validate in-app-update`
