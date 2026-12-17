"""What the agent really did in earlier turns of a chat.

Each finished turn is stored as its full message list (user message, every
tool call with its arguments and result, the reply that was sent), so the
next turn sees the actual work instead of a paraphrase of it. Older turns are
compacted (long tool output trimmed) to keep the prompt small. Chats from
before this table existed fall back to the plain text history in `messages`.
"""

from __future__ import annotations

import dataclasses
import logging

from tgagent import store

logger = logging.getLogger(__name__)

TURNS_LOADED = 12  # newest turns considered for the prompt
BUDGET_CHARS = 48000  # total size of the history put in front of the model
RECENT_TURNS = 2  # these keep tool output up to RECENT_CHARS
RECENT_CHARS = 6000
OLD_CHARS = 1200  # tool output / long args in older turns


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n...<{len(text) - limit} karakter dipotong>...\n{text[-half:]}"


def _slim_content(content, limit: int):
    from pydantic_ai.messages import BinaryContent

    if isinstance(content, str):
        return _cut(content, limit)
    if isinstance(content, BinaryContent):
        return "[lampiran biner tidak disimpan]"
    if isinstance(content, (list, tuple)):
        return (
            [x if isinstance(x, str) else "[lampiran tidak disimpan]" for x in content]
            if any(not isinstance(x, str) for x in content)
            else list(content)
        )
    try:
        import json

        return _cut(json.dumps(content, ensure_ascii=False, default=str), limit)
    except (TypeError, ValueError):
        return _cut(str(content), limit)


def _slim_args(args, limit: int):
    if isinstance(args, dict):
        return {k: (_cut(v, limit) if isinstance(v, str) else v) for k, v in args.items()}
    if isinstance(args, str):
        return _cut(args, limit * 2)
    return args


def compact(messages: list, limit: int) -> list:
    """Same messages, attachments dropped, long tool I/O trimmed, no thinking
    parts and no per-request instructions (those are re-sent fresh)."""
    from pydantic_ai.messages import (
        ModelRequest,
        ModelResponse,
        RetryPromptPart,
        TextPart,
        ThinkingPart,
        ToolCallPart,
        ToolReturnPart,
        UserPromptPart,
    )

    out = []
    for m in messages:
        if isinstance(m, ModelRequest):
            parts = []
            for p in m.parts:
                if isinstance(p, UserPromptPart):
                    c = p.content if isinstance(p.content, str) else _slim_content(p.content, limit)
                    if isinstance(c, list):
                        c = "\n".join(x for x in c if isinstance(x, str))
                    parts.append(dataclasses.replace(p, content=c))
                elif isinstance(p, ToolReturnPart):
                    parts.append(dataclasses.replace(p, content=_slim_content(p.content, limit)))
                elif isinstance(p, RetryPromptPart):
                    parts.append(p)
                # system prompt parts are not replayed: instructions are sent fresh
            if parts:
                out.append(dataclasses.replace(m, parts=parts, instructions=None))
        elif isinstance(m, ModelResponse):
            parts = []
            for p in m.parts:
                if isinstance(p, ThinkingPart):
                    continue
                if isinstance(p, ToolCallPart):
                    parts.append(dataclasses.replace(p, args=_slim_args(p.args, limit)))
                elif isinstance(p, TextPart):
                    parts.append(p)
            if parts:
                out.append(dataclasses.replace(m, parts=parts))
    return out


def finish(messages: list, reply: str) -> list:
    """A turn that history can replay safely: every tool call answered, and
    the last message is the reply the user actually received."""
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart

    msgs = list(messages)
    # drop a trailing response whose tool calls never got results (timeout)
    while (
        msgs
        and isinstance(msgs[-1], ModelResponse)
        and any(isinstance(p, ToolCallPart) for p in msgs[-1].parts)
    ):
        msgs.pop()
    if msgs and isinstance(msgs[-1], ModelResponse):
        msgs[-1] = dataclasses.replace(msgs[-1], parts=[TextPart(reply)])
    elif msgs and isinstance(msgs[-1], ModelRequest):
        msgs.append(ModelResponse(parts=[TextPart(reply)]))
    return msgs


def save(chat_id: int, messages: list, reply: str) -> None:
    from pydantic_ai.messages import ModelMessagesTypeAdapter

    try:
        msgs = compact(finish(messages, reply), RECENT_CHARS)
        if msgs:
            store.add_turn(chat_id, ModelMessagesTypeAdapter.dump_json(msgs).decode())
    except Exception:
        logger.exception("transcript save failed")


def _legacy(chat_id: int) -> list:
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    out = []
    for role, content in store.history(chat_id):
        if role == "user":
            out.append(ModelRequest(parts=[UserPromptPart(content=content)]))
        else:
            out.append(ModelResponse(parts=[TextPart(content=content)]))
    while out and isinstance(out[0], ModelResponse):
        out.pop(0)
    return out


def _size(msgs: list) -> int:
    n = 0
    for m in msgs:
        for p in m.parts:
            for attr in ("content", "args"):
                v = getattr(p, attr, None)
                n += len(v) if isinstance(v, str) else len(str(v)) if v else 0
    return n


def load(chat_id: int, budget: int = BUDGET_CHARS) -> list:
    """Message history for the next turn: newest turns first until the budget
    is used, returned oldest-first. Each stored turn is kept or dropped whole,
    so tool calls always stay paired with their results."""
    from pydantic_ai.messages import ModelMessagesTypeAdapter

    rows = store.turns(chat_id, TURNS_LOADED)
    if not rows:
        return _legacy(chat_id)
    picked, used = [], 0
    for i, blob in enumerate(rows):  # newest first
        try:
            msgs = ModelMessagesTypeAdapter.validate_json(blob)
        except Exception:  # noqa: BLE001 - riwayat rusak/format lama dilewati, bukan mematikan bot
            logger.warning("skipping unreadable stored turn")
            continue
        msgs = compact(msgs, RECENT_CHARS if i < RECENT_TURNS else OLD_CHARS)
        size = _size(msgs)
        if used + size > budget and picked:
            break
        picked.append(msgs)
        used += size
    return [m for turn in reversed(picked) for m in turn]
