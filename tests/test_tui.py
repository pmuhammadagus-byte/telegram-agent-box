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
    assert {"bash", "read_file", "web_search", "python_security"} <= names


def test_flags_tools_registered():
    from tgagent import tools

    reg = {f.__name__ for f in tools.ALL}
    names = {n for _, items in tui.TOOLS for n, _ in items}
    assert names - {"web_search"} <= reg


def test_big_banner_renders_5_rows():
    rows = tui.big_text("TG AGENT")
    assert len(rows) == 5 and all(rows)
    assert len(tui.banner_markup().plain.splitlines()) == 5


def test_config_checks_flag_missing_pieces():
    checks = {label: ok for ok, label, _ in tui.config_checks({})}
    assert checks["Bot token"] is False and checks["API key LLM"] is False
    full = {"TELEGRAM_BOT_TOKEN": "1:a", "ANTHROPIC_API_KEY": "k", "ALLOWED_USER_IDS": "1"}
    assert all(ok for ok, *_ in tui.config_checks(full))
    assert not tui.config_checks({**full, "WEB_SEARCH": "exa"})[3][0]


async def test_shortcuts_switch_tabs_and_edit(tmp_path, monkeypatch):
    """Digits must switch tabs, not leak into the hidden editor; Enter edits a setting."""
    from textual.widgets import Input, ListView, TabbedContent

    monkeypatch.setattr(tui, "ENV", tmp_path / ".env")
    app = tui.AgentApp()
    async with app.run_test(size=(120, 38)) as pilot:
        await pilot.press("3")
        assert app.query_one(TabbedContent).active == "tools"
        assert app.query_one("#editor", Input).value == ""
        await pilot.press("2")
        assert app.query_one(TabbedContent).active == "settings"
        app.query_one("#settings-list", ListView).focus()
        await pilot.press("enter")
        ed = app.query_one("#editor", Input)
        assert ed.display and app.focused is ed and ed.password
        await pilot.press("x", "enter")
        assert app.values["TELEGRAM_BOT_TOKEN"] == "x" and not ed.display
        await pilot.press("s")
    assert tui.load_env()["TELEGRAM_BOT_TOKEN"] == "x"


def test_save_env_is_owner_only_and_atomic(tmp_path, monkeypatch):
    """.env holds the bot token and API keys: the plain write_text left it at
    the umask default (0644), readable by every other local user."""
    monkeypatch.setattr(tui, "ENV", tmp_path / ".env")
    (tmp_path / ".env").write_text("OLD=1\n")
    (tmp_path / ".env").chmod(0o644)

    tui.save_env({"TELEGRAM_BOT_TOKEN": "1:x"}, {})

    assert (tmp_path / ".env").stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / ".env.tmp").exists(), "the temp file must be replaced, not left"
    assert tui.load_env()["TELEGRAM_BOT_TOKEN"] == "1:x"
