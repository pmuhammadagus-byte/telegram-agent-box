"""End to end over real HTTP: the actual bot (aiogram polling, the agent core,
the OpenAI client) against a fake Telegram Bot API and a fake OpenAI-compatible
model server on localhost that misbehave the way the real ones do: the model
rate-limits, Telegram floods back, the reply is too long for one message, and
the process is killed mid-turn and started again."""

import asyncio

import pytest
from aiohttp import web

from tgagent import agent, paths
from tgagent import bot as bot_mod

OWNER = 1
RELEASE = asyncio.Event()


class FakeTelegram:
    def __init__(self):
        self.updates, self.sent, self.calls = [], [], []
        self.flood_once = True
        self.next_update = 1

    def push(self, text):
        self.updates.append(
            {
                "update_id": self.next_update,
                "message": {
                    "message_id": self.next_update,
                    "date": 0,
                    "text": text,
                    "chat": {"id": OWNER, "type": "private"},
                    "from": {"id": OWNER, "is_bot": False, "first_name": "Agus"},
                },
            }
        )
        self.next_update += 1

    async def handle(self, request):
        method = request.match_info["method"]
        data = dict(await request.post())
        self.calls.append(method)
        ok = lambda result: web.json_response({"ok": True, "result": result})
        if method == "getMe":
            flags = [
                "can_join_groups",
                "can_read_all_group_messages",
                "supports_guest_queries",
                "supports_inline_queries",
                "needs_inline_query_location",
                "can_connect_to_business",
                "has_main_web_app",
                "has_topics_enabled",
                "allows_users_to_create_topics",
                "has_topic_sidebar",
                "can_manage_bots",
                "supports_join_request_queries",
            ]
            return ok(
                {
                    "id": 42,
                    "is_bot": True,
                    "first_name": "bot",
                    "username": "test_bot",
                    **dict.fromkeys(flags, False),
                }
            )
        if method == "getUpdates":
            offset = int(data.get("offset") or 0)
            fresh = [u for u in self.updates if u["update_id"] >= offset]
            if not fresh:
                await asyncio.sleep(0.05)
            return ok(fresh)
        if method == "sendMessage":
            if self.flood_once:
                self.flood_once = False
                return web.json_response(
                    {
                        "ok": False,
                        "error_code": 429,
                        "description": "Too Many Requests: retry after 1",
                        "parameters": {"retry_after": 1},
                    },
                    status=429,
                )
            self.sent.append(data["text"])
            return ok(
                {
                    "message_id": 100 + len(self.sent),
                    "date": 0,
                    "text": data["text"],
                    "chat": {"id": int(data["chat_id"]), "type": "private"},
                }
            )
        return ok(True)


