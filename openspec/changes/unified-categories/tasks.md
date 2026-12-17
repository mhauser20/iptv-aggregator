# Tasks

## 1. Rules engine

- [ ] 1.1 Add `category_rules` and `group_order` tables; verify `db.init()` on an existing database creates them without touching other data (test)
- [ ] 1.2 Implement rule resolution `(source_id, category) → group | drop` with first-match-wins and per-source scoping; verify with unit tests for exact, regex, source-limited, drop and ordering cases
- [ ] 1.3 Use resolved groups in `merge.eligible_streams()` / `rebuild_channels()`: drop rules exclude streams, mapped groups feed the channel group vote; verify the end-to-end test where `SPORTS` and `US Sports` both become `Sports`

## 2. Suggestions

- [ ] 2.1 Implement suggestion grouping and display-name choice; verify unit test with `SPORTS`, `US Sports`, `|US| SPORTS HD`, `Sports ᴴᴰ` → one `Sports` suggestion, and `UK Sports` separate when prefix stripping is off
- [ ] 2.2 API `GET /api/category-suggestions` and `POST /api/category-suggestions/accept` creating exact rules; verify API test

## 3. Group order

- [ ] 3.1 Apply `group_order` in `output.output_channels()` sorting and auto numbering; verify test that moving `News` above `Sports` changes playlist order and numbers
- [ ] 3.2 API `GET/PUT /api/group-order`; verify API test

## 4. UI

- [ ] 4.1 Categories page: rules list (add, edit, reorder, delete), each provider category shows its resulting output group, suggestions panel with Accept; verify by screenshot against the fake providers
- [ ] 4.2 Output group order list with up/down controls; verify by screenshot and playlist order
- [ ] 4.3 Update README "What it does" table and Categories section

## 5. Specs

- [ ] 5.1 Run `openspec validate unified-categories` and confirm it passes
