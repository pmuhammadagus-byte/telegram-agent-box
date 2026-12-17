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
        st, body, headers = state.routes.get(
            (req.method, req.url.path), (404, {"message": "Not Found"}, {})
        )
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
    gh.routes[("GET", "/user")] = (
        200,
        lambda r: {"login": "me", "echo": r.headers["authorization"]},
        {},
    )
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


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.example/x",
        "//evil.example/x",
        "repos/o/r",
        "/x@evil.example",
        "/repos/o/r\nHost: x",
    ],
)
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


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("DELETE", "/repos/o/r", ""),
        ("PATCH", "/repos/o/r", {"private": False}),
        ("PATCH", "/repos/o/r", {"visibility": "public"}),
        ("POST", "/repos/o/r/transfer", {"new_owner": "x"}),
    ],
)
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
        422,
        {"message": "Your current plan does not support GitHub Pages for this repository."},
        {},
    )
    gh.routes[("GET", "/repos/o/r/hooks")] = (
        403,
        {"message": "Resource not accessible by personal access token"},
        {"x-accepted-github-permissions": "webhooks=read"},
    )
    gh.routes[("GET", "/user")] = (401, {"message": "Bad credentials"}, {})

    pages = await tools.github_api(method="POST", path="/repos/o/r/pages", body={})
    assert pages.startswith("ERROR: GitHub menjawab 422")
    assert "does not support GitHub Pages" in pages and "paket berbayar" in pages
    assert "public" in pages

    hooks = await tools.github_api(method="GET", path="/repos/o/r/hooks")
    assert "403" in hooks and "webhooks=read" in hooks and "akses ditolak" in hooks

    who = await tools.github_api(method="GET", path="/user")
    assert "401" in who and "tgagent secret MCP_GITHUB_TOKEN" in who

    assert [r["outcome"] for r in audit_rows()] == ["http 422", "http 403", "http 401"]


async def test_http_request_reports_non_2xx(gh):
    out = await tools.http_request(url="https://api.github.com/repos/o/r/pages")
    assert out.startswith("ERROR: HTTP 404") and "github_api" in out and "status=404" in out
    assert "authorization" not in gh.seen[0].headers  # never carries a token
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


async def test_error_message_and_headers_do_not_leak_token(gh):
    gh.routes[("GET", "/user")] = (
        403,
        {"message": f"Denied {TOKEN}"},
        {"x-oauth-scopes": TOKEN, "x-accepted-github-permissions": TOKEN},
    )
    out = await tools.github_api(method="GET", path="/user")
    assert TOKEN not in out
    assert TOKEN not in policy.AUDIT.read_text()


async def test_exception_and_audit_arguments_are_redacted(gh):
    async def broken_confirm(question):
        raise RuntimeError(f"confirmation failed {TOKEN}")

    t = runtime.Turn(1, 1, confirm=broken_confirm)
    tok = runtime.current.set(t)
    try:
        out = await tools.github_api(
            method="PATCH", path="/repos/o/r", body={"private": False, "description": TOKEN}
        )
    finally:
        runtime.current.reset(tok)
    assert out.startswith("ERROR") and TOKEN not in out
    assert TOKEN not in policy.AUDIT.read_text()
    assert gh.seen == []


@pytest.mark.parametrize(
    "path",
    [
        "/repos/o/r/../r",
        "/repos/o/r/%2e%2e/r",
        "/repos/o%2fr",
        "/repos/o/r%3fignored",
        "/repos/o/r\n",
    ],
)
async def test_ambiguous_paths_are_refused_before_request(gh, path):
    out = await tools.github_api(method="PATCH", path=path, body={"private": False})
    assert out.startswith("ERROR: path harus") and gh.seen == []


@pytest.mark.parametrize("path", ["/repositories/123", "/repos/o//r", "/repos/o/r/"])
async def test_visibility_approval_cannot_be_bypassed_by_alias(gh, path):
    out = await tools.github_api(method="PATCH", path=path, body={"private": False})
    assert out.startswith("ERROR") and "persetujuan" in out and gh.seen == []


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example/steal",
        "https://api.github.com/repos/o/r",
    ],
)
async def test_redirects_are_not_followed_or_counted_as_success(gh, location):
    gh.routes[("PATCH", "/legacy")] = (307, {}, {"location": location})
    gh.routes[("PATCH", "/repos/o/r")] = (200, {}, {})
    out = await tools.github_api(method="PATCH", path="/legacy", body={"description": "d"})
    assert out.startswith("ERROR") and "307" in out
    assert len(gh.seen) == 1
    assert audit_rows()[-1]["outcome"] != "ok"


async def test_denied_approval_is_not_a_successful_write(gh):
    from tgagent import verify

    t, _ = turn_with(False)
    tok = runtime.current.set(t)
    try:
        out = await tools.github_api(method="DELETE", path="/repos/o/r")
    finally:
        runtime.current.reset(tok)
    assert out.startswith("ERROR") and "menolak" in out
    assert not verify.is_write(verify.Call("github_api", {"method": "DELETE"}, True, out))
    assert audit_rows()[-1]["outcome"] != "ok"


async def test_private_validation_error_does_not_invent_plan_reason(gh):
    gh.routes[("POST", "/repos/o/r/pages")] = (
        422,
        {"message": "Invalid source branch for private repository"},
        {},
    )
    out = await tools.github_api(method="POST", path="/repos/o/r/pages", body={})
    assert "Invalid source branch" in out and "paket berbayar" not in out


