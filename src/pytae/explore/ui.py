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
) -> tuple[str, int]:
    """Render a 1-row ANSI tab bar with active tab pill consistent across all tabs.

    Returns ``(ansi_text, plain_visual_width)``.
    """
    if not tab_names:
        return "", 0
    bs = banner_styles or _DEFAULT_BANNER_STYLES
    reg_active_style = bs.tab_active if pane_focused else bs.title_bold
    inactive_style = bs.tab_inactive

    def _style_tab(lbl: str, is_active: bool) -> str:
        st = reg_active_style if is_active else inactive_style
        return f"{st}{lbl}\x1b[0m{bs.tab_base}"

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
        parts_ansi.append("…|")
        vis_w += 2
    for pos, idx_t in enumerate(chosen):
        if pos > 0:
            parts_ansi.append("|")
            vis_w += 1
        lbl = labels[idx_t]
        parts_ansi.append(_style_tab(lbl, idx_t == active_idx))
        vis_w += len(lbl)
    if has_right:
        parts_ansi.append("|…")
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



_VARS_HEADERS: tuple[str, str, str, str] = ("Item", "Type", "Size", "Remarks")


def _collect_variables_items(
    tab_names: list[str],
    tab_frames: dict[str, pl.DataFrame],
    py_ns: dict[str, Any],
    *,
    file_linked: set[str] | None = None,
    modified_tabs: set[str] | None = None,
    editor_tabs: dict[str, Any] | None = None,
    browser_tabs: dict[str, Any] | None = None,
    sort: tuple[int, bool] | None = None,
) -> list[tuple[str, str, str, str, str, str, str]]:
    """Collect ``(raw_name, item_kind, label, type_code, size_str, remarks, style_kind)`` entries."""
    import sys
    import types

    # Internal record: (raw_name, item_kind, label, type_code, size_str, size_bytes, remarks, style_kind)
    raw_entries: list[tuple[str, str, str, str, str, int, str, str]] = []
    shown_names: set[str] = set()

    # 1. All session tabs (real tabs first, then > if non-empty)
    for t_name in tab_names:
        t_df = tab_frames.get(t_name)
        if t_df is None:
            continue
        shown_names.add(t_name)
        if browser_tabs and t_name in browser_tabs:
            b_st = browser_tabs[t_name]
            n_ent = len(b_st.entries)
            raw_entries.append((t_name, "table", t_name, "dir", "-", 0, f"{n_ent} items", ""))
            continue
        if editor_tabs and t_name in editor_tabs:
            ed_buf = editor_tabs[t_name]
            ed_lines = getattr(ed_buf, "lines", [])
            n_bytes = sum(len(ln.encode("utf-8")) for ln in ed_lines) + max(0, len(ed_lines) - 1)
            size_s = _format_mem_size(n_bytes).replace(" ", "")
            lang_s = getattr(ed_buf, "lang", "text")
            remarks_s = f"{lang_s} {len(ed_lines)}ln"
            is_mod = bool(getattr(ed_buf, "dirty", False))
            raw_lbl = f"{t_name}*" if is_mod else t_name
            raw_entries.append((t_name, "table", raw_lbl, "editor", size_s, n_bytes, remarks_s, ""))
            continue
        r_n, c_n = t_df.shape
        n_bytes = int(t_df.estimated_size())
        size_s = _format_mem_size(n_bytes).replace(" ", "")
        remarks_s = f"{r_n:,}x{c_n}"
        is_out = t_name == _OUTPUT_TAB
        type_code = "output" if is_out else "df"
        is_linked = file_linked is None or is_out or t_name in file_linked
        is_mod = is_linked and not is_out and bool(modified_tabs and t_name in modified_tabs)
        raw_lbl = f"{t_name}*" if is_mod else t_name
        style_k = "" if is_linked else "italic"
        raw_entries.append((t_name, "table", raw_lbl, type_code, size_s, n_bytes, remarks_s, style_k))

    # 2. All %py session variables (scalars/collections first, imported modules/functions last)
    skip_keys = {"pt", "pl", "df", "__builtins__"}
    var_entries: list[tuple[str, str, str, int, str]] = []
    mod_entries: list[tuple[str, str, str, int, str]] = []
    for k, v in py_ns.items():
        if k in skip_keys or k in shown_names or k.startswith("_"):
            continue
        if isinstance(v, types.ModuleType):
            mod_entries.append((k, "mod", "-", 0, ""))
        elif callable(v):
            mod_entries.append((k, "fn", "-", 0, ""))
        else:
            try:
                n_bytes = int(sys.getsizeof(v))
                size_s = _format_mem_size(n_bytes).replace(" ", "")
            except Exception:
                n_bytes = 0
                size_s = "-"
            if isinstance(v, (list, tuple, set, dict)):
                rem_s = f"{type(v).__name__} [{len(v)}]"
            elif isinstance(v, bool):
                rem_s = f"bool {v}"
            elif isinstance(v, (int, float)):
                rem_s = f"{type(v).__name__} {v:g}"
            elif isinstance(v, str):
                v_s = v if len(v) <= 10 else v[:9] + "…"
                rem_s = f"str {repr(v_s)}"
            else:
                rem_s = type(v).__name__
            var_entries.append((k, "var", size_s, n_bytes, rem_s))

    for k, t_c, s_s, n_b, rem_s in var_entries:
        raw_entries.append((k, "var", k, t_c, s_s, n_b, rem_s, ""))
    for k, t_c, s_s, n_b, rem_s in mod_entries:
        raw_entries.append((k, "var", k, t_c, s_s, n_b, rem_s, "dim"))

    if sort is not None:
        col_idx, desc = sort
        if col_idx == 0:
            raw_entries.sort(key=lambda e: e[0].lower(), reverse=desc)
        elif col_idx == 1:
            raw_entries.sort(key=lambda e: (e[3], e[0].lower()), reverse=desc)
        elif col_idx == 2:
            raw_entries.sort(key=lambda e: (e[5], e[0].lower()), reverse=desc)
        elif col_idx == 3:
            raw_entries.sort(key=lambda e: (e[6].lower(), e[0].lower()), reverse=desc)

    return [(e[0], e[1], e[2], e[3], e[4], e[6], e[7]) for e in raw_entries]  # type: ignore[misc]


