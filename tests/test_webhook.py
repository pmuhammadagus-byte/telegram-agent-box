import asyncio
import socket
import types

import aiohttp
import pytest

from tgagent import webhook


def test_full_url():
    assert (
        webhook.full_url("https://8080-x.instabox.app/") == "https://8080-x.instabox.app/telegram"
    )
    assert webhook.full_url("https://h/telegram") == "https://h/telegram"


def test_setup_publishes_port_and_writes_env(monkeypatch):
    saved = {}
    monkeypatch.setattr("tgagent.mcp.set_env", lambda k, v: saved.__setitem__(k, v))
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return types.SimpleNamespace(
            returncode=0, stdout='{"url": "https://8080-abc.instabox.app"}', stderr=""
        )

    out = []
    assert webhook.setup_webhook([], out=out.append, run=run) == 0
    assert calls[0][:3] == ["instabox-port", "publish", "8080"] and "--public" in calls[0]
    assert saved["WEBHOOK_URL"] == "https://8080-abc.instabox.app"
    assert len(saved["WEBHOOK_SECRET"]) >= 32
    assert "restart" in out[0]


def test_setup_rejects_http_and_handles_missing_tool(monkeypatch):
    monkeypatch.setattr("tgagent.mcp.set_env", lambda k, v: None)
    out = []
    assert webhook.setup_webhook(["http://x"], out=out.append) == 2

    def boom(*a, **k):
        raise FileNotFoundError("instabox-port")

    assert webhook.setup_webhook([], out=out.append, run=boom) == 1
    assert "tgagent webhook https://" in out[-1]


def test_settings_require_secret(monkeypatch):
    from tgagent.config import Settings

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:x")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("WEBHOOK_URL", "https://h")
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    with pytest.raises(ValueError, match="WEBHOOK_SECRET"):
        Settings()


async def test_keep_awake_without_key_is_noop(monkeypatch):
    monkeypatch.delenv("INSTABOX_API_KEY", raising=False)
    async with webhook.keep_awake():
        pass


async def test_keep_awake_takes_and_releases_lease(monkeypatch):
    monkeypatch.setenv("INSTABOX_API_KEY", "k")
    monkeypatch.setenv("INSTABOX_MACHINE_ID", "m_1")
    seen = []

    class C:
        async def put(self, url, headers, json):
            seen.append(("put", url, json["ttlSeconds"]))
            return types.SimpleNamespace(status_code=200, text="")

        async def delete(self, url, headers):
            seen.append(("delete", url))

    async with webhook.keep_awake(client=C()):
        await asyncio.sleep(0.01)
    assert seen[0][0] == "put" and "/v1/machines/m_1/activity-leases/tgagent-" in seen[0][1]
    assert seen[-1][0] == "delete" and seen[-1][1] == seen[0][1]


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


async def test_serve_delivers_update_and_rejects_bad_secret():
    from aiogram import Bot, Dispatcher

    dp = Dispatcher()
    got = []

    @dp.message()
    async def on_msg(m):
        got.append(m.text)

    bot = Bot("123456:ABCdef")
    registered = {}

    async def set_webhook(url, **kw):
        registered.update(url=url, **kw)
        return True

    bot.set_webhook = set_webhook
    port = _free_port()
    s = types.SimpleNamespace(
        WEBHOOK_URL="https://8080-x.instabox.app", WEBHOOK_SECRET="s" * 32, WEBHOOK_PORT=port
    )
    stop = asyncio.Event()
    task = asyncio.create_task(webhook.serve(dp, bot, s, stop))
    for _ in range(50):
        await asyncio.sleep(0.02)
        if registered:
            break
    assert registered["url"] == "https://8080-x.instabox.app/telegram"
    assert registered["secret_token"] == "s" * 32
    upd = {
        "update_id": 1,
        "message": {
            "message_id": 1,
            "date": 0,
            "text": "halo",
            "chat": {"id": 5, "type": "private"},
            "from": {"id": 5, "is_bot": False, "first_name": "a"},
        },
    }
    async with aiohttp.ClientSession() as http:
        bad = await http.post(
            f"http://127.0.0.1:{port}/telegram",
            json=upd,
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
        )
        assert bad.status == 401
        ok = await http.post(
            f"http://127.0.0.1:{port}/telegram",
            json=upd,
            headers={"X-Telegram-Bot-Api-Secret-Token": "s" * 32},
        )
        assert ok.status == 200
        health = await http.get(f"http://127.0.0.1:{port}/")
        assert health.status == 200
    for _ in range(50):
        await asyncio.sleep(0.02)
        if got:
            break
    assert got == ["halo"]
    stop.set()
    await task
    await bot.session.close()


