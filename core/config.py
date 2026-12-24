# core/config.py

import os

from dotenv import load_dotenv

from core.utils import is_limited_memory

load_dotenv(verbose=True)

DISCORD_BOT_TOKEN = os.environ["DISCORD_BOT_TOKEN"]

LIMITED_MEMORY = is_limited_memory()
SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID")
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")
SHARD_ID = int(os.getenv("SHARD_ID") or 0)

PASTEBIN_API_KEY = os.getenv("PASTEBIN_API_KEY")

RESTRICTED_MODE = os.getenv("RESTRICTED_MODE", "False").lower() in (
    "true",
    "1",
    "yes",
)
LAVALINK_PASSWORD = os.getenv("LAVALINK_SERVER_PASSWORD", "youshallnotpass")
OWNER_ID = os.getenv("OWNER_ID")
ENABLE_DATABASE_LISTENERS = os.getenv("ENABLE_DATABASE_LISTENERS", "False").lower() in (
    "true",
    "1",
    "yes",
)

os.environ["JISHAKU_HIDE"] = "True"
os.environ["JISHAKU_NO_UNDERSCORE"] = "True"
os.environ["JISHAKU_NO_DM_TRACEBACK"] = "True"
os.environ["JISHAKU_FORCE_PAGINATOR"] = "True"

LOADABLE_COGS = {
    "extensions.automod",
    "extensions.cc",
    "extensions.chess",
    "extensions.config",
    "extensions.events",
    "extensions.fun.easter",
    "extensions.fun.fun",
    "extensions.fun.hanukkah",
    "extensions.fun.love",
    "extensions.fun.meme",
    "extensions.fun.minecraft",
    "extensions.fun.pokemon",
    "extensions.fun.pride",
    "extensions.fun.snakes",
    "extensions.games",
    "extensions.giveaway",
    "extensions.global_chat",
    "extensions.highlight",
    "extensions.hub",
    "extensions.image",
    "extensions.ipc",
    "extensions.leveling",
    "extensions.meta",
    "extensions.misc",
    "extensions.misc.math",
    "extensions.misc.wiki",
    "extensions.mod",
    "extensions.music",
    "extensions.nasa",
    "extensions.nsfw",
    "extensions.owner",
    "extensions.reminder",
    "extensions.rtfm",
    "extensions.rtfm.linter",
    "extensions.rtfm.w3schools",
    "extensions.starboard",
    "extensions.stats",
    "extensions.suggestion",
    "extensions.supercell",
    "extensions.tags",
    "extensions.telephone",
    "extensions.ticket",
    "extensions.todo",
    "extensions.welcomer",
}

if LIMITED_MEMORY:
    _cogs_to_remove = {
        "extensions.music",
    }

    LOADABLE_COGS = LOADABLE_COGS - _cogs_to_remove
