"""Theme definitions, JSON loading, and command history persistence for `pytae -i`."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

_EXCEL_MAX_ROWS = 1_048_576
_DEFAULT_HISTORY_LIMIT = 10_000
_OUTPUT_TAB = ">"
_TOP_BANNER_STYLE = "\x1b[97;40m"  # crisp white text on black background across all themes


@dataclass(frozen=True)
class _Theme:
    """Full-UI ANSI color palette for `pytae -i`."""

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


_FALLBACK_THEME = _Theme(
    name="default",
    banner="\x1b[7m",
    header="\x1b[1m",
    header_sel="\x1b[1;30;46m",
    dtype="\x1b[90m",
    dtype_sel="\x1b[1;36m",
    idx="\x1b[90m",
    idx_sel="\x1b[1;36m",
    row_sel="\x1b[1m",
    block_sel="\x1b[37;44m",
    rule="\x1b[90m",
    ribbon_key="\x1b[1m",
    ribbon_lbl="\x1b[0;90m",
    drawer_stats="\x1b[3;36m",
    drawer_text="\x1b[36m",
    prompt="\x1b[1;36m",
    notice="\x1b[36m",
    error="\x1b[1;31m",
)


_FG_COLORS: dict[str, str] = {
    "black": "30",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
    "white": "37",
    "gray": "90",
    "grey": "90",
    "bright_black": "90",
    "bright_red": "91",
    "bright_green": "92",
    "bright_yellow": "93",
    "bright_blue": "94",
    "bright_magenta": "95",
    "bright_cyan": "96",
    "bright_white": "97",
}
_BG_COLORS: dict[str, str] = {
    "black": "40",
    "red": "41",
    "green": "42",
    "yellow": "43",
    "blue": "44",
    "magenta": "45",
    "cyan": "46",
    "white": "47",
    "gray": "100",
    "grey": "100",
    "bright_black": "100",
    "bright_red": "101",
    "bright_green": "102",
    "bright_yellow": "103",
    "bright_blue": "104",
    "bright_magenta": "105",
    "bright_cyan": "106",
    "bright_white": "107",
}
_STYLE_MODS: dict[str, str] = {
    "normal": "0",
    "bold": "1",
    "dim": "2",
    "italic": "3",
    "underline": "4",
    "reverse": "7",
}
_THEME_SLOTS: tuple[str, ...] = (
    "banner",
    "header",
    "header_sel",
    "dtype",
    "dtype_sel",
    "idx",
    "idx_sel",
    "row_sel",
    "block_sel",
    "rule",
    "ribbon_key",
    "ribbon_lbl",
    "drawer_stats",
    "drawer_text",
    "prompt",
    "notice",
    "error",
)


def _parse_style(spec: str) -> str:
    """Parse a human-friendly style string (e.g. ``'bold #88c0d0 on #2e3440'``) into an ANSI SGR sequence."""
    s = spec.strip()
    if not s:
        return "\x1b[0m"
    if s.startswith("\x1b["):
        return s
    codes: list[str] = []
    tokens = s.lower().split()
    is_bg = False
    for tok in tokens:
        if tok == "on":
            is_bg = True
            continue
        if not is_bg and tok in _STYLE_MODS:
            codes.append(_STYLE_MODS[tok])
            continue
        if tok.startswith("#") and len(tok) == 7:
            try:
                r = int(tok[1:3], 16)
                g = int(tok[3:5], 16)
                b = int(tok[5:7], 16)
                codes.append(f"{'48' if is_bg else '38'};2;{r};{g};{b}")
                is_bg = False
                continue
            except ValueError:
                pass
        if tok.isdigit() and 0 <= int(tok) <= 255:
            codes.append(f"{'48' if is_bg else '38'};5;{int(tok)}")
            is_bg = False
            continue
        table = _BG_COLORS if is_bg else _FG_COLORS
        if tok in table:
            codes.append(table[tok])
            is_bg = False
    return f"\x1b[{';'.join(codes)}m" if codes else "\x1b[0m"


def _bundled_themes_path() -> Path:
    return Path(__file__).resolve().parent.parent / "themes.json"


def _default_theme_path() -> Path:
    base = Path(os.environ.get("PYTAE_HOME", Path.home() / ".pytae"))
    return base / "theme"


def _custom_themes_path(theme_path: Path | None) -> Path | None:
    if theme_path is None:
        return None
    return theme_path.parent / "themes.json"


def _merge_themes_json(registry: dict[str, _Theme], json_path: Path | None) -> None:
    """Parse a JSON theme file and merge its entries into *registry* in place."""
    if json_path is None or not json_path.is_file():
        return
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return
        for t_name, spec in raw.items():
            if not isinstance(t_name, str) or not isinstance(spec, dict):
                continue
            key = t_name.strip().lower()
            if not key:
                continue
            base_name = str(spec.get("base", "default")).strip().lower()
            base_th = registry.get(base_name, _FALLBACK_THEME)
            kwargs: dict[str, str] = {"name": key}
            for slot in _THEME_SLOTS:
                val = spec.get(slot)
                kwargs[slot] = _parse_style(val) if isinstance(val, str) else getattr(base_th, slot)
            registry[key] = _Theme(**kwargs)
    except Exception:
        pass


def _load_all_themes(theme_path: Path | None) -> dict[str, _Theme]:
    """Return themes from bundled ``pytae/themes.json`` overlaid with user ``~/.pytae/themes.json``."""
    all_themes: dict[str, _Theme] = {"default": _FALLBACK_THEME}
    _merge_themes_json(all_themes, _bundled_themes_path())
    _merge_themes_json(all_themes, _custom_themes_path(theme_path))
    return all_themes


_THEMES: dict[str, _Theme] = _load_all_themes(None)


def _init_custom_themes_file(theme_path: Path | None) -> Path:
    """Copy bundled ``themes.json`` into ``~/.pytae/themes.json`` so users can edit or add themes."""
    target = _custom_themes_path(theme_path) or (_default_theme_path().parent / "themes.json")
    if not target.is_file():
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            bundled = _bundled_themes_path()
            if bundled.is_file():
                target.write_text(bundled.read_text(encoding="utf-8"), encoding="utf-8")
            else:
                target.write_text("{}\n", encoding="utf-8")
        except Exception:
            pass
    return target


def _load_theme(path: Path | None, all_themes: dict[str, _Theme] | None = None) -> _Theme:
    """Load persisted UI theme name from disk, falling back to ``default``."""
    registry = all_themes if all_themes is not None else _load_all_themes(path)
    if path is not None and path.is_file():
        try:
            name = path.read_text(encoding="utf-8").strip().lower()
            if name in registry:
                return registry[name]
        except Exception:
            pass
    return registry.get("default", _THEMES["default"])


def _save_theme(name: str, path: Path | None) -> None:
    """Persist selected UI theme name atomically."""
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".tmp")
        tmp_path.write_text(f"{name}\n", encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        pass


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


