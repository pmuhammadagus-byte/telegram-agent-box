import os
from pathlib import Path

from dotenv import load_dotenv

from tgagent.paths import ENV


def _harden_env(path: Path = ENV) -> None:
    """.env holds every key; whoever wrote it (wizard, TUI, an editor) may have
    left it group/world-readable. Tighten to 600 on every start."""
    try:
        if path.exists() and path.stat().st_mode & 0o077:
            path.chmod(0o600)
    except OSError:
        pass  # not our file / read-only fs: doctor reports it


_harden_env()
load_dotenv(ENV)

# Batas baca tool. web_fetch dan read_file dulu membaca seluruh halaman/file ke
# memori: satu halaman 200 MB sudah cukup untuk mematikan bot di VPS 1 GB.
# Default 2 MiB: jauh di atas halaman HTML biasa, jauh di bawah RAM yang bikin
# OOM.
DEFAULT_MAX_FETCH_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_READ_BYTES = 2 * 1024 * 1024

# Batas pekerjaan satu giliran (satu pesan pemilik). request_limit juga batas
# pydantic-ai; nilainya sama dengan bawaan supaya perilakunya tidak berubah
# diam-diam, tapi sekarang bisa diatur dari .env dan pesan saat kena batasnya
# menjelaskan penyebabnya (dulu: "terjadi error dari luar: UsageLimitExceeded").
DEFAULT_REQUEST_LIMIT = 50
DEFAULT_TOOL_REPEAT_LIMIT = 3
DEFAULT_TOOL_CALL_LIMIT = 60


def int_setting(name: str, default: int, minimum: int = 1) -> int:
    """Angka dari environment. Nilai yang bukan angka, atau lebih kecil dari
    `minimum`, jatuh ke default: satu salah ketik di .env tidak boleh membuat
    bot menolak semua pekerjaan (atau tanpa batas sama sekali)."""
    try:
        n = int(os.getenv(name, "").strip())
    except ValueError:
        return default
    return n if n >= minimum else default


