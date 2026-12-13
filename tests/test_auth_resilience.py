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
    assert "WAJIB verifikasi" in agent.SYSTEM_PROMPT
    assert "DILARANG meminta token/PAT lewat chat" in agent.CONTEXT
