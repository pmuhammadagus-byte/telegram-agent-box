"""Tests for the second LLM dedicated to science/engineering research."""

from tgagent import agent as agen
from tgagent import tools


class _Out:
    def __init__(self, text):
        self.output = text


class _FakeScience:
    calls = 0
    last_topic = None

    def __init__(self, *a, **k):
        pass

    async def run(self, topic):
        _FakeScience.calls += 1
        _FakeScience.last_topic = topic
        return _Out("Jawaban sains terverifikasi dari LLM ke-2.")


async def test_science_research_calls_second_llm(monkeypatch):
    monkeypatch.setenv("SCIENCE_RESEARCH", "1")
    monkeypatch.setenv("FAST_MODE", "0")
    monkeypatch.setattr(agen, "build_science", lambda: _FakeScience())
    _FakeScience.calls = 0

    out = await tools.science_research(topic="apa itu Big-O?")

    assert "LLM ke-2" in out
    assert _FakeScience.calls == 1
    assert _FakeScience.last_topic == "apa itu Big-O?"


async def test_science_research_disabled(monkeypatch):
    monkeypatch.setenv("SCIENCE_RESEARCH", "0")
    monkeypatch.setenv("FAST_MODE", "0")
    monkeypatch.setattr(agen, "build_science", lambda: _FakeScience())
    _FakeScience.calls = 0

    out = await tools.science_research(topic="x")

    assert "dinonaktifkan" in out
    assert _FakeScience.calls == 0


async def test_fast_mode_skips_science(monkeypatch):
    monkeypatch.setenv("SCIENCE_RESEARCH", "1")
    monkeypatch.setenv("FAST_MODE", "1")
    monkeypatch.setattr(agen, "build_science", lambda: _FakeScience())
    _FakeScience.calls = 0

    out = await tools.science_research(topic="x")

    assert "mode cepat" in out
    assert _FakeScience.calls == 0


async def test_science_research_empty(monkeypatch):
    monkeypatch.setenv("SCIENCE_RESEARCH", "1")
    monkeypatch.setenv("FAST_MODE", "0")
    monkeypatch.setattr(agen, "build_science", lambda: _FakeScience())

    out = await tools.science_research(topic="   ")

    assert "ERROR" in out
