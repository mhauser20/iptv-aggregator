"""Request and response shapes of the HTTP API, used for validation and for /openapi.json.

Request models accept everything the handlers accept (form-style values such as "50" or 0/1,
unknown fields) and `sent()` returns only the fields the client really sent, so an update
never touches the others.

Response models only document: the handlers' answers are sent as they are, and
tests/test_api_docs.py checks that real answers match. Flags in answers are 0 or 1, as stored.
"""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def opt(description: str, example: Any = None, **kw) -> Any:
    """A field that may be left out. (The factory keeps a meaningless "default: null" out of the docs.)"""
    if example is not None:
        kw["examples"] = [example]
    return Field(default_factory=lambda: None, description=description, **kw)


def f(description: str, example: Any = None, **kw) -> Any:
    """A field that is always there."""
    if example is not None:
        kw["examples"] = [example]
    return Field(description=description, **kw)


def _blank_to_none(v):
    return None if v == "" else v


def _to_int(v):
    return int(v) if isinstance(v, str) and v.isdigit() else v


OptInt = Annotated[int | None, BeforeValidator(_blank_to_none)]
OptFloat = Annotated[float | None, BeforeValidator(_blank_to_none)]
OptFlag = Annotated[bool | None, BeforeValidator(_blank_to_none)]
Ids = Annotated[list[int], BeforeValidator(lambda v: [] if v is None else v)]
Flag = Literal[0, 1]


def _example(example: dict, required: tuple[str, ...] = ()) -> ConfigDict:
    """`required` marks fields that the handler insists on with its own message."""
    extra: dict[str, Any] = {"examples": [example]}
    if required:
        extra["required"] = list(required)
    return ConfigDict(json_schema_extra=extra)


# ================================================================ requests

class In(BaseModel):
    model_config = ConfigDict(coerce_numbers_to_str=True)

    def sent(self) -> dict:
        return self.model_dump(exclude_unset=True)


class SourceUpdate(In):
    model_config = _example({"priority": 5, "enabled": True})
    name: str = opt("Your name for the provider.", "My provider")
    type: Literal["m3u", "xtream"] = opt("`m3u` for a playlist link, `xtream` for an Xtream Codes account.")
    url: str = opt("Playlist link, or the Xtream server address.", "http://provider.example:8080")
    username: str | None = opt("Xtream user name.", "alice")
    password: str | None = opt("Xtream password. Sending `********` back keeps the saved one.", "example-password")
    user_agent: str | None = opt("User-Agent for refreshes and tests. Blank uses the default.", "VLC/3.0.20")
    xtream_output: Literal["ts", "m3u8"] | None = opt("Xtream live format: `ts` (default) or `m3u8` (HLS).")
    max_connections: OptInt = opt("Most connections stream tests and the web player may open together. Default 1.", 1)
    priority: OptInt = opt("Higher wins when streams are otherwise equal. Default 0.", 0)
    enabled: OptFlag = opt("Use this source. Default true.", True)
    refresh_hours: OptFloat = opt("Hours between refreshes, 0 for never. Default 12.", 12)
    new_groups_enabled: OptFlag = opt("Switch new categories from this source on. Default true.", True)


class SourceCreate(SourceUpdate):
    model_config = _example({"name": "My provider", "type": "xtream", "url": "http://provider.example:8080",
                             "username": "alice", "password": "example-password", "max_connections": 1},
                            required=("name", "type", "url"))


class CategoryRuleIn(In):
    model_config = _example({"match_type": "regex", "pattern": "^(us )?news$", "action": "map",
                             "target_group": "News"}, required=("pattern",))
    match_type: Literal["exact", "regex"] = opt("How `pattern` is compared. Default `exact`.")
    pattern: str | None = opt("Category name, or a regular expression (case is ignored).", "US News")
    action: Literal["map", "drop"] = opt("`map` moves the category to `target_group` (default), `drop` leaves it out.")
    target_group: str | None = opt("Group in your playlist. Needed when `action` is `map`.", "News")
    source_id: OptInt = opt("Only for this source. Blank or null for all sources.", 1)


class CategoryRuleCreate(CategoryRuleIn):
    first: OptFlag = opt("Put the rule before the others instead of after them.", False)


class CategorySuggestionAccept(In):
    model_config = _example({"target_group": "Sports", "categories": ["SPORTS", "US Sports"]},
                            required=("target_group", "categories"))
    target_group: str = opt("Group to move the categories to.", "Sports")
    categories: list[str] = opt("Provider category names.", ["SPORTS", "US Sports"])


class IdsIn(In):
    model_config = _example({"ids": [3, 1, 2]}, required=("ids",))
    ids: Ids = opt("Ids to act on.", [3, 1, 2])


class GroupOrderIn(In):
    model_config = _example({"names": ["News", "Sports", "Movies"]}, required=("names",))
    names: list[str] = opt("Group names, first to last. Groups left out follow in alphabetical order.",
                           ["News", "Sports", "Movies"])


class GroupsBulk(IdsIn):
    model_config = _example({"ids": [4, 5], "enabled": False}, required=("ids", "enabled"))
    enabled: OptFlag = opt("true keeps these categories, false drops them. Left out means false.", False)


class FilterIn(In):
    model_config = _example({"pattern": "24/7"}, required=("pattern",))
    pattern: str | None = opt("Regular expression. Streams whose name matches are left out.", "24/7")


