import pathlib

from pydantic_ai.messages import ModelResponse, TextPart

import tgagent.agent as agent_mod
from tgagent.agent import _split, _to_msgs, run_agent


async def test_run_agent_returns_model_answer(scripted):
    seen = []

    def model(messages, info):
        seen.append(messages)
        return ModelResponse(parts=[TextPart("hi there")])

    scripted(model)
    assert await run_agent("hello") == "hi there"
    last = seen[0][-1]
    # the user's message is the prompt; the turn context rides as instructions
    assert last.parts[-1].content == "hello"
    assert "hello" not in last.instructions


def test_split_long_text():
    chunks = _split("a" * 5000, 4000)
    assert "".join(chunks) == "a" * 5000
    assert all(len(c) <= 4000 for c in chunks)


async def test_run_agent_falls_back_on_error(scripted):
    def boom(messages, info):
        raise RuntimeError("llm down")

    scripted(boom)
    out = await run_agent("hi")
    assert "error" in out.lower() and "tgagent doctor" in out


def test_history_converted():
    msgs = _to_msgs([("user", "a"), ("assistant", "b")])
    assert len(msgs) == 2
    assert [m.kind for m in msgs] == ["request", "response"]


def test_no_model_name_in_core():
    import re

    src = pathlib.Path(agent_mod.__file__).read_text()
    assert not re.search(r"gpt-|claude|sonnet|hy4", src, re.IGNORECASE)
