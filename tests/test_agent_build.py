"""Build tests: both web-search backends must construct without error."""


def test_run_agent_injects_context(scripted, monkeypatch):
    """Every prompt must carry GitHub user + live context, question last."""
    import asyncio

    from pydantic_ai.messages import ModelResponse, TextPart

    import tgagent.agent as agent_mod

    captured = {}

    def model(messages, info):
        captured["last"] = messages[-1]
        return ModelResponse(parts=[TextPart("ok")])

    scripted(model)
    monkeypatch.setenv("GITHUB_USER", "akun-contoh")  # tidak ada default bawaan lagi
    out = asyncio.run(agent_mod.run_agent("hitung repo saya"))
    assert out == "ok"
    assert "akun-contoh" in captured["last"].instructions
    assert "jangan tanya lagi" in captured["last"].instructions
    assert captured["last"].parts[-1].content == "hitung repo saya"


def _capability_tool_names(agent):
    """Tool names contributed by the agent's capabilities (ExaSearch et al.)."""
    names = set()
    for toolset in agent._cap_toolsets:
        for wrapped in getattr(toolset, "toolsets", [toolset]):
            inner = getattr(wrapped, "wrapped", wrapped)
            names |= set(getattr(inner, "tools", {}))
    return names


def test_build_with_exa(monkeypatch):
    """Exa must be selectable and build even with a placeholder key.

    Exa is a capability now (`ExaSearch` from pydantic-ai-harness), not the
    deprecated `exa_search_tool`; it brings `web_search` + `get_page`.
    """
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
    assert {"web_search", "get_page"} <= _capability_tool_names(a)
    assert "exa_search" not in a._function_toolset.tools


def test_build_with_exa_emits_no_deprecation_warning(monkeypatch):
    """The whole point of the migration: no deprecation warning, from either
    pydantic-ai or pydantic-ai-harness (`num_results` is the harness one)."""
    import warnings

    from pydantic_ai._warnings import PydanticAIDeprecationWarning
    from pydantic_ai_harness import HarnessDeprecationWarning

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("WEB_SEARCH", "exa")
    monkeypatch.setenv("EXA_API_KEY", "exa-dummy-key")
    monkeypatch.setenv("MODEL", "openai:gpt-4o")

    import tgagent.agent as agent_mod
    from tgagent.config import Settings

    monkeypatch.setattr(agent_mod, "_agent", None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        agent_mod.build(Settings())
    noisy = (PydanticAIDeprecationWarning, HarnessDeprecationWarning)
    assert [w for w in caught if issubclass(w.category, noisy)] == []


def test_exa_arg_name_follows_the_installed_harness():
    """0.68 me-rename `num_results` -> `max_results`; nama lama masih jalan tapi
    memunculkan HarnessDeprecationWarning. Bentuk dataclass kedua versi diuji
    supaya proyek tetap boleh memakai harness >=0.54 (Python 3.10 masih didukung)."""
    import dataclasses

    from tgagent.agent import EXA_RESULTS, _exa_results_kwargs

    @dataclasses.dataclass
    class Old:  # 0.54-0.67: hanya num_results
        num_results: int = 5

    @dataclasses.dataclass
    class New:  # >=0.68: max_results, alias lama ikut ada
        max_results: int = 5
        num_results: int | None = None

    assert _exa_results_kwargs(Old) == {"num_results": EXA_RESULTS}
    assert _exa_results_kwargs(New) == {"max_results": EXA_RESULTS}


def test_exa_search_from_the_installed_harness_is_warning_free():
    """Bukti langsung: dengan nama argumen hasil introspeksi, ExaSearch yang
    benar-benar terpasang tidak mengeluh sama sekali."""
    import warnings

    from pydantic_ai_harness import HarnessDeprecationWarning
    from pydantic_ai_harness.exa import ExaSearch

    from tgagent.agent import EXA_RESULTS, _exa_results_kwargs

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cap = ExaSearch(**_exa_results_kwargs(ExaSearch))
    assert [w for w in caught if issubclass(w.category, HarnessDeprecationWarning)] == []
    got = getattr(cap, "max_results", None) or getattr(cap, "num_results", None)
    assert got == EXA_RESULTS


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
