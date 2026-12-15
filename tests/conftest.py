"""Test isolation: never touch real ~/.tgagent state (DB, audit, skills, tools)."""

import pytest


@pytest.fixture(autouse=True)
def _isolated_state(monkeypatch, tmp_path):
    from tgagent import paths, policy, store

    monkeypatch.setattr(store, "DB", str(tmp_path / "store.db"))
    monkeypatch.setattr(policy, "AUDIT", tmp_path / "audit.log")
    monkeypatch.setattr(paths, "HOME", tmp_path)  # gate self-review: hanya dalam HOME sementara
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path / "tools")
    (tmp_path / "tools").mkdir()
    monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
    (tmp_path / "skills").mkdir()

    from tgagent import mcp

    monkeypatch.setattr(mcp, "MCP_CONFIG", tmp_path / "mcp.json")
    monkeypatch.setattr(paths, "ENV", tmp_path / ".env")

    from tgagent import self_review

    monkeypatch.setattr(self_review, "DB", str(tmp_path / "selfreview.db"))
    monkeypatch.setattr(self_review, "_last_run", 0.0)


@pytest.fixture
def scripted(monkeypatch):
    """Build the REAL agent (prompt, tools, verification) around a scripted
    model: scripted(fn) where fn(messages, info) -> ModelResponse."""
    import os

    from pydantic_ai.models.function import FunctionModel

    from tgagent import agent

    os.environ.setdefault("OPENAI_API_KEY", "dummy")

    def use(fn):
        monkeypatch.setattr(agent, "_agent", None)
        return agent.build(model=FunctionModel(fn))

    return use
