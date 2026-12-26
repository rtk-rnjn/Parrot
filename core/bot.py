# core/bot.py

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import logging
import os
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Self, override

import cachetools
import discord
from discord.ext import commands
from dotenv import load_dotenv
from pomice.exceptions import NodeConnectionFailure
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError
from watchfiles.main import awatch

__lazy_modules__ = {"aiohttp", "pomice"}

import aiohttp
import pomice

from version_manager import version_manager

from .config import (
    DISCORD_BOT_TOKEN,
    ENABLE_DATABASE_LISTENERS,
    LAVALINK_PASSWORD,
    LIMITED_MEMORY,
    LOADABLE_COGS,
    OWNER_ID,
    PASTEBIN_API_KEY,
    RESTRICTED_MODE,
    SHARD_ID,
    SPOTIFY_CLIENT_ID,
    SPOTIFY_CLIENT_SECRET,
)
from .help import Help
from .session import create_session
from .utils import AsyncTimerDispatcher, ConfirmationLayout, DatabaseManager, DisambiguatorView, ImageStore, PastebinClient

if TYPE_CHECKING:
    from extensions.reminder import Reminder

    from .session import HTTPStats

_ = load_dotenv(verbose=True)

_log = logging.getLogger(__name__)

SHUTDOWN_STEP_TIMEOUT = 10
SPAM_HIGH_THRESHOLD = 5
SPAM_MEDIUM_THRESHOLD = 3
SPAM_COUNTER_MAXSIZE = 10_000
SPAM_COUNTER_TTL_SECONDS = 60
MAX_AUTOCOMPLETE_RESULTS = 25

EXTENSIONS_DIRECTORY = Path(__file__).resolve().parents[1] / "extensions"


class SpamSeverity(Enum):
    NONE = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3