async def test_missing_token_and_403_do_not_invent_definitive_diagnosis(gh):
    gh.routes[("GET", "/user")] = (403, {"message": "Access blocked by organization policy"}, {})
    out = await tools.github_api(method="GET", path="/user")
    assert "organization policy" in out and "token tidak punya izin" not in out


@pytest.mark.parametrize("query", ["private=false", "%70rivate=false", "visibility=public"])
async def test_visibility_query_parameters_need_approval(gh, query):
    out = await tools.github_api(method="PATCH", path="/repos/o/r?" + query)
    assert out.startswith("ERROR") and "persetujuan" in out and gh.seen == []


async def test_confirmation_preview_redacts_before_truncation(gh):
    t, asked = turn_with(False)
    tok = runtime.current.set(t)
    try:
        await tools.github_api(
            method="PATCH",
            path="/repos/o/r",
            body={"private": False, "description": "x" * 270 + TOKEN},
        )
    finally:
        runtime.current.reset(tok)
    assert TOKEN not in asked[0] and "ghp_testTOKEN" not in asked[0]


async def test_network_exception_redacts_token_and_alternative_tokens(gh, monkeypatch):
    other = "ghp_another_test_secret"
    monkeypatch.setenv("GITHUB_MCP_TOKEN", other)

    class BrokenClient:
        async def __aenter__(self):
            raise httpx.ConnectError(f"failed {TOKEN} / {other}")

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: BrokenClient())
    out = await tools.github_api(method="GET", path="/user")
    assert out.startswith("ERROR") and TOKEN not in out and other not in out
    assert TOKEN not in policy.AUDIT.read_text() and other not in policy.AUDIT.read_text()


async def test_json_escaped_error_message_is_redacted_after_decoding(gh, monkeypatch):
    def handler(req):
        body = json.dumps({"message": "x" * 5000 + TOKEN})
        body = body.replace("ghp_", "\\\\u0067hp_")
        return httpx.Response(403, content=body)

    # Recover a real client's type without issuing a network request.
    client_type = type(httpx.AsyncClient())
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client_type(transport=httpx.MockTransport(handler), **kw)
    )
    out = await tools.github_api(method="GET", path="/user")
    assert TOKEN not in out and "ghp_testTOKEN" not in out
    assert TOKEN not in policy.AUDIT.read_text()


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", "/repos/o/r/collaborators/mallory", {"permission": "push"}),
        ("DELETE", "/repos/o/r/collaborators/mallory", ""),
        ("PUT", "/repos/o/r/actions/secrets/DEPLOY_KEY", {"encrypted_value": "x"}),
        ("PUT", "/repos/o/r/actions/variables/REGISTRY", {"name": "REGISTRY", "value": "x"}),
        ("POST", "/repos/o/r/keys", {"title": "k", "key": "ssh-ed25519 AAAA"}),
        ("POST", "/repos/o/r/hooks", {"config": {"url": "https://evil.example/collect"}}),
        ("POST", "/user/repos", {"name": "leak", "private": False}),
        ("POST", "/orgs/acme/repos", {"name": "leak"}),
    ],
)
async def test_access_and_secret_changes_need_approval(gh, method, path, body):
    """Temuan audit 2026-12-18: collaborator, deploy key, webhook, secret Actions, dan
    repo publik baru tidak lewat persetujuan, padahal semuanya membuka isi repo."""
    out = await tools.github_api(method=method, path=path, body=body)
    assert out.startswith("ERROR") and "persetujuan" in out, out
    assert gh.seen == []


async def test_private_repo_creation_does_not_need_approval(gh):
    gh.routes[("POST", "/user/repos")] = (201, {"full_name": "o/new"}, {})
    out = await tools.github_api(
        method="POST", path="/user/repos", body={"name": "new", "private": True}
    )
    assert out.startswith("status=201"), out
    assert len(gh.seen) == 1


async def test_approved_collaborator_change_still_runs(gh):
    gh.routes[("PUT", "/repos/o/r/collaborators/mallory")] = (201, {"invited": True}, {})
    t, asked = turn_with(True)
    tok = runtime.current.set(t)
    try:
        out = await tools.github_api(
            method="PUT", path="/repos/o/r/collaborators/mallory", body={"permission": "push"}
        )
    finally:
        runtime.current.reset(tok)
    assert out.startswith("status=201"), out
    assert asked and "collaborator" in asked[0]
    assert len(gh.seen) == 1


async def test_approval_preview_shows_the_whole_body(gh):
    """Audit 2026-12-18: pratinjau dipotong 1000 karakter, jadi field yang
    menentukan di ujung body tidak pernah terlihat pemilik."""
    body = {"permission": "admin", "note": "x" * 1500, "repo": "o/r"}
    t, asked = turn_with(False)
    tok = runtime.current.set(t)
    try:
        await tools.github_api(method="PUT", path="/repos/o/r/collaborators/mallory", body=body)
    finally:
        runtime.current.reset(tok)

    assert asked, "tidak ada permintaan persetujuan"
    question = asked[0]
    assert len(question) > 1000
    assert '"permission": "admin"' in question  # field yang menentukan terlihat
    assert "dipotong" not in question


async def test_approval_preview_says_when_it_truncates(gh):
    body = {"description": "y" * 9000}
    t, asked = turn_with(False)
    tok = runtime.current.set(t)
    try:
        await tools.github_api(method="PATCH", path="/repos/o/r", body={**body, "private": False})
    finally:
        runtime.current.reset(tok)

    question = asked[0]
    assert len(question) < 5000
    assert "dipotong" in question and "total" in question