def _compute_variables_col_widths(
    items: list[tuple[str, str, str, str, str, str, str]],
    pane_w: int,
    *,
    active_table: str | None = None,
    sort: tuple[int, bool] | None = None,
) -> tuple[int, int, int, int]:
    """Compute ``(item_w, type_w, size_w, rem_w)`` widths aligned between header and rows."""
    h0, h1, h2, h3 = _VARS_HEADERS
    if sort is not None:
        s_col, s_desc = sort
        arrow = "▼" if s_desc else "▲"
        if s_col == 0:
            h0 = f"{h0}{arrow}"
        elif s_col == 1:
            h1 = f"{h1}{arrow}"
        elif s_col == 2:
            h2 = f"{h2}{arrow}"
        elif s_col == 3:
            h3 = f"{h3}{arrow}"
    type_w = max(len(h1), *(len(it[3]) for it in items)) if items else len(h1)
    size_w = max(len(h2), *(len(it[4]) for it in items)) if items else len(h2)
    rem_w = max(len(h3), *(len(it[5]) for it in items)) if items else len(h3)
    prefix_w = 1 if active_table else 0
    # Gaps: 1 space between each of the 4 columns (total 3 gaps)
    item_w = max(len(h0) + prefix_w, pane_w - (type_w + size_w + rem_w + 3))
    return item_w, type_w, size_w, rem_w