class Bot(commands.Bot):
    DEFAULT_PREFIX = os.getenv("DEFAULT_PREFIX", "?")
    VERSION = version_manager.get_full_version()

    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        intents.presences = True

        if LIMITED_MEMORY:
            intents.presences = False

        help_command = Help[Self]()

        super().__init__(
            command_prefix=Bot.get_prefix,
            intents=intents,
            chunk_guilds_at_startup=False,
            case_insensitive=True,
            activity=discord.Activity(type=discord.ActivityType.playing, name="Imagine having bugs!"),
            status=discord.Status.do_not_disturb,
            allowed_mentions=discord.AllowedMentions(everyone=False, replied_user=False, roles=False),
            member_cache_flags=discord.MemberCacheFlags.from_intents(intents),
            strip_after_prefix=True,
            shard_id=SHARD_ID,
            max_messages=2**9 if LIMITED_MEMORY else 2**11,
            owner_ids={int(OWNER_ID)} if OWNER_ID else None,
            enable_debug_events=not LIMITED_MEMORY,
            help_command=help_command,
        )
        self._BotBase__cogs = commands.core._CaseInsensitiveDict()  # noqa: SLF001

        self.database = DatabaseManager(self)
        self.event_scheduler = AsyncTimerDispatcher(self)
        self.image_store = ImageStore(self)

        self._started_at: datetime | None = None

        self.before_invoke(self.__before_invoke)
        self.check_once(self.__check_once)

        self._http_session: aiohttp.ClientSession | None = None

        self.lavalink_node_pool = pomice.NodePool()
        self.default_lavalink_node: pomice.Node | None = None

        self.message_cache: cachetools.LRUCache[int, discord.Message] = cachetools.LRUCache(maxsize=2**11 if LIMITED_MEMORY else 2**13)
        self._cog_autoreload_task: asyncio.Task[None] | None = None
        self._background_tasks: set[asyncio.Task[list[discord.Member] | None]] = set()
        self._chunking: set[int] = set()

        self.socket_stats = Counter[str]()

        self.spam_control = commands.CooldownMapping.from_cooldown(3, 6, commands.BucketType.user)
        self.spam_counter: cachetools.TTLCache[int, int] = cachetools.TTLCache(
            maxsize=SPAM_COUNTER_MAXSIZE,
            ttl=SPAM_COUNTER_TTL_SECONDS,
        )
        self.temporary_ban_list: dict[int, float] = {}  # user_id -> timestamp of when the ban expires

        self.__mongodb_watcher = None
        self._database_listener_tasks: list[asyncio.Task[None]] = []
        self.http_stats: HTTPStats | None = None

        self._pastebin_client: PastebinClient | None = None

    @override
    async def setup_hook(self) -> None:
        self._http_session, self.http_stats = create_session()

        _log.debug("Initializing database connections (Redis & MongoDB)\N{HORIZONTAL ELLIPSIS}")
        await self.database.invalidate_redis()
        await self.database.ping_mongo_server()
        await self.database.ping_redis_server()

        await self.database.ensure_indexes()
        await self.database.ensure_schemas()

        await self.event_scheduler.ensure_indexes()
        await self.event_scheduler.ensure_schema()

        count = 0
        for extention in LOADABLE_COGS:
            await self.load_extension(extention)
            count += 1

        _log.info("Loaded %d extensions.", count)

        await self.event_scheduler.start()

        if not LIMITED_MEMORY:
            self._cog_autoreload_task = self.loop.create_task(
                self._autoreload_cogs(),
                name=f"{self.__class__.__name__}: _autoreload_cogs",
            )

            self._start_database_listeners()
            task = self.loop.create_task(
                self.connect_lavalink_node(),
                name=f"{self.__class__.__name__}: connect_lavalink_node",
            )
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

    async def connect_lavalink_node(self) -> None:
        """Attempt to connect to a Lavalink node."""
        try:
            await self.__create_lavalink_node()
            return
        except NodeConnectionFailure:
            _log.warning("Failed to connect to Lavalink node.")

    @staticmethod
    def _cog_extension_paths() -> dict[Path, str]:
        paths: dict[Path, str] = {}
        for extension in LOADABLE_COGS:
            spec = importlib.util.find_spec(extension)
            if spec is None:
                _log.warning("Could not find loaded cog extension: %s", extension)
                continue

            if spec.submodule_search_locations:
                path = Path(next(iter(spec.submodule_search_locations)))
            elif spec.origin:
                path = Path(spec.origin)
            else:
                _log.warning(
                    "Could not resolve source path for loaded cog extension: %s",
                    extension,
                )
                continue

            paths[path.resolve()] = extension

        return paths

    async def _autoreload_cogs(self) -> None:
        extension_paths = self._cog_extension_paths()

        async for changes in awatch(EXTENSIONS_DIRECTORY, debounce=3200, yield_on_timeout=True):
            if not changes:
                continue

            extensions: set[str] = set()
            for _, changed_path in changes:
                path = await asyncio.to_thread(Path(changed_path).resolve)
                if path.suffix != ".py":
                    continue

                matches = [
                    (root, extension) for root, extension in extension_paths.items() if path == root or (root.is_dir() and root in path.parents)
                ]
                if matches:
                    extensions.add(max(matches, key=lambda match: len(match[0].parts))[1])

            for extension in extensions:
                try:
                    await self.reload_extension(extension)
                except commands.ExtensionError:
                    _log.exception("Could not autoreload cog extension: %s", extension)
                else:
                    _log.info("Autoreloaded cog extension: %s", extension)

    async def on_ready(self) -> None:
        if TYPE_CHECKING:
            assert self.user is not None

        _log.info("Logged in as %s (ID: %s)", self.user, self.user.id)
        if self._started_at is not None:
            return

        self._started_at = discord.utils.utcnow()

    async def __create_lavalink_node(self) -> None:
        identifier = "MAIN"

        node = await self.lavalink_node_pool.create_node(
            bot=self,
            host="localhost",
            port=2333,
            password=LAVALINK_PASSWORD,
            identifier=identifier,
            loop=self.loop,
            spotify_client_id=SPOTIFY_CLIENT_ID,
            spotify_client_secret=SPOTIFY_CLIENT_SECRET,
            session=self.http_session,
        )

        self.default_lavalink_node = node
        _log.info("Connected to Lavalink node with identifier %s", identifier)

    @override
    async def get_prefix(self, message: discord.Message, /) -> list[str]:
        if message.guild is not None:
            prefix = await self.database.get_command_prefix(guild_id=message.guild.id)
        else:
            prefix = self.DEFAULT_PREFIX

        prefix = prefix or self.DEFAULT_PREFIX

        return commands.when_mentioned_or(prefix)(self, message)

    @override
    async def start(self, token: str = DISCORD_BOT_TOKEN, *, reconnect: bool = True) -> None:
        await super().start(token, reconnect=reconnect)

    async def on_message(self, message: discord.Message, /) -> None:
        if message.guild is None or message.author.bot or self.user is None:
            return

        if re.fullmatch(rf"<@!?{self.user.id}>", message.content):
            if message.channel.permissions_for(message.guild.me).send_messages:
                prefix = await self.database.get_command_prefix(guild_id=message.guild.id) or self.DEFAULT_PREFIX
                await message.channel.send(f"Prefix: `{prefix}`", reference=message)

            return

        await self.process_commands(message)

    async def check_message_spam(self, ctx: commands.Context[Self], /) -> bool:
        message = ctx.message

        if ctx.author.id in self.temporary_ban_list:
            return True

        spam_severity = self._check_for_spam(message)
        match spam_severity:
            case SpamSeverity.HIGH:
                task = self.loop.create_task(
                    self._temporarily_ban_user(ctx.author, duration=60),
                    name=f"Temporary Ban: {ctx.author} ({ctx.author.id})",
                )
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
                return True

            case SpamSeverity.MEDIUM:
                if (
                    message.guild is not None
                    # and isinstance(message.guild.me, discord.Member)
                    and not message.channel.permissions_for(message.guild.me).add_reactions
                ):
                    return True

                with contextlib.suppress(discord.HTTPException):
                    await ctx.message.add_reaction("\N{WARNING SIGN}")

                return True

            case SpamSeverity.LOW:
                return True

            case SpamSeverity.NONE:
                return False

    @override
    async def can_run(self, ctx: commands.Context[Self], /, *, call_once: bool = False) -> bool:
        if call_once and await self.is_command_disabled(ctx):
            raise commands.DisabledCommand()

        return await super().can_run(ctx, call_once=call_once)

    def _check_for_spam(self, message: discord.Message) -> SpamSeverity:
        bucket = self.spam_control.get_bucket(message)
        retry_after = bucket.update_rate_limit(message.created_at.timestamp()) if bucket else None
        if retry_after is not None:
            user_id = message.author.id
            strike_count = self.spam_counter.get(user_id, 0) + 1
            self.spam_counter[user_id] = strike_count
            if strike_count >= SPAM_HIGH_THRESHOLD:
                return SpamSeverity.HIGH

            if strike_count >= SPAM_MEDIUM_THRESHOLD:
                return SpamSeverity.MEDIUM

            return SpamSeverity.LOW

        return SpamSeverity.NONE

    async def _temporarily_ban_user(self, user: discord.User | discord.Member, /, *, duration: float) -> None:
        if user.id in self.temporary_ban_list:
            return

        self.temporary_ban_list[user.id] = discord.utils.utcnow().timestamp() + duration
        user_id = await asyncio.sleep(duration, result=user.id)
        self.temporary_ban_list.pop(user_id, None)

    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if after.guild is None or after.author.bot:
            return

        with contextlib.suppress(KeyError):
            self.message_cache[after.id] = after

        if before.content != after.content and await self.is_owner(after.author):
            await self.process_commands(after)

    async def __before_invoke(self, ctx: commands.Context[Self]) -> None:
        if ctx.guild is not None and not ctx.guild.chunked:
            await ctx.bot.wait_until_ready()
            guild_id = ctx.guild.id

            if guild_id not in self._chunking:
                self._chunking.add(guild_id)
                task = self.loop.create_task(ctx.guild.chunk())
                self._background_tasks.add(task)

                task.add_done_callback(self._background_tasks.discard)
                task.add_done_callback(lambda _: self._chunking.discard(guild_id))

            await self.database.register_guild(ctx.guild.id)
            await self.database.register_user(ctx.author.id)

    async def get_or_fetch_member(self, guild: discord.Guild, /, member_id: int) -> discord.Member | None:
        member = guild.get_member(member_id)
        if member is not None:
            return member

        try:
            return await guild.fetch_member(member_id)
        except discord.NotFound:
            return None

    async def get_or_fetch_user(self, user_id: int, /) -> discord.User | None:
        """Return a cached user or fetch and cache it if unavailable."""
        user = self.get_user(user_id)
        if user is not None:
            return user

        try:
            return await self.fetch_user(user_id)
        except discord.NotFound:
            return None

    async def confirm(
        self,
        ctx: commands.Context[Self],
        prompt: str = "Are you sure?",
        *,
        timeout: float = 30,
    ) -> bool:
        """Ask the command author to confirm an action in the current channel.

        The prompt shows its outcome in place, including when it times out, and a timeout counts as "no".
        """
        view = ConfirmationLayout(ctx.author, prompt, timeout=timeout)
        view.message = await ctx.reply(view=view)
        await view.wait()
        return view.value is True

    @property
    def started_at(self) -> datetime:
        """Return the datetime when the bot was started."""
        if self._started_at is None:
            self._started_at = discord.utils.utcnow()

        return self._started_at

    @property
    def reminder(self) -> Reminder:
        """Return the Reminder cog instance."""
        return self.get_cog("Reminder")  # type: ignore[return-value]

    @property
    def http_session(self) -> aiohttp.ClientSession:
        """Return the aiohttp ClientSession used by the bot."""
        if self._http_session is None or self._http_session.closed:
            self._http_session, self.http_stats = create_session()

        return self._http_session

    @property
    def pastebin_client(self) -> PastebinClient | None:
        """Return the PastebinClient instance used by the bot."""
        if self._pastebin_client is None and PASTEBIN_API_KEY is not None:
            self._pastebin_client = PastebinClient(dev_key=PASTEBIN_API_KEY, session=self.http_session)

        return self._pastebin_client

    async def disambiguate[T](
        self,
        context: commands.Context[Self],
        /,
        *,
        matches: list[T],
        entry: Callable[[T], str | discord.SelectOption] = str,
        ephemeral: bool = False,
        embed: discord.Embed | None = None,
    ) -> T:
        """Disambiguate between multiple matches and return the selected one."""
        if len(matches) == 0:
            message = "No results found."
            raise ValueError(message)

        if len(matches) == 1:
            return matches[0]

        if len(matches) > MAX_AUTOCOMPLETE_RESULTS:
            message = "Too many results found. Please refine your search."
            raise ValueError(message)

        view = DisambiguatorView(context, matches, entry)
        embed = embed or (
            discord.Embed(description="Found multiple choices. Please choose the correct one.").set_author(
                name=context.author.display_name,
                icon_url=context.author.display_avatar.url,
            )
        )

        view.message = await context.reply(embed=embed, view=view, ephemeral=ephemeral)
        await view.wait()
        return view.selected

    async def close(self) -> None:
        """Shut everything down once; every step is best-effort so one failure cannot abort the rest."""
        if self.is_closed():
            return

        if self._cog_autoreload_task is not None:
            self._cog_autoreload_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._cog_autoreload_task

        # Cogs unload here (and flush pending state) before any cache is cleared.
        await super().close()

        await self._shutdown_step("database listeners", self._stop_database_listeners())
        if self._http_session is not None:
            await self._shutdown_step("HTTP session", self._http_session.close())
        await self._shutdown_step("Redis cache flush", self.database.invalidate_redis())
        await self._shutdown_step("database connections", self.database.close())
        await self._shutdown_step("Lavalink", self.lavalink_node_pool.disconnect())

    @staticmethod
    async def _shutdown_step(name: str, step: Awaitable[object]) -> None:
        try:
            await asyncio.wait_for(step, timeout=SHUTDOWN_STEP_TIMEOUT)
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            _log.warning(
                "Timed out after %ss while shutting down %s",
                SHUTDOWN_STEP_TIMEOUT,
                name,
            )
        except Exception:  # noqa: BLE001
            _log.warning("Error while shutting down %s", name, exc_info=True)

    async def __check_once(self, ctx: commands.Context[Self]) -> bool:
        if RESTRICTED_MODE:
            return await self.is_owner(ctx.author)

        return True

    @override
    async def invoke(self, ctx: commands.Context[Self], /) -> None:
        if ctx.command is not None and await self.check_message_spam(ctx):
            return

        await super().invoke(ctx)

    async def get_or_fetch_message(self, channel: discord.abc.Messageable, message_id: int) -> discord.Message:
        """Return a cached message or fetch and cache it if unavailable."""
        for message in self.cached_messages:
            if message.id == message_id:
                return message

        try:
            return self.message_cache[message_id]
        except KeyError:
            message = await channel.fetch_message(message_id)
            self.message_cache[message_id] = message
            return message

    async def get_or_fetch[**P, T](
        self,
        sync_function: Callable[P, T | None],
        async_function: Callable[P, Awaitable[T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T | None:
        result = sync_function(*args, **kwargs)
        if result is not None:
            return result

        try:
            return await async_function(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            _log.exception("Error fetching data: %s", e)
            return None

    # fuck off guyz;

    async def __start_mongodb_listener(self) -> None:
        collection = self.database.guilds_collection

        # Change streams require MongoDB to run as a replica set or sharded cluster.
        # They do not work against a standalone MongoDB server.
        #
        # MongoDB drivers discover replica-set members from the replica-set
        # configuration. The hostnames in `members[n].host` must therefore be
        # reachable and resolvable from the client.
        #
        # When MongoDB runs inside Docker while the bot runs on the host, this can
        # cause a common connectivity problem: MongoDB may advertise its Docker
        # hostname (for example, `mongodb:27017`), which is not resolvable from
        # the host.
        #
        # For a local Docker setup, the advertised replica-set address can be
        # changed from inside the container:
        #
        #   docker exec -it mongodb mongosh
        #   cfg = rs.conf()
        #   cfg.members[0].host = "localhost:27017"
        #   rs.reconfig(cfg, { force: true })
        #
        # Or just: docker exec mongodb mongosh --quiet --eval 'c = rs.conf(); c.members[0].host = "localhost:27017"; rs.reconfig(c)'
        #
        # In production, prefer configuring a hostname that is reachable from
        # every MongoDB client rather than using `localhost`.

        hello = await self.database.mongo_client.admin.command("hello")
        if "setName" not in hello:
            _log.warning(
                "MongoDB is not running as a replica set or sharded cluster; change streams will not work. "
                "Guild change events will not be dispatched."
            )
            return

        try:
            self.__mongodb_watcher = await collection.watch()
            async for change in self.__mongodb_watcher:
                self.dispatch("mongodb_change", change)
        except PyMongoError as error:
            if self.is_closed():
                _log.debug("MongoDB change stream closed during shutdown: %s", error)
            else:
                _log.warning(
                    "MongoDB change stream stopped; guild change events will not be dispatched: %s",
                    error,
                )

    async def __start_redis_listener(self) -> None:
        pub_sub_client = self.database.pub_sub_client

        # Subscribe to all Pub/Sub channels. This is useful when keyspace
        # notifications are enabled and you want to observe Redis key events.
        #
        # For a local Docker Redis instance, keyspace notifications can be enabled
        # with:
        #
        #   docker exec redis redis-cli CONFIG SET notify-keyspace-events KEA
        #
        # `K` enables keyspace notifications, `E` enables keyevent notifications,
        # and `A` enables all supported event classes.

        try:
            await pub_sub_client.psubscribe("__keyevent@0__:*")

            async for message in pub_sub_client.listen():
                if message is None or message["type"] != "pmessage":
                    continue

                channel = message["channel"]
                data = message["data"]

                if isinstance(channel, bytes):
                    channel = channel.decode("utf-8")

                if isinstance(data, bytes):
                    data = data.decode("utf-8")

                self.dispatch("redis_message", channel, data)
        except RedisError as error:
            if self.is_closed():
                _log.debug("Redis listener closed during shutdown: %s", error)
                raise

            _log.warning(
                "Redis listener stopped; key events will not be dispatched: %s",
                error,
            )

    def _start_database_listeners(self) -> None:
        if not ENABLE_DATABASE_LISTENERS:
            _log.info("Database listeners are disabled.")
            return

        self._database_listener_tasks = [
            self.loop.create_task(
                self.__start_mongodb_listener(),
                name=f"{self.__class__.__name__}: __start_mongodb_listener",
            ),
            self.loop.create_task(
                self.__start_redis_listener(),
                name=f"{self.__class__.__name__}: __start_redis_listener",
            ),
        ]

    async def _stop_database_listeners(self) -> None:
        # Cancel the consumers first so closing the stream underneath them cannot surface as a task error.
        for task in self._database_listener_tasks:
            task.cancel()

        for task in self._database_listener_tasks:
            with contextlib.suppress(asyncio.CancelledError, PyMongoError, RedisError):
                await task

        self._database_listener_tasks = []

        if self.__mongodb_watcher is not None:
            with contextlib.suppress(PyMongoError):
                await self.__mongodb_watcher.close()
            self.__mongodb_watcher = None

        pub_sub_client = self.database.pub_sub_client
        with contextlib.suppress(RedisError, OSError):
            await pub_sub_client.punsubscribe("*")
            await pub_sub_client.aclose()

    async def is_command_disabled(self, ctx: commands.Context[Self]) -> bool:
        if not ctx.guild or not ctx.command:
            return False

        guild_id, qualified_command = ctx.guild.id, ctx.command.qualified_name

        enabled = await self.database.is_command_enabled(guild_id=guild_id, command_path=qualified_command)

        (
            ignored_roles,
            allowed_roles,
            ignored_channels,
            allowed_channels,
        ) = await asyncio.gather(
            self.database.get_command_config_ignored_roles(guild_id=guild_id, command_path=qualified_command),
            self.database.get_command_config_allowed_roles(guild_id=guild_id, command_path=qualified_command),
            self.database.get_command_config_ignored_channels(guild_id=guild_id, command_path=qualified_command),
            self.database.get_command_config_allowed_channels(guild_id=guild_id, command_path=qualified_command),
        )

        user_roles = {r.id for r in getattr(ctx.author, "roles", [])}
        channel_id_set = {
            ctx.channel.id,
            getattr(ctx.channel, "category_id", None),
        } - {None}

        depth_check = bool(
            (user_roles & set(ignored_roles))
            or (allowed_roles and not (user_roles & set(allowed_roles)))
            or (channel_id_set & set(ignored_channels))
            or (allowed_channels and not (channel_id_set & set(allowed_channels)))
        )

        return depth_check or not enabled
