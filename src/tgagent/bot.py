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
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from tgagent import mcp, memory, routines, runtime, self_review, skills, store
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


def _auth_locked(uid: int, now: float) -> bool:
    """Persistent: a bot restart must not reset the brute-force counter."""
    return store.count_auth_fails(uid, AUTH_WINDOW_S, now) >= AUTH_MAX_FAILS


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


async def _progress_after(chat_id: int, send, delay_s: float = 60, every_s: float = 150,
                          max_notes: int = 3) -> None:
    """Honest progress on long runs, naming the steps actually taken, so a slow
    turn never looks like a dead bot (the 5-minute silence from the 13 Dec test)."""
    from tgagent.agent import WORST_CASE_S

    await asyncio.sleep(delay_s)
    shown = 0
    for _ in range(max_notes):
        turn = runtime.current.get()
        steps = list(turn.steps) if turn else []
        new = steps[shown:]
        shown = len(steps)
        try:
            if new:
                await send("Masih dikerjakan. Langkah terakhir: " + ", ".join(new[-5:]))
            else:
                await send("Masih dikerjakan, model sedang berpikir/lambat. Batas satu pesan "
                           f"{WORST_CASE_S // 60} menit; lewat itu saya laporkan yang sudah selesai.")
        except Exception:
            pass
        await asyncio.sleep(every_s)


async def _keep_typing(chat_id: int) -> None:
    """Aiogram's typing action lasts ~5s; agent runs take longer."""
    while True:
        try:
            await bot.send_chat_action(chat_id, ChatAction.TYPING)
        except Exception:
            pass  # a network blip must not end the indicator for the whole turn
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


# Telegram send failures that pass by waiting: flood control (429 with
# retry_after), network drops and 5xx. Anything else gets one plain-text try.
SEND_ATTEMPTS = 4
SEND_BACKOFF_S = (1, 3, 8)
MAX_FLOOD_WAIT_S = 60


async def _deliver(send, chunk: str) -> bool:
    """Send one HTML chunk with `send(text, **kw)`; True once Telegram has it.
    Flood control waits as long as Telegram asks (capped), network and server
    errors back off, a rejected message (bad markup) goes again as plain text.
    Never raises: a reply that cannot be delivered is logged, not a crash."""
    from aiogram.exceptions import (TelegramEntityTooLarge, TelegramForbiddenError,
                                    TelegramNetworkError, TelegramRetryAfter,
                                    TelegramServerError, TelegramUnauthorizedError)

    kw: dict = {}
    for attempt in range(SEND_ATTEMPTS):
        try:
            await send(chunk, **kw)
            return True
        except TelegramRetryAfter as e:
            wait = min(float(e.retry_after), MAX_FLOOD_WAIT_S)
            logger.warning("Telegram flood control: waiting %.0fs", wait)
            await asyncio.sleep(wait)
        except (TelegramForbiddenError, TelegramUnauthorizedError, TelegramEntityTooLarge) as e:
            logger.error("reply not deliverable: %s", e)
            return False
        except (TelegramNetworkError, TelegramServerError) as e:
            wait = SEND_BACKOFF_S[min(attempt, len(SEND_BACKOFF_S) - 1)]
            logger.warning("Telegram send failed (%s), retry in %ss", e, wait)
            await asyncio.sleep(wait)
        except Exception as e:
            if kw:
                logger.error("reply rejected even as plain text: %s", e)
                return False
            # Last resort: unescape and send as raw text with no parse mode.
            chunk, kw = html.unescape(chunk), {"parse_mode": None}
    logger.error("reply lost after %d attempts", SEND_ATTEMPTS)
    return False


async def _send_text(send, text: str) -> bool:
    """Strip markdown, escape and split a reply, then deliver every part."""
    ok = True
    for chunk in _split(html.escape(_strip_md(text))):
        ok = await _deliver(send, chunk) and ok
    return ok


async def _reply(message: Message, text: str) -> None:
    # Strip markdown first, then escape & split so Telegram never sees tags.
    await _send_text(message.answer, text)


def _chat_sender(chat_id: int):
    async def send(text: str) -> None:
        await _send_text(lambda chunk, **kw: bot.send_message(chat_id, chunk, **kw), text)

    return send