# ---- temuan audit R-7: --port tanpa nilai, dan jangan dengar di 0.0.0.0 ----


def test_port_flag_needs_a_number(monkeypatch):
    """`tgagent webhook --port` dulu IndexError, bukan pesan yang bisa dibaca."""
    monkeypatch.delenv("WEBHOOK_PORT", raising=False)
    out = []
    assert webhook.setup_webhook(["--port"], out=out.append) == 2
    assert "--port butuh nomor" in out[-1]
    out = []
    assert webhook.setup_webhook(["--port", "abc"], out=out.append) == 2
    assert "angka" in out[-1]
    out = []
    assert webhook.setup_webhook(["--port", "70000"], out=out.append) == 2
    assert "1-65535" in out[-1]


def test_port_from_flag_and_env(monkeypatch):
    monkeypatch.delenv("WEBHOOK_PORT", raising=False)
    assert webhook.port_from([]) == 8080
    assert webhook.port_from(["--port", "9001"]) == 9001
    monkeypatch.setenv("WEBHOOK_PORT", "7000")
    assert webhook.port_from([]) == 7000
    monkeypatch.setenv("WEBHOOK_PORT", "bukan-angka")
    with pytest.raises(ValueError):
        webhook.port_from([])


def test_setup_uses_the_given_port(monkeypatch):
    saved = {}
    monkeypatch.setattr("tgagent.mcp.set_env", lambda k, v: saved.__setitem__(k, v))
    monkeypatch.setenv("WEBHOOK_SECRET", "s" * 32)
    monkeypatch.delenv("WEBHOOK_PORT", raising=False)
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return types.SimpleNamespace(
            returncode=0, stdout='{"url": "https://x.instabox.app"}', stderr=""
        )

    out = []
    assert webhook.setup_webhook(["--port", "9001"], out=out.append, run=run) == 0
    assert calls[0][:3] == ["instabox-port", "publish", "9001"]
    assert saved["WEBHOOK_PORT"] == "9001"


def test_bind_host_defaults_to_loopback(monkeypatch):
    monkeypatch.delenv("WEBHOOK_HOST", raising=False)
    assert webhook.bind_host() == "127.0.0.1"
    monkeypatch.setenv("WEBHOOK_HOST", "  ")
    assert webhook.bind_host() == "127.0.0.1"
    monkeypatch.setenv("WEBHOOK_HOST", "0.0.0.0")
    assert webhook.bind_host() == "0.0.0.0"


async def test_serve_listens_on_loopback(monkeypatch):
    """Port webhook jangan terbuka ke seluruh jaringan mesin tanpa diminta."""
    import aiohttp.web as web_mod
    from aiogram import Bot, Dispatcher

    bound = {}
    real = web_mod.TCPSite

    def spy(runner, host, port, *a, **kw):
        bound["host"] = host
        return real(runner, host, port, *a, **kw)

    monkeypatch.setattr(web_mod, "TCPSite", spy)
    monkeypatch.delenv("WEBHOOK_HOST", raising=False)

    dp = Dispatcher()
    bot = Bot("123456:ABCdef")

    async def set_webhook(url, **kw):
        return True

    bot.set_webhook = set_webhook
    port = _free_port()
    s = types.SimpleNamespace(
        WEBHOOK_URL="https://8080-x.instabox.app", WEBHOOK_SECRET="s" * 32, WEBHOOK_PORT=port
    )
    stop = asyncio.Event()
    task = asyncio.create_task(webhook.serve(dp, bot, s, stop))
    for _ in range(50):
        await asyncio.sleep(0.02)
        if bound:
            break
    stop.set()
    await task
    await bot.session.close()
    assert bound.get("host") == "127.0.0.1"
