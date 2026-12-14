"""Build tests: both web-search backends must construct without error."""

import os


def test_run_agent_injects_context(monkeypatch):
    """Every prompt must carry GitHub user + no-gh-auth context."""
    import asyncio

    import tgagent.agent as agent_mod

    captured = {}

    class FakeAgent:
        async def run(self, prompt, message_history=None, instructions=None):
            captured["prompt"] = prompt
            captured["instructions"] = instructions
            return type("R", (), {"output": "ok"})()

    monkeypatch.setattr(agent_mod, "build", lambda: FakeAgent())
    out = asyncio.run(agent_mod.run_agent("hitung repo saya"))
    assert out == "ok"
    assert "pmuhammadagus-byte" in captured["instructions"]
    assert "jangan tanya lagi" in captured["instructions"]
    assert captured["prompt"] == "hitung repo saya"  # the question is the user prompt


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
