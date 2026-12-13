"""Terminal-native interactive data explorer for pytae datasets."""

from __future__ import annotations

import ast
import contextlib
import gc
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl

_EXCEL_MAX_ROWS = 1_048_576
_DEFAULT_HISTORY_LIMIT = 10_000
_OUTPUT_TAB = "[output]"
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
    return Path(__file__).with_name("themes.json")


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


def _format_mem_size(n_bytes: int) -> str:
    """Format byte size compactly (e.g. '18.2 KB', '4.1 MB')."""
    if n_bytes < 1024:
        return f"{n_bytes} B"
    if n_bytes < 1024 * 1024:
        return f"{n_bytes / 1024:.1f} KB"
    if n_bytes < 1024 * 1024 * 1024:
        return f"{n_bytes / (1024 * 1024):.1f} MB"
    return f"{n_bytes / (1024 * 1024 * 1024):.2f} GB"


def _df_to_tsv(df: pl.DataFrame, *, include_header: bool) -> str:
    """Serialize a Polars DataFrame to tab-separated text using Polars' native Rust writer."""
    return df.write_csv(separator="\t", include_header=include_header, null_value="").rstrip("\r\n")


def _format_cell_display(
    val: Any,
    *,
    fmt_commas: bool = False,
    rate_mode: str | None = None,
    scale_mode: str | None = None,
    decimals: int | None = None,
    str_mode: str | None = None,
    null_as_empty: bool = False,
) -> str:
    """Format a single cell value for grid display or WYSIWYG copy (numeric & string formats)."""
    if val is None:
        return "" if null_as_empty else "null"
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, str) and str_mode is not None:
        cleaned = val.strip()
        if str_mode == "upper":
            return cleaned.upper()
        if str_mode == "lower":
            return cleaned.lower()
        if str_mode == "proper":
            return cleaned.title()
        return cleaned
    if isinstance(val, (int, float, Decimal)):
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            return str(val)
        if rate_mode == "pct":
            dp = 2 if decimals is None else decimals
            comma = "," if fmt_commas else ""
            return f"{float(val) * 100:{comma}.{dp}f}%"
        if rate_mode == "bps":
            dp = 2 if decimals is None else decimals
            comma = "," if fmt_commas else ""
            return f"{float(val) * 10_000:{comma}.{dp}f} bps"
        if scale_mode in ("K", "M", "B"):
            div = {"K": 1e3, "M": 1e6, "B": 1e9}[scale_mode]
            dp = 2 if decimals is None else decimals
            comma = "," if fmt_commas else ""
            return f"{float(val) / div:{comma}.{dp}f}{scale_mode}"
        if decimals is not None:
            comma = "," if fmt_commas else ""
            return f"{float(val):{comma}.{decimals}f}"
        if fmt_commas:
            if isinstance(val, int):
                return f"{val:,}"
            return f"{val:,.2f}"
    return str(val)


def _apply_display_format_for_copy(
    df: pl.DataFrame,
    fmt_comma_cols: set[str],
    fmt_rate_cols: dict[str, str],
    fmt_scale_cols: dict[str, str],
    fmt_dec_cols: dict[str, int],
    fmt_str_cols: dict[str, str],
) -> pl.DataFrame:
    """Apply active per-column display formats to *df* before TSV copy (no-op fast path if unformatted)."""
    affected = [
        c
        for c in df.columns
        if c in fmt_comma_cols
        or c in fmt_rate_cols
        or c in fmt_scale_cols
        or c in fmt_dec_cols
        or c in fmt_str_cols
    ]
    if not affected:
        return df
    new_cols: list[pl.Series] = []
    for c in affected:
        use_comma = c in fmt_comma_cols
        r_mode = fmt_rate_cols.get(c)
        s_mode = fmt_scale_cols.get(c)
        dec = fmt_dec_cols.get(c)
        st_mode = fmt_str_cols.get(c)
        vals = [
            _format_cell_display(
                v,
                fmt_commas=use_comma,
                rate_mode=r_mode,
                scale_mode=s_mode,
                decimals=dec,
                str_mode=st_mode,
                null_as_empty=True,
            )
            for v in df[c].to_list()
        ]
        new_cols.append(pl.Series(c, vals, dtype=pl.String))
    return df.with_columns(new_cols)


def _selection_math_summary(
    df: pl.DataFrame,
    r0: int,
    r1: int,
    c0: int,
    c1: int,
) -> str:
    """Compute compact Excel-style Count / Sum / Avg for a selected cell rectangle."""
    n_r = r1 - r0 + 1
    n_c = c1 - c0 + 1
    if n_r * n_c > 100_000:
        return ""
    cols = df.columns[c0 : c1 + 1]
    sub = df.slice(r0, n_r).select(cols)
    num_cnt = 0
    num_sum = 0.0
    for cn in cols:
        if sub.schema[cn].is_numeric():
            s = sub[cn].cast(pl.Float64)
            s = s.filter(s.is_not_null() & s.is_not_nan())
            cnt_c = len(s)
            if cnt_c > 0:
                num_cnt += cnt_c
                s_sum = s.sum()
                if isinstance(s_sum, (int, float)):
                    num_sum += float(s_sum)
    if num_cnt > 0:
        avg_v = num_sum / num_cnt
        sum_txt = f"{int(num_sum):,}" if num_sum.is_integer() else f"{num_sum:,.2f}"
        avg_txt = f"{int(avg_v):,}" if avg_v.is_integer() else f"{avg_v:,.2f}"
        return f" (Count: {num_cnt:,}, Sum: {sum_txt}, Avg: {avg_txt})"
    non_null = sum(int(sub[cn].len() - sub[cn].null_count()) for cn in cols)
    return f" (Count: {non_null:,})"


def _format_column_stats(df: pl.DataFrame, col_name: str) -> list[str]:
    """Compute concise summary statistics lines for a single Polars column."""
    s = df[col_name]
    dtype = s.dtype
    n_total = len(s)
    n_null = int(s.null_count())
    if dtype.is_float():
        n_null += int(s.is_nan().sum())
    null_pct = (100.0 * n_null / n_total) if n_total > 0 else 0.0
    n_unique = int(s.n_unique())

    lines = [
        f" Column Stats :: '{col_name}' ({dtype})",
        f" Rows: {n_total:,}  |  Nulls: {n_null:,} ({null_pct:.1f}%)  |  Unique: {n_unique:,}",
    ]

    if dtype.is_numeric() and n_total > n_null:
        try:
            min_v = s.min()
            max_v = s.max()
            mean_v = s.mean()
            med_v = s.median()
            std_v = s.std()
            fmt = lambda v: "null" if v is None else (f"{v:,.4g}" if isinstance(v, float) else f"{v:,}")
            lines.append(
                f" Min: {fmt(min_v)}  |  Mean: {fmt(mean_v)}  |  Median: {fmt(med_v)}  |  Std: {fmt(std_v)}  |  Max: {fmt(max_v)}"
            )
        except Exception:
            pass
    elif n_total > 0:
        try:
            vc = (
                df.select(pl.col(col_name))
                .group_by(col_name)
                .agg(pl.len().alias("_n"))
                .sort("_n", descending=True)
                .head(5)
            )
            top_parts = []
            for val, cnt in vc.iter_rows():
                label = "null" if val is None else repr(str(val))
                top_parts.append(f"{label}: {cnt:,}")
            if top_parts:
                lines.append(" Top values: " + "  |  ".join(top_parts))
        except Exception:
            pass

    lines.append(" [Press i / Esc / Enter to close stats]")
    return lines


def _default_clipboard_copy(text: str) -> bool:
    """Copy *text* to the system clipboard; returns True on success."""
    try:
        from pytae.cli_run import _copy_to_clipboard

        _copy_to_clipboard(text)
        return True
    except Exception:
        return False


def _cursor_line_col(buf: str, cursor: int) -> tuple[list[str], int, int]:
    """Return ``(lines, line_idx, col_idx)`` for *cursor* inside multi-line *buf*."""
    cursor = max(0, min(cursor, len(buf)))
    lines = buf.split("\n")
    pos = 0
    for idx, line in enumerate(lines):
        end = pos + len(line)
        if cursor <= end:
            return lines, idx, cursor - pos
        pos = end + 1  # +1 for '\n'
    return lines, len(lines) - 1, len(lines[-1])


def _line_col_to_cursor(lines: list[str], line_idx: int, col_idx: int) -> int:
    """Convert ``(line_idx, col_idx)`` back into a flat character offset."""
    line_idx = max(0, min(line_idx, len(lines) - 1))
    col_idx = max(0, min(col_idx, len(lines[line_idx])))
    return sum(len(lines[i]) + 1 for i in range(line_idx)) + col_idx


def _run_shell_cmd(raw_cmd: str) -> tuple[list[str], str]:
    """Run a `!shell` command inside `-explore`; returns ``(overlay_lines, notice_msg)``."""
    cmd = raw_cmd.lstrip("!").strip()
    if not cmd:
        return [], "Empty shell command"
    if cmd == "cd" or cmd.startswith("cd "):
        from pytae.cli_parsing import resolve_input_path

        target = cmd[2:].strip() or "~"
        target_path = resolve_input_path(target.strip("\"'"))
        os.chdir(target_path)
        return [], f"cwd: {os.getcwd()}"
    proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=15)
    combined = (proc.stdout or "") + (proc.stderr or "")
    lines = [ln.rstrip() for ln in combined.splitlines() if ln.rstrip()]
    if not lines:
        return [], f"!{cmd} (exit {proc.returncode})"
    if len(lines) == 1:
        return [], lines[0]
    overlay = [f" !{cmd} (exit {proc.returncode})"]
    overlay.extend(f" {ln}" for ln in lines[:12])
    if len(lines) > 12:
        overlay.append(f" ... ({len(lines) - 12} more lines)")
    overlay.append(" [Press Esc / Enter to close output]")
    return overlay, ""


def _flatten_pipeline_cmd(cmd: str) -> str:
    """Collapse a multi-line pipeline command (and optional trailing '\\') into a single CLI string."""
    return " ".join(line.rstrip("\\").strip() for line in cmd.splitlines() if line.strip())


_TAB_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$")
_SGR_MOUSE_RE = re.compile(r"^\[<(\d+);(\d+);(\d+)([Mm])$")
_CLI_FLAGS_FOR_COMPLETION: tuple[str, ...] = (
    "-agg", "-alias", "-arrange", "-assert", "-bar", "-by", "-clean_columns",
    "-cols", "-complete", "-concat", "-corr", "-count", "-describe", "-diff",
    "-distinct", "-dropna", "-dtype", "-dups", "-explode", "-facet", "-fillna",
    "-filter", "-freq", "-glimpse", "-head", "-hist", "-join", "-long", "-mask",
    "-meta", "-mutate", "-nulls", "-o", "-outliers", "-pivot", "-plot", "-rename",
    "-sample", "-scatter", "-schema", "-select", "-set", "-shape", "-sql",
    "-tail", "-unmask", "-wide",
)


def _complete_cmd_token(
    buf: str,
    cursor: int,
    col_names: list[str],
    tab_names: list[str],
    theme_names: list[str] | None = None,
) -> tuple[str, int, str]:
    """Tab-complete the partial CLI flag, column name (including spaces), or tab alias before *cursor*.

    Returns ``(new_buf, new_cursor, notice_msg)``.
    """
    # 0. Complete theme names right after `theme ` (e.g. `theme l<Tab>` -> `theme light`)
    before_cur_stripped = buf[:cursor].lstrip()
    if before_cur_stripped.lower().startswith("theme "):
        t_start = cursor
        while t_start > 0 and buf[t_start - 1] not in " \t\n":
            t_start -= 1
        t_prefix = buf[t_start:cursor].lower()
        t_pool = theme_names if theme_names is not None else list(_THEMES)
        t_matches = [n for n in t_pool if n.startswith(t_prefix)]
        if len(t_matches) == 1:
            chosen = t_matches[0]
            return buf[:t_start] + chosen + buf[cursor:], t_start + len(chosen), ""
        if t_matches:
            return buf, cursor, f"Themes: {', '.join(t_matches)}"

    # 1. Check space-inclusive prefix back to nearest structural delimiter for column names with spaces
    #    (e.g. `-pivot "r=col f<Tab>` or `-select "a, col <Tab>`).
    wide_start = cursor
    while wide_start > 0 and buf[wide_start - 1] not in "\t\n,\"'`()=:":
        wide_start -= 1
    while wide_start < cursor and buf[wide_start] == " ":
        wide_start += 1
    wide_prefix = buf[wide_start:cursor]

    start = cursor
    matches: list[str] = []
    prefix = ""
    if wide_prefix and " " in wide_prefix:
        spaced_cols = [c for c in col_names if " " in c]
        matches = [c for c in spaced_cols if c.startswith(wide_prefix)]
        if not matches:
            wlow = wide_prefix.lower()
            matches = [c for c in spaced_cols if c.lower().startswith(wlow)]
        if matches:
            start = wide_start
            prefix = wide_prefix

    # 2. Fallback to standard single-word token completion (CLI flags, columns, tab aliases)
    if not matches:
        start = cursor
        while start > 0 and buf[start - 1] not in " \t\n,\"'`()=:":
            start -= 1
        prefix = buf[start:cursor]
        if not prefix:
            return buf, cursor, ""

        pool: list[str] = (
            list(_CLI_FLAGS_FOR_COMPLETION)
            if prefix.startswith("-")
            else list(dict.fromkeys([*col_names, *tab_names]))
        )
        matches = [c for c in pool if c.startswith(prefix)]
        if not matches:
            low = prefix.lower()
            matches = [c for c in pool if c.lower().startswith(low)]
        if not matches:
            return buf, cursor, ""

    if len(matches) == 1:
        chosen = matches[0]
        return buf[:start] + chosen + buf[cursor:], start + len(chosen), ""

    common = os.path.commonprefix(matches)
    if len(common) > len(prefix):
        new_buf = buf[:start] + common + buf[cursor:]
        new_cur = start + len(common)
    else:
        new_buf, new_cur = buf, cursor
    preview = ", ".join(matches[:6]) + (", ..." if len(matches) > 6 else "")
    return new_buf, new_cur, f"Matches: {preview}"


def _expand_at_vars(cmd: str, py_ns: dict[str, Any] | None) -> str:
    """Substitute ``@var`` references from session ``py_ns`` (scalars/lists) into Pytae CLI commands.

    Skips email-like tokens (preceded by alnum/underscore/dot).
    """
    if not py_ns or "@" not in cmd:
        return cmd

    def _repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in py_ns:
            return match.group(0)
        val = py_ns[name]
        if isinstance(val, (str, bool, int, float)) or val is None:
            return repr(val)
        if isinstance(val, (list, tuple, set)):
            return repr(list(val))
        return match.group(0)

    return re.sub(r"(?<![A-Za-z0-9_.])@([A-Za-z_][A-Za-z0-9_]*)", _repl, cmd)


