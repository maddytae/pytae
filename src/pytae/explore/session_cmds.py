"""Session `:` command handlers (`:tables`, `:refresh`, `:reload`, `:rename`, `:drop`, `:drop_derived`, `:clear_vars`, `:help`)."""

from __future__ import annotations

import glob
import os
import re
from pathlib import Path
from typing import Any

import polars as pl

from .execution import _reload_source_df, _text_to_output_df
from .formatting import _apply_quick_filters_and_sort, _default_clipboard_copy
from .state import _ExploreState
from .terminal import _err_line, _release_os_memory
from .themes import _OUTPUT_TAB
from .ui import _build_help_df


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
    saved_hidden_cols: set[str] = set()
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
        saved_hidden_cols = set(st.tab_hidden_cols.get(target_t, ()))
        saved_view = dict(st.tab_views.get(target_t, {}))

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
        kept_hidden = {c for c in saved_hidden_cols if c in cols_set}
        if kept_hidden and len(kept_hidden) < len(fresh_df.columns):
            st.tab_hidden_cols[target_t] = kept_hidden
        else:
            kept_hidden = set()
        new_display = (
            _apply_quick_filters_and_sort(fresh_df, kept_filters, kept_sorts)
            if (kept_filters or kept_sorts)
            else fresh_df
        )
        if kept_hidden:
            new_display = new_display.select([c for c in new_display.columns if c not in kept_hidden])
        max_r = max(0, new_display.shape[0] - 1)
        max_c = max(0, new_display.shape[1] - 1)
        sel_r = min(int(saved_view.get("selected_row_idx", 0)), max_r) if saved_view else 0
        row_off = min(int(saved_view.get("row_offset", 0)), max_r) if saved_view else 0
        sel_c = min(int(saved_view.get("selected_col_idx", 0)), max_c) if saved_view else 0
        col_off = min(int(saved_view.get("col_offset", 0)), max_c) if saved_view else 0
        clamped_view: dict[str, Any] = {
            "display_df": new_display,
            "selected_row_idx": sel_r,
            "row_offset": row_off,
            "selected_col_idx": sel_c,
            "col_offset": col_off,
        }
        st.tab_views[target_t] = clamped_view
        if st.title == target_t:
            st.display_df = new_display
            st.selected_row_idx = sel_r
            st.row_offset = row_off
            st.selected_col_idx = sel_c
            st.col_offset = col_off

    new_r, new_c = fresh_df.shape
    dr = new_r - old_r
    dc = new_c - old_c
    keep_note = f", dropped {dropped_filters} filter(s)" if dropped_filters else ""
    return f"{prefix} '{target_t}' ({new_r:,}x{new_c}, {dr:+,}r/{dc:+,}c){keep_note}"


def _clear_tab_view_state(st: _ExploreState, name: str) -> None:
    st.clear_tab_meta(name, include_formats=False, include_sources=False)
    fmt = st.tab_formats.get(name)
    if fmt is not None:
        fmt["comma"].clear()
        fmt["rate"].clear()
        fmt["scale"].clear()
        fmt["dec"].clear()
        fmt["str"].clear()


_LOADABLE_EXTS = frozenset(
    {".csv", ".tsv", ".parquet", ".pq", ".ipc", ".feather", ".jsonl", ".ndjson", ".xlsx", ".xlsm", ".xls", ".sas7bdat"}
)


def _unique_tab_name(stem: str, existing: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_]+", "_", stem).strip("_")
    if not base:
        base = "tbl"
    elif base[0].isdigit():
        base = f"t_{base}"
    if base not in existing and base != _OUTPUT_TAB:
        return base
    idx = 2
    while f"{base}_{idx}" in existing:
        idx += 1
    return f"{base}_{idx}"


def _resolve_load_targets(raw_spec: str) -> list[Path]:
    expanded = os.path.expandvars(os.path.expanduser(raw_spec))
    p = Path(expanded)
    if p.is_dir():
        return sorted(
            f.resolve()
            for f in p.iterdir()
            if f.is_file() and f.suffix.lower() in _LOADABLE_EXTS
        )
    if any(ch in expanded for ch in "*?["):
        return sorted(
            Path(m).resolve()
            for m in glob.glob(expanded)
            if Path(m).is_file() and Path(m).suffix.lower() in _LOADABLE_EXTS
        )
    if p.is_file():
        return [p.resolve()]
    raise ValueError(f"No matching files or directory: '{raw_spec}'")


