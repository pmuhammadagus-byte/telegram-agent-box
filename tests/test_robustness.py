"""Real-world failures the bot must survive, each replayed without network:
model API errors and outages, Telegram flood control and network drops, long
replies, crashes and restarts mid-turn, bad config, and updating an install."""

import asyncio
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import (
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.methods import GetMe, SendMessage
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

from tgagent import agent, store
from tgagent import bot as bot_mod

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def no_wait(monkeypatch):
    """Back-off waits become instant; the waits asked for are recorded."""
    waits = []
    real_sleep = asyncio.sleep

    async def fake_sleep(s, *a, **k):
        waits.append(s)
        await real_sleep(0)

    monkeypatch.setattr(agent.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(bot_mod.asyncio, "sleep", fake_sleep)
    return waits


def _http(status, body=None, headers=None):
    return ModelHTTPError(status_code=status, model_name="test-model", body=body, headers=headers)


# ---- model API failures -------------------------------------------------------


async def test_rate_limit_is_retried_then_answered(scripted, no_wait):
    calls = []

    def model(messages, info):
        calls.append(1)
        if len(calls) < 3:
            raise _http(429, {"error": {"code": "rate_limit_exceeded"}})
        return ModelResponse(parts=[TextPart("Halo, sudah normal lagi.")])

    scripted(model)
    reply = await agent.run_agent("halo", [])
    assert reply == "Halo, sudah normal lagi."
    assert len(calls) == 3
    assert no_wait[:2] == [5, 15]


async def test_provider_outage_gives_plain_reason_not_a_crash(scripted, no_wait):
    calls = []

    def model(messages, info):
        calls.append(1)
        raise _http(503)

    scripted(model)
    reply = await agent.run_agent("halo", [])
    assert len(calls) == agent.MODEL_RETRIES + 1
    assert "sibuk atau bermasalah (503)" in reply and "kirim ulang" in reply


async def test_retry_after_from_provider_is_honoured(scripted, no_wait):
    calls = []

    def model(messages, info):
        calls.append(1)
        if len(calls) == 1:
            # retry_after is a read-only property in pydantic-ai: it is parsed
            # from the Retry-After header, so the error carries the header.
            raise _http(429, headers={"retry-after": "12"})
        return ModelResponse(parts=[TextPart("ok")])

    scripted(model)
    assert await agent.run_agent("halo", []) == "ok"
    assert 12.0 in no_wait


async def test_wrong_api_key_is_not_retried_and_says_what_to_fix(scripted, no_wait):
    calls = []

    def model(messages, info):
        calls.append(1)
        raise _http(401, {"error": {"message": "Incorrect API key"}})

    scripted(model)
    reply = await agent.run_agent("halo", [])
    assert len(calls) == 1
    assert "API key" in reply and "tgagent setup" in reply


async def test_empty_balance_is_named(scripted, no_wait):
    def model(messages, info):
        raise _http(429, {"error": {"code": "insufficient_quota"}})

    scripted(model)
    reply = await agent.run_agent("halo", [])
    assert "Kuota/saldo" in reply and no_wait == []


async def test_error_after_a_tool_ran_is_not_retried(scripted, no_wait):
    """Retrying would run the tools twice (a commit, a message, a delete)."""
    calls = []

    def model(messages, info):
        calls.append(1)
        if len(calls) == 1:
            return ModelResponse(parts=[ToolCallPart("todo_write", {"content": "1. cek"})])
        raise _http(502)

    scripted(model)
    reply = await agent.run_agent("buat rencana", [])
    assert len(calls) == 2
    # Ringkasan ke pemilik memakai bahasa manusia (lihat humanize/verify).
    assert "Yang sudah dikerjakan sebelum gagal: memperbarui daftar tugas" in reply


async def test_history_too_long_is_retried_with_recent_turns(scripted, no_wait, monkeypatch):
    seen = []

    def model(messages, info):
        seen.append(len(messages))
        if len(seen) == 1:
            raise _http(400, {"error": {"code": "context_length_exceeded"}})
        return ModelResponse(parts=[TextPart("ringkas")])

    scripted(model)
    history = [
        ("user", f"pesan {i}") if i % 2 == 0 else ("assistant", f"jawab {i}") for i in range(12)
    ]
    assert await agent.run_agent("lanjut", history) == "ringkas"
    assert seen[1] < seen[0]


def test_fallback_model_is_used_when_configured(monkeypatch):
    from pydantic_ai.models.fallback import FallbackModel

    from tgagent.config import Settings

    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("MODEL", "openai:gpt-4o")
    monkeypatch.setenv("FALLBACK_MODEL", "openai:gpt-4o-mini")
    # config.py memuat ~/.tgagent/.env saat diimpor, jadi di mesin yang sudah
    # dipakai OPENAI_BASE_URL bisa ikut masuk dan _one_model lalu mengembalikan
    # objek model, bukan string. Tes ini menguji cabang tanpa base URL.
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert isinstance(agent._model(Settings(validate=False)), FallbackModel)
    monkeypatch.setenv("FALLBACK_MODEL", "nope:not-a-model")
    assert agent._model(Settings(validate=False)) == "openai:gpt-4o"  # typo never breaks main


# ---- Telegram failures ----------------------------------------------------------

M = SendMessage(chat_id=1, text="x")


async def test_flood_control_waits_and_delivers(no_wait):
    sent, fails = [], [TelegramRetryAfter(M, "Too Many Requests", retry_after=7)]

    async def send(text, **kw):
        if fails:
            raise fails.pop()
        sent.append(text)

    assert await bot_mod._deliver(send, "halo")
    assert sent == ["halo"] and no_wait == [7]


async def test_network_drop_and_5xx_are_retried(no_wait):
    sent = []
    fails = [TelegramServerError(M, "Bad Gateway"), TelegramNetworkError(M, "timeout")]

    async def send(text, **kw):
        if fails:
            raise fails.pop()
        sent.append(text)

    assert await bot_mod._deliver(send, "halo")
    assert sent == ["halo"] and len(no_wait) == 2


async def test_undeliverable_reply_never_raises(no_wait):
    async def blocked(text, **kw):
        raise TelegramForbiddenError(M, "bot was blocked by the user")

    async def down(text, **kw):
        raise TelegramNetworkError(M, "no route to host")

    assert await bot_mod._deliver(blocked, "x") is False
    assert await bot_mod._deliver(down, "x") is False


# ---- long messages ----------------------------------------------------------------


def test_emoji_heavy_reply_fits_telegram_limit():
    """Telegram counts UTF-16 units: 3,000 emoji are 6,000 units, over 4,096."""
    text = "🚀" * 3000
    chunks = agent._split(text)
    assert "".join(chunks) == text
    assert all(agent._units(c) <= 4096 for c in chunks)


def test_split_keeps_html_entities_and_lines_whole():
    import html

    text = html.escape(("baris & <tag> " * 30 + "\n") * 40)
    chunks = agent._split(text)
    assert "".join(chunks) == text
    for c in chunks:  # no entity cut in half: each piece unescapes on its own
        assert not re.search(r"&[a-z]*$", c) and not c.startswith(("amp;", "lt;", "gt;"))
    assert all(c.endswith("\n") for c in chunks[:-1])


def test_split_long_word_without_spaces():
    text = "x" * 9000
    chunks = agent._split(text)
    assert "".join(chunks) == text and all(len(c) <= 4000 for c in chunks)


async def test_long_reply_arrives_in_order(no_wait):
    m = SimpleNamespace(answer=AsyncMock())
    body = "\n".join(f"langkah {i}: " + "ok " * 30 for i in range(200))
    await bot_mod._reply(m, body)
    got = "".join(c.args[0] for c in m.answer.await_args_list)
    assert got == body and m.answer.await_count > 1


# ---- crashes and restarts ------------------------------------------------------------


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setattr(
        bot_mod, "settings", SimpleNamespace(ALLOWED_USER_IDS={1}, SANDBOX_ROOT="/tmp")
    )
    monkeypatch.setattr(
        bot_mod, "bot", SimpleNamespace(send_chat_action=AsyncMock(), send_message=AsyncMock())
    )
    sent = []

    async def send(text):
        sent.append(text)

    return sent, send


async def test_internal_error_gets_a_reply_not_silence(chat, monkeypatch):
    sent, send = chat

    async def broken(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(bot_mod, "run_agent", broken)
    await bot_mod._process(5, 1, "halo", send)
    assert len(sent) == 1 and "RuntimeError" in sent[0] and "kirim ulang" in sent[0]
    assert store.inflight_all() == []


async def test_restart_mid_turn_is_reported_after_start(chat, monkeypatch):
    _sent, send = chat
    started = asyncio.Event()

    async def slow(*a, **k):
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(bot_mod, "run_agent", slow)
    task = asyncio.create_task(bot_mod._process(5, 1, "deploy toko-online", send))
    await started.wait()
    task.cancel()  # SIGTERM / crash while the model works
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store.inflight_all() == [(5, "deploy toko-online")]

    assert await bot_mod.notify_interrupted() == 1  # next start
    msg = bot_mod.bot.send_message.await_args
    assert msg.args[0] == 5 and "restart" in msg.args[1] and "deploy toko-online" in msg.args[1]
    assert store.inflight_all() == []


async def test_finished_turn_leaves_no_marker(chat, monkeypatch):
    sent, send = chat
    monkeypatch.setattr(bot_mod, "run_agent", AsyncMock(return_value="selesai"))
    await bot_mod._process(5, 1, "halo", send)
    assert sent == ["selesai"] and store.inflight_all() == []


class _DyingDP:
    async def start_polling(self, bot, handle_signals=False):
        await asyncio.sleep(0)
        raise RuntimeError("polling loop died")

    async def stop_polling(self):
        pass


def test_dead_polling_exits_for_a_restart(monkeypatch):
    """Before: the process stayed up with no poller, a bot that never answers."""
    monkeypatch.setattr(bot_mod, "dp", _DyingDP())
    monkeypatch.setattr(bot_mod, "setup", lambda: None)
    monkeypatch.setattr(
        bot_mod,
        "bot",
        SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(username="b")),
            set_my_commands=AsyncMock(),
            delete_webhook=AsyncMock(),
            send_message=AsyncMock(),
        ),
    )
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(SANDBOX_ROOT="/tmp", TIMEZONE="UTC"))
    monkeypatch.setattr(bot_mod, "_acquire_instance_lock", lambda: None)
    # main() returns the code and run_bot() turns it into SystemExit(code), so
    # the process exits non-zero and systemd (Restart=always) starts it again.
    assert asyncio.run(bot_mod.main()) == 1


