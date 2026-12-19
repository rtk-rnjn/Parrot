# core/utils/database/schema.py

from __future__ import annotations

import asyncio
from collections.abc import Collection
from enum import Enum
from typing import Any, Literal, get_args

from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import CollectionInvalid

from .base import DatabaseMixin
from .models import Events, TodoPriority, TodoStatus
from .models.automod import (
    AllCapsTrigger,
    BanEffect,
    CategoriesCondition,
    ChannelsCondition,
    DeleteMessageEffect,
    DeleteMessagesEffect,
    DurationCondition,
    LengthTrigger,
    ListTrigger,
    MentionsTrigger,
    MessageEffect,
    MuteEffect,
    NicknameEffect,
    NoConfigCondition,
    NoConfigTrigger,
    RegexTrigger,
    RoleEffect,
    RolesCondition,
    SendAlertEffect,
    SendMessageEffect,
    SlowmodeEffect,
    TimeoutEffect,
    TimeWindowTrigger,
    ViolationEffect,
    ViolationsTrigger,
)
from .models.community import GiveawayEntryMode, WelcomeStyle
from .schema_type import Schema

type ValidationLevel = Literal["off", "strict", "moderate"]
type ValidationAction = Literal["error", "warn"]

INT: Schema = {"bsonType": ["int", "long"]}
STR: Schema = {"bsonType": "string"}
BOOL: Schema = {"bsonType": "bool"}
DATE: Schema = {"bsonType": "date"}
OID: Schema = {"bsonType": "objectId"}
ANY_OBJECT: Schema = {"bsonType": "object"}


def desc(schema: Schema, description: str, *, title: str | None = None) -> Schema:
    """Return a copy of ``schema`` with a description (and optionally a title).

    Use it on the shared constants, e.g. ``desc(INT, "Discord guild ID")``;
    the constants themselves are never mutated.
    """
    out: Schema = {**schema, "description": description}
    if title is not None:
        out["title"] = title
    return out


def nullable(schema: Schema) -> Schema:
    """Accept null in addition to whatever ``schema`` accepts.

    ``title`` / ``description`` survive: they are kept on the schema when it has
    a ``bsonType``, and on the ``anyOf`` wrapper otherwise.
    """
    if "bsonType" not in schema:
        return {"anyOf": [schema, {"bsonType": "null"}]}
    types = schema["bsonType"]
    types = types if isinstance(types, list) else [types]
    return {**schema, "bsonType": [*types, "null"]}  # type: ignore[reportReturnType]


def array_of(item: Schema, *, description: str | None = None) -> Schema:
    schema: Schema = {"bsonType": "array", "items": item}
    if description is not None:
        schema["description"] = description
    return schema


def dict_of(value: Schema, *, description: str | None = None) -> Schema:
    """For dict[str, X] fields with dynamic keys."""
    schema: Schema = {"bsonType": "object", "additionalProperties": value}
    if description is not None:
        schema["description"] = description
    return schema


def literal_of(alias: Any) -> Schema:
    """``Literal["a", "b"]`` -> ``{"enum": ["a", "b"]}``."""
    return {"enum": list(get_args(alias))}


def enum_of(cls: type[Enum]) -> Schema:
    return {"enum": [member.value for member in cls]}


def any_of(*members: Schema, title: str, description: str) -> Schema:
    return {"title": title, "description": description, "anyOf": list(members)}


def obj(
    properties: dict[str, Schema],
    *,
    optional: Collection[str] = (),
    title: str | None = None,
    description: str | None = None,
) -> Schema:
    """Closed object: unknown fields are rejected, so typos fail loudly.

    Every property is required except those named in ``optional`` (the
    NotRequired keys of the matching TypedDict). MongoDB rejects an empty
    ``required`` array, so the key is omitted when nothing is required.

    ``title`` / ``description`` are not enforced by MongoDB, but (5.0+) the
    ``description`` of a failing property is echoed back in the validation
    error details, which makes "Document failed validation" much easier to read.
    """
    unknown = set(optional) - set(properties)
    if unknown:
        msg = f"optional keys not in properties: {sorted(unknown)}"
        raise ValueError(msg)

    schema: Schema = {"bsonType": "object"}
    if title is not None:
        schema["title"] = title
    if description is not None:
        schema["description"] = description
    schema["properties"] = properties
    schema["additionalProperties"] = False
    required = [key for key in properties if key not in optional]
    if required:
        schema["required"] = required
    return schema


