"""Default UI palette constants and command history persistence for `pytae -i`."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

_EXCEL_MAX_ROWS = 1_048_576
_DEFAULT_HISTORY_LIMIT = 10_000
_OUTPUT_TAB = ">"
_TOP_BANNER_STYLE = "\x1b[97;40m"  # crisp white text on black background
_TAB_ACTIVE_STYLE = "\x1b[1;30;48;5;250m"  # bold black on crisp light-grey pill (matches selected cell/col)


@dataclass(frozen=True)
class _Theme:
    """ANSI color palette for `pytae -i`."""

    name: str
    banner: str
    header: str
    header_sel: str
    dtype: str
    dtype_sel: str
    idx: str
    idx_sel: str
    row_sel: str
    block_sel: str
    rule: str
    ribbon_key: str
    ribbon_lbl: str
    drawer_stats: str
    drawer_text: str
    prompt: str
    notice: str
    error: str


_DEFAULT_THEME = _Theme(
    name="default",
    banner="\x1b[7m",
    header="\x1b[1m",
    header_sel="\x1b[1;30;48;5;250m",
    dtype="\x1b[90m",
    dtype_sel="\x1b[1m",
    idx="\x1b[90m",
    idx_sel="\x1b[1m",
    row_sel="\x1b[1m",
    block_sel="\x1b[37;44m",
    rule="\x1b[90m",
    ribbon_key="\x1b[1m",
    ribbon_lbl="\x1b[0;90m",
    drawer_stats="\x1b[3m",
    drawer_text="\x1b[0m",
    prompt="\x1b[1m",
    notice="\x1b[0m",
    error="\x1b[1;31m",
)


def _history_disabled() -> bool:
    return os.environ.get("PYTAE_NO_HISTORY", "").strip().lower() in ("1", "true", "yes")


def _history_limit() -> int:
    raw = os.environ.get("PYTAE_HISTORY_SIZE", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return _DEFAULT_HISTORY_LIMIT


def _default_history_path() -> Path:
    base = Path(os.environ.get("PYTAE_HOME", Path.home() / ".pytae"))
    return base / "history.json"


def _load_cmd_history(path: Path | None) -> list[str]:
    """Load persisted `:` command history (capped at last `_history_limit()` entries)."""
    limit = _history_limit()
    if path is None or _history_disabled() or limit <= 0 or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        entries = [item for item in data if isinstance(item, str) and item.strip()]
        return entries[-limit:]
    except Exception:
        return []


def _save_cmd_history(history: list[str], path: Path | None) -> None:
    """Persist `:` command history atomically, capped at the last `_history_limit()` entries."""
    limit = _history_limit()
    if path is None or _history_disabled() or limit <= 0:
        return
    try:
        trimmed = [item for item in history if isinstance(item, str) and item.strip()][-limit:]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        pass
