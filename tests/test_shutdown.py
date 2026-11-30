"""Test clean bot shutdown: SIGINT/SIGTERM fires handler -> polling stops."""

import asyncio

from tgagent import bot as tgbot


class _FakeDP:
    def __init__(self):
        self.stopped = False
        self.started = False
        self._ev = asyncio.Event()

    async def start_polling(self, bot, handle_signals=False):
        self.started = True
        assert handle_signals is False
        await self._ev.wait()

    async def stop_polling(self):
        self.stopped = True
        self._ev.set()


async def test_main_stops_on_signal(monkeypatch):
    fake = _FakeDP()
    monkeypatch.setattr(tgbot, "dp", fake)
    monkeypatch.setattr(tgbot, "setup", lambda: None)
    monkeypatch.setattr(tgbot, "bot", object())
    monkeypatch.setattr(tgbot, "settings", type("S", (), {"SANDBOX_ROOT": "/tmp"})())

    handlers = {}
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        loop, "add_signal_handler", lambda sig, cb, *a: handlers.__setitem__(sig, cb)
    )

    task = asyncio.create_task(tgbot.main())
    await asyncio.sleep(0.05)
    assert fake.started
    assert 2 in handlers and 15 in handlers

    handlers[2]()  # SIGINT
    await asyncio.wait_for(task, timeout=2)
    assert fake.stopped
