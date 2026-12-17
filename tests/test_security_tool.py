"""python_security tool: bandit-lite AST scan, never executes code."""

import asyncio
import os
import textwrap

import pytest

from tgagent import tools

VULN = textwrap.dedent("""
    import os
    import pickle
    x = pickle.loads(data)
    os.system("rm -rf /")
    secret_key = "hunter2"
    y = eval(code)
    z = input()
""")

CLEAN = textwrap.dedent("""
    def add(a: int, b: int) -> int:
        return a + b
""")


@pytest.fixture
def scan(tmp_path, monkeypatch):
    # tool resolves paths against SANDBOX_ROOT; point it at the temp dir
    monkeypatch.setenv("SANDBOX_ROOT", str(tmp_path))
    import tgagent.policy as policy

    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())

    async def _run(src: str, name: str = "sample.py") -> str:
        f = tmp_path / name
        f.write_text(src)
        return await tools.python_security(path=name)

    return _run


def test_flags_risky_patterns(scan):
    out = asyncio.run(scan(VULN))
    assert "eval()" in out
    assert "os.system()" in out
    assert "pickle.deserialize" in out
    assert "hard-coded secret" in out


def test_clean_code_no_findings(scan):
    out = asyncio.run(scan(CLEAN))
    assert "no risky patterns found" in out
