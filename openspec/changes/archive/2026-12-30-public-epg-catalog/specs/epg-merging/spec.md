# Spec Delta

## ADDED Requirements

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
