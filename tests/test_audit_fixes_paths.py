"""Regression test temuan audit 2026-12-16 (TINGGI): key/path tidak keluar jalur.

key todo dan pattern glob dipakai untuk menyusun path, dan keduanya tidak
divalidasi: key="../skills/evil/SKILL" menimpa SKILL.md, glob("../*") membaca
~/.tgagent dari dalam sandbox.
"""

from pathlib import Path

import pytest

from tgagent import paths, policy, tools


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """policy.ROOT diarahkan ke tmp (conftest sudah mengarahkan HOME/DB/audit)."""
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setattr(policy, "ROOT", root)
    monkeypatch.setattr(policy, "AUDIT", tmp_path / "audit.log")
    return root


# ---- TINGGI: key todo & pattern glob tidak boleh keluar jalur -----------------


def test_todo_key_validation():
    assert policy.check_name("plan-2") == "plan-2"
    for bad in ("../skills/evil/SKILL", "/etc/passwd", "..", "a/b", ".hidden", ""):
        with pytest.raises(policy.PolicyError):
            policy.check_name(bad)


async def test_todo_write_cannot_overwrite_skill_md():
    """Eksploit lama: key="../skills/evil/SKILL" menulis SKILL.md di luar todos/."""
    victim = paths.HOME / "skills" / "evil" / "SKILL.md"
    victim.parent.mkdir(parents=True)
    victim.write_text("instruksi asli")

    out = await tools.todo_write(content="PWNED", key="../skills/evil/SKILL")
    assert out.startswith("ERROR") and "tidak valid" in out
    assert victim.read_text() == "instruksi asli"

    out = await tools.todo_read(key="../../etc/passwd")
    assert out.startswith("ERROR")
    out = await tools.todo_read(key="../skills/evil/SKILL")
    assert out.startswith("ERROR") and "asli" not in out


async def test_todo_write_still_works_for_a_normal_key():
    assert (await tools.todo_write(content="- [ ] a", key="plan")).startswith("saved")
    assert (paths.HOME / "todos" / "plan.md").read_text().strip() == "- [ ] a"


def test_resolve_under_refuses_symlink_escape(tmp_path):
    base = tmp_path / "base"
    outside = tmp_path / "outside"
    base.mkdir()
    outside.mkdir()
    (base / "link").symlink_to(outside)
    with pytest.raises(policy.PolicyError):
        policy.resolve_under(base, "link/x")


@pytest.mark.parametrize("pattern", ["../*", "../.env", "../../*", "/etc/*", "~/*", ".."])
async def test_glob_cannot_leave_sandbox(sandbox, tmp_path, pattern):
    """Eksploit lama: glob("../*") menampilkan isi ~/.tgagent dari dalam sandbox."""
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-rahasia")
    out = await tools.glob(pattern=pattern)
    assert out.startswith("ERROR"), (pattern, out)
    assert "sk-rahasia" not in out
    # satu baris error saja: tidak ada daftar file yang bocor
    assert len(out.splitlines()) == 1, out


async def test_glob_does_not_follow_symlink_out_of_sandbox(sandbox, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "leak.txt").write_text("rahasia")
    (sandbox / "link").symlink_to(outside)
    out = await tools.glob(pattern="link/*")
    assert "leak.txt" not in out


async def test_glob_inside_sandbox_still_works(sandbox):
    (sandbox / "d").mkdir()
    (sandbox / "d" / "f.py").write_text("x = 1")
    assert "d/f.py" in await tools.glob(pattern="**/*.py", path=".")


async def test_grep_glob_filter_is_validated(sandbox):
    (sandbox / "f.py").write_text("neodle")
    out = await tools.grep(pattern="neodle", glob_filter="../../*")
    assert out.startswith("ERROR")
    assert "neodle" in await tools.grep(pattern="neodle", glob_filter="*.py")
