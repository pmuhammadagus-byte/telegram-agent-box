from tgagent import tui


def test_env_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(tui, "ENV", tmp_path / ".env")
    tui.ENV.write_text(
        "# comment\nMODEL=openai:gpt-4o\nKEEP=1\n"
        "FAST_MODE=0\nAUTO_LEARN=0\nSCIENCE_RESEARCH=0\nALLOWED_USER_IDS=123\n"
    )
    loaded = tui.load_env()
    assert loaded["MODEL"] == "openai:gpt-4o"
    tui.save_env({"MODEL": "anthropic:claude-sonnet-5-5", "TELEGRAM_BOT_TOKEN": ""}, loaded)
    out = tui.load_env()
    assert out["MODEL"] == "anthropic:claude-sonnet-5-5"
    # Unknown keys are filtered out
    assert "KEEP" not in out
    # Settings without an editor field survive a save
    assert out["FAST_MODE"] == "0"
    assert out["AUTO_LEARN"] == "0"
    assert out["SCIENCE_RESEARCH"] == "0"
    assert out["ALLOWED_USER_IDS"] == "123"


def test_fields_cover_tools():
    names = {n for _, items in tui.TOOLS for n, _ in items}
    assert {"bash", "read_file", "web_search", "python_security", "market_quote"} <= names


def test_flags_tools_registered():
    from tgagent import tools
    reg = {f.__name__ for f in tools.ALL}
    names = {n for _, items in tui.TOOLS for n, _ in items}
    assert names - {"web_search"} <= reg
