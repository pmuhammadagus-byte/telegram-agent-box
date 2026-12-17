"""Temuan audit R-2 (17 Des 2026): `run_pytest`/`run_target` memanggil
`.venv/bin/python` tanpa cek apa pun. Di proyek tanpa venv perintahnya berhenti
dengan "No such file or directory" (exit 127) sementara agen melaporkan "test
gagal" — padahal pytest tidak pernah jalan. Kini interpreter yang ada dipakai,
dan kalau tidak ada satu pun yang bisa, jawabannya satu pesan yang jelas.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tgagent import policy, tools

BASH = shutil.which("bash") or "/bin/bash"


def _run_shell(script: str, cwd: Path, path_env: str | None = None):
    env = dict(os.environ)
    if path_env is not None:
        env["PATH"] = path_env
    return subprocess.run([BASH, "-c", script], cwd=cwd, env=env,
                          capture_output=True, text=True)


def _fake_python(bin_dir: Path, name: str = "python3", *, has_pytest: bool) -> Path:
    """Skrip kecil yang meniru interpreter; `-c "import pytest"` bisa berhasil/gagal."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    f = bin_dir / name
    body = '#!/bin/sh\ncase "$*" in *"import pytest"*) exit %d;; esac\nexit 0\n' % (
        0 if has_pytest else 1)
    f.write_text(body)
    f.chmod(0o755)
    return f


PICK = 'echo "PYPICK=$PYPICK"\n'


def test_snippet_tries_project_venv_first():
    snippet = tools._py_pick_snippet()
    assert snippet.startswith("for py in .venv/bin/python python3 python; do")
    assert "import pytest" not in snippet


def test_snippet_checks_pytest_only_when_needed():
    assert '"$py" -c "import pytest"' in tools._py_pick_snippet(need_pytest=True)


def test_picks_an_interpreter_that_exists(tmp_path):
    """Interpreter dari PATH dipakai saat tidak ada .venv (dulu: exit 127)."""
    _fake_python(tmp_path / "bin", has_pytest=True)
    p = _run_shell(tools._py_pick_snippet() + PICK, tmp_path,
                   path_env=str(tmp_path / "bin"))
    assert p.returncode == 0 and p.stdout.strip() == "PYPICK=python3"


def test_project_venv_wins_when_it_can_run(tmp_path):
    """Kalau proyek punya venv sendiri, itu yang dipakai."""
    venv = tmp_path / ".venv" / "bin"
    _fake_python(venv, name="python", has_pytest=True)
    _fake_python(tmp_path / "bin", has_pytest=True)
    p = _run_shell(tools._py_pick_snippet(need_pytest=True) + PICK, tmp_path,
                   path_env=str(tmp_path / "bin"))
    assert p.stdout.strip() == "PYPICK=.venv/bin/python"


def test_venv_without_pytest_falls_through_to_path(tmp_path):
    """Venv yang ada tapi tanpa pytest tidak boleh bikin laporan 'test gagal'."""
    _fake_python(tmp_path / ".venv" / "bin", name="python", has_pytest=False)
    _fake_python(tmp_path / "bin", has_pytest=True)
    p = _run_shell(tools._py_pick_snippet(need_pytest=True) + PICK, tmp_path,
                   path_env=str(tmp_path / "bin"))
    assert p.stdout.strip() == "PYPICK=python3"


def test_nothing_usable_gives_one_clear_message(tmp_path):
    p = _run_shell(tools._py_pick_snippet(need_pytest=True), tmp_path,
                   path_env="/nonexistent")
    assert p.returncode == 127
    assert "ERROR: tidak ada Python dengan pytest" in p.stdout
    assert "No such file or directory" not in p.stdout


@pytest.mark.skipif(not policy.have_bwrap(),
                    reason="butuh bubblewrap untuk menjalankan bash di sandbox")
async def test_run_pytest_without_venv_says_so(monkeypatch, tmp_path):
    """Uji ujung-ke-ujung: tanpa .venv hasilnya jujur, bukan 'test gagal'."""
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n")
    out = await tools.run_pytest(path=".")
    assert "No such file or directory" not in out
    assert ("ERROR: tidak ada Python" in out) or ("passed" in out), out