async def _self_review_notify(text: str) -> None:
    """Kirim laporan self-review ke chat pemilik (bot pribadi: uid = chat id)."""
    uid = store.get_owner()
    if not uid:
        return
    for chunk in _split(html.escape(_strip_md(text))):
        try:
            await bot.send_message(uid, chunk)
        except Exception:  # noqa: BLE001 - notifikasi tidak boleh mematikan bot
            return


@dp.message(Command("start", "help"))
async def cmd_start(message: Message) -> None:
    await message.answer(
        "Selamat datang. Saya asisten AI engineering Anda, bekerja langsung di "
        f"dalam workspace <code>{settings.SANDBOX_ROOT}</code>.\n\n"
        "Sampaikan tujuannya — debugging, refactor, menulis kode, membaca "
        "repositori, atau menjalankan tes — dan saya kerjakan langsung.\n\n"
        "Saya ingat preferensimu, memakai skill yang kamu pasang dari GitHub, "
        "dan bisa menjalankan tugas terjadwal (\"rangkum berita AI tiap jam 7\").\n\n"
        "Kirim foto atau dokumen (PDF, DOCX, XLSX) juga bisa saya baca.\n\n"
        "/mcp sambungkan konektor MCP (token lewat tgagent secret, bukan chat)\n"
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
    now = time.time()  # wall clock: fail counters survive restarts
    if _auth_locked(uid, now):
        await message.answer("Terlalu banyak percobaan. Coba lagi nanti.")
        return
    parts = (message.text or "").split(maxsplit=1)
    code = parts[1].strip() if len(parts) > 1 else ""
    if not code or not hmac.compare_digest(code.encode(), settings.AUTH_CODE.encode()):
        store.record_auth_fail(uid, now, AUTH_WINDOW_S)
        await message.answer("Kode salah.")
        return
    store.clear_auth_fails(uid)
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
    parts = (message.text or "").split()
    sub = parts[1].lower() if len(parts) > 1 else ""
    if sub in ("install", "pasang") and len(parts) >= 3:
        overwrite = "--ganti" in parts[3:] or "--overwrite" in parts[3:]
        await message.answer(html.escape(f"Mengunduh skill dari {parts[2]}..."))
        try:
            res = await asyncio.to_thread(skills.install, parts[2], overwrite)
        except (ValueError, FileNotFoundError, PermissionError) as exc:
            await message.answer(html.escape(f"Gagal: {exc}"))
            return
        except Exception as exc:  # network etc.
            await message.answer(html.escape(f"Gagal mengunduh: {type(exc).__name__}: {exc}"))
            return
        lines = "\n".join(f"{n}: {s}" for n, s in res)
        tip = ("\n\nYang sudah ada tidak diganti; tambah --ganti untuk menimpa."
               if any("sudah ada" in s for _, s in res) else "")
        await _reply(message, html.escape(lines + tip))
        if any("dipasang" in s for _, s in res):
            self_review.on_event("skill_added", _self_review_notify)
        return
    if sub in ("hapus", "remove", "rm") and len(parts) == 3:
        try:
            ok = skills.delete(parts[2])
        except ValueError as exc:
            await message.answer(html.escape(f"Gagal: {exc}"))
            return
        await message.answer("Skill dihapus." if ok else "Skill tidak ditemukan.")
        return
    text = skills.render()
    help_ = ("\n\n/skills install <owner/repo> pasang dari GitHub (mis. obra/superpowers)\n"
             "/skills hapus <nama> hapus satu skill")
    await _reply(message, html.escape((text or "Belum ada skill.") + help_))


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


MCP_HELP = (
    "Konektor MCP: tools dari server MCP mana pun langsung bisa saya pakai.\n\n"
    "/mcp add <nama> <url>  tambah / ganti (server tanpa token)\n"
    "/mcp add <nama> <url> auth  server yang butuh token (Bearer)\n"
    "/mcp add <nama> <url> header=X-API-Key  server yang pakai header lain\n"
    "/mcp list  daftar konektor\n"
    "/mcp test <nama>  cek koneksi + daftar tools\n"
    "/mcp hapus <nama>  hapus konektor + tokennya\n\n"
    "Token TIDAK lewat chat. Pasang di mesin bot: tgagent secret MCP_<NAMA>_TOKEN "
    "(masuk ~/.tgagent/.env, chmod 600), lalu /mcp test <nama>."
)


@dp.message(Command("mcp"))
async def cmd_mcp(message: Message) -> None:
    if not _allowed(message):
        await message.answer("Akses ditolak. Kirim /auth <kode> untuk verifikasi.")
        return
    parts = (message.text or "").split()
    sub = parts[1].lower() if len(parts) > 1 else "list"
    if sub == "add" and len(parts) >= 4:
        header = "Authorization"
        auth = False
        extra = []
        for x in parts[4:]:
            if x.lower().startswith("header="):
                header = x.split("=", 1)[1] or header
                auth = True
            elif x.lower() == "auth":
                auth = True
            else:
                extra.append(x)
        if extra:
            # Looks like a token pasted into chat: never store it.
            try:
                await message.delete()
                deleted = True
            except Exception:
                deleted = False
                logger.info("could not delete /mcp add message")
            name = parts[2].strip().lower().replace("-", "_")
            await message.answer(html.escape(
                "Ditolak: token tidak boleh dikirim lewat chat, jadi tidak saya simpan. "
                + ("Pesanmu sudah saya hapus, tapi " if deleted else
                   "Pesanmu GAGAL dihapus, hapus sendiri sekarang. ")
                + "Anggap token itu bocor dan buat yang baru. "
                + f"Pasang di mesin bot: tgagent secret {mcp.token_var(name)}, "
                f"lalu kirim /mcp add {name} <url> auth."))
            return
        try:
            status = mcp.add(parts[2], parts[3], header=header, auth=auth)
        except ValueError as exc:
            await message.answer(html.escape(f"Gagal: {exc}"))
            return
        self_review.on_event("mcp_changed", _self_review_notify)
        name = status.split()[-1]
        await message.answer(html.escape(f"Konektor {name} disimpan. Tes koneksi..."))
        if auth and not mcp.has_secret(name):
            await message.answer(html.escape(
                f"Token belum ada. Di mesin bot jalankan: tgagent secret {mcp.token_var(name)}, "
                f"lalu /mcp test {name}. JANGAN kirim token lewat chat."))
            return
        await message.answer(html.escape(await mcp.test(name)))
        return
    if sub in ("hapus", "remove", "del", "rm") and len(parts) == 3:
        try:
            ok = mcp.remove(parts[2])
        except ValueError as exc:  # mcp.json rusak: jangan diam-diam
            await message.answer(html.escape(f"Gagal: {exc}"))
            return
        await message.answer("Konektor dihapus." if ok else "Konektor tidak ditemukan.")
        return
    if sub == "test" and len(parts) == 3:
        await message.answer(html.escape(await mcp.test(parts[2])))
        return
    if sub in ("list", "ls"):
        rows = mcp.describe()
        await _reply(message, (rows + "\n\n" + MCP_HELP) if rows else MCP_HELP)
        return
    await _reply(message, MCP_HELP)


# Pending button choices: token -> options. callback_data is capped at 64 bytes,
# so buttons carry "ch:<token>:<index>" and the label is looked up here.
_choices: dict[str, list[str]] = {}
MAX_PENDING_CHOICES = 200
# Pending yes/no approvals (add_tool): token -> Future[bool].
_approvals: dict[str, "asyncio.Future[bool]"] = {}


def _turn(chat_id: int, user_id: int, send) -> Turn:
    """A Turn wired to this chat: text, files and buttons."""

    async def send_file(path: str, caption: str = "") -> None:
        from pathlib import Path

        f = FSInputFile(path)
        if Path(path).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            await bot.send_photo(chat_id, f, caption=html.escape(caption) or None)
        else:
            await bot.send_document(chat_id, f, caption=html.escape(caption) or None)

    async def send_choices(question: str, options: list[str]) -> None:
        import secrets

        token = secrets.token_hex(4)
        if len(_choices) >= MAX_PENDING_CHOICES:
            _choices.pop(next(iter(_choices)))
        _choices[token] = options
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=o, callback_data=f"ch:{token}:{i}")]
            for i, o in enumerate(options)
        ])
        await bot.send_message(chat_id, html.escape(question), reply_markup=kb)

    async def confirm(question: str, timeout_s: int = 120) -> bool:
        """Yes/no owner approval via buttons; False on timeout or refusal."""
        import secrets

        token = secrets.token_hex(4)
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        if len(_approvals) >= MAX_PENDING_CHOICES:
            _approvals.pop(next(iter(_approvals)), None)
        _approvals[token] = fut
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Setujui", callback_data=f"cf:{token}:y"),
            InlineKeyboardButton(text="Tolak", callback_data=f"cf:{token}:n"),
        ]])
        try:
            await bot.send_message(chat_id, html.escape(question), reply_markup=kb)
        except Exception:
            _approvals.pop(token, None)
            return False
        try:
            return await asyncio.wait_for(fut, timeout_s)
        except asyncio.TimeoutError:
            return False
        finally:
            _approvals.pop(token, None)

    return Turn(chat_id, user_id, send, send_file=send_file,
                send_choices=send_choices, confirm=confirm)


