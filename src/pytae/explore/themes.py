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
_TAB_ACTIVE_STYLE = "\x1b[1;97;100m"  # bold bright white on clean grey pill
_DEFAULT_SIDE_PILL_STYLE = "\x1b[1;97;48;2;0;0;0m"  # bold bright white on #000000 black
_HEX_COLOR_RE = re.compile(r"^#?(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


@dataclass(frozen=True)
class _BannerStyles:
    """ANSI style bundle for the top table banner and middle terminal/Items banner."""

    base: str
    tab_active: str
    tab_target: str
    tab_inactive: str
    title_bold: str
    output_active: str = _DEFAULT_SIDE_PILL_STYLE
    browse_active: str = _DEFAULT_SIDE_PILL_STYLE


_DEFAULT_BANNER_STYLES = _BannerStyles(
    base=_TOP_BANNER_STYLE,
    tab_active=_TAB_ACTIVE_STYLE,
    tab_target=_TAB_ACTIVE_STYLE,
    tab_inactive=_TOP_BANNER_STYLE,
    title_bold="\x1b[1;97;40m",
    output_active=_DEFAULT_SIDE_PILL_STYLE,
    browse_active=_DEFAULT_SIDE_PILL_STYLE,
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
    active_table_color: str | None = None,
    output_color: str | None = None,
    browse_color: str | None = None,
) -> _BannerStyles:
    """Build ANSI banner styles for optional hex ``:banner_color``, ``:banner_text_color``, ``:active_table_color``, ``:output_color``, and ``:browse_color``."""
    parsed_bg = _parse_hex_color(banner_color) if banner_color else None
    parsed_fg = _parse_hex_color(banner_text_color) if banner_text_color else None
    parsed_act = _parse_hex_color(active_table_color) if active_table_color else None
    parsed_out = _parse_hex_color(output_color) if output_color else None
    parsed_brw = _parse_hex_color(browse_color) if browse_color else None
    if parsed_bg is None and parsed_fg is None and parsed_act is None and parsed_out is None and parsed_brw is None:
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

    regular = f"\x1b[{fg};{bg}m"
    bold = f"\x1b[1;{fg};{bg}m"
    active_pill = f"\x1b[1;{pill_fg};{pill_bg}m"
    if parsed_out is not None:
        _, (or_, og, ob) = parsed_out
        out_is_light = (0.2126 * or_ + 0.7152 * og + 0.0722 * ob) >= 140.0
        out_fg = fg if parsed_fg is not None else ("30" if out_is_light else "97")
        out_pill = f"\x1b[1;{out_fg};48;2;{or_};{og};{ob}m"
    else:
        out_pill = _DEFAULT_SIDE_PILL_STYLE
    if parsed_brw is not None:
        _, (br, bg_c, bb) = parsed_brw
        brw_is_light = (0.2126 * br + 0.7152 * bg_c + 0.0722 * bb) >= 140.0
        brw_fg = fg if parsed_fg is not None else ("30" if brw_is_light else "97")
        brw_pill = f"\x1b[1;{brw_fg};48;2;{br};{bg_c};{bb}m"
    else:
        brw_pill = _DEFAULT_SIDE_PILL_STYLE
    return _BannerStyles(
        base=regular,
        tab_active=active_pill,
        tab_target=active_pill,
        tab_inactive=regular,
        title_bold=bold,
        output_active=out_pill,
        browse_active=brw_pill,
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
    row_sel="\x1b[1m",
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
    """Load persisted ``(banner_color, banner_text_color, active_table_color, output_color, browse_color)`` from ``config.json``."""
    if path is None or not path.is_file():
        return None, None, None, None, None
    bg_c: str | None = None
    fg_c: str | None = None
    act_c: str | None = None
    out_c: str | None = None
    brw_c: str | None = None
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
            raw_act = data.get("active_table_color")
            if isinstance(raw_act, str):
                parsed = _parse_hex_color(raw_act)
                if parsed is not None:
                    act_c = parsed[0]
            raw_out = data.get("output_color")
            if isinstance(raw_out, str):
                parsed = _parse_hex_color(raw_out)
                if parsed is not None:
                    out_c = parsed[0]
            raw_brw = data.get("browse_color")
            if isinstance(raw_brw, str):
                parsed = _parse_hex_color(raw_brw)
                if parsed is not None:
                    brw_c = parsed[0]
    except Exception:
        pass
    return bg_c, fg_c, act_c, out_c, brw_c


def _save_banner_config(
    banner_color: str | None,
    banner_text_color: str | None,
    active_table_color: str | None,
    path: Path | None,
    output_color: str | None = None,
    browse_color: str | None = None,
) -> None:
    """Persist ``banner_color``, ``banner_text_color``, ``active_table_color``, ``output_color``, and ``browse_color`` atomically."""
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
            ("active_table_color", active_table_color),
            ("output_color", output_color),
            ("browse_color", browse_color),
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
