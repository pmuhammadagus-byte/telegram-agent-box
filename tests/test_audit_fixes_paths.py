"""Regression test temuan audit 2026-12-16 (TINGGI): key/path tidak keluar jalur.

key todo dan pattern glob dipakai untuk menyusun path, dan keduanya tidak
divalidasi: key="../skills/evil/SKILL" menimpa SKILL.md, glob("../*") membaca
~/.tgagent dari dalam sandbox.
"""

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


# ---- symlink keluar sandbox pada tool yang menelusuri folder -----------------
# Temuan audit 2026-12-18: glob sudah menolak symlink, tapi regex_replace
# (menulis!), code_stats, dan python_security menelusuri folder dengan rglob
# tanpa resolve, jadi satu symlink di dalam sandbox cukup untuk membaca - dan
# pada regex_replace menimpa - berkas di luar sandbox.


async def test_regex_replace_does_not_write_through_symlink(sandbox, tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text('{"key": "rahasia"}\n')
    (sandbox / "link.json").symlink_to(outside)

    out = await tools.regex_replace(pattern="rahasia", repl="PWNED", path=".")

    assert out == "no matches", out
    assert outside.read_text() == '{"key": "rahasia"}\n'


async def test_regex_replace_still_edits_real_files_in_sandbox(sandbox):
    (sandbox / "own.json").write_text('{"key": "rahasia"}\n')
    out = await tools.regex_replace(pattern="rahasia", repl="aman", path=".")
    assert out == "edited 1 files", out
    assert (sandbox / "own.json").read_text() == '{"key": "aman"}\n'


async def test_code_stats_skips_symlink_out_of_sandbox(sandbox, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("a = 1\nb = 2\nc = 3\n")
    (sandbox / "link.py").symlink_to(outside)
    (sandbox / "own.py").write_text("d = 4\n")

    out = await tools.code_stats(path=".")

    assert "own.py" in out and "link.py" not in out, out


async def test_python_security_skips_symlink_out_of_sandbox(sandbox, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("import os\n\nos.system('id')\n")
    (sandbox / "link.py").symlink_to(outside)

    out = await tools.python_security(path=".")

    assert "link.py" not in out and "no risky patterns" in out, out


def test_inside_sandbox_rejects_symlink_and_outside_paths(sandbox, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n")
    (sandbox / "link.py").symlink_to(outside)

    assert policy.inside_sandbox(sandbox / "link.py") is None
    assert policy.inside_sandbox(outside) is None
    assert policy.inside_sandbox(sandbox) == sandbox.resolve()


def test_import_does_not_create_the_tgagent_home(tmp_path):
    """Audit 2026-12-18: paths.py membuat ~/.tgagent saat diimpor, jadi sekadar
    mengimpor paket (atau menjalankan `tgagent doctor` di mesin yang belum
    disetel) sudah menulis ke home pengguna."""
    import os
    import pathlib
    import subprocess
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    env = {k: v for k, v in os.environ.items() if k != "TGAGENT_HOME"}
    env["HOME"] = str(tmp_path)

    subprocess.run(
        [sys.executable, "-c", "import tgagent.paths, tgagent.policy, tgagent.store"],
        cwd=str(root),
        env=env,
        check=True,
        capture_output=True,
    )
    assert not (tmp_path / ".tgagent").exists()


def test_ensure_home_creates_what_the_bot_needs(tmp_path, monkeypatch):
    from tgagent import paths

    monkeypatch.setattr(paths, "HOME", tmp_path / ".tgagent")
    monkeypatch.setattr(paths, "TOOLS_DIR", paths.HOME / "tools")
    monkeypatch.setattr(paths, "SKILLS_DIR", paths.HOME / "skills")
    monkeypatch.setattr(paths, "AUDIT", paths.HOME / "audit.log")
    monkeypatch.setattr(paths, "ENV", paths.HOME / ".env")

    home = paths.ensure_home()

    assert home.is_dir() and (home / "tools").is_dir() and (home / "skills").is_dir()
    assert (home / "audit.log").exists()
