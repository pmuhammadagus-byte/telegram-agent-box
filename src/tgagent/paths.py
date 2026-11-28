"""Where runtime state lives. Override with TGAGENT_HOME."""

import os
from pathlib import Path

HOME = Path(os.getenv("TGAGENT_HOME", str(Path.home() / ".tgagent"))).expanduser()
ENV = HOME / ".env"
DB = HOME / "store.db"
AUDIT = HOME / "audit.log"

HOME.mkdir(parents=True, exist_ok=True)
