# Spec Delta

## ADDED Requirements

### Requirement: Guide order by drag and drop
The system SHALL let the user drag guide sources into an order on the Guide tab and SHALL store that order as guide priorities, highest at the top, so it survives restarts and is used wherever guide priority is used.

#### Scenario: Drag a guide to the top
- **WHEN** the user drags the bottom guide source above the others
- **THEN** that guide gets the highest priority and the list shows it first after reload
