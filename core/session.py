from __future__ import annotations

import os
import socket
from collections import Counter

from aiohttp import (
    AsyncResolver,
    ClientSession,
    ClientTimeout,
    TCPConnector,
    TraceConfig,
    TraceRequestEndParams,
)

from version_manager import version_manager


class HTTPStats:
    """Counters fed by aiohttp's TraceConfig. Pass ``trace_config()`` to ClientSession."""

    def __init__(self) -> None:
        self.requests = 0
        self.responses = 0
        self.errors = 0
        self.conns_created = 0
        self.conns_reused = 0
        self.conns_queued = 0  # had to wait because the pool limit was hit
        self.status_classes: Counter[str] = Counter()  # "2xx", "4xx", ...

    @property
    def in_flight(self) -> int:
        return max(self.requests - self.responses - self.errors, 0)

    def snapshot(self) -> dict[str, int]:
        return {
            "requests": self.requests,
            "errors": self.errors,
            "created": self.conns_created,
            "reused": self.conns_reused,
            "queued": self.conns_queued,
        }

    def trace_config(self) -> TraceConfig:
        tc = TraceConfig()
        tc.on_request_start.append(self._request_start)
        tc.on_request_end.append(self._request_end)
        tc.on_request_exception.append(self._request_exception)
        tc.on_connection_create_end.append(self._conn_created)
        tc.on_connection_reuseconn.append(self._conn_reused)
        tc.on_connection_queued_end.append(self._conn_queued)
        return tc

    async def _request_start(self, _session, _ctx, _params) -> None:
        self.requests += 1

    async def _request_end(self, _session, _ctx, params: TraceRequestEndParams) -> None:
        self.responses += 1
        self.status_classes[f"{params.response.status // 100}xx"] += 1

    async def _request_exception(self, _session, _ctx, _params) -> None:
        self.errors += 1

    async def _conn_created(self, _session, _ctx, _params) -> None:
        self.conns_created += 1

    async def _conn_reused(self, _session, _ctx, _params) -> None:
        self.conns_reused += 1

    async def _conn_queued(self, _session, _ctx, _params) -> None:
        self.conns_queued += 1


def create_session() -> tuple[ClientSession, HTTPStats]:
    bot_name = os.getenv("BOT_NAME") or "DiscordBot"
    version = version_manager.get_version()
    repository = os.getenv("GITHUB_REPO")
    email = os.getenv("EMAIL_ADDRESS")

    if repository is not None and email is not None:
        user_agent = f"{bot_name}/{version} ({repository}; {email})"
    elif os.getenv("BOT_USER_AGENT") is not None:
        user_agent: str = os.getenv("BOT_USER_AGENT")  # pyright: ignore[reportAssignmentType]
    else:
        user_agent = f"{bot_name}/{version} (Discord bot)"

    timeout = ClientTimeout(total=30, connect=10, sock_connect=10, sock_read=20)
    connector = TCPConnector(resolver=AsyncResolver(), family=socket.AF_INET, ttl_dns_cache=300)
    http_stats = HTTPStats()

    session = ClientSession(
        timeout=timeout,
        connector=connector,
        headers={"User-Agent": user_agent},
        trace_configs=[http_stats.trace_config()],
    )
    return session, http_stats