def entry(kinds: Any, config: Schema, *, optional_config: bool = False) -> Schema:
    """One member of an Entry[...] / EntryOptional[...] union.

    The title is derived from the Literal's values, e.g. ``"all_caps"``.
    """
    return obj(
        {"type": literal_of(kinds), "config": config},
        optional=["config"] if optional_config else (),
        title=" / ".join(map(str, get_args(kinds))),
    )


NO_CONFIG = obj({}, title="No config")

# trigger configs
ALL_CAPS_CONFIG = obj(
    {
        "min_count": desc(
            INT,
            "Minimum number of uppercase characters required to evaluate the percentage.",
        ),
        "percentage": desc(
            INT,
            "Minimum percentage of message characters that must be uppercase.",
        ),
    },
    title="All caps trigger config",
)
COUNT_CONFIG = obj(
    {"count": desc(INT, "Number of mentions required to trigger the rule.")},
    title="Count trigger config",
)
TIME_WINDOW_CONFIG = obj(
    {
        "count": desc(INT, "Number of matching events required within the time window."),
        "within_minutes": desc(INT, "Length of the counting window in minutes."),
    },
    title="Time window trigger config",
)
LIST_CONFIG = obj(
    {
        "list": desc(
            nullable(STR),
            "Name of the list to check; null means no list is selected and the check does not match.",
        )
    },
    optional=["list"],
    title="List trigger config",
)
REGEX_CONFIG = obj(
    {"regex": desc(STR, "Regular expression used to match the message or member name.")},
    title="Regex trigger config",
)
LENGTH_CONFIG = obj(
    {"length": desc(INT, "Character count used as the message length threshold.")},
    title="Length trigger config",
)
VIOLATION_TRIGGER_CONFIG = obj(
    {
        "violation_name": desc(STR, "Name of the violation to count."),
        "number_of_violations": desc(INT, "Number of matching violations required to trigger the rule."),
        "within_minutes": desc(INT, "Length of the counting window in minutes."),
    },
    title="Violations trigger config",
)

# condition configs
ROLES_CONFIG = obj(
    {
        "roles": array_of(
            desc(INT, "Discord role ID."),
            description="Role IDs used by this role condition.",
        ),
        "require_all": desc(
            BOOL,
            "Whether every listed role must match; otherwise any listed role may match.",
        ),
    },
    optional=["require_all"],
    title="Roles condition config",
)
CHANNELS_CONFIG = obj(
    {
        "channels": array_of(
            desc(INT, "Discord channel ID."),
            description="Channels used by this condition.",
        )
    },
    title="Channels condition config",
)
CATEGORIES_CONFIG = obj(
    {
        "categories": array_of(
            desc(INT, "Discord category channel ID."),
            description="Categories used by this condition.",
        )
    },
    title="Categories condition config",
)
DURATION_CONFIG = obj(
    {"minutes": desc(INT, "Account age or membership duration threshold in minutes.")},
    title="Duration condition config",
)