async def run_routine(r: "routines.Routine") -> None:
    """Run one due routine as if its owner asked, then post the result."""

    send = _chat_sender(r.chat_id)

    async with _chat_lock(r.chat_id):
        prompt = f"[ROUTINE #{r.id}, dijalankan otomatis sesuai jadwal] {r.prompt}"
        token = runtime.current.set(_turn(r.chat_id, r.uid, send))
        try:
            # a routine starts fresh, but its turn joins the chat transcript
            reply = await run_agent(prompt, chat_id=r.chat_id, use_history=False)
        finally:
            runtime.current.reset(token)
        await store.call(store.add, r.chat_id, "user", prompt)
        await store.call(store.add, r.chat_id, "assistant", reply)
        await send(f"⏰ Routine #{r.id}\n{reply}")


async def _process(chat_id: int, user_id: int, text: str, send, images=None) -> None:
    """Run one user turn: history, agent, store, reply. Shared by text, files and buttons.

    The turn is marked in-flight until its reply is out, so a crash or restart
    in the middle is reported to the chat on the next start instead of the
    message vanishing. Any error becomes a short reply, never silence."""
    async with _chat_lock(chat_id):
        try:
            store.inflight_begin(chat_id, text)
            await _run_turn(chat_id, user_id, text, send, images)
        except asyncio.CancelledError:
            raise  # shutdown: the marker stays, the next start tells the chat
        except Exception as exc:
            logger.exception("turn failed")
            self_review.on_event("error", _self_review_notify)
            try:
                await send(f"Maaf, ada error saat memproses pesan ini ({type(exc).__name__}). "
                           "Bot tetap jalan; kirim ulang pesannya. Kalau berulang: tgagent doctor")
            except Exception:
                logger.exception("could not report the error to the chat")
        try:
            store.inflight_end(chat_id)
        except Exception:
            logger.exception("could not clear in-flight marker")


