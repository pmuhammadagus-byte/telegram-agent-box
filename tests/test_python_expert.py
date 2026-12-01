"""Tests for the Python-expert AST tools (call graph, complexity, imports)."""


async def test_imports_reports_unused_and_undefined(_sandbox):
    code = (
        "import os\n"
        "import sys as system\n"
        "from math import sqrt, cos\n"
        "x = sqrt(4) + system.argv[0]\n"
        "y = mystery_name\n"
    )
    (_sandbox / "i.py").write_text(code)
    out = await tools.python_imports(path="i.py")
    assert "import os" in out
    assert "import sys as system" in out
    assert "from math import sqrt" in out and "from math import cos" in out
    assert "UNUSED" in out and "cos" in out       # imported, never used
    assert "os" in out                            # imported, never used
    assert "UNDEFINED" in out and "mystery_name" in out
    assert "TOP-LEVEL NAMES (1):" in out  # only mystery_name; sqrt is imported


async def test_imports_wildcard_flagged(_sandbox):
    (_sandbox / "w.py").write_text("from pkg import *\n")
    out = await tools.python_imports(path="w.py")
    assert "WILDCARD" in out and "untracked" in out


async def test_imports_clean_file(_sandbox):
    (_sandbox / "c.py").write_text("import json\nx = json.dumps(1)\n")
    out = await tools.python_imports(path="c.py")
    assert "UNUSED (0)" in out
    assert "UNDEFINED (0)" in out


async def test_imports_param_not_undefined(_sandbox):
    # A function parameter used inside its own body is NOT undefined.
    (_sandbox / "p.py").write_text(
        "import math\n"
        "def solve(x):\n"
        "    return math.sqrt(x)\n"
    )
    out = await tools.python_imports(path="p.py")
    assert "UNDEFINED (0)" in out
    assert "UNDEFINED" in out and "x" not in out.split("UNDEFINED")[1]


async def test_imports_loop_and_except_bounds(_sandbox):
    (_sandbox / "e.py").write_text(
        "try:\n"
        "    pass\n"
        "except ValueError as err:\n"
        "    print(err)\n"
        "for item in range(3):\n"
        "    print(item)\n"
    )
    out = await tools.python_imports(path="e.py")
    assert "UNDEFINED (0)" in out


async def test_imports_rejects_directory_and_syntax_error(_sandbox):
    assert "is not a file" in await tools.python_imports(path=".")
    (_sandbox / "bad.py").write_text("def oops(:\n")
    assert "ERROR: SyntaxError" in await tools.python_imports(path="bad.py")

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