"""Test isolation: never touch the real ~/.tgagent/store.db."""

import pytest


@pytest.fixture(autouse=True)
def _isolated_db(monkeypatch, tmp_path):
    from tgagent import store

    monkeypatch.setattr(store, "DB", str(tmp_path / "store.db"))
