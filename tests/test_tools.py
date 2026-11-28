import pytest

from tgagent import policy, tools


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    monkeypatch.setattr(policy, "AUDIT", tmp_path.resolve() / "audit.log")
    yield tmp_path


async def test_write_read_roundtrip(_sandbox):
    assert "wrote" in await tools.write_file(path="a.txt", content="hello\nworld")
    out = await tools.read_file(path="a.txt")
    assert "hello" in out and "world" in out


async def test_edit_requires_unique_match(_sandbox):
    await tools.write_file(path="a.txt", content="x x")
    out = await tools.edit_file(path="a.txt", old="x", new="y")
    assert "matched 2 times" in out


async def test_edit_ok(_sandbox):
    await tools.write_file(path="a.txt", content="alpha beta")
    assert "edited" in await tools.edit_file(path="a.txt", old="beta", new="gamma")
    assert (_sandbox / "a.txt").read_text() == "alpha gamma"


async def test_escapes_sandbox(_sandbox):
    out = await tools.read_file(path="/etc/passwd")
    assert out.startswith("ERROR")


async def test_bash_blocked(_sandbox):
    out = await tools.bash(command="rm -rf /")
    assert out.startswith("ERROR") and "denylist" in out


async def test_bash_runs(_sandbox):
    if not policy.have_bwrap():
        pytest.skip("bwrap not installed")
    out = await tools.bash(command="echo hi", cwd=str(_sandbox))
    assert "exit=0" in out and "hi" in out


async def test_list_and_glob(_sandbox):
    (_sandbox / "d").mkdir()
    (_sandbox / "d" / "f.py").write_text("def foo(): pass")
    assert "d/" in await tools.list_dir(path=".")
    assert "d/f.py" in await tools.glob(pattern="**/*.py")
    assert "foo" in await tools.symbols(path=".")


async def test_audit_written(_sandbox):
    await tools.write_file(path="a.txt", content="z")
    log = (_sandbox / "audit.log").read_text()
    assert '"tool": "write_file"' in log
