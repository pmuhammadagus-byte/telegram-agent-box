"""Test isolation: never touch real ~/.tgagent state (DB, audit, lessons, tools)."""

import pytest


@pytest.fixture(autouse=True)
def _isolated_state(monkeypatch, tmp_path):
    from tgagent import paths, policy, store

    monkeypatch.setattr(store, "DB", str(tmp_path / "store.db"))
    monkeypatch.setattr(policy, "AUDIT", tmp_path / "audit.log")
    monkeypatch.setattr(paths, "LESSONS", tmp_path / "lessons.md")
    monkeypatch.setattr(paths, "TOOLS_DIR", tmp_path / "tools")
    (tmp_path / "tools").mkdir()
    monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
    (tmp_path / "skills").mkdir()