# effect configs
VIOLATION_EFFECT_CONFIG = obj(
    {
        "name": desc(
            nullable(STR),
            "Violation name to add or reset; null uses the default violation name.",
        )
    },
    optional=["name"],
    title="Violation effect config",
)
MESSAGE_CONFIG = obj(
    {
        "message": desc(
            nullable(STR),
            "Optional message shown to the affected user; null sends no message.",
        )
    },
    optional=["message"],
    title="Message effect config",
)
BAN_CONFIG = obj(
    {
        "duration_minutes": desc(INT, "Ban duration in minutes; zero means the ban is permanent."),
        "delete_days": desc(INT, "Number of days of the member's message history to delete."),
        "message": desc(
            nullable(STR),
            "Optional message shown to the affected user; null sends no message.",
        ),
    },
    optional=["message"],
    title="Ban effect config",
)
MUTE_CONFIG = obj(
    {
        "duration_minutes": desc(INT, "Mute duration in minutes; zero means the mute is permanent."),
        "message": desc(
            nullable(STR),
            "Optional message shown to the affected user; null sends no message.",
        ),
    },
    optional=["message"],
    title="Mute effect config",
)
TIMEOUT_CONFIG = obj(
    {
        "duration_minutes": desc(INT, "Timeout duration in minutes."),
        "message": desc(
            nullable(STR),
            "Optional message shown to the affected user; null sends no message.",
        ),
    },
    optional=["message"],
    title="Timeout effect config",
)
NICKNAME_CONFIG = obj(
    {
        "nickname": desc(
            nullable(STR),
            "Nickname to assign; null clears the member's nickname.",
        )
    },
    optional=["nickname"],
    title="Nickname effect config",
)
DELETE_MESSAGES_CONFIG = obj(
    {
        "count": desc(INT, "Maximum number of messages to delete."),
        "max_age_seconds": desc(INT, "Only delete messages no older than this many seconds."),
    },
    title="Delete messages effect config",
)
ROLE_CONFIG = obj(
    {
        "duration_seconds": desc(INT, "How long the role change lasts, in seconds."),
        "role_id": desc(
            nullable(INT),
            "Discord role ID to add or remove; null clears the configured role.",
        ),
    },
    optional=["role_id"],
    title="Role effect config",
)
SLOWMODE_CONFIG = obj(
    {
        "duration_seconds": desc(INT, "How long the channel slowmode remains enabled, in seconds."),
        "ratelimit_seconds": desc(INT, "Minimum delay between messages, in seconds."),
    },
    title="Slowmode effect config",
)
SEND_MESSAGE_CONFIG = obj(
    {
        "message": desc(STR, "Message content to send."),
        "delete_after_seconds": desc(INT, "Delay before the sent message is deleted; zero keeps it."),
        "ping_user": desc(BOOL, "Whether to mention the member who triggered the rule."),
        "channel_id": desc(
            nullable(INT),
            "Destination channel ID; null uses the current channel.",
        ),
    },
    optional=["ping_user", "channel_id"],
    title="Send message effect config",
)
ALERT_CONFIG = obj(
    {
        "message": desc(STR, "Alert content to send to moderators."),
        "channel_id": desc(
            nullable(INT),
            "Destination channel ID; null uses the configured moderation log channel.",
        ),
    },
    optional=["channel_id"],
    title="Send alert effect config",
)

TRIGGER = any_of(
    entry(NoConfigTrigger, NO_CONFIG, optional_config=True),
    entry(AllCapsTrigger, ALL_CAPS_CONFIG),
    entry(MentionsTrigger, COUNT_CONFIG),
    entry(ViolationsTrigger, VIOLATION_TRIGGER_CONFIG),
    entry(ListTrigger, LIST_CONFIG, optional_config=True),
    entry(RegexTrigger, REGEX_CONFIG),
    entry(TimeWindowTrigger, TIME_WINDOW_CONFIG),
    entry(LengthTrigger, LENGTH_CONFIG),
    title="Automod trigger",
    description="What makes an automod rule fire. One of the trigger kinds below.",
)

CONDITION = any_of(
    entry(NoConfigCondition, NO_CONFIG, optional_config=True),
    entry(RolesCondition, ROLES_CONFIG),
    entry(ChannelsCondition, CHANNELS_CONFIG),
    entry(CategoriesCondition, CATEGORIES_CONFIG),
    entry(DurationCondition, DURATION_CONFIG),
    title="Automod condition",
    description="An extra check that must pass before a rule's effects run.",
)

EFFECT = any_of(
    entry(DeleteMessageEffect, NO_CONFIG, optional_config=True),
    entry(ViolationEffect, VIOLATION_EFFECT_CONFIG, optional_config=True),
    entry(MessageEffect, MESSAGE_CONFIG, optional_config=True),
    entry(BanEffect, BAN_CONFIG),
    entry(MuteEffect, MUTE_CONFIG),
    entry(TimeoutEffect, TIMEOUT_CONFIG),
    entry(NicknameEffect, NICKNAME_CONFIG, optional_config=True),
    entry(DeleteMessagesEffect, DELETE_MESSAGES_CONFIG),
    entry(RoleEffect, ROLE_CONFIG),
    entry(SlowmodeEffect, SLOWMODE_CONFIG),
    entry(SendMessageEffect, SEND_MESSAGE_CONFIG),
    entry(SendAlertEffect, ALERT_CONFIG),
    title="Automod effect",
    description="An action taken when a rule fires and its conditions pass.",
)

