"""Graf impor: tiap modul harus bisa diimpor sebagai impor pertama (R-9).

Dulu `tgagent.tools` mengimpor `assistant_tools`/`viktor_tools` di bagian bawah
berkas, sementara kedua modul itu mengambil decorator `_logged` dari
`tgagent.tools`. Akibatnya `python -c "import tgagent.assistant_tools"` gagal
dengan "partially initialized module" dan pytest pada berkas tes itu sendirian
gagal saat collection - bug yang tidak terlihat di suite penuh karena urutan
alfabetis berkas tes menyelamatkannya.
"""

import subprocess
import sys

import pytest

MODULES = [
    "tgagent.tools",
    "tgagent.assistant_tools",
    "tgagent.viktor_tools",
    "tgagent.toolcore",
    "tgagent.agent",
    "tgagent.bot",
]


@pytest.mark.parametrize("module", MODULES)
def test_module_imports_first_in_fresh_interpreter(module):
    """Impor modul itu sendiri, tanpa modul tgagent lain dimuat lebih dulu."""
    out = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert out.returncode == 0, f"{module}:\n{out.stderr}"


def test_toolcore_is_a_leaf_module():
    """Modul daun: tidak mengimpor tools/assistant_tools/viktor_tools."""
    src = (
        __import__("pathlib").Path(__file__).resolve().parents[1]
        / "src"
        / "tgagent"
        / "toolcore.py"
    ).read_text()
    for forbidden in ("tgagent.tools", "assistant_tools", "viktor_tools"):
        assert f"import {forbidden}" not in src and f"from tgagent.{forbidden}" not in src


def test_every_registered_tool_still_goes_through_the_audit_decorator():
    """Perbaikan impor tidak boleh melepas decorator audit dari tool mana pun."""
    from tgagent import tools

    names = [fn.__name__ for fn in tools.ALL]
    assert {"remember", "send_file", "mcp_test", "mcp_remove", "add_tool"} <= set(names)
    assert len(names) == len(set(names)), "ada tool terdaftar dua kali"
    unwrapped = [fn.__name__ for fn in tools.ALL if not hasattr(fn, "__wrapped__")]
    assert not unwrapped, f"tool tanpa decorator audit: {unwrapped}"
    # mcp_remove tetap terdaftar sebagai tool: pembatasnya di jalur chat,
    # bukan dengan menyembunyikan toolnya.
    assert "mcp_list" in names
