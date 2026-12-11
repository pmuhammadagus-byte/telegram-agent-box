"""Splash TUI: branded header, grouped editable settings, grouped tool catalog.

Everything is Textual + stdlib. Secrets are masked in the display but stored
verbatim on save. Saving preserves every known key so nothing silently resets.
"""

import sys
from pathlib import Path

from tgagent import paths
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, Label, ListItem, ListView, Static

ENV = paths.ENV

# Keys rendered masked; the real value stays in .env.
SECRET_KEYS = {
    "OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN", "AUTH_CODE", "EXA_API_KEY",
    "TWELVEDATA_API_KEY", "GOLDIO_API_KEY", "ANTHROPIC_API_KEY",
}

# (env_key, label) per settings section.
FIELDS = [
    ("Robot",
     [("TELEGRAM_BOT_TOKEN", "Bot token (BotFather)")]),
    ("Model / LLM",
     [("MODEL", "Model (provider:model)"),
      ("OPENAI_API_KEY", "OpenAI key"),
      ("OPENAI_BASE_URL", "Base URL (OpenAI-compatible)")]),
    ("Web search",
     [("WEB_SEARCH", "duckduckgo | exa"),
      ("EXA_API_KEY", "Exa key (bila WEB_SEARCH=exa)")]),
    ("Market data",
     [("MARKET_API", "twelvedata | goldio"),
      ("TWELVEDATA_API_KEY", "Twelvedata key"),
      ("GOLDIO_API_KEY", "Goldio key")]),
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
                        "code_stats", "market_quote"]),
        ("Analisis Python (AST)", ["python_ast", "python_check", "python_callgraph",
                                   "python_complexity", "python_imports", "python_security"]),
        ("Metakognisi & pertumbuhan", ["science_research", "learn", "recall_lessons",
                                       "add_tool", "todo_read", "todo_write", "regex_replace"]),
        ("Asisten: memori, skill, routine", ["remember", "forget", "list_memories",
                                             "skill_list", "skill_read", "skill_write",
                                             "routine_add", "routine_list", "routine_delete",
                                             "send_update"]),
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
    filtered = {k: v for k, v in {**existing, **values}.items() if k in FIELD_KEYS and v}
    ENV.write_text("".join(f"{k}={v}\n" for k, v in filtered.items()))


def _mask(value: str) -> str:
    if not value:
        return "(belum diisi)"
    return "•" * min(len(value), 12)


class SettingsItem(ListItem):
    def __init__(self, key: str, label: str, value: str) -> None:
        shown = _mask(value) if key in SECRET_KEYS else (value or "(belum diisi)")
        super().__init__(Label(f"{label:<30} {shown}"))
        self.key, self.label, self.value = key, label, value


def _group_header(text: str) -> Static:
    return Static(f"▍ {text.upper()}", classes="ghdr")


class AgentApp(App):
    TITLE = "Telegram Agent — Engineering Bot"
    CSS = """
    Screen { background: #0b1020; color: #d5dbe6; }
    #banner { background: #16213b; padding: 1 3; height: 3; }
    #brand { color: #7ee7c1; text-style: bold; width: 20; }
    #sub { color: #8b94ab; width: 1fr; }
    #main { height: 1fr; }
    #settings-panel {
        height: 2fr; width: 1fr;
        padding: 0 1;
        border: round #2f3b57;
        margin: 0 1 1 1;
    }
    #tools-panel {
        height: 3fr; width: 1fr;
        padding: 0 1;
        border: round #2f3b57;
        margin: 0 1;
    }
    #settings-list, #tools-list { height: 1fr; }
    .ghdr { color: #7ee7c1; text-style: bold; padding: 1 1 0 1; }
    .ghdr2 { color: #aeb8cc; text-style: italic; padding: 1 1 0 1; }
    .tool-item { height: auto; padding: 0 1; }
    .tool-item Label { width: 1fr; }
    ListView { scrollbar-size-vertical: 1; }
    ListItem { padding: 0 1; }
    ListItem:hover { background: #16213b; }
    ListView:focus ListItem.--highlight { background: #1f3a5f; color: #eaf2ff; }
    #editor { display: none; margin: 1 3; }
    #status { color: #7ee7c1; padding: 0 3; height: 1; }
    #hint { color: #5b6577; padding: 0 3 1 3; height: 1; }
    """
    BINDINGS = [
        Binding("q", "quit", "Keluar"),
        Binding("s", "save", "Simpan"),
        Binding("r", "run_bot", "Jalankan bot"),
        Binding("escape", "cancel_edit", "Batal edit", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.values = load_env()
        self.original = dict(self.values)
        self.run_requested = False

    def compose(self) -> ComposeResult:
        sandbox = self.values.get("SANDBOX_ROOT", str(Path.home() / "tgagent-workspace"))
        with Vertical():
            with Horizontal(id="banner"):
                yield Static("TELEGRAM AGENT", id="brand")
                yield Static("  ·  ENGINEERING BOT  ·  PYTHON TOOLS  ·  sandbox: " + sandbox, id="sub")

            with Vertical(id="main"):
                with Vertical(id="settings-panel"):
                    yield _group_header("SETTINGS")
                    yield ListView(
                        *[SettingsItem(k, lbl, self.values.get(k, "")) for k, lbl in FLAT_FIELDS],
                        id="settings-list",
                    )
                with Vertical(id="tools-panel"):
                    yield _group_header(f"TOOL CATALOG  ·  {sum(len(v) for _, v in TOOLS)} tools")
                    items: list[ListItem] = []
                    for title, tools in TOOLS:
                        items.append(ListItem(Static(title, classes="ghdr2"), classes="tool-item"))
                        for n, d in tools:
                            items.append(ListItem(Label(f"{n:<26} {d}"), classes="tool-item"))
                    yield ListView(*items, id="tools-list")

            yield Input(placeholder="nilai baru, Enter simpan / Esc batal", id="editor")
            yield Static("", id="status")
            yield Static("s simpan   r jalankan bot   esc batal   q keluar", id="hint")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item = event.item
        if not isinstance(item, SettingsItem):
            return
        ed = self.query_one("#editor", Input)
        ed.value = item.value
        ed.display = True
        ed.focus()
        self._editing = item

    def on_input_submitted(self, event: Input.Submitted) -> None:
        item = getattr(self, "_editing", None)
        if item is None:
            return
        self.values[item.key] = event.value
        item.value = event.value
        shown = _mask(event.value) if item.key in SECRET_KEYS else (event.value or "(belum diisi)")
        item.query_one(Label).update(f"{item.label:<30} {shown}")
        event.input.display = False
        self._editing = None
        self.query_one("#status", Static).update("")

    def action_cancel_edit(self) -> None:
        ed = self.query_one("#editor", Input)
        if ed.display:
            ed.display = False
            self._editing = None
            self.query_one("#status", Static).update("")

    def action_save(self) -> None:
        save_env(self.values, self.original)
        self.original = dict(self.values)
        self.query_one("#status", Static).update("✓ tersimpan ke .env — restart untuk berlaku")

    def action_run_bot(self) -> None:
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