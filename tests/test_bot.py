from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import tgagent.bot as bot_mod
from tgagent import store


@pytest.fixture(autouse=True)
def _owner(monkeypatch):
    """Handlers assume an owner exists; individual tests override as needed."""
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(
        bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS={1}, SANDBOX_ROOT="/tmp")
    )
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
    await bot_mod._reply(m, "# Judul\n`kode` dan **tebal**\n- item satu\n- item dua")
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


class _ParseRejected(Exception):
    """Pengganti TelegramBadRequest: yang diuji cuma jalur 'parse gagal'."""


async def test_reply_fallback_strips_parse_mode(monkeypatch):
    """If HTML parse still fails, resend raw with parse_mode=None."""
    m = MagicMock()
    calls = []

    async def answer(text, **kw):
        calls.append((text, kw))
        if len(calls) == 1:
            raise _ParseRejected("can't parse entities")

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


async def test_auth_rate_limit_persistent(tmp_path, monkeypatch):
    """/auth is capped at AUTH_MAX_FAILS failures per window, stored in sqlite
    so a bot restart does not reset the brute-force counter."""
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", set(), raising=False)
    monkeypatch.setattr(bot_mod.settings, "AUTH_CODE", "rahasia123", raising=False)

    for _ in range(bot_mod.AUTH_MAX_FAILS):
        m = make_message(text="/auth salah", user_id=9)
        await bot_mod.cmd_auth(m)
        assert "Kode salah" in m.answer.await_args.args[0]

    locked = make_message(text="/auth rahasia123", user_id=9)
    await bot_mod.cmd_auth(locked)
    assert "Terlalu banyak" in locked.answer.await_args.args[0]

    # a different account is not affected
    other = make_message(text="/auth rahasia123", user_id=10)
    await bot_mod.cmd_auth(other)
    assert "diberikan" in other.answer.await_args.args[0]


@pytest.fixture(autouse=True)
def _clear_auth_fails(tmp_path, monkeypatch):
    """Auth-fail counters now live in sqlite: point them at a temp DB."""
    monkeypatch.setattr(store, "DB", tmp_path / "auth-test.db")
    yield


def _open_bot(monkeypatch, owner=None, auth_code=""):
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", set())
    monkeypatch.setattr(bot_mod.settings, "AUTH_CODE", auth_code, raising=False)
    state = {"owner": owner}
    monkeypatch.setattr(store, "get_owner", lambda: state["owner"])

    def set_owner(uid, name):
        if state["owner"] is None:
            state["owner"] = uid

    monkeypatch.setattr(store, "set_owner", set_owner)
    authed = set()
    monkeypatch.setattr(store, "is_authed", lambda uid: uid in authed)
    monkeypatch.setattr(store, "set_authed", authed.add)
    return state, authed


async def test_no_owner_claim_by_message_when_auth_code_set(monkeypatch):
    """With AUTH_CODE set, a stranger messaging first must not become owner."""
    state, _ = _open_bot(monkeypatch, owner=None, auth_code="rahasia123")
    m = make_message(text="hi", user_id=666)
    await bot_mod.handle_message(m)
    assert state["owner"] is None
    assert "/auth" in m.answer.await_args.args[0]


async def test_first_successful_auth_claims_owner(monkeypatch):
    state, authed = _open_bot(monkeypatch, owner=None, auth_code="rahasia123")
    await bot_mod.cmd_auth(make_message(text="/auth rahasia123", user_id=5))
    assert state["owner"] == 5
    assert 5 in authed


async def test_legacy_first_sender_owner_without_auth_code(monkeypatch):
    """Nothing configured: first sender still becomes owner (old behaviour)."""
    state, _ = _open_bot(monkeypatch, owner=None, auth_code="")
    monkeypatch.setattr(bot_mod, "run_agent", AsyncMock(return_value="reply"))
    monkeypatch.setattr(store, "history", lambda cid: [])
    monkeypatch.setattr(store, "add", lambda *a: None)
    m = make_message(text="hi", user_id=8)
    await bot_mod.handle_message(m)
    assert state["owner"] == 8


