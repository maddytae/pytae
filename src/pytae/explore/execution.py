"""In-process Pytae CLI, `%py`, `%sql`, `!shell` execution and command-editor helpers."""

from __future__ import annotations

import ast
import contextlib
import io
import os
import re
from pathlib import Path
from typing import Any

import polars as pl

from .shell_runner import (
    _ANSI_ESCAPE_RE,
    _MAX_SHELL_OUTPUT_LINES,
    _BgShellJob,
    _check_shell_builtin_or_guard,
    _is_interactive_shell_cmd,
    _poll_ctrl_c,
    _read_shell_history,
    _run_shell_cmd,
    _start_bg_shell_job,
    _terminate_proc_tree,
)
from .themes import _OUTPUT_TAB

__all__ = [
    "_ANSI_ESCAPE_RE",
    "_MAX_SHELL_OUTPUT_LINES",
    "_BgShellJob",
    "_check_shell_builtin_or_guard",
    "_is_interactive_shell_cmd",
    "_poll_ctrl_c",
    "_read_shell_history",
    "_run_shell_cmd",
    "_start_bg_shell_job",
    "_terminate_proc_tree",
]


def _cursor_line_col(buf: str, cursor: int) -> tuple[list[str], int, int]:
    """Return ``(lines, line_idx, col_idx)`` for *cursor* inside multi-line *buf*."""
    cursor = max(0, min(cursor, len(buf)))
    lines = buf.split("\n")
    pos = 0
    for idx, line in enumerate(lines):
        end = pos + len(line)
        if cursor <= end:
            return lines, idx, cursor - pos
        pos = end + 1  # +1 for '\n'
    return lines, len(lines) - 1, len(lines[-1])


def _line_col_to_cursor(lines: list[str], line_idx: int, col_idx: int) -> int:
    """Convert ``(line_idx, col_idx)`` back into a flat character offset."""
    line_idx = max(0, min(line_idx, len(lines) - 1))
    col_idx = max(0, min(col_idx, len(lines[line_idx])))
    return sum(len(lines[i]) + 1 for i in range(line_idx)) + col_idx

def _flatten_pipeline_cmd(cmd: str) -> str:
    """Collapse a multi-line pipeline command (and optional trailing '\\') into a single CLI string."""
    return " ".join(line.rstrip("\\").strip() for line in cmd.splitlines() if line.strip())


_TAB_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$")
_COLON_CMDS_FOR_COMPLETION: tuple[str, ...] = (
    ":active_color", ":active_tab_color", ":banner_color", ":banner_text_color", ":clear_vars", ":drop", ":drop_derived",
    ":browse", ":edit", ":help", ":load", ":load_session", ":q", ":refresh", ":reload", ":rename", ":replace",
    ":save_session", ":sessions",
    ":tables", ":tab_banner_color", ":w", ":y",
)
_CLI_FLAGS_FOR_COMPLETION: tuple[str, ...] = (
    "-agg", "-alias", "-arrange", "-assert", "-bar", "-by", "-clean_columns",
    "-cols", "-complete", "-concat", "-corr", "-count", "-describe", "-diff",
    "-distinct", "-dropna", "-dtype", "-dups", "-explode", "-facet", "-fillna",
    "-filter", "-freq", "-glimpse", "-head", "-hist", "-join", "-long", "-mask",
    "-meta", "-mutate", "-nulls", "-o", "-outliers", "-pivot", "-plot", "-rename",
    "-sample", "-scatter", "-schema", "-select", "-set", "-shape", "-sql",
    "-tail", "-unmask", "-wide",
)


