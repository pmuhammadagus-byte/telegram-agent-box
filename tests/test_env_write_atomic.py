"""Temuan audit R-5 (17 Des 2026): penulis ~/.tgagent/.env.

Nama file sementara dibuat dengan `with_suffix(".env.tmp")`, dan untuk
`~/.tgagent/.env` hasilnya `.env.env.tmp` — nama menyesatkan, dan file itu tidak
pernah dibersihkan kalau penulisan gagal. Isinya seluruh token, jadi sisa file
seperti itu bukan sekadar sampah.
"""

import pytest

from tgagent import mcp, paths


def _env_files(tmp_path) -> list[str]:
    return sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".env"))


def test_write_env_leaves_no_tmp_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    monkeypatch.setattr(paths, "ENV", env)
    mcp._write_env(["A=1"])
    assert env.read_text() == "A=1\n"
    assert _env_files(tmp_path) == [".env"]
    assert env.stat().st_mode & 0o777 == 0o600


def test_write_env_cleans_up_when_the_swap_fails(tmp_path, monkeypatch):
    """Gagal menulis = file lama tetap utuh dan tidak ada sisa file token."""
    env = tmp_path / ".env"
    env.mkdir()  # os.replace(file -> directory) selalu gagal
    monkeypatch.setattr(paths, "ENV", env)
    with pytest.raises(OSError):
        mcp._write_env(["SECRET=2"])
    assert _env_files(tmp_path) == [".env"], "sisa .env.tmp dibersihkan"
    assert not (tmp_path / ".env.env.tmp").exists()


def test_set_and_unset_env_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "ENV", tmp_path / ".env")
    monkeypatch.delenv("MCP_DEMO_TOKEN", raising=False)
    mcp.set_env("MCP_DEMO_TOKEN", "s3cret")
    assert (tmp_path / ".env").read_text() == "MCP_DEMO_TOKEN=s3cret\n"
    mcp.unset_env("MCP_DEMO_TOKEN")
    assert "MCP_DEMO_TOKEN" not in (tmp_path / ".env").read_text()
    assert _env_files(tmp_path) == [".env"]
