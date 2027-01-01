"""Table-mode keyboard action handlers for `pytae -i`."""

from __future__ import annotations

from collections.abc import Callable

import polars as pl

from .formatting import (
    _apply_display_format_for_copy,
    _apply_quick_filters_and_sort,
    _build_column_breakdown,
    _build_pytae_view_cli,
    _df_to_tsv,
    _format_cell_display,
    _format_copied_cli_notice,
    _format_view_cli_notice,
)
from .state import _ExploreState
from .terminal import _err_line, _release_os_memory
from .themes import _OUTPUT_TAB
from .ui import _build_help_df


def handle_table_key(
    st: _ExploreState,
    key: str,
    *,
    visible_data_rows: int,
    visible_cols: list[int],
    max_row_offset: int,
    max_notice_lines: int,
    term_w: int,
    term_h: int,
    copy_fn: Callable[[str], bool],
    max_copy_rows: int,
) -> bool:
    """Handle one keypress in Table mode. Returns ``True`` when the user confirms exit (`qq`)."""
    display_df = st.display_df
    total_rows, total_cols = display_df.shape
    col_names = display_df.columns
    cur_col_name = col_names[st.selected_col_idx] if total_cols > 0 else ""
    cur_fmt = st.cur_fmt_state()
    fmt_comma_cols: set[str] = cur_fmt["comma"]
    fmt_rate_cols: dict[str, str] = cur_fmt["rate"]
    fmt_scale_cols: dict[str, str] = cur_fmt["scale"]
    fmt_dec_cols: dict[str, int] = cur_fmt["dec"]
    fmt_str_cols: dict[str, str] = cur_fmt["str"]
    cur_filters = st.cur_filters()
    cur_sorts = st.cur_sorts()
    real_tabs = st.real_tabs

    # Clear transient notice on next navigation/action key
    st.notice_msg = ""

    _undo_keys = ("P", "s", "S", "f", "F", "z", "H", ",", "p", "m", "t", "0", ".")
    _undo_before = st.snapshot_view_state(st.title) if key in _undo_keys else None

    def _apply_hidden(df: pl.DataFrame) -> pl.DataFrame:
        hidden = st.tab_hidden_cols.get(st.title)
        if not hidden:
            return df
        keep = [c for c in df.columns if c not in hidden]
        return df.select(keep) if keep else df

    if st.quit_confirm:
        st.quit_confirm = False
        if key in ("q", "Q"):
            return True
        return False

    if st.shell_overlay and key in ("esc", "enter", "?", "ctrl_c"):
        st.shell_overlay = []
        return False

    if key == "?":
        st.show_stats = False
        st.shell_overlay = []
        if st.title == _OUTPUT_TAB and st.tab_cmds.get(_OUTPUT_TAB) == "?" and real_tabs:
            target_real = st.last_source_tab if st.last_source_tab in real_tabs else real_tabs[0]
            st.activate_tab(target_real, restore_view=True, update_target=False, clear_selection=True)
        else:
            st.set_tab_df(_OUTPUT_TAB, _build_help_df(scope="table"), cmd_label="?", clear_selection=True)
        return False

    if st.show_stats and key in ("esc", "enter", "ctrl_c"):
        st.show_stats = False
        return False

    if st.sel_anchor is not None and key in ("esc", "ctrl_c"):
        st.selected_row_idx = max(0, min(st.sel_anchor[0], max(0, total_rows - 1)))
        st.selected_col_idx = max(0, min(st.sel_anchor[1], max(0, total_cols - 1)))
        st.sel_anchor = None
        st.sel_kind = "block"
        return False

    if key not in ("shift_tab", "\x0f", "\x02", "", "esc", "q", "Q", "ctrl_c", ":", "\x17", "\x0c", "?"):
        st.grid_cursor_visible = True

    if key in ("q", "Q"):
        st.quit_confirm = True
        st.notice_msg = "Press q again to exit (any other key to cancel)"
        return False
    if key == "ctrl_c":
        st.notice_msg = "Press q twice to exit"
        return False
    if key == "esc" and st.cmd_pane_open:
        draft_clean = st.cmd_buf.strip()
        if draft_clean and (not st.cmd_history or st.cmd_history[-1] != draft_clean):
            st.cmd_history.append(draft_clean)
        st.cmd_pane_open = False
        st.cmd_buf = ""
        st.cmd_cursor = 0
        st.cmd_hist_idx = None
        return False
    if key in ("", "esc"):
        return False

    if key == "v":
        if st.sel_anchor is None:
            st.sel_anchor = (st.selected_row_idx, st.selected_col_idx)
            st.sel_kind = "block"
        elif st.sel_kind == "block":
            st.sel_kind = "row"
        elif st.sel_kind == "row":
            st.sel_kind = "col"
        else:
            st.selected_row_idx = max(0, min(st.sel_anchor[0], max(0, total_rows - 1)))
            st.selected_col_idx = max(0, min(st.sel_anchor[1], max(0, total_cols - 1)))
            st.sel_anchor = None
            st.sel_kind = "block"
    elif key in ("down", "j"):
        if total_rows > 0:
            st.selected_row_idx = min(total_rows - 1, st.selected_row_idx + 1)
    elif key in ("up", "k"):
        st.selected_row_idx = max(0, st.selected_row_idx - 1)
    elif key in ("page_down", "D"):
        if total_rows > 0:
            st.selected_row_idx = min(total_rows - 1, st.selected_row_idx + visible_data_rows)
    elif key in ("page_up", "U"):
        st.selected_row_idx = max(0, st.selected_row_idx - visible_data_rows)
    elif key == "u":
        undo_stack = st.tab_undo.get(st.title)
        if not undo_stack:
            st.notice_msg = "Nothing to undo"
        else:
            prev_snap = undo_stack.pop()
            st.restore_view_state(prev_snap, st.title)
            restored_filters = st.tab_filters.get(st.title, {})
            restored_sorts = st.tab_sorts.get(st.title, [])
            st.display_df = _apply_hidden(
                _apply_quick_filters_and_sort(st.raw_df, restored_filters, restored_sorts)
                if (restored_filters or restored_sorts)
                else st.raw_df
            )
            max_r = max(0, st.display_df.shape[0] - 1)
            max_c = max(0, st.display_df.shape[1] - 1)
            st.selected_row_idx = min(st.selected_row_idx, max_r)
            st.row_offset = min(st.row_offset, max_r)
            st.selected_col_idx = min(st.selected_col_idx, max_c)
            st.col_offset = min(st.col_offset, max_c)
            st.sel_anchor = None
            st.find_matches = []
            st.find_match_pos = 0
            st.notice_msg = "Undone"
    elif key == "home":
        st.selected_row_idx = 0
        st.row_offset = 0
    elif key == "g":
        if total_rows > 0 and total_cols > 0:
            last_r = total_rows - 1
            last_c = total_cols - 1
            corners = list(dict.fromkeys([(0, 0), (0, last_c), (last_r, last_c), (last_r, 0)]))
            cur_rc = (st.selected_row_idx, st.selected_col_idx)
            if cur_rc in corners:
                next_r, next_c = corners[(corners.index(cur_rc) + 1) % len(corners)]
            else:
                next_r, next_c = 0, 0
            st.selected_row_idx, st.selected_col_idx = next_r, next_c
            st.row_offset = 0 if next_r == 0 else max(0, total_rows - visible_data_rows)
            if next_c == 0:
                st.col_offset = 0
    elif key == "end":
        st.selected_row_idx = max(0, total_rows - 1)
        st.row_offset = max_row_offset
    elif key in ("right", "l"):
        if st.selected_col_idx < total_cols - 1:
            st.selected_col_idx += 1
    elif key in ("left", "h"):
        if st.selected_col_idx > 0:
            st.selected_col_idx -= 1
    elif key == "]":
        if total_cols > 0:
            st.selected_col_idx = min(total_cols - 1, st.selected_col_idx + max(1, len(visible_cols)))
    elif key == "[":
        if total_cols > 0:
            st.selected_col_idx = max(0, st.selected_col_idx - max(1, len(visible_cols)))
    elif key == "\x04" and st.title == _OUTPUT_TAB and st.last_source_tab in st.tab_editors:
        st.save_current_view()
        st.activate_tab(
            st.last_source_tab,
            restore_view=True,
            update_target=False,
            clear_selection=True,
        )
    elif key == "\x0f":  # Ctrl-O: switch to `>` output tab (kept for direct unit tests)
        if st.title == _OUTPUT_TAB:
            if real_tabs:
                st.save_current_view()
                target_real = st.last_source_tab if st.last_source_tab in real_tabs else real_tabs[0]
                st.activate_tab(
                    target_real,
                    restore_view=True,
                    update_target=False,
                    hide_cursor=True,
                    clear_selection=True,
                )
        else:
            st.save_current_view()
            st.last_source_tab = st.title
            st.activate_tab(
                _OUTPUT_TAB,
                restore_view=True,
                update_target=False,
                hide_cursor=True,
                clear_selection=True,
            )
    elif key == "P":
        if total_rows > 0 and total_cols > 0:
            cur_pin_c = st.tab_pin_col.get(st.title)
            cur_pin_r = st.tab_pin_row.get(st.title)
            if cur_pin_c is None and cur_pin_r is None:
                st.tab_pin_col[st.title] = st.selected_col_idx
                st.notice_msg = f"Pinned cols 1..{st.selected_col_idx + 1} ('{cur_col_name}') (P: rows | both | off)"
            elif cur_pin_c is not None and cur_pin_r is None:
                st.tab_pin_col.pop(st.title, None)
                st.tab_pin_row[st.title] = st.selected_row_idx
                st.notice_msg = f"Pinned rows 1..{st.selected_row_idx + 1:,} (P: both | off)"
            elif cur_pin_c is None and cur_pin_r is not None:
                st.tab_pin_col[st.title] = st.selected_col_idx
                st.notice_msg = (
                    f"Pinned cols 1..{st.selected_col_idx + 1} ('{cur_col_name}') + "
                    f"rows 1..{cur_pin_r + 1:,} (P: off)"
                )
            else:
                st.tab_pin_col.pop(st.title, None)
                st.tab_pin_row.pop(st.title, None)
                st.notice_msg = "Unpinned columns & rows"
    elif key == "s":
        if total_cols > 0:
            st.sel_anchor = None
            st.tab_pin_row.pop(st.title, None)
            target_col = col_names[st.selected_col_idx]
            existing_i = next((i for i, (c, _) in enumerate(cur_sorts) if c == target_col), None)
            if existing_i is None:
                cur_sorts.append((target_col, False))
            elif not cur_sorts[existing_i][1]:
                cur_sorts[existing_i] = (target_col, True)
            else:
                cur_sorts.pop(existing_i)
            st.display_df = _apply_hidden(_apply_quick_filters_and_sort(st.raw_df, cur_filters, cur_sorts))
            st.selected_row_idx = 0
            st.row_offset = 0
            st.find_matches = []
            st.find_match_pos = 0
            st.notice_msg = _format_view_cli_notice(
                cur_filters, cur_sorts, st.display_df.shape[0], term_w, cleared_kind="sort", max_lines=max_notice_lines
            )
    elif key == "S":
        if cur_sorts:
            cur_sorts.clear()
            st.tab_pin_row.pop(st.title, None)
            st.display_df = _apply_hidden(_apply_quick_filters_and_sort(st.raw_df, cur_filters, cur_sorts))
            st.sel_anchor = None
            st.selected_row_idx = 0
            st.row_offset = 0
            st.find_matches = []
            st.find_match_pos = 0
            st.notice_msg = _format_view_cli_notice(
                cur_filters, cur_sorts, st.display_df.shape[0], term_w, cleared_kind="sort", max_lines=max_notice_lines
            )
        else:
            st.notice_msg = "No active sorts"
    elif key == "f":
        if total_cols > 0:
            target_c = col_names[st.selected_col_idx]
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
                st.notice_msg = "No rows to filter on (press F to clear active filters)"
            else:
                cell_val = display_df[target_c][st.selected_row_idx]
                cur_filters[target_c] = ("==", cell_val)
                changed = True
            if changed:
                try:
                    st.tab_pin_row.pop(st.title, None)
                    st.display_df = _apply_hidden(_apply_quick_filters_and_sort(st.raw_df, cur_filters, cur_sorts))
                    st.sel_anchor = None
                    st.selected_row_idx = 0
                    st.row_offset = 0
                    st.find_matches = []
                    st.find_match_pos = 0
                    st.notice_msg = _format_view_cli_notice(
                        cur_filters, cur_sorts, st.display_df.shape[0], term_w, cleared_kind="filter", max_lines=max_notice_lines
                    )
                except Exception as exc:
                    if prev_entry is None:
                        cur_filters.pop(target_c, None)
                    else:
                        cur_filters[target_c] = prev_entry
                    st.notice_msg = f"Cannot filter '{target_c}': {_err_line(exc)}"
    elif key == "F":
        if cur_filters:
            cur_filters.clear()
            st.display_df = _apply_hidden(_apply_quick_filters_and_sort(st.raw_df, cur_filters, cur_sorts))
            st.sel_anchor = None
            st.selected_row_idx = 0
            st.row_offset = 0
            st.find_matches = []
            st.find_match_pos = 0
            st.notice_msg = _format_view_cli_notice(
                cur_filters, cur_sorts, st.display_df.shape[0], term_w, cleared_kind="filter", max_lines=max_notice_lines
            )
        else:
            st.notice_msg = "No active quick filters"
    elif key == "\x19":
        cli_snippet = _build_pytae_view_cli(cur_filters, cur_sorts)
        if not cli_snippet:
            st.notice_msg = "No active filters or sorts to copy"
        elif copy_fn(cli_snippet):
            st.notice_msg = _format_copied_cli_notice(cli_snippet, term_w)
        else:
            st.notice_msg = "Clipboard unavailable"
    elif key == "enter":
        if total_rows > 0 and total_cols > 0:
            val = display_df[cur_col_name][st.selected_row_idx]
            val_str = "null" if val is None else str(val)
            wrap_w = max(20, term_w - 2)
            wrapped: list[str] = [f" Cell '{cur_col_name}'[{st.selected_row_idx + 1}]:"]
            for raw_ln in val_str.splitlines() or [""]:
                for pos in range(0, max(1, len(raw_ln)), wrap_w):
                    wrapped.append(f" {raw_ln[pos : pos + wrap_w]}")
            max_drawer = max(6, term_h - 10)
            if len(wrapped) > max_drawer:
                wrapped = wrapped[:max_drawer] + [f" ... ({len(wrapped) - max_drawer} more lines)"]
            wrapped.append(" [Press Esc / Enter to close]")
            st.shell_overlay = wrapped
            st.show_stats = False
    elif key == "\x0c":  # Ctrl-L: open split (if closed) & focus Variables pane
        st.show_stats = False
        st.shell_overlay = []
        st.cmd_pane_open = True
        st.cmd_mode = False
        st.vars_mode = True
        st.grid_cursor_visible = False
    elif key == "T":
        if real_tabs:
            st.show_stats = False
            st.shell_overlay = []
            st.find_mode = True
            st.find_scope = "table"
            st.find_buf = ""
    elif key == "/":
        st.sel_anchor = None
        st.show_stats = False
        st.shell_overlay = []
        st.find_mode = True
        st.find_scope = "col"
        st.find_buf = ""
    elif key in ("n", "N") and st.find_matches:
        step = 1 if key == "n" else -1
        st.find_match_pos = (st.find_match_pos + step) % len(st.find_matches)
        m_row, m_col = st.find_matches[st.find_match_pos]
        st.selected_col_idx = m_col
        hit_col = col_names[st.selected_col_idx] if st.selected_col_idx < len(col_names) else ""
        if m_row >= 0:
            st.selected_row_idx = m_row
            st.notice_msg = f"Match {st.find_match_pos + 1}/{len(st.find_matches)} at '{hit_col}'[{st.selected_row_idx + 1}]"
        else:
            st.notice_msg = f"Column {st.find_match_pos + 1}/{len(st.find_matches)}: '{hit_col}'"
    elif key == ":":
        st.sel_anchor = None
        st.show_stats = False
        st.shell_overlay = []
        st.cmd_mode = True
        if not st.cmd_pane_open:
            st.cmd_pane_open = True
            st.cmd_target_tab = (st.last_source_tab if st.title == _OUTPUT_TAB else st.title) if real_tabs else ""
            st.cmd_buf = ""
            st.cmd_cursor = 0
            st.cmd_hist_idx = None
            st.cmd_draft = ""
    elif key == "i":
        if not st.show_stats:
            st.show_stats = True
            if total_cols > 0:
                k_lbl = "hist" if display_df.schema[col_names[st.selected_col_idx]].is_numeric() else "freq"
                st.notice_msg = f"Press 'i' again for full {k_lbl} table, or Esc to close"
        elif total_cols > 0 and total_rows > 0:
            target_c = col_names[st.selected_col_idx]
            st.show_stats = False
            try:
                bd_df, bd_kind = _build_column_breakdown(display_df, target_c)
                st.set_tab_df(
                    _OUTPUT_TAB,
                    bd_df,
                    cmd_label=f"{bd_kind}({target_c})",
                    clear_selection=True,
                )
                st.notice_msg = f"{bd_kind.title()} of '{target_c}' ({bd_df.shape[0]:,} rows from {total_rows:,} r)"
            except Exception as exc:
                st.notice_msg = f"Stats error on '{target_c}': {_err_line(exc)}"
        else:
            st.show_stats = False
    elif key == "H":
        if total_cols > 1:
            target_c = col_names[st.selected_col_idx]
            hidden = st.tab_hidden_cols.setdefault(st.title, set())
            hidden.add(target_c)
            st.display_df = _apply_hidden(
                _apply_quick_filters_and_sort(st.raw_df, cur_filters, cur_sorts)
                if (cur_filters or cur_sorts)
                else st.raw_df
            )
            max_c = max(0, st.display_df.shape[1] - 1)
            st.selected_col_idx = min(st.selected_col_idx, max_c)
            st.col_offset = min(st.col_offset, max_c)
            st.sel_anchor = None
            st.find_matches = []
            st.find_match_pos = 0
            st.notice_msg = f"Hid '{target_c}' ({len(hidden)} hidden · 0/u to restore)"
        elif total_cols == 1:
            st.notice_msg = "Cannot hide last visible column"
    elif key == "z":
        if total_cols > 0:
            target_c = col_names[st.selected_col_idx]
            if st.tab_zoom.get(st.title) == target_c:
                st.tab_zoom[st.title] = None
                st.notice_msg = f"Unzoomed '{target_c}'"
            else:
                st.tab_zoom[st.title] = target_c
                st.notice_msg = f"Zoomed '{target_c}' to full width"
    elif key == "G":
        if total_cols > 0:
            st.sel_anchor = None
            st.show_stats = False
            st.shell_overlay = []
            st.jump_mode = True
            st.jump_buf = ""
    elif key == "\\":
        if total_cols > 0:
            st.sel_anchor = None
            st.show_stats = False
            st.shell_overlay = []
            st.filter_expr_mode = True
            st.filter_expr_buf = ""
    elif key == "E":
        if total_cols > 0:
            st.show_stats = False
            st.shell_overlay = []
            st.save_mode = True
            st.save_buf = ""
    elif key == ",":
        if total_cols > 0:
            target_c = col_names[st.selected_col_idx]
            if not display_df.schema[target_c].is_numeric():
                st.notice_msg = f"Comma formatting applies to numeric columns ('{target_c}' is {display_df.schema[target_c]})"
            elif target_c in fmt_comma_cols:
                fmt_comma_cols.discard(target_c)
                st.notice_msg = f"Comma formatting OFF for '{target_c}'"
            else:
                fmt_comma_cols.add(target_c)
                st.notice_msg = f"Comma formatting ON for '{target_c}'"
    elif key == "p":
        if total_cols > 0:
            target_c = col_names[st.selected_col_idx]
            if not display_df.schema[target_c].is_numeric():
                st.notice_msg = f"Percentage/bps formatting applies to numeric columns ('{target_c}' is {display_df.schema[target_c]})"
            else:
                cur_rm = fmt_rate_cols.get(target_c)
                next_rm = {None: "pct", "pct": "bps", "bps": None}.get(cur_rm, None)
                if next_rm is None:
                    fmt_rate_cols.pop(target_c, None)
                    st.notice_msg = f"Rate format for '{target_c}': raw"
                else:
                    fmt_scale_cols.pop(target_c, None)
                    fmt_rate_cols[target_c] = next_rm
                    lbl_rm = "%" if next_rm == "pct" else "bps"
                    st.notice_msg = f"Rate format for '{target_c}': {lbl_rm}"
    elif key == "m":
        if total_cols > 0:
            target_c = col_names[st.selected_col_idx]
            if not display_df.schema[target_c].is_numeric():
                st.notice_msg = f"Scale formatting applies to numeric columns ('{target_c}' is {display_df.schema[target_c]})"
            else:
                cur_sc = fmt_scale_cols.get(target_c)
                next_sc = {None: "K", "K": "M", "M": "B", "B": None}.get(cur_sc, None)
                if next_sc is None:
                    fmt_scale_cols.pop(target_c, None)
                    st.notice_msg = f"Scale for '{target_c}': raw"
                else:
                    fmt_rate_cols.pop(target_c, None)
                    fmt_scale_cols[target_c] = next_sc
                    st.notice_msg = f"Scale for '{target_c}': {next_sc}"
    elif key == "t":
        if total_cols > 0:
            target_c = col_names[st.selected_col_idx]
            dt_c = display_df.schema[target_c]
            if dt_c not in (pl.String, pl.Utf8, pl.Categorical, pl.Enum):
                st.notice_msg = f"Text case formatting applies to string columns ('{target_c}' is {dt_c})"
            else:
                cur_st = fmt_str_cols.get(target_c)
                next_st = {None: "upper", "upper": "lower", "lower": "proper", "proper": None}.get(cur_st, None)
                if next_st is None:
                    fmt_str_cols.pop(target_c, None)
                    st.notice_msg = f"Text format for '{target_c}': raw"
                else:
                    fmt_str_cols[target_c] = next_st
                    lbl_st = {"upper": "UPPER", "lower": "lower", "proper": "Proper"}[next_st]
                    st.notice_msg = f"Text format for '{target_c}': {lbl_st} (trimmed)"
    elif key == "0":
        if total_cols > 0:
            target_c = col_names[st.selected_col_idx]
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
            had_view_mods = bool(
                cur_filters
                or cur_sorts
                or st.tab_zoom.get(st.title)
                or st.tab_pin_col.get(st.title) is not None
                or st.tab_pin_row.get(st.title) is not None
                or st.tab_hidden_cols.get(st.title)
            )
            if had_col_fmt:
                fmt_comma_cols.discard(target_c)
                fmt_rate_cols.pop(target_c, None)
                fmt_scale_cols.pop(target_c, None)
                fmt_dec_cols.pop(target_c, None)
                fmt_str_cols.pop(target_c, None)
                if st.tab_zoom.get(st.title) == target_c:
                    st.tab_zoom[st.title] = None
                st.notice_msg = f"Reset format for '{target_c}' to raw"
            elif had_any_fmt or had_view_mods:
                fmt_comma_cols.clear()
                fmt_rate_cols.clear()
                fmt_scale_cols.clear()
                fmt_dec_cols.clear()
                fmt_str_cols.clear()
                cur_filters.clear()
                cur_sorts.clear()
                st.tab_zoom[st.title] = None
                st.tab_pin_col.pop(st.title, None)
                st.tab_pin_row.pop(st.title, None)
                st.tab_hidden_cols.pop(st.title, None)
                if had_view_mods:
                    st.display_df = st.raw_df
                    st.selected_row_idx = 0
                    st.row_offset = 0
                    st.sel_anchor = None
                    st.find_matches = []
                    st.find_match_pos = 0
                    st.notice_msg = f"Reset '{st.title}' to original state ({st.display_df.shape[0]:,} r)"
                else:
                    st.notice_msg = "Reset all column formats to raw"
            else:
                st.notice_msg = f"'{st.title}' is already in original state"
    elif key == ".":
        if total_cols > 0:
            target_c = col_names[st.selected_col_idx]
            if not display_df.schema[target_c].is_numeric():
                st.notice_msg = f"Decimal precision applies to numeric columns ('{target_c}' is {display_df.schema[target_c]})"
            else:
                cur_dp = fmt_dec_cols.get(target_c)
                next_dp = {None: 0, 0: 1, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: None}.get(cur_dp, None)
                if next_dp is None:
                    fmt_dec_cols.pop(target_c, None)
                    st.notice_msg = f"Decimal precision for '{target_c}': raw"
                else:
                    fmt_dec_cols[target_c] = next_dp
                    st.notice_msg = f"Decimal precision for '{target_c}': {next_dp}dp"
    elif key == "c":
        if total_rows > 0:
            if st.sel_bounds is not None:
                r0, r1, c0, c1 = st.sel_bounds
                n_r = r1 - r0 + 1
                n_c = c1 - c0 + 1
                if n_r + 1 > max_copy_rows:
                    st.notice_msg = (
                        f"Selection too large for clipboard ({n_r:,} rows > {max_copy_rows - 1:,} limit); "
                        "narrow selection or export with E"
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
                    text = _df_to_tsv(sub_df, include_header=True)
                    if copy_fn(text):
                        st.notice_msg = f"Copied selection ({n_r:,} rows x {n_c} cols)"
                    else:
                        st.notice_msg = "Clipboard unavailable"
            else:
                val = display_df[cur_col_name][st.selected_row_idx]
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
                    st.notice_msg = f"Copied cell '{cur_col_name}'[{st.selected_row_idx + 1}]: {preview!r}"
                else:
                    st.notice_msg = "Clipboard unavailable"
    elif key == "a":
        if total_rows > 0:
            if total_rows + 1 > max_copy_rows:
                st.notice_msg = (
                    f"Table too large for clipboard ({total_rows:,} rows > {max_copy_rows - 1:,} limit); "
                    "filter first or export with E"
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
                text = _df_to_tsv(all_df, include_header=True)
                if copy_fn(text):
                    st.notice_msg = f"Copied all ({total_rows:,} rows x {total_cols} cols)"
                else:
                    st.notice_msg = "Clipboard unavailable"
    elif key == "\x18":  # Ctrl-X: close active table tab or clear `>` output tab
        if st.title == _OUTPUT_TAB:
            st.tab_frames[_OUTPUT_TAB] = pl.DataFrame()
            st.clear_tab_meta(_OUTPUT_TAB, include_formats=True, include_sources=False)
            if real_tabs:
                target_real = st.last_source_tab if st.last_source_tab in real_tabs else real_tabs[0]
                st.activate_tab(target_real, restore_view=True, update_target=False, clear_selection=True)
            else:
                st.activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
        elif st.title in st.tab_frames:
            closing = st.title
            if closing in st.tab_names:
                st.tab_names.remove(closing)
            st.tab_frames.pop(closing, None)
            st.py_ns.pop(closing, None)
            st.clear_tab_meta(closing, include_formats=True, include_sources=True)
            rem_real = st.real_tabs
            if rem_real:
                next_t = st.cmd_target_tab if st.cmd_target_tab in rem_real else rem_real[0]
                st.activate_tab(next_t, restore_view=True, update_target=True, clear_selection=True)
            else:
                st.last_source_tab = _OUTPUT_TAB
                st.cmd_target_tab = ""
                st.activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
                st.show_stats = False
        st.chunk = pl.DataFrame()
        _release_os_memory()
    if _undo_before is not None and st.snapshot_view_state(st.title) != _undo_before:
        st.push_undo(_undo_before, st.title)
    return False
