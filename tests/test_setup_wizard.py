from types import SimpleNamespace

from tgagent import setup_wizard as sw


def _scripted(answers):
    it = iter(answers)
    asked = []

    def ask(prompt, default="", secret=False):
        asked.append((prompt, secret))
        a = next(it)
        return a or default

    return ask, asked


def test_wizard_custom_endpoint(tmp_path):
    ask, asked = _scripted([
        "bad-token", "123:ABC",          # retried until it looks like a token
        "3", "https://router.example/v1", "t/hy4-flash", "sk-test",
        "abc", "111, 222",              # retried until numeric IDs
        "", str(tmp_path / "ws"),
    ])
    v = sw.wizard({}, ask=ask, out=lambda *a: None)
    assert v["TELEGRAM_BOT_TOKEN"] == "123:ABC"
    assert v["MODEL"] == "openai:t/hy4-flash"
    assert v["OPENAI_BASE_URL"] == "https://router.example/v1"
    assert v["OPENAI_API_KEY"] == "sk-test"
    assert v["ALLOWED_USER_IDS"] == "111,222"
    assert v["TIMEZONE"] == "Asia/Jakarta"
    assert v["AUTH_CODE"]
    assert (tmp_path / "ws").is_dir()
    # secrets are asked without echo
    assert all(secret for p, secret in asked if "Token" in p or "API key" in p)


def test_wizard_keeps_existing_on_enter(tmp_path):
    existing = {"TELEGRAM_BOT_TOKEN": "1:X", "MODEL": "openai:gpt-4o", "OPENAI_API_KEY": "k",
                "ALLOWED_USER_IDS": "5", "AUTH_CODE": "keep", "SANDBOX_ROOT": str(tmp_path)}
    ask, _ = _scripted([""] * 7)
    v = sw.wizard(existing, ask=ask, out=lambda *a: None)
    assert v["TELEGRAM_BOT_TOKEN"] == "1:X" and v["OPENAI_API_KEY"] == "k"
    assert v["AUTH_CODE"] == "keep" and v["ALLOWED_USER_IDS"] == "5"


def test_install_service_writes_unit_and_enables(tmp_path):
    calls = []
    run = lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0, stderr="")
    msg = sw.install_service(exe="/opt/tg/bin/tgagent", run=run, home=tmp_path)
    unit = tmp_path / ".config/systemd/user/tgagent-bot.service"
    assert "ExecStart=/opt/tg/bin/tgagent --bot" in unit.read_text()
    # restart (not enable --now): an update must replace the running old version
    assert ["systemctl", "--user", "enable", "tgagent-bot.service"] in calls
    assert calls[-2] == ["systemctl", "--user", "restart", "tgagent-bot.service"]
    assert "service aktif" in msg


def test_install_service_reports_missing_systemd(tmp_path):
    run = lambda cmd, **kw: SimpleNamespace(returncode=1, stderr="Failed to connect to bus")
    msg = sw.install_service(exe="/x/tgagent", run=run, home=tmp_path, start=lambda exe: "mulai")
    assert "tidak bisa dipakai" in msg and "nohup tgagent --bot" in msg


def test_save_env_keeps_mcp_tokens(tmp_path, monkeypatch):
    from tgagent import tui

    monkeypatch.setattr(tui, "ENV", tmp_path / ".env")
    tui.ENV.write_text("GITHUB_MCP_TOKEN=ghp_x\nMODEL=openai:gpt-4o\n")
    existing = tui.load_env()
    tui.save_env({"TIMEZONE": "Asia/Makassar"}, existing)
    out = tui.load_env()
    assert out["GITHUB_MCP_TOKEN"] == "ghp_x" and out["TIMEZONE"] == "Asia/Makassar"