class ChannelUpdate(In):
    model_config = _example({"name": "CNN", "number": 50, "enabled": True})
    name: str | None = opt("Channel name. Blank goes back to the automatic name.", "CNN")
    group_title: str | None = opt("Playlist group. Blank goes back to the automatic group.", "News")
    logo: str | None = opt("Logo link. Blank goes back to the provider's logo.", "http://logos.example/cnn.png")
    number: OptInt = opt("Fixed channel number. Blank or null for automatic.", 50)
    enabled: OptFlag = opt("Whether the channel is in the playlist.", True)
    epg_channel_id: str | None = opt("Older way to set one guide; use `PUT /api/channels/{cid}/epg` instead. "
                                     "Blank removes the guide.", "cnn.us", deprecated=True)
    epg_source_id: OptInt = opt("Guide source of `epg_channel_id`.", 1, deprecated=True)
    epg_auto: OptFlag = opt("With a blank `epg_channel_id`: go back to automatic matching.", False, deprecated=True)

    @model_validator(mode="after")
    def _guide_needs_source(self):
        sent = self.sent()
        if sent.get("epg_channel_id") and sent.get("epg_source_id") is None:
            raise ValueError("epg_source_id is needed with epg_channel_id")
        return self


class GuideRef(In):
    epg_source_id: int = f("Guide source id.", 1)
    xml_id: str = f("Channel id inside that guide.", "cnn.us")


class ChannelGuidesIn(In):
    model_config = _example({"guides": [{"epg_source_id": 1, "xml_id": "cnn.us"}]})
    guides: list[GuideRef] | None = opt("Guides in order: the first is used in full, the others fill its gaps. "
                                        "An empty list means no guide. Needed unless `auto` is true.")
    auto: OptFlag = opt("true goes back to automatic matching.", False)


class ChannelsBulk(In):
    model_config = _example({"ids": [10, 11], "enabled": False})
    ids: Ids = opt("Channel ids.", [10, 11])
    all_in_group: str | None = opt("Act on every channel in this group instead of `ids`.", "Adult")
    enabled: OptFlag = opt("Switch the channels on or off. Leave out to keep.", False)
    group_title: str | None = opt("Move the channels to this group. Leave out to keep.", "News")


class StreamDetach(In):
    model_config = _example({"name": "CNN Backup"})
    name: str | None = opt("Name of the new channel. Blank uses the stream's own name.", "CNN Backup")


class StreamMove(In):
    model_config = _example({"channel_id": 10})
    channel_id: int = f("Channel to move the stream to.", 10)


class StreamPrefer(In):
    model_config = _example({"preference": 1})
    preference: int = opt("1 or higher puts the stream first, 0 (default) ranks it normally.", 1)


class EpgSourceUpdate(In):
    model_config = _example({"enabled": False})
    name: str = opt("Your name for the guide.", "My guide")
    url: str = opt("XMLTV link, `.xml` or `.xml.gz`. A link with a masked password (`********`) keeps the saved one.",
                   "https://guide.example/guide.xml.gz")
    priority: OptInt = opt("Higher wins when guides match a channel equally well. Default 0.", 0)
    enabled: OptFlag = opt("Use this guide. Default true.", True)
    refresh_hours: OptFloat = opt("Hours between refreshes, 0 for never. Default 12.", 12)


class EpgSourceCreate(EpgSourceUpdate):
    model_config = _example({"name": "My guide", "url": "https://guide.example/guide.xml.gz"},
                            required=("name", "url"))


class PublicGuidesAdd(In):
    model_config = _example({"ids": ["unitedkingdom"], "priority": 0}, required=("ids",))
    ids: Annotated[list[str], BeforeValidator(lambda v: [] if v is None else v)] = opt(
        "Entry ids from `GET /api/public-epg/{catalog}`.", ["unitedkingdom"])
    priority: OptInt = opt("Priority of the new guide sources. Default 0.", 0)
    refresh_hours: OptFloat = opt("Hours between refreshes. Default: the catalog's own.", 24)


class SettingsFields(BaseModel):
    """Options shared by the request and the answer."""
    output_mode: Literal["redirect", "proxy", "direct"] | None = opt(
        "How the playlist links to streams: `redirect` to the best stream, `proxy` through this server with "
        "failover, or `direct` provider links.")
    base_url: str | None = opt("Address of this server used in the playlist. Blank uses the requested address.",
                               "http://192.168.1.50:8080")
    output_token: str | None = opt("Access token for the playlist, guide and stream links. Blank means none. "
                                   "Send `generate` to create a new one.", "example-token")
    merge_by_tvg_id: OptFlag = opt("Merge streams that share a tvg-id.", True)
    merge_by_epg: OptFlag = opt("Merge channels that match the same guide channel.", True)
    strip_country_prefix: OptFlag = opt("Ignore country prefixes such as `US:` when matching.", True)
    hide_dead_channels: OptFlag = opt("Leave out channels whose streams all failed.", False)
    new_channels_enabled: OptFlag = opt("New channels start switched on.", True)
    test_interval_hours: OptFloat = opt("Hours between stream tests, 0 for never.", 24)
    test_workers: OptInt = opt("Streams tested at the same time.", 4)
    test_timeout_seconds: OptInt = opt("Seconds before a stream test gives up.", 20)
    epg_days_past: OptFloat = opt("Days of past programmes kept in the guide.", 1)
    epg_days_future: OptFloat = opt("Days of coming programmes kept in the guide.", 7)
    number_start: OptInt = opt("First automatic channel number.", 1)
    update_check: OptFlag = opt("Look on GitHub for a newer version when the web UI opens.", True)
    api_enabled: OptFlag = opt("Let programs other than the web UI use the API. Can't be changed with an API key.", True)
    api_key_required: OptFlag = opt("Refuse programs that send no API key, even with the admin password. "
                                    "Can't be changed with an API key.", False)
    player_convert_height: Annotated[Literal[480, 720, 1080] | None, BeforeValidator(_to_int)] = opt(
        "Web player: most lines of picture for video that has to be converted. Higher needs more CPU.")
    player_max_conversions: OptInt = opt("Web player: most channels converted at the same time, 0 to never convert.",
                                         2, ge=0, le=16)
    ai_provider: Literal["", "anthropic", "openai"] | None = opt(
        "Blank for off, `anthropic` for Claude, `openai` for any OpenAI-compatible server such as Ollama.")
    ai_base_url: str | None = opt("Address of the AI server.", "http://192.168.1.20:11434/v1")
    ai_model: str | None = opt("Model name.", "llama3.1:8b")
    ai_api_key: str | None = opt("Write-only: always blank in answers. Blank keeps the saved key, `clear` removes it.",
                                 "")
    ai_batch_size: OptInt = opt("Channels sent to the AI per request.", 300)
    ai_context_tokens: OptInt = opt("The model's context size in tokens, 0 to learn it automatically.", 0)
    ai_chat_max_changes: OptInt = opt("Most channels one AI chat reply may change.", 500)
    plex_enabled: OptFlag = opt("Offer the TV tuner to Plex and keep Plex up to date. Off stops both.", False)
    plex_url: str | None = opt("Address of the Plex server. Set by `POST /api/plex/connect`.",
                               "http://192.168.1.60:32400")
    plex_token: str | None = opt("Write-only: always blank in answers. Blank keeps the saved token, `clear` removes "
                                 "it.", "")
    plex_app_url: str | None = opt("Address of this app as the Plex server reaches it.", "http://192.168.1.50:8080")
    plex_groups: list[str] | None = opt("Playlist groups sent to Plex. Empty means all.", ["News"])
    plex_max_channels: OptInt = opt("Most channels sent to Plex, at most 700.", 480)
    plex_tuners: OptInt = opt("Tuners Plex may use at once. 0 uses the sources' max connections added up.", 0)