async def _run_turn(chat_id: int, user_id: int, text: str, send, images=None) -> None:
    """History, agent, store, reply: the body of one turn (see _process)."""
    # History is the chat's transcript (tool calls and results included),
    # loaded inside run_agent; the text log stays for /reset and the TUI.
    await store.call(store.add, chat_id, "user", text)
    token = runtime.current.set(_turn(chat_id, user_id, send))
    typing = asyncio.create_task(_keep_typing(chat_id))
    # created after the turn is set, so the task sees the turn's steps
    progress = asyncio.create_task(_progress_after(chat_id, send))
    try:
        from tgagent.webhook import keep_awake

        async with keep_awake():  # waiting on a model looks idle to InstaBox
            reply = await run_agent(text, images=images, chat_id=chat_id)
    finally:
        typing.cancel()
        progress.cancel()
        runtime.current.reset(token)
    await store.call(store.add, chat_id, "assistant", reply)
    if reply.startswith(("Maaf, terjadi error", "Belum selesai")):
        self_review.on_event("error", _self_review_notify)
    await send(reply)


UPLOAD_MAX_BYTES = 20 * 1024 * 1024  # Bot API getFile limit


def _safe_name(name: str) -> str:
    import re as _re

    name = _re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "file"
    return name[:80]


async def _save_upload(file_id: str, name: str) -> str:
    """Download a Telegram file into <sandbox>/uploads/<date>/ and return the relative path."""
    from datetime import datetime
    from pathlib import Path

    day = datetime.now().strftime("%Y-%m-%d")
    root = Path(settings.SANDBOX_ROOT)
    dest = root / "uploads" / day / f"{datetime.now():%H%M%S}-{_safe_name(name)}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    await bot.download(file_id, destination=dest)
    return str(dest.relative_to(root))


