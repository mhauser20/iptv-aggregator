# Design

## Context

Guide sources are rows in `epg_sources(name, url, priority, refresh_hours, enabled)`; `epg.download()` follows redirects and sniffs gzip, and `epg.index()` streams with `iterparse`, so any public XMLTV URL already works once it is a row. What is missing is discovery.

Catalogs:
- **Open-EPG** (`www.open-epg.com`): the Guides page `app/guides.php` links ~106 country files at `https://www.open-epg.com/files/{slug}.xml.gz`, slug = country name lowercased without spaces. No JSON API. Refreshed daily.
- **EPGenius** (`epgenius.org`): JSON list at `https://epgenius.org/api/public/playlists` with `id`, `owner`, `service_name`, `countries`, `main_categories`, `github_epg_url`. Guides are hosted on GitHub (`ferteque/Curated-M3U-Repository/.../epg{id}.xml.gz`). Updated several times a day. Each guide is built for a curated playlist of one IPTV service, so tvg-ids may not match other providers; name matching still applies.

## Goals / Non-Goals

**Goals:** browse, filter and bulk-add public guides; mark already-added ones; survive either site being down.

**Non-Goals:** EPGenius playlists (M3U) as playlist sources; accounts or personal guides on either site; auto-adding guides by detected country.

## Decisions

1. **Catalog module with per-catalog fetchers** returning `{id, name, detail, url}` entries, cached in memory for 6 hours (`?refresh=1` forces). The cache is not an option, so in-memory is fine; added guides live in SQLite.
2. **Open-EPG: scrape links, fall back to a built-in list.** Parse `files/<slug>.xml.gz` hrefs from the Guides page; take the label from the link text or derive it from the slug. If the fetch fails or yields nothing, use the built-in list of 106 countries. Alternative (built-in list only) rejected because Open-EPG adds countries.
3. **EPGenius: JSON API, then the GitHub repo, then a built-in list.** The `api/public/playlists` endpoint answered 404 on a real install (2026-12-17), so when it fails the catalog lists `epg<N>.xml.gz` files in `ferteque/Curated-M3U-Repository` through the public GitHub contents API (unauthenticated, cached 6 h). Labels come from a built-in id → service/owner table; if GitHub is also unreachable, that table is the list.
4. **Added detection by URL**: an entry is "added" when an `epg_sources` row has the same URL. Adding is a POST of entry ids; the server resolves ids to URLs from the catalog (clients cannot inject arbitrary names), skips ones already added, inserts rows named `Open-EPG: <name>` / `EPGenius: <name>`, and queues a refresh for each plus one rebuild.
5. **Defaults**: priority 0 (provider guides keep winning ties through same-provider tvg-id ranking), refresh every 24 h for Open-EPG and 12 h for EPGenius.

## Risks / Trade-offs

- Site layout change breaks Open-EPG scraping → built-in fallback list.
- Large guides use disk and indexing time → hint text in the panel; guides are added only on request.