def _complete_shell_path(buf: str, cursor: int) -> tuple[str, int, str]:
    """Tab-complete local file and directory paths for `sh>` mode and `:load`."""
    before = buf[:cursor]
    # Walk back to the nearest unquoted separator (handles `cd my dir` when quoted)
    start = cursor
    in_quote = ""
    for ch in before:
        if ch in ("\"", "'"):
            in_quote = "" if in_quote == ch else (ch if not in_quote else in_quote)
    if in_quote:
        q_pos = before.rfind(in_quote)
        start = q_pos + 1
    else:
        while start > 0 and before[start - 1] not in " \t\n":
            start -= 1
    raw_tok = before[start:cursor]
    sep = "\\" if ("\\" in raw_tok and "/" not in raw_tok) else os.sep
    expanded = os.path.expanduser(raw_tok)
    if expanded.endswith(("/", "\\")):
        dir_part = expanded
        base_prefix = ""
        tok_dir_prefix = raw_tok
    else:
        head, base_prefix = os.path.split(expanded)
        dir_part = head or "."
        tok_head = raw_tok[: len(raw_tok) - len(base_prefix)] if base_prefix else raw_tok
        tok_dir_prefix = tok_head
    try:
        entries = sorted(os.listdir(dir_part))
    except OSError:
        return buf, cursor, ""
    show_hidden = base_prefix.startswith(".")
    candidates: list[str] = []
    for name in entries:
        if not show_hidden and name.startswith("."):
            continue
        if name.startswith(base_prefix):
            full = os.path.join(dir_part, name)
            candidates.append(name + (sep if os.path.isdir(full) else ""))
    if not candidates and base_prefix:
        low = base_prefix.lower()
        for name in entries:
            if not show_hidden and name.startswith("."):
                continue
            if name.lower().startswith(low):
                full = os.path.join(dir_part, name)
                candidates.append(name + (sep if os.path.isdir(full) else ""))
    if not candidates:
        return buf, cursor, ""
    if len(candidates) == 1:
        chosen = tok_dir_prefix + candidates[0]
        return buf[:start] + chosen + buf[cursor:], start + len(chosen), ""
    common = os.path.commonprefix(candidates)
    chosen = tok_dir_prefix + common
    new_buf = buf[:start] + chosen + buf[cursor:] if len(common) > len(base_prefix) else buf
    new_cur = start + len(chosen) if len(common) > len(base_prefix) else cursor
    preview = ", ".join(candidates[:6]) + (", ..." if len(candidates) > 6 else "")
    return new_buf, new_cur, f"Matches: {preview}"


