"""Observability: one useful log line per turn and per self-review cycle, with
no secrets in it, and a self-review report the owner can act on."""
import logging
from pathlib import Path

from pydantic_ai.messages import ModelResponse, TextPart

from tgagent import agent, policy, self_review


# ---- satu baris log per turn --------------------------------------------------

async def test_turn_logs_one_summary_line(scripted, caplog):
    scripted(lambda m, i: ModelResponse(parts=[TextPart("Halo.")]))
    with caplog.at_level(logging.INFO, logger="tgagent.agent"):
        await agent.run_agent("halo", [])
    lines = [r.getMessage() for r in caplog.records if "turn selesai" in r.getMessage()]
    assert len(lines) == 1
    assert "0 panggilan tool" in lines[0]


async def test_turn_log_has_no_conversation_text(scripted, caplog):
    """The per-turn line carries counts, never the message contents."""
    scripted(lambda m, i: ModelResponse(parts=[TextPart("RAHASIA-PERCakapan")]))
    with caplog.at_level(logging.INFO, logger="tgagent.agent"):
        await agent.run_agent("isi pesan yang sensitif", [])
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "RAHASIA-PERCakapan" not in text
    assert "isi pesan yang sensitif" not in text


async def test_failed_turn_log_redacts_tokens(scripted, caplog):
    def model(messages, info):
        raise RuntimeError("upstream said: Bearer sk-live-abcdef1234567890")

    scripted(model)
    with caplog.at_level(logging.WARNING, logger="tgagent.agent"):
        out = await agent.run_agent("halo", [])
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "sk-live-abcdef1234567890" not in text
    assert "sk-live-abcdef1234567890" not in out


# ---- self-review: laporan actionable -----------------------------------------

def _finding(sev, detail, key, next_step=""):
    return self_review.Finding(kind="t", severity=sev, detail=detail, key=key,
                               next_step=next_step)


def test_report_orders_pending_by_severity_and_shows_next_step():
    pending = [_finding("warn", "peringatan biasa", "w1", "langkah w1"),
               _finding("critical", "hal penting", "c1", "langkah c1")]
    out = self_review._report("periodic", [], pending)
    assert out.index("[PENTING] hal penting") < out.index("[PERHATIAN] peringatan biasa")
    assert "-> langkah c1" in out and "-> langkah w1" in out
    assert "Perlu keputusanmu (2):" in out


def test_report_still_says_aman_when_clean():
    assert "Aman: tidak ada temuan baru." in self_review._report("startup", [], [])


async def test_review_logs_one_summary_line(monkeypatch, caplog, tmp_path):
    """The cycle log says how much was found, fixed and left to decide."""
    fixed = _finding("safe", "hal aman", "s1")
    fixed.fix = lambda: "sudah diperbaiki"
    monkeypatch.setattr(self_review, "collect", lambda: [
        fixed, _finding("warn", "hal penting", "w1", "langkah w1")])
    with caplog.at_level(logging.INFO, logger="tgagent.self_review"):
        report = await self_review.run_review("periodic")
    lines = [r.getMessage() for r in caplog.records if "self-review periodic" in r.getMessage()]
    assert len(lines) == 1
    assert "2 temuan" in lines[0] and "1 diterapkan otomatis" in lines[0]
    assert "1 menunggu keputusan" in lines[0] and "w1" in lines[0]
    assert "langkah w1" in report


# ---- audit log yang gagal ditulis --------------------------------------------

def test_unwritable_audit_log_warns_once(monkeypatch, caplog):
    monkeypatch.setattr(policy, "AUDIT", Path("/proc/tidak-bisa/audit.log"))
    monkeypatch.setattr(policy, "_audit_warned", False)
    with caplog.at_level(logging.WARNING, logger="tgagent.policy"):
        policy.audit("bash", {"cmd": "ls"}, "ok", 1)
        policy.audit("bash", {"cmd": "ls"}, "ok", 1)
    warns = [r for r in caplog.records if "audit log tidak bisa ditulis" in r.getMessage()]
    assert len(warns) == 1          # sekali saja, bukan tiap panggilan tool