def test_revoked_token_exits_with_the_fix(monkeypatch):
    monkeypatch.setattr(bot_mod, "setup", lambda: None)
    monkeypatch.setattr(
        bot_mod,
        "bot",
        SimpleNamespace(
            get_me=AsyncMock(side_effect=TelegramUnauthorizedError(GetMe(), "Unauthorized")),
            set_my_commands=AsyncMock(),
            delete_webhook=AsyncMock(),
        ),
    )
    monkeypatch.setattr(bot_mod, "settings", SimpleNamespace(SANDBOX_ROOT="/tmp", TIMEZONE="UTC"))
    monkeypatch.setattr(bot_mod, "_acquire_instance_lock", lambda: None)
    # See test_dead_polling_exits_for_a_restart: SystemExit has to be caught
    # around a whole run, not around an await in the test's own loop.
    with pytest.raises(SystemExit) as e:
        asyncio.run(bot_mod.main())
    assert "TELEGRAM_BOT_TOKEN" in str(e.value.code) and "tgagent setup" in str(e.value.code)


def test_service_always_restarts_and_waits_for_the_network():
    from tgagent.setup_wizard import unit_text

    unit = unit_text("/x/tgagent")
    assert "Restart=always" in unit and "Wants=network-online.target" in unit


def test_restart_command_refreshes_unit_and_restarts_service(tmp_path, monkeypatch):
    from tgagent import doctor

    unit = tmp_path / ".config/systemd/user/tgagent-bot.service"
    unit.parent.mkdir(parents=True)
    unit.write_text("[Service]\nRestart=on-failure\n")  # unit from an old install
    calls = []
    run = lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0, stderr="")
    msg = doctor.restart_bot(run=run, home=tmp_path)
    assert "Restart=always" in unit.read_text()
    assert ["systemctl", "--user", "restart", "tgagent-bot.service"] in calls
    assert "versi baru" in msg


