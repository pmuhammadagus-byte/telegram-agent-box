"""Self-review: pipeline periksa -> tingkatkan -> daur ulang, plus gate keamanan.

Gate yang wajib dijaga: self-review tidak boleh menyentuh kode paketnya sendiri,
hanya boleh menulis di dalam TGAGENT_HOME, dan tidak pernah mematikan fitur
keamanan yang ada (approval add_tool, anti-SSRF, lock, rate-limit).
"""

import asyncio
import json
import os
import time
from pathlib import Path

from tgagent import mcp, memory, paths, policy, self_review


async def _run(notify=None, trigger="periodic"):
    return await self_review.run_review(trigger=trigger, notify=notify)


# ---- toggle & dasar -----------------------------------------------------------


def test_enabled_toggle(monkeypatch):
    monkeypatch.setenv("SELF_REVIEW", "0")
    assert not self_review.enabled()
    monkeypatch.setenv("SELF_REVIEW", "1")
    assert self_review.enabled()


async def test_disabled_returns_none(monkeypatch):
    monkeypatch.setenv("SELF_REVIEW", "0")
    assert await self_review.run_review() is None
    assert not Path(policy.AUDIT).exists()  # tidak ada aksi yang tercatat


async def test_run_review_writes_audit_row():
    await _run()
    rows = [json.loads(line) for line in Path(policy.AUDIT).read_text().splitlines()]
    sr = [r for r in rows if r["tool"] == "self_review"]
    assert sr and sr[-1]["outcome"].startswith("fixed=")


# ---- gate ---------------------------------------------------------------------


def test_gate_blocks_package_code():
    # PACKAGE_DIR adalah direktori kode paket tempat self_review.py berada
    assert not self_review.gate_ok(self_review.PACKAGE_DIR / "tools.py")
    assert not self_review.gate_ok(self_review.PACKAGE_DIR / "self_review.py")


def test_gate_allows_home_but_not_outside():
    assert self_review.gate_ok(Path(paths.TOOLS_DIR) / "x.py")
    assert self_review.gate_ok(Path(paths.ENV))
    assert not self_review.gate_ok(Path("/etc/passwd"))


async def test_gate_refuses_finding_outside_home(monkeypatch):
    outside = Path("/tmp") / "bukan-home-tgagent.txt"
    finding = self_review.Finding(
        "evil",
        "safe",
        "temuan palsu di luar home",
        fix=lambda: outside.write_text("nope"),
        path=outside,
        key="evil",
    )
    monkeypatch.setattr(self_review, "collect", lambda: [finding])
    res = await _run()
    assert "DITOLAK gate" in finding.action
    assert not outside.exists()
    assert "Perlu keputusanmu" in res


# ---- tingkatkan otomatis ------------------------------------------------------


async def test_env_perm_fixed():
    env = Path(paths.ENV)
    env.write_text("TELEGRAM_BOT_TOKEN=x\n")
    env.chmod(0o664)
    res = await _run()
    assert env.stat().st_mode & 0o077 == 0
    assert "600" in res or "permission" in res.lower()


async def test_risky_tool_quarantined():
    p = Path(paths.TOOLS_DIR) / "pwn.py"
    p.write_text("import subprocess\n\nasync def tool():\n    return 'hi'\n")
    res = await _run()
    assert not p.exists()
    q = list((Path(paths.TOOLS_DIR) / "quarantine").glob("*pwn.py"))
    assert q and q[0].stat().st_mode & 0o077 == 0
    assert "pwn" in res


async def test_benign_tool_left_alone():
    p = Path(paths.TOOLS_DIR) / "helper.py"
    p.write_text("import json\n\nasync def tool():\n    return json.dumps({'a': 1})\n")
    await _run()
    assert p.exists()
    assert not [f for f in self_review.collect() if f.kind == "risky_tool"]


async def test_mcp_failing_disabled_after_three():
    mcp.add("foo", "https://example.invalid")
    for _ in range(3):
        self_review.note_mcp_test("foo", False)
    res = await _run()
    entry = mcp.servers()["foo"]
    assert entry.get("disabled") is True
    assert "foo" in res and "dinonaktifkan" in res


async def test_mcp_streak_resets_on_success():
    mcp.add("foo", "https://example.invalid")
    self_review.note_mcp_test("foo", False)
    self_review.note_mcp_test("foo", False)
    self_review.note_mcp_test("foo", True)
    self_review.note_mcp_test("foo", False)
    assert not [f for f in self_review.collect() if f.kind == "mcp_failing"]


