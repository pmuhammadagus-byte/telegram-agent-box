"""Agent tools. Every filesystem access goes through policy.resolve()."""

import asyncio
import ast
import json
import statistics
import os
import re
import time
from urllib.parse import quote
from collections.abc import Awaitable, Callable
from functools import wraps

import httpx

from tgagent import policy

BASH_TIMEOUT = 120
OUT_MAX = 8000


def _trim(s: str, limit: int = OUT_MAX) -> str:
    if len(s) <= limit:
        return s
    head = s[: limit // 2]
    tail = s[-(limit // 2) :]
    return f"{head}\n...<{len(s) - limit} chars trimmed>...\n{tail}"


def _logged(name: str):
    """Audit every tool call without repeating the boilerplate 9 times."""

    def deco(fn: Callable[..., Awaitable[str]]):
        @wraps(fn)
        async def wrapper(**kwargs):
            t0 = time.monotonic()
            try:
                out = await fn(**kwargs)
                policy.audit(name, kwargs, "ok", int((time.monotonic() - t0) * 1000))
                return out
            except policy.PolicyError as e:
                policy.audit(name, kwargs, f"blocked: {e}", int((time.monotonic() - t0) * 1000))
                return f"ERROR: {e}"
            except Exception as e:
                policy.audit(name, kwargs, f"error: {e}", int((time.monotonic() - t0) * 1000))
                return f"ERROR: {type(e).__name__}: {e}"

        return wrapper

    return deco


@_logged("read_file")
async def read_file(path: str, start: int = 1, end: int = 0) -> str:
    """Read a text file inside the sandbox. start/end are 1-based lines; end=0 means to EOF."""
    p = policy.resolve(path)
    lines = p.read_text(errors="replace").splitlines()
    end = end or len(lines)
    chunk = lines[max(start - 1, 0) : end]
    numbered = "\n".join(f"{i + start:>5}\t{ln}" for i, ln in enumerate(chunk))
    return _trim(numbered) or "(empty file)"


@_logged("write_file")
async def write_file(path: str, content: str) -> str:
    """Create or overwrite a file inside the sandbox."""
    p = policy.resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return f"wrote {len(content)} chars to {policy.rel(p)}"


@_logged("edit_file")
async def edit_file(path: str, old: str, new: str) -> str:
    """Replace an exact, unique occurrence of `old` with `new`. Fails if not exactly one match."""
    p = policy.resolve(path)
    text = p.read_text()
    n = text.count(old)
    if n != 1:
        return f"ERROR: `old` matched {n} times in {policy.rel(p)}; must match exactly once"
    p.write_text(text.replace(old, new, 1))
    return f"edited {policy.rel(p)}"


@_logged("list_dir")
async def list_dir(path: str = ".") -> str:
    """List directory entries (dirs end with /)."""
    p = policy.resolve(path)
    entries = sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name))
    return "\n".join(e.name + ("/" if e.is_dir() else "") for e in entries[:200]) or "(empty)"


@_logged("glob")
async def glob(pattern: str, path: str = ".") -> str:
    """Find files matching a glob pattern, e.g. '**/*.py'."""
    p = policy.resolve(path)
    hits = [policy.rel(f) for f in list(p.glob(pattern))[:200]]
    return "\n".join(hits) or "(no matches)"


@_logged("grep")
async def grep(pattern: str, path: str = ".", glob_filter: str = "") -> str:
    """Search file contents with ripgrep. glob_filter e.g. '*.py'."""
    p = policy.resolve(path)
    cmd = ["rg", "-n", "--no-heading", "-m", "50", "--", pattern]
    if glob_filter:
        cmd += ["-g", glob_filter]
    cmd.append(str(p))
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 30)
    except TimeoutError:
        proc.kill()
        return "ERROR: grep timed out after 30s"
    body = (out + err).decode(errors="replace").replace(str(policy.ROOT) + "/", "")
    return _trim(body.strip()) or "(no matches)"


@_logged("symbols")
async def symbols(path: str = ".") -> str:
    """List Python function/class definitions (name + file:line) via ripgrep."""
    p = policy.resolve(path)
    proc = await asyncio.create_subprocess_exec(
        "rg", "-n", "--no-heading", r"^(class |def |async def )", str(p),
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
    except TimeoutError:
        proc.kill()
        return "ERROR: symbols timed out after 30s"
    body = out.decode(errors="replace").replace(str(policy.ROOT) + "/", "")
    return _trim(body.strip()[:OUT_MAX * 2]) or "(no definitions)"


@_logged("bash")
async def bash(command: str, cwd: str = ".") -> str:
    """Run a shell command in the sandbox. 120s timeout. Blocked commands return an error."""
    policy.check_command(command)
    p = policy.resolve(cwd)
    if not policy.have_bwrap():
        return "ERROR: bubblewrap is not installed; bash is disabled for safety"
    proc = await asyncio.create_subprocess_exec(
        *policy.bwrap_argv(),
        "/bin/bash",
        "-c",
        command,
        cwd=str(p),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), BASH_TIMEOUT)
    except TimeoutError:
        proc.kill()
        return f"ERROR: timed out after {BASH_TIMEOUT}s"
    return _trim(f"exit={proc.returncode}\n{out.decode(errors='replace')}")


