"""Pure ANSI rendering components (tab bar, help ribbon, Variables HUD, quick-help drawer)."""

from __future__ import annotations

from typing import Any

import polars as pl

from .formatting import _format_mem_size
from .themes import (
    _DEFAULT_BANNER_STYLES,
    _DEFAULT_THEME,
    _OUTPUT_TAB,
    _BannerStyles,
    _Theme,
)


def _format_tab_bar(tab_names: list[str], active_idx: int, max_chars: int = 44) -> str:
    """Render compact tab indicators like ``▸ord | cust | out`` with windowing for many tabs."""
    parts = [f"▸{name}" if i == active_idx else name for i, name in enumerate(tab_names)]
    sep = " | "
    full = sep.join(parts)
    if len(full) <= max_chars:
        return full
    # Window around active tab when many tables are loaded
    active_part = parts[active_idx]
    left_parts: list[str] = []
    right_parts: list[str] = []
    used = len(active_part) + 12  # reserve space for count/ellipsis
    li, ri = active_idx - 1, active_idx + 1
    while li >= 0 or ri < len(parts):
        progressed = False
        if ri < len(parts) and used + len(parts[ri]) + len(sep) <= max_chars:
            right_parts.append(parts[ri])
            used += len(parts[ri]) + len(sep)
            ri += 1
            progressed = True
        if li >= 0 and used + len(parts[li]) + len(sep) <= max_chars:
            left_parts.insert(0, parts[li])
            used += len(parts[li]) + len(sep)
            li -= 1
            progressed = True
        if not progressed:
            break
    prefix = "… | " if li >= 0 else ""
    suffix = " | …" if ri < len(parts) else ""
    mid = sep.join([*left_parts, active_part, *right_parts])
    return f"{prefix}{mid}{suffix} ({active_idx + 1}/{len(tab_names)})"


def _format_tab_bar_ansi(
    tab_names: list[str],
    active_idx: int,
    theme: _Theme,
    max_chars: int = 48,
    *,
    pane_focused: bool = True,
    banner_styles: _BannerStyles | None = None,
    is_output_pill: bool = False,
    is_browse_pill: bool = False,
) -> tuple[str, int]:
    """Render a 1-row ANSI tab bar with active tab pill consistent across all tabs.

    Returns ``(ansi_text, plain_visual_width)``.
    """
    if not tab_names:
        return "", 0
    bs = banner_styles or _DEFAULT_BANNER_STYLES
    if is_output_pill:
        reg_active_style = bs.output_active
    elif is_browse_pill:
        reg_active_style = bs.browse_active
    else:
        reg_active_style = bs.tab_active if pane_focused else bs.tab_target
    inactive_style = bs.tab_inactive

    def _style_tab(lbl: str, is_active: bool) -> str:
        st = reg_active_style if is_active else inactive_style
        return f"{st}{lbl}\x1b[0m{bs.base}"

    if len(tab_names) == 1:
        lbl = f" {tab_names[0]} "
        return _style_tab(lbl, active_idx == 0), len(lbl)

    labels = [f" {name} " for name in tab_names]

    # Window outward from active_idx (or 0 if none active) so active tab is always visible
    anchor_idx = active_idx if 0 <= active_idx < len(labels) else 0
    chosen: list[int] = [anchor_idx]
    used_w = len(labels[anchor_idx])
    li, ri = anchor_idx - 1, anchor_idx + 1
    while li >= 0 or ri < len(labels):
        progressed = False
        if ri < len(labels) and used_w + 1 + len(labels[ri]) <= max_chars - 4:
            chosen.append(ri)
            used_w += 1 + len(labels[ri])
            ri += 1
            progressed = True
        if li >= 0 and used_w + 1 + len(labels[li]) <= max_chars - 4:
            chosen.insert(0, li)
            used_w += 1 + len(labels[li])
            li -= 1
            progressed = True
        if not progressed:
            break

    has_left = chosen[0] > 0
    has_right = chosen[-1] < len(labels) - 1
    parts_ansi: list[str] = []
    vis_w = 0
    if has_left:
        parts_ansi.append("…│")
        vis_w += 2
    for pos, idx_t in enumerate(chosen):
        if pos > 0:
            parts_ansi.append("│")
            vis_w += 1
        lbl = labels[idx_t]
        parts_ansi.append(_style_tab(lbl, idx_t == active_idx))
        vis_w += len(lbl)
    if has_right:
        parts_ansi.append("│…")
        vis_w += 2
    return "".join(parts_ansi), vis_w


