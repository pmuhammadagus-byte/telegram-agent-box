"""Tests for todo_read/write, git_commit, regex_replace, run_target."""

import asyncio
import shutil

import pytest

from tgagent import paths, policy, tools

run = asyncio.run


def test_todo_roundtrip(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(paths, "HOME", home)
    out = run(tools.todo_write(content="- [ ] a\n- [ ] b", key="plan"))
    assert "2 todo lines" in out
    got = run(tools.todo_read(key="plan"))
    assert "- [ ] a" in got and "- [ ] b" in got
    assert run(tools.todo_read(key="nope")) == "(empty todo list)"


def test_regex_replace(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    f = tmp_path / "a.py"
    f.write_text("foo = 1\nbar = 2\n")
    out = run(tools.regex_replace(pattern=r"\bfoo\b", repl="baz", path="a.py"))
    assert "edited 1 files" in out
    assert f.read_text() == "baz = 1\nbar = 2\n"
    assert run(tools.regex_replace(pattern="nomatch", repl="x", path="a.py")) == "no matches"


def test_regex_replace_bad_pattern(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    out = run(tools.regex_replace(pattern="(", repl="x", path="."))
    assert out.startswith("ERROR: bad regex")


def test_git_commit_requires_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    if not shutil.which("git"):
        pytest.skip("git not installed")
    out = run(tools.git_commit(message="msg"))
    assert "not a git repository" in out or "ERROR" in out