class SettingsUpdate(SettingsFields, In):
    model_config = _example({"output_mode": "redirect", "base_url": "http://192.168.1.50:8080"})


def _strip(v):
    return v.strip() if isinstance(v, str) else v


KeyName = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=100)]
KeyAccess = Literal["read", "full"]


class ApiKeyUpdate(In):
    model_config = _example({"enabled": False})
    name: KeyName = opt("Your name for the key.", "Home Assistant")
    access: KeyAccess = opt("`read` to look things up, `full` to change things too.")
    enabled: bool = opt("false refuses the key until you switch it on again.", True)


class ApiKeyCreate(In):
    model_config = _example({"name": "Home Assistant", "access": "read", "expires_in_days": 90})
    name: KeyName = f("Your name for the key, such as the program that uses it.", "Home Assistant")
    access: KeyAccess = Field("read", description="`read` to look things up, `full` to change things too.")
    expires_in_days: Annotated[Annotated[int, Field(ge=1, le=3650)] | None, BeforeValidator(_blank_to_none)] = opt(
        "Days until the key stops working. Leave out for a key that never expires.", 90)


class LoginIn(In):
    model_config = _example({"name": "anna", "password": "example-password"})
    name: Annotated[str, Field(max_length=200)] = f("User name. Upper and lower case are the same.", "anna")
    password: str = f("The user's password.", "example-password")


class PasswordChange(In):
    model_config = _example({"current_password": "example-password", "new_password": "another-password"})
    current_password: str | None = opt("The password until now. Not needed when the user has none yet.",
                                       "example-password")
    new_password: str = f("The new one, 8 to 200 characters.", "another-password")


Role = Literal["admin", "editor", "viewer"]
_ROLE = "`admin` for everything, `editor` for everything except users, login, API access and updates, `viewer` for " \
        "the Dashboard and Watch tabs."


class UserCreate(In):
    model_config = _example({"name": "anna", "password": "example-password", "role": "viewer"})
    name: str = f("User name: 1 to 64 letters (a to z), digits or . _ - @", "anna")
    password: str = f("8 to 200 characters.", "example-password")
    role: Role = f(_ROLE)


class UserUpdate(In):
    model_config = _example({"role": "editor"})
    name: str | None = opt("New user name.", "anna")
    password: str | None = opt("New password, 8 to 200 characters. Ends all of the user's logins. Blank keeps the "
                               "old one.", "example-password")
    role: Role | None = opt(_ROLE)
    enabled: OptFlag = opt("false refuses the user and ends all of their logins.", True)


class LoginSettingsFields(BaseModel):
    """Options shared by the request and the answer."""
    session_days: Annotated[Annotated[int, Field(ge=1, le=365)] | None, BeforeValidator(_blank_to_none)] = opt(
        "Days without use after which a login ends, 1 to 365.", 30)
    app_url: str | None = opt("This app's address as browsers reach it. The provider sends them back there.",
                              "http://192.168.1.50:8080")
    provider_enabled: OptFlag = opt("Show the provider's button on the login page.", True)
    provider_kind: Literal["oidc", "oauth"] | None = opt("`oidc` for OpenID Connect, such as PocketID. `oauth` for "
                                                         "plain OAuth 2.0, such as GitHub.")
    provider_name: Annotated[str, Field(max_length=60)] | None = opt("Name on the button.", "PocketID")
    provider_url: str | None = opt("`oidc`: the provider's address. The others are found from there.",
                                   "https://id.example.com")
    authorize_url: str | None = opt("`oauth`: where users sign in.", "https://github.com/login/oauth/authorize")
    token_url: str | None = opt("`oauth`: where the app exchanges the code.",
                                "https://github.com/login/oauth/access_token")
    userinfo_url: str | None = opt("`oauth`: where the app reads who signed in.", "https://api.github.com/user")
    scope: str | None = opt("`oauth`: rights to ask for. May be blank.", "read:user")
    id_field: str | None = opt("`oauth`: field with the user's permanent id.", "id")
    name_field: str | None = opt("`oauth`: field with the user name.", "login")
    client_id: str | None = opt("Client ID from the provider.", "example-client")
    client_secret: str | None = opt("Write-only: always blank in answers. Blank keeps the saved one, `clear` removes "
                                    "it.", "")
    auto_create: OptFlag = opt("Create a user when an account that is not linked signs in, instead of refusing it.",
                               False)
    auto_role: Literal["viewer", "editor"] | None = opt("Role of users created that way.")


