"""Default UI palette constants and command history persistence for `pytae -i`."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

_EXCEL_MAX_ROWS = 1_048_576
_DEFAULT_HISTORY_LIMIT = 10_000
_OUTPUT_TAB = ">"
_TOP_BANNER_STYLE = "\x1b[97;40m"  # crisp white text on black background
_TAB_ACTIVE_STYLE = "\x1b[1;97;40m"  # bold white on black banner (consistent with inactive non-bold)
_HEX_COLOR_RE = re.compile(r"^#?(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


@dataclass(frozen=True)
class _BannerStyles:
    """ANSI style bundle for the top table banner and middle terminal/Variables banner."""

    base: str
    tab_active: str
    tab_target: str
    tab_inactive: str
    title_bold: str


_DEFAULT_BANNER_STYLES = _BannerStyles(
    base=_TOP_BANNER_STYLE,
    tab_active=_TAB_ACTIVE_STYLE,
    tab_target=_TAB_ACTIVE_STYLE,
    tab_inactive=_TOP_BANNER_STYLE,
    title_bold=_TAB_ACTIVE_STYLE,
)


def _parse_hex_color(value: str) -> tuple[str, tuple[int, int, int]] | None:
    """Parse ``#RRGGBB`` or ``#RGB`` into ``('#RRGGBB', (r, g, b))``, or ``None`` if invalid."""
    raw = value.strip()
    if not _HEX_COLOR_RE.match(raw):
        return None
    h = raw.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"#{h.upper()}", (r, g, b)


def _build_banner_styles(
    banner_color: str | None,
    banner_text_color: str | None = None,
) -> _BannerStyles:
    """Build ANSI banner styles for optional hex ``:banner_color`` and ``:banner_text_color``.

    Active and inactive tabs share the exact same background and text color; only bold differs.
    """
    parsed_bg = _parse_hex_color(banner_color) if banner_color else None
    parsed_fg = _parse_hex_color(banner_text_color) if banner_text_color else None
    if parsed_bg is None and parsed_fg is None:
        return _DEFAULT_BANNER_STYLES

    if parsed_bg is not None:
        _, (r, g, b) = parsed_bg
        bg = f"48;2;{r};{g};{b}"
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        is_light_bg = lum >= 140.0
    else:
        bg = "40"
        is_light_bg = False

    if parsed_fg is not None:
        _, (tr, tg, tb) = parsed_fg
        fg = f"38;2;{tr};{tg};{tb}"
    else:
        fg = "30" if is_light_bg else "97"

    regular = f"\x1b[{fg};{bg}m"
    bold = f"\x1b[1;{fg};{bg}m"
    return _BannerStyles(
        base=regular,
        tab_active=bold,
        tab_target=bold,
        tab_inactive=regular,
        title_bold=bold,
    )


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
    block_sel="\x1b[1;30;48;5;250m",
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


def _default_config_path() -> Path:
    base = Path(os.environ.get("PYTAE_HOME", Path.home() / ".pytae"))
    return base / "config.json"


def _load_banner_config(path: Path | None) -> tuple[str | None, str | None]:
    """Load persisted ``(banner_color, banner_text_color)`` hex strings from ``config.json``."""
    if path is None or not path.is_file():
        return None, None
    bg_c: str | None = None
    fg_c: str | None = None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw_bg = data.get("banner_color")
            if isinstance(raw_bg, str):
                parsed = _parse_hex_color(raw_bg)
                if parsed is not None:
                    bg_c = parsed[0]
            raw_fg = data.get("banner_text_color")
            if isinstance(raw_fg, str):
                parsed = _parse_hex_color(raw_fg)
                if parsed is not None:
                    fg_c = parsed[0]
    except Exception:
        pass
    return bg_c, fg_c


def _save_banner_config(
    banner_color: str | None,
    banner_text_color: str | None,
    path: Path | None,
) -> None:
    """Persist ``banner_color`` and ``banner_text_color`` atomically to ``config.json``."""
    if path is None:
        return
    try:
        data: dict[str, object] = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        if banner_color:
            data["banner_color"] = banner_color
        else:
            data.pop("banner_color", None)
        if banner_text_color:
            data["banner_text_color"] = banner_text_color
        else:
            data.pop("banner_text_color", None)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        pass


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
