"""Default UI palette constants and command history persistence for `pytae -i`."""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

_EXCEL_MAX_ROWS = 1_048_576
_DEFAULT_HISTORY_LIMIT = 10_000
_MAX_RECENT_SESSIONS = 20
_OUTPUT_TAB = ">"
_DEFAULT_BANNER_COLOR = "#2F3E46"
_DEFAULT_BANNER_TEXT_COLOR = "#F4F6F5"
_DEFAULT_ACTIVE_COLOR = "#00B050"
_DEFAULT_TAB_BANNER_COLOR = "#E6EAE8"
_DEFAULT_ACTIVE_TAB_COLOR = "#52796F"

_TOP_BANNER_STYLE = "\x1b[38;2;244;246;245;48;2;47;62;70m"        # Forest & Slate base (#F4F6F5 on #2F3E46)
_BANNER_ACTIVE_STYLE = "\x1b[1;38;2;244;246;245;48;2;0;176;80m"    # Emerald active banner (#00B050)
_TAB_ACTIVE_STYLE = "\x1b[1;38;2;244;246;245;48;2;82;121;111m"    # Muted sage active tab pill (#52796F)
_HEX_COLOR_RE = re.compile(r"^#?(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


_DEFAULT_TAB_BANNER_STYLE = "\x1b[30;48;2;230;234;232m"           # Mist grey tab row (#E6EAE8)
_DEFAULT_TAB_BOLD_STYLE = "\x1b[1;30;48;2;230;234;232m"


@dataclass(frozen=True)
class _BannerStyles:
    """ANSI style bundle for the top table banner, tab row, and bottom terminal/Session banner."""

    base: str
    banner_active: str
    tab_base: str
    tab_active: str
    tab_target: str
    tab_inactive: str
    title_bold: str


_DEFAULT_BANNER_STYLES = _BannerStyles(
    base=_TOP_BANNER_STYLE,
    banner_active=_BANNER_ACTIVE_STYLE,
    tab_base=_DEFAULT_TAB_BANNER_STYLE,
    tab_active=_TAB_ACTIVE_STYLE,
    tab_target=_TAB_ACTIVE_STYLE,
    tab_inactive=_DEFAULT_TAB_BANNER_STYLE,
    title_bold=_DEFAULT_TAB_BOLD_STYLE,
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
    active_color: str | None = None,
    active_tab_color: str | None = None,
    tab_banner_color: str | None = None,
) -> _BannerStyles:
    """Build ANSI banner styles for ``:banner_color``, ``:banner_text_color``, ``:active_color``, ``:active_tab_color``, and ``:tab_banner_color``."""
    parsed_bg = _parse_hex_color(banner_color or _DEFAULT_BANNER_COLOR)
    parsed_fg = (
        _parse_hex_color(banner_text_color)
        if banner_text_color
        else (_parse_hex_color(_DEFAULT_BANNER_TEXT_COLOR) if banner_color is None else None)
    )
    parsed_act = _parse_hex_color(active_color or _DEFAULT_ACTIVE_COLOR)
    parsed_tab = _parse_hex_color(active_tab_color or _DEFAULT_ACTIVE_TAB_COLOR)
    parsed_tbg = _parse_hex_color(tab_banner_color or _DEFAULT_TAB_BANNER_COLOR)
    if (
        banner_color is None
        and banner_text_color is None
        and active_color is None
        and active_tab_color is None
        and tab_banner_color is None
    ):
        return _DEFAULT_BANNER_STYLES

    if parsed_bg is not None:
        _, (r, g, b) = parsed_bg
        bg = f"48;2;{r};{g};{b}"
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        is_light_bg = lum >= 140.0
    else:
        r, g, b = 0, 0, 0
        bg = "40"
        lum = 0.0
        is_light_bg = False

    if parsed_fg is not None:
        _, (tr, tg, tb) = parsed_fg
        fg = f"38;2;{tr};{tg};{tb}"
        fg_is_light = (0.2126 * tr + 0.7152 * tg + 0.0722 * tb) >= 128.0
    else:
        fg = "30" if is_light_bg else "97"
        fg_is_light = not is_light_bg

    if parsed_act is not None:
        _, (ar, ag, ab) = parsed_act
        pill_bg = f"48;2;{ar};{ag};{ab}"
        act_is_light = (0.2126 * ar + 0.7152 * ag + 0.0722 * ab) >= 140.0
        pill_fg = fg if parsed_fg is not None else ("30" if act_is_light else "97")
    elif parsed_bg is not None:
        if parsed_fg is None:
            if is_light_bg:
                pr, pg, pb = int(r * 0.6), int(g * 0.6), int(b * 0.6)
            else:
                pr = min(255, int(r + (255 - r) * 0.28))
                pg = min(255, int(g + (255 - g) * 0.28))
                pb = min(255, int(b + (255 - b) * 0.28))
            pill_fg = "97"
        else:
            if fg_is_light:
                if lum >= 50.0:
                    pr, pg, pb = int(r * 0.6), int(g * 0.6), int(b * 0.6)
                else:
                    pr = min(255, int(r + (255 - r) * 0.28))
                    pg = min(255, int(g + (255 - g) * 0.28))
                    pb = min(255, int(b + (255 - b) * 0.28))
            else:
                if lum <= 220.0:
                    pr = min(255, int(r + (255 - r) * 0.35))
                    pg = min(255, int(g + (255 - g) * 0.35))
                    pb = min(255, int(b + (255 - b) * 0.35))
                else:
                    pr, pg, pb = int(r * 0.78), int(g * 0.78), int(b * 0.78)
            pill_fg = fg
        pill_bg = f"48;2;{pr};{pg};{pb}"
    else:
        pill_bg = "100"
        pill_fg = fg

    if parsed_tab is not None:
        _, (tr2, tg2, tb2) = parsed_tab
        tab_bg = f"48;2;{tr2};{tg2};{tb2}"
        tab_is_light = (0.2126 * tr2 + 0.7152 * tg2 + 0.0722 * tb2) >= 140.0
        tab_fg = fg if parsed_fg is not None else ("30" if tab_is_light else "97")
    else:
        tab_bg = "100"
        tab_fg = fg

    if parsed_tbg is not None:
        _, (br, bg_g, bb) = parsed_tbg
        t_bg = f"48;2;{br};{bg_g};{bb}"
        t_is_light = (0.2126 * br + 0.7152 * bg_g + 0.0722 * bb) >= 140.0
        t_fg = "30" if t_is_light else "97"
        tab_base = f"\x1b[{t_fg};{t_bg}m"
        tab_bold = f"\x1b[1;{t_fg};{t_bg}m"
    else:
        tab_base = _DEFAULT_TAB_BANNER_STYLE
        tab_bold = _DEFAULT_TAB_BOLD_STYLE

    regular = f"\x1b[{fg};{bg}m"
    active_banner = f"\x1b[1;{pill_fg};{pill_bg}m"
    active_tab = f"\x1b[1;{tab_fg};{tab_bg}m"
    return _BannerStyles(
        base=regular,
        banner_active=active_banner,
        tab_base=tab_base,
        tab_active=active_tab,
        tab_target=active_tab,
        tab_inactive=tab_base,
        title_bold=tab_bold,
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
    header_sel="\x1b[30;48;5;250m",
    dtype="\x1b[90m",
    dtype_sel="\x1b[0m",
    idx="\x1b[90m",
    idx_sel="\x1b[1m",
    row_sel="\x1b[1;30;48;2;242;242;242m" if sys.platform == "win32" else "\x1b[1m",
    block_sel="\x1b[30;48;5;250m",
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


def _load_banner_config(
    path: Path | None,
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """Load persisted ``(banner_color, banner_text_color, active_color, active_tab_color, tab_banner_color)`` from ``config.json``."""
    if path is None or not path.is_file():
        return None, None, None, None, None
    bg_c: str | None = None
    fg_c: str | None = None
    act_c: str | None = None
    tab_c: str | None = None
    tbg_c: str | None = None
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
            raw_act = data.get("active_color")
            if isinstance(raw_act, str):
                parsed = _parse_hex_color(raw_act)
                if parsed is not None:
                    act_c = parsed[0]
            raw_tab = data.get("active_tab_color")
            if isinstance(raw_tab, str):
                parsed = _parse_hex_color(raw_tab)
                if parsed is not None:
                    tab_c = parsed[0]
            raw_tbg = data.get("tab_banner_color")
            if isinstance(raw_tbg, str):
                parsed = _parse_hex_color(raw_tbg)
                if parsed is not None:
                    tbg_c = parsed[0]
    except Exception:
        pass
    return bg_c, fg_c, act_c, tab_c, tbg_c


def _save_banner_config(
    banner_color: str | None,
    banner_text_color: str | None,
    active_color: str | None,
    path: Path | None,
    active_tab_color: str | None = None,
    tab_banner_color: str | None = None,
) -> None:
    """Persist banner colors atomically."""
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
        for k_cfg, v_cfg in (
            ("banner_color", banner_color),
            ("banner_text_color", banner_text_color),
            ("active_color", active_color),
            ("active_tab_color", active_tab_color),
            ("tab_banner_color", tab_banner_color),
        ):
            if v_cfg:
                data[k_cfg] = v_cfg
            else:
                data.pop(k_cfg, None)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        pass


def _load_terminal_mode(path: Path | None) -> bool:
    """Return True for ``shell`` (default) or False for ``pytae`` from ``config.json``."""
    if path is None or not path.is_file():
        return True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("terminal_mode") == "pytae":
            return False
    except Exception:
        pass
    return True


def _save_terminal_mode(is_shell: bool, path: Path | None) -> None:
    """Persist ``terminal_mode`` (``'shell'`` or ``'pytae'``) atomically in ``config.json``."""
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
        data["terminal_mode"] = "shell" if is_shell else "pytae"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        pass


def _load_recent_sessions(path: Path | None) -> list[str]:
    """Load up to ``_MAX_RECENT_SESSIONS`` recent ``*.pytae.json`` absolute paths from ``config.json``."""
    if path is None or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw = data.get("recent_sessions")
            if isinstance(raw, list):
                return [p for p in raw if isinstance(p, str) and p.strip()][:_MAX_RECENT_SESSIONS]
    except Exception:
        pass
    return []


def _record_recent_session(session_path: Path | str, path: Path | None) -> None:
    """Prepend *session_path* (absolute, deduped, capped at 20) to ``recent_sessions`` in ``config.json``."""
    if path is None:
        return
    try:
        resolved = str(Path(session_path).expanduser().resolve())
        data: dict[str, object] = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        existing = data.get("recent_sessions")
        prev = [p for p in existing if isinstance(p, str) and p.strip() and p != resolved] if isinstance(existing, list) else []
        data["recent_sessions"] = [resolved, *prev][:_MAX_RECENT_SESSIONS]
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