async def test_auth_lockout_after_repeated_failures(monkeypatch):
    _, authed = _open_bot(monkeypatch, owner=1, auth_code="rahasia123")
    for _ in range(bot_mod.AUTH_MAX_FAILS):
        await bot_mod.cmd_auth(make_message(text="/auth tebak", user_id=9))
    # Correct code is refused while locked out.
    m = make_message(text="/auth rahasia123", user_id=9)
    await bot_mod.cmd_auth(m)
    assert 9 not in authed
    assert "Terlalu banyak" in m.answer.await_args.args[0]
    # Other users are unaffected.
    await bot_mod.cmd_auth(make_message(text="/auth rahasia123", user_id=10))
    assert 10 in authed


async def test_auth_lockout_expires(monkeypatch):
    _, authed = _open_bot(monkeypatch, owner=1, auth_code="rahasia123")
    clock = {"t": 1000.0}
    monkeypatch.setattr(bot_mod.time, "time", lambda: clock["t"])
    for _ in range(bot_mod.AUTH_MAX_FAILS):
        await bot_mod.cmd_auth(make_message(text="/auth tebak", user_id=9))
    clock["t"] += bot_mod.AUTH_WINDOW_S + 1
    await bot_mod.cmd_auth(make_message(text="/auth rahasia123", user_id=9))
    assert 9 in authed


def test_startup_warning_when_wide_open(monkeypatch):
    monkeypatch.setattr(store, "get_owner", lambda: None)
    open_cfg = SimpleNamespace(ALLOWED_USER_IDS=set(), AUTH_CODE="")
    assert bot_mod.startup_warnings(open_cfg)
    assert not bot_mod.startup_warnings(SimpleNamespace(ALLOWED_USER_IDS={1}, AUTH_CODE=""))
    assert not bot_mod.startup_warnings(SimpleNamespace(ALLOWED_USER_IDS=set(), AUTH_CODE="x"))


async def test_message_sets_runtime_turn(monkeypatch):
    from tgagent import runtime

    seen = {}

    async def fake_agent(prompt, history=None, images=None, **kw):
        t = runtime.get()
        seen["ids"] = (t.chat_id, t.user_id)
        await t.send("progres")
        return "done"

    monkeypatch.setattr(bot_mod, "run_agent", fake_agent)
    monkeypatch.setattr(store, "history", lambda cid: [])
    monkeypatch.setattr(store, "add", lambda *a: None)
    m = make_message(text="kerjakan", user_id=1)
    await bot_mod.handle_message(m)
    assert seen["ids"] == (99, 1)
    assert [c.args[0] for c in m.answer.await_args_list] == ["progres", "done"]
    assert runtime.current.get() is None


async def test_memory_command_lists_and_deletes(monkeypatch):
    from tgagent import memory

    mem_id, _ = memory.add(1, "suka kopi")
    m = make_message(text="/memory", user_id=1)
    await bot_mod.cmd_memory(m)
    assert "suka kopi" in m.answer.await_args.args[0]
    d = make_message(text=f"/memory hapus {mem_id}", user_id=1)
    await bot_mod.cmd_memory(d)
    assert memory.items(1) == []


async def test_routines_command_requires_auth(monkeypatch):
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", {42})
    m = make_message(text="/routines", user_id=1)
    await bot_mod.cmd_routines(m)
    assert "Akses ditolak" in m.answer.await_args.args[0]


async def test_run_routine_posts_result(monkeypatch):
    from tgagent import routines, runtime

    sent = []

    class FakeBot:
        async def send_message(self, chat_id, text):
            sent.append((chat_id, text))

    async def fake_agent(prompt, history=None, images=None, **kw):
        # fresh start, but the routine's turn is kept in the chat transcript
        assert kw == {"chat_id": 55, "use_history": False}
        assert prompt.startswith("[ROUTINE #3")
        assert runtime.get().user_id == 7
        return "3 berita AI hari ini"

    monkeypatch.setattr(bot_mod, "bot", FakeBot())
    monkeypatch.setattr(bot_mod, "run_agent", fake_agent)
    monkeypatch.setattr(store, "add", lambda *a: None)
    r = routines.Routine(3, 55, 7, "ringkas berita", "daily", "07:00", 0.0)
    await bot_mod.run_routine(r)
    assert sent == [(55, "⏰ Routine #3\n3 berita AI hari ini")]


