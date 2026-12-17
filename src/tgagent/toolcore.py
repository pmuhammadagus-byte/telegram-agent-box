"""Bagian bersama decorator tool: audit, pemotongan keluaran, token GitHub.

Modul ini harus tetap menjadi **daun**: ia tidak boleh mengimpor
`tgagent.tools` (dan tidak ada modul tgagent lain di dalamnya) supaya
`import tgagent.assistant_tools` atau `import tgagent.viktor_tools` bisa menjadi
impor pertama di interpreter baru. Sebelumnya helper ini tinggal di `tools.py`,
sementara `tools.py` sendiri mengimpor kedua modul itu di bagian bawah berkas,
sehingga impor dari arah sebaliknya berakhir pada modul yang baru setengah
selesai dimuat:
`AttributeError: partially initialized module 'tgagent.assistant_tools'`.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Awaitable, Callable
from functools import wraps

from tgagent import humanize, loopguard, policy, runtime

# Batas panjang keluaran tool yang dikirim ke model (byte/karakter).
OUT_MAX = 8000

# Nama variabel token GitHub yang dikenali bot, sesuai urutan bacaan skills.py
# (dipakai juga oleh tools.github_api dan reduksi rahasia di _logged).
GITHUB_TOKEN_VARS = ("GITHUB_TOKEN", "MCP_GITHUB_TOKEN", "GITHUB_MCP_TOKEN")


def github_token() -> tuple[str, str]:
    """(variable name, token). Re-reads ~/.tgagent/.env so a token the owner
    just set with `tgagent secret` works on the next message."""
    from tgagent import mcp

    mcp.load_env_file()
    for var in GITHUB_TOKEN_VARS:
        val = os.environ.get(var, "").strip()
        if val:
            return var, val
    return "", ""


_STATUS = re.compile(r"^(?:ERROR: [^\n]*\n)?status=(\d{3})\b")


def _outcome(out) -> str:
    """What the audit log records: 'ok' only when the tool really succeeded.
    A returned 'ERROR: ...' or an HTTP status outside 2xx/3xx is not ok, even
    though the tool itself ran without raising."""
    s = out if isinstance(out, str) else ""
    m = _STATUS.match(s)
    if m and not 200 <= int(m.group(1)) < 400:
        return f"http {m.group(1)}"
    if s.lstrip().startswith("ERROR"):
        # Penolakan pemilik disengaja, bukan kegagalan teknis: kalau dicatat
        # sebagai error, self-review akan melaporkan tool bawaan "gagal
        # berulang" hanya karena pemilik beberapa kali menekan Tolak.
        first = s.strip().splitlines()[0][7:].strip()
        if first.startswith(("Pemilik menolak", "Ditolak pemilik")):
            return "ditolak: " + first[:200]
        return "error: " + first[:200]
    return "ok"


def _trim(s: str, limit: int = OUT_MAX) -> str:
    if len(s) <= limit:
        return s
    head = s[: limit // 2]
    tail = s[-(limit // 2) :]
    return f"{head}\n...<{len(s) - limit} chars trimmed>...\n{tail}"


def _logged(name: str):
    """Audit every tool call without repeating the boilerplate 9 times."""

    def deco(fn: Callable[..., Awaitable[str]]):
        @wraps(fn)
        async def wrapper(**kwargs):
            t0 = time.monotonic()
            # The token is machine-owned, never a tool argument. Redact at the
            # outer boundary too: callbacks and audit arguments can echo it.
            secrets = ()
            if name == "github_api":
                github_token()  # refresh rotated tokens before taking the snapshot
                secrets = tuple(
                    os.environ.get(v, "").strip()
                    for v in GITHUB_TOKEN_VARS
                    if os.environ.get(v, "").strip()
                )

            def safe(value):
                text = str(value)
                for secret in secrets:
                    text = text.replace(secret, "***")
                return text

            audit_args = {k: safe(v) for k, v in kwargs.items()} if secrets else kwargs
            turn = runtime.current.get()
            # Pagar anti-loop: panggilan yang sama berulang tidak dijalankan dan
            # tidak menghabiskan satu permintaan ke model (audit + catatan
            # progres ditulis oleh loopguard.guard).
            stop = loopguard.guard(name, audit_args)
            if stop:
                return f"ERROR: {stop}"
            if turn is not None:
                # Catatan progres untuk pemilik, bukan untuk mesin: kalimat
                # Indonesia tanpa nama tool/parameter (16 Des: "github_api
                # /repos/..." pernah bocor ke chat; lihat humanize).
                turn.steps.append(humanize.step(name, kwargs))
            try:
                out = await fn(**kwargs)
                if secrets:
                    out = safe(out)
                policy.audit(name, audit_args, _outcome(out), int((time.monotonic() - t0) * 1000))
                return out
            except policy.PolicyError as e:
                policy.audit(
                    name, audit_args, f"blocked: {safe(e)}", int((time.monotonic() - t0) * 1000)
                )
                return f"ERROR: {safe(e)}"
            except Exception as e:  # noqa: BLE001 - tool apa pun boleh gagal: jadi pesan ERROR + baris audit
                policy.audit(
                    name, audit_args, f"error: {safe(e)}", int((time.monotonic() - t0) * 1000)
                )
                return f"ERROR: {type(e).__name__}: {safe(e)}"

        return wrapper

    return deco
