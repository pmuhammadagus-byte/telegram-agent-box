"""MCP connectors end to end: /mcp add -> token kept out of config -> agent
calls the server's tools on the next message, against a real local MCP server."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tgagent import mcp, paths

FIXTURE = Path(__file__).with_name("mcp_fixture_server.py")


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp, "MCP_CONFIG", tmp_path / "mcp.json")
    monkeypatch.setattr(paths, "ENV", tmp_path / ".env")
    for k in list(os.environ):
        if k.startswith("MCP_") and k.endswith("_TOKEN"):
            monkeypatch.delenv(k)
    # Fixture server-nya jalan di 127.0.0.1: guard anti-SSRF URL MCP (R-8)
    # harus dimatikan di sini; tes guard-nya sendiri ada di tests/test_mcp.py.
    monkeypatch.setenv("TGAGENT_ALLOW_PRIVATE_NET", "1")
    yield


@pytest.fixture(scope="module")
def server_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, str(FIXTURE), str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}/mcp"
    proc.terminate()
    proc.wait(5)


def test_add_keeps_token_out_of_config(tmp_path):
    assert mcp.add("Notion", "https://mcp.example.com/mcp", "sekret-123") == "added notion"
    cfg = (tmp_path / "mcp.json").read_text()
    assert "sekret-123" not in cfg
    assert json.loads(cfg)["mcpServers"]["notion"]["headers"] == {
        "Authorization": "Bearer ${MCP_NOTION_TOKEN}"
    }
    env = (tmp_path / ".env").read_text()
    assert "MCP_NOTION_TOKEN=sekret-123" in env
    assert oct((tmp_path / ".env").stat().st_mode & 0o777) == "0o600"
    assert "sekret" not in mcp.describe()


def test_add_custom_header_and_no_token(tmp_path):
    mcp.add("crm", "https://crm.example.com/mcp", "k1", header="X-API-Key")
    mcp.add("open", "https://open.example.com/sse")
    s = mcp.servers()
    assert s["crm"]["headers"] == {"X-API-Key": "${MCP_CRM_TOKEN}"}
    assert "headers" not in s["open"]


def test_add_rejects_bad_input():
    with pytest.raises(ValueError):
        mcp.add("1bad", "https://x.example.com")
    with pytest.raises(ValueError):
        mcp.add("ok", "ftp://x.example.com")


def test_update_replaces_token_and_remove_cleans_up(tmp_path):
    mcp.add("gh", "https://gh.example.com/mcp", "old")
    assert mcp.add("gh", "https://gh.example.com/mcp", "new") == "updated gh"
    env = (tmp_path / ".env").read_text()
    assert "old" not in env and env.count("MCP_GH_TOKEN=") == 1
    assert mcp.remove("gh") is True
    assert "MCP_GH_TOKEN" not in (tmp_path / ".env").read_text()
    assert mcp.servers() == {}
    assert mcp.remove("gh") is False


def test_broken_entry_does_not_hide_healthy_ones(tmp_path, monkeypatch):
    (tmp_path / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "broken": {
                        "url": "https://a.example.com",
                        "headers": {"Authorization": "Bearer ${NOPE_UNSET_X}"},
                    },
                    "fine": {"url": "https://b.example.com/mcp"},
                    "junk": {"nothing": 1},
                }
            }
        )
    )
    monkeypatch.delenv("NOPE_UNSET_X", raising=False)
    sets = mcp.load_toolsets()
    assert [s.prefix for s in sets] == ["fine"]


async def test_connect_and_list_tools(server_url):
    mcp.add("demo", server_url, "test-token")
    out = await mcp.test("demo")
    assert out.startswith("OK demo: 2 tools")
    assert "demo_add" in out and "demo_greet" in out


async def test_wrong_token_reports_error(server_url):
    mcp.add("demo", server_url, "wrong-token")
    assert (await mcp.test("demo")).startswith("ERROR: demo gagal konek")
    assert (await mcp.test("missing")).startswith("ERROR")


async def test_agent_uses_new_connector_without_restart(server_url, monkeypatch):
    """Built agent first, connector added after: next run must see its tools."""
    from pydantic_ai import Agent
    from pydantic_ai.messages import (
        ModelResponse,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
    )
    from pydantic_ai.models.function import FunctionModel

    import tgagent.agent as agent_mod

    seen_tools = []

    def model(messages, info):
        seen_tools.append(sorted(t.name for t in info.function_tools))
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if returns:
            return ModelResponse(parts=[TextPart(f"hasil: {returns[-1].content}")])
        if "demo_add" in seen_tools[-1]:
            return ModelResponse(parts=[ToolCallPart("demo_add", {"a": 2, "b": 3})])
        return ModelResponse(parts=[TextPart("tidak ada tool")])

    monkeypatch.setattr(agent_mod, "_agent", Agent(FunctionModel(model)))
    assert await agent_mod.run_agent("2+3?") == "tidak ada tool"
    mcp.add("demo", server_url, "test-token")
    assert await agent_mod.run_agent("2+3?") == "hasil: 5"


async def test_dead_connector_falls_back(monkeypatch):
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    import tgagent.agent as agent_mod

    mcp.add("dead", "http://127.0.0.1:9/mcp")
    monkeypatch.setattr(
        agent_mod,
        "_agent",
        Agent(FunctionModel(lambda m, i: ModelResponse(parts=[TextPart("jawab")]))),
    )
    out = await agent_mod.run_agent("halo")
    assert out.startswith("jawab") and "konektor MCP gagal" in out
