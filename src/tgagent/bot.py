import asyncio
import logging

logger = logging.getLogger(__name__)

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction
from aiogram.filters import Command
from aiogram.types import Message

from tgagent import store
from tgagent.agent import _split, run_agent
from tgagent.config import Settings

# Created by setup() so importing (e.g. from the TUI) needs no token.
settings: Settings | None = None
bot: Bot | None = None
dp = Dispatcher()


def setup() -> None:
    global settings, bot
    if bot is None:
        settings = Settings()
        bot = Bot(settings.TELEGRAM_BOT_TOKEN, default=DefaultBotProperties())


def _allowed(message: Message) -> bool:
    """First ever sender becomes the owner and is written to .env.
    After that only the owner (and any ALLOWED_USER_IDS) is served."""
    uid = message.from_user.id
    if uid in settings.ALLOWED_USER_IDS:
        return True
    if settings.ALLOWED_USER_IDS:
        return False
    if not store.get_owner():
        store.set_owner(uid, message.from_user.username or "")
        logger.warning("owner claimed: %s (@%s)", uid, message.from_user.username)
        return True
    return False


async def _keep_typing(chat_id: int) -> None:
    """Aiogram's typing action lasts ~5s; agent runs take longer."""
    while True:
        try:
            await bot.send_chat_action(chat_id, ChatAction.TYPING)
        except Exception:
            return
        await asyncio.sleep(4)


async def _reply(message: Message, text: str) -> None:
    for chunk in _split(text):
        try:
            await message.answer(chunk)
        except Exception:
            await message.answer(chunk.replace("`", "").replace("*", "").replace("_", ""))


@dp.message(Command("start", "help"))
async def cmd_start(message: Message) -> None:
    await message.answer(
        f"Saya agent engineering di {settings.SANDBOX_ROOT}.\n"
        "Beri tujuan, saya kerjakan. /reset untuk hapus riwayat."
    )


@dp.message(Command("reset"))
async def cmd_reset(message: Message) -> None:
    store.clear(message.chat.id)
    await message.answer("Riwayat dihapus.")


@dp.message()
async def handle_message(message: Message) -> None:
    if not _allowed(message):
        await message.answer("Not authorized.")
        return
    if not message.text:
        await message.answer("Saya hanya memproses teks.")
        return
    chat_id = message.chat.id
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
    logging.basicConfig(level=logging.INFO)
    setup()
    logger.info("agent running, sandbox %s", settings.SANDBOX_ROOT)
    await dp.start_polling(bot)
