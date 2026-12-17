import pytest

from tgagent import policy, tools


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path.resolve())
    monkeypatch.setattr(policy, "AUDIT", tmp_path.resolve() / "audit.log")
    yield tmp_path


async def test_write_read_roundtrip(_sandbox):
    assert "wrote" in await tools.write_file(path="a.txt", content="hello\nworld")
    out = await tools.read_file(path="a.txt")
    assert "hello" in out and "world" in out


async def test_edit_requires_unique_match(_sandbox):
    await tools.write_file(path="a.txt", content="x x")
    out = await tools.edit_file(path="a.txt", old="x", new="y")
    assert "matched 2 times" in out


async def test_edit_ok(_sandbox):
    await tools.write_file(path="a.txt", content="alpha beta")
    assert "edited" in await tools.edit_file(path="a.txt", old="beta", new="gamma")
    assert (_sandbox / "a.txt").read_text() == "alpha gamma"


async def test_escapes_sandbox(_sandbox):
    out = await tools.read_file(path="/etc/passwd")
    assert out.startswith("ERROR")


async def test_bash_blocked(_sandbox):
    out = await tools.bash(command="rm -rf /")
    assert out.startswith("ERROR") and "denylist" in out


async def test_bash_runs(_sandbox):
    if not policy.have_bwrap():
        pytest.skip("bwrap not installed")
    out = await tools.bash(command="echo hi", cwd=str(_sandbox))
    assert "exit=0" in out and "hi" in out


async def test_list_and_glob(_sandbox):
    (_sandbox / "d").mkdir()
    (_sandbox / "d" / "f.py").write_text("def foo(): pass")
    assert "d/" in await tools.list_dir(path=".")
    assert "d/f.py" in await tools.glob(pattern="**/*.py")
    assert "foo" in await tools.symbols(path=".")


async def test_audit_written(_sandbox):
    await tools.write_file(path="a.txt", content="z")
    log = (_sandbox / "audit.log").read_text()
    assert '"tool": "write_file"' in log


async def test_python_ast(_sandbox):
    src = """import os
X = 1
class Foo:
    def bar(self, a):
        return os.getcwd()
async def baz():
    pass
"""
    await tools.write_file(path="m.py", content=src)
    out = await tools.python_ast(path="m.py")
    assert "FUNCTIONS (2)" in out and "bar:" in out and "baz:" in out
    assert "CLASSES (1)" in out and "Foo:" in out
    assert "IMPORTS" in out and "os" in out
    assert "X = ..." in out


async def test_python_ast_syntax_error(_sandbox):
    await tools.write_file(path="bad.py", content="def oops(:\n")
    out = await tools.python_ast(path="bad.py")
    assert out.startswith("ERROR: SyntaxError")


async def test_python_check(_sandbox):
    await tools.write_file(path="ok.py", content="x = 1\n")
    ok = await tools.python_check(path="ok.py")
    assert ok.startswith("OK:")
    await tools.write_file(path="bad.py", content="def x(:\n")
    bad = await tools.python_check(path="bad.py")
    assert bad.startswith("SyntaxError")


def test_no_trading_tools():
    """Pure assistant: market/trading tools were removed."""
    from tgagent import tools as _t

    names = {f.__name__ for f in _t.ALL}
    assert not names & {"market_quote", "trade_analyze"}


# ---- batas baca: satu halaman/file besar tidak boleh menghabiskan RAM ----

_REASONS = {
    200: "OK",
    201: "Created",
    204: "No Content",
    400: "Bad Request",
    404: "Not Found",
    500: "Internal Server Error",
}


class _FakeResponse:
    def __init__(self, body: bytes, status: int = 200, headers=None):
        self.body = body
        self.status_code = status
        self.headers = headers or {"content-type": "text/html; charset=utf-8"}
        self.charset_encoding = "utf-8"

    @property
    def reason_phrase(self) -> str:
        return _REASONS.get(self.status_code, "")

    @property
    def is_redirect(self) -> bool:
        return self.status_code in (301, 302, 303, 307, 308) and "location" in self.headers

    async def aiter_bytes(self, chunk_size=None):
        step = chunk_size or 65536
        for i in range(0, len(self.body), step):
            yield self.body[i : i + step]


class _FakeStream:
    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        return self.resp

    async def __aexit__(self, *a):
        return False


