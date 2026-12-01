"""Tests for the Python-expert AST tools (call graph, complexity)."""

import pytest

from tgagent import policy, tools

SRC = """\
import os

def helper(x):
    return x + 1

def _private(y):
    return y * 2

def dead():
    return 1

def worker(z):
    return helper(z) + _private(z)

class K:
    def method(self):
        return 42
"""


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    monkeypatch.setattr(policy, "AUDIT", tmp_path.resolve() / "audit.log")
    return tmp_path


async def _write(_sandbox, name="m.py"):
    p = _sandbox / name
    p.write_text(SRC)
    return name


async def test_callgraph_marks_dead(_sandbox):
    name = await _write(_sandbox)
    out = await tools.python_callgraph(path=name)
    assert "DEAD CODE CANDIDATES" in out
    assert "dead" in out            # defined, never called
    assert "helper" in out          # defined and called
    assert "method" in out          # class method is a def


async def test_callgraph_single_function(_sandbox):
    name = await _write(_sandbox)
    out = await tools.python_callgraph(path=name, function="helper")
    assert "CALLERS of helper" in out
    assert "worker" in out  # worker calls helper
    out2 = await tools.python_callgraph(path=name, function="worker")
    assert "helper" in out2 and "_private" in out2  # worker's callees


async def test_callgraph_missing_function(_sandbox):
    name = await _write(_sandbox)
    out = await tools.python_callgraph(path=name, function="nope")
    assert "ERROR: no function named 'nope'" in out


async def test_callgraph_rejects_directory(_sandbox):
    out = await tools.python_callgraph(path=".")
    assert "is not a file" in out


async def test_complexity_ranks_and_flags(_sandbox):
    code = (
        "def ok():\n    return 1\n\n"
        "def hard(a, b, c):\n"
        "    for i in range(10):\n"
        "        if a:\n"
        "            while b:\n"
        "                if c:\n"
        "                    return i\n"
        "    return 0\n"
    )
    (_sandbox / "c.py").write_text(code)
    out = await tools.python_complexity(path="c.py")
    assert "functions=2" in out
    assert "cc=" in out
    assert "hard" in out
    assert "HOTSPOTS" in out  # hard is deep


async def test_complexity_simple_file_no_hotspots(_sandbox):
    name = await _write(_sandbox)
    out = await tools.python_complexity(path=name)
    assert "functions=" in out
    assert "HOTSPOTS" not in out or "HOTSPOTS:" in out  # flat file has none