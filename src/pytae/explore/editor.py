"""Lightweight script-editor tab (`:edit` / `Ctrl+d`) for `pytae -i`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import polars as pl

from .execution import _run_sql_magic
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
_PYTAE_TOKEN_RE = re.compile(
    r'(#.*$|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|(?:^|\s)(-[A-Za-z_][A-Za-z0-9_]*)|%(?:pytae|py|sql)\b|:[A-Za-z_][A-Za-z0-9_]*\b|\b\d+(?:\.\d+)?\b)'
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
    if ext == ".sh":
        return "sh"
    if ext == ".pytae":
        return "pytae"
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
    editing: bool = False
    lang: str = "py"
    find_mode: bool = False
    find_query: str = ""
    find_matches: list[tuple[int, int]] = field(default_factory=list)
    find_pos: int = 0
    jump_mode: bool = False
    jump_buf: str = ""
    selected_all: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @classmethod
    def from_file(cls, file_path: Path, name: str | None = None) -> EditorBuffer:
        resolved = file_path.resolve()
        content = resolved.read_text(encoding="utf-8", errors="replace") if resolved.exists() else ""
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
            editing=True,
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
    if lang == "sh":
        s_line = line.lstrip()
        if s_line.startswith("#"):
            return f"{_C_COMMENT}{line}{_C_RESET}"
        return line
    if lang == "pytae":
        def _rep_pytae(m: re.Match[str]) -> str:
            tok = m.group(1)
            flag_g = m.group(2)
            if flag_g is not None:
                lead = tok[: len(tok) - len(flag_g)]
                return f"{lead}{_C_KEYWORD}{flag_g}{_C_RESET}"
            if tok.startswith("#"):
                return f"{_C_COMMENT}{tok}{_C_RESET}"
            if tok[0] in ('"', "'"):
                return f"{_C_STRING}{tok}{_C_RESET}"
            if tok[0] in ("%", ":"):
                return f"{_C_KEYWORD}{tok}{_C_RESET}"
            if tok[0].isdigit():
                return f"{_C_NUMBER}{tok}{_C_RESET}"
            return tok

        return _PYTAE_TOKEN_RE.sub(_rep_pytae, line)
    return line


def _compute_newline_indent(buf: EditorBuffer) -> str:
    if buf.lang == "pytae":
        return ""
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


def _split_pytae_statements(text: str) -> list[str]:
    """Split a ``.pytae`` script into executable statements (ignores `#` comments/blanks, joins `\\`)."""
    stmts: list[str] = []
    cur: list[str] = []
    for raw_ln in text.splitlines():
        stripped = raw_ln.strip()
        if not cur and (not stripped or stripped.startswith("#")):
            continue
        if stripped.startswith("#") and not cur:
            continue
        if stripped.endswith("\\"):
            cur.append(raw_ln.rstrip()[:-1].rstrip())
        else:
            cur.append(raw_ln)
            stmt = "\n".join(cur).strip()
            if stmt:
                stmts.append(stmt)
            cur = []
    if cur:
        stmt = "\n".join(cur).strip()
        if stmt:
            stmts.append(stmt)
    return stmts


def run_pytae_script_headless(script_text: str, source_name: str = "<stdin>") -> int:
    """Execute a ``.pytae`` script (or stdin heredoc) headlessly, printing the final table to stdout."""
    import sys

    from .cmd_handlers import _exec_cmd_expr
    from .state import _ExploreState

    stmts = _split_pytae_statements(script_text)
    if not stmts:
        return 0

    st = _ExploreState(
        tab_names=[_OUTPUT_TAB],
        tab_frames={_OUTPUT_TAB: pl.DataFrame()},
        title=_OUTPUT_TAB,
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab=_OUTPUT_TAB,
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        shell_mode=False,
    )
    for idx_s, stmt in enumerate(stmts, start=1):
        try:
            bare = stmt.strip()
            if bare in st.tab_frames and bare != _OUTPUT_TAB:
                st.set_tab_df(_OUTPUT_TAB, st.tab_frames[bare], cmd_label=bare)
            else:
                _exec_cmd_expr(st, stmt)
        except Exception as exc:
            sys.stderr.write(f"pytae error ({source_name}, stmt {idx_s}): {_err_line(exc)}\n")
            return 1

    out_df = st.tab_frames.get(_OUTPUT_TAB)
    if (out_df is None or (out_df.height == 0 and out_df.width == 0)) and st.last_source_tab in st.tab_frames:
        out_df = st.tab_frames[st.last_source_tab]
    if out_df is not None and (out_df.height > 0 or out_df.width > 0):
        sys.stdout.write(f"{out_df}\n")
    return 0


def run_editor_buffer(st: Any, buf: EditorBuffer) -> None:
    """Execute *buf*: `.sql` and `.pytae` against live tables; `.py`/`.sh` via the streaming terminal runner."""
    from .cmd_handlers import _exec_cmd_expr, _run_shell_streaming

    code = buf.text.strip()
    if not code:
        st.notice_msg = f"'{buf.name}' is empty"
        return
    try:
        if buf.lang == "pytae":
            stmts = _split_pytae_statements(buf.text)
            if not stmts:
                st.notice_msg = f"'{buf.name}' has no executable statements"
                return
            st.last_source_tab = buf.name
            prev_shell = st.shell_mode
            st.shell_mode = False
            try:
                for idx_s, stmt in enumerate(stmts, start=1):
                    try:
                        _exec_cmd_expr(st, stmt)
                    except Exception as exc:
                        st.notice_msg = f"Error in '{buf.name}' (stmt {idx_s}): {_err_line(exc)}"
                        return
            finally:
                st.shell_mode = prev_shell
            st.notice_msg = f"Ran '{buf.name}' ({len(stmts)} statement(s))"
            return
        if buf.lang == "sql":
            res_df = _run_sql_magic(code, st.tab_frames, st.cmd_target_tab or st.title)
            st.last_source_tab = buf.name
            st.set_tab_df(_OUTPUT_TAB, res_df, cmd_label=f":run {buf.name}", activate=True)
            st.notice_msg = f"Ran '{buf.name}' -> '>' ({res_df.shape[0]:,}x{res_df.shape[1]})"
            return
        if buf.lang == "sh":
            import os
            import shutil
            import sys
            import tempfile

            tmp_sh: Path | None = None
            if buf.path:
                run_sh = Path(buf.path).resolve()
                if buf.dirty:
                    buf.save()
            else:
                fd, raw_tmp = tempfile.mkstemp(prefix="pytae_run_", suffix=".sh")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(buf.text)
                tmp_sh = Path(raw_tmp)
                run_sh = tmp_sh
            shell_exe = shutil.which("bash") or (shutil.which("sh") if sys.platform != "win32" else None)
            if not shell_exe:
                if tmp_sh is not None:
                    tmp_sh.unlink(missing_ok=True)
                st.notice_msg = "bash not found on PATH — run .sh from Git Bash"
                return
            st.last_source_tab = buf.name
            st.activate_tab(_OUTPUT_TAB, restore_view=True, update_target=False, clear_selection=True)
            try:
                _run_shell_streaming(st, f'!"{shell_exe}" "{run_sh}"', f":run {buf.name}", tmp_path=tmp_sh)
            finally:
                if tmp_sh is not None and st.bg_job is None:
                    tmp_sh.unlink(missing_ok=True)
            return
        ext_low = Path(buf.name).suffix.lower()
        if ext_low in (".bat", ".cmd"):
            import os
            import sys
            import tempfile

            if sys.platform != "win32":
                st.notice_msg = f"{ext_low} scripts run on Windows only"
                return
            tmp_bat: Path | None = None
            if buf.path:
                run_bat = Path(buf.path).resolve()
                if buf.dirty:
                    buf.save()
            else:
                fd, raw_tmp = tempfile.mkstemp(prefix="pytae_run_", suffix=ext_low)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(buf.text)
                tmp_bat = Path(raw_tmp)
                run_bat = tmp_bat
            st.last_source_tab = buf.name
            st.activate_tab(_OUTPUT_TAB, restore_view=True, update_target=False, clear_selection=True)
            try:
                _run_shell_streaming(st, f'!cmd /c "{run_bat}"', f":run {buf.name}", tmp_path=tmp_bat)
            finally:
                if tmp_bat is not None and st.bg_job is None:
                    tmp_bat.unlink(missing_ok=True)
            return
        if buf.lang != "py":
            st.notice_msg = "Run supports .py, .pytae, .sql, .sh, .bat, and .cmd files"
            return
        import sys
        import tempfile

        tmp_path: Path | None = None
        if buf.path:
            run_path = Path(buf.path).resolve()
            if buf.dirty:
                buf.save()
        else:
            fd, raw_tmp = tempfile.mkstemp(prefix="pytae_run_", suffix=".py")
            import os

            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(buf.text)
            tmp_path = Path(raw_tmp)
            run_path = tmp_path
        st.last_source_tab = buf.name
        st.activate_tab(_OUTPUT_TAB, restore_view=True, update_target=False, clear_selection=True)
        try:
            _run_shell_streaming(st, f'!"{sys.executable}" "{run_path}"', f":run {buf.name}", tmp_path=tmp_path)
        finally:
            if tmp_path is not None and st.bg_job is None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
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
    show_line_numbers: bool = True,
) -> tuple[list[str], str]:
    """Render visible editor lines with optional line-number gutter; return ``(lines, cursor_seq)``."""
    buf.clamp_cursor()
    total_lines = len(buf.lines)
    gutter_w = max(3, len(str(total_lines))) if show_line_numbers else 0
    prefix_w = (gutter_w + 3) if show_line_numbers else 0  # e.g. "  1 │ "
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
    for i in range(avail_rows):
        abs_r = buf.row_offset + i
        if abs_r >= total_lines:
            if show_line_numbers:
                rendered.append(f"\x1b[2K{' ' * gutter_w} {theme.rule}│\x1b[0m")
            else:
                rendered.append("\x1b[2K")
            continue
        raw_line = buf.lines[abs_r]
        vis_raw = raw_line[buf.col_offset : buf.col_offset + code_w]
        vis_hl = f"{theme.block_sel}{vis_raw}\x1b[0m" if (focused and buf.selected_all) else highlight_code_line(vis_raw, buf.lang)
        if show_line_numbers:
            num_str = str(abs_r + 1).rjust(gutter_w)
            num_style = theme.idx_sel if (focused and abs_r == buf.cursor_row) else theme.idx
            rendered.append(f"\x1b[2K{num_style}{num_str}\x1b[0m {theme.rule}│\x1b[0m {vis_hl}")
        else:
            rendered.append(f"\x1b[2K{vis_hl}")

    cur_screen_r = base_row + (buf.cursor_row - buf.row_offset)
    cur_screen_c = 1 + prefix_w + (buf.cursor_col - buf.col_offset)
    if focused:
        cursor_shape = "\x1b[5 q" if buf.editing else "\x1b[6 q"
        cursor_seq = f"\x1b[{cur_screen_r};{cur_screen_c}H{cursor_shape}\x1b[?25h"
    else:
        cursor_seq = "\x1b[0 q\x1b[?25l"
    return rendered, cursor_seq


def _find_in_editor(buf: EditorBuffer, query: str) -> list[tuple[int, int]]:
    """Return case-insensitive ``(row, col)`` matches of *query* across ``buf.lines``."""
    if not query:
        return []
    needle = query.lower()
    matches: list[tuple[int, int]] = []
    for r_idx, line in enumerate(buf.lines):
        low = line.lower()
        start = 0
        while True:
            pos = low.find(needle, start)
            if pos == -1:
                break
            matches.append((r_idx, pos))
            start = pos + max(1, len(needle))
    return matches


def _jump_to_editor_match(buf: EditorBuffer, match_idx: int) -> tuple[int, int]:
    """Move cursor to ``buf.find_matches[match_idx % len]`` and return ``(row, col)``."""
    buf.find_pos = match_idx % len(buf.find_matches)
    r_idx, c_idx = buf.find_matches[buf.find_pos]
    buf.cursor_row = r_idx
    buf.cursor_col = c_idx
    buf.clamp_cursor()
    return r_idx, c_idx


def handle_editor_key(st: Any, buf: EditorBuffer, key: str, visible_rows: int, copy_fn: Any = None) -> bool:
    """Handle one keypress while an editor tab is focused (VIEW mode by default from browse/, EDIT via `i` or `:edit`). Returns True to exit."""
    buf.clamp_cursor()
    st.notice_msg = ""
    if not buf.editing:
        if buf.find_mode:
            if key == "esc":
                buf.find_mode = False
                return False
            if key == "enter":
                buf.find_mode = False
                q = buf.find_query
                if not q:
                    buf.find_matches = []
                    buf.find_pos = 0
                    return False
                matches = _find_in_editor(buf, q)
                buf.find_matches = matches
                if not matches:
                    buf.find_pos = 0
                    st.notice_msg = f"No matches for '{q}'"
                else:
                    cur_rc = (buf.cursor_row, buf.cursor_col)
                    first_i = next((i for i, rc in enumerate(matches) if rc >= cur_rc), 0)
                    r_hit, _ = _jump_to_editor_match(buf, first_i)
                    st.notice_msg = f"Match {buf.find_pos + 1}/{len(matches)} (line {r_hit + 1})"
                return False
            if key == "backspace":
                buf.find_query = buf.find_query[:-1]
                st.notice_msg = f"Find: {buf.find_query}"
                return False
            if len(key) == 1 and key.isprintable():
                buf.find_query += key
                st.notice_msg = f"Find: {buf.find_query}"
                return False
            st.notice_msg = f"Find: {buf.find_query}"
            return False
        if buf.jump_mode:
            if key == "esc":
                buf.jump_mode = False
                return False
            if key == "enter":
                buf.jump_mode = False
                raw = buf.jump_buf.strip()
                if not raw:
                    return False
                if not raw.isdigit():
                    st.notice_msg = f"Invalid line '{raw}'"
                    return False
                buf.cursor_row = max(0, min(int(raw) - 1, len(buf.lines) - 1))
                buf.cursor_col = 0
                buf.clamp_cursor()
                st.notice_msg = f"Line {buf.cursor_row + 1}/{len(buf.lines)}"
                return False
            if key == "backspace":
                buf.jump_buf = buf.jump_buf[:-1]
                st.notice_msg = f"Go to line: {buf.jump_buf}"
                return False
            if len(key) == 1 and key.isdigit():
                buf.jump_buf += key
                st.notice_msg = f"Go to line: {buf.jump_buf}"
                return False
            st.notice_msg = f"Go to line: {buf.jump_buf}"
            return False
        if st.quit_confirm:
            st.quit_confirm = False
            if key in ("q", "Q"):
                return True
            return False
        if key == "i":
            buf.editing = True
            return False
        if key == "/":
            buf.find_mode = True
            buf.find_query = ""
            st.notice_msg = "Find: "
            return False
        if key in ("n", "N") and buf.find_matches:
            step = 1 if key == "n" else -1
            r_hit, _ = _jump_to_editor_match(buf, buf.find_pos + step)
            st.notice_msg = f"Match {buf.find_pos + 1}/{len(buf.find_matches)} (line {r_hit + 1})"
            return False
        if key == "G":
            buf.jump_mode = True
            buf.jump_buf = ""
            st.notice_msg = "Go to line: "
            return False
        if key in ("up", "k"):
            buf.cursor_row = max(0, buf.cursor_row - 1)
            buf.clamp_cursor()
        elif key in ("down", "j"):
            buf.cursor_row = min(len(buf.lines) - 1, buf.cursor_row + 1)
            buf.clamp_cursor()
        elif key in ("left", "h"):
            if buf.cursor_col > 0:
                buf.cursor_col -= 1
            elif buf.cursor_row > 0:
                buf.cursor_row -= 1
                buf.cursor_col = len(buf.lines[buf.cursor_row])
        elif key in ("right", "l"):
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
        elif key in ("page_up", "U"):
            buf.cursor_row = max(0, buf.cursor_row - max(1, visible_rows))
            buf.clamp_cursor()
        elif key in ("page_down", "D"):
            buf.cursor_row = min(len(buf.lines) - 1, buf.cursor_row + max(1, visible_rows))
            buf.clamp_cursor()
        elif key == "\x01" and copy_fn is not None:
            if copy_fn(buf.text):
                st.notice_msg = f"Copied all ({len(buf.lines)} line(s))"
            else:
                st.notice_msg = "Clipboard unavailable"
        elif key == "\x0e":
            st.editor_line_numbers = not st.editor_line_numbers
        elif key in ("\x04", "\x12", "f5"):
            run_editor_buffer(st, buf)
        elif key == "\x18":
            closing = buf.name
            if closing in st.tab_names:
                st.tab_names.remove(closing)
            st.tab_frames.pop(closing, None)
            st.clear_tab_meta(closing, include_formats=True, include_sources=True)
            rem_real = st.real_tabs
            if rem_real:
                next_t = st.cmd_target_tab if st.cmd_target_tab in rem_real else rem_real[0]
                st.activate_tab(next_t, restore_view=True, update_target=True, clear_selection=True)
            else:
                st.activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
        elif key == "\x0f":
            st.last_source_tab = buf.name
            st.activate_tab(_OUTPUT_TAB, restore_view=True, update_target=False, clear_selection=True)
        elif key == ":":
            st.cmd_mode = True
            st.cmd_pane_open = True
            st.vars_mode = False
            st.grid_cursor_visible = False
        elif key == "esc":
            if st.cmd_pane_open:
                st.cmd_pane_open = False
                st.cmd_mode = False
                st.vars_mode = False
        elif key == "?":
            from .ui import _build_help_df

            st.set_tab_df(_OUTPUT_TAB, _build_help_df(scope="table"), cmd_label="?", clear_selection=True)
        elif key in ("q", "Q"):
            st.quit_confirm = True
            st.notice_msg = "Press q again to exit (any other key to cancel)"
        return False
    if buf.selected_all:
        if key in ("backspace", "delete"):
            buf.lines = [""]
            buf.cursor_row = 0
            buf.cursor_col = 0
            buf.row_offset = 0
            buf.col_offset = 0
            buf.dirty = True
            buf.selected_all = False
            st.notice_msg = "Cleared buffer"
            return False
        if key == "esc":
            buf.selected_all = False
            return False
        if key == "ctrl_c" and copy_fn is not None:
            if copy_fn(buf.text):
                st.notice_msg = f"Copied all ({len(buf.lines)} line(s))"
            else:
                st.notice_msg = "Clipboard unavailable"
            return False
        if key == "enter":
            buf.lines = ["", ""]
            buf.cursor_row = 1
            buf.cursor_col = 0
            buf.dirty = True
            buf.selected_all = False
            return False
        if len(key) == 1 and key.isprintable():
            buf.lines = [key]
            buf.cursor_row = 0
            buf.cursor_col = 1
            buf.dirty = True
            buf.selected_all = False
            return False
        if key != "\x01":
            buf.selected_all = False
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
            for b_st in st.tab_browsers.values():
                b_st.refresh()
            st.notice_msg = f"Saved '{Path(saved).name}'"
        except Exception as exc:
            st.notice_msg = f"Save error: {_err_line(exc)}"
    elif key == "\x01":  # Ctrl-A in EDIT: select all only (does NOT overwrite clipboard; Ctrl+c copies)
        buf.selected_all = True
        st.notice_msg = f"Selected all ({len(buf.lines)} line(s)) — Backspace/Del clear, Ctrl+c copy"
    elif key == "\x0e":  # Ctrl-N: toggle line-number gutter ON/OFF
        st.editor_line_numbers = not st.editor_line_numbers
    elif key in ("\x04", "\x12", "f5"):  # Ctrl-D / Ctrl-R / F5: run script
        run_editor_buffer(st, buf)
    elif key == "\x18":  # Ctrl-X: close active editor tab (keeps Shift+X typing 'X')
        closing = buf.name
        if closing in st.tab_names:
            st.tab_names.remove(closing)
        st.tab_frames.pop(closing, None)
        st.clear_tab_meta(closing, include_formats=True, include_sources=True)
        rem_real = st.real_tabs
        if rem_real:
            next_t = st.cmd_target_tab if st.cmd_target_tab in rem_real else rem_real[0]
            st.activate_tab(next_t, restore_view=True, update_target=True, clear_selection=True)
        else:
            st.activate_tab(_OUTPUT_TAB, restore_view=False, update_target=False, clear_selection=True)
    elif key == "\x0f":  # Ctrl-O: switch to `>` output tab (kept for direct unit tests)
        st.last_source_tab = buf.name
        st.activate_tab(_OUTPUT_TAB, restore_view=True, update_target=False, clear_selection=True)
    elif key == "esc":  # Esc: exit EDIT mode back to VIEW mode
        buf.editing = False
    elif len(key) == 1 and key.isprintable():
        cur_line = buf.lines[buf.cursor_row]
        buf.lines[buf.cursor_row] = cur_line[: buf.cursor_col] + key + cur_line[buf.cursor_col :]
        buf.cursor_col += 1
        buf.dirty = True
    return False


def _empty_editor_frame() -> pl.DataFrame:
    return pl.DataFrame()
