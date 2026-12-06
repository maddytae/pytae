"""Terminal-native interactive data grid browser for pytae datasets."""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import sys
from collections.abc import Callable
from typing import Any

import polars as pl

_EXCEL_MAX_ROWS = 1_048_576


def _df_to_tsv(df: pl.DataFrame, *, include_header: bool) -> str:
    """Serialize a Polars DataFrame to tab-separated text using Polars' native Rust writer."""
    return df.write_csv(separator="\t", include_header=include_header, null_value="").rstrip("\r\n")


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


def _flatten_pipeline_cmd(cmd: str) -> str:
    """Collapse a multi-line pipeline command (and optional trailing '\\') into a single CLI string."""
    return " ".join(line.rstrip("\\").strip() for line in cmd.splitlines() if line.strip())


def _run_pipeline_cmd(raw_df: pl.DataFrame, cmd: str) -> tuple[pl.DataFrame | None, str | None]:
    """Execute a Pytae CLI pipeline string against *raw_df* (exposed as ``data``) in-process.

    Returns ``(result_polars_df, status_text)`` where ``result_polars_df`` is None if the
    command produced non-tabular output (e.g. ``-shape`` or ``-o file.parquet``).
    """
    flat_cmd = _flatten_pipeline_cmd(cmd)
    if re.search(r"(?:^|\s)-browse(?:\s|$)", flat_cmd):
        raise ValueError("nested -browse is not supported inside ':' prompt")

    from pytae.dataframe import DataFrame as PytaeDataFrame
    from pytae.workbench import Workbench

    buf_out = io.StringIO()
    buf_err = io.StringIO()
    wb = Workbench(load_config=False)
    try:
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            res = wb.run_pt(f"data {flat_cmd}", {"data": PytaeDataFrame(raw_df)})
    except SystemExit as exc:
        err_text = (buf_err.getvalue() or buf_out.getvalue()).strip()
        first_line = err_text.splitlines()[-1] if err_text else f"exit code {exc.code}"
        raise ValueError(first_line) from None
    finally:
        wb.cleanup()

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
    out_text = buf_out.getvalue().strip()
    if out_text:
        return None, out_text.splitlines()[0]
    if res is not None:
        return None, str(res).splitlines()[0]
    return None, "Command completed"


def _apply_view(
    raw_df: pl.DataFrame,
    pipeline_cmd: str | None,
    sort_col: str | None,
    sort_descending: bool,
) -> tuple[pl.DataFrame | None, str | None]:
    """Apply active Pytae CLI pipeline (always against *raw_df*) and sort order."""
    out: pl.DataFrame = raw_df
    status_text: str | None = None
    if pipeline_cmd:
        res_df, status_text = _run_pipeline_cmd(raw_df, pipeline_cmd)
        if res_df is None:
            return None, status_text
        out = res_df
    if sort_col and sort_col in out.columns:
        out = out.sort(sort_col, descending=sort_descending)
    return out, status_text


