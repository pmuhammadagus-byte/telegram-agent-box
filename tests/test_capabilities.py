"""Dua tool baru (16 Des): git_log dan system_status - dua-duanya hanya-baca.

Yang diuji di sini bukan cuma "berfungsi", tapi juga sifatnya: tidak mengubah
apa pun, tidak membocorkan rahasia, dan tetap berguna saat sebagian lingkungan
tidak bisa dibaca (bwrap tidak ada, mcp.json rusak, /proc tidak ada).
"""

import asyncio
import json
import shlex
import shutil
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tgagent import humanize, mcp, policy, self_review, tools

run = asyncio.run
# system_status hidup di viktor_tools dan ikut didaftarkan ke tools.ALL:
# ambil dari daftar itu supaya tes juga memastikan tool-nya benar-benar terpasang.
BY_NAME = {t.__name__: t for t in tools.ALL}
system_status = BY_NAME["system_status"]
HAVE_BWRAP = bool(shutil.which("bwrap"))
HAVE_GIT = bool(shutil.which("git"))


# ---- git_log -----------------------------------------------------------------


async def test_git_log_quotes_the_path_and_clamps_count(monkeypatch, tmp_path):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    (tmp_path / "my project").mkdir()
    seen = []

    async def fake_bash(command, cwd="."):
        seen.append(command)
        return "abc123 2026-12-16 Agus: pesan"

    monkeypatch.setattr(tools, "bash", fake_bash)
    assert await tools.git_log(path="my project", count=999) == "abc123 2026-12-16 Agus: pesan"
    await tools.git_log(path="my project", count=0)
    quoted = shlex.quote(str(tmp_path.resolve() / "my project"))
    assert quoted in seen[0] and "-n 50" in seen[0]
    assert "-n 1" in seen[1]  # count 0 tidak jadi "git log -n 0"
    assert all(cmd.startswith(f"git -C {quoted} log") for cmd in seen)


async def test_git_log_rejects_paths_outside_the_sandbox(monkeypatch, tmp_path):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    out = await tools.git_log(path="../../etc")
    assert out.startswith("ERROR:")


@pytest.mark.skipif(not (HAVE_GIT and HAVE_BWRAP), reason="butuh git + bwrap")
def test_git_log_shows_real_history(tmp_path, monkeypatch):
    repo = tmp_path / "r"
    repo.mkdir()
    env = {
        "GIT_AUTHOR_NAME": "Agus",
        "GIT_AUTHOR_EMAIL": "a@b.c",
        "GIT_COMMITTER_NAME": "Agus",
        "GIT_COMMITTER_EMAIL": "a@b.c",
        "PATH": "/usr/bin:/bin",
    }
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True, env=env)
    (repo / "a.txt").write_text("x")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "commit", "-qm", "pesan pertama"], cwd=repo, check=True, env=env)
    monkeypatch.setattr(policy, "ROOT", repo.resolve())
    out = run(tools.git_log(path=".", count=5))
    assert "pesan pertama" in out and "Agus" in out
    assert "fatal" not in out


# ---- system_status -----------------------------------------------------------


async def test_system_status_is_read_only_and_keeps_secrets_out(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-rahasia-jangan-bocor")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:rahasia-telegram")
    mcp.add("gh", "https://gh.example.com/mcp", "token-mcp-rahasia")
    before = policy.AUDIT.read_text() if Path(policy.AUDIT).exists() else ""
    out = await system_status()
    assert "sk-rahasia-jangan-bocor" not in out
    assert "rahasia-telegram" not in out and "token-mcp-rahasia" not in out
    assert "STATUS MESIN BOT" in out
    assert "model: " in out and "bwrap" in out and "konektor MCP: 1 (gh)" in out
    # hanya-baca: tidak ada berkas/config baru, dan jejaknya di audit log = ok
    rows = [json.loads(ln) for ln in Path(policy.AUDIT).read_text().splitlines()]
    assert rows[-1]["tool"] == "system_status" and rows[-1]["outcome"] == "ok"
    assert Path(policy.AUDIT).read_text().startswith(before)


async def test_system_status_survives_broken_parts(monkeypatch, tmp_path):
    """Sebagian lingkungan tidak bisa dibaca: statusnya tetap keluar, dengan
    keterangan jujur, bukan exception."""

    def boom():
        raise RuntimeError("mcp.json rusak")

    monkeypatch.setattr(mcp, "servers", boom)
    monkeypatch.setattr(policy, "ROOT", tmp_path / "tidak-ada")
    out = await system_status()
    assert "konektor MCP: config tidak bisa dibaca (RuntimeError)" in out
    assert "disk workspace: tidak bisa dibaca" in out


async def test_system_status_reports_routines_for_this_chat(monkeypatch):
    from tgagent import routines, runtime

    async def send(text):
        return None

    turn = runtime.Turn(chat_id=77, user_id=1, send=send)
    routines.add(77, 1, "ringkas pagi", "daily 07:00", ZoneInfo("Asia/Jakarta"))
    token = runtime.current.set(turn)
    try:
        out = await system_status()
    finally:
        runtime.current.reset(token)
    assert "routine aktif di chat ini: 1" in out


async def test_self_review_state_is_shown(monkeypatch):
    monkeypatch.setenv("SELF_REVIEW", "0")
    out = await system_status()
    assert "self-review: mati" in out
    assert self_review.enabled() is False


# ---- tool baru benar-benar terpasang & bahasanya manusia ----------------------


def test_new_tools_are_registered_and_documented():
    names = {t.__name__ for t in tools.ALL}
    assert {"git_log", "system_status"} <= names
    for t in tools.ALL:
        if t.__name__ in ("git_log", "system_status"):
            doc = (t.__doc__ or "").lower()
            assert "hanya-baca" in doc, t.__name__  # sifatnya jelas di deskripsi


def test_new_tools_have_human_progress_phrases():
    for name in ("git_log", "system_status"):
        text = humanize.step(name, {"path": "src/tgagent/bot.py"})
        assert not any(n in text for n in humanize.tool_names()), text
    assert humanize.step("system_status") == "memeriksa status mesin bot"