def _format_help_ribbon(
    items: list[tuple[str, str]],
    tail_items: list[tuple[str, str]],
    term_w: int,
    theme: _Theme | None = None,
) -> str:
    """Render a clean pipe-separated bottom help ribbon with themed keys and pinned tail items."""
    th = theme or _DEFAULT_THEME
    sep_plain = " | "
    sep_ansi = f"{th.ribbon_lbl} | "

    def _fmt(pair: tuple[str, str]) -> tuple[str, int]:
        k, lbl = pair
        return f"{th.ribbon_key}{k}{th.ribbon_lbl} {lbl}", len(k) + 1 + len(lbl)

    tail_rendered = [_fmt(p) for p in tail_items]
    tail_w = sum(w for _, w in tail_rendered) + len(sep_plain) * max(0, len(tail_rendered) - 1)

    chosen: list[tuple[str, int]] = []
    used_w = 1  # leading space
    for pair in items:
        ansi_s, w = _fmt(pair)
        add_w = w + (len(sep_plain) if chosen else 0)
        reserve = (len(sep_plain) + tail_w) if tail_rendered else 0
        if used_w + add_w + reserve <= term_w:
            chosen.append((ansi_s, w))
            used_w += add_w

    all_parts = [s for s, _ in chosen] + [s for s, _ in tail_rendered]
    vis_w = 1 + sum(w for _, w in chosen) + sum(w for _, w in tail_rendered) + len(sep_plain) * max(0, len(all_parts) - 1)
    pad = " " * max(0, term_w - vis_w)
    return " " + sep_ansi.join(all_parts) + th.ribbon_lbl + pad + "\x1b[0m"



