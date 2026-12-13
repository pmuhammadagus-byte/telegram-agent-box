"""Build tests: both web-search backends must construct without error."""

import os


def test_run_agent_injects_context(scripted):
    """Every prompt must carry GitHub user + live context, question last."""
    import asyncio

    from pydantic_ai.messages import ModelResponse, TextPart

    import tgagent.agent as agent_mod

    captured = {}

    def model(messages, info):
        captured["last"] = messages[-1]
        return ModelResponse(parts=[TextPart("ok")])

    scripted(model)
    out = asyncio.run(agent_mod.run_agent("hitung repo saya"))
    assert out == "ok"
    assert "pmuhammadagus-byte" in captured["last"].instructions
    assert "jangan tanya lagi" in captured["last"].instructions
    assert captured["last"].parts[-1].content == "hitung repo saya"


def test_build_with_exa(monkeypatch):
    """Exa must be selectable and build even with a placeholder key."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("WEB_SEARCH", "exa")
    monkeypatch.setenv("EXA_API_KEY", "exa-dummy-key")
    monkeypatch.setenv("MODEL", "openai:gpt-4o")

    import tgagent.agent as agent_mod
    from tgagent.config import Settings

    # reset cached agent built by other tests
    monkeypatch.setattr(agent_mod, "_agent", None)
    a = agent_mod.build(Settings())
    names = " ".join(t.name for t in a._function_toolset.tools.values())
    assert "exa_search" in names


def test_build_with_duckduckgo(monkeypatch):
    """Default duckduckgo backend must still build."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("WEB_SEARCH", "duckduckgo")
    monkeypatch.setenv("MODEL", "openai:gpt-4o")

    import tgagent.agent as agent_mod
    from tgagent.config import Settings

    monkeypatch.setattr(agent_mod, "_agent", None)
    a = agent_mod.build(Settings())
    names = " ".join(t.name for t in a._function_toolset.tools.values())
    assert "search" in names.lower() or "duckduckgo" in names.lower()
