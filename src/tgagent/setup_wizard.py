"""`tgagent setup` (ask the few required settings in plain prompts) and
`tgagent service` (install a systemd user service that keeps the bot alive).

The full-screen TUI stays for editing everything; this is the fast path for a
fresh install, also over SSH or a phone terminal where the TUI is awkward.
"""

from __future__ import annotations

import getpass
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from tgagent import paths

Ask = Callable[[str, str, bool], str]

MODELS = {
    "1": ("openai:gpt-4o", "OPENAI_API_KEY", ""),
    "2": ("anthropic:claude-sonnet-5-5", "ANTHROPIC_API_KEY", ""),
    "3": ("openai:", "OPENAI_API_KEY", "custom"),  # any OpenAI-compatible endpoint
}


def _ask(prompt: str, default: str = "", secret: bool = False) -> str:
    shown = f" [{default}]" if default and not secret else (" [tersimpan]" if default else "")
    raw = (getpass.getpass if secret else input)(f"{prompt}{shown}: ").strip()
    return raw or default


def wizard(existing: dict[str, str], ask: Ask = _ask, out=print) -> dict[str, str]:
    """Return the settings to save. Pressing Enter keeps an existing value."""
    v = dict(existing)
    out("== Setup telegram-agent-box ==")
    out("Token bot: kirim /newbot ke @BotFather di Telegram.")
    while True:
        v["TELEGRAM_BOT_TOKEN"] = ask("Token bot Telegram", v.get("TELEGRAM_BOT_TOKEN", ""), True)
        if ":" in v["TELEGRAM_BOT_TOKEN"]:
            break
        out("Format token salah (contoh 123456:ABC...). Coba lagi.")

    out("Model: 1) OpenAI gpt-4o  2) Anthropic Claude  3) endpoint OpenAI-compatible lain")
    choice = ask("Pilih 1/2/3", "3" if v.get("OPENAI_BASE_URL") else "1", False)
    model, key_name, kind = MODELS.get(choice, MODELS["1"])
    if kind == "custom":
        v["OPENAI_BASE_URL"] = ask("Base URL (mis. https://router.tokenobral.my.id/v1)",
                                   v.get("OPENAI_BASE_URL", ""), False)
        cur = v.get("MODEL", "").split(":", 1)[-1] if v.get("MODEL", "").startswith("openai:") else ""
        model = "openai:" + ask("Nama model di endpoint itu", cur or "gpt-4o", False)
    v["MODEL"] = model
    v[key_name] = ask(f"API key ({key_name})", v.get(key_name, ""), True)

    out("ID Telegram-mu (angka, dari @userinfobot). Hanya ID ini yang dilayani.")
    while True:
        ids = ask("ID Telegram (pisah koma)", v.get("ALLOWED_USER_IDS", ""), False)
        if ids and all(x.strip().isdigit() for x in ids.split(",")):
            v["ALLOWED_USER_IDS"] = ids.replace(" ", "")
            break
        out("Isi angka ID Telegram. Ini yang mencegah orang lain memakai bot-mu.")

    v.setdefault("AUTH_CODE", secrets.token_urlsafe(9))
    v["TIMEZONE"] = ask("Zona waktu", v.get("TIMEZONE", "Asia/Jakarta"), False)
    v["SANDBOX_ROOT"] = ask("Folder kerja agent", v.get("SANDBOX_ROOT", str(Path.home() / "tgagent-workspace")), False)
    Path(v["SANDBOX_ROOT"]).expanduser().mkdir(parents=True, exist_ok=True)
    return v


UNIT = """[Unit]
Description=Telegram agent bot (tgagent)
After=network-online.target

[Service]
Type=simple
ExecStart={exe} --bot
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
"""


def unit_text(exe: str) -> str:
    return UNIT.format(exe=exe)


def install_service(exe: str | None = None, run=subprocess.run, home: Path | None = None) -> str:
    """Write ~/.config/systemd/user/tgagent-bot.service and enable it."""
    exe = exe or shutil.which("tgagent") or str(Path(sys.executable).with_name("tgagent"))
    home = home or Path.home()
    unit = home / ".config/systemd/user/tgagent-bot.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(unit_text(exe))
    for cmd in (["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "--now", "tgagent-bot.service"]):
        r = run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            return (f"unit ditulis di {unit}, tapi '{' '.join(cmd)}' gagal: {r.stderr.strip()}\n"
                    "Tanpa systemd? Jalankan: nohup tgagent --bot > ~/.tgagent/bot.log 2>&1 &")
    return f"service aktif: {unit}\nCek: systemctl --user status tgagent-bot"


def main_setup() -> None:
    from tgagent.tui import load_env, save_env

    existing = load_env()
    values = wizard(existing)
    save_env(values, existing)
    print(f"\nTersimpan di {paths.ENV}")
    print(f"Kode /auth untuk teman (opsional): {values['AUTH_CODE']}")
    print("Jalankan: tgagent --bot   atau pasang service: tgagent service")


def main_service() -> None:
    print(install_service())
