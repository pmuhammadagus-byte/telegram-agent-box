"""github_api: GitHub REST with the owner's token, injected here and never shown;
irreversible calls wait for the owner's tap; failures carry GitHub's real
status and reason. Also: http_request and the audit log report non-2xx."""
import json

import httpx
import pytest

from tgagent import policy, runtime, tools

TOKEN = "ghp_testTOKEN_do_not_leak_123"


@pytest.fixture
def gh(monkeypatch):
    """A fake GitHub. `routes[(method, path)] = (status, body, headers)`."""
    for v in tools.GITHUB_TOKEN_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("MCP_GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("TGAGENT_ALLOW_PRIVATE_NET", "1")  # no DNS in tests
    state = type("GH", (), {"routes": {}, "seen": []})()

    def handler(req: httpx.Request):
        state.seen.append(req)
        st, body, headers = state.routes.get((req.method, req.url.path),
                                             (404, {"message": "Not Found"}, {}))
        if callable(body):
            body = body(req)
        return httpx.Response(st, json=body, headers=headers)

    real = httpx.AsyncClient

    def client(**kw):
        return real(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return state


def turn_with(answer):
    asked = []

    async def confirm(q):
        asked.append(q)
        return answer

    t = runtime.Turn(1, 1, confirm=confirm)
    return t, asked


def audit_rows():
    return [json.loads(x) for x in policy.AUDIT.read_text().splitlines()]


async def test_token_is_sent_but_never_shown(gh):
    gh.routes[("GET", "/user")] = (200, lambda r: {"login": "me",
                                                  "echo": r.headers["authorization"]}, {})
    out = await tools.github_api(method="GET", path="https://api.github.com/user")
    assert gh.seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert str(gh.seen[0].url) == "https://api.github.com/user"
    assert out.startswith("status=200") and TOKEN not in out and "Bearer ***" in out
    assert TOKEN not in policy.AUDIT.read_text()
    assert audit_rows()[-1]["outcome"] == "ok"


async def test_body_as_string_or_object(gh):
    gh.routes[("POST", "/repos/o/r/issues")] = (201, lambda r: json.loads(r.content), {})
    a = await tools.github_api(method="post", path="/repos/o/r/issues", body='{"title": "x"}')
    b = await tools.github_api(method="POST", path="/repos/o/r/issues", body={"title": "x"})
    assert a == b and '"title":"x"' in a.replace(" ", "")
    bad = await tools.github_api(method="POST", path="/repos/o/r/issues", body="{nope")
    assert bad.startswith("ERROR: body bukan JSON")


@pytest.mark.parametrize("path", ["https://evil.example/x", "//evil.example/x", "repos/o/r",
                                  "/x@evil.example", "/repos/o/r\nHost: x"])
async def test_only_api_github_com(gh, path):
    out = await tools.github_api(method="GET", path=path)
    assert out.startswith("ERROR: path harus") and gh.seen == []


async def test_without_token_points_to_tgagent_secret(gh, monkeypatch):
    monkeypatch.delenv("MCP_GITHUB_TOKEN")
    out = await tools.github_api(method="GET", path="/user")
    assert "tgagent secret MCP_GITHUB_TOKEN" in out and gh.seen == []


async def test_token_set_later_in_env_file_is_used(gh, monkeypatch, tmp_path):
    from tgagent import paths

    monkeypatch.delenv("MCP_GITHUB_TOKEN")
    paths.ENV.write_text(f"MCP_GITHUB_TOKEN={TOKEN}\n")
    gh.routes[("GET", "/user")] = (200, {"login": "me"}, {})
    out = await tools.github_api(method="GET", path="/user")
    assert out.startswith("status=200") and gh.seen[0].headers["authorization"].endswith(TOKEN)


@pytest.mark.parametrize("method,path,body", [
    ("DELETE", "/repos/o/r", ""),
    ("PATCH", "/repos/o/r", {"private": False}),
    ("PATCH", "/repos/o/r", {"visibility": "public"}),
    ("POST", "/repos/o/r/transfer", {"new_owner": "x"}),
])
async def test_irreversible_calls_need_the_owners_tap(gh, method, path, body):
    gh.routes[(method, path)] = (200, {}, {})
    # no chat to ask in (routine/CLI): refused, nothing sent
    out = await tools.github_api(method=method, path=path, body=body)
    assert out.startswith("ERROR") and "persetujuan" in out and gh.seen == []

    t, asked = turn_with(False)
    tok = runtime.current.set(t)
    try:
        out = await tools.github_api(method=method, path=path, body=body)
        assert "menolak" in out and gh.seen == [] and method in asked[0]
        t.confirm = turn_with(True)[0].confirm
        out = await tools.github_api(method=method, path=path, body=body)
    finally:
        runtime.current.reset(tok)
    assert out.startswith("status=200") and len(gh.seen) == 1


async def test_ordinary_writes_do_not_ask(gh):
    gh.routes[("PATCH", "/repos/o/r")] = (200, {"description": "d"}, {})
    out = await tools.github_api(method="PATCH", path="/repos/o/r", body={"description": "d"})
    assert out.startswith("status=200")


async def test_errors_carry_status_and_real_reason(gh):
    gh.routes[("POST", "/repos/o/r/pages")] = (
        422, {"message": "Your current plan does not support GitHub Pages for this repository."}, {})
    gh.routes[("GET", "/repos/o/r/hooks")] = (
        403, {"message": "Resource not accessible by personal access token"},
        {"x-accepted-github-permissions": "webhooks=read"})
    gh.routes[("GET", "/user")] = (401, {"message": "Bad credentials"}, {})

    pages = await tools.github_api(method="POST", path="/repos/o/r/pages", body={})
    assert pages.startswith("ERROR: GitHub menjawab 422")
    assert "does not support GitHub Pages" in pages and "paket berbayar" in pages
    assert "public" in pages

    hooks = await tools.github_api(method="GET", path="/repos/o/r/hooks")
    assert "403" in hooks and "webhooks=read" in hooks and "tidak punya izin" in hooks

    who = await tools.github_api(method="GET", path="/user")
    assert "401" in who and "tgagent secret MCP_GITHUB_TOKEN" in who

    assert [r["outcome"] for r in audit_rows()] == ["http 422", "http 403", "http 401"]


async def test_http_request_reports_non_2xx(gh):
    out = await tools.http_request(url="https://api.github.com/repos/o/r/pages")
    assert out.startswith("ERROR: HTTP 404") and "github_api" in out and "status=404" in out
    assert "authorization" not in gh.seen[0].headers        # never carries a token
    gh.routes[("GET", "/zen")] = (200, "ok", {})
    assert (await tools.http_request(url="https://api.github.com/zen")).startswith("status=200")
    assert [r["outcome"] for r in audit_rows()] == ["http 404", "ok"]


def test_audit_outcome_reads_returned_errors():
    assert tools._outcome("status=200\n{}") == "ok"
    assert tools._outcome("status=500\nboom") == "http 500"
    assert tools._outcome("ERROR: `old` matched 0 times") == "error: `old` matched 0 times"
    assert tools._outcome("wrote 3 chars") == "ok"


def test_registered_for_the_agent():
    assert tools.github_api in tools.ALL
