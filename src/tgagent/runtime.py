"""Who the agent is working for right now.

The bot sets `current` before each agent run (a chat message or a routine), so
tools such as remember() or send_update() know the chat and user without the
LLM passing ids around. asyncio tasks copy context, so tool calls see it too.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class Turn:
    chat_id: int
    user_id: int
    send: Callable[[str], Awaitable[None]] | None = None
    updates_sent: int = 0


current: ContextVar[Turn | None] = ContextVar("tgagent_turn", default=None)


def get() -> Turn:
    turn = current.get()
    if turn is None:
        raise RuntimeError("no active chat (tool called outside a bot turn)")
    return turn