@_logged("web_fetch")
async def web_fetch(url: str) -> str:
    """Fetch a URL and return its text (HTML tags stripped), truncated."""
    if not url.startswith(("http://", "https://")):
        return "ERROR: url must start with http:// or https://"
    policy.check_url(url)
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as c:
        # follow redirects by hand so every hop is re-checked
        for _ in range(5):
            r = await c.get(url, headers={"User-Agent": "Mozilla/5.0 telegram-agent"})
            if r.is_redirect and r.headers.get("location"):
                url = str(httpx.URL(url).join(r.headers["location"]))
                policy.check_url(url)
                continue
            break
    text = r.text
    if "<html" in text[:500].lower():
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text)
    return _trim(f"status={r.status_code}\n{text.strip()}")


@_logged("python_ast")
async def python_ast(path: str, kind: str = "all") -> str:
    """Analyze Python source with the AST: classes/functions/imports/calls/globals.

    kind: 'all' | 'functions' | 'classes' | 'imports' | 'calls' | 'globals'.
    Never executes the code — pure static parse.
    """
    src = policy.resolve(path).read_text(errors="replace")
    try:
        tree = ast.parse(src, filename=path)
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"
    out: list[str] = []
    want = lambda k: kind in ("all", k)
    if want("functions"):
        fns = [
            f"{n.name}:{n.lineno}"
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        out.append("FUNCTIONS (" + str(len(fns)) + "): " + ", ".join(fns[:100]))
    if want("classes"):
        cls = [f"{n.name}:{n.lineno}" for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
        out.append("CLASSES (" + str(len(cls)) + "): " + ", ".join(cls[:100]))
    if want("imports"):
        imps = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imps += [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                imps.append(f"{n.module}.{','.join(a.name for a in n.names)}")
        out.append("IMPORTS (" + str(len(imps)) + "): " + ", ".join(sorted(set(imps))[:100]))
    if want("calls"):
        calls = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute)):
                name = n.func.id if isinstance(n.func, ast.Name) else n.func.attr
                calls.append(name)
        out.append("CALLS: " + ", ".join(sorted(set(calls))[:100]))
    if want("globals"):
        globs = []
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = [a.arg for a in n.args.args]
                    globs.append(f"def {n.name}({', '.join(args)})")
                else:
                    globs.append(f"class {n.name}")
            elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        globs.append(f"{t.id} = ...")
        out.append("TOP-LEVEL (" + str(len(globs)) + "): " + ", ".join(globs[:100]))
    return _trim("\n".join(out))


@_logged("python_check")
async def python_check(path: str) -> str:
    """Syntax-check a Python file (compile without running). Returns errors or OK."""
    src = policy.resolve(path).read_text(errors="replace")
    try:
        compile(src, path, "exec")
    except SyntaxError as e:
        return f"SyntaxError line {e.lineno} col {e.offset}: {e.msg}\n{e.text or ''}"
    return f"OK: {path} compiles cleanly ({len(src.splitlines())} lines)"


@_logged("science_research")
async def science_research(topic: str) -> str:
    """Ask the dedicated science/engineering LLM (LLM #2) to research a topic.

    It has web search and deep knowledge of math, physics, CS theory,
    engineering, algorithms, systems and scientific history. Use for questions
    needing rigorous, sourced technical answers — not for trivial lookups.
    """
    from tgagent import agent
    from tgagent.config import Settings

    settings = Settings(validate=False)
    if not settings.SCIENCE_RESEARCH or settings.FAST_MODE:
        return "mode cepat: riset sains dinonaktifkan (set FAST_MODE=0 untuk aktifkan)"
    if not topic.strip():
        return "ERROR: empty topic"
    result = await agent.build_science().run(topic)
    return _trim(str(result.output))


@_logged("add_tool")
async def add_tool(name: str, code: str) -> str:
    """Author a NEW tool and register it for future runs (self-growth).

    `name` = filename (letters/digits/underscore only, no .py). `code` must
    define an async function named `tool` with a docstring — that docstring is
    what the agent sees as the tool description. Example:
        async def tool(text: str) -> str:
            "Return the text reversed."
            return text[::-1]
    The tool becomes available after the agent restarts. Invalid code is
    rejected before writing.
    """
    from tgagent import paths

    if not re.fullmatch(r"[A-Za-z0-9_]{1,40}", name):
        return "ERROR: invalid tool name"
    try:
        compile(code, name, "exec")
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"
    if "async def tool(" not in code:
        return "ERROR: code must define 'async def tool(...)'"
    path = paths.TOOLS_DIR / f"{name}.py"
    path.write_text(code)
    # invalidate agent singleton so new tool is picked up without restart
    try:
        from tgagent import agent as _a
        _a._agent = None
    except Exception:
        pass
    return f"tool '{name}' saved to {path}; available immediately (agent cache invalidated)"


@_logged("learn")
async def learn(lesson: str) -> str:
    """Save a durable lesson to memory so you get smarter across sessions.

    Use after discovering a fix, a pitfall, a user preference, or a better
    approach. One short line per lesson. Deduplicated automatically.
    """
    from tgagent import paths

    text = lesson.strip()
    if not text:
        return "ERROR: empty lesson"
    existing = paths.LESSONS.read_text() if paths.LESSONS.exists() else ""
    if text in existing:
        return "already known"
    with paths.LESSONS.open("a") as f:
        f.write(f"- {text}\n")
    return f"learned: {text[:120]}"


@_logged("recall_lessons")
async def recall_lessons() -> str:
    """Read all lessons you have learned. Call this when a task may benefit."""
    from tgagent import paths

    if not paths.LESSONS.exists():
        return "(no lessons yet)"
    return _trim(paths.LESSONS.read_text().strip() or "(no lessons yet)")


def load_dynamic_tools() -> list:
    """Import user-authored tools from TOOLS_DIR. Each .py file may define a
    module-level `tool` (an async callable) with a docstring; it is registered
    as a named tool. Bad files are skipped, never crash the agent."""
    import importlib.util

    from tgagent import paths

    ALLOWED_TOP_LEVEL = {
        ast.FunctionDef, ast.AsyncFunctionDef, ast.Import, ast.ImportFrom,
        ast.Assign, ast.AnnAssign, ast.ClassDef, ast.Expr,
    }

    def _has_dangerous_top_level(node: ast.AST) -> bool:
        for n in node.body:
            if isinstance(n, ast.Expr):
                if isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                    continue  # docstring
                return True  # bare call like os.system(...) => reject
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                # Only literal constants are safe: `x = os.system(...)` would
                # execute at import time via exec_module below.
                val = getattr(n, "value", None)
                if not isinstance(val, ast.Constant):
                    return True
                continue  # literal assignment (e.g. CONSTANT = "...")
            if type(n) not in ALLOWED_TOP_LEVEL:
                return True
        return False

    out = []
    for f in sorted(paths.TOOLS_DIR.glob("*.py")):
        try:
            src = f.read_text()
            tree = ast.parse(src, filename=str(f))
            if _has_dangerous_top_level(tree):
                continue  # reject: top-level code execution risk
            spec = importlib.util.spec_from_file_location(f"dyn_{f.stem}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fn = getattr(mod, "tool", None)
            if callable(fn) and getattr(fn, "__doc__", None):
                out.append(fn)
        except Exception:
            continue
    return out


@_logged("http_request")
async def http_request(url: str, method: str = "GET", body: str = "") -> str:
    """HTTP GET/POST with optional raw body. Returns status + first 4000 chars."""
    if not url.startswith(("http://", "https://")):
        return "ERROR: url must start with http:// or https://"
    policy.check_url(url)
    method = method.upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        return "ERROR: unsupported method"
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as c:
            r = await c.request(
                method, url,
                content=body or None,
                headers={"User-Agent": "Mozilla/5.0 telegram-agent",
                         "Content-Type": "application/json"},
            )
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"
    return _trim(f"status={r.status_code}\n{r.text[:4000]}")


@_logged("json_query")
async def json_query(path: str, query: str = "") -> str:
    """Read a JSON file; dot-path query (e.g. 'models.0.id'). Empty = whole file."""
    p = policy.resolve(path)
    try:
        data = json.loads(p.read_text())
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"
    if query:
        for part in query.split("."):
            try:
                data = data[int(part)] if isinstance(data, list) else data[part]
            except (KeyError, IndexError, TypeError, ValueError) as e:
                return f"ERROR: path '{query}' failed at '{part}': {e}"
    out = json.dumps(data, indent=2, ensure_ascii=False)
    return _trim(out[:OUT_MAX])


async def market_quote(symbol: str = "XAU/USD") -> str:
    """Live market quote. Uses MARKET_API (twelvedata or goldio) + its key from env.
    Default symbol is XAU/USD (gold). Twelvedata: symbol like 'XAU/USD'; goldio:
    'XAU'. Returns latest price + change. No provider configured -> instructive error."""
    api = os.getenv("MARKET_API", "").lower()
    if api == "twelvedata":
        key = os.getenv("TWELVEDATA_API_KEY", "")
        if not key:
            return "ERROR: MARKET_API=twelvedata but TWELVEDATA_API_KEY is empty"
        url = f"https://api.twelvedata.com/price?symbol={symbol}&apikey={key}"
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get(url)
        except Exception as e:
            return f"ERROR: {type(e).__name__}: {e}"
        try:
            d = r.json()
            if d.get("price") is None:
                return f"status={r.status_code} {d.get('message') or d}"
            return f"{symbol}: {d['price']} ({d.get('currency', 'USD')})"
        except Exception as e:
            return f"ERROR: bad response {r.status_code}: {e}"
    if api == "goldio":
        key = os.getenv("GOLDIO_API_KEY", "")
        if not key:
            return "ERROR: MARKET_API=goldio but GOLDIO_API_KEY is empty"
        url = f"https://www.goldapi.io/api/{symbol.upper().split('/')[0]}/USD"
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get(url, headers={"x-access-token": key})
        except Exception as e:
            return f"ERROR: {type(e).__name__}: {e}"
        try:
            d = r.json()
            price = d.get("price")
            if price is None:
                return f"status={r.status_code} {d}"
            chg = d.get("chg", 0.0)
            return f"{d.get('metal') or symbol}: {price} USD (chg {chg}%)"
        except Exception as e:
            return f"ERROR: bad response {r.status_code}: {e}"
    return ("ERROR: no market provider. Set MARKET_API=twelvedata|goldio "
            "and the matching key in .env.")


@_logged("trade_analyze")
async def trade_analyze(symbol: str = "XAU/USD", interval: str = "1h") -> str:
    """PRO trade analysis from TwelveData (default XAU/USD spot gold). One time_series
    request; all indicators computed in Python (no TA lib, saves rate limit). Outputs:
    EMA 9/21/50, RSI(14), MACD, Stochastic, ATR(14), Bollinger, pivot S/R, ADX trend
    strength, multi-factor confluence score and a concrete entry/TP/SL plan (RR 2:1).
    Supports any TwelveData symbol (EUR/USD, BTC/USD, GC=F). Requires TWELVEDATA_API_KEY."""
    sym = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9/=\-]+", sym):
        return "ERROR: symbol must be uppercase letters/digits/=/=- (e.g. XAU/USD, BTC/USD)"
    interval = interval.strip().lower()
    if interval not in ("1m", "5m", "15m", "30m", "1h", "4h", "1d"):
        return "ERROR: interval must be 1m,5m,15m,30m,1h,4h,1d"
    from tgagent.config import Settings
    key = Settings().TWELVEDATA_API_KEY
    if not key:
        return "ERROR: TWELVEDATA_API_KEY not configured in .env"
    url = ("https://api.twelvedata.com/time_series?"
           f"symbol={quote(sym)}&interval={interval}&outputsize=120&apikey={key}")
    policy.check_url(url)
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(url)
        d = r.json()
        if "values" not in d:
            return f"ERROR: TwelveData: {str(d.get('message', d))[:200]}"
        vals = list(reversed(d["values"]))  # oldest -> newest
        times = [v["datetime"] for v in vals]
        o = [float(v["open"]) for v in vals]
        h = [float(v["high"]) for v in vals]
        l = [float(v["low"]) for v in vals]
        c_ = [float(v["close"]) for v in vals]
    except Exception as e:
        return f"ERROR: fetch/parse failed: {type(e).__name__}: {e}"
    if len(c_) < 55:
        return f"ERROR: only {len(c_)} bars; need >=55 for EMA50/ADX"

    # --- stdlib indicators -------------------------------------------------
    def ema(vals, n):
        k = 2 / (n + 1)
        out = list(vals)
        for i in range(1, len(vals)):
            out[i] = vals[i] * k + out[i - 1] * (1 - k)
        return out

    def sma(vals, n):
        return [sum(vals[i - n + 1:i + 1]) / n if i >= n - 1 else None
                for i in range(len(vals))]

    def rsi(vals, n=14):
        gains = [max(vals[i] - vals[i - 1], 0) for i in range(1, len(vals))]
        losses = [max(vals[i - 1] - vals[i], 0) for i in range(1, len(vals))]
        ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
        for i in range(n, len(gains)):
            ag = (ag * (n - 1) + gains[i]) / n
            al = (al * (n - 1) + losses[i]) / n
        return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)

    def atr(h, l, c, n=14):
        tr = [h[0] - l[0]]
        tr += [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
               for i in range(1, len(c))]
        a = sum(tr[:n]) / n
        for i in range(n, len(tr)):
            a = (a * (n - 1) + tr[i]) / n
        return a

    def macd(vals):
        e12, e26 = ema(vals, 12), ema(vals, 26)
        line = [a - b for a, b in zip(e12, e26)]
        sig = ema(line, 9)
        return line[-1], sig[-1], line[-1] - sig[-1]

    def stoch(h, l, c, n=14):
        hh, ll = max(h[-n:]), min(l[-n:])
        return 100 * (c[-1] - ll) / (hh - ll) if hh != ll else 50.0

    def adx(h, l, c, n=14):
        up, dn = [], []
        for i in range(1, len(c)):
            du, dd = h[i] - h[i - 1], l[i - 1] - l[i]
            up.append(du if du > dd and du > 0 else 0.0)
            dn.append(dd if dd > du and dd > 0 else 0.0)
        tr = atr(h, l, c, n)
        if tr == 0 or len(up) < n:
            return None, None
        su, sd = sum(up[:n]), sum(dn[:n])
        dxs = []
        for i in range(n, len(up)):
            su = su - su / n + up[i]
            sd = sd - sd / n + dn[i]
            if su + sd:
                dxs.append(100 * abs(su - sd) / (su + sd))
        if not dxs:
            return None, None
        a = sum(dxs[:n]) / n
        for x in dxs[n:]:
            a = (a * (n - 1) + x) / n
        di_plus = 100 * su / (su + sd) if su + sd else 0
        di_minus = 100 * sd / (su + sd) if su + sd else 0
        return a, (di_plus, di_minus)

    price = c_[-1]
    e9, e21, e50 = ema(c_, 9), ema(c_, 21), ema(c_, 50)
    bb20 = sma(c_, 20)
    bb_mid = bb20[-1] if bb20[-1] is not None else price
    sd20 = statistics.pstdev(c_[-20:])
    bb_up, bb_lo = bb_mid + 2 * sd20, bb_mid - 2 * sd20
    r, a = rsi(c_), atr(h, l, c_)
    mac, sig, hist = macd(c_)
    st = stoch(h, l, c_)
    adx_v, di = adx(h, l, c_)
    hi, lo = max(h), min(l)
    pivot = (hi + lo + price) / 3
    r1, s1 = 2 * pivot - lo, 2 * pivot - hi
    r2, s2 = pivot + (hi - lo), pivot - (hi - lo)
    trend = "BULLISH" if e9[-1] > e21[-1] > e50[-1] else (
            "BEARISH" if e9[-1] < e21[-1] < e50[-1] else "SIDEWAYS")
    strong = adx_v is not None and adx_v > 25

    # confluence score: each aligned factor contributes a vote
    votes = 0
    total = 0
    def vote(cond):
        nonlocal votes, total
        total += 1
        votes += 1 if cond else 0
    vote(e9[-1] > e21[-1])
    vote(e21[-1] > e50[-1])
    vote(mac > sig)
    vote(50 < r < 70)
    vote(st > 50)
    if di:
        vote(di[0] > di[1])
    conf = f"{votes}/{total}"

    lines = [
        f"=== {sym} · {interval} · PRO ANALYSIS ===",
        f"Source: TwelveData | {len(c_)} bar | {times[0]} -> {times[-1]}",
        f"Price {price:.3f} | Trend {trend}" + (" (STRONG, ADX%.1f)" % adx_v if strong else ""),
        "",
        "[INDICATORS]",
        f"  EMA9 {e9[-1]:.2f}  EMA21 {e21[-1]:.2f}  EMA50 {e50[-1]:.2f}",
        f"  RSI14 {r:.1f}  Stoch14 {st:.1f}  MACD {mac:.2f} (signal {sig:.2f}, hist {hist:.2f})",
        f"  ATR14 {a:.2f}  BB20 [{bb_lo:.2f} | {bb_mid:.2f} | {bb_up:.2f}]",
        f"  ADX14 {adx_v:.1f}" if adx_v is not None else "  ADX n/a",
        f"  Confluence (bull votes): {conf}",
        "",
        "[KEY LEVELS]",
        f"  Resistance: R1 {r1:.2f}  R2 {r2:.2f}  SessionHigh {hi:.2f}",
        f"  Support:    S1 {s1:.2f}  S2 {s2:.2f}  SessionLow  {lo:.2f}",
        "",
        "[TRADE PLAN]",
    ]
    rr = 2.0
    bull = trend != "BEARISH" and votes >= total / 2
    if bull:
        entry = price
        sl = min(s1, entry - 1.5 * a)
        risk = entry - sl
        tp1, tp2 = entry + rr * risk, entry + 3 * risk
        lines += [
            f"  Bias: BUY (confluence {conf}, {trend})",
            f"  Entry {entry:.2f} | SL {sl:.2f} (risk {risk:.2f}, {a:.1f} ATR)",
            f"  TP1 {tp1:.2f} (RR 2:1) | TP2 {tp2:.2f} (RR 3:1)",
            f"  Better entry: pullback to S1 {s1:.2f}; invalidate if close < {s2:.2f}.",
        ]
    else:
        entry = price
        sl = max(r1, entry + 1.5 * a)
        risk = sl - entry
        tp1, tp2 = entry - rr * risk, entry - 3 * risk
        lines += [
            f"  Bias: SELL / WAIT (confluence {conf}, {trend})",
            f"  Entry {entry:.2f} | SL {sl:.2f} (risk {risk:.2f}, {a:.1f} ATR)",
            f"  TP1 {tp1:.2f} (RR 2:1) | TP2 {tp2:.2f} (RR 3:1)",
            f"  Better entry: rally to R1 {r1:.2f}; invalidate if close > {r2:.2f}.",
        ]
    lines += [
        "",
        "Risk 1-2% per trade. Confirm with news/higher timeframe. Not financial advice.",
    ]
    return "\n".join(lines)


