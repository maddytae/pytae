"""Cell formatting, clipboard helpers, stats, freq/hist breakdowns, and search/jump parsers."""

from __future__ import annotations

import datetime
import math
import os
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl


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
    single_line: bool = False,
) -> str:
    """Format a single cell value for grid display or WYSIWYG copy (numeric & string formats)."""
    def _clean_nl(s: str) -> str:
        if single_line and ("\n" in s or "\r" in s):
            return s.replace("\r\n", "↵").replace("\n", "↵").replace("\r", "↵")
        return s

    if val is None:
        return "" if null_as_empty else "null"
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, str) and str_mode is not None:
        cleaned = val.strip()
        if str_mode == "upper":
            return _clean_nl(cleaned.upper())
        if str_mode == "lower":
            return _clean_nl(cleaned.lower())
        if str_mode == "proper":
            return _clean_nl(cleaned.title())
        return _clean_nl(cleaned)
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
    return _clean_nl(str(val))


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
            sum_v = s.sum()
            fmt = lambda v: "null" if v is None else (f"{v:,.4g}" if isinstance(v, float) else f"{v:,}")
            lines.append(
                f" Min: {fmt(min_v)}  |  Mean: {fmt(mean_v)}  |  Median: {fmt(med_v)}  |  Std: {fmt(std_v)}  |  Max: {fmt(max_v)}  |  Sum: {fmt(sum_v)}"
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



def _coerce_filter_scalar(raw: str, dtype: pl.DataType) -> Any:
    """Coerce a raw user token to a Python scalar matching *dtype* where appropriate."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    if dtype.is_numeric():
        try:
            return int(s) if dtype.is_integer() else float(s)
        except ValueError:
            try:
                return float(s)
            except ValueError as exc:
                raise ValueError(f"Expected a number for numeric column, got '{s}'") from exc
    if dtype == pl.Boolean:
        low = s.lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
        raise ValueError(f"Expected true/false for boolean column, got '{s}'")
    return s


def _parse_column_filter_expr(raw: str, dtype: pl.DataType) -> tuple[str, Any]:
    """Parse an inline column filter like ``> 100``, ``!= null``, ``~^NY``, or ``in A, B``."""
    s = raw.strip()
    if not s:
        raise ValueError("Empty filter expression")
    low = s.lower()
    if low in ("null", "== null", "= null", "is null"):
        return ("==", None)
    if low in ("!null", "!= null", "not null", "is not null"):
        return ("!=", None)
    if s.startswith("!~"):
        pat = s[2:].strip()
        if not pat:
            raise ValueError("Expected regex pattern after '!~'")
        re.compile(pat)
        return ("!~", pat)
    if s.startswith("~"):
        pat = s[1:].strip()
        if not pat:
            raise ValueError("Expected regex pattern after '~'")
        re.compile(pat)
        return ("~", pat)
    m_not_in = re.match(r"^not\s+in\s+(.+)$", s, re.IGNORECASE)
    if m_not_in:
        items = [_coerce_filter_scalar(tok, dtype) for tok in m_not_in.group(1).split(",") if tok.strip()]
        if not items:
            raise ValueError("Expected comma-separated values after 'not in'")
        return ("not in", items)
    m_in = re.match(r"^in\s+(.+)$", s, re.IGNORECASE)
    if m_in:
        items = [_coerce_filter_scalar(tok, dtype) for tok in m_in.group(1).split(",") if tok.strip()]
        if not items:
            raise ValueError("Expected comma-separated values after 'in'")
        return ("in", items)
    m_cmp = re.match(r"^(>=|<=|!=|==|=|>|<)\s*(.+)$", s)
    if m_cmp:
        op_raw, rhs = m_cmp.group(1), m_cmp.group(2).strip()
        op = "==" if op_raw == "=" else op_raw
        if rhs.lower() == "null" and op in ("==", "!="):
            return (op, None)
        return (op, _coerce_filter_scalar(rhs, dtype))
    # Bare value -> equality
    return ("==", _coerce_filter_scalar(s, dtype))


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
        elif op == "~":
            expr = col_expr.cast(pl.String).str.contains(f"(?i){val}").fill_null(False)
        elif op == "!~":
            expr = (~col_expr.cast(pl.String).str.contains(f"(?i){val}")).fill_null(True)
        elif op == "in":
            expr = col_expr.is_in(val).fill_null(False)
        elif op == "not in":
            expr = (~col_expr.is_in(val)).fill_null(True)
        else:
            lit_val = pl.lit(val)
            if op == "==":
                expr = col_expr.eq(lit_val).fill_null(False)
            elif op == "!=":
                expr = col_expr.ne(lit_val).fill_null(True)
            elif op == ">":
                expr = col_expr.gt(lit_val).fill_null(False)
            elif op == ">=":
                expr = col_expr.ge(lit_val).fill_null(False)
            elif op == "<":
                expr = col_expr.lt(lit_val).fill_null(False)
            elif op == "<=":
                expr = col_expr.le(lit_val).fill_null(False)
            else:
                expr = col_expr.eq(lit_val).fill_null(False)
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
            elif op in ("~", "!~"):
                esc_p = str(val).replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
                base_c = f"{c_ref}.str.contains('{esc_p}', case=False)"
                f_clauses.append(f"~{base_c}" if op == "!~" else base_c)
            elif op in ("in", "not in"):
                fmt_items = [
                    "'" + str(x).replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"') + "'"
                    if isinstance(x, str)
                    else str(x)
                    for x in val
                ]
                base_in = f"{c_ref}.isin([{', '.join(fmt_items)}])"
                f_clauses.append(f"~{base_in}" if op == "not in" else base_in)
            elif isinstance(val, str):
                escaped = val.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
                f_clauses.append(f"{c_ref} {op} '{escaped}'")
            elif isinstance(val, (datetime.date, datetime.datetime)):
                f_clauses.append(f"{c_ref} {op} '{val.isoformat()}'")
            else:
                f_clauses.append(f"{c_ref} {op} {val}")
        parts.append(f'-filter "{" and ".join(f_clauses)}"')
    if sorts:
        s_clauses = [f"{c} desc" if is_desc else c for c, is_desc in sorts]
        parts.append(f'-arrange "{", ".join(s_clauses)}"')
    return " ".join(parts)


def _format_copied_cli_notice(cli_snippet: str, max_width: int = 120) -> str:
    """Format 1-line `Copied CLI: ...` confirmation with Option 1 left-truncation when wider than terminal."""
    prefix = "Copied CLI: "
    avail = max(12, max_width - len(prefix) - 2)
    if len(cli_snippet) <= avail:
        return f"{prefix}{cli_snippet}"
    return f"{prefix}…{cli_snippet[-(avail - 1):]}"


def _format_view_cli_notice(
    quick_filters: dict[str, tuple[str, Any]],
    sorts: list[tuple[str, bool]],
    row_count: int,
    max_width: int = 120,
    *,
    cleared_kind: str = "filter",
    max_lines: int = 3,
) -> str:
    """Format active quick filters & sorts as copyable Pytae CLI code for the bottom status bar.

    Wraps cleanly up to *max_lines* (default 3) when long, keeping the row-count / `Ctrl+y` suffix
    visible on the final line.
    """
    cmd = _build_pytae_view_cli(quick_filters, sorts)
    if not cmd:
        if cleared_kind == "sort":
            return "Cleared all sorts"
        return f"Cleared all filters ({row_count:,} r)"
    suffix = f" ({row_count:,} r · Ctrl+y copy)" if quick_filters else " (Ctrl+y copy)"
    line_w = max(20, max_width - 2)
    full = f"{cmd}{suffix}"
    if len(full) <= line_w:
        return full
    if max_lines <= 1:
        avail = max(8, line_w - len(suffix))
        if len(cmd) > avail:
            cmd = "…" + cmd[-(avail - 1):]
        return f"{cmd}{suffix}"

    # Wrap `cmd` cleanly across up to `max_lines`, preferring breaks before `-arrange` or spaces
    lines: list[str] = []
    rem = cmd
    while rem and len(lines) < max_lines - 1:
        if len(rem) <= line_w:
            lines.append(rem)
            rem = ""
            break
        arr_idx = rem.find(" -arrange ")
        if 0 < arr_idx <= line_w:
            cut = arr_idx
        else:
            cut = rem.rfind(" ", 0, line_w + 1)
            if cut <= 0:
                cut = line_w
        lines.append(rem[:cut].rstrip())
        rem = rem[cut:].lstrip()

    if rem:
        last_avail = max(8, line_w - len(suffix))
        if len(rem) > last_avail:
            rem = "…" + rem[-(last_avail - 1):]
        lines.append(f"{rem}{suffix}")
    else:
        if lines and len(lines[-1]) + len(suffix) <= line_w:
            lines[-1] = f"{lines[-1]}{suffix}"
        elif len(lines) < max_lines:
            lines.append(suffix.lstrip())
        else:
            last_avail = max(8, line_w - len(suffix))
            tail = lines[-1]
            if len(tail) > last_avail:
                tail = tail[: last_avail - 1] + "…"
            lines[-1] = f"{tail}{suffix}"
    return "\n".join(lines)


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

    # Numeric -> 10-bin equal-width histogram (+ null/NaN/Inf row if any)
    valid_mask = pl.col(col_name).is_not_null() & (pl.col(col_name).is_finite() if is_float else pl.lit(True))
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


