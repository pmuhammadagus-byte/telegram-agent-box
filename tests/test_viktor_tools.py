"""Coworker tools: files and buttons back to the chat, vision, documents, sub-agent."""

import zipfile

import pytest

from tgagent import policy, runtime
from tgagent import viktor_tools as vt
from tgagent.runtime import Turn


@pytest.fixture
def turn(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    files, choices, texts = [], [], []

    async def send(t):
        texts.append(t)

    async def send_file(path, caption):
        files.append((path, caption))

    async def send_choices(q, opts):
        choices.append((q, opts))

    t = Turn(chat_id=5, user_id=7, send=send, send_file=send_file, send_choices=send_choices)
    token = runtime.current.set(t)
    yield t, files, choices, tmp_path
    runtime.current.reset(token)


async def test_send_file(turn):
    _t, files, _, root = turn
    (root / "laporan.csv").write_text("a,b\n1,2\n")
    assert await vt.send_file(path="laporan.csv", caption="ini") == "sent laporan.csv"
    assert files == [(str(root / "laporan.csv"), "ini")]
    assert (await vt.send_file(path="nope.txt")).startswith("ERROR")
    assert (await vt.send_file(path="/etc/passwd")).startswith("ERROR")


async def test_ask_choice(turn):
    _, _, choices, _ = turn
    out = await vt.ask_choice(question="Pilih?", options=["A", " B ", ""])
    assert out.startswith("buttons sent")
    assert choices == [("Pilih?", ["A", "B"])]
    assert (await vt.ask_choice(question="x", options=["solo"])).startswith("ERROR")


async def test_view_image(turn):
    from pydantic_ai import BinaryContent

    _, _, _, root = turn
    (root / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    out = await vt.view_image(path="a.png")
    assert isinstance(out, BinaryContent) and out.media_type == "image/png"
    (root / "a.txt").write_text("x")
    assert (await vt.view_image(path="a.txt")).startswith("ERROR")


def _pdf_with_text(path, text):
    """Minimal valid one-page PDF with a text object."""
    content = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(out)


async def test_read_document_pdf_docx_xlsx_txt(turn):
    _, _, _, root = turn
    _pdf_with_text(root / "inv.pdf", "Total 125000")
    assert "Total 125000" in await vt.read_document(path="inv.pdf")

    with zipfile.ZipFile(root / "s.docx", "w") as z:
        z.writestr(
            "word/document.xml",
            "<w:document><w:body><w:p><w:r><w:t>Halo dunia</w:t></w:r></w:p></w:body></w:document>",
        )
    assert "Halo dunia" in await vt.read_document(path="s.docx")

    with zipfile.ZipFile(root / "d.xlsx", "w") as z:
        z.writestr("xl/sharedStrings.xml", "<sst><si><t>Nama</t></si><si><t>Budi</t></si></sst>")
        z.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>42</v></c></row>'
            '<row r="2"><c r="A2" t="s"><v>1</v></c></row></sheetData></worksheet>',
        )
    out = await vt.read_document(path="d.xlsx")
    assert "Nama\t42" in out and "Budi" in out

    (root / "n.md").write_text("# catatan")
    assert await vt.read_document(path="n.md") == "# catatan"


async def test_delegate_runs_subagent_and_blocks_nesting(turn, monkeypatch):
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    import tgagent.agent as agent_mod

    seen = {}

    def model(messages, info):
        seen["tools"] = {t.name for t in info.function_tools}
        seen["depth"] = runtime.get().depth
        return ModelResponse(parts=[TextPart("laporan sub-agent")])

    monkeypatch.setattr(agent_mod, "_model", lambda s: FunctionModel(model))
    assert await vt.delegate(task="audit repo") == "laporan sub-agent"
    assert "delegate" not in seen["tools"] and "read_file" in seen["tools"]
    assert seen["depth"] == 1
    assert runtime.get().depth == 0
    t, *_ = turn
    t.depth = 1
    assert (await vt.delegate(task="x")).startswith("ERROR")


async def test_browser_without_playwright_gives_install_hint(turn, monkeypatch):
    import builtins

    real = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith("playwright"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    out = await vt.browser_screenshot(url="https://example.com")
    assert "playwright install" in out


def test_tools_registered():
    from tgagent import tools

    names = {f.__name__ for f in tools.ALL}
    assert {
        "send_file",
        "ask_choice",
        "view_image",
        "read_document",
        "delegate",
        "browser_screenshot",
        "mcp_list",
        "mcp_test",
        "mcp_remove",
    } <= names


async def test_mcp_remove_from_chat_is_rejected(monkeypatch, tmp_path):
    """Chat (agent tool) tidak boleh lagi memutasi config MCP."""
    from tgagent import mcp

    monkeypatch.setattr(mcp, "MCP_CONFIG", tmp_path / "mcp.json")
    out = await vt.mcp_remove(name="notion")
    assert "hanya lewat terminal" in out
    assert not (tmp_path / "mcp.json").exists()
    assert mcp.remove("notion") is False  # backend utuh, cuma pintu chatnya ditutup