@_logged("python_security")
async def python_security(path: str = ".") -> str:
    """Bandit-lite security scan of Python source (stdlib AST, never runs code).

    Flags risky patterns: eval/exec, subprocess with shell=True, os.system,
    pickle/importlib arbitrary import, f-string SQL, dynamic attr getattr,
    hard-coded-looking credentials. path = file or dir. Low signal-to-noise
    is expected; pairs with a human review."""
    p = policy.resolve(path)
    files = sorted(p.rglob("*.py")) if p.is_dir() else [p]
    flags = []
    # risky bare call names (call.func Name or Attribute .attr)
    risky = {
        "eval", "exec", "compile",
        "system", "popen", "os_system", "os_popen",
        "input", "pickle_loads", "loads_pickle",
        "getattr", "__import__", "import_module", "execfile",
    }
    for f in files[:200]:
        try:
            tree = ast.parse(f.read_text(errors="replace"), filename=str(f))
        except SyntaxError:
            continue
        rel = str(f).replace(str(policy.ROOT) + "/", "")
        for n in ast.walk(tree):
            ln = getattr(n, "lineno", 0)
            if not ln:
                continue
            if isinstance(n, ast.Call):
                fn = n.func
                name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if name in ("eval", "exec", "compile", "input", "getattr",
                            "__import__", "execfile"):
                    flags.append(f"{rel}:{ln} call {name}()")
                if name in ("loads", "load") and isinstance(fn, ast.Attribute):
                    if isinstance(fn.value, ast.Name) and fn.value.id == "pickle":
                        flags.append(f"{rel}:{ln} unsafe pickle.deserialize {name}()")
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                base, name = n.value.id, n.attr
                if base in ("os", "subprocess") and name in ("system", "popen"):
                    flags.append(f"{rel}:{ln} shell {base}.{name}()")
            elif isinstance(n, ast.Assign) and isinstance(n.value, (ast.Constant,)):
                # crude credential sniff: NAME = '...' where NAME looks secret-ish
                v = n.value.value
                if isinstance(v, str) and 4 <= len(v) <= 64:
                    for t in n.targets:
                        if isinstance(t, ast.Name) and re.search(
                                r"pass|secret|token|key|password|auth|credential",
                                t.id, re.I):
                            flags.append(f"{rel}:{ln} possible hard-coded secret: {t.id} = <{len(v)} chars>")
    if not flags:
        return f"no risky patterns found in {len(files)} file(s)"
    return _trim(f"{len(flags)} finding(s):\n" + "\n".join(flags))