def test_restart_command_restarts_background_bot(tmp_path, monkeypatch):
    from tgagent import doctor

    monkeypatch.setattr(doctor, "PID_FILE", tmp_path / "bot.pid")
    monkeypatch.setattr(doctor, "LOG_FILE", tmp_path / "bot.log")
    (tmp_path / "bot.pid").write_text("424242")
    alive = {424242}
    monkeypatch.setattr(doctor, "_pid_alive", lambda pid: pid in alive)
    monkeypatch.setattr(doctor, "service_state", lambda run=None: "")
    killed, started = [], []
    msg = doctor.restart_bot(
        home=tmp_path,
        kill=lambda pid, sig: killed.append(pid) or alive.clear(),
        popen=lambda cmd, **kw: started.append(cmd),
    )
    assert killed == [424242] and started and started[0][-1] == "--bot"
    assert "di-restart" in msg


# ---- bad config ----------------------------------------------------------------------


@pytest.fixture
def env(monkeypatch):
    for k in (
        "TELEGRAM_BOT_TOKEN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "MODEL",
        "FALLBACK_MODEL",
        "ALLOWED_USER_IDS",
        "OPENAI_BASE_URL",
        "WEB_SEARCH",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:t")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    return monkeypatch


def test_typo_in_allowed_ids_explains_instead_of_traceback(env):
    from tgagent.config import Settings

    env.setenv("ALLOWED_USER_IDS", "6206096363, @agus")
    with pytest.raises(ValueError, match="ALLOWED_USER_IDS.*@agus"):
        Settings()


def test_allowed_ids_tolerate_spaces_and_semicolons(env):
    from tgagent.config import Settings

    env.setenv("ALLOWED_USER_IDS", " 6206096363 ; 42 ,")
    assert Settings().ALLOWED_USER_IDS == {6206096363, 42}


@pytest.mark.parametrize(
    "model,match",
    [
        ("gpt-4o", "provider:nama"),
        ("anthropic:claude-sonnet-4-5", "ANTHROPIC_API_KEY"),
    ],
)
def test_model_mismatch_is_caught_at_start(env, model, match):
    from tgagent.config import Settings

    env.setenv("MODEL", model)
    with pytest.raises(ValueError, match=match):
        Settings()


def test_anthropic_provider_is_installed():
    """MODEL=anthropic:... is offered in config; the package must be there."""
    import importlib

    importlib.import_module("pydantic_ai.models.anthropic")


# ---- install / update ----------------------------------------------------------------


def _git(*args, cwd):
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        },
    )


