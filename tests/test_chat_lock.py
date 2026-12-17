"""Regression: concurrent messages in one chat must not interleave history."""

import asyncio
from types import SimpleNamespace

import tgagent.bot as bot_mod
import tgagent.store as store


async def test_same_chat_messages_are_serialized(monkeypatch):
    """Two messages seconds apart must see each other's stored turns, not overlap."""
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS={1}))
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(store, "history", lambda cid: list(added))
    added = []
    monkeypatch.setattr(store, "add", lambda cid, role, c: added.append((role, c)))
    seen = []

    async def fake_run(prompt, history=None, images=None, chat_id=None, **kw):
        # the agent loads the chat's history itself, inside the chat lock
        seen.append(list(store.history(chat_id)))
        await asyncio.sleep(0.02)  # overlap window if no lock
        return f"reply:{prompt}"

    monkeypatch.setattr(bot_mod, "run_agent", fake_run)
    bot_mod._chat_locks.clear()

    async def send(text):
        m = type(
            "M",
            (),
            {
                "text": text,
                "chat": type("C", (), {"id": 99})(),
                "from_user": type("U", (), {"id": 1})(),
                "answer": None,
            },
        )()

        async def answer(*a, **k):
            await asyncio.sleep(0)

        m.answer = answer
        await bot_mod.handle_message(m)

    await asyncio.gather(send("first"), send("second"))

    # Second run must include first run's stored turns in its history.
    assert any(("user", "first") in h and ("assistant", "reply:first") in h for h in seen)
    assert ("user", "first") in added and ("assistant", "reply:first") in added
