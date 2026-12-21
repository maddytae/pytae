"""Session state dataclass and unified tab-lifecycle methods for `pytae -i`."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import polars as pl

from .themes import _DEFAULT_THEME, _OUTPUT_TAB, _Theme


@dataclass
class _ExploreState:
    """Mutable session state shared across rendering and key handlers."""

    tab_names: list[str]
    tab_frames: dict[str, pl.DataFrame]
    title: str
    active_tab_idx: int
    raw_df: pl.DataFrame
    display_df: pl.DataFrame
    last_source_tab: str
    cmd_target_tab: str
    cmd_mode: bool
    cmd_pane_open: bool
    cmd_history: list[str]
    notice_msg: str = ""
    grid_cursor_visible: bool = True

    tab_views: dict[str, dict[str, Any]] = field(default_factory=dict)
    tab_cmds: dict[str, str] = field(default_factory=dict)
    tab_sources: dict[str, str] = field(default_factory=dict)
    tab_source_opts: dict[str, dict[str, Any]] = field(default_factory=dict)
    tab_source_stats: dict[str, tuple[int, int]] = field(default_factory=dict)
    tab_source_stat_checked: dict[str, float] = field(default_factory=dict)
    tab_source_stale: dict[str, bool] = field(default_factory=dict)
    tab_watched: set[str] = field(default_factory=set)
    tab_undo: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    tab_editors: dict[str, Any] = field(default_factory=dict)
    tab_browsers: dict[str, Any] = field(default_factory=dict)
    last_editor_tab: str = ""
    editor_line_numbers: bool = True
    shell_mode: bool = False
    tab_formats: dict[str, dict[str, Any]] = field(default_factory=dict)
    tab_filters: dict[str, dict[str, tuple[str, Any]]] = field(default_factory=dict)
    tab_sorts: dict[str, list[tuple[str, bool]]] = field(default_factory=dict)
    tab_zoom: dict[str, str | None] = field(default_factory=dict)
    tab_pin_col: dict[str, int] = field(default_factory=dict)
    tab_pin_row: dict[str, int] = field(default_factory=dict)
    py_ns: dict[str, Any] = field(default_factory=dict)
    theme: _Theme = _DEFAULT_THEME

    # Viewport & selection state
    row_offset: int = 0
    selected_row_idx: int = 0
    col_offset: int = 0
    selected_col_idx: int = 0
    sel_anchor: tuple[int, int] | None = None
    sel_kind: str = "block"  # "block" | "row" | "col"
    sel_bounds: tuple[int, int, int, int] | None = None
    chunk: pl.DataFrame = field(default_factory=pl.DataFrame)

    # Command editor & sub-mode state
    cmd_buf: str = ""
    cmd_cursor: int = 0
    cmd_hist_idx: int | None = None
    cmd_draft: str = ""
    hist_search_mode: bool = False
    hist_search_buf: str = ""
    hist_search_matches: list[str] = field(default_factory=list)
    hist_search_pos: int = 0
    find_mode: bool = False
    find_buf: str = ""
    find_scope: str = "col"
    find_matches: list[tuple[int, int]] = field(default_factory=list)
    find_match_pos: int = 0
    jump_mode: bool = False
    jump_buf: str = ""
    save_mode: bool = False
    save_buf: str = ""
    quit_confirm: bool = False
    banner_color: str | None = None
    banner_text_color: str | None = None
    active_color: str | None = None
    output_color: str | None = None
    browse_color: str | None = None
    vars_mode: bool = False
    vars_idx: int = 0
    vars_scroll: int = 0
    config_path: Path | None = None
    show_stats: bool = False
    shell_overlay: list[str] = field(default_factory=list)
    render_cb: Any = None
    is_tty_input: bool = False
    cmd_running: bool = False
    bg_job: Any = None

    @property
    def real_tabs(self) -> list[str]:
        return [t for t in self.tab_names if t != _OUTPUT_TAB]

    @property
    def cycle_tabs(self) -> list[str]:
        """Tables and editor tabs (excludes ``browse/`` and ``>`` output)."""
        return [t for t in self.tab_names if t != _OUTPUT_TAB and t not in self.tab_browsers]

    def is_file_linked(self, name: str) -> bool:
        return name != _OUTPUT_TAB and name in self.tab_sources

    def record_source_stat(self, name: str) -> None:
        """Snapshot ``(st_mtime_ns, st_size)`` for a local file-linked tab."""
        src = self.tab_sources.get(name)
        if not src or src.startswith("sample:") or "://" in src:
            self.tab_source_stats.pop(name, None)
            self.tab_source_stale[name] = False
            self.tab_source_stat_checked.pop(name, None)
            return
        try:
            st_res = os.stat(src)
            self.tab_source_stats[name] = (st_res.st_mtime_ns, st_res.st_size)
        except OSError:
            self.tab_source_stats.pop(name, None)
        self.tab_source_stale[name] = False
        self.tab_source_stat_checked[name] = time.monotonic()

    def is_source_stale(self, name: str, *, throttle_sec: float = 1.0) -> bool:
        """Return True if a file-linked tab's backing file changed on disk (1s stat throttle)."""
        if name == _OUTPUT_TAB or name not in self.tab_sources:
            return False
        baseline = self.tab_source_stats.get(name)
        if baseline is None:
            return False
        now = time.monotonic()
        last = self.tab_source_stat_checked.get(name, 0.0)
        if now - last < throttle_sec:
            return self.tab_source_stale.get(name, False)
        self.tab_source_stat_checked[name] = now
        src = self.tab_sources[name]
        try:
            st_res = os.stat(src)
            stale = (st_res.st_mtime_ns, st_res.st_size) != baseline
        except OSError:
            stale = True
        self.tab_source_stale[name] = stale
        return stale

    def is_editor_tab(self, name: str) -> bool:
        return name in self.tab_editors

    def is_browser_tab(self, name: str) -> bool:
        return name in self.tab_browsers

    def tab_marker(self, name: str) -> str:
        """Return status suffix for a table/editor tab: ``*`` (modified/dirty), ``!`` (stale), or ``*!``."""
        if name in self.tab_editors:
            return "*" if getattr(self.tab_editors[name], "dirty", False) else ""
        if name in self.tab_browsers:
            return ""
        mod = "*" if self.is_view_modified(name) else ""
        stale = "!" if self.is_source_stale(name) else ""
        return f"{mod}{stale}"

    def is_view_modified(self, name: str) -> bool:
        if not self.is_file_linked(name):
            return False
        if self.tab_filters.get(name) or self.tab_sorts.get(name):
            return True
        fmt = self.tab_formats.get(name)
        if fmt and any(fmt.get(k) for k in ("comma", "rate", "scale", "dec", "str")):
            return True
        return False

    def cur_fmt_state(self) -> dict[str, Any]:
        return self.tab_formats.setdefault(
            self.title,
            {"comma": set(), "rate": {}, "scale": {}, "dec": {}, "str": {}},
        )

    def cur_filters(self) -> dict[str, tuple[str, Any]]:
        return self.tab_filters.setdefault(self.title, {})

    def cur_sorts(self) -> list[tuple[str, bool]]:
        return self.tab_sorts.setdefault(self.title, [])

    def add_real_tab(self, name: str) -> None:
        if name not in self.tab_names:
            out_pos = self.tab_names.index(_OUTPUT_TAB) if _OUTPUT_TAB in self.tab_names else len(self.tab_names)
            self.tab_names.insert(out_pos, name)

    def save_current_view(self) -> None:
        if self.title in self.tab_frames:
            self.tab_views[self.title] = {
                "display_df": self.display_df,
                "selected_row_idx": self.selected_row_idx,
                "row_offset": self.row_offset,
                "selected_col_idx": self.selected_col_idx,
                "col_offset": self.col_offset,
            }

    def snapshot_view_state(self, name: str | None = None) -> dict[str, Any]:
        """Capture a lightweight metadata snapshot (no DataFrame copy) for undo."""
        t = self.title if name is None else name
        raw_fmt = self.tab_formats.get(t)
        fmt_copy = (
            {
                "comma": set(raw_fmt.get("comma", ())),
                "rate": dict(raw_fmt.get("rate", {})),
                "scale": dict(raw_fmt.get("scale", {})),
                "dec": dict(raw_fmt.get("dec", {})),
                "str": dict(raw_fmt.get("str", {})),
            }
            if raw_fmt is not None
            else {"comma": set(), "rate": {}, "scale": {}, "dec": {}, "str": {}}
        )
        return {
            "filters": dict(self.tab_filters.get(t, {})),
            "sorts": list(self.tab_sorts.get(t, [])),
            "formats": fmt_copy,
            "zoom": self.tab_zoom.get(t),
            "pin_col": self.tab_pin_col.get(t),
            "pin_row": self.tab_pin_row.get(t),
        }

    def push_undo(self, snap: dict[str, Any], name: str | None = None, *, max_depth: int = 50) -> None:
        t = self.title if name is None else name
        stack = self.tab_undo.setdefault(t, [])
        stack.append(snap)
        if len(stack) > max_depth:
            del stack[: len(stack) - max_depth]

    def restore_view_state(self, snap: dict[str, Any], name: str | None = None) -> None:
        t = self.title if name is None else name
        if snap["filters"]:
            self.tab_filters[t] = dict(snap["filters"])
        else:
            self.tab_filters.pop(t, None)
        if snap["sorts"]:
            self.tab_sorts[t] = list(snap["sorts"])
        else:
            self.tab_sorts.pop(t, None)
        rf = snap["formats"]
        self.tab_formats[t] = {
            "comma": set(rf["comma"]),
            "rate": dict(rf["rate"]),
            "scale": dict(rf["scale"]),
            "dec": dict(rf["dec"]),
            "str": dict(rf["str"]),
        }
        if snap["zoom"] is not None:
            self.tab_zoom[t] = snap["zoom"]
        else:
            self.tab_zoom.pop(t, None)
        if snap["pin_col"] is not None:
            self.tab_pin_col[t] = snap["pin_col"]
        else:
            self.tab_pin_col.pop(t, None)
        if snap["pin_row"] is not None:
            self.tab_pin_row[t] = snap["pin_row"]
        else:
            self.tab_pin_row.pop(t, None)

    def clear_tab_meta(
        self,
        name: str,
        *,
        include_formats: bool = False,
        include_sources: bool = True,
    ) -> None:
        self.tab_views.pop(name, None)
        self.tab_filters.pop(name, None)
        self.tab_sorts.pop(name, None)
        self.tab_zoom.pop(name, None)
        self.tab_pin_col.pop(name, None)
        self.tab_pin_row.pop(name, None)
        if include_sources:
            self.tab_sources.pop(name, None)
            self.tab_source_opts.pop(name, None)
            self.tab_source_stats.pop(name, None)
            self.tab_source_stat_checked.pop(name, None)
            self.tab_source_stale.pop(name, None)
            self.tab_watched.discard(name)
            self.tab_undo.pop(name, None)
            self.tab_editors.pop(name, None)
            self.tab_browsers.pop(name, None)
            if self.last_editor_tab == name:
                self.last_editor_tab = ""
        if include_formats:
            self.tab_cmds.pop(name, None)
            self.tab_formats.pop(name, None)

    def activate_tab(
        self,
        target_name: str,
        *,
        restore_view: bool = True,
        update_target: bool = True,
        hide_cursor: bool = False,
        clear_selection: bool = False,
    ) -> None:
        self.active_tab_idx = self.tab_names.index(target_name)
        self.title = target_name
        self.find_matches = []
        self.find_match_pos = 0
        if update_target and self.title != _OUTPUT_TAB and self.title not in self.tab_editors and self.title not in self.tab_browsers:
            self.last_source_tab = self.title
            self.cmd_target_tab = self.title
        if self.title in self.tab_editors:
            self.last_editor_tab = self.title
        self.raw_df = self.tab_frames[self.title]
        saved = self.tab_views.get(self.title) if restore_view else None
        if saved is not None:
            self.display_df = saved["display_df"]
            self.selected_row_idx = saved["selected_row_idx"]
            self.row_offset = saved["row_offset"]
            self.selected_col_idx = saved["selected_col_idx"]
            self.col_offset = saved["col_offset"]
        else:
            self.display_df = self.raw_df
            self.selected_row_idx = 0
            self.row_offset = 0
            self.selected_col_idx = 0
            self.col_offset = 0
        if clear_selection:
            self.sel_anchor = None
            self.sel_kind = "block"
        if hide_cursor:
            self.grid_cursor_visible = False

    def set_tab_df(
        self,
        target_name: str,
        new_df: pl.DataFrame,
        *,
        cmd_label: str = "",
        source_path: str | None = None,
        source_opts: dict[str, Any] | None = None,
        clear_formats: bool = False,
        save_current: bool = True,
        activate: bool = True,
        clear_selection: bool = False,
    ) -> None:
        if save_current:
            self.save_current_view()
        self.tab_frames[target_name] = new_df
        self.clear_tab_meta(
            target_name,
            include_formats=(clear_formats or target_name == _OUTPUT_TAB),
            include_sources=True,
        )
        if source_path is not None:
            self.tab_sources[target_name] = source_path
            self.tab_source_opts[target_name] = dict(source_opts or {})
            self.record_source_stat(target_name)
        if cmd_label:
            self.tab_cmds[target_name] = cmd_label
        else:
            self.tab_cmds.pop(target_name, None)
        if target_name != _OUTPUT_TAB:
            self.add_real_tab(target_name)
        if activate:
            self.activate_tab(target_name, restore_view=False, clear_selection=clear_selection)
