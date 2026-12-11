import os
from pathlib import Path

from dotenv import load_dotenv

from tgagent.paths import ENV

load_dotenv(ENV)


class Settings:
    TELEGRAM_BOT_TOKEN: str
    OPENAI_API_KEY: str
    ANTHROPIC_API_KEY: str
    EXA_API_KEY: str
    MODEL: str
    WEB_SEARCH: str
    SANDBOX_ROOT: str
    ALLOWED_USER_IDS: set[int]
    AUTH_CODE: str
    OPENAI_BASE_URL: str
    GITHUB_USER: str
    AUTO_LEARN: bool
    SCIENCE_RESEARCH: bool
    FAST_MODE: bool
    MARKET_API: str
    TWELVEDATA_API_KEY: str
    GOLDIO_API_KEY: str
    TIMEZONE: str

    @staticmethod
    def _int_set(raw: str) -> set[int]:
        return {int(x) for x in raw.replace(" ", "").split(",") if x}

    def __init__(self, validate: bool = True) -> None:
        self.TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
        self.ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
        self.EXA_API_KEY = os.getenv("EXA_API_KEY", "")
        self.MODEL = os.getenv("MODEL", "openai:gpt-4o")
        self.WEB_SEARCH = os.getenv("WEB_SEARCH", "duckduckgo").lower()
        self.SANDBOX_ROOT = str(
            Path(os.getenv("SANDBOX_ROOT", "~/tgagent-workspace")).expanduser().resolve()
        )
        self.OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "")
        self.ALLOWED_USER_IDS = self._int_set(os.getenv("ALLOWED_USER_IDS", ""))
        self.AUTH_CODE = os.getenv("AUTH_CODE", "")
        self.GITHUB_USER = os.getenv("GITHUB_USER", "pmuhammadagus-byte")
        self.AUTO_LEARN = os.getenv("AUTO_LEARN", "1") not in ("0", "false", "no")
        self.SCIENCE_RESEARCH = os.getenv("SCIENCE_RESEARCH", "1") not in ("0", "false", "no")
        self.FAST_MODE = os.getenv("FAST_MODE", "1") not in ("0", "false", "no")
        self.MARKET_API = os.getenv("MARKET_API", "").lower()
        self.TWELVEDATA_API_KEY = os.getenv("TWELVEDATA_API_KEY", "")
        self.GOLDIO_API_KEY = os.getenv("GOLDIO_API_KEY", "")
        self.TIMEZONE = os.getenv("TIMEZONE", "Asia/Jakarta")
        if validate:
            self.check()

    def check(self) -> "Settings":
        if not self.TELEGRAM_BOT_TOKEN:
            raise ValueError("TELEGRAM_BOT_TOKEN is required")
        if not (self.OPENAI_API_KEY or self.ANTHROPIC_API_KEY):
            raise ValueError("OPENAI_API_KEY or ANTHROPIC_API_KEY is required")
        if self.WEB_SEARCH not in ("duckduckgo", "exa"):
            raise ValueError("WEB_SEARCH must be duckduckgo or exa")
        if self.WEB_SEARCH == "exa" and not self.EXA_API_KEY:
            raise ValueError("WEB_SEARCH=exa requires EXA_API_KEY")
        if self.OPENAI_API_KEY:
            os.environ.setdefault("OPENAI_API_KEY", self.OPENAI_API_KEY)
        if self.ANTHROPIC_API_KEY:
            os.environ.setdefault("ANTHROPIC_API_KEY", self.ANTHROPIC_API_KEY)
        if self.EXA_API_KEY:
            os.environ.setdefault("EXA_API_KEY", self.EXA_API_KEY)
        if self.OPENAI_BASE_URL:
            os.environ.setdefault("OPENAI_BASE_URL", self.OPENAI_BASE_URL)
        if self.MARKET_API not in ("", "twelvedata", "goldio"):
            raise ValueError("MARKET_API must be empty, twelvedata, or goldio")
        if self.MARKET_API == "twelvedata" and not self.TWELVEDATA_API_KEY:
            raise ValueError("MARKET_API=twelvedata requires TWELVEDATA_API_KEY")
        if self.MARKET_API == "goldio" and not self.GOLDIO_API_KEY:
            raise ValueError("MARKET_API=goldio requires GOLDIO_API_KEY")
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(self.TIMEZONE)
        except Exception:
            raise ValueError(f"TIMEZONE tidak dikenal: {self.TIMEZONE}")
        return self
