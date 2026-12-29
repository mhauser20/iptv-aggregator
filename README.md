# IPTV Aggregator

A small self-hosted app that pulls in all your IPTV sources, merges duplicate channels into one,
lets you drop the categories and channels you don't want, tests every stream with `ffprobe`
(resolution, fps, codecs, bitrate), merges guide data from several XMLTV sources, and serves
**one M3U playlist plus one XMLTV guide** for your player. Built with IPTV Deck in mind, but any
player that reads M3U + XMLTV works.

## What it does

| | |
|---|---|
| **Sources** | Xtream Codes accounts (live channels via `player_api.php`), M3U links, uploaded M3U files. VOD and series entries are skipped. |
| **Merging** | `US: CNN HD`, `\|US\| CNN FHD` and `CNN (1080p)` become one channel **CNN** with three streams. Matching ignores country tags and quality words, and can also join streams that share a `tvg-id`. Channels matched to the same guide channel (by `tvg-id`, an exact guide name, or your own guide choice) are merged too; turn this off with **Settings → Merge channels that match the same guide channel** (`merge_by_epg`). Loose guide-name matches never merge. `+1`, `East`/`West` and similar stay separate. A guide merge stays until you split a stream out, and a split stream is never merged back automatically. |
| **Filtering** | Turn whole categories on/off per source, add regex name filters (e.g. `24/7`), switch single channels off. |
| **Categories** | Every provider names its categories differently (`SPORTS`, `US Sports`, `\|US\| SPORTS HD`). On the **Categories** page, **category rules** map them to the groups you want (exact name or regex, optionally for one source, or drop them). **Suggested groups** spots look-alike categories across providers and adds the rules in one click. **Group order** sets the order groups appear in IPTV Deck, and automatic channel numbers follow it. Rules also apply to channels that appear in later refreshes. A group you set on a single channel still wins. |
| **Stream tests** | `ffprobe` checks each stream on a schedule and records status, width × height, fps, codecs and bitrate. Each source has a **max connections** limit so tests never exceed what your provider allows. The Watch tab counts towards the same limit; streams of a source it uses completely are skipped until the next test. |
| **Best stream** | For each channel, streams are ranked: your *Prefer* pick → working → fewest recent failures → highest resolution → highest fps → source priority. |
| **Guide (EPG)** | Each provider's own guide is added automatically (Xtream `xmltv.php`, M3U `url-tvg`). Add more XMLTV links (`.xml` or `.xml.gz`), or pick free public guides from the **Public guides** list on the Guide tab: [Open-EPG](https://www.open-epg.com/) country guides and [EPGenius](https://epgenius.org/) community guides, ticked and added in one click. Each channel is matched to every guide that has it (by `tvg-id`, then name), best match first. The first guide is used in full and the others fill any times it leaves empty, so a provider guide with only one day ahead is topped up from a fuller guide. You can reorder, remove or add guides per channel. The output guide only contains your playlist's channels, trimmed to the days you choose. Building it for 1,000 channels from two week-long guides takes about 10 s and under 200 MB of memory. |
| **Output** | `/playlist.m3u` with `tvg-id`, `tvg-name`, `tvg-chno`, `tvg-logo`, `group-title`, `tvg-type="live"`, and the guide link in the header. `/epg.xml.gz` (and `/epg.xml`). |
| **Watch** | A player in the web UI with multiview: 1, 2, 4, 6 or 9 channels at once, one of them with sound. See [Watch in the browser](#watch-in-the-browser). |
| **AI assistant** | Optional. In **Settings → AI assistant** pick Claude (Anthropic API key) or a local model on any OpenAI-compatible server (Ollama, LM Studio, or OpenAI itself). **Channels → AI suggestions → Ask AI** sends your enabled channels' names, groups, stream counts and health (never stream links or logins) and gets back channels to hide, merge, move to a group or rename, each with a reason. You can add an instruction such as "hide non-English channels". Nothing changes until you accept a suggestion; accepted ones are ordinary manual edits. **AI chat** (under the suggestions) takes plain requests like "hide everything in the Adult group" or "move all HBO channels to Movies": the AI finds the channels and hides, enables, moves or renames them right away, at most 500 channels per reply; merges it proposes go to AI suggestions. **Undo** reverts the last reply's changes. The API key is stored in the database and never shown again in the UI or API. |
| **Plex Live TV** | Optional. In **Settings → Plex Live TV** sign in with Plex and pick your server. The app then appears in Plex as a TV tuner with your channels and guide, and keeps Plex up to date by itself; see [Plex](#plex-live-tv). |
| **Manual fixes** | Rename, regroup, renumber, change logo, merge channels, split a stream out into its own channel, prefer a stream. Edits survive refreshes. |

### How the playlist links to streams

Choose in **Settings → Playlist stream links**:

- **Redirect** (default): each playlist entry points at this server, which sends the player to the
  channel's best stream *at that moment*. Re-ranking after tests takes effect without reloading the playlist.
- **Proxy with failover**: the video flows through this server; if a source drops mid-stream it
  switches to the next one. Uses your server's bandwidth. HLS (`.m3u8`) sources fall back to redirect.
- **Direct**: the playlist holds the provider URLs. Keeps working if this server is down, but no failover.

If a provider needs a special User-Agent, set it on the source (used for refreshes and tests) and
also in IPTV Deck's playlist User-Agent setting, since a redirect can't carry headers. Direct mode
writes the headers into the playlist with `|User-Agent=...`.

### Watch in the browser

On the **Watch** tab, click a tile, then a channel. Clicking a tile also gives it the sound; dragging swaps tiles.
The layout and channels are remembered, and nothing plays after opening the page until you press **Resume**.

- **Connections.** Every channel you watch takes one of its source's **Max connections** (Sources tab, 1 by default),
  so set that to what your provider allows before using multiview. When a source is full, the channel's streams from
  other sources are used. The same channel in two tiles or on two devices counts once. Other players that go straight
  to the provider (redirect and direct links) can't be counted here.
- **Server load.** Most channels are H.264, which is passed on as it is and costs little CPU. HEVC and MPEG-2 have to be
  converted, which can take a CPU core or more per channel. **Settings** has the picture height (720p by default) and
  the number of conversions at once (2 by default). When a channel has both kinds, the player picks H.264.
- **Delay.** The picture is roughly 5 to 15 seconds behind live. There is no pause or rewind.
- Video passes through this server, in memory (about 10 to 30 MB per channel, plus ffmpeg itself).
- iPhones need iOS 17.1 or later.

## Plex Live TV

Open **Settings → Plex Live TV**, check the address your Plex server uses to reach this app, press
**Sign in with Plex** and pick your server. The first setup can take a few minutes while Plex reads the guide.

- **It stays up to date.** After every source refresh, guide refresh or edit, new channels are added and mapped
  to their guide in Plex, and removed ones are taken out. Changes to the guide alone are sent at most every
  3 hours. If Plex is down, the app retries, at least once an hour.
- **Channel numbers in Plex stay put.** A channel keeps its number when others come and go, so recordings keep
  pointing at the right channel. A number you set on a channel is used in Plex too.
- **480 channels by default**, the size Plex setups are known to handle. Pick groups to choose which ones, or
  raise the limit to at most 700.
- **Connections.** Each channel watched or recorded uses one connection to your provider, up to the source's
  **max connections**. When all are in use, Plex says that no tuner is available.
- The video is passed on unchanged through this server, and a stream that fails is replaced by the channel's
  next one. Plex converts it when a device can't play it.
- Give this app a fixed IP address. If it does change, correct it in the panel.
- The tuner address contains a secret, because Plex can't send a password. Don't share it.

## Install on Proxmox (LXC)

**Option A, one command on the Proxmox host.** Creates an unprivileged Debian 12 container
(2 cores, 1 GB RAM, 8 GB disk, DHCP on `vmbr0`) and installs the app:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/mhauser20/iptv-aggregator/main/deploy/proxmox-create-lxc.sh)"
```

Change defaults with variables, e.g. `CTID=150 STORAGE=local-zfs IP=192.168.1.50/24,gw=192.168.1.1`.

**Option B, an existing Debian/Ubuntu LXC.** Copy or clone the repo into it, then as root:

```bash
bash deploy/install-lxc.sh
```

That installs Python, ffmpeg and a systemd service on port 8080, with data in
`/var/lib/iptv-aggregator`. Update later from the web UI (Settings → Updates → **Update now**) or with
`bash /opt/iptv-aggregator/deploy/install-lxc.sh update`.
Logs: `journalctl -u iptv-aggregator -f`. Settings (port, admin password): `/etc/iptv-aggregator.env`.

### Restarts, updates and backups

Everything you set is saved to disk the moment you save it, so restarting the LXC (or the whole
Proxmox host) keeps it all: settings, the access token, sources and their logins, guide sources,
category on/off choices, name filters, channel renames/numbers/merges, preferred streams and the
last stream test results. The container is created with **Start at boot** on, and the service
starts with it.

Work that a restart cuts off picks up again on its own: a stream test run that was going starts
again shortly after boot, and a source whose first refresh never finished is refreshed. A manual
"Refresh all" or "Test all" clicked just before a restart is not repeated; the schedule catches up.

**Updating from the web UI.** The header shows **Update available** when GitHub has newer commits on
`main` (even if you installed from another branch; set `UPDATE_BRANCH` in `/etc/iptv-aggregator.env` to follow another); Settings → Updates lists them. **Update now** pulls the code, installs
Python packages and restarts the service (a few seconds); the page reloads on the new version. Your data
is never touched. The service runs as an unprivileged user, so the button only drops a request file in
`/var/lib/iptv-aggregator`; a root systemd unit (`iptv-aggregator-update.path`) picks it up and runs
`deploy/self-update.sh`. Installs from before this feature need one console update
(`install-lxc.sh update`) to install that unit; the UI shows the command until then. Turn the automatic
check off in Settings if you don't want the app to contact GitHub.

What lives where:

| | |
|---|---|
| `/var/lib/iptv-aggregator/` | Database with all options and channels, guide cache, output files, uploaded M3U files |
| `/etc/iptv-aggregator.env` | Port and admin password |
| `/opt/iptv-aggregator/` | Program code only; `install-lxc.sh update` replaces it and leaves your data alone |

To back up, include the container in a Proxmox backup job (Datacenter → Backup), or copy the two
paths above while the service is stopped (`systemctl stop iptv-aggregator`).

## Install with Docker

```bash
docker compose up -d --build
```

Data lives in `./data`. Open `http://<host>:8080`. To update, run `git pull && docker compose up -d --build`
(the in-app Update button is for the LXC install).

## Add it to IPTV Deck

1. Open the web UI, add your sources under **Sources**, and wait for the first refresh.
2. Turn off unwanted categories under **Categories**, then tidy up under **Channels**.
3. Copy the **Playlist** link from the Dashboard.
4. In IPTV Deck: **Settings → Playlists → Add playlist → M3U playlist URL**, paste the link.
   The guide link is in the playlist header (`url-tvg`), so IPTV Deck adds it as **Playlist guide**
   on its own. On TVs, if the guide doesn't show, add the **Guide** link from the Dashboard on the
   XMLTV guide page.

Tips:
- Set **Settings → Public base URL** to the address IPTV Deck will use (e.g. `http://192.168.1.50:8080`),
  especially if you browse the UI through a different hostname.
- Keep the playlist link free of `username=`/`password=` so IPTV Deck treats it as a plain M3U.
  Use the optional **Access token** instead if you want the links protected.
- IPTV Deck refreshes link playlists automatically; channel number and name changes appear after its next update.

## Configuration

Environment variables:

| Variable | Default | |
|---|---|---|
| `DATA_DIR` | `./data` | SQLite database, guide cache, output files |
| `ADMIN_PASSWORD` | *(none)* | If set, the web UI and API require HTTP basic auth (user `admin`); programs can use an API key instead. The playlist, guide and stream links use the access token instead. |
| `FFPROBE` | `ffprobe` | Path to ffprobe |
| `FFMPEG` | `ffmpeg` | Path to ffmpeg, used by the Watch tab |

Everything else is in the **Settings** tab.

## API

The web UI's API is documented by the app itself: **API docs** in the header opens Swagger UI (`/docs`), where
you can try every operation; `/redoc` is a version for reading and `/openapi.json` is for tools. They work
offline and use the same password as the web UI. **Settings → API access** switches the API on or off for other
programs and manages API keys (read only or full access, optional expiry). For login, keys, background jobs and copy-paste examples, see the
[API guide](docs/api.md).

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest openapi-spec-validator
.venv/bin/pytest -q            # needs ffmpeg/ffprobe installed
.venv/bin/uvicorn app.main:app --reload --port 8080
```

The tests start a fake M3U provider, a fake Xtream provider and fake XMLTV guides on localhost and
run the whole pipeline: refresh → merge → filter → ffprobe → EPG match → playlist/guide output.

Layout: `app/parsers.py` (M3U/Xtream), `app/sources.py` (refresh), `app/normalize.py` + `app/merge.py`
(channel matching), `app/probe.py` (ffprobe), `app/epg.py` (guides), `app/output.py` (playlist,
stream ranking), `app/jobs.py` (background queue + schedule), `app/main.py` (API + player endpoints), `app/player.py` (Watch tab: ffmpeg per channel),
`app/connections.py` (connections per source), `app/api_keys.py` (API keys), `app/schemas.py` (request
and answer shapes), `app/openapi.py` (API description, docs pages), `app/static/` (web UI).

A new endpoint needs a `doc(...)` in its decorator and a docstring; `tests/test_api_docs.py` fails without them,
or when a real answer doesn't match its documented shape.