def _complete_cmd_token(
    buf: str,
    cursor: int,
    col_names: list[str],
    tab_names: list[str],
    *,
    file_linked_tabs: list[str] | None = None,
) -> tuple[str, int, str]:
    """Tab-complete `:cmds`, CLI flags, column names (including spaces), or tab aliases before *cursor*.

    Returns ``(new_buf, new_cursor, notice_msg)``.
    """
    before = buf[:cursor]
    stripped_before = before.lstrip()
    if stripped_before.startswith(":"):
        lead_ws = len(before) - len(stripped_before)
        if " " not in stripped_before and "\t" not in stripped_before and "\n" not in stripped_before:
            c_prefix = stripped_before
            c_matches = [c for c in _COLON_CMDS_FOR_COMPLETION if c.startswith(c_prefix)]
            if not c_matches:
                c_matches = [c for c in _COLON_CMDS_FOR_COMPLETION if c.lower().startswith(c_prefix.lower())]
            if not c_matches:
                return buf, cursor, ""
            if len(c_matches) == 1:
                chosen = c_matches[0]
                return buf[:lead_ws] + chosen + buf[cursor:], lead_ws + len(chosen), ""
            common = os.path.commonprefix(c_matches)
            new_buf = buf[:lead_ws] + common + buf[cursor:] if len(common) > len(c_prefix) else buf
            new_cur = lead_ws + len(common) if len(common) > len(c_prefix) else cursor
            preview = ", ".join(c_matches[:6]) + (", ..." if len(c_matches) > 6 else "")
            return new_buf, new_cur, f"Matches: {preview}"
        cmd_head = stripped_before.split(None, 1)[0].lower()
        if cmd_head in (":load", ":load_session", ":edit", ":save_session", ":w"):
            return _complete_shell_path(buf, cursor)
        if cmd_head in (":reload", ":refresh", ":drop", ":rename"):
            arg_start = cursor
            while arg_start > 0 and buf[arg_start - 1] not in " \t\n,":
                arg_start -= 1
            arg_prefix = buf[arg_start:cursor]
            real_pool = [t for t in tab_names if t != _OUTPUT_TAB]
            arg_pool = (
                [t for t in (file_linked_tabs or []) if t in real_pool]
                if cmd_head == ":reload"
                else real_pool
            )
            a_matches = [t for t in arg_pool if t.startswith(arg_prefix)]
            if not a_matches and arg_prefix:
                a_matches = [t for t in arg_pool if t.lower().startswith(arg_prefix.lower())]
            if not a_matches:
                return buf, cursor, ""
            if len(a_matches) == 1:
                chosen = a_matches[0]
                return buf[:arg_start] + chosen + buf[cursor:], arg_start + len(chosen), ""
            common = os.path.commonprefix(a_matches)
            new_buf = buf[:arg_start] + common + buf[cursor:] if len(common) > len(arg_prefix) else buf
            new_cur = arg_start + len(common) if len(common) > len(arg_prefix) else cursor
            preview = ", ".join(a_matches[:6]) + (", ..." if len(a_matches) > 6 else "")
            return new_buf, new_cur, f"Matches: {preview}"

    # 0. Multi-table flags (-diff, -join, -concat): complete open tab aliases (excluding `>`),
    #    including when the argument prefix is empty (e.g. `-diff <Tab>`).
    prev_flag_m = re.search(r"(?:^|\s)(-diff|-join|-concat)\s+([^-\n]*)$", before)
    if prev_flag_m is not None:
        arg_start = cursor
        while arg_start > 0 and buf[arg_start - 1] not in " \t\n,\"'`()=:":
            arg_start -= 1
        arg_prefix = buf[arg_start:cursor]
        tab_pool = [t for t in tab_names if t != _OUTPUT_TAB]
        t_matches = [t for t in tab_pool if t.startswith(arg_prefix)]
        if not t_matches and arg_prefix:
            t_matches = [t for t in tab_pool if t.lower().startswith(arg_prefix.lower())]
        if t_matches:
            if len(t_matches) == 1:
                chosen = t_matches[0]
                return buf[:arg_start] + chosen + buf[cursor:], arg_start + len(chosen), ""
            common = os.path.commonprefix(t_matches)
            new_buf = buf[:arg_start] + common + buf[cursor:] if len(common) > len(arg_prefix) else buf
            new_cur = arg_start + len(common) if len(common) > len(arg_prefix) else cursor
            preview = ", ".join(t_matches[:6]) + (", ..." if len(t_matches) > 6 else "")
            return new_buf, new_cur, f"Matches: {preview}"

    # 1. Check space-inclusive prefix back to nearest structural delimiter for column names with spaces
    #    (e.g. `-pivot "r=col f<Tab>` or `-select "a, col <Tab>`).
    wide_start = cursor
    while wide_start > 0 and buf[wide_start - 1] not in "\t\n,\"'`()=:":
        wide_start -= 1
    while wide_start < cursor and buf[wide_start] == " ":
        wide_start += 1
    wide_prefix = buf[wide_start:cursor]

    start = cursor
    matches: list[str] = []
    prefix = ""
    if wide_prefix and " " in wide_prefix:
        spaced_cols = [c for c in col_names if " " in c]
        matches = [c for c in spaced_cols if c.startswith(wide_prefix)]
        if not matches:
            wlow = wide_prefix.lower()
            matches = [c for c in spaced_cols if c.lower().startswith(wlow)]
        if matches:
            start = wide_start
            prefix = wide_prefix

    # 2. Fallback to standard single-word token completion (CLI flags, columns, tab aliases)
    if not matches:
        start = cursor
        while start > 0 and buf[start - 1] not in " \t\n,\"'`()=:":
            start -= 1
        prefix = buf[start:cursor]
        if not prefix:
            return buf, cursor, ""

        pool: list[str] = (
            list(_CLI_FLAGS_FOR_COMPLETION)
            if prefix.startswith("-")
            else list(dict.fromkeys([*col_names, *tab_names]))
        )
        matches = [c for c in pool if c.startswith(prefix)]
        if not matches:
            low = prefix.lower()
            matches = [c for c in pool if c.lower().startswith(low)]
        if not matches:
            return buf, cursor, ""

    if len(matches) == 1:
        chosen = matches[0]
        return buf[:start] + chosen + buf[cursor:], start + len(chosen), ""

    common = os.path.commonprefix(matches)
    if len(common) > len(prefix):
        new_buf = buf[:start] + common + buf[cursor:]
        new_cur = start + len(common)
    else:
        new_buf, new_cur = buf, cursor
    preview = ", ".join(matches[:6]) + (", ..." if len(matches) > 6 else "")
    return new_buf, new_cur, f"Matches: {preview}"


