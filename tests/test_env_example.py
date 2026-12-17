"""`.env.example` harus memuat semua setelan yang dibaca config.py.

Dulu tiga setelan pagar anti-loop (REQUEST_LIMIT, TOOL_REPEAT_LIMIT,
TOOL_CALL_LIMIT) dan tujuh setelan lain bisa diisi di ~/.tgagent/.env tetapi
tidak ada di berkas contoh, jadi tidak ada yang tahu bahwa tombolnya ada.
Tes ini yang menjaga supaya setelan baru berikutnya tidak terlupa.
"""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONFIG = ROOT / "src" / "tgagent" / "config.py"
EXAMPLE = ROOT / ".env.example"

# Nama yang dibaca lewat os.getenv("X", ...) / int_setting("X", ...) /
# bytes_setting("X", ...) di config.py.
_READ = re.compile(r'(?:os\.getenv|int_setting|bytes_setting)\(\s*"([A-Z][A-Z0-9_]+)"')
# Di .env.example boleh berupa baris aktif (`X=`) atau baris komentar (`# X=`).
_DOCUMENTED = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]+)=", re.MULTILINE)


def test_semua_setelan_config_ada_di_env_example():
    names = set(_READ.findall(CONFIG.read_text()))
    documented = set(_DOCUMENTED.findall(EXAMPLE.read_text()))
    assert len(names) >= 20, "pola pembaca config.py berubah: periksa tes ini"
    missing = sorted(names - documented)
    assert missing == [], f"setelan ini dibaca config.py tapi tidak ada di .env.example: {missing}"


def test_tiga_batas_giliran_dokumentasi_lengkap():
    """Tiga tombol pagar anti-loop tercantum dengan namanya masing-masing."""
    text = EXAMPLE.read_text()
    for name in ("REQUEST_LIMIT", "TOOL_REPEAT_LIMIT", "TOOL_CALL_LIMIT"):
        assert f"\n{name}=\n" in text, f"{name} tidak ada di .env.example"
