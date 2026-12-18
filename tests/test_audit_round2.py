"""Regresi audit 2026-12-19.

Temuan yang dijaga di sini:
- bwrap yang tidak bisa me-mount /proc (microVM InstaBox) mematikan SEMUA tool
  yang butuh shell: argv harus turun ke mode tanpa /proc, bukan gagal tiap
  perintah.
- "Batas satu pesan 12 menit" lebih pendek dari anggaran sebenarnya (750 detik
  = 12,5 menit, dan jalur jawaban rusak menambah satu percobaan lagi).
- Teks error bisa membawa token bot atau kunci model; keduanya harus tersensor
  sebelum masuk chat atau log.
"""

import pytest

from tgagent import agent, doctor, policy, tools


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setattr(policy, "ROOT", root)
    monkeypatch.setattr(policy, "AUDIT", tmp_path / "audit.log")
    return root


# ---- bwrap tanpa procfs --------------------------------------------------------


def test_bwrap_argv_drops_proc_when_probe_fails(monkeypatch):
    monkeypatch.setattr(policy, "_BWRAP_PROC", False)
    argv = policy.bwrap_argv()
    assert "--proc" not in argv
    # isolasi PID tetap: tanpa /proc pun namespace-nya sendiri
    assert "--unshare-pid" in argv
    assert str(policy.ROOT) in argv


def test_bwrap_argv_keeps_proc_when_probe_ok(monkeypatch):
    monkeypatch.setattr(policy, "_BWRAP_PROC", True)
    argv = policy.bwrap_argv()
    assert argv[argv.index("--proc") + 1] == "/proc"
    assert argv.index("--unshare-pid") < argv.index("--proc")


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_bash_runs_without_proc_mount(sandbox, monkeypatch):
    """Mode tanpa /proc harus benar-benar menjalankan perintah, bukan error."""
    monkeypatch.setattr(policy, "_BWRAP_PROC", False)
    out = await tools.bash(command="echo hi > f.txt && cat f.txt", cwd=".")
    assert "exit=0" in out and "hi" in out
    assert (sandbox / "f.txt").exists()


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_bash_says_why_when_bwrap_itself_fails(sandbox, monkeypatch):
    """bwrap gagal = pesan yang bisa ditindaklanjuti, bukan stderr mentah."""
    monkeypatch.setattr(policy, "_BWRAP_PROC", False)
    monkeypatch.setattr(policy, "bwrap_argv", lambda: ["bwrap", "--tidak-ada-flag"])
    out = await tools.bash(command="echo hi", cwd=".")
    assert out.startswith("ERROR: sandbox shell tidak bisa dijalankan")
    assert "tgagent doctor" in out


def test_doctor_reports_bwrap_mode(monkeypatch):
    monkeypatch.setattr(policy, "have_bwrap", lambda: False)
    ok, label, detail = doctor.bwrap_check()
    assert ok is False and label == "bubblewrap" and "bubblewrap" in detail

    monkeypatch.setattr(policy, "have_bwrap", lambda: True)
    monkeypatch.setattr(policy, "_BWRAP_PROC", False)
    ok, label, detail = doctor.bwrap_check()
    assert ok is True and "tanpa /proc" in detail

    monkeypatch.setattr(policy, "_BWRAP_PROC", True)
    ok, _label, detail = doctor.bwrap_check()
    assert ok is True and "/proc sendiri" in detail


# ---- janji waktu yang jujur ----------------------------------------------------


def test_worst_case_covers_every_attempt():
    """Turn penuh + percobaan ulang karena menggantung + percobaan jawaban rusak."""
    assert agent.WORST_CASE_S == agent.AGENT_TIMEOUT_S + 2 * agent.RETRY_TIMEOUT_S


@pytest.mark.parametrize(
    "seconds,expected",
    [(600, "10"), (750, "12,5"), (900, "15"), (30, "0,5")],
)
def test_minutes_text_is_exact(seconds, expected):
    assert agent.minutes_text(seconds) == expected


def test_progress_note_states_the_real_budget():
    """Teks kabar progres memakai angka yang sama dengan anggaran sebenarnya."""
    assert agent.minutes_text(agent.WORST_CASE_S) == "15"


# ---- sensor rahasia di teks error ---------------------------------------------


def test_safe_text_masks_bot_token_shape():
    token = "8123456789:AAH" + "x" * 33
    out = agent._safe_text(RuntimeError(f"getUpdates gagal untuk {token}"))
    assert token not in out
    assert "[RAHASIA]" in out


def test_safe_text_masks_value_of_configured_secret(monkeypatch):
    """Kunci model di endpoint OpenAI-compatible tidak berawalan sk-."""
    monkeypatch.setenv("OPENAI_API_KEY", "tokenobral-rahasia-1234")
    out = agent._safe_text(RuntimeError("401 dari server: tokenobral-rahasia-1234 ditolak"))
    assert "tokenobral-rahasia-1234" not in out
    assert "[RAHASIA]" in out


def test_safe_text_leaves_ordinary_text_alone():
    assert agent._safe_text(RuntimeError("model lambat, coba lagi")) == "model lambat, coba lagi"