def _expand_at_vars(cmd: str, py_ns: dict[str, Any] | None) -> str:
    """Substitute ``@var`` references from session ``py_ns`` (scalars/lists) into Pytae CLI commands.

    Skips email-like tokens (preceded by alnum/underscore/dot).
    """
    if not py_ns or "@" not in cmd:
        return cmd

    def _repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in py_ns:
            return match.group(0)
        val = py_ns[name]
        if isinstance(val, (str, bool, int, float)) or val is None:
            return repr(val)
        if isinstance(val, (list, tuple, set)):
            return repr(list(val))
        return match.group(0)

    return re.sub(r"(?<![A-Za-z0-9_.])@([A-Za-z_][A-Za-z0-9_]*)", _repl, cmd)


def _parse_file_load_rhs(rhs: str, tab_names: set[str]) -> tuple[str, dict[str, Any]] | None:
    """Parse a pure file/sample load RHS like ``sales.parquet`` or ``report.xlsx -opts 'sheet=Feb'``.

    Returns ``(resolved_source_path, read_opts)`` or ``None`` if *rhs* is a table reference or pipeline.
    """
    from pytae._cli_eval import _split_cli_tokens
    from pytae.cli_parsing import parse_reader_opts, resolve_input_path
    from pytae.readers import is_db_or_cloud_uri

    rhs_clean = rhs.strip()
    if not rhs_clean or rhs_clean in tab_names or rhs_clean.startswith("-"):
        return None
    tokens = _split_cli_tokens(rhs_clean)
    if not tokens:
        return None
    raw_path = tokens[0].strip("\"'")
    if not raw_path or raw_path in tab_names or raw_path.startswith("-") or raw_path.lower() == "clip":
        return None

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
            # Any other CLI flag or extra positional arg means this is a pipeline, not a pure file load
            return None

    if raw_path.startswith("sample:") or is_db_or_cloud_uri(raw_path):
        resolved = raw_path
    else:
        p_str = resolve_input_path(raw_path)
        try:
            resolved = str(Path(p_str).resolve()) if not any(ch in p_str for ch in "*?[") else p_str
        except OSError:
            resolved = p_str
    return resolved, read_opts


def _read_db_table_df(db_path: Path, table_name: str, nrows: int | None = None) -> pl.DataFrame:
    """Read a table or view from a SQLite or DuckDB file into a Polars DataFrame (read-only)."""
    escaped = table_name.replace('"', '""')
    limit_sql = f" LIMIT {int(nrows)}" if nrows is not None else ""
    if db_path.suffix.lower() == ".duckdb":
        import duckdb

        con = duckdb.connect(str(db_path), read_only=True)
        try:
            return con.execute(f'SELECT * FROM "{escaped}"{limit_sql}').pl()
        finally:
            con.close()
    import sqlite3

    con_s = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = con_s.execute(f'SELECT * FROM "{escaped}"{limit_sql}')
        cols = [d[0] for d in (cur.description or ())]
        rows = cur.fetchall()
        if not cols:
            return pl.DataFrame()
        if not rows:
            return pl.DataFrame({c: [] for c in cols})
        return pl.DataFrame(rows, schema=cols, orient="row")
    finally:
        con_s.close()


