"""MCP connectors: add a server with a URL and a token, use its tools at once.

Config lives in ~/.tgagent/mcp.json (standard `mcpServers` shape, same as
Claude Desktop / Cursor, so hand-written entries incl. stdio `command` still
work). Tokens never go into that file: `add()` stores them in ~/.tgagent/.env
(chmod 600) as MCP_<NAME>_TOKEN and the config references ${MCP_<NAME>_TOKEN}.

Every server is loaded on its own, so one broken entry (missing token, bad
URL) never hides the healthy ones, and nothing here can crash the bot.

Use: from tgagent import mcp; mcp.add("notion", url, auth=True); mcp.load_toolsets()
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from pathlib import Path

from tgagent import paths, policy
from tgagent.paths import HOME

logger = logging.getLogger("tgagent.mcp")

MCP_CONFIG = HOME / "mcp.json"
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
TEST_TIMEOUT_S = 20

# Satu sumber pesan penolakan mutasi config lewat chat: dipakai bot.py,
# viktor_tools.mcp_remove, dan pesan bantuan lain. Ubah teksnya di sini saja.
MCP_TERMINAL_ONLY = (
    "Konfigurasi MCP hanya lewat terminal: edit ~/.tgagent/mcp.json "
    "(format mcpServers standar) + tgagent secret MCP_<NAMA>_TOKEN, "
    "lalu restart service. /mcp list dan /mcp test tetap bisa di chat."
)


class McpConfigError(ValueError):
    """mcp.json tidak bisa dibaca atau isinya bukan bentuk yang benar.

    Sengaja keras, bukan diam-diam dianggap kosong: config rusak yang terbaca
    sebagai kosong membuat semua konektor hilang tanpa jejak, dan `add`
    berikutnya menimpa isi file itu. ValueError supaya pemanggil yang sudah
    menangani input salah (mis. config rusak) ikut menampilkannya.
    """


def config_path() -> Path:
    return MCP_CONFIG


def token_var(name: str) -> str:
    return f"MCP_{name.upper()}_TOKEN"


def _read() -> dict:
    """The config, or an empty one when the file does not exist yet.

    A file that exists but cannot be read or parsed raises McpConfigError: it
    used to read as empty, which hid every connector and let the next write
    replace the whole file."""
    try:
        raw = MCP_CONFIG.read_text()
    except FileNotFoundError:
        return {"mcpServers": {}}
    except OSError as exc:
        raise McpConfigError(
            f"tidak bisa membaca {MCP_CONFIG}: {exc.strerror or exc}. "
            "Perbaiki izin filenya (chmod 600) lalu coba lagi; file tidak diubah."
        ) from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise McpConfigError(
            f"{MCP_CONFIG} bukan JSON yang sah ({exc}). File itu TIDAK diubah dan "
            "konektor tidak dimuat; perbaiki isinya lewat terminal (format mcpServers standar) lalu restart service."
        ) from exc
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
        raise McpConfigError(
            f'{MCP_CONFIG} harus objek JSON dengan kunci "mcpServers" berisi objek. '
            "File itu TIDAK diubah; perbaiki isinya dulu."
        )
    return data


def _write(data: dict) -> None:
    """Atomically replace mcp.json, like the .env writer.

    A plain write_text truncated the file first: a crash (or a full disk) in
    between left an empty config, which read as "no connectors" and lost every
    entry. Write a temp file, fsync it, then rename over the real one."""
    MCP_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = MCP_CONFIG.with_name(MCP_CONFIG.name + ".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (json.dumps(data, indent=2) + "\n").encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, MCP_CONFIG)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()  # jangan tinggalkan file sementara
        raise
    try:
        os.chmod(MCP_CONFIG, 0o600)
    except OSError:
        pass


_warned: str = ""


def _warn_once(message: str) -> None:
    """Log a broken config loudly, but not on every single turn."""
    global _warned
    if message != _warned:
        _warned = message
        logger.error("MCP config rusak: %s", message)


def servers() -> dict[str, dict]:
    """Configured servers. Raises McpConfigError when the file is unreadable."""
    return dict(_read()["mcpServers"])


def servers_or_error() -> tuple[dict[str, dict], str | None]:
    """The configured servers plus a plain reason when the file is unreadable.

    A broken mcp.json used to raise out of the turn (agent.py took the server
    list outside its error handling), so every reply came back as a model/API
    key error while the real problem was the connector file.
    """
    try:
        return servers(), None
    except McpConfigError as exc:
        _warn_once(str(exc))
        return {}, str(exc)


def available() -> bool:
    """True when the config has at least one server entry."""
    try:
        return bool(servers())
    except McpConfigError as exc:
        _warn_once(str(exc))
        return False


# ---- .env handling (tokens) -------------------------------------------------


def _env_lines() -> list[str]:
    try:
        return paths.ENV.read_text().splitlines()
    except OSError:
        return []


# Kunci proses-kritis: isinya mengubah cara Python/proses anak berjalan
# (library yang dimuat, modul yang dicari, printf format `%s`), jadi tidak perlu
# diambil dari file konfigurasi yang isinya token. Denylist, bukan allowlist,
# supaya nama token baru tetap langsung terbaca di turn berikutnya.
PROCESS_KEYS = frozenset(
    {
        "PATH",
        "HOME",
        "SHELL",
        "IFS",
        "BASH_ENV",
        "ENV",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONEXECUTABLE",
        "PERL5OPT",
        "NODE_OPTIONS",
    }
)

# Kunci yang nilainya datang dari ~/.tgagent/.env (dibaca modul ini atau
# ditulis `set_env`). Hanya kunci ini yang boleh ditimpa file pada turn
# berikutnya; kunci dari systemd/host tetap menang.
_from_env_file: set[str] = set()


def load_env_file() -> None:
    """Load ~/.tgagent/.env into os.environ; for its own keys the file wins.

    Called on every turn (load_toolsets) and by /mcp test, so a token the
    owner rotates in the file is used on the next message, without a restart.
    With setdefault the stale value loaded at startup kept winning, so an
    expired token stayed in use even after the file was fixed.

    Yang tidak dilakukan: menimpa variabel yang disetel systemd/host (mis.
    PROXY, TGAGENT_* atau HOME) dan mengambil kunci proses-kritis seperti
    PATH/LD_PRELOAD dari file. Dulu file menang atas semuanya, jadi satu baris
    di ~/.tgagent/.env bisa mengubah lingkungan seluruh proses.
    """
    for ln in _env_lines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        key, _, value = ln.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if not key or key in PROCESS_KEYS:
            continue
        if key in os.environ and key not in _from_env_file:
            continue  # disetel systemd/host: jangan disentuh
        os.environ[key] = value.strip().strip("\"'")
        _from_env_file.add(key)


def _write_env(lines: list[str]) -> None:
    """Atomically rewrite ~/.tgagent/.env with owner-only permissions.

    Nama file sementara dulu dibuat lewat `with_suffix(".env.tmp")`, yang untuk
    `~/.tgagent/.env` menghasilkan `.env.env.tmp`: nama menyesatkan, dan file itu
    tidak pernah dibersihkan kalau penulisan gagal — padahal isinya seluruh
    token. Sekarang namanya `.env.tmp` (satu folder dengan `.env`, syarat
    os.replace) dan file sementara selalu dihapus saat penulisan gagal.
    """
    paths.ENV.parent.mkdir(parents=True, exist_ok=True)
    tmp = paths.ENV.with_name(paths.ENV.name + ".tmp")
    try:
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
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def set_env(key: str, value: str) -> None:
    """Add or replace KEY=value in ~/.tgagent/.env, owner-only permissions."""
    if "\n" in value or "\r" in value:
        raise ValueError("nilai secret tidak boleh mengandung newline")
    lines = [ln for ln in _env_lines() if not ln.strip().startswith(f"{key}=")]
    lines.append(f"{key}={value}")
    _write_env(lines)
    os.environ[key] = value
    _from_env_file.add(key)


def unset_env(key: str) -> None:
    lines = [ln for ln in _env_lines() if not ln.strip().startswith(f"{key}=")]
    if paths.ENV.exists():
        _write_env(lines)
    os.environ.pop(key, None)
    _from_env_file.discard(key)


# ---- add / remove -----------------------------------------------------------


def add(
    name: str, url: str, token: str = "", header: str = "Authorization", auth: bool = False
) -> str:
    """Register an HTTP/SSE MCP server. Returns a short status line.

    token: sent as "Bearer <token>" in `header` (Authorization by default). For
    servers that want a raw key header (e.g. X-API-Key) pass header="X-API-Key".
    auth: reference MCP_<NAME>_TOKEN without a token value, for a secret the
    owner sets on the machine (tgagent secret). The bot never passes a token.
    Without auth, a MCP_<NAME>_TOKEN already present in ~/.tgagent/.env is
    picked up too.
    """
    name = name.strip().lower().replace("-", "_")
    if not NAME_RE.match(name):
        raise ValueError(
            "nama harus huruf kecil/angka/underscore, diawali huruf (mis. notion, my_crm)"
        )
    url = url.strip()
    if not url.startswith(("https://", "http://")):
        raise ValueError("URL harus diawali https:// atau http://")
    entry: dict = {"url": url}
    var = token_var(name)
    if token:
        set_env(var, token.strip())
    if token or auth or os.environ.get(var):
        value = f"Bearer ${{{var}}}" if header.lower() == "authorization" else f"${{{var}}}"
        entry["headers"] = {header: value}
    data = _read()
    existed = name in data["mcpServers"]
    data["mcpServers"][name] = entry
    _write(data)
    return f"{'updated' if existed else 'added'} {name}"


def has_secret(name: str) -> bool:
    """True when MCP_<NAME>_TOKEN is set (in .env or the environment)."""
    load_env_file()
    return bool(os.environ.get(token_var(name), "").strip())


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


def _guard_url(entry: dict) -> None:
    """URL MCP melewati guard anti-SSRF yang sama dengan tool web.

    mcp.json bisa memuat URL apa pun (mis. http://127.0.0.1:8080 atau metadata
    cloud). Sebelum ini jalur URL MCP tidak lewat `policy.check_url`, padahal
    konektor itu mengirim permintaan keluar dari proses bot: satu entry di
    config cukup untuk menembus jaringan privat tanpa lewat guard mana pun.
    Pemanggil menangkap PolicyError (server itu dilewati, bukan crash).
    """
    url = entry.get("url")
    if url:
        policy.check_url(str(url))


def _toolset(name: str, entry: dict):
    from pydantic_ai.mcp import MCPToolset

    from tgagent import loopguard

    entry = _expand(entry)
    _guard_url(entry)
    if "command" in entry:
        from fastmcp.client.transports import StdioTransport

        transport = StdioTransport(
            command=entry["command"],
            args=list(entry.get("args") or []),
            env=entry.get("env"),
            cwd=entry.get("cwd"),
        )
        return loopguard.guard_toolset(MCPToolset(transport, id=name).prefixed(name))
    if "url" in entry:
        return loopguard.guard_toolset(
            MCPToolset(entry["url"], id=name, headers=entry.get("headers")).prefixed(name)
        )
    raise ValueError("entry needs `url` or `command`")


def _redact(text: str) -> str:
    """Sensor nilai rahasia yang dikenal sebelum teks keluar ke chat.

    Klien MCP bisa menggemakan header (mis. Authorization) di pesan galatnya.
    github_api sudah menyensor token di setiap teks yang keluar; jalur /mcp test
    belum, jadi satu galat dari server bisa membawa token ke Telegram.
    """
    for key, value in list(os.environ.items()):
        value = (value or "").strip()
        if len(value) < 8:
            continue
        if key.endswith(("_TOKEN", "_API_KEY", "_SECRET")) or key in (
            "GITHUB_TOKEN",
            "TELEGRAM_BOT_TOKEN",
        ):
            text = text.replace(value, "***")
    return text


def auth_hint(message: str) -> str:
    """Plain-language next step when a connector rejects its token.

    Never asks for a token in chat: re-auth happens by writing the secret
    into ~/.tgagent/.env on the machine (or the host's secret store)."""
    low = message.lower()
    if any(
        s in low
        for s in (
            "401",
            "403",
            "unauthorized",
            "forbidden",
            "expired",
            "invalid token",
            "bad credentials",
        )
    ):
        return (
            " Token kemungkinan kedaluwarsa / tidak punya akses ke "
            "resource ini (mis. repo private baru). Perbarui secret di "
            "~/.tgagent/.env di mesin (chmod 600) atau secret store host, "
            "lalu /mcp test lagi. JANGAN kirim token lewat chat."
        )
    return ""


def load_toolsets() -> list:
    """One prefixed toolset per healthy-looking entry; broken entries are skipped.

    A broken mcp.json is logged as an error (never silently treated as "no
    connectors"), but it still must not take the bot down."""
    load_env_file()
    out = []
    try:
        entries = servers()
    except McpConfigError as exc:
        _warn_once(str(exc))
        return []
    for name, entry in entries.items():
        if not isinstance(entry, dict) or entry.get("disabled"):
            continue
        try:
            out.append(_toolset(name, entry))
        except Exception as exc:  # noqa: BLE001 - MCP must never take down the bot
            logger.warning("skip MCP server %s: %s", name, exc)
    return out


def _mask_url(url: str) -> str:
    return re.sub(r"(token|key|secret)=[^&]+", r"\1=***", url, flags=re.IGNORECASE)


def describe() -> str:
    rows = []
    try:
        entries = servers()
    except McpConfigError as exc:
        return f"ERROR: {exc}"
    for name, entry in entries.items():
        target = entry.get("url") or f"command: {entry.get('command')}"
        auth = "token" if entry.get("headers") or entry.get("env") else "tanpa token"
        rows.append(f"{name}: {_mask_url(str(target))} ({auth})")
    return "\n".join(rows)


async def test(name: str) -> str:
    """Connect to one server and list its tools. Never raises. Each result is
    recorded by self_review: a connector that fails to connect repeatedly is
    flagged (and disabled automatically as a risky tool)."""
    from tgagent import self_review

    out = await _test(name)
    try:
        self_review.note_mcp_test(name, out.startswith("OK"))
    except Exception as e:  # noqa: BLE001 - self-review tidak boleh merusak /mcp test
        logger.debug("catat hasil tes MCP gagal: %s: %s", type(e).__name__, e)
    return out


async def _test(name: str) -> str:
    """The actual connect + list-tools probe (no self-review bookkeeping)."""
    import asyncio

    load_env_file()
    try:
        entry = servers().get(name)
    except McpConfigError as exc:
        return f"ERROR: {exc}"
    if entry is None:
        return f"ERROR: server {name} tidak ada"
    try:
        ts = _toolset(name, entry)
        inner = ts.wrapped

        async def _list():
            async with inner:
                return await inner.list_tools()

        tools = await asyncio.wait_for(_list(), TEST_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 - server MCP milik pengguna: galat apa pun jadi pesan status
        msg = str(exc) or type(exc).__name__
        status = await _http_status(entry)
        if status:
            msg = f"HTTP {status}: {msg}"
        # Sensor dulu, baru potong: memotong lebih dulu bisa menyisakan separuh token.
        msg = _redact(msg)
        return f"ERROR: {name} gagal konek: {msg[:300]}{auth_hint(msg)}"
    names = [f"{name}_{t.name}" for t in tools]
    shown = ", ".join(names[:15]) + (f", +{len(names) - 15} lagi" if len(names) > 15 else "")
    return f"OK {name}: {len(names)} tools ({shown})"


async def _http_status(entry: dict) -> str | None:
    """Status code of one MCP initialize call, so a rejected token shows up as
    401/403 instead of the client's generic "error response". Never raises."""
    try:
        import httpx

        e = _expand(entry)
        if "url" not in e:
            return None
        _guard_url(e)
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **(e.get("headers") or {}),
        }
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "tgagent-doctor", "version": "1"},
            },
        }
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(e["url"], headers=headers, json=body)
        if r.status_code < 400:
            return None
        # GitHub answers a malformed token with 400 + WWW-Authenticate invalid_token.
        if "invalid_token" in r.headers.get("www-authenticate", ""):
            return f"{r.status_code} invalid token"
        return str(r.status_code)
    except Exception:  # noqa: BLE001 - probe status HTTP best-effort: tanpa status lebih baik daripada gagal
        return None


async def check_all(timeout_s: float = TEST_TIMEOUT_S) -> list[tuple[bool, str, str]]:
    """(ok, label, detail) per configured connector, for `tgagent doctor`.
    Token values never appear in the output."""
    import asyncio

    out: list[tuple[bool, str, str]] = []
    try:
        entries = servers()
    except McpConfigError as exc:
        return [(False, "MCP config", f"ERROR: {exc}")]
    for name, entry in entries.items():
        if not isinstance(entry, dict) or entry.get("disabled"):
            continue
        try:
            msg = await asyncio.wait_for(test(name), timeout_s + 5)
        except Exception as exc:  # noqa: BLE001 - satu konektor rusak tidak boleh menggagalkan cek konektor lain
            msg = f"ERROR: {name} gagal konek: {type(exc).__name__}"
        out.append((msg.startswith("OK"), f"MCP {name}", msg))
    return out
