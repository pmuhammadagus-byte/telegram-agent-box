"""Self-review: agent memeriksa komposisinya sendiri dan memperkuatnya.

Setiap kali ada "komposisi" baru masuk sistem — tool dinamis lewat add_tool,
konektor MCP baru, skill terpasang, isi .env berubah, error yang berulang, atau
secara periodik — satu siklus review dijalankan:

    periksa (kumpulkan temuan berperingkat) -> tingkatkan (perbaikan aman
    diterapkan langsung) -> daur ulang (putar audit.log yang gendut, sarankan
    pembersihan artefak usang, catat tool/konektor yang gagal berulang).

Perbaikan aman: chmod 600 .env, karantina tool dinamis berisiko, nonaktifkan
konektor MCP yang gagal konek berulang, hapus memori duplikat, putar audit.log.
Perubahan berisiko (edit kode, apa pun di luar ~/.tgagent) TIDAK pernah
diterapkan otomatis: jadi temuan laporan untuk pemilik.

Gate keamanan: reviewer tidak pernah menyentuh kode paketnya sendiri dan tidak
pernah menonaktifkan fitur keamanan yang ada (approval add_tool, anti-SSRF,
lock single-instance, rate-limit /auth, audit log). Setiap aksi dicatat ke
audit.log lewat policy.audit().

Toggle: SELF_REVIEW=1 (default) / SELF_REVIEW=0 di .env, interval via
SELF_REVIEW_INTERVAL_H (jam, default 6).
"""

from __future__ import annotations

import asyncio
import ast
import contextlib
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from tgagent import memory, mcp, paths, policy, store

logger = logging.getLogger(__name__)

# Path DB di level modul supaya test bisa mengarahkannya ke tmp_path.
DB = paths.DB

AUDIT_MAX_BYTES = 5 * 1024 * 1024
UPLOAD_MAX_AGE_DAYS = 14
REPEAT_MIN = 3  # kegagalan konek berturut-turut sebelum konektor dinonaktifkan
NOTIFY_COOLDOWN_S = 24 * 3600
MIN_GAP_S = 300  # jeda minimal antar review event-driven (anti spam)
STARTUP_DELAY_S = 90

# Kode paket ini sendiri tidak boleh disentuh reviewer (gate).
PACKAGE_DIR = Path(__file__).resolve().parent

EVENT_KINDS = ("tool_added", "mcp_changed", "skill_added", "error", "config_changed")


def enabled() -> bool:
    return os.getenv("SELF_REVIEW", "1").strip().lower() not in ("0", "false", "no")


def _interval_h() -> int:
    try:
        return max(1, int(os.getenv("SELF_REVIEW_INTERVAL_H", "6") or 6))
    except ValueError:
        return 6


@dataclass
class Finding:
    kind: str
    severity: str  # "safe" (boleh diterapkan otomatis) | "warn" | "critical"
    detail: str  # teks Indonesia untuk laporan pemilik
    fix: "callable" | None = None  # dijalankan hanya untuk severity "safe"
    path: Path | None = None  # diperiksa gate sebelum fix dijalankan
    key: str = ""  # kunci dedupe notifikasi (default: kind)
    action: str = ""
    next_step: str = ""  # langkah konkret bagi pemilik (temuan pending)


# ---- state sqlite (satu file dengan store bot) ------------------------------


def _conn() -> sqlite3.Connection:
    paths.private_file(DB)
    c = sqlite3.connect(DB)
    c.execute(
        "CREATE TABLE IF NOT EXISTS self_review("
        " ts REAL, kind TEXT, severity TEXT, detail TEXT, action TEXT)"
    )
    c.execute("CREATE TABLE IF NOT EXISTS mcp_fails(name TEXT, ts REAL)")
    return c


@contextlib.contextmanager
def _db():
    """Koneksi yang selalu ditutup: `with _conn()` hanya mengurus transaksi."""
    c = _conn()
    try:
        with c:
            yield c
    finally:
        c.close()


