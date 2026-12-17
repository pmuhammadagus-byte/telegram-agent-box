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
        v["OPENAI_BASE_URL"] = ask(
            "Base URL (mis. https://api.tokenobral.my.id/v1)", v.get("OPENAI_BASE_URL", ""), False
        )
        cur = (
            v.get("MODEL", "").split(":", 1)[-1] if v.get("MODEL", "").startswith("openai:") else ""
        )
        model = "openai:" + ask("Nama model di endpoint itu", cur or "obral-gpt", False)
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
    v["SANDBOX_ROOT"] = ask(
        "Folder kerja agent", v.get("SANDBOX_ROOT", str(Path.home() / "tgagent-workspace")), False
    )
    Path(v["SANDBOX_ROOT"]).expanduser().mkdir(parents=True, exist_ok=True)
    return v


# Restart=always: any exit (crash, polling that died, a config error being
# fixed) brings the bot back. Wants=network-online.target: at boot the bot waits
# for the network instead of crash-looping before it is up. The restart burst is
# still bounded, so a broken config shows up as a failed service instead of a
# crash-loop every 5 seconds.
UNIT = """[Unit]
Description=Telegram agent bot (tgagent)
After=network-online.target
Wants=network-online.target
# Config rusak tidak boleh jadi crash-loop tiap 5 detik: setelah 5 kegagalan
# dalam 60 detik systemd berhenti me-restart dan menandai service failed.
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=simple
ExecStart={exe} --bot
Restart=always
RestartSec=5
TimeoutStopSec=30
# Bot tidak pernah butuh naik hak akses atau /tmp bersama proses lain.
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
"""


def _unit_exe(exe: str) -> str:
    """ExecStart ter-quote: path dengan spasi (TGAGENT_DIR="~/my apps/tgagent")
    dulu dipecah systemd jadi dua argumen dan service-nya gagal start."""
    return '"' + exe.replace("\\", "\\\\").replace('"', '\\"') + '"'


def unit_text(exe: str) -> str:
    return UNIT.format(exe=_unit_exe(exe))


def _start_background(exe: str) -> str:
    from tgagent import doctor

    return doctor.start_background()


def install_service(
    exe: str | None = None, run=subprocess.run, home: Path | None = None, start=_start_background
) -> str:
    """Write ~/.config/systemd/user/tgagent-bot.service and enable it."""
    exe = exe or shutil.which("tgagent") or str(Path(sys.executable).with_name("tgagent"))
    home = home or Path.home()
    unit = home / ".config/systemd/user/tgagent-bot.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(unit_text(exe))
    # restart, not just enable --now: a bot already running from before an
    # update would otherwise keep running the old code.
    for cmd in (
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "tgagent-bot.service"],
        ["systemctl", "--user", "restart", "tgagent-bot.service"],
    ):
        try:
            r = run(cmd, capture_output=True, text=True)
        except FileNotFoundError:
            r = None
        if r is None or r.returncode != 0:
            err = r.stderr.strip() if r is not None else "systemctl tidak ada"
            # No user systemd (root over SSH, containers, Termux): start it anyway.
            from tgagent import doctor

            started = start(exe)
            return (
                f"systemd user tidak bisa dipakai ({err}).\n{started}\n"
                "Bot ini berhenti kalau server reboot; jalankan lagi: tgagent --bot &\n"
                f"(atau manual: nohup tgagent --bot > {doctor.LOG_FILE} 2>&1 &)"
            )
    # Without linger, user services die when the SSH session closes and the
    # bot goes silent the moment you log out.
    user = getpass.getuser()
    try:
        lr = run(["loginctl", "enable-linger", user], capture_output=True, text=True)
        linger = lr.returncode == 0
    except FileNotFoundError:
        linger = False
    note = (
        ""
        if linger
        else (
            f"\nPeringatan: linger gagal, bot bisa mati saat logout. "
            f"Jalankan: sudo loginctl enable-linger {user}"
        )
    )
    return f"service aktif: {unit}\nCek: tgagent doctor{note}"


def main_setup() -> None:
    paths.ensure_home()
    from tgagent.tui import load_env, save_env

    existing = load_env()
    values = wizard(existing)
    save_env(values, existing)
    print(f"\nTersimpan di {paths.ENV}")
    print(f"Kode /auth untuk teman (opsional): {values['AUTH_CODE']}")
    print("Jalankan: tgagent --bot   atau pasang service: tgagent service")


def main_service() -> None:
    paths.ensure_home()
    print(install_service())
