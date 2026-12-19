# extensions/cc/tutorials.py

from __future__ import annotations

import inspect

import discord

CUSTOM_COMMAND_HELP = r"""
# Custom Commands Overview
The custom command system allows you to create dynamic, personalized commands and autoresponders for your server using the **Jinja2** templating language.

## How it works
When a user triggers a custom command, the bot processes your template and sends the resulting text or adds reactions.
You can insert variables (like the user's name), create conditions (`if`/`else`), and manipulate text.

**Basic Syntax:**
- `{{ ... }}` : Prints the result of a variable (e.g., `{{ author.name }}`).
- `{% ... %}` : Executes logic like loops, conditions, or actions (`{% do message.add_reaction('👋') %}`).

*Note: Templates are strictly sandboxed. Infinite loops, heavy math, and external imports are disabled to keep the bot safe and responsive.*
Templates use Jinja globals `author`, `message`, `guild`, `channel`, and `database`.
Limits include 20,000 loop steps, a 1.5-second render deadline, 256 KiB output, 20,000 combined sequence length,
and a 20,000-element `range` cap. `center`, `indent`, `format`, `batch`, and `slice` filters are disabled.
Template syntax errors disable a command immediately. Repeated template runtime failures may auto-disable it after
five failures from at least three users or 25 failures from anyone. Discord/API and storage outages do not count.
Actions run only after a successful template render.
"""


def _make_help_embed(title: str, body: str) -> discord.Embed:
    return discord.Embed(title=title, description=body, color=discord.Color.blurple())