def _record(kind: str, severity: str, detail: str, action: str = "") -> None:
    with _db() as c:
        c.execute(
            "INSERT INTO self_review VALUES (?,?,?,?,?)",
            (time.time(), kind, severity, detail[:500], action[:500]),
        )


def _last_env_hash() -> str:
    with _db() as c:
        row = c.execute(
            "SELECT detail FROM self_review WHERE kind='env_hash' ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        return row[0] if row else ""


def _like_literal(value: str) -> str:
    """Nilai untuk pola LIKE sebagai teks harfiah.

    Kunci temuan bisa memuat `_`/`%` (mis. `mcp_token:my_server` dari mcp.json
    atau `tool:cek_url` dari nama file tool). Tanpa escape, `_` cocok dengan
    karakter apa pun sehingga penemuan baru ikut ditahan "sudah pernah
    dilaporkan" dan pemilik tidak pernah diberi tahu.
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _notified_before(key: str) -> bool:
    """True kalau temuan dengan kunci yang sama sudah dilaporkan dalam 24 jam."""
    with _db() as c:
        row = c.execute(
            "SELECT 1 FROM self_review WHERE severity IN ('warn','critical') "
            "AND detail LIKE ? ESCAPE '\\' AND ts >= ? LIMIT 1",
            (f"[{_like_literal(key)}]%", time.time() - NOTIFY_COOLDOWN_S),
        ).fetchone()
        return row is not None


def _mcp_streak(name: str) -> int:
    with _db() as c:
        row = c.execute(
            "SELECT COUNT(*) FROM mcp_fails WHERE name=? AND ts >= ?",
            (name, time.time() - 7 * 24 * 3600),
        ).fetchone()
        return int(row[0]) if row else 0


def note_mcp_test(name: str, ok: bool) -> None:
    """Dipanggil mcp.test(): catat hasil konek per konektor (streak kegagalan)."""
    if not enabled():
        return
    try:
        with _db() as c:
            if ok:
                c.execute("DELETE FROM mcp_fails WHERE name=?", (name,))
            else:
                c.execute("INSERT INTO mcp_fails VALUES (?,?)", (name, time.time()))
    except Exception:  # noqa: BLE001 - self-review tidak boleh merusak /mcp test
        logger.exception("note_mcp_test failed")


# ---- gate --------------------------------------------------------------------


def gate_ok(p: Path | None) -> bool:
    """Hanya path di dalam TGAGENT_HOME, dan tidak pernah kode paket sendiri."""
    if p is None:
        return True
    try:
        p = Path(p).resolve()
        if p.is_relative_to(PACKAGE_DIR):
            return False  # jangan utak-atik kode sistem sendiri
        return p.is_relative_to(Path(paths.HOME).resolve())
    except OSError:
        return False


# ---- analisis ----------------------------------------------------------------


def _env_hash() -> str:
    try:
        return hashlib.sha256(Path(paths.ENV).read_bytes()).hexdigest()
    except OSError:
        return ""


def _audit_tail(n: int = 400) -> list[dict]:
    try:
        with Path(policy.AUDIT).open(encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _error_stats(rows: list[dict]) -> dict[str, list[int]]:
    """tool -> [errors, successes] dari tail audit.log."""
    stats: dict[str, list[int]] = {}
    for r in rows:
        tool = str(r.get("tool", ""))
        # "approval" bukan tool: barisnya hanya jejak permintaan/putusan
        # persetujuan, bukan keberhasilan atau kegagalan sebuah tool.
        if not tool or tool in ("self_review", "approval"):
            continue
        out = str(r.get("outcome", ""))
        st = stats.setdefault(tool, [0, 0])
        if out.startswith(("error:", "http ")):
            st[0] += 1
        elif out == "ok":
            st[1] += 1
    return stats


RISKY_MODULES = {"subprocess", "socket", "shutil", "ctypes", "pty", "signal"}
RISKY_CALLS = {"eval", "exec", "compile", "__import__", "system", "popen"}


def _tool_risk(src: str) -> str | None:
    """Kenapa sebuah tool dinamis berisiko jalan di proses bot (atau None)."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None  # load_dynamic_tools sudah menolak kode yang tak bisa di-parse
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
            bad = [x for x in names if x in RISKY_MODULES]
            if bad:
                return f"import {', '.join(bad)}"
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in RISKY_MODULES:
                return f"from {node.module} import ..."
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in RISKY_CALLS
        ):
            return f"panggilan {node.func.id}()"
    return None


