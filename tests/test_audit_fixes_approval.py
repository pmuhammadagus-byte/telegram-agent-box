"""Temuan audit S-5 (17 Des 2026): persetujuan `add_tool`.

Dua hal yang dikunci di sini:
  * tombol "Setujui" hanya milik pemilik bot, bukan siapa pun yang lolos /auth
    (`handle_confirm` dulu memakai `_allowed`, jadi pemegang kode /auth bersama
    bisa menyetujui kode yang jalan di dalam proses bot);
  * pratinjau kode dikirim utuh, tidak dipotong 1500 karakter: pemilik harus
    melihat kode yang benar-benar akan ditulis.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import tgagent.bot as bot_mod
import tgagent.store as store
from tgagent import paths, runtime, tools


def _callback(user_id: int, data: str = "cf:tok:y"):
    cb = AsyncMock()
    cb.from_user.id = user_id
    cb.data = data
    return cb


@pytest.fixture
def sent(monkeypatch, tmp_path):
    """Bot palsu yang merekam setiap pesan; pemilik = uid 1, uid 2 lolos /auth."""
    box: list[dict] = []

    async def send_message(chat_id, text, reply_markup=None, **kw):
        box.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})

    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(store, "is_authed", lambda uid: uid == 2)
    monkeypatch.setattr(
        bot_mod, "settings",
        SimpleNamespace(ALLOWED_USER_IDS=set(), SANDBOX_ROOT=str(tmp_path)),
    )
    monkeypatch.setattr(bot_mod, "bot", SimpleNamespace(send_message=send_message))
    bot_mod._approvals.clear()
    return box


# ---- siapa yang boleh menyetujui ------------------------------------------

def test_is_owner_is_the_claimed_owner(monkeypatch):
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS=set()))
    assert bot_mod._is_owner(SimpleNamespace(from_user=SimpleNamespace(id=1)))
    assert not bot_mod._is_owner(SimpleNamespace(from_user=SimpleNamespace(id=2)))


def test_is_owner_covers_the_allowlist(monkeypatch):
    """Dengan ALLOWED_USER_IDS, allowlist itu sendiri yang jadi pemilik.

    `_allowed` tidak pernah memakai store.get_owner() saat allowlist terisi, jadi
    membatasi persetujuan pada get_owner() saja akan mematikan add_tool di semua
    setup allowlist. Yang penting: yang lolos /auth tetap tidak boleh.
    """
    monkeypatch.setattr(store, "get_owner", lambda: None)
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS={7}))
    assert bot_mod._is_owner(SimpleNamespace(from_user=SimpleNamespace(id=7)))
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS={7, 8}))
    assert bot_mod._is_owner(SimpleNamespace(from_user=SimpleNamespace(id=8)))
    assert not bot_mod._is_owner(SimpleNamespace(from_user=SimpleNamespace(id=9)))


def test_auth_only_user_is_never_the_owner(monkeypatch):
    """Model /auth: pemilik = yang mengklaim, bukan siapa pun yang tahu kodenya."""
    monkeypatch.setattr(store, "get_owner", lambda: 11)
    monkeypatch.setattr(store, "is_authed", lambda uid: uid == 22)
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS=set()))
    assert bot_mod._is_owner(SimpleNamespace(from_user=SimpleNamespace(id=11)))
    assert not bot_mod._is_owner(SimpleNamespace(from_user=SimpleNamespace(id=22)))


async def test_auth_user_cannot_approve_a_tool(sent):
    fut = asyncio.get_running_loop().create_future()
    bot_mod._approvals["tok"] = fut
    cb = _callback(user_id=2)
    assert store.is_authed(2), "uid 2 memang lolos /auth"
    await bot_mod.handle_confirm(cb)
    assert not fut.done(), "user /auth tidak boleh menyelesaikan persetujuan"
    assert "pemilik" in cb.answer.await_args.args[0]
    assert bot_mod._approvals["tok"] is fut, "tombol pemilik masih bisa dipakai"


async def test_owner_can_approve_and_reject(sent):
    for answer, want in (("y", True), ("n", False)):
        fut = asyncio.get_running_loop().create_future()
        bot_mod._approvals["tok"] = fut
        cb = _callback(user_id=1, data=f"cf:tok:{answer}")
        await bot_mod.handle_confirm(cb)
        assert fut.result() is want
    bot_mod._approvals.clear()


# ---- pratinjau penuh ------------------------------------------------------

LONG_CODE = ('async def tool(text: str) -> str:\n'
             '    "Balikkan teks."\n'
             '    return text[::-1] + "' + "x" * 3000 + '"\n')


async def test_preview_is_not_truncated(monkeypatch, tmp_path):
    """Yang disetujui pemilik harus kode utuh, bukan 1500 karakter pertama."""
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    seen: list[str] = []

    async def deny(question: str) -> bool:
        seen.append(question)
        return False

    turn = runtime.Turn(1, 1, None, send_choices=None, confirm=deny)
    token = runtime.current.set(turn)
    try:
        out = await tools.add_tool(name="long_tool", code=LONG_CODE)
    finally:
        runtime.current.reset(token)
    assert "menolak" in out
    assert seen and LONG_CODE in seen[0]
    assert "..." not in seen[0]


async def test_confirm_splits_a_long_question(sent):
    """Pratinjau panjang dikirim utuh sebagai beberapa pesan + tombol di akhir."""
    turn = bot_mod._turn(99, 1, None)
    question = "y" * 10_000
    assert await turn.confirm(question, timeout_s=0.01) is False
    assert len(sent) > 2, "harus dipecah, bukan dipotong Telegram"
    assert "".join(m["text"] for m in sent) == question
    assert sent[-1]["reply_markup"] is not None, "tombol di bagian terakhir"
    assert all(m["reply_markup"] is None for m in sent[:-1])


async def test_confirmed_tool_file_is_private(monkeypatch, tmp_path):
    """Tool baru jalan di proses bot: filenya jangan world-readable."""
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    approve = AsyncMock(return_value=True)
    turn = runtime.Turn(1, 1, None, send_choices=None, confirm=approve)
    token = runtime.current.set(turn)
    try:
        out = await tools.add_tool(name="fresh_tool", code=LONG_CODE)
    finally:
        runtime.current.reset(token)
    assert "saved" in out
    f = tmp_path / "fresh_tool.py"
    assert f.stat().st_mode & 0o777 == 0o600, oct(f.stat().st_mode & 0o777)


# ---- jejak audit setiap persetujuan (tema 4) --------------------------------

def _rows():
    import json

    from tgagent import policy

    if not policy.AUDIT.exists():
        return []
    return [json.loads(x) for x in policy.AUDIT.read_text().splitlines()]


async def test_add_tool_records_request_and_refusal(monkeypatch, tmp_path):
    """Tanpa jejak ini, tombol yang tidak dijawab atau ditolak tidak meninggalkan apa pun."""
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    turn = runtime.Turn(1, 7, None, send_choices=None,
                        confirm=AsyncMock(return_value=False))
    token = runtime.current.set(turn)
    try:
        await tools.add_tool(name="jejak_tool", code=LONG_CODE)
    finally:
        runtime.current.reset(token)
    appr = [r for r in _rows() if r["tool"] == "approval"]
    assert [r["outcome"] for r in appr] == [
        "diminta: tool dinamis add_tool", "ditolak: tool tidak ditambahkan"]
    assert appr[0]["args"]["name"] == "jejak_tool"
    # policy.audit menyimpan nilai sebagai teks (args tidak pernah JSON mentah).
    assert appr[0]["args"]["code_chars"] == str(len(LONG_CODE))
    assert len(appr[0]["args"]["code_sha256"]) == 12
    assert appr[0]["args"]["usaha_oleh"] == "7"
    # Baris approval hanya membawa metadata: tidak ada kunci berisi kode.
    assert all("code" not in r["args"] for r in appr)
    # Baris tool boleh memuat potongan argumen (dipotong 200 karakter), tapi
    # kode utuhnya tidak pernah masuk audit log.
    assert LONG_CODE not in (paths.HOME / "audit.log").read_text()
    assert not (tmp_path / "jejak_tool.py").exists()


async def test_add_tool_records_approval(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    turn = runtime.Turn(1, 1, None, send_choices=None,
                        confirm=AsyncMock(return_value=True))
    token = runtime.current.set(turn)
    try:
        await tools.add_tool(name="jejak_ok", code=LONG_CODE)
    finally:
        runtime.current.reset(token)
    assert [r["outcome"] for r in _rows() if r["tool"] == "approval"] == [
        "diminta: tool dinamis add_tool", "disetujui: tool dinamis ditulis"]


async def test_owner_refusal_is_not_counted_as_tool_error():
    """Penolakan pemilik bukan kegagalan teknis (self-review tidak boleh salah lapor)."""
    assert tools._outcome(
        "ERROR: Pemilik menolak atau persetujuan kedaluwarsa; tidak ada yang diubah di GitHub."
    ).startswith("ditolak:")
    assert tools._outcome("ERROR: 404 Not Found").startswith("error:")


async def test_non_owner_tap_is_recorded(monkeypatch):
    """Non-pemilik tidak bisa menyetujui, dan percobaannya tercatat."""
    from aiogram.types import CallbackQuery

    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(
        bot_mod, "settings",
        SimpleNamespace(ALLOWED_USER_IDS=set()),
    )
    bot_mod._approvals.clear()
    cb = _callback(2)
    await bot_mod.handle_confirm(cb)
    cb.answer.assert_awaited()
    assert "Hanya pemilik" in cb.answer.await_args.args[0]
    assert [r["outcome"] for r in _rows() if r["tool"] == "approval"] == [
        "ditolak: bukan pemilik"]


async def test_expired_button_is_recorded(monkeypatch):
    monkeypatch.setattr(store, "get_owner", lambda: 1)
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS=set()))
    bot_mod._approvals.clear()
    cb = _callback(1, data="cf:tidakada:n")
    cb.message = AsyncMock()
    await bot_mod.handle_confirm(cb)
    assert "kedaluwarsa" in cb.answer.await_args.args[0]
    assert [r["outcome"] for r in _rows() if r["tool"] == "approval"] == [
        "ditolak: tombol kedaluwarsa"]


async def test_send_failure_is_recorded(sent, monkeypatch):
    """Prompt yang gagal dikirim tetap meninggalkan jejak, bukan senyap."""
    async def boom(*a, **kw):
        raise RuntimeError("telegram down")

    monkeypatch.setattr(bot_mod, "bot", SimpleNamespace(send_message=boom))
    turn = bot_mod._turn(99, 1, None)
    assert await turn.confirm("Setujui?", timeout_s=0.05) is False
    assert [r["outcome"] for r in _rows() if r["tool"] == "approval"] == [
        "ditolak: prompt persetujuan gagal dikirim"]
