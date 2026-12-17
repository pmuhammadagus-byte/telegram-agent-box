"""Rendah (audit 17 Des 2026, temuan R-1): instalasi yang bisa diulang.

Semua dependensi hanya punya batas bawah dan tidak ada berkas kunci, jadi dua
instalasi di hari berbeda bisa mendapat kombinasi paket yang berbeda tanpa ada
yang mengujinya. Kombinasi seperti itu sudah pernah mematikan bot (aiogram 3.33
di Python 3.11). Tes ini menjaga tiga hal: batas atas ada di setiap dependensi,
`uv.lock` ada dan melacak proyek ini, dan `requirements.lock` memakai versi
persis (bukan rentang) supaya `install.sh` memasang kombinasi yang sama.
"""

import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _deps() -> list[str]:
    tomllib = pytest.importorskip("tomllib")
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return pyproject["project"]["dependencies"]


def test_every_runtime_dependency_has_an_upper_bound():
    """Rentang terbuka berarti versi mayor berikutnya masuk sendiri saat install."""
    tanpa_batas = [d for d in _deps() if "<" not in d]
    assert tanpa_batas == [], f"dependensi tanpa batas atas: {tanpa_batas}"


def test_uv_lock_exists_and_tracks_this_project():
    lock = ROOT / "uv.lock"
    assert lock.is_file(), "uv.lock hilang: instalasi tidak lagi bisa diulang"
    text = lock.read_text()
    assert 'name = "telegram-agent-box"' in text, "uv.lock bukan milik proyek ini"
    assert "requires-python" in text, "uv.lock tidak menyebut versi Python yang didukung"


def test_requirements_lock_pins_exact_versions():
    """Bentuk pip dari uv.lock: yang dipakai install.sh di mesin pengguna."""
    req = ROOT / "requirements.lock"
    assert req.is_file(), "requirements.lock hilang: install.sh kembali pakai versi terbaru"
    baris = [
        ln for ln in req.read_text().splitlines()
        if ln and not ln.startswith(("#", " ", "-"))
    ]
    assert baris, "requirements.lock kosong"
    longgar = [ln for ln in baris if "==" not in ln.split(";")[0]]
    assert longgar == [], f"tidak dipin ke versi persis: {longgar}"