@pytest.fixture
def install_world(tmp_path):
    """An 'origin' repo and an installed app dir cloned from it, with a stub
    venv so the update runs without network."""
    if not shutil.which("git") or not shutil.which("bash"):
        pytest.skip("needs git and bash")
    origin = tmp_path / "origin"
    origin.mkdir()
    _git("init", "-q", "-b", "main", cwd=origin)
    (origin / "app.py").write_text("v = 1\n")
    _git("add", ".", cwd=origin)
    _git("commit", "-qm", "v1", cwd=origin)
    home = tmp_path / "home"
    app = home / ".tgagent/app"
    app.parent.mkdir(parents=True)
    _git("clone", "-q", str(origin), str(app), cwd=tmp_path)
    venv = app / ".venv/bin"
    venv.mkdir(parents=True)
    log = tmp_path / "calls.log"
    for name in ("python", "pip", "tgagent"):
        (venv / name).write_text(f'#!/bin/sh\necho "{name} $*" >> {log}\n')
        (venv / name).chmod(0o755)
    return SimpleNamespace(origin=origin, app=app, home=home, log=log)


def _install(w):
    env = {
        **os.environ,
        "HOME": str(w.home),
        "TGAGENT_REPO": str(w.origin),
        "TGAGENT_NO_SETUP": "1",
        "PATH": os.environ["PATH"],
    }
    return subprocess.run(
        ["bash", str(REPO / "install.sh")],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
        check=False,
    )


def test_update_survives_local_edits_and_restarts_the_bot(install_world):
    w = install_world
    (w.app / "app.py").write_text("v = 'edited on the server'\n")
    (w.origin / "app.py").write_text("v = 2\n")
    _git("commit", "-qam", "v2", cwd=w.origin)

    r = _install(w)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (w.app / "app.py").read_text() == "v = 2\n"
    stash = subprocess.run(
        ["git", "stash", "list"], cwd=w.app, capture_output=True, text=True, check=False
    )
    assert "tgagent update" in stash.stdout  # the edit is kept, not lost
    assert "tgagent restart" in w.log.read_text()


def test_update_survives_rewritten_history(install_world):
    w = install_world
    (w.origin / "app.py").write_text("v = 3\n")
    _git("commit", "-q", "--amend", "-am", "v1 rewritten", cwd=w.origin)

    r = _install(w)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (w.app / "app.py").read_text() == "v = 3\n"
