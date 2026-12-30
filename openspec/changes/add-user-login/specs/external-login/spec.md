# Spec Delta

## Purpose

Lets users sign in through PocketID or another OAuth provider by linking that identity to their local user.

## ADDED Requirements

### Requirement: OpenID Connect provider
An admin SHALL be able to set up a provider such as PocketID with a display name, its address, a client ID and an optional client secret. The system SHALL find the provider's other addresses by itself. The panel SHALL show the callback address to enter at the provider.

#### Scenario: Set up PocketID
- **WHEN** an admin enters PocketID's address, client ID and secret, switches the provider on and saves
- **THEN** the login page shows a button with the provider's display name

#### Scenario: Provider can't be reached
- **WHEN** the admin presses "Test" and the address is wrong
- **THEN** the panel says that the provider's description could not be read from that address

### Requirement: Plain OAuth 2.0 provider
For providers without OpenID Connect, an admin SHALL be able to enter the authorize, token and user info addresses, the scope, and the names of the fields holding the permanent user id and the user name.

#### Scenario: Set up GitHub
- **WHEN** an admin enters GitHub's three addresses with `id` as the id field and `login` as the name field
- **THEN** users can link and sign in with their GitHub account

### Requirement: Client secret stays private
The client secret SHALL be write-only: answers SHALL only say whether one is saved. Saving with a blank secret SHALL keep the saved one.

#### Scenario: Read the settings
- **WHEN** an admin reads the login settings after saving a secret
- **THEN** the secret is not in the answer

### Requirement: Link an outside account
A logged-in user SHALL be able to link their identity at the provider to their local user, and to remove the link. An admin SHALL be able to remove any user's link. The system SHALL link only when the user starts it while logged in, never because a name or email address matches.

#### Scenario: Link PocketID
- **WHEN** a logged-in user chooses "Link PocketID" and signs in there
- **THEN** the account menu shows the link, and next time the PocketID button logs them in as that user

#### Scenario: Identity already linked
- **WHEN** the identity already belongs to another local user
- **THEN** nothing is linked and a message says so

#### Scenario: Same name, not linked
- **WHEN** somebody signs in through the provider with the same user name as a local admin, but that identity is not linked
- **THEN** they do not get into the admin's account

#### Scenario: No password to fall back on
- **WHEN** a user without a password tries to remove their own link
- **THEN** it is refused with the advice to set a password first

### Requirement: Sign in through the provider
The system SHALL log a user in when the provider confirms an identity linked to a switched-on local user. The role SHALL always be the local user's.

#### Scenario: Linked user
- **WHEN** a linked viewer uses the provider's button
- **THEN** the web UI opens with the viewer's rights

#### Scenario: Switched-off user
- **WHEN** the linked local user is switched off
- **THEN** the login page says that signing in was not possible

### Requirement: Unlinked identities
By default an identity that is not linked SHALL be refused. An admin SHALL be able to switch on automatic creation and choose the role viewer or editor for new users. An automatically created user SHALL be a new local user, linked to the identity, without a password.

#### Scenario: Default
- **WHEN** someone with an unlinked identity signs in through the provider
- **THEN** no user is created, and the login page says to log in with a password and link the account first

#### Scenario: Automatic creation
- **WHEN** automatic creation is on with the role viewer and a new identity signs in
- **THEN** a viewer is created with the provider's user name and is logged in

#### Scenario: Name is taken
- **WHEN** automatic creation is on and a local user already has that name
- **THEN** the new user gets the name with a number added, and the existing user is untouched

### Requirement: Password login stays available
Logging in with a password SHALL keep working while a provider is set up, also when the provider is down or its settings are wrong.

#### Scenario: Provider is down
- **WHEN** the provider doesn't answer
- **THEN** the login page still loads promptly, its button leads to a clear message, and the password works

### Requirement: Safe sign-in exchange
The system SHALL accept an answer from the provider only once, within 10 minutes, and only in the browser that started the sign-in. Refused or failed sign-ins SHALL return to the login page or account menu with a message that contains no secrets or text supplied by the provider.

#### Scenario: Replayed or foreign answer
- **WHEN** a callback address is opened a second time or in another browser
- **THEN** nobody is logged in or linked

#### Scenario: User cancels
- **WHEN** the user cancels at the provider
- **THEN** the login page returns with the message that signing in was cancelled or failed

### Requirement: Changing the provider
A link SHALL count only for the provider it was made with. The panel SHALL warn about this before a change that makes existing links unusable.

#### Scenario: Move to another provider
- **WHEN** an admin replaces PocketID with another provider and an identity there happens to have the same id
- **THEN** the old link does not let that identity in
