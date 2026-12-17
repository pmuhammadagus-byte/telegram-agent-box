"""MCP loading: opt-in, token-safe, never crashes the agent.

A config that exists but cannot be read must be loud: reading it as empty hid
every connector and let the next write replace the file.
"""

import json
import logging

import pytest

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
    cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "github": {
                        "type": "http",
                        "url": "https://api.githubcopilot.com/mcp/",
                        "headers": {"Authorization": "Bearer ${SURELY_UNSET_TOKEN_XYZ}"},
                    }
                }
            }
        )
    )
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)
    monkeypatch.delenv("SURELY_UNSET_TOKEN_XYZ", raising=False)
    assert mod.load_toolsets() == []
    assert mod.available() is True


def test_server_loads_with_token(tmp_path, monkeypatch):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "github": {
                        "type": "http",
                        "url": "https://api.githubcopilot.com/mcp/",
                        "headers": {"Authorization": "Bearer ${TEST_MCP_TOKEN}"},
                    }
                }
            }
        )
    )
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)
    monkeypatch.setenv("TEST_MCP_TOKEN", "dummy")
    sets = mod.load_toolsets()
    assert len(sets) == 1
    assert getattr(sets[0], "prefix", None) == "github"


@pytest.fixture(autouse=True)
def _fresh_warning(monkeypatch):
    monkeypatch.setattr(mod, "_warned", "")


def _broken(tmp_path, monkeypatch, text="{not json"):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(text)
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)
    return cfg


def test_corrupt_config_raises_instead_of_reading_as_empty(tmp_path, monkeypatch):
    _broken(tmp_path, monkeypatch)
    with pytest.raises(mod.McpConfigError):
        mod.servers()


def test_bad_shape_raises(tmp_path, monkeypatch):
    _broken(tmp_path, monkeypatch, json.dumps({"mcpServers": ["bukan", "objek"]}))
    with pytest.raises(mod.McpConfigError):
        mod.servers()


def test_corrupt_config_is_logged_loudly_but_never_crashes(tmp_path, monkeypatch, caplog):
    _broken(tmp_path, monkeypatch)
    with caplog.at_level(logging.ERROR, logger="tgagent.mcp"):
        assert mod.load_toolsets() == []
        assert mod.available() is False
    assert any("mcp.json" in r.getMessage() for r in caplog.records)


def test_corrupt_config_is_not_overwritten_by_add(tmp_path, monkeypatch):
    cfg = _broken(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        mod.add("notion", "https://example.com/mcp")
    assert cfg.read_text() == "{not json"  # isi lama tidak ditimpa


def test_unreadable_config_raises(tmp_path, monkeypatch):
    cfg = tmp_path / "mcp.json"
    cfg.mkdir()  # direktori, bukan file: read gagal
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)
    with pytest.raises(mod.McpConfigError):
        mod.servers()


async def test_describe_and_check_all_report_the_broken_config(tmp_path, monkeypatch):
    _broken(tmp_path, monkeypatch)
    assert mod.describe().startswith("ERROR:")
    rows = await mod.check_all()
    assert len(rows) == 1
    ok, label, detail = rows[0]
    assert ok is False and label == "MCP config" and "mcp.json" in detail


def test_write_is_atomic_when_it_fails(tmp_path, monkeypatch):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"github": {"url": "https://x.example/mcp"}}}))
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)

    def full_disk(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(mod.os, "fsync", full_disk)
    with pytest.raises(OSError):
        mod.add("notion", "https://example.com/mcp")
    assert list(json.loads(cfg.read_text())["mcpServers"]) == ["github"]  # file lama utuh
    assert not (tmp_path / "mcp.json.tmp").exists()


def test_write_replaces_the_file(tmp_path, monkeypatch):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {}}))
    monkeypatch.setattr(mod, "MCP_CONFIG", cfg)
    assert mod.add("notion", "https://example.com/mcp").startswith("added notion")
    assert "notion" in json.loads(cfg.read_text())["mcpServers"]
    assert not (tmp_path / "mcp.json.tmp").exists()


# ---- R-8: URL MCP lewat guard anti-SSRF yang sama dengan tool web ------------


def test_toolset_rejects_private_url(monkeypatch):
    """mcp.json yang menunjuk ke loopback/LAN tidak boleh dibuka."""
    from tgagent import policy

    monkeypatch.delenv("TGAGENT_ALLOW_PRIVATE_NET", raising=False)
    for url in (
        "http://127.0.0.1:8080/mcp",
        "http://10.0.0.5/mcp",
        "http://169.254.169.254/latest/meta-data",
    ):
        with pytest.raises(policy.PolicyError):
            mod._guard_url({"url": url})


def test_guard_url_ignores_stdio_and_honours_opt_in(monkeypatch):
    monkeypatch.setenv("TGAGENT_ALLOW_PRIVATE_NET", "1")
    mod._guard_url({"url": "http://127.0.0.1:8080/mcp"})  # tidak raise
    monkeypatch.delenv("TGAGENT_ALLOW_PRIVATE_NET", raising=False)
    # command stdio bukan URL: guard tidak ikut campur
    mod._guard_url({"command": "npx", "args": ["-y", "server"]})
    mod._guard_url({})


def test_toolset_and_http_status_use_the_guard(monkeypatch):
    """Kedua jalur URL (bikin toolset & probe status HTTP) dijaga."""
    import asyncio

    from tgagent import policy

    monkeypatch.delenv("TGAGENT_ALLOW_PRIVATE_NET", raising=False)
    with pytest.raises(policy.PolicyError):
        mod._toolset("local", {"url": "http://127.0.0.1:9/mcp"})
    assert asyncio.run(mod._http_status({"url": "http://127.0.0.1:9/mcp"})) is None


def test_load_toolsets_skips_blocked_url(monkeypatch, caplog):
    """Satu entry yang diblokir dilewati; server lain tetap jalan."""
    monkeypatch.delenv("TGAGENT_ALLOW_PRIVATE_NET", raising=False)
    mod._write(
        {
            "mcpServers": {
                "internal": {"url": "http://192.168.1.10/mcp"},
                "public": {"url": "https://mcp.example.com/mcp"},
            }
        }
    )
    with caplog.at_level("WARNING"):
        names = [ts.wrapped.id for ts in mod.load_toolsets()]
    assert names == ["public"]
    assert "internal" in caplog.text


async def test_mcp_test_error_never_echoes_the_token(monkeypatch):
    """Audit 2026-12-18: pesan galat klien MCP dikirim ke chat tanpa sensor,
    padahal klien bisa menggemakan header Authorization."""
    from tgagent import mcp

    token = "ghp_SECRETTOKEN_abcdefghijklmnop"
    monkeypatch.setenv("MCP_FOO_TOKEN", token)
    monkeypatch.setattr(mcp, "servers", lambda: {"foo": {"url": "https://foo.example/mcp"}})

    def boom(name, entry):
        raise RuntimeError(f"HTTP 401: Bad credentials (Authorization: Bearer {token})")

    monkeypatch.setattr(mcp, "_toolset", boom)
    monkeypatch.setattr(mcp, "_http_status", _no_status)

    out = await mcp._test("foo")

    assert out.startswith("ERROR")
    assert token not in out and "***" in out


async def _no_status(entry):
    return None