@dp.message()
async def handle_message(message: Message) -> None:
    if not _allowed(message):
        await message.answer("Akses ditolak. Kirim /auth <kode> untuk verifikasi.")
        return

    async def send(text: str) -> None:
        await _reply(message, text)

    caption = getattr(message, "caption", None)
    text = message.text or (caption if isinstance(caption, str) else "")
    images = None
    photo = getattr(message, "photo", None)
    doc = getattr(message, "document", None)
    has_doc = isinstance(getattr(doc, "file_id", None), str)
    if isinstance(photo, list) and photo or has_doc:
        if isinstance(photo, list) and photo:
            ph = message.photo[-1]  # largest size
            fid, name, size = ph.file_id, "photo.jpg", ph.file_size or 0
        else:
            d = message.document
            fid, name, size = d.file_id, d.file_name or "file", d.file_size or 0
        if size > UPLOAD_MAX_BYTES:
            await message.answer("File lebih dari 20 MB, batas download bot Telegram. Kirim versi lebih kecil.")
            return
        try:
            rel = await _save_upload(fid, name)
        except Exception:
            logger.exception("upload download failed")
            await message.answer("Gagal mengambil file dari Telegram. Coba kirim ulang.")
            return
        note = f"[User mengirim file: {rel}]"
        if rel.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            from pathlib import Path

            from pydantic_ai import BinaryContent

            data = (Path(settings.SANDBOX_ROOT) / rel).read_bytes()
            mt = "image/png" if rel.lower().endswith(".png") else (
                "image/webp" if rel.lower().endswith(".webp") else "image/jpeg")
            images = [BinaryContent(data=data, media_type=mt)]
            note += " (gambarnya terlampir di pesan ini)"
        else:
            note += " (baca dengan read_document)"
        text = f"{note}\n{text}".strip()
    if not text:
        await message.answer("Maaf, jenis pesan ini belum bisa saya proses. Kirim teks, foto, atau dokumen.")
        return
    await _process(message.chat.id, message.from_user.id, text, send, images)


@dp.callback_query(lambda c: (c.data or "").startswith("ch:"))
async def handle_choice(cb: CallbackQuery) -> None:
    """A tap on an ask_choice button: answer as if the user typed the option."""
    if not _allowed(cb):
        await cb.answer("Akses ditolak.")
        return
    try:
        _, token, idx = (cb.data or "").split(":")
        label = _choices.pop(token)[int(idx)]
    except (ValueError, KeyError, IndexError):
        await cb.answer("Pilihan ini sudah kedaluwarsa.")
        return
    await cb.answer()
    chat_id = cb.message.chat.id
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
        await bot.send_message(chat_id, html.escape(f"Dipilih: {label}"))
    except Exception:
        pass

    await _process(chat_id, cb.from_user.id, label, _chat_sender(chat_id))


@dp.callback_query(lambda c: (c.data or "").startswith("cf:"))
async def handle_confirm(cb: CallbackQuery) -> None:
    """Owner taps Setujui/Tolak on an approval request (e.g. add_tool)."""
    if not _allowed(cb):
        await cb.answer("Akses ditolak.")
        return
    try:
        _, token, ans = (cb.data or "").split(":")
        fut = _approvals[token]
    except (ValueError, KeyError):
        await cb.answer("Permintaan ini sudah kedaluwarsa.")
        return
    if not fut.done():
        fut.set_result(ans == "y")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await cb.answer("Disetujui." if ans == "y" else "Ditolak.")


async def _close_session() -> None:
    try:
        await bot.session.close()
    except Exception:
        pass


async def notify_interrupted() -> int:
    """Turns cut off by a crash, restart or update: tell each chat once, so the
    owner knows to resend instead of waiting for a reply that will never come."""
    try:
        rows = store.inflight_all()
    except Exception:
        logger.exception("reading in-flight turns failed")
        return 0
    for chat_id, text in rows:
        short = text if len(text) <= 120 else text[:117] + "..."
        await _chat_sender(chat_id)(
            "Bot sempat restart saat mengerjakan pesanmu: \"" + short + "\". "
            "Hasilnya tidak sempat terkirim; kirim ulang pesannya (atau 'lanjut').")
        store.inflight_end(chat_id)
    return len(rows)


