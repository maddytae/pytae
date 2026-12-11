"""Terminal-native interactive data explorer for pytae datasets."""

from __future__ import annotations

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


def _load_or_eval_tab_rhs(
    raw_df: pl.DataFrame,
    rhs: str,
    tables: dict[str, pl.DataFrame] | None = None,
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
    return _run_pipeline_cmd(raw_df, rhs_clean, tables=tables)


def _run_pipeline_cmd(
    raw_df: pl.DataFrame,
    cmd: str,
    tables: dict[str, pl.DataFrame] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Execute a Pytae CLI pipeline string against *raw_df* (exposed as ``data``) and optional named *tables*.

    Returns ``(result_polars_df, status_text)`` where ``result_polars_df`` is None if the
    command produced non-tabular output (e.g. ``-shape`` or ``-o file.parquet``).
    """
    flat_cmd = _flatten_pipeline_cmd(cmd)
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
) -> tuple[pl.DataFrame | None, str | None]:
    """Apply active Pytae CLI pipeline (always against *raw_df* / *tables*) and sort order."""
    out: pl.DataFrame = raw_df
    status_text: str | None = None
    if pipeline_cmd:
        res_df, status_text = _run_pipeline_cmd(raw_df, pipeline_cmd, tables=tables)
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
    """Render compact tab indicators like ``▸1:ord | 2:cust | 3:out`` with windowing for many tabs."""
    parts = [
        (f"▸{i + 1}:{name}" if i < 9 else f"▸{name}")
        if i == active_idx
        else (f"{i + 1}:{name}" if i < 9 else name)
        for i, name in enumerate(tab_names)
    ]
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


def _format_help_overlay() -> list[str]:
    """Build a compact quick-help drawer for `?` inside `pytae -i`."""
    return [
        " PYTAE -i QUICK HELP  (press ?, Esc, or Enter to close)",
        " Nav:    Arrows / h,j,k,l   PgUp/PgDn (u/d)   < / > page cols   g/G (top/end)   Mouse",
        " Tabs:   Tab / Shift+Tab / 1-9 switch   Ctrl+l reload file   x close out   X close tab",
        " Find:   / find in col (Tab: col -> anywhere -> col name)   n / N next/prev",
        " View:   s/S sort   i stats   ,/p/m/. num (,/pct-bps/KMB/dp)   t case   0 reset   Enter peek",
        " Select: v + Arrows (or Shift+Arrows) range select + live Count/Sum/Avg   Esc clear",
        " Copy:   c/C cell/col/block   r/R row   a/A table  (WYSIWYG; UPPER = with headers)",
        " Cmd:    : live multi-line pytae> prompt  (2xEnter/Ctrl+d run, Esc -> table)",
        "         Tab complete flags/cols/tabs   Ctrl+p/n peek other tabs   Ctrl+y copy",
        "         Ctrl+r search history   Up/Down history   !ls / !pwd / !cd   theme [name]",
        "         name = file.parquet | sample:penguins | -filter ...  (create/load tab)",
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

    multi_table = len(tab_names) > 1

    copy_fn = clipboard_fn or _default_clipboard_copy

    # Working copy and interactive view state (+ per-tab view & format persistence across tab switches)
    tab_views: dict[str, dict[str, Any]] = {}
    tab_cmds: dict[str, str] = {}
    tab_sources: dict[str, str] = dict(table_sources) if table_sources else {}
    tab_formats: dict[str, dict[str, Any]] = {}
    last_source_tab: str = title
    display_df = raw_df
    sort_col: str | None = None
    sort_descending: bool = False
    cmd_mode: bool = not tab_names
    cmd_target_tab: str = last_source_tab if tab_names else ""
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
    show_stats: bool = False
    shell_overlay: list[str] = []
    notice_msg: str = "Load a table: e.g. p = sample:penguins, df = data.parquet, or !ls" if not tab_names else ""

    row_offset = 0
    selected_row_idx = 0
    col_offset = 0
    selected_col_idx = 0
    sel_anchor: tuple[int, int] | None = None
    sel_visual_mode: bool = False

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
            if cmd_mode:
                prompt_extra = max(4, min(term_h // 2, term_h - 10))
            elif find_mode or notice_msg or sel_anchor is not None:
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
                return min(max(len(col_name), max_val_len, 10) + 2, max(12, min(38, _rem_w)))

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

            # Render Screen Buffer (hide cursor during redraw to avoid flicker)
            out: list[str] = ["\x1b[?25l\x1b[H"]  # Move to Top-Left (1,1)

            # 1. Header Banner
            active_cmd = tab_cmds.get(title, "")
            sort_label = (
                f" · Sort: {sort_col}({'desc' if sort_descending else 'asc'})"
                if sort_col
                else ""
            )
            cmd_label = f" · {active_cmd}" if active_cmd else ""
            row_count_label = f"{total_rows:,} r"
            mem_label = _format_mem_size(int(display_df.estimated_size()))
            brand = f" PYTAE -i ({theme.name}) ::"
            if not tab_names:
                base_banner = f"{brand} (no tables loaded)"
            else:
                title_display = _format_tab_bar(tab_names, active_tab_idx) if multi_table else title
                col_pos_label = f", col {selected_col_idx + 1}/{total_cols}" if total_cols > 0 else ""
                base_banner = (
                    f"{brand} {title_display} ({row_count_label} x {total_cols} c, {mem_label}{col_pos_label})"
                    f"{sel_label}{sort_label}"
                )
            if cmd_label:
                rem_banner = term_w - len(base_banner)
                if rem_banner >= len(cmd_label):
                    banner = base_banner + cmd_label
                elif rem_banner >= 12:
                    banner = base_banner + cmd_label[: rem_banner - 1] + "…"
                else:
                    banner = base_banner
            else:
                banner = base_banner
            if len(banner) > term_w:
                banner = banner[: term_w - 1] + "…"
            out.append(f"\x1b[2K{theme.banner}{banner.ljust(term_w)}\x1b[0m\n")

            # 2. Sticky Header Columns
            idx_header = "#".rjust(idx_w)
            header_parts = [f"{theme.idx}{idx_header}\x1b[0m"]
            dtype_parts = [f"{theme.idx}{''.rjust(idx_w)}\x1b[0m"]

            for i, c_idx in enumerate(visible_cols):
                c_name = col_names[c_idx]
                c_dtype = str(display_df.schema[c_name])
                cw = col_widths[i]
                is_selected = c_idx == selected_col_idx
                sort_mark = ""
                if c_name == sort_col:
                    sort_mark = "▼" if sort_descending else "▲"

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
                if not tab_names
                else []
            )
            for r_idx in range(visible_data_rows):
                if r_idx < chunk_rows:
                    abs_row_zero = row_offset + r_idx
                    abs_row_idx = abs_row_zero + 1
                    is_selected_row = abs_row_zero == selected_row_idx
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
                        elif c_idx == selected_col_idx:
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
                    ])
                    if multi_table:
                        ribbon_items.append(("Ctrl+p/n", "Peek Tables"))
                    ribbon_items.extend([
                        ("Ctrl+y", "Copy"),
                        ("Ctrl+r", "History"),
                    ])
                    ribbon_tail = [("Esc", "Table")]
            elif find_mode:
                ribbon_items.extend([
                    ("Enter", "Jump"),
                    ("Tab", "Cycle Scope"),
                ])
                ribbon_tail = [("Esc", "Cancel")]
            else:
                if multi_table:
                    ribbon_items.append(("Tab", "Switch Tables"))
                ribbon_items.extend([
                    (":", "Cmd"),
                    ("/", "Find"),
                    ("v", "Sel"),
                    ("s/S", "Sort"),
                    ("i", "Stats"),
                    ("c/r/a", "Copy"),
                ])
                if "out" in tab_names and len(tab_names) > 1:
                    ribbon_items.append(("x", "Out"))
                if tab_names:
                    ribbon_items.append(("X", "Close"))
                ribbon_tail = [("?", "Help"), ("Q", "Exit")]
            help_rendered = _format_help_ribbon(ribbon_items, ribbon_tail, term_w, theme=theme)
            has_below = bool(stats_lines) or cmd_mode or find_mode or bool(notice_msg)
            out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m\n")
            out.append(f"\x1b[2K{help_rendered}\n")
            out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m" + ("\n" if has_below else ""))

            if stats_lines:
                has_after_stats = cmd_mode or find_mode or bool(notice_msg)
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
            elif cmd_mode:
                cmd_cursor = max(0, min(cmd_cursor, len(cmd_buf)))
                c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                pane_header_rows = 0
                if notice_msg and prompt_extra >= 4:
                    notice_style = theme.error if notice_msg.startswith("Command error:") else theme.notice
                    out.append("\x1b[2K\n")
                    out.append(f"\x1b[2K{notice_style} {notice_msg[: term_w - 1]}\x1b[0m\n")
                    out.append("\x1b[2K\n")
                    pane_header_rows = 3
                elif notice_msg and prompt_extra >= 2:
                    notice_style = theme.error if notice_msg.startswith("Command error:") else theme.notice
                    out.append(f"\x1b[2K{notice_style} {notice_msg[: term_w - 1]}\x1b[0m\n")
                    pane_header_rows = 1
                elif prompt_extra >= 2:
                    out.append("\x1b[2K\n")
                    pane_header_rows = 1
                max_vis_lines = max(1, prompt_extra - pane_header_rows)
                line_win_start = 0
                if cur_li >= max_vis_lines:
                    line_win_start = cur_li - max_vis_lines + 1
                vis_lines = c_lines[line_win_start : line_win_start + max_vis_lines]
                cur_term_row: int | None = None
                cur_term_col: int | None = None
                first_prefix = (
                    f" pytae[{cmd_target_tab}]> "
                    if (multi_table and cmd_target_tab in tab_frames)
                    else " pytae> "
                )
                cont_prefix = " " * len(first_prefix)
                for idx_v in range(max_vis_lines):
                    is_last_pane_row = idx_v == max_vis_lines - 1
                    if idx_v < len(vis_lines):
                        line_txt = vis_lines[idx_v]
                        abs_li = line_win_start + idx_v
                        prefix = first_prefix if abs_li == 0 else cont_prefix
                        avail = max(10, term_w - len(prefix) - 1)
                        if abs_li == cur_li:
                            win_start = (cur_ci - avail + 1) if cur_ci >= avail else 0
                            vis_txt = line_txt[win_start : win_start + avail]
                            rel_cur = cur_ci - win_start
                            cur_term_row = 1 + sum(seg.count("\n") for seg in out)
                            cur_term_col = 1 + len(prefix) + rel_cur
                        else:
                            vis_txt = line_txt[:avail]
                        rendered = f"\x1b[2K{theme.prompt}{prefix}{vis_txt}\x1b[0m"
                    else:
                        rendered = "\x1b[2K"
                    out.append(rendered + ("" if is_last_pane_row else "\n"))
                if cur_term_row is not None and cur_term_col is not None:
                    out.append(f"\x1b[{cur_term_row};{cur_term_col}H\x1b[?25h")
            elif find_mode:
                if find_scope == "col":
                    f_prefix = f" Find in '{cur_col_name}' [Tab: scope]> "
                elif find_scope == "all":
                    f_prefix = " Find anywhere [Tab: scope]> "
                else:
                    f_prefix = " Jump to column [Tab: scope]> "
                f_suffix = "  (Enter: jump, Esc: cancel)"
                f_avail = max(8, term_w - len(f_prefix) - len(f_suffix) - 1)
                f_vis = find_buf[-f_avail:] if len(find_buf) > f_avail else find_buf
                f_pad = max(0, term_w - len(f_prefix) - len(f_vis) - 1 - len(f_suffix))
                out.append(
                    f"\x1b[2K{theme.prompt}{f_prefix}{f_vis}\x1b[7m \x1b[27m"
                    f"{theme.ribbon_lbl}{' ' * f_pad}{f_suffix}\x1b[0m"
                )
            elif notice_msg:
                n_style = theme.error if notice_msg.startswith("Command error:") else theme.notice
                out.append(f"\x1b[2K{n_style} {notice_msg.ljust(term_w - 1)[:term_w - 1]}\x1b[0m")

            sys.stdout.write("".join(out))
            sys.stdout.flush()

            # Handle Keyboard Input
            key = get_key()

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
                        q_low = query.lower()
                        if find_scope == "header":
                            # Collect all matching column names so n/N cycles through e.g. col_a -> col_a_x
                            col_hits = [
                                (-1, idx_c) for idx_c, cn in enumerate(col_names) if q_low in cn.lower()
                            ]
                            if col_hits:
                                find_matches = col_hits
                                exact_i = next(
                                    (i for i, (_, c_i) in enumerate(col_hits) if col_names[c_i].lower() == q_low),
                                    None,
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
                            mask_s = (
                                display_df[cur_col_name]
                                .cast(pl.String)
                                .str.to_lowercase()
                                .str.contains(q_low, literal=True)
                                .fill_null(False)
                            )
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
                            for c_i, cn in enumerate(col_names):
                                mask_c = (
                                    display_df[cn]
                                    .cast(pl.String)
                                    .str.to_lowercase()
                                    .str.contains(q_low, literal=True)
                                    .fill_null(False)
                                )
                                for r_i in mask_c.arg_true().to_list():
                                    hits.append((r_i, c_i))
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
                    cmd_buf = ""
                    cmd_cursor = 0
                    cmd_hist_idx = None
                    notice_msg = ""
                elif key in ("enter", "\x04"):  # Enter (double-Enter on blank last line) or Ctrl-D (run immediately)
                    c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                    should_exec = (
                        key == "\x04"
                        or cmd_buf.strip() == ""
                        or (cur_li == len(c_lines) - 1 and c_lines[cur_li].strip() == "")
                    )
                    if not should_exec:
                        cmd_buf = cmd_buf[:cmd_cursor] + "\n" + cmd_buf[cmd_cursor:]
                        cmd_cursor += 1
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
                                        notice_msg = f"Theme: '{theme.name}'  (available: {avail_t} — run: theme <name>)"
                                    else:
                                        req_t = t_parts[1].strip().lower()
                                        if req_t not in all_themes:
                                            raise ValueError(f"Unknown theme '{req_t}'; choose: {', '.join(all_themes)}")
                                        theme = all_themes[req_t]
                                        _save_theme(theme.name, resolved_theme_path)
                                        notice_msg = f"Theme set to '{theme.name}' (saved)"
                                    cmd_buf = ""
                                    cmd_cursor = 0
                                    continue
                                if flat_expr.startswith("!"):
                                    if not cmd_history or cmd_history[-1] != expr:
                                        cmd_history.append(expr)
                                    shell_overlay, notice_msg = _run_shell_cmd(flat_expr)
                                    if shell_overlay:
                                        cmd_mode = False
                                    cmd_buf = ""
                                    cmd_cursor = 0
                                    continue
                                # Source table is ALWAYS the locked target tab from when ':' opened (never a peeked tab)
                                src_df = tab_frames.get(cmd_target_tab, raw_df) if cmd_target_tab else raw_df
                                assign_m = _TAB_ASSIGN_RE.match(flat_expr)
                                assigned_source_path: str | None = None
                                if assign_m is not None:
                                    t_name, t_rhs = assign_m.group(1), assign_m.group(2)
                                    rhs_s = t_rhs.strip()
                                    if rhs_s and rhs_s not in tab_frames and not rhs_s.startswith("-") and " -" not in rhs_s:
                                        assigned_source_path = rhs_s.strip("\"'")
                                    new_df, status_text = _load_or_eval_tab_rhs(src_df, t_rhs, tables=tab_frames)
                                    cmd_label_val = ""
                                else:
                                    if not tab_names:
                                        raise ValueError("No table loaded yet — load one first, e.g. p = sample:penguins")
                                    t_name = "out"
                                    new_df, status_text = _apply_view(
                                        src_df, expr, None, False, tables=tab_frames if multi_table else None
                                    )
                                    cmd_label_val = flat_expr
                                if not cmd_history or cmd_history[-1] != expr:
                                    cmd_history.append(expr)
                                if new_df is not None:
                                    # Save current tab's sort & cursor before switching to target tab
                                    if title in tab_frames:
                                        tab_views[title] = {
                                            "display_df": display_df,
                                            "sort_col": sort_col,
                                            "sort_descending": sort_descending,
                                            "selected_row_idx": selected_row_idx,
                                            "row_offset": row_offset,
                                            "selected_col_idx": selected_col_idx,
                                            "col_offset": col_offset,
                                        }
                                    tab_frames[t_name] = new_df
                                    tab_views.pop(t_name, None)
                                    if assigned_source_path is not None:
                                        tab_sources[t_name] = assigned_source_path
                                    else:
                                        tab_sources.pop(t_name, None)
                                    if cmd_label_val:
                                        tab_cmds[t_name] = cmd_label_val
                                    else:
                                        tab_cmds.pop(t_name, None)
                                    if t_name not in tab_names:
                                        tab_names.append(t_name)
                                    multi_table = len(tab_names) > 1
                                    active_tab_idx = tab_names.index(t_name)
                                    title = t_name
                                    if title != "out":
                                        last_source_tab = title
                                        cmd_target_tab = title
                                    raw_df = new_df
                                    display_df = new_df
                                    sort_col = None
                                    sort_descending = False
                                    selected_row_idx = 0
                                    row_offset = 0
                                    selected_col_idx = 0
                                    col_offset = 0
                                    notice_msg = ""
                                else:
                                    text_lines = [ln.rstrip() for ln in (status_text or "").splitlines() if ln.rstrip()]
                                    if len(text_lines) > 1:
                                        max_drawer = max(6, term_h - 10)
                                        shell_overlay = [f" {ln}" for ln in text_lines[:max_drawer]]
                                        if len(text_lines) > max_drawer:
                                            shell_overlay.append(f" ... ({len(text_lines) - max_drawer} more lines)")
                                        shell_overlay.append(" [Press Esc / Enter to close]")
                                        cmd_mode = False
                                        notice_msg = ""
                                    else:
                                        notice_msg = text_lines[0] if text_lines else ""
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
                        cmd_buf = cmd_buf[: cmd_cursor - 1] + cmd_buf[cmd_cursor:]
                        cmd_cursor -= 1
                elif key == "\x12":  # Ctrl-R: reverse history search
                    hist_search_mode = True
                    hist_search_buf = ""
                    hist_search_matches = list(dict.fromkeys(reversed(cmd_history)))
                    hist_search_pos = 0
                elif key == "delete":
                    if cmd_cursor < len(cmd_buf):
                        cmd_buf = cmd_buf[:cmd_cursor] + cmd_buf[cmd_cursor + 1 :]
                elif key in ("shift_tab", "\x0e", "\x10") and multi_table:
                    # Peek at other loaded tabs (Ctrl+n next, Ctrl+p prev, Shift+Tab next) without changing cmd_target_tab
                    if title in tab_frames:
                        tab_views[title] = {
                            "display_df": display_df,
                            "sort_col": sort_col,
                            "sort_descending": sort_descending,
                            "selected_row_idx": selected_row_idx,
                            "row_offset": row_offset,
                            "selected_col_idx": selected_col_idx,
                            "col_offset": col_offset,
                        }
                    delta = -1 if key == "\x10" else 1
                    active_tab_idx = (active_tab_idx + delta) % len(tab_names)
                    title = tab_names[active_tab_idx]
                    raw_df = tab_frames[title]
                    saved = tab_views.get(title)
                    if saved is not None:
                        display_df = saved["display_df"]
                        sort_col = saved["sort_col"]
                        sort_descending = saved["sort_descending"]
                        selected_row_idx = saved["selected_row_idx"]
                        row_offset = saved["row_offset"]
                        selected_col_idx = saved["selected_col_idx"]
                        col_offset = saved["col_offset"]
                    else:
                        display_df = raw_df
                        sort_col = None
                        sort_descending = False
                        selected_row_idx = 0
                        row_offset = 0
                        selected_col_idx = 0
                        col_offset = 0
                    if cmd_target_tab and title != cmd_target_tab:
                        notice_msg = f"Peeking '{title}' (running on '{cmd_target_tab}')"
                elif key == "\t":  # Tab completion for CLI flags, column names (target + peeked tab), and tab aliases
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

            if show_stats and key in ("i", "I", "esc", "enter"):
                show_stats = False
                continue

            if sel_anchor is not None and key == "esc":
                sel_anchor = None
                sel_visual_mode = False
                continue

            if key in ("Q", "ctrl_c"):
                break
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
            elif key in ("down", "j", "J"):
                if not sel_visual_mode:
                    sel_anchor = None
                if total_rows > 0:
                    selected_row_idx = min(total_rows - 1, selected_row_idx + 1)
            elif key in ("up", "k", "K"):
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = max(0, selected_row_idx - 1)
            elif key in ("page_down", " ", "d"):
                if not sel_visual_mode:
                    sel_anchor = None
                if total_rows > 0:
                    selected_row_idx = min(total_rows - 1, selected_row_idx + visible_data_rows)
            elif key in ("page_up", "u"):
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = max(0, selected_row_idx - visible_data_rows)
            elif key in ("home", "g"):
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = 0
                row_offset = 0
            elif key in ("end", "G"):
                if not sel_visual_mode:
                    sel_anchor = None
                selected_row_idx = max(0, total_rows - 1)
                row_offset = max_row_offset
            elif key in ("right", "l", "L"):
                if not sel_visual_mode:
                    sel_anchor = None
                if selected_col_idx < total_cols - 1:
                    selected_col_idx += 1
            elif key in ("left", "h", "H"):
                if not sel_visual_mode:
                    sel_anchor = None
                if selected_col_idx > 0:
                    selected_col_idx -= 1
            elif key == ">":
                if not sel_visual_mode:
                    sel_anchor = None
                if total_cols > 0:
                    step_c = max(1, len(visible_cols))
                    selected_col_idx = min(total_cols - 1, selected_col_idx + step_c)
            elif key == "<":
                if not sel_visual_mode:
                    sel_anchor = None
                if total_cols > 0:
                    step_c = max(1, len(visible_cols))
                    selected_col_idx = max(0, selected_col_idx - step_c)
            elif (
                key in ("\t", "shift_tab", "[", "]")
                or (len(key) == 1 and "1" <= key <= "9" and int(key) <= len(tab_names))
            ) and multi_table:
                # Persist current tab's sort and cursor before switching
                tab_views[title] = {
                    "display_df": display_df,
                    "sort_col": sort_col,
                    "sort_descending": sort_descending,
                    "selected_row_idx": selected_row_idx,
                    "row_offset": row_offset,
                    "selected_col_idx": selected_col_idx,
                    "col_offset": col_offset,
                }
                if len(key) == 1 and "1" <= key <= "9":
                    active_tab_idx = int(key) - 1
                else:
                    delta = -1 if key in ("shift_tab", "[") else 1
                    active_tab_idx = (active_tab_idx + delta) % len(tab_names)
                title = tab_names[active_tab_idx]
                if title != "out":
                    last_source_tab = title
                raw_df = tab_frames[title]
                saved = tab_views.get(title)
                if saved is not None:
                    display_df = saved["display_df"]
                    sort_col = saved["sort_col"]
                    sort_descending = saved["sort_descending"]
                    selected_row_idx = saved["selected_row_idx"]
                    row_offset = saved["row_offset"]
                    selected_col_idx = saved["selected_col_idx"]
                    col_offset = saved["col_offset"]
                else:
                    display_df = raw_df
                    sort_col = None
                    sort_descending = False
                    selected_row_idx = 0
                    row_offset = 0
                    selected_col_idx = 0
                    col_offset = 0
                sel_anchor = None
                sel_visual_mode = False
            elif key == "s":
                # Sort toggle: asc -> desc -> natural order
                if total_cols > 0:
                    sel_anchor = None
                    sel_visual_mode = False
                    target_col = col_names[selected_col_idx]
                    if sort_col == target_col:
                        if not sort_descending:
                            sort_descending = True
                        else:
                            sort_col = None
                            sort_descending = False
                    else:
                        sort_col = target_col
                        sort_descending = False
                    display_df = raw_df.sort(sort_col, descending=sort_descending) if sort_col else raw_df
                    selected_row_idx = 0
                    row_offset = 0
            elif key == "S":
                # Direct sort descending on focused column
                if total_cols > 0:
                    sel_anchor = None
                    sel_visual_mode = False
                    sort_col = col_names[selected_col_idx]
                    sort_descending = True
                    display_df = raw_df.sort(sort_col, descending=True)
                    selected_row_idx = 0
                    row_offset = 0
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
            elif key == ":":
                sel_anchor = None
                sel_visual_mode = False
                show_stats = False
                shell_overlay = []
                cmd_mode = True
                cmd_target_tab = (last_source_tab if title == "out" else title) if tab_names else ""
                cmd_buf = ""
                cmd_cursor = 0
                cmd_hist_idx = None
                cmd_draft = ""
            elif key in ("i", "I"):
                show_stats = not show_stats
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
                    if had_col_fmt:
                        fmt_comma_cols.discard(target_c)
                        fmt_rate_cols.pop(target_c, None)
                        fmt_scale_cols.pop(target_c, None)
                        fmt_dec_cols.pop(target_c, None)
                        fmt_str_cols.pop(target_c, None)
                        notice_msg = f"Reset format for '{target_c}' to raw"
                    elif fmt_comma_cols or fmt_rate_cols or fmt_scale_cols or fmt_dec_cols or fmt_str_cols:
                        fmt_comma_cols.clear()
                        fmt_rate_cols.clear()
                        fmt_scale_cols.clear()
                        fmt_dec_cols.clear()
                        fmt_str_cols.clear()
                        notice_msg = "Reset all column formats to raw"
                    else:
                        notice_msg = "All columns already raw"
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
            elif key == "\x0c":  # Ctrl-L: reload active tab from disk (or re-run [out])
                if not tab_names:
                    notice_msg = "No active table to reload"
                elif title in tab_sources:
                    try:
                        reloaded_df, _ = _load_or_eval_tab_rhs(raw_df, tab_sources[title], tables=None)
                        if reloaded_df is not None:
                            tab_frames[title] = reloaded_df
                            tab_views.pop(title, None)
                            raw_df = reloaded_df
                            if sort_col and sort_col in raw_df.columns:
                                display_df = raw_df.sort(sort_col, descending=sort_descending)
                            else:
                                sort_col = None
                                sort_descending = False
                                display_df = raw_df
                            chunk = pl.DataFrame()
                            gc.collect()
                            notice_msg = f"Reloaded '{title}' ({display_df.shape[0]:,} r x {display_df.shape[1]} c)"
                    except Exception as exc:
                        notice_msg = f"Reload error: {str(exc).splitlines()[0]}"
                elif title == "out" and title in tab_cmds:
                    try:
                        src_for_out = tab_frames.get(last_source_tab, raw_df)
                        reloaded_df, _ = _apply_view(
                            src_for_out,
                            tab_cmds["out"],
                            None,
                            False,
                            tables=tab_frames if multi_table else None,
                        )
                        if reloaded_df is not None:
                            tab_frames["out"] = reloaded_df
                            raw_df = reloaded_df
                            display_df = (
                                raw_df.sort(sort_col, descending=sort_descending)
                                if (sort_col and sort_col in raw_df.columns)
                                else raw_df
                            )
                            notice_msg = f"Re-ran '[out]' ({display_df.shape[0]:,} r x {display_df.shape[1]} c)"
                    except Exception as exc:
                        notice_msg = f"Reload error: {str(exc).splitlines()[0]}"
                else:
                    notice_msg = f"'{title}' has no backing file on disk to reload"
            elif key == "x":
                # Safely close ONLY the ephemeral `[out]` tab (works from any tab, never closes real tables)
                if "out" in tab_names and len(tab_names) > 1:
                    tab_names.remove("out")
                    freed_df = tab_frames.pop("out", None)
                    freed_bytes = int(freed_df.estimated_size()) if freed_df is not None else 0
                    del freed_df
                    tab_views.pop("out", None)
                    tab_cmds.pop("out", None)
                    tab_sources.pop("out", None)
                    tab_formats.pop("out", None)
                    multi_table = len(tab_names) > 1
                    if title == "out":
                        title = last_source_tab if last_source_tab in tab_names else tab_names[0]
                        active_tab_idx = tab_names.index(title)
                        raw_df = tab_frames[title]
                        saved = tab_views.get(title)
                        if saved is not None:
                            display_df = saved["display_df"]
                            sort_col = saved["sort_col"]
                            sort_descending = saved["sort_descending"]
                            selected_row_idx = saved["selected_row_idx"]
                            row_offset = saved["row_offset"]
                            selected_col_idx = saved["selected_col_idx"]
                            col_offset = saved["col_offset"]
                        else:
                            display_df = raw_df
                            sort_col = None
                            sort_descending = False
                            selected_row_idx = 0
                            row_offset = 0
                            selected_col_idx = 0
                            col_offset = 0
                        sel_anchor = None
                        sel_visual_mode = False
                    else:
                        active_tab_idx = tab_names.index(title)
                    chunk = pl.DataFrame()
                    gc.collect()
                    notice_msg = f"Closed '[out]' (freed {_format_mem_size(freed_bytes)})"
            elif key == "X":
                # Close active tab (including the last remaining table) and immediately release its RAM
                if not tab_names:
                    notice_msg = "No open tables (press ':' to load or 'Q' to exit)"
                else:
                    closed_name = tab_names.pop(active_tab_idx)
                    freed_df = tab_frames.pop(closed_name, None)
                    freed_bytes = int(freed_df.estimated_size()) if freed_df is not None else 0
                    del freed_df
                    tab_views.pop(closed_name, None)
                    tab_cmds.pop(closed_name, None)
                    tab_sources.pop(closed_name, None)
                    tab_formats.pop(closed_name, None)
                    multi_table = len(tab_names) > 1
                    if tab_names:
                        active_tab_idx = min(active_tab_idx, len(tab_names) - 1)
                        title = tab_names[active_tab_idx]
                        if title != "out":
                            last_source_tab = title
                        raw_df = tab_frames[title]
                        saved = tab_views.get(title)
                        if saved is not None:
                            display_df = saved["display_df"]
                            sort_col = saved["sort_col"]
                            sort_descending = saved["sort_descending"]
                            selected_row_idx = saved["selected_row_idx"]
                            row_offset = saved["row_offset"]
                            selected_col_idx = saved["selected_col_idx"]
                            col_offset = saved["col_offset"]
                        else:
                            display_df = raw_df
                            sort_col = None
                            sort_descending = False
                            selected_row_idx = 0
                            row_offset = 0
                            selected_col_idx = 0
                            col_offset = 0
                    else:
                        active_tab_idx = 0
                        title = "empty"
                        last_source_tab = "empty"
                        raw_df = pl.DataFrame()
                        display_df = raw_df
                        sort_col = None
                        sort_descending = False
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
