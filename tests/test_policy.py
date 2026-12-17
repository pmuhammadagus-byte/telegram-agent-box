import pytest

from tgagent import policy


def test_resolve_inside(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    assert policy.resolve("a/b.txt") == tmp_path.resolve() / "a/b.txt"


@pytest.mark.parametrize("bad", ["/etc/passwd", "../outside", "a/../../x"])
def test_resolve_outside_rejected(tmp_path, monkeypatch, bad):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    with pytest.raises(policy.PolicyError):
        policy.resolve(bad)


@pytest.mark.parametrize(
    "cmd",
    [
        "rm -rf /",
        "rm -rf ~",
        "sudo rm -fr /",
        "mkfs.ext4 /dev/sda1",
        "dd if=/dev/zero of=/dev/sda",
        "shutdown -h now",
        "git push origin main --force",
        "git reset --hard HEAD~5",
        "git clean -fdx",
    ],
)
def test_denylist_blocks(cmd):
    with pytest.raises(policy.PolicyError):
        policy.check_command(cmd)


@pytest.mark.parametrize(
    "cmd",
    [
        "ls -la",
        "git status",
        "pytest -q",
        "rm -rf build/",
        "git push origin main",
        "cat README.md",
    ],
)
def test_denylist_allows(cmd):
    policy.check_command(cmd)
