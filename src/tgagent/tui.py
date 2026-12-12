"""TUI: big gradient banner, status overview, editable settings, tool catalog, MCP.

Everything is Textual + stdlib. Secrets are masked in the display but stored
verbatim on save. Saving preserves every known key so nothing silently resets.
"""

import sys
from pathlib import Path

from tgagent import paths
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import (
    Footer,
    Input,
    Label,
    ListItem,
    ListView,
    Static,
    TabbedContent,
    TabPane,
)

ENV = paths.ENV

# Keys rendered masked; the real value stays in .env.
SECRET_KEYS = {
    "OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN", "AUTH_CODE", "EXA_API_KEY",
    "ANTHROPIC_API_KEY",
}

# (env_key, label) per settings section.
FIELDS = [
    ("Bot Telegram",
     [("TELEGRAM_BOT_TOKEN", "Bot token (BotFather)")]),
    ("Model / LLM",
     [("MODEL", "Model (provider:model)"),
      ("OPENAI_API_KEY", "OpenAI key"),
      ("ANTHROPIC_API_KEY", "Anthropic key"),
      ("OPENAI_BASE_URL", "Base URL (OpenAI-compatible)")]),
    ("Web search",
     [("WEB_SEARCH", "duckduckgo | exa"),
      ("EXA_API_KEY", "Exa key (bila WEB_SEARCH=exa)")]),
    ("Sandbox & akses",
     [("SANDBOX_ROOT", "Folder kerja (sandbox)"),
      ("AUTH_CODE", "Kode akses"),
      ("ALLOWED_USER_IDS", "ID Telegram diizinkan (koma)"),
      ("TIMEZONE", "Zona waktu routine")]),
]

# (name, blurb) per tool section. GENERATED from the live tool registry so the
# catalog can never drift from what the agent can actually call. Static tools
# come from tools.ALL; user-authored tools come from load_dynamic_tools().
def _build_tools() -> list[tuple[str, list[tuple[str, str]]]]:
    from tgagent import tools

    # Priority order for known tools; anything unlisted lands in "Lainnya".
    groups: list[tuple[str, list[str]]] = [
        ("File & shell", ["read_file", "write_file", "edit_file", "list_dir", "glob",
                          "grep", "symbols", "bash", "run_target"]),
        ("Git & testing", ["git_diff", "git_commit", "run_pytest"]),
        ("Web & data", ["web_fetch", "web_search", "http_request", "json_query",
                        "code_stats"]),
        ("Analisis Python (AST)", ["python_ast", "python_check", "python_callgraph",
                                   "python_complexity", "python_imports", "python_security"]),
        ("Metakognisi & pertumbuhan", ["science_research", "learn", "recall_lessons",
                                       "add_tool", "todo_read", "todo_write", "regex_replace"]),
        ("Asisten: memori, skill, routine", ["remember", "forget", "list_memories",
                                             "skill_list", "skill_read", "skill_write",
                                             "routine_add", "routine_list", "routine_delete",
                                             "send_update"]),
        ("Coworker: file, tombol, sub-agent, MCP", ["send_file", "ask_choice", "view_image",
                                                    "read_document", "delegate",
                                                    "browser_screenshot", "mcp_list",
                                                    "mcp_test", "mcp_remove"]),
    ]
    reg: dict[str, str] = {}
    for f in list(tools.ALL) + list(tools.load_dynamic_tools()):
        name = getattr(f, "name", None) or getattr(f, "__name__", None)
        if not name:
            continue
        desc = (getattr(f, "description", None) or (f.__doc__ or "").strip().split("\n")[0])
        reg[name] = desc or name
    # web_search is supplied by the pydantic-ai toolset, not tools.ALL.
    reg.setdefault("web_search", "pencarian web (duckduckgo/exa)")
    known = {n for _, ns in groups for n in ns}
    extra = sorted(n for n in reg if n not in known)
    if extra:
        groups.append(("Lainnya (tool dinamis)", extra))
    out = []
    for title, names in groups:
        items = [(n, reg[n]) for n in names if n in reg]
        if items:
            out.append((title, items))
    return out


TOOLS = _build_tools()

FLAT_FIELDS = [(k, lbl) for _, items in FIELDS for k, lbl in items]


def load_env() -> dict[str, str]:
    out: dict[str, str] = {}
    if ENV.exists():
        for line in ENV.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


FIELD_KEYS = {k for k, _ in FLAT_FIELDS} | {
    "ALLOWED_USER_IDS", "TIMEZONE", "AUTO_LEARN", "SCIENCE_RESEARCH", "FAST_MODE", "GITHUB_USER",
    "ANTHROPIC_API_KEY",
    # MCP tokens are edited in .env by hand; a TUI/wizard save must keep them.
    "GITHUB_MCP_TOKEN", "CLOUDFLARE_MCP_TOKEN", "SUPABASE_MCP_TOKEN",
    "SUPABASE_PROJECT_REF", "NETLIFY_MCP_TOKEN",
}