def _reload_source_df(source_path: str, read_opts: dict[str, Any] | None = None) -> pl.DataFrame:
    """Reload a file-linked or ``sample:*`` table using its saved source path and reader options."""
    opts = dict(read_opts or {})
    nrows = opts.pop("nrows", None)
    db_table = opts.pop("db_table", None)
    if db_table is not None:
        return _read_db_table_df(Path(source_path), str(db_table), nrows=int(nrows) if nrows is not None else None)
    if source_path.startswith("sample:"):
        import pytae as pt

        sample_name = source_path[7:].strip().removesuffix(".parquet")
        df_s = _extract_polars(pt.sample(sample_name))
        return df_s.head(int(nrows)) if nrows is not None else df_s

    from pytae.cli_parsing import resolve_input_path
    from pytae.readers import get_reader, is_db_or_cloud_uri

    target: Any = source_path if is_db_or_cloud_uri(source_path) else resolve_input_path(source_path)
    sep_val = opts.pop("sep", None) or opts.pop("delimiter", None)
    enc_val = opts.pop("encoding", None)
    chunk_val = opts.pop("chunk_size", None)
    sheet_name_val = opts.pop("sheet_name", None) or opts.pop("sheet", None)
    reader_kwargs: dict[str, Any] = dict(opts)
    if sep_val is not None:
        reader_kwargs["sep"] = sep_val
    if enc_val is not None:
        reader_kwargs["encoding"] = enc_val
    if chunk_val is not None:
        reader_kwargs["chunk_size"] = chunk_val
    if sheet_name_val is not None:
        reader_kwargs["sheet_name"] = sheet_name_val
    reader = get_reader(target, **reader_kwargs)
    return reader.to_polars(nrows=nrows)


def _read_clipboard_df() -> pl.DataFrame:
    """Read a tabular dataset from the OS clipboard (TSV/Excel/whitespace) into a Polars DataFrame."""
    import pandas as pd

    clip_df = pd.read_clipboard()
    if clip_df is None or clip_df.empty:
        raise ValueError("Clipboard does not contain tabular data")
    return pl.from_pandas(clip_df)