class LoginSettingsUpdate(LoginSettingsFields, In):
    model_config = _example({"session_days": 30})
    enabled: OptFlag = opt("Only false: switches login off. To switch it on, use `POST /api/login-settings/enable`.",
                           False)


class PlexConnect(In):
    model_config = _example({"server_id": "abc123", "app_url": "http://192.168.1.50:8080"})
    app_url: str = f("Address of this app as the Plex server reaches it.", "http://192.168.1.50:8080")
    server_id: str | None = opt("One of your servers, from the sign-in.", "abc123")
    url: str | None = opt("Address of the Plex server, when connecting by hand.", "http://192.168.1.60:32400")
    token: str | None = opt("Plex token, when connecting by hand. Blank uses the saved one.", "")


class PlexRemove(In):
    model_config = _example({"forget": False})
    forget: bool = opt("Disconnect even when Plex can't be reached to delete the tuner there.", False)


class AiSuggestIn(In):
    model_config = _example({"instruction": "Hide non-English channels"})
    instruction: str | None = opt("Extra wishes in plain words, at most 1000 characters.", "Hide non-English channels")


class AiChatIn(In):
    model_config = _example({"message": "Hide everything in the Adult group"}, required=("message",))
    message: str | None = opt("What you want, at most 4000 characters.", "Hide everything in the Adult group")


class PlayerStart(In):
    model_config = _example({"channel_id": 10}, ("channel_id",))
    channel_id: int = opt("Channel to watch.", 10)
    stream_id: OptInt = opt("Play only this one of its streams. Left out: the best one, with failover.", 101)


class PlayerViewIn(In):
    model_config = _example({"layout": 4, "channels": [10, 11, None, None], "sound": 0, "volume": 0.8})
    layout: Literal[1, 2, 4, 6, 9] = f("Number of tiles.")
    channels: list[int | None] = f("Channel id in each tile, null for an empty one.", [10, 11, None, None])
    sound: int = f("The tile that has the sound, from 0.", 0)
    volume: float = f("Volume from 0 to 1.", 0.8)


# ================================================================ responses

class FieldError(BaseModel):
    field: str = f("The field with the problem.", "ids.0")
    message: str = f("What is wrong with it.", "Input should be a valid integer")


class Error(BaseModel):
    detail: str = f("What went wrong, in words.", "ids.0: Input should be a valid integer")
    errors: list[FieldError] = opt("Each problem, when the request itself was not valid.")


class Ok(BaseModel):
    ok: Literal[True] = f("Always true.", True)


class Created(BaseModel):
    id: int = f("Id of the new entry.", 1)


class Queued(BaseModel):
    queued: bool = f("true when the job was added, false when the same job was already waiting or running.", True)


class Updated(BaseModel):
    updated: int = f("How many ids were addressed.", 2)


class Counts(BaseModel):
    sources: int = f("Sources.", 2)
    streams: int = f("Streams the sources offer now.", 1840)
    streams_ok: int = f("Streams that passed their last test.", 1700)
    streams_dead: int = f("Streams that failed their last test.", 60)
    channels: int = f("Merged channels.", 950)
    channels_enabled: int = f("Channels that are switched on.", 420)
    channels_with_epg: int = f("Switched-on channels that have a guide.", 390)
    epg_sources: int = f("Guide sources.", 3)


class JobState(BaseModel):
    current: str | None = f("Job running now, or null.", "test_streams")
    started: float | None = f("When it started (Unix time), or null.", 1767000000.5)
    last: str | None = f("Job that finished last.", "rebuild")
    log: list[str] = f("Latest messages, oldest first.", ["08:00:12 channels 950 (new 0, merged by guide 3)"])
    pending: list[str] = f("Jobs that are waiting or running.", ["test_streams", "rebuild"])


class ProbeState(BaseModel):
    running: bool = f("Whether a stream test run is going.", True)
    total: int = f("Streams in the run.", 840)
    done: int = f("Streams tested so far.", 120)
    ok: int = f("Working.", 114)
    dead: int = f("Failed.", 6)


class Urls(BaseModel):
    playlist: str = f("Playlist link for your player.", "http://192.168.1.50:8080/playlist.m3u?token=example-token")
    epg: str = f("Guide link for your player.", "http://192.168.1.50:8080/epg.xml.gz?token=example-token")


class Status(BaseModel):
    version: str = f("App version.", "0.1.0")
    counts: Counts
    job: JobState
    probe: ProbeState
    urls: Urls


