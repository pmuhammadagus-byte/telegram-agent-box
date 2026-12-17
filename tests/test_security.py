"""Security regression tests: sandbox escape, SSRF, owner claim."""

import pytest

from tgagent import policy, tools


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    monkeypatch.setattr(policy, "AUDIT", tmp_path.resolve() / "audit.log")
    yield tmp_path


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_bash_cannot_see_home(_sandbox):
    """The whole point of the mount namespace: /data/home is not visible."""
    out = await tools.bash(command="ls /data/home 2>&1; cat ~/.ssh/id_rsa 2>&1")
    assert "No such file" in out or "denied" in out.lower()
    assert "PRIVATE KEY" not in out


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_bash_cannot_write_outside_root(_sandbox):
    out = await tools.bash(command="touch /opt/pwned.txt 2>&1; echo rc=$?")
    assert not (_sandbox.parent / "pwned.txt").exists()


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_bash_can_write_inside_root(_sandbox):
    out = await tools.bash(command="echo hi > inside.txt && cat inside.txt")
    assert "hi" in out and (_sandbox / "inside.txt").exists()


def test_bwrap_argv_binds_root_rw(monkeypatch, tmp_path):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    argv = policy.bwrap_argv()
    i = argv.index("--bind")
    assert argv[i + 1] == str(tmp_path.resolve())


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
    ],
)
def test_metadata_blocked(url):
    with pytest.raises(policy.PolicyError):
        policy.check_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.1.10:8080/health",
        "http://10.0.0.5/",
        "http://127.0.0.1:9222/",
        "http://localhost:3000/",
    ],
)
def test_private_and_loopback_blocked(url):
    """SSRF guard: private/loopback targets are refused by default."""
    with pytest.raises(policy.PolicyError):
        policy.check_url(url)


def test_private_allowed_with_optout(monkeypatch):
    monkeypatch.setenv("TGAGENT_ALLOW_PRIVATE_NET", "1")
    policy.check_url("http://localhost:3000/")
    policy.check_url("http://192.168.1.10:8080/health")


def test_public_allowed_and_dns_checked(monkeypatch):
    policy.check_url("https://example.com")
    # a hostname that resolves to loopback is blocked like a literal IP
    monkeypatch.setattr(
        policy.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 0))]
    )
    with pytest.raises(policy.PolicyError):
        policy.check_url("http://rebind.example/")


async def test_web_fetch_blocks_metadata(_sandbox):
    out = await tools.web_fetch(url="http://169.254.169.254/latest/meta-data/")
    assert out.startswith("ERROR") and "metadata" in out


def test_owner_claim(monkeypatch, tmp_path):
    import sqlite3

    from tgagent import store

    db = tmp_path / "s.db"
    monkeypatch.setattr(store, "DB", db)

    def conn():
        c = sqlite3.connect(db)
        c.execute(
            "CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, chat_id INT,"
            " role TEXT, content TEXT, ts TEXT)"
        )
        return c

    monkeypatch.setattr(store, "_conn", conn)

    first, second = 111, 222
    assert store.get_owner() is None
    store.set_owner(first, "me")
    assert store.get_owner() == first
    store.set_owner(second, "intruder")
    assert store.get_owner() == first  # second claim ignored


@pytest.mark.skipif(not policy.have_bwrap(), reason="bwrap not installed")
async def test_bash_env_has_no_secrets(_sandbox, monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "sk-super-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    out = await tools.bash(command="env; echo done", cwd=str(_sandbox))
    assert "sk-super-secret" not in out
    assert "sk-ant-secret" not in out
