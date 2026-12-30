# Spec Delta

## Purpose

Lets the owner require a login for the web UI, and lets people log in and out safely without the owner being locked out of their own install.

## ADDED Requirements

### Requirement: Login is optional
The system SHALL offer a switch in Settings that makes the web UI require a login. It SHALL be off by default. While it is off, access SHALL work as it did before users existed, including `ADMIN_PASSWORD`, and everyone who gets in has an admin's rights.

#### Scenario: After the update
- **WHEN** an existing install is updated and nothing is changed
- **THEN** the web UI, the API and existing scripts work as before

#### Scenario: Users prepared in advance
- **WHEN** users exist but login is off
- **THEN** the web UI opens without a login page

### Requirement: Switch login on safely
Switching login on SHALL need the user name and password of an existing, switched-on admin. The browser that switches it on SHALL be logged in as that admin right away.

#### Scenario: No admin yet
- **WHEN** login is off and no admin with a password exists
- **THEN** the panel asks to create one first, and the switch can't be turned on

#### Scenario: Wrong password
- **WHEN** the wrong admin password is entered
- **THEN** login stays off and a message says so

#### Scenario: Switched on
- **WHEN** the right admin password is entered
- **THEN** login is on, this browser continues without interruption, and other browsers see the login page

### Requirement: Login page
While login is on, opening the web UI without being logged in SHALL show a login page with user name and password, and a button for the outside provider if one is switched on. The page SHALL contain no data from the install except the provider's display name.

#### Scenario: Log in
- **WHEN** a user enters the right user name and password
- **THEN** the web UI opens with the tabs of their role

#### Scenario: Wrong details
- **WHEN** the user name is unknown, the password is wrong, or the user is switched off
- **THEN** the page shows the same message in all three cases

#### Scenario: Works offline
- **WHEN** the browser can reach only the app
- **THEN** the login page renders completely

#### Scenario: API switched off
- **WHEN** the API is switched off in Settings
- **THEN** logging in and out still works

### Requirement: Protection of everything else
While login is on, the server SHALL refuse web UI requests without a valid login with 401 and change nothing. Another website SHALL NOT be able to act through a user's login.

#### Scenario: Login ends while a page is open
- **WHEN** a user's login has ended and their open page sends a request
- **THEN** the page goes to the login page, and after logging in returns to the same tab

#### Scenario: Request from another website
- **WHEN** a page on another website sends a change request to the app from a logged-in browser
- **THEN** it is refused

### Requirement: Account menu
While login is on, the header SHALL show the user's name with a menu to change the password, link or unlink the outside account, and log out.

#### Scenario: Log out
- **WHEN** the user chooses "Log out"
- **THEN** the login page shows, and the old login can't be used again even if it was copied

### Requirement: Length of a login
A login SHALL end after it was unused for a number of days that admins can set from 1 to 365, 30 by default.

#### Scenario: Unused login
- **WHEN** the setting is 7 days and a browser returns after 8 days
- **THEN** it sees the login page

#### Scenario: Restart of the browser
- **WHEN** a user closes the browser and opens it the next day
- **THEN** they are still logged in

### Requirement: End logins
Switching off or deleting a user, or an admin setting their password, SHALL end all of that user's logins immediately. Changing one's own password SHALL end all of one's other logins.

#### Scenario: User switched off
- **WHEN** an admin switches off a user who is logged in
- **THEN** that user's next request is refused

#### Scenario: Password changed
- **WHEN** a user changes their password on the laptop
- **THEN** the laptop stays logged in and their phone sees the login page

### Requirement: Slow down guessing
After 5 failed logins in a row for one user name from one address, the system SHALL refuse further tries for that name from that address for at least one minute, longer with each further failure up to 15 minutes, and SHALL say how long to wait.

#### Scenario: Many wrong passwords
- **WHEN** a sixth try follows five wrong ones, with the right password
- **THEN** it is refused with 429 and the waiting time

#### Scenario: Somebody else
- **WHEN** one name is blocked from one address
- **THEN** the same user can still log in from another address

### Requirement: Recover from a lockout
A command on the server SHALL list users, set a user's password, and switch login off, without needing a login. The README SHALL give the exact command for the Proxmox LXC and for Docker.

#### Scenario: Forgotten admin password
- **WHEN** the owner runs the documented command to set a new admin password
- **THEN** they can log in with it at once, without restarting the app

#### Scenario: Switch login off
- **WHEN** the owner runs the documented command to switch login off
- **THEN** the web UI opens again as it did before login was switched on

### Requirement: Login settings panel
Settings SHALL have a "Users and login" panel, shown only to admins, with the login switch, the length of a login, the users, and the outside provider. The panel SHALL mention that passwords travel unencrypted when the page was opened over `http://`.

#### Scenario: Editor opens Settings
- **WHEN** an editor opens Settings
- **THEN** the panel is not shown and the server refuses its data with 403
