"""Main interactive event loop for `pytae -i`."""

from __future__ import annotations

import gc
import os
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl

from .execution import (
    _SGR_MOUSE_RE,
    _TAB_ASSIGN_RE,
    _apply_view,
    _complete_cmd_token,
    _cursor_line_col,
    _extract_polars,
    _flatten_pipeline_cmd,
    _line_col_to_cursor,
    _load_or_eval_tab_rhs,
    _maybe_extract_polars,
    _run_py_magic,
    _run_shell_cmd,
    _run_sql_magic,
    _text_to_output_df,
)
from .formatting import (
    _apply_display_format_for_copy,
    _apply_quick_filters_and_sort,
    _build_column_breakdown,
    _build_pytae_view_cli,
    _default_clipboard_copy,
    _df_to_tsv,
    _format_cell_display,
    _format_column_stats,
    _format_copied_cli_notice,
    _format_cwd_compact,
    _format_mem_size,
    _format_view_cli_notice,
    _match_series_find,
    _parse_find_query,
    _parse_jump_target,
    _selection_math_summary,
)
from .themes import (
    _DEFAULT_THEME,
    _EXCEL_MAX_ROWS,
    _OUTPUT_TAB,
    _TOP_BANNER_STYLE,
    _default_history_path,
    _load_cmd_history,
    _save_cmd_history,
    _Theme,
)
from .ui import (
    _build_variables_pane_lines,
    _format_help_overlay,
    _format_help_ribbon,
    _format_tab_bar_ansi,
)