class FakeModel:
    """OpenAI chat completions: `fail` 429s first, then `reply` (or a hang)."""

    def __init__(self, reply, fail=0, hang=False):
        self.reply, self.fail, self.hang, self.requests = reply, fail, hang, 0
        self.seen = asyncio.Event()

    async def handle(self, request):
        await request.json()
        self.requests += 1
        self.seen.set()
        if self.hang:
            await RELEASE.wait()  # set at teardown, so the server can shut down
        if self.requests <= self.fail:
            return web.json_response(
                {
                    "error": {
                        "message": "Rate limit reached",
                        "type": "requests",
                        "code": "rate_limit_exceeded",
                    }
                },
                status=429,
                headers={"retry-after-ms": "10"},
            )
        return web.json_response(
            {
                "id": "c1",
                "object": "chat.completion",
                "created": 0,
                "model": "fake",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": self.reply},
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        )


async def _serve(app):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, f"http://127.0.0.1:{port}"


@pytest.fixture
async def world(monkeypatch, tmp_path):
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.client.telegram import TelegramAPIServer
    from aiogram.enums import ParseMode

    from tgagent.config import Settings

    tg = FakeTelegram()
    tg_app = web.Application()
    tg_app.router.add_post("/bot{token}/{method}", tg.handle)
    tg_runner, tg_url = await _serve(tg_app)
    model_box = {}

    async def model_handle(request):
        return await model_box["m"].handle(request)

    m_app = web.Application()
    m_app.router.add_post("/v1/chat/completions", model_handle)
    m_runner, m_url = await _serve(m_app)

    for k, v in {
        "TELEGRAM_BOT_TOKEN": "42:fake",
        "OPENAI_API_KEY": "k",
        "MODEL": "openai:fake",
        "OPENAI_BASE_URL": m_url + "/v1",
        "ALLOWED_USER_IDS": str(OWNER),
        "SANDBOX_ROOT": str(tmp_path / "ws"),
        "FAST_MODE": "1",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("FALLBACK_MODEL", raising=False)
    monkeypatch.setattr(paths, "HOME", tmp_path)
    monkeypatch.setattr(agent, "_agent", None)
    monkeypatch.setattr(agent, "RETRY_BACKOFF_S", (0.05, 0.05, 0.05), raising=False)
    bots = []

    def setup():
        bot_mod.settings = Settings()
        bot_mod.bot = Bot(
            "42:fake",
            session=AiohttpSession(api=TelegramAPIServer.from_base(tg_url)),
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        bots.append(bot_mod.bot)

    monkeypatch.setattr(bot_mod, "setup", setup)
    # A real restart is a new process; here the module's dispatcher is reused,
    # so give it fresh loop-bound primitives for this test's event loop.
    monkeypatch.setattr(bot_mod.dp, "_running_lock", asyncio.Lock())
    monkeypatch.setattr(bot_mod.dp, "_stop_signal", None)
    monkeypatch.setattr(bot_mod.dp, "_stopped_signal", None)
    monkeypatch.setattr(bot_mod, "bot", None)
    monkeypatch.setattr(bot_mod, "settings", None)
    RELEASE.clear()
    yield type("W", (), {"tg": tg, "model": model_box})
    RELEASE.set()
    for b in bots:
        await b.session.close()
    await tg_runner.cleanup()
    await m_runner.cleanup()


async def _stop(task):
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, SystemExit):
        pass


async def _until(cond, timeout=20):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.05)


async def test_rate_limited_model_flooded_telegram_and_long_reply(world):
    def _units(t):  # Telegram's length: UTF-16 code units
        return len(t.encode("utf-16-le")) // 2

    reply = "".join(f"Bagian {i}: 🚀 semua cek & tes lulus <ok>\n" for i in range(400))
    world.model["m"] = FakeModel(reply, fail=4)  # SDK retries 3x, then the agent retries
    world.tg.push("tulis laporan lengkap")
    task = asyncio.create_task(bot_mod.main())
    try:
        await _until(
            lambda: (
                "".join(world.tg.sent).count("Bagian") == 400
                or any("error" in t.lower() for t in world.tg.sent)
            )
        )
    finally:
        await _stop(task)
    import html

    got = html.unescape("".join(world.tg.sent))
    assert got == reply  # every character arrived, in order, HTML-safe
    assert len(world.tg.sent) >= 4 and all(_units(t) <= 4096 for t in world.tg.sent)
    assert world.model["m"].requests == 5


async def test_killed_mid_turn_then_restarted(world, monkeypatch):
    # A real restart is a new process, so the single-instance flock is free
    # again; here both lifetimes share one process, so the lock is bypassed.
    monkeypatch.setattr(bot_mod, "_acquire_instance_lock", lambda: None)
    world.model["m"] = FakeModel("", hang=True)
    world.tg.push("deploy toko-online ke Pages")
    first = asyncio.create_task(bot_mod.main())
    await asyncio.wait_for(world.model["m"].seen.wait(), 20)
    await _stop(first)  # the process dies while the model is working
    await bot_mod.bot.session.close()
    bot_mod.bot = None

    world.tg.flood_once = False
    world.model["m"] = FakeModel("siap")
    second = asyncio.create_task(bot_mod.main())
    try:
        await _until(lambda: any("restart" in t for t in world.tg.sent))
    finally:
        await _stop(second)
    notice = next(t for t in world.tg.sent if "restart" in t)
    assert "deploy toko-online ke Pages" in notice and "kirim ulang" in notice
