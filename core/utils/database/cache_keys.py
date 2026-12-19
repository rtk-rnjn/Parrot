# core/utils/database/cache_keys.py

from enum import StrEnum

__all__ = ("RedisKeys",)


class RedisKeys(StrEnum):
    """Templates for keys used by the Redis cache."""

    REGISTERED_GUILDS = "registered_guilds"
    REGISTERED_USERS = "registered_users"

    GUILD_COMMAND_PREFIX = "guild:{guild_id}:command_prefix"
    GUILD_SUGGESTION_CHANNEL_ID = "guild:{guild_id}:suggestion_channel_id"
    GUILD_MUTED_MEMBERS = "guild:{guild_id}:muted_members"

    GUILD_HUB_CHANNEL_ID = "guild:{guild_id}:hub_channel_id"
    GUILD_HUB_CHANNEL_OWNER = "guild:{guild_id}:hub_channel:{channel_id}:owner"

    GUILD_GLOBAL_CHAT_CONFIG_ENABLED = "guild:{guild_id}:global_chat_config:enabled"
    GUILD_GLOBAL_CHAT_CONFIG_CHANNEL_ID = "guild:{guild_id}:global_chat_config:channel_id"
    GUILD_GLOBAL_CHAT_CONFIG_WEBHOOK_URI = "guild:{guild_id}:global_chat_config:webhook_uri"

    GUILD_MODERATOR_CONFIG_MODERATOR_ROLE_IDS = "guild:{guild_id}:moderator_config:moderator_role_ids"
    GUILD_MODERATOR_CONFIG_MODERATOR_LOGS_CHANNEL_ID = "guild:{guild_id}:moderator_config:moderator_logs_channel_id"
    GUILD_MODERATOR_CONFIG_MUTE_ROLE_ID = "guild:{guild_id}:moderator_config:mute_role_id"

    GUILD_AUTOMOD_RULES = "guild:{guild_id}:automod_rules"
    GUILD_AUTOMOD_RULE_TRIGGER = "guild:{guild_id}:automod_rule:{rule_name}:trigger"
    GUILD_AUTOMOD_RULE_CONDITIONS = "guild:{guild_id}:automod_rule:{rule_name}:conditions"
    GUILD_AUTOMOD_RULE_EFFECTS = "guild:{guild_id}:automod_rule:{rule_name}:effects"
    GUILD_AUTOMOD_RULE_ENABLED = "guild:{guild_id}:automod_rule:{rule_name}:enabled"
    GUILD_AUTOMOD_RULE_PRIORITY = "guild:{guild_id}:automod_rule:{rule_name}:priority"

    GUILD_CUSTOM_COMMANDS = "guild:{guild_id}:custom_commands"
    GUILD_CUSTOM_COMMAND_NAMES = "guild:{guild_id}:custom_command_names"
    GUILD_CUSTOM_COMMAND_RESPONSE = "guild:{guild_id}:custom_command:{command_name}:response"
    GUILD_CUSTOM_COMMAND_IGNORED_ROLES = "guild:{guild_id}:custom_command:{command_name}:ignored_roles"
    GUILD_CUSTOM_COMMAND_IGNORED_CHANNELS = "guild:{guild_id}:custom_command:{command_name}:ignored_channels"
    GUILD_CUSTOM_COMMAND_ENABLED = "guild:{guild_id}:custom_command:{command_name}:enabled"
    GUILD_CUSTOM_COMMAND_REQUIRE_PREFIX = "guild:{guild_id}:custom_command:{command_name}:require_prefix"
    GUILD_CUSTOM_COMMAND_CREATED_AT = "guild:{guild_id}:custom_command:{command_name}:created_at"
    GUILD_CUSTOM_COMMAND_UPDATED_AT = "guild:{guild_id}:custom_command:{command_name}:updated_at"
    GUILD_CUSTOM_COMMAND_FORCED_DISABLED = "guild:{guild_id}:custom_command:{command_name}:forced_disabled"
    GUILD_CUSTOM_COMMAND_SUCCESSFUL_USES = "guild:{guild_id}:custom_command:{command_name}:successful_uses"
    GUILD_CUSTOM_COMMAND_ERROR_USES = "guild:{guild_id}:custom_command:{command_name}:error_uses"
    GUILD_CUSTOM_COMMAND_ERROR_STREAK = "guild:{guild_id}:custom_command:{command_name}:error_streak"
    GUILD_CUSTOM_COMMAND_ERROR_STREAK_USERS = "guild:{guild_id}:custom_command:{command_name}:error_streak_users"
    GUILD_CUSTOM_COMMAND_DB = "guild:{guild_id}:custom_command_db"

    GUILD_TAG_NAMES = "guild:{guild_id}:tag_names"
    GUILD_TAG_CONTENT = "guild:{guild_id}:tag:{tag_name}:content"
    GUILD_TAG_NSFW = "guild:{guild_id}:tag:{tag_name}:nsfw"
    GUILD_TAG_CREATOR_ID = "guild:{guild_id}:tag:{tag_name}:creator_id"
    GUILD_TAG_CREATED_AT = "guild:{guild_id}:tag:{tag_name}:created_at"
    GUILD_TAG_ALIASES = "guild:{guild_id}:tag:{tag_name}:aliases"
    GUILD_TAG_USED_COUNT = "guild:{guild_id}:tag:{tag_name}:used_count"
    GUILD_TAG_ALIAS_MAP = "guild:{guild_id}:tag_alias_map"

    GUILD_AFK_USERS = "guild:{guild_id}:afk_users"
    GUILD_AFK_USER_REASON = "guild:{guild_id}:afk_user:{user_id}:reason"

    GUILD_LEVELING_CONFIG_ENABLED = "guild:{guild_id}:leveling_config:enabled"
    GUILD_LEVELING_CONFIG_CHANNEL_ID = "guild:{guild_id}:leveling_config:channel_id"
    GUILD_LEVELING_CONFIG_LEVEL_ROLES = "guild:{guild_id}:leveling_config:level_roles"

    GUILD_LEVELING_DATA = "guild:{guild_id}:leveling_data"

    GUILD_GIVEAWAY_CONFIG_ENABLED = "guild:{guild_id}:giveaway_config:enabled"
    GUILD_GIVEAWAY_CONFIG_CHANNEL_ID = "guild:{guild_id}:giveaway_config:giveaway_channel_id"
    GUILD_GIVEAWAY_CONFIG_ROLE_ID = "guild:{guild_id}:giveaway_config:giveaway_role_id"

    GUILD_WELCOME_CONFIG_ENABLED = "guild:{guild_id}:welcome_config:enabled"
    GUILD_WELCOME_CONFIG_ON_MEMBER_JOIN_MESSAGE = "guild:{guild_id}:welcome_config:on_member_join_message"
    GUILD_WELCOME_CONFIG_ON_MEMBER_JOIN_CHANNEL_ID = "guild:{guild_id}:welcome_config:on_member_join_channel_id"
    GUILD_WELCOME_CONFIG_ON_MEMBER_LEAVE_MESSAGE = "guild:{guild_id}:welcome_config:on_member_leave_message"
    GUILD_WELCOME_CONFIG_ON_MEMBER_LEAVE_CHANNEL_ID = "guild:{guild_id}:welcome_config:on_member_leave_channel_id"
    GUILD_WELCOME_CONFIG_ON_MEMBER_JOIN_ROLE_ID = "guild:{guild_id}:welcome_config:on_member_join_role_id"
    GUILD_WELCOME_CONFIG_ON_MEMBER_JOIN_STYLE = "guild:{guild_id}:welcome_config:on_member_join_style"
    GUILD_WELCOME_CONFIG_ON_MEMBER_LEAVE_STYLE = "guild:{guild_id}:welcome_config:on_member_leave_style"
    GUILD_WELCOME_CONFIG_ACCENT_COLOR = "guild:{guild_id}:welcome_config:accent_color"
    GUILD_WELCOME_CONFIG_BANNER_URL = "guild:{guild_id}:welcome_config:banner_url"

    GUILD_STARBOARD_CONFIG_ENABLED = "guild:{guild_id}:starboard_config:enabled"
    GUILD_STARBOARD_CONFIG_CHANNEL_ID = "guild:{guild_id}:starboard_config:channel_id"
    GUILD_STARBOARD_CONFIG_THRESHOLD = "guild:{guild_id}:starboard_config:threshold"
    GUILD_STARBOARD_CONFIG_EMOJI = "guild:{guild_id}:starboard_config:emoji"
    GUILD_STARBOARD_CONFIG_SELF_STAR = "guild:{guild_id}:starboard_config:self_star"
    GUILD_STARBOARD_CONFIG_ALLOW_NSFW = "guild:{guild_id}:starboard_config:allow_nsfw"
    GUILD_STARBOARD_CONFIG_DELETE_ORIGINAL = "guild:{guild_id}:starboard_config:delete_original"
    GUILD_STARBOARD_CONFIG_DELETE_BELOW_THRESHOLD = "guild:{guild_id}:starboard_config:delete_below_threshold"
    GUILD_STARBOARD_CONFIG_MAX_AGE_DAYS = "guild:{guild_id}:starboard_config:max_age_days"
    GUILD_STARBOARD_CONFIG_IGNORED_CHANNELS = "guild:{guild_id}:starboard_config:ignored_channels"
    GUILD_STARBOARD_CONFIG_IGNORED_ROLES = "guild:{guild_id}:starboard_config:ignored_roles"
    GUILD_STARBOARD_CONFIG_IGNORED_USERS = "guild:{guild_id}:starboard_config:ignored_users"

    GUILD_STARBOARD_ENTRY = "guild:{guild_id}:starboard_entry:{message_id}"

    GUILD_BIRTHDAY_CONFIG_ENABLED = "guild:{guild_id}:birthday_config:enabled"
    GUILD_BIRTHDAY_CONFIG_CHANNEL_ID = "guild:{guild_id}:birthday_config:channel_id"

    GUILD_TELEPHONE_CONFIG_ENABLED = "guild:{guild_id}:telephone_config:enabled"
    GUILD_TELEPHONE_CONFIG_BLOCKED_SERVERS = "guild:{guild_id}:telephone_config:blocked_servers"
    GUILD_TELEPHONE_LINE_BUSY = "guild:{guild_id}:telephone_line_busy"
    GUILD_TELEPHONE_CONFIG_CHANNEL_ID = "guild:{guild_id}:telephone_channel_id"

    GUILD_TICKET_CONFIG_ENABLED = "guild:{guild_id}:ticket_config:enabled"
    GUILD_TICKET_CONFIG_CHANNEL_ID = "guild:{guild_id}:ticket_config:channel_id"
    GUILD_TICKET_CONFIG_BOT_MESSAGE_ID = "guild:{guild_id}:ticket_config:bot_message_id"
    GUILD_TICKET_CONFIG_BOT_CHANNEL_ID = "guild:{guild_id}:ticket_config:bot_channel_id"

    GUILD_EVENT_ENABLED = "guild:{guild_id}:event:{event_name}:enabled"
    GUILD_EVENT_WEBHOOK_URI = "guild:{guild_id}:event:{event_name}:webhook_uri"

    USER_TIMEZONE = "user:{user_id}:timezone"

    SCAM_LINKS_CACHE = "scam_links_cache"
    SCAM_LINK_WARNED = "scam_link_warned:{channel_id}"

    USER_HIGHLIGHT_IGNORED_USERS = "user:{user_id}:highlight_ignored_users"
    USER_HIGHLIGHT_WORDS = "user:{user_id}:{guild_id}:highlight_words"

    USER_TODO_ITEM_IDS = "user:{user_id}:todo_item_ids"
    USER_TODO_ITEM = "user:{user_id}:todo_item:{todo_id}"

    COMMAND_CONFIG_ENABLED = "command_config:{guild_id}:{command_path}:enabled"
    COMMAND_CONFIG_IGNORED_ROLES = "command_config:{guild_id}:{command_path}:ignored_roles"
    COMMAND_CONFIG_ALLOWED_ROLES = "command_config:{guild_id}:{command_path}:allowed_roles"
    COMMAND_CONFIG_IGNORED_CHANNELS = "command_config:{guild_id}:{command_path}:ignored_channels"
    COMMAND_CONFIG_ALLOWED_CHANNELS = "command_config:{guild_id}:{command_path}:allowed_channels"