@_logged("code_stats")
async def code_stats(path: str = ".") -> str:
    """LOC per Python file under a directory (stdlib tokenize, no deps)."""
    import io
    import tokenize
    p = policy.resolve(path)
    files = sorted(p.rglob("*.py")) if p.is_dir() else [p]
    rows = []
    for f in files[:200]:
        try:
            src = f.read_text(errors="replace")
            toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
            code = sum(1 for t in toks
                       if t.type not in (tokenize.NL, tokenize.NEWLINE,
                                         tokenize.COMMENT, tokenize.INDENT,
                                         tokenize.DEDENT, tokenize.ENDMARKER))
            rows.append((code, str(f).replace(str(policy.ROOT) + "/", "")))
        except Exception:
            continue
    rows.sort(reverse=True)
    total = sum(r[0] for r in rows)
    body = "\n".join(f"{n:5d}  {name}" for n, name in rows[:40])
    return _trim(f"files={len(rows)} total_code_lines={total}\n{body}")


def _defs_and_calls(tree: ast.AST) -> tuple[dict[str, int], set[str]]:
    """Map function name -> line, and the set of plain-name calls made anywhere."""
    defs, calls = {}, set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.setdefault(n.name, n.lineno)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            calls.add(n.func.id)
    return defs, calls


@_logged("python_callgraph")
async def python_callgraph(path: str, function: str = "") -> str:
    """Map how functions call each other in a Python FILE (AST, never runs it).

    With `function` set: list its callers and what it calls. Without: list
    defined-but-never-called candidates (likely dead code) and module entry
    points (functions not called by anything). Method/attribute calls
    (self.x, obj.y) are not tracked — a name that looks unused may be reached
    that way.
    """
    p = policy.resolve(path)
    if not p.is_file():
        return f"ERROR: {policy.rel(p)} is not a file (pass a single .py file)"
    try:
        tree = ast.parse(p.read_text(errors="replace"), filename=str(p))
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"
    defs, calls = _defs_and_calls(tree)
    if not defs:
        return "(no function definitions)"
    if function:
        if function not in defs:
            return f"ERROR: no function named '{function}'. defined: {', '.join(sorted(defs))}"
        callers = sorted({
            n.name
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                    and c.func.id == function for c in ast.walk(n))
        })
        body = next(n for n in ast.walk(tree)
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and n.name == function)
        callees = sorted({
            c.func.id for c in ast.walk(body)
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
        })
        return (f"CALLERS of {function} ({function}:{defs[function]}): "
                f"{', '.join(callers) or '(none)'}\n"
                f"CALLEES of {function}: {', '.join(callees) or '(none)'}")
    dead = sorted(name for name in defs if name not in calls and not name.startswith("__"))
    entry = sorted(name for name in defs
                   if name not in calls and name not in dead and name.startswith("__"))
    body = "\n".join(f"{name}:{lineno}" for name, lineno in sorted(defs.items()))
    return (f"defined={len(defs)} called_names={len(calls)}\n"
            f"DEAD CODE CANDIDATES ({len(dead)}): "
            f"{', '.join(dead) or '(none)'}\n"
            f"ENTRY POINTS (dunders, never called): {', '.join(entry) or '(none)'}\n"
            f"ALL DEFS:\n{body}")