RULE = obj(
    {
        "name": desc(
            STR,
            "Unique name used to identify this automod rule within the guild.",
        ),
        "trigger": TRIGGER,
        "conditions": array_of(
            CONDITION,
            description="Additional checks; every condition must pass for effects to run.",
        ),
        "effects": array_of(
            EFFECT,
            description="Actions run when the trigger fires and all conditions pass.",
        ),
        "enabled": desc(BOOL, "Whether this rule is considered during automod evaluation."),
        "priority": desc(INT, "Evaluation order; larger values are checked first."),
    },
    title="Automod rule",
    description="A trigger, optional conditions, and the effects to apply.",
)

AUTOMOD = obj(
    {
        "word_allowlist": array_of(STR, description="Words exempted from word-denylist checks."),
        "word_denylist": array_of(STR, description="Words that can trigger a word-denylist rule."),
        "website_allowlist": array_of(STR, description="Websites exempted from website-denylist checks."),
        "website_denylist": array_of(
            STR,
            description="Websites that can trigger a website-denylist rule.",
        ),
        "custom_lists": dict_of(
            array_of(STR),
            description="Named custom string lists, mapping each list name to its items.",
        ),
        "logs": array_of(STR, description="Stored automod log entries for this guild."),
        "rules": array_of(
            RULE,
            description="Configured automod rules, ordered by priority when evaluated.",
        ),
    },
    title="Automod config",
    description="Per-guild automod word/website lists and rules.",
)

WELCOME_STYLE = literal_of(WelcomeStyle)
WELCOME_CONFIG = obj(
    {
        "enabled": desc(
            BOOL,
            "Whether welcome and departure messages are enabled for this guild.",
        ),
        "on_member_join_message": desc(
            nullable(STR),
            "Template sent when a member joins; null disables the join message.",
        ),
        "on_member_join_channel_id": desc(
            nullable(INT),
            "Channel ID for join messages; null leaves the destination unset.",
        ),
        "on_member_join_role_id": desc(
            nullable(INT),
            "Role ID automatically assigned to a joining member; null assigns no role.",
        ),
        "on_member_leave_message": desc(
            nullable(STR),
            "Template sent when a member leaves; null disables the departure message.",
        ),
        "on_member_leave_channel_id": desc(
            nullable(INT),
            "Channel ID for departure messages; null leaves the destination unset.",
        ),
        # NotRequired in the TypedDict
        "on_member_join_style": desc(
            WELCOME_STYLE,
            "Optional rendering style for join messages: text, embed, or card.",
        ),
        "on_member_leave_style": desc(
            WELCOME_STYLE,
            "Optional rendering style for departure messages: text, embed, or card.",
        ),
        "accent_color": desc(
            nullable(INT),
            "Optional 24-bit RGB accent color used by welcome cards.",
        ),
        "banner_url": desc(
            nullable(STR),
            "Optional HTTPS image URL used as the welcome-card banner.",
        ),
    },
    optional=[
        "on_member_join_style",
        "on_member_leave_style",
        "accent_color",
        "banner_url",
    ],
    title="Welcome config",
)

EVENT_CONFIG = obj(
    {
        "enabled": desc(BOOL, "Whether this Discord event is logged."),
        "webhook_uri": desc(
            nullable(STR),
            "Webhook URL for event notifications; null uses no webhook.",
        ),
    },
    title="Event config",
    description="Whether an event is logged and the webhook it is sent to (null = none).",
)
EVENTS = obj(
    dict.fromkeys(Events.__annotations__, EVENT_CONFIG),
    title="Events",
    description="One config per logged Discord event. Every event key must be present.",
)

MOD_ACTION = obj(
    {
        "_id": OID,
        "guild_id": INT,
        "case_id": INT,
        "action": STR,
        "moderator_id": nullable(INT),
        "target_ids": array_of(INT),
        "reason": nullable(STR),
        "created_at": DATE,
        "expires_at": nullable(DATE),
        "metadata": dict_of(STR),
    },
    title="Moderation action",
    description="One moderation case (ban, mute, warn, ...) within a guild.",
)

USER_VIOLATION = obj(
    {
        "_id": OID,
        "violation_name": desc(STR, 'Name of the violation; "default" is the default name.'),
        "user_id": INT,
        "guild_id": INT,
        "issued_at": DATE,
        "issued_by": desc(nullable(INT), "Moderator ID; null if issued by automod."),
        "expires_at": nullable(DATE),
        "metadata": dict_of(
            STR,
            description="Optional metadata for the violation, e.g. rule name, reason.",
        ),
    },
    title="User violation",
    description="A violation issued to a user in a guild.",
)

