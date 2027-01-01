"""Sub-prompt (`G`, `E`, `/`, `Ctrl+r` history) and `:` Terminal key handlers for `pytae -i`."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl

from .execution import (
    _TAB_ASSIGN_RE,
    _apply_view,
    _check_shell_builtin_or_guard,
    _complete_cmd_token,
    _complete_shell_path,
    _cursor_line_col,
    _flatten_pipeline_cmd,
    _line_col_to_cursor,
    _load_or_eval_tab_rhs,
    _maybe_extract_polars,
    _parse_file_load_rhs,
    _poll_ctrl_c,
    _run_py_magic,
    _run_shell_cmd,
    _run_sql_magic,
    _start_bg_shell_job,
    _text_to_output_df,
)
from .formatting import (
    _apply_quick_filters_and_sort,
    _format_view_cli_notice,
    _match_series_find,
    _parse_column_filter_expr,
    _parse_find_query,
    _parse_jump_target,
)
from .session_cmds import _exec_session_cmd
from .state import _ExploreState
from .terminal import _err_line
from .themes import _OUTPUT_TAB, _parse_hex_color, _save_banner_config
from .ui import _collect_variables_items

_BANNER_COLOR_RE = re.compile(
    r"^\s*:(banner_color|banner_text_color|active_color|active_tab_color|tab_banner_color)(?:\s*=\s*|\s+)(.*?)\s*$",
    re.IGNORECASE,
)


def handle_submode_key(st: _ExploreState, key: str, visible_data_rows: int) -> bool:
    """Handle one keypress if a modal sub-prompt (`jump`, `save`, `find`, `hist_search`) is active.

    Returns ``True`` if the keypress was consumed by an active sub-mode.
    """
    display_df = st.display_df
    total_rows, total_cols = display_df.shape
    col_names = display_df.columns
    cur_col_name = col_names[st.selected_col_idx] if total_cols > 0 else ""

    if st.jump_mode:
        if key in ("esc", "ctrl_c"):
            st.jump_mode = False
            st.jump_buf = ""
        elif key == "enter":
            spec = st.jump_buf.strip()
            st.jump_mode = False
            st.jump_buf = ""
            if spec:
                r_t, c_t, j_err = _parse_jump_target(spec, col_names, total_rows)
                if j_err:
                    st.notice_msg = j_err
                else:
                    if r_t is not None:
                        st.selected_row_idx = r_t
                        st.row_offset = max(0, min(r_t - visible_data_rows // 2, max(0, total_rows - visible_data_rows)))
                    if c_t is not None:
                        st.selected_col_idx = c_t
                    st.sel_anchor = None
                    if total_cols > 0:
                        st.notice_msg = (
                            f"Jumped to row {st.selected_row_idx + 1:,}, "
                            f"col {st.selected_col_idx + 1}/{total_cols} ('{col_names[st.selected_col_idx]}')"
                        )
        elif key in ("backspace", "\x7f", "\b"):
            st.jump_buf = st.jump_buf[:-1]
        elif len(key) == 1 and ord(key) >= 32:
            st.jump_buf += key
        return True

    if st.filter_expr_mode:
        if key in ("esc", "ctrl_c"):
            st.filter_expr_mode = False
            st.filter_expr_buf = ""
        elif key == "enter":
            raw_expr = st.filter_expr_buf.strip()
            st.filter_expr_mode = False
            st.filter_expr_buf = ""
            if raw_expr and total_cols > 0:
                target_c = cur_col_name
                cur_filters = st.cur_filters()
                cur_sorts = st.cur_sorts()
                snap = st.snapshot_view_state(st.title)
                prev_entry = cur_filters.get(target_c)
                try:
                    parsed_op, parsed_val = _parse_column_filter_expr(raw_expr, display_df.schema[target_c])
                    cur_filters[target_c] = (parsed_op, parsed_val)
                    st.tab_pin_row.pop(st.title, None)
                    filtered_df = _apply_quick_filters_and_sort(st.raw_df, cur_filters, cur_sorts)
                    hidden = st.tab_hidden_cols.get(st.title)
                    if hidden:
                        keep = [c for c in filtered_df.columns if c not in hidden]
                        if keep:
                            filtered_df = filtered_df.select(keep)
                    st.display_df = filtered_df
                    st.selected_row_idx = 0
                    st.row_offset = 0
                    st.sel_anchor = None
                    st.find_matches = []
                    st.find_match_pos = 0
                    if st.snapshot_view_state(st.title) != snap:
                        st.push_undo(snap, st.title)
                    st.notice_msg = _format_view_cli_notice(
                        cur_filters, cur_sorts, st.display_df.shape[0], 120, cleared_kind="filter"
                    )
                except Exception as exc:
                    if prev_entry is None:
                        cur_filters.pop(target_c, None)
                    else:
                        cur_filters[target_c] = prev_entry
                    st.notice_msg = f"Filter error on '{target_c}': {_err_line(exc)}"
        elif key in ("backspace", "\x7f", "\b"):
            st.filter_expr_buf = st.filter_expr_buf[:-1]
        elif len(key) == 1 and key.isprintable():
            st.filter_expr_buf += key
        return True

    if st.save_mode:
        if key in ("esc", "ctrl_c"):
            st.save_mode = False
            st.save_buf = ""
        elif key == "enter":
            raw_target = st.save_buf.strip()
            st.save_mode = False
            st.save_buf = ""
            if raw_target:
                try:
                    from ..cli_parsing import resolve_input_path
                    from ..dataframe import DataFrame as _PytaeDF

                    resolved_out = resolve_input_path(raw_target)
                    if not resolved_out.startswith(("s3://", "gs://", "az://", "http://", "https://")):
                        Path(resolved_out).parent.mkdir(parents=True, exist_ok=True)
                    _PytaeDF(display_df).to(resolved_out)
                    st.notice_msg = f"Saved {display_df.shape[0]:,} r x {display_df.shape[1]} c -> {resolved_out}"
                except Exception as exc:
                    st.notice_msg = f"Save error: {_err_line(exc)}"
        elif key in ("backspace", "\x7f", "\b"):
            st.save_buf = st.save_buf[:-1]
        elif len(key) == 1 and ord(key) >= 32:
            st.save_buf += key
        return True

    if st.find_mode:
        if key in ("esc", "ctrl_c"):
            st.find_mode = False
            st.find_buf = ""
        elif key == "\t" or (key == "/" and st.find_buf == ""):
            if st.find_scope != "table":
                st.find_scope = {"col": "all", "all": "header", "header": "col"}.get(st.find_scope, "col")
        elif key == "enter":
            query = st.find_buf.strip()
            st.find_mode = False
            st.find_buf = ""
            if query and (total_cols > 0 or st.find_scope == "table"):
                f_mode, f_needle, f_regex, f_err = _parse_find_query(query)
                if f_err:
                    st.find_matches = []
                    st.notice_msg = f_err
                elif st.find_scope == "table":
                    r_tabs = st.real_tabs
                    if f_mode == "exact":
                        t_hits = [t for t in r_tabs if t.lower() == f_needle]
                    elif f_mode == "regex" and f_regex is not None:
                        t_hits = [t for t in r_tabs if f_regex.search(t) is not None]
                    else:
                        t_hits = [t for t in r_tabs if f_needle in t.lower()]
                    if t_hits:
                        exact_t = (
                            next((t for t in t_hits if t.lower() == f_needle), None)
                            if f_mode == "sub"
                            else None
                        )
                        hit_t = exact_t or t_hits[0]
                        st.save_current_view()
                        st.activate_tab(hit_t, restore_view=True, update_target=True, clear_selection=True)
                        st.notice_msg = f"Table '{hit_t}'"
                    else:
                        st.notice_msg = f"No table matching '{query}'"
                elif st.find_scope == "header":
                    if f_mode == "exact":
                        col_hits = [(-1, idx_c) for idx_c, cn in enumerate(col_names) if cn.lower() == f_needle]
                    elif f_mode == "regex" and f_regex is not None:
                        col_hits = [(-1, idx_c) for idx_c, cn in enumerate(col_names) if f_regex.search(cn) is not None]
                    else:
                        col_hits = [(-1, idx_c) for idx_c, cn in enumerate(col_names) if f_needle in cn.lower()]
                    if col_hits:
                        st.find_matches = col_hits
                        exact_i = (
                            next(
                                (i for i, (_, c_i) in enumerate(col_hits) if col_names[c_i].lower() == f_needle),
                                None,
                            )
                            if f_mode == "sub"
                            else None
                        )
                        if exact_i is not None:
                            st.find_match_pos = exact_i
                        else:
                            st.find_match_pos = next(
                                (i for i, (_, c_i) in enumerate(col_hits) if c_i >= st.selected_col_idx),
                                0,
                            )
                        st.selected_col_idx = st.find_matches[st.find_match_pos][1]
                        hit_col = col_names[st.selected_col_idx]
                        if len(st.find_matches) > 1:
                            st.notice_msg = (
                                f"Column {st.find_match_pos + 1}/{len(st.find_matches)}: '{hit_col}' (n/N: next/prev)"
                            )
                        else:
                            st.notice_msg = f"Column '{hit_col}'"
                    else:
                        st.find_matches = []
                        st.notice_msg = f"No column matching '{query}'"
                elif st.find_scope == "col" and total_rows > 0:
                    try:
                        mask_s = _match_series_find(display_df[cur_col_name], f_mode, f_needle)
                    except Exception as exc:
                        st.find_matches = []
                        st.notice_msg = f"Invalid regex: {_err_line(exc)}"
                        return True
                    st.find_matches = [(r, st.selected_col_idx) for r in mask_s.arg_true().to_list()]
                    if st.find_matches:
                        st.find_match_pos = next(
                            (i for i, (r, _) in enumerate(st.find_matches) if r >= st.selected_row_idx),
                            0,
                        )
                        st.selected_row_idx, st.selected_col_idx = st.find_matches[st.find_match_pos]
                        st.notice_msg = (
                            f"Match {st.find_match_pos + 1}/{len(st.find_matches)} in '{cur_col_name}' (n/N: next/prev)"
                        )
                    else:
                        st.notice_msg = f"No value matching '{query}' in '{cur_col_name}'"
                elif st.find_scope == "all" and total_rows > 0:
                    hits: list[tuple[int, int]] = []
                    try:
                        for c_i, cn in enumerate(col_names):
                            try:
                                mask_c = _match_series_find(display_df[cn], f_mode, f_needle)
                            except pl.exceptions.InvalidOperationError:
                                continue
                            for r_i in mask_c.arg_true().to_list():
                                hits.append((r_i, c_i))
                    except Exception as exc:
                        st.find_matches = []
                        st.notice_msg = f"Invalid regex: {_err_line(exc)}"
                        return True
                    hits.sort()
                    st.find_matches = hits
                    if st.find_matches:
                        cur_pos = (st.selected_row_idx, st.selected_col_idx)
                        st.find_match_pos = next(
                            (i for i, pos in enumerate(st.find_matches) if pos >= cur_pos),
                            0,
                        )
                        st.selected_row_idx, st.selected_col_idx = st.find_matches[st.find_match_pos]
                        hit_col = col_names[st.selected_col_idx]
                        st.notice_msg = (
                            f"Match {st.find_match_pos + 1}/{len(st.find_matches)} at '{hit_col}'[{st.selected_row_idx + 1}] (n/N: next/prev)"
                        )
                    else:
                        st.notice_msg = f"No value matching '{query}' anywhere in table"
        elif key in ("backspace", "\x7f", "\b"):
            st.find_buf = st.find_buf[:-1]
        elif len(key) == 1 and key.isprintable():
            st.find_buf += key
        return True

    if st.cmd_mode and st.hist_search_mode:
        def _filter_hist(q: str) -> list[str]:
            ql = q.lower()
            seen_h: set[str] = set()
            res_h: list[str] = []
            for item in reversed(st.cmd_history):
                if item not in seen_h and (not ql or ql in item.lower()):
                    seen_h.add(item)
                    res_h.append(item)
            return res_h

        if key in ("esc", "ctrl_c"):
            st.hist_search_mode = False
            st.hist_search_buf = ""
        elif key == "enter":
            if st.hist_search_matches:
                st.cmd_buf = st.hist_search_matches[st.hist_search_pos]
                st.cmd_cursor = len(st.cmd_buf)
            st.hist_search_mode = False
            st.hist_search_buf = ""
        elif key in ("\x12", "up"):
            if st.hist_search_matches:
                st.hist_search_pos = (st.hist_search_pos + 1) % len(st.hist_search_matches)
        elif key == "down":
            if st.hist_search_matches:
                st.hist_search_pos = (st.hist_search_pos - 1) % len(st.hist_search_matches)
        elif key in ("backspace", "\x7f", "\b"):
            st.hist_search_buf = st.hist_search_buf[:-1]
            st.hist_search_matches = _filter_hist(st.hist_search_buf)
            st.hist_search_pos = 0
        elif len(key) == 1 and key.isprintable():
            st.hist_search_buf += key
            st.hist_search_matches = _filter_hist(st.hist_search_buf)
            st.hist_search_pos = 0
        return True

    return False


def _run_shell_streaming(st: _ExploreState, sh_cmd: str, label: str, *, tmp_path: Any = None) -> None:
    """Run a shell command: non-blocking in interactive TTY so users can switch context freely."""
    if st.is_tty_input:
        if st.bg_job is not None:
            st.notice_msg = "A command is already running (Ctrl+c to cancel)"
            return
        handled, b_lines, b_notice = _check_shell_builtin_or_guard(sh_cmd)
        if handled:
            if not b_lines and not b_notice:
                new_cwd = Path.cwd().resolve()
                for b_st in st.tab_browsers.values():
                    if b_st.root_dir.resolve() != new_cwd:
                        b_st.root_dir = new_cwd
                        b_st.cwd = new_cwd
                        b_st.expanded.clear()
                        b_st.excel_expanded.clear()
                        b_st.db_expanded.clear()
                        b_st.filter_query = ""
                        b_st.filter_mode = False
                        b_st.filter_root = None
                        b_st._filter_cache = []
                        b_st.selected_idx = 0
                        b_st.row_offset = 0
                        b_st.refresh()
                if "browse/" in st.tab_browsers and st.title != "browse/":
                    st.save_current_view()
                    st.last_source_tab = st.title
                    st.activate_tab("browse/", restore_view=False, update_target=False, clear_selection=True)
                return
            sh_body = "\n".join(b_lines) if b_lines else b_notice
            st.set_tab_df(_OUTPUT_TAB, _text_to_output_df(sh_body, col_name="output"), cmd_label=label)
            return
        st.notice_msg = ""
        st.cmd_running = True
        st.bg_job = _start_bg_shell_job(sh_cmd, label, tmp_path=tmp_path)
        return
    on_update = None
    on_tick = None
    if st.render_cb is not None:
        st.notice_msg = ""
        st.cmd_running = True
        st.render_cb()

        def _on_update(partial_lines: list[str]) -> None:
            body = "\n".join(partial_lines)
            out_df = _text_to_output_df(body, col_name="output")
            st.set_tab_df(_OUTPUT_TAB, out_df, cmd_label=label)
            if out_df.height > 0:
                last_r = out_df.height - 1
                st.selected_row_idx = last_r
                st.row_offset = last_r
            st.render_cb()

        def _on_tick(elapsed: float) -> None:
            secs = int(elapsed)
            st.notice_msg = f"Running... {secs}s" if secs >= 1 else "Running..."
            st.render_cb()

        on_update = _on_update
        on_tick = _on_tick
    try:
        sh_lines, sh_notice = _run_shell_cmd(
            sh_cmd,
            on_update=on_update,
            on_tick=on_tick,
            check_cancel=_poll_ctrl_c if st.is_tty_input else None,
        )
    finally:
        st.cmd_running = False
        if st.notice_msg.startswith("Running..."):
            st.notice_msg = ""
    if not sh_lines and not sh_notice:
        return
    if sh_lines and sh_notice:
        sh_body = "\n".join(sh_lines)
        fin_df = _text_to_output_df(sh_body, col_name="output")
        st.set_tab_df(_OUTPUT_TAB, fin_df, cmd_label=label)
        if on_update is not None and fin_df.height > 0:
            st.selected_row_idx = fin_df.height - 1
            st.row_offset = fin_df.height - 1
        st.notice_msg = sh_notice
        return
    sh_body = "\n".join(sh_lines) if sh_lines else sh_notice
    fin_df = _text_to_output_df(sh_body, col_name="output")
    st.set_tab_df(_OUTPUT_TAB, fin_df, cmd_label=label)
    if on_update is not None and fin_df.height > 0:
        st.selected_row_idx = fin_df.height - 1
        st.row_offset = fin_df.height - 1


def _exec_cmd_expr(st: _ExploreState, expr: str) -> None:
    """Execute one submitted command in the unified Terminal (`:` session, `%py`, `%sql`, `%pytae`, `@var`, `!shell`, or shell)."""
    flat_expr = _flatten_pipeline_cmd(expr)
    if flat_expr and flat_expr != ":q":
        st.last_cmd_echo = (st.shell_mode, flat_expr)
    if flat_expr.startswith(":"):
        if _exec_session_cmd(st, expr, flat_expr):
            return
    at_inspect_m = re.match(r"^@([A-Za-z_][A-Za-z0-9_]*)$", flat_expr)
    if at_inspect_m is not None:
        v_name = at_inspect_m.group(1)
        if v_name in st.py_ns:
            v_obj = st.py_ns[v_name]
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
        elif v_name in st.tab_frames:
            at_df = st.tab_frames[v_name]
        else:
            raise ValueError(f"Variable '{v_name}' is not defined.")
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.set_tab_df(_OUTPUT_TAB, at_df, cmd_label=flat_expr)
        return

    if flat_expr.startswith("!"):
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        _run_shell_streaming(st, flat_expr, flat_expr)
        return

    if re.match(r"^%py(?:\s|$)", expr):
        py_code = re.sub(r"^%py[ \t]*\r?\n?", "", expr, count=1)
        assigned_tabs, py_out_df, py_text = _run_py_magic(
            py_code, st.py_ns, st.tab_frames, st.cmd_target_tab or st.title
        )
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        focus_tab: str | None = None
        if py_out_df is None and py_text:
            py_out_df = _text_to_output_df(py_text, col_name="output")
        if assigned_tabs or py_out_df is not None:
            st.save_current_view()
            for t_k, py_tab_df in assigned_tabs:
                st.set_tab_df(t_k, py_tab_df, save_current=False, activate=False)
                st.last_source_tab = t_k
                st.cmd_target_tab = t_k
                focus_tab = t_k
            if py_out_df is not None:
                st.set_tab_df(
                    _OUTPUT_TAB,
                    py_out_df,
                    cmd_label="%py",
                    save_current=False,
                    activate=False,
                )
                focus_tab = _OUTPUT_TAB
            if focus_tab is not None:
                st.activate_tab(focus_tab, restore_view=False)
        return

    sql_m = re.match(
        r"^(?:([A-Za-z_][A-Za-z0-9_]*)\s*=\s*)?%sql(?:\s|$)",
        expr,
        flags=re.IGNORECASE,
    )
    if sql_m is not None:
        sql_target = sql_m.group(1) or _OUTPUT_TAB
        sql_body = expr[sql_m.end() :].strip()
        sql_df = _run_sql_magic(sql_body, st.tab_frames, st.cmd_target_tab or st.title)
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.set_tab_df(
            sql_target,
            sql_df,
            cmd_label="%sql" if sql_target == _OUTPUT_TAB else "",
        )
        return

    pytae_m = re.match(r"^%pytae(?:\s|$)", expr, flags=re.IGNORECASE)
    if pytae_m is not None:
        pipeline_expr = expr[pytae_m.end() :].strip()
        if not pipeline_expr:
            raise ValueError("Usage: %pytae <pipeline | name = source>")
        from .editor import _split_pytae_statements

        stmts = _split_pytae_statements(pipeline_expr)
        if len(stmts) > 1:
            if not st.cmd_history or st.cmd_history[-1] != expr:
                st.cmd_history.append(expr)
            hist_len = len(st.cmd_history)
            prev_shell = st.shell_mode
            st.shell_mode = False
            try:
                for idx_s, stmt in enumerate(stmts, start=1):
                    try:
                        _exec_cmd_expr(st, stmt)
                    except Exception as exc:
                        raise ValueError(f"stmt {idx_s}: {_err_line(exc)}") from exc
            finally:
                st.shell_mode = prev_shell
                del st.cmd_history[hist_len:]
            return
        pipeline_expr = stmts[0] if stmts else pipeline_expr
        flat_pipeline = _flatten_pipeline_cmd(pipeline_expr)
    elif st.shell_mode:
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        _run_shell_streaming(st, f"!{flat_expr}", flat_expr)
        return
    else:
        pipeline_expr = expr
        flat_pipeline = flat_expr

    src_df = st.tab_frames.get(st.cmd_target_tab, st.raw_df) if st.cmd_target_tab else st.raw_df
    assign_m = _TAB_ASSIGN_RE.match(flat_pipeline)
    assigned_source_path: str | None = None
    assigned_source_opts: dict[str, Any] | None = None
    if assign_m is not None:
        t_name, t_rhs = assign_m.group(1), assign_m.group(2)
        parsed_file = _parse_file_load_rhs(t_rhs, set(st.tab_frames))
        if parsed_file is not None:
            assigned_source_path, assigned_source_opts = parsed_file
        new_df, status_text = _load_or_eval_tab_rhs(
            src_df, t_rhs, tables=st.tab_frames, py_ns=st.py_ns
        )
        cmd_label_val = ""
    else:
        if not [t for t in st.real_tabs if t not in st.tab_browsers and t not in st.tab_editors]:
            raise ValueError("No table loaded yet — load one first, e.g. %pytae p = sample:penguins")
        t_name = _OUTPUT_TAB
        real_tab_map = {k: v for k, v in st.tab_frames.items() if k != _OUTPUT_TAB}
        new_df, status_text = _apply_view(
            src_df,
            pipeline_expr,
            None,
            False,
            tables=real_tab_map or None,
            py_ns=st.py_ns,
        )
        cmd_label_val = flat_pipeline
    if not st.cmd_history or st.cmd_history[-1] != expr:
        st.cmd_history.append(expr)
    if new_df is None:
        t_name = _OUTPUT_TAB
        new_df = _text_to_output_df(status_text or "(ok)", cmd_hint=flat_pipeline, col_name="output")
        cmd_label_val = flat_pipeline
    st.set_tab_df(
        t_name,
        new_df,
        cmd_label=cmd_label_val,
        source_path=assigned_source_path,
        source_opts=assigned_source_opts,
    )


def handle_cmd_key(st: _ExploreState, key: str, copy_fn: Callable[[str], bool]) -> bool:
    """Handle one keypress while `:` Terminal mode (`st.cmd_mode`) is active. Returns ``True`` on ``:q``."""
    st.notice_msg = ""
    if key == "ctrl_c":
        st.cmd_buf = ""
        st.cmd_cursor = 0
        st.cmd_hist_idx = None
    elif key == "esc":
        draft_clean = st.cmd_buf.strip()
        if draft_clean and (not st.cmd_history or st.cmd_history[-1] != draft_clean):
            st.cmd_history.append(draft_clean)
        st.cmd_mode = False
        st.cmd_pane_open = False
        st.cmd_buf = ""
        st.cmd_cursor = 0
        st.cmd_hist_idx = None
    elif key == "\x17":  # Ctrl-W: move focus to Table keeping split & draft open
        st.cmd_mode = False
        st.vars_mode = False
        st.cmd_pane_open = True
        st.grid_cursor_visible = False
    elif key == "\x0c":  # Ctrl-L: focus Variables explorer pane
        st.cmd_mode = False
        st.vars_mode = True
        st.cmd_pane_open = True
        st.grid_cursor_visible = False
    elif key in ("enter", "\x04"):  # 2xEnter or Ctrl-D for %py/%sql/%pytae; 1xEnter for shell/:cmd
        c_lines, cur_li, cur_ci = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        is_magic_buf = bool(re.match(r"^(?:[A-Za-z_][A-Za-z0-9_]*\s*=\s*)?%(?:py|pytae|sql)(?:\s|$)", st.cmd_buf.lstrip(), re.IGNORECASE))
        should_exec = (
            key == "\x04"
            or st.cmd_buf.strip() == ""
            or (st.shell_mode and not is_magic_buf and not c_lines[cur_li].rstrip().endswith("\\"))
            or (len(c_lines) == 1 and st.cmd_buf.lstrip().startswith(":"))
            or (cur_li == len(c_lines) - 1 and c_lines[cur_li].strip() == "")
        )
        if not should_exec:
            insert_nl = "\n"
            if re.match(r"^%py(?:\s|$)", st.cmd_buf.lstrip()):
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
            st.cmd_buf = st.cmd_buf[: st.cmd_cursor] + insert_nl + st.cmd_buf[st.cmd_cursor :]
            st.cmd_cursor += len(insert_nl)
        else:
            expr = st.cmd_buf.strip()
            st.cmd_hist_idx = None
            if expr == ":q":
                st.cmd_buf = ""
                st.cmd_cursor = 0
                return True
            m_bc = _BANNER_COLOR_RE.match(expr)
            if m_bc:
                setting_key = m_bc.group(1).lower()
                raw_val = m_bc.group(2).strip()
                if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in ("'", '"'):
                    raw_val = raw_val[1:-1].strip()
                if not raw_val or raw_val.lower() in ("default", "reset", "none", "auto", "black"):
                    if setting_key == "banner_color":
                        st.banner_color = None
                    elif setting_key == "banner_text_color":
                        st.banner_text_color = None
                    elif setting_key == "active_color":
                        st.active_color = None
                    elif setting_key == "active_tab_color":
                        st.active_tab_color = None
                    else:
                        st.tab_banner_color = None
                    _save_banner_config(
                        st.banner_color,
                        st.banner_text_color,
                        st.active_color,
                        st.config_path,
                        active_tab_color=st.active_tab_color,
                        tab_banner_color=st.tab_banner_color,
                    )
                else:
                    parsed_c = _parse_hex_color(raw_val)
                    if parsed_c is None:
                        example = "'#54B949'" if setting_key != "banner_text_color" else "'#FFFFFF'"
                        st.notice_msg = (
                            f"Command error: Invalid {setting_key}; use hex like {example} or 'default'"
                        )
                        return False
                    if setting_key == "banner_color":
                        st.banner_color = parsed_c[0]
                    elif setting_key == "banner_text_color":
                        st.banner_text_color = parsed_c[0]
                    elif setting_key == "active_color":
                        st.active_color = parsed_c[0]
                    elif setting_key == "active_tab_color":
                        st.active_tab_color = parsed_c[0]
                    else:
                        st.tab_banner_color = parsed_c[0]
                    _save_banner_config(
                        st.banner_color,
                        st.banner_text_color,
                        st.active_color,
                        st.config_path,
                        active_tab_color=st.active_tab_color,
                        tab_banner_color=st.tab_banner_color,
                    )
                if not st.cmd_history or st.cmd_history[-1] != expr:
                    st.cmd_history.append(expr)
                st.cmd_buf = ""
                st.cmd_cursor = 0
                return False
            if expr:
                try:
                    st.notice_msg = ""
                    _exec_cmd_expr(st, expr)
                except Exception as exc:
                    if not st.cmd_history or st.cmd_history[-1] != expr:
                        st.cmd_history.append(expr)
                    st.cmd_mode = True
                    st.cmd_buf = expr
                    st.cmd_cursor = len(st.cmd_buf)
                    st.notice_msg = f"Command error: {_err_line(exc)}"
                    return False
            st.cmd_buf = ""
            st.cmd_cursor = 0
    elif key == "page_up":
        st.vars_scroll = max(0, st.vars_scroll - 5)
    elif key == "page_down":
        st.vars_scroll += 5
    elif key == "up":
        c_lines, cur_li, cur_ci = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        if cur_li > 0:
            st.cmd_cursor = _line_col_to_cursor(c_lines, cur_li - 1, cur_ci)
        elif st.cmd_history:
            if st.cmd_hist_idx is None:
                st.cmd_draft = st.cmd_buf
                st.cmd_hist_idx = len(st.cmd_history) - 1
            elif st.cmd_hist_idx > 0:
                st.cmd_hist_idx -= 1
            st.cmd_buf = st.cmd_history[st.cmd_hist_idx]
            st.cmd_cursor = len(st.cmd_buf)
    elif key == "down":
        c_lines, cur_li, cur_ci = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        if cur_li < len(c_lines) - 1:
            st.cmd_cursor = _line_col_to_cursor(c_lines, cur_li + 1, cur_ci)
        elif st.cmd_hist_idx is not None:
            if st.cmd_hist_idx < len(st.cmd_history) - 1:
                st.cmd_hist_idx += 1
                st.cmd_buf = st.cmd_history[st.cmd_hist_idx]
            else:
                st.cmd_hist_idx = None
                st.cmd_buf = st.cmd_draft
            st.cmd_cursor = len(st.cmd_buf)
    elif key == "left":
        st.cmd_cursor = max(0, st.cmd_cursor - 1)
    elif key in ("right", "\x06"):
        st.cmd_cursor = min(len(st.cmd_buf), st.cmd_cursor + 1)
    elif key in ("home", "\x01"):
        c_lines, cur_li, _ = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        st.cmd_cursor = _line_col_to_cursor(c_lines, cur_li, 0)
    elif key in ("end", "\x05"):
        c_lines, cur_li, _ = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        st.cmd_cursor = _line_col_to_cursor(c_lines, cur_li, len(c_lines[cur_li]))
    elif key in ("backspace", "\x7f", "\b"):
        if st.cmd_cursor > 0:
            del_n = 1
            if re.match(r"^%py(?:\s|$)", st.cmd_buf.lstrip()):
                c_lines, cur_li, cur_ci = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
                if cur_ci >= 4 and c_lines[cur_li][:cur_ci] == " " * cur_ci and cur_ci % 4 == 0:
                    del_n = 4
            st.cmd_buf = st.cmd_buf[: st.cmd_cursor - del_n] + st.cmd_buf[st.cmd_cursor :]
            st.cmd_cursor -= del_n
    elif key == "\x12":  # Ctrl-R: reverse history search
        st.hist_search_mode = True
        st.hist_search_buf = ""
        st.hist_search_matches = list(dict.fromkeys(reversed(st.cmd_history)))
        st.hist_search_pos = 0
    elif key == "delete":
        if st.cmd_cursor < len(st.cmd_buf):
            st.cmd_buf = st.cmd_buf[: st.cmd_cursor] + st.cmd_buf[st.cmd_cursor + 1 :]
    elif key == "\t":
        c_lines, cur_li, cur_ci = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        if re.match(r"^%py(?:\s|$)", st.cmd_buf.lstrip()) and c_lines[cur_li][:cur_ci].strip() == "":
            st.cmd_buf = st.cmd_buf[: st.cmd_cursor] + "    " + st.cmd_buf[st.cmd_cursor :]
            st.cmd_cursor += 4
        else:
            comp_cols: list[str] = []
            for t_df in (st.tab_frames.get(st.cmd_target_tab), st.tab_frames.get(st.title)):
                if t_df is not None:
                    for col_c in t_df.columns:
                        if col_c not in comp_cols:
                            comp_cols.append(col_c)
            before_cur = st.cmd_buf[: st.cmd_cursor].lstrip()
            is_magic_complete = bool(re.match(r"^%(?:pytae\s|$|[^ ]*$)", before_cur))
            if before_cur.startswith("%") and " " not in before_cur:
                magics = ["%py", "%pytae", "%sql"]
                hits = [m for m in magics if m.startswith(before_cur.lower())]
                if len(hits) == 1:
                    comp = hits[0] + " "
                    lead_ws = st.cmd_buf[: st.cmd_cursor][: len(st.cmd_buf[: st.cmd_cursor]) - len(before_cur)]
                    st.cmd_buf = lead_ws + comp + st.cmd_buf[st.cmd_cursor :]
                    st.cmd_cursor = len(lead_ws) + len(comp)
                elif len(hits) > 1:
                    st.notice_msg = "Completions: " + "  ".join(hits)
            elif st.shell_mode and not before_cur.startswith(":") and not before_cur.lower().startswith("%pytae "):
                st.cmd_buf, st.cmd_cursor, st.notice_msg = _complete_shell_path(st.cmd_buf, st.cmd_cursor)
            elif is_magic_complete or before_cur.startswith(":") or not st.shell_mode:
                st.cmd_buf, st.cmd_cursor, st.notice_msg = _complete_cmd_token(
                    st.cmd_buf,
                    st.cmd_cursor,
                    comp_cols or list(st.raw_df.columns),
                    st.tab_names,
                    file_linked_tabs=list(st.tab_sources),
                )
    elif key == "\x19":  # Ctrl-Y: copy command buffer to clipboard (preserves multi-line blocks cleanly)
        if st.cmd_buf.strip() and copy_fn(st.cmd_buf.strip()):
            st.notice_msg = "Copied command to clipboard"
    elif key == "\x15":  # Ctrl-U: clear entire command buffer
        st.cmd_buf = ""
        st.cmd_cursor = 0
    elif key == "\x0b":  # Ctrl-K: clear to end of current line
        c_lines, cur_li, cur_ci = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        c_lines[cur_li] = c_lines[cur_li][:cur_ci]
        st.cmd_buf = "\n".join(c_lines)
    elif len(key) == 1 and key.isprintable():
        st.cmd_buf = st.cmd_buf[: st.cmd_cursor] + key + st.cmd_buf[st.cmd_cursor :]
        st.cmd_cursor += 1
    return False


def handle_vars_key(st: _ExploreState, key: str) -> bool:
    """Handle one keypress while focus is in the `Variables` pane (`Ctrl+l`). Returns True to exit."""
    st.notice_msg = ""
    if st.quit_confirm:
        st.quit_confirm = False
        if key in ("q", "Q"):
            return True
        return False
    items = _collect_variables_items(
        st.tab_names,
        st.tab_frames,
        st.py_ns,
        file_linked=set(st.tab_sources),
        modified_tabs={t for t in st.real_tabs if st.is_view_modified(t)},
        editor_tabs=st.tab_editors,
        browser_tabs=st.tab_browsers,
        sort=st.vars_sort,
    )
    total = len(items)
    if total > 0:
        st.vars_idx = max(0, min(st.vars_idx, total - 1))
    else:
        st.vars_idx = 0

    if key == "esc":
        st.vars_mode = False
        st.cmd_pane_open = False
        st.grid_cursor_visible = True
    elif key in ("\x17", "ctrl_c"):  # Ctrl-W / Ctrl-C -> return focus to Table keeping split open
        st.vars_mode = False
        st.grid_cursor_visible = True
    elif key == "?":
        from .ui import _build_help_df

        st.vars_mode = False
        st.grid_cursor_visible = True
        st.set_tab_df(_OUTPUT_TAB, _build_help_df(scope="table"), cmd_label="?", clear_selection=True)
    elif key == ":":
        st.vars_mode = False
        st.cmd_mode = True
        st.cmd_pane_open = True
        st.grid_cursor_visible = False
    elif key == "\x0c":  # Ctrl-L again -> stay in Variables
        return False
    elif key in ("left", "h"):
        st.vars_col_idx = max(0, st.vars_col_idx - 1)
    elif key in ("right", "l"):
        st.vars_col_idx = min(3, st.vars_col_idx + 1)
    elif key == "s":
        c_i = st.vars_col_idx
        if st.vars_sort is None or st.vars_sort[0] != c_i:
            st.vars_sort = (c_i, False)
        elif not st.vars_sort[1]:
            st.vars_sort = (c_i, True)
        else:
            st.vars_sort = None
        st.vars_idx = 0
        st.vars_scroll = 0
    elif key == "0":
        st.vars_sort = None
        st.vars_idx = 0
        st.vars_scroll = 0
    elif key in ("up", "k"):
        if total > 0:
            st.vars_idx = max(0, st.vars_idx - 1)
    elif key in ("down", "j"):
        if total > 0:
            st.vars_idx = min(total - 1, st.vars_idx + 1)
    elif key in ("page_up", "U", "u"):
        if total > 0:
            st.vars_idx = max(0, st.vars_idx - 5)
    elif key in ("page_down", "D", "d"):
        if total > 0:
            st.vars_idx = min(total - 1, st.vars_idx + 5)
    elif key in ("home", "g"):
        st.vars_idx = 0
    elif key in ("end", "G"):
        st.vars_idx = max(0, total - 1)
    elif key == "\x18" and total > 0:  # Ctrl-X: close highlighted tab / clear `>` / delete %py var
        raw_name, item_kind, _, _, _, _, _ = items[st.vars_idx]
        if item_kind == "table":
            if raw_name == _OUTPUT_TAB:
                st.tab_frames[_OUTPUT_TAB] = pl.DataFrame()
                st.clear_tab_meta(_OUTPUT_TAB, include_formats=True, include_sources=True)
                if st.title == _OUTPUT_TAB:
                    st.raw_df = st.tab_frames[_OUTPUT_TAB]
                    st.display_df = st.tab_frames[_OUTPUT_TAB]
            else:
                if raw_name in st.tab_names:
                    st.tab_names.remove(raw_name)
                st.tab_frames.pop(raw_name, None)
                st.clear_tab_meta(raw_name, include_formats=True, include_sources=True)
                if st.title == raw_name:
                    rem = st.real_tabs
                    if rem:
                        st.activate_tab(rem[0], restore_view=True, update_target=(rem[0] in st.cycle_tabs), clear_selection=True)
                    else:
                        st.activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
            st.vars_idx = max(0, min(st.vars_idx, max(0, total - 2)))
        elif item_kind == "var":
            st.py_ns.pop(raw_name, None)
            st.vars_idx = max(0, min(st.vars_idx, max(0, total - 2)))
    elif key == "enter" and total > 0:
        raw_name, item_kind, _, _, _, _, _ = items[st.vars_idx]
        if item_kind == "table" and raw_name in st.tab_frames:
            st.save_current_view()
            st.activate_tab(
                raw_name,
                restore_view=True,
                update_target=(raw_name != _OUTPUT_TAB),
                clear_selection=True,
            )
            st.vars_mode = False
            st.grid_cursor_visible = True
        elif item_kind == "var":
            try:
                _exec_cmd_expr(st, f"@{raw_name}")
            except Exception as exc:
                st.notice_msg = f"Command error: {_err_line(exc)}"
            st.vars_mode = False
            st.grid_cursor_visible = True
    elif key in ("q", "Q"):
        st.quit_confirm = True
        st.notice_msg = "Press q again to exit (any other key to cancel)"
    return False
