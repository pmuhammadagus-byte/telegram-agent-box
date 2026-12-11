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

from tgagent import memory, routines, runtime, skills, store
from tgagent.agent import _split, run_agent
from tgagent.config import Settings
from tgagent.runtime import Turn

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
        "Saya ingat preferensimu, menulis skill dari pekerjaan yang berhasil, "
        "dan bisa menjalankan tugas terjadwal (\"rangkum berita AI tiap jam 7\").\n\n"
        "/memory lihat yang saya ingat\n/skills daftar skill\n"
        "/routines tugas terjadwal\n/reset hapus riwayat percakapan"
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


def _tz():
    from zoneinfo import ZoneInfo

    return ZoneInfo(getattr(settings, "TIMEZONE", "Asia/Jakarta"))


@dp.message(Command("memory"))
async def cmd_memory(message: Message) -> None:
    if not _allowed(message):
        await message.answer("Akses ditolak. Kirim /auth <kode> untuk verifikasi.")
        return
    parts = (message.text or "").split()
    uid = message.from_user.id
    if len(parts) == 3 and parts[1] in ("hapus", "forget", "del") and parts[2].isdigit():
        ok = memory.delete(uid, int(parts[2]))
        await message.answer("Memori dihapus." if ok else "ID memori tidak ditemukan.")
        return
    rows = memory.items(uid)
    if not rows:
        await message.answer("Belum ada yang saya ingat tentangmu.")
        return
    text = "\n".join(f"[{i}] {t}" for i, t in rows)
    await _reply(message, text + "\n\nHapus: /memory hapus <id>")


@dp.message(Command("skills"))
async def cmd_skills(message: Message) -> None:
    if not _allowed(message):
        await message.answer("Akses ditolak. Kirim /auth <kode> untuk verifikasi.")
        return
    text = skills.render()
    await _reply(message, text or "Belum ada skill. Saya menulisnya setelah menyelesaikan tugas yang bakal terulang.")


@dp.message(Command("routines"))
async def cmd_routines(message: Message) -> None:
    if not _allowed(message):
        await message.answer("Akses ditolak. Kirim /auth <kode> untuk verifikasi.")
        return
    parts = (message.text or "").split()
    chat_id = message.chat.id
    if len(parts) == 3 and parts[1] in ("hapus", "stop", "del") and parts[2].isdigit():
        ok = routines.delete(chat_id, int(parts[2]))
        await message.answer("Routine dihentikan." if ok else "ID routine tidak ditemukan.")
        return
    tz = _tz()
    rows = routines.active(chat_id)
    if not rows:
        await message.answer('Belum ada routine. Contoh: "rangkum berita AI tiap hari jam 07:00".')
        return
    text = "\n".join(routines.describe(r, tz) for r in rows)
    await _reply(message, text + "\n\nHentikan: /routines hapus <id>")


async def run_routine(r: "routines.Routine") -> None:
    """Run one due routine as if its owner asked, then post the result."""

    async def send(text: str) -> None:
        for chunk in _split(html.escape(_strip_md(text))):
            await bot.send_message(r.chat_id, chunk)

    async with _chat_lock(r.chat_id):
        prompt = f"[ROUTINE #{r.id}, dijalankan otomatis sesuai jadwal] {r.prompt}"
        token = runtime.current.set(Turn(r.chat_id, r.uid, send))
        try:
            reply = await run_agent(prompt, [])
        finally:
            runtime.current.reset(token)
        store.add(r.chat_id, "user", prompt)
        store.add(r.chat_id, "assistant", reply)
        await send(f"⏰ Routine #{r.id}\n{reply}")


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

        async def send(text: str) -> None:
            await _reply(message, text)

        token = runtime.current.set(Turn(chat_id, message.from_user.id, send))
        typing = asyncio.create_task(_keep_typing(chat_id))
        try:
            reply = await run_agent(message.text, history)
        finally:
            typing.cancel()
            runtime.current.reset(token)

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
    try:
        from aiogram.types import BotCommand

        await bot.set_my_commands([
            BotCommand(command="memory", description="Yang saya ingat tentangmu"),
            BotCommand(command="skills", description="Skill yang sudah saya tulis"),
            BotCommand(command="routines", description="Tugas terjadwal"),
            BotCommand(command="reset", description="Hapus riwayat percakapan"),
            BotCommand(command="help", description="Bantuan"),
        ])
    except Exception:
        logger.info("set_my_commands skipped")
    poller = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
    sched = asyncio.create_task(routines.scheduler(run_routine, _tz(), stop))
    await stop.wait()
    logger.info("stop requested, shutting down polling")
    await dp.stop_polling()
    await asyncio.gather(poller, sched, return_exceptions=True)
