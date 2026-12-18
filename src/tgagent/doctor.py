"""Why does the bot not answer? `tgagent doctor` checks each link in the chain,
and the TUI uses the same helpers to show the bot's status and start it.

Chain: bot process running -> token valid -> no webhook / no second poller on
the same token -> model answers. Each failed check prints its fix.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from tgagent import paths

logger = logging.getLogger(__name__)

UNIT_NAME = "tgagent-bot.service"
PID_FILE = paths.HOME / "bot.pid"
LOG_FILE = paths.HOME / "bot.log"


def _exe() -> str:
    found = shutil.which("tgagent")
    if found:
        return found
    sib = Path(sys.executable).with_name("tgagent")
    return str(sib) if sib.exists() else "tgagent"


def unit_path(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".config/systemd/user" / UNIT_NAME


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def background_pid() -> int | None:
    try:
        pid = int(PID_FILE.read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if _pid_alive(pid) else None


def write_pid() -> None:
    PID_FILE.write_text(str(os.getpid()))


def service_state(run=subprocess.run) -> str:
    """'active', 'inactive', 'failed', ... or '' when there is no unit / no systemd."""
    if not unit_path().exists() or not shutil.which("systemctl"):
        return ""
    try:
        r = run(
            ["systemctl", "--user", "is-active", UNIT_NAME],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout or "").strip() or "unknown"


def bot_status(run=subprocess.run) -> tuple[bool, str]:
    """(running, human detail) for the bot process."""
    state = service_state(run)
    if state == "active":
        return True, "jalan (service systemd)"
    pid = background_pid()
    if pid:
        return True, f"jalan (background, pid {pid})"
    if state:
        return False, f"service {state}: cek `journalctl --user -u tgagent-bot -n 30`"
    return False, "tidak jalan: tekan r di TUI atau `tgagent service`"


def start_background(popen=subprocess.Popen) -> str:
    """Start `tgagent --bot` detached, logging to ~/.tgagent/bot.log."""
    if service_state() and unit_path().exists():
        r = subprocess.run(
            ["systemctl", "--user", "restart", UNIT_NAME],
            capture_output=True,
            text=True,
            check=False,  # returncode diperiksa sendiri di bawah
        )
        if r.returncode == 0:
            return "bot di-restart lewat service systemd"
    pid = background_pid()
    if pid:
        return f"bot sudah jalan (pid {pid})"
    # Popen menyalin fd ke proses anak; induk harus menutupnya, kalau tidak
    # handle-nya bocor selama TUI hidup (dulu dibiarkan terbuka).
    with open(LOG_FILE, "ab") as log:
        popen(
            [_exe(), "--bot"],
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    return f"bot jalan di background, log: {LOG_FILE}"


def restart_bot(
    run=subprocess.run,
    popen=subprocess.Popen,
    kill=os.kill,
    home: Path | None = None,
    wait_s: float = 30,
) -> str:
    """Make a running bot run the code just installed (install.sh calls this on
    update). The systemd unit is rewritten first so old installs get the
    current restart policy; a background bot is stopped and started again."""
    import signal
    import time

    unit = unit_path(home)
    if unit.exists():
        from tgagent.setup_wizard import unit_text

        unit.write_text(unit_text(_exe()))
        try:
            ok = all(
                run(cmd, capture_output=True, text=True).returncode == 0
                for cmd in (
                    ["systemctl", "--user", "daemon-reload"],
                    ["systemctl", "--user", "restart", UNIT_NAME],
                )
            )
        except FileNotFoundError:
            ok = False
        if ok:
            return "service di-restart: versi baru sudah jalan"
    pid = background_pid()
    if pid:
        kill(pid, signal.SIGTERM)
        end = time.monotonic() + wait_s
        while _pid_alive(pid) and time.monotonic() < end:
            time.sleep(0.2)
        PID_FILE.unlink(missing_ok=True)
        return "bot di-restart: " + start_background(popen)
    return "bot tidak sedang jalan; mulai dengan: tgagent service (atau tgagent --bot)"


def stop_background() -> str:
    pid = background_pid()
    if not pid:
        return "tidak ada bot background"
    import signal

    os.kill(pid, signal.SIGTERM)
    return f"bot background (pid {pid}) dihentikan"


def recent_log(lines: int = 15, run=subprocess.run) -> str:
    if service_state(run):
        try:
            r = run(
                ["journalctl", "--user", "-u", "tgagent-bot", "-n", str(lines), "--no-pager"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if r.stdout.strip():
                return r.stdout.strip()
        except Exception as e:  # noqa: BLE001 - journalctl bisa absen: pakai bot.log
            logger.debug("journalctl gagal: %s: %s", type(e).__name__, e)
    if LOG_FILE.exists():
        return "\n".join(LOG_FILE.read_text(errors="replace").splitlines()[-lines:])
    return "(belum ada log)"


# ---- checks -----------------------------------------------------------------
Check = tuple[bool, str, str]  # ok, label, detail/fix


async def telegram_checks(token: str, bot_running: bool, client=None) -> list[Check]:
    """getMe, webhook, second poller. `client` is an aiogram Bot (injectable for tests)."""
    from aiogram import Bot
    from aiogram.exceptions import TelegramConflictError, TelegramUnauthorizedError

    out: list[Check] = []
    bot = client or Bot(token)
    try:
        try:
            me = await bot.get_me()
        except TelegramUnauthorizedError:
            return [(False, "Token bot", "ditolak Telegram: salin ulang token dari @BotFather")]
        except Exception as e:  # noqa: BLE001 - Telegram tidak terjangkau: laporkan sebagai temuan
            return [(False, "Token bot", f"tidak bisa menghubungi Telegram: {e}")]
        out.append((True, "Token bot", f"@{me.username}"))
        hook = await bot.get_webhook_info()
        want = os.getenv("WEBHOOK_URL", "").strip()
        if want:
            from tgagent.webhook import full_url

            if not hook.url:
                out.append(
                    (
                        False,
                        "Webhook",
                        "belum terdaftar di Telegram: systemctl --user restart tgagent-bot",
                    )
                )
            elif hook.url != full_url(want):
                out.append(
                    (
                        False,
                        "Webhook",
                        (
                            f"Telegram mengirim ke {hook.url}, bukan {full_url(want)}: "
                            "restart bot, atau matikan aplikasi lain yang memakai token ini"
                        ),
                    )
                )
            elif hook.last_error_message:
                out.append(
                    (
                        False,
                        "Webhook",
                        (
                            f"error terakhir: {hook.last_error_message} "
                            f"({hook.pending_update_count} pesan antre)"
                        ),
                    )
                )
            else:
                out.append((True, "Webhook", f"{hook.url} ({hook.pending_update_count} antre)"))
        elif hook.url:
            out.append(
                (
                    False,
                    "Webhook",
                    (
                        f"terpasang ke {hook.url}: bot menghapusnya saat start, "
                        "atau matikan aplikasi lain yang memakai token ini"
                    ),
                )
            )
        else:
            out.append((True, "Webhook", "tidak ada (polling bisa jalan)"))
        if not bot_running and not want:
            try:
                await bot.get_updates(offset=-1, limit=1, timeout=0)
                out.append((True, "Bot lain", "tidak ada proses lain yang memakai token ini"))
            except TelegramConflictError:
                out.append(
                    (
                        False,
                        "Bot lain",
                        (
                            "token ini dipakai proses lain (OpenClaw/bot lama?). "
                            "Matikan itu, atau buat token baru di @BotFather"
                        ),
                    )
                )
            except Exception as e:  # noqa: BLE001 - galat lain: bukan bukti ada bot lain
                logger.debug("get_updates probe gagal: %s: %s", type(e).__name__, e)
    finally:
        if client is None:
            await bot.session.close()
    return out


async def model_check(timeout: float = 60) -> Check:
    """One tiny request through the same agent the bot uses."""
    from tgagent import agent

    try:
        res = await asyncio.wait_for(agent.build().run("Balas satu kata: ok"), timeout)
        return True, "Model", f"menjawab: {str(res.output).strip()[:40]}"
    except asyncio.TimeoutError:
        return False, "Model", f"tidak menjawab dalam {int(timeout)} detik: cek base URL / model"
    except Exception as e:  # noqa: BLE001 - penyebab bisa API key/model/base URL: tampilkan apa adanya
        # Teks galat penyedia bisa memuat potongan key; lewat penyaring rahasia
        # yang sama dengan pesan error chat, bukan dicetak mentah.
        return (
            False,
            "Model",
            (
                f"{type(e).__name__}: {agent._safe_text(e, limit=160)} "
                "(cek API key, MODEL, base URL)"
            ),
        )


def config_check(values: dict[str, str]) -> list[Check]:
    from tgagent.config import Settings

    os.environ.update({k: v for k, v in values.items() if v})
    try:
        Settings().check()
    except ValueError as e:
        return [(False, "Konfigurasi", f"{e}: jalankan `tgagent setup`")]
    ids = values.get("ALLOWED_USER_IDS", "")
    return [
        (True, "Konfigurasi", "lengkap"),
        (True, "Akses", f"hanya ID {ids}" if ids else "pakai /auth <kode>"),
    ]


async def run_checks(values: dict[str, str], with_model: bool = True) -> list[Check]:
    checks = config_check(values)
    if not checks[0][0]:
        return checks
    checks.append(env_perm_check())
    checks.append(unit_check())
    checks.append(ripgrep_check())
    checks.append(bwrap_check())
    running, detail = bot_status()
    checks.append((running, "Proses bot", detail))
    checks += await telegram_checks(values["TELEGRAM_BOT_TOKEN"], running)
    if with_model:
        checks.append(await model_check())
    checks += await mcp_checks()
    return checks


def unit_check(home: Path | None = None) -> Check:
    """Unit yang sudah terpasang tidak ikut berubah saat kode di-update:
    systemd tetap memakai ExecStart lama (tanpa quote, tanpa hardening) sampai
    `tgagent service` menulis ulang filenya."""
    path = unit_path(home)
    if not path.exists():
        return True, "Unit systemd", "tidak ada (bot jalan tanpa service)"
    try:
        text = path.read_text(errors="replace")
    except OSError as e:
        return False, "Unit systemd", f"tidak bisa dibaca: {e}"
    missing = [
        d.rstrip("=")
        for d in (
            "NoNewPrivileges=true",
            "PrivateTmp=true",
            "StartLimitBurst=",
            "StartLimitIntervalSec=",
            'ExecStart="',
        )
        if d not in text
    ]
    if missing:
        return (
            False,
            "Unit systemd",
            (
                "versi lama, tanpa "
                + ", ".join(missing)
                + ": jalankan `tgagent service` untuk memperbarui"
            ),
        )
    return True, "Unit systemd", "ExecStart ter-quote + hardening aktif"


def ripgrep_check(which=None) -> Check:
    """Tool grep dan symbols memanggil `rg`. Tanpa ripgrep keduanya gagal, dan
    tidak ada yang memberi tahu kenapa: tampilkan di sini, lengkap dengan
    perintah pemasangannya."""
    found = (which or shutil.which)("rg")
    if found:
        return True, "ripgrep", found
    return (
        False,
        "ripgrep",
        (
            "tidak ada: tool grep & symbols tidak jalan. Pasang: sudo apt install ripgrep "
            "(Fedora: sudo dnf install ripgrep, macOS: brew install ripgrep)"
        ),
    )


def bwrap_check() -> Check:
    """Tool bash, git, dan run_pytest menjalankan perintahnya lewat bubblewrap.

    `have_bwrap()` cuma tahu binernya ada; di microVM/kontainer bwrap bisa gagal
    saat me-mount procfs. Bedakan dua keadaan itu di sini, supaya "tool shell
    mati" tidak jadi teka-teki.
    """
    from tgagent import policy

    if not policy.have_bwrap():
        return (
            False,
            "bubblewrap",
            ("tidak ada: tool bash, git, dan run_pytest mati. Pasang: sudo apt install bubblewrap"),
        )
    if policy.bwrap_proc_ok():
        return True, "bubblewrap", "siap (sandbox punya /proc sendiri)"
    return (
        True,
        "bubblewrap",
        "siap tanpa /proc: mesin ini menolak mount procfs, perintah tetap jalan",
    )


def env_perm_check() -> Check:
    try:
        mode = paths.ENV.stat().st_mode & 0o777
    except OSError:
        return True, "File .env", "tidak ada"
    if mode & 0o077:
        return False, "File .env", f"izin {mode:o}, bisa dibaca user lain: chmod 600 {paths.ENV}"
    return True, "File .env", "izin 600"


async def mcp_checks() -> list[Check]:
    """Each MCP connector: connects and lists tools, or says why not (expired
    token -> update the secret in ~/.tgagent/.env, never in chat)."""
    from tgagent import mcp

    try:
        return await mcp.check_all()
    except Exception as e:  # noqa: BLE001 - cek MCP gagal: laporkan, jangan jatuhkan doctor
        return [(False, "MCP", f"cek konektor gagal: {type(e).__name__}")]


def set_secret(name: str, ask=None, out=print) -> int:
    """`tgagent secret NAME`: type a token hidden, saved to ~/.tgagent/.env (600).
    Never through chat, never in shell history. The bot reads it on its next
    message (no restart needed for MCP tokens)."""
    import getpass
    import re

    from tgagent import mcp

    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", name or ""):
        out("Nama secret harus HURUF_BESAR, mis. MCP_GITHUB_TOKEN")
        return 2
    ask = ask or getpass.getpass
    try:
        value = ask(f"Nilai {name} (tidak tampil saat diketik): ").strip()
    except (EOFError, KeyboardInterrupt):
        out("\nDibatalkan, tidak ada yang diubah.")
        return 1
    if not value:
        out("Kosong, tidak ada yang diubah.")
        return 1
    try:
        mcp.set_env(name, value)
    except ValueError as e:
        out(f"Ditolak: {e}")
        return 1
    out(f"{name} disimpan di {paths.ENV} (chmod 600). Cek: tgagent doctor")
    return 0


def main_doctor() -> None:
    paths.ensure_home()
    from tgagent.tui import load_env

    print("== tgagent doctor ==")
    checks = asyncio.run(run_checks(load_env(), with_model="--no-model" not in sys.argv))
    for ok, label, detail in checks:
        print(f"{'OK ' if ok else 'XX '} {label:<12} {detail}")
    if all(ok for ok, *_ in checks):
        print("\nSemua beres. Kirim pesan ke bot-mu di Telegram.")
    else:
        print("\nLog terakhir bot:\n" + recent_log())
