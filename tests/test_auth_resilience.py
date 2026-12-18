"""Regressions from 13 Dec 2026: MCP token lost on restart, bot asking for
a PAT in chat, repo declared missing without verification, silent timeout."""

import os
import stat

import pytest

from tgagent import agent, mcp, paths


def test_env_file_reloaded_after_restart(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("MCP_GITHUB_TOKEN=sekret\n")
    monkeypatch.setattr(paths, "ENV", env)
    monkeypatch.delenv("MCP_GITHUB_TOKEN", raising=False)
    mcp.load_env_file()
    assert os.environ["MCP_GITHUB_TOKEN"] == "sekret"


def test_set_env_atomic_600_and_rejects_newline(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    monkeypatch.setattr(paths, "ENV", env)
    mcp.set_env("MCP_X_TOKEN", "abc")
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert "MCP_X_TOKEN=abc" in env.read_text()
    with pytest.raises(ValueError):
        mcp.set_env("MCP_X_TOKEN", "a\nEVIL=1")


def test_auth_hint_never_asks_token_in_chat():
    hint = mcp.auth_hint("403 Forbidden: Bad credentials")
    assert "kedaluwarsa" in hint and "JANGAN kirim token lewat chat" in hint
    assert mcp.auth_hint("connection refused") == ""


def test_prompt_forbids_token_in_chat_and_unverified_missing():
    assert "DILARANG KERAS meminta token/PAT" in agent.SYSTEM_PROMPT
    assert '"Tidak ada/tidak ditemukan" hanya setelah dicek' in agent.SYSTEM_PROMPT
    assert "DILARANG meminta token/PAT lewat chat" in agent.CONTEXT


def test_rotated_token_in_file_beats_stale_process_env(tmp_path, monkeypatch):
    """Owner fixes an expired token in .env while the bot runs: next turn uses it.

    Nilai lama datang dari proses yang sama (mis. hasil load turn sebelumnya,
    atau ditulis lewat `set_env`), jadi kunci itu milik .env dan file menang.
    Kunci yang bukan dari .env (systemd/host) tetap tidak disentuh.
    """
    env = tmp_path / ".env"
    env.write_text("GITHUB_MCP_TOKEN=lama-kedaluwarsa\n")
    monkeypatch.setattr(paths, "ENV", env)
    monkeypatch.delenv("GITHUB_MCP_TOKEN", raising=False)
    monkeypatch.setattr(mcp, "_from_env_file", set())
    mcp.load_env_file()  # turn lama: token basi
    assert os.environ["GITHUB_MCP_TOKEN"] == "lama-kedaluwarsa"
    env.write_text("GITHUB_MCP_TOKEN=baru\n")  # pemilik memperbaiki
    monkeypatch.setenv("NOT_IN_FILE", "host")
    mcp.load_env_file()  # turn berikutnya
    assert os.environ["GITHUB_MCP_TOKEN"] == "baru"
    assert os.environ["NOT_IN_FILE"] == "host"


def test_set_secret_hidden_input_writes_600(tmp_path, monkeypatch):
    from tgagent import doctor

    env = tmp_path / ".env"
    monkeypatch.setattr(paths, "ENV", env)
    lines = []
    assert doctor.set_secret("GITHUB_MCP_TOKEN", ask=lambda _p: "tok123", out=lines.append) == 0
    assert "GITHUB_MCP_TOKEN=tok123" in env.read_text()
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert not any("tok123" in ln for ln in lines)
    assert doctor.set_secret("bad name", ask=lambda _p: "x", out=lines.append) == 2


@pytest.mark.asyncio
async def test_doctor_reports_expired_mcp_token(monkeypatch):
    from tgagent import doctor

    monkeypatch.setattr(mcp, "servers", lambda: {"github": {"url": "https://x"}})

    async def fake_test(name):
        return f"ERROR: {name} gagal konek: 401 Unauthorized" + mcp.auth_hint("401")

    monkeypatch.setattr(mcp, "test", fake_test)
    checks = await doctor.mcp_checks()
    assert checks[0][0] is False and checks[0][1] == "MCP github"
    assert "kedaluwarsa" in checks[0][2] and "JANGAN kirim token" in checks[0][2]


def test_progress_note_matches_real_worst_case():
    import inspect

    from tgagent import bot

    src = inspect.getsource(bot._progress_after)
    assert "WORST_CASE_S" in src and "5 menit tanpa hasil" not in src
    from tgagent import agent as a

    assert a.WORST_CASE_S == a.AGENT_TIMEOUT_S + 2 * a.RETRY_TIMEOUT_S


def test_doctor_flags_world_readable_env(tmp_path, monkeypatch):
    from tgagent import doctor

    env = tmp_path / ".env"
    env.write_text("X=1\n")
    env.chmod(0o644)
    monkeypatch.setattr(paths, "ENV", env)
    ok, _, detail = doctor.env_perm_check()
    assert not ok and "chmod 600" in detail
    env.chmod(0o600)
    assert doctor.env_perm_check()[0]


@pytest.mark.asyncio
async def test_generic_mcp_error_gets_http_status_and_hint(monkeypatch):
    monkeypatch.setattr(mcp, "servers", lambda: {"github": {"url": "https://x"}})

    async def boom(*a, **k):
        raise RuntimeError("Server returned an error response")

    async def status(_e):
        return "401"

    monkeypatch.setattr(mcp, "_http_status", status)
    monkeypatch.setattr(
        mcp,
        "_toolset",
        lambda n, e: (_ for _ in ()).throw(RuntimeError("Server returned an error response")),
    )
    out = await mcp.test("github")
    assert "HTTP 401" in out and "kedaluwarsa" in out


def test_set_secret_cancel_is_clean(tmp_path, monkeypatch):
    from tgagent import doctor

    monkeypatch.setattr(paths, "ENV", tmp_path / ".env")

    def eof(_p):
        raise EOFError

    assert doctor.set_secret("GITHUB_MCP_TOKEN", ask=eof, out=lambda *_: None) == 1


def test_auth_hint_catches_github_invalid_token_400():
    assert "kedaluwarsa" in mcp.auth_hint(
        "HTTP 400 invalid token: Server returned an error response"
    )


# ---- AUTH_CODE membuka chat, bukan tool (audit 2026-12-18) -------------------


async def test_guest_turn_runs_without_any_tool(scripted):
    """Satu kode /auth yang dibagikan dulu memberi bash, github_api, dan
    write_file dengan token pemilik. Sekarang giliran tamu tidak punya tool."""
    from pydantic_ai.messages import ModelResponse, TextPart

    from tgagent import runtime

    seen = []

    def fn(messages, info):
        seen.append(info)
        return ModelResponse(parts=[TextPart("Halo, saya hanya bisa mengobrol di sini.")])

    scripted(fn)
    turn = runtime.Turn(1, 999, is_owner=False)
    token = runtime.current.set(turn)
    try:
        reply = await agent.run_agent("tolong jalankan ls di mesin", use_history=False)
    finally:
        runtime.current.reset(token)

    assert seen, "model tidak pernah dipanggil"
    assert list(seen[0].function_tools) == [], "giliran tamu masih mendapat tool"
    assert "mengobrol" in reply


async def test_owner_turn_still_gets_tools(scripted):
    from pydantic_ai.messages import ModelResponse, TextPart

    from tgagent import runtime

    seen = []

    def fn(messages, info):
        seen.append(info)
        return ModelResponse(parts=[TextPart("Siap.")])

    scripted(fn)
    turn = runtime.Turn(1, 1)  # is_owner default True
    token = runtime.current.set(turn)
    try:
        await agent.run_agent("halo", use_history=False)
    finally:
        runtime.current.reset(token)

    assert len(seen[0].function_tools) > 10, "giliran pemilik kehilangan tool"


def test_guest_instructions_say_no_machine_access():
    from tgagent.config import Settings

    guest = agent._instructions(Settings(validate=False), guest=True)
    owner = agent._instructions(Settings(validate=False))
    assert "TAMU" in guest and "TIDAK punya" in guest
    assert "TAMU" not in owner