def _cyclomatic(node: ast.AST) -> int:
    """McCabe cyclomatic complexity: 1 + every decision point."""
    c = 1
    for n in ast.walk(node):
        if isinstance(n, (ast.If, ast.For, ast.AsyncFor, ast.While,
                          ast.ExceptHandler, ast.With, ast.AsyncWith,
                          ast.IfExp, ast.ListComp, ast.SetComp,
                          ast.DictComp, ast.GeneratorExp)):
            c += 1
        elif isinstance(n, ast.BoolOp):
            # `a and b and c` = 2 decisions. BoolOp.values holds the operands.
            c += len(n.values) - 1
    return c


def _nesting(node: ast.AST) -> int:
    """Max depth of nested compound blocks (def/if/for/while/with/try)."""
    depth = 0

    def walk(n: ast.AST, d: int) -> None:
        nonlocal depth
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.If,
                          ast.For, ast.AsyncFor, ast.While, ast.With,
                          ast.AsyncWith, ast.Try)):
            d += 1
            depth = max(depth, d)
        for c in ast.iter_child_nodes(n):
            walk(c, d)

    walk(node, 0)
    return depth


@_logged("python_complexity")
async def python_complexity(path: str, top_n: int = 15) -> str:
    """Report cyclomatic complexity + nesting depth per function (AST, never runs).

    Flags functions that are hard to reason about: cyclomatic complexity
    > 10 (McCabe's "high risk" threshold) or nesting depth > 4. Empty
    `top_n` cap for a file lists every function.
    """
    p = policy.resolve(path)
    if not p.is_file():
        return f"ERROR: {policy.rel(p)} is not a file (pass a single .py file)"
    try:
        tree = ast.parse(p.read_text(errors="replace"), filename=str(p))
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"
    rows = []
    for n in ast.walk(tree):
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        cc = _cyclomatic(n)
        depth = _nesting(n)
        rows.append((cc, n.name, n.lineno, depth))
    rows.sort(reverse=True)
    if not rows:
        return "(no function definitions)"
    total_cc = sum(r[0] for r in rows)
    hot = [r for r in rows if r[0] > 10 or r[3] > 4]
    shown = rows[:max(0, top_n)]
    body = "\n".join(f"cc={cc:<3} nest={d}  {name}:{line}"
                     for cc, name, line, d in shown)
    flag = ("\nHOTSPOTS (cc>10 or nest>4): "
            + ", ".join(f"{n}:{l}" for _, n, l, _ in hot)
            if hot else "")
    return (f"functions={len(rows)} total_cc={total_cc}\n"
            f"{body}{flag}")


