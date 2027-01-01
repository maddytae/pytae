"""Lightweight expandable tree folder browser tab (`:browse`) for `pytae -i`."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .editor import EditorBuffer, _empty_editor_frame
from .execution import _reload_source_df
from .formatting import _format_mem_size
from .terminal import _err_line
from .themes import _OUTPUT_TAB, _Theme

_EXCEL_EXTS = frozenset({".xlsx", ".xls", ".xlsm", ".xlsb"})
_DB_EXTS = frozenset({".sqlite", ".sqlite3", ".db", ".duckdb"})
_SKIP_DIRS = frozenset({".git", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
_TABULAR_EXTS = frozenset(
    {
        ".csv", ".tsv", ".dat", ".parquet", ".pq", ".ipc", ".feather",
        ".jsonl", ".ndjson", ".xlsx", ".xlsm", ".xls", ".xlsb", ".sas7bdat",
        ".sqlite", ".sqlite3", ".db", ".duckdb",
    }
)


def _is_binary_file(path: Path) -> bool:
    """Return True if the first 8 KB contains a NUL byte; raises OSError if unreadable."""
    with path.open("rb") as fh:
        return b"\x00" in fh.read(8192)


@dataclass
class BrowserState:
    """In-memory state for the `browse/` inline tree browser (jailed to `root_dir`)."""

    name: str
    cwd: Path
    root_dir: Path = field(default_factory=Path.cwd)
    selected_idx: int = 0
    row_offset: int = 0
    show_hidden: bool = False
    expanded: set[Path] = field(default_factory=set)
    # Live `/` recursive substring search
    filter_query: str = ""
    filter_mode: bool = False
    filter_root: Path | None = None
    _filter_cache: list[tuple[str, Path, bool, int, int]] = field(default_factory=list)
    # Inline expandable Excel workbooks & SQLite/DuckDB databases (resolved path -> cached sheet/table names)
    excel_expanded: dict[Path, list[str]] = field(default_factory=dict)
    db_expanded: dict[Path, list[str]] = field(default_factory=dict)
    # (label, path, is_dir, size, depth)  [size == -1 denotes an Excel sheet or DB table child row]
    entries: list[tuple[str, Path, bool, int, int]] = field(default_factory=list)

    def _walk_dir(
        self,
        folder: Path,
        depth: int,
        out: list[tuple[str, Path, bool, int, int]],
        ancestors: set[Path] | None = None,
    ) -> None:
        seen = set() if ancestors is None else ancestors
        try:
            folder_resolved = folder.resolve()
        except OSError:
            return
        if folder_resolved in seen:
            return
        seen = seen | {folder_resolved}
        dirs: list[tuple[str, Path]] = []
        files: list[tuple[str, Path, int]] = []
        try:
            for p in folder.iterdir():
                if not self.show_hidden and p.name.startswith("."):
                    continue
                try:
                    if p.is_dir():
                        dirs.append((p.name, p))
                    elif p.is_file():
                        sz = p.stat().st_size
                        files.append((p.name, p, sz))
                except OSError:
                    continue
        except OSError:
            return
        dirs.sort(key=lambda t: t[0].lower())
        files.sort(key=lambda t: t[0].lower())
        for name, p in dirs:
            try:
                resolved = p.resolve()
            except OSError:
                continue
            is_exp = resolved in self.expanded
            marker = "▾" if is_exp else "▸"
            out.append((f"{marker} {name}/", p, True, 0, depth))
            if is_exp and resolved not in seen:
                self._walk_dir(resolved, depth + 1, out, seen)
        for name, p, sz in files:
            ext_l = p.suffix.lower()
            if ext_l in _EXCEL_EXTS:
                try:
                    f_res = p.resolve()
                except OSError:
                    f_res = p
                if f_res in self.excel_expanded:
                    out.append((f"▾ {name}", p, False, sz, depth))
                    for sh_name in self.excel_expanded[f_res]:
                        out.append((f"  {sh_name}", p, False, -1, depth + 1))
                else:
                    out.append((f"▸ {name}", p, False, sz, depth))
            elif ext_l in _DB_EXTS:
                try:
                    f_res = p.resolve()
                except OSError:
                    f_res = p
                if f_res in self.db_expanded:
                    out.append((f"▾ {name}", p, False, sz, depth))
                    for tbl_name in self.db_expanded[f_res]:
                        out.append((f"  {tbl_name}", p, False, -1, depth + 1))
                else:
                    out.append((f"▸ {name}", p, False, sz, depth))
            else:
                out.append((f"  {name}", p, False, sz, depth))

    def _build_filter_cache(self, base: Path, *, limit: int = 5_000) -> list[tuple[str, Path, bool, int, int]]:
        import os

        skip_dirs = _SKIP_DIRS
        results: list[tuple[str, Path, bool, int, int]] = []
        base_r = base.resolve()
        for cur_dir, dir_names, file_names in os.walk(base_r, followlinks=False):
            dir_names[:] = sorted(
                d
                for d in dir_names
                if d not in skip_dirs and (self.show_hidden or not d.startswith("."))
            )
            cur_p = Path(cur_dir)
            for fn in sorted(file_names, key=str.lower):
                if not self.show_hidden and fn.startswith("."):
                    continue
                fp = cur_p / fn
                try:
                    sz = fp.stat().st_size
                except OSError:
                    sz = 0
                try:
                    rel = fp.relative_to(base_r).as_posix()
                except ValueError:
                    rel = fn
                results.append((f"  {rel}", fp, False, sz, 0))
                if len(results) >= limit:
                    return results
        return results

    def refresh(self) -> None:
        prev_path: Path | None = None
        if 0 <= self.selected_idx < len(self.entries):
            try:
                prev_path = self.entries[self.selected_idx][1].resolve()
            except OSError:
                prev_path = self.entries[self.selected_idx][1]
        if self.filter_query and self.filter_root is not None:
            if not self._filter_cache:
                self._filter_cache = self._build_filter_cache(self.filter_root)
            q_low = self.filter_query.lower()
            items = [it for it in self._filter_cache if q_low in it[0].lower()]
        else:
            items = []
            self._walk_dir(self.root_dir.resolve(), 0, items)
        self.entries = items
        if not self.entries:
            self.selected_idx = 0
            self.row_offset = 0
            return
        if prev_path is not None:
            for i, (_, ep, _, _, _) in enumerate(self.entries):
                try:
                    cand = ep.resolve()
                except OSError:
                    cand = ep
                if cand == prev_path:
                    self.selected_idx = i
                    return
        self.selected_idx = max(0, min(self.selected_idx, len(self.entries) - 1))


def render_browser_viewport(
    b: BrowserState,
    term_w: int,
    avail_rows: int,
    theme: _Theme,
    *,
    focused: bool,
) -> list[str]:
    """Render visible tree entries (with inline expanded Excel sheets), header, and size column."""
    if not b.entries and not b.filter_query:
        b.refresh()
    total = len(b.entries)
    body_rows = max(1, avail_rows - 2)

    if b.selected_idx < b.row_offset:
        b.row_offset = b.selected_idx
    elif b.selected_idx >= b.row_offset + body_rows:
        b.row_offset = b.selected_idx - body_rows + 1
    b.row_offset = max(0, min(b.row_offset, max(0, total - body_rows)))

    hdr_dir = b.filter_root if (b.filter_query or b.filter_mode) and b.filter_root is not None else b.root_dir
    if b.filter_mode:
        header = f" [/{b.filter_query}_]  {hdr_dir}"[: term_w - 1]
    elif b.filter_query:
        header = f" [/{b.filter_query}] ({total})  {hdr_dir}"[: term_w - 1]
    else:
        header = f" {b.root_dir}"[: term_w - 1]
    out: list[str] = [
        f"\x1b[2K{theme.header}{header.ljust(term_w - 1)}\x1b[0m",
        f"\x1b[2K{theme.rule}{'─' * term_w}\x1b[0m",
    ]
    # Size name and tag columns tightly to content instead of pushing sizes to the far edge.
    tags = [
        "dir"
        if d
        else (("table" if ep.suffix.lower() in _DB_EXTS else "sheet") if sz == -1 else _format_mem_size(sz))
        for _, ep, d, sz, _ in b.entries
    ]
    tag_w = max((len(t) for t in tags), default=3)
    max_name_w = max((1 + 2 * depth + len(lbl) for lbl, _, _, _, depth in b.entries), default=12)
    name_col_w = max(12, min(max_name_w, term_w - tag_w - 6))
    for i in range(body_rows):
        idx = b.row_offset + i
        if idx >= total:
            out.append("\x1b[2K")
            continue
        label, _path, is_dir, _size, depth = b.entries[idx]
        tag = tags[idx]
        indent = "  " * depth
        left = f" {indent}{label}"[:name_col_w].ljust(name_col_w)
        line = f"{left}   {tag.rjust(tag_w)} "[: term_w - 1]
        if focused and idx == b.selected_idx:
            out.append(f"\x1b[2K{theme.block_sel}{line}\x1b[0m")
        elif is_dir:
            out.append(f"\x1b[2K{theme.header}{line}\x1b[0m")
        else:
            out.append(f"\x1b[2K{line}")
    return out


def _list_excel_sheets(path: Path) -> list[str]:
    """Return sheet names for an Excel workbook, or ``[]`` on error."""
    try:
        from pytae.readers import ExcelReader

        return ExcelReader(path).sheet_names()
    except Exception:
        return []


def _list_db_tables(path: Path) -> tuple[list[str], str]:
    """Return ``(table_and_view_names, err_msg)`` for a SQLite or DuckDB database file (read-only)."""
    ext = path.suffix.lower()
    if ext == ".duckdb":
        try:
            import duckdb
        except ImportError:
            return [], "Install duckdb ('pip install duckdb') to browse .duckdb files"
        try:
            con = duckdb.connect(str(path), read_only=True)
            try:
                rows = con.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'main' ORDER BY table_name"
                ).fetchall()
                return [str(r[0]) for r in rows], ""
            finally:
                con.close()
        except Exception as exc:
            return [], _err_line(exc)
    import sqlite3

    try:
        con_s = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = con_s.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            return [str(r[0]) for r in rows], ""
        finally:
            con_s.close()
    except Exception as exc:
        return [], _err_line(exc)


def _open_selected_entry(
    st: Any,
    b: BrowserState,
    *,
    forced_target: Path | None = None,
    forced_sheet: str | None = None,
) -> None:
    if forced_target is not None:
        target = forced_target
        is_dir = False
    else:
        if not b.entries:
            return
        cur_lbl, target, is_dir, cur_sz, _ = b.entries[b.selected_idx]
        if not is_dir and cur_sz == -1 and forced_sheet is None:
            forced_sheet = cur_lbl.strip()
    if is_dir:
        resolved = target.resolve()
        if resolved in b.expanded:
            b.expanded.discard(resolved)
        else:
            b.expanded.add(resolved)
        b.refresh()
        return
    resolved_path = target.resolve()
    resolved_str = str(resolved_path)
    # Auto-load *.pytae.json session files on Enter.
    if target.name.lower().endswith(".pytae.json"):
        from .session_cmds import _load_session_file

        try:
            st.notice_msg = _load_session_file(st, resolved_path)
        except Exception as exc:
            st.notice_msg = f"Session error: {_err_line(exc)}"
        return
    # Reuse already-open editor tab instead of creating a duplicate or clobbering unsaved edits.
    for ed_k, ed_v in st.tab_editors.items():
        if ed_v.path == resolved_str:
            st.activate_tab(ed_k, restore_view=True, update_target=False, clear_selection=True)
            st.cmd_mode = False
            st.vars_mode = False
            st.grid_cursor_visible = True
            return
    ext = target.suffix.lower()
    # Expand/collapse multi-sheet Excel workbooks inline like folders.
    if ext in _EXCEL_EXTS and forced_sheet is None:
        if resolved_path in b.excel_expanded:
            b.excel_expanded.pop(resolved_path, None)
            b.refresh()
            return
        sheets = _list_excel_sheets(resolved_path)
        if len(sheets) > 1:
            b.excel_expanded[resolved_path] = sheets
            b.refresh()
            return
    # Expand/collapse SQLite / DuckDB database files inline like folders.
    if ext in _DB_EXTS and forced_sheet is None:
        if resolved_path in b.db_expanded:
            b.db_expanded.pop(resolved_path, None)
            b.refresh()
            return
        tables, db_err = _list_db_tables(resolved_path)
        if db_err:
            st.notice_msg = f"Cannot open '{target.name}': {db_err}"
            return
        if not tables:
            st.notice_msg = f"No tables or views in '{target.name}'"
            return
        if len(tables) == 1:
            forced_sheet = tables[0]
        else:
            b.db_expanded[resolved_path] = tables
            b.refresh()
            return
    # Check if this file is already open as a table tab.
    existing_tbl: str | None = None
    for t_k, src_p in st.tab_sources.items():
        if src_p and not src_p.startswith("sample:") and "://" not in src_p:
            try:
                if Path(src_p).resolve() == resolved_path:
                    opt_key = "db_table" if ext in _DB_EXTS else "sheet_name"
                    if forced_sheet is None or st.tab_source_opts.get(t_k, {}).get(opt_key) == forced_sheet:
                        existing_tbl = t_k
                        break
            except OSError:
                continue
    fallback_notice = ""
    preview_only = False
    file_size = 0
    try:
        file_size = target.stat().st_size
    except OSError:
        pass
    if ext in _TABULAR_EXTS:
        import re

        df = None
        source_opts: dict[str, Any] = {}
        if forced_sheet is not None:
            source_opts["db_table" if ext in _DB_EXTS else "sheet_name"] = forced_sheet
        import threading
        import time

        from .execution import _poll_ctrl_c

        load_res: dict[str, Any] = {}

        def _worker() -> None:
            try:
                load_res["df"] = _reload_source_df(str(target.resolve()), source_opts or None)
            except Exception as exc_w:
                load_res["exc"] = exc_w

        import signal

        wt = threading.Thread(target=_worker, daemon=True)
        wt.start()
        start_t = time.monotonic()
        last_sec = -1
        cancelled = False
        prev_sigint: Any = None
        installed_sigint = False

        if st.is_tty_input:
            def _on_sigint(_signum: int, _frame: Any) -> None:
                nonlocal cancelled
                cancelled = True

            try:
                prev_sigint = signal.getsignal(signal.SIGINT)
                signal.signal(signal.SIGINT, _on_sigint)
                installed_sigint = True
            except (ValueError, OSError):
                pass

        try:
            while wt.is_alive() and not cancelled:
                try:
                    if st.is_tty_input and _poll_ctrl_c():
                        cancelled = True
                        break
                    elapsed = time.monotonic() - start_t
                    if st.render_cb is not None and elapsed >= 0.2:
                        cur_sec = int(elapsed)
                        if cur_sec != last_sec:
                            last_sec = cur_sec
                            st.notice_msg = (
                                f"Opening {target.name}... {cur_sec}s (Ctrl+c to preview)"
                                if cur_sec >= 1
                                else f"Opening {target.name}..."
                            )
                            st.render_cb()
                    wt.join(timeout=0.05)
                except KeyboardInterrupt:
                    cancelled = True
                    break
        finally:
            if installed_sigint:
                try:
                    signal.signal(signal.SIGINT, prev_sigint)
                except (ValueError, OSError):
                    pass
        if cancelled:
            preview_only = True
            fallback_notice = f"Preview: first 500 lines of {_format_mem_size(file_size)} (cancelled table load)"
        elif "exc" in load_res:
            load_exc = load_res["exc"]
            try:
                is_bin = _is_binary_file(target)
            except OSError as read_exc:
                st.notice_msg = f"Read error: '{target.name}' ({_err_line(read_exc)})"
                return
            if is_bin:
                from .execution import _text_to_output_df

                sz = _format_mem_size(file_size) if file_size else "?"
                msg = f"Cannot open '{target.name}' ({sz}): {_err_line(load_exc)}"
                st.set_tab_df(_OUTPUT_TAB, _text_to_output_df(msg, col_name="output"), cmd_label=target.name)
                st.notice_msg = msg
                return
            if file_size > 2 * 1024 * 1024:
                preview_only = True
                fallback_notice = f"Preview: first 500 lines of {_format_mem_size(file_size)} ({_err_line(load_exc)})"
            else:
                fallback_notice = f"Opened as text ({_err_line(load_exc)})"
        else:
            df = load_res.get("df")
            st.notice_msg = ""
        if df is not None:
            if existing_tbl is not None:
                tab_n = existing_tbl
            else:
                raw_stem = f"{target.stem}_{forced_sheet}" if forced_sheet else target.stem
                base = re.sub(r"[^A-Za-z0-9_]+", "_", raw_stem).strip("_") or "tbl"
                if base[0].isdigit():
                    base = f"t_{base}"
                tab_n = base
                idx = 2
                while tab_n in st.tab_frames or tab_n == _OUTPUT_TAB:
                    tab_n = f"{base}_{idx}"
                    idx += 1
            st.set_tab_df(
                tab_n,
                df,
                source_path=resolved_str,
                source_opts=source_opts,
                clear_formats=True,
                save_current=True,
                activate=True,
                clear_selection=True,
            )
            st.grid_cursor_visible = True
            return
    if not preview_only:
        try:
            is_bin = _is_binary_file(target)
        except OSError as read_exc:
            st.notice_msg = f"Read error: '{target.name}' ({_err_line(read_exc)})"
            return
        if is_bin:
            from .execution import _text_to_output_df

            sz = _format_mem_size(file_size) if file_size else "?"
            msg = f"Binary file: '{target.name}' ({sz}) — cannot open as table or text."
            st.set_tab_df(_OUTPUT_TAB, _text_to_output_df(msg, col_name="output"), cmd_label=target.name)
            st.notice_msg = msg
            return
        if file_size > 2 * 1024 * 1024:
            preview_only = True
            fallback_notice = f"Preview: first 500 lines of {_format_mem_size(file_size)} (large text file)"
    ed_name = target.name
    idx = 2
    while ed_name in st.tab_frames and (
        ed_name not in st.tab_editors or st.tab_editors[ed_name].path != str(target.resolve())
    ):
        ed_name = f"{target.stem}_{idx}{target.suffix}"
        idx += 1
    if preview_only:
        preview_lines: list[str] = []
        try:
            with target.open("r", encoding="utf-8", errors="replace") as fh:
                for _ in range(500):
                    ln = fh.readline()
                    if not ln:
                        break
                    preview_lines.append(ln.replace("\x00", "").rstrip("\r\n"))
        except OSError as exc:
            st.notice_msg = f"Read error: {_err_line(exc)}"
            return
        ed_buf = EditorBuffer(name=ed_name, path=None, lines=preview_lines or [""], lang="text")
    else:
        ed_buf = EditorBuffer.from_file(target, name=ed_name)
    st.tab_frames[ed_buf.name] = _empty_editor_frame()
    st.tab_editors[ed_buf.name] = ed_buf
    st.add_real_tab(ed_buf.name)
    st.activate_tab(ed_buf.name, restore_view=False, update_target=False, clear_selection=True)
    if fallback_notice:
        st.notice_msg = fallback_notice
    st.cmd_mode = False
    st.vars_mode = False
    st.grid_cursor_visible = True


def toggle_browse_tab(st: Any) -> None:
    """Focus `browse/` and stay there (re-opening `browse/` at index 0 if closed)."""
    b_name = "browse/"
    if b_name not in st.tab_browsers:
        target_dir = Path.cwd().resolve()
        b_state = BrowserState(name=b_name, cwd=target_dir, root_dir=target_dir)
        b_state.refresh()
        st.tab_frames[b_name] = _empty_editor_frame()
        st.tab_browsers[b_name] = b_state
        if b_name not in st.tab_names:
            st.tab_names.insert(0, b_name)
    if st.title != b_name:
        st.save_current_view()
        st.last_source_tab = st.title
        st.activate_tab(b_name, restore_view=True, update_target=False, clear_selection=True)
    st.cmd_mode = False
    st.vars_mode = False
    st.grid_cursor_visible = True


def handle_browser_key(st: Any, b: BrowserState, key: str, visible_rows: int) -> bool:
    """Handle one keypress while the `browse/` tree browser tab is focused. Returns True to exit."""
    st.notice_msg = ""
    if b.filter_mode:
        if key == "enter":
            b.filter_mode = False
        elif key == "esc":
            b.filter_mode = False
            b.filter_query = ""
            b.filter_root = None
            b._filter_cache = []
            b.refresh()
        elif key in ("backspace", "\x7f", "\b"):
            b.filter_query = b.filter_query[:-1]
            b.refresh()
        elif len(key) == 1 and key.isprintable():
            b.filter_query += key
            b.refresh()
        return False
    if st.quit_confirm:
        st.quit_confirm = False
        if key in ("q", "Q"):
            return True
        return False
    total = len(b.entries)
    body_rows = max(1, visible_rows - 2)
    if key in ("down", "j"):
        if total > 0:
            b.selected_idx = min(total - 1, b.selected_idx + 1)
    elif key in ("up", "k"):
        b.selected_idx = max(0, b.selected_idx - 1)
    elif key in ("page_down", "D"):
        if total > 0:
            b.selected_idx = min(total - 1, b.selected_idx + body_rows)
    elif key in ("page_up", "U"):
        b.selected_idx = max(0, b.selected_idx - body_rows)
    elif key == "home":
        b.selected_idx = 0
    elif key == "end" and total > 0:
        b.selected_idx = total - 1
    elif key in ("backspace", "h", "left"):
        if b.entries:
            _, cur_p, is_dir, cur_sz, _ = b.entries[b.selected_idx]
            resolved = cur_p.resolve()
            if is_dir and resolved in b.expanded:
                b.expanded.discard(resolved)
                b.refresh()
            elif not is_dir and cur_sz != -1 and resolved in b.excel_expanded:
                b.excel_expanded.pop(resolved, None)
                b.refresh()
            elif not is_dir and cur_sz != -1 and resolved in b.db_expanded:
                b.db_expanded.pop(resolved, None)
                b.refresh()
            elif not is_dir and cur_sz == -1:
                for i, (_, ep, ed, esz, _) in enumerate(b.entries):
                    if not ed and esz != -1 and ep.resolve() == resolved:
                        b.selected_idx = i
                        break
            else:
                parent = resolved.parent
                if parent != b.root_dir.resolve() and (parent == b.root_dir.resolve() or b.root_dir.resolve() in parent.parents):
                    for i, (_, ep, _, _, _) in enumerate(b.entries):
                        if ep.resolve() == parent:
                            b.selected_idx = i
                            break
    elif key == "a":
        if b.entries:
            _, cur_p, is_dir, cur_sz, _ = b.entries[b.selected_idx]
            if not is_dir and cur_sz != -1 and cur_p.suffix.lower() in _EXCEL_EXTS:
                wb_res = cur_p.resolve()
                sheets = b.excel_expanded.get(wb_res) or _list_excel_sheets(wb_res)
                for sh_name in sheets:
                    _open_selected_entry(st, b, forced_target=wb_res, forced_sheet=sh_name)
            elif not is_dir and cur_sz != -1 and cur_p.suffix.lower() in _DB_EXTS:
                db_res = cur_p.resolve()
                tables = b.db_expanded.get(db_res)
                if tables is None:
                    tables, db_err = _list_db_tables(db_res)
                    if db_err:
                        st.notice_msg = f"Cannot open '{cur_p.name}': {db_err}"
                        return False
                for tbl_name in tables:
                    _open_selected_entry(st, b, forced_target=db_res, forced_sheet=tbl_name)
    elif key == "E":
        added = 0
        for _, cur_p, is_dir, _, _ in list(b.entries):
            if not is_dir or cur_p.name in _SKIP_DIRS:
                continue
            try:
                resolved = cur_p.resolve()
            except OSError:
                continue
            if resolved not in b.expanded:
                b.expanded.add(resolved)
                added += 1
        if added:
            b.refresh()
            st.notice_msg = f"Expanded {added} folder(s) (0 to collapse all)"
        else:
            st.notice_msg = "No collapsed folders visible"
    elif key == "0":
        b.expanded.clear()
        b.excel_expanded.clear()
        b.db_expanded.clear()
        b.selected_idx = 0
        b.row_offset = 0
        b.refresh()
    elif key == "\x18":  # Ctrl-X: close browse/ tab
        if b.name in st.tab_names:
            st.tab_names.remove(b.name)
        st.tab_frames.pop(b.name, None)
        st.clear_tab_meta(b.name, include_formats=True, include_sources=True)
        rem_real = st.real_tabs
        rem_data = [t for t in rem_real if t not in st.tab_browsers]
        if rem_data:
            next_t = st.cmd_target_tab if st.cmd_target_tab in rem_data else rem_data[0]
            st.activate_tab(next_t, restore_view=True, update_target=True, clear_selection=True)
        else:
            st.activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
    elif key == ".":
        b.show_hidden = not b.show_hidden
        b.refresh()
    elif key in ("enter", "right", "l"):
        _open_selected_entry(st, b)
    elif key == "/":
        if b.entries and b.entries[b.selected_idx][2]:
            try:
                b.filter_root = b.entries[b.selected_idx][1].resolve()
            except OSError:
                b.filter_root = b.root_dir.resolve()
        else:
            b.filter_root = b.root_dir.resolve()
        b._filter_cache = b._build_filter_cache(b.filter_root)
        b.filter_mode = True
    elif key == "esc":
        if b.filter_query:
            b.filter_query = ""
            b.filter_root = None
            b._filter_cache = []
            b.refresh()
        elif st.cmd_pane_open:
            st.cmd_pane_open = False
            st.cmd_mode = False
            st.vars_mode = False
    elif key == ":":
        st.cmd_mode = True
        st.cmd_pane_open = True
        st.vars_mode = False
        st.grid_cursor_visible = False
    elif key == "?":
        from .ui import _build_help_df

        st.set_tab_df(_OUTPUT_TAB, _build_help_df(scope="table"), cmd_label="?", clear_selection=True)
    elif key in ("q", "Q"):
        st.quit_confirm = True
        st.notice_msg = "Press q again to exit (any other key to cancel)"
    return False