def _load_or_eval_tab_rhs(
    raw_df: pl.DataFrame,
    rhs: str,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Evaluate the RHS of ``name = <path | sample:name | pipeline>`` inside the ``:`` prompt."""
    rhs_clean = rhs.strip()
    if not rhs_clean:
        raise ValueError("empty assignment target")
    if tables and rhs_clean in tables:
        return tables[rhs_clean], None
    if not rhs_clean.startswith("-") and " -" not in rhs_clean:
        path_tok = rhs_clean.strip("\"'")
        if path_tok.startswith("sample:"):
            import pytae as pt

            sample_name = path_tok[7:].strip().removesuffix(".parquet")
            return _extract_polars(pt.sample(sample_name)), None
        import pytae as pt

        return _extract_polars(pt.read(path_tok)), None
    return _run_pipeline_cmd(raw_df, rhs_clean, tables=tables, py_ns=py_ns)


def _run_pipeline_cmd(
    raw_df: pl.DataFrame,
    cmd: str,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Execute a Pytae CLI pipeline string against *raw_df* (exposed as ``data``) and optional named *tables*.

    Returns ``(result_polars_df, status_text)`` where ``result_polars_df`` is None if the
    command produced non-tabular output (e.g. ``-shape`` or ``-o file.parquet``).
    """
    flat_cmd = _expand_at_vars(_flatten_pipeline_cmd(cmd), py_ns)
    if re.search(r"(?:^|\s)-(?:i|explore|browse)(?:\s|$)", flat_cmd):
        raise ValueError("nested -i is not supported inside ':' prompt")

    from pytae._cli_eval import eval_cli
    from pytae.dataframe import DataFrame as PytaeDataFrame

    ns: dict[str, Any] = {}
    if tables:
        for tname, tdf in tables.items():
            ns[tname] = PytaeDataFrame(tdf)
    active_key = "pytae_active_table"
    while active_key in ns:
        active_key += "_"
    ns[active_key] = PytaeDataFrame(raw_df)

    from pytae.cli_parsing import resolve_input_path

    first_tok = flat_cmd.split(None, 1)[0] if flat_cmd else ""
    first_clean = first_tok.strip("\"'")
    resolved_first = resolve_input_path(first_clean) if (first_clean and not first_clean.startswith("-")) else ""
    if (
        first_tok in ns
        or first_tok in ("-join", "-concat", "-sql")
        or first_clean.startswith("sample:")
        or (resolved_first and Path(resolved_first).is_file())
    ):
        full_cmd = flat_cmd
    else:
        full_cmd = f"{active_key} {flat_cmd}"

    buf_out = io.StringIO()
    buf_err = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            res = eval_cli(full_cmd, ns)
    except SystemExit as exc:
        err_text = (buf_err.getvalue() or buf_out.getvalue()).strip()
        first_line = err_text.splitlines()[-1] if err_text else f"exit code {exc.code}"
        raise ValueError(first_line) from None

    if isinstance(res, pl.DataFrame):
        return res, None
    if isinstance(res, pl.LazyFrame):
        return res.collect(), None
    if isinstance(res, PytaeDataFrame):
        inner = res._df.collect() if isinstance(res._df, pl.LazyFrame) else res._df
        return inner, None
    if hasattr(res, "to_polars") and callable(res.to_polars):
        return res.to_polars(), None

    err_text = buf_err.getvalue().strip()
    if err_text:
        raise ValueError(err_text.splitlines()[-1])
    out_text = buf_out.getvalue().strip("\n")
    if out_text.strip():
        first_stripped = out_text.lstrip()
        if first_stripped.startswith(("pytae:", "pytae error:", "Error:")):
            raise ValueError(out_text.strip().splitlines()[-1])
        return None, out_text
    if res is not None:
        return None, str(res)
    return None, "Command completed"


def _apply_view(
    raw_df: pl.DataFrame,
    pipeline_cmd: str | None,
    sort_col: str | None,
    sort_descending: bool,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Apply active Pytae CLI pipeline (always against *raw_df* / *tables*) and sort order."""
    out: pl.DataFrame = raw_df
    status_text: str | None = None
    if pipeline_cmd:
        res_df, status_text = _run_pipeline_cmd(raw_df, pipeline_cmd, tables=tables, py_ns=py_ns)
        if res_df is None:
            return None, status_text
        out = res_df
    if sort_col and sort_col in out.columns:
        out = out.sort(sort_col, descending=sort_descending)
    return out, status_text


def _extract_polars(obj: Any) -> pl.DataFrame:
    """Convert any supported DataFrame-like object into an eager ``pl.DataFrame``."""
    if isinstance(obj, pl.DataFrame):
        return obj
    if isinstance(obj, pl.LazyFrame):
        return obj.collect()
    if hasattr(obj, "to_polars") and callable(obj.to_polars):
        return obj.to_polars()
    if hasattr(obj, "_df"):
        inner = obj._df
        return inner.collect() if isinstance(inner, pl.LazyFrame) else inner
    if hasattr(obj, "_eager_df") and callable(obj._eager_df):
        return obj._eager_df()
    return pl.DataFrame(obj)


def _format_tab_bar(tab_names: list[str], active_idx: int, max_chars: int = 44) -> str:
    """Render compact tab indicators like ``▸ord | cust | out`` with windowing for many tabs."""
    parts = [f"▸{name}" if i == active_idx else name for i, name in enumerate(tab_names)]
    sep = " | "
    full = sep.join(parts)
    if len(full) <= max_chars:
        return full
    # Window around active tab when many tables are loaded
    active_part = parts[active_idx]
    left_parts: list[str] = []
    right_parts: list[str] = []
    used = len(active_part) + 12  # reserve space for count/ellipsis
    li, ri = active_idx - 1, active_idx + 1
    while li >= 0 or ri < len(parts):
        progressed = False
        if ri < len(parts) and used + len(parts[ri]) + len(sep) <= max_chars:
            right_parts.append(parts[ri])
            used += len(parts[ri]) + len(sep)
            ri += 1
            progressed = True
        if li >= 0 and used + len(parts[li]) + len(sep) <= max_chars:
            left_parts.insert(0, parts[li])
            used += len(parts[li]) + len(sep)
            li -= 1
            progressed = True
        if not progressed:
            break
    prefix = "… | " if li >= 0 else ""
    suffix = " | …" if ri < len(parts) else ""
    mid = sep.join([*left_parts, active_part, *right_parts])
    return f"{prefix}{mid}{suffix} ({active_idx + 1}/{len(tab_names)})"


def _format_tab_bar_ansi(
    tab_names: list[str],
    active_idx: int,
    theme: _Theme,
    max_chars: int = 48,
    *,
    pane_focused: bool = True,
) -> tuple[str, int]:
    """Render a 1-row ANSI tab bar with active tab pill and distinct color for ``[output]``.

    When *pane_focused* is False (Terminal pane has focus), the active tab renders with a calm
    bold-underline cue so only the focused pane's pill lights up brightly.

    Returns ``(ansi_text, plain_visual_width)``.
    """
    if not tab_names:
        return "", 0
    is_mono = theme.name == "mono"
    out_active_style = (
        ("\x1b[1;4;7m" if is_mono else "\x1b[1;97;45m")
        if pane_focused
        else ("\x1b[1;4;97;40m" if is_mono else "\x1b[1;4;35;40m")
    )
    out_inactive_style = "\x1b[4;97;40m" if is_mono else "\x1b[1;35;40m"
    reg_active_style = theme.header_sel if pane_focused else "\x1b[1;4;97;40m"

    def _style_tab(name: str, lbl: str, is_active: bool) -> str:
        if name == _OUTPUT_TAB:
            st = out_active_style if is_active else out_inactive_style
            return f"{st}{lbl}\x1b[0m{_TOP_BANNER_STYLE}"
        if is_active:
            return f"{reg_active_style}{lbl}\x1b[0m{_TOP_BANNER_STYLE}"
        return lbl

    if len(tab_names) == 1:
        lbl = f" {tab_names[0]} "
        return _style_tab(tab_names[0], lbl, active_idx == 0), len(lbl)

    labels = [f" {name} " for name in tab_names]

    # Window outward from active_idx (or 0 if none active) so active tab is always visible
    anchor_idx = active_idx if 0 <= active_idx < len(labels) else 0
    chosen: list[int] = [anchor_idx]
    used_w = len(labels[anchor_idx])
    li, ri = anchor_idx - 1, anchor_idx + 1
    while li >= 0 or ri < len(labels):
        progressed = False
        if ri < len(labels) and used_w + 1 + len(labels[ri]) <= max_chars - 4:
            chosen.append(ri)
            used_w += 1 + len(labels[ri])
            ri += 1
            progressed = True
        if li >= 0 and used_w + 1 + len(labels[li]) <= max_chars - 4:
            chosen.insert(0, li)
            used_w += 1 + len(labels[li])
            li -= 1
            progressed = True
        if not progressed:
            break

    has_left = chosen[0] > 0
    has_right = chosen[-1] < len(labels) - 1
    parts_ansi: list[str] = []
    vis_w = 0
    if has_left:
        parts_ansi.append("…│")
        vis_w += 2
    for pos, idx_t in enumerate(chosen):
        if pos > 0:
            parts_ansi.append("│")
            vis_w += 1
        lbl = labels[idx_t]
        parts_ansi.append(_style_tab(tab_names[idx_t], lbl, idx_t == active_idx))
        vis_w += len(lbl)
    if has_right:
        parts_ansi.append("│…")
        vis_w += 2
    return "".join(parts_ansi), vis_w


def _format_help_ribbon(
    items: list[tuple[str, str]],
    tail_items: list[tuple[str, str]],
    term_w: int,
    theme: _Theme | None = None,
) -> str:
    """Render a clean pipe-separated bottom help ribbon with themed keys and pinned tail items."""
    th = theme or _THEMES["default"]
    sep_plain = " | "
    sep_ansi = f"{th.ribbon_lbl} | "

    def _fmt(pair: tuple[str, str]) -> tuple[str, int]:
        k, lbl = pair
        return f"{th.ribbon_key}{k}{th.ribbon_lbl} {lbl}", len(k) + 1 + len(lbl)

    tail_rendered = [_fmt(p) for p in tail_items]
    tail_w = sum(w for _, w in tail_rendered) + len(sep_plain) * max(0, len(tail_rendered) - 1)

    chosen: list[tuple[str, int]] = []
    used_w = 1  # leading space
    for pair in items:
        ansi_s, w = _fmt(pair)
        add_w = w + (len(sep_plain) if chosen else 0)
        reserve = (len(sep_plain) + tail_w) if tail_rendered else 0
        if used_w + add_w + reserve <= term_w:
            chosen.append((ansi_s, w))
            used_w += add_w

    all_parts = [s for s, _ in chosen] + [s for s, _ in tail_rendered]
    vis_w = 1 + sum(w for _, w in chosen) + sum(w for _, w in tail_rendered) + len(sep_plain) * max(0, len(all_parts) - 1)
    pad = " " * max(0, term_w - vis_w)
    return " " + sep_ansi.join(all_parts) + th.ribbon_lbl + pad + "\x1b[0m"


def _apply_quick_filters_and_sort(
    base_df: pl.DataFrame,
    quick_filters: dict[str, tuple[str, Any]],
    sorts: list[tuple[str, bool]],
) -> pl.DataFrame:
    """Apply per-tab quick filters (AND-combined) and multi-column sort to base_df."""
    out = base_df
    for col_name, (op, val) in quick_filters.items():
        if col_name not in out.columns:
            continue
        col_expr = pl.col(col_name)
        if val is None:
            expr = col_expr.is_null() if op == "==" else col_expr.is_not_null()
        elif isinstance(val, float) and math.isnan(val):
            expr = col_expr.is_nan() if op == "==" else col_expr.is_not_nan()
        else:
            lit_val = pl.lit(val)
            if op == "==":
                expr = col_expr.eq(lit_val).fill_null(False)
            else:
                expr = col_expr.ne(lit_val).fill_null(True)
        out = out.filter(expr)
    valid_sorts = [(c, d) for c, d in sorts if c in out.columns]
    if valid_sorts:
        out = out.sort(
            [c for c, _ in valid_sorts],
            descending=[d for _, d in valid_sorts],
        )
    return out


def _quote_filter_col(col_name: str) -> str:
    """Backtick-quote column name for Pytae -filter DSL if it is not a simple identifier."""
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", col_name):
        return col_name
    return f"`{col_name}`"


def _build_pytae_view_cli(
    quick_filters: dict[str, tuple[str, Any]],
    sorts: list[tuple[str, bool]],
) -> str:
    """Build a runnable Pytae CLI snippet (`-filter ... -arrange ...`) for active quick filters & sorts."""
    parts: list[str] = []
    if quick_filters:
        f_clauses: list[str] = []
        for col_name, (op, val) in quick_filters.items():
            c_ref = _quote_filter_col(col_name)
            if val is None or (isinstance(val, float) and math.isnan(val)):
                f_clauses.append(f"{c_ref}.isna()" if op == "==" else f"{c_ref}.notna()")
            elif isinstance(val, str):
                escaped = val.replace("\\", "\\\\").replace("'", "\\'")
                f_clauses.append(f"{c_ref} {op} '{escaped}'")
            else:
                f_clauses.append(f"{c_ref} {op} {val}")
        parts.append(f'-filter "{" and ".join(f_clauses)}"')
    if sorts:
        s_clauses = [f"{c} desc" if is_desc else c for c, is_desc in sorts]
        parts.append(f'-arrange "{", ".join(s_clauses)}"')
    return " ".join(parts)


def _format_view_cli_notice(
    quick_filters: dict[str, tuple[str, Any]],
    sorts: list[tuple[str, bool]],
    row_count: int,
    max_width: int = 120,
    *,
    cleared_kind: str = "filter",
) -> str:
    """Format active quick filters & sorts as copyable Pytae CLI code for the bottom status bar."""
    cmd = _build_pytae_view_cli(quick_filters, sorts)
    if not cmd:
        if cleared_kind == "sort":
            return "Cleared all sorts"
        return f"Cleared all filters ({row_count:,} r)"
    suffix = f" ({row_count:,} r · Ctrl+y copy)" if quick_filters else " (Ctrl+y copy)"
    avail = max(16, max_width - len(suffix) - 2)
    if len(cmd) > avail:
        cmd = cmd[: avail - 1] + "…"
    return f"{cmd}{suffix}"


def _build_column_breakdown(df: pl.DataFrame, col_name: str) -> tuple[pl.DataFrame, str]:
    """Build a frequency table (non-numeric) or 10-bin histogram (numeric) with visual ASCII bars.

    Returns ``(breakdown_df, kind)`` where ``kind`` is ``"hist"`` or ``"freq"``.
    """
    n_total = df.height
    if n_total == 0 or col_name not in df.columns:
        return pl.DataFrame({col_name: [], "count": [], "pct": [], "cum_pct": [], "bar": []}), "freq"

    dtype = df.schema[col_name]
    is_num = dtype.is_numeric()
    is_float = dtype in (pl.Float32, pl.Float64)

    def _add_bars(tbl: pl.DataFrame) -> pl.DataFrame:
        counts = tbl["count"].to_list()
        max_c = max(counts) if counts else 1
        bars = ["█" * max(1, round(c / max_c * 20)) if c > 0 else "" for c in counts]
        return tbl.with_columns(pl.Series("bar", bars, dtype=pl.String))

    if not is_num:
        out = (
            df.group_by(col_name)
            .agg(pl.len().alias("count"))
            .sort(["count", col_name], descending=[True, False], nulls_last=True)
            .with_columns((pl.col("count") / float(n_total) * 100.0).round(2).alias("pct"))
            .with_columns(pl.col("pct").cum_sum().round(2).alias("cum_pct"))
        )
        return _add_bars(out), "freq"

    # Numeric -> 10-bin equal-width histogram (+ null/NaN row if any)
    valid_mask = pl.col(col_name).is_not_null() & (~pl.col(col_name).is_nan() if is_float else pl.lit(True))
    valid_s = df.filter(valid_mask)[col_name].cast(pl.Float64)
    n_missing = n_total - valid_s.len()
    bins_labels: list[str] = []
    bins_counts: list[int] = []
    if valid_s.len() > 0:
        vmin = float(valid_s.min())  # type: ignore[arg-type]
        vmax = float(valid_s.max())  # type: ignore[arg-type]
        if vmin == vmax:
            bins_labels.append(f"[{vmin:g}]")
            bins_counts.append(int(valid_s.len()))
        else:
            n_bins = 10
            step = (vmax - vmin) / n_bins
            edges = [vmin + step * i for i in range(n_bins + 1)]
            # Assign each value to bin 0..n_bins-1 cleanly via Polars arithmetic
            idx_s = ((valid_s - vmin) / step).floor().cast(pl.Int64).clip(0, n_bins - 1)
            vc = dict(
                idx_s.value_counts().iter_rows()
            )
            for bi in range(n_bins):
                lo, hi = edges[bi], edges[bi + 1]
                r_br = "]" if bi == n_bins - 1 else ")"
                bins_labels.append(f"[{lo:.4g}, {hi:.4g}{r_br}")
                bins_counts.append(int(vc.get(bi, 0)))
    if n_missing > 0:
        bins_labels.append("(null/NaN)")
        bins_counts.append(int(n_missing))
    hist_df = (
        pl.DataFrame({"bin": bins_labels, "count": bins_counts})
        .with_columns((pl.col("count") / float(n_total) * 100.0).round(2).alias("pct"))
        .with_columns(pl.col("pct").cum_sum().round(2).alias("cum_pct"))
    )
    return _add_bars(hist_df), "hist"


def _parse_jump_target(
    spec: str,
    col_names: list[str],
    total_rows: int,
) -> tuple[int | None, int | None, str | None]:
    """Parse `#` jump target: `row`, `,col`, `col_name`, `row,col`, or `row col_name` (1-based)."""
    s = spec.strip()
    if not s:
        return None, None, None

    total_cols = len(col_names)

    def _resolve_col(tok: str) -> tuple[int | None, str | None]:
        t = tok.strip()
        if not t:
            return None, None
        if t.isdigit():
            c_idx = max(1, min(int(t), max(1, total_cols))) - 1
            return (c_idx if total_cols > 0 else None), None
        t_low = t.lower()
        exact = next((i for i, cn in enumerate(col_names) if cn.lower() == t_low), None)
        if exact is not None:
            return exact, None
        sub = next((i for i, cn in enumerate(col_names) if t_low in cn.lower()), None)
        if sub is not None:
            return sub, None
        if t_low.startswith("c") and t_low[1:].isdigit():
            c_idx = max(1, min(int(t_low[1:]), max(1, total_cols))) - 1
            return (c_idx if total_cols > 0 else None), None
        return None, f"No column matching '{t}'"

    def _resolve_row(tok: str) -> tuple[int | None, str | None]:
        t = tok.strip().replace(",", "")
        if not t:
            return None, None
        if t.isdigit():
            r_idx = max(1, min(int(t), max(1, total_rows))) - 1
            return (r_idx if total_rows > 0 else None), None
        return None, f"Invalid row number '{t}'"

    if "," in s:
        r_part, c_part = s.split(",", 1)
        r_idx, r_err = _resolve_row(r_part)
        if r_err:
            return None, None, r_err
        c_idx, c_err = _resolve_col(c_part)
        if c_err:
            return None, None, c_err
        return r_idx, c_idx, None

    parts = s.split(None, 1)
    if len(parts) == 2:
        r_idx, r_err = _resolve_row(parts[0])
        if r_err:
            return None, None, r_err
        c_idx, c_err = _resolve_col(parts[1])
        if c_err:
            return None, None, c_err
        return r_idx, c_idx, None

    # Single token: integer -> row; otherwise -> column name or c<N>
    if s.isdigit():
        r_idx, r_err = _resolve_row(s)
        return r_idx, None, r_err
    c_idx, c_err = _resolve_col(s)
    return None, c_idx, c_err


def _parse_find_query(raw: str) -> tuple[str, str, re.Pattern[str] | None, str | None]:
    """Parse `/` search query: `abc` (ci sub), `\"abc\"` (ci exact), or `~pattern` (case-sensitive regex)."""
    if raw.startswith("~"):
        pat = raw[1:]
        if not pat:
            return "regex", "", None, "Invalid regex: empty pattern"
        try:
            return "regex", pat, re.compile(pat), None
        except re.error as exc:
            return "regex", pat, None, f"Invalid regex: {exc}"
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        return "exact", raw[1:-1].lower(), None, None
    return "sub", raw.lower(), None, None


def _match_series_find(series: pl.Series, mode: str, needle: str) -> pl.Series:
    """Apply parsed `/` query to a Polars Series, returning a boolean mask."""
    s_str = series.cast(pl.String)
    if mode == "exact":
        mask = (s_str.str.to_lowercase() == needle).fill_null(False)
        return (mask | series.is_null()) if needle == "null" else mask
    if mode == "regex":
        return s_str.str.contains(needle, literal=False).fill_null(False)
    mask = s_str.str.to_lowercase().str.contains(needle, literal=True).fill_null(False)
    return (mask | series.is_null()) if needle == "null" else mask


def _maybe_extract_polars(obj: Any) -> pl.DataFrame | None:
    """Return an eager ``pl.DataFrame`` if *obj* is a Polars, Pytae, or Pandas DataFrame; else None."""
    if isinstance(obj, pl.DataFrame):
        return obj
    if isinstance(obj, pl.LazyFrame):
        return obj.collect()
    inner = getattr(obj, "_df", None)
    if isinstance(inner, pl.DataFrame):
        return inner
    if isinstance(inner, pl.LazyFrame):
        return inner.collect()
    obj_cls = type(obj)
    if obj_cls.__module__.startswith("pandas") and obj_cls.__name__ == "DataFrame":
        return pl.from_pandas(obj)
    return None


def _run_py_magic(
    code: str,
    py_ns: dict[str, Any],
    tab_frames: dict[str, pl.DataFrame],
    active_tab: str,
) -> tuple[list[tuple[str, pl.DataFrame]], pl.DataFrame | None, str]:
    """Execute persistent Python code inside `pytae -i` (`%py`).

    Returns ``(assigned_tabs, last_expr_df, text_output)``.
    Any newly created/reassigned DataFrame variable (e.g. ``foo = ...``) is returned in
    ``assigned_tabs`` so it auto-creates/updates tab ``foo``.
    """
    import pytae as _pt

    py_ns.setdefault("pt", _pt)
    py_ns.setdefault("pl", pl)
    for t_k, t_df in tab_frames.items():
        if t_k != _OUTPUT_TAB and t_k.isidentifier():
            py_ns[t_k] = _pt.DataFrame(t_df)
    if active_tab and active_tab in tab_frames and active_tab != _OUTPUT_TAB:
        py_ns["df"] = _pt.DataFrame(tab_frames[active_tab])

    prev_ids: dict[str, int] = {k: id(v) for k, v in py_ns.items()}
    tree = ast.parse(code, mode="exec")

    # Track top-level assigned variable order so the last assigned DataFrame tab gets focus
    assigned_order: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    assigned_order.append(tgt.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            assigned_order.append(node.target.id)

    buf = io.StringIO()
    last_val: Any = None
    with contextlib.redirect_stdout(buf):
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last_expr = ast.Expression(body=tree.body[-1].value)
            exec_mod = ast.Module(body=tree.body[:-1], type_ignores=[])
            if exec_mod.body:
                exec(compile(exec_mod, "<%py>", "exec"), py_ns)
            last_val = eval(compile(last_expr, "<%py>", "eval"), py_ns)
        else:
            exec(compile(tree, "<%py>", "exec"), py_ns)

    skip_names = {"df", "pt", "pl", "__builtins__"}
    assigned_tabs: list[tuple[str, pl.DataFrame]] = []
    seen_tab_k: set[str] = set()
    # Preserve assignment order first, then any remaining new/updated DataFrame variables
    ordered_keys = list(dict.fromkeys(assigned_order + list(py_ns.keys())))
    for k in ordered_keys:
        if k in skip_names or k.startswith("_") or k in seen_tab_k or k not in py_ns:
            continue
        if k not in prev_ids or id(py_ns[k]) != prev_ids[k]:
            maybe_df = _maybe_extract_polars(py_ns[k])
            if maybe_df is not None:
                assigned_tabs.append((k, maybe_df))
                seen_tab_k.add(k)

    out_df = _maybe_extract_polars(last_val) if last_val is not None else None
    text_out = buf.getvalue().rstrip()
    if out_df is None and last_val is not None:
        val_repr = repr(last_val)
        text_out = f"{text_out}\n{val_repr}".strip() if text_out else val_repr
    return assigned_tabs, out_df, text_out


def _run_sql_magic(
    sql_body: str,
    tab_frames: dict[str, pl.DataFrame],
    active_tab: str,
) -> pl.DataFrame:
    """Execute multi-line SQL (`%sql`) across all loaded tabs via Polars SQLContext."""
    if not sql_body.strip():
        raise ValueError("Empty %sql query")
    ctx = pl.SQLContext()
    for t_k, t_df in tab_frames.items():
        if t_k != _OUTPUT_TAB and t_k.isidentifier():
            ctx.register(t_k, t_df)
    if active_tab and active_tab in tab_frames and active_tab != _OUTPUT_TAB and "df" not in tab_frames:
        ctx.register("df", tab_frames[active_tab])
    res = ctx.execute(sql_body, eager=True)
    return res if isinstance(res, pl.DataFrame) else res.collect()


def _format_cwd_compact(max_len: int = 38) -> str:
    """Return a compact display string for the current working directory (with ~ for home)."""
    try:
        cwd_s = str(Path.cwd())
        home_s = str(Path.home())
        if home_s and (cwd_s == home_s or cwd_s.startswith(home_s + os.sep)):
            cwd_s = "~" + cwd_s[len(home_s) :]
    except Exception:
        return ""
    if len(cwd_s) <= max_len:
        return cwd_s
    return "…" + cwd_s[-(max_len - 1) :]


def _text_to_output_df(text: str, cmd_hint: str = "", col_name: str = "output") -> pl.DataFrame:
    """Convert text/inspect/shell/error output into a clean Polars DataFrame for the `[output]` tab."""
    raw_lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.rstrip()]
    if not raw_lines:
        return pl.DataFrame({col_name: ["(ok)"]})
    hint_low = cmd_hint.lower()
    if "-cols" in hint_low:
        return pl.DataFrame({"column": raw_lines})
    if "-dtype" in hint_low:
        cols_d: list[str] = []
        types_d: list[str] = []
        parsed_ok = True
        for ln in raw_lines:
            parts = ln.rsplit(None, 1)
            if len(parts) == 2:
                cols_d.append(parts[0].strip())
                types_d.append(parts[1].strip())
            else:
                parsed_ok = False
                break
        if parsed_ok and cols_d:
            return pl.DataFrame({"column": cols_d, "dtype": types_d})
    return pl.DataFrame({col_name: raw_lines})


def _build_variables_pane_lines(
    tab_names: list[str],
    tab_frames: dict[str, pl.DataFrame],
    py_ns: dict[str, Any],
    pane_w: int,
) -> list[tuple[str, bool]]:
    """Build `(text, is_dim)` rows for the 25% right-hand Variables explorer (header lives on unified banner)."""
    import types

    rows: list[tuple[str, bool]] = []
    shown_names: set[str] = set()

    # 1. All session tables (real tables first, then [output] if non-empty)
    for t_name in tab_names:
        t_df = tab_frames.get(t_name)
        if t_df is None:
            continue
        if t_name == _OUTPUT_TAB and t_df.shape == (0, 0):
            continue
        shown_names.add(t_name)
        r_n, c_n = t_df.shape
        mem_s = _format_mem_size(int(t_df.estimated_size())).replace(" ", "")
        meta = f"{r_n:,}x{c_n} {mem_s}"
        name_budget = max(6, pane_w - len(meta) - 1)
        disp_n = t_name if len(t_name) <= name_budget else (t_name[: name_budget - 1] + "…")
        gap = max(1, pane_w - len(disp_n) - len(meta))
        rows.append((f"{disp_n}{' ' * gap}{meta}"[:pane_w], False))

    # 2. All %py session variables (scalars/collections first, imported modules last)
    skip_keys = {"pt", "pl", "df", "__builtins__"}
    var_entries: list[tuple[str, str]] = []
    mod_entries: list[tuple[str, str]] = []
    for k, v in py_ns.items():
        if k in skip_keys or k in shown_names or k.startswith("_"):
            continue
        if isinstance(v, types.ModuleType):
            mod_entries.append((k, "mod"))
        elif callable(v):
            mod_entries.append((k, "fn"))
        elif isinstance(v, (list, tuple, set, dict)):
            var_entries.append((k, f"{type(v).__name__}[{len(v)}]"))
        elif isinstance(v, bool):
            var_entries.append((k, f"bool {v}"))
        elif isinstance(v, (int, float)):
            var_entries.append((k, f"{type(v).__name__} {v:g}"))
        elif isinstance(v, str):
            v_s = v if len(v) <= 10 else v[:9] + "…"
            var_entries.append((k, f"str {v_s!r}"))
        else:
            var_entries.append((k, type(v).__name__))

    for k, meta in var_entries:
        name_budget = max(6, pane_w - len(meta) - 1)
        disp_k = k if len(k) <= name_budget else (k[: name_budget - 1] + "…")
        gap = max(1, pane_w - len(disp_k) - len(meta))
        rows.append((f"{disp_k}{' ' * gap}{meta}"[:pane_w], False))
    for k, meta in mod_entries:
        name_budget = max(6, pane_w - len(meta) - 1)
        disp_k = k if len(k) <= name_budget else (k[: name_budget - 1] + "…")
        gap = max(1, pane_w - len(disp_k) - len(meta))
        rows.append((f"{disp_k}{' ' * gap}{meta}"[:pane_w], True))

    if not rows:
        rows.append(("(empty)", True))
    return rows


def _format_help_overlay() -> list[str]:
    """Build a compact quick-help drawer for `?` inside `pytae -i`."""
    return [
        " PYTAE -i QUICK HELP  (press ?, Esc, or Enter to close)",
        " Nav:    Arrows / h,j,k,l   PgUp/PgDn (u/d)   [ / ] page cols   g corners   G jump row,col",
        " Tabs:   Tab / Shift+Tab switch tables   o toggle [output]   Ctrl+r reload   X close/clear",
        ' Find:   / find (abc | "exact" | ~regex; Tab: col -> all -> col name)   n / N next/prev',
        " View:   s/S sort   f/F filter   i stats (2x: freq/hist)   z zoom col   Enter peek",
        " Format: , commas   p %/bps   m K/M/B   . 0-6dp   t text case   0 reset (col -> original)",
        " Select: v + Arrows (or Shift+Arrows) range select + live Count/Sum/Avg   Esc clear",
        " Copy:   c/C cell/col/block   r/R row   a/A table (WYSIWYG)   E export   Ctrl+y copy CLI",
        " Cmd:    : 60/40 pytae> terminal  (2xEnter/Ctrl+d run, Ctrl+w table/term, Esc 100% table)",
        "         Tab complete/indent   Up/Down history   Ctrl+r search   !ls / !pwd / !cd   theme",
        "         name = file.parquet | sample:penguins | -filter ...  (create/load tab)",
        "         %py <python> (persistent ns; foo = df -> tab)   %sql <query> (no quotes)",
        " Exit:   Q (Shift+q) or Ctrl+C",
    ]


def explore_dataframe(
    df: Any,
    title: str = "pytae",
    output_fn: Callable[[str], None] = print,
    *,
    input_fn: Callable[[], str] | None = None,
    clipboard_fn: Callable[[str], bool] | None = None,
    max_copy_rows: int = _EXCEL_MAX_ROWS,
    tables: dict[str, Any] | None = None,
    allow_empty: bool = False,
    history_path: Path | None = None,
    theme_path: Path | None = None,
    table_sources: dict[str, str] | None = None,
    start_in_cmd: bool = False,
) -> None:
    """Launch full-screen alternate buffer interactive terminal data explorer.

    Accepts either a single DataFrame or a ``dict[str, DataFrame]`` of named tables
    (switchable with ``[`` / ``]``, and all available by alias inside the ``:`` prompt).

    Interactive keybindings:
    - ``↑/↓/j/k``, ``PgUp/PgDn/u/d/Space``, ``g/G/Home/End``: Scroll rows
    - ``←/→/h/l/Tab``: Move focused column
    - ``[`` / ``]``: Switch between loaded tables (multi-file mode)
    - ``s`` / ``S``: Toggle sort on focused column (``s``: asc→desc→off; ``S``: desc)
    - ``:``: Live multi-line Pytae CLI pipeline prompt (always runs on original raw table; full cursor editing + ``↑/↓`` history)
    - ``i``: Toggle column statistics popup for focused column
    - ``Shift+Arrows`` (or ``v`` + arrows): Select a rectangular cell range (``Esc`` clears selection)
    - ``c`` / ``C``: Copy focused cell (``c``) or column with header (``C``); when a range is selected,
      ``c`` copies the block without headers and ``C`` copies with headers
    - ``r`` / ``R``: Copy focused row as TSV without headers (``r``) or with headers (``R``)
    - ``a`` / ``A``: Copy entire active/filtered table as TSV without headers (``a``) or with headers (``A``),
      capped at Excel's 1,048,576-row limit (counting the header row when included)
    - ``X``: Close active tab (e.g. ``[out]`` or any tab when multiple tables are open)
    - ``Q`` / ``Ctrl+C``: Exit explorer (``Esc`` and lowercase ``q`` never exit accidentally)
    """
    if df is None:
        if not allow_empty:
            output_fn("pytae explore: no data to explore.")
            return
        tab_names: list[str] = []
        tab_frames: dict[str, pl.DataFrame] = {}
        active_tab_idx = 0
        raw_df = pl.DataFrame()
        title = "empty"
    else:
        # Normalize single DataFrame or dict of named tables
        tab_names = []
        tab_frames = {}
        if isinstance(df, dict):
            if not df:
                if not allow_empty:
                    output_fn(f"{title}: empty table set")
                    return
                active_tab_idx = 0
                raw_df = pl.DataFrame()
                title = "empty"
            else:
                for tname, tobj in df.items():
                    try:
                        tab_frames[str(tname)] = _extract_polars(tobj)
                        tab_names.append(str(tname))
                    except Exception as exc:
                        output_fn(f"pytae explore error: cannot convert table '{tname}': {exc}")
                        return
                active_tab_idx = 0
                raw_df = tab_frames[tab_names[0]]
                title = tab_names[0]
        else:
            try:
                raw_df = _extract_polars(df)
            except Exception as exc:
                output_fn(f"pytae explore error: cannot convert object to table: {exc}")
                return
            if tables:
                tab_names.append(title)
                tab_frames[title] = raw_df
                for tname, tobj in tables.items():
                    if str(tname) not in tab_frames:
                        try:
                            tab_frames[str(tname)] = _extract_polars(tobj)
                            tab_names.append(str(tname))
                        except Exception:
                            pass
            else:
                tab_names = [title]
                tab_frames[title] = raw_df
            active_tab_idx = 0

    # Release caller container references so closing a tab with X/x immediately frees its RAM
    df = None
    tables = None

    raw_rows, total_cols = raw_df.shape
    if not allow_empty and (raw_rows == 0 or total_cols == 0):
        output_fn(f"{title}: empty table (0 rows x {total_cols} cols)")
        return

    # Fallback to standard head preview if stdout or stdin is not an interactive terminal
    if input_fn is None and (not sys.stdout.isatty() or not sys.stdin.isatty()):
        if not tab_names:
            output_fn("pytae -i: interactive terminal required.")
            return
        output_fn(f"--- {title} ({raw_rows:,} rows x {total_cols} cols) ---")
        output_fn(str(raw_df.head(50)))
        return

    # Always keep the dedicated `[output]` scratchpad tab pinned at the far right
    if _OUTPUT_TAB not in tab_frames:
        tab_frames[_OUTPUT_TAB] = pl.DataFrame()
    if _OUTPUT_TAB not in tab_names:
        tab_names.append(_OUTPUT_TAB)
    if title == "empty":
        title = _OUTPUT_TAB
        active_tab_idx = tab_names.index(_OUTPUT_TAB)

    def _add_real_tab(name: str) -> None:
        if name not in tab_names:
            out_pos = tab_names.index(_OUTPUT_TAB) if _OUTPUT_TAB in tab_names else len(tab_names)
            tab_names.insert(out_pos, name)

    real_tab_names = [t for t in tab_names if t != _OUTPUT_TAB]

    copy_fn = clipboard_fn or _default_clipboard_copy

    # Working copy and interactive view state (+ per-tab view & format persistence across tab switches)
    tab_views: dict[str, dict[str, Any]] = {}
    tab_cmds: dict[str, str] = {}
    tab_sources: dict[str, str] = dict(table_sources) if table_sources else {}
    tab_formats: dict[str, dict[str, Any]] = {}
    tab_filters: dict[str, dict[str, tuple[str, Any]]] = {}
    tab_sorts: dict[str, list[tuple[str, bool]]] = {}
    tab_zoom: dict[str, str | None] = {}
    py_ns: dict[str, Any] = {}
    last_source_tab: str = real_tab_names[0] if real_tab_names else _OUTPUT_TAB
    display_df = raw_df
    cmd_mode: bool = start_in_cmd or (not real_tab_names)
    cmd_pane_open: bool = cmd_mode
    cmd_target_tab: str = last_source_tab if real_tab_names else ""
    cmd_buf: str = ""
    cmd_cursor: int = 0
    resolved_hist_path = history_path if history_path is not None else (_default_history_path() if input_fn is None else None)
    resolved_theme_path = theme_path if theme_path is not None else (_default_theme_path() if input_fn is None else None)
    if resolved_theme_path is not None:
        _init_custom_themes_file(resolved_theme_path)
    all_themes: dict[str, _Theme] = _load_all_themes(resolved_theme_path)
    theme: _Theme = _load_theme(resolved_theme_path, all_themes)
    cmd_history: list[str] = _load_cmd_history(resolved_hist_path)
    initial_hist_len = len(cmd_history)
    cmd_hist_idx: int | None = None
    cmd_draft: str = ""
    hist_search_mode: bool = False
    hist_search_buf: str = ""
    hist_search_matches: list[str] = []
    hist_search_pos: int = 0
    find_mode: bool = False
    find_buf: str = ""
    find_scope: str = "col"  # "col" (focused col values) -> "all" (anywhere) -> "header" (col name)
    find_matches: list[tuple[int, int]] = []
    find_match_pos: int = 0
    jump_mode: bool = False
    jump_buf: str = ""
    save_mode: bool = False
    save_buf: str = ""
    show_stats: bool = False
    shell_overlay: list[str] = []
    notice_msg: str = "Load a table: e.g. p = sample:penguins, df = data.parquet, or !ls" if not real_tab_names else ""

    row_offset = 0
    selected_row_idx = 0
    col_offset = 0
    selected_col_idx = 0
    sel_anchor: tuple[int, int] | None = None
    sel_visual_mode: bool = False
    grid_cursor_visible: bool = not cmd_mode

    # Character reading setup
    fd: int | None = None
    old_termios: Any = None

    if input_fn is None:
        if sys.platform != "win32":
            try:
                import termios
                import tty

                fd = sys.stdin.fileno()
                old_termios = termios.tcgetattr(fd)
                tty.setcbreak(fd, when=termios.TCSADRAIN)
                # Disable macOS/BSD delayed-suspend (VDSUSP = Ctrl+Y) and IEXTEN so Ctrl+y reaches the TUI
                raw_attrs = termios.tcgetattr(fd)
                raw_attrs[3] &= ~getattr(termios, "IEXTEN", 0)
                vdsusp = getattr(termios, "VDSUSP", None)
                if isinstance(vdsusp, int) and vdsusp < len(raw_attrs[6]):
                    raw_attrs[6][vdsusp] = b"\x00"
                termios.tcsetattr(fd, termios.TCSADRAIN, raw_attrs)

                def _read_key() -> str:
                    assert fd is not None
                    ch = os.read(fd, 1).decode("latin1")
                    if ch == "\x1b":
                        import select

                        if select.select([fd], [], [], 0.05)[0]:
                            first_b = os.read(fd, 1).decode("latin1")
                            if first_b == "[":
                                seq_chars = ["["]
                                for _ in range(24):
                                    if not select.select([fd], [], [], 0.02)[0]:
                                        break
                                    nxt = os.read(fd, 1).decode("latin1")
                                    seq_chars.append(nxt)
                                    if "@" <= nxt <= "~":
                                        break
                                seq = "".join(seq_chars)
                            else:
                                seq = first_b
                            mouse_m = _SGR_MOUSE_RE.match(seq)
                            if mouse_m is not None:
                                btn = int(mouse_m.group(1))
                                mx = int(mouse_m.group(2))
                                my = int(mouse_m.group(3))
                                mkind = mouse_m.group(4)
                                if mkind == "M":
                                    if btn == 64:
                                        return "mouse_up"
                                    if btn == 65:
                                        return "mouse_down"
                                    if btn == 66:
                                        return "mouse_left"
                                    if btn == 67:
                                        return "mouse_right"
                                    if btn == 0:
                                        return f"mouse_click:{mx}:{my}"
                                return ""
                            if seq == "[A":
                                return "up"
                            if seq == "[B":
                                return "down"
                            if seq == "[C":
                                return "right"
                            if seq == "[D":
                                return "left"
                            if seq in ("[1;2A", "[a"):
                                return "shift_up"
                            if seq in ("[1;2B", "[b"):
                                return "shift_down"
                            if seq in ("[1;2C", "[c"):
                                return "shift_right"
                            if seq in ("[1;2D", "[d"):
                                return "shift_left"
                            if seq in ("[Z", "[9;2u"):
                                return "shift_tab"
                            if seq in ("[5~", "[I"):
                                return "page_up"
                            if seq in ("[6~", "[G"):
                                return "page_down"
                            if seq == "[H":
                                return "home"
                            if seq == "[F":
                                return "end"
                            if seq == "[3~":
                                return "delete"
                            return "esc"
                        return "esc"
                    if ch in ("\r", "\n"):
                        return "enter"
                    if ch == "\x03":
                        return "ctrl_c"
                    if ch in ("\x7f", "\b"):
                        return "backspace"
                    return ch

                get_key = _read_key
            except Exception:
                output_fn(str(raw_df.head(50)))
                return
        else:
            try:
                import msvcrt

                def _win_read_key() -> str:
                    ch = msvcrt.getch()
                    if ch in (b"\x00", b"\xe0"):
                        ch2 = msvcrt.getch()
                        mapping = {
                            b"H": "up",
                            b"P": "down",
                            b"M": "right",
                            b"K": "left",
                            b"I": "page_up",
                            b"Q": "page_down",
                            b"G": "home",
                            b"O": "end",
                            b"S": "delete",
                        }
                        return mapping.get(ch2, "")
                    if ch in (b"\r", b"\n"):
                        return "enter"
                    if ch == b"\x1b":
                        return "esc"
                    if ch == b"\x03":
                        return "ctrl_c"
                    if ch == b"\x08":
                        return "backspace"
                    return ch.decode("latin1", "replace")

                get_key = _win_read_key
            except Exception:
                output_fn(str(raw_df.head(50)))
                return
    else:
        get_key = input_fn

    try:
        # Enter alternate screen buffer, clear screen, hide cursor, enable SGR mouse reporting
        sys.stdout.write("\x1b[?1049h\x1b[2J\x1b[?25l\x1b[?1000h\x1b[?1006h")
        sys.stdout.flush()
        mouse_enabled = True

        while True:
            # Pause SGR mouse reporting while in `:` / `/` prompt or viewing a text drawer
            # so native terminal mouse-drag text selection & Cmd+C work effortlessly!
            want_mouse = not cmd_mode and not find_mode and not shell_overlay
            if want_mouse != mouse_enabled:
                sys.stdout.write("\x1b[?1000h\x1b[?1006h" if want_mouse else "\x1b[?1006l\x1b[?1000l")
                sys.stdout.flush()
                mouse_enabled = want_mouse

            total_rows, total_cols = display_df.shape
            cur_fmt_state = tab_formats.setdefault(
                title,
                {"comma": set(), "rate": {}, "scale": {}, "dec": {}, "str": {}},
            )
            fmt_comma_cols: set[str] = cur_fmt_state["comma"]
            fmt_rate_cols: dict[str, str] = cur_fmt_state["rate"]
            fmt_scale_cols: dict[str, str] = cur_fmt_state["scale"]
            fmt_dec_cols: dict[str, int] = cur_fmt_state["dec"]
            fmt_str_cols: dict[str, str] = cur_fmt_state["str"]
            cur_filters: dict[str, tuple[str, Any]] = tab_filters.setdefault(title, {})
            cur_sorts: list[tuple[str, bool]] = tab_sorts.setdefault(title, [])
            cur_zoom_col: str | None = tab_zoom.get(title)
            term_size = shutil.get_terminal_size((80, 24))
            term_w = max(40, term_size.columns)
            term_h = max(10, term_size.lines)

            col_names = display_df.columns
            if total_cols > 0:
                selected_col_idx = max(0, min(selected_col_idx, total_cols - 1))
                col_offset = max(0, min(col_offset, total_cols - 1))
                if selected_col_idx < col_offset:
                    col_offset = selected_col_idx
            else:
                selected_col_idx = 0
                col_offset = 0

            stats_lines: list[str] = []
            if shell_overlay:
                stats_lines = shell_overlay
            elif show_stats and total_cols > 0:
                stats_lines = _format_column_stats(display_df, col_names[selected_col_idx])

            # Base chrome (7): Title (1), Header (1), Dtype (1), Divider (1), Top Help Rule (1), Help Bar (1), Bottom Help Rule (1)
            # Plus optional stats/shell drawer and optional pytae> prompt (50/50 split) or notice below the help ribbon
            prompt_extra = 0
            if find_mode or jump_mode or save_mode:
                prompt_extra = 1
            elif cmd_mode or cmd_pane_open:
                prompt_extra = max(4, min(int(term_h * 0.4), term_h - 10))
            elif notice_msg or sel_anchor is not None or cur_filters or cur_sorts:
                prompt_extra = 1
            extra_rows = (len(stats_lines) if stats_lines else 0) + prompt_extra
            visible_data_rows = max(2, term_h - 7 - extra_rows)

            # Bounds check cursor and viewport offsets
            selected_row_idx = max(0, min(selected_row_idx, max(0, total_rows - 1)))
            if selected_row_idx < row_offset:
                row_offset = selected_row_idx
            elif selected_row_idx >= row_offset + visible_data_rows:
                row_offset = selected_row_idx - visible_data_rows + 1
            max_row_offset = max(0, total_rows - visible_data_rows)
            row_offset = max(0, min(row_offset, max_row_offset))

            # Calculate visible column slice based on terminal width
            idx_w = len(f"{max(total_rows, 1):,}") + 2
            rem_w = term_w - idx_w - 1

            # Slice current visible viewport chunk first so column widths fit visible values (e.g. -hist bars)
            chunk = display_df.slice(row_offset, visible_data_rows)

            def _calc_col_width(
                col_name: str,
                _chunk: pl.DataFrame = chunk,
                _rem_w: int = rem_w,
                _fcols: set[str] = fmt_comma_cols,
                _rcols: dict[str, str] = fmt_rate_cols,
                _scols: dict[str, str] = fmt_scale_cols,
                _dcols: dict[str, int] = fmt_dec_cols,
                _stcols: dict[str, str] = fmt_str_cols,
                _zcol: str | None = cur_zoom_col,
                _full_single_out: bool = (title == _OUTPUT_TAB and total_cols == 1),
            ) -> int:
                max_val_len = 0
                use_comma = col_name in _fcols
                r_mode = _rcols.get(col_name)
                s_mode = _scols.get(col_name)
                use_dec = _dcols.get(col_name)
                st_mode = _stcols.get(col_name)
                if _chunk.shape[0] > 0:
                    for v in _chunk[col_name].to_list():
                        vl = len(
                            _format_cell_display(
                                v,
                                fmt_commas=use_comma,
                                rate_mode=r_mode,
                                scale_mode=s_mode,
                                decimals=use_dec,
                                str_mode=st_mode,
                            )
                        )
                        if vl > max_val_len:
                            max_val_len = vl
                cap_w = _rem_w if (_full_single_out or col_name == _zcol) else min(38, _rem_w)
                return min(max(len(col_name), max_val_len, 10) + 2, max(12, cap_w))

            col_widths: list[int] = []
            visible_cols: list[int] = []

            curr_w = 0
            for c_idx in range(col_offset, total_cols):
                cw = _calc_col_width(col_names[c_idx])
                space_needed = cw if not visible_cols else (cw + 1)
                if curr_w + space_needed > rem_w and visible_cols:
                    break
                visible_cols.append(c_idx)
                col_widths.append(cw)
                curr_w += space_needed

            if selected_col_idx >= col_offset + len(visible_cols) and visible_cols:
                # Walk backward from selected_col_idx using actual column widths so
                # selected_col_idx is mathematically guaranteed to fit inside visible_cols
                # even when jumping across columns of varying widths (e.g. `/` jump or `n`/`N`).
                new_offset = selected_col_idx
                used_w = _calc_col_width(col_names[selected_col_idx])
                for c_idx in range(selected_col_idx - 1, -1, -1):
                    cw = _calc_col_width(col_names[c_idx])
                    if used_w + cw + 1 > rem_w:
                        break
                    used_w += cw + 1
                    new_offset = c_idx
                col_offset = new_offset
                visible_cols = []
                col_widths = []
                curr_w = 0
                for c_idx in range(col_offset, total_cols):
                    cw = _calc_col_width(col_names[c_idx])
                    space_needed = cw if not visible_cols else (cw + 1)
                    if curr_w + space_needed > rem_w and visible_cols:
                        break
                    visible_cols.append(c_idx)
                    col_widths.append(cw)
                    curr_w += space_needed

            # Compute active selection rectangle bounds if any (also shown in top banner)
            sel_bounds: tuple[int, int, int, int] | None = None
            sel_label = ""
            if sel_anchor is not None and total_rows > 0:
                a_r = max(0, min(sel_anchor[0], total_rows - 1))
                a_c = max(0, min(sel_anchor[1], total_cols - 1))
                sel_bounds = (
                    min(a_r, selected_row_idx),
                    max(a_r, selected_row_idx),
                    min(a_c, selected_col_idx),
                    max(a_c, selected_col_idx),
                )
                sel_math = _selection_math_summary(display_df, *sel_bounds)
                sel_label = f" · Selected: {sel_bounds[1] - sel_bounds[0] + 1:,}x{sel_bounds[3] - sel_bounds[2] + 1}"
                if not notice_msg and not cmd_mode and not find_mode and sel_math:
                    notice_msg = f"Selected {sel_bounds[1] - sel_bounds[0] + 1:,}x{sel_bounds[3] - sel_bounds[2] + 1}{sel_math}"
            if (
                not notice_msg
                and not cmd_mode
                and not find_mode
                and not jump_mode
                and not save_mode
                and (cur_filters or cur_sorts)
            ):
                notice_msg = _format_view_cli_notice(cur_filters, cur_sorts, total_rows, term_w)

            # Render Screen Buffer (hide cursor during redraw to avoid flicker)
            out: list[str] = ["\x1b[?25l\x1b[H"]  # Move to Top-Left (1,1)

            # 1. Header Banner: pure tab names in `:` mode; `(col k/m)` only when a column is focused in table mode
            table_pane_focused = not cmd_mode
            table_focused = table_pane_focused and grid_cursor_visible
            brand = " "
            real_tabs = [t for t in tab_names if t != _OUTPUT_TAB]
            out_pill_ansi, out_pill_w = _format_tab_bar_ansi(
                [_OUTPUT_TAB],
                0 if title == _OUTPUT_TAB else -1,
                theme,
                pane_focused=table_pane_focused,
            )
            right_seg_ansi = f"{out_pill_ansi} "
            right_w = out_pill_w + 1
            if not real_tabs and total_rows == 0 and total_cols == 0:
                left_txt = f"{brand}(no tables loaded)"
                pad_mid = " " * max(1, term_w - len(left_txt) - right_w)
                out.append(f"\x1b[2K{_TOP_BANNER_STYLE}{left_txt}{pad_mid}{right_seg_ansi}\x1b[0m\n")
            else:
                if (not cmd_pane_open) and table_focused and total_cols > 0:
                    stats_tail = f" (col {selected_col_idx + 1}/{total_cols}){sel_label}"
                elif (not cmd_pane_open) and sel_label:
                    stats_tail = sel_label
                else:
                    stats_tail = ""
                if real_tabs:
                    real_active_i = real_tabs.index(title) if title in real_tabs else -1
                    tab_budget = max(12, term_w - len(brand) - len(stats_tail) - right_w - 2)
                    tabs_ansi, tabs_w = _format_tab_bar_ansi(
                        real_tabs,
                        real_active_i,
                        theme,
                        max_chars=tab_budget,
                        pane_focused=table_pane_focused,
                    )
                else:
                    tabs_ansi, tabs_w = "", 0
                used_w = len(brand) + tabs_w + len(stats_tail)
                if used_w + right_w + 1 > term_w:
                    trim_allow = max(0, term_w - len(brand) - tabs_w - right_w - 1)
                    stats_tail = (stats_tail[: trim_allow - 1] + "…") if trim_allow >= 2 else ""
                    used_w = len(brand) + tabs_w + len(stats_tail)
                pad_mid = " " * max(1, term_w - used_w - right_w)
                out.append(
                    f"\x1b[2K{_TOP_BANNER_STYLE}{brand}{tabs_ansi}{stats_tail}{pad_mid}{right_seg_ansi}\x1b[0m\n"
                )

            # 2. Sticky Header Columns
            idx_header = "#".rjust(idx_w)
            header_parts = [f"{theme.idx}{idx_header}\x1b[0m"]
            dtype_parts = [f"{theme.idx}{''.rjust(idx_w)}\x1b[0m"]

            sort_rank: dict[str, tuple[int, bool]] = {
                c: (idx + 1, is_desc) for idx, (c, is_desc) in enumerate(cur_sorts)
            }
            for i, c_idx in enumerate(visible_cols):
                c_name = col_names[c_idx]
                c_dtype = str(display_df.schema[c_name])
                cw = col_widths[i]
                is_selected = table_focused and c_idx == selected_col_idx
                sort_mark = ""
                if c_name in sort_rank:
                    s_rank, s_desc = sort_rank[c_name]
                    s_arrow = "▼" if s_desc else "▲"
                    sort_mark = f"{s_arrow}{s_rank}" if len(cur_sorts) > 1 else s_arrow

                disp_name = (c_name + sort_mark).ljust(cw)[:cw]
                disp_dtype = f"({c_dtype})".ljust(cw)[:cw]

                if is_selected:
                    header_parts.append(f"{theme.header_sel}{disp_name}\x1b[0m")
                    dtype_parts.append(f"{theme.dtype_sel}{disp_dtype}\x1b[0m")
                else:
                    header_parts.append(f"{theme.header}{disp_name}\x1b[0m")
                    dtype_parts.append(f"{theme.dtype}{disp_dtype}\x1b[0m")

            out.append(f"\x1b[2K{' '.join(header_parts)}\n")
            out.append(f"\x1b[2K{' '.join(dtype_parts)}\n")
            out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m\n")

            # 3. Data Rows
            chunk_rows = chunk.shape[0]
            empty_hints = (
                [
                    " No tables loaded yet. Press ':' (or type below) to load data:",
                    "   p = sample:penguins",
                    "   df = path/to/file.parquet",
                    "   !ls",
                ]
                if not real_tabs
                else (
                    [
                        " [output] is empty — run a command in ':' or press 'i' twice for freq/hist.",
                        " Press 'o' (or Tab) to return to your table.",
                    ]
                    if (title == _OUTPUT_TAB and total_rows == 0 and total_cols == 0)
                    else []
                )
            )
            for r_idx in range(visible_data_rows):
                if r_idx < chunk_rows:
                    abs_row_zero = row_offset + r_idx
                    abs_row_idx = abs_row_zero + 1
                    is_selected_row = table_focused and abs_row_zero == selected_row_idx
                    if is_selected_row:
                        idx_txt = f"▸{abs_row_idx}".rjust(idx_w)
                        row_parts = [f"{theme.idx_sel}{idx_txt}\x1b[0m"]
                    else:
                        row_parts = [f"{theme.idx}{str(abs_row_idx).rjust(idx_w)}\x1b[0m"]
                    for i, c_idx in enumerate(visible_cols):
                        c_name = col_names[c_idx]
                        cw = col_widths[i]
                        val = chunk[c_name][r_idx]
                        val_str = _format_cell_display(
                            val,
                            fmt_commas=(c_name in fmt_comma_cols),
                            rate_mode=fmt_rate_cols.get(c_name),
                            scale_mode=fmt_scale_cols.get(c_name),
                            decimals=fmt_dec_cols.get(c_name),
                            str_mode=fmt_str_cols.get(c_name),
                        )
                        disp_val = val_str.ljust(cw)[:cw]
                        in_sel = (
                            sel_bounds is not None
                            and sel_bounds[0] <= abs_row_zero <= sel_bounds[1]
                            and sel_bounds[2] <= c_idx <= sel_bounds[3]
                        )
                        if is_selected_row and c_idx == selected_col_idx:
                            row_parts.append(f"{theme.header_sel}{disp_val}\x1b[0m")
                        elif in_sel:
                            row_parts.append(f"{theme.block_sel}{disp_val}\x1b[0m")
                        elif is_selected_row:
                            row_parts.append(f"{theme.row_sel}{disp_val}\x1b[0m")
                        elif table_focused and c_idx == selected_col_idx:
                            row_parts.append(f"{theme.dtype_sel}{disp_val}\x1b[0m")
                        elif val is None:
                            row_parts.append(f"{theme.idx}{disp_val}\x1b[0m")
                        else:
                            row_parts.append(disp_val)
                    out.append(f"\x1b[2K{' '.join(row_parts)}\n")
                elif r_idx < len(empty_hints):
                    out.append(f"\x1b[2K{theme.idx}{empty_hints[r_idx][:term_w]}\x1b[0m\n")
                else:
                    out.append(f"\x1b[2K{theme.idx}{'~'.rjust(idx_w)}\x1b[0m\n")

            # 4. Framed Key-Help Ribbon (always visible with ─ above and below), followed by bottom drawer
            cur_col_name = col_names[selected_col_idx] if total_cols > 0 else ""

            ribbon_items: list[tuple[str, str]] = []
            if cmd_mode:
                if hist_search_mode:
                    ribbon_items.extend([
                        ("Enter", "Select"),
                        ("Ctrl+r/↑/↓", "Next Match"),
                    ])
                    ribbon_tail = [("Esc", "Cancel")]
                else:
                    ribbon_items.extend([
                        ("2xEnter/Ctrl+d", "Run"),
                        ("Tab", "Complete"),
                        ("Ctrl+w", "Table"),
                        ("Ctrl+r", "History"),
                    ])
                    ribbon_tail = [("Esc", "100% Table")]
            elif find_mode:
                ribbon_items.extend([
                    ("Enter", "Jump"),
                    ("Tab", "Cycle Scope"),
                ])
                ribbon_tail = [("Esc", "Cancel")]
            elif jump_mode:
                ribbon_items.append(("Enter", "Jump (row, col)"))
                ribbon_tail = [("Esc", "Cancel")]
            elif save_mode:
                ribbon_items.append(("Enter", "Save View"))
                ribbon_tail = [("Esc", "Cancel")]
            else:
                if cmd_pane_open:
                    ribbon_items.append(("Ctrl+w", "Terminal"))
                if len(real_tabs) > 1:
                    ribbon_items.append(("Tab", "Switch"))
                if real_tabs:
                    ribbon_items.append(("o", "Output"))
                if not cmd_pane_open:
                    ribbon_items.append((":", "Terminal"))
                ribbon_items.extend([
                    ("/", "Find"),
                    ("v", "Sel"),
                    ("s/S", "Sort"),
                    ("f/F", "Filter"),
                    ("i", "Stats"),
                    ("c/r/a", "Copy"),
                ])
                if real_tabs or total_rows > 0:
                    ribbon_items.append(("X", "Clear" if title == _OUTPUT_TAB else "Close"))
                ribbon_tail = [("?", "Help"), ("Q", "Exit")]
            help_rendered = _format_help_ribbon(ribbon_items, ribbon_tail, term_w, theme=theme)
            has_below = bool(stats_lines) or cmd_mode or cmd_pane_open or find_mode or jump_mode or save_mode or bool(notice_msg)
            out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m\n")
            out.append(f"\x1b[2K{help_rendered}\n")
            if (cmd_mode or cmd_pane_open) and not (find_mode or jump_mode or save_mode):
                # Unified white-on-black header bar for Terminal (75%) │ Variables (25%)
                show_vars_hdr = term_w >= 100
                vars_hdr_w = max(24, min(42, term_w // 4)) if show_vars_hdr else 0
                term_hdr_w = (term_w - vars_hdr_w - 3) if show_vars_hdr else term_w
                tgt_txt = (
                    f"  target: {cmd_target_tab}"
                    if (cmd_target_tab and cmd_target_tab in tab_frames and title != cmd_target_tab)
                    else ""
                )
                rem_for_cwd = max(8, term_hdr_w - len(tgt_txt) - 5)
                cwd_lbl = _format_cwd_compact(min(56, rem_for_cwd)) or "~"
                term_pill_txt = f" {cwd_lbl} "
                term_pill_style = theme.header_sel if cmd_mode else "\x1b[37;40m"
                term_pill_ansi = f"{term_pill_style}{term_pill_txt}\x1b[0m{_TOP_BANNER_STYLE}"
                left_used = 1 + len(term_pill_txt) + len(tgt_txt)
                left_pad = " " * max(1, term_hdr_w - left_used)
                left_hdr_ansi = f" {term_pill_ansi}{tgt_txt}{left_pad}"
                if show_vars_hdr:
                    vars_hdr_txt = " Variables".ljust(vars_hdr_w)[:vars_hdr_w]
                    out.append(
                        f"\x1b[2K{_TOP_BANNER_STYLE}{left_hdr_ansi} │ \x1b[1;97;40m{vars_hdr_txt}\x1b[0m"
                        + ("\n" if has_below else "")
                    )
                else:
                    out.append(f"\x1b[2K{_TOP_BANNER_STYLE}{left_hdr_ansi}\x1b[0m" + ("\n" if has_below else ""))
            else:
                out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m" + ("\n" if has_below else ""))

            if stats_lines:
                has_after_stats = cmd_mode or cmd_pane_open or find_mode or jump_mode or save_mode or bool(notice_msg)
                drawer_style = theme.drawer_text if shell_overlay else theme.drawer_stats
                for idx_s, s_line in enumerate(stats_lines):
                    is_last_s = idx_s == len(stats_lines) - 1
                    end_nl = "\n" if (not is_last_s or has_after_stats) else ""
                    out.append(f"\x1b[2K{drawer_style}{s_line.ljust(term_w)[:term_w]}\x1b[0m{end_nl}")

            if cmd_mode and hist_search_mode:
                h_prefix = " History search> "
                h_avail = max(8, term_w - len(h_prefix) - 1)
                h_vis = hist_search_buf[-h_avail:] if len(hist_search_buf) > h_avail else hist_search_buf
                out.append("\x1b[2K\n")
                h_row = 1 + sum(seg.count("\n") for seg in out)
                h_col = 1 + len(h_prefix) + len(h_vis)
                out.append(f"\x1b[2K{theme.prompt}{h_prefix}{h_vis}\x1b[0m\n")
                out.append("\x1b[2K\n")
                rem_rows = max(1, prompt_extra - 3)
                if hist_search_matches:
                    cur_match = hist_search_matches[hist_search_pos]
                    m_lines = cur_match.splitlines() or [cur_match]
                    header_m = f" [{hist_search_pos + 1}/{len(hist_search_matches)}] {m_lines[0]}"
                    preview_lines = [header_m, *(f"   {ln}" for ln in m_lines[1:])]
                else:
                    preview_lines = [" (no matching command in history)"]
                for idx_p in range(rem_rows):
                    is_last_p = idx_p == rem_rows - 1
                    if idx_p < len(preview_lines):
                        p_style = theme.notice if hist_search_matches else theme.idx
                        rendered = f"\x1b[2K{p_style}{preview_lines[idx_p][: term_w - 1]}\x1b[0m"
                    else:
                        rendered = "\x1b[2K"
                    out.append(rendered + ("" if is_last_p else "\n"))
                out.append(f"\x1b[{h_row};{h_col}H\x1b[?25h")
            elif (cmd_mode or cmd_pane_open) and not (find_mode or jump_mode or save_mode):
                cmd_cursor = max(0, min(cmd_cursor, len(cmd_buf)))
                c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                first_prefix = " pytae> "
                cont_prefix = " " * len(first_prefix)
                # 75/25 split on wide terminals (>= 100 cols): Left = pytae> code, Right = live Variables HUD
                show_vars_pane = term_w >= 100
                right_w = max(24, min(42, term_w // 4)) if show_vars_pane else 0
                left_w = (term_w - right_w - 3) if show_vars_pane else term_w
                avail_line_w = max(10, left_w - len(first_prefix) - 1)
                var_rows: list[tuple[str, bool]] = (
                    _build_variables_pane_lines(tab_names, tab_frames, py_ns, right_w) if show_vars_pane else []
                )

                # Build left-pane rows: (ansi_text, plain_len)
                left_rendered: list[tuple[str, int]] = []
                cur_term_row: int | None = None
                cur_term_col: int | None = None
                base_out_row = 1 + sum(seg.count("\n") for seg in out)

                notice_rows = 0
                show_notice_below = cmd_mode and bool(notice_msg) and prompt_extra >= 3
                if (not cmd_mode) and notice_msg and prompt_extra >= 2:
                    n_style = (
                        theme.error
                        if notice_msg.startswith(("Command error:", "Save error:", "Reload error:", "Invalid regex:"))
                        else theme.notice
                    )
                    n_txt = f" {notice_msg}"[:left_w]
                    left_rendered.append((f"{n_style}{n_txt.ljust(left_w)}\x1b[0m", left_w))
                    notice_rows = 1
                elif prompt_extra >= 2:
                    left_rendered.append(("", 0))
                    notice_rows = 1

                reserve_below = 2 if show_notice_below else 0
                max_vis_lines = max(1, prompt_extra - notice_rows - reserve_below)
                live_win_start = 0
                if cur_li >= max_vis_lines:
                    live_win_start = cur_li - max_vis_lines + 1
                vis_live = c_lines[live_win_start : live_win_start + max_vis_lines]
                live_style = theme.prompt if cmd_mode else theme.idx

                for idx_v, line_txt in enumerate(vis_live):
                    abs_li = live_win_start + idx_v
                    prefix = first_prefix if abs_li == 0 else cont_prefix
                    if abs_li == cur_li:
                        win_start = (cur_ci - avail_line_w + 1) if cur_ci >= avail_line_w else 0
                        vis_txt = line_txt[win_start : win_start + avail_line_w]
                        rel_cur = cur_ci - win_start
                        cur_term_row = base_out_row + len(left_rendered)
                        cur_term_col = 1 + len(prefix) + rel_cur
                    else:
                        vis_txt = line_txt[:avail_line_w]
                    plain_l = len(prefix) + len(vis_txt)
                    left_rendered.append((f"{live_style}{prefix}{vis_txt}\x1b[0m", plain_l))

                if show_notice_below:
                    n_style = (
                        theme.error
                        if notice_msg.startswith(("Command error:", "Save error:", "Reload error:", "Invalid regex:"))
                        else theme.notice
                    )
                    left_rendered.append(("", 0))
                    n_txt = f" {notice_msg}"[:left_w]
                    left_rendered.append((f"{n_style}{n_txt.ljust(left_w)}\x1b[0m", left_w))

                while len(left_rendered) < prompt_extra:
                    left_rendered.append(("", 0))

                for idx_r in range(prompt_extra):
                    is_last_pane_row = idx_r == prompt_extra - 1
                    l_ansi, l_len = left_rendered[idx_r]
                    if show_vars_pane:
                        l_pad = " " * max(0, left_w - l_len)
                        if idx_r < len(var_rows):
                            v_txt, v_dim = var_rows[idx_r]
                            v_style = theme.idx if v_dim else theme.prompt
                            r_seg = f"{v_style}{v_txt.ljust(right_w)[:right_w]}\x1b[0m"
                        else:
                            r_seg = " " * right_w
                        row_line = f"\x1b[2K{l_ansi}{l_pad}{theme.rule} │ \x1b[0m{r_seg}"
                    else:
                        row_line = f"\x1b[2K{l_ansi}"
                    out.append(row_line + ("" if is_last_pane_row else "\n"))
                if cmd_mode and cur_term_row is not None and cur_term_col is not None:
                    out.append(f"\x1b[{cur_term_row};{cur_term_col}H\x1b[?25h")
            elif find_mode:
                if find_scope == "col":
                    f_prefix = f" Find in '{cur_col_name}' [Tab: scope]> "
                elif find_scope == "all":
                    f_prefix = " Find anywhere [Tab: scope]> "
                else:
                    f_prefix = " Jump to column [Tab: scope]> "
                f_suffix = '  ("exact" | ~regex | Esc: cancel)'
                f_avail = max(8, term_w - len(f_prefix) - len(f_suffix) - 1)
                f_vis = find_buf[-f_avail:] if len(find_buf) > f_avail else find_buf
                f_pad = max(0, term_w - len(f_prefix) - len(f_vis) - 1 - len(f_suffix))
                out.append(
                    f"\x1b[2K{theme.prompt}{f_prefix}{f_vis}\x1b[7m \x1b[27m"
                    f"{theme.ribbon_lbl}{' ' * f_pad}{f_suffix}\x1b[0m"
                )
            elif jump_mode:
                j_prefix = " Jump (row, col)> "
                j_suffix = "  (e.g. 500 | ,12 | 500,revenue)"
                j_avail = max(8, term_w - len(j_prefix) - len(j_suffix) - 1)
                j_vis = jump_buf[-j_avail:] if len(jump_buf) > j_avail else jump_buf
                j_pad = max(0, term_w - len(j_prefix) - len(j_vis) - 1 - len(j_suffix))
                out.append(
                    f"\x1b[2K{theme.prompt}{j_prefix}{j_vis}\x1b[7m \x1b[27m"
                    f"{theme.ribbon_lbl}{' ' * j_pad}{j_suffix}\x1b[0m"
                )
            elif save_mode:
                w_prefix = " Save view> "
                w_suffix = "  (e.g. out.parquet | path/to/out.csv)"
                w_avail = max(8, term_w - len(w_prefix) - len(w_suffix) - 1)
                w_vis = save_buf[-w_avail:] if len(save_buf) > w_avail else save_buf
                w_pad = max(0, term_w - len(w_prefix) - len(w_vis) - 1 - len(w_suffix))
                out.append(
                    f"\x1b[2K{theme.prompt}{w_prefix}{w_vis}\x1b[7m \x1b[27m"
                    f"{theme.ribbon_lbl}{' ' * w_pad}{w_suffix}\x1b[0m"
                )
            elif notice_msg:
                n_style = (
                    theme.error
                    if notice_msg.startswith(("Command error:", "Save error:", "Reload error:", "Invalid regex:"))
                    else theme.notice
                )
                out.append(f"\x1b[2K{n_style} {notice_msg.ljust(term_w - 1)[:term_w - 1]}\x1b[0m")

            sys.stdout.write("".join(out))
            sys.stdout.flush()

            # Handle Keyboard Input
            key = get_key()

            if jump_mode:
                if key in ("esc", "ctrl_c"):
                    jump_mode = False
                    jump_buf = ""
                elif key == "enter":
                    spec = jump_buf.strip()
                    jump_mode = False
                    jump_buf = ""
                    if spec:
                        r_t, c_t, j_err = _parse_jump_target(spec, col_names, total_rows)
                        if j_err:
                            notice_msg = j_err
                        else:
                            if r_t is not None:
                                selected_row_idx = r_t
                                row_offset = max(0, min(r_t - visible_data_rows // 2, max(0, total_rows - visible_data_rows)))
                            if c_t is not None:
                                selected_col_idx = c_t
                            sel_anchor = None
                            sel_visual_mode = False
                            if total_cols > 0:
                                notice_msg = (
                                    f"Jumped to row {selected_row_idx + 1:,}, "
                                    f"col {selected_col_idx + 1}/{total_cols} ('{col_names[selected_col_idx]}')"
                                )
                elif key in ("backspace", "\x7f", "\b"):
                    jump_buf = jump_buf[:-1]
                elif len(key) == 1 and ord(key) >= 32:
                    jump_buf += key
                continue

            if save_mode:
                if key in ("esc", "ctrl_c"):
                    save_mode = False
                    save_buf = ""
                elif key == "enter":
                    raw_target = save_buf.strip()
                    save_mode = False
                    save_buf = ""
                    if raw_target:
                        try:
                            from .cli_parsing import resolve_input_path
                            from .dataframe import DataFrame as _PytaeDF

                            resolved_out = resolve_input_path(raw_target)
                            if not resolved_out.startswith(("s3://", "gs://", "az://", "http://", "https://")):
                                Path(resolved_out).parent.mkdir(parents=True, exist_ok=True)
                            _PytaeDF(display_df).to(resolved_out)
                            notice_msg = f"Saved {display_df.shape[0]:,} r x {display_df.shape[1]} c -> {resolved_out}"
                        except Exception as exc:
                            notice_msg = f"Save error: {str(exc).splitlines()[0]}"
                elif key in ("backspace", "\x7f", "\b"):
                    save_buf = save_buf[:-1]
                elif len(key) == 1 and ord(key) >= 32:
                    save_buf += key
                continue

            if find_mode:
                if key in ("esc", "ctrl_c"):
                    find_mode = False
                    find_buf = ""
                elif key == "\t":
                    find_scope = {"col": "all", "all": "header", "header": "col"}[find_scope]
                elif key == "enter":
                    query = find_buf.strip()
                    find_mode = False
                    find_buf = ""
                    if query and total_cols > 0:
                        f_mode, f_needle, f_regex, f_err = _parse_find_query(query)
                        if f_err:
                            find_matches = []
                            notice_msg = f_err
                        elif find_scope == "header":
                            # Collect all matching column names so n/N cycles through e.g. col_a -> col_a_x
                            if f_mode == "exact":
                                col_hits = [(-1, idx_c) for idx_c, cn in enumerate(col_names) if cn.lower() == f_needle]
                            elif f_mode == "regex" and f_regex is not None:
                                col_hits = [(-1, idx_c) for idx_c, cn in enumerate(col_names) if f_regex.search(cn) is not None]
                            else:
                                col_hits = [(-1, idx_c) for idx_c, cn in enumerate(col_names) if f_needle in cn.lower()]
                            if col_hits:
                                find_matches = col_hits
                                exact_i = (
                                    next(
                                        (i for i, (_, c_i) in enumerate(col_hits) if col_names[c_i].lower() == f_needle),
                                        None,
                                    )
                                    if f_mode == "sub"
                                    else None
                                )
                                if exact_i is not None:
                                    find_match_pos = exact_i
                                else:
                                    find_match_pos = next(
                                        (i for i, (_, c_i) in enumerate(col_hits) if c_i >= selected_col_idx),
                                        0,
                                    )
                                selected_col_idx = find_matches[find_match_pos][1]
                                hit_col = col_names[selected_col_idx]
                                if len(find_matches) > 1:
                                    notice_msg = (
                                        f"Column {find_match_pos + 1}/{len(find_matches)}: '{hit_col}' (n/N: next/prev)"
                                    )
                                else:
                                    notice_msg = f"Column '{hit_col}'"
                            else:
                                find_matches = []
                                notice_msg = f"No column matching '{query}'"
                        elif find_scope == "col" and total_rows > 0:
                            # Search values in focused column only
                            try:
                                mask_s = _match_series_find(display_df[cur_col_name], f_mode, f_needle)
                            except Exception as exc:
                                find_matches = []
                                notice_msg = f"Invalid regex: {str(exc).splitlines()[0]}"
                                continue
                            find_matches = [(r, selected_col_idx) for r in mask_s.arg_true().to_list()]
                            if find_matches:
                                next_i = next(
                                    (i for i, (r, _) in enumerate(find_matches) if r >= selected_row_idx),
                                    0,
                                )
                                find_match_pos = next_i
                                selected_row_idx, selected_col_idx = find_matches[find_match_pos]
                                notice_msg = (
                                    f"Match {find_match_pos + 1}/{len(find_matches)} in '{cur_col_name}' (n/N: next/prev)"
                                )
                            else:
                                notice_msg = f"No value matching '{query}' in '{cur_col_name}'"
                        elif find_scope == "all" and total_rows > 0:
                            # Search values across ALL columns (row-major order)
                            hits: list[tuple[int, int]] = []
                            try:
                                for c_i, cn in enumerate(col_names):
                                    mask_c = _match_series_find(display_df[cn], f_mode, f_needle)
                                    for r_i in mask_c.arg_true().to_list():
                                        hits.append((r_i, c_i))
                            except Exception as exc:
                                find_matches = []
                                notice_msg = f"Invalid regex: {str(exc).splitlines()[0]}"
                                continue
                            hits.sort()
                            find_matches = hits
                            if find_matches:
                                cur_pos = (selected_row_idx, selected_col_idx)
                                next_i = next(
                                    (i for i, pos in enumerate(find_matches) if pos >= cur_pos),
                                    0,
                                )
                                find_match_pos = next_i
                                selected_row_idx, selected_col_idx = find_matches[find_match_pos]
                                hit_col = col_names[selected_col_idx]
                                notice_msg = (
                                    f"Match {find_match_pos + 1}/{len(find_matches)} at '{hit_col}'[{selected_row_idx + 1}] (n/N: next/prev)"
                                )
                            else:
                                notice_msg = f"No value matching '{query}' anywhere in table"
                elif key in ("backspace", "\x7f", "\b"):
                    find_buf = find_buf[:-1]
                elif len(key) == 1 and key.isprintable():
                    find_buf += key
                continue

            if cmd_mode and hist_search_mode:
                def _filter_hist(q: str) -> list[str]:
                    ql = q.lower()
                    seen_h: set[str] = set()
                    res_h: list[str] = []
                    for item in reversed(cmd_history):
                        if item not in seen_h and (not ql or ql in item.lower()):
                            seen_h.add(item)
                            res_h.append(item)
                    return res_h

                if key in ("esc", "ctrl_c"):
                    hist_search_mode = False
                    hist_search_buf = ""
                elif key == "enter":
                    if hist_search_matches:
                        cmd_buf = hist_search_matches[hist_search_pos]
                        cmd_cursor = len(cmd_buf)
                    hist_search_mode = False
                    hist_search_buf = ""
                elif key in ("\x12", "up"):
                    if hist_search_matches:
                        hist_search_pos = (hist_search_pos + 1) % len(hist_search_matches)
                elif key == "down":
                    if hist_search_matches:
                        hist_search_pos = (hist_search_pos - 1) % len(hist_search_matches)
                elif key in ("backspace", "\x7f", "\b"):
                    hist_search_buf = hist_search_buf[:-1]
                    hist_search_matches = _filter_hist(hist_search_buf)
                    hist_search_pos = 0
                elif len(key) == 1 and key.isprintable():
                    hist_search_buf += key
                    hist_search_matches = _filter_hist(hist_search_buf)
                    hist_search_pos = 0
                continue

            if cmd_mode:
                notice_msg = ""
                if key in ("esc", "ctrl_c"):
                    draft_clean = cmd_buf.strip()
                    if draft_clean and (not cmd_history or cmd_history[-1] != draft_clean):
                        cmd_history.append(draft_clean)
                    cmd_mode = False
                    cmd_pane_open = False
                    cmd_buf = ""
                    cmd_cursor = 0
                    cmd_hist_idx = None
                    notice_msg = ""
                elif key == "\x17":  # Ctrl-W: switch focus to top table pane while keeping split & draft open
                    cmd_mode = False
                    cmd_pane_open = True
                    grid_cursor_visible = False
                    notice_msg = ""
                elif key in ("enter", "\x04"):  # Enter (double-Enter on blank last line) or Ctrl-D (run immediately)
                    c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                    should_exec = (
                        key == "\x04"
                        or cmd_buf.strip() == ""
                        or (cur_li == len(c_lines) - 1 and c_lines[cur_li].strip() == "")
                    )
                    if not should_exec:
                        insert_nl = "\n"
                        if re.match(r"^%py(?:\s|$)", cmd_buf.lstrip()):
                            cur_before = c_lines[cur_li][:cur_ci]
                            cur_indent = len(cur_before) - len(cur_before.lstrip(" "))
                            stripped_before = cur_before.strip()
                            if stripped_before.endswith(":"):
                                next_indent = cur_indent + 4
                            elif stripped_before in ("return", "break", "continue", "pass", "raise") or stripped_before.startswith(
                                ("return ", "raise ")
                            ):
                                next_indent = max(0, cur_indent - 4)
                            else:
                                next_indent = cur_indent
                            insert_nl = "\n" + (" " * next_indent)
                        cmd_buf = cmd_buf[:cmd_cursor] + insert_nl + cmd_buf[cmd_cursor:]
                        cmd_cursor += len(insert_nl)
                    else:
                        expr = cmd_buf.strip()
                        cmd_hist_idx = None
                        if not expr:
                            notice_msg = ""
                        else:
                            try:
                                flat_expr = _flatten_pipeline_cmd(expr)
                                if flat_expr.lower() == "theme" or flat_expr.lower().startswith("theme "):
                                    all_themes = _load_all_themes(resolved_theme_path)
                                    t_parts = flat_expr.split(None, 1)
                                    if len(t_parts) == 1:
                                        avail_t = ", ".join(all_themes)
                                        theme_msg = f"Theme: '{theme.name}'  (available: {avail_t} — run: theme <name>)"
                                    else:
                                        req_t = t_parts[1].strip().lower()
                                        if req_t not in all_themes:
                                            raise ValueError(f"Unknown theme '{req_t}'; choose: {', '.join(all_themes)}")
                                        theme = all_themes[req_t]
                                        _save_theme(theme.name, resolved_theme_path)
                                        theme_msg = f"Theme set to '{theme.name}' (saved)"
                                    if not cmd_history or cmd_history[-1] != expr:
                                        cmd_history.append(expr)
                                    out_tdf = _text_to_output_df(theme_msg, col_name="output")
                                    if title in tab_frames:
                                        tab_views[title] = {
                                            "display_df": display_df,
                                            "selected_row_idx": selected_row_idx,
                                            "row_offset": row_offset,
                                            "selected_col_idx": selected_col_idx,
                                            "col_offset": col_offset,
                                        }
                                    tab_frames[_OUTPUT_TAB] = out_tdf
                                    tab_views.pop(_OUTPUT_TAB, None)
                                    tab_filters.pop(_OUTPUT_TAB, None)
                                    tab_sorts.pop(_OUTPUT_TAB, None)
                                    tab_zoom.pop(_OUTPUT_TAB, None)
                                    tab_sources.pop(_OUTPUT_TAB, None)
                                    tab_cmds[_OUTPUT_TAB] = flat_expr
                                    active_tab_idx = tab_names.index(_OUTPUT_TAB)
                                    title = _OUTPUT_TAB
                                    raw_df = out_tdf
                                    display_df = out_tdf
                                    selected_row_idx = 0
                                    row_offset = 0
                                    selected_col_idx = 0
                                    col_offset = 0
                                    notice_msg = ""
                                    cmd_buf = ""
                                    cmd_cursor = 0
                                    continue
                                at_inspect_m = re.match(r"^@([A-Za-z_][A-Za-z0-9_]*)$", flat_expr)
                                if at_inspect_m is not None:
                                    v_name = at_inspect_m.group(1)
                                    if v_name in py_ns:
                                        v_obj = py_ns[v_name]
                                        maybe_vdf = _maybe_extract_polars(v_obj)
                                        if maybe_vdf is not None:
                                            at_df = maybe_vdf
                                        elif isinstance(v_obj, dict):
                                            at_df = pl.DataFrame(
                                                {
                                                    "key": [str(k_d) for k_d in v_obj],
                                                    "value": [str(v_d) for v_d in v_obj.values()],
                                                }
                                            )
                                        elif isinstance(v_obj, (list, tuple, set)):
                                            at_df = pl.DataFrame({v_name: [str(it) for it in v_obj]})
                                        else:
                                            at_df = _text_to_output_df(str(v_obj), col_name=v_name)
                                    elif v_name in tab_frames:
                                        at_df = tab_frames[v_name]
                                    else:
                                        raise ValueError(f"Variable '{v_name}' is not defined.")
                                    if not cmd_history or cmd_history[-1] != expr:
                                        cmd_history.append(expr)
                                    if title in tab_frames:
                                        tab_views[title] = {
                                            "display_df": display_df,
                                            "selected_row_idx": selected_row_idx,
                                            "row_offset": row_offset,
                                            "selected_col_idx": selected_col_idx,
                                            "col_offset": col_offset,
                                        }
                                    tab_frames[_OUTPUT_TAB] = at_df
                                    tab_views.pop(_OUTPUT_TAB, None)
                                    tab_filters.pop(_OUTPUT_TAB, None)
                                    tab_sorts.pop(_OUTPUT_TAB, None)
                                    tab_zoom.pop(_OUTPUT_TAB, None)
                                    tab_sources.pop(_OUTPUT_TAB, None)
                                    tab_cmds[_OUTPUT_TAB] = flat_expr
                                    active_tab_idx = tab_names.index(_OUTPUT_TAB)
                                    title = _OUTPUT_TAB
                                    raw_df = at_df
                                    display_df = at_df
                                    selected_row_idx = 0
                                    row_offset = 0
                                    selected_col_idx = 0
                                    col_offset = 0
                                    notice_msg = ""
                                    cmd_buf = ""
                                    cmd_cursor = 0
                                    continue
                                if flat_expr.startswith("!"):
                                    if not cmd_history or cmd_history[-1] != expr:
                                        cmd_history.append(expr)
                                    sh_lines, sh_notice = _run_shell_cmd(flat_expr)
                                    sh_body = "\n".join(
                                        ln.lstrip() for ln in sh_lines if not ln.strip().startswith("[Press Esc")
                                    ) if sh_lines else sh_notice
                                    sh_df = _text_to_output_df(sh_body or "(ok)", col_name="output")
                                    if title in tab_frames:
                                        tab_views[title] = {
                                            "display_df": display_df,
                                            "selected_row_idx": selected_row_idx,
                                            "row_offset": row_offset,
                                            "selected_col_idx": selected_col_idx,
                                            "col_offset": col_offset,
                                        }
                                    tab_frames[_OUTPUT_TAB] = sh_df
                                    tab_views.pop(_OUTPUT_TAB, None)
                                    tab_filters.pop(_OUTPUT_TAB, None)
                                    tab_sorts.pop(_OUTPUT_TAB, None)
                                    tab_zoom.pop(_OUTPUT_TAB, None)
                                    tab_sources.pop(_OUTPUT_TAB, None)
                                    tab_cmds[_OUTPUT_TAB] = flat_expr
                                    active_tab_idx = tab_names.index(_OUTPUT_TAB)
                                    title = _OUTPUT_TAB
                                    raw_df = sh_df
                                    display_df = sh_df
                                    selected_row_idx = 0
                                    row_offset = 0
                                    selected_col_idx = 0
                                    col_offset = 0
                                    notice_msg = ""
                                    cmd_buf = ""
                                    cmd_cursor = 0
                                    continue
                                if re.match(r"^%py(?:\s|$)", expr):
                                    py_code = re.sub(r"^%py[ \t]*\r?\n?", "", expr, count=1)
                                    assigned_tabs, py_out_df, py_text = _run_py_magic(
                                        py_code, py_ns, tab_frames, cmd_target_tab or title
                                    )
                                    if not cmd_history or cmd_history[-1] != expr:
                                        cmd_history.append(expr)
                                    focus_tab: str | None = None
                                    if py_out_df is None and py_text:
                                        py_out_df = _text_to_output_df(py_text, col_name="output")
                                    if assigned_tabs or py_out_df is not None:
                                        if title in tab_frames:
                                            tab_views[title] = {
                                                "display_df": display_df,
                                                "selected_row_idx": selected_row_idx,
                                                "row_offset": row_offset,
                                                "selected_col_idx": selected_col_idx,
                                                "col_offset": col_offset,
                                            }
                                        for t_k, py_tab_df in assigned_tabs:
                                            tab_frames[t_k] = py_tab_df
                                            tab_views.pop(t_k, None)
                                            tab_filters.pop(t_k, None)
                                            tab_sorts.pop(t_k, None)
                                            tab_zoom.pop(t_k, None)
                                            tab_sources.pop(t_k, None)
                                            tab_cmds.pop(t_k, None)
                                            _add_real_tab(t_k)
                                            focus_tab = t_k
                                        if py_out_df is not None:
                                            tab_frames[_OUTPUT_TAB] = py_out_df
                                            tab_views.pop(_OUTPUT_TAB, None)
                                            tab_filters.pop(_OUTPUT_TAB, None)
                                            tab_sorts.pop(_OUTPUT_TAB, None)
                                            tab_zoom.pop(_OUTPUT_TAB, None)
                                            tab_sources.pop(_OUTPUT_TAB, None)
                                            tab_cmds[_OUTPUT_TAB] = "%py"
                                            focus_tab = _OUTPUT_TAB
                                        if focus_tab is not None:
                                            active_tab_idx = tab_names.index(focus_tab)
                                            title = focus_tab
                                            if title != _OUTPUT_TAB:
                                                last_source_tab = title
                                                cmd_target_tab = title
                                            raw_df = tab_frames[title]
                                            display_df = raw_df
                                            selected_row_idx = 0
                                            row_offset = 0
                                            selected_col_idx = 0
                                            col_offset = 0
                                    notice_msg = ""
                                    cmd_buf = ""
                                    cmd_cursor = 0
                                    continue
                                sql_m = re.match(
                                    r"^(?:([A-Za-z_][A-Za-z0-9_]*)\s*=\s*)?%sql(?:\s|$)",
                                    expr,
                                    flags=re.IGNORECASE,
                                )
                                if sql_m is not None:
                                    sql_target = sql_m.group(1) or _OUTPUT_TAB
                                    sql_body = expr[sql_m.end() :].strip()
                                    sql_df = _run_sql_magic(sql_body, tab_frames, cmd_target_tab or title)
                                    if not cmd_history or cmd_history[-1] != expr:
                                        cmd_history.append(expr)
                                    if title in tab_frames:
                                        tab_views[title] = {
                                            "display_df": display_df,
                                            "selected_row_idx": selected_row_idx,
                                            "row_offset": row_offset,
                                            "selected_col_idx": selected_col_idx,
                                            "col_offset": col_offset,
                                        }
                                    tab_frames[sql_target] = sql_df
                                    tab_views.pop(sql_target, None)
                                    tab_filters.pop(sql_target, None)
                                    tab_sorts.pop(sql_target, None)
                                    tab_zoom.pop(sql_target, None)
                                    tab_sources.pop(sql_target, None)
                                    if sql_target == _OUTPUT_TAB:
                                        tab_cmds[_OUTPUT_TAB] = "%sql"
                                    else:
                                        tab_cmds.pop(sql_target, None)
                                        _add_real_tab(sql_target)
                                    active_tab_idx = tab_names.index(sql_target)
                                    title = sql_target
                                    if title != _OUTPUT_TAB:
                                        last_source_tab = title
                                        cmd_target_tab = title
                                    raw_df = sql_df
                                    display_df = sql_df
                                    selected_row_idx = 0
                                    row_offset = 0
                                    selected_col_idx = 0
                                    col_offset = 0
                                    notice_msg = ""
                                    cmd_buf = ""
                                    cmd_cursor = 0
                                    continue
                                # Source table is ALWAYS the locked target tab from when ':' opened
                                src_df = tab_frames.get(cmd_target_tab, raw_df) if cmd_target_tab else raw_df
                                assign_m = _TAB_ASSIGN_RE.match(flat_expr)
                                assigned_source_path: str | None = None
                                if assign_m is not None:
                                    t_name, t_rhs = assign_m.group(1), assign_m.group(2)
                                    rhs_s = t_rhs.strip()
                                    if rhs_s and rhs_s not in tab_frames and not rhs_s.startswith("-") and " -" not in rhs_s:
                                        assigned_source_path = rhs_s.strip("\"'")
                                    new_df, status_text = _load_or_eval_tab_rhs(
                                        src_df, t_rhs, tables=tab_frames, py_ns=py_ns
                                    )
                                    cmd_label_val = ""
                                else:
                                    if not real_tabs:
                                        raise ValueError("No table loaded yet — load one first, e.g. p = sample:penguins")
                                    t_name = _OUTPUT_TAB
                                    real_tab_map = {k: v for k, v in tab_frames.items() if k != _OUTPUT_TAB}
                                    new_df, status_text = _apply_view(
                                        src_df,
                                        expr,
                                        None,
                                        False,
                                        tables=real_tab_map if len(real_tab_map) > 1 else None,
                                        py_ns=py_ns,
                                    )
                                    cmd_label_val = flat_expr
                                if not cmd_history or cmd_history[-1] != expr:
                                    cmd_history.append(expr)
                                if new_df is None:
                                    t_name = _OUTPUT_TAB
                                    new_df = _text_to_output_df(status_text or "(ok)", cmd_hint=flat_expr, col_name="output")
                                    cmd_label_val = flat_expr
                                # Save current tab's view & cursor before switching to target tab
                                if title in tab_frames:
                                    tab_views[title] = {
                                        "display_df": display_df,
                                        "selected_row_idx": selected_row_idx,
                                        "row_offset": row_offset,
                                        "selected_col_idx": selected_col_idx,
                                        "col_offset": col_offset,
                                    }
                                tab_frames[t_name] = new_df
                                tab_views.pop(t_name, None)
                                tab_filters.pop(t_name, None)
                                tab_sorts.pop(t_name, None)
                                tab_zoom.pop(t_name, None)
                                if assigned_source_path is not None:
                                    tab_sources[t_name] = assigned_source_path
                                else:
                                    tab_sources.pop(t_name, None)
                                if cmd_label_val:
                                    tab_cmds[t_name] = cmd_label_val
                                else:
                                    tab_cmds.pop(t_name, None)
                                if t_name != _OUTPUT_TAB:
                                    _add_real_tab(t_name)
                                active_tab_idx = tab_names.index(t_name)
                                title = t_name
                                if title != _OUTPUT_TAB:
                                    last_source_tab = title
                                    cmd_target_tab = title
                                raw_df = new_df
                                display_df = new_df
                                selected_row_idx = 0
                                row_offset = 0
                                selected_col_idx = 0
                                col_offset = 0
                                notice_msg = ""
                            except Exception as exc:
                                if not cmd_history or cmd_history[-1] != expr:
                                    cmd_history.append(expr)
                                cmd_mode = True
                                cmd_buf = expr
                                cmd_cursor = len(cmd_buf)
                                notice_msg = f"Command error: {str(exc).splitlines()[0]}"
                                continue
                        cmd_buf = ""
                        cmd_cursor = 0
                elif key == "up":
                    c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                    if cur_li > 0:
                        cmd_cursor = _line_col_to_cursor(c_lines, cur_li - 1, cur_ci)
                    elif cmd_history:
                        if cmd_hist_idx is None:
                            cmd_draft = cmd_buf
                            cmd_hist_idx = len(cmd_history) - 1
                        elif cmd_hist_idx > 0:
                            cmd_hist_idx -= 1
                        cmd_buf = cmd_history[cmd_hist_idx]
                        cmd_cursor = len(cmd_buf)
                elif key == "down":
                    c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                    if cur_li < len(c_lines) - 1:
                        cmd_cursor = _line_col_to_cursor(c_lines, cur_li + 1, cur_ci)
                    elif cmd_hist_idx is not None:
                        if cmd_hist_idx < len(cmd_history) - 1:
                            cmd_hist_idx += 1
                            cmd_buf = cmd_history[cmd_hist_idx]
                        else:
                            cmd_hist_idx = None
                            cmd_buf = cmd_draft
                        cmd_cursor = len(cmd_buf)
                elif key in ("left", "\x02"):  # Left / Ctrl-B
                    cmd_cursor = max(0, cmd_cursor - 1)
                elif key in ("right", "\x06"):  # Right / Ctrl-F
                    cmd_cursor = min(len(cmd_buf), cmd_cursor + 1)
                elif key in ("home", "\x01"):  # Home / Ctrl-A: start of current line
                    c_lines, cur_li, _ = _cursor_line_col(cmd_buf, cmd_cursor)
                    cmd_cursor = _line_col_to_cursor(c_lines, cur_li, 0)
                elif key in ("end", "\x05"):  # End / Ctrl-E: end of current line
                    c_lines, cur_li, _ = _cursor_line_col(cmd_buf, cmd_cursor)
                    cmd_cursor = _line_col_to_cursor(c_lines, cur_li, len(c_lines[cur_li]))
                elif key in ("backspace", "\x7f", "\b"):
                    if cmd_cursor > 0:
                        del_n = 1
                        if re.match(r"^%py(?:\s|$)", cmd_buf.lstrip()):
                            c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                            if cur_ci >= 4 and c_lines[cur_li][:cur_ci] == " " * cur_ci and cur_ci % 4 == 0:
                                del_n = 4
                        cmd_buf = cmd_buf[: cmd_cursor - del_n] + cmd_buf[cmd_cursor:]
                        cmd_cursor -= del_n
                elif key == "\x12":  # Ctrl-R: reverse history search
                    hist_search_mode = True
                    hist_search_buf = ""
                    hist_search_matches = list(dict.fromkeys(reversed(cmd_history)))
                    hist_search_pos = 0
                elif key == "delete":
                    if cmd_cursor < len(cmd_buf):
                        cmd_buf = cmd_buf[:cmd_cursor] + cmd_buf[cmd_cursor + 1 :]
                elif key == "\t":  # Tab completion (or 4-space indent in %py leading whitespace)
                    c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                    if re.match(r"^%py(?:\s|$)", cmd_buf.lstrip()) and c_lines[cur_li][:cur_ci].strip() == "":
                        cmd_buf = cmd_buf[:cmd_cursor] + "    " + cmd_buf[cmd_cursor:]
                        cmd_cursor += 4
                    else:
                        comp_cols: list[str] = []
                        for t_df in (tab_frames.get(cmd_target_tab), tab_frames.get(title)):
                            if t_df is not None:
                                for col_c in t_df.columns:
                                    if col_c not in comp_cols:
                                        comp_cols.append(col_c)
                        cmd_buf, cmd_cursor, notice_msg = _complete_cmd_token(
                            cmd_buf, cmd_cursor, comp_cols or list(raw_df.columns), tab_names, list(all_themes)
                        )
                elif key == "\x19":  # Ctrl-Y: copy command buffer to clipboard
                    if cmd_buf.strip() and copy_fn(_flatten_pipeline_cmd(cmd_buf)):
                        notice_msg = "Copied command to clipboard"
                elif key == "\x15":  # Ctrl-U: clear entire command buffer
                    cmd_buf = ""
                    cmd_cursor = 0
                elif key == "\x0b":  # Ctrl-K: clear to end of current line
                    c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                    c_lines[cur_li] = c_lines[cur_li][:cur_ci]
                    cmd_buf = "\n".join(c_lines)
                elif len(key) == 1 and key.isprintable():
                    cmd_buf = cmd_buf[:cmd_cursor] + key + cmd_buf[cmd_cursor:]
                    cmd_cursor += 1
                continue

            # Clear transient notice on next navigation/action key
            notice_msg = ""

            if shell_overlay and key in ("esc", "enter", "?"):
                shell_overlay = []
                continue

            if key == "?":
                show_stats = False
                shell_overlay = _format_help_overlay()
                continue

            if show_stats and key in ("esc", "enter"):
                show_stats = False
                continue

            if sel_anchor is not None and key == "esc":
                sel_anchor = None
                sel_visual_mode = False
                continue

            if key not in ("\t", "shift_tab", "o", "", "esc", "Q", "ctrl_c", ":", "\x17", "?"):
                grid_cursor_visible = True
            if key in ("Q", "ctrl_c"):
                break
            elif key == "esc" and cmd_pane_open:
                draft_clean = cmd_buf.strip()
                if draft_clean and (not cmd_history or cmd_history[-1] != draft_clean):
                    cmd_history.append(draft_clean)
                cmd_pane_open = False
                cmd_buf = ""
                cmd_cursor = 0
                cmd_hist_idx = None
                continue
            elif key == "" or key == "esc":
                continue
            elif key == "mouse_down":
                if not sel_visual_mode:
                    sel_anchor = None
                if total_rows > 0:
                    selected_row_idx = min(total_rows - 1, selected_row_idx + 3)
            elif key == "mouse_up":
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = max(0, selected_row_idx - 3)
            elif key == "mouse_right":
                if not sel_visual_mode:
                    sel_anchor = None
                if selected_col_idx < total_cols - 1:
                    selected_col_idx += 1
            elif key == "mouse_left":
                if not sel_visual_mode:
                    sel_anchor = None
                if selected_col_idx > 0:
                    selected_col_idx -= 1
            elif key.startswith("mouse_click:"):
                parts_mc = key.split(":")
                if len(parts_mc) == 3:
                    mx = int(parts_mc[1])
                    my = int(parts_mc[2])
                    if not sel_visual_mode:
                        sel_anchor = None
                    # Data rows start at terminal row 5 (1: banner, 2: header, 3: dtype, 4: divider)
                    if 5 <= my < 5 + chunk_rows:
                        selected_row_idx = row_offset + (my - 5)
                    # Map terminal column x to visible column index
                    col_x = idx_w + 2  # 1-based start of first data column after index gutter + space
                    for i_c, c_idx in enumerate(visible_cols):
                        cw = col_widths[i_c]
                        if col_x <= mx < col_x + cw:
                            selected_col_idx = c_idx
                            break
                        col_x += cw + 1
            elif key == "q":
                notice_msg = "Press 'Q' (Shift+q) or Ctrl+C to exit"
            elif key in ("shift_down", "shift_up", "shift_right", "shift_left"):
                if sel_anchor is None:
                    sel_anchor = (selected_row_idx, selected_col_idx)
                    sel_visual_mode = False
                if key == "shift_down" and total_rows > 0:
                    selected_row_idx = min(total_rows - 1, selected_row_idx + 1)
                elif key == "shift_up":
                    selected_row_idx = max(0, selected_row_idx - 1)
                elif key == "shift_right" and selected_col_idx < total_cols - 1:
                    selected_col_idx += 1
                elif key == "shift_left" and selected_col_idx > 0:
                    selected_col_idx -= 1
            elif key == "v":
                if sel_anchor is not None:
                    sel_anchor = None
                    sel_visual_mode = False
                else:
                    sel_anchor = (selected_row_idx, selected_col_idx)
                    sel_visual_mode = True
            elif key in ("down", "j"):
                if not sel_visual_mode:
                    sel_anchor = None
                if total_rows > 0:
                    selected_row_idx = min(total_rows - 1, selected_row_idx + 1)
            elif key in ("up", "k"):
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = max(0, selected_row_idx - 1)
            elif key in ("page_down", "d"):
                if not sel_visual_mode:
                    sel_anchor = None
                if total_rows > 0:
                    selected_row_idx = min(total_rows - 1, selected_row_idx + visible_data_rows)
            elif key in ("page_up", "u"):
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = max(0, selected_row_idx - visible_data_rows)
            elif key == "home":
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = 0
                row_offset = 0
            elif key == "g":
                # Cycle 4 table corners clockwise: (R1,C1) -> (R1,Clast) -> (Rlast,Clast) -> (Rlast,C1)
                if not sel_visual_mode:
                    sel_anchor = None
                if total_rows > 0 and total_cols > 0:
                    last_r = total_rows - 1
                    last_c = total_cols - 1
                    corners = list(dict.fromkeys([(0, 0), (0, last_c), (last_r, last_c), (last_r, 0)]))
                    cur_rc = (selected_row_idx, selected_col_idx)
                    if cur_rc in corners:
                        next_r, next_c = corners[(corners.index(cur_rc) + 1) % len(corners)]
                    else:
                        next_r, next_c = 0, 0
                    selected_row_idx, selected_col_idx = next_r, next_c
                    row_offset = 0 if next_r == 0 else max(0, total_rows - visible_data_rows)
                    if next_c == 0:
                        col_offset = 0
            elif key == "end":
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = max(0, total_rows - 1)
                row_offset = max_row_offset
            elif key in ("right", "l"):
                if not sel_visual_mode:
                    sel_anchor = None
                if selected_col_idx < total_cols - 1:
                    selected_col_idx += 1
            elif key in ("left", "h"):
                if not sel_visual_mode:
                    sel_anchor = None
                if selected_col_idx > 0:
                    selected_col_idx -= 1
            elif key == "]":
                if not sel_visual_mode:
                    sel_anchor = None
                if total_cols > 0:
                    step_c = max(1, len(visible_cols))
                    selected_col_idx = min(total_cols - 1, selected_col_idx + step_c)
            elif key == "[":
                if not sel_visual_mode:
                    sel_anchor = None
                if total_cols > 0:
                    step_c = max(1, len(visible_cols))
                    selected_col_idx = max(0, selected_col_idx - step_c)
            elif key in ("\t", "shift_tab") and real_tabs:
                # Cycle ONLY through real loaded tables (never detour into `[output]`)
                tab_views[title] = {
                    "display_df": display_df,
                    "selected_row_idx": selected_row_idx,
                    "row_offset": row_offset,
                    "selected_col_idx": selected_col_idx,
                    "col_offset": col_offset,
                }
                if title == _OUTPUT_TAB:
                    next_real = last_source_tab if last_source_tab in real_tabs else real_tabs[0]
                elif len(real_tabs) > 1:
                    r_idx_t = real_tabs.index(title)
                    delta = -1 if key == "shift_tab" else 1
                    next_real = real_tabs[(r_idx_t + delta) % len(real_tabs)]
                else:
                    next_real = title
                title = next_real
                active_tab_idx = tab_names.index(title)
                last_source_tab = title
                cmd_target_tab = title
                raw_df = tab_frames[title]
                saved = tab_views.get(title)
                if saved is not None:
                    display_df = saved["display_df"]
                    selected_row_idx = saved["selected_row_idx"]
                    row_offset = saved["row_offset"]
                    selected_col_idx = saved["selected_col_idx"]
                    col_offset = saved["col_offset"]
                else:
                    display_df = raw_df
                    selected_row_idx = 0
                    row_offset = 0
                    selected_col_idx = 0
                    col_offset = 0
                sel_anchor = None
                sel_visual_mode = False
                grid_cursor_visible = False
            elif key == "o":
                # Dedicated toggle between current real table and `[output]` scratchpad
                if title == _OUTPUT_TAB:
                    if real_tabs:
                        tab_views[title] = {
                            "display_df": display_df,
                            "selected_row_idx": selected_row_idx,
                            "row_offset": row_offset,
                            "selected_col_idx": selected_col_idx,
                            "col_offset": col_offset,
                        }
                        title = last_source_tab if last_source_tab in real_tabs else real_tabs[0]
                        active_tab_idx = tab_names.index(title)
                        raw_df = tab_frames[title]
                        saved = tab_views.get(title)
                        if saved is not None:
                            display_df = saved["display_df"]
                            selected_row_idx = saved["selected_row_idx"]
                            row_offset = saved["row_offset"]
                            selected_col_idx = saved["selected_col_idx"]
                            col_offset = saved["col_offset"]
                        else:
                            display_df = raw_df
                            selected_row_idx = 0
                            row_offset = 0
                            selected_col_idx = 0
                            col_offset = 0
                        sel_anchor = None
                        sel_visual_mode = False
                        grid_cursor_visible = False
                else:
                    tab_views[title] = {
                        "display_df": display_df,
                        "selected_row_idx": selected_row_idx,
                        "row_offset": row_offset,
                        "selected_col_idx": selected_col_idx,
                        "col_offset": col_offset,
                    }
                    last_source_tab = title
                    title = _OUTPUT_TAB
                    active_tab_idx = tab_names.index(_OUTPUT_TAB)
                    raw_df = tab_frames[_OUTPUT_TAB]
                    saved = tab_views.get(_OUTPUT_TAB)
                    if saved is not None:
                        display_df = saved["display_df"]
                        selected_row_idx = saved["selected_row_idx"]
                        row_offset = saved["row_offset"]
                        selected_col_idx = saved["selected_col_idx"]
                        col_offset = saved["col_offset"]
                    else:
                        display_df = raw_df
                        selected_row_idx = 0
                        row_offset = 0
                        selected_col_idx = 0
                        col_offset = 0
                    sel_anchor = None
                    sel_visual_mode = False
                    grid_cursor_visible = False
            elif key == "s":
                # Cumulative multi-column sort toggle on focused column: asc -> desc -> remove
                if total_cols > 0:
                    sel_anchor = None
                    sel_visual_mode = False
                    target_col = col_names[selected_col_idx]
                    existing_i = next((i for i, (c, _) in enumerate(cur_sorts) if c == target_col), None)
                    if existing_i is None:
                        cur_sorts.append((target_col, False))
                    elif not cur_sorts[existing_i][1]:
                        cur_sorts[existing_i] = (target_col, True)
                    else:
                        cur_sorts.pop(existing_i)
                    display_df = _apply_quick_filters_and_sort(raw_df, cur_filters, cur_sorts)
                    selected_row_idx = 0
                    row_offset = 0
                    notice_msg = _format_view_cli_notice(cur_filters, cur_sorts, display_df.shape[0], term_w, cleared_kind="sort")
            elif key == "S":
                # Clear all sorts on active tab immediately
                if cur_sorts:
                    cur_sorts.clear()
                    display_df = _apply_quick_filters_and_sort(raw_df, cur_filters, cur_sorts)
                    sel_anchor = None
                    sel_visual_mode = False
                    selected_row_idx = 0
                    row_offset = 0
                    notice_msg = _format_view_cli_notice(cur_filters, cur_sorts, display_df.shape[0], term_w, cleared_kind="sort")
                else:
                    notice_msg = "No active sorts"
            elif key == "f":
                # Quick cell filter cycle on focused column: == -> != -> remove (AND-stacked per tab)
                if total_cols > 0:
                    target_c = col_names[selected_col_idx]
                    prev_entry = cur_filters.get(target_c)
                    changed = False
                    if prev_entry is not None:
                        prev_op, prev_val = prev_entry
                        if prev_op == "==":
                            cur_filters[target_c] = ("!=", prev_val)
                        else:
                            cur_filters.pop(target_c, None)
                        changed = True
                    elif total_rows == 0:
                        notice_msg = "No rows to filter on (press F to clear active filters)"
                    else:
                        cell_val = display_df[target_c][selected_row_idx]
                        cur_filters[target_c] = ("==", cell_val)
                        changed = True
                    if changed:
                        try:
                            display_df = _apply_quick_filters_and_sort(raw_df, cur_filters, cur_sorts)
                            sel_anchor = None
                            sel_visual_mode = False
                            selected_row_idx = 0
                            row_offset = 0
                            notice_msg = _format_view_cli_notice(cur_filters, cur_sorts, display_df.shape[0], term_w, cleared_kind="filter")
                        except Exception as exc:
                            if prev_entry is None:
                                cur_filters.pop(target_c, None)
                            else:
                                cur_filters[target_c] = prev_entry
                            notice_msg = f"Cannot filter '{target_c}': {str(exc).splitlines()[0]}"
            elif key == "F":
                # Clear all quick filters on active tab
                if cur_filters:
                    cur_filters.clear()
                    display_df = _apply_quick_filters_and_sort(raw_df, cur_filters, cur_sorts)
                    sel_anchor = None
                    sel_visual_mode = False
                    selected_row_idx = 0
                    row_offset = 0
                    notice_msg = _format_view_cli_notice(cur_filters, cur_sorts, display_df.shape[0], term_w, cleared_kind="filter")
                else:
                    notice_msg = "No active quick filters"
            elif key == "\x19":
                # Ctrl+y in table mode: copy runnable Pytae CLI snippet for active quick filters & sorts
                cli_snippet = _build_pytae_view_cli(cur_filters, cur_sorts)
                if not cli_snippet:
                    notice_msg = "No active filters or sorts to copy"
                elif copy_fn(cli_snippet):
                    notice_msg = f"Copied CLI: {cli_snippet}"
                else:
                    notice_msg = "Clipboard unavailable"
            elif key == "enter":
                # Peek full untruncated cell value in bottom drawer
                if total_rows > 0 and total_cols > 0:
                    val = display_df[cur_col_name][selected_row_idx]
                    val_str = "null" if val is None else str(val)
                    wrap_w = max(20, term_w - 2)
                    wrapped: list[str] = [f" Cell '{cur_col_name}'[{selected_row_idx + 1}]:"]
                    for raw_ln in val_str.splitlines() or [""]:
                        for pos in range(0, max(1, len(raw_ln)), wrap_w):
                            wrapped.append(f" {raw_ln[pos : pos + wrap_w]}")
                    max_drawer = max(6, term_h - 10)
                    if len(wrapped) > max_drawer:
                        wrapped = wrapped[:max_drawer] + [f" ... ({len(wrapped) - max_drawer} more lines)"]
                    wrapped.append(" [Press Esc / Enter to close]")
                    shell_overlay = wrapped
                    show_stats = False
            elif key == "/":
                sel_anchor = None
                sel_visual_mode = False
                show_stats = False
                shell_overlay = []
                find_mode = True
                find_scope = "col"
                find_buf = ""
            elif key == "n" and find_matches:
                find_match_pos = (find_match_pos + 1) % len(find_matches)
                m_row, m_col = find_matches[find_match_pos]
                selected_col_idx = m_col
                hit_col = col_names[selected_col_idx] if selected_col_idx < len(col_names) else ""
                if m_row >= 0:
                    selected_row_idx = m_row
                    notice_msg = f"Match {find_match_pos + 1}/{len(find_matches)} at '{hit_col}'[{selected_row_idx + 1}]"
                else:
                    notice_msg = f"Column {find_match_pos + 1}/{len(find_matches)}: '{hit_col}'"
            elif key == "N" and find_matches:
                find_match_pos = (find_match_pos - 1) % len(find_matches)
                m_row, m_col = find_matches[find_match_pos]
                selected_col_idx = m_col
                hit_col = col_names[selected_col_idx] if selected_col_idx < len(col_names) else ""
                if m_row >= 0:
                    selected_row_idx = m_row
                    notice_msg = f"Match {find_match_pos + 1}/{len(find_matches)} at '{hit_col}'[{selected_row_idx + 1}]"
                else:
                    notice_msg = f"Column {find_match_pos + 1}/{len(find_matches)}: '{hit_col}'"
            elif key == "\x17" and cmd_pane_open:
                # Ctrl-W in table focus: return focus to the open command pane (preserving draft)
                sel_anchor = None
                sel_visual_mode = False
                show_stats = False
                shell_overlay = []
                cmd_mode = True
            elif key == ":":
                sel_anchor = None
                sel_visual_mode = False
                show_stats = False
                shell_overlay = []
                cmd_mode = True
                if not cmd_pane_open:
                    cmd_pane_open = True
                    cmd_target_tab = (last_source_tab if title == _OUTPUT_TAB else title) if real_tabs else ""
                    cmd_buf = ""
                    cmd_cursor = 0
                    cmd_hist_idx = None
                    cmd_draft = ""
            elif key == "i":
                if not show_stats:
                    show_stats = True
                    if total_cols > 0:
                        k_lbl = "hist" if display_df.schema[col_names[selected_col_idx]].is_numeric() else "freq"
                        notice_msg = f"Press 'i' again for full {k_lbl} table, or Esc to close"
                elif total_cols > 0 and total_rows > 0:
                    # 2nd tap `i`: promote to full freq (non-numeric) or hist (numeric) in 'result' tab
                    target_c = col_names[selected_col_idx]
                    show_stats = False
                    try:
                        bd_df, bd_kind = _build_column_breakdown(display_df, target_c)
                        if title in tab_frames:
                            tab_views[title] = {
                                "display_df": display_df,
                                "selected_row_idx": selected_row_idx,
                                "row_offset": row_offset,
                                "selected_col_idx": selected_col_idx,
                                "col_offset": col_offset,
                            }
                        tab_frames[_OUTPUT_TAB] = bd_df
                        tab_views.pop(_OUTPUT_TAB, None)
                        tab_filters.pop(_OUTPUT_TAB, None)
                        tab_sorts.pop(_OUTPUT_TAB, None)
                        tab_zoom.pop(_OUTPUT_TAB, None)
                        tab_sources.pop(_OUTPUT_TAB, None)
                        tab_cmds[_OUTPUT_TAB] = f"{bd_kind}({target_c})"
                        active_tab_idx = tab_names.index(_OUTPUT_TAB)
                        title = _OUTPUT_TAB
                        raw_df = bd_df
                        display_df = bd_df
                        selected_row_idx = 0
                        row_offset = 0
                        selected_col_idx = 0
                        col_offset = 0
                        sel_anchor = None
                        sel_visual_mode = False
                        notice_msg = f"{bd_kind.title()} of '{target_c}' ({bd_df.shape[0]:,} rows from {total_rows:,} r)"
                    except Exception as exc:
                        notice_msg = f"Stats error on '{target_c}': {str(exc).splitlines()[0]}"
                else:
                    show_stats = False
            elif key == "z":
                # Toggle zoom on focused column (expand past 38-char cap to full terminal width)
                if total_cols > 0:
                    target_c = col_names[selected_col_idx]
                    if tab_zoom.get(title) == target_c:
                        tab_zoom[title] = None
                        notice_msg = f"Unzoomed '{target_c}'"
                    else:
                        tab_zoom[title] = target_c
                        notice_msg = f"Zoomed '{target_c}' to full width"
            elif key == "G":
                # Jump to specific row and/or column
                if total_cols > 0:
                    sel_anchor = None
                    sel_visual_mode = False
                    show_stats = False
                    shell_overlay = []
                    jump_mode = True
                    jump_buf = ""
            elif key == "E":
                # Export active filtered/sorted view to parquet/csv/xlsx/etc.
                if total_cols > 0:
                    show_stats = False
                    shell_overlay = []
                    save_mode = True
                    save_buf = ""
            elif key == ",":
                if total_cols > 0:
                    target_c = col_names[selected_col_idx]
                    if not display_df.schema[target_c].is_numeric():
                        notice_msg = f"Comma formatting applies to numeric columns ('{target_c}' is {display_df.schema[target_c]})"
                    elif target_c in fmt_comma_cols:
                        fmt_comma_cols.discard(target_c)
                        notice_msg = f"Comma formatting OFF for '{target_c}'"
                    else:
                        fmt_comma_cols.add(target_c)
                        notice_msg = f"Comma formatting ON for '{target_c}'"
            elif key == "p":
                if total_cols > 0:
                    target_c = col_names[selected_col_idx]
                    if not display_df.schema[target_c].is_numeric():
                        notice_msg = f"Percentage/bps formatting applies to numeric columns ('{target_c}' is {display_df.schema[target_c]})"
                    else:
                        cur_rm = fmt_rate_cols.get(target_c)
                        next_rm = {None: "pct", "pct": "bps", "bps": None}.get(cur_rm, None)
                        if next_rm is None:
                            fmt_rate_cols.pop(target_c, None)
                            notice_msg = f"Rate format for '{target_c}': raw"
                        else:
                            fmt_scale_cols.pop(target_c, None)
                            fmt_rate_cols[target_c] = next_rm
                            lbl_rm = "%" if next_rm == "pct" else "bps"
                            notice_msg = f"Rate format for '{target_c}': {lbl_rm}"
            elif key == "m":
                if total_cols > 0:
                    target_c = col_names[selected_col_idx]
                    if not display_df.schema[target_c].is_numeric():
                        notice_msg = f"Scale formatting applies to numeric columns ('{target_c}' is {display_df.schema[target_c]})"
                    else:
                        cur_sc = fmt_scale_cols.get(target_c)
                        next_sc = {None: "K", "K": "M", "M": "B", "B": None}.get(cur_sc, None)
                        if next_sc is None:
                            fmt_scale_cols.pop(target_c, None)
                            notice_msg = f"Scale for '{target_c}': raw"
                        else:
                            fmt_rate_cols.pop(target_c, None)
                            fmt_scale_cols[target_c] = next_sc
                            notice_msg = f"Scale for '{target_c}': {next_sc}"
            elif key == "t":
                if total_cols > 0:
                    target_c = col_names[selected_col_idx]
                    dt_c = display_df.schema[target_c]
                    if dt_c not in (pl.String, pl.Utf8, pl.Categorical, pl.Enum):
                        notice_msg = f"Text case formatting applies to string columns ('{target_c}' is {dt_c})"
                    else:
                        cur_st = fmt_str_cols.get(target_c)
                        next_st = {None: "upper", "upper": "lower", "lower": "proper", "proper": None}.get(cur_st, None)
                        if next_st is None:
                            fmt_str_cols.pop(target_c, None)
                            notice_msg = f"Text format for '{target_c}': raw"
                        else:
                            fmt_str_cols[target_c] = next_st
                            lbl_st = {"upper": "UPPER", "lower": "lower", "proper": "Proper"}[next_st]
                            notice_msg = f"Text format for '{target_c}': {lbl_st} (trimmed)"
            elif key == "0":
                if total_cols > 0:
                    target_c = col_names[selected_col_idx]
                    had_col_fmt = (
                        target_c in fmt_comma_cols
                        or target_c in fmt_rate_cols
                        or target_c in fmt_scale_cols
                        or target_c in fmt_dec_cols
                        or target_c in fmt_str_cols
                    )
                    had_any_fmt = bool(
                        fmt_comma_cols or fmt_rate_cols or fmt_scale_cols or fmt_dec_cols or fmt_str_cols
                    )
                    had_view_mods = bool(cur_filters or cur_sorts or tab_zoom.get(title))
                    if had_col_fmt:
                        fmt_comma_cols.discard(target_c)
                        fmt_rate_cols.pop(target_c, None)
                        fmt_scale_cols.pop(target_c, None)
                        fmt_dec_cols.pop(target_c, None)
                        fmt_str_cols.pop(target_c, None)
                        if tab_zoom.get(title) == target_c:
                            tab_zoom[title] = None
                        notice_msg = f"Reset format for '{target_c}' to raw"
                    elif had_any_fmt or had_view_mods:
                        fmt_comma_cols.clear()
                        fmt_rate_cols.clear()
                        fmt_scale_cols.clear()
                        fmt_dec_cols.clear()
                        fmt_str_cols.clear()
                        cur_filters.clear()
                        cur_sorts.clear()
                        tab_zoom[title] = None
                        if had_view_mods:
                            display_df = raw_df
                            selected_row_idx = 0
                            row_offset = 0
                            sel_anchor = None
                            sel_visual_mode = False
                            notice_msg = f"Reset '{title}' to original state ({display_df.shape[0]:,} r)"
                        else:
                            notice_msg = "Reset all column formats to raw"
                    else:
                        notice_msg = f"'{title}' is already in original state"
            elif key == ".":
                if total_cols > 0:
                    target_c = col_names[selected_col_idx]
                    if not display_df.schema[target_c].is_numeric():
                        notice_msg = f"Decimal precision applies to numeric columns ('{target_c}' is {display_df.schema[target_c]})"
                    else:
                        cur_dp = fmt_dec_cols.get(target_c)
                        next_dp = {None: 0, 0: 1, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: None}.get(cur_dp, None)
                        if next_dp is None:
                            fmt_dec_cols.pop(target_c, None)
                            notice_msg = f"Decimal precision for '{target_c}': raw"
                        else:
                            fmt_dec_cols[target_c] = next_dp
                            notice_msg = f"Decimal precision for '{target_c}': {next_dp}dp"
            elif key in ("c", "C"):
                if total_rows > 0:
                    include_headers = key == "C"
                    if sel_bounds is not None:
                        r0, r1, c0, c1 = sel_bounds
                        n_r = r1 - r0 + 1
                        n_c = c1 - c0 + 1
                        total_lines = n_r + (1 if include_headers else 0)
                        if total_lines > max_copy_rows:
                            max_data = max_copy_rows - (1 if include_headers else 0)
                            notice_msg = (
                                f"Selection too large for clipboard ({n_r:,} rows > {max_data:,} limit); "
                                "narrow selection or export with -o"
                            )
                        else:
                            sel_cols = col_names[c0 : c1 + 1]
                            sub_df = _apply_display_format_for_copy(
                                display_df.select(sel_cols).slice(r0, n_r),
                                fmt_comma_cols,
                                fmt_rate_cols,
                                fmt_scale_cols,
                                fmt_dec_cols,
                                fmt_str_cols,
                            )
                            text = _df_to_tsv(sub_df, include_header=include_headers)
                            if copy_fn(text):
                                hdr_lbl = "with headers" if include_headers else "no headers"
                                notice_msg = f"Copied selection ({n_r:,} rows x {n_c} cols, {hdr_lbl})"
                            else:
                                notice_msg = "Clipboard unavailable"
                        sel_anchor = None
                        sel_visual_mode = False
                    elif not include_headers:
                        val = display_df[cur_col_name][selected_row_idx]
                        text = _format_cell_display(
                            val,
                            fmt_commas=(cur_col_name in fmt_comma_cols),
                            rate_mode=fmt_rate_cols.get(cur_col_name),
                            scale_mode=fmt_scale_cols.get(cur_col_name),
                            decimals=fmt_dec_cols.get(cur_col_name),
                            str_mode=fmt_str_cols.get(cur_col_name),
                            null_as_empty=True,
                        )
                        if copy_fn(text):
                            preview = text if len(text) <= 40 else text[:37] + "..."
                            notice_msg = f"Copied cell '{cur_col_name}'[{selected_row_idx + 1}]: {preview!r}"
                        else:
                            notice_msg = "Clipboard unavailable"
                    else:
                        total_lines = total_rows + 1
                        if total_lines > max_copy_rows:
                            notice_msg = (
                                f"Column too large for clipboard ({total_rows:,} rows + header > {max_copy_rows:,}); "
                                "filter first or export with -o"
                            )
                        else:
                            col_df = _apply_display_format_for_copy(
                                display_df.select([cur_col_name]),
                                fmt_comma_cols,
                                fmt_rate_cols,
                                fmt_scale_cols,
                                fmt_dec_cols,
                                fmt_str_cols,
                            )
                            text = _df_to_tsv(col_df, include_header=True)
                            if copy_fn(text):
                                notice_msg = f"Copied column '{cur_col_name}' ({total_rows:,} rows + header)"
                            else:
                                notice_msg = "Clipboard unavailable"
            elif key in ("a", "A"):
                if total_rows > 0:
                    include_headers = key == "A"
                    total_lines = total_rows + (1 if include_headers else 0)
                    if total_lines > max_copy_rows:
                        max_data = max_copy_rows - (1 if include_headers else 0)
                        notice_msg = (
                            f"Table too large for clipboard ({total_rows:,} rows > {max_data:,} limit); "
                            "filter first or export with -o"
                        )
                    else:
                        all_df = _apply_display_format_for_copy(
                            display_df,
                            fmt_comma_cols,
                            fmt_rate_cols,
                            fmt_scale_cols,
                            fmt_dec_cols,
                            fmt_str_cols,
                        )
                        text = _df_to_tsv(all_df, include_header=include_headers)
                        if copy_fn(text):
                            hdr_lbl = "with headers" if include_headers else "no headers"
                            notice_msg = f"Copied all ({total_rows:,} rows x {total_cols} cols, {hdr_lbl})"
                        else:
                            notice_msg = "Clipboard unavailable"
            elif key in ("r", "R"):
                if total_rows > 0:
                    include_headers = key == "R"
                    row_df = _apply_display_format_for_copy(
                        display_df.slice(selected_row_idx, 1),
                        fmt_comma_cols,
                        fmt_rate_cols,
                        fmt_scale_cols,
                        fmt_dec_cols,
                        fmt_str_cols,
                    )
                    text = _df_to_tsv(row_df, include_header=include_headers)
                    if copy_fn(text):
                        hdr_lbl = "with headers" if include_headers else "no headers"
                        notice_msg = f"Copied row #{selected_row_idx + 1} ({total_cols} cols, {hdr_lbl})"
                    else:
                        notice_msg = "Clipboard unavailable"
            elif key == "\x12":  # Ctrl-R in table mode: reload active tab from disk (or re-run [out])
                if not tab_names:
                    notice_msg = "No active table to reload"
                elif title in tab_sources:
                    try:
                        reloaded_df, _ = _load_or_eval_tab_rhs(raw_df, tab_sources[title], tables=None)
                        if reloaded_df is not None:
                            tab_frames[title] = reloaded_df
                            tab_views.pop(title, None)
                            raw_df = reloaded_df
                            for fc in [c for c in cur_filters if c not in raw_df.columns]:
                                cur_filters.pop(fc, None)
                            cur_sorts[:] = [(c, d) for c, d in cur_sorts if c in raw_df.columns]
                            display_df = _apply_quick_filters_and_sort(raw_df, cur_filters, cur_sorts)
                            chunk = pl.DataFrame()
                            gc.collect()
                            notice_msg = f"Reloaded '{title}' ({display_df.shape[0]:,} r x {display_df.shape[1]} c)"
                    except Exception as exc:
                        notice_msg = f"Reload error: {str(exc).splitlines()[0]}"
                elif title == _OUTPUT_TAB and title in tab_cmds:
                    try:
                        src_for_out = tab_frames.get(last_source_tab, raw_df)
                        real_tab_map = {k: v for k, v in tab_frames.items() if k != _OUTPUT_TAB}
                        reloaded_df, _ = _apply_view(
                            src_for_out,
                            tab_cmds[_OUTPUT_TAB],
                            None,
                            False,
                            tables=real_tab_map if len(real_tab_map) > 1 else None,
                        )
                        if reloaded_df is not None:
                            tab_frames[_OUTPUT_TAB] = reloaded_df
                            raw_df = reloaded_df
                            for fc in [c for c in cur_filters if c not in raw_df.columns]:
                                cur_filters.pop(fc, None)
                            cur_sorts[:] = [(c, d) for c, d in cur_sorts if c in raw_df.columns]
                            display_df = _apply_quick_filters_and_sort(raw_df, cur_filters, cur_sorts)
                            notice_msg = f"Re-ran '{_OUTPUT_TAB}' ({display_df.shape[0]:,} r x {display_df.shape[1]} c)"
                    except Exception as exc:
                        notice_msg = f"Reload error: {str(exc).splitlines()[0]}"
                else:
                    notice_msg = f"'{title}' has no backing file on disk to reload"
            elif key == "X":
                # Clear `[output]` (keeping it pinned) OR close active real table and release its RAM
                if title == _OUTPUT_TAB:
                    freed_df = tab_frames.get(_OUTPUT_TAB)
                    freed_bytes = int(freed_df.estimated_size()) if freed_df is not None else 0
                    tab_frames[_OUTPUT_TAB] = pl.DataFrame()
                    tab_views.pop(_OUTPUT_TAB, None)
                    tab_cmds.pop(_OUTPUT_TAB, None)
                    tab_sources.pop(_OUTPUT_TAB, None)
                    tab_formats.pop(_OUTPUT_TAB, None)
                    tab_filters.pop(_OUTPUT_TAB, None)
                    tab_sorts.pop(_OUTPUT_TAB, None)
                    tab_zoom.pop(_OUTPUT_TAB, None)
                    if real_tabs:
                        title = last_source_tab if last_source_tab in real_tabs else real_tabs[0]
                        active_tab_idx = tab_names.index(title)
                        raw_df = tab_frames[title]
                        saved = tab_views.get(title)
                        if saved is not None:
                            display_df = saved["display_df"]
                            selected_row_idx = saved["selected_row_idx"]
                            row_offset = saved["row_offset"]
                            selected_col_idx = saved["selected_col_idx"]
                            col_offset = saved["col_offset"]
                        else:
                            display_df = raw_df
                            selected_row_idx = 0
                            row_offset = 0
                            selected_col_idx = 0
                            col_offset = 0
                    else:
                        raw_df = tab_frames[_OUTPUT_TAB]
                        display_df = raw_df
                        selected_row_idx = 0
                        row_offset = 0
                        selected_col_idx = 0
                        col_offset = 0
                    sel_anchor = None
                    sel_visual_mode = False
                    chunk = pl.DataFrame()
                    gc.collect()
                    notice_msg = f"Cleared '{_OUTPUT_TAB}' (freed {_format_mem_size(freed_bytes)})"
                else:
                    closed_name = tab_names.pop(active_tab_idx)
                    freed_df = tab_frames.pop(closed_name, None)
                    freed_bytes = int(freed_df.estimated_size()) if freed_df is not None else 0
                    del freed_df
                    tab_views.pop(closed_name, None)
                    tab_cmds.pop(closed_name, None)
                    tab_sources.pop(closed_name, None)
                    tab_formats.pop(closed_name, None)
                    tab_filters.pop(closed_name, None)
                    tab_sorts.pop(closed_name, None)
                    tab_zoom.pop(closed_name, None)
                    rem_real = [t for t in tab_names if t != _OUTPUT_TAB]
                    if rem_real:
                        next_t = rem_real[min(active_tab_idx, len(rem_real) - 1)]
                        title = next_t
                        active_tab_idx = tab_names.index(title)
                        last_source_tab = title
                        cmd_target_tab = title
                        raw_df = tab_frames[title]
                        saved = tab_views.get(title)
                        if saved is not None:
                            display_df = saved["display_df"]
                            selected_row_idx = saved["selected_row_idx"]
                            row_offset = saved["row_offset"]
                            selected_col_idx = saved["selected_col_idx"]
                            col_offset = saved["col_offset"]
                        else:
                            display_df = raw_df
                            selected_row_idx = 0
                            row_offset = 0
                            selected_col_idx = 0
                            col_offset = 0
                    else:
                        title = _OUTPUT_TAB
                        active_tab_idx = tab_names.index(_OUTPUT_TAB)
                        last_source_tab = _OUTPUT_TAB
                        cmd_target_tab = ""
                        raw_df = tab_frames[_OUTPUT_TAB]
                        display_df = raw_df
                        selected_row_idx = 0
                        row_offset = 0
                        selected_col_idx = 0
                        col_offset = 0
                        find_matches = []
                        find_match_pos = 0
                        show_stats = False
                    sel_anchor = None
                    sel_visual_mode = False
                    chunk = pl.DataFrame()
                    gc.collect()
                    notice_msg = f"Closed '{closed_name}' (freed {_format_mem_size(freed_bytes)})"

    finally:
        if resolved_hist_path is not None and (len(cmd_history) != initial_hist_len or cmd_history):
            _save_cmd_history(cmd_history, resolved_hist_path)
        # Disable SGR mouse reporting, restore main screen buffer, and show cursor
        sys.stdout.write("\x1b[?1006l\x1b[?1000l\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
        if fd is not None and old_termios is not None:
            try:
                import termios

                termios.tcsetattr(fd, termios.TCSADRAIN, old_termios)
            except Exception:
                pass
