import pytest

from tgagent import skills


def test_write_read_index_delete():
    skills.write("deploy-vps", "Langkah deploy ke VPS", "1. ssh\n2. git pull")
    assert skills.index() == [("deploy-vps", "Langkah deploy ke VPS")]
    assert "git pull" in skills.read("deploy-vps")
    assert "- deploy-vps: Langkah deploy ke VPS" in skills.render()
    assert skills.delete("deploy-vps")
    assert skills.index() == []


@pytest.mark.parametrize("bad", ["../etc", "Deploy VPS", "", "a/b", "x" * 41])
def test_bad_names_rejected(bad):
    with pytest.raises(ValueError):
        skills.write(bad, "d", "b")


def test_description_required():
    with pytest.raises(ValueError):
        skills.write("ok-name", "  ", "body")


def test_missing_skill():
    with pytest.raises(FileNotFoundError):
        skills.read("tidak-ada")
