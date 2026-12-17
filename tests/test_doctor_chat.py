"""Bot-silent diagnosis (doctor), background start, TUI chat."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from tgagent import doctor, tui


class FakeBot:
    def __init__(self, hook="", conflict=False, bad_token=False):
        self.hook, self.conflict, self.bad = hook, conflict, bad_token

    async def get_me(self):
        if self.bad:
            from aiogram.exceptions import TelegramUnauthorizedError

            raise TelegramUnauthorizedError(method=None, message="Unauthorized")
        return SimpleNamespace(username="tes_bot")

    async def get_webhook_info(self):
        return SimpleNamespace(url=self.hook)

    async def get_updates(self, **kw):
        if self.conflict:
            from aiogram.exceptions import TelegramConflictError

            raise TelegramConflictError(method=None, message="Conflict")
        return []


def test_telegram_checks_all_ok():
    out = asyncio.run(doctor.telegram_checks("1:x", False, client=FakeBot()))
    assert all(ok for ok, *_ in out) and "@tes_bot" in out[0][2]


def test_telegram_checks_flags_webhook_and_second_poller():
    out = asyncio.run(
        doctor.telegram_checks("1:x", False, client=FakeBot(hook="https://x/hook", conflict=True))
    )
    bad = {label for ok, label, _ in out if not ok}
    assert bad == {"Webhook", "Bot lain"}


def test_telegram_checks_bad_token():
    out = asyncio.run(doctor.telegram_checks("1:x", False, client=FakeBot(bad_token=True)))
    assert out == [(False, "Token bot", "ditolak Telegram: salin ulang token dari @BotFather")]


def test_bot_status_reads_pid_file(tmp_path, monkeypatch):
    import os

    monkeypatch.setattr(doctor, "PID_FILE", tmp_path / "bot.pid")
    monkeypatch.setattr(doctor, "unit_path", lambda home=None: tmp_path / "none.service")
    assert doctor.bot_status()[0] is False
    (tmp_path / "bot.pid").write_text(str(os.getpid()))
    running, detail = doctor.bot_status()
    assert running and "background" in detail


def test_start_background_spawns_detached(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "PID_FILE", tmp_path / "bot.pid")
    monkeypatch.setattr(doctor, "LOG_FILE", tmp_path / "bot.log")
    monkeypatch.setattr(doctor, "unit_path", lambda home=None: tmp_path / "none.service")
    calls = []
    msg = doctor.start_background(popen=lambda cmd, **kw: calls.append((cmd, kw)))
    assert calls[0][0][-1] == "--bot" and calls[0][1]["start_new_session"]
    assert "background" in msg


def test_install_service_enables_linger(tmp_path):
    from tgagent import setup_wizard as sw

    calls = []
    run = lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0, stderr="")
    msg = sw.install_service(exe="/x/tgagent", run=run, home=tmp_path)
    assert calls[-1][:2] == ["loginctl", "enable-linger"]
    assert "Peringatan" not in msg


def test_install_service_falls_back_to_background(tmp_path):
    from tgagent import setup_wizard as sw

    run = lambda cmd, **kw: SimpleNamespace(returncode=1, stderr="Failed to connect to bus")
    started = []
    msg = sw.install_service(
        exe="/x/tgagent",
        run=run,
        home=tmp_path,
        start=lambda exe: started.append(exe) or "bot jalan di background",
    )
    assert started == ["/x/tgagent"] and "bot jalan di background" in msg


def test_run_agent_timeout_gives_reply(monkeypatch):
    from tgagent import agent

    async def slow(*a, **k):
        await asyncio.sleep(5)

    monkeypatch.setattr(agent, "_drive", slow)
    monkeypatch.setattr(agent, "AGENT_TIMEOUT_S", 0.05)
    monkeypatch.setattr(agent, "RETRY_TIMEOUT_S", 0.05)
    reply = asyncio.run(agent.run_agent("halo", []))
    assert "tidak menjawab" in reply and "tgagent doctor" in reply


def test_run_agent_error_names_the_cause(monkeypatch):
    from tgagent import agent

    async def boom(*a, **k):
        raise PermissionError("bad key")

    monkeypatch.setattr(agent, "_drive", boom)
    reply = asyncio.run(agent.run_agent("halo", []))
    assert "PermissionError" in reply


def test_chat_once_uses_agent_and_keeps_history(monkeypatch):
    from tgagent import agent, store

    seen = []

    async def fake_run(text, history, images=None):
        seen.append((text, list(history)))
        return f"jawab:{text}"

    monkeypatch.setattr(agent, "run_agent", fake_run)
    store.clear(tui.TUI_CHAT_ID)
    assert asyncio.run(tui.chat_once("satu", values={})) == "jawab:satu"
    asyncio.run(tui.chat_once("dua", values={}))
    assert seen[1][1] == [("user", "satu"), ("assistant", "jawab:satu")]


def test_chat_config_problem():
    assert "key" in tui._chat_config_problem({"TELEGRAM_BOT_TOKEN": "1:x"})
    assert tui._chat_config_problem({"TELEGRAM_BOT_TOKEN": "1:x", "OPENAI_API_KEY": "k"}) == ""


@pytest.mark.asyncio
async def test_tui_chat_tab_typing_does_not_trigger_shortcuts(tmp_path, monkeypatch):
    """Letters typed in the chat box (q, s, 1...) go to the box, not to quit/save/tabs."""
    from textual.widgets import Input, RichLog, TabbedContent

    from tgagent import agent

    async def fake_run(text, history, images=None):
        return "halo juga"

    monkeypatch.setattr(agent, "run_agent", fake_run)
    monkeypatch.setattr(tui, "ENV", tmp_path / ".env")
    tui.ENV.write_text("TELEGRAM_BOT_TOKEN=1:x\nOPENAI_API_KEY=k\n")
    app = tui.AgentApp()
    async with app.run_test(size=(120, 38)) as pilot:
        await pilot.press("5")
        assert app.query_one(TabbedContent).active == "chat"
        box = app.query_one("#chat-input", Input)
        assert app.focused is box
        await pilot.press("q", "s", "1", "enter")
        await pilot.pause(0.3)
        await app.workers.wait_for_complete()
        await pilot.pause(0.1)
        text = "\n".join(
            str(l.text) if hasattr(l, "text") else str(l)
            for l in app.query_one("#chat-log", RichLog).lines
        )
        assert "qs1" in text and "halo juga" in text
        assert app.query_one(TabbedContent).active == "chat" and app.is_running
        await pilot.press("escape", "1")
        assert app.query_one(TabbedContent).active == "overview"


def test_unit_check_flags_old_unit(tmp_path):
    from tgagent import doctor

    unit = tmp_path / ".config/systemd/user/tgagent-bot.service"
    unit.parent.mkdir(parents=True)
    unit.write_text("[Service]\nExecStart=/x/tgagent --bot\nRestart=on-failure\nRestartSec=5\n")
    ok, label, detail = doctor.unit_check(tmp_path)
    assert not ok and label == "Unit systemd"
    assert "NoNewPrivileges" in detail and "tgagent service" in detail


def test_unit_check_accepts_fresh_unit(tmp_path):
    from tgagent import doctor
    from tgagent import setup_wizard as sw

    unit = tmp_path / ".config/systemd/user/tgagent-bot.service"
    unit.parent.mkdir(parents=True)
    unit.write_text(sw.unit_text("/x/tgagent"))
    assert doctor.unit_check(tmp_path)[0]


def test_unit_check_without_service(tmp_path):
    from tgagent import doctor

    assert doctor.unit_check(tmp_path)[0]


def test_ripgrep_check_reports_where_it_was_found(monkeypatch):
    """grep/symbols shell out to rg; doctor must say where rg is, not just OK."""
    monkeypatch.setattr(
        doctor.shutil, "which", lambda name: "/usr/bin/rg" if name == "rg" else None
    )
    ok, label, detail = doctor.ripgrep_check()
    assert ok and label == "ripgrep" and detail == "/usr/bin/rg"


def test_ripgrep_check_missing_names_the_fix(monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    ok, label, detail = doctor.ripgrep_check()
    assert not ok and label == "ripgrep"
    assert "apt install ripgrep" in detail and "grep" in detail


def test_installer_warns_about_missing_ripgrep():
    """Tanpa rg, tool grep dan symbols mati; installer harus mengatakannya."""
    text = (Path(__file__).resolve().parents[1] / "install.sh").read_text()
    assert "command -v rg" in text
    assert "apt install ripgrep" in text


async def test_model_check_does_not_print_the_key(monkeypatch):
    """Audit 2026-12-18: doctor mencetak teks exception mentah dari provider."""
    from tgagent import agent, doctor

    key = "sk-live-abcdef1234567890"

    def boom(*a, **kw):
        raise RuntimeError(f"401 Incorrect API key provided: {key}")

    monkeypatch.setattr(agent, "build", boom)
    ok, label, detail = await doctor.model_check(timeout=1)

    assert ok is False and label == "Model"
    assert key not in detail
    assert "RAHASIA" in detail
