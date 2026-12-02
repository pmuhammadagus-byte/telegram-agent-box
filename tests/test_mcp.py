"""MCP loading: opt-in, token-safe, never crashes the agent."""
import json

import tgagent.mcp as mod


def test_no_config_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "MCP_CONFIG", tmp_path / "missing.json")
    assert mod.load_toolsets() == []
    assert mod.available() is False


def test_bad_json_is_skipped(tmp_path, monkeypatch):
    cfg = tmp_path / "mcp.json"
    cfg.write_text("{not json")
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)
    assert mod.load_toolsets() == []
    assert mod.available() is False


def test_missing_token_does_not_raise(tmp_path, monkeypatch):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({
        "mcpServers": {
            "github": {"type": "http", "url": "https://api.githubcopilot.com/mcp/",
                       "headers": {"Authorization": "Bearer ${SURELY_UNSET_TOKEN_XYZ}"}}
        }
    }))
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)
    monkeypatch.delenv("SURELY_UNSET_TOKEN_XYZ", raising=False)
    assert mod.load_toolsets() == []
    assert mod.available() is True


def test_server_loads_with_token(tmp_path, monkeypatch):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({
        "mcpServers": {
            "github": {"type": "http", "url": "https://api.githubcopilot.com/mcp/",
                       "headers": {"Authorization": "Bearer ${TEST_MCP_TOKEN}"}}
        }
    }))
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)
    monkeypatch.setenv("TEST_MCP_TOKEN", "dummy")
    sets = mod.load_toolsets()
    assert len(sets) == 1
    assert getattr(sets[0], "prefix", None) == "github"
