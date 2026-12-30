# app-updates Specification

## Purpose
Show which version is running and whether a newer one exists, and let the user install it from the web UI where the install supports that.

## Requirements

### Requirement: Show the running version
The system SHALL show the running version (app version and git commit) in the web UI.

#### Scenario: Settings page
- **WHEN** the user opens Settings
- **THEN** the top of the Settings page and the header show the version and short commit, and the Settings page shows the branch

### Requirement: Updates follow main
The system SHALL compare with and update to the `main` branch (or `UPDATE_BRANCH` when set), whatever branch the install was cloned from.

#### Scenario: Installed from a feature branch
- **WHEN** the install is on another branch and main has newer code
- **THEN** an update is shown as available, the panel says the install is on another branch, and updating switches the checkout to main

### Requirement: Check for updates
The system SHALL compare the running commit with the latest commit of the installed branch on GitHub and report how many commits are newer, with their messages. Automatic checks SHALL be cached for at least an hour and SHALL be turned off by the `update_check` setting; a manual check SHALL always ask GitHub.

#### Scenario: Update available
- **WHEN** GitHub has commits on the branch that the running commit lacks
- **THEN** the header shows "Update available" and the Updates panel lists the new commits

#### Scenario: Up to date
- **WHEN** the running commit is the branch head
- **THEN** the Updates panel says the app is up to date

#### Scenario: GitHub unreachable
- **WHEN** the check fails
- **THEN** the Updates panel shows the error and the rest of the UI works as usual

### Requirement: Install an update from the UI
On an LXC install with the updater units, the system SHALL let the user start an update from the UI, run it as root outside the app process, show its progress and log, and keep all data in the data directory unchanged.

#### Scenario: Successful update
- **WHEN** the user clicks "Update now" and confirms
- **THEN** the code is updated, Python packages installed, the service restarted, and the page reloads showing the new commit, with all settings, sources and channels as before

#### Scenario: Failed update
- **WHEN** the update fails (for example the pull can't fast-forward)
- **THEN** the old version keeps running and the Updates panel shows "failed" with the log

#### Scenario: Update already running
- **WHEN** the user starts an update while one is running
- **THEN** the system refuses the second request

#### Scenario: Updater not installed or Docker
- **WHEN** the updater units are missing, or the app runs in Docker
- **THEN** no "Update now" button is shown and the panel shows the command to update instead
