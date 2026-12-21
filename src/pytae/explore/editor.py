"""Lightweight script-editor tab (`:edit` / `:run`) for `pytae -i`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import polars as pl

from .execution import _run_py_magic, _run_sql_magic, _text_to_output_df
from .terminal import _err_line
from .themes import _OUTPUT_TAB, _Theme

_PY_KEYWORDS = frozenset({
    "and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del",
    "elif", "else", "except", "False", "finally", "for", "from", "global", "if", "import",
    "in", "is", "lambda", "None", "nonlocal", "not", "or", "pass", "raise", "return",
    "True", "try", "while", "with", "yield",
})
_SQL_KEYWORDS = frozenset({
    "SELECT", "FROM", "WHERE", "JOIN", "INNER", "LEFT", "RIGHT", "FULL", "OUTER", "ON",
    "GROUP", "BY", "ORDER", "ASC", "DESC", "HAVING", "LIMIT", "OFFSET", "AS", "AND", "OR",
    "NOT", "IN", "IS", "NULL", "CASE", "WHEN", "THEN", "ELSE", "END", "DISTINCT", "UNION",
    "ALL", "WITH", "COUNT", "SUM", "AVG", "MIN", "MAX", "CAST", "BETWEEN", "LIKE",
})
_PY_DEDENT_WORDS = frozenset({"return", "break", "continue", "pass", "raise"})

_PY_TOKEN_RE = re.compile(
    r'(#.*$|"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|\b[A-Za-z_][A-Za-z0-9_]*\b|\b\d+(?:\.\d+)?\b)'
)
_SQL_TOKEN_RE = re.compile(
    r"(--.*$|'(?:''|[^'])*'|\"(?:\\.|[^\"\\])*\"|\b[A-Za-z_][A-Za-z0-9_]*\b|\b\d+(?:\.\d+)?\b)"
)

_C_COMMENT = "\x1b[90m"
_C_STRING = "\x1b[32m"
_C_KEYWORD = "\x1b[34m"
_C_NUMBER = "\x1b[33m"
_C_RESET = "\x1b[0m"


def _detect_lang(name_or_path: str) -> str:
    ext = Path(name_or_path).suffix.lower()
    if ext == ".sql":
        return "sql"
    if ext == ".py":
        return "py"
    return "text"


@dataclass
class EditorBuffer:
    """In-memory buffer state for a single `:edit` script tab."""

    name: str
    path: str | None = None
    lines: list[str] = field(default_factory=lambda: [""])
    cursor_row: int = 0
    cursor_col: int = 0
    row_offset: int = 0
    col_offset: int = 0
    dirty: bool = False
    lang: str = "py"
    sel_anchor: tuple[int, int] | None = None
    mark_active: bool = False

    def selection_bounds(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        if self.sel_anchor is None:
            return None
        cur = (self.cursor_row, self.cursor_col)
        if self.sel_anchor == cur:
            return None
        return (self.sel_anchor, cur) if self.sel_anchor <= cur else (cur, self.sel_anchor)

    def selected_text(self) -> str:
        bounds = self.selection_bounds()
        if bounds is None:
            return ""
        (r0, c0), (r1, c1) = bounds
        if r0 == r1:
            return self.lines[r0][c0:c1]
        parts = [self.lines[r0][c0:]]
        parts.extend(self.lines[r0 + 1 : r1])
        parts.append(self.lines[r1][:c1])
        return "\n".join(parts)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @classmethod
    def from_file(cls, file_path: Path, name: str | None = None) -> EditorBuffer:
        resolved = file_path.resolve()
        content = resolved.read_text(encoding="utf-8") if resolved.exists() else ""
        lines = content.splitlines() if content else [""]
        return cls(
            name=name or resolved.name,
            path=str(resolved),
            lines=lines,
            dirty=False,
            lang=_detect_lang(resolved.name),
        )

    @classmethod
    def new_scratch(cls, name: str = "scratch.py", lang: str | None = None) -> EditorBuffer:
        return cls(
            name=name,
            path=None,
            lines=[""],
            dirty=False,
            lang=lang or _detect_lang(name),
        )

    def save(self, target_path: str | None = None) -> str:
        dest = target_path or self.path or str(Path.cwd() / self.name)
        p = Path(dest).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.text + ("\n" if self.lines else ""), encoding="utf-8")
        self.path = str(p)
        self.dirty = False
        return str(p)

    def clamp_cursor(self) -> None:
        if not self.lines:
            self.lines = [""]
        self.cursor_row = max(0, min(self.cursor_row, len(self.lines) - 1))
        self.cursor_col = max(0, min(self.cursor_col, len(self.lines[self.cursor_row])))


def highlight_code_line(line: str, lang: str) -> str:
    """Apply lightweight ANSI syntax highlighting preserving visible character widths."""
    if lang == "py":
        def _rep_py(m: re.Match[str]) -> str:
            tok = m.group(1)
            if tok.startswith("#"):
                return f"{_C_COMMENT}{tok}{_C_RESET}"
            if tok[0] in ('"', "'"):
                return f"{_C_STRING}{tok}{_C_RESET}"
            if tok[0].isdigit():
                return f"{_C_NUMBER}{tok}{_C_RESET}"
            if tok in _PY_KEYWORDS:
                return f"{_C_KEYWORD}{tok}{_C_RESET}"
            return tok

        return _PY_TOKEN_RE.sub(_rep_py, line)
    if lang == "sql":
        def _rep_sql(m: re.Match[str]) -> str:
            tok = m.group(1)
            if tok.startswith("--"):
                return f"{_C_COMMENT}{tok}{_C_RESET}"
            if tok[0] in ('"', "'"):
                return f"{_C_STRING}{tok}{_C_RESET}"
            if tok[0].isdigit():
                return f"{_C_NUMBER}{tok}{_C_RESET}"
            if tok.upper() in _SQL_KEYWORDS:
                return f"{_C_KEYWORD}{tok}{_C_RESET}"
            return tok

        return _SQL_TOKEN_RE.sub(_rep_sql, line)
    return line


def _compute_newline_indent(buf: EditorBuffer) -> str:
    line = buf.lines[buf.cursor_row]
    before = line[: buf.cursor_col]
    cur_indent = len(before) - len(before.lstrip(" "))
    if buf.lang != "py":
        return " " * cur_indent
    stripped = before.strip()
    if stripped.endswith(":"):
        return " " * (cur_indent + 4)
    if stripped in _PY_DEDENT_WORDS or stripped.startswith(("return ", "raise ")):
        return " " * max(0, cur_indent - 4)
    return " " * cur_indent


def run_editor_buffer(st: Any, buf: EditorBuffer) -> None:
    """Execute *buf* against live session tables (`py_ns` + `tab_frames`)."""
    code = buf.text.strip()
    if not code:
        st.notice_msg = f"'{buf.name}' is empty"
        return
    try:
        if buf.lang == "sql":
            res_df = _run_sql_magic(code, st.tab_frames, st.py_ns)
            st.set_tab_df(_OUTPUT_TAB, res_df, cmd_label=f":run {buf.name}", activate=True)
            st.notice_msg = f"Ran '{buf.name}' -> '>' ({res_df.shape[0]:,}x{res_df.shape[1]})"
            return
        # Run `.py` scripts in an isolated namespace seeded only with live tables + pt/pl
        # so loop/temp variables and imports (e.g. `i`, `pd`) never leak into `st.py_ns`.
        run_ns: dict[str, Any] = {}
        assigned_tabs, py_out_df, py_text = _run_py_magic(
            code, run_ns, st.tab_frames, st.cmd_target_tab or st.title
        )
        for tab_n, df_val in assigned_tabs:
            st.set_tab_df(tab_n, df_val, cmd_label="", activate=False)
        if py_out_df is not None:
            st.set_tab_df(_OUTPUT_TAB, py_out_df, cmd_label=f":run {buf.name}", activate=True)
        elif py_text.strip():
            st.set_tab_df(
                _OUTPUT_TAB,
                _text_to_output_df(py_text.rstrip(), col_name="output"),
                cmd_label=f":run {buf.name}",
                activate=True,
            )
        if assigned_tabs:
            names = ", ".join(n for n, _ in assigned_tabs)
            st.notice_msg = f"Ran '{buf.name}' (updated: {names})"
        else:
            st.notice_msg = f"Ran '{buf.name}'"
    except Exception as exc:
        st.notice_msg = f"Run error ({buf.name}): {_err_line(exc)}"


def render_editor_viewport(
    buf: EditorBuffer,
    term_w: int,
    avail_rows: int,
    theme: _Theme,
    *,
    base_row: int,
    focused: bool,
) -> tuple[list[str], str]:
    """Render visible editor lines with a line-number gutter; return ``(lines, cursor_seq)``."""
    buf.clamp_cursor()
    total_lines = len(buf.lines)
    gutter_w = max(3, len(str(total_lines)))
    prefix_w = gutter_w + 3  # e.g. "  1 │ "
    code_w = max(10, term_w - prefix_w)

    if buf.cursor_row < buf.row_offset:
        buf.row_offset = buf.cursor_row
    elif buf.cursor_row >= buf.row_offset + avail_rows:
        buf.row_offset = buf.cursor_row - avail_rows + 1
    buf.row_offset = max(0, min(buf.row_offset, max(0, total_lines - avail_rows)))

    if buf.cursor_col < buf.col_offset:
        buf.col_offset = buf.cursor_col
    elif buf.cursor_col >= buf.col_offset + code_w:
        buf.col_offset = buf.cursor_col - code_w + 1

    rendered: list[str] = []
    sel_bounds = buf.selection_bounds()
    for i in range(avail_rows):
        abs_r = buf.row_offset + i
        if abs_r >= total_lines:
            rendered.append(f"\x1b[2K{' ' * gutter_w} {theme.rule}│\x1b[0m")
            continue
        raw_line = buf.lines[abs_r]
        vis_raw = raw_line[buf.col_offset : buf.col_offset + code_w]
        if sel_bounds is not None:
            (sr0, sc0), (sr1, sc1) = sel_bounds
            if sr0 <= abs_r <= sr1:
                s_start = (sc0 if abs_r == sr0 else 0) - buf.col_offset
                s_end = (sc1 if abs_r == sr1 else len(raw_line)) - buf.col_offset
                s_start = max(0, min(s_start, len(vis_raw)))
                s_end = max(s_start, min(s_end, len(vis_raw)))
                vis_hl = (
                    highlight_code_line(vis_raw[:s_start], buf.lang)
                    + f"{theme.block_sel}{vis_raw[s_start:s_end]}\x1b[0m"
                    + highlight_code_line(vis_raw[s_end:], buf.lang)
                )
            else:
                vis_hl = highlight_code_line(vis_raw, buf.lang)
        else:
            vis_hl = highlight_code_line(vis_raw, buf.lang)
        num_str = str(abs_r + 1).rjust(gutter_w)
        num_style = theme.idx_sel if (focused and abs_r == buf.cursor_row) else theme.idx
        rendered.append(f"\x1b[2K{num_style}{num_str}\x1b[0m {theme.rule}│\x1b[0m {vis_hl}")

    cur_screen_r = base_row + (buf.cursor_row - buf.row_offset)
    cur_screen_c = 1 + prefix_w + (buf.cursor_col - buf.col_offset)
    cursor_seq = f"\x1b[{cur_screen_r};{cur_screen_c}H\x1b[?25h" if focused else "\x1b[?25l"
    return rendered, cursor_seq


def handle_editor_key(st: Any, buf: EditorBuffer, key: str, visible_rows: int, copy_fn: Any = None) -> None:
    """Handle one keypress while an editor tab is focused."""
    buf.clamp_cursor()
    if key in ("shift_up", "shift_down"):
        if buf.sel_anchor is None:
            buf.sel_anchor = (
                (buf.cursor_row, 0)
                if key == "shift_down"
                else (buf.cursor_row, len(buf.lines[buf.cursor_row]))
            )
        if key == "shift_up":
            buf.cursor_row = max(0, buf.cursor_row - 1)
        else:
            buf.cursor_row = min(len(buf.lines) - 1, buf.cursor_row + 1)
        # Snap selection endpoint to full-line boundaries
        if buf.cursor_row >= buf.sel_anchor[0]:
            buf.sel_anchor = (buf.sel_anchor[0], 0)
            buf.cursor_col = len(buf.lines[buf.cursor_row])
        else:
            buf.sel_anchor = (buf.sel_anchor[0], len(buf.lines[buf.sel_anchor[0]]))
            buf.cursor_col = 0
        return
    if key in ("shift_left", "shift_right"):
        if buf.sel_anchor is None:
            buf.sel_anchor = (buf.cursor_row, buf.cursor_col)
        if key == "shift_left":
            if buf.cursor_col > 0:
                buf.cursor_col -= 1
            elif buf.cursor_row > 0:
                buf.cursor_row -= 1
                buf.cursor_col = len(buf.lines[buf.cursor_row])
        elif key == "shift_right":
            cur_line = buf.lines[buf.cursor_row]
            if buf.cursor_col < len(cur_line):
                buf.cursor_col += 1
            elif buf.cursor_row < len(buf.lines) - 1:
                buf.cursor_row += 1
                buf.cursor_col = 0
        return
    if key == "\x00":  # Ctrl+Space: toggle universal mark/selection mode (works on every terminal)
        if buf.mark_active or buf.sel_anchor is not None:
            buf.mark_active = False
            buf.sel_anchor = None
            st.notice_msg = "Selection cleared"
        else:
            buf.mark_active = True
            buf.sel_anchor = (buf.cursor_row, buf.cursor_col)
            st.notice_msg = "Select ON (arrows to highlight, Ctrl+c to copy, Ctrl+Space to cancel)"
        return
    if key in ("up", "down", "left", "right", "home", "end", "page_up", "page_down"):
        if not buf.mark_active:
            buf.sel_anchor = None
    if key == "up":
        buf.cursor_row = max(0, buf.cursor_row - 1)
        buf.clamp_cursor()
    elif key == "down":
        buf.cursor_row = min(len(buf.lines) - 1, buf.cursor_row + 1)
        buf.clamp_cursor()
    elif key == "left":
        if buf.cursor_col > 0:
            buf.cursor_col -= 1
        elif buf.cursor_row > 0:
            buf.cursor_row -= 1
            buf.cursor_col = len(buf.lines[buf.cursor_row])
    elif key == "right":
        cur_line = buf.lines[buf.cursor_row]
        if buf.cursor_col < len(cur_line):
            buf.cursor_col += 1
        elif buf.cursor_row < len(buf.lines) - 1:
            buf.cursor_row += 1
            buf.cursor_col = 0
    elif key == "home":
        buf.cursor_col = 0
    elif key == "end":
        buf.cursor_col = len(buf.lines[buf.cursor_row])
    elif key == "page_up":
        buf.cursor_row = max(0, buf.cursor_row - max(1, visible_rows))
        buf.clamp_cursor()
    elif key == "page_down":
        buf.cursor_row = min(len(buf.lines) - 1, buf.cursor_row + max(1, visible_rows))
        buf.clamp_cursor()
    elif key == "enter":
        indent = _compute_newline_indent(buf)
        cur_line = buf.lines[buf.cursor_row]
        before = cur_line[: buf.cursor_col]
        after = cur_line[buf.cursor_col :]
        buf.lines[buf.cursor_row] = before
        buf.lines.insert(buf.cursor_row + 1, indent + after)
        buf.cursor_row += 1
        buf.cursor_col = len(indent)
        buf.dirty = True
    elif key == "tab":
        spaces = 4 - (buf.cursor_col % 4)
        cur_line = buf.lines[buf.cursor_row]
        buf.lines[buf.cursor_row] = cur_line[: buf.cursor_col] + (" " * spaces) + cur_line[buf.cursor_col :]
        buf.cursor_col += spaces
        buf.dirty = True
    elif key == "backspace":
        cur_line = buf.lines[buf.cursor_row]
        if buf.cursor_col > 0:
            before = cur_line[: buf.cursor_col]
            if before.strip() == "" and buf.cursor_col >= 4:
                drop = buf.cursor_col % 4 or 4
                buf.lines[buf.cursor_row] = cur_line[: buf.cursor_col - drop] + cur_line[buf.cursor_col :]
                buf.cursor_col -= drop
            else:
                buf.lines[buf.cursor_row] = cur_line[: buf.cursor_col - 1] + cur_line[buf.cursor_col :]
                buf.cursor_col -= 1
            buf.dirty = True
        elif buf.cursor_row > 0:
            prev_line = buf.lines[buf.cursor_row - 1]
            buf.cursor_col = len(prev_line)
            buf.lines[buf.cursor_row - 1] = prev_line + cur_line
            buf.lines.pop(buf.cursor_row)
            buf.cursor_row -= 1
            buf.dirty = True
    elif key == "delete":
        cur_line = buf.lines[buf.cursor_row]
        if buf.cursor_col < len(cur_line):
            buf.lines[buf.cursor_row] = cur_line[: buf.cursor_col] + cur_line[buf.cursor_col + 1 :]
            buf.dirty = True
        elif buf.cursor_row < len(buf.lines) - 1:
            buf.lines[buf.cursor_row] = cur_line + buf.lines.pop(buf.cursor_row + 1)
            buf.dirty = True
    elif key == "\x13":  # Ctrl-S: save buffer
        try:
            saved = buf.save()
            st.notice_msg = f"Saved '{Path(saved).name}'"
        except Exception as exc:
            st.notice_msg = f"Save error: {_err_line(exc)}"
    elif key == "\x01" and copy_fn is not None:  # Ctrl-A: copy all pure code (no line numbers)
        if copy_fn(buf.text):
            st.notice_msg = f"Copied all ({len(buf.lines)} line(s))"
        else:
            st.notice_msg = "Clipboard unavailable"
    elif key == "ctrl_c":  # Ctrl-C: copy selected code (no line numbers) if selection active
        sel_txt = buf.selected_text()
        if sel_txt and copy_fn is not None:
            if copy_fn(sel_txt):
                st.notice_msg = f"Copied selection ({len(sel_txt)} chars)"
            else:
                st.notice_msg = "Clipboard unavailable"
            buf.mark_active = False
            buf.sel_anchor = None
        elif sel_txt:
            st.notice_msg = "Clipboard unavailable"
        else:
            buf.mark_active = False
            buf.sel_anchor = None
    elif key in ("\x04", "\x12", "f5"):  # Ctrl-D / Ctrl-R / F5: run script
        run_editor_buffer(st, buf)
    elif key == "\x0f":  # Ctrl-O: switch to `>` output tab
        st.activate_tab(_OUTPUT_TAB, restore_view=True, update_target=False, clear_selection=True)
    elif key == "\x0c":  # Ctrl-L: Variables HUD
        st.cmd_pane_open = True
        st.cmd_mode = False
        st.vars_mode = True
        st.grid_cursor_visible = False
    elif key == "shift_tab":
        real_tabs = st.real_tabs
        if len(real_tabs) > 1 and st.title in real_tabs:
            idx = (real_tabs.index(st.title) + 1) % len(real_tabs)
            st.activate_tab(real_tabs[idx], restore_view=True, update_target=True, clear_selection=True)
    elif key == "esc":  # Esc: focus `:` Terminal (keeps `:` free for Python syntax)
        st.cmd_mode = True
        st.cmd_pane_open = True
        st.vars_mode = False
        st.grid_cursor_visible = False
    elif len(key) == 1 and key.isprintable():
        cur_line = buf.lines[buf.cursor_row]
        buf.lines[buf.cursor_row] = cur_line[: buf.cursor_col] + key + cur_line[buf.cursor_col :]
        buf.cursor_col += 1
        buf.dirty = True


def _empty_editor_frame() -> pl.DataFrame:
    return pl.DataFrame()
