"""What the model actually receives on each turn.

Regression: the system prompt was passed as `system_prompt`, which pydantic-ai
skips whenever message_history is given (always, in the bot), and the runtime
context was sent as the LAST user message, after the real question.
"""
import os

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

import tgagent.agent as agent_mod

os.environ.setdefault("OPENAI_API_KEY", "dummy")


def _capture(monkeypatch, reply="jawaban"):
    seen = []

    def model(messages, info):
        seen.append(messages)
        return ModelResponse(parts=[TextPart(reply)])

    monkeypatch.setattr(agent_mod, "_agent", Agent(
        FunctionModel(model), instructions=agent_mod.SYSTEM_PROMPT.format(science="")))
    return seen


@pytest.mark.parametrize("history", [[], [("user", "halo"), ("assistant", "Halo, ada apa?")]])
async def test_model_gets_instructions_and_question_last(monkeypatch, history):
    seen = _capture(monkeypatch)
    out = await agent_mod.run_agent("berapa issue di repo saya?", history)
    assert out == "jawaban"
    last = seen[0][-1]
    assert last.parts[-1].content == "berapa issue di repo saya?"
    assert "asisten engineer senior" in last.instructions
    assert "pmuhammadagus-byte" in last.instructions
    users = [p.content for m in seen[0] for p in m.parts if p.part_kind == "user-prompt"]
    assert users == [u for r, u in history if r == "user"] + ["berapa issue di repo saya?"]


async def test_short_real_answer_is_not_reasked(monkeypatch):
    seen = _capture(monkeypatch, reply="Oke")
    assert await agent_mod.run_agent("siap?") == "Oke"
    assert len(seen) == 1


async def test_truncated_fragment_is_retried(monkeypatch):
    seen = _capture(monkeypatch, reply="7<span/>")
    await agent_mod.run_agent("hitung")
    assert len(seen) == 2


async def test_enough_history_is_kept(monkeypatch):
    seen = _capture(monkeypatch)
    hist = []
    for i in range(10):
        hist += [("user", f"pertanyaan {i}"), ("assistant", f"jawaban panjang nomor {i}")]
    await agent_mod.run_agent("lanjut", hist)
    users = [p.content for m in seen[0] for p in m.parts if p.part_kind == "user-prompt"]
    assert len(users) == agent_mod.HISTORY_MSGS // 2 + 1


def test_prompt_has_no_internal_model_names():
    src = open(agent_mod.__file__).read()
    assert "hy4" not in src


def test_prompt_forbids_faking_github_skills():
    from tgagent import agent, assistant_tools
    assert "jangan pernah mengarang" in agent.SYSTEM_PROMPT
    assert "skill_install" in assistant_tools.skill_write.__doc__