class _FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url, headers=None, content=None):
        return _FakeStream(self.responses.pop(0) if len(self.responses) > 1 else self.responses[0])


def _fake_web(monkeypatch, *responses):
    monkeypatch.setattr(policy, "check_url", lambda url: None)
    monkeypatch.setattr(tools.httpx, "AsyncClient", lambda **kw: _FakeClient(responses))


async def test_read_file_stops_at_max_read_bytes(_sandbox, monkeypatch):
    monkeypatch.setenv("MAX_READ_BYTES", "8192")
    (_sandbox / "big.log").write_text("".join(f"line {i:05d}\n" for i in range(4000)))
    out = await tools.read_file(path="big.log")
    assert "line 00000" in out
    assert "line 03999" not in out  # di luar batas: tidak pernah dibaca
    assert "MAX_READ_BYTES" in out


async def test_read_file_small_file_unchanged(_sandbox, monkeypatch):
    monkeypatch.setenv("MAX_READ_BYTES", "8192")
    await tools.write_file(path="a.txt", content="hello\nworld")
    out = await tools.read_file(path="a.txt")
    assert "hello" in out and "world" in out and "MAX_READ_BYTES" not in out


async def test_read_file_bad_limit_falls_back_to_default(_sandbox, monkeypatch):
    monkeypatch.setenv("MAX_READ_BYTES", "bukan-angka")
    await tools.write_file(path="a.txt", content="hello")
    assert "hello" in await tools.read_file(path="a.txt")


async def test_web_fetch_stops_at_max_fetch_bytes(monkeypatch):
    monkeypatch.setenv("MAX_FETCH_BYTES", "8192")
    _fake_web(monkeypatch, _FakeResponse(b"<html><body>" + b"A" * 5_000_000 + b"</body></html>"))
    out = await tools.web_fetch(url="https://example.com/")
    assert out.startswith("status=200")
    assert "MAX_FETCH_BYTES" in out
    assert len(out) <= tools.OUT_MAX + 300  # hasil tetap dipotong _trim


async def test_web_fetch_small_page_unchanged(monkeypatch):
    _fake_web(
        monkeypatch,
        _FakeResponse(b"<html><body><h1>Halo</h1><script>rahasia()</script></body></html>"),
    )
    out = await tools.web_fetch(url="https://example.com/")
    assert out.startswith("status=200") and "Halo" in out
    assert "rahasia()" not in out and "MAX_FETCH_BYTES" not in out


async def test_web_fetch_checks_every_redirect_hop(monkeypatch):
    checked = []
    monkeypatch.setattr(policy, "check_url", checked.append)
    monkeypatch.setattr(
        tools.httpx,
        "AsyncClient",
        lambda **kw: _FakeClient(
            [
                _FakeResponse(b"", status=302, headers={"location": "https://example.com/final"}),
                _FakeResponse(b"<html><body>final</body></html>"),
            ]
        ),
    )
    out = await tools.web_fetch(url="https://example.com/start")
    assert "final" in out
    assert checked == ["https://example.com/start", "https://example.com/final"]


async def test_http_request_stops_at_max_fetch_bytes(monkeypatch):
    monkeypatch.setenv("MAX_FETCH_BYTES", "8192")
    _fake_web(monkeypatch, _FakeResponse(b"B" * 5_000_000))
    out = await tools.http_request(url="https://example.com/api")
    assert out.startswith("status=200")
    assert "MAX_FETCH_BYTES" in out
    assert len(out) <= tools.OUT_MAX + 300  # hasil tetap dipotong _trim


async def test_http_request_small_body_unchanged(monkeypatch):
    _fake_web(monkeypatch, _FakeResponse(b'{"ok": true}'))
    out = await tools.http_request(url="https://example.com/api")
    assert out.startswith("status=200") and '{"ok": true}' in out
    assert "MAX_FETCH_BYTES" not in out


async def test_http_request_non_2xx_still_reported_with_cap_note(monkeypatch):
    monkeypatch.setenv("MAX_FETCH_BYTES", "8192")
    _fake_web(monkeypatch, _FakeResponse(b"x" * 9000, status=404))
    out = await tools.http_request(url="https://example.com/api")
    assert out.startswith("ERROR: HTTP 404 Not Found")
    assert "MAX_FETCH_BYTES" in out
