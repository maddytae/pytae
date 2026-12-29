"""Entrypoint and event loop for the terminal-native interactive data explorer (`pytae -i`)."""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl

from .browser import BrowserState, handle_browser_key, toggle_browse_tab
from .cmd_handlers import handle_cmd_key, handle_submode_key, handle_vars_key
from .editor import handle_editor_key
from .execution import _extract_polars
from .formatting import _default_clipboard_copy
from .render import render_frame
from .state import _ExploreState
from .table_handlers import handle_table_key
from .terminal import _decode_escape_seq, _has_terminal_input, _open_terminal_reader, _release_os_memory
from .themes import (
    _EXCEL_MAX_ROWS,
    _OUTPUT_TAB,
    _default_config_path,
    _default_history_path,
    _load_banner_config,
    _load_cmd_history,
    _load_terminal_mode,
    _save_cmd_history,
)

__all__ = ["_decode_escape_seq", "_release_os_memory", "explore_dataframe"]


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
    config_path: Path | None = None,
    table_sources: dict[str, str] | None = None,
    table_source_opts: dict[str, dict[str, Any]] | None = None,
    start_in_cmd: bool = False,
    shell_mode: bool | None = None,
    consume_input: bool = False,
) -> None:
    """Launch full-screen alternate-screen interactive terminal data explorer (`pytae -i`)."""
    tab_names: list[str] = []
    tab_frames: dict[str, pl.DataFrame] = {}

    if df is None:
        if not allow_empty:
            output_fn("pytae explore: no data to explore.")
            return
        active_tab_idx = 0
        raw_df = pl.DataFrame()
        title = "empty"
    else:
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

    # Fallback to static head preview when stdin/stdout is not an interactive TTY
    if input_fn is None and (not sys.stdout.isatty() or not sys.stdin.isatty()):
        if not tab_names:
            output_fn("pytae -i: interactive terminal required.")
            return
        output_fn(f"--- {title} ({raw_rows:,} rows x {total_cols} cols) ---")
        output_fn(str(raw_df.head(50)))
        return

    # Always keep the dedicated `>` output tab pinned at the far right
    if _OUTPUT_TAB not in tab_frames:
        tab_frames[_OUTPUT_TAB] = pl.DataFrame()
    if _OUTPUT_TAB not in tab_names:
        tab_names.append(_OUTPUT_TAB)
    if title == "empty":
        title = _OUTPUT_TAB
        active_tab_idx = tab_names.index(_OUTPUT_TAB)

    real_tab_names = [t for t in tab_names if t != _OUTPUT_TAB]
    resolved_hist_path = (
        history_path if history_path is not None else (_default_history_path() if input_fn is None else None)
    )
    resolved_config_path = (
        config_path if config_path is not None else (_default_config_path() if input_fn is None else None)
    )
    cmd_history = _load_cmd_history(resolved_hist_path)
    (
        initial_banner_color,
        initial_banner_text_color,
        initial_active_color,
        initial_active_tab_color,
        initial_tab_banner_color,
    ) = _load_banner_config(
        resolved_config_path
    )
    initial_hist_len = len(cmd_history)
    cmd_mode = start_in_cmd or (not real_tab_names)
    last_source_tab = real_tab_names[0] if real_tab_names else _OUTPUT_TAB

    resolved_shell_mode = (
        shell_mode if shell_mode is not None else _load_terminal_mode(resolved_config_path)
    )
    st = _ExploreState(
        tab_names=tab_names,
        tab_frames=tab_frames,
        title=title,
        active_tab_idx=active_tab_idx,
        raw_df=raw_df,
        display_df=raw_df,
        last_source_tab=last_source_tab,
        cmd_target_tab=last_source_tab if real_tab_names else "",
        cmd_mode=cmd_mode,
        cmd_pane_open=cmd_mode,
        cmd_history=cmd_history,
        tab_sources=dict(table_sources) if table_sources else {},
        tab_source_opts={k: dict(v) for k, v in table_source_opts.items()} if table_source_opts else {},
        notice_msg="",
        banner_color=initial_banner_color,
        banner_text_color=initial_banner_text_color,
        active_color=initial_active_color,
        active_tab_color=initial_active_tab_color,
        tab_banner_color=initial_tab_banner_color,
        config_path=resolved_config_path,
        grid_cursor_visible=not cmd_mode,
        shell_mode=resolved_shell_mode,
    )
    # Drop local refs so tab_frames owns the sole reference to initial DataFrames
    del raw_df, tab_frames, tab_names
    # Keep `browse/` open by default at the leftmost position (without stealing initial focus)
    _root_cwd = Path.cwd().resolve()
    _b_state = BrowserState(name="browse/", cwd=_root_cwd, root_dir=_root_cwd)
    _b_state.refresh()
    st.tab_frames["browse/"] = pl.DataFrame()
    st.tab_browsers["browse/"] = _b_state
    st.tab_names.insert(0, "browse/")
    if not real_tab_names:
        st.title = "browse/"
        if not start_in_cmd:
            st.cmd_mode = False
            st.grid_cursor_visible = True
    st.active_tab_idx = st.tab_names.index(st.title)

    copy_fn = clipboard_fn or _default_clipboard_copy
    restore_tty: Callable[[], None] = lambda: None
    if input_fn is None:
        try:
            get_key, restore_tty = _open_terminal_reader()
        except Exception:
            output_fn(str(st.raw_df.head(50)))
            return
    else:
        get_key = input_fn

    st.is_tty_input = input_fn is None
    _cleanup_done = False
    _prev_sig_handlers: dict[int, Any] = {}

    def _cleanup_terminal() -> None:
        nonlocal _cleanup_done
        if _cleanup_done:
            return
        _cleanup_done = True
        try:
            sys.stdout.write("\x1b[0 q\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
        except OSError:
            pass
        try:
            restore_tty()
        except Exception:
            pass

    if st.is_tty_input:
        import atexit
        import signal

        def _live_render() -> None:
            ts = shutil.get_terminal_size((80, 24))
            tw = max(40, ts.columns)
            th = max(10, ts.lines)
            f_out, _, _, _, _ = render_frame(st, tw, th)
            try:
                sys.stdout.write(f_out)
                sys.stdout.flush()
            except OSError:
                pass

        st.render_cb = _live_render
        atexit.register(_cleanup_terminal)
        for _sig_name in ("SIGTERM", "SIGHUP"):
            _sig = getattr(signal, _sig_name, None)
            if _sig is not None:
                try:
                    _prev_sig_handlers[_sig] = signal.getsignal(_sig)

                    def _on_exit_sig(_signum: int, _frame: Any, _s: int = _sig) -> None:
                        if st.bg_job is not None:
                            try:
                                st.bg_job.cancel(st)
                            except Exception:
                                pass
                            st.bg_job = None
                        _cleanup_terminal()
                        raise SystemExit(128 + _s)

                    signal.signal(_sig, _on_exit_sig)
                except (ValueError, OSError):
                    pass
        _sig_winch = getattr(signal, "SIGWINCH", None)
        if _sig_winch is not None:
            try:
                _prev_sig_handlers[_sig_winch] = signal.getsignal(_sig_winch)

                def _on_winch(_signum: int, _frame: Any) -> None:
                    try:
                        _live_render()
                    except Exception:
                        pass

                signal.signal(_sig_winch, _on_winch)
            except (ValueError, OSError):
                pass

    try:
        sys.stdout.write("\x1b[?1049h\x1b[2J\x1b[?25l")
        sys.stdout.flush()

        while True:
            if st.bg_job is not None and st.bg_job.poll(st):
                st.bg_job = None
                for b_st in st.tab_browsers.values():
                    b_st.refresh()
            term_size = shutil.get_terminal_size((80, 24))
            term_w = max(40, term_size.columns)
            term_h = max(10, term_size.lines)
            frame, visible_data_rows, visible_cols, max_row_offset, max_notice_lines = render_frame(
                st, term_w, term_h
            )
            try:
                sys.stdout.write(frame)
                sys.stdout.flush()
            except OSError:
                break

            try:
                if st.is_tty_input and st.bg_job is not None and not _has_terminal_input(0.05):
                    continue
                key = get_key()
            except KeyboardInterrupt:
                key = "ctrl_c"

            if key == "eof":
                break

            if key == "ctrl_c" and st.bg_job is not None and (st.cmd_mode or st.title == _OUTPUT_TAB):
                st.bg_job.cancel(st)
                st.bg_job = None
                continue

            if handle_submode_key(st, key, visible_data_rows):
                continue
            # Global navigation chords: work identically from any pane (browse/, table, >, editor, terminal, Items)
            if key == "\x02":  # Ctrl+b: always focus browse/ (re-open at index 0 if closed)
                toggle_browse_tab(st)
                continue
            if key == "\x0f":  # Ctrl+o: always focus > output tab
                if st.title != _OUTPUT_TAB:
                    st.save_current_view()
                    st.last_source_tab = st.title
                    st.activate_tab(_OUTPUT_TAB, restore_view=True, update_target=False, clear_selection=True)
                st.cmd_mode = False
                st.vars_mode = False
                st.grid_cursor_visible = True
                continue
            if key == "\x0c":  # Ctrl+l: focus Items HUD
                st.cmd_pane_open = True
                st.cmd_mode = False
                st.vars_mode = True
                st.grid_cursor_visible = False
                continue
            if key == "\x14":  # Ctrl+t: always open & focus Terminal from any pane
                st.cmd_pane_open = True
                st.cmd_mode = True
                st.vars_mode = False
                st.grid_cursor_visible = False
                continue
            in_editor_edit = st.is_editor_tab(st.title) and bool(
                getattr(st.tab_editors[st.title], "editing", False)
            )
            in_editor_prompt = (
                st.is_editor_tab(st.title)
                and (
                    getattr(st.tab_editors[st.title], "find_mode", False)
                    or getattr(st.tab_editors[st.title], "jump_mode", False)
                )
            )
            in_tab_nav_mode = (
                not st.cmd_mode
                and not st.vars_mode
                and not in_editor_edit
                and not in_editor_prompt
                and not (st.find_mode or st.jump_mode or st.save_mode)
            )
            if key in ("shift_tab", "\t", "tab") and in_tab_nav_mode:
                # Tab -> next tab (+1), Shift+Tab -> prev tab (-1) inside the Tabs zone only
                all_tabs = list(st.real_tabs)
                if all_tabs and (len(all_tabs) > 1 or st.title not in all_tabs):
                    st.save_current_view()
                    if key == "shift_tab":
                        cur_idx = all_tabs.index(st.title) if st.title in all_tabs else 0
                        next_tab = all_tabs[(cur_idx - 1) % len(all_tabs)]
                    else:
                        cur_idx = all_tabs.index(st.title) if st.title in all_tabs else -1
                        next_tab = all_tabs[(cur_idx + 1) % len(all_tabs)]
                    if st.title != _OUTPUT_TAB:
                        st.last_source_tab = st.title
                    st.activate_tab(
                        next_tab,
                        restore_view=True,
                        update_target=(next_tab in st.cycle_tabs),
                        clear_selection=True,
                    )
                    st.cmd_mode = False
                    st.vars_mode = False
                    st.grid_cursor_visible = True
                continue
            if key == "\x17":  # Ctrl+w: cycle Terminal -> editor/browse/tables -> > Output -> Items -> Terminal
                if st.cmd_mode:
                    if st.title == _OUTPUT_TAB and st.real_tabs:
                        rem = st.real_tabs
                        target_real = st.last_source_tab if st.last_source_tab in rem else rem[0]
                        st.activate_tab(target_real, restore_view=True, update_target=False, clear_selection=True)
                    st.cmd_mode = False
                    st.vars_mode = False
                    st.grid_cursor_visible = True
                elif st.vars_mode:
                    st.cmd_pane_open = True
                    st.cmd_mode = True
                    st.vars_mode = False
                    st.grid_cursor_visible = False
                elif st.title == _OUTPUT_TAB:
                    st.cmd_pane_open = True
                    st.cmd_mode = False
                    st.vars_mode = True
                    st.grid_cursor_visible = False
                else:
                    st.save_current_view()
                    st.last_source_tab = st.title
                    st.activate_tab(_OUTPUT_TAB, restore_view=True, update_target=False, clear_selection=True)
                    st.cmd_mode = False
                    st.vars_mode = False
                    st.grid_cursor_visible = True
                continue
            if st.vars_mode:
                if handle_vars_key(st, key):
                    break
                continue
            if st.cmd_mode:
                if handle_cmd_key(st, key, copy_fn):
                    break
                continue
            if st.is_browser_tab(st.title):
                if handle_browser_key(st, st.tab_browsers[st.title], key, visible_data_rows + 3):
                    break
                continue
            if st.is_editor_tab(st.title):
                if handle_editor_key(st, st.tab_editors[st.title], key, visible_data_rows + 3, copy_fn=copy_fn):
                    break
                continue
            if handle_table_key(
                st,
                key,
                visible_data_rows=visible_data_rows,
                visible_cols=visible_cols,
                max_row_offset=max_row_offset,
                max_notice_lines=max_notice_lines,
                term_w=term_w,
                term_h=term_h,
                copy_fn=copy_fn,
                max_copy_rows=max_copy_rows,
            ):
                break
    except KeyboardInterrupt:
        pass
    finally:
        if resolved_hist_path is not None and (len(st.cmd_history) != initial_hist_len or st.cmd_history):
            _save_cmd_history(st.cmd_history, resolved_hist_path)
        if st.is_tty_input:
            import atexit
            import signal

            atexit.unregister(_cleanup_terminal)
            for _s, _prev in _prev_sig_handlers.items():
                try:
                    signal.signal(_s, _prev)
                except (ValueError, OSError):
                    pass
        if st.bg_job is not None:
            try:
                st.bg_job.cancel(st)
            except Exception:
                pass
            st.bg_job = None
        _cleanup_terminal()
