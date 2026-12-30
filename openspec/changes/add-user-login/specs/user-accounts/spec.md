# Spec Delta

## Purpose

Defines who the people using the web UI are, which of the three roles each one has, what that role allows, and how admins manage them.

## ADDED Requirements

### Requirement: Local users
The system SHALL keep its own users, each with a unique user name, one role (admin, editor or viewer) and an on/off state. User names SHALL be compared without regard to upper and lower case. Users SHALL exist independently of any outside provider.

#### Scenario: Name already taken
- **WHEN** a user "Anna" exists and an admin creates "anna"
- **THEN** the request is refused with a message that the name is taken

#### Scenario: Provider removed
- **WHEN** the outside provider's settings are removed
- **THEN** all users remain and those with a password can still log in with it

### Requirement: Manage users
An admin SHALL be able to list, create, rename, switch off and on, and delete users, change their role, and set a new password for them.

#### Scenario: Create a user
- **WHEN** an admin creates "anna" with a password and the role editor
- **THEN** Anna can log in and has the editor's rights

#### Scenario: Change a role
- **WHEN** an admin changes a logged-in editor to viewer
- **THEN** that user's next request already follows the viewer's rights

#### Scenario: List users
- **WHEN** an admin opens the panel
- **THEN** each user is shown with role, state, whether an outside account is linked, and last login

### Requirement: Password storage
Passwords SHALL be 8 to 200 characters long. They SHALL be stored only in a form from which they can't be read back, and SHALL NOT appear in any answer or log.

#### Scenario: Database inspected
- **WHEN** the database file is read
- **THEN** no password appears in it

#### Scenario: Too short
- **WHEN** a password with 7 characters is set
- **THEN** the request is refused, its message names the minimum length, and the old password still works

### Requirement: Change own password
Every logged-in user SHALL be able to change their own password by giving the current one. A user without a password SHALL be able to set a first one.

#### Scenario: Wrong current password
- **WHEN** a user gives a wrong current password
- **THEN** the password stays as it was and a message says so

### Requirement: Admin role
An admin SHALL be able to use every part of the web UI. Only an admin SHALL be able to manage users, the login and provider settings, API keys and the two API switches, and to check for or install app updates.

#### Scenario: Admin opens Settings
- **WHEN** an admin opens Settings
- **THEN** every panel is shown

### Requirement: Editor role
An editor SHALL be able to use every tab and change everything except what is reserved for admins. The server SHALL refuse reserved requests with 403, and the web UI SHALL NOT show their controls.

#### Scenario: Editor changes a setting
- **WHEN** an editor changes the test interval in Settings
- **THEN** it is saved

#### Scenario: Editor tries to manage users
- **WHEN** an editor's session sends a request to create a user
- **THEN** the answer is 403 and no user is created

#### Scenario: Editor changes an API switch
- **WHEN** an editor's session sends `{"api_enabled": false, "test_workers": 2}` to `PUT /api/settings`
- **THEN** the answer is 403 and neither setting changes

### Requirement: Viewer role
A viewer SHALL be able to use only the Dashboard and the Watch tab. The server SHALL refuse everything else with 403, including operations added later that were not explicitly opened to viewers. The web UI SHALL show only those two tabs.

#### Scenario: Viewer watches
- **WHEN** a viewer searches a channel on the Watch tab and clicks it
- **THEN** it plays

#### Scenario: Viewer calls another operation
- **WHEN** a viewer's session requests `/api/sources` or starts a job
- **THEN** the answer is 403 and nothing happens

### Requirement: What viewers can see
Viewers SHALL NOT receive stream links, provider logins, the access token, the playlist and guide links, or the activity log. They SHALL only find and play channels that are switched on.

#### Scenario: Viewer's dashboard
- **WHEN** a viewer opens the Dashboard
- **THEN** it shows the counts and whether work is running, without links, action buttons or activity log

#### Scenario: Switched-off channel
- **WHEN** a viewer's session asks to play a channel that is switched off
- **THEN** the answer is 404 and nothing plays

### Requirement: Always one working admin
While login is on, the system SHALL refuse to delete, switch off or demote the last admin who is switched on and has a password.

#### Scenario: Last admin
- **WHEN** the only such admin tries to change their own role to editor
- **THEN** the request is refused with an explanation and nothing changes

### Requirement: Accounts survive restarts
Users, passwords, roles, links to outside accounts and open logins SHALL be stored in the data directory and survive a restart.

#### Scenario: Container restart
- **WHEN** a user is logged in and the LXC restarts
- **THEN** their open page keeps working without a new login