def _resolve_session_path(raw_spec: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw_spec.strip().strip("\"'")))
    if not expanded:
        raise ValueError("Usage: :save_session <path>  (auto-appends .pytae.json)")
    if not expanded.lower().endswith(".pytae.json"):
        expanded = f"{expanded}.pytae.json"
    return Path(expanded).resolve()


def _is_json_safe(val: Any) -> bool:
    if val is None or isinstance(val, (bool, int, float, str)):
        return True
    if isinstance(val, list):
        return all(_is_json_safe(x) for x in val)
    if isinstance(val, dict):
        return all(isinstance(k, str) and _is_json_safe(v) for k, v in val.items())
    return False


def _save_session_file(st: _ExploreState, raw_spec: str) -> str:
    import json

    dest = _resolve_session_path(raw_spec)
    tables_out: list[dict[str, Any]] = []
    for t_name in st.real_tabs:
        if t_name in st.tab_sources:
            tables_out.append(
                {
                    "name": t_name,
                    "path": st.tab_sources[t_name],
                    "opts": dict(st.tab_source_opts.get(t_name, {})),
                }
            )
    editors_out: list[dict[str, str]] = []
    for ed_name in st.real_tabs:
        ed_buf = st.tab_editors.get(ed_name)
        if ed_buf is not None and getattr(ed_buf, "path", None):
            editors_out.append({"name": ed_name, "path": str(ed_buf.path)})
    skip_keys = {"pt", "pl", "df", "__builtins__"} | set(st.tab_frames)
    vars_out: dict[str, Any] = {
        k: v
        for k, v in st.py_ns.items()
        if k not in skip_keys and not k.startswith("_") and _is_json_safe(v)
    }
    payload = {
        "version": 1,
        "tables": tables_out,
        "editors": editors_out,
        "vars": vars_out,
        "active_tab": st.title if st.title != _OUTPUT_TAB else "",
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, dest)
    from .themes import _record_recent_session

    _record_recent_session(dest, st.config_path)
    for b_st in st.tab_browsers.values():
        b_st.refresh()
    return f"Saved '{dest.name}' ({len(tables_out)} table(s), {len(editors_out)} editor(s), {len(vars_out)} var(s))"


def _load_session_file(st: _ExploreState, raw_spec: str | Path) -> str:
    import json

    from .editor import EditorBuffer, _empty_editor_frame

    src = Path(raw_spec).resolve() if isinstance(raw_spec, Path) else _resolve_session_path(raw_spec)
    if not src.is_file():
        raise ValueError(f"Session file not found: '{src}'")
    data = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid session file: '{src.name}'")

    n_tbl = 0
    n_ed = 0
    n_miss = 0
    for entry in data.get("tables", []) or []:
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        t_name = str(entry.get("name") or Path(str(entry["path"])).stem)
        t_path = str(entry["path"])
        t_opts = entry.get("opts") if isinstance(entry.get("opts"), dict) else {}
        try:
            loaded_df = _reload_source_df(t_path, t_opts)
        except Exception:
            n_miss += 1
            continue
        st.set_tab_df(
            t_name,
            loaded_df,
            source_path=t_path,
            source_opts=dict(t_opts),
            clear_formats=True,
            save_current=False,
            activate=False,
            clear_selection=True,
        )
        n_tbl += 1

    for entry in data.get("editors", []) or []:
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        ed_path = Path(str(entry["path"]))
        if not ed_path.is_file():
            n_miss += 1
            continue
        ed_name = str(entry.get("name") or ed_path.name)
        ed_buf = EditorBuffer.from_file(ed_path, name=ed_name)
        st.tab_frames[ed_buf.name] = _empty_editor_frame()
        st.tab_editors[ed_buf.name] = ed_buf
        st.add_real_tab(ed_buf.name)
        n_ed += 1

    vars_data = data.get("vars")
    n_vars = 0
    if isinstance(vars_data, dict):
        for k, v in vars_data.items():
            if isinstance(k, str) and not k.startswith("_") and _is_json_safe(v):
                st.py_ns[k] = v
                n_vars += 1

    act = str(data.get("active_tab") or "")
    if act and act in st.tab_frames:
        st.activate_tab(act, restore_view=False, update_target=(act in st.cycle_tabs), clear_selection=True)
    elif st.cycle_tabs:
        st.activate_tab(st.cycle_tabs[0], restore_view=False, update_target=True, clear_selection=True)
    st.cmd_mode = False
    st.vars_mode = False
    st.grid_cursor_visible = True
    from .themes import _record_recent_session

    _record_recent_session(src, st.config_path)
    miss_note = f", missing {n_miss}" if n_miss else ""
    return f"Loaded '{src.name}' ({n_tbl} table(s), {n_ed} editor(s), {n_vars} var(s){miss_note})"