def save_env(values: dict[str, str], existing: dict[str, str]) -> None:
    # MCP_<NAME>_TOKEN keys come from /mcp add; keep them too.
    filtered = {
        k: v for k, v in {**existing, **values}.items()
        if (k in FIELD_KEYS or (k.startswith("MCP_") and k.endswith("_TOKEN"))) and v
    }
    ENV.write_text("".join(f"{k}={v}\n" for k, v in filtered.items()))


def _mask(value: str) -> str:
    if not value:
        return "(belum diisi)"
    return "•" * min(len(value), 12)


# ---- UI ---------------------------------------------------------------------
# Block font for the big header (5 rows). Only the letters the banner needs.
_FONT = {
    "A": ["▄███▄", "█   █", "█████", "█   █", "█   █"],
    "B": ["████▄", "█   █", "████▄", "█   █", "████▀"],
    "E": ["█████", "█    ", "████ ", "█    ", "█████"],
    "G": ["▄███▄", "█    ", "█  ██", "█   █", "▀███▀"],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "O": ["▄███▄", "█   █", "█   █", "█   █", "▀███▀"],
    "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
    "X": ["█   █", "▀▄ ▄▀", "  █  ", "▄▀ ▀▄", "█   █"],
    " ": ["  ", "  ", "  ", "  ", "  "],
}
# Teal -> blue -> violet, one colour per column band.
_GRADIENT = ["#5eead4", "#45d6d8", "#38bdf8", "#4f9cf9", "#6d83f2", "#8b6cf0", "#a78bfa"]
BANNER_TEXT = "TG AGENT"


def big_text(text: str = BANNER_TEXT) -> list[str]:
    """Render `text` in the 5-row block font (unknown letters become blanks)."""
    rows = ["", "", "", "", ""]
    for ch in text.upper():
        glyph = _FONT.get(ch, _FONT[" "])
        for i in range(5):
            rows[i] += glyph[i] + " "
    return [r.rstrip() for r in rows]