# ---- temuan audit R-3: /start & /help tidak boleh bocorkan path sandbox ----


async def test_help_hides_the_workspace_from_strangers(monkeypatch):
    """Orang lain tidak perlu tahu folder kerja, ~/.tgagent, atau daftar tool.

    Teks /start dulu menyebut <code>{SANDBOX_ROOT}</code> dan seluruh daftar
    perintah, jadi siapa pun yang menemukan botnya bisa memetakan mesin.
    """
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", {42})
    m = make_message(user_id=7)
    await bot_mod.cmd_start(m)
    text = m.answer.await_args.args[0]
    assert "/tmp" not in text and "workspace" not in text
    assert "/mcp" not in text and "/skills" not in text
    assert "/auth" in text, "yang bukan pemilik tetap diberi jalan untuk /auth"


async def test_help_shows_the_workspace_to_the_owner():
    m = make_message()
    await bot_mod.cmd_start(m)
    assert "/tmp" in m.answer.await_args.args[0]


async def test_help_escapes_the_workspace_path(monkeypatch):
    """HTML default aiogram: path aneh tidak boleh jadi markup rusak."""
    monkeypatch.setattr(bot_mod.settings, "SANDBOX_ROOT", "/tmp/<b>&</b>")
    m = make_message()
    await bot_mod.cmd_start(m)
    assert "&lt;b&gt;" in m.answer.await_args.args[0]
    assert "<b>&</b>" not in m.answer.await_args.args[0]


# ---- tamu vs pemilik (audit 2026-12-18) --------------------------------------


def test_only_the_owner_gets_tools():
    """_is_owner menentukan giliran itu bertool atau tidak.

    Fixture autouse di berkas ini menetapkan pemilik = ID 1 dan allowlist {1};
    ID lain adalah tamu yang masuk lewat AUTH_CODE.
    """

    class U:
        def __init__(self, uid):
            self.from_user = type("F", (), {"id": uid})()

    assert bot_mod._is_owner(U(1)) is True
    assert bot_mod._is_owner(U(2)) is False  # tamu lewat /auth


def test_turn_carries_owner_flag():
    from tgagent import bot

    async def send(text):
        return None

    assert bot._turn(1, 2, send, is_owner=False).is_owner is False
    assert bot._turn(1, 2, send).is_owner is True


async def test_choice_button_is_bound_to_the_requester(monkeypatch):
    """Audit 2026-12-18: tombol pilihan hanya dijaga allowlist, jadi di chat
    yang dipakai lebih dari satu orang, orang lain bisa menjawab pilihan orang
    pertama. Approval add_tool sudah dijaga _is_owner, pilihan belum."""
    monkeypatch.setattr(bot_mod.settings, "ALLOWED_USER_IDS", {1, 2})
    bot_mod._choices["tok123"] = (1, ["opsi A", "opsi B"])
    processed = []
    monkeypatch.setattr(
        bot_mod, "_process", AsyncMock(side_effect=lambda *a, **kw: processed.append(a))
    )

    def callback(uid, data="ch:tok123:0"):
        cb = AsyncMock()
        cb.data = data
        cb.from_user.id = uid
        cb.message.chat.id = 99
        return cb

    stranger = callback(2)
    await bot_mod.handle_choice(stranger)
    assert "bukan untukmu" in stranger.answer.await_args.args[0]
    assert processed == [], "pilihan orang lain tidak boleh dijalankan"
    assert "tok123" in bot_mod._choices, "tombolnya harus tetap ada untuk pemiliknya"

    owner_cb = callback(1)
    await bot_mod.handle_choice(owner_cb)
    assert processed and processed[0][2] == "opsi A"
    assert "tok123" not in bot_mod._choices