GIVEAWAY = obj(
    {
        "_id": OID,
        "guild_id": INT,
        "channel_id": INT,
        "message_id": INT,
        "host_id": INT,
        "prize": STR,
        "winners": INT,
        "ends_at": DATE,
        "entry_mode": literal_of(GiveawayEntryMode),
        "entrants": array_of(INT),
        "ended": BOOL,
        "cancelled": BOOL,
        "ended_at": nullable(DATE),
        "created_at": DATE,
        "winner_ids": array_of(INT),
    },
    title="Giveaway",
    description="A giveaway hosted in a guild channel, with its entrants and winners.",
)

STARBOARD_ENTRY = obj(
    {
        "_id": OID,
        "guild_id": INT,
        "source_message_id": INT,
        "board_message_id": INT,
        "source_channel_id": INT,
        "author_id": INT,
        "is_nsfw": BOOL,
        "star_count": INT,
        "created_at": DATE,
        "users": array_of(INT),
    },
    title="Starboard entry",
    description="A message that has been posted to the guild's starboard.",
)

COMMAND_CONFIG = obj(
    {
        "_id": OID,
        "command_path": STR,
        "guild_id": INT,
        "enabled": BOOL,
        "ignored_roles": array_of(INT),
        "ignored_channels": array_of(INT),
        "allowed_roles": array_of(INT),
        "allowed_channels": array_of(INT),
    },
    title="Command config",
    description="Per-guild enable/ignore/allow settings for one command.",
)

TAG = obj(
    {
        "_id": OID,
        "guild_id": INT,
        "name": STR,
        "content": STR,
        "nsfw": BOOL,
        "creator_id": INT,
        "created_at": DATE,
        "aliases": array_of(STR),
        "used_count": dict_of(INT),
    },
    title="Tag",
    description="A custom tag defined by a guild administrator.",
)

CUSTOM_COMMAND = obj(
    {
        "_id": OID,
        "guild_id": INT,
        "name": STR,
        "response": STR,
        "ignored_roles": array_of(INT),
        "ignored_channels": array_of(INT),
        "enabled": BOOL,
        "require_prefix": BOOL,
        "regex": BOOL,
        "forced_disabled": nullable(BOOL),
        "forced_disabled_at": nullable(DATE),
        "last_error": nullable(STR),
        "last_error_at": nullable(DATE),
        "successful_uses": nullable(INT),
        "error_uses": nullable(INT),
        "created_at": nullable(DATE),
        "updated_at": nullable(DATE),
    },
    optional=[
        "require_prefix",
        "regex",
        "created_at",
        "updated_at",
        "forced_disabled",
        "successful_uses",
        "error_uses",
        "last_error",
        "last_error_at",
        "forced_disabled_at",
    ],
    title="Custom command",
    description="A custom command defined by a guild administrator.",
)