def banner_markup(text: str = BANNER_TEXT):
    """Big banner as a Rich Text with a left-to-right colour gradient."""
    from rich.text import Text

    rows = big_text(text)
    width = max(len(r) for r in rows)
    out = Text()
    for n, row in enumerate(rows):
        for x, ch in enumerate(row):
            colour = _GRADIENT[min(x * len(_GRADIENT) // max(width, 1), len(_GRADIENT) - 1)]
            out.append(ch, style=f"bold {colour}")
        if n < len(rows) - 1:
            out.append("\n")
    return out


def _version() -> str:
    try:
        from importlib.metadata import version

        return version("telegram-agent-box")
    except Exception:
        return "dev"


def config_checks(values: dict[str, str]) -> list[tuple[bool, str, str]]:
    """(ok, label, detail) rows for the overview: what blocks the bot from starting."""
    has_llm = bool(values.get("OPENAI_API_KEY") or values.get("ANTHROPIC_API_KEY"))
    access = values.get("ALLOWED_USER_IDS") or values.get("AUTH_CODE")
    search = values.get("WEB_SEARCH", "duckduckgo")
    return [
        (bool(values.get("TELEGRAM_BOT_TOKEN")), "Bot token", "terisi" if values.get("TELEGRAM_BOT_TOKEN") else "isi dari @BotFather"),
        (has_llm, "API key LLM", values.get("MODEL", "openai:gpt-4o") if has_llm else "isi OpenAI atau Anthropic key"),
        (bool(access), "Akses dibatasi", "ID / kode akses terisi" if access else "kosong: pengirim pertama jadi pemilik"),
        (search != "exa" or bool(values.get("EXA_API_KEY")), "Web search", search),
    ]


def _mcp_rows() -> list[tuple[str, str]]:
    try:
        from tgagent import mcp

        out = []
        for name, entry in mcp.servers().items():
            target = mcp._mask_url(str(entry.get("url") or f"command: {entry.get('command')}"))
            out.append((name, target + ("  · token" if entry.get("headers") or entry.get("env") else "")))
        return out
    except Exception:
        return []


def _skill_count() -> int:
    try:
        return sum(1 for p in paths.SKILLS_DIR.glob("*/SKILL.md"))
    except Exception:
        return 0


class SettingsItem(ListItem):
    def __init__(self, key: str, label: str, value: str) -> None:
        super().__init__(Label(self.render_row(key, label, value)))
        self.key, self.label, self.value = key, label, value

    @staticmethod
    def render_row(key: str, label: str, value: str) -> str:
        shown = _mask(value) if key in SECRET_KEYS else (value or "(belum diisi)")
        return f"{label:<32} {shown}"


class GroupItem(ListItem):
    """Non-editable section header inside a list."""

    def __init__(self, text: str) -> None:
        super().__init__(Static(text.upper(), classes="ghdr"), classes="group", disabled=True)


def _group_header(text: str) -> Static:
    return Static(text.upper(), classes="ghdr")


class AgentApp(App):
    TITLE = "telegram-agent-box"
    # The hidden editor must never take keys typed for the shortcuts.
    AUTO_FOCUS = "Tabs"
    CSS = """
    Screen { background: #0a0e1a; color: #d5dbe6; }
    #header { height: 7; padding: 1 3 1 3; background: #0a0e1a; }
    #banner { width: auto; height: 5; }
    #meta { width: 1fr; height: 5; padding: 0 0 0 4; content-align: left middle; }
    #tagline { color: #8b94ab; padding: 0 3 1 3; height: 2; }
    TabbedContent { height: 1fr; margin: 0 2; }
    Tabs { background: #0a0e1a; }
    Tab { color: #8b94ab; padding: 0 2; }
    Tab.-active { color: #5eead4; text-style: bold; }
    Underline > .underline--bar { color: #5eead4; background: #1e2638; }
    TabPane { padding: 1 1 0 1; }
    .card {
        border: round #26304a; background: #0f1527;
        padding: 0 2; margin: 0 1 1 0; height: auto; width: 1fr;
    }
    .card-title { color: #8b94ab; text-style: bold; }
    .big-num { color: #e8edf7; text-style: bold; }
    #cards { height: auto; }
    #checks { height: auto; }
    .ghdr { color: #5eead4; text-style: bold; padding: 1 0 0 0; }
    ListView { background: #0a0e1a; height: 1fr; scrollbar-size-vertical: 1; }
    ListItem { padding: 0 1; background: #0a0e1a; }
    ListItem.group { padding: 0; }
    ListItem:hover { background: #121a2e; }
    ListView:focus > ListItem.-highlight { background: #1b2b4a; color: #eaf2ff; }
    #editor { display: none; margin: 0 3; border: tall #5eead4; }
    #status { color: #5eead4; padding: 0 3; height: 1; }
    Footer { background: #0f1527; }
    """
    BINDINGS = [
        Binding("q", "quit", "Keluar"),
        Binding("s", "save", "Simpan"),
        Binding("r", "run_bot", "Jalankan bot"),
        Binding("1", "tab('overview')", "Ringkasan", show=False),
        Binding("2", "tab('settings')", "Pengaturan", show=False),
        Binding("3", "tab('tools')", "Tools", show=False),
        Binding("4", "tab('mcp')", "MCP", show=False),
        Binding("escape", "cancel_edit", "Batal edit", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.values = load_env()
        self.original = dict(self.values)
        self.run_requested = False
        self._editing = None

    # -- layout --
    def _meta_text(self):
        from rich.text import Text

        checks = config_checks(self.values)
        ready = all(ok for ok, *_ in checks[:2])
        t = Text()
        t.append(f"v{_version()}\n", style="bold #e8edf7")
        t.append("● siap jalan\n" if ready else "● konfigurasi belum lengkap\n",
                 style="bold #4ade80" if ready else "bold #fbbf24")
        t.append(f"model    {self.values.get('MODEL', 'openai:gpt-4o')}\n", style="#aeb8cc")
        sandbox = self.values.get("SANDBOX_ROOT", str(Path.home() / "tgagent-workspace"))
        t.append(f"sandbox  {sandbox}\n", style="#aeb8cc")
        t.append(f"mcp      {len(_mcp_rows())} konektor", style="#aeb8cc")
        return t

    def compose(self) -> ComposeResult:
        n_tools = sum(len(v) for _, v in TOOLS)
        with Horizontal(id="header"):
            yield Static(banner_markup(), id="banner")
            yield Static(self._meta_text(), id="meta")
        yield Static("Asisten AI di Telegram: memori, skill, routine, file, dan konektor MCP.",
                     id="tagline")
        with TabbedContent(initial="overview"):
            with TabPane("1 Ringkasan", id="overview"):
                with Horizontal(id="cards"):
                    for title, num, sub in [
                        ("TOOLS", str(n_tools), "bawaan + dinamis"),
                        ("MCP", str(len(_mcp_rows())), "konektor"),
                        ("SKILL", str(_skill_count()), "ditulis bot"),
                    ]:
                        with Vertical(classes="card"):
                            yield Static(title, classes="card-title")
                            yield Static(num, classes="big-num")
                            yield Static(sub, classes="card-title")
                yield _group_header("Cek konfigurasi")
                yield Static(self._checks_text(), id="checks")
                yield _group_header("Mulai")
                yield Static("2 buka Pengaturan, Enter untuk edit, s simpan, r jalankan bot.\n"
                             "Di Telegram: /mcp add <nama> <url> <token> untuk konektor baru.",
                             classes="card-title")
            with TabPane("2 Pengaturan", id="settings"):
                items: list[ListItem] = []
                for section, fields in FIELDS:
                    items.append(GroupItem(section))
                    items += [SettingsItem(k, lbl, self.values.get(k, "")) for k, lbl in fields]
                yield ListView(*items, id="settings-list")
            with TabPane(f"3 Tools ({n_tools})", id="tools"):
                titems: list[ListItem] = []
                for title, tools in TOOLS:
                    titems.append(GroupItem(f"{title}  ·  {len(tools)}"))
                    for n, d in tools:
                        titems.append(ListItem(Label(f"{n:<24} {d[:90]}")))
                yield ListView(*titems, id="tools-list")
            with TabPane("4 MCP", id="mcp"):
                rows = _mcp_rows()
                mitems: list[ListItem] = [GroupItem("Konektor terpasang")]
                mitems += [ListItem(Label(f"{n:<16} {t}")) for n, t in rows] or [
                    ListItem(Label("(belum ada konektor)"))]
                mitems.append(GroupItem("Tambah dari Telegram"))
                for line in ["/mcp add notion https://mcp.notion.com/mcp <token>",
                             "/mcp add crm https://crm.example.com/mcp <key> header=X-API-Key",
                             "/mcp test <nama>    /mcp hapus <nama>"]:
                    mitems.append(ListItem(Label(line)))
                yield ListView(*mitems, id="mcp-list")
        yield Input(placeholder="nilai baru, Enter simpan / Esc batal", id="editor", disabled=True)
        yield Static("", id="status")
        yield Footer()

    def _checks_text(self):
        from rich.text import Text

        t = Text()
        for ok, label, detail in config_checks(self.values):
            t.append(" ✓ " if ok else " ✗ ", style="bold #4ade80" if ok else "bold #f87171")
            t.append(f"{label:<18}", style="#e8edf7")
            t.append(f"{detail}\n", style="#8b94ab")
        return t

    def _refresh_summary(self) -> None:
        self.query_one("#meta", Static).update(self._meta_text())
        self.query_one("#checks", Static).update(self._checks_text())

    # -- actions --
    def action_tab(self, tab: str) -> None:
        if self.query_one("#editor", Input).display:
            return
        self.query_one(TabbedContent).active = tab

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item = event.item
        if not isinstance(item, SettingsItem):
            return
        ed = self.query_one("#editor", Input)
        ed.value = item.value
        ed.password = item.key in SECRET_KEYS
        ed.placeholder = f"{item.label}: Enter simpan / Esc batal"
        ed.disabled = False
        ed.display = True
        ed.focus()
        self._editing = item

    def on_input_submitted(self, event: Input.Submitted) -> None:
        item = self._editing
        if item is None:
            return
        self.values[item.key] = event.value
        item.value = event.value
        item.query_one(Label).update(SettingsItem.render_row(item.key, item.label, event.value))
        event.input.display = False
        event.input.disabled = True
        self._editing = None
        self.query_one("#status", Static).update("diubah, tekan s untuk simpan")
        self._refresh_summary()
        self.query_one("#settings-list", ListView).focus()

    def action_cancel_edit(self) -> None:
        ed = self.query_one("#editor", Input)
        if ed.display:
            ed.display = False
            ed.disabled = True
            self._editing = None
            self.query_one("#status", Static).update("")
            self.query_one("#settings-list", ListView).focus()

    def action_save(self) -> None:
        if self.query_one("#editor", Input).display:
            return
        save_env(self.values, self.original)
        self.original = dict(self.values)
        self.query_one("#status", Static).update("✓ tersimpan ke .env, restart bot agar berlaku")

    def action_run_bot(self) -> None:
        if self.query_one("#editor", Input).display:
            return
        self.query_one("#status", Static).update("menjalankan bot… (Ctrl+C untuk keluar)")
        self.run_requested = True
        self.exit()


def run_bot(values: dict[str, str]) -> None:
    import asyncio
    import os

    from tgagent.config import Settings

    os.environ.update({k: v for k, v in values.items() if v})
    try:
        Settings().check()
    except ValueError as e:
        raise SystemExit(f"konfigurasi belum lengkap: {e}")
    from tgagent.bot import main

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "setup":
        from tgagent.setup_wizard import main_setup

        main_setup()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "service":
        from tgagent.setup_wizard import main_service

        main_service()
        return
    if "--bot" in sys.argv:
        run_bot(load_env())
        return
    app = AgentApp()
    app.run()
    if app.run_requested:
        run_bot(app.values)