"""Pagar anti-loop dan batas giliran (temuan 17 Des 2026).

Kasus nyata: satu pertanyaan pemilik membuat bot memanggil konektor GitHub
sekitar dua belas kali dengan argumen sama sampai jatah `request_limit of 50`
habis, dan pemilik menerima "terjadi error dari luar: UsageLimitExceeded".

Yang dijaga di sini:
- tool + argumen yang sama tidak dijalankan lagi setelah TOOL_REPEAT_LIMIT kali;
- total panggilan tool per giliran dibatasi TOOL_CALL_LIMIT (0 = tanpa batas);
- pagar itu berlaku untuk tool bawaan DAN tool konektor MCP;
- penolakan masuk audit log dan tidak melemahkan pemeriksaan keamanan apa pun;
- REQUEST_LIMIT bisa diatur dari .env, dan kelewat-batas menghasilkan pesan
  yang menjelaskan penyebabnya, bukan galat teknis;
- turn tidak diulang dari awal setelah kena batas.
"""

import asyncio

import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart

from tgagent import agent, config, loopguard, policy, runtime

CHAT = 6206096363


@pytest.fixture
def turn():
    t = runtime.Turn(CHAT, CHAT, None)
    token = runtime.current.set(t)
    yield t
    runtime.current.reset(token)


def test_same_call_is_refused_after_the_limit(turn):
    args = {"path": "/repos/pmuhammadagus-byte/telegram-agent-box"}
    assert [loopguard.guard("github_api", args) for _ in range(3)] == ["", "", ""]
    stop = loopguard.guard("github_api", args)
    assert "Jangan ulangi lagi" in stop
    assert "3 kali" in stop
    # penolakan tidak menambah hitungan: batasnya tidak boleh "membengkak" sendiri
    assert turn.tool_calls == {loopguard._fingerprint("github_api", args): 3}


def test_other_arguments_or_other_tools_still_run(turn):
    for i in range(5):
        assert loopguard.guard("github_api", {"path": f"/repos/x/y/issues/{i}"}) == ""
    assert loopguard.guard("web_fetch", {"url": "https://example.com"}) == ""
    assert sum(turn.tool_calls.values()) == 6


def test_same_tool_called_twelve_times_with_same_args_is_stopped_at_the_limit(turn):
    """Pola yang memicu temuan: 12 panggilan identik beruntun."""
    args = {"path": "/repos/x/y/pulls"}
    results = [loopguard.guard("github_api", args) for _ in range(12)]
    assert results.count("") == 3
    assert all("Jangan ulangi lagi" in r for r in results[3:])


def test_total_tool_calls_per_turn_are_capped(turn, monkeypatch):
    monkeypatch.setenv("TOOL_CALL_LIMIT", "4")
    for i in range(4):
        assert loopguard.guard("bash", {"command": f"echo {i}"}) == ""
    stop = loopguard.guard("bash", {"command": "echo 4"})
    assert "TOOL_CALL_LIMIT=4" in stop
    assert "Berhenti membuka langkah baru" in stop


def test_tool_call_cap_zero_means_no_total_cap(turn, monkeypatch):
    monkeypatch.setenv("TOOL_CALL_LIMIT", "0")
    assert [loopguard.guard("bash", {"command": f"echo {i}"}) for i in range(70)] == [""] * 70


def test_outside_a_turn_there_is_no_loop_guard(monkeypatch):
    """Di CLI/tes tidak ada model yang bisa terjebak mengulang."""
    token = runtime.current.set(None)
    try:
        assert [loopguard.guard("list_memories", {}) for _ in range(10)] == [""] * 10
    finally:
        runtime.current.reset(token)


def test_refusal_is_audited_and_told_to_the_owner(turn, tmp_path):
    args = {"path": "/repos/x/y"}
    for _ in range(4):
        loopguard.guard("github_api", args)
    rows = [__import__("json").loads(ln) for ln in policy.AUDIT.read_text().splitlines()]
    assert rows[-1]["tool"] == "github_api"
    assert rows[-1]["outcome"].startswith("ditolak:")
    # kalimat untuk pemilik: tanpa nama tool dan tanpa parameter mentah
    note = turn.steps[-1]
    assert note == loopguard.OWNER_NOTE
    assert "github_api" not in note and "/repos" not in note


def test_builtin_tool_wrapper_refuses_and_returns_an_error_to_the_model(turn):
    """Lewat decorator audit yang sama dengan semua tool bawaan."""
    from tgagent import tools as tools_mod

    fn = next(f for f in tools_mod.ALL if f.__name__ == "list_memories")
    outs = [asyncio.run(fn()) for _ in range(4)]
    assert "ERROR" not in outs[0]
    assert outs[3].startswith("ERROR: ") and "Jangan ulangi lagi" in outs[3]


