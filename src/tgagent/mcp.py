"""Token-driven MCP server loading for the Telegram agent.

Reads ~/.tgagent/mcp.json (standard `mcpServers` shape, same as Claude Desktop /
Cursor) and turns each enabled entry into a prefixed pydantic-ai MCPToolset.
Tokens stay in ~/.tgagent/.env and are expanded from ${VAR} placeholders, so
the config file itself never contains a secret.

Use: from tgagent.mcp import load_toolsets
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic_ai.mcp import load_mcp_toolsets

from tgagent.paths import HOME

MCP_CONFIG = HOME / "mcp.json"


def config_path() -> "Path":
    return MCP_CONFIG


def available() -> bool:
    """True when a config file exists and has at least one server entry."""
    try:
        data = json.loads(MCP_CONFIG.read_text())
        return bool(data.get("mcpServers"))
    except (OSError, ValueError, AttributeError):
        return False


def load_toolsets() -> list:
    """Return MCPToolsets for every entry in ~/.tgagent/mcp.json.

    Missing config, bad JSON or a misconfigured server never crashes the agent:
    MCP is opt-in. A broken entry is skipped so healthy servers still load.
    """
    if not MCP_CONFIG.exists():
        return []
    try:
        return list(load_mcp_toolsets(MCP_CONFIG))
    except Exception as exc:  # noqa: BLE001 - MCP must never take down the bot
        import logging
        logging.getLogger("tgagent.mcp").warning("skip MCP config: %s", exc)
        return []
