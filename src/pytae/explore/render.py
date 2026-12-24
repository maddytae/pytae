"""Full-screen ANSI frame renderer for `pytae -i`."""

from __future__ import annotations

from typing import Any

import polars as pl

from .browser import render_browser_viewport
from .editor import render_editor_viewport
from .execution import _cursor_line_col
from .formatting import (
    _build_pytae_view_cli,
    _format_cell_display,
    _format_column_stats,
    _format_copied_cli_notice,
    _format_cwd_compact,
    _format_view_cli_notice,
    _selection_math_summary,
)
from .state import _ExploreState
from .themes import _OUTPUT_TAB, _build_banner_styles
from .ui import (
    _build_variables_header_ansi,
    _build_variables_pane_lines,
    _calc_variables_pane_width,
    _collect_variables_items,
    _compute_variables_col_widths,
    _format_variables_row_ansi,
    _format_help_ribbon,
    _format_tab_bar_ansi,
)


def _format_shell_prompt(max_w: int) -> str:
    """Build a dynamic shell-style prompt matching the outer terminal."""
    import getpass
    import os
    import socket
    import sys
    from pathlib import Path

    if max_w < 20:
        return " sh> "
    venv = os.environ.get("VIRTUAL_ENV") or os.environ.get("CONDA_DEFAULT_ENV") or ""
    venv_lbl = f"({Path(venv).name}) " if venv else ""
    cwd_p = Path.cwd()
    if sys.platform == "win32":
        full = f" {venv_lbl}{cwd_p}> "
        return full if len(full) <= max_w else f" {cwd_p.name or cwd_p}> "
    try:
        user = getpass.getuser()
    except Exception:
        user = os.environ.get("USER") or os.environ.get("USERNAME") or "user"
    try:
        host = socket.gethostname().split(".")[0]
    except Exception:
        host = "host"
    folder = "~" if cwd_p == Path.home() else (cwd_p.name or str(cwd_p))
    shell_env = os.environ.get("SHELL", "")
    sym = "%" if "zsh" in shell_env else "$"
    full = f" {venv_lbl}{user}@{host} {folder} {sym} "
    if len(full) <= max_w:
        return full
    short = f" {folder} {sym} "
    return short if len(short) <= max_w else " sh> "


