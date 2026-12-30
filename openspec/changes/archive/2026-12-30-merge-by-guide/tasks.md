# Tasks

## 1. Record how guide matches were made

- [x] 1.1 Add `channels.epg_match` to `SCHEMA` and a startup migration in `db.init()` that adds the column when missing; verify with a test that creates an old `channels` table without it, runs `db.init()`, and reads the column
- [x] 1.2 Set `epg_match` to `tvg`, `name` or `loose` in `epg.auto_match()` (NULL when unmatched); verify in the end-to-end test that CNN is `tvg` and Fox News (guide name `Fox News Channel HD`) is `loose`, and in a unit test that an exact name is `name`

## 2. Guide-based merge step

- [x] 2.1 Add `merge_by_epg` (default true) to `DEFAULT_SETTINGS` and a checkbox in the Settings form; verify `GET /api/settings` returns it (end-to-end test)
- [x] 2.2 Implement `merge.merge_by_guide()` with eligibility (tvg/name/manual, not hand-built), variant key and target choice from design.md; verify with unit tests for: different names same guide merge, loose match stays apart, `+1` and `West` stay apart, enabled channel survives, setting off does nothing
- [x] 2.3 Call it from `jobs.rebuild_outputs()` after `auto_match()` and add the merged count to the log line; verify with a test that rebuilds twice and the merged channel keeps its id, and that a stream split out of it stays split after another rebuild
- [x] 2.4 Document the setting and its guards in the README settings section; verify the README mentions `merge_by_epg`, timeshift/regional feeds and splitting

## 3. Integration

- [x] 3.1 Run the full test suite (`pytest -q`) and confirm it passes