def _norm_memory(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", "", text.lower()).split())


def _memory_dupes() -> list[tuple[int, int]]:
    """(uid, id) memori yang setelah normalisasi duplikat (yang lebih lama dipertahankan)."""
    dupes = []
    # Helper koneksi bersama (store._db): `with memory._conn()` dulu hanya
    # menutup transaksi, jadi koneksi ke store.db dibiarkan terbuka.
    with store._db() as c:
        memory._table(c)
        rows = c.execute("SELECT uid, id, text FROM memories ORDER BY id").fetchall()
    seen: set[tuple[int, str]] = set()
    for uid, mid, text in rows:
        key = (uid, _norm_memory(text))
        if key in seen:
            dupes.append((uid, mid))
        else:
            seen.add(key)
    return dupes


# ---- perbaikan aman ----------------------------------------------------------


def _harden_env(p: Path) -> str:
    from tgagent.config import _harden_env

    _harden_env(p)
    return "permission .env diperketat ke 600"


def _quarantine(name: str, reason: str) -> str:
    """Pindahkan tool dinamis berisiko ke TOOLS_DIR/quarantine (tidak dimuat)."""
    src = Path(paths.TOOLS_DIR) / f"{name}.py"
    if not src.exists():
        return ""
    dst_dir = Path(paths.TOOLS_DIR) / "quarantine"
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.py"
    src.rename(dst)
    dst.chmod(0o600)
    return (
        f"tool '{name}' dikarantina ({reason}) -> quarantine/{dst.name}; "
        "pulihkan dengan memindahkan file itu balik ke folder tools bila memang aman"
    )


def _disable_mcp(name: str, reason: str) -> str:
    data = mcp._read()
    entry = data["mcpServers"].get(name)
    if not isinstance(entry, dict) or entry.get("disabled"):
        return ""
    entry["disabled"] = True
    entry["disabled_reason"] = reason[:200]
    mcp._write(data)
    return (
        f"konektor '{name}' dinonaktifkan otomatis ({reason}); "
        "aktifkan lagi lewat terminal (edit ~/.tgagent/mcp.json, lalu restart) "
        "setelah token/URL diperbaiki"
    )


def _rotate_audit(p: Path) -> str:
    backup = p.with_name(p.name + ".1")
    backup.write_bytes(p.read_bytes())
    backup.chmod(0o600)
    p.unlink()
    p.touch(mode=0o600)
    return f"audit.log diputar ke {backup.name} (daur ulang log)"


# ---- pengumpulan temuan --------------------------------------------------------


def collect() -> list[Finding]:
    from tgagent.config import Settings

    s = Settings(validate=False)
    out: list[Finding] = []

    # .env permission
    env = Path(paths.ENV)
    if env.exists():
        mode = env.stat().st_mode & 0o777
        if mode & 0o077:
            out.append(
                Finding(
                    "env_perm",
                    "safe",
                    f"permission .env {oct(mode)} (harusnya 600)",
                    fix=lambda: _harden_env(env),
                    path=env,
                    key="env_perm",
                )
            )

    # konfigurasi akses
    if not s.ALLOWED_USER_IDS and not s.AUTH_CODE:
        out.append(
            Finding(
                "access_open",
                "critical",
                key="access_open",
                detail="ALLOWED_USER_IDS dan AUTH_CODE kosong: siapa pun yang pertama kirim "
                "pesan bisa jadi pemilik bot. Isi ALLOWED_USER_IDS dengan ID Telegram-mu di .env.",
                next_step="Di mesin bot: tambahkan ALLOWED_USER_IDS=<id Telegram-mu> ke "
                "~/.tgagent/.env, lalu restart bot. Jangan lewat chat.",
            )
        )
    elif s.AUTH_CODE and len(s.AUTH_CODE) < 8:
        out.append(
            Finding(
                "auth_weak",
                "warn",
                key="auth_weak",
                detail="AUTH_CODE pendek (<8 karakter); perpanjang di .env supaya tidak mudah ditebak.",
                next_step="Ganti dengan >=12 karakter acak di ~/.tgagent/.env, lalu restart bot.",
            )
        )
    if os.getenv("TGAGENT_ALLOW_PRIVATE_NET", "").lower() in ("1", "true", "yes"):
        out.append(
            Finding(
                "private_net",
                "warn",
                key="private_net",
                detail="TGAGENT_ALLOW_PRIVATE_NET aktif: guard anti-SSRF tool http/browser "
                "dimatikan. Matikan kalau tidak benar-benar perlu.",
                next_step="Hapus atau set TGAGENT_ALLOW_PRIVATE_NET=0 di ~/.tgagent/.env lalu "
                "restart, supaya proteksi SSRF aktif kembali.",
            )
        )

    # perubahan .env sejak review terakhir
    h = _env_hash()
    if h and _last_env_hash() and h != _last_env_hash():
        out.append(
            Finding(
                "config_changed",
                "warn",
                key=f"env:{h[:12]}",
                detail="Isi .env berubah sejak review terakhir; konfigurasi diperiksa ulang.",
                next_step="Kalau bukan kamu yang mengubah: periksa ~/.tgagent/.env dan baris "
                "terakhir audit.log.",
            )
        )

    # tool dinamis berisiko (jalan di proses bot, tidak di sandbox bwrap)
    tools_dir = Path(paths.TOOLS_DIR)
    if tools_dir.is_dir():
        for f in sorted(tools_dir.glob("*.py")):
            try:
                src = f.read_text()
            except OSError:
                continue
            risk = _tool_risk(src)
            if risk:
                out.append(
                    Finding(
                        "risky_tool",
                        "safe",
                        key=f"tool:{f.stem}",
                        detail=f"tool dinamis '{f.stem}' berisiko jalan di proses bot ({risk}). "
                        "Dikarantina otomatis; pulihkan manual bila memang aman.",
                        next_step=f"Baca ~/.tgagent/tools/{f.stem}.py; kalau isinya memang aman, "
                        "kembalikan dari karantina.",
                        fix=lambda stem=f.stem, r=risk: _quarantine(stem, r),
                        path=f,
                    )
                )

    # tool bawaan yang gagal berulang di audit.log
    rows = _audit_tail()
    for tool, (err, ok) in _error_stats(rows).items():
        if err >= 3 and err > ok * 2:
            last = next(
                (
                    str(r.get("outcome"))
                    for r in reversed(rows)
                    if r.get("tool") == tool
                    and str(r.get("outcome", "")).startswith(("error:", "http "))
                ),
                "",
            )
            out.append(
                Finding(
                    "recurring_error",
                    "warn",
                    key=f"toolerr:{tool}",
                    detail=f"tool '{tool}' gagal {err}x baru-baru ini (sukses {ok}x): "
                    f"{last[:160]}. Coba strategi lain saat memanggil tool ini atau "
                    "perbaiki penyebabnya.",
                    next_step=f"Cari baris yang gagal: grep '{tool}' ~/.tgagent/audit.log, lalu "
                    "uji penyebabnya di terminal (bukan lewat chat).",
                )
            )

    # konektor MCP
    try:
        mcp_entries = mcp.servers()
    except Exception as exc:  # config rusak: laporkan, jangan gagalkan review
        mcp_entries = {}
        out.append(
            Finding(
                "mcp_config",
                "warn",
                key="mcp_config",
                detail=f"mcp.json tidak bisa dibaca: {str(exc)[:200]}",
            )
        )
    for name, entry in mcp_entries.items():
        if not isinstance(entry, dict) or entry.get("disabled"):
            continue
        needs = bool(entry.get("headers") or entry.get("env"))
        if needs and not mcp.has_secret(name):
            out.append(
                Finding(
                    "mcp_token",
                    "warn",
                    key=f"mcp_token:{name}",
                    detail=f"konektor '{name}' butuh token tapi MCP_{name.upper()}_TOKEN belum "
                    "dipasang. Pasang via tgagent secret di mesin bot (bukan chat).",
                )
            )
        if str(entry.get("url", "")).startswith("http://"):
            out.append(
                Finding(
                    "mcp_http",
                    "warn",
                    key=f"mcp_http:{name}",
                    detail=f"konektor '{name}' pakai http:// (tidak terenkripsi); "
                    "ganti ke https:// bila servernya mendukung.",
                )
            )
        if _mcp_streak(name) >= REPEAT_MIN:
            out.append(
                Finding(
                    "mcp_failing",
                    "safe",
                    key=f"mcp_fail:{name}",
                    detail=f"konektor '{name}' gagal konek {_mcp_streak(name)}x berturut-turut.",
                    fix=lambda n=name: _disable_mcp(n, f"gagal konek {REPEAT_MIN}x berturut-turut"),
                    path=Path(mcp.MCP_CONFIG),
                )
            )

    # daur ulang artefak
    a = Path(policy.AUDIT)
    if a.exists() and a.stat().st_size > AUDIT_MAX_BYTES:
        out.append(
            Finding(
                "audit_rotate",
                "safe",
                key="audit_rotate",
                detail=f"audit.log {a.stat().st_size // 1024 // 1024}MB; diputar ke audit.log.1",
                fix=lambda: _rotate_audit(a),
                path=a,
            )
        )

    uploads = Path(s.SANDBOX_ROOT) / "uploads"
    if uploads.is_dir():
        cut = time.time() - UPLOAD_MAX_AGE_DAYS * 86400
        old = [d for d in uploads.iterdir() if d.is_dir() and d.stat().st_mtime < cut]
        if old:
            size = sum(f.stat().st_size for d in old for f in d.rglob("*") if f.is_file())
            out.append(
                Finding(
                    "uploads_old",
                    "warn",
                    key="uploads_old",
                    detail=f"{len(old)} folder upload > {UPLOAD_MAX_AGE_DAYS} hari "
                    f"({size // 1024 // 1024}MB) di {uploads}: "
                    + ", ".join(d.name for d in sorted(old)[:5])
                    + " (tidak dihapus otomatis karena itu file-mu; hapus manual bila sudah tidak perlu)",
                )
            )

    dupes = _memory_dupes()
    if dupes:
        out.append(
            Finding(
                "mem_dupe",
                "safe",
                key="mem_dupe",
                detail=f"{len(dupes)} memori duplikat (teks sama setelah normalisasi) dihapus.",
                fix=lambda: (
                    "hapus " + str(sum(memory.delete(u, i) for u, i in dupes)) + " memori duplikat"
                ),
            )
        )

    return out


# ---- siklus utama --------------------------------------------------------------

# 0.0 = belum pernah jalan. Jangan pakai time.monotonic() sebagai nilai awal:
# di mesin yang baru boot, monotonic() bisa < MIN_GAP_S sehingga event
# pertama (tool/MCP/skill baru) ikut tertahan throttle.
_last_run = 0.0


_SEV_LABEL = {"critical": "PENTING", "warn": "PERHATIAN", "safe": "aman"}
_SEV_ORDER = {"critical": 0, "warn": 1, "safe": 2}


def _report(trigger: str, fixed: list[Finding], pending: list[Finding]) -> str:
    """Laporan pemilik: yang sudah diterapkan otomatis, lalu temuan yang perlu
    keputusan, diurutkan dari yang paling penting, lengkap dengan langkahnya."""
    parts = [f"🔍 Self-review ({trigger})"]
    if fixed:
        parts.append(
            "Ditingkatkan otomatis:\n"
            + "\n".join(f"• [{f.key or f.kind}] {f.action}" for f in fixed)
        )
    if pending:
        lines = []
        for f in sorted(pending, key=lambda f: _SEV_ORDER.get(f.severity, 3)):
            item = f"• [{_SEV_LABEL.get(f.severity, f.severity)}] {f.detail}"
            if f.next_step:
                item += f"\n   -> {f.next_step}"
            lines.append(item)
        parts.append(f"Perlu keputusanmu ({len(pending)}):\n" + "\n".join(lines))
    if not fixed and not pending:
        parts.append("Aman: tidak ada temuan baru.")
    return "\n\n".join(parts)


async def run_review(trigger: str = "periodic", notify=None) -> str | None:
    """Satu siklus: periksa -> tingkatkan -> daur ulang -> lapor pemilik.
    Mengembalikan teks laporan (atau None bila dilewati/dimatikan)."""
    global _last_run
    if not enabled():
        return None
    if trigger in EVENT_KINDS and _last_run > 0 and time.monotonic() - _last_run < MIN_GAP_S:
        return None
    _last_run = time.monotonic()
    t0 = time.monotonic()
    try:
        findings = collect()
    except Exception:  # noqa: BLE001 - review tidak boleh merusak bot
        logger.exception("self-review collect failed")
        return None
    fixed, pending = [], []
    for f in findings:
        if f.severity == "safe" and f.fix is not None:
            if not gate_ok(f.path):
                f.action = f"DITOLAK gate: {f.kind} menyentuh path di luar ~/.tgagent / kode sistem"
                f.severity = "critical"
                pending.append(f)
                continue
            try:
                f.action = f.fix()
            except Exception as exc:  # noqa: BLE001
                f.action = f"fix gagal: {type(exc).__name__}: {exc}"
            if f.action:
                fixed.append(f)
                _record(f.kind, "fixed", f.detail, f.action)
        elif f.severity in ("warn", "critical"):
            if not _notified_before(f.key or f.kind):
                pending.append(f)
                _record(f.kind, f.severity, f"[{f.key or f.kind}] {f.detail}")
    h = _env_hash()
    if h:
        _record("env_hash", "info", h)
    report = _report(trigger, fixed, pending)
    if notify and pending:
        try:
            await notify(report)
        except Exception:  # noqa: BLE001
            logger.warning("self-review notify failed")
    policy.audit(
        "self_review",
        {"trigger": trigger},
        f"fixed={len(fixed)} pending={len(pending)}",
        int((time.monotonic() - t0) * 1000),
    )
    # Satu baris per siklus, cukup untuk melihat apakah review berguna:
    # berapa temuan, berapa yang ditangani, dan apa yang menunggu.
    logger.info(
        "self-review %s: %d temuan, %d diterapkan otomatis, %d menunggu keputusan, %.0fms%s",
        trigger,
        len(findings),
        len(fixed),
        len(pending),
        (time.monotonic() - t0) * 1000,
        (" menunggu: " + ", ".join(sorted(f.key or f.kind for f in pending))) if pending else "",
    )
    return report


_pending_tasks: set[asyncio.Task] = set()


def on_event(kind: str, notify=None) -> None:
    """Picu review untuk satu event komposisi (tool baru, MCP, skill, error,
    config berubah). Aman dipanggil dari mana saja; butuh event loop jalan."""
    if kind not in EVENT_KINDS or not enabled():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return  # tanpa loop (CLI sinkron): loop periodik yang menutupi
    task = loop.create_task(run_review(kind, notify))
    _pending_tasks.add(task)
    task.add_done_callback(_pending_tasks.discard)


async def scheduler(notify, stop: asyncio.Event) -> None:
    """Review saat startup (menangkap .env yang berubah saat bot mati), lalu
    periodik tiap SELF_REVIEW_INTERVAL_H jam sampai bot berhenti."""
    # startup: menunggu STARTUP_DELAY_S ATAU sinyal stop (bot mati duluan)
    try:
        await asyncio.wait_for(stop.wait(), timeout=STARTUP_DELAY_S)
        return
    except asyncio.TimeoutError:
        pass
    while not stop.is_set():
        try:
            await run_review("startup" if _last_run == 0.0 else "periodic", notify)
        except Exception:  # noqa: BLE001
            logger.exception("self-review scheduler failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=_interval_h() * 3600)
            return
        except asyncio.TimeoutError:
            continue
