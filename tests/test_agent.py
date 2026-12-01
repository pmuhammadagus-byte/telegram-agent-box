import tgagent.agent as agent_mod
from tgagent.agent import _split, _to_msgs, run_agent


async def test_run_agent_uses_agent(monkeypatch):
    class FakeResult:
        output = "hi there"

    class FakeAgent:
        async def run(self, prompt, **kw):
            # Context is the system prompt; the user prompt is the last message.
            assert "hello" not in prompt
            assert "message_history" in kw
            msgs = kw["message_history"]
            assert msgs[-1].parts[0].content == "hello"
            return FakeResult()

    monkeypatch.setattr(agent_mod, "_agent", FakeAgent())
    assert await run_agent("hello") == "hi there"


def test_split_long_text():
    chunks = _split("a" * 5000, 4000)
    assert "".join(chunks) == "a" * 5000
    assert all(len(c) <= 4000 for c in chunks)


async def test_run_agent_falls_back_on_error(monkeypatch):
    class Boom:
        async def run(self, *a, **kw):
            raise RuntimeError("llm down")

    monkeypatch.setattr(agent_mod, "_agent", Boom())
    out = await run_agent("hi")
    assert "error" in out.lower()


def test_history_converted():
    msgs = _to_msgs([("user", "a"), ("assistant", "b")])
    assert len(msgs) == 2
    assert [m.kind for m in msgs] == ["request", "response"]