def _load_or_eval_tab_rhs(
    raw_df: pl.DataFrame,
    rhs: str,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Evaluate the RHS of ``name = <path | sample:name | clip | pipeline>`` inside the ``:`` prompt."""
    rhs_clean = rhs.strip()
    if not rhs_clean:
        raise ValueError("empty assignment target")
    if tables and rhs_clean in tables:
        return tables[rhs_clean], None
    if rhs_clean.strip("\"'").lower() == "clip":
        return _read_clipboard_df(), None
    parsed_file = _parse_file_load_rhs(rhs_clean, set(tables or ()))
    if parsed_file is not None:
        src_path, src_opts = parsed_file
        return _reload_source_df(src_path, src_opts), None
    return _run_pipeline_cmd(raw_df, rhs_clean, tables=tables, py_ns=py_ns)


def _run_pipeline_cmd(
    raw_df: pl.DataFrame,
    cmd: str,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Execute a Pytae CLI pipeline string against *raw_df* (exposed as ``data``) and optional named *tables*.

    Returns ``(result_polars_df, status_text)`` where ``result_polars_df`` is None if the
    command produced non-tabular output (e.g. ``-shape`` or ``-o file.parquet``).
    """
    flat_cmd = _expand_at_vars(_flatten_pipeline_cmd(cmd), py_ns)
    if re.search(r"(?:^|\s)-(?:i|explore|browse)(?:\s|$)", flat_cmd):
        raise ValueError("nested -i is not supported inside ':' prompt")

    from pytae._cli_eval import eval_cli
    from pytae.dataframe import DataFrame as PytaeDataFrame

    ns: dict[str, Any] = {}
    if tables:
        for tname, tdf in tables.items():
            ns[tname] = PytaeDataFrame(tdf)
    active_key = "pytae_active_table"
    while active_key in ns:
        active_key += "_"
    ns[active_key] = PytaeDataFrame(raw_df)

    from pytae.cli_parsing import resolve_input_path

    first_tok = flat_cmd.split(None, 1)[0] if flat_cmd else ""
    first_clean = first_tok.strip("\"'")
    resolved_first = resolve_input_path(first_clean) if (first_clean and not first_clean.startswith("-")) else ""
    from pytae.readers import is_db_or_cloud_uri

    is_alias_input = "=" in first_clean and not first_clean.startswith("=")
    if (
        first_tok in ns
        or first_tok in ("-join", "-concat", "-sql")
        or first_clean.startswith("sample:")
        or is_db_or_cloud_uri(first_clean)
        or is_alias_input
        or (resolved_first and Path(resolved_first).is_file())
    ):
        full_cmd = flat_cmd
    elif first_tok.startswith("-"):
        full_cmd = f"{active_key} {flat_cmd}"
    else:
        _meta_hints = {
            "browse": ":browse",
            "load": ":load",
            "edit": ":edit",
            "reload": ":reload",
            "refresh": ":refresh",
            "drop_derived": ":drop_derived",
            "tables": ":tables",
            "quit": ":q",
        }
        hint = _meta_hints.get(first_clean.lower())
        if hint:
            raise ValueError(f"Unknown command '{first_clean}' (did you mean '{hint}'?)")
        raise ValueError(
            f"Unknown command or table '{first_clean}' "
            "(use -flag, :cmd, %py, %sql, !shell, or name = ...)"
        )

    buf_out = io.StringIO()
    buf_err = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            res = eval_cli(full_cmd, ns)
    except SystemExit as exc:
        err_text = (buf_err.getvalue() or buf_out.getvalue()).strip()
        first_line = err_text.splitlines()[-1] if err_text else f"exit code {exc.code}"
        raise ValueError(first_line) from None

    if isinstance(res, pl.DataFrame):
        return res, None
    if isinstance(res, pl.LazyFrame):
        return res.collect(), None
    if isinstance(res, PytaeDataFrame):
        inner = res._df.collect() if isinstance(res._df, pl.LazyFrame) else res._df
        return inner, None
    if hasattr(res, "to_polars") and callable(res.to_polars):
        return res.to_polars(), None

    err_text = buf_err.getvalue().strip()
    if err_text:
        raise ValueError(err_text.splitlines()[-1])
    out_text = buf_out.getvalue().strip("\n")
    if out_text.strip():
        first_stripped = out_text.lstrip()
        if first_stripped.startswith(("pytae:", "pytae error:", "Error:")):
            raise ValueError(out_text.strip().splitlines()[-1])
        return None, out_text
    if res is not None:
        return None, str(res)
    return None, "Command completed"


def _apply_view(
    raw_df: pl.DataFrame,
    pipeline_cmd: str | None,
    sort_col: str | None,
    sort_descending: bool,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Apply active Pytae CLI pipeline (always against *raw_df* / *tables*) and sort order."""
    out: pl.DataFrame = raw_df
    status_text: str | None = None
    if pipeline_cmd:
        res_df, status_text = _run_pipeline_cmd(raw_df, pipeline_cmd, tables=tables, py_ns=py_ns)
        if res_df is None:
            return None, status_text
        out = res_df
    if sort_col and sort_col in out.columns:
        out = out.sort(sort_col, descending=sort_descending)
    return out, status_text


def _extract_polars(obj: Any) -> pl.DataFrame:
    """Convert any supported DataFrame-like object into an eager ``pl.DataFrame``."""
    if isinstance(obj, pl.DataFrame):
        return obj
    if isinstance(obj, pl.LazyFrame):
        return obj.collect()
    if hasattr(obj, "to_polars") and callable(obj.to_polars):
        return obj.to_polars()
    if hasattr(obj, "_df"):
        inner = obj._df
        return inner.collect() if isinstance(inner, pl.LazyFrame) else inner
    if hasattr(obj, "_eager_df") and callable(obj._eager_df):
        return obj._eager_df()
    return pl.DataFrame(obj)



def _maybe_extract_polars(obj: Any) -> pl.DataFrame | None:
    """Return an eager ``pl.DataFrame`` if *obj* is a Polars, Pytae, or Pandas DataFrame; else None."""
    if isinstance(obj, pl.DataFrame):
        return obj
    if isinstance(obj, pl.LazyFrame):
        return obj.collect()
    inner = getattr(obj, "_df", None)
    if isinstance(inner, pl.DataFrame):
        return inner
    if isinstance(inner, pl.LazyFrame):
        return inner.collect()
    obj_cls = type(obj)
    if obj_cls.__module__.startswith("pandas") and obj_cls.__name__ == "DataFrame":
        return pl.from_pandas(obj)
    return None


def _run_py_magic(
    code: str,
    py_ns: dict[str, Any],
    tab_frames: dict[str, pl.DataFrame],
    active_tab: str,
) -> tuple[list[tuple[str, pl.DataFrame]], pl.DataFrame | None, str]:
    """Execute persistent Python code inside `pytae -i` (`%py`).

    Returns ``(assigned_tabs, last_expr_df, text_output)``.
    Any newly created/reassigned DataFrame variable (e.g. ``foo = ...``) is returned in
    ``assigned_tabs`` so it auto-creates/updates tab ``foo``.
    """
    import pytae as _pt

    py_ns.setdefault("pt", _pt)
    py_ns.setdefault("pl", pl)
    for t_k, t_df in tab_frames.items():
        if t_k != _OUTPUT_TAB and t_k.isidentifier():
            py_ns[t_k] = _pt.DataFrame(t_df)
    if active_tab and active_tab in tab_frames and active_tab != _OUTPUT_TAB and "df" not in tab_frames:
        py_ns["df"] = _pt.DataFrame(tab_frames[active_tab])

    prev_ids: dict[str, int] = {k: id(v) for k, v in py_ns.items()}
    tree = ast.parse(code, mode="exec")

    # Track top-level assigned variable order so the last assigned DataFrame tab gets focus
    assigned_order: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    assigned_order.append(tgt.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            assigned_order.append(node.target.id)

    buf = io.StringIO()
    last_val: Any = None
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last_expr = ast.Expression(body=tree.body[-1].value)
                exec_mod = ast.Module(body=tree.body[:-1], type_ignores=[])
                if exec_mod.body:
                    exec(compile(exec_mod, "<%py>", "exec"), py_ns)
                last_val = eval(compile(last_expr, "<%py>", "eval"), py_ns)
            else:
                exec(compile(tree, "<%py>", "exec"), py_ns)
        except SystemExit as exc:
            if exc.code not in (None, 0):
                print(f"[exit {exc.code}]")

    skip_names = {"pt", "pl", "__builtins__"}
    if "df" not in tab_frames:
        skip_names.add("df")
    assigned_tabs: list[tuple[str, pl.DataFrame]] = []
    seen_tab_k: set[str] = set()
    # Preserve assignment order first, then any remaining new/updated DataFrame variables
    ordered_keys = list(dict.fromkeys(assigned_order + list(py_ns.keys())))
    for k in ordered_keys:
        if k in skip_names or k.startswith("_") or k in seen_tab_k or k not in py_ns:
            continue
        if k not in prev_ids or id(py_ns[k]) != prev_ids[k]:
            maybe_df = _maybe_extract_polars(py_ns[k])
            if maybe_df is not None:
                assigned_tabs.append((k, maybe_df))
                seen_tab_k.add(k)

    out_df = _maybe_extract_polars(last_val) if last_val is not None else None
    text_out = buf.getvalue().rstrip()
    if out_df is None and last_val is not None:
        val_repr = repr(last_val)
        text_out = f"{text_out}\n{val_repr}".strip() if text_out else val_repr
    return assigned_tabs, out_df, text_out


_SQL_FILE_REF_RE = re.compile(
    r"(\b(?:FROM|JOIN)\s+)"
    r"""(?:'([^']+\.(?:parquet|pq|csv|tsv|ipc|feather|jsonl|ndjson|xlsx|xlsm|xls|sas7bdat))'"""
    r"""|"([^"]+\.(?:parquet|pq|csv|tsv|ipc|feather|jsonl|ndjson|xlsx|xlsm|xls|sas7bdat))\""""
    r"""|([^\s,;()]+\.(?:parquet|pq|csv|tsv|ipc|feather|jsonl|ndjson|xlsx|xlsm|xls|sas7bdat)))""",
    re.IGNORECASE,
)