def test_connector_tools_are_guarded_too(turn):
    """Tool konektor MCP tidak lewat decorator toolcore: pagarnya di toolset.

    Ini kasus GitHub (nama tool `github_*`), jadi tanpa pembungkus ini pagar di
    atas tidak akan pernah menyala pada persoalan yang sesungguhnya.
    """
    from pydantic_ai import Agent
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.toolsets import FunctionToolset

    executed = []

    def github_search(query: str) -> str:
        executed.append(query)
        return "hasil"

    guarded = loopguard.guard_toolset(FunctionToolset([github_search]))

    async def main():
        outs = []
        for _ in range(5):
            state = {"n": 0}

            def model(messages, info, state=state):
                state["n"] += 1
                if state["n"] == 1:
                    return ModelResponse(parts=[ToolCallPart("github_search", {"query": "q"})])
                return ModelResponse(parts=[TextPart("selesai")])

            res = await Agent(FunctionModel(model), toolsets=[guarded]).run("halo")
            outs += [
                p.content
                for m in res.new_messages()
                for p in m.parts
                if isinstance(p, ToolReturnPart)
            ]
        return outs

    outs = asyncio.run(main())
    assert executed == ["q", "q", "q"]  # hanya tiga yang benar-benar jalan
    assert outs[:3] == ["hasil"] * 3
    assert all(o.startswith("ERROR: ") and "Jangan ulangi lagi" in o for o in outs[3:])


# ---- REQUEST_LIMIT yang bisa diatur + pesan yang jelas ----------------------


def test_request_limit_comes_from_env(monkeypatch):
    assert config.Settings(validate=False).REQUEST_LIMIT == 50
    monkeypatch.setenv("REQUEST_LIMIT", "80")
    assert config.Settings(validate=False).REQUEST_LIMIT == 80
    assert agent._usage_limits().request_limit == 80


def test_junk_or_tiny_request_limit_falls_back(monkeypatch):
    """Salah ketik di .env tidak boleh membuat bot menolak semua pekerjaan."""
    monkeypatch.setenv("REQUEST_LIMIT", "banyak")
    assert config.int_setting("REQUEST_LIMIT", 50, minimum=5) == 50
    monkeypatch.setenv("REQUEST_LIMIT", "1")
    assert config.int_setting("REQUEST_LIMIT", 50, minimum=5) == 50
    monkeypatch.setenv("TOOL_REPEAT_LIMIT", "1")  # 1 = setiap panggilan ditolak
    assert config.int_setting("TOOL_REPEAT_LIMIT", 3, minimum=2) == 3


def test_repeat_limit_from_env_is_used(turn, monkeypatch):
    monkeypatch.setenv("TOOL_REPEAT_LIMIT", "2")
    args = {"path": "/repos/x/y"}
    assert [loopguard.guard("github_api", args) for _ in range(3)].count("") == 2


def test_usage_limit_has_its_own_clear_reply(monkeypatch):
    """Dulu: 'terjadi error dari luar: UsageLimitExceeded - ... cek API key'."""
    from pydantic_ai.exceptions import UsageLimitExceeded

    exc = UsageLimitExceeded("The next request would exceed the request_limit of 50")
    assert agent._error_kind(exc) == "usage"
    msg = agent._error_reply(exc)
    assert "REQUEST_LIMIT" in msg and "bukan tanda bot rusak" in msg
    assert "terjadi error dari luar" not in msg
    monkeypatch.setenv("REQUEST_LIMIT", "80")
    assert "80 permintaan" in agent._error_reply(exc)


async def test_turn_ends_with_a_clear_message_instead_of_a_crash(scripted, monkeypatch):
    """Model yang terus memanggil tool yang sama: berhenti di REQUEST_LIMIT,
    pemilik mendapat penjelasan, dan giliran tidak diulang dari awal."""
    from tests.test_scenarios import Script

    monkeypatch.setenv("REQUEST_LIMIT", "5")
    script = Script(("list_memories", {}), repeat_last=True)
    scripted(script)
    reply = await agent.run_agent("kerjakan terus sampai selesai", chat_id=CHAT)
    assert "REQUEST_LIMIT" in reply
    assert "UsageLimitExceeded" not in reply and "terjadi error dari luar" not in reply
    # satu permintaan per langkah + tidak ada percobaan ulang dari awal
    assert len(script.seen) <= 6
