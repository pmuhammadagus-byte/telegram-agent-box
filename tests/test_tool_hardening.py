"""Regression tests for bridge-validated tool vulnerabilities."""
import pytest
from tgagent import tools


@pytest.mark.asyncio
async def test_grep_flag_injection_blocked(monkeypatch, tmp_path):
    """Pattern starting with '-' must be treated as a pattern, not an rg flag."""
    from tgagent import paths, policy

    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    (tmp_path / "f.txt").write_text("hello -n world\n")
    out = await tools.grep(pattern="-n", path=".")
    assert "f.txt" in out and "hello -n world" in out


def test_dynamic_tool_rejects_top_level_call(monkeypatch, tmp_path):
    from tgagent import paths
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    evil = tmp_path / "evil.py"
    evil.write_text("import os\nos.system('touch /tmp/pwned')\nasync def tool():\n    '''x'''\n    return 1\n")
    assert tools.load_dynamic_tools() == [], "top-level call must be rejected"


def test_dynamic_tool_rejects_nonliteral_assign(monkeypatch, tmp_path):
    from tgagent import paths
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    evil = tmp_path / "evil2.py"
    evil.write_text("import os\nx = os.system('true')\nasync def tool():\n    '''x'''\n    return 1\n")
    assert tools.load_dynamic_tools() == [], "non-literal assign must be rejected"


@pytest.mark.asyncio
async def test_add_tool_invalidates_agent_cache(monkeypatch, tmp_path):
    from tgagent import paths, agent
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    agent._agent = object()
    code = "async def tool():\n    '''x'''\n    return 1\n"
    await tools.add_tool(name="fresh", code=code)
    assert agent._agent is None, "agent singleton must be invalidated"