CUSTOM_COMMAND_VARIABLES_PAGES = [
    _make_help_embed(
        "1. Author & Message (`author`, `message`)",
        inspect.cleandoc("""
        Information and actions for the member who triggered the command and their message.

        **`author` (Triggering Member)**
        - `author`: Stringifies to username (`{{ author }}`)
        - `author.id`: Discord user ID (`int`)
        - `author.name`: Username (e.g., `user123`)
        - `author.display_name`: Server nickname or global display name
        - `author.nick`: Server nickname (`None` if not set)
        - `author.mention`: Mentions the member (`<@id>`)
        - `author.avatar_url`: Link to their display avatar
        - `author.roles`: List of `Role` objects (excludes `@everyone`)

        **`author` Actions (use with `{% do ... %}`)**
        - `{% do author.add_role(role_id, reason='...') %}`: Assigns a safe role below the bot
        - `{% do author.remove_role(role_id, reason='...') %}`: Removes a role
        - `{% do author.kick(reason='...') %}`: Kicks the member (if bot has permission)
        - `{% do author.ban(reason='...', delete_message_days=0) %}`: Bans the member (0-7 days)

        **`message` (Triggering Message)**
        - `message.id`: Discord message ID (`int`)
        - `message.content`: Raw message text (`str`)
        - `{% do message.add_reaction('\N{WAVING HAND SIGN}') %}`: Adds an emoji reaction to the message
        """),
    ),
    _make_help_embed(
        "2. Server (`guild`)",
        inspect.cleandoc("""
        Properties for the server where the command was triggered.

        **Identity & Branding**
        - `guild`: Stringifies to server name (`{{ guild }}`)
        - `guild.id`: Server ID (`int`)
        - `guild.name`: Server name (`str`)
        - `guild.description`: Server description (`None` if not set)
        - `guild.vanity_url`: Vanity invite code (`None` if not set)
        - `guild.preferred_locale`: Server language code (e.g., `en-US`)

        **Stats & Boosts**
        - `guild.member_count`: Total member count
        - `guild.premium_tier`: Boost level (`0`-`3`)
        - `guild.premium_subscription_count`: Total server boosts
        - `guild.afk_timeout`: AFK timeout in seconds

        **Media URLs (`None` if not set)**
        - `guild.icon_url` / `guild.icon`: Server icon URL
        - `guild.banner_url`: Server banner URL
        - `guild.splash`: Invite splash image URL
        - `guild.discovery_splash`: Discovery splash image URL
        """),
    ),
    _make_help_embed(
        "3. Channel & Roles (`channel`, `Role`)",
        inspect.cleandoc("""
        Properties for the current channel, its parent category, and member roles.

        **`channel` (Current Channel)**
        - `channel`: Stringifies to channel name (`{{ channel }}`)
        - `channel.id`: Channel ID (`int`)
        - `channel.name`: Channel name (e.g., `general`)
        - `channel.mention`: Clickable channel mention (`<#id>`)
        - `channel.jump_url`: Direct link to the channel
        - `channel.type`: Channel type name (e.g., `text`, `voice`, `news`)
        - `channel.position`: Position in the channel list (`int`)
        - `channel.category`: Parent category as a `Channel` object (`None` if uncategorized)

        **`Role` Objects (via `author.roles`)**
        - `role.id`: Role ID (`int`)
        - `role.name`: Role name (`str`)
        - `role.mention`: Role mention (`<@&id>`)
        - `role.color`: Role color (`#rrggbb`)
        - `role.position`: Hierarchy position (`int`)
        - `role.hoist`: `True` if displayed separately
        - `role.managed`: `True` if managed by an integration/bot
        - `role.mentionable`: `True` if mentionable
        """),
    ),
    _make_help_embed(
        "4. Server Database (`database`)",
        inspect.cleandoc("""
        Persist custom key-value data across command runs in your server.
        Keys can use letters, numbers, `_`, and `-` (up to 64 chars); values are strings up to 2,000 chars.

        **Reading Data**
        - `database.get('key', 'default')`: Returns the stored string, or `'default'` (`None` if omitted)
        - `database.exists('key')`: Returns `True` if the key exists, else `False`

        **Writing & Deleting Data (use with `{% do ... %}`)**
        - `{% do database.set('key', value) %}`: Saves `value` as a string
        - `{% do database.delete('key') %}`: Deletes the key

        **Example: Persistent Counter**
        ```jinja
        {% set count = (database.get('uses', '0') | int) + 1 %}
        {% do database.set('uses', count) %}
        This command has been used {{ count }} times!
        ```
        """),
    ),
    _make_help_embed(
        "5. Logic: Conditionals, Loops & Filters",
        inspect.cleandoc("""
        Combine variables, conditions, loops, and filters to build dynamic responses.

        **Conditionals (`if` / `elif` / `else`)**
        ```jinja
        {% if author.nick %}
          Hey {{ author.nick }}!
        {% elif guild.premium_tier >= 2 %}
          Welcome to {{ guild.name }}, {{ author.display_name }}!
        {% else %}
          Hello, {{ author.name }}!
        {% endif %}
        ```

        **Loops (`for`)**
        ```jinja
        Your roles:
        {% for role in author.roles %}
        - {{ role.name }}
        {% else %}
        You have no roles yet!
        {% endfor %}
        ```

        **Useful Filters & String Methods**
        - `{{ text | lower }}` / `{{ text | upper }}` / `{{ text | title }}`: Change case
        - `{{ text | trim }}`: Strip leading/trailing whitespace
        - `{{ text | length }}`: Count characters in a string or items in a list
        - `{{ value | int }}`: Convert a string to an integer (e.g., for math)
        - `{{ value | default('fallback') }}`: Use fallback if value is undefined/empty
        - `{{ list | join(', ') }}`: Join list items with a separator
        - `{{ message.content.split()[1:] | join(' ') }}`: Everything after the command trigger
        """),
    ),
    _make_help_embed(
        "6. Members, Permissions & Lookups",
        inspect.cleandoc("""
        More on `author` (and on any member returned by `guild.get_member`).

        **More properties**
        - `author.bot`: `True` for bot accounts
        - `author.global_name`: Global display name (`None` if unset)
        - `author.role_ids`: List of role IDs (excludes `@everyone`)
        - `author.permissions`: Dict of every permission, e.g. `author.permissions.manage_messages`
        - `author.boosting_since`: Boost start timestamp (`None` if not boosting)
        - `author.is_timed_out` / `author.timed_out_until`: Timeout state and end timestamp
        - `author.has_permission('manage_messages')`: `True` if the member has that permission

        **More actions (use with `{% do ... %}`)**
        - `{% do author.send_dm('text') %}`: DMs the member who ran the command (the server name is added)
        - `{% do author.set_nick('New nick') %}`: Changes the nickname (empty text resets it)
        - `{% do author.timeout(600, reason='...') %}`: Times out for N seconds (max 28 days)
        - `{% do author.remove_timeout() %}`: Ends a timeout

        **Lookups on `guild` (return `None` if not found; accept IDs and mentions)**
        - `guild.get_member(id)`, `guild.get_channel(id)`, `guild.get_role(id)`
        - `guild.roles`, `guild.channels`, `guild.owner`, `guild.verification_level`
        - `role.created_at`: Role creation timestamp

        *Actions on members other than the author need a permission check in your template, e.g. `author.has_permission('moderate_members')`. Anyone can trigger a command.*
        """),
    ),
    _make_help_embed(
        "7. Messages & Channels",
        inspect.cleandoc("""
        **`message` properties**
        - `message.args`: Words after the trigger (list); `message.rest`: Text after the trigger
        - `message.channel_id`, `message.jump_url`, `message.created_at`, `message.pinned`
        - `message.mentions`: Mentioned members (up to 25); `message.role_mentions`: Mentioned roles
        - `message.attachment_urls`: Links to attachments
        - `message.is_reply`, `message.reply_to_id`

        **`message` actions**
        - `{% do message.delete() %}`: Deletes the triggering message (bot needs Manage Messages)
        - `{% do message.pin() %}`: Pins it

        **`channel` extras**
        - `channel.created_at`, `channel.slowmode_delay`
        - `{% do channel.send('text') %}`: Sends an extra message (max 3 per run, mentions never ping). Also works on channels from `guild.get_channel(id)`.
        """),
    ),
    _make_help_embed(
        "8. Helper Functions & Database Extras",
        inspect.cleandoc("""
        **Helpers**
        - `random_int(10)`: Random number from 0 to 9; `random_int(5, 10)`: from 5 to 9
        - `timestamp()`: Current Unix time (int)
        - `parse_duration('1d2h30m')`: Seconds (units `d`, `h`, `m`, `s`; `0` if invalid)
        - `{{ 5400 | duration }}`: `1h 30m`
        - `{{ message.created_at | discord_time('R') }}`: Discord timestamp (styles `t` `T` `d` `D` `f` `F` `R`)
        - `mention_user(id)`, `mention_role(id)`, `mention_channel(id)`: Mention text (empty if the ID is invalid)

        **Database extras**
        - `database.get_int('key', 0)`: Value as an integer (default if missing or not a number)
        - `database.incr('key', 1)`: Atomic increment, returns the new value (runs immediately)
        - `database.user(author.id)`: Per-user view with `get`, `get_int`, `set`, `delete`, `exists` and `incr` (keys up to 40 characters)
        """),
    ),
]