def _collect_variables_items(
    tab_names: list[str],
    tab_frames: dict[str, pl.DataFrame],
    py_ns: dict[str, Any],
    *,
    file_linked: set[str] | None = None,
    modified_tabs: set[str] | None = None,
    stale_tabs: set[str] | None = None,
    editor_tabs: dict[str, Any] | None = None,
    browser_tabs: dict[str, Any] | None = None,
) -> list[tuple[str, str, str, str, str, str]]:
    """Collect ``(raw_name, item_kind, label, col2_shape_or_type, col3_size_or_val, style_kind)`` entries.

    ``item_kind`` is ``"table"`` or ``"var"``.
    """
    import types

    entries: list[tuple[str, str, str, str, str, str]] = []
    shown_names: set[str] = set()

    # 1. All session tables (real tables first, then > if non-empty)
    for t_name in tab_names:
        t_df = tab_frames.get(t_name)
        if t_df is None:
            continue
        shown_names.add(t_name)
        if browser_tabs and t_name in browser_tabs:
            b_st = browser_tabs[t_name]
            entries.append((t_name, "table", t_name, "dir", f"{len(b_st.entries)}", ""))
            continue
        if editor_tabs and t_name in editor_tabs:
            ed_buf = editor_tabs[t_name]
            shape_s = getattr(ed_buf, "lang", "text")
            mem_s = f"{len(getattr(ed_buf, 'lines', []))}ln"
            is_mod = bool(getattr(ed_buf, "dirty", False))
            raw_lbl = f"{t_name}*" if is_mod else t_name
            entries.append((t_name, "table", raw_lbl, shape_s, mem_s, ""))
            continue
        r_n, c_n = t_df.shape
        shape_s = f"{r_n:,}x{c_n}"
        mem_s = _format_mem_size(int(t_df.estimated_size())).replace(" ", "")
        is_linked = file_linked is None or t_name == _OUTPUT_TAB or t_name in file_linked
        is_mod = is_linked and t_name != _OUTPUT_TAB and bool(modified_tabs and t_name in modified_tabs)
        is_stale = is_linked and t_name != _OUTPUT_TAB and bool(stale_tabs and t_name in stale_tabs)
        marker = f"{'*' if is_mod else ''}{'!' if is_stale else ''}"
        raw_lbl = f"{t_name}{marker}"
        style_k = "" if is_linked else "italic"
        entries.append((t_name, "table", raw_lbl, shape_s, mem_s, style_k))

    # 2. All %py session variables (scalars/collections first, imported modules last)
    skip_keys = {"pt", "pl", "df", "__builtins__"}
    var_entries: list[tuple[str, str, str]] = []
    mod_entries: list[tuple[str, str, str]] = []
    for k, v in py_ns.items():
        if k in skip_keys or k in shown_names or k.startswith("_"):
            continue
        if isinstance(v, types.ModuleType):
            mod_entries.append((k, "mod", ""))
        elif callable(v):
            mod_entries.append((k, "fn", ""))
        elif isinstance(v, (list, tuple, set, dict)):
            var_entries.append((k, type(v).__name__, f"[{len(v)}]"))
        elif isinstance(v, bool):
            var_entries.append((k, "bool", str(v)))
        elif isinstance(v, (int, float)):
            var_entries.append((k, type(v).__name__, f"{v:g}"))
        elif isinstance(v, str):
            v_s = v if len(v) <= 10 else v[:9] + "…"
            var_entries.append((k, "str", repr(v_s)))
        else:
            var_entries.append((k, type(v).__name__, ""))

    for k, c2, c3 in var_entries:
        entries.append((k, "var", k, c2, c3, ""))
    for k, c2, c3 in mod_entries:
        entries.append((k, "var", k, c2, c3, "dim"))
    return entries


