import pytest

from tgagent.config import Settings


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in (
        "TELEGRAM_BOT_TOKEN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "EXA_API_KEY",
        "WEB_SEARCH",
        "MODEL",
    ):
        monkeypatch.delenv(k, raising=False)


def test_missing_token(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN"):
        Settings()


def test_missing_key(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    with pytest.raises(ValueError, match="OPENAI_API_KEY or"):
        Settings()


def test_anthropic_only_ok(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("MODEL", "anthropic:claude-sonnet-5-5")
    s = Settings()
    assert s.ANTHROPIC_API_KEY == "a"


def test_exa_requires_key(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("WEB_SEARCH", "exa")
    with pytest.raises(ValueError, match="EXA_API_KEY"):
        Settings()


def test_bad_timezone_falls_back(monkeypatch):
    """13 Dec incident: TIMEZONE=Jakarta crashed the bot on every restart."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("TIMEZONE", "Jakarta")
    s = Settings()
    assert s.TIMEZONE == "Asia/Jakarta"


def test_good_timezone_kept(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("TIMEZONE", "Asia/Jakarta")
    assert Settings().TIMEZONE == "Asia/Jakarta"


def test_bad_search(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("WEB_SEARCH", "google")
    with pytest.raises(ValueError, match="WEB_SEARCH"):
        Settings()


def test_harden_env_tightens_world_readable(tmp_path):
    from tgagent import config

    f = tmp_path / ".env"
    f.write_text("X=1\n")
    f.chmod(0o664)
    config._harden_env(f)
    assert f.stat().st_mode & 0o777 == 0o600


def test_bad_allowed_ids_does_not_break_import(monkeypatch):
    """A typo in ALLOWED_USER_IDS used to raise at import time, so even
    `tgagent doctor` died with a bare ValueError before it could say why."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("ALLOWED_USER_IDS", "12345, abc")
    s = Settings(validate=False)
    assert s.ALLOWED_USER_IDS == {12345}


def test_bad_allowed_ids_refuses_to_start_with_a_clear_error(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("ALLOWED_USER_IDS", "12345, abc")
    with pytest.raises(ValueError, match="ALLOWED_USER_IDS.*abc"):
        Settings()


def test_allowed_ids_spaces_and_trailing_comma(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("ALLOWED_USER_IDS", " 111, 222 ,")
    assert Settings().ALLOWED_USER_IDS == {111, 222}
