"""Tandem AI filesystem locations and one-time migration from the old
"AI Agent by MJ" folders. Old folders are copied, never deleted."""
import logging
import os
import shutil
from pathlib import Path

APP_NAME = "TandemAI"
log = logging.getLogger("tandem.paths")

_appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
SETTINGS_DIR = _appdata / APP_NAME
OLD_SETTINGS_DIR = _appdata / "AIAgentMJ"
DATA_DIR = Path.home() / ".tandem_ai"
OLD_DATA_DIR = Path.home() / ".ai_agent_mj"

# Messages produced during migration, shown in the terminal once the UI is up.
migration_notes: list = []


def _migrate(old: Path, new: Path) -> None:
    if old.exists() and not new.exists():
        try:
            shutil.copytree(old, new)
            msg = f"Migrated {old} -> {new} (old folder kept)"
            log.info(msg)
            migration_notes.append(msg)
        except Exception as e:  # never block startup on a failed copy
            msg = f"Migration {old} -> {new} failed: {e}"
            log.warning(msg)
            migration_notes.append(msg)


def ensure_dirs() -> None:
    _migrate(OLD_SETTINGS_DIR, SETTINGS_DIR)
    _migrate(OLD_DATA_DIR, DATA_DIR)
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)


ensure_dirs()