class Source(BaseModel):
    id: int = f("Source id.", 1)
    name: str = f("Your name for the provider.", "My provider")
    type: Literal["m3u", "xtream"] = f("Kind of source.")
    url: str = f("Playlist link or server address.", "http://provider.example:8080")
    username: str | None = f("Xtream user name.", "alice")
    password: str = f("`********` when one is saved, otherwise blank.", "********")
    user_agent: str | None = f("User-Agent for refreshes and tests.", "")
    xtream_output: str | None = f("Xtream live format.", "ts")
    max_connections: int | None = f("Most connections stream tests, the web player and Plex may open together.", 1)
    priority: int | None = f("Higher wins ties.", 0)
    enabled: Flag | None = f("1 when used.", 1)
    refresh_hours: float | None = f("Hours between refreshes.", 12)
    new_groups_enabled: Flag | None = f("1 when new categories start switched on.", 1)
    last_refresh: str | None = f("Last successful refresh.", "2026-12-29T12:00:00+00:00")
    last_error: str | None = f("Why the last refresh failed, or null.")
    stream_count: int = f("Streams it offers.", 920)
    epg_url: str | None = f("Guide link found in the playlist.", "")


class Group(BaseModel):
    id: int = f("Category id.", 4)
    source_id: int = f("Source it comes from.", 1)
    source_name: str = f("That source's name.", "My provider")
    name: str = f("The provider's category name.", "US Sports")
    enabled: Flag = f("1 when kept, 0 when dropped.", 1)
    stream_count: int = f("Streams in it.", 85)
    output_group: str | None = f("Playlist group it becomes, or null when a rule drops it.", "Sports")
    rule_id: int | None = f("Category rule that applies, or null.", 2)


class CategoryRule(BaseModel):
    id: int = f("Rule id.", 2)
    position: int = f("Order; the first matching rule wins.", 1)
    source_id: int | None = f("Source it is limited to, or null for all.")
    source_name: str | None = f("That source's name, or null.")
    match_type: Literal["exact", "regex"] = f("How `pattern` is compared.")
    pattern: str = f("Category name or regular expression.", "US Sports")
    action: Literal["map", "drop"] = f("Move to `target_group`, or leave out.")
    target_group: str | None = f("Playlist group.", "Sports")


class CategorySuggestion(BaseModel):
    key: str = f("What the names have in common.", "sports")
    target_group: str = f("Suggested group name.", "Sports")
    categories: list[str] = f("Look-alike categories.", ["SPORTS", "US Sports"])
    streams: int = f("Streams in them.", 160)


class RulesAdded(BaseModel):
    rules_added: int = f("Rules created.", 2)


class GroupOrderItem(BaseModel):
    name: str | None = f("Playlist group.", "News")
    ordered: bool = f("true when you placed it, false when it follows alphabetically.", True)


class NameFilter(BaseModel):
    id: int = f("Filter id.", 1)
    pattern: str = f("Regular expression.", "24/7")
    enabled: Flag | None = f("1 when used.", 1)


class ChannelBase(BaseModel):
    id: int = f("Channel id.", 10)
    name: str = f("Channel name.", "CNN")
    auto_name: str | None = f("Name the app would give it.", "CNN")
    name_override: Flag | None = f("1 when you set the name.", 0)
    group_title: str | None = f("Playlist group.", "News")
    group_override: Flag | None = f("1 when you set the group.", 0)
    logo: str | None = f("Logo link.", "http://logos.example/cnn.png")
    logo_override: Flag | None = f("1 when you set the logo.", 0)
    number: int | None = f("Number you fixed, or null for automatic.")
    enabled: Flag | None = f("1 when in the playlist.", 1)
    epg_source_id: int | None = f("Source of its first guide.", 1)
    epg_channel_id: str | None = f("Channel id in its first guide.", "cnn.us")
    epg_manual: Flag | None = f("1 when you chose the guides.", 0)
    epg_match: str | None = f("How the first guide was found: `tvg`, `name`, `loose`, or null.", "tvg")
    created_at: str | None = f("When the channel first appeared (UTC).", "2026-12-29 12:00:00")


class ChannelListItem(ChannelBase):
    stream_count: int = f("Streams it has.", 2)
    ok_count: int = f("Streams that work.", 2)
    dead_count: int = f("Streams that failed.", 0)
    best_height: int | None = f("Best working height in pixels.", 1080)
    best_fps: float | None = f("Best working frame rate.", 50)
    out_number: int | None = f("Number in the playlist, or null when it isn't in it.", 1)


class ChannelPage(BaseModel):
    total: int = f("Channels that match.", 1)
    page: int = f("This page.", 1)
    size: int = f("Channels per page.", 100)
    items: list[ChannelListItem]


class ChannelGroup(BaseModel):
    name: str | None = f("Playlist group.", "News")
    count: int = f("Channels in it.", 40)
    enabled: int | None = f("How many are switched on.", 38)


class Stream(BaseModel):
    id: int = f("Stream id.", 101)
    source_id: int = f("Source it comes from.", 1)
    source_name: str = f("That source's name.", "My provider")
    source_priority: int | None = f("That source's priority.", 0)
    ext_id: str = f("Id at the provider.", "101")
    name: str = f("The provider's name for it.", "US: CNN FHD")
    tvg_id: str | None = f("Guide id from the provider.", "cnn.us")
    logo: str | None = f("Logo from the provider.", "")
    group_title: str | None = f("The provider's category.", "US News")
    url: str = f("Provider link. It can contain your provider login, so treat it as a secret.",
                 "http://provider.example:8080/live/alice/example-password/101.ts")
    catchup: str | None = f("Catch-up details from the provider.", "")
    channel_id: int | None = f("Channel it belongs to.", 10)
    pinned_channel_id: int | None = f("Channel you moved it to, or null.")
    preference: int | None = f("Above 0 when you prefer it.", 0)
    active: Flag | None = f("1 while the provider offers it.", 1)
    seen_at: str | None = f("When the provider last listed it.", "2026-12-29T12:00:00+00:00")
    status: Literal["ok", "dead", "unknown"] | None = f("Result of the last test.")
    width: int | None = f("Pixels.", 1920)
    height: int | None = f("Pixels.", 1080)
    fps: float | None = f("Frames per second.", 50)
    vcodec: str | None = f("Video codec.", "h264")
    acodec: str | None = f("Audio codec.", "aac")
    bitrate: int | None = f("Bits per second.", 6000000)
    checked_at: str | None = f("When it was last tested.", "2026-12-29T12:00:00+00:00")
    check_error: str | None = f("Why the last test failed, or null.")
    fail_count: int | None = f("Failed tests in a row.", 0)