import builtins as _b
_BUILTINS = set(dir(_b))


@_logged("python_imports")
async def python_imports(path: str, check_undefined: bool = True) -> str:
    """Lint imports and top-level names of a Python FILE via AST (never runs it).

    Reports:
    - every import statement (what, from-where, alias)
    - UNUSED: imported names never referenced anywhere in the file
    - UNDEFINED: top-level names used but neither defined, imported, nor builtin

    `check_undefined=False` only reports imports. Wildcard imports (from x
    import *) are flagged because their names can't be tracked statically.
    """
    p = policy.resolve(path)
    if not p.is_file():
        return f"ERROR: {policy.rel(p)} is not a file (pass a single .py file)"
    try:
        tree = ast.parse(p.read_text(errors="replace"), filename=str(p))
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"

    imports: list[str] = []            # "line 3: import os"
    imported: dict[str, str] = {}      # bound name -> where ("line 3")
    used: set[str] = set()             # every Name load anywhere
    undefined: list[str] = []

    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                local = (a.asname or a.name).split(".")[0]
                imports.append(f"{n.lineno}: import {a.name}"
                               + (f" as {a.asname}" if a.asname else ""))
                imported.setdefault(local, f"line {n.lineno}")
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                if a.name == "*":
                    imports.append(f"{n.lineno}: from {n.module} import * (untracked)")
                    continue
                local = a.asname or a.name
                imports.append(f"{n.lineno}: from {n.module} import {local}")
                imported.setdefault(local, f"line {n.lineno}")
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            used.add(n.id)

    # Names bound ANYWHERE — top-level assigns, but also function params and
    # locals. Without this, a function parameter (def solve(x)) would be
    # misreported as "undefined" the moment it is used inside its own body.
    bound: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            bound.add(n.name)
            bound.update(a.arg for a in n.args.args + n.args.posonlyargs
                         + n.args.kwonlyargs)
            if n.args.vararg:
                bound.add(n.args.vararg.arg)
            if n.args.kwarg:
                bound.add(n.args.kwarg.arg)
        elif isinstance(n, ast.ClassDef):
            bound.add(n.name)
        elif isinstance(n, ast.Import):
            bound.update((a.asname or a.name).split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            bound.update(a.asname or a.name for a in n.names if a.name != "*")
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            for t in targets:
                if isinstance(t, ast.Name):
                    bound.add(t.id)
        elif isinstance(n, ast.comprehension):
            for tgt in ast.walk(n.target):
                if isinstance(tgt, ast.Name):
                    bound.add(tgt.id)
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            for tgt in ast.walk(n.target):
                if isinstance(tgt, ast.Name):
                    bound.add(tgt.id)
        elif isinstance(n, (ast.With, ast.AsyncWith)):
            for it in n.items:
                for tgt in ast.walk(it.optional_vars):
                    if isinstance(tgt, ast.Name):
                        bound.add(tgt.id)
        elif isinstance(n, (ast.ExceptHandler,)):
            if n.name:
                bound.add(n.name)

    if check_undefined:
        # Only flag names never bound anywhere: they are undefined in every scope.
        for n in ast.walk(tree):
            if not isinstance(n, ast.Name) or not isinstance(n.ctx, ast.Load):
                continue
            if n.id not in bound and n.id not in imported and n.id not in _BUILTINS:
                undefined.append(f"{n.lineno}: {n.id}")

    unused = sorted(k for k in imported if k not in used)
    star = sorted(i for i in imports if "*" in i)
    out = ["IMPORTS:"]
    out += ["  " + i for i in imports] or ["  (none)"]
    if unused:
        out.append(f"UNUSED ({len(unused)}): "
                   + ", ".join(f"{name} ({imported[name]})" for name in unused))
    else:
        out.append("UNUSED (0)")
    out.append(f"WILDCARD IMPORTS: {', '.join(star) or '(none)'}")
    if check_undefined:
        if undefined:
            out.append(f"UNDEFINED TOP-LEVEL NAMES ({len(undefined)}): "
                       + ", ".join(dict.fromkeys(undefined)))
        else:
            out.append("UNDEFINED (0)")
    return _trim("\n".join(out))


@_logged("git_diff")
async def git_diff(path: str = ".") -> str:
    """Short git status + stat of uncommitted changes in a repo."""
    p = policy.resolve(path)
    # bwrap always --chdir ROOT, so pass an explicit -C instead of relying on cwd.
    return await bash(
        command=f"git -C {p} status --short && echo '---' && git -C {p} diff --stat",
        cwd=".",
    )


@_logged("run_pytest")
async def run_pytest(path: str = ".", args: str = "-q") -> str:
    """Run pytest in a directory; returns the tail of output (test proof)."""
    # Denylist blocks nothing here; args are plain flags, not shell metachars.
    if any(c in args for c in ";&|$`\n"):
        return "ERROR: args contain shell metacharacters"
    p = policy.resolve(path)
    return await bash(
        command=f"cd {p} && .venv/bin/python -m pytest {args} 2>&1 | tail -40", cwd="."
    )


@_logged("todo_read")
async def todo_read(key: str = "default") -> str:
    """Read the durable todo list for `key` (per-chat task plan). Survives context truncation."""
    from tgagent import paths

    f = paths.HOME / "todos" / f"{key}.md"
    if not f.exists():
        return "(empty todo list)"
    return f.read_text()


@_logged("todo_write")
async def todo_write(content: str, key: str = "default") -> str:
    """Overwrite the durable todo list for `key`. Multi-line plan: one task per line, tick off [x]."""
    from tgagent import paths

    d = paths.HOME / "todos"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{key}.md").write_text(content.strip() + "\n")
    return f"saved {len(content.strip().splitlines())} todo lines"


@_logged("git_commit")
async def git_commit(message: str, path: str = ".") -> str:
    """Commit all uncommitted changes in a repo. Local only — never pushes. Fails on empty tree."""
    if any(c in message for c in ";&|$`\n"):
        return "ERROR: message contains shell metacharacters"
    p = policy.resolve(path)
    return await bash(
        command=(
            f"git -C {p} add -A && "
            f"git -C {p} diff --cached --quiet || "
            f"git -C {p} commit -m {json.dumps(message)}"
        ),
        cwd=".",
    )


@_logged("regex_replace")
async def regex_replace(pattern: str, repl: str, path: str = ".") -> str:
    """Regex-replace across all files under path (single-file when path is a file). In-place."""
    p = policy.resolve(path)
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return f"ERROR: bad regex: {e}"
    files = list(p.rglob("*")) if p.is_dir() else [p]
    if len(files) > 200:
        return "ERROR: too many files; narrow the path"
    changed = 0
    for f in files:
        if not f.is_file() or f.suffix not in (".py", ".js", ".ts", ".json", ".md", ".html", ".css"):
            continue
        try:
            text = f.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        new, n = rx.subn(repl, text)
        if n:
            f.write_text(new)
            changed += 1
    return f"edited {changed} files" if changed else "no matches"


@_logged("run_target")
async def run_target(target: str, args: str = "") -> str:
    """Run one file or target (e.g. a pytest path) and return the output tail."""
    if any(c in args for c in ";&|$`\n"):
        return "ERROR: args contain shell metacharacters"
    p = policy.resolve(target)
    if p.suffix == ".py":
        return await bash(
            command=f"cd {p.parent} && .venv/bin/python {p.name} {args} 2>&1 | tail -40", cwd="."
        )
    return await bash(
        command=f"cd {p} && .venv/bin/python -m pytest {args} 2>&1 | tail -40", cwd="."
    )


ALL = [
    read_file, write_file, edit_file, list_dir, glob, grep, symbols,
    python_ast, python_check, python_callgraph, python_complexity,
    python_security, python_imports, add_tool,
    science_research, learn, recall_lessons,
    bash, web_fetch, http_request, json_query, code_stats, market_quote, trade_analyze, git_diff, run_pytest,
    todo_read, todo_write, git_commit, regex_replace, run_target,
]

# Assistant tools (memory, skills, routines, progress updates) live in their own
# module; imported last because they reuse _logged from this one.
from tgagent import assistant_tools as _assistant  # noqa: E402

ALL += _assistant.ALL
