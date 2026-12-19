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
    _complete_cmd_token,
    _cursor_line_col,
    _flatten_pipeline_cmd,
    _line_col_to_cursor,
    _load_or_eval_tab_rhs,
    _maybe_extract_polars,
    _parse_file_load_rhs,
    _reload_source_df,
    _run_py_magic,
    _run_shell_cmd,
    _run_sql_magic,
    _text_to_output_df,
)
from .formatting import (
    _apply_quick_filters_and_sort,
    _match_series_find,
    _parse_find_query,
    _parse_jump_target,
)
from .state import _ExploreState
from .terminal import _err_line, _release_os_memory
from .themes import _OUTPUT_TAB, _parse_hex_color, _save_banner_config
from .ui import _build_help_df, _collect_variables_items

_BANNER_COLOR_RE = re.compile(
    r"^\s*:(banner_color|banner_text_color|active_table_color|output_color)(?:\s*=\s*|\s+)(.*?)\s*$",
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


def _sync_py_ns_table(st: _ExploreState, tab_name: str, new_df: pl.DataFrame) -> None:
    """Keep any existing `%py` namespace binding for *tab_name* in sync after reload."""
    if tab_name in st.py_ns:
        import pytae as _pt

        st.py_ns[tab_name] = _pt.DataFrame(new_df)
    if "df" in st.py_ns and tab_name == st.cmd_target_tab and "df" not in st.tab_frames:
        import pytae as _pt

        st.py_ns["df"] = _pt.DataFrame(new_df)


def _reload_one_tab(
    st: _ExploreState,
    target_t: str,
    *,
    keep_view: bool = False,
    save_current: bool = True,
    activate: bool = True,
    prefix: str = "Reloaded",
) -> str:
    """Reload one file-linked tab from disk and return a concise notice string."""
    src_p = st.tab_sources[target_t]
    src_o = dict(st.tab_source_opts.get(target_t, {}))
    old_r, old_c = st.tab_frames[target_t].shape
    fresh_df = _reload_source_df(src_p, src_o)

    saved_filters: dict[str, tuple[str, Any]] = {}
    saved_sorts: list[tuple[str, bool]] = []
    saved_fmt: dict[str, Any] | None = None
    saved_zoom: str | None = None
    saved_pin_col: int | None = None
    saved_pin_row: int | None = None
    saved_view: dict[str, Any] | None = None
    if keep_view:
        st.save_current_view()
        saved_filters = dict(st.tab_filters.get(target_t, {}))
        saved_sorts = list(st.tab_sorts.get(target_t, []))
        raw_fmt = st.tab_formats.get(target_t)
        if raw_fmt is not None:
            saved_fmt = {
                "comma": set(raw_fmt.get("comma", ())),
                "rate": dict(raw_fmt.get("rate", {})),
                "scale": dict(raw_fmt.get("scale", {})),
                "dec": dict(raw_fmt.get("dec", {})),
                "str": dict(raw_fmt.get("str", {})),
            }
        saved_zoom = st.tab_zoom.get(target_t)
        saved_pin_col = st.tab_pin_col.get(target_t)
        saved_pin_row = st.tab_pin_row.get(target_t)
        saved_view = dict(st.tab_views.get(target_t, {}))

    was_watched = target_t in st.tab_watched
    st.set_tab_df(
        target_t,
        fresh_df,
        source_path=src_p,
        source_opts=src_o,
        clear_formats=not keep_view,
        save_current=save_current,
        activate=activate,
        clear_selection=True,
    )
    if was_watched:
        st.tab_watched.add(target_t)
    _sync_py_ns_table(st, target_t, fresh_df)

    dropped_filters = 0
    if keep_view:
        cols_set = set(fresh_df.columns)
        kept_filters: dict[str, tuple[str, Any]] = {}
        for col_k, spec in saved_filters.items():
            if col_k not in cols_set:
                dropped_filters += 1
                continue
            try:
                _apply_quick_filters_and_sort(fresh_df, {col_k: spec}, [])
                kept_filters[col_k] = spec
            except Exception:
                dropped_filters += 1
        kept_sorts = [(c, desc) for c, desc in saved_sorts if c in cols_set]
        if kept_filters:
            st.tab_filters[target_t] = kept_filters
        if kept_sorts:
            st.tab_sorts[target_t] = kept_sorts
        if saved_fmt is not None:
            st.tab_formats[target_t] = {
                "comma": {c for c in saved_fmt["comma"] if c in cols_set},
                "rate": {c: v for c, v in saved_fmt["rate"].items() if c in cols_set},
                "scale": {c: v for c, v in saved_fmt["scale"].items() if c in cols_set},
                "dec": {c: v for c, v in saved_fmt["dec"].items() if c in cols_set},
                "str": {c: v for c, v in saved_fmt["str"].items() if c in cols_set},
            }
        if saved_zoom and saved_zoom in cols_set:
            st.tab_zoom[target_t] = saved_zoom
        if saved_pin_col is not None and saved_pin_col < len(fresh_df.columns):
            st.tab_pin_col[target_t] = saved_pin_col
        if saved_pin_row is not None and saved_pin_row < fresh_df.shape[0]:
            st.tab_pin_row[target_t] = saved_pin_row
        new_display = _apply_quick_filters_and_sort(fresh_df, kept_filters, kept_sorts) if (kept_filters or kept_sorts) else fresh_df
        max_r = max(0, new_display.shape[0] - 1)
        max_c = max(0, new_display.shape[1] - 1)
        clamped_view = {
            "display_df": new_display,
            "selected_row_idx": min(int(saved_view.get("selected_row_idx", 0)), max_r) if saved_view else 0,
            "row_offset": min(int(saved_view.get("row_offset", 0)), max_r) if saved_view else 0,
            "selected_col_idx": min(int(saved_view.get("selected_col_idx", 0)), max_c) if saved_view else 0,
            "col_offset": min(int(saved_view.get("col_offset", 0)), max_c) if saved_view else 0,
        }
        st.tab_views[target_t] = clamped_view
        if st.title == target_t:
            st.display_df = new_display
            st.selected_row_idx = clamped_view["selected_row_idx"]
            st.row_offset = clamped_view["row_offset"]
            st.selected_col_idx = clamped_view["selected_col_idx"]
            st.col_offset = clamped_view["col_offset"]

    new_r, new_c = fresh_df.shape
    dr = new_r - old_r
    dc = new_c - old_c
    keep_note = f", dropped {dropped_filters} filter(s)" if dropped_filters else ""
    return f"{prefix} '{target_t}' ({new_r:,}x{new_c}, {dr:+,}r/{dc:+,}c){keep_note}"


def _poll_watched_tabs(st: _ExploreState, *, throttle_sec: float = 1.0) -> None:
    """Auto-reload any watched file-linked tabs whose backing file changed on disk."""
    for wt in list(st.tab_watched):
        if wt not in st.tab_sources or wt not in st.tab_frames:
            st.tab_watched.discard(wt)
            continue
        if not st.is_source_stale(wt, throttle_sec=throttle_sec):
            continue
        try:
            st.notice_msg = _reload_one_tab(
                st,
                wt,
                keep_view=True,
                save_current=(st.title == wt),
                activate=(st.title == wt),
                prefix="Auto-reloaded",
            )
        except Exception as exc:
            st.notice_msg = f"Reload error: '{wt}' ({_err_line(exc)})"


def _exec_cmd_expr(st: _ExploreState, expr: str) -> None:
    """Execute one submitted command in the `:` Terminal (`:tables`, `:refresh`, `:reload`, `:watch`, `:drop_derived`, `@var`, `!shell`, `%py`, `%sql`, or Pytae CLI)."""
    flat_expr = _flatten_pipeline_cmd(expr)

    if flat_expr == ":tables":
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        linked = [(t, st.tab_sources[t]) for t in st.real_tabs if t in st.tab_sources]
        if linked:
            tbl_df = pl.DataFrame(
                {
                    "table": [t for t, _ in linked],
                    "file_path": [p for _, p in linked],
                }
            )
        else:
            tbl_df = _text_to_output_df("(no file-linked tables)", col_name="output")
        st.set_tab_df(_OUTPUT_TAB, tbl_df, cmd_label=":tables")
        return

    if flat_expr == ":refresh" or flat_expr.startswith(":refresh "):
        arg = flat_expr[len(":refresh") :].strip()
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        if arg == "*":
            targets = [t for t in st.tab_names if t in st.tab_frames]
            for t in targets:
                st.clear_tab_meta(t, include_formats=False, include_sources=False)
                fmt = st.tab_formats.get(t)
                if fmt is not None:
                    fmt["comma"].clear()
                    fmt["rate"].clear()
                    fmt["scale"].clear()
                    fmt["dec"].clear()
                    fmt["str"].clear()
            if st.title in st.tab_frames:
                st.activate_tab(st.title, restore_view=False, update_target=False, clear_selection=True)
            st.notice_msg = f"Reset all {len(st.real_tabs)} table(s) to original state"
            return
        if arg:
            target_t = arg
            if target_t not in st.tab_frames:
                raise ValueError(f"Unknown table '{target_t}'")
        else:
            target_t = st.title if st.title in st.tab_frames else st.cmd_target_tab
            if not target_t or target_t not in st.tab_frames:
                raise ValueError("No table to refresh")
        st.clear_tab_meta(target_t, include_formats=False, include_sources=False)
        fmt = st.tab_formats.get(target_t)
        if fmt is not None:
            fmt["comma"].clear()
            fmt["rate"].clear()
            fmt["scale"].clear()
            fmt["dec"].clear()
            fmt["str"].clear()
        if st.title == target_t:
            st.activate_tab(target_t, restore_view=False, update_target=False, clear_selection=True)
        st.notice_msg = f"Reset '{target_t}' to original state ({st.tab_frames[target_t].shape[0]:,} r)"
        return

    if flat_expr == ":drop_derived":
        derived_tabs = [t for t in st.real_tabs if t not in st.tab_sources]
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        for d_tab in derived_tabs:
            if d_tab in st.tab_names:
                st.tab_names.remove(d_tab)
            st.tab_frames.pop(d_tab, None)
            st.py_ns.pop(d_tab, None)
            st.clear_tab_meta(d_tab, include_formats=True, include_sources=True)
        st.tab_frames[_OUTPUT_TAB] = pl.DataFrame()
        st.clear_tab_meta(_OUTPUT_TAB, include_formats=True, include_sources=False)
        remaining = st.real_tabs
        if st.title not in st.tab_frames or st.title == _OUTPUT_TAB:
            if remaining:
                st.activate_tab(remaining[0], restore_view=True, update_target=True, clear_selection=True)
            else:
                st.last_source_tab = _OUTPUT_TAB
                st.cmd_target_tab = ""
                st.activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
                st.show_stats = False
        elif st.cmd_target_tab not in st.tab_frames:
            st.cmd_target_tab = st.title
        st.chunk = pl.DataFrame()
        _release_os_memory()
        if derived_tabs:
            st.notice_msg = f"Dropped {len(derived_tabs)} derived, cleared '>'"
        else:
            st.notice_msg = "No derived tables; cleared '>'"
        return

    if flat_expr == ":watch" or flat_expr.startswith(":watch "):
        arg = flat_expr[len(":watch") :].strip()
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        if arg == "off":
            n_off = len(st.tab_watched)
            st.tab_watched.clear()
            st.notice_msg = f"Stopped watching {n_off} table(s)" if n_off else "No tables watched"
            return
        if arg == "*":
            linked_tabs = [t for t in st.real_tabs if t in st.tab_sources]
            if not linked_tabs:
                st.notice_msg = "No file-linked tables to watch"
                return
            for t in linked_tabs:
                st.tab_watched.add(t)
                st.record_source_stat(t)
            st.notice_msg = f"Watching {len(linked_tabs)} table(s)"
            return
        if arg:
            target_t = arg
            if target_t == _OUTPUT_TAB or target_t not in st.tab_frames:
                raise ValueError(f"Unknown table '{target_t}'")
        else:
            target_t = st.title if st.title != _OUTPUT_TAB else st.cmd_target_tab
            if not target_t or target_t not in st.tab_frames:
                raise ValueError("No table to watch")
        if target_t not in st.tab_sources:
            raise ValueError(f"'{target_t}' is not linked to a file (use :tables to see file-linked tables)")
        if target_t in st.tab_watched:
            st.tab_watched.discard(target_t)
            st.notice_msg = f"Watch OFF for '{target_t}'"
        else:
            st.tab_watched.add(target_t)
            st.record_source_stat(target_t)
            st.notice_msg = f"Watch ON for '{target_t}'"
        return

    if flat_expr == ":reload" or flat_expr.startswith(":reload "):
        tokens = flat_expr[len(":reload") :].strip().split()
        keep_view = False
        name_tokens: list[str] = []
        for tok in tokens:
            if tok == "-keep":
                keep_view = True
            else:
                name_tokens.append(tok)
        if len(name_tokens) > 1:
            raise ValueError("Usage: :reload [tab|*] [-keep]")
        if name_tokens == ["*"]:
            linked_tabs = [t for t in st.real_tabs if t in st.tab_sources]
            if not st.cmd_history or st.cmd_history[-1] != expr:
                st.cmd_history.append(expr)
            if not linked_tabs:
                st.notice_msg = "No file-linked tables to reload"
                return
            dr_tot = 0
            dc_tot = 0
            for t in linked_tabs:
                old_r, old_c = st.tab_frames[t].shape
                _reload_one_tab(
                    st,
                    t,
                    keep_view=keep_view,
                    save_current=(st.title == t),
                    activate=(st.title == t),
                )
                new_r, new_c = st.tab_frames[t].shape
                dr_tot += new_r - old_r
                dc_tot += new_c - old_c
            st.notice_msg = f"Reloaded {len(linked_tabs)} ({dr_tot:+,}r/{dc_tot:+,}c)"
            return
        if name_tokens:
            target_t = name_tokens[0]
            if target_t == _OUTPUT_TAB or target_t not in st.tab_frames:
                raise ValueError(f"Unknown table '{target_t}'")
        else:
            target_t = st.title if st.title != _OUTPUT_TAB else st.cmd_target_tab
            if not target_t or target_t not in st.tab_frames:
                raise ValueError("No table to reload")
        if target_t not in st.tab_sources:
            raise ValueError(f"'{target_t}' is not linked to a file (use :tables to see file-linked tables)")
        msg = _reload_one_tab(st, target_t, keep_view=keep_view, save_current=True, activate=True)
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.notice_msg = msg
        return

    if flat_expr == ":rename" or flat_expr.startswith(":rename "):
        parts = flat_expr[len(":rename") :].strip().split()
        if len(parts) == 1:
            old_t = st.title if st.title != _OUTPUT_TAB else st.cmd_target_tab
            new_t = parts[0]
        elif len(parts) == 2:
            old_t, new_t = parts
        else:
            raise ValueError("Usage: :rename <old> <new>  (or :rename <new> for active table)")
        if not old_t or old_t == _OUTPUT_TAB or old_t not in st.tab_frames:
            raise ValueError(f"Unknown table '{old_t}'")
        if not new_t.isidentifier() or new_t == _OUTPUT_TAB:
            raise ValueError(f"Invalid table name '{new_t}' (use letters, digits, underscores)")
        if new_t == old_t:
            return
        if new_t in st.tab_frames:
            raise ValueError(f"Table '{new_t}' already exists")
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        idx_old = st.tab_names.index(old_t)
        st.tab_names[idx_old] = new_t
        tab_dicts: tuple[dict[str, Any], ...] = (
            st.tab_frames,
            st.tab_views,
            st.tab_filters,
            st.tab_sorts,
            st.tab_formats,
            st.tab_zoom,
            st.tab_pin_col,
            st.tab_pin_row,
            st.tab_cmds,
            st.tab_sources,
            st.tab_source_opts,
            st.tab_source_stats,
            st.tab_source_stat_checked,
            st.tab_source_stale,
        )
        for mapping in tab_dicts:
            if old_t in mapping:
                mapping[new_t] = mapping.pop(old_t)
        if old_t in st.py_ns:
            st.py_ns[new_t] = st.py_ns.pop(old_t)
        if old_t in st.tab_watched:
            st.tab_watched.discard(old_t)
            st.tab_watched.add(new_t)
        if st.title == old_t:
            st.title = new_t
        if st.last_source_tab == old_t:
            st.last_source_tab = new_t
        if st.cmd_target_tab == old_t:
            st.cmd_target_tab = new_t
        return

    if flat_expr == ":drop" or flat_expr.startswith(":drop "):
        raw_targets = flat_expr[len(":drop") :].replace(",", " ").split()
        if not raw_targets:
            if not st.title or st.title not in st.tab_frames:
                raise ValueError("No active table to drop")
            raw_targets = [st.title]
        seen_drop: list[str] = []
        for t_arg in raw_targets:
            if t_arg == _OUTPUT_TAB:
                if _OUTPUT_TAB not in seen_drop:
                    seen_drop.append(_OUTPUT_TAB)
                continue
            if t_arg not in st.tab_frames:
                raise ValueError(f"Unknown table '{t_arg}'")
            if t_arg not in seen_drop:
                seen_drop.append(t_arg)
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        for t_arg in seen_drop:
            if t_arg == _OUTPUT_TAB:
                st.tab_frames[_OUTPUT_TAB] = pl.DataFrame()
                st.clear_tab_meta(_OUTPUT_TAB, include_formats=True, include_sources=False)
            else:
                if t_arg in st.tab_names:
                    st.tab_names.remove(t_arg)
                st.tab_frames.pop(t_arg, None)
                st.py_ns.pop(t_arg, None)
                st.clear_tab_meta(t_arg, include_formats=True, include_sources=True)
        st.py_ns.pop("df", None)
        rem_real = st.real_tabs
        if st.title not in st.tab_names or (st.title == _OUTPUT_TAB and _OUTPUT_TAB in seen_drop and rem_real):
            if rem_real:
                next_t = st.cmd_target_tab if st.cmd_target_tab in rem_real else rem_real[0]
                st.activate_tab(next_t, restore_view=True, update_target=True, clear_selection=True)
            else:
                st.last_source_tab = _OUTPUT_TAB
                st.cmd_target_tab = ""
                st.activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
                st.show_stats = False
        else:
            st.active_tab_idx = st.tab_names.index(st.title)
            if st.cmd_target_tab not in rem_real:
                st.cmd_target_tab = rem_real[0] if rem_real else ""
            if st.last_source_tab not in rem_real:
                st.last_source_tab = rem_real[0] if rem_real else _OUTPUT_TAB
        st.chunk = pl.DataFrame()
        _release_os_memory()
        return

    if flat_expr == ":clear_vars":
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        keep_keys = {"pt", "pl", "__builtins__"} | set(st.tab_frames)
        for k_v in [k for k in list(st.py_ns) if k not in keep_keys]:
            st.py_ns.pop(k_v, None)
        _release_os_memory()
        return

    if flat_expr == ":help":
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.set_tab_df(_OUTPUT_TAB, _build_help_df(scope="terminal"), cmd_label=":help")
        return

    if flat_expr.startswith(":"):
        raise ValueError(
            f"Unknown command '{flat_expr}' "
            "(available: :tables, :reload [tab|*] [-keep], :refresh [tab|*], :watch [tab|*|off], :rename, :drop, :drop_derived, :clear_vars, :banner_color, :banner_text_color, :active_table_color, :output_color, :help, :q)"
        )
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
        sh_lines, sh_notice = _run_shell_cmd(flat_expr)
        if not sh_lines and not sh_notice:
            return
        sh_body = "\n".join(sh_lines) if sh_lines else sh_notice
        sh_df = _text_to_output_df(sh_body, col_name="output")
        st.set_tab_df(_OUTPUT_TAB, sh_df, cmd_label=flat_expr)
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

    src_df = st.tab_frames.get(st.cmd_target_tab, st.raw_df) if st.cmd_target_tab else st.raw_df
    assign_m = _TAB_ASSIGN_RE.match(flat_expr)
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
        if not st.real_tabs:
            raise ValueError("No table loaded yet — load one first, e.g. p = sample:penguins")
        t_name = _OUTPUT_TAB
        real_tab_map = {k: v for k, v in st.tab_frames.items() if k != _OUTPUT_TAB}
        new_df, status_text = _apply_view(
            src_df,
            expr,
            None,
            False,
            tables=real_tab_map or None,
            py_ns=st.py_ns,
        )
        cmd_label_val = flat_expr
    if not st.cmd_history or st.cmd_history[-1] != expr:
        st.cmd_history.append(expr)
    if new_df is None:
        t_name = _OUTPUT_TAB
        new_df = _text_to_output_df(status_text or "(ok)", cmd_hint=flat_expr, col_name="output")
        cmd_label_val = flat_expr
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
    elif key in ("enter", "\x04"):  # 2xEnter or Ctrl-D
        c_lines, cur_li, cur_ci = _cursor_line_col(st.cmd_buf, st.cmd_cursor)
        should_exec = (
            key == "\x04"
            or st.cmd_buf.strip() == ""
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
                    elif setting_key == "active_table_color":
                        st.active_table_color = None
                    else:
                        st.output_color = None
                    _save_banner_config(
                        st.banner_color,
                        st.banner_text_color,
                        st.active_table_color,
                        st.config_path,
                        st.output_color,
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
                    elif setting_key == "active_table_color":
                        st.active_table_color = parsed_c[0]
                    else:
                        st.output_color = parsed_c[0]
                    _save_banner_config(
                        st.banner_color,
                        st.banner_text_color,
                        st.active_table_color,
                        st.config_path,
                        st.output_color,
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
    elif key in ("left", "\x02"):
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
            st.cmd_buf, st.cmd_cursor, st.notice_msg = _complete_cmd_token(
                st.cmd_buf,
                st.cmd_cursor,
                comp_cols or list(st.raw_df.columns),
                st.tab_names,
                file_linked_tabs=list(st.tab_sources),
            )
    elif key == "\x19":  # Ctrl-Y: copy command buffer to clipboard
        if st.cmd_buf.strip() and copy_fn(_flatten_pipeline_cmd(st.cmd_buf)):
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


def handle_vars_key(st: _ExploreState, key: str) -> None:
    """Handle one keypress while focus is in the `Variables` pane (`Ctrl+l`)."""
    st.notice_msg = ""
    items = _collect_variables_items(
        st.tab_names,
        st.tab_frames,
        st.py_ns,
        file_linked=set(st.tab_sources),
        modified_tabs={t for t in st.real_tabs if st.is_view_modified(t)},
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
    elif key == ":":
        st.vars_mode = False
        st.cmd_mode = True
        st.cmd_pane_open = True
        st.grid_cursor_visible = False
    elif key == "\x0c":  # Ctrl-L again -> stay in Variables
        return
    elif key in ("up", "k"):
        if total > 0:
            st.vars_idx = max(0, st.vars_idx - 1)
    elif key in ("down", "j"):
        if total > 0:
            st.vars_idx = min(total - 1, st.vars_idx + 1)
    elif key in ("page_up", "u"):
        if total > 0:
            st.vars_idx = max(0, st.vars_idx - 5)
    elif key in ("page_down", "d"):
        if total > 0:
            st.vars_idx = min(total - 1, st.vars_idx + 5)
    elif key in ("home", "g"):
        st.vars_idx = 0
    elif key in ("end", "G"):
        st.vars_idx = max(0, total - 1)
    elif key == "enter" and total > 0:
        raw_name, item_kind, _, _, _, _ = items[st.vars_idx]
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