def _release_os_memory() -> None:
    """Run Python GC and ask the OS allocator (macOS/Linux/Windows) to return freed pages to the OS."""
    gc.collect()
    try:
        import ctypes

        if sys.platform == "darwin":
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            lib.malloc_zone_pressure_relief(None, 0)
        elif sys.platform.startswith("linux"):
            libc = ctypes.CDLL("libc.so.6")
            libc.malloc_trim(0)
        elif sys.platform == "win32":
            try:
                ctypes.CDLL("ucrtbase")._heapmin()
            except Exception:
                pass
            windll = getattr(ctypes, "windll", None)
            if windll is not None:
                k32 = windll.kernel32
                k32.GetCurrentProcess.restype = ctypes.c_void_p
                k32.SetProcessWorkingSetSize.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_size_t,
                    ctypes.c_size_t,
                ]
                proc = k32.GetCurrentProcess()
                k32.SetProcessWorkingSetSize(proc, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
    except Exception:
        pass


def _decode_escape_seq(seq: str) -> str:
    """Decode a POSIX terminal escape sequence (after leading ``\\x1b``) into a canonical key name."""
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
    if seq in ("[A", "OA"):
        return "up"
    if seq in ("[B", "OB"):
        return "down"
    if seq in ("[C", "OC"):
        return "right"
    if seq in ("[D", "OD"):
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
    if seq in ("[H", "OH", "[1~", "[7~"):
        return "home"
    if seq in ("[F", "OF", "[4~", "[8~"):
        return "end"
    if seq == "[3~":
        return "delete"
    return "esc"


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
    table_sources: dict[str, str] | None = None,
    start_in_cmd: bool = False,
    consume_input: bool = False,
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
    - ``Q Q``: Press ``Q`` (Shift+q) twice to exit (``Esc``, ``q``, and ``Ctrl+C`` never exit accidentally)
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

    # Release caller container references so closing a tab with X immediately frees its RAM
    if consume_input:
        if isinstance(df, dict):
            df.clear()
        if isinstance(tables, dict):
            tables.clear()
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
    theme: _Theme = _DEFAULT_THEME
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
    quit_confirm: bool = False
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

    def _save_current_view() -> None:
        if title in tab_frames:
            tab_views[title] = {
                "display_df": display_df,
                "selected_row_idx": selected_row_idx,
                "row_offset": row_offset,
                "selected_col_idx": selected_col_idx,
                "col_offset": col_offset,
            }

    def _clear_tab_meta(name: str, *, include_formats: bool = False) -> None:
        tab_views.pop(name, None)
        tab_filters.pop(name, None)
        tab_sorts.pop(name, None)
        tab_zoom.pop(name, None)
        tab_sources.pop(name, None)
        if include_formats:
            tab_cmds.pop(name, None)
            tab_formats.pop(name, None)

    def _activate_tab(
        target_name: str,
        *,
        restore_view: bool = True,
        update_target: bool = True,
        hide_cursor: bool = False,
        clear_selection: bool = False,
    ) -> None:
        nonlocal active_tab_idx, title, last_source_tab, cmd_target_tab
        nonlocal raw_df, display_df, selected_row_idx, row_offset, selected_col_idx, col_offset
        nonlocal sel_anchor, sel_visual_mode, grid_cursor_visible
        active_tab_idx = tab_names.index(target_name)
        title = target_name
        if update_target and title != _OUTPUT_TAB:
            last_source_tab = title
            cmd_target_tab = title
        raw_df = tab_frames[title]
        saved = tab_views.get(title) if restore_view else None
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
        if clear_selection:
            sel_anchor = None
            sel_visual_mode = False
        if hide_cursor:
            grid_cursor_visible = False

    def _set_tab_df(
        target_name: str,
        new_df: pl.DataFrame,
        *,
        cmd_label: str = "",
        source_path: str | None = None,
        save_current: bool = True,
        activate: bool = True,
        clear_selection: bool = False,
    ) -> None:
        if save_current:
            _save_current_view()
        tab_frames[target_name] = new_df
        _clear_tab_meta(target_name)
        if source_path is not None:
            tab_sources[target_name] = source_path
        if cmd_label:
            tab_cmds[target_name] = cmd_label
        else:
            tab_cmds.pop(target_name, None)
        if target_name != _OUTPUT_TAB:
            _add_real_tab(target_name)
        if activate:
            _activate_tab(target_name, restore_view=False, clear_selection=clear_selection)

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
                # Disable suspend (VSUSP=Ctrl+Z, VDSUSP=Ctrl+Y), quit (VQUIT=Ctrl+\), and IEXTEN
                # so accidental Ctrl+z / Ctrl+\ never suspend or kill the TUI, and Ctrl+y reaches it.
                raw_attrs = termios.tcgetattr(fd)
                raw_attrs[3] &= ~getattr(termios, "IEXTEN", 0)
                for cc_name in ("VDSUSP", "VSUSP", "VQUIT"):
                    cc_idx = getattr(termios, cc_name, None)
                    if isinstance(cc_idx, int) and cc_idx < len(raw_attrs[6]):
                        raw_attrs[6][cc_idx] = b"\x00"
                termios.tcsetattr(fd, termios.TCSADRAIN, raw_attrs)

                def _read_key() -> str:
                    assert fd is not None
                    try:
                        raw_b = os.read(fd, 1)
                    except OSError:
                        return "eof"
                    except KeyboardInterrupt:
                        return "ctrl_c"
                    if not raw_b:
                        return "eof"
                    if raw_b[0] >= 0xC0:
                        import select

                        need = 1 if raw_b[0] < 0xE0 else (2 if raw_b[0] < 0xF0 else 3)
                        buf_b = bytearray(raw_b)
                        for _ in range(need):
                            if not select.select([fd], [], [], 0.02)[0]:
                                break
                            nxt_b = os.read(fd, 1)
                            if not nxt_b:
                                break
                            buf_b.extend(nxt_b)
                        try:
                            return buf_b.decode("utf-8")
                        except UnicodeDecodeError:
                            return buf_b.decode("latin1")
                    ch = raw_b.decode("latin1")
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
                            elif first_b == "O" and select.select([fd], [], [], 0.02)[0]:
                                seq = "O" + os.read(fd, 1).decode("latin1")
                            else:
                                seq = first_b
                            return _decode_escape_seq(seq)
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
            # Plus optional stats/shell drawer and optional pytae> prompt (60/40 split) or 1-3 line notice below the help ribbon
            max_notice_lines = min(3, max(1, term_h - 8))
            prompt_extra = 0
            if find_mode or jump_mode or save_mode:
                prompt_extra = 1
            elif cmd_mode or cmd_pane_open:
                prompt_extra = max(4, min(int(term_h * 0.4), term_h - 10))
            elif notice_msg:
                prompt_extra = min(max_notice_lines, notice_msg.count("\n") + 1)
            elif cur_filters or cur_sorts:
                preview_notice = _format_view_cli_notice(
                    cur_filters, cur_sorts, total_rows, term_w, max_lines=max_notice_lines
                )
                prompt_extra = min(max_notice_lines, preview_notice.count("\n") + 1)
            elif sel_anchor is not None:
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
                notice_msg = _format_view_cli_notice(
                    cur_filters, cur_sorts, total_rows, term_w, max_lines=max_notice_lines
                )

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
                    if title in real_tabs:
                        real_active_i = real_tabs.index(title)
                        real_pill_focused = table_pane_focused
                    else:
                        target_real = (
                            cmd_target_tab
                            if cmd_target_tab in real_tabs
                            else (last_source_tab if last_source_tab in real_tabs else "")
                        )
                        real_active_i = real_tabs.index(target_real) if target_real else -1
                        real_pill_focused = False
                    tab_budget = max(12, term_w - len(brand) - len(stats_tail) - right_w - 2)
                    tabs_ansi, tabs_w = _format_tab_bar_ansi(
                        real_tabs,
                        real_active_i,
                        theme,
                        max_chars=tab_budget,
                        pane_focused=real_pill_focused,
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
            empty_hints: list[str]
            if not real_tabs:
                empty_hints = [
                    " No tables loaded yet. Press ':' (or type below) to load data:",
                    "   p = sample:penguins",
                    "   df = path/to/file.parquet",
                    "   !ls",
                ]
            elif title == _OUTPUT_TAB and total_rows == 0 and total_cols == 0:
                empty_hints = [
                    " > is empty — run a command in ':' or press 'i' twice for freq/hist.",
                    " Press 'o' (or Tab) to return to your table.",
                ]
            elif cur_filters and total_rows == 0:
                empty_hints = [
                    " 0 rows match active filter(s).",
                    " Press 'f' to undo on the filtered column, 'F' to clear all filters, or '0' to reset.",
                ]
            else:
                empty_hints = []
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
                if len(real_tabs) > 1:
                    ribbon_items.append(("Tab", "Switch"))
                if real_tabs:
                    ribbon_items.append(("o", "Output"))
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
                ribbon_tail = [("?", "Help"), ("QQ", "Exit")]
            help_rendered = _format_help_ribbon(ribbon_items, ribbon_tail, term_w, theme=theme)
            has_below = bool(stats_lines) or cmd_mode or cmd_pane_open or find_mode or jump_mode or save_mode or bool(notice_msg)
            out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m\n")
            out.append(f"\x1b[2K{help_rendered}\n")
            if (cmd_mode or cmd_pane_open) and not (find_mode or jump_mode or save_mode):
                # Unified white-on-black header bar for Terminal (75%) │ Variables (25%)
                show_vars_hdr = term_w >= 100
                vars_hdr_w = max(24, min(42, term_w // 4)) if show_vars_hdr else 0
                term_hdr_w = (term_w - vars_hdr_w - 3) if show_vars_hdr else term_w
                rem_for_cwd = max(8, term_hdr_w - 5)
                cwd_lbl = _format_cwd_compact(min(56, rem_for_cwd)) or "~"
                term_pill_txt = f" {cwd_lbl} "
                term_pill_style = "\x1b[1;97;40m" if cmd_mode else "\x1b[2;37;40m"
                term_pill_ansi = f"{term_pill_style}{term_pill_txt}\x1b[0m{_TOP_BANNER_STYLE}"
                left_used = 1 + len(term_pill_txt)
                left_pad = " " * max(1, term_hdr_w - left_used)
                left_hdr_ansi = f" {term_pill_ansi}{left_pad}"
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
                    max_split_n = min(3, max(1, prompt_extra - 1))
                    if (cur_filters or cur_sorts) and notice_msg.startswith(("-filter", "-arrange")):
                        split_notice = _format_view_cli_notice(
                            cur_filters, cur_sorts, total_rows, left_w, max_lines=max_split_n
                        )
                    elif notice_msg.startswith("Copied CLI: ") and (cur_filters or cur_sorts):
                        split_notice = _format_copied_cli_notice(
                            _build_pytae_view_cli(cur_filters, cur_sorts), left_w
                        )
                    else:
                        split_notice = notice_msg
                    split_n_lines = split_notice.splitlines()[:max_split_n]
                    for sn_ln in split_n_lines:
                        n_txt = f" {sn_ln}"[:left_w]
                        left_rendered.append((f"{n_style}{n_txt.ljust(left_w)}\x1b[0m", left_w))
                    notice_rows = len(split_n_lines)
                elif prompt_extra >= 2:
                    left_rendered.append(("", 0))
                    notice_rows = 1

                reserve_below = 2 if show_notice_below else 0
                max_vis_lines = max(1, prompt_extra - notice_rows - reserve_below)
                live_win_start = 0
                if cur_li >= max_vis_lines:
                    live_win_start = cur_li - max_vis_lines + 1
                vis_live = c_lines[live_win_start : live_win_start + max_vis_lines]
                prompt_prefix_style = "\x1b[1m" if cmd_mode else "\x1b[90m"
                prompt_text_style = "\x1b[0m" if cmd_mode else "\x1b[90m"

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
                    left_rendered.append(
                        (f"{prompt_prefix_style}{prefix}{prompt_text_style}{vis_txt}\x1b[0m", plain_l)
                    )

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
                            v_style = "\x1b[90m" if v_dim else "\x1b[0m"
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
                n_lines = notice_msg.splitlines()[:max_notice_lines]
                out.append(
                    "\n".join(
                        f"\x1b[2K{n_style} {ln.ljust(term_w - 1)[:term_w - 1]}\x1b[0m"
                        for ln in n_lines
                    )
                )

            try:
                sys.stdout.write("".join(out))
                sys.stdout.flush()
            except OSError:
                break

            # Handle Keyboard Input
            try:
                key = get_key()
            except KeyboardInterrupt:
                key = "ctrl_c"

            if key == "eof":
                break
            if key != "Q":
                quit_confirm = False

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
                            from ..cli_parsing import resolve_input_path
                            from ..dataframe import DataFrame as _PytaeDF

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
                if key == "ctrl_c":
                    cmd_buf = ""
                    cmd_cursor = 0
                    cmd_hist_idx = None
                    notice_msg = ""
                elif key == "esc":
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
                                    _set_tab_df(_OUTPUT_TAB, at_df, cmd_label=flat_expr)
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
                                    _set_tab_df(_OUTPUT_TAB, sh_df, cmd_label=flat_expr)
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
                                        _save_current_view()
                                        for t_k, py_tab_df in assigned_tabs:
                                            _set_tab_df(t_k, py_tab_df, save_current=False, activate=False)
                                            focus_tab = t_k
                                        if py_out_df is not None:
                                            _set_tab_df(
                                                _OUTPUT_TAB,
                                                py_out_df,
                                                cmd_label="%py",
                                                save_current=False,
                                                activate=False,
                                            )
                                            focus_tab = _OUTPUT_TAB
                                        if focus_tab is not None:
                                            _activate_tab(focus_tab, restore_view=False)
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
                                    _set_tab_df(
                                        sql_target,
                                        sql_df,
                                        cmd_label="%sql" if sql_target == _OUTPUT_TAB else "",
                                    )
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
                                _set_tab_df(
                                    t_name,
                                    new_df,
                                    cmd_label=cmd_label_val,
                                    source_path=assigned_source_path,
                                )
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
                            cmd_buf, cmd_cursor, comp_cols or list(raw_df.columns), tab_names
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

            if shell_overlay and key in ("esc", "enter", "?", "ctrl_c"):
                shell_overlay = []
                continue

            if key == "?":
                show_stats = False
                shell_overlay = _format_help_overlay()
                continue

            if show_stats and key in ("esc", "enter", "ctrl_c"):
                show_stats = False
                continue

            if sel_anchor is not None and key in ("esc", "ctrl_c"):
                sel_anchor = None
                sel_visual_mode = False
                continue

            if key not in ("\t", "shift_tab", "o", "", "esc", "Q", "ctrl_c", ":", "\x17", "?"):
                grid_cursor_visible = True
            if key == "Q":
                if quit_confirm:
                    break
                quit_confirm = True
                notice_msg = "Press Q again to exit (any other key to cancel)"
                continue
            elif key == "ctrl_c":
                notice_msg = "Press Q twice to exit"
                continue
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
                notice_msg = "Press Q twice (Shift+q, Q) to exit"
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
                _save_current_view()
                if title == _OUTPUT_TAB:
                    next_real = last_source_tab if last_source_tab in real_tabs else real_tabs[0]
                elif len(real_tabs) > 1:
                    r_idx_t = real_tabs.index(title)
                    delta = -1 if key == "shift_tab" else 1
                    next_real = real_tabs[(r_idx_t + delta) % len(real_tabs)]
                else:
                    next_real = title
                _activate_tab(
                    next_real,
                    restore_view=True,
                    update_target=True,
                    hide_cursor=True,
                    clear_selection=True,
                )
            elif key == "o":
                # Dedicated toggle between current real table and `[output]` scratchpad
                if title == _OUTPUT_TAB:
                    if real_tabs:
                        _save_current_view()
                        target_real = last_source_tab if last_source_tab in real_tabs else real_tabs[0]
                        _activate_tab(
                            target_real,
                            restore_view=True,
                            update_target=False,
                            hide_cursor=True,
                            clear_selection=True,
                        )
                else:
                    _save_current_view()
                    last_source_tab = title
                    _activate_tab(
                        _OUTPUT_TAB,
                        restore_view=True,
                        update_target=False,
                        hide_cursor=True,
                        clear_selection=True,
                    )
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
                    notice_msg = _format_view_cli_notice(
                        cur_filters, cur_sorts, display_df.shape[0], term_w, cleared_kind="sort", max_lines=max_notice_lines
                    )
            elif key == "S":
                # Clear all sorts on active tab immediately
                if cur_sorts:
                    cur_sorts.clear()
                    display_df = _apply_quick_filters_and_sort(raw_df, cur_filters, cur_sorts)
                    sel_anchor = None
                    sel_visual_mode = False
                    selected_row_idx = 0
                    row_offset = 0
                    notice_msg = _format_view_cli_notice(
                        cur_filters, cur_sorts, display_df.shape[0], term_w, cleared_kind="sort", max_lines=max_notice_lines
                    )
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
                            notice_msg = _format_view_cli_notice(cur_filters, cur_sorts, display_df.shape[0], term_w, cleared_kind="filter", max_lines=max_notice_lines)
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
                    notice_msg = _format_view_cli_notice(cur_filters, cur_sorts, display_df.shape[0], term_w, cleared_kind="filter", max_lines=max_notice_lines)
                else:
                    notice_msg = "No active quick filters"
            elif key == "\x19":
                # Ctrl+y in table mode: copy runnable Pytae CLI snippet for active quick filters & sorts
                cli_snippet = _build_pytae_view_cli(cur_filters, cur_sorts)
                if not cli_snippet:
                    notice_msg = "No active filters or sorts to copy"
                elif copy_fn(cli_snippet):
                    notice_msg = _format_copied_cli_notice(cli_snippet, term_w)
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
            elif key == ":":
                # Focus Terminal (opens 60/40 split if closed; preserves draft if already open)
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
                        _set_tab_df(
                            _OUTPUT_TAB,
                            bd_df,
                            cmd_label=f"{bd_kind}({target_c})",
                            clear_selection=True,
                        )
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
                            _release_os_memory()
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
                # Clear `>` (keeping it pinned) OR close active real table and release its RAM
                if title == _OUTPUT_TAB:
                    freed_df = tab_frames.get(_OUTPUT_TAB)
                    freed_bytes = int(freed_df.estimated_size()) if freed_df is not None else 0
                    del freed_df
                    tab_frames[_OUTPUT_TAB] = pl.DataFrame()
                    _clear_tab_meta(_OUTPUT_TAB, include_formats=True)
                    if real_tabs:
                        target_real = last_source_tab if last_source_tab in real_tabs else real_tabs[0]
                        _activate_tab(target_real, restore_view=True, update_target=False, clear_selection=True)
                    else:
                        _activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
                    chunk = pl.DataFrame()
                    _release_os_memory()
                    notice_msg = f"Cleared '{_OUTPUT_TAB}' (freed {_format_mem_size(freed_bytes)})"
                else:
                    closed_name = tab_names.pop(active_tab_idx)
                    freed_df = tab_frames.pop(closed_name, None)
                    freed_bytes = int(freed_df.estimated_size()) if freed_df is not None else 0
                    del freed_df
                    py_ns.pop(closed_name, None)
                    py_ns.pop("df", None)
                    _clear_tab_meta(closed_name, include_formats=True)
                    rem_real = [t for t in tab_names if t != _OUTPUT_TAB]
                    if rem_real:
                        next_t = rem_real[min(active_tab_idx, len(rem_real) - 1)]
                        _activate_tab(next_t, restore_view=True, update_target=True, clear_selection=True)
                    else:
                        last_source_tab = _OUTPUT_TAB
                        cmd_target_tab = ""
                        _activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
                        find_matches = []
                        find_match_pos = 0
                        show_stats = False
                    chunk = pl.DataFrame()
                    _release_os_memory()
                    notice_msg = f"Closed '{closed_name}' (freed {_format_mem_size(freed_bytes)})"

    except KeyboardInterrupt:
        pass
    finally:
        if resolved_hist_path is not None and (len(cmd_history) != initial_hist_len or cmd_history):
            _save_cmd_history(cmd_history, resolved_hist_path)
        # Disable SGR mouse reporting, restore main screen buffer, and show cursor
        try:
            sys.stdout.write("\x1b[?1006l\x1b[?1000l\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
        except OSError:
            pass
        if fd is not None and old_termios is not None:
            try:
                import termios

                termios.tcsetattr(fd, termios.TCSADRAIN, old_termios)
            except Exception:
                pass
