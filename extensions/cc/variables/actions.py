# extensions/cc/variables/actions.py

from __future__ import annotations

import contextvars
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import discord

from ..jinja import TemplateActionError

MAX_ROLE_CHANGES = 5
MAX_MODERATION_ACTIONS = 2
MAX_REACTIONS = 3
MAX_DB_WRITES = 10
MAX_DB_READS = 20
MAX_MESSAGE_LENGTH = 2000
MAX_SENT_MESSAGES = 3
MAX_DMS = 1
MAX_MESSAGE_DELETES = 1
MAX_PINS = 1
MAX_PROFILE_CHANGES = 1


def clean_message_text(content: object, *, reserved: int = 0) -> str:
    """Normalize outgoing text: ``None`` or blank text becomes ``""`` (a no-op) and long text is truncated."""
    if content is None:
        return ""
    return str(content).strip()[: MAX_MESSAGE_LENGTH - reserved]


@dataclass(frozen=True, slots=True)
class Action:
    kind: str
    execute: Callable[[], Awaitable[None]]
    dedupe_key: str


@dataclass(slots=True)
class ActionQueue:
    command_name: str
    trigger_user_id: int
    actions: list[Action] = field(default_factory=list)

    def _count(self, kind: str) -> int:
        return sum(action.kind == kind for action in self.actions)

    def add(self, action: Action) -> None:
        if any(existing.dedupe_key == action.dedupe_key for existing in self.actions):
            return

        limits = {
            "role": MAX_ROLE_CHANGES,
            "reaction": MAX_REACTIONS,
            "database_set": MAX_DB_WRITES,
            "database_delete": MAX_DB_WRITES,
            "kick": MAX_MODERATION_ACTIONS,
            "ban": MAX_MODERATION_ACTIONS,
            "timeout": MAX_MODERATION_ACTIONS,
            "send_message": MAX_SENT_MESSAGES,
            "dm": MAX_DMS,
            "delete_message": MAX_MESSAGE_DELETES,
            "pin": MAX_PINS,
            "nickname": MAX_PROFILE_CHANGES,
        }
        limit = limits.get(action.kind)
        if limit is not None and self._count(action.kind) >= limit:
            msg = f"{action.kind}: per-render action limit reached"
            raise TemplateActionError(msg)
        self.actions.append(action)

    async def execute(self) -> list[TemplateActionError]:
        moderation = [action for action in self.actions if action.kind in {"kick", "ban"}]
        ordered = [action for action in self.actions if action.kind not in {"kick", "ban"}] + moderation
        errors: list[TemplateActionError] = []
        for action in ordered:
            try:
                await action.execute()
            except TemplateActionError as error:
                errors.append(error)
            except discord.HTTPException as error:
                errors.append(TemplateActionError(f"{action.kind}: Discord rejected the action ({error.status})"))
        return errors


_action_queue: contextvars.ContextVar[ActionQueue | None] = contextvars.ContextVar("custom_command_action_queue", default=None)


def get_action_queue() -> ActionQueue | None:
    return _action_queue.get()


def set_action_queue(queue: ActionQueue | None) -> contextvars.Token[ActionQueue | None]:
    return _action_queue.set(queue)


def reset_action_queue(token: contextvars.Token[ActionQueue | None]) -> None:
    _action_queue.reset(token)
