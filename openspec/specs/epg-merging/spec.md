# epg-merging Specification

## Purpose
Combine guide data from provider guides and extra XMLTV sources into one guide that covers exactly the channels in the playlist.

## Requirements

### Requirement: Guide sources
The system SHALL download XMLTV guides (plain or gzip, detected by content), index their channels and programme counts, refresh them every `refresh_hours`, and keep the previous copy when a download fails.

#### Scenario: Gzipped guide
- **WHEN** a guide URL returns gzip data without a `.gz` name
- **THEN** it is decompressed and indexed

### Requirement: Automatic matching
For channels without manual guide choices, the system SHALL build a ranked list of guide channels, at most one per enabled guide source. Each guide source contributes its best candidate by: exact tvg-id of any of the channel's streams, then normalized display name, then a loose name match that also ignores words like "channel", "tv", "network". The list is ordered by match confidence (tvg-id match in the guide that came with the same provider as the stream, other tvg-id match, display name, loose name) and then by guide priority.

#### Scenario: Name-only match
- **WHEN** a channel `Fox News` has no tvg-id and a guide lists `Fox News Channel HD`
- **THEN** that guide channel is in the channel's list

#### Scenario: Several guides cover a channel
- **WHEN** the provider guide and an extra guide both have a channel matching `CNN`
- **THEN** the channel's list holds both, provider guide first

### Requirement: Manual matching
The system SHALL let the user view a channel's ranked guide list, add a guide channel found by search, remove one, move one up or down, set "no guide", or return to automatic matching. A manually edited list SHALL NOT be changed by automatic matching.

#### Scenario: Manual choice kept
- **WHEN** the user assigns a guide channel and automatic matching runs
- **THEN** the user's choice is kept

#### Scenario: Manual list kept
- **WHEN** the user reorders a channel's guides and automatic matching runs
- **THEN** the user's order is kept

#### Scenario: Back to automatic
- **WHEN** the user chooses automatic matching for a channel
- **THEN** the next rebuild replaces its list with the automatic one

### Requirement: Merged guide output
The system SHALL write `epg.xml` and `epg.xml.gz` containing a `<channel>` for every playlist channel, with ids equal to the playlist's `tvg-id`, and programmes within `epg_days_past` before and `epg_days_future` after now. For each channel, programmes from the first guide in its list are all included; programmes from each later guide are included only where they do not overlap a programme already included for that channel. One guide channel MAY feed several playlist channels.

#### Scenario: Old programmes
- **WHEN** a programme ended before the past window
- **THEN** it is left out

#### Scenario: Gap filled from second guide
- **WHEN** the first guide has programmes for today only and the second guide has today and tomorrow
- **THEN** the output has the first guide's programmes today and the second guide's programmes tomorrow, with no overlapping programmes

#### Scenario: Empty first guide
- **WHEN** the first guide has no programmes in the window for a channel
- **THEN** the channel's programmes come from the next guide in its list

#### Scenario: Partial overlap
- **WHEN** a second-guide programme overlaps the end of a first-guide programme
- **THEN** the second-guide programme is left out rather than trimmed

### Requirement: Public guide catalogs
The system SHALL list ready-made public XMLTV guides from the Open-EPG and EPGenius catalogs, let the user filter them and add several at once with a chosen priority and refresh interval, and add each as a normal guide source. A guide whose URL is already a guide source SHALL be shown as added and SHALL NOT be added again. When the Open-EPG site cannot be read, the system SHALL list a built-in set of Open-EPG country guides instead.

#### Scenario: Add a country guide
- **WHEN** the user ticks Open-EPG "United Kingdom" and clicks Add
- **THEN** a guide source named `Open-EPG: United Kingdom` with URL `https://www.open-epg.com/files/unitedkingdom.xml.gz` is created and refreshed

#### Scenario: Already added
- **WHEN** a guide source with the same URL exists
- **THEN** the catalog marks that guide as added and adding it again creates nothing

#### Scenario: Catalog site down
- **WHEN** the Open-EPG Guides page cannot be fetched
- **THEN** the catalog still lists the built-in country guides

### Requirement: Guide order by drag and drop
The system SHALL let the user drag guide sources into an order on the Guide tab and SHALL store that order as guide priorities, highest at the top, so it survives restarts and is used wherever guide priority is used.

#### Scenario: Drag a guide to the top
- **WHEN** the user drags the bottom guide source above the others
- **THEN** that guide gets the highest priority and the list shows it first after reload

### Requirement: Compare guide listings
The system SHALL show, for a channel, the programmes each of its enabled guides lists from 2 hours ago to 24 hours ahead, next to the merged programmes the output guide gives that channel, lined up by start time. Merged programmes taken from a guide other than the first SHALL be marked with that guide's position. The user SHALL be able to add any guide channel found by search as an extra column without adding it to the channel.

#### Scenario: Two guides compared
- **WHEN** guide 1 lists programmes until 2 hours from now and guide 2 lists until 3 hours from now
- **THEN** the view shows both guides' programmes and a merged column with guide 1's programmes followed by guide 2's last programme marked as coming from guide 2

#### Scenario: Preview before adding
- **WHEN** the user presses Compare on a guide channel in the search results
- **THEN** its listings appear as an extra column marked "not added" and the channel's guide list is unchanged