GUILD = obj(
    {
        "_id": desc(INT, "Discord guild ID."),
        "command_prefix": desc(STR, "Text prefix used to invoke commands in this guild."),
        "hub_channel_id": desc(
            nullable(INT),
            "Channel ID used for the guild hub; null means no hub channel is configured.",
        ),
        "suggestion_channel_id": desc(
            nullable(INT),
            "Channel ID where suggestions are posted; null disables the suggestion destination.",
        ),
        "hub_channel_owners": dict_of(
            desc(INT, "Discord user ID of the channel owner."),
            description="Mapping from hub channel ID strings to the Discord user IDs that own those channels.",
        ),
        "muted_members": array_of(
            desc(INT, "Discord member ID."),
            description="Member IDs currently tracked as muted in this guild.",
        ),
        "mod_case_counter": desc(
            INT,
            "Last allocated moderation case number; incremented atomically for each new case.",
        ),
        "afk_users": dict_of(
            desc(
                nullable(STR),
                "AFK reason; null marks a member with no active AFK reason.",
            ),
            description="Mapping from member ID strings to AFK reasons; inactive entries may be retained with a null value.",
        ),
        "leveling_data": dict_of(
            desc(INT, "Accumulated XP for the member."),
            description="Mapping from member ID strings to their current XP totals.",
        ),
        "custom_commands_db": dict_of(
            desc(STR, "Response text returned by the custom command."),
            description="Mapping from custom command names to their response text.",
        ),
        "custom_commands_logs": array_of(
            STR,
            description="Recent custom-command change log entries, newest entries kept at the end.",
        ),
        "moderator_config": obj(
            {
                "moderator_role_ids": array_of(
                    desc(INT, "Discord role ID."),
                    description="Roles whose members are treated as moderators.",
                ),
                "moderator_logs_channel_id": desc(
                    nullable(INT),
                    "Channel ID for moderation logs; null disables this destination.",
                ),
                "mute_role_id": desc(
                    nullable(INT),
                    "Role ID applied to muted members; null means no mute role is configured.",
                ),
            },
            description="Moderator roles and destinations used by moderation features.",
            title="Moderator config",
        ),
        "automod": desc(
            AUTOMOD,
            "Word and website lists, custom lists, and ordered moderation rules for this guild.",
        ),
        "welcome_config": desc(
            WELCOME_CONFIG,
            "Join and departure messages, automatic role assignment, and card appearance.",
        ),
        "events": desc(
            EVENTS,
            "Enablement and webhook settings for each supported guild event.",
        ),
        "global_chat_config": obj(
            {
                "enabled": desc(BOOL, "Whether guild messages are relayed to global chat."),
                "channel_id": desc(
                    nullable(INT),
                    "Local channel ID connected to global chat; null means none is configured.",
                ),
                "webhook_uri": desc(
                    nullable(STR),
                    "Webhook URL used to relay messages; null means no webhook is configured.",
                ),
            },
            description="Guild settings for relaying messages through the global chat network.",
            title="Global chat config",
        ),
        "telephone_config": obj(
            {
                "enabled": desc(
                    BOOL,
                    "Whether telephone connections are enabled for this guild.",
                ),
                "channel_id": desc(
                    nullable(INT),
                    "Channel ID used for telephone messages; null means no channel is configured.",
                ),
                "blocked_servers": array_of(
                    desc(INT, "Discord guild ID."),
                    description="Guilds that may not connect to this guild by telephone.",
                ),
            },
            description="Telephone channel settings and the guilds blocked from connecting.",
            title="Telephone config",
        ),
        "ticket_config": obj(
            {
                "enabled": desc(BOOL, "Whether the ticket panel is active."),
                "channel_id": desc(
                    nullable(INT),
                    "Channel ID where users open tickets; null means no ticket channel is configured.",
                ),
                "bot_message_id": desc(
                    nullable(INT),
                    "Message ID of the bot's ticket panel; null means no panel message is stored.",
                ),
                "bot_channel_id": desc(
                    nullable(INT),
                    "Channel ID used by the bot for ticket conversations; null means none is configured.",
                ),
            },
            description="Ticket panel state and the channels and message used to create tickets.",
            title="Ticket config",
        ),
        "birthday_config": obj(
            {
                "enabled": desc(BOOL, "Whether birthday announcements are enabled."),
                "channel_id": desc(
                    nullable(INT),
                    "Channel ID for birthday announcements; null means no destination is configured.",
                ),
            },
            description="Birthday announcement settings for the guild.",
            title="Birthday config",
        ),
        "leveling_config": obj(
            {
                "enabled": desc(BOOL, "Whether member XP and level progression are enabled."),
                "channel_id": desc(
                    nullable(INT),
                    "Channel ID for level-up announcements; null uses the default destination.",
                ),
                "level_roles": dict_of(
                    desc(
                        INT,
                        "Discord role ID granted at the corresponding level.",
                    ),
                    description="Mapping from level number strings to role IDs.",
                ),
            },
            description="XP announcements and role rewards for member levels.",
            title="Leveling config",
        ),
        "giveaway_config": obj(
            {
                "enabled": desc(
                    BOOL,
                    "Whether giveaway creation and related features are enabled.",
                ),
                "giveaway_channel_id": desc(
                    nullable(INT),
                    "Channel ID used for giveaways; null means no channel is configured.",
                ),
                "giveaway_role_id": desc(
                    nullable(INT),
                    "Role ID required to enter giveaways; null means no role requirement.",
                ),
            },
            description="Guild-wide giveaway settings.",
            title="Giveaway config",
        ),
        "starboard_config": obj(
            {
                "enabled": desc(BOOL, "Whether the starboard is active."),
                "channel_id": desc(
                    nullable(INT),
                    "Channel ID where qualifying messages are posted; null disables the destination.",
                ),
                "threshold": desc(
                    INT,
                    "Number of reactions required before a message is added to the starboard.",
                ),
                "emoji": desc(
                    STR,
                    "Emoji users react with to count toward the starboard threshold.",
                ),
                "self_star": desc(
                    BOOL,
                    "Whether an author may add a qualifying reaction to their own message.",
                ),
                "allow_nsfw": desc(
                    BOOL,
                    "Whether messages from NSFW channels may appear on the starboard.",
                ),
                "max_age_days": desc(
                    nullable(INT),
                    "Maximum message age in days; null removes the age limit.",
                ),
                "ignored_channels": array_of(
                    desc(INT, "Discord channel ID."),
                    description="Channels excluded from starboard collection.",
                ),
                "ignored_roles": array_of(
                    desc(INT, "Discord role ID."),
                    description="Roles whose members' messages are excluded.",
                ),
                "ignored_users": array_of(
                    desc(INT, "Discord user ID."),
                    description="Users whose messages are excluded.",
                ),
            },
            description="Reaction threshold, destination, and exclusions for the guild's starboard.",
            title="Starboard config",
        ),
    },
    title="Guild configuration",
    description="All per-guild settings, one document per Discord guild.",
)