CUSTOM_COMMAND_EXAMPLES_PAGES = [
    _make_help_embed(
        "1. Examples: Replies, Reactions & Server Info",
        inspect.cleandoc("""
        **Welcome Reply + Reaction**
        ```jinja
        {% do message.add_reaction('\N{WAVING HAND SIGN}') -%}
        Welcome to **{{ guild.name }}**, {{ author.mention }}! You are one of our **{{ guild.member_count }}** members.
        ```

        **Silent Reaction-Only Autoresponder (Untick *Require prefix*)**
        ```jinja
        {% do message.add_reaction('\N{FIRE}') %}
        ```

        **Server Status Card**
        ```jinja
        \N{BAR CHART} **{{ guild.name }}**
        \N{BULLET} Members: **{{ guild.member_count }}** ({{ 1000 - (guild.member_count or 0) }} until 1,000!)
        \N{BULLET} Boosts: **{{ guild.premium_subscription_count or 0 }}** (Tier {{ guild.premium_tier }})
        {% if guild.vanity_url %}\N{BULLET} Invite: https://discord.gg/{{ guild.vanity_url }}{% endif %}
        ```
        """),
    ),
    _make_help_embed(
        "2. Examples: Command Arguments & Text Formatting",
        inspect.cleandoc("""
        Extract words typed after the command trigger using `message.content.split()[1:]`.

        **Echo / Announcement Command (with required argument check)**
        ```jinja
        {% set args = message.content.split()[1:] -%}
        {% if not args -%}
          \N{CROSS MARK} Usage: `say <your message>`
        {% else -%}
          \N{CHEERING MEGAPHONE} **{{ author.display_name }} says:** {{ args | join(' ') }}
        {% endif %}
        ```

        **Shout & Word Counter**
        ```jinja
        {% set text = message.content.split()[1:] | join(' ') -%}
        {% if text -%}
          \N{SPEAKER WITH THREE SOUND WAVES} {{ text | upper }}!!! ({{ text.split() | length }} words, {{ text | length }} chars)
        {% else -%}
          Give me something to shout!
        {% endif %}
        ```
        """),
    ),
    _make_help_embed(
        "3. Examples: Role Checks & Self-Assignable Roles",
        inspect.cleandoc("""
        Use `author.roles | map(attribute='id') | list` to check if a member has a role.

        **Toggle a Self-Assignable Role (replace `123456789012345678` with your Role ID)**
        ```jinja
        {% set role_id = 123456789012345678 -%}
        {% set my_roles = author.roles | map(attribute='id') | list -%}
        {% if role_id in my_roles -%}
          {% do author.remove_role(role_id, reason='Custom command role toggle') -%}
          **[`-`]** Removed the role from {{ author.display_name }}!
        {% else -%}
          {% do author.add_role(role_id, reason='Custom command role toggle') -%}
          **[`+`]** Added the role to {{ author.display_name }}!
        {% endif %}
        ```

        **List a Member's Roles**
        ```jinja
        {% if author.roles -%}
          **{{ author.display_name }}'s roles ({{ author.roles | length }}):**
          {{ author.roles | map(attribute='name') | join(', ') }}
        {% else -%}
          You don't have any special roles yet!
        {% endif %}
        ```
        """),
    ),
    _make_help_embed(
        "4. Examples: Persistent Database (`database`)",
        inspect.cleandoc("""
        Store server-wide counters or per-user stats using `~` to combine strings.

        **Global Cookie Jar Counter**
        ```jinja
        {% set total = (database.get('cookie_jar', '0') | int) + 1 -%}
        {% do database.set('cookie_jar', total) -%}
        \N{COOKIE} {{ author.display_name }} added a cookie! The jar now has **{{ total }}** cookies.
        ```

        **Per-User Check-In Counter**
        ```jinja
        {% set key = 'checkins_' ~ author.id -%}
        {% set count = (database.get(key, '0') | int) + 1 -%}
        {% do database.set(key, count) -%}
        \N{WHITE HEAVY CHECK MARK} **{{ author.display_name }}**, you have checked in **{{ count }}** time{{ '' if count == 1 else 's' }}!
        ```

        **Configurable Server Notice (`!notice` to view, `!notice <text>` to update)**
        ```jinja
        {% set new_notice = message.content.split()[1:] | join(' ') -%}
        {% if new_notice -%}
          {% do database.set('server_notice', new_notice) -%}
          \N{PUSHPIN} Updated the server notice!
        {% else -%}
          \N{PUSHPIN} **Current Notice:** {{ database.get('server_notice', 'No notice set yet.') }}
        {% endif %}
        ```
        """),
    ),
    _make_help_embed(
        "5. Examples: Channel & Context Conditions",
        inspect.cleandoc("""
        Tailor responses based on the channel, category, or keywords in the message.

        **Channel-Specific Command Redirect**
        ```jinja
        {% if channel.name != 'bot-commands' -%}
          Please use this command inside `#bot-commands` instead of {{ channel.mention }}!
        {% else -%}
          \N{WHITE HEAVY CHECK MARK} Running command in {{ channel.mention }}!
        {% endif %}
        ```

        **Keyword Help Autoresponder**
        ```jinja
        {% set msg = message.content | lower -%}
        {% if 'apply' in msg or 'staff' in msg -%}
          \N{MEMO} Looking to apply for staff, {{ author.display_name }}? Check the pinned message in `#applications`!
        {% elif 'support' in msg or 'ticket' in msg -%}
          \N{TICKET} Need help? Open a ticket in `#support` and a moderator will be right with you.
        {% endif %}
        ```
        """),
    ),
    _make_help_embed(
        "6. Examples: Whitespace Control & Sandbox Limits",
        inspect.cleandoc("""
        **Removing Extra Blank Lines (`-%}`)**
        Add a hyphen (`-%}`) to the end of `{% set %}` or `{% do %}` tags so they don't add blank lines to your message:
        ```jinja
        {% set name = author.nick or author.display_name -%}
        {% do message.add_reaction('\N{SPARKLES}') -%}
        Hello, {{ name }}!
        ```

        **Sandbox Limits to Keep in Mind**
        - **Message length**: Responses over 2,000 characters are automatically truncated.
        - **Loop steps**: Loops and macros are capped at 20,000 total steps and a 1.5s timeout.
        - **Sequence & math limits**: Large string repetitions (`'a' * 100000`), power operators (`**`), `%` string formatting, and `import`/`include`/`extends` tags are disabled.
        """),
    ),
    _make_help_embed(
        "7. Examples: Moderation, DMs & Per-User Data",
        inspect.cleandoc("""
        **Timeout command (`mute @user 10m`) with a permission check**
        ```jinja
        {% if not author.has_permission('moderate_members') -%}
          You can't use this.
        {% else -%}
          {% set target = guild.get_member(message.args[0] | default('')) -%}
          {% set seconds = parse_duration(message.args[1] | default('')) -%}
          {% if not target or not seconds -%}
            Usage: `mute <@user> <10m>`
          {% else -%}
            {% do target.timeout(seconds, reason='Muted via custom command') -%}
            Muted {{ target.mention }} for {{ seconds | duration }}.
          {% endif -%}
        {% endif %}
        ```

        **Per-user XP counter**
        ```jinja
        {% set xp = database.user(author).incr('xp', random_int(5, 11)) | int -%}
        {{ author.display_name }} now has **{{ xp }}** XP!
        ```

        **DM + reply**
        ```jinja
        {% do author.send_dm('Rules reminder: be kind. Posted ' ~ (timestamp() | discord_time('R'))) -%}
        Check your DMs, {{ author.mention }}!
        ```
        """),
    ),
]
