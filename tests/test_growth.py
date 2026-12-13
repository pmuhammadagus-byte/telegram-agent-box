"""Tests for self-growth: learn/recall/add_tool and dynamic tool loading."""

from tgagent import paths, tools


async def test_learn_and_recall(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "LESSONS", tmp_path / "lessons.md")
    assert "no lessons" in await tools.recall_lessons()
    assert "learned" in await tools.learn(lesson="  selalu jalankan tes setelah edit  ")
    out = await tools.recall_lessons()
    assert "selalu jalankan tes" in out
    # dedup
    assert "already known" in await tools.learn(lesson="selalu jalankan tes setelah edit")
    assert out.count("selalu jalankan tes") == 1


async def test_learn_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "LESSONS", tmp_path / "lessons.md")
    assert "ERROR" in await tools.learn(lesson="   ")


async def test_add_tool_validates(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    assert "invalid" in await tools.add_tool(name="bad-name!", code="x")
    assert "SyntaxError" in await tools.add_tool(name="bad", code="def x(:")
    assert "must define" in await tools.add_tool(name="no_tool", code="x = 1")


async def test_add_and_load_dynamic_tool(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    code = '''async def tool(text: str) -> str:
    "Reverse the given text."
    return text[::-1]
'''
    # add_tool needs a live chat turn with owner approval.
    from unittest.mock import AsyncMock

    from tgagent import runtime

    turn = runtime.Turn(1, 2, None, send_choices=None,
                        confirm=AsyncMock(return_value=True))
    token = runtime.current.set(turn)
    assert "saved" in await tools.add_tool(name="reverse", code=code)
    runtime.current.reset(token)
    dynamic = tools.load_dynamic_tools()
    names = [fn.__name__ for fn in dynamic]
    assert "tool" in names
    assert await dynamic[0]("abc") == "cba"


async def test_bad_dynamic_tool_skipped(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path)
    (tmp_path / "broken.py").write_text("this is not valid python !!!")
    assert tools.load_dynamic_tools() == []
