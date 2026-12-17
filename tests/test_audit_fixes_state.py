"""Regression test temuan audit 2026-12-16 (SEDANG): izin file state, mcp.json
rusak yang menggagalkan balasan, SSRF lewat redirect di browser_screenshot, dan
pin versi aiogram.
"""

import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ModelResponse, TextPart

from tgagent import agent, mcp, paths, policy, store, viktor_tools


# ---- SEDANG: izin file state ------------------------------------------------


def test_private_dir_and_file_modes(tmp_path):
    d = tmp_path / "state"
    f = tmp_path / "store.db"
    paths.private_dir(d)
    paths.private_file(f)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_existing_permissive_file_is_tightened_not_touched(tmp_path):
    """File lama 0644 dirapikan mode-nya, isinya tidak diubah/dihapus."""
    old = tmp_path / "old.db"
    old.write_text("data lama")
    os.chmod(old, 0o644)
    paths.private_file(old)
    assert stat.S_IMODE(old.stat().st_mode) == 0o600
    assert old.read_text() == "data lama"


def test_store_db_is_created_0600():
    store.add(1, "user", "isi chat privat")
    mode = stat.S_IMODE(Path(store.DB).stat().st_mode)
    assert mode == 0o600, oct(mode)


# ---- SEDANG: mcp.json rusak tidak boleh menggagalkan balasan ------------------


def test_servers_or_error_reports_broken_config():
    mcp.MCP_CONFIG.write_text("{ ini bukan json")
    servers, err = mcp.servers_or_error()
    assert servers == {} and err


async def test_broken_mcp_json_does_not_fail_the_turn(scripted):
    """Dulu mcp.servers() dipanggil di luar try: semua balasan gagal dengan
    pesan "cek API key" padahal mcp.json yang rusak."""
    mcp.MCP_CONFIG.write_text("{ ini bukan json")
    scripted(lambda messages, info: ModelResponse(parts=[TextPart("Jawaban normal.")]))
    reply = await agent.run_agent("halo", [])
    assert "Jawaban normal." in reply
    assert "API key" not in reply
    assert "mcp.json" in reply


# ---- SEDANG: SSRF lewat redirect di browser_screenshot -----------------------


class _Route:
    """Stand-in Playwright Route (playwright tidak dipasang di lingkungan test)."""

    def __init__(self, url):
        self.request = SimpleNamespace(url=url)
        self.aborted = False
        self.continued = False

    async def abort(self, reason=None):
        self.aborted = True

    async def continue_(self):
        self.continued = True


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9222/json",  # target hop redirect / subresource
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.10:8080/admin",
        "http://mongodb.internal:27017/",
    ],
)
async def test_browser_guard_blocks_private_targets(url, monkeypatch):
    monkeypatch.setattr(
        policy.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.0.0.7", 0))]
    )
    route = _Route(url)
    await viktor_tools._guard_request(route)
    assert route.aborted and not route.continued


async def test_browser_guard_allows_public_and_non_http():
    for url in ("https://93.184.216.34/index.html", "data:text/html,<b>x</b>"):
        route = _Route(url)
        await viktor_tools._guard_request(route)
        assert route.continued and not route.aborted, url


# ---- SEDANG: pin aiogram ------------------------------------------------------


def test_aiogram_upper_bound_is_pinned():
    """aiogram>=3.33 mati di Python 3.11 ("unhashable type: 'FailFast'"), jadi
    fresh install harus tetap terkunci di bawahnya."""
    tomllib = pytest.importorskip("tomllib")
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    deps = tomllib.loads(pyproject.read_text())["project"]["dependencies"]
    spec = next(d for d in deps if d.startswith("aiogram"))
    assert "<3.33" in spec.replace(" ", ""), spec