def _exec_session_cmd(st: _ExploreState, expr: str, flat_expr: str) -> bool:
    """Handle `:` session commands; return True if handled, False to fall through."""
    if not flat_expr.startswith(":"):
        return False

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
        return True

    if flat_expr == ":refresh" or flat_expr.startswith(":refresh "):
        arg = flat_expr[len(":refresh") :].strip()
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        if arg == "*":
            for t in [t for t in st.tab_names if t in st.tab_frames]:
                snap = st.snapshot_view_state(t)
                _clear_tab_view_state(st, t)
                if st.snapshot_view_state(t) != snap:
                    st.push_undo(snap, t)
            if st.title in st.tab_frames:
                st.activate_tab(st.title, restore_view=False, update_target=False, clear_selection=True)
            n_tbls = len([t for t in st.real_tabs if t not in st.tab_browsers and t not in st.tab_editors])
            st.notice_msg = f"Reset all {n_tbls} table(s) to original state"
            return True
        if arg:
            target_t = arg
            if target_t not in st.tab_frames:
                raise ValueError(f"Unknown table '{target_t}'")
        else:
            target_t = st.title if st.title in st.tab_frames else st.cmd_target_tab
            if not target_t or target_t not in st.tab_frames:
                raise ValueError("No table to refresh")
        snap = st.snapshot_view_state(target_t)
        _clear_tab_view_state(st, target_t)
        if st.snapshot_view_state(target_t) != snap:
            st.push_undo(snap, target_t)
        if st.title == target_t:
            st.activate_tab(target_t, restore_view=False, update_target=False, clear_selection=True)
        st.notice_msg = f"Reset '{target_t}' to original state ({st.tab_frames[target_t].shape[0]:,} r)"
        return True

    if flat_expr == ":drop_derived":
        derived_tabs = [
            t
            for t in st.real_tabs
            if t not in st.tab_sources and t not in st.tab_editors and t not in st.tab_browsers
        ]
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
        return True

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
                return True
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
            return True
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
        return True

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
            return True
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
            st.tab_hidden_cols,
            st.tab_cmds,
            st.tab_sources,
            st.tab_source_opts,
            st.tab_undo,
            st.tab_editors,
            st.tab_browsers,
        )
        for mapping in tab_dicts:
            if old_t in mapping:
                mapping[new_t] = mapping.pop(old_t)
        if old_t in st.py_ns:
            st.py_ns[new_t] = st.py_ns.pop(old_t)
        if st.last_editor_tab == old_t:
            st.last_editor_tab = new_t
        if st.title == old_t:
            st.title = new_t
        if st.last_source_tab == old_t:
            st.last_source_tab = new_t
        if st.cmd_target_tab == old_t:
            st.cmd_target_tab = new_t
        return True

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
            if t_arg in st.tab_frames:
                if t_arg not in seen_drop:
                    seen_drop.append(t_arg)
                continue
            if t_arg == "tables":
                for t_k in [t for t in st.real_tabs if t not in st.tab_editors and t not in st.tab_browsers]:
                    if t_k not in seen_drop:
                        seen_drop.append(t_k)
                if _OUTPUT_TAB not in seen_drop:
                    seen_drop.append(_OUTPUT_TAB)
                continue
            if t_arg == "editors":
                for t_k in [t for t in st.real_tabs if t in st.tab_editors]:
                    if t_k not in seen_drop:
                        seen_drop.append(t_k)
                continue
            if t_arg == "*":
                for t_k in [t for t in st.real_tabs if t not in st.tab_browsers]:
                    if t_k not in seen_drop:
                        seen_drop.append(t_k)
                if _OUTPUT_TAB not in seen_drop:
                    seen_drop.append(_OUTPUT_TAB)
                continue
            raise ValueError(f"Unknown table '{t_arg}'")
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
        n_dropped = len([t for t in seen_drop if t != _OUTPUT_TAB])
        if raw_targets and any(t in ("tables", "editors", "*") for t in raw_targets):
            st.notice_msg = f"Dropped {n_dropped} tab(s)" if n_dropped else "No matching tabs to drop"
        st.py_ns.pop("df", None)
        rem_real = st.real_tabs
        rem_data = [t for t in rem_real if t not in st.tab_browsers]
        if st.title not in st.tab_names or (st.title == _OUTPUT_TAB and _OUTPUT_TAB in seen_drop and rem_real):
            if rem_data:
                next_t = st.cmd_target_tab if st.cmd_target_tab in rem_data else rem_data[0]
                st.activate_tab(next_t, restore_view=True, update_target=True, clear_selection=True)
            elif rem_real:
                st.last_source_tab = _OUTPUT_TAB
                st.cmd_target_tab = ""
                st.activate_tab(rem_real[0], restore_view=True, update_target=False, clear_selection=True)
                st.show_stats = False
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
        return True

    if flat_expr == ":clear_vars":
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        keep_keys = {"pt", "pl", "__builtins__"} | set(st.tab_frames)
        for k_v in [k for k in list(st.py_ns) if k not in keep_keys]:
            st.py_ns.pop(k_v, None)
        _release_os_memory()
        return True

    if flat_expr == ":load" or flat_expr.startswith(":load "):
        from pytae._cli_eval import _split_cli_tokens
        from pytae.cli_parsing import parse_reader_opts

        raw_arg = flat_expr[len(":load") :].strip()
        if not raw_arg:
            raise ValueError('Usage: :load <dir|glob|file> [-opts "..."]')
        tokens = _split_cli_tokens(raw_arg)
        if not tokens:
            raise ValueError('Usage: :load <dir|glob|file> [-opts "..."]')
        raw_spec = tokens[0].strip("\"'")
        read_opts: dict[str, Any] = {}
        i = 1
        while i < len(tokens):
            tok = tokens[i]
            if tok == "-opts" and i + 1 < len(tokens):
                g_opts, t_opts = parse_reader_opts(tokens[i + 1])
                read_opts.update(g_opts)
                for sub in t_opts.values():
                    read_opts.update(sub)
                i += 2
            else:
                raise ValueError(f"Unexpected argument '{tok}' (usage: :load <dir|glob|file> [-opts \"...\"])")
        targets = _resolve_load_targets(raw_spec)
        if not targets:
            raise ValueError(f"No supported tabular files found in '{raw_spec}'")
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        existing_names = set(st.tab_frames)
        loaded_tabs: list[str] = []
        failed = 0
        for fp in targets:
            try:
                loaded_df = _reload_source_df(str(fp), read_opts)
            except Exception:
                failed += 1
                continue
            tab_n = _unique_tab_name(fp.stem, existing_names)
            existing_names.add(tab_n)
            st.set_tab_df(
                tab_n,
                loaded_df,
                source_path=str(fp),
                source_opts=dict(read_opts),
                clear_formats=True,
                save_current=False,
                activate=False,
                clear_selection=True,
            )
            loaded_tabs.append(tab_n)
        if loaded_tabs:
            st.activate_tab(loaded_tabs[0], restore_view=False, update_target=True, clear_selection=True)
            fail_note = f", failed {failed}" if failed else ""
            st.notice_msg = f"Loaded {len(loaded_tabs)} file(s){fail_note}"
        else:
            st.notice_msg = f"Failed to load {failed} file(s)"
        return True

    if flat_expr == ":edit" or flat_expr.startswith(":edit "):
        from .editor import EditorBuffer, _empty_editor_frame

        raw_arg = flat_expr[len(":edit") :].strip().strip("\"'")
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        if not raw_arg:
            if st.last_editor_tab and st.last_editor_tab in st.tab_editors:
                st.activate_tab(st.last_editor_tab, restore_view=False, update_target=False, clear_selection=True)
                st.cmd_mode = False
                st.vars_mode = False
                st.grid_cursor_visible = True
                return True
            if st.tab_editors:
                first_ed = next(iter(st.tab_editors))
                st.activate_tab(first_ed, restore_view=False, update_target=False, clear_selection=True)
                st.cmd_mode = False
                st.vars_mode = False
                st.grid_cursor_visible = True
                return True
            ed_buf = EditorBuffer.new_scratch("scratch.py")
        elif raw_arg in st.tab_editors:
            st.activate_tab(raw_arg, restore_view=False, update_target=False, clear_selection=True)
            st.cmd_mode = False
            st.vars_mode = False
            st.grid_cursor_visible = True
            return True
        else:
            p = Path(os.path.expandvars(os.path.expanduser(raw_arg)))
            ed_name = p.name or "scratch.py"
            idx = 2
            orig_name = ed_name
            while ed_name in st.tab_frames and (
                ed_name not in st.tab_editors or st.tab_editors[ed_name].path != str(p.resolve())
            ):
                ed_name = f"{Path(orig_name).stem}_{idx}{Path(orig_name).suffix}"
                idx += 1
            ed_buf = EditorBuffer.from_file(p, name=ed_name)
            ed_buf.editing = True
        st.save_current_view()
        st.tab_frames[ed_buf.name] = _empty_editor_frame()
        st.tab_editors[ed_buf.name] = ed_buf
        st.add_real_tab(ed_buf.name)
        st.activate_tab(ed_buf.name, restore_view=False, update_target=False, clear_selection=True)
        st.cmd_mode = False
        st.vars_mode = False
        st.grid_cursor_visible = True
        return True

    if flat_expr == ":w" or flat_expr.startswith(":w "):
        raw_arg = flat_expr[len(":w") :].strip().strip("\"'")
        target_ed = st.title if st.title in st.tab_editors else st.last_editor_tab
        if not target_ed or target_ed not in st.tab_editors:
            raise ValueError("No open editor tab to save")
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        saved_p = st.tab_editors[target_ed].save(raw_arg or None)
        for b_st in st.tab_browsers.values():
            b_st.refresh()
        st.notice_msg = f"Saved '{Path(saved_p).name}'"
        return True

    if flat_expr == ":replace" or flat_expr.startswith(":replace "):
        from pytae._cli_eval import _split_cli_tokens

        raw_arg = flat_expr[len(":replace") :].strip()
        tokens = _split_cli_tokens(raw_arg) if raw_arg else []
        if len(tokens) != 2:
            raise ValueError("Usage: :replace <old> <new>  (quote strings with spaces)")
        old_s, new_s = tokens[0], tokens[1]
        if not old_s:
            raise ValueError("Search text cannot be empty")
        target_ed = st.title if st.title in st.tab_editors else st.last_editor_tab
        if not target_ed or target_ed not in st.tab_editors:
            raise ValueError("No open editor tab to replace in")
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        buf = st.tab_editors[target_ed]
        count = 0
        for idx_ln, ln in enumerate(buf.lines):
            hits = ln.count(old_s)
            if hits:
                buf.lines[idx_ln] = ln.replace(old_s, new_s)
                count += hits
        if count > 0:
            buf.dirty = True
            buf.clamp_cursor()
            st.notice_msg = f"Replaced {count} occurrence(s) in '{buf.name}'"
        else:
            st.notice_msg = f"No matches for '{old_s}' in '{buf.name}'"
        return True

    if flat_expr == ":y" or flat_expr.startswith(":y "):
        arg = flat_expr[len(":y") :].strip()
        target_ed = st.title if st.title in st.tab_editors else st.last_editor_tab
        if not target_ed or target_ed not in st.tab_editors:
            raise ValueError("No open editor tab to copy from")
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        buf = st.tab_editors[target_ed]
        n_lines = len(buf.lines)
        if not arg:
            text_out = buf.lines[buf.cursor_row]
            label = f"Copied line {buf.cursor_row + 1}"
        elif arg == "*":
            text_out = buf.text
            label = f"Copied all ({n_lines} line(s))"
        else:
            m_rng = re.match(r"^(\d+)(?:\s*-\s*(\d+))?$", arg)
            if m_rng is None:
                raise ValueError("Usage: :y [line | start-end | *]")
            a = int(m_rng.group(1))
            b = int(m_rng.group(2)) if m_rng.group(2) is not None else a
            if a > b:
                a, b = b, a
            lo = max(1, min(a, n_lines))
            hi = max(1, min(b, n_lines))
            text_out = "\n".join(buf.lines[lo - 1 : hi])
            label = f"Copied line {lo}" if lo == hi else f"Copied lines {lo}-{hi}"
        if _default_clipboard_copy(text_out):
            st.notice_msg = label
        else:
            st.notice_msg = "Clipboard unavailable"
        return True

    if flat_expr == ":run" or flat_expr.startswith(":run "):
        from .editor import EditorBuffer, run_editor_buffer

        arg = flat_expr[len(":run") :].strip().strip("\"'")
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        if not arg:
            if st.title in st.tab_editors:
                run_editor_buffer(st, st.tab_editors[st.title])
                return True
            raise ValueError("Usage: :run <tab|file.py|file.sql>")
        if arg in st.tab_editors:
            run_editor_buffer(st, st.tab_editors[arg])
            return True
        p = Path(os.path.expandvars(os.path.expanduser(arg)))
        if p.is_file():
            run_editor_buffer(st, EditorBuffer.from_file(p))
            return True
        raise ValueError(f"Unknown editor tab or file: '{arg}'")

    if flat_expr == ":browse":
        from .browser import BrowserState
        from .editor import _empty_editor_frame

        target_dir = Path.cwd().resolve()
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        b_name = "browse/"
        if b_name in st.tab_browsers:
            b_state = st.tab_browsers[b_name]
            b_state.root_dir = target_dir
            b_state.cwd = target_dir
            b_state.selected_idx = 0
            b_state.row_offset = 0
            b_state.refresh()
        else:
            b_state = BrowserState(name=b_name, cwd=target_dir, root_dir=target_dir)
            b_state.refresh()
            st.tab_frames[b_name] = _empty_editor_frame()
            st.tab_browsers[b_name] = b_state
            if b_name not in st.tab_names:
                st.tab_names.insert(0, b_name)
        st.save_current_view()
        st.activate_tab(b_name, restore_view=False, update_target=False, clear_selection=True)
        st.cmd_mode = False
        st.vars_mode = False
        st.grid_cursor_visible = True
        return True

    if flat_expr == ":pytae":
        from .themes import _save_terminal_mode

        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.shell_mode = False
        _save_terminal_mode(False, st.config_path)
        return True

    if flat_expr == ":sh":
        from .themes import _save_terminal_mode

        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.shell_mode = True
        _save_terminal_mode(True, st.config_path)
        return True

    if flat_expr == ":sessions":
        from .themes import _load_recent_sessions

        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        existing = [Path(p) for p in _load_recent_sessions(st.config_path) if Path(p).is_file()]
        if existing:
            sess_df = pl.DataFrame(
                {
                    "name": [p.name.removesuffix(".pytae.json") for p in existing],
                    "file_path": [str(p) for p in existing],
                }
            )
            st.set_tab_df(_OUTPUT_TAB, sess_df, cmd_label=":sessions")
            st.notice_msg = f"{len(existing)} recent session(s) from config (not a disk scan)"
        else:
            st.set_tab_df(
                _OUTPUT_TAB,
                _text_to_output_df(
                    "(no recent sessions tracked yet — :save_session / :load_session records up to 20 paths in ~/.pytae/config.json; does not scan disk)",
                    col_name="output",
                ),
                cmd_label=":sessions",
            )
        return True

    if flat_expr == ":save_session" or flat_expr.startswith(":save_session "):
        raw_arg = flat_expr[len(":save_session") :].strip()
        if not raw_arg:
            raise ValueError("Usage: :save_session <path>  (auto-appends .pytae.json)")
        msg = _save_session_file(st, raw_arg)
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.notice_msg = msg
        return True

    if flat_expr == ":load_session" or flat_expr.startswith(":load_session "):
        raw_arg = flat_expr[len(":load_session") :].strip()
        if not raw_arg:
            raise ValueError("Usage: :load_session <path>  (auto-appends .pytae.json)")
        msg = _load_session_file(st, raw_arg)
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.notice_msg = msg
        return True

    if flat_expr == ":help":
        if not st.cmd_history or st.cmd_history[-1] != expr:
            st.cmd_history.append(expr)
        st.set_tab_df(_OUTPUT_TAB, _build_help_df(scope="terminal"), cmd_label=":help")
        return True

    raise ValueError(
        f"Unknown command '{flat_expr}' "
        "(available: :tables, :load, :browse, :edit, :run, :w, :y [line|a-b|*], :replace <old> <new>, :sessions, :save_session, :load_session, :sh, :pytae, :reload [tab|*] [-keep], :refresh [tab|*], :rename, :drop, :drop_derived, :clear_vars, :banner_color, :banner_text_color, :active_color, :active_tab_color, :tab_banner_color, :help, :q)"
    )
