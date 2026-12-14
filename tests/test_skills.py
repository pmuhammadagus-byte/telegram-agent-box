import pytest

from tgagent import paths, skills


def _put(name, desc, body):
    d = paths.SKILLS_DIR / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n")


def test_read_index_delete():
    _put("deploy-vps", "Langkah deploy ke VPS", "1. ssh\n2. git pull")
    assert skills.index() == [("deploy-vps", "Langkah deploy ke VPS")]
    assert "git pull" in skills.read("deploy-vps")
    assert "- deploy-vps: Langkah deploy ke VPS" in skills.render()
    assert skills.delete("deploy-vps")
    assert skills.index() == []


@pytest.mark.parametrize("bad", ["../etc", "Deploy VPS", "a/b", "x" * 41])
def test_bad_names_rejected(bad):
    with pytest.raises((ValueError, FileNotFoundError)):
        skills.read(bad)


def test_bot_cannot_write_skills_itself():
    assert not hasattr(skills, "write")


def test_missing_skill():
    with pytest.raises(FileNotFoundError):
        skills.read("tidak-ada")