class ChannelGuide(BaseModel):
    rank: int = f("Order; 0 is used in full, the others fill its gaps.", 0)
    epg_source_id: int = f("Guide source id.", 1)
    xml_id: str = f("Channel id inside the guide.", "cnn.us")
    how: str | None = f("How it was found: `tvg`, `name`, `loose`, or null when you chose it.", "tvg")
    source_name: str = f("The guide source's name.", "My guide")
    source_enabled: Flag | None = f("1 when the guide source is used.", 1)
    display_names: list[str] = f("Names in the guide.", ["CNN"])
    icon: str | None = f("Logo in the guide.", "")


class ChannelDetail(ChannelBase):
    streams: list[Stream] = f("Streams, best first.")
    guides: list[ChannelGuide] = f("Guides in order.")


class ChannelGuides(BaseModel):
    guides: list[ChannelGuide] = f("Guides in order.")


class Programme(BaseModel):
    start: str = f("Start time (UTC).", "2026-12-29T13:00:00+00:00")
    stop: str = f("End time (UTC).", "2026-12-29T14:00:00+00:00")
    title: str = f("Title.", "Morning News")
    subtitle: str = f("Episode title, or blank.", "")
    desc: str = f("Description, at most 400 characters.", "News from around the world.")


class MergedProgramme(Programme):
    rank: int = f("Which of the channel's guides it came from.", 0)


class GuideListings(BaseModel):
    epg_source_id: int = f("Guide source id.", 1)
    xml_id: str = f("Channel id inside the guide.", "cnn.us")
    source_name: str = f("The guide source's name.", "My guide")
    programmes: list[Programme] = f("Programmes in the time window.")


class ChannelListings(BaseModel):
    from_: str = f("Start of the window (UTC).", "2026-12-29T11:00:00+00:00", alias="from")
    to: str = f("End of the window (UTC).", "2026-12-30T13:00:00+00:00")
    guides: list[GuideListings] = f("What each guide lists.")
    merged: list[MergedProgramme] = f("What your player gets.")


class TestQueued(Queued):
    __test__ = False  # not a pytest class
    channels: int = f("Channels to test.", 2)
    streams: int = f("Streams to test.", 5)


class Deleted(BaseModel):
    deleted: int = f("Channels removed.", 3)


class Detached(BaseModel):
    channel_id: int = f("Id of the new channel.", 951)


class ProbeResult(BaseModel):
    status: Literal["ok", "dead", "unknown"] = f("`unknown` when the test could not run.")
    error: str | None = f("Why it failed, or null.")
    width: int | None = opt("Pixels.", 1920)
    height: int | None = opt("Pixels.", 1080)
    fps: float | None = opt("Frames per second.", 50)
    vcodec: str | None = opt("Video codec.", "h264")
    acodec: str | None = opt("Audio codec.", "aac")
    bitrate: int | None = opt("Bits per second.", 6000000)


class EpgSource(BaseModel):
    id: int = f("Guide source id.", 1)
    name: str = f("Name.", "My guide")
    url: str = f("XMLTV link, with any password masked.", "https://guide.example/guide.xml.gz")
    priority: int | None = f("Higher wins ties.", 0)
    enabled: Flag | None = f("1 when used.", 1)
    refresh_hours: float | None = f("Hours between refreshes.", 12)
    origin_source_id: int | None = f("Provider it was added with, or null when you added it.")
    last_refresh: str | None = f("Last successful refresh.", "2026-12-29T12:00:00+00:00")
    last_error: str | None = f("Why the last refresh failed, or null.")
    channel_count: int | None = f("Channels in the guide.", 300)
    programme_count: int | None = f("Programmes in the guide.", 42000)


class PublicCatalog(BaseModel):
    key: str = f("Catalog name for the other public guide operations.", "open-epg")
    title: str = f("Title.", "Open-EPG")
    homepage: str = f("Website.", "https://www.open-epg.com/")
    note: str = f("What to know about it.", "One guide per country")
    refresh_hours: float = f("Suggested hours between refreshes.", 24)


class PublicGuide(BaseModel):
    id: str = f("Entry id.", "unitedkingdom")
    name: str = f("Name.", "United Kingdom")
    detail: str = f("Extra details, or blank.", "")
    url: str = f("XMLTV link.", "https://www.open-epg.com/files/unitedkingdom.xml.gz")
    added: bool = f("true when it is already one of your guide sources.", False)


class PublicGuides(BaseModel):
    entries: list[PublicGuide]
    error: str | None = f("Set when the site could not be read and a built-in list is shown.")


class PublicGuidesAdded(BaseModel):
    added: int = f("Guide sources created.", 1)
    ids: list[int] = f("Their ids.", [4])


class EpgChannel(BaseModel):
    epg_source_id: int = f("Guide source id.", 1)
    xml_id: str = f("Channel id inside the guide.", "cnn.us")
    display_names: str = f("Names in the guide, as a JSON list in a string.", '["CNN"]')
    icon: str | None = f("Logo in the guide.", "")
    source_name: str = f("The guide source's name.", "My guide")


class Settings(SettingsFields):
    ai_api_key_set: bool = f("Whether an AI key is saved.", False)
    plex_token_set: bool = f("Whether a Plex token is saved.", False)
    admin_password_set: bool = f("Whether `ADMIN_PASSWORD` is set.", True)