TODO_ITEM = obj(
    {
        "id": OID,
        "title": STR,
        "notes": nullable(STR),
        "due": nullable(DATE),
        "status": enum_of(TodoStatus),
        "priority": enum_of(TodoPriority),
        "created_at": DATE,
        "completed_at": nullable(DATE),
    },
    title="Todo item",
)
HIGHLIGHT = obj({"guild_id": INT, "words": array_of(STR)}, title="Highlight")
SUPERCELL_ACCOUNT = obj(
    {"tag": STR, "verified": BOOL, "linked_at": DATE},
    title="Supercell account",
)
CHESS_ACCOUNT = obj(
    {
        "username": STR,
        "verified": BOOL,
        "code": nullable(STR),
        "linked_at": DATE,
    },
    title="Chess.com account",
)
# total=False in the TypedDict: every key is optional
WEATHER_SETTINGS = obj(
    {"location": ANY_OBJECT, "units": STR, "lang": STR},
    optional=["location", "units", "lang"],
    title="Weather settings",
)

USER_CONFIGURATION = obj(
    {
        "_id": desc(INT, "Discord user ID."),
        "birthday": STR,
        "timezone": STR,
        "todo_items": array_of(TODO_ITEM),
        "highlights": array_of(HIGHLIGHT),
        "highlight_ignored_users": array_of(INT),
        "supercell": obj(
            {
                "clash_royale": nullable(SUPERCELL_ACCOUNT),
                "clash_of_clans": nullable(SUPERCELL_ACCOUNT),
            },
            title="Supercell accounts",
        ),
        "chess_com": nullable(CHESS_ACCOUNT),
        "weather": WEATHER_SETTINGS,
    },
    title="User configuration",
    description="Per-user settings, one document per Discord user.",
)


class SchemaMixin(DatabaseMixin):
    """Applies server-side JSON Schema validators."""

    __slots__ = ()

    async def ensure_schemas(
        self,
        *,
        level: ValidationLevel = "strict",
        action: ValidationAction = "error",
    ) -> None:
        targets = (
            (self.guilds_collection, GUILD),
            (self.users_collection, USER_CONFIGURATION),
            (self.mod_actions_collection, MOD_ACTION),
            (self.user_violations_collection, USER_VIOLATION),
            (self.giveaways_collection, GIVEAWAY),
            (self.starboards_collection, STARBOARD_ENTRY),
            (self.commands_config_collection, COMMAND_CONFIG),
            (self.custom_commands_collection, CUSTOM_COMMAND),
            (self.tags_collection, TAG),
        )
        async with asyncio.TaskGroup() as task_group:
            for collection, schema in targets:
                task_group.create_task(self._apply_validator(collection, schema, level, action))

    @staticmethod
    async def _apply_validator(
        collection: AsyncCollection[Any],
        schema: Schema,
        level: ValidationLevel,
        action: ValidationAction,
    ) -> None:
        validator = {"$jsonSchema": schema}
        db = collection.database
        try:
            await db.create_collection(
                collection.name,
                validator=validator,
                validationLevel=level,
                validationAction=action,
            )
        except CollectionInvalid:
            await db.command(
                {
                    "collMod": collection.name,
                    "validator": validator,
                    "validationLevel": level,
                    "validationAction": action,
                }
            )
