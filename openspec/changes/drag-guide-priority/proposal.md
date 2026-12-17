# Proposal

## Why

Guide priority is a number typed into each row of the Guide sources table. Ordering several guides means picking numbers by hand; mike asked to drag the rows instead (2026-12-17).

## What Changes

- Guide source rows on the Guide (EPG) tab get a drag handle. Dropping a row saves the new order as priorities (top row highest) and queues a rebuild.
- The priority number stays visible and editable for anyone who prefers typing.
- New `PUT /api/epg-sources/order` taking the full ordered id list.

## Capabilities

### Modified Capabilities

- `epg-merging`: guide priority can be set by ordering the guide list.

## Impact

- `app/main.py` (order endpoint), `app/static/app.js`, `app/static/style.css`.
- No schema change: the order is stored in `epg_sources.priority`, so it survives restarts.
