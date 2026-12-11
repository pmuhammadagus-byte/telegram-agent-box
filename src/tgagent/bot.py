import asyncio
import hmac
import html
import logging
import re
import time

logger = logging.getLogger(__name__)

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction, ParseMode
from aiogram.filters import Command
from aiogram.types import Message

from tgagent import store
from tgagent.agent import _split, run_agent
from tgagent.config import Settings

# Created by setup() so importing (e.g. from the TUI) needs no token.
settings: Settings | None = None
bot: Bot | None = None
dp = Dispatcher()

# aiogram dispatches handlers concurrently. Without a per-chat lock two messages
# sent seconds apart read the same history and reply out of order.
_chat_locks: dict[int, asyncio.Lock] = {}


def _chat_lock(chat_id: int) -> asyncio.Lock:
    return _chat_locks.setdefault(chat_id, asyncio.Lock())


def setup() -> None:
    global settings, bot
    if bot is None:
        settings = Settings()
        bot = Bot(
            settings.TELEGRAM_BOT_TOKEN,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )


def _allowed(message: Message) -> bool:
    """Owner, allowlisted IDs, or users who already entered the right AUTH_CODE.

    With AUTH_CODE set, nobody becomes owner by just sending a message: the
    first user to pass /auth claims ownership. Only when neither
    ALLOWED_USER_IDS nor AUTH_CODE is set does the first sender become owner
    (legacy behaviour; main() warns about it at startup).
    """
    uid = message.from_user.id
    if uid in settings.ALLOWED_USER_IDS:
        return True
    if settings.ALLOWED_USER_IDS:
        return False
    if store.get_owner() == uid:
        return True
    if not store.get_owner() and not getattr(settings, "AUTH_CODE", ""):
        store.set_owner(uid, message.from_user.username or "")
        logger.warning("owner claimed: %s (@%s)", uid, message.from_user.username)
        return True
    return store.is_authed(uid)


# Failed /auth attempts per user (monotonic timestamps), in memory. Enough to
# stop someone guessing the code by spamming /auth; resets on restart.
AUTH_MAX_FAILS = 5
AUTH_WINDOW_S = 15 * 60
_auth_fails: dict[int, list[float]] = {}


def _auth_locked(uid: int, now: float) -> bool:
    recent = [t for t in _auth_fails.get(uid, []) if now - t < AUTH_WINDOW_S]
    _auth_fails[uid] = recent
    return len(recent) >= AUTH_MAX_FAILS


def startup_warnings(s) -> list[str]:
    """Config that leaves the bot open to whoever messages it first."""
    if getattr(s, "ALLOWED_USER_IDS", None) or getattr(s, "AUTH_CODE", ""):
        return []
    if not store.get_owner():
        return [
            "ALLOWED_USER_IDS dan AUTH_CODE kosong: siapa pun yang pertama kirim "
            "pesan akan jadi pemilik bot. Isi ALLOWED_USER_IDS dengan ID Telegram-mu."
        ]
    return []


async def _keep_typing(chat_id: int) -> None:
    """Aiogram's typing action lasts ~5s; agent runs take longer."""
    while True:
        try:
            await bot.send_chat_action(chat_id, ChatAction.TYPING)
        except Exception:
            return
        await asyncio.sleep(4)


def _strip_md(text: str) -> str:
    """Telegram renders no markdown; strip what the LLM insists on emitting."""
    text = re.sub(r"```[a-zA-Z0-9]*\n?", "", text)  # fenced code blocks
    text = re.sub(r"`([^`]*)`", r"\1", text)         # inline code
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)   # bold
    text = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", text)  # italic
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)         # headers
    text = re.sub(r"^\s*[-*]\s+", "• ", text, flags=re.M)      # bullets
    return text


async def _reply(message: Message, text: str) -> None:
    # Strip markdown first, then escape & split so Telegram never sees tags.
    text = _strip_md(text)
    for chunk in _split(html.escape(text)):
        try:
            await message.answer(chunk)
        except Exception:
            # Last resort: unescape and send as raw text with no parse mode.
            await message.answer(html.unescape(chunk), parse_mode=None)


@dp.message(Command("start", "help"))
async def cmd_start(message: Message) -> None:
    await message.answer(
        "Selamat datang. Saya asisten AI engineering Anda, bekerja langsung di "
        f"dalam workspace <code>{settings.SANDBOX_ROOT}</code>.\n\n"
        "Sampaikan tujuannya — debugging, refactor, menulis kode, membaca "
        "repositori, atau menjalankan tes — dan saya kerjakan langsung.\n\n"
        "/reset untuk menghapus riwayat percakapan."
    )


@dp.message(Command("auth"))
async def cmd_auth(message: Message) -> None:
    # An empty AUTH_CODE must never grant access — otherwise "/auth" with no
    # argument authenticates anyone.
    if not settings.AUTH_CODE:
        await message.answer("Auth code belum dikonfigurasi.")
        return
    uid = message.from_user.id
    now = time.monotonic()
    if _auth_locked(uid, now):
        await message.answer("Terlalu banyak percobaan. Coba lagi nanti.")
        return
    parts = (message.text or "").split(maxsplit=1)
    code = parts[1].strip() if len(parts) > 1 else ""
    if not code or not hmac.compare_digest(code.encode(), settings.AUTH_CODE.encode()):
        _auth_fails.setdefault(uid, []).append(now)
        await message.answer("Kode salah.")
        return
    _auth_fails.pop(uid, None)
    if not settings.ALLOWED_USER_IDS and not store.get_owner():
        store.set_owner(uid, message.from_user.username or "")
        logger.warning("owner claimed via /auth: %s (@%s)", uid, message.from_user.username)
    store.set_authed(uid)
    await message.answer("Akses diberikan.")


@dp.message(Command("reset"))
async def cmd_reset(message: Message) -> None:
    if not _allowed(message):
        await message.answer("Akses ditolak. Kirim /auth <kode> untuk verifikasi.")
        return
    store.clear(message.chat.id)
    await message.answer("Siap, riwayat percakapan sudah dihapus.")


@dp.message()
async def handle_message(message: Message) -> None:
    if not _allowed(message):
        await message.answer("Akses ditolak. Kirim /auth <kode> untuk verifikasi.")
        return
    if not message.text:
        await message.answer(
            "Maaf, saya baru bisa memproses pesan teks. Silakan kirim sebagai teks."
        )
        return
    chat_id = message.chat.id
    async with _chat_lock(chat_id):
        history = store.history(chat_id)
        store.add(chat_id, "user", message.text)

        typing = asyncio.create_task(_keep_typing(chat_id))
        try:
            reply = await run_agent(message.text, history)
        finally:
            typing.cancel()

        store.add(chat_id, "assistant", reply)
        await _reply(message, reply)


async def main() -> None:
    import asyncio
    import signal

    logging.basicConfig(level=logging.INFO)
    setup()
    for w in startup_warnings(settings):
        logger.warning(w)
    logger.info("agent running, sandbox %s (Ctrl+C to stop)", settings.SANDBOX_ROOT)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    # handle_signals=False: we own shutdown via the event above. This also
    # works after Textual has installed its own signal handlers.
    poller = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
    await stop.wait()
    logger.info("stop requested, shutting down polling")
    await dp.stop_polling()
    await asyncio.gather(poller, return_exceptions=True)
