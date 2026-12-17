"""Webhook mode and InstaBox keep-awake.

Why: on an InstaBox machine (free plan) the VM pauses after 30 idle minutes.
A long-polling bot waits silently, counts as idle, and the machine sleeps with
the bot inside it: messages go unanswered until something else wakes it. A
request to a published port DOES wake a paused machine, so in webhook mode
Telegram's own delivery wakes the bot. Telegram retries failed deliveries, so
a message sent during a resume or cooldown arrives late instead of never.

While a turn runs (waiting on a model looks idle too) an activity lease keeps
the machine up, if INSTABOX_API_KEY is set. Without it the bot still works;
only a very long silent model call can be paused mid-way.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import subprocess
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

WEBHOOK_PATH = "/telegram"
IDENTITY_FILE = Path("/etc/instabox/identity")
API = "https://api.instabox.sh"


def machine_id() -> str:
    mid = os.getenv("INSTABOX_MACHINE_ID", "").strip()
    if mid:
        return mid
    try:
        return IDENTITY_FILE.read_text().strip()
    except OSError:
        return ""


def full_url(base: str) -> str:
    base = base.rstrip("/")
    return base if base.endswith(WEBHOOK_PATH) else base + WEBHOOK_PATH


# ---- setup: tgagent webhook ------------------------------------------------


def publish_port(port: int, run=subprocess.run) -> str:
    """Publish PORT with the in-machine instabox-port tool; return its https URL."""
    r = run(
        ["instabox-port", "publish", str(port), "--name", "tgagent", "--public", "--json"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "instabox-port gagal").strip()[:300])
    try:
        data = json.loads(r.stdout)
    except ValueError:
        data = {}
    url = data.get("url") or data.get("publicUrl") or ""
    if not url:
        for tok in r.stdout.split():
            if tok.startswith("https://"):
                url = tok
                break
    if not url.startswith("https://"):
        raise RuntimeError(f"URL port tidak ditemukan di output: {r.stdout[:200]}")
    return url.rstrip("/")


def port_from(argv: list[str]) -> int:
    """Port webhook dari --port atau WEBHOOK_PORT, dengan pesan yang jelas.

    `tgagent webhook --port` tanpa nilai dulu langsung `IndexError: list index
    out of range` (argv.index("--port") + 1), dan WEBHOOK_PORT yang bukan angka
    meledak dengan ValueError. Sekarang keduanya jadi pesan + exit 2.
    """
    raw = None
    if "--port" in argv:
        i = argv.index("--port")
        raw = argv[i + 1] if i + 1 < len(argv) else ""
        if not raw or raw.startswith("-"):
            raise ValueError("--port butuh nomor, mis. tgagent webhook --port 8080")
    else:
        raw = os.getenv("WEBHOOK_PORT", "").strip()
    if not raw:
        return 8080
    try:
        port = int(raw)
    except ValueError:
        raise ValueError(f"port harus angka, bukan {raw!r}") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"port di luar rentang 1-65535: {port}")
    return port


def setup_webhook(argv: list[str], out=print, run=subprocess.run) -> int:
    """tgagent webhook [URL|off] [--port N]"""
    from tgagent import mcp

    try:
        port = port_from(argv)
    except ValueError as e:
        out(f"{e}\nPakai: tgagent webhook [URL|off] [--port 8080]")
        return 2
    args = [a for i, a in enumerate(argv) if a != "--port" and (i == 0 or argv[i - 1] != "--port")]
    if args and args[0] == "off":
        mcp.unset_env("WEBHOOK_URL")
        out(
            "Mode webhook dimatikan, bot kembali ke polling. "
            "Jalankan: systemctl --user restart tgagent-bot"
        )
        return 0
    if args:
        url = args[0].rstrip("/")
        if not url.startswith("https://"):
            out("URL webhook harus https://")
            return 2
    else:
        try:
            url = publish_port(port, run=run)
        except (RuntimeError, FileNotFoundError, subprocess.TimeoutExpired) as e:
            out(
                f"Gagal publish port {port}: {e}\n"
                "Bukan mesin InstaBox? Beri URL https publik sendiri: tgagent webhook https://..."
            )
            return 1
    mcp.set_env("WEBHOOK_URL", url)
    mcp.set_env("WEBHOOK_PORT", str(port))
    if not os.getenv("WEBHOOK_SECRET"):
        mcp.set_env("WEBHOOK_SECRET", secrets.token_urlsafe(32))
    out(
        f"Webhook: {full_url(url)} (port lokal {port})\n"
        "Jalankan: systemctl --user restart tgagent-bot  lalu  tgagent doctor"
    )
    if not os.getenv("INSTABOX_API_KEY"):
        out(
            "Opsional, supaya mesin tidak tidur saat model lama berpikir: "
            "tgagent secret INSTABOX_API_KEY (key dengan scope machines:write)"
        )
    return 0


# ---- run: webhook server ----------------------------------------------------


def bind_host() -> str:
    """Alamat yang didengarkan server webhook; default 127.0.0.1.

    Dulu `0.0.0.0`, jadi /telegram dan halaman health terbuka ke seluruh
    jaringan mesin itu. Penerbit port InstaBox meneruskan dari dalam mesin, jadi
    loopback sudah cukup. Isi WEBHOOK_HOST di .env hanya kalau penerus port-nya
    memang perlu alamat lain.
    """
    return os.getenv("WEBHOOK_HOST", "").strip() or "127.0.0.1"


async def serve(dp, bot, settings, stop: asyncio.Event) -> None:
    from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
    from aiohttp import web

    url = full_url(settings.WEBHOOK_URL)
    app = web.Application()

    async def health(_r):
        return web.Response(text="tgagent ok")

    app.router.add_get("/", health)
    # handle_in_background: answer Telegram at once, run the agent after, so a
    # long turn is never re-delivered as a duplicate by Telegram's retry.
    SimpleRequestHandler(
        dispatcher=dp, bot=bot, secret_token=settings.WEBHOOK_SECRET, handle_in_background=True
    ).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        host = bind_host()
        site = web.TCPSite(runner, host, settings.WEBHOOK_PORT)
        await site.start()
        await bot.set_webhook(
            url,
            secret_token=settings.WEBHOOK_SECRET,
            allowed_updates=dp.resolve_used_update_types(),
            drop_pending_updates=False,
        )
        logger.info("webhook mode: %s -> %s:%s", url, host, settings.WEBHOOK_PORT)
        await stop.wait()
    finally:
        # Keep the webhook registered: while the bot restarts Telegram queues
        # and retries, so no message is lost. The runner is always cleaned up,
        # so a failure above does not leave the port bound.
        await runner.cleanup()


# ---- keep awake during a turn ----------------------------------------------


@contextlib.asynccontextmanager
async def keep_awake(ttl: int = 300, client=None):
    key = os.getenv("INSTABOX_API_KEY", "")
    mid = machine_id()
    if not (key and mid):
        yield
        return
    import httpx

    url = f"{API}/v1/machines/{mid}/activity-leases/tgagent-{uuid.uuid4().hex[:8]}"
    headers = {"X-API-Key": key}
    http = client or httpx.AsyncClient(timeout=15)

    async def renew():
        while True:
            try:
                r = await http.put(url, headers=headers, json={"ttlSeconds": ttl})
                if r.status_code >= 400:
                    logger.warning("instabox lease %s: %s", r.status_code, r.text[:120])
            except Exception as e:  # noqa: BLE001 - lease Instabox tidak boleh menggagalkan turn
                logger.warning("instabox lease failed: %s", e)
            await asyncio.sleep(ttl // 2)

    task = asyncio.create_task(renew())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(Exception):
            await http.delete(url, headers=headers)
        if client is None:
            await http.aclose()