def _calc_variables_pane_width(
    tab_names: list[str],
    tab_frames: dict[str, pl.DataFrame],
    py_ns: dict[str, Any],
    term_w: int,
    *,
    file_linked: set[str] | None = None,
    modified_tabs: set[str] | None = None,
    editor_tabs: dict[str, Any] | None = None,
    browser_tabs: dict[str, Any] | None = None,
    sort: tuple[int, bool] | None = None,
) -> int:
    """Compute elastic Session pane width: expands up to ``30%`` of ``term_w`` for 4 columns."""
    if term_w < 100:
        return 0
    base_w = max(28, min(36, term_w // 4))
    max_w = max(30, int(term_w * 0.30))
    items = _collect_variables_items(
        tab_names,
        tab_frames,
        py_ns,
        file_linked=file_linked,
        modified_tabs=modified_tabs,
        editor_tabs=editor_tabs,
        browser_tabs=browser_tabs,
        sort=sort,
    )
    if not items:
        return base_w
    col1_w = max(len(_VARS_HEADERS[0]) + 1, *(len(it[2]) + 1 for it in items))
    col2_w = max(len(_VARS_HEADERS[1]) + 1, *(len(it[3]) for it in items))
    col3_w = max(len(_VARS_HEADERS[2]) + 1, *(len(it[4]) for it in items))
    col4_w = max(len(_VARS_HEADERS[3]) + 1, *(len(it[5]) for it in items))
    needed = max(base_w, col1_w + col2_w + col3_w + col4_w + 4)
    return min(needed, max_w)


def _build_variables_header_ansi(
    items: list[tuple[str, str, str, str, str, str, str]],
    pane_w: int,
    theme: _Theme,
    *,
    active_table: str | None = None,
    sort: tuple[int, bool] | None = None,
) -> str:
    """Build the pinned 4-column header row for the Items pane (with sort arrow, no selection highlight)."""
    item_w, type_w, size_w, rem_w = _compute_variables_col_widths(
        items, pane_w, active_table=active_table, sort=sort
    )
    lead = " " if active_table else ""
    labels = list(_VARS_HEADERS)
    if sort is not None:
        s_col, s_desc = sort
        if 0 <= s_col < 4:
            labels[s_col] = f"{labels[s_col]}{'▼' if s_desc else '▲'}"
    raw_cells = [
        f"{lead}{labels[0]}".ljust(item_w)[:item_w],
        labels[1].ljust(type_w)[:type_w],
        labels[2].rjust(size_w)[:size_w],
        labels[3].ljust(rem_w)[:rem_w],
    ]
    hdr_txt = " ".join(raw_cells)[:pane_w].ljust(pane_w)
    return f"{theme.header}{hdr_txt}\x1b[0m"


def _format_variables_row_ansi(
    v_txt: str,
    v_kind: str,
    pane_w: int,
    col_widths: tuple[int, int, int, int],
    *,
    sel_col: int | None = None,
) -> str:
    """Render one Items row; when *sel_col* is set, highlight only that single cell."""
    if v_kind == "dim":
        base_style = "\x1b[90m"
    elif v_kind == "italic":
        base_style = "\x1b[3m"
    else:
        base_style = "\x1b[0m"
    padded = v_txt.ljust(pane_w)[:pane_w]
    if sel_col is None or v_txt == "(empty)":
        return f"{base_style}{padded}\x1b[0m"
    item_w, type_w, size_w, rem_w = col_widths
    widths = (item_w, type_w, size_w, rem_w)
    start = 0
    for i in range(sel_col):
        start += widths[i] + 1
    end = min(pane_w, start + widths[sel_col])
    if start >= pane_w or end <= start:
        return f"{base_style}{padded}\x1b[0m"
    before = padded[:start]
    cell = padded[start:end]
    after = padded[end:]
    sel_style = "\x1b[30;48;5;250m"
    return f"{base_style}{before}\x1b[0m{sel_style}{cell}\x1b[0m{base_style}{after}\x1b[0m"


def _build_variables_pane_lines(
    tab_names: list[str],
    tab_frames: dict[str, pl.DataFrame],
    py_ns: dict[str, Any],
    pane_w: int,
    *,
    file_linked: set[str] | None = None,
    modified_tabs: set[str] | None = None,
    editor_tabs: dict[str, Any] | None = None,
    browser_tabs: dict[str, Any] | None = None,
    active_table: str | None = None,
    sort: tuple[int, bool] | None = None,
) -> list[tuple[str, str]]:
    """Build 4-column aligned ``(text, style_kind)`` rows for the right-hand Items explorer.

    Columns: ``Item`` (left), ``Type`` (left), ``Size`` (right-aligned), ``Remarks`` (left).
    """
    items = _collect_variables_items(
        tab_names,
        tab_frames,
        py_ns,
        file_linked=file_linked,
        modified_tabs=modified_tabs,
        editor_tabs=editor_tabs,
        browser_tabs=browser_tabs,
        sort=sort,
    )
    if not items:
        return [("(empty)", "dim")]

    item_w, type_w, size_w, rem_w = _compute_variables_col_widths(
        items, pane_w, active_table=active_table, sort=sort
    )
    prefix_w = 1 if active_table else 0
    name_budget = max(4, item_w - prefix_w)

    rows: list[tuple[str, str]] = []
    for raw_name, item_kind, raw_lbl, type_c, size_s, rem_s, style_k in items:
        is_active_tbl = item_kind == "table" and bool(active_table) and raw_name == active_table
        lead = ("▸" if is_active_tbl else " ") if active_table else ""
        disp_n = lead + (raw_lbl if len(raw_lbl) <= name_budget else (raw_lbl[: name_budget - 1] + "…"))
        c0 = disp_n.ljust(item_w)[:item_w]
        c1 = type_c.ljust(type_w)[:type_w]
        c2 = size_s.rjust(size_w)[:size_w]
        c3 = rem_s.ljust(rem_w)[:rem_w]
        rows.append((f"{c0} {c1} {c2} {c3}"[:pane_w], style_k))
    return rows


def _build_help_df(*, scope: str = "table") -> pl.DataFrame:
    """Build a help table for `?` (``scope='table'``) or `:help` (``scope='terminal'``)."""
    if scope == "terminal":
        rows: list[tuple[str, str, str]] = [
            ("Modes", "Enter (sh>)", "Run shell command (\\ continues line; Ctrl+r searches history)"),
            ("Modes", "2xEnter / Ctrl+d (pytae>)", "Run data command (Tab completes :cmds, flags, cols, tables)"),
            ("Modes", ":sh / :pytae", "Switch bottom pane between sh> (default) and pytae>; persists in config (exit in sh> is session-only)"),
            ("Files", ":browse", "Open browse/ tab (Enter expand/open, / recursive find, a all Excel sheets, 0 collapse all, Ctrl+x close)"),
            ("Files", ":load <dir|glob|file>", "Load matching tabular files as file-linked tabs (supports -opts)"),
            ("Files", ":save_session <path>", "Save open file-linked tables, editors & JSON-safe vars (<path>.pytae.json; tracked in recent_sessions)"),
            ("Files", ":load_session <path>", "Restore a saved .pytae.json session (also opens on Enter in browse/; tracked in recent_sessions)"),
            ("Files", ":sessions", "List up to 20 recently saved/loaded sessions from ~/.pytae/config.json (skips deleted; does not scan disk)"),
            ("Files", ":tables", "List file-linked tables (table | file_path)"),
            ("Files", ":reload [tab|*] [-keep]", "Reload active, named, or all (*) file-linked tables; -keep retains view/formats"),
            ("Files", ":refresh [tab|*] / 0", "Reset view in Tables / collapse all in browse/ / reset sort in Session"),
            ("Files", ":rename [old] <new>", "Rename a tab in place while preserving its file link"),
            ("Files", ":drop [tab|tables|editors|*] / Ctrl+x", "Close active, named, group, or all (*) tabs (keeps browse/; > cleared)"),
            ("Files", ":drop_derived", "Close all derived tables and clear '>' without reloading linked files"),
            ("Files", ":clear_vars", "Clear all %py session variables (keeps open tables; '%py del x' for one)"),
            ("Editor", ":edit [file.py|query.sql]", "Open file/scratch in EDIT mode (browse/ opens VIEW; i Edit, / Find, G Line, Esc View, Ctrl+s save, F5/Ctrl+d run)"),
            ("Editor", ":run [tab|file]", "Run an editor tab or .py/.sql script against live session tables"),
            ("Editor", ":replace <old> <new>", "Replace all literal occurrences in active/last editor tab (quote spaces)"),
            ("Editor", ":w [path]", "Save active editor tab (default: current path or ./scratch.py)"),
            ("Editor", ":y [line|a-b|*]", "Copy line, line range, or all (*) pure code from active editor tab"),
            ("Editor", "Ctrl+n", "Toggle line-number gutter in editor (OFF enables native mouse copy)"),
            ("pytae>", "name = file | sample:x | clip", "Load file (supports -opts), sample dataset, or clipboard (derived) into a tab"),
            ("pytae>", "name = -filter ...", "Create a derived tab from a Pytae pipeline"),
            ("pytae>", "-filter / -agg / ...", "Run Pytae CLI pipeline against active target table (-> >)"),
            ("pytae>", "%py <python>  (@var)", "Persistent Python (DataFrames -> tabs; del x removes var; @var inspects/expands)"),
            ("pytae>", "%sql <query>", "Quote-free multi-line Polars SQL across all open tabs"),
            ("pytae>", "!<shell>", "Run shell command from pytae> (!cd updates cwd; !history reads shell history)"),
            ("Theme", ":banner_color = '#HEX'", "Set inactive section banner background color ('default' for auto)"),
            ("Theme", ":banner_text_color = '#HEX'", "Set banner text color ('default' for auto-contrast)"),
            ("Theme", ":active_color = '#HEX'", "Set active section banner background color ('default' for auto)"),
            ("Theme", ":active_tab_color = '#HEX'", "Set active tab pill background color ('default' for grey)"),
            ("Theme", ":tab_banner_color = '#HEX'", "Set tab row background color ('default' for light grey)"),
            ("Session", ":help", "Show this terminal help"),
            ("Session", ":q", "Exit pytae -i"),
        ]
        return pl.DataFrame(
            {
                "group": [r[0] for r in rows],
                "command": [r[1] for r in rows],
                "description": [r[2] for r in rows],
            }
        )

    table_rows: list[tuple[str, str]] = [
        ("Arrows / h,j,k,l", "Move cell cursor"),
        ("PgUp/PgDn (U/D)", "Page rows up / down"),
        ("[ / ]", "Page columns left / right"),
        ("Home / End / g / G", "First/last row, cycle 4 corners (g), jump to row,col (G)"),
        ("Tab / Shift+Tab", "Cycle tabs inside Tabs zone (next / prev)"),
        ("Shift+T", "Jump directly to an open table by name"),
        ("Ctrl+o", "Toggle > output tab"),
        ("Ctrl+b", "Toggle browse/ folder browser tab (re-opens at left if closed)"),
        ("Ctrl+x", "Close active table/editor/browse tab (or clear > output tab) & release RAM"),
        ("/  (n / N)", 'Find inside table (abc | "exact" | ~regex | null; / or Tab: col -> all -> header)'),
        ("Enter", "Peek full untruncated cell value"),
        ("z", "Toggle full-width zoom on focused column"),
        ("H", "Hide focused column (0 / :refresh / u to restore)"),
        ("P", "Cycle freeze panes: Cols 1..c -> Rows 1..r -> Both -> Off"),
        ("f / F", "Quick AND-stacked cell filter (== -> != -> off) / clear all filters"),
        ("s / S", "Cumulative multi-column sort (asc -> desc -> off) / clear all sorts"),
        ("i  (2x i)", "Column stats drawer; 2nd tap promotes full freq / 10-bin hist to >"),
        (", / p / m / . / t", "Per-tab format: commas, %/bps, K/M/B, 0-6dp, UPPER/lower/Proper"),
        ("0", "Reset in context: table formats/view -> browse/ collapse all -> Session sort"),
        ("u", "Undo last view change (filter, sort, format, zoom, pin, 0, :refresh)"),
        ("v  (Esc)", "Cycle selection: Block -> Row -> Col -> Off (live Count/Sum/Avg; Esc snaps to anchor)"),
        ("c / a / E / Ctrl+y", "Copy cell/selection (+headers), copy all (+headers), export raw (E), copy CLI (Ctrl+y)"),
        ("Ctrl+w / Ctrl+l / Ctrl+t", "Cycle: Terminal -> Top -> > -> Session (Ctrl+w) | Session (Ctrl+l) | Terminal (Ctrl+t)"),
        ("? / qq", "Toggle this table help (?) / qq exits from any non-typing pane"),
    ]
    return pl.DataFrame(
        {
            "key": [r[0] for r in table_rows],
            "description": [r[1] for r in table_rows],
        }
    )