def _register_sql_file_refs(
    sql_body: str,
    ctx: pl.SQLContext,
    tab_frames: dict[str, Any],
    *,
    csv_infer_schema: bool = True,
) -> str:
    """Resolve quoted/unquoted file paths after `FROM`/`JOIN` and register them lazily in *ctx*."""
    registered: dict[str, str] = {}

    def _replace(m: re.Match[str]) -> str:
        prefix = m.group(1)
        raw_p = m.group(2) or m.group(3) or m.group(4) or ""
        if raw_p in tab_frames:
            return m.group(0)
        from pytae.cli_parsing import resolve_input_path

        resolved = Path(resolve_input_path(raw_p))
        key = str(resolved)
        if key in registered:
            return f"{prefix}{registered[key]}"
        if not resolved.exists():
            return m.group(0)
        alias = f"__pytae_file_{len(registered)}"
        ext = resolved.suffix.lower()
        if ext in (".parquet", ".pq"):
            ctx.register(alias, pl.scan_parquet(resolved))
        elif ext == ".csv":
            if csv_infer_schema:
                ctx.register(alias, pl.scan_csv(resolved, infer_schema_length=10_000))
            else:
                ctx.register(alias, pl.scan_csv(resolved, infer_schema=False))
        elif ext == ".tsv":
            if csv_infer_schema:
                ctx.register(alias, pl.scan_csv(resolved, separator="\t", infer_schema_length=10_000))
            else:
                ctx.register(alias, pl.scan_csv(resolved, separator="\t", infer_schema=False))
        elif ext in (".ipc", ".feather"):
            ctx.register(alias, pl.scan_ipc(resolved))
        elif ext in (".jsonl", ".ndjson"):
            ctx.register(alias, pl.scan_ndjson(resolved))
        else:
            ctx.register(alias, _reload_source_df(str(resolved), None))
        registered[key] = alias
        return f"{prefix}{alias}"

    return _SQL_FILE_REF_RE.sub(_replace, sql_body)