def render_frame(
    st: _ExploreState,
    term_w: int,
    term_h: int,
) -> tuple[str, int, list[int], int, int]:
    """Render one full ANSI frame from *st*.

    Returns ``(frame_ansi, visible_data_rows, visible_cols, max_row_offset, max_notice_lines)``.
    """
    display_df = st.display_df
    total_rows, total_cols = display_df.shape
    cur_fmt = st.cur_fmt_state()
    fmt_comma_cols: set[str] = cur_fmt["comma"]
    fmt_rate_cols: dict[str, str] = cur_fmt["rate"]
    fmt_scale_cols: dict[str, str] = cur_fmt["scale"]
    fmt_dec_cols: dict[str, int] = cur_fmt["dec"]
    fmt_str_cols: dict[str, str] = cur_fmt["str"]
    cur_filters: dict[str, tuple[str, Any]] = st.cur_filters()
    cur_sorts: list[tuple[str, bool]] = st.cur_sorts()
    cur_zoom_col: str | None = st.tab_zoom.get(st.title)
    theme = st.theme

    col_names = display_df.columns
    if total_cols > 0:
        st.selected_col_idx = max(0, min(st.selected_col_idx, total_cols - 1))
        st.col_offset = max(0, min(st.col_offset, total_cols - 1))
        if st.selected_col_idx < st.col_offset:
            st.col_offset = st.selected_col_idx
    else:
        st.selected_col_idx = 0
        st.col_offset = 0

    stats_lines: list[str] = []
    if st.shell_overlay:
        stats_lines = st.shell_overlay
    elif st.show_stats and total_cols > 0:
        stats_lines = _format_column_stats(display_df, col_names[st.selected_col_idx])

    # Base chrome (8): Section Banner, Tab Row, Header, Dtype, Divider, Top Help Rule, Help Bar, Bottom Help Rule
    max_notice_lines = min(3, max(1, term_h - 9))
    prompt_extra = 0
    if st.find_mode or st.jump_mode or st.save_mode:
        prompt_extra = 1
    elif st.cmd_mode or st.cmd_pane_open:
        prompt_extra = max(4, min(int(term_h * 0.3), term_h - 11))
    elif st.notice_msg:
        prompt_extra = min(max_notice_lines, st.notice_msg.count("\n") + 1)
    elif cur_filters or cur_sorts:
        preview_notice = _format_view_cli_notice(
            cur_filters, cur_sorts, total_rows, term_w, max_lines=max_notice_lines
        )
        prompt_extra = min(max_notice_lines, preview_notice.count("\n") + 1)
    elif st.sel_anchor is not None:
        prompt_extra = 1
    extra_rows = (len(stats_lines) if stats_lines else 0) + prompt_extra
    visible_data_rows = max(2, term_h - 8 - extra_rows)

    # Bounds check cursor and viewport offsets
    st.selected_row_idx = max(0, min(st.selected_row_idx, max(0, total_rows - 1)))
    if st.selected_row_idx < st.row_offset:
        st.row_offset = st.selected_row_idx
    elif st.selected_row_idx >= st.row_offset + visible_data_rows:
        st.row_offset = st.selected_row_idx - visible_data_rows + 1
    max_row_offset = max(0, total_rows - visible_data_rows)
    st.row_offset = max(0, min(st.row_offset, max_row_offset))

    # Calculate visible column slice based on terminal width
    idx_w = len(f"{max(total_rows, 1):,}") + 2
    rem_w = term_w - idx_w - 1

    # Slice current visible viewport chunk first so column widths fit visible values
    chunk = display_df.slice(st.row_offset, visible_data_rows)
    st.chunk = chunk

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
        _full_single_out: bool = (st.title == _OUTPUT_TAB and total_cols == 1),
        _wide_out_cap: int | None = None,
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
        if _full_single_out or col_name == _zcol:
            cap_w = _rem_w
        elif _wide_out_cap is not None:
            cap_w = max(12, _wide_out_cap)
        else:
            cap_w = min(38, _rem_w)
        return min(max(len(col_name), max_val_len, 10) + 2, max(12, cap_w))

    _is_wide_out_table = st.title == _OUTPUT_TAB and total_cols in (2, 3)
    pin_col_raw = st.tab_pin_col.get(st.title)
    pin_col_end: int | None = (
        min(pin_col_raw, total_cols - 1) if (pin_col_raw is not None and total_cols > 0) else None
    )
    pin_row_raw = st.tab_pin_row.get(st.title)
    max_pin_rows = max(0, (visible_data_rows - 2) // 2)
    pin_row_count: int = (
        min(pin_row_raw + 1, total_rows, max_pin_rows)
        if (pin_row_raw is not None and pin_row_raw >= 0 and total_rows > 0 and max_pin_rows >= 1)
        else 0
    )

    def _layout_cols(start_offset: int) -> tuple[list[int], list[int], int]:
        v_cols: list[int] = []
        c_ws: list[int] = []
        used = 0
        pinned_shown = 0
        if pin_col_end is not None:
            for p_i in range(pin_col_end + 1):
                pw = _calc_col_width(col_names[p_i])
                sep_p = 1 if v_cols else 0
                if used + sep_p + pw > rem_w and v_cols:
                    break
                v_cols.append(p_i)
                c_ws.append(pw)
                used += sep_p + pw
                pinned_shown += 1
        scroll_start = max(start_offset, (pin_col_end + 1) if pin_col_end is not None else 0)
        for c_i in range(scroll_start, total_cols):
            c_nm = col_names[c_i]
            sep_w = 3 if (pinned_shown > 0 and len(v_cols) == pinned_shown) else (1 if v_cols else 0)
            wide_cap = (
                max(12, rem_w - used - sep_w)
                if (_is_wide_out_table and c_nm in ("file_path", "description"))
                else None
            )
            cw = _calc_col_width(c_nm, _wide_out_cap=wide_cap)
            if used + sep_w + cw > rem_w and v_cols:
                break
            v_cols.append(c_i)
            c_ws.append(cw)
            used += sep_w + cw
        return v_cols, c_ws, pinned_shown

    visible_cols, col_widths, pinned_col_count = _layout_cols(st.col_offset)
    if total_cols > 0 and st.selected_col_idx not in visible_cols:
        min_scroll = (pin_col_end + 1) if pin_col_end is not None else 0
        if st.selected_col_idx < st.col_offset:
            st.col_offset = max(min_scroll, st.selected_col_idx)
        elif st.selected_col_idx >= min_scroll:
            pin_reserve = (
                sum(col_widths[:pinned_col_count]) + max(0, pinned_col_count - 1) + 3
                if pinned_col_count > 0
                else 0
            )
            avail_scroll_w = max(12, rem_w - pin_reserve)
            new_offset = st.selected_col_idx
            used_w = _calc_col_width(col_names[st.selected_col_idx])
            for c_idx in range(st.selected_col_idx - 1, min_scroll - 1, -1):
                cw = _calc_col_width(col_names[c_idx])
                if used_w + cw + 1 > avail_scroll_w:
                    break
                used_w += cw + 1
                new_offset = c_idx
            st.col_offset = new_offset
        visible_cols, col_widths, pinned_col_count = _layout_cols(st.col_offset)

    # Compute active selection rectangle bounds if any
    sel_bounds: tuple[int, int, int, int] | None = None
    sel_label = ""
    if st.sel_anchor is not None and total_rows > 0 and total_cols > 0:
        a_r = max(0, min(st.sel_anchor[0], total_rows - 1))
        a_c = max(0, min(st.sel_anchor[1], total_cols - 1))
        if st.sel_kind == "row":
            sel_bounds = (min(a_r, st.selected_row_idx), max(a_r, st.selected_row_idx), 0, total_cols - 1)
        elif st.sel_kind == "col":
            sel_bounds = (0, total_rows - 1, min(a_c, st.selected_col_idx), max(a_c, st.selected_col_idx))
        else:
            sel_bounds = (
                min(a_r, st.selected_row_idx),
                max(a_r, st.selected_row_idx),
                min(a_c, st.selected_col_idx),
                max(a_c, st.selected_col_idx),
            )
        sel_math = _selection_math_summary(display_df, *sel_bounds)
        sel_label = f" · Selected: {sel_bounds[1] - sel_bounds[0] + 1:,}x{sel_bounds[3] - sel_bounds[2] + 1}"
        if not st.notice_msg and not st.cmd_mode and not st.find_mode and sel_math:
            st.notice_msg = f"Selected {sel_bounds[1] - sel_bounds[0] + 1:,}x{sel_bounds[3] - sel_bounds[2] + 1}{sel_math}"
    st.sel_bounds = sel_bounds

    if (
        not st.notice_msg
        and not st.cmd_mode
        and not st.find_mode
        and not st.jump_mode
        and not st.save_mode
        and (cur_filters or cur_sorts)
    ):
        st.notice_msg = _format_view_cli_notice(
            cur_filters, cur_sorts, total_rows, term_w, max_lines=max_notice_lines
        )

    out: list[str] = ["\x1b[?25l\x1b[H"]

    # 1. Section Banner (Tabs │ Output) — full surface highlights active context
    banner_styles = _build_banner_styles(
        st.banner_color,
        st.banner_text_color,
        st.active_color,
        st.active_tab_color,
        st.tab_banner_color,
    )
    table_pane_focused = (not st.cmd_mode) and (not st.vars_mode)
    tabs_zone_active = table_pane_focused and st.title != _OUTPUT_TAB
    out_zone_active = table_pane_focused and st.title == _OUTPUT_TAB
    out_sec_w = max(8, len(" Output "))
    tabs_sec_w = max(6, term_w - out_sec_w - 3)
    tabs_sec_lbl = " Tabs "[:tabs_sec_w]
    tabs_sec_l = max(0, (tabs_sec_w - len(tabs_sec_lbl)) // 2)
    tabs_sec_r = max(0, tabs_sec_w - len(tabs_sec_lbl) - tabs_sec_l)
    tabs_sec_style = banner_styles.banner_active if tabs_zone_active else banner_styles.base
    out_sec_lbl = " Output "[:out_sec_w]
    out_sec_l = max(0, (out_sec_w - len(out_sec_lbl)) // 2)
    out_sec_r = max(0, out_sec_w - len(out_sec_lbl) - out_sec_l)
    out_sec_style = banner_styles.banner_active if out_zone_active else banner_styles.base
    out.append(
        f"\x1b[2K{tabs_sec_style}{' ' * tabs_sec_l}{tabs_sec_lbl}{' ' * tabs_sec_r}\x1b[0m"
        f" {theme.rule}│\x1b[0m "
        f"{out_sec_style}{' ' * out_sec_l}{out_sec_lbl}{' ' * out_sec_r}\x1b[0m\n"
    )

    # 1b. Tab Pills Row (browse/ │ tables & editors │ >)
    table_focused = table_pane_focused and st.grid_cursor_visible
    brand = " "
    real_tabs = st.real_tabs
    out_pill_txt = f" {_OUTPUT_TAB} "
    out_pill_l = max(0, (out_sec_w - len(out_pill_txt)) // 2)
    out_pill_r = max(0, out_sec_w - len(out_pill_txt) - out_pill_l)
    out_row_style = banner_styles.banner_active if out_zone_active else banner_styles.base
    out_cell_ansi = f"{out_row_style}{' ' * out_pill_l}{out_pill_txt}{' ' * out_pill_r}\x1b[0m"
    top_sep_ansi = f" {theme.rule}│\x1b[0m "
    right_seg_ansi = f"{top_sep_ansi}{out_cell_ansi}"
    right_w = 3 + out_sec_w
    if not real_tabs and total_rows == 0 and total_cols == 0:
        left_txt = f"{brand}(no tables loaded)"
        pad_mid = " " * max(0, tabs_sec_w - len(left_txt))
        out.append(f"\x1b[2K{banner_styles.tab_base}{left_txt}{pad_mid}\x1b[0m{right_seg_ansi}\n")
    else:
        if total_cols > 0:
            stats_tail = f" (col {st.selected_col_idx + 1}/{total_cols}){sel_label}"
        elif sel_label:
            stats_tail = sel_label
        else:
            stats_tail = ""
        if real_tabs:
            browse_tabs = [t for t in real_tabs if t in st.tab_browsers]
            cycle_tabs = st.cycle_tabs
            browse_ansi = ""
            browse_w = 0
            if browse_tabs:
                b_ansi, b_w = _format_tab_bar_ansi(
                    browse_tabs,
                    0 if st.title in browse_tabs else -1,
                    theme,
                    pane_focused=table_pane_focused,
                    banner_styles=banner_styles,
                )
                browse_ansi = b_ansi
                browse_w = b_w
                if cycle_tabs:
                    browse_ansi += "|"
                    browse_w += 1
            if cycle_tabs:
                if st.title in cycle_tabs:
                    real_active_i = cycle_tabs.index(st.title)
                    real_pill_focused = table_pane_focused
                else:
                    real_active_i = -1
                    real_pill_focused = False
                tab_budget = max(12, term_w - len(brand) - browse_w - len(stats_tail) - right_w - 2)
                cycle_tab_labels = [f"{t}{st.tab_marker(t)}" for t in cycle_tabs]
                c_ansi, c_w = _format_tab_bar_ansi(
                    cycle_tab_labels,
                    real_active_i,
                    theme,
                    max_chars=tab_budget,
                    pane_focused=real_pill_focused,
                    banner_styles=banner_styles,
                )
                tabs_ansi = f"{browse_ansi}{c_ansi}"
                tabs_w = browse_w + c_w
            else:
                tabs_ansi = browse_ansi
                tabs_w = browse_w
        else:
            tabs_ansi, tabs_w = "", 0
        stats_right = f"| {stats_tail.strip()} " if stats_tail.strip() else ""
        used_w = len(brand) + tabs_w + len(stats_right)
        if used_w > tabs_sec_w:
            trim_allow = max(0, tabs_sec_w - len(brand) - tabs_w)
            stats_right = (stats_right[: trim_allow - 1] + "…") if trim_allow >= 2 else ""
            used_w = len(brand) + tabs_w + len(stats_right)
        pad_mid = " " * max(0, tabs_sec_w - used_w)
        out.append(
            f"\x1b[2K{banner_styles.tab_base}{brand}{tabs_ansi}{pad_mid}{stats_right}\x1b[0m{right_seg_ansi}\n"
        )

    # 2. Sticky Header Columns / Editor Tab Viewport
    editor_cursor_seq = ""
    if st.is_browser_tab(st.title):
        b_lines = render_browser_viewport(
            st.tab_browsers[st.title],
            term_w,
            visible_data_rows + 3,
            theme,
            focused=table_pane_focused,
        )
        for bl in b_lines:
            out.append(f"{bl}\n")
    elif st.is_editor_tab(st.title):
        ed_rows = visible_data_rows + 3
        ed_lines, editor_cursor_seq = render_editor_viewport(
            st.tab_editors[st.title],
            term_w,
            ed_rows,
            theme,
            base_row=3,
            focused=table_pane_focused,
            show_line_numbers=st.editor_line_numbers,
        )
        for el in ed_lines:
            out.append(f"{el}\n")
    else:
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
            is_selected = table_focused and c_idx == st.selected_col_idx
            sort_mark = ""
            if c_name in sort_rank:
                s_rank, s_desc = sort_rank[c_name]
                s_arrow = "▼" if s_desc else "▲"
                sort_mark = f"{s_arrow}{s_rank}" if len(cur_sorts) > 1 else s_arrow
            disp_name = (c_name + sort_mark).ljust(cw)[:cw]
            disp_dtype = f"({c_dtype})".ljust(cw)[:cw]
            if is_selected:
                header_parts.append(f"{theme.header}{disp_name}\x1b[0m")
                dtype_parts.append(f"{theme.dtype_sel}{disp_dtype}\x1b[0m")
            else:
                header_parts.append(f"{theme.header}{disp_name}\x1b[0m")
                dtype_parts.append(f"{theme.dtype}{disp_dtype}\x1b[0m")
        def _join_grid_parts(parts: list[str]) -> str:
            split_at = 1 + pinned_col_count
            if pinned_col_count > 0 and len(parts) > split_at:
                return f"{' '.join(parts[:split_at])} {theme.rule}│\x1b[0m {' '.join(parts[split_at:])}"
            return " ".join(parts)

        out.append(f"\x1b[2K{_join_grid_parts(header_parts)}\n")
        out.append(f"\x1b[2K{_join_grid_parts(dtype_parts)}\n")
        out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m\n")

        # 3. Data Rows
        def _render_data_row(row_src: pl.DataFrame, src_i: int, abs_row_zero: int) -> str:
            abs_row_idx = abs_row_zero + 1
            is_selected_row = table_focused and abs_row_zero == st.selected_row_idx
            if is_selected_row:
                idx_txt = str(abs_row_idx).rjust(idx_w)
                row_parts = [f"{theme.idx_sel}{idx_txt}\x1b[0m"]
            else:
                row_parts = [f"{theme.idx}{str(abs_row_idx).rjust(idx_w)}\x1b[0m"]
            for i, c_idx in enumerate(visible_cols):
                c_name = col_names[c_idx]
                cw = col_widths[i]
                val = row_src[c_name][src_i]
                val_str = _format_cell_display(
                    val,
                    fmt_commas=(c_name in fmt_comma_cols),
                    rate_mode=fmt_rate_cols.get(c_name),
                    scale_mode=fmt_scale_cols.get(c_name),
                    decimals=fmt_dec_cols.get(c_name),
                    str_mode=fmt_str_cols.get(c_name),
                    single_line=True,
                )
                if st.title == _OUTPUT_TAB and c_name == "file_path" and len(val_str) > cw and cw >= 4:
                    disp_val = "…" + val_str[-(cw - 1) :]
                else:
                    disp_val = val_str.ljust(cw)[:cw]
                in_sel = (
                    sel_bounds is not None
                    and sel_bounds[0] <= abs_row_zero <= sel_bounds[1]
                    and sel_bounds[2] <= c_idx <= sel_bounds[3]
                )
                if is_selected_row and c_idx == st.selected_col_idx:
                    row_parts.append(f"{theme.header_sel}\x1b[1m{disp_val}\x1b[0m")
                elif in_sel:
                    row_parts.append(f"{theme.block_sel}{disp_val}\x1b[0m")
                elif is_selected_row and sel_bounds is None:
                    row_parts.append(f"{theme.row_sel}\x1b[1m{disp_val}\x1b[0m")
                elif table_focused and c_idx == st.selected_col_idx and sel_bounds is None:
                    row_parts.append(f"{theme.dtype_sel}{disp_val}\x1b[0m")
                elif val is None:
                    row_parts.append(f"{theme.idx}{disp_val}\x1b[0m")
                else:
                    row_parts.append(disp_val)
            return f"\x1b[2K{_join_grid_parts(row_parts)}\n"

        empty_hints: list[str]
        if not real_tabs:
            empty_hints = [
                " No tables loaded yet. Press ':' (or type below) to load data:",
                "   p = sample:penguins",
                "   df = path/to/file.parquet",
                "   !ls",
            ]
        elif st.title == _OUTPUT_TAB and total_rows == 0 and total_cols == 0:
            empty_hints = [
                " > is empty — run a command in ':' or press 'i' twice for freq/hist.",
                " Press Ctrl+o (or Shift+Tab) to return to your table.",
            ]
        elif cur_filters and total_rows == 0:
            empty_hints = [
                " 0 rows match active filter(s).",
                " Press 'f' to undo on the filtered column, 'F' to clear all filters, or '0' to reset.",
            ]
        else:
            empty_hints = []
        scroll_data_rows = visible_data_rows
        if pin_row_count > 0:
            pin_slice = display_df.slice(0, pin_row_count)
            for p_r in range(pin_row_count):
                out.append(_render_data_row(pin_slice, p_r, p_r))
            out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m\n")
            scroll_data_rows = max(1, visible_data_rows - pin_row_count - 1)
        scroll_row_start = max(st.row_offset, pin_row_count)
        scroll_chunk = display_df.slice(scroll_row_start, scroll_data_rows) if total_rows > 0 else chunk
        scroll_chunk_rows = scroll_chunk.shape[0]
        for r_idx in range(scroll_data_rows):
            if r_idx < scroll_chunk_rows:
                out.append(_render_data_row(scroll_chunk, r_idx, scroll_row_start + r_idx))
            elif r_idx < len(empty_hints):
                out.append(f"\x1b[2K{theme.idx}{empty_hints[r_idx][:term_w]}\x1b[0m\n")
            else:
                out.append("\x1b[2K\n")

    # 4. Framed Key-Help Ribbon + Bottom Drawer / Terminal
    cur_col_name = col_names[st.selected_col_idx] if total_cols > 0 else ""
    ribbon_items: list[tuple[str, str]] = []
    if st.cmd_mode:
        if st.hist_search_mode:
            ribbon_items.extend([("Enter", "Select"), ("Ctrl+r/↑/↓", "Next Match")])
            ribbon_tail = [("Esc", "Cancel")]
        else:
            ribbon_items.extend([
                ("Enter", "Run") if st.shell_mode else ("2xEnter/Ctrl+d", "Run"),
                ("Tab", "Complete"),
                ("Ctrl+r", "History"),
                ("Ctrl+w", "Next Pane"),
                ("Ctrl+b", "Browse"),
                ("Ctrl+o", "Output"),
                ("Ctrl+l", "Session"),
            ])
            ribbon_tail = (
                [("Ctrl+p/n", "Scroll"), (":pytae", "Pytae"), ("Esc", "100% Top"), ("exit", "Exit sh")]
                if st.shell_mode
                else [(":sh", "Shell"), ("Esc", "100% Top")]
            )
    elif st.vars_mode:
        ribbon_items.extend([
            ("↑/↓", "Navigate"),
            ("Enter", "Open/Inspect"),
            ("Ctrl+x", "Close/Del"),
            ("Ctrl+w", "Next Pane"),
            ("Ctrl+b", "Browse"),
            ("Ctrl+o", "Output"),
            ("Ctrl+t", "Terminal"),
        ])
        ribbon_tail = [("Esc", "100% Top")]
    elif st.find_mode:
        ribbon_items.extend([("Enter", "Jump"), ("Tab", "Cycle Scope")])
        ribbon_tail = [("Esc", "Cancel")]
    elif st.jump_mode:
        ribbon_items.append(("Enter", "Jump (row, col)"))
        ribbon_tail = [("Esc", "Cancel")]
    elif st.save_mode:
        ribbon_items.append(("Enter", "Save View"))
        ribbon_tail = [("Esc", "Cancel")]
    elif st.is_browser_tab(st.title):
        ribbon_items.extend([
            ("↑/↓/j,k", "Move"),
            ("Enter/l", "Expand/Open"),
            ("←/h/Bksp", "Collapse"),
            ("0", "Collapse All"),
            (".", "Hidden"),
            ("Ctrl+x", "Close"),
            ("Ctrl+w", "Next Pane"),
            ("Ctrl+o", "Output"),
            ("Ctrl+l", "Session"),
        ])
        ribbon_tail = [("Ctrl+t", "Terminal")]
    elif st.is_editor_tab(st.title):
        ed_buf = st.tab_editors[st.title]
        ed_lang = getattr(ed_buf, "lang", "text")
        ed_editing = bool(getattr(ed_buf, "editing", False))
        if ed_editing:
            ribbon_items.extend([
                ("EDIT", ""),
                ("Esc", "View"),
                ("Arrows", "Move"),
                ("Tab", "Indent"),
                ("Ctrl+s", "Save"),
            ])
        else:
            ribbon_items.extend([
                ("VIEW", ""),
                ("i", "Edit"),
                ("↑/↓/j,k", "Move"),
                (":", "Terminal"),
            ])
        if ed_lang in ("py", "sql", "sh") or st.title.lower().endswith((".bat", ".cmd")):
            ribbon_items.append(("Ctrl+d", "Run"))
        ribbon_items.extend([
            ("Ctrl+a", "Copy All"),
            ("Ctrl+n", "Nums"),
            ("Ctrl+x", "Close"),
            ("Ctrl+w", "Next Pane"),
            ("Ctrl+o", "Output"),
            ("Ctrl+l", "Session"),
            ("Ctrl+t", "Terminal"),
        ])
        ribbon_tail = [("Shift+Tab", "Switch Tab")] if len(st.cycle_tabs) > 1 else [("Ctrl+b", "Browse")]
    elif st.title == _OUTPUT_TAB:
        if st.last_source_tab in st.tab_editors:
            ribbon_items.append(("Ctrl+d", "Editor"))
        if st.cycle_tabs:
            ribbon_items.append(("Shift+Tab", "Back"))
        ribbon_items.extend([
            ("Ctrl+b", "Browse"),
            ("Ctrl+w", "Next Pane"),
            ("Ctrl+l", "Session"),
            ("Ctrl+t", "Terminal"),
            ("c/a", "Copy"),
            ("/", "Find"),
            ("s/S", "Sort"),
            ("f/F", "Filter"),
        ])
        ribbon_tail = [("Ctrl+x", "Clear")]
    else:
        if len(st.cycle_tabs) > 1:
            ribbon_items.append(("Shift+Tab", "Switch"))
        ribbon_items.extend([
            ("Ctrl+b", "Browse"),
            ("Ctrl+o", "Output"),
            ("Ctrl+w", "Next Pane"),
            ("Ctrl+l", "Session"),
            ("Ctrl+t", "Terminal"),
            ("/", "Find"),
            ("v", "Sel"),
            ("s/S", "Sort"),
            ("f/F", "Filter"),
            ("i", "Stats"),
            ("c/a", "Copy"),
        ])
        has_resettable = bool(
            cur_filters
            or cur_sorts
            or cur_zoom_col
            or st.tab_pin_col.get(st.title) is not None
            or st.tab_pin_row.get(st.title) is not None
            or fmt_comma_cols
            or fmt_rate_cols
            or fmt_scale_cols
            or fmt_dec_cols
            or fmt_str_cols
        )
        if has_resettable:
            ribbon_items.append(("0", "Reset"))
        if st.title == _OUTPUT_TAB and total_rows > 0:
            ribbon_items.append(("X", "Clear"))
        ribbon_tail = [("?", "Help"), ("qq", "Exit")]
    help_rendered = _format_help_ribbon(ribbon_items, ribbon_tail, term_w, theme=theme)
    has_below = (
        bool(stats_lines)
        or st.cmd_mode
        or st.cmd_pane_open
        or st.find_mode
        or st.jump_mode
        or st.save_mode
        or bool(st.notice_msg)
    )
    out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m\n")
    out.append(f"\x1b[2K{help_rendered}\n")
    vars_file_linked = set(st.tab_sources)
    vars_modified = {t for t in real_tabs if st.is_view_modified(t)}
    vars_pane_w = _calc_variables_pane_width(
        st.tab_names,
        st.tab_frames,
        st.py_ns,
        term_w,
        file_linked=vars_file_linked,
        modified_tabs=vars_modified,
        editor_tabs=st.tab_editors,
        browser_tabs=st.tab_browsers,
        sort=st.vars_sort,
    )
    active_vars_table = st.title if st.title != _OUTPUT_TAB else st.cmd_target_tab
    vars_items_all = (
        _collect_variables_items(
            st.tab_names,
            st.tab_frames,
            st.py_ns,
            file_linked=vars_file_linked,
            modified_tabs=vars_modified,
            editor_tabs=st.tab_editors,
            browser_tabs=st.tab_browsers,
            sort=st.vars_sort,
        )
        if vars_pane_w > 0
        else []
    )
    var_rows_all: list[tuple[str, str]] = (
        _build_variables_pane_lines(
            st.tab_names,
            st.tab_frames,
            st.py_ns,
            vars_pane_w,
            file_linked=vars_file_linked,
            modified_tabs=vars_modified,
            editor_tabs=st.tab_editors,
            browser_tabs=st.tab_browsers,
            active_table=active_vars_table,
            sort=st.vars_sort,
        )
        if vars_pane_w > 0
        else []
    )
    vars_body_rows = max(1, prompt_extra - 1) if vars_pane_w > 0 else prompt_extra
    max_vars_scroll = max(0, len(var_rows_all) - vars_body_rows)
    if st.vars_mode and var_rows_all:
        st.vars_idx = max(0, min(st.vars_idx, len(var_rows_all) - 1))
        if st.vars_idx < st.vars_scroll:
            st.vars_scroll = st.vars_idx
        elif st.vars_idx >= st.vars_scroll + vars_body_rows:
            st.vars_scroll = st.vars_idx - vars_body_rows + 1
    st.vars_scroll = max(0, min(st.vars_scroll, max_vars_scroll))
    var_rows_vis = var_rows_all[st.vars_scroll : st.vars_scroll + vars_body_rows]
    if (st.cmd_mode or st.cmd_pane_open) and not (st.find_mode or st.jump_mode or st.save_mode):
        show_vars_hdr = vars_pane_w > 0
        vars_hdr_w = vars_pane_w
        term_hdr_w = (term_w - vars_hdr_w - 3) if show_vars_hdr else term_w
        help_hint = ":help "
        rem_for_cwd = max(8, term_hdr_w - len(help_hint) - 5)
        cwd_lbl = _format_cwd_compact(min(56, rem_for_cwd)) or "~"
        term_pill_txt = f" {cwd_lbl} "
        term_sec_style = banner_styles.banner_active if st.cmd_mode else banner_styles.base
        left_used = len(term_pill_txt)
        if term_hdr_w - left_used >= len(help_hint) + 1:
            left_pad = " " * (term_hdr_w - left_used - len(help_hint))
            left_hdr_txt = f"{term_pill_txt}{left_pad}{help_hint}"
        else:
            left_pad = " " * max(1, term_hdr_w - left_used)
            left_hdr_txt = f"{term_pill_txt}{left_pad}"
        left_hdr_txt = left_hdr_txt[:term_hdr_w].ljust(term_hdr_w)
        left_hdr_ansi = f"{term_sec_style}{left_hdr_txt}\x1b[0m"
        if show_vars_hdr:
            if len(var_rows_all) > vars_body_rows:
                v_start = st.vars_scroll + 1
                v_end = min(len(var_rows_all), st.vars_scroll + vars_body_rows)
                v_title = f" Session ({v_start}-{v_end}/{len(var_rows_all)}) "
            else:
                v_title = " Session "
            v_lbl = v_title[:vars_hdr_w]
            v_left = max(0, (vars_hdr_w - len(v_lbl)) // 2)
            v_right = max(0, vars_hdr_w - len(v_lbl) - v_left)
            vars_sec_style = banner_styles.banner_active if st.vars_mode else banner_styles.base
            out.append(
                f"\x1b[2K{left_hdr_ansi} {theme.rule}│\x1b[0m {vars_sec_style}{' ' * v_left}{v_lbl}{' ' * v_right}\x1b[0m"
                + ("\n" if has_below else "")
            )
        else:
            out.append(f"\x1b[2K{left_hdr_ansi}" + ("\n" if has_below else ""))
    else:
        out.append(f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m" + ("\n" if has_below else ""))

    if stats_lines:
        has_after_stats = (
            st.cmd_mode
            or st.cmd_pane_open
            or st.find_mode
            or st.jump_mode
            or st.save_mode
            or bool(st.notice_msg)
        )
        drawer_style = theme.drawer_text if st.shell_overlay else theme.drawer_stats
        for idx_s, s_line in enumerate(stats_lines):
            is_last_s = idx_s == len(stats_lines) - 1
            end_nl = "\n" if (not is_last_s or has_after_stats) else ""
            out.append(f"\x1b[2K{drawer_style}{s_line.ljust(term_w)[:term_w]}\x1b[0m{end_nl}")

    cursor_seq = ""
    if st.cmd_mode and st.hist_search_mode:
        h_prefix = " History search> "
        h_avail = max(8, term_w - len(h_prefix) - 1)
        h_vis = st.hist_search_buf[-h_avail:] if len(st.hist_search_buf) > h_avail else st.hist_search_buf
        out.append("\x1b[2K\n")
        h_row = 1 + sum(seg.count("\n") for seg in out)
        h_col = 1 + len(h_prefix) + len(h_vis)
        out.append(f"\x1b[2K{theme.prompt}{h_prefix}{h_vis}\x1b[0m\n")
        out.append("\x1b[2K\n")
        rem_rows = max(1, prompt_extra - 3)
        if st.hist_search_matches:
            cur_match = st.hist_search_matches[st.hist_search_pos]
            m_lines = cur_match.splitlines() or [cur_match]
            header_m = f" [{st.hist_search_pos + 1}/{len(st.hist_search_matches)}] {m_lines[0]}"
            preview_lines = [header_m, *(f"   {ln}" for ln in m_lines[1:])]
        else:
            preview_lines = [" (no matching command in history)"]
        for idx_p in range(rem_rows):
            is_last_p = idx_p == rem_rows - 1
            if idx_p < len(preview_lines):
                p_style = theme.notice if st.hist_search_matches else theme.idx
                rendered = f"\x1b[2K{p_style}{preview_lines[idx_p][: term_w - 1]}\x1b[0m"
            else:
                rendered = "\x1b[2K"
            out.append(rendered + ("" if is_last_p else "\n"))
        cursor_seq = f"\x1b[{h_row};{h_col}H\x1b[?25h"
    elif (st.cmd_mode or st.cmd_pane_open) and not (st.find_mode or st.jump_mode or st.save_mode):
        st.cmd_cursor = max(0, min(st.cmd_cursor, len(st.cmd_buf)))
        c_lines, cur_li, cur_ci = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        show_vars_pane = vars_pane_w > 0
        right_w = vars_pane_w
        left_w = (term_w - right_w - 3) if show_vars_pane else term_w
        first_prefix = _format_shell_prompt(left_w // 2) if st.shell_mode else " pytae> "
        cont_prefix = " " * len(first_prefix)
        avail_line_w = max(10, left_w - len(first_prefix) - 1)
        var_rows = var_rows_vis

        left_rendered: list[tuple[str, int]] = []
        cur_term_row: int | None = None
        cur_term_col: int | None = None
        base_out_row = 1 + sum(seg.count("\n") for seg in out)

        notice_rows = 0
        show_notice_below = st.cmd_mode and bool(st.notice_msg) and prompt_extra >= 3
        if (not st.cmd_mode) and st.notice_msg and prompt_extra >= 2:
            n_style = (
                theme.error
                if st.notice_msg.startswith(("Command error:", "Save error:", "Reload error:", "Invalid regex:"))
                else theme.notice
            )
            max_split_n = min(3, max(1, prompt_extra - 1))
            if (cur_filters or cur_sorts) and st.notice_msg.startswith(("-filter", "-arrange")):
                split_notice = _format_view_cli_notice(
                    cur_filters, cur_sorts, total_rows, left_w, max_lines=max_split_n
                )
            elif st.notice_msg.startswith("Copied CLI: ") and (cur_filters or cur_sorts):
                split_notice = _format_copied_cli_notice(
                    _build_pytae_view_cli(cur_filters, cur_sorts), left_w
                )
            else:
                split_notice = st.notice_msg
            split_n_lines = split_notice.splitlines()[:max_split_n]
            for sn_ln in split_n_lines:
                n_txt = f" {sn_ln}"[:left_w]
                left_rendered.append((f"{n_style}{n_txt.ljust(left_w)}\x1b[0m", left_w))
            notice_rows = len(split_n_lines)
        elif st.shell_mode and st.sh_log and prompt_extra >= 2:
            reserve_for_prompt = max(1, min(len(c_lines), 2))
            reserve_for_notice = 2 if show_notice_below else 0
            avail_log_rows = max(0, prompt_extra - reserve_for_prompt - reserve_for_notice)
            if avail_log_rows > 0:
                log_total = len(st.sh_log)
                max_sh_scroll = max(0, log_total - avail_log_rows)
                st.sh_scroll = max(0, min(st.sh_scroll, max_sh_scroll))
                log_end = log_total - st.sh_scroll
                log_start = max(0, log_end - avail_log_rows)
                sh_show_sb = log_total > avail_log_rows and left_w > 6
                sh_content_w = (left_w - 1) if sh_show_sb else left_w
                if sh_show_sb:
                    sh_sb_h = max(1, round(avail_log_rows * avail_log_rows / log_total))
                    sh_sb_top = round(
                        (max_sh_scroll - st.sh_scroll)
                        * (avail_log_rows - sh_sb_h)
                        / max(1, max_sh_scroll)
                    )
                else:
                    sh_sb_h = 0
                    sh_sb_top = 0
                for idx_l, l_ln in enumerate(st.sh_log[log_start:log_end]):
                    clean_ln = "".join(ch for ch in l_ln.replace("\r", "").expandtabs(4) if ch.isprintable())
                    l_txt = f" {clean_ln}"[:sh_content_w].ljust(sh_content_w)
                    l_style = "\x1b[1m" if l_ln.startswith("$ ") else "\x1b[0m"
                    if sh_show_sb:
                        sb_ch = (
                            f"{theme.header}┃\x1b[0m"
                            if sh_sb_top <= idx_l < sh_sb_top + sh_sb_h
                            else f"{theme.rule}│\x1b[0m"
                        )
                        left_rendered.append((f"{l_style}{l_txt}\x1b[0m{sb_ch}", left_w))
                    else:
                        left_rendered.append((f"{l_style}{l_txt}\x1b[0m", left_w))
                notice_rows = len(left_rendered)
        elif prompt_extra >= 2:
            left_rendered.append(("", 0))
            notice_rows = 1

        reserve_below = 2 if show_notice_below else 0
        max_vis_lines = max(1, prompt_extra - notice_rows - reserve_below)
        live_win_start = 0
        if cur_li >= max_vis_lines:
            live_win_start = cur_li - max_vis_lines + 1
        vis_live = c_lines[live_win_start : live_win_start + max_vis_lines]
        prompt_prefix_style = "\x1b[1m" if st.cmd_mode else "\x1b[90m"
        prompt_text_style = "\x1b[0m" if st.cmd_mode else "\x1b[90m"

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

        running_cur_row: int | None = None
        running_cur_col: int | None = None
        if show_notice_below:
            n_style = (
                theme.error
                if st.notice_msg.startswith(("Command error:", "Save error:", "Reload error:", "Invalid regex:"))
                else theme.notice
            )
            left_rendered.append(("", 0))
            n_txt = f" {st.notice_msg}"[:left_w]
            if st.cmd_running and st.notice_msg.startswith("Running..."):
                running_cur_row = base_out_row + len(left_rendered)
                running_cur_col = 1 + min(len(n_txt), max(1, left_w - 1))
            left_rendered.append((f"{n_style}{n_txt.ljust(left_w)}\x1b[0m", left_w))

        while len(left_rendered) < prompt_extra:
            left_rendered.append(("", 0))

        vars_total = len(var_rows_all)
        vars_show_sb = show_vars_pane and vars_total > vars_body_rows and right_w > 4
        vars_content_w = (right_w - 1) if vars_show_sb else right_w
        if vars_show_sb:
            sb_thumb_h = max(1, round(vars_body_rows * vars_body_rows / vars_total))
            sb_thumb_top = round(
                st.vars_scroll * (vars_body_rows - sb_thumb_h) / max(1, vars_total - vars_body_rows)
            )
        else:
            sb_thumb_h = 0
            sb_thumb_top = 0
        vars_hdr_ansi = (
            _build_variables_header_ansi(
                vars_items_all,
                vars_content_w,
                theme,
                active_table=active_vars_table,
                sort=st.vars_sort,
            )
            if show_vars_pane
            else ""
        )
        vars_col_widths = (
            _compute_variables_col_widths(
                vars_items_all,
                vars_content_w,
                active_table=active_vars_table,
                sort=st.vars_sort,
            )
            if show_vars_pane
            else (0, 0, 0, 0)
        )

        for idx_r in range(prompt_extra):
            is_last_pane_row = idx_r == prompt_extra - 1
            l_ansi, l_len = left_rendered[idx_r]
            if show_vars_pane:
                l_pad = " " * max(0, left_w - l_len)
                if idx_r == 0 and prompt_extra > 1:
                    r_seg = f"{vars_hdr_ansi}{' ' if vars_show_sb else ''}"
                else:
                    data_r = idx_r - (1 if prompt_extra > 1 else 0)
                    if data_r < len(var_rows):
                        v_txt, v_kind = var_rows[data_r]
                        abs_v_idx = st.vars_scroll + data_r
                        sel_c = st.vars_col_idx if (st.vars_mode and abs_v_idx == st.vars_idx) else None
                        r_seg = _format_variables_row_ansi(
                            v_txt,
                            v_kind,
                            vars_content_w,
                            vars_col_widths,
                            sel_col=sel_c,
                        )
                    else:
                        r_seg = " " * vars_content_w
                    if vars_show_sb:
                        sb_ch = (
                            f"{theme.header}┃\x1b[0m"
                            if sb_thumb_top <= data_r < sb_thumb_top + sb_thumb_h
                            else f"{theme.rule}│\x1b[0m"
                        )
                        r_seg += sb_ch
                row_line = f"\x1b[2K{l_ansi}{l_pad}{theme.rule} │ \x1b[0m{r_seg}"
            else:
                row_line = f"\x1b[2K{l_ansi}"
            out.append(row_line + ("" if is_last_pane_row else "\n"))
        if running_cur_row is not None and running_cur_col is not None:
            cursor_seq = f"\x1b[{running_cur_row};{running_cur_col}H\x1b[?25h"
        elif st.cmd_mode and cur_term_row is not None and cur_term_col is not None:
            if st.cmd_running:
                next_r = min(base_out_row + prompt_extra - 1, cur_term_row + 1)
                cursor_seq = f"\x1b[{next_r};1H\x1b[?25h"
            else:
                cursor_seq = f"\x1b[{cur_term_row};{cur_term_col}H\x1b[?25h"
        else:
            cursor_seq = ""
    elif st.find_mode:
        if st.find_scope == "col":
            f_prefix = f" Find in '{cur_col_name}' [/ or Tab: scope]> "
        elif st.find_scope == "all":
            f_prefix = " Find anywhere [/ or Tab: scope]> "
        elif st.find_scope == "table":
            f_prefix = " Jump to table> "
        else:
            f_prefix = " Jump to column [/ or Tab: scope]> "
        f_suffix = '  ("exact" | ~regex | Esc: cancel)'
        f_avail = max(8, term_w - len(f_prefix) - len(f_suffix) - 1)
        f_vis = st.find_buf[-f_avail:] if len(st.find_buf) > f_avail else st.find_buf
        f_pad = max(0, term_w - len(f_prefix) - len(f_vis) - 1 - len(f_suffix))
        out.append(
            f"\x1b[2K{theme.prompt}{f_prefix}{f_vis}\x1b[7m \x1b[27m"
            f"{theme.ribbon_lbl}{' ' * f_pad}{f_suffix}\x1b[0m"
        )
    elif st.jump_mode:
        j_prefix = " Jump (row, col)> "
        j_suffix = "  (e.g. 500 | ,12 | 500,revenue)"
        j_avail = max(8, term_w - len(j_prefix) - len(j_suffix) - 1)
        j_vis = st.jump_buf[-j_avail:] if len(st.jump_buf) > j_avail else st.jump_buf
        j_pad = max(0, term_w - len(j_prefix) - len(j_vis) - 1 - len(j_suffix))
        out.append(
            f"\x1b[2K{theme.prompt}{j_prefix}{j_vis}\x1b[7m \x1b[27m"
            f"{theme.ribbon_lbl}{' ' * j_pad}{j_suffix}\x1b[0m"
        )
    elif st.save_mode:
        w_prefix = " Save view> "
        w_suffix = "  (e.g. out.parquet | path/to/out.csv)"
        w_avail = max(8, term_w - len(w_prefix) - len(w_suffix) - 1)
        w_vis = st.save_buf[-w_avail:] if len(st.save_buf) > w_avail else st.save_buf
        w_pad = max(0, term_w - len(w_prefix) - len(w_vis) - 1 - len(w_suffix))
        out.append(
            f"\x1b[2K{theme.prompt}{w_prefix}{w_vis}\x1b[7m \x1b[27m"
            f"{theme.ribbon_lbl}{' ' * w_pad}{w_suffix}\x1b[0m"
        )
    elif st.notice_msg:
        n_style = (
            theme.error
            if st.notice_msg.startswith(("Command error:", "Save error:", "Reload error:", "Invalid regex:"))
            else theme.notice
        )
        n_lines = st.notice_msg.splitlines()[:max_notice_lines]
        out.append(
            "\n".join(
                f"\x1b[2K{n_style} {ln.ljust(term_w - 1)[:term_w - 1]}\x1b[0m"
                for ln in n_lines
            )
        )

    out.append("\x1b[J")
    final_cursor = cursor_seq or editor_cursor_seq
    if final_cursor:
        out.append(final_cursor)
    return "".join(out), visible_data_rows, visible_cols, max_row_offset, max_notice_lines