async def _supervise(worker: "asyncio.Task", stop: asyncio.Event, what: str):
    """Wait for a shutdown request or for the worker to end on its own.

    A poller or webhook server that dies by itself (revoked token, 409 Conflict
    from another process, port already in use, Telegram rejecting the webhook)
    used to leave the process running with no bot behind it: systemd saw
    "active", the owner saw silence, and nothing ever restarted it. Returning
    the failure lets main() return non-zero so the caller exits and
    Restart=always brings the bot back.
    """
    stop_wait = asyncio.ensure_future(stop.wait())
    try:
        done, _ = await asyncio.wait({worker, stop_wait},
                                     return_when=asyncio.FIRST_COMPLETED)
    finally:
        if not stop_wait.done():
            stop_wait.cancel()
    if worker not in done:
        return None
    err = None if worker.cancelled() else worker.exception()
    logger.error("%s berhenti sendiri (%s): bot tidak lagi melayani pesan. Keluar supaya "
                 "service me-restart-nya. Cek: tgagent doctor", what,
                 err or "selesai tanpa error")
    stop.set()  # release the schedulers, so shutdown is not blocked by a dead worker
    return err or RuntimeError(f"{what} berhenti tanpa error")


def _acquire_instance_lock():
    """One poller per bot token. Two pollers (service + TUI/manual start) make
    every getUpdates fail with 409 Conflict and the bot goes silent. Hold an
    exclusive flock on ~/.tgagent/bot.lock; a second process exits at once."""
    import fcntl

    from tgagent import paths

    paths.HOME.mkdir(parents=True, exist_ok=True)
    f = (paths.HOME / "bot.lock").open("w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise SystemExit(
            "tgagent bot: instansi lain sudah jalan dengan token ini "
            "(cek `tgagent doctor` / 'Bot lain'). Keluar supaya tidak 409 Conflict."
        )
    return f


async def main() -> int:
    """Run the bot until it stops. Returns 0 for a requested shutdown and 1 when
    the poller or webhook server died on its own, so the caller can exit non-zero
    and let Restart=always bring the bot back."""
    import asyncio
    import signal

    logging.basicConfig(level=logging.INFO)
    setup()
    _instance_lock = _acquire_instance_lock()  # held for the process lifetime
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
            BotCommand(command="mcp", description="Konektor MCP: tambah, tes, hapus"),
            BotCommand(command="memory", description="Yang saya ingat tentangmu"),
            BotCommand(command="skills", description="Skill terpasang"),
            BotCommand(command="routines", description="Tugas terjadwal"),
            BotCommand(command="reset", description="Hapus riwayat percakapan"),
            BotCommand(command="help", description="Bantuan"),
        ])
    except Exception:
        logger.info("set_my_commands skipped")
    webhook_mode = bool(getattr(settings, "WEBHOOK_URL", ""))
    if not webhook_mode:
        # A webhook left by another app makes getUpdates fail forever: the bot
        # would run but never see a message. Polling needs it gone.
        try:
            await bot.delete_webhook(drop_pending_updates=False)
        except Exception:
            logger.warning("delete_webhook failed; if the bot stays silent run: tgagent doctor")
    from aiogram.exceptions import TelegramUnauthorizedError

    try:
        me = await bot.get_me()
        logger.info("connected as @%s, waiting for messages", me.username)
    except TelegramUnauthorizedError as e:
        # Polling would retry a revoked token forever while looking alive.
        await _close_session()
        raise SystemExit(f"Telegram menolak TELEGRAM_BOT_TOKEN ({e}). Ganti token: "
                         "tgagent setup, lalu tgagent doctor.")
    except Exception as e:
        logger.warning("Telegram belum bisa dihubungi (%s); polling terus mencoba. "
                       "Kalau lama: cek internet server / tgagent doctor", e)
    await notify_interrupted()
    sched = asyncio.create_task(routines.scheduler(run_routine, _tz(), stop))
    review = asyncio.create_task(self_review.scheduler(_self_review_notify, stop))
    if webhook_mode:
        from tgagent import webhook

        server = asyncio.create_task(webhook.serve(dp, bot, settings, stop))
        failed = await _supervise(server, stop, "webhook server")
        logger.info("stop requested, shutting down webhook server")
        await asyncio.gather(server, sched, review, return_exceptions=True)
        if failed is not None:
            await _close_session()
            return 1
        return 0
    poller = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
    failed = await _supervise(poller, stop, "poller")
    logger.info("stop requested, shutting down polling")
    await dp.stop_polling()
    await asyncio.gather(poller, sched, review, return_exceptions=True)
    if failed is not None:
        # Polling ended on its own: the bot would look alive but hear nothing.
        # Return non-zero so the caller exits and systemd (Restart=always)
        # starts a fresh process.
        await _close_session()
        return 1
    return 0