def bytes_setting(name: str, default: int, minimum: int = 4096) -> int:
    """Byte limit from the environment. A value that is not a number, or is
    absurdly small (a limit under one page of text), falls back to the default
    instead of making the tool useless."""
    try:
        n = int(os.getenv(name, "").strip())
    except ValueError:
        return default
    return n if n >= minimum else default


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
    SELF_REVIEW: bool
    SELF_REVIEW_INTERVAL_H: int
    TIMEZONE: str
    MAX_FETCH_BYTES: int
    MAX_READ_BYTES: int
    REQUEST_LIMIT: int
    TOOL_REPEAT_LIMIT: int
    TOOL_CALL_LIMIT: int

    @staticmethod
    def _ids(raw: str) -> tuple[set[int], list[str]]:
        """Telegram user IDs from 'a, b; c' (spaces, ';' and quotes tolerated);
        returns the IDs and whatever was not a number. Parsing never raises: a
        typo here used to kill every entry point with a bare ValueError at
        import time, including `tgagent doctor`, the command that would
        explain it."""
        ids, bad = set(), []
        for x in raw.replace(";", ",").split(","):
            x = x.strip().strip("'\"")
            if not x:
                continue
            if x.lstrip("-").isdigit():
                ids.add(int(x))
            else:
                bad.append(x)
        return ids, bad

    def __init__(self, validate: bool = True) -> None:
        self.TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
        self.ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
        self.EXA_API_KEY = os.getenv("EXA_API_KEY", "")
        self.MODEL = os.getenv("MODEL", "openai:gpt-4o").strip() or "openai:gpt-4o"
        self.WEB_SEARCH = os.getenv("WEB_SEARCH", "duckduckgo").lower()
        self.SANDBOX_ROOT = str(
            Path(os.getenv("SANDBOX_ROOT", "~/tgagent-workspace")).expanduser().resolve()
        )
        self.OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "")
        # A typo here used to crash every start with a bare int() traceback.
        self.ALLOWED_USER_IDS, self._bad_ids = self._ids(os.getenv("ALLOWED_USER_IDS", ""))
        if self._bad_ids:
            import logging

            logging.getLogger("tgagent.config").warning(
                "ALLOWED_USER_IDS berisi nilai yang bukan angka ID Telegram: %s. "
                "Yang tidak terbaca diabaikan; perbaiki di ~/.tgagent/.env.",
                ", ".join(self._bad_ids),
            )
        self.FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", "").strip()
        self.AUTH_CODE = os.getenv("AUTH_CODE", "")
        # Kosong = tidak disebutkan. Dulu default-nya akun penulis repo ini, jadi
        # setiap pemasangan baru mengira "repo saya" menunjuk ke akun orang lain.
        self.GITHUB_USER = os.getenv("GITHUB_USER", "").strip()
        # Retired: the bot no longer learns by itself (no lessons, no self-made
        # skills). Still parsed so an old .env with AUTO_LEARN=... loads unchanged.
        self.AUTO_LEARN = os.getenv("AUTO_LEARN", "1") not in ("0", "false", "no")
        self.SCIENCE_RESEARCH = os.getenv("SCIENCE_RESEARCH", "1") not in ("0", "false", "no")
        self.FAST_MODE = os.getenv("FAST_MODE", "1") not in ("0", "false", "no")
        # Self-review: agent memeriksa komposisinya sendiri (tool/MCP/config baru,
        # error berulang) dan menerapkan perbaikan aman; 0 = mati.
        self.SELF_REVIEW = os.getenv("SELF_REVIEW", "1") not in ("0", "false", "no")
        try:
            self.SELF_REVIEW_INTERVAL_H = max(1, int(os.getenv("SELF_REVIEW_INTERVAL_H", "6") or 6))
        except ValueError:
            self.SELF_REVIEW_INTERVAL_H = 6
        self.TIMEZONE = os.getenv("TIMEZONE", "Asia/Jakarta")
        self.MAX_FETCH_BYTES = bytes_setting("MAX_FETCH_BYTES", DEFAULT_MAX_FETCH_BYTES)
        self.MAX_READ_BYTES = bytes_setting("MAX_READ_BYTES", DEFAULT_MAX_READ_BYTES)
        # Batas giliran: permintaan ke model (REQUEST_LIMIT) dan panggilan tool
        # yang sama berulang (TOOL_REPEAT_LIMIT) / total (TOOL_CALL_LIMIT,
        # 0 = tanpa batas). Lihat tgagent.loopguard.
        self.REQUEST_LIMIT = int_setting("REQUEST_LIMIT", DEFAULT_REQUEST_LIMIT, minimum=5)
        self.TOOL_REPEAT_LIMIT = int_setting(
            "TOOL_REPEAT_LIMIT", DEFAULT_TOOL_REPEAT_LIMIT, minimum=2
        )
        self.TOOL_CALL_LIMIT = int_setting("TOOL_CALL_LIMIT", DEFAULT_TOOL_CALL_LIMIT, minimum=0)
        # Webhook mode (tgagent webhook): Telegram's delivery wakes a paused
        # InstaBox machine; polling cannot. Empty URL = polling as before.
        self.WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").strip()
        self.WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
        try:
            self.WEBHOOK_PORT = int(os.getenv("WEBHOOK_PORT", "8080") or 8080)
        except ValueError:
            self.WEBHOOK_PORT = 8080
        if validate:
            self.check()

    def check(self) -> "Settings":
        if not self.TELEGRAM_BOT_TOKEN:
            raise ValueError("TELEGRAM_BOT_TOKEN is required")
        if not (self.OPENAI_API_KEY or self.ANTHROPIC_API_KEY):
            raise ValueError("OPENAI_API_KEY or ANTHROPIC_API_KEY is required")
        if self._bad_ids:
            # Refuse rather than drop them: an empty allowlist opens the bot
            # to whoever messages it first.
            raise ValueError(
                f"ALLOWED_USER_IDS berisi yang bukan ID angka: {', '.join(self._bad_ids)}. "
                "Isi angka ID Telegram dipisah koma (cek di @userinfobot), mis. 6206096363. "
                "Perbaiki di ~/.tgagent/.env"
            )
        for name in filter(None, (self.MODEL, self.FALLBACK_MODEL)):
            self._check_model(name)
        if self.WEBHOOK_URL and not self.WEBHOOK_URL.startswith("https://"):
            raise ValueError("WEBHOOK_URL must start with https://")
        if self.WEBHOOK_URL and len(self.WEBHOOK_SECRET) < 16:
            raise ValueError("WEBHOOK_URL needs WEBHOOK_SECRET: run tgagent webhook")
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
        # An unknown TIMEZONE used to raise here, and systemd restarted the
        # bot on every failure: a full crash-loop from one typo. Warn and fall
        # back instead; routines run in the fallback zone until .env is fixed.
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(self.TIMEZONE)
        except (ValueError, KeyError):
            import logging

            logging.getLogger("tgagent.config").warning(
                "TIMEZONE '%s' tidak dikenal — pakai Asia/Jakarta supaya bot tetap "
                "jalan. Perbaiki nilainya di ~/.tgagent/.env.",
                self.TIMEZONE,
            )
            self.TIMEZONE = "Asia/Jakarta"
        return self

    def _check_model(self, name: str) -> None:
        """'provider:name' with the provider's key present: otherwise every
        message would fail with an error the owner cannot place."""
        var = "FALLBACK_MODEL" if name == self.FALLBACK_MODEL and name != self.MODEL else "MODEL"
        provider, sep, model = name.partition(":")
        if not sep or not provider or not model:
            raise ValueError(
                f"{var}='{name}' harus berformat provider:nama, mis. "
                "openai:gpt-4o atau anthropic:claude-sonnet-4-5"
            )
        if provider == "anthropic" and not self.ANTHROPIC_API_KEY:
            raise ValueError(f"{var}={name} butuh ANTHROPIC_API_KEY (jalankan: tgagent setup)")
        if provider == "openai" and not (self.OPENAI_API_KEY or self.OPENAI_BASE_URL):
            raise ValueError(f"{var}={name} butuh OPENAI_API_KEY (jalankan: tgagent setup)")