class ApiKey(BaseModel):
    id: int = f("Key id.", 1)
    name: str = f("Your name for it.", "Home Assistant")
    prefix: str = f("The key's first characters, to recognise it.", "iptv_Ab3dE")
    access: KeyAccess = f("`read` or `full`.")
    enabled: Flag = f("Whether it is switched on.", 1)
    created_at: str = f("When it was created (UTC).", "2026-12-29T13:00:00+00:00")
    expires_at: str | None = f("When it stops working, or null for never.", "2027-03-29T13:00:00+00:00")
    expired: bool = f("Whether that time has passed.", False)
    last_used_at: str | None = f("Last use, accurate to about a minute, or null.", "2026-12-29T14:00:00+00:00")
    last_used_ip: str | None = f("Address of the last use, or null.", "192.168.1.20")


class ApiKeyCreated(ApiKey):
    key: str = f("The full key. It is never shown again.", "iptv_example-key")


class Me(BaseModel):
    name: str = f("Your user name.", "anna")
    role: Role = f(_ROLE)
    has_password: bool = f("Whether you can log in with a password.", True)
    provider: str | None = f("Name of the outside provider, or null when none is switched on.", "PocketID")
    linked: bool = f("Whether your account at that provider is linked.", True)
    linked_name: str | None = f("Your name there, or null.", "anna")


class LinkStart(BaseModel):
    url: str = f("Open this in the browser to sign in at the provider.", "https://id.example.com/authorize?state=abc")


class User(BaseModel):
    id: int = f("User id.", 1)
    name: str = f("User name.", "anna")
    role: Role = f(_ROLE)
    enabled: Flag = f("Whether the user is switched on.", 1)
    has_password: bool = f("Whether the user can log in with a password.", True)
    linked: bool = f("Whether an account at the current outside provider is linked.", False)
    linked_name: str | None = f("The name of that account, or null.")
    created_at: str = f("When the user was created (UTC).", "2026-12-30T13:00:00+00:00")
    last_login_at: str | None = f("Last login, or null for never.", "2026-12-30T14:00:00+00:00")


class LoginSettings(LoginSettingsFields):
    enabled: bool = f("Whether the web UI needs a login.", True)
    client_secret_set: bool = f("Whether a client secret is saved.", True)
    admin_ready: bool = f("Whether an admin exists who can log in with a password. Needed to switch login on.", True)
    links: int = f("Users linked with the provider as it is set up now.", 2)
    issuer: str = f("What links belong to. When a change to the provider changes this, existing links stop working.",
                    "https://id.example.com")


class ProviderTest(BaseModel):
    ok: bool = f("Whether the provider answered as needed.", True)
    error: str | None = f("What is wrong, or null.")


class PlexStatus(BaseModel):
    enabled: bool = f("Whether Plex support is on.", True)
    connected: bool = f("Whether it is on and a server is set.", True)
    server_name: str | None = f("Name of the server, when known from the sign-in.", "Home")
    server_url: str = f("Address of the server, or blank.", "http://192.168.1.60:32400")
    tuner_url: str = f("Address of the TV tuner, or blank before the first connect. Contains a secret.",
                       "http://192.168.1.50:8080/plex/example-secret")
    guide_url: str = f("Guide for the tuner, or blank.", "http://192.168.1.50:8080/plex/example-secret/guide.xml")
    channels: int = f("Channels offered to Plex.", 420)
    left_out: int = f("Channels left out because of the limit.", 0)
    tuners: int = f("How many Plex may watch or record at once.", 2)
    watching: int = f("Streams open through the tuner now.", 0)
    last_sync: str | None = f("When Plex was last confirmed up to date (UTC).", "2026-12-29T14:00:00+00:00")
    error: str | None = f("Why the last sync failed, or null.")
    next_sync: str | None = f("Next automatic check or retry, or null.", "2026-12-29T15:00:00+00:00")
    signed_in: bool = f("Whether a sign-in is waiting for you to pick a server.", False)


class PlexSignIn(BaseModel):
    url: str = f("Page on plex.tv to open and approve.", "https://app.plex.tv/auth#?clientID=...")


class PlexServer(BaseModel):
    id: str = f("Server id for `POST /api/plex/connect`.", "abc123")
    name: str = f("Its name in Plex.", "Home")
    online: bool = f("Whether plex.tv sees it online.", True)


class PlexServers(BaseModel):
    signed_in: bool = f("Whether the sign-in was approved.", True)
    servers: list[PlexServer] = f("Plex servers you own.")


class AiTestResult(BaseModel):
    ok: bool = f("Whether the model answered.", True)
    error: str = opt("Why it didn't.", "connection refused")
    provider: str = opt("Provider in use.", "openai")
    model: str = opt("Model in use.", "llama3.1:8b")
    reply: str = opt("Start of its answer.", '{"suggestions": []}')
    context_tokens: int = opt("Context size, 0 when unknown.", 4096)


class AiSuggestionChannel(BaseModel):
    id: int = f("Channel id.", 10)
    name: str | None = f("Name, or null when the channel is gone.", "CNN")
    group_title: str | None = f("Group, or null when the channel is gone.", "News")


class AiSuggestion(BaseModel):
    id: int = f("Suggestion id.", 7)
    action: Literal["hide", "merge", "group", "rename"] = f("What it proposes.")
    channel_ids: list[int] = f("Channels it is about. For `merge` the first one stays.", [10])
    value: str | None = f("New group or name.", "News")
    reason: str | None = f("The AI's reason.", "News channel in the wrong group")
    status: Literal["pending", "applied", "dismissed", "stale"] = f("`stale` when its channels no longer exist.")
    created_at: str | None = f("When it was made (UTC).", "2026-12-29 12:00:00")
    channels: list[AiSuggestionChannel] = f("The channels as they are now.")


