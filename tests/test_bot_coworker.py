"""Bot wiring for /mcp, uploads and choice buttons.

MCP config mutations (/mcp add, /mcp hapus, mcp_remove) are disabled via
chat: the terminal is the only official writer of ~/.tgagent/mcp.json.
Skill install/hapus subcommands are removed from the /skills handler: chat
cannot mutate skills, only `tgagent skill ...` in the terminal can.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import tgagent.bot as bot_mod
import tgagent.mcp as mcp
import tgagent.store as store
from tgagent import paths


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(
        bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS={1}, SANDBOX_ROOT=str(tmp_path))
    )
    monkeypatch.setattr(mcp, "MCP_CONFIG", tmp_path / "mcp.json")
    monkeypatch.setattr(paths, "ENV", tmp_path / ".env")
    monkeypatch.setattr(store, "history", lambda cid: [])
    monkeypatch.setattr(store, "add", lambda *a: None)


def msg(text=None, user_id=1):
    m = AsyncMock()
    m.text = text
    m.caption = None
    m.photo = None
    m.document = None
    m.from_user.id = user_id
    m.chat.id = 99
    return m


async def test_mcp_add_is_rejected_and_points_to_terminal(monkeypatch):
    monkeypatch.setattr(mcp, "test", AsyncMock(return_value="OK notion: 3 tools"))
    m = msg("/mcp add notion https://mcp.notion.com/mcp auth")
    await bot_mod.cmd_mcp(m)
    reply = m.answer.await_args.args[0]
    assert "hanya lewat terminal" in reply and "mcp.json" in reply
    assert "tgagent secret MCP_" in reply
    assert mcp.servers() == {}
    mcp.test.assert_not_awaited()
    m.delete.assert_not_awaited()


async def test_mcp_add_with_token_pasted_is_deleted_and_rejected(tmp_path):
    m = msg("/mcp add notion https://mcp.notion.com/mcp sekret-123")
    await bot_mod.cmd_mcp(m)
    m.delete.assert_awaited_once()  # token di chat dihapus dari riwayat
    reply = m.answer.await_args.args[0]
    assert "hanya lewat terminal" in reply and "bocor" in reply
    assert mcp.servers() == {}
    env = tmp_path / ".env"
    assert not env.exists() or "sekret-123" not in env.read_text()


async def test_mcp_hapus_is_rejected_and_config_untouched():
    mcp.add("gh", "https://gh.example.com/mcp", "t")
    d = msg("/mcp hapus gh")
    await bot_mod.cmd_mcp(d)
    assert "hanya lewat terminal" in d.answer.await_args.args[0]
    assert "gh" in mcp.servers()  # konektor tetap ada


async def test_mcp_list_and_test_still_work(monkeypatch):
    mcp.add("gh", "https://gh.example.com/mcp", "t")
    monkeypatch.setattr(mcp, "test", AsyncMock(return_value="OK gh: 3 tools"))
    m = msg("/mcp list")
    await bot_mod.cmd_mcp(m)
    assert "gh: https://gh.example.com/mcp (token)" in m.answer.await_args.args[0]
    t = msg("/mcp test gh")
    await bot_mod.cmd_mcp(t)
    assert "OK gh: 3 tools" in t.answer.await_args.args[0]


async def test_manual_terminal_config_is_loaded(tmp_path, monkeypatch):
    """Config diedit manual di terminal langsung terlihat di chat, tanpa /mcp add."""
    (tmp_path / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "notion": {
                        "type": "http",
                        "url": "https://mcp.notion.com/mcp",
                        "headers": {"Authorization": "Bearer ${MCP_NOTION_TOKEN}"},
                    }
                }
            }
        )
    )
    monkeypatch.setenv("MCP_NOTION_TOKEN", "dummy")
    m = msg("/mcp list")
    await bot_mod.cmd_mcp(m)
    reply = m.answer.await_args.args[0]
    assert "notion" in reply and "https://mcp.notion.com/mcp" in reply


async def test_mcp_requires_auth():
    m = msg("/mcp add x https://x.example.com t", user_id=42)
    await bot_mod.cmd_mcp(m)
    assert "Akses ditolak" in m.answer.await_args.args[0]
    assert mcp.servers() == {}


async def test_photo_saved_and_passed_as_image(monkeypatch, tmp_path):
    seen = {}

    async def fake_agent(prompt, history=None, images=None, **kw):
        seen["prompt"], seen["images"] = prompt, images
        return "ini struk"

    async def download(file_id, destination):
        destination.write_bytes(b"\xff\xd8jpeg")

    monkeypatch.setattr(bot_mod, "run_agent", fake_agent)
    monkeypatch.setattr(
        bot_mod, "bot", SimpleNamespace(download=download, send_chat_action=AsyncMock())
    )
    m = msg()
    m.caption = "berapa totalnya?"
    m.photo = [
        SimpleNamespace(file_id="small", file_size=10),
        SimpleNamespace(file_id="big", file_size=20),
    ]
    await bot_mod.handle_message(m)
    assert seen["prompt"].startswith("[User mengirim file: uploads/")
    assert seen["prompt"].endswith("berapa totalnya?")
    assert seen["images"][0].media_type == "image/jpeg"
    assert list(tmp_path.glob("uploads/*/*photo.jpg"))


async def test_document_saved_with_safe_name(monkeypatch, tmp_path):
    seen = {}

    async def fake_agent(prompt, history=None, images=None, **kw):
        seen["prompt"] = prompt
        return "ok"

    async def download(file_id, destination):
        destination.write_bytes(b"%PDF")

    monkeypatch.setattr(bot_mod, "run_agent", fake_agent)
    monkeypatch.setattr(
        bot_mod, "bot", SimpleNamespace(download=download, send_chat_action=AsyncMock())
    )
    m = msg()
    m.document = SimpleNamespace(file_id="d1", file_name="../../etc/Laporan Q4.pdf", file_size=100)
    await bot_mod.handle_message(m)
    assert "read_document" in seen["prompt"]
    saved = list(tmp_path.glob("uploads/*/*"))
    assert len(saved) == 1 and saved[0].name.endswith("Laporan_Q4.pdf")


async def test_choice_button_round_trip(monkeypatch):
    from tgagent import runtime

    sent = []

    class FakeBot:
        async def send_message(self, chat_id, text, reply_markup=None):
            sent.append((text, reply_markup))

        async def send_chat_action(self, *a):
            pass

    monkeypatch.setattr(bot_mod, "bot", FakeBot())
    turn = bot_mod._turn(99, 1, AsyncMock())
    await turn.send_choices("Deploy sekarang?", ["Ya", "Nanti"])
    kb = sent[0][1].inline_keyboard
    data = kb[1][0].callback_data
    assert kb[1][0].text == "Nanti" and len(data) <= 64

    got = {}

    async def fake_agent(prompt, history=None, images=None, **kw):
        got["prompt"] = prompt
        got["has_turn"] = runtime.get().chat_id == 99
        return "oke, nanti"

    monkeypatch.setattr(bot_mod, "run_agent", fake_agent)
    cb = AsyncMock()
    cb.data = data
    cb.from_user.id = 1
    cb.message.chat.id = 99
    await bot_mod.handle_choice(cb)
    assert got == {"prompt": "Nanti", "has_turn": True}
    assert sent[-1][0] == "oke, nanti"
    cb2 = AsyncMock()
    cb2.data = data
    cb2.from_user.id = 1
    await bot_mod.handle_choice(cb2)
    assert "kedaluwarsa" in cb2.answer.await_args.args[0]


async def test_skills_install_command_is_removed(monkeypatch):
    """Sub-perintah install/hapus dihapus dari handler: /skills install ... hanya
    menampilkan daftar, tidak mengunduh dan tidak mengubah apa pun."""
    from tgagent import skills

    async def no_install(*a, **k):
        raise AssertionError("skills.install dipanggil dari chat")

    monkeypatch.setattr(skills, "install", no_install)
    m = msg("/skills install obra/superpowers")
    await bot_mod.cmd_skills(m)
    assert "tgagent skill install" in m.answer.await_args.args[0]


async def test_skills_hapus_command_is_removed(monkeypatch):
    from tgagent import skills

    def no_delete(name):
        raise AssertionError("skills.delete dipanggil dari chat")

    monkeypatch.setattr(skills, "delete", no_delete)
    d = msg("/skills hapus brainstorming")
    await bot_mod.cmd_skills(d)
    assert "tgagent skill hapus" in d.answer.await_args.args[0]


async def test_skills_list_still_works():
    m = msg("/skills")
    await bot_mod.cmd_skills(m)
    assert "Belum ada skill" in m.answer.await_args.args[0]
