"""install.sh: sidik jari kode terpasang (R-8d).

Install resmi dijalankan sebagai `curl | bash`, jadi tidak ada checksum dari
GitHub yang bisa dipakai memverifikasi isi kode. Yang bisa dilakukan: cetak
sidik jari isi kode setelah checkout, dan berhenti kalau pemilik sudah
menentukan `TGAGENT_SHA256` dan nilainya tidak cocok.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[1] / "install.sh"


def _bash(script: str, **kw):
    return subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, timeout=120, check=False, **kw
    )


def _fn(name: str) -> str:
    """Ambil satu definisi fungsi dari install.sh apa adanya."""
    text = INSTALL.read_text()
    start = text.index(f"{name}() {{")
    end = text.index("\n}\n", start) + 3
    return text[start:end]


def test_script_is_valid_bash():
    out = _bash(f"bash -n {INSTALL}")
    assert out.returncode == 0, out.stderr


def test_exposes_fingerprint_and_opt_in_check():
    text = INSTALL.read_text()
    assert "TGAGENT_SHA256" in text
    assert "tree_hash" in text and "digest" in text
    assert "sidik jari tidak cocok" in text


@pytest.mark.skipif(shutil.which("git") is None, reason="git tidak ada")
def test_tree_hash_matches_git_archive(tmp_path):
    if shutil.which("sha256sum") is None and shutil.which("shasum") is None:
        pytest.skip("tidak ada sha256sum/shasum")
    repo = tmp_path / "repo"
    repo.mkdir()
    run = lambda *a: subprocess.run(a, cwd=repo, capture_output=True, text=True, check=True)
    run("git", "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("isi\n")
    (repo / "sub").mkdir()
    (repo / "sub" / "b.txt").write_text("lain\n")
    run("git", "add", "-A")
    run("git", "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "x")

    script = f'{_fn("digest")}\n{_fn("tree_hash")}\ntree_hash "{repo}"'
    got = _bash(script)
    assert got.returncode == 0, got.stderr
    expected = subprocess.run(
        f"git -C {repo} archive --format=tar HEAD | sha256sum | cut -d' ' -f1",
        shell=True,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert got.stdout.strip() == expected
    assert len(got.stdout.strip()) == 64

    # Isi berubah -> sidik jari berubah (deteksi perubahan kode).
    (repo / "a.txt").write_text("diubah\n")
    run("git", "add", "-A")
    run("git", "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "y")
    changed = _bash(script).stdout.strip()
    assert changed and changed != expected


@pytest.mark.skipif(shutil.which("git") is None, reason="git tidak ada")
def test_install_stops_on_wrong_fingerprint(tmp_path):
    """TGAGENT_SHA256 yang salah harus menghentikan install sebelum memasang apa pun."""
    repo = tmp_path / "src"
    repo.mkdir()
    run = lambda *a: subprocess.run(a, cwd=repo, capture_output=True, text=True, check=True)
    run("git", "init", "-q", "-b", "main")
    (repo / "pyproject.toml").write_text("[project]\nname='tgagent'\nversion='0'\n")
    run("git", "add", "-A")
    run("git", "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "x")

    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(tmp_path / "home"),
        "TGAGENT_REPO": f"file://{repo}",
        "TGAGENT_DIR": str(tmp_path / "app"),
        "TGAGENT_NO_SETUP": "1",
        "TGAGENT_SHA256": "0" * 64,
    }
    (tmp_path / "home").mkdir()
    out = subprocess.run(
        ["bash", str(INSTALL)], capture_output=True, text=True, env=env, timeout=120, check=False
    )
    assert out.returncode != 0
    assert "sidik jari tidak cocok" in out.stdout + out.stderr
    assert not (tmp_path / "app" / ".venv").exists()
