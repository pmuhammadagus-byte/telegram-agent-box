"""Graceful degradation: a broken external piece (MCP connector, web-search
backend, network) must never cost the user a whole reply, and a turn whose
tools already ran must never be re-run."""

import httpx
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

from tgagent import agent, tools

# ---- degradation ladder -------------------------------------------------------


async def test_search_backend_failure_degrades_to_bare_agent(scripted, monkeypatch):
    """Search API down: the reply still arrives, from the agent without search."""
    from tgagent import mcp

    monkeypatch.setattr(mcp, "load_toolsets", list)
    calls = []

    def model(messages, info):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("exa web_search: 503 Service Unavailable")
        return ModelResponse(parts=[TextPart("Jawaban tanpa pencarian.")])

    scripted(model)
    reply = await agent.run_agent("cari berita AI terbaru", [])
    assert reply.startswith("Jawaban tanpa pencarian.")
    assert "pencarian web gagal dipakai kali ini" in reply
    assert len(calls) == 2  # exactly one degraded retry


async def test_two_broken_pieces_report_both_notes(scripted, monkeypatch):
    """Dead connector AND dead search backend: the last rung answers and says so."""
    from tgagent import mcp

    # URL loopback: guard anti-SSRF URL connector (R-8) dimatikan supaya entry
    # ini benar-benar dicoba lalu gagal, bukan dilewati saat mcp.json dimuat.
    monkeypatch.setenv("TGAGENT_ALLOW_PRIVATE_NET", "1")
    mcp.add("dead", "http://127.0.0.1:9/mcp", "test-token")
    calls = []

    def model(messages, info):
        calls.append(1)
        if len(calls) == 1:  # rung with no MCP also fails
            raise RuntimeError("web_search: 502 Bad Gateway")
        return ModelResponse(parts=[TextPart("Jawaban tanpa dua-duanya.")])

    scripted(model)
    reply = await agent.run_agent("halo", [])
    assert reply.startswith("Jawaban tanpa dua-duanya.")
    assert "konektor MCP gagal dipakai kali ini" in reply
    assert "pencarian web gagal dipakai kali ini" in reply
    assert len(calls) == 2


async def test_failure_after_tools_ran_is_not_retried(scripted):
    """Tools with side effects must run once: after them the turn reports the
    failure instead of replaying the turn on a lower rung."""
    calls = []

    def model(messages, info):
        calls.append(1)
        if len(calls) == 1:
            return ModelResponse(
                parts=[ToolCallPart("write_file", {"path": "sekali.txt", "content": "sekali"})]
            )
        raise RuntimeError("model mati setelah tool jalan")

    scripted(model)
    out = await agent.run_agent("tulis file sekali.txt", [])
    assert "Yang sudah dikerjakan sebelum gagal" in out
    assert "menulis file sekali.txt" in out  # ringkasan manusia, bukan nama tool
    assert "write_file" not in out
    assert len(calls) == 2  # no degraded re-run


def test_bare_agent_reuses_the_built_model(scripted):
    """The last rung must use the same model (the test/owner seam), no rebuild."""
    scripted(lambda m, i: ModelResponse(parts=[TextPart("ok")]))
    agent.build()
    assert agent._bare is None  # built lazily, only if needed
    bare = agent._bare_agent()
    assert bare is agent._bare_agent()  # cached
    assert bare.model is agent.build().model


# ---- errors are safe to show in chat -----------------------------------------


def test_error_reply_redacts_tokens():
    exc = RuntimeError("401 Unauthorized: Bearer sk-live-abcdef1234567890 rejected")
    out = agent._error_reply(exc)
    assert "sk-live-abcdef1234567890" not in out
    assert "[RAHASIA]" in out


def test_error_reply_keeps_the_real_cause():
    """A generic failure is not hidden behind 'terjadi error' alone."""
    out = agent._error_reply(RuntimeError("schema JSON tidak cocok di baris 12"))
    assert "schema JSON tidak cocok di baris 12" in out
    # Galat yang bukan dari lapisan model (17 Des 2026): saran "cek API key /
    # MODEL / base URL dengan tgagent doctor" hanya menyesatkan, jadi tidak lagi
    # dipasang untuk kegagalan perkakas. Detail penyebabnya tetap ditampilkan.
    assert "doctor" not in out


def test_safe_text_strips_control_characters():
    assert "\n" not in agent._safe_text(RuntimeError("baris1\nbaris2\tx\x00"))


# ---- network failures in the web tools ---------------------------------------


class _BoomClient:
    def __init__(self, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, *a, **k):
        raise httpx.ConnectError("[Errno -2] Name or service not known")


async def test_web_fetch_network_error_is_actionable(monkeypatch):
    monkeypatch.setattr(tools.httpx, "AsyncClient", _BoomClient)
    out = await tools.web_fetch(url="https://tidak-ada.example/halaman")
    assert out.startswith("ERROR: gagal mengakses tidak-ada.example")
    assert "ConnectError" in out and "browser_screenshot" in out


async def test_http_request_network_error_is_actionable(monkeypatch):
    monkeypatch.setattr(tools.httpx, "AsyncClient", _BoomClient)
    out = await tools.http_request(url="https://tidak-ada.example/api")
    assert out.startswith("ERROR: gagal mengakses tidak-ada.example")


async def test_web_fetch_timeout_names_the_host(monkeypatch):
    class _SlowClient(_BoomClient):
        def stream(self, *a, **k):
            raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(tools.httpx, "AsyncClient", _SlowClient)
    out = await tools.web_fetch(url="https://lambat.example/")
    assert "lambat.example" in out and "ReadTimeout" in out