def browse_dataframe(
    df: Any,
    title: str = "pytae browser",
    output_fn: Callable[[str], None] = print,
    *,
    input_fn: Callable[[], str] | None = None,
    clipboard_fn: Callable[[str], bool] | None = None,
    max_copy_rows: int = _EXCEL_MAX_ROWS,
) -> None:
    """Launch full-screen alternate buffer interactive terminal data browser.

    Interactive keybindings:
    - ``↑/↓/j/k``, ``PgUp/PgDn/u/d/Space``, ``g/G/Home/End``: Scroll rows
    - ``←/→/h/l/Tab``: Move focused column
    - ``s`` / ``S``: Toggle sort on focused column (``s``: asc→desc→off; ``S``: desc)
    - ``:``: Live Pytae CLI pipeline prompt (always runs on original raw table; full cursor editing + ``↑/↓`` history)
    - ``i``: Toggle column statistics popup for focused column
    - ``Shift+Arrows`` (or ``v`` + arrows): Select a rectangular cell range (``Esc`` clears selection)
    - ``c`` / ``C``: Copy focused cell (``c``) or column with header (``C``); when a range is selected,
      ``c`` copies the block without headers and ``C`` copies with headers
    - ``r`` / ``R``: Copy focused row as TSV without headers (``r``) or with headers (``R``)
    - ``a`` / ``A``: Copy entire active/filtered table as TSV without headers (``a``) or with headers (``A``),
      capped at Excel's 1,048,576-row limit (counting the header row when included)
    - ``x``: Reset active filter, sort order, and selection
    - ``q`` / ``Esc`` / ``Ctrl+C``: Exit browser

    Parameters
    ----------
    df : Any
        DataFrame to browse (Polars or Pytae DataFrame).
    title : str
        Header banner title or active table alias.
    output_fn : Callable[[str], None]
        Output function fallback when running non-interactively.
    input_fn : Callable[[], str] | None
        Key read function (used for testing and custom event pumps).
    clipboard_fn : Callable[[str], bool] | None
        Optional clipboard copy callback (used for testing).
    """
    if df is None:
        output_fn("pytae browser: no data to browse.")
        return

    # Extract underlying Polars DataFrame
    raw_df: pl.DataFrame
    if isinstance(df, pl.DataFrame):
        raw_df = df
    elif isinstance(df, pl.LazyFrame):
        raw_df = df.collect()
    elif hasattr(df, "to_polars"):
        raw_df = df.to_polars()
    elif hasattr(df, "_df") and isinstance(df._df, pl.DataFrame):
        raw_df = df._df
    elif hasattr(df, "_eager_df"):
        raw_df = df._eager_df()
    else:
        try:
            raw_df = pl.DataFrame(df)
        except Exception as exc:
            output_fn(f"pytae browser error: cannot convert object to table: {exc}")
            return

    raw_rows, total_cols = raw_df.shape
    if raw_rows == 0 or total_cols == 0:
        output_fn(f"{title}: empty table (0 rows x {total_cols} cols)")
        return

    # Fallback to standard head preview if stdout or stdin is not an interactive terminal
    if input_fn is None and (not sys.stdout.isatty() or not sys.stdin.isatty()):
        output_fn(f"--- {title} ({raw_rows:,} rows x {total_cols} cols) ---")
        output_fn(str(raw_df.head(50)))
        return

    copy_fn = clipboard_fn or _default_clipboard_copy

    # Working copy and interactive view state
    display_df = raw_df
    sort_col: str | None = None
    sort_descending: bool = False
    pipeline_cmd: str | None = None
    cmd_mode: bool = False
    cmd_buf: str = ""
    cmd_cursor: int = 0
    cmd_history: list[str] = []
    cmd_hist_idx: int | None = None
    cmd_draft: str = ""
    show_stats: bool = False
    notice_msg: str = ""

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

                def _read_key() -> str:
                    assert fd is not None
                    ch = os.read(fd, 1).decode("latin1")
                    if ch == "\x1b":
                        import select

                        if select.select([fd], [], [], 0.05)[0]:
                            seq = os.read(fd, 6).decode("latin1")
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
        # Enter alternate screen buffer, clear screen, hide cursor
        sys.stdout.write("\x1b[?1049h\x1b[2J\x1b[?25l")
        sys.stdout.flush()

        while True:
            total_rows, total_cols = display_df.shape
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
            if show_stats and total_cols > 0:
                stats_lines = _format_column_stats(display_df, col_names[selected_col_idx])

            # Available rows for data rows:
            # Term height minus Title (1), Header (1), Dtype (1), Divider (1), Status Bar (1), Help/Prompt (>=1), plus stats box
            prompt_extra = 0
            if cmd_mode:
                n_cmd_lines = len(cmd_buf.split("\n"))
                prompt_extra = min(8, max(1, n_cmd_lines)) - 1
            extra_rows = ((len(stats_lines) + 1) if stats_lines else 0) + prompt_extra
            visible_data_rows = max(2, term_h - 6 - extra_rows)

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

            col_widths: list[int] = []
            visible_cols: list[int] = []

            curr_w = 0
            for c_idx in range(col_offset, total_cols):
                c_name = col_names[c_idx]
                cw = max(len(c_name), 10) + 2
                space_needed = cw if not visible_cols else (cw + 1)
                if curr_w + space_needed > rem_w and visible_cols:
                    break
                visible_cols.append(c_idx)
                col_widths.append(cw)
                curr_w += space_needed

            if selected_col_idx >= col_offset + len(visible_cols) and visible_cols:
                col_offset = selected_col_idx - len(visible_cols) + 1
                visible_cols = []
                col_widths = []
                curr_w = 0
                for c_idx in range(col_offset, total_cols):
                    c_name = col_names[c_idx]
                    cw = max(len(c_name), 10) + 2
                    space_needed = cw if not visible_cols else (cw + 1)
                    if curr_w + space_needed > rem_w and visible_cols:
                        break
                    visible_cols.append(c_idx)
                    col_widths.append(cw)
                    curr_w += space_needed

            # Slice current visible viewport chunk
            chunk = display_df.slice(row_offset, visible_data_rows)

            # Render Screen Buffer
            out: list[str] = ["\x1b[H"]  # Move to Top-Left (1,1)

            # 1. Header Banner
            sort_label = (
                f" | Sort: {sort_col} ({'desc' if sort_descending else 'asc'})"
                if sort_col
                else ("" if pipeline_cmd else " | Natural Order")
            )
            flat_banner_cmd = _flatten_pipeline_cmd(pipeline_cmd) if pipeline_cmd else ""
            cmd_label = f" | Cmd: {flat_banner_cmd}" if flat_banner_cmd else ""
            row_count_label = (
                f"{total_rows:,}/{raw_rows:,} rows" if pipeline_cmd else f"{total_rows:,} rows"
            )
            banner = (
                f" PYTAE WORKBENCH BROWSER :: {title} ({row_count_label} x {total_cols} cols)"
                f"{sort_label}{cmd_label}"
            )
            if len(banner) > term_w and pipeline_cmd:
                banner = f" PYTAE BROWSER :: {title} ({row_count_label} x {total_cols}c){cmd_label}{sort_label}"
            out.append(f"\x1b[2K\x1b[7m{banner.ljust(term_w)[:term_w]}\x1b[0m\n")

            # 2. Sticky Header Columns
            idx_header = "#".rjust(idx_w)
            header_parts = [f"\x1b[90m{idx_header}\x1b[0m"]
            dtype_parts = [f"\x1b[90m{''.rjust(idx_w)}\x1b[0m"]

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
                    header_parts.append(f"\x1b[1;30;46m{disp_name}\x1b[0m")
                    dtype_parts.append(f"\x1b[36m{disp_dtype}\x1b[0m")
                else:
                    header_parts.append(f"\x1b[1;37m{disp_name}\x1b[0m")
                    dtype_parts.append(f"\x1b[90m{disp_dtype}\x1b[0m")

            out.append(f"\x1b[2K{' '.join(header_parts)}\n")
            out.append(f"\x1b[2K{' '.join(dtype_parts)}\n")
            out.append(f"\x1b[2K\x1b[90m{'─' * term_w}\x1b[0m\n")

            # Compute active selection rectangle bounds if any
            sel_bounds: tuple[int, int, int, int] | None = None
            if sel_anchor is not None and total_rows > 0:
                a_r = max(0, min(sel_anchor[0], total_rows - 1))
                a_c = max(0, min(sel_anchor[1], total_cols - 1))
                sel_bounds = (
                    min(a_r, selected_row_idx),
                    max(a_r, selected_row_idx),
                    min(a_c, selected_col_idx),
                    max(a_c, selected_col_idx),
                )

            # 3. Data Rows
            chunk_rows = chunk.shape[0]
            for r_idx in range(visible_data_rows):
                if r_idx < chunk_rows:
                    abs_row_zero = row_offset + r_idx
                    abs_row_idx = abs_row_zero + 1
                    is_selected_row = abs_row_zero == selected_row_idx
                    if is_selected_row:
                        idx_txt = f"▸{abs_row_idx}".rjust(idx_w)
                        row_parts = [f"\x1b[1;36m{idx_txt}\x1b[0m"]
                    else:
                        row_parts = [f"\x1b[90m{str(abs_row_idx).rjust(idx_w)}\x1b[0m"]
                    for i, c_idx in enumerate(visible_cols):
                        c_name = col_names[c_idx]
                        cw = col_widths[i]
                        val = chunk[c_name][r_idx]
                        val_str = "null" if val is None else str(val)
                        disp_val = val_str.ljust(cw)[:cw]
                        in_sel = (
                            sel_bounds is not None
                            and sel_bounds[0] <= abs_row_zero <= sel_bounds[1]
                            and sel_bounds[2] <= c_idx <= sel_bounds[3]
                        )
                        if is_selected_row and c_idx == selected_col_idx:
                            row_parts.append(f"\x1b[1;30;46m{disp_val}\x1b[0m")
                        elif in_sel:
                            row_parts.append(f"\x1b[37;44m{disp_val}\x1b[0m")
                        elif is_selected_row:
                            row_parts.append(f"\x1b[1m{disp_val}\x1b[0m")
                        elif c_idx == selected_col_idx:
                            row_parts.append(f"\x1b[36m{disp_val}\x1b[0m")
                        elif val is None:
                            row_parts.append(f"\x1b[90m{disp_val}\x1b[0m")
                        else:
                            row_parts.append(disp_val)
                    out.append(f"\x1b[2K{' '.join(row_parts)}\n")
                else:
                    out.append(f"\x1b[2K\x1b[90m{'~'.rjust(idx_w)}\x1b[0m\n")

            # Optional inline column stats panel
            if stats_lines:
                out.append(f"\x1b[2K\x1b[36m{'─' * term_w}\x1b[0m\n")
                for s_line in stats_lines:
                    out.append(f"\x1b[2K\x1b[36m{s_line.ljust(term_w)[:term_w]}\x1b[0m\n")

            # 4. Status Bar & Key Help / Command Prompt
            cur_col_name = col_names[selected_col_idx] if total_cols > 0 else ""
            cur_dtype = str(display_df.schema[cur_col_name]) if total_cols > 0 else ""
            row_start = (row_offset + 1) if total_rows > 0 else 0
            row_end = min(total_rows, row_offset + chunk_rows)
            cur_row_num = (selected_row_idx + 1) if total_rows > 0 else 0
            sel_status = ""
            if sel_bounds is not None:
                sel_r = sel_bounds[1] - sel_bounds[0] + 1
                sel_c = sel_bounds[3] - sel_bounds[2] + 1
                sel_status = f" | Selected: {sel_r:,}x{sel_c}"
            col_status = (
                f"Col [{selected_col_idx + 1}/{total_cols}]: '{cur_col_name}' ({cur_dtype})"
                if total_cols > 0
                else "0 cols"
            )
            status_line = (
                f" Row {cur_row_num:,}/{total_rows:,} (Rows: {row_start:,}–{row_end:,}) | "
                f"{col_status}{sel_status}"
            )
            out.append(f"\x1b[2K\x1b[7m{status_line.ljust(term_w)[:term_w]}\x1b[0m\n")

            if cmd_mode:
                cmd_cursor = max(0, min(cmd_cursor, len(cmd_buf)))
                c_lines, cur_li, cur_ci = _cursor_line_col(cmd_buf, cmd_cursor)
                max_vis_lines = 8
                line_win_start = 0
                if cur_li >= max_vis_lines:
                    line_win_start = cur_li - max_vis_lines + 1
                vis_lines = c_lines[line_win_start : line_win_start + max_vis_lines]
                hint_suffix = "  (2xEnter/Ctrl+D: run, Esc: cancel)"
                for idx_v, line_txt in enumerate(vis_lines):
                    abs_li = line_win_start + idx_v
                    is_last_vis = idx_v == len(vis_lines) - 1
                    prefix = " pytae> " if abs_li == 0 else "      > "
                    suffix = hint_suffix if is_last_vis else ""
                    avail = max(10, term_w - len(prefix) - len(suffix) - 1)
                    if abs_li == cur_li:
                        win_start = (cur_ci - avail + 1) if cur_ci >= avail else 0
                        vis_txt = line_txt[win_start : win_start + avail]
                        rel_cur = cur_ci - win_start
                        before = vis_txt[:rel_cur]
                        cur_ch = vis_txt[rel_cur] if rel_cur < len(vis_txt) else " "
                        after = vis_txt[rel_cur + 1 :] if rel_cur < len(vis_txt) else ""
                        pad_len = max(0, term_w - len(prefix) - len(before) - 1 - len(after) - len(suffix))
                        rendered = (
                            f"\x1b[2K\x1b[1;33m{prefix}{before}\x1b[7m{cur_ch}\x1b[27m{after}"
                            f"\x1b[0;90m{' ' * pad_len}{suffix}\x1b[0m"
                        )
                    else:
                        vis_txt = line_txt[:avail]
                        pad_len = max(0, term_w - len(prefix) - len(vis_txt) - len(suffix))
                        rendered = (
                            f"\x1b[2K\x1b[1;33m{prefix}{vis_txt}"
                            f"\x1b[0;90m{' ' * pad_len}{suffix}\x1b[0m"
                        )
                    out.append(rendered + ("" if is_last_vis else "\n"))
            elif notice_msg:
                out.append(f"\x1b[2K\x1b[33m {notice_msg.ljust(term_w - 1)[:term_w - 1]}\x1b[0m")
            else:
                help_line = (
                    " [Arrows]: Move | [Shift+Arrows/v]: Select | [:]: Command | [s/S]: Sort | "
                    "[i]: Stats | [c/C/r/R/a/A]: Copy | [x]: Reset | [q]: Exit"
                )
                out.append(f"\x1b[2K\x1b[90m{help_line.ljust(term_w)[:term_w]}\x1b[0m")

            sys.stdout.write("".join(out))
            sys.stdout.flush()

            # Handle Keyboard Input
            key = get_key()

            if cmd_mode:
                if key in ("esc", "ctrl_c"):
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
                        cmd_mode = False
                        cmd_hist_idx = None
                        if not expr:
                            pipeline_cmd = None
                            sort_col = None
                            sort_descending = False
                            display_df = raw_df
                            selected_row_idx = 0
                            row_offset = 0
                            selected_col_idx = 0
                            col_offset = 0
                            notice_msg = "Pipeline cleared (showing raw table)"
                        else:
                            try:
                                new_df, status_text = _apply_view(raw_df, expr, None, False)
                                if not cmd_history or cmd_history[-1] != expr:
                                    cmd_history.append(expr)
                                if new_df is not None:
                                    pipeline_cmd = expr
                                    sort_col = None
                                    sort_descending = False
                                    display_df = new_df
                                    selected_row_idx = 0
                                    row_offset = 0
                                    selected_col_idx = 0
                                    col_offset = 0
                                    notice_msg = (
                                        f"Applied: {display_df.shape[0]:,} rows x {display_df.shape[1]} cols"
                                    )
                                else:
                                    notice_msg = status_text or "Command completed"
                            except Exception as exc:
                                notice_msg = f"Command error: {str(exc).splitlines()[0]}"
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
                elif key == "delete":
                    if cmd_cursor < len(cmd_buf):
                        cmd_buf = cmd_buf[:cmd_cursor] + cmd_buf[cmd_cursor + 1 :]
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

            if show_stats and key in ("i", "I", "esc", "enter"):
                show_stats = False
                continue

            if sel_anchor is not None and key == "esc":
                sel_anchor = None
                sel_visual_mode = False
                notice_msg = "Selection cleared"
                continue

            if key in ("q", "Q", "esc", "ctrl_c"):
                break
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
                    notice_msg = "Selection cleared"
                else:
                    sel_anchor = (selected_row_idx, selected_col_idx)
                    sel_visual_mode = True
                    notice_msg = "Select mode: move with arrows, c=copy data, C=copy with headers, Esc=cancel"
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
            elif key in ("right", "l", "L", "\t"):
                if not sel_visual_mode:
                    sel_anchor = None
                if selected_col_idx < total_cols - 1:
                    selected_col_idx += 1
            elif key in ("left", "h", "H"):
                if not sel_visual_mode:
                    sel_anchor = None
                if selected_col_idx > 0:
                    selected_col_idx -= 1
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
                    sorted_df, _ = _apply_view(raw_df, pipeline_cmd, sort_col, sort_descending)
                    if sorted_df is not None:
                        display_df = sorted_df
                    selected_row_idx = 0
                    row_offset = 0
            elif key == "S":
                # Direct sort descending on focused column
                if total_cols > 0:
                    sel_anchor = None
                    sel_visual_mode = False
                    sort_col = col_names[selected_col_idx]
                    sort_descending = True
                    sorted_df, _ = _apply_view(raw_df, pipeline_cmd, sort_col, sort_descending)
                    if sorted_df is not None:
                        display_df = sorted_df
                    selected_row_idx = 0
                    row_offset = 0
            elif key == ":":
                sel_anchor = None
                sel_visual_mode = False
                cmd_mode = True
                cmd_buf = pipeline_cmd or ""
                cmd_cursor = len(cmd_buf)
                cmd_hist_idx = None
                cmd_draft = cmd_buf
            elif key in ("i", "I"):
                show_stats = not show_stats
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
                            sub_df = display_df.select(sel_cols).slice(r0, n_r)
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
                        text = "" if val is None else str(val)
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
                            text = _df_to_tsv(display_df.select([cur_col_name]), include_header=True)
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
                        text = _df_to_tsv(display_df, include_header=include_headers)
                        if copy_fn(text):
                            hdr_lbl = "with headers" if include_headers else "no headers"
                            notice_msg = f"Copied all ({total_rows:,} rows x {total_cols} cols, {hdr_lbl})"
                        else:
                            notice_msg = "Clipboard unavailable"
            elif key in ("r", "R"):
                if total_rows > 0:
                    include_headers = key == "R"
                    row_df = display_df.slice(selected_row_idx, 1)
                    text = _df_to_tsv(row_df, include_header=include_headers)
                    if copy_fn(text):
                        hdr_lbl = "with headers" if include_headers else "no headers"
                        notice_msg = f"Copied row #{selected_row_idx + 1} ({total_cols} cols, {hdr_lbl})"
                    else:
                        notice_msg = "Clipboard unavailable"
            elif key in ("x", "X"):
                # Reset sort, pipeline, and selection
                sel_anchor = None
                sel_visual_mode = False
                sort_col = None
                sort_descending = False
                pipeline_cmd = None
                display_df = raw_df
                selected_row_idx = 0
                row_offset = 0
                selected_col_idx = 0
                col_offset = 0
                notice_msg = "View reset"

    finally:
        # Restore main screen buffer and show cursor
        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
        if fd is not None and old_termios is not None:
            try:
                import termios

                termios.tcsetattr(fd, termios.TCSADRAIN, old_termios)
            except Exception:
                pass