def _run_sql_magic(
    sql_body: str,
    tab_frames: dict[str, pl.DataFrame],
    active_tab: str,
) -> pl.DataFrame:
    """Execute multi-line SQL (`%sql` / `.sql`) across loaded tabs and disk file paths via Polars SQLContext."""
    if not sql_body.strip():
        raise ValueError("Empty %sql query")

    def _build_ctx() -> pl.SQLContext:
        c = pl.SQLContext()
        for t_k, t_df in tab_frames.items():
            if t_k != _OUTPUT_TAB and t_k.isidentifier():
                c.register(t_k, t_df)
        if active_tab and active_tab in tab_frames and active_tab != _OUTPUT_TAB and "df" not in tab_frames:
            c.register("df", tab_frames[active_tab])
        return c

    ctx = _build_ctx()
    resolved_sql = _register_sql_file_refs(sql_body, ctx, tab_frames, csv_infer_schema=True)
    try:
        res = ctx.execute(resolved_sql, eager=True)
    except pl.exceptions.ComputeError as exc:
        if "could not parse" not in str(exc).lower():
            raise
        ctx = _build_ctx()
        resolved_sql = _register_sql_file_refs(sql_body, ctx, tab_frames, csv_infer_schema=False)
        res = ctx.execute(resolved_sql, eager=True)
    return res if isinstance(res, pl.DataFrame) else res.collect()



def _text_to_output_df(text: str, cmd_hint: str = "", col_name: str = "output") -> pl.DataFrame:
    """Convert text/inspect/shell/error output into a clean Polars DataFrame for the `[output]` tab."""
    raw_lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.rstrip()]
    if not raw_lines:
        return pl.DataFrame({col_name: ["(ok)"]})
    hint_low = cmd_hint.lower()
    if "-cols" in hint_low:
        return pl.DataFrame({"column": raw_lines})
    if "-dtype" in hint_low:
        cols_d: list[str] = []
        types_d: list[str] = []
        parsed_ok = True
        for ln in raw_lines:
            parts = ln.rsplit(None, 1)
            if len(parts) == 2:
                cols_d.append(parts[0].strip())
                types_d.append(parts[1].strip())
            else:
                parsed_ok = False
                break
        if parsed_ok and cols_d:
            return pl.DataFrame({"column": cols_d, "dtype": types_d})
    return pl.DataFrame({col_name: raw_lines})


