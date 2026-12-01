import pytest

from tgagent.config import Settings


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("TELEGRAM_BOT_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
              "EXA_API_KEY", "WEB_SEARCH", "MODEL", "MARKET_API",
              "TWELVEDATA_API_KEY", "GOLDIO_API_KEY"):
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


def test_bad_search(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("WEB_SEARCH", "google")
    with pytest.raises(ValueError, match="WEB_SEARCH"):
        Settings()

def test_market_bad_provider(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("MARKET_API", "yahoo")
    with pytest.raises(ValueError, match="MARKET_API"):
        Settings()

def test_twelvedata_requires_key(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("MARKET_API", "twelvedata")
    with pytest.raises(ValueError, match="TWELVEDATA_API_KEY"):
        Settings()

def test_twelvedata_ok(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("MARKET_API", "twelvedata")
    monkeypatch.setenv("TWELVEDATA_API_KEY", "k")
    assert Settings().TWELVEDATA_API_KEY == "k"
