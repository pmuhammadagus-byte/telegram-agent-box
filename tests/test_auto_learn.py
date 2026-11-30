"""Tests for automatic, unprompted learning after each run."""

from tgagent import agent as agen
from tgagent import paths


class _Out:
    def __init__(self, text):
        self.output = text


class _FakeAgent:
    calls = 0

    def __init__(self, model, system_prompt=None):
        pass

    async def run(self, prompt):
        _FakeAgent.calls += 1
        return _Out(_FakeAgent.text)


async def test_auto_learn_saves_lesson(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "LESSONS", tmp_path / "lessons.md")
    monkeypatch.setenv("AUTO_LEARN", "1")
    monkeypatch.setattr(__import__("pydantic_ai"), "Agent", _FakeAgent)
    _FakeAgent.text = "user lebih suka jawaban angka tanpa tutorial"
    _FakeAgent.calls = 0

    await agen._auto_learn("hitung repo", "25 repo")

    out = paths.LESSONS.read_text()
    assert "user lebih suka jawaban angka" in out
    assert _FakeAgent.calls == 1


async def test_auto_learn_skips_no_lesson(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "LESSONS", tmp_path / "lessons.md")
    monkeypatch.setenv("AUTO_LEARN", "1")
    monkeypatch.setattr(__import__("pydantic_ai"), "Agent", _FakeAgent)
    _FakeAgent.text = "TIDAK_ADA"
    _FakeAgent.calls = 0

    await agen._auto_learn("hai", "halo")

    assert not paths.LESSONS.exists()


async def test_auto_learn_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "LESSONS", tmp_path / "lessons.md")
    monkeypatch.setenv("AUTO_LEARN", "0")
    monkeypatch.setattr(__import__("pydantic_ai"), "Agent", _FakeAgent)
    _FakeAgent.calls = 0

    await agen._auto_learn("x", "y")

    assert _FakeAgent.calls == 0
    assert not paths.LESSONS.exists()
