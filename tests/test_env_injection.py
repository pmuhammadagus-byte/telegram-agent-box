"""~/.tgagent/.env hanya boleh menyetel kunci miliknya sendiri.

File itu memang tempat token, tapi isinya tidak boleh mengubah lingkungan
proses: variabel dari systemd/host dan kunci proses-kritis (PATH, LD_PRELOAD,
PYTHONPATH, ...) tetap milik host, sedangkan token yang diputar pemilik harus
langsung terpakai di turn berikutnya tanpa restart.
"""
import os

from tgagent import mcp, paths


def _fresh(monkeypatch):
    monkeypatch.setattr(mcp, "_from_env_file", set())


def test_env_file_does_not_override_host_or_process_keys(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setenv("MCP_HOST_TOKEN", "dari-systemd")
    monkeypatch.setattr(paths, "ENV", paths.ENV.parent / "t-env-1")
    paths.ENV.write_text("MCP_HOST_TOKEN=dari-file\n"
                         "MCP_NEW_TOKEN=baru\n"
                         "PATH=/tmp/jahat\n"
                         "LD_PRELOAD=/tmp/jahat.so\n")
    before_path = os.environ["PATH"]
    mcp.load_env_file()
    assert os.environ["MCP_HOST_TOKEN"] == "dari-systemd"   # host menang
    assert os.environ["MCP_NEW_TOKEN"] == "baru"            # kunci baru: diisi
    assert os.environ["PATH"] == before_path
    assert "LD_PRELOAD" not in os.environ


def test_rotated_token_in_file_is_used_without_restart(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(paths, "ENV", paths.ENV.parent / "t-env-2")
    mcp.set_env("MCP_ROT_TOKEN", "lama")
    mcp.load_env_file()
    assert os.environ["MCP_ROT_TOKEN"] == "lama"
    mcp.set_env("MCP_ROT_TOKEN", "baru")
    mcp.load_env_file()
    assert os.environ["MCP_ROT_TOKEN"] == "baru"
    mcp.unset_env("MCP_ROT_TOKEN")
    assert "MCP_ROT_TOKEN" not in os.environ
    assert "MCP_ROT_TOKEN" not in mcp._from_env_file


def test_owner_edited_line_still_rotates(monkeypatch):
    """Pemilik mengedit .env langsung (bukan lewat set_env): file tetap menang."""
    _fresh(monkeypatch)
    monkeypatch.setattr(paths, "ENV", paths.ENV.parent / "t-env-3")
    mcp.set_env("MCP_EDIT_TOKEN", "lama")
    mcp.load_env_file()
    paths.ENV.write_text("MCP_EDIT_TOKEN=diedit\n")
    mcp.load_env_file()
    assert os.environ["MCP_EDIT_TOKEN"] == "diedit"
