# Spec Delta

## ADDED Requirements

### Requirement: Compare guide listings
The system SHALL show, for a channel, the programmes each of its enabled guides lists from 2 hours ago to 24 hours ahead, next to the merged programmes the output guide gives that channel, lined up by start time. Merged programmes taken from a guide other than the first SHALL be marked with that guide's position. The user SHALL be able to add any guide channel found by search as an extra column without adding it to the channel.

#### Scenario: Two guides compared
- **WHEN** guide 1 lists programmes until 2 hours from now and guide 2 lists until 3 hours from now
- **THEN** the view shows both guides' programmes and a merged column with guide 1's programmes followed by guide 2's last programme marked as coming from guide 2

#### Scenario: Preview before adding
- **WHEN** the user presses Compare on a guide channel in the search results
- **THEN** its listings appear as an extra column marked "not added" and the channel's guide list is unchanged