class AiProgress(BaseModel):
    running: bool = f("Whether the AI is working.", False)
    done: int = f("Requests finished.", 2)
    total: int = f("Requests in the run.", 2)
    error: str | None = f("Why the run stopped, or null.")
    added: int = f("Suggestions added.", 5)


class AiSuggestions(BaseModel):
    items: list[AiSuggestion]
    progress: AiProgress
    configured: bool = f("Whether an AI provider is chosen.", True)


class AiApplied(BaseModel):
    applied: int = f("Suggestions carried out.", 2)
    stale: int = f("Suggestions skipped because a channel is gone.", 0)


class AiDismissed(BaseModel):
    dismissed: int = f("Suggestions dismissed.", 1)


class AiChatMessage(BaseModel):
    role: Literal["user", "assistant"] = f("Who wrote it.")
    text: str = f("The message.", "I hid 12 channels.")
    error: str | None = opt("Why the AI could not answer.")
    changes: list[str] = opt("What the reply changed.", ["Hid 12 channels"])
    turn: int | None = opt("Number of the change set, or null when nothing changed.", 1)
    undone: bool = opt("true when its changes were undone.", True)


class AiChatState(BaseModel):
    display: list[AiChatMessage] = f("Messages, oldest first.")
    can_undo: bool = f("Whether there are changes to undo.", True)


class AiChatHistory(AiChatState):
    configured: bool = f("Whether an AI provider is chosen.", True)


class AiChatReply(AiChatState):
    reply: str = f("The AI's answer.", "I hid 12 channels.")
    error: str | None = f("Why it could not answer, or null.")
    changes: list[str] = f("What it changed.", ["Hid 12 channels"])
    changed: int = f("Channels changed.", 12)


class AiUndone(BaseModel):
    undone: int = f("Changes put back; 0 when there was nothing to undo.", 12)
    display: list[AiChatMessage] = opt("Messages, when something was undone.")
    can_undo: bool = opt("Whether there are earlier changes to undo.", False)


class UpdateLocal(BaseModel):
    version: str = f("App version.", "0.1.0")
    commit: str = f("Running commit, or blank.", "7cc08d9")
    branch: str = f("Installed branch, or blank.", "main")
    repo: str = f("GitHub repository.", "mhauser20/iptv-aggregator")
    committed: str = f("Date of the running commit, or blank.", "2026-12-17T15:00:00+00:00")
    update_branch: str = f("Branch that updates follow.", "main")
    mode: Literal["button", "docker", "manual", "setup_needed"] = f(
        "`button` when the app can update itself; otherwise how it has to be updated.")


class UpdateCommit(BaseModel):
    sha: str = f("Short commit id.", "7cc08d9")
    message: str = f("First line of the message.", "Fix guide order")
    date: str = f("Commit date.", "2026-12-17T15:00:00Z")


class UpdateCheck(BaseModel):
    checked: str | None = f("When GitHub was asked, or null.", "2026-12-29T12:00:00+00:00")
    error: str = f("Why the check failed, or blank.", "")
    available: bool = f("Whether there is an update.", True)
    behind: int = f("Commits behind.", 2)
    commits: list[UpdateCommit] = f("New commits, newest first, at most 50.")
    latest: str = opt("Newest commit id.", "7cc08d9")


class UpdateProgress(BaseModel):
    state: Literal["idle", "requested", "running", "done", "failed", "stuck"] = f("Where the update is.")
    message: str = opt("In words.", "Updated")
    old_commit: str = opt("Commit before the update.")
    new_commit: str = opt("Commit after the update.")
    started: str = opt("Start time.")
    finished: str = opt("End time, or blank.")
    log: str = f("End of the update log.", "")


class UpdateInfo(BaseModel):
    local: UpdateLocal
    check: UpdateCheck | None = f("Last check, or null when checks are off.")
    progress: UpdateProgress


class PlayerStream(BaseModel):
    stream_id: int = f("The stream being played.", 101)
    source_name: str = f("The source it comes from.", "My provider")
    stream_name: str = f("The provider's name for it.", "US: CNN FHD")
    height: int | None = f("Lines of picture at the provider, from the last test.", 1080)
    vcodec: str | None = f("Video codec at the provider, from the last test.", "h264")
    converted: bool = f("Whether the video is converted for the browser.", False)


class PlayerSession(BaseModel):
    id: str = f("Session id.", "hV3nZk1x0aQb7TgY")
    channel_id: int = f("The channel.", 10)
    stream_id: int | None = f("The one stream asked for, or null for the best.")
    name: str = f("The channel's name.", "CNN")
    state: Literal["starting", "playing", "reconnecting", "failed"] = f("What it is doing.")
    message: str = f("Why it isn't playing, or blank.", "")
    playing: PlayerStream | None = f("The stream in use, or null before the first picture.")
    playlist: str = f("HLS address of the video, ready when `state` is `playing`.",
                      "/api/player/sessions/hV3nZk1x0aQb7TgY/live.m3u8")


class PlayerTile(BaseModel):
    id: int = f("Channel id.", 10)
    name: str = f("Channel name.", "CNN")


class PlayerView(BaseModel):
    layout: Literal[1, 2, 4, 6, 9] = f("Number of tiles.")
    channels: list[PlayerTile | None] = f("The channel in each tile, null for an empty one.")
    sound: int = f("The tile that has the sound, from 0.", 0)
    volume: float = f("Volume from 0 to 1.", 0.8)
