"""Mutu kode sebagai bagian dari suite: bug yang tidak terlihat mata.

Temuan rendah dari audit 16 Des 2026 (kode mati, nama tak terdefinisi, file
handle bocor, konstanta ditulis dua kali, raise tanpa `from`) tidak punya gejala
yang kelihatan di layar pengguna. Karena itu di sini ada dua lapis:
  * ruff dijalankan atas src/ untuk aturan yang menangkap bug (bukan gaya), dan
  * tes perilaku untuk kasus yang paling mudah terulang.
"""

import os
import pathlib
import shutil
import subprocess
import sys

import pytest

from tgagent import paths, skills

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"

# F401 impor mati, F811 nama ditulis ulang, F821/F823 nama tak terdefinisi,
# F841 variabel mati, B007 variabel loop mati, B904 raise tanpa `from ...`,
# SIM115 file dibuka tanpa context manager (handle bocor).
BUG_RULES = "F401,F811,F821,F823,F841,B007,B904,SIM115"


def _ruff() -> list[str]:
    candidates = [[sys.executable, "-m", "ruff"], ["ruff"]]
    for cmd in candidates:
        exe = cmd if cmd[0] != "ruff" else shutil.which("ruff")
        if not exe:
            continue
        try:
            probe = subprocess.run([*cmd, "--version"], capture_output=True, text=True, check=False)
        except OSError:
            continue
        if probe.returncode == 0:
            return cmd
    pytest.skip("ruff tidak terpasang (pip install -e .[dev])")


def test_src_has_no_dead_code_or_broken_names():
    """CI gagal kalau kode mati / nama tak terdefinisi / handle bocor kembali."""
    p = subprocess.run(
        [*_ruff(), "check", "src/", "--select", BUG_RULES, "--output-format", "concise"],
        cwd=SRC.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 0, "temuan ruff:\n" + (p.stdout or "") + (p.stderr or "")


def test_skill_terminal_only_is_defined_once():
    """Konstanta ini dulu ditulis dua kali; definisi kedua menimpa yang pertama
    tanpa terasa, jadi teks yang disunting lebih dulu tidak pernah terpakai."""
    text = (SRC / "tgagent" / "skills.py").read_text()
    assert text.count("\nSKILL_TERMINAL_ONLY = (") == 1


def test_help_texts_agree_on_the_terminal_path():
    """/skills di chat dan pesan penolakan menunjuk perintah terminal yang sama."""
    bot_src = (SRC / "tgagent" / "bot.py").read_text()
    for cmd in ("tgagent skill install", "tgagent skill hapus"):
        assert cmd in bot_src
        assert cmd in skills.SKILL_TERMINAL_ONLY
    assert "/skills" in skills.SKILL_TERMINAL_ONLY


def test_start_background_closes_the_log_handle(tmp_path, monkeypatch):
    """Handle log dulu dibiarkan terbuka selama TUI hidup: satu fd bocor per
    panggilan. Setelah ditutup, jumlah fd tidak boleh bertambah."""
    from tgagent import doctor

    monkeypatch.setattr(doctor, "PID_FILE", tmp_path / "bot.pid")
    monkeypatch.setattr(doctor, "LOG_FILE", tmp_path / "bot.log")
    monkeypatch.setattr(doctor, "unit_path", lambda home=None: tmp_path / "none.service")
    monkeypatch.setattr(doctor, "background_pid", lambda: None)
    before = len(os.listdir("/proc/self/fd"))
    for _ in range(5):
        assert "background" in doctor.start_background(popen=lambda cmd, **kw: None)
    assert len(os.listdir("/proc/self/fd")) <= before


def test_run_bot_exit_is_not_wrapped_in_a_confusing_chain(monkeypatch):
    """Konfigurasi kurang: pesannya sudah jelas, jadi traceback tidak perlu
    menampilkan ValueError asalnya sebagai sebab ("during handling of ...")."""
    from tgagent import tui

    class Bad:
        def check(self):
            raise ValueError("TELEGRAM_BOT_TOKEN belum diisi")

    monkeypatch.setattr("tgagent.config.Settings", Bad)
    with pytest.raises(SystemExit) as ei:
        tui.run_bot({"TELEGRAM_BOT_TOKEN": ""})
    assert "konfigurasi belum lengkap" in str(ei.value)
    assert ei.value.__cause__ is None and ei.value.__suppress_context__


def test_second_poller_exits_without_a_traceback_chain(tmp_path, monkeypatch):
    """Dua poller = 409 Conflict. Instans kedua keluar dengan pesan saja."""
    from tgagent import bot

    monkeypatch.setattr(paths, "HOME", tmp_path)
    first = bot._acquire_instance_lock()
    try:
        with pytest.raises(SystemExit) as ei:
            bot._acquire_instance_lock()
        assert "instansi lain" in str(ei.value)
        assert ei.value.__cause__ is None and ei.value.__suppress_context__
    finally:
        first.close()
