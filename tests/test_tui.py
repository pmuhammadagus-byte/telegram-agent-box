from tgagent import tui


def test_env_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(tui, "ENV", tmp_path / ".env")
    tui.ENV.write_text("# comment\nMODEL=openai:gpt-4o\nKEEP=1\n")
    loaded = tui.load_env()
    assert loaded["MODEL"] == "openai:gpt-4o"
    tui.save_env({"MODEL": "anthropic:claude-sonnet-5-5", "TELEGRAM_BOT_TOKEN": ""}, loaded)
    out = tui.load_env()
    assert out["MODEL"] == "anthropic:claude-sonnet-5-5"
    # Unknown keys are filtered out
    assert "KEEP" not in out


def test_fields_cover_tools():
    names = {n for n, _ in tui.TOOLS}
    assert {"bash", "read_file", "web_search"} <= names