def _calc_variables_pane_width(
    tab_names: list[str],
    tab_frames: dict[str, pl.DataFrame],
    py_ns: dict[str, Any],
    term_w: int,
    *,
    file_linked: set[str] | None = None,
    modified_tabs: set[str] | None = None,
    stale_tabs: set[str] | None = None,
    editor_tabs: dict[str, Any] | None = None,
    browser_tabs: dict[str, Any] | None = None,
) -> int:
    """Compute elastic Variables pane width: base ``n`` auto-expanding up to ``n + m`` for long names."""
    if term_w < 100:
        return 0
    base_w = max(26, min(36, term_w // 4))
    max_w = max(base_w, min(64, int(term_w * 0.40)))
    items = _collect_variables_items(
        tab_names,
        tab_frames,
        py_ns,
        file_linked=file_linked,
        modified_tabs=modified_tabs,
        stale_tabs=stale_tabs,
        editor_tabs=editor_tabs,
        browser_tabs=browser_tabs,
    )
    if not items:
        return base_w
    col1_w = max(len(lbl) for _, _, lbl, _, _, _ in items)
    col2_w = max(len(c2) for _, _, _, c2, _, _ in items)
    col3_w = max(len(c3) for _, _, _, _, c3, _ in items)
    right_w = col2_w + (2 + col3_w if col3_w > 0 else 0)
    needed = max(base_w, col1_w + 2 + right_w)
    return min(needed, max_w)


def _build_variables_pane_lines(
    tab_names: list[str],
    tab_frames: dict[str, pl.DataFrame],
    py_ns: dict[str, Any],
    pane_w: int,
    *,
    file_linked: set[str] | None = None,
    modified_tabs: set[str] | None = None,
    stale_tabs: set[str] | None = None,
    editor_tabs: dict[str, Any] | None = None,
    browser_tabs: dict[str, Any] | None = None,
    active_table: str | None = None,
) -> list[tuple[str, str]]:
    """Build 3-column aligned `(text, style_kind)` rows for the right-hand Variables explorer.

    Columns: ``name`` (left), ``shape / type`` (right-aligned), ``size / value`` (right-aligned).
    ``style_kind`` is ``""`` (normal), ``"bold"`` (active file-linked table), ``"bold_italic"``
    (active derived table), ``"italic"`` (derived/in-memory tables), or ``"dim"`` (modules/functions).
    """
    items = _collect_variables_items(
        tab_names,
        tab_frames,
        py_ns,
        file_linked=file_linked,
        modified_tabs=modified_tabs,
        stale_tabs=stale_tabs,
        editor_tabs=editor_tabs,
        browser_tabs=browser_tabs,
    )
    if not items:
        return [("(empty)", "dim")]

    col2_w = max(len(c2) for _, _, _, c2, _, _ in items)
    col3_w = max(len(c3) for _, _, _, _, c3, _ in items)
    col3_gap = 2 if col3_w > 0 else 0
    right_block_w = col2_w + col3_gap + col3_w
    prefix_w = 1 if active_table else 0
    name_budget = max(6, pane_w - right_block_w - 2 - prefix_w)

    rows: list[tuple[str, str]] = []
    for raw_name, item_kind, raw_lbl, c2, c3, style_k in items:
        is_active_tbl = item_kind == "table" and bool(active_table) and raw_name == active_table
        lead = ("▸" if is_active_tbl else " ") if active_table else ""
        disp_n = lead + (raw_lbl if len(raw_lbl) <= name_budget else (raw_lbl[: name_budget - 1] + "…"))
        c2_aligned = c2.rjust(col2_w)
        c3_part = ("  " + c3.rjust(col3_w)) if col3_w > 0 else ""
        right_str = f"{c2_aligned}{c3_part}"
        gap = max(1, pane_w - len(disp_n) - len(right_str))
        rows.append((f"{disp_n}{' ' * gap}{right_str}"[:pane_w], style_k))
    return rows


def _build_help_df(*, scope: str = "table") -> pl.DataFrame:
    """Build a 2-column help table for `?` (``scope='table'``) or `:help` (``scope='terminal'``)."""
    if scope == "terminal":
        rows: list[tuple[str, str]] = [
            ("2xEnter / Ctrl+d", "Run command (Tab completes :cmds, flags, cols, tables; Ctrl+r searches history)"),
            (":tables", "List file-linked tables (table | file_path)"),
            (":load <dir|glob|file>", "Load matching tabular files as file-linked tabs (supports -opts)"),
            (":browse", "Open browse/ tab for active directory (Enter opens, Backspace/h/← up, 0 root, Ctrl+x close)"),
            (":edit [file.py|query.sql]", "Open a file or scratch script in an editor tab (Ctrl+s save, F5/Ctrl+d run)"),
            (":run [tab|file]", "Run an editor tab or .py/.sql script against live session tables"),
            (":w [path]", "Save active editor tab (default: current path or ./scratch.py)"),
            (":y [line|a-b|*]", "Copy line, line range, or all (*) pure code from active editor tab"),
            ("Ctrl+n", "Toggle line-number gutter in editor (OFF enables native mouse copy)"),
            (":sh / :pytae", "Switch bottom pane between shell prompt (default) and pytae> data prompt"),
            (":reload [tab|*] [-keep]", "Reload active, named, or all (*) file-linked tables; -keep retains view/formats"),
            (":refresh [tab|*] / 0", "Reset active (or named/*) table view state without reloading (0 in table mode)"),
            (":watch [tab|*|off]", "Toggle auto-reload (-keep) on one table, watch all (*), or stop all (off)"),
            (":rename [old] <new>", "Rename a tab in place while preserving its file link"),
            (":drop [tab ...] / Ctrl+x", "Close active (or named) tab(s) / > and release OS RAM (Ctrl+x closes active tab)"),
            (":drop_derived", "Close all derived tables and clear '>' without reloading linked files"),
            (":clear_vars", "Clear all %py session variables (keeps open tables; '%py del x' for one)"),
            (":banner_color = '#HEX'", "Set top & middle banner background color ('default' to reset)"),
            (":banner_text_color = '#HEX'", "Set banner text color ('default' for auto-contrast)"),
            (":active_table_color = '#HEX'", "Set active table pill background color ('default' for auto shade)"),
            (":output_color = '#HEX'", "Set > output tab pill background color ('default' is #000000)"),
            (":browse_color = '#HEX'", "Set browse/ tab pill background color ('default' is #000000)"),
            (":help", "Show this terminal help"),
            (":q", "Exit pytae -i"),
            ("name = file | sample:x | clip", "Load file (supports -opts), sample dataset, or clipboard (derived) into a tab"),
            ("name = -filter ...", "Create a derived tab from a Pytae pipeline"),
            ("-filter / -agg / ...", "Run Pytae CLI pipeline against active target table (-> >)"),
            ("%py <python>  (@var)", "Persistent Python (DataFrames -> tabs; del x removes var; @var inspects/expands)"),
            ("%sql <query>", "Quote-free multi-line Polars SQL across all open tabs"),
            ("!<shell>", "Run shell command (!cd updates cwd; !history reads shell history)"),
        ]
        return pl.DataFrame(
            {
                "command": [r[0] for r in rows],
                "description": [r[1] for r in rows],
            }
        )

    table_rows: list[tuple[str, str]] = [
        ("Arrows / h,j,k,l", "Move cell cursor"),
        ("PgUp/PgDn (U/D)", "Page rows up / down"),
        ("[ / ]", "Page columns left / right"),
        ("Home / End / g / G", "First/last row, cycle 4 corners (g), jump to row,col (G)"),
        ("Shift+Tab", "Cycle real tabs (left -> right)"),
        ("T", "Jump directly to an open table by name"),
        ("Ctrl+o", "Toggle > output tab"),
        ("Ctrl+b", "Toggle browse/ folder browser tab (re-opens at left if closed)"),
        ("Ctrl+x", "Close active table/editor/browse tab (or clear > output tab) & release RAM"),
        ("/  (n / N)", 'Find inside table (abc | "exact" | ~regex | null; / or Tab: col -> all -> header)'),
        ("Enter", "Peek full untruncated cell value"),
        ("z", "Toggle full-width zoom on focused column"),
        ("P", "Cycle freeze panes: Cols 1..c -> Rows 1..r -> Both -> Off"),
        ("f / F", "Quick AND-stacked cell filter (== -> != -> off) / clear all filters"),
        ("s / S", "Cumulative multi-column sort (asc -> desc -> off) / clear all sorts"),
        ("i  (2x i)", "Column stats drawer; 2nd tap promotes full freq / 10-bin hist to >"),
        (", / p / m / . / t", "Per-tab format: commas, %/bps, K/M/B, 0-6dp, UPPER/lower/Proper"),
        ("0", "Reset focused column format -> reset all formats, filters, sorts, zoom & freeze"),
        ("u", "Undo last view change (filter, sort, format, zoom, pin, 0, :refresh)"),
        ("v  (Esc)", "Cycle selection: Block -> Row -> Col -> Off (live Count/Sum/Avg; Esc snaps to anchor)"),
        ("c / a / E / Ctrl+y", "Copy cell/selection (+headers), copy all (+headers), export raw (E), copy CLI (Ctrl+y)"),
        ("Ctrl+w / Ctrl+l", "Cycle: Terminal -> Top -> > -> Items (Ctrl+w) | Items (Ctrl+l)"),
        ("? / qq", "Toggle this table help (?) / press q twice to exit (qq)"),
    ]
    return pl.DataFrame(
        {
            "key": [r[0] for r in table_rows],
            "description": [r[1] for r in table_rows],
        }
    )


