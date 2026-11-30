from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import tgagent.store as store
import tgagent.bot as bot_mod


@pytest.fixture(autouse=True)
def _owner(monkeypatch):
    """Handlers assume an owner exists; individual tests override as needed."""
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS={1}, SANDBOX_ROOT="/tmp"))
    monkeypatch.setattr(bot_mod, "bot", SimpleNamespace())


def make_message(text=None, user_id=1):
    m = AsyncMock()
    m.text = text
    m.from_user.id = user_id
    m.chat.id = 99
    return m


async def test_start():
    m = make_message()
    await bot_mod.cmd_start(m)
    m.answer.assert_awaited_once()


async def test_non_text_rejected():
    m = make_message(text=None)
    await bot_mod.handle_message(m)
    assert "teks" in m.answer.await_args.args[0]


async def test_message_flow(monkeypatch):
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", {1})
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(bot_mod, "run_agent", AsyncMock(return_value="reply"))
    monkeypatch.setattr(store, "history", lambda cid: [("user", "old")])
    added = []
    monkeypatch.setattr(store, "add", lambda cid, role, c: added.append((role, c)))
    m = make_message(text="hi")
    await bot_mod.handle_message(m)
    assert m.answer.await_args.args[0] == "reply"
    assert added == [("user", "hi"), ("assistant", "reply")]


async def test_allowlist_blocks(monkeypatch):
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", {42})
    m = make_message(text="hi", user_id=1)
    await bot_mod.handle_message(m)
    assert "/auth" in m.answer.await_args.args[0]


async def test_owner_auto_allowed(monkeypatch):
    """Owner must not be rejected as an un-authed stranger."""
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", set())
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(store, "is_authed", lambda uid: False)
    monkeypatch.setattr(bot_mod, "run_agent", AsyncMock(return_value="reply"))
    monkeypatch.setattr(store, "history", lambda cid: [])
    monkeypatch.setattr(store, "add", lambda *a: None)
    m = make_message(text="hi", user_id=1)
    await bot_mod.handle_message(m)
    assert m.answer.await_args.args[0] == "reply"


async def test_reset_requires_auth(monkeypatch):
    """An unauthorized user must not be able to wipe the owner's history."""
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", set())
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(store, "is_authed", lambda uid: False)
    cleared = []
    monkeypatch.setattr(store, "clear", lambda cid: cleared.append(cid))
    m = make_message(user_id=999)
    await bot_mod.cmd_reset(m)
    assert cleared == []
    assert "Akses ditolak" in m.answer.await_args.args[0]


async def test_reply_strips_markdown(monkeypatch):
    """Telegram renders no markdown; backticks/stars/headers must go."""
    m = MagicMock()
    m.answer = AsyncMock()
    await bot_mod._reply(
        m, "# Judul\n`kode` dan **tebal**\n- item satu\n- item dua"
    )
    out = m.answer.await_args.args[0]
    assert "`" not in out
    assert "**" not in out
    assert "#" not in out
    assert "• item satu" in out
    assert "kode dan tebal" in out


async def test_reply_escapes_html(monkeypatch):
    """LLM output containing '<' or '&' must not break Telegram HTML parse."""
    m = MagicMock()
    m.answer = AsyncMock()
    await bot_mod._reply(m, "x < 5 & y > 3")
    assert m.answer.await_args.args[0] == "x &lt; 5 &amp; y &gt; 3"


async def test_reply_fallback_strips_parse_mode(monkeypatch):
    """If HTML parse still fails, resend raw with parse_mode=None."""
    m = MagicMock()
    calls = []

    async def answer(text, **kw):
        calls.append((text, kw))
        if len(calls) == 1:
            raise Exception("can't parse entities")

    m.answer = answer
    await bot_mod._reply(m, "plain < text")
    assert calls[-1] == ("plain < text", {"parse_mode": None})


async def test_empty_auth_code_grants_nothing(monkeypatch):
    """A missing AUTH_CODE must not let '/auth' authenticate anyone."""
    monkeypatch.setattr(bot_mod.settings, "AUTH_CODE", "", raising=False)
    authed = set()
    monkeypatch.setattr(store, "set_authed", authed.add)
    m = make_message(text="/auth", user_id=42)
    await bot_mod.cmd_auth(m)
    assert authed == set()
    assert "dikonfigurasi" in m.answer.await_args.args[0]


async def test_auth_code(monkeypatch):
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", set())
    monkeypatch.setattr(bot_mod.settings, "AUTH_CODE", "rahasia123", raising=False)
    authed = set()
    monkeypatch.setattr(store, "is_authed", lambda uid: uid in authed)
    monkeypatch.setattr(store, "set_authed", authed.add)
    monkeypatch.setattr(bot_mod, "run_agent", AsyncMock(return_value="reply"))
    monkeypatch.setattr(store, "history", lambda cid: [])
    monkeypatch.setattr(store, "add", lambda *a: None)

    blocked = make_message(text="hi", user_id=7)
    await bot_mod.handle_message(blocked)
    assert "/auth" in blocked.answer.await_args.args[0]

    bad = make_message(text="/auth salah", user_id=7)
    await bot_mod.cmd_auth(bad)
    assert "salah" in bad.answer.await_args.args[0]
    assert not authed

    good = make_message(text="/auth rahasia123", user_id=7)
    await bot_mod.cmd_auth(good)
    assert 7 in authed

    ok = make_message(text="hi", user_id=7)
    await bot_mod.handle_message(ok)
    assert ok.answer.await_args.args[0] == "reply"
