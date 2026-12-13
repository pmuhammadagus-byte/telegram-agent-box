"""MCP connectors: add a server with a URL and a token, use its tools at once.

Config lives in ~/.tgagent/mcp.json (standard `mcpServers` shape, same as
Claude Desktop / Cursor, so hand-written entries incl. stdio `command` still
work). Tokens never go into that file: `add()` stores them in ~/.tgagent/.env
(chmod 600) as MCP_<NAME>_TOKEN and the config references ${MCP_<NAME>_TOKEN}.

Every server is loaded on its own, so one broken entry (missing token, bad
URL) never hides the healthy ones, and nothing here can crash the bot.

Use: from tgagent import mcp; mcp.add("notion", url, token); mcp.load_toolsets()
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from tgagent import paths
from tgagent.paths import HOME

logger = logging.getLogger("tgagent.mcp")

MCP_CONFIG = HOME / "mcp.json"
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
TEST_TIMEOUT_S = 20


def config_path() -> Path:
    return MCP_CONFIG


def token_var(name: str) -> str:
    return f"MCP_{name.upper()}_TOKEN"


def _read() -> dict:
    try:
        data = json.loads(MCP_CONFIG.read_text())
    except (OSError, ValueError):
        return {"mcpServers": {}}
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
        return {"mcpServers": {}}
    return data


def _write(data: dict) -> None:
    MCP_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    MCP_CONFIG.write_text(json.dumps(data, indent=2) + "\n")


def servers() -> dict[str, dict]:
    return dict(_read()["mcpServers"])


def available() -> bool:
    """True when the config has at least one server entry."""
    return bool(servers())


# ---- .env handling (tokens) -------------------------------------------------

def _env_lines() -> list[str]:
    try:
        return paths.ENV.read_text().splitlines()
    except OSError:
        return []


def load_env_file() -> None:
    """Load ~/.tgagent/.env into os.environ (existing env wins).

    Called before expanding ${...} references so tokens survive a restart
    even when this module is imported before config.py runs load_dotenv.
    Without this, a restarted sandbox silently lost every MCP token and
    the bot concluded the connector/repo did not exist."""
    for ln in _env_lines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        key, _, value = ln.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _write_env(lines: list[str]) -> None:
    """Atomically rewrite ~/.tgagent/.env with owner-only permissions."""
    paths.ENV.parent.mkdir(parents=True, exist_ok=True)
    tmp = paths.ENV.with_suffix(".env.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, ("\n".join(lines) + ("\n" if lines else "")).encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, paths.ENV)
    try:
        os.chmod(paths.ENV, 0o600)
    except OSError:
        pass


def set_env(key: str, value: str) -> None:
    """Add or replace KEY=value in ~/.tgagent/.env, owner-only permissions."""
    if "\n" in value or "\r" in value:
        raise ValueError("nilai secret tidak boleh mengandung newline")
    lines = [ln for ln in _env_lines() if not ln.strip().startswith(f"{key}=")]
    lines.append(f"{key}={value}")
    _write_env(lines)
    os.environ[key] = value


def unset_env(key: str) -> None:
    lines = [ln for ln in _env_lines() if not ln.strip().startswith(f"{key}=")]
    if paths.ENV.exists():
        _write_env(lines)
    os.environ.pop(key, None)


# ---- add / remove -----------------------------------------------------------

def add(name: str, url: str, token: str = "", header: str = "Authorization") -> str:
    """Register an HTTP/SSE MCP server. Returns a short status line.

    token: sent as "Bearer <token>" in `header` (Authorization by default). For
    servers that want a raw key header (e.g. X-API-Key) pass header="X-API-Key".
    An empty token reuses MCP_<NAME>_TOKEN already present in ~/.tgagent/.env
    (the recommended path: the token never travels through the chat).
    """
    name = name.strip().lower().replace("-", "_")
    if not NAME_RE.match(name):
        raise ValueError("nama harus huruf kecil/angka/underscore, diawali huruf (mis. notion, my_crm)")
    url = url.strip()
    if not url.startswith(("https://", "http://")):
        raise ValueError("URL harus diawali https:// atau http://")
    entry: dict = {"url": url}
    var = token_var(name)
    if token:
        set_env(var, token.strip())
    if token or os.environ.get(var):
        value = f"Bearer ${{{var}}}" if header.lower() == "authorization" else f"${{{var}}}"
        entry["headers"] = {header: value}
    data = _read()
    existed = name in data["mcpServers"]
    data["mcpServers"][name] = entry
    _write(data)
    return f"{'updated' if existed else 'added'} {name}"


def remove(name: str) -> bool:
    data = _read()
    if name not in data["mcpServers"]:
        return False
    del data["mcpServers"][name]
    _write(data)
    unset_env(token_var(name))
    return True


# ---- loading ----------------------------------------------------------------

def _expand(value):
    if isinstance(value, str):
        def sub(m: re.Match) -> str:
            var, default = m.group(1), m.group(2)
            if var in os.environ:
                return os.environ[var]
            if default is not None:
                return default
            raise ValueError(f"env {var} belum diisi")
        return _VAR_RE.sub(sub, value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def _toolset(name: str, entry: dict):
    from pydantic_ai.mcp import MCPToolset

    entry = _expand(entry)
    if "command" in entry:
        from fastmcp.client.transports import StdioTransport

        transport = StdioTransport(
            command=entry["command"], args=list(entry.get("args") or []),
            env=entry.get("env"), cwd=entry.get("cwd"),
        )
        return MCPToolset(transport, id=name).prefixed(name)
    if "url" in entry:
        return MCPToolset(entry["url"], id=name, headers=entry.get("headers")).prefixed(name)
    raise ValueError("entry needs `url` or `command`")


def auth_hint(message: str) -> str:
    """Plain-language next step when a connector rejects its token.

    Never asks for a token in chat: re-auth happens by writing the secret
    into ~/.tgagent/.env on the machine (or the host's secret store)."""
    low = message.lower()
    if any(s in low for s in ("401", "403", "unauthorized", "forbidden",
                              "expired", "invalid token", "bad credentials")):
        return (" Token kemungkinan kedaluwarsa / tidak punya akses ke "
                "resource ini (mis. repo private baru). Perbarui secret di "
                "~/.tgagent/.env di mesin (chmod 600) atau secret store host, "
                "lalu /mcp test lagi. JANGAN kirim token lewat chat.")
    return ""


def load_toolsets() -> list:
    """One prefixed toolset per healthy-looking entry; broken entries are skipped."""
    load_env_file()
    out = []
    for name, entry in servers().items():
        if not isinstance(entry, dict) or entry.get("disabled"):
            continue
        try:
            out.append(_toolset(name, entry))
        except Exception as exc:  # noqa: BLE001 - MCP must never take down the bot
            logger.warning("skip MCP server %s: %s", name, exc)
    return out


def _mask_url(url: str) -> str:
    return re.sub(r"(token|key|secret)=[^&]+", r"\1=***", url, flags=re.I)


def describe() -> str:
    rows = []
    for name, entry in servers().items():
        target = entry.get("url") or f"command: {entry.get('command')}"
        auth = "token" if entry.get("headers") or entry.get("env") else "tanpa token"
        rows.append(f"{name}: {_mask_url(str(target))} ({auth})")
    return "\n".join(rows)


async def test(name: str) -> str:
    """Connect to one server and list its tools. Never raises."""
    import asyncio

    load_env_file()
    entry = servers().get(name)
    if entry is None:
        return f"ERROR: server {name} tidak ada"
    try:
        ts = _toolset(name, entry)
        inner = ts.wrapped

        async def _list():
            async with inner:
                return await inner.list_tools()

        tools = await asyncio.wait_for(_list(), TEST_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc) or type(exc).__name__
        return f"ERROR: {name} gagal konek: {msg[:300]}{auth_hint(msg)}"
    names = [f"{name}_{t.name}" for t in tools]
    shown = ", ".join(names[:15]) + (f", +{len(names) - 15} lagi" if len(names) > 15 else "")
    return f"OK {name}: {len(names)} tools ({shown})"
