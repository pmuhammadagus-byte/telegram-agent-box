import pytest

from tgagent import assistant_tools as at
from tgagent import runtime
from tgagent.runtime import Turn


@pytest.fixture
def turn():
    sent = []

    async def send(t):
        sent.append(t)

    t = Turn(chat_id=99, user_id=7, send=send)
    token = runtime.current.set(t)
    yield t, sent
    runtime.current.reset(token)


async def test_memory_tools(turn):
    out = await at.remember(fact="Nama: Cak Agus")
    assert out.startswith("saved as memory #")
    assert "Cak Agus" in await at.list_memories()
    mem_id = int(out.rsplit("#", 1)[1])
    assert await at.forget(memory_id=mem_id) == "deleted"
    assert await at.list_memories() == "(belum ada memori)"


async def test_skill_tools(turn):
    assert await at.skill_write(name="cek-emas", description="Cek harga emas", body="1. market_quote") == "skill saved: cek-emas"
    assert "cek-emas: Cek harga emas" in await at.skill_list()
    assert "market_quote" in await at.skill_read(name="cek-emas")
    assert (await at.skill_read(name="../x")).startswith("ERROR")


async def test_routine_tools(turn, monkeypatch):
    monkeypatch.setenv("TIMEZONE", "Asia/Jakarta")
    out = await at.routine_add(task="cek emas", when="every 2h")
    assert out.startswith("scheduled #")
    assert "[tiap 2j]" in await at.routine_list()
    rid = int(out.split("#")[1].split()[0])
    assert await at.routine_delete(routine_id=rid) == "stopped"
    assert (await at.routine_add(task="x", when="kapan-kapan")).startswith("ERROR")


async def test_send_update_limited(turn):
    t, sent = turn
    for i in range(at.MAX_UPDATES_PER_TURN):
        assert await at.send_update(text=f"langkah {i}") == "sent"
    assert (await at.send_update(text="lagi")).startswith("ERROR")
    assert len(sent) == at.MAX_UPDATES_PER_TURN


async def test_tools_need_a_turn():
    assert (await at.remember(fact="x")).startswith("ERROR")


def test_registered_in_agent_tools():
    from tgagent import tools

    names = {f.__name__ for f in tools.ALL}
    assert {"remember", "skill_write", "routine_add", "send_update"} <= names
