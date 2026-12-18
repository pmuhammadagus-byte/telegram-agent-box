"""Regression test temuan audit 2026-12-16 (KRITIS): isolasi PID sandbox.

--proc /proc tanpa --unshare-pid berarti sandbox memakai PID namespace host:
proses bot terlihat, bisa di-SIGSTOP, dan /proc/<pid>/environ terbaca.
"""

import subprocess
from pathlib import Path

import pytest

from tgagent import policy, tools


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """policy.ROOT diarahkan ke tmp (conftest sudah mengarahkan HOME/DB/audit)."""
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setattr(policy, "ROOT", root)
    monkeypatch.setattr(policy, "AUDIT", tmp_path / "audit.log")
    return root


# ---- KRITIS: isolasi PID sandbox ---------------------------------------------


def test_bwrap_argv_unshares_pid():
    """--proc /proc tanpa --unshare-pid berarti /proc host: sandbox bisa melihat
    (dan mengirim sinyal ke) semua proses bot, dan membaca /proc/<pid>/environ.

    Kalau mesin menolak mount procfs (microVM), argv sengaja tanpa /proc: tidak
    ada procfs sama sekali lebih aman daripada procfs host.
    """
    argv = policy.bwrap_argv()
    assert "--unshare-pid" in argv
    if "--proc" in argv:
        i = argv.index("--proc")
        assert argv[i + 1] == "/proc"  # procfs tetap ada, tapi milik PID ns sendiri
        assert argv.index("--unshare-pid") < i


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_sandbox_cannot_see_host_processes(sandbox):
    victim = subprocess.Popen(["sleep", "300"])  # noqa: ASYNC220 - proses host sengaja dibuat
    try:
        out = await tools.bash(command=f"ls /proc/{victim.pid} 2>&1", cwd=".")
        assert "No such file" in out, out
    finally:
        victim.kill()
        victim.wait()


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_sandbox_cannot_signal_host_process(sandbox):
    """Eksploit lama: `kill -STOP 1` / SIGSTOP ke PID bot = bot menggantung."""
    victim = subprocess.Popen(["sleep", "300"])  # noqa: ASYNC220 - proses host sengaja dibuat
    try:
        out = await tools.bash(command=f"kill -STOP {victim.pid} 2>&1; echo rc=$?", cwd=".")
        assert "rc=0" not in out, out
        state = Path(f"/proc/{victim.pid}/stat").read_text().split()[2]
        assert state not in ("T", "t"), "proses host berhasil di-SIGSTOP dari sandbox"
    finally:
        victim.kill()
        victim.wait()


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_proc_and_basic_commands_still_work(sandbox):
    """Isolasi PID tidak boleh merusak perintah dasar di dalam sandbox."""
    out = await tools.bash(
        command="head -1 /proc/self/status; echo hi > f.txt && cat f.txt", cwd="."
    )
    assert "hi" in out
    if policy.bwrap_proc_ok():
        assert "Name:\t" in out