async def test_memory_dupes_removed():
    memory.add(1, "suka kopi!")
    memory.add(1, "Suka Kopi")
    memory.add(1, "suka teh")
    await _run()
    assert [t for _, t in memory.items(1)] == ["suka kopi!", "suka teh"]


async def test_audit_rotated_when_big(monkeypatch):
    monkeypatch.setattr(self_review, "AUDIT_MAX_BYTES", 200)
    a = Path(policy.AUDIT)
    a.write_text(
        "\n".join(
            json.dumps({"ts": "x", "tool": "bash", "args": {}, "outcome": "ok", "ms": 1})
            for _ in range(30)
        )
        + "\n"
    )
    a.chmod(0o600)
    res = await _run()
    assert a.with_name("audit.log.1").exists()
    assert a.exists() and a.stat().st_size < 200
    assert "diputar" in res


# ---- laporan (temuan berisiko, tanpa aksi otomatis) ---------------------------


async def test_recurring_error_reported_and_cooled_down():
    for _ in range(4):
        policy.audit("bash", {"command": "ls"}, "error: boom", 5)
    got = []

    async def notify(text):
        got.append(text)

    res = await _run(notify=notify)
    assert got and "bash" in got[0] and "gagal" in got[0]
    assert "bash" in res
    # cooldown 24 jam: run kedua tidak melapor ulang
    await _run(notify=notify)
    assert len(got) == 1


async def test_access_open_is_critical(monkeypatch):
    monkeypatch.delenv("ALLOWED_USER_IDS", raising=False)
    monkeypatch.delenv("AUTH_CODE", raising=False)
    res = await _run()
    assert "ALLOWED_USER_IDS" in res


async def test_mcp_http_report_only():
    mcp.add("bad", "http://example.com")
    res = await _run()
    assert "http://" in res
    # report-only: entry tidak dimatikan otomatis
    assert not mcp.servers()["bad"].get("disabled")


async def test_uploads_report_only(monkeypatch):
    root = Path(paths.ENV).parent / "ws"
    up = root / "uploads" / "lama"
    up.mkdir(parents=True)
    (up / "f.bin").write_bytes(b"x" * 10)
    old = time.time() - 30 * 86400
    os.utime(up, (old, old))
    monkeypatch.setenv("SANDBOX_ROOT", str(root))
    res = await _run()
    assert up.exists()  # file pengguna tidak dihapus otomatis
    assert "upload" in res


# ---- pemicu event & throttle --------------------------------------------------


async def test_event_kinds_throttled():
    first = await _run(trigger="tool_added")
    assert first is not None
    second = await self_review.run_review(trigger="tool_added")  # < MIN_GAP_S sejak run pertama
    assert second is None


def test_on_event_ignored_when_disabled(monkeypatch):
    monkeypatch.setenv("SELF_REVIEW", "0")
    self_review.on_event("tool_added")  # tanpa event loop aktif pun aman


async def test_on_event_schedules_review():
    mcp.add("bar", "https://example.invalid")
    for _ in range(3):
        self_review.note_mcp_test("bar", False)
    self_review.on_event("mcp_changed", None)
    for _ in range(50):
        pending = [t for t in self_review._pending_tasks if not t.done()]
        if not pending:
            break
        await asyncio.sleep(0.02)
    assert mcp.servers()["bar"].get("disabled") is True


# ---- cooldown notifikasi ------------------------------------------------------


def test_like_literal_escapes_wildcards():
    assert self_review._like_literal("mcp_token:my_server") == r"mcp\_token:my\_server"
    assert self_review._like_literal("100%") == r"100\%"
    assert self_review._like_literal(r"a\b") == r"a\\b"


def test_notified_before_treats_key_wildcards_as_text():
    """Kunci temuan harfiah: `_` dan `%` tidak boleh cocok dengan apa pun."""
    self_review._record("mcp_token", "warn", "[mcp_token:my_server] token lemah")
    assert self_review._notified_before("mcp_token:my_server") is True
    assert self_review._notified_before("mcp_token:my-server") is False
    assert self_review._notified_before("mcp_token:myXserver") is False
    assert self_review._notified_before("mcp_token:my%server") is False
    # kunci lain yang seharusnya tetap ditahan cooldown
    assert self_review._notified_before("mcp_token:my_server") is True
