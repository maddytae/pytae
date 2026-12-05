"""Session export pruning, `%pt` fluent Python transpilation, and AST dead-code removal."""

from __future__ import annotations

import ast
import datetime
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

from pytae.workbench.system import is_dataframe

_INSPECTION_MAGICS = frozenset(
    {
        "status",
        "checkpoint",
        "checkpoints",
        "restore",
        "free",
        "export",
        "set",
        "exit",
        "quit",
        "whos",
        "who",
        "load_ext",
        "reload_ext",
        "unload_ext",
        "clear",
        "cls",
        "history",
        "hist",
        "lsmagic",
        "colors",
        "theme",
        "magic",
        "pinfo",
        "pdoc",
        "pwd",
        "ls",
    }
)


def _has_output_flag(cmd: str) -> bool:
    return bool(re.search(r"(?:^|\s)-o(?:\s|=)", cmd))


_PURE_INSPECTION_METHODS = frozenset(
    {
        # Interactive display / summary / ASCII previews
        "head",
        "tail",
        "glimpse",
        "schema",
        "describe",
        "cols",
        "nulls",
        "freq",
        "hist",
        "bar",
        "scatter",
        "corr",
        "info",
        "sample",
        "explain",
        "summary",
        "value_counts",
        "unique",
        "n_unique",
        "nunique",
        "null_count",
        "is_empty",
        "memory_usage",
        "estimated_size",
        # Immutable DataFrame query / transformation methods (no-op when unassigned)
        "filter",
        "select",
        "mutate",
        "rename",
        "arrange",
        "sort",
        "sort_values",
        "by",
        "group_by",
        "groupby",
        "agg",
        "distinct",
        "dups",
        "outliers",
        "count",
        "dropna",
        "fillna",
        "round",
        "complete",
        "explode",
        "pivot",
        "wide",
        "long",
        "join",
        "concat",
        "collect",
        "lazy",
        "to_pandas",
        "to_polars",
        "copy",
        "clone",
        "read",
        "scan",
        "query",
        "slice",
        "limit",
        "top_k",
        "bottom_k",
        "drop",
        "drop_nulls",
        "fill_null",
        "with_columns",
        "cast",
        "alias",
        "mean",
        "sum",
        "min",
        "max",
        "std",
        "median",
        "quantile",
    }
)

_PURE_BUILTIN_INSPECTION_FUNCS = frozenset(
    {
        "len",
        "type",
        "repr",
        "id",
        "dir",
        "help",
        "isinstance",
        "issubclass",
        "hasattr",
        "getattr",
        "bool",
        "int",
        "float",
        "str",
        "list",
        "tuple",
        "set",
        "dict",
        "sorted",
        "sum",
        "min",
        "max",
        "abs",
        "round",
    }
)


def _is_pure_expr(node: ast.AST) -> bool:
    """Return True if an AST expression is provably a side-effect-free interactive preview."""
    if isinstance(node, (ast.Name, ast.Constant)):
        return True
    if isinstance(node, (ast.Attribute, ast.Starred)):
        return _is_pure_expr(node.value)
    if isinstance(node, ast.Subscript):
        return _is_pure_expr(node.value) and _is_pure_expr(node.slice)
    if isinstance(node, ast.Slice):
        return all(_is_pure_expr(x) for x in (node.lower, node.upper, node.step) if x is not None)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_pure_expr(elt) for elt in node.elts)
    if isinstance(node, ast.Dict):
        return all(_is_pure_expr(k) for k in node.keys if k is not None) and all(
            _is_pure_expr(v) for v in node.values
        )
    if isinstance(node, ast.UnaryOp):
        return _is_pure_expr(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_pure_expr(node.left) and _is_pure_expr(node.right)
    if isinstance(node, ast.BoolOp):
        return all(_is_pure_expr(v) for v in node.values)
    if isinstance(node, ast.Compare):
        return _is_pure_expr(node.left) and all(_is_pure_expr(c) for c in node.comparators)
    if isinstance(node, ast.IfExp):
        return _is_pure_expr(node.test) and _is_pure_expr(node.body) and _is_pure_expr(node.orelse)
    if isinstance(node, ast.JoinedStr):
        return all(_is_pure_expr(v) for v in node.values)
    if isinstance(node, ast.FormattedValue):
        return _is_pure_expr(node.value)
    if isinstance(node, ast.Call):
        # Reject any call with inplace=True
        for kw in node.keywords:
            if kw.arg == "inplace" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                return False
        args_pure = all(_is_pure_expr(a) for a in node.args) and all(
            _is_pure_expr(kw.value) for kw in node.keywords
        )
        if not args_pure:
            return False
        if isinstance(node.func, ast.Attribute):
            return node.func.attr in _PURE_INSPECTION_METHODS and _is_pure_expr(node.func.value)
        if isinstance(node.func, ast.Name):
            return node.func.id in _PURE_BUILTIN_INSPECTION_FUNCS
        return False
    return False


def _is_pure_python_inspection(code: str) -> bool:
    """Return True if valid Python code contains only side-effect-free interactive previews."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    if not tree.body:
        return True
    for stmt in tree.body:
        if not isinstance(stmt, ast.Expr):
            return False
        if not _is_pure_expr(stmt.value):
            return False
    return True


def _is_skippable_cell(code: str) -> bool:
    """Return True if a cell is purely an inspection/meta magic or unassigned read-only preview."""
    lines = [ln.strip() for ln in code.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return True

    # Cell magic `%%pt` with no target var and no `-o` output flag is a read-only preview
    if lines[0].startswith("%%"):
        header_parts = lines[0][2:].split()
        magic_name = header_parts[0].lower() if header_parts else ""
        if magic_name in _INSPECTION_MAGICS:
            return True
        if magic_name == "pt":
            non_flag_targets = [tok for tok in header_parts[1:] if tok.isidentifier()]
            has_target = bool(non_flag_targets)
            body = " ".join(lines[1:])
            if not has_target and not _has_output_flag(body):
                return True
            return False
        return False

    all_magic_skippable = True
    for ln in lines:
        if ln.startswith("%"):
            rest = ln.lstrip("%")
            magic_name = rest.split(None, 1)[0].lower() if rest else ""
            if magic_name in _INSPECTION_MAGICS:
                continue
            if magic_name == "pt":
                # Unassigned `%pt ...` without `-o` is read-only exploration
                if not _has_output_flag(rest[2:]):
                    continue
                all_magic_skippable = False
                break
            all_magic_skippable = False
            break
        # Bare automagic commands (e.g. `exit -s maddy.py`, `status`, `checkpoint raw`, `restore`)
        first_tok = ln.split(None, 1)[0].lower()
        if first_tok in _INSPECTION_MAGICS and not ln.startswith(f"{first_tok}=") and not ln.startswith(f"{first_tok} ="):
            continue
        all_magic_skippable = False
        break

    if all_magic_skippable:
        return True

    return _is_pure_python_inspection(code)


_FLUENT_REQ_ARG_FLAGS: dict[str, str] = {
    "-filter": "filter",
    "-mutate": "mutate",
    "-select": "select",
    "-rename": "rename",
    "-by": "by",
    "-arrange": "arrange",
    "-explode": "explode",
    "-assert": "assert_",
    "-o": "to",
}

_FLUENT_OPT_ARG_FLAGS: dict[str, str] = {
    "-agg": "agg",
    "-distinct": "distinct",
    "-dups": "dups",
    "-outliers": "outliers",
    "-count": "count",
    "-dropna": "dropna",
    "-fillna": "fillna",
    "-head": "head",
    "-tail": "tail",
    "-sample": "sample",
}

_FLUENT_INT_FLAGS: dict[str, str] = {
    "-round": "round",
}


def _unquote_token(tok: str) -> str:
    if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
        return tok[1:-1]
    return tok


_NON_FILE_OUTPUT_TARGETS = frozenset(
    {
        "clip",
        "clipboard",
        "pandas",
        "pd",
        "polars",
        "pl",
        "pytae",
        "pt",
        "records",
        "rows",
        "dict",
        "dicts",
        "columns",
        "arrow",
        "pyarrow",
        "table",
        "numpy",
        "np",
    }
)


def _to_forward_slashes(p_str: str) -> str:
    """Normalize local path separators to portable forward slashes while preserving UNC paths."""
    if p_str.startswith("\\\\"):
        return p_str
    return p_str.replace("\\", "/")


def _is_windows_abs_path(p_str: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", p_str)) or p_str.startswith("\\\\")


def _is_explicit_full_path(p_str: str) -> bool:
    """Return True if the user explicitly wrote an absolute / home / drive / mount path."""
    if not p_str:
        return False
    if _is_windows_abs_path(p_str):
        return True
    if p_str.startswith(("~", "/", "file://", "FILE://")):
        return True
    return False


def _resolve_export_path(
    raw_path: str,
    *,
    relative_to: Path | None = None,
    _force_nt: bool = False,
    _force_wsl: bool = False,
) -> str:
    """Resolve a local input path to a canonical full forward-slash path (or relative to `relative_to`).

    Normalizes Git Bash (`/c/...`, `//c/...`), WSL (`/mnt/c/...`), Cygwin (`/cygdrive/c/...`),
    `file://` URLs, and Windows backslashes before resolving. Leaves non-file URIs (`s3://`,
    `https://`, `sqlite://`, ...), `sample:*`, `clip`, and UNC paths intact.
    """
    from pytae.cli_parsing import normalize_git_bash_path

    p_str = raw_path.strip()
    if not p_str:
        return raw_path
    low = p_str.lower()
    if low in ("clip", "clipboard") or low.startswith("sample:"):
        return p_str
    if "://" in p_str and not low.startswith("file://"):
        return p_str

    p_str = normalize_git_bash_path(p_str, _force_nt=_force_nt, _force_wsl=_force_wsl)

    # Preserve Windows drive / UNC paths cleanly when running on non-Windows hosts
    if _is_windows_abs_path(p_str):
        if sys.platform != "win32" and not _force_nt:
            return _to_forward_slashes(p_str)
        if _force_nt and sys.platform != "win32":
            return _to_forward_slashes(p_str)

    has_glob = any(ch in p_str for ch in "*?[]")
    if has_glob:
        # Resolve the static parent portion so glob patterns stay valid from any cwd
        parts = Path(os.path.expanduser(p_str)).parts
        static_parts: list[str] = []
        glob_parts: list[str] = []
        in_glob = False
        for part in parts:
            if not in_glob and any(ch in part for ch in "*?[]"):
                in_glob = True
            if in_glob:
                glob_parts.append(part)
            else:
                static_parts.append(part)
        base = Path(*static_parts).resolve() if static_parts else Path.cwd().resolve()
        resolved = base.joinpath(*glob_parts)
    else:
        resolved = Path(os.path.expanduser(p_str)).resolve()

    if relative_to is not None:
        try:
            return _to_forward_slashes(os.path.relpath(str(resolved), str(relative_to)))
        except ValueError:
            return _to_forward_slashes(str(resolved))
    return _to_forward_slashes(str(resolved))


def _resolve_output_export_path(
    raw_path: str,
    *,
    _force_nt: bool = False,
    _force_wsl: bool = False,
) -> str:
    """Keep relative output paths as typed; normalize explicit full paths (e.g. Git Bash / Windows)."""
    from pytae.cli_parsing import normalize_git_bash_path

    p_str = raw_path.strip()
    if not p_str:
        return raw_path
    low = p_str.lower()
    if low in _NON_FILE_OUTPUT_TARGETS:
        return p_str
    if "://" in p_str and not low.startswith("file://"):
        return p_str
    if _is_explicit_full_path(p_str):
        norm = normalize_git_bash_path(p_str, _force_nt=_force_nt, _force_wsl=_force_wsl)
        return _to_forward_slashes(norm)
    # Relative output path: stay relative as typed (normalize Windows backslashes if present)
    if "\\" in p_str and (sys.platform == "win32" or _force_nt):
        return _to_forward_slashes(p_str)
    return p_str


_PY_INPUT_CALL_PREFIXES = ("read", "scan")
_PY_INPUT_MOD_NAMES = frozenset({"pt", "pytae", "pd", "pandas", "pl", "polars"})
_PY_OUTPUT_METHODS = frozenset(
    {"to", "write", "write_parquet", "write_csv", "write_ipc", "to_csv", "to_parquet", "to_excel", "to_json", "save"}
)
_PY_INPUT_PATH_KWARGS = frozenset({"path", "source", "filepath_or_buffer", "io"})
_PY_OUTPUT_PATH_KWARGS = frozenset({"target", "path", "file", "path_or_buf"})


def _line_col_to_offset(source: str, lineno: int, col: int) -> int:
    """Convert 1-based AST `(lineno, col_offset)` (UTF-8 byte offset) to character index in `source`."""
    lines = source.splitlines(keepends=True)
    offset = sum(len(lines[i]) for i in range(lineno - 1))
    line_bytes = lines[lineno - 1].encode("utf-8")
    col_chars = len(line_bytes[:col].decode("utf-8", errors="ignore"))
    return offset + col_chars


def _resolve_python_io_paths(
    py_code: str,
    *,
    relative_to: Path | None = None,
    _force_nt: bool = False,
    _force_wsl: bool = False,
) -> str:
    """Resolve input path literals (`pt.read`/`scan`, `pd.read_*`, `pl.read_*`/`scan_*`) via AST;
    keep relative outputs (`.to()`, `.save()`, ...) relative unless an explicit full path was given.
    """
    try:
        tree = ast.parse(py_code)
    except SyntaxError:
        return py_code

    replacements: list[tuple[int, int, str]] = []  # (start_char, end_char, new_literal)

    def _schedule_node(node: ast.AST, *, is_output: bool) -> None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            orig_val = node.value
            new_val = (
                _resolve_output_export_path(orig_val, _force_nt=_force_nt, _force_wsl=_force_wsl)
                if is_output
                else _resolve_export_path(
                    orig_val, relative_to=relative_to, _force_nt=_force_nt, _force_wsl=_force_wsl
                )
            )
            if new_val != orig_val and node.lineno is not None and node.end_lineno is not None and node.end_col_offset is not None:
                start = _line_col_to_offset(py_code, node.lineno, node.col_offset)
                end = _line_col_to_offset(py_code, node.end_lineno, node.end_col_offset)
                replacements.append((start, end, repr(new_val)))
        elif not is_output and isinstance(node, (ast.List, ast.Tuple)):
            for elt in node.elts:
                _schedule_node(elt, is_output=False)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        attr = node.func.attr
        recv = node.func.value
        is_input_call = (
            isinstance(recv, ast.Name)
            and recv.id in _PY_INPUT_MOD_NAMES
            and (
                attr in _PY_INPUT_CALL_PREFIXES
                or attr.startswith("read_")
                or attr.startswith("scan_")
            )
        )
        if is_input_call:
            if node.args:
                _schedule_node(node.args[0], is_output=False)
            for kw in node.keywords:
                if kw.arg in _PY_INPUT_PATH_KWARGS:
                    _schedule_node(kw.value, is_output=False)
        elif attr in _PY_OUTPUT_METHODS:
            if node.args:
                _schedule_node(node.args[0], is_output=True)
            for kw in node.keywords:
                if kw.arg in _PY_OUTPUT_PATH_KWARGS:
                    _schedule_node(kw.value, is_output=True)

    if not replacements:
        return py_code

    # Apply replacements from back to front so offsets remain valid
    out = py_code
    for start, end, new_lit in sorted(replacements, key=lambda r: r[0], reverse=True):
        out = out[:start] + new_lit + out[end:]
    return out


def _resolve_eval_cli_paths(
    cmd: str,
    *,
    relative_to: Path | None = None,
    _force_nt: bool = False,
    _force_wsl: bool = False,
) -> str:
    """Resolve local input file paths inside `%pt` commands that fall back to `pt.eval_cli(...)`.

    Leaves in-memory table identifiers untouched and keeps relative `-o` outputs relative as typed.
    """
    try:
        raw_tokens = shlex.split(cmd, posix=False)
    except ValueError:
        return cmd
    if not raw_tokens:
        return cmd

    def _quote_cli_tok(orig_raw: str, new_val: str) -> str:
        if (
            len(orig_raw) >= 2
            and orig_raw[0] in ('"', "'")
            and orig_raw[-1] == orig_raw[0]
        ):
            q = orig_raw[0]
            if q not in new_val:
                return f"{q}{new_val}{q}"
        if any(ch in new_val for ch in " \t'\""):
            return shlex.quote(new_val)
        return new_val

    def _looks_like_file_token(tok: str) -> bool:
        if not tok or tok.startswith("-"):
            return False
        low = tok.lower()
        if low in ("clip", "clipboard") or low.startswith("sample:"):
            return False
        if "://" in tok and not low.startswith("file://"):
            return False
        return not tok.isidentifier()

    out_tokens = list(raw_tokens)
    first_unq = _unquote_token(raw_tokens[0])
    if _looks_like_file_token(first_unq):
        resolved = _resolve_export_path(
            first_unq, relative_to=relative_to, _force_nt=_force_nt, _force_wsl=_force_wsl
        )
        out_tokens[0] = _quote_cli_tok(raw_tokens[0], resolved)

    i = 1
    while i < len(raw_tokens):
        tok = _unquote_token(raw_tokens[i])
        low = tok.lower()
        if low in ("-join", "--join", "-concat", "--concat", "-diff", "--diff"):
            if i + 1 < len(raw_tokens):
                arg_unq = _unquote_token(raw_tokens[i + 1])
                parts = [p.strip() for p in arg_unq.split(",")]
                changed = False
                new_parts: list[str] = []
                for p in parts:
                    if _looks_like_file_token(p):
                        new_parts.append(
                            _resolve_export_path(
                                p, relative_to=relative_to, _force_nt=_force_nt, _force_wsl=_force_wsl
                            )
                        )
                        changed = True
                    else:
                        new_parts.append(p)
                if changed:
                    out_tokens[i + 1] = _quote_cli_tok(raw_tokens[i + 1], ",".join(new_parts))
                i += 2
                continue
        elif low in ("-o", "-output", "--output"):
            if i + 1 < len(raw_tokens):
                arg_unq = _unquote_token(raw_tokens[i + 1])
                resolved_out = _resolve_output_export_path(
                    arg_unq, _force_nt=_force_nt, _force_wsl=_force_wsl
                )
                if resolved_out != arg_unq:
                    out_tokens[i + 1] = _quote_cli_tok(raw_tokens[i + 1], resolved_out)
                i += 2
                continue
        i += 1

    return " ".join(out_tokens)


def _transpile_pt_to_fluent(cmd: str, *, relative_to: Path | None = None) -> str | None:
    """Transpile standard `%pt` CLI pipelines into idiomatic fluent Python, or return None to fall back."""
    try:
        raw_tokens = shlex.split(cmd, posix=False)
    except ValueError:
        return None
    if not raw_tokens:
        return None

    tokens = [_unquote_token(t) for t in raw_tokens]
    first = tokens[0]
    if first.startswith("-"):
        return None

    # Source expression
    m_sample = re.match(r"^sample:([A-Za-z0-9_.-]+)$", first)
    if m_sample:
        source_expr = f"pt.sample({m_sample.group(1)!r})"
    elif first.isidentifier() and first.lower() != "clip":
        source_expr = first
    else:
        resolved_first = _resolve_export_path(first, relative_to=relative_to)
        source_expr = f"pt.read({resolved_first!r})"

    if len(tokens) == 1:
        return source_expr

    steps: list[str] = []
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if not tok.startswith("-"):
            return None
        flag = tok.lower()
        val: str | None = None
        if "=" in flag:
            flag, _, eq_val = flag.partition("=")
            # Preserve original case for eq_val from tok
            val = tok.partition("=")[2]
            i += 1
        elif flag in _FLUENT_REQ_ARG_FLAGS or flag in _FLUENT_INT_FLAGS:
            if i + 1 >= len(tokens):
                return None
            val = tokens[i + 1]
            i += 2
        elif flag in _FLUENT_OPT_ARG_FLAGS:
            if i + 1 < len(tokens) and not tokens[i + 1].startswith("-"):
                val = tokens[i + 1]
                i += 2
            else:
                i += 1
        else:
            return None

        if flag in _FLUENT_REQ_ARG_FLAGS:
            assert val is not None
            out_val = _resolve_output_export_path(val) if flag == "-o" else val
            steps.append(f".{_FLUENT_REQ_ARG_FLAGS[flag]}({out_val!r})")
        elif flag in _FLUENT_INT_FLAGS:
            assert val is not None
            try:
                n = int(val)
            except ValueError:
                return None
            steps.append(f".{_FLUENT_INT_FLAGS[flag]}({n})")
        elif flag in _FLUENT_OPT_ARG_FLAGS:
            method = _FLUENT_OPT_ARG_FLAGS[flag]
            if val is None:
                steps.append(f".{method}()")
            elif flag in ("-head", "-tail", "-sample") and val.isdigit():
                steps.append(f".{method}({int(val)})")
            else:
                steps.append(f".{method}({val!r})")
        else:
            return None

    if len(steps) == 1:
        return f"{source_expr}{steps[0]}"
    joined = "\n    ".join([source_expr] + steps)
    return f"(\n    {joined}\n)"


def _rewrite_pt_cmd_to_python(
    cmd: str,
    target_var: str | None = None,
    *,
    relative_to: Path | None = None,
) -> str:
    """Convert a `%pt` / `%%pt` invocation into standalone valid Python."""
    stripped = cmd.strip()
    fluent = _transpile_pt_to_fluent(stripped, relative_to=relative_to)
    if fluent is not None:
        expr = fluent
    else:
        resolved_cmd = _resolve_eval_cli_paths(stripped, relative_to=relative_to)
        expr = f"pt.eval_cli({resolved_cmd!r}, locals())"
    if target_var:
        return f"{target_var} = {expr}"
    return expr


def _rewrite_cell_for_python(code: str, *, relative_to: Path | None = None) -> str:
    """Rewrite IPython `%pt` / `%%pt` magics into standalone valid Python for `.py` export."""
    lines = code.splitlines()
    if not lines:
        return ""
    first = lines[0].strip()
    if first.startswith("%%pt"):
        parts = first[4:].strip().split()
        is_sql = any(p in ("-sql", "--sql") for p in parts)
        target_var = next((p for p in parts if p.isidentifier()), None)
        if is_sql:
            sql_body = " ".join(ln.strip() for ln in lines[1:] if ln.strip())
            cmd_str = f"-sql {shlex.quote(sql_body)}"
            expr = f"pt.eval_cli({cmd_str!r}, locals())"
            return f"{target_var} = {expr}" if target_var else expr
        body = " ".join(
            ln.strip() for ln in lines[1:] if ln.strip() and not ln.strip().startswith("#")
        )
        return _rewrite_pt_cmd_to_python(body, target_var=target_var, relative_to=relative_to)

    has_any_magic = any(
        ln.strip().startswith("%")
        or re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*=\s*%pt\s+", ln.strip())
        for ln in lines
    )
    if not has_any_magic:
        return _resolve_python_io_paths(code, relative_to=relative_to)

    out_lines: list[str] = []
    py_buf: list[str] = []

    def _flush_py_buf() -> None:
        if py_buf:
            out_lines.append(_resolve_python_io_paths("\n".join(py_buf), relative_to=relative_to))
            py_buf.clear()

    for raw_ln in lines:
        ln = raw_ln.strip()
        m_assign = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*%pt\s+(.+)$", ln)
        if m_assign:
            _flush_py_buf()
            indent = raw_ln[: len(raw_ln) - len(raw_ln.lstrip())]
            out_lines.append(
                indent
                + _rewrite_pt_cmd_to_python(
                    m_assign.group(2), target_var=m_assign.group(1), relative_to=relative_to
                )
            )
            continue
        m_bare = re.match(r"^%pt\s+(.+)$", ln)
        if m_bare:
            _flush_py_buf()
            indent = raw_ln[: len(raw_ln) - len(raw_ln.lstrip())]
            out_lines.append(indent + _rewrite_pt_cmd_to_python(m_bare.group(1), relative_to=relative_to))
            continue
        if ln.startswith("%"):
            _flush_py_buf()
            # Comment out any other IPython magic so exported .py is always valid Python
            out_lines.append(f"# {raw_ln}")
            continue
        py_buf.append(raw_ln)
    _flush_py_buf()
    return "\n".join(out_lines)


def _substitute_ns_vars(token: str, ns: dict[str, Any]) -> str:
    """Substitute `@var` references in CLI flag strings using scalar/list values in `ns`."""
    if "@" not in token:
        return token

    def _repl(match: re.Match[str]) -> str:
        var_name = match.group(1)
        if var_name not in ns:
            return match.group(0)
        val = ns[var_name]
        if is_dataframe(val) or callable(val):
            return match.group(0)
        if isinstance(val, str):
            return repr(val)
        if isinstance(val, (int, float, bool)):
            return str(val)
        if isinstance(val, (list, tuple)):
            return "[" + ", ".join(repr(x) for x in val) + "]"
        return match.group(0)

    return re.sub(r"(?<![A-Za-z0-9_])@([A-Za-z_][A-Za-z0-9_]*)", _repl, token)


_AUTO_IMPORT_MAP: tuple[tuple[str, str], ...] = (
    ("pt", "import pytae as pt"),
    ("pd", "import pandas as pd"),
    ("pl", "import polars as pl"),
    ("np", "import numpy as np"),
    ("Path", "from pathlib import Path"),
)


def _infer_missing_imports(py_cells: list[str], *, always_include_pt: bool = True) -> list[str]:
    """Detect common startup-imported aliases (pt, pd, pl, np, Path) used without explicit imports."""
    loaded: set[str] = set()
    defined: set[str] = set()
    for cell in py_cells:
        try:
            tree = ast.parse(cell)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    defined.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    defined.add(alias.asname or alias.name)
            elif isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load):
                    loaded.add(node.id)
                elif isinstance(node.ctx, ast.Store):
                    defined.add(node.id)

    missing: list[str] = []
    for sym, stmt in _AUTO_IMPORT_MAP:
        if sym in defined:
            continue
        if sym in loaded or (sym == "pt" and always_include_pt):
            missing.append(stmt)
    return missing


def _build_python_script(cells: list[str]) -> str:
    header = [
        "# Exported from Pytae IPython Workbench",
        f"# Generated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]
    missing_imports = _infer_missing_imports(cells, always_include_pt=True)
    if missing_imports:
        header.extend(missing_imports)
        header.append("")

    body = "\n\n".join(cells)
    return "\n".join(header) + ("\n" if header[-1] == "" and body else "") + body + ("\n" if body else "")


def _build_notebook_json(cells: list[str]) -> dict[str, Any]:
    nb_cells: list[dict[str, Any]] = []
    for code in cells:
        src_lines = [ln + "\n" for ln in code.splitlines()]
        if src_lines:
            src_lines[-1] = src_lines[-1].rstrip("\n")
        nb_cells.append(
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": src_lines,
            }
        )
    return {
        "cells": nb_cells,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {
                "name": "python",
            },
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


# ---------------------------------------------------------------------------
# AST dead-assignment & duplicate pruning + CLI post-hoc export from SQLite
# ---------------------------------------------------------------------------

_SIDE_EFFECT_CALLS = frozenset(
    {
        "to",
        "write",
        "write_parquet",
        "write_csv",
        "write_ipc",
        "to_csv",
        "to_parquet",
        "to_excel",
        "to_json",
        "print",
        "save",
        "show",
    }
)

_MUTATING_METHODS = frozenset(
    {
        "append",
        "extend",
        "insert",
        "pop",
        "remove",
        "clear",
        "reverse",
        "update",
        "setdefault",
        "add",
        "discard",
    }
)

_NON_DETERMINISTIC_CALLS = frozenset(
    {
        "random",
        "randint",
        "randrange",
        "choice",
        "choices",
        "shuffle",
        "rand",
        "randn",
        "normal",
        "uniform",
        "uuid1",
        "uuid4",
        "time",
        "now",
        "today",
        "monotonic",
        "perf_counter",
        "input",
        "open",
        "next",
    }
)

_SQL_KEYWORDS = frozenset(
    {
        "select",
        "from",
        "where",
        "join",
        "inner",
        "left",
        "right",
        "outer",
        "full",
        "cross",
        "on",
        "group",
        "by",
        "order",
        "having",
        "limit",
        "offset",
        "as",
        "and",
        "or",
        "not",
        "distinct",
        "union",
        "all",
        "case",
        "when",
        "then",
        "else",
        "end",
        "is",
        "null",
        "in",
        "like",
        "ilike",
        "between",
        "sql",
        "insert",
        "into",
        "update",
        "delete",
        "create",
        "table",
        "drop",
        "view",
        "with",
        "true",
        "false",
        "asc",
        "desc",
        "count",
        "sum",
        "avg",
        "min",
        "max",
        "cast",
    }
)


def _extract_eval_cli_uses(cmd_str: str) -> set[str]:
    """Extract Python variable names genuinely referenced by a `pt.eval_cli(cmd_str, locals())` call."""
    used: set[str] = set()
    # 1. Explicit `@var` variable references anywhere in the CLI string
    for m in re.finditer(r"(?<![A-Za-z0-9_])@([A-Za-z_][A-Za-z0-9_]*)", cmd_str):
        used.add(m.group(1))

    try:
        raw_tokens = shlex.split(cmd_str, posix=False)
    except ValueError:
        return used
    if not raw_tokens:
        return used

    tokens = [_unquote_token(t) for t in raw_tokens]
    first = tokens[0]
    # 2. Leading source table name (pure identifier, not a filename like `sales.csv` or `clip`)
    if first.isidentifier() and first.lower() not in ("clip", "clipboard"):
        used.add(first)

    # 3. Secondary table references in `-join`, `-concat`, `-diff`, and `-sql`
    i = 1
    while i < len(tokens):
        flag = tokens[i].lower()
        val: str | None = None
        if "=" in flag:
            flag, _, _ = flag.partition("=")
            val = tokens[i].partition("=")[2]
            i += 1
        elif flag in ("-join", "--join", "-concat", "--concat", "-diff", "--diff", "-sql", "--sql"):
            if i + 1 < len(tokens):
                val = tokens[i + 1]
                i += 2
            else:
                i += 1
        else:
            i += 1
            continue

        if val is None:
            continue
        if flag in ("-sql", "--sql"):
            for word in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", val):
                if word.lower() not in _SQL_KEYWORDS:
                    used.add(word)
        else:
            for cand in val.split(","):
                c = cand.strip()
                if c.isidentifier() and c.lower() not in ("clip", "clipboard"):
                    used.add(c)
    return used


def _root_name(node: ast.AST) -> str | None:
    """Return the root `ast.Name.id` of an attribute/subscript target chain, or None."""
    cur = node
    while isinstance(cur, (ast.Attribute, ast.Subscript)):
        cur = cur.value
    return cur.id if isinstance(cur, ast.Name) else None


class _StmtInfo:
    __slots__ = (
        "single_def",
        "all_defs",
        "used",
        "has_side_effect",
        "is_non_deterministic",
        "ast_sig",
        "is_import",
        "lineno",
        "end_lineno",
    )

    def __init__(
        self,
        *,
        single_def: str | None,
        all_defs: set[str],
        used: set[str],
        has_side_effect: bool,
        is_non_deterministic: bool,
        ast_sig: str,
        is_import: bool,
        lineno: int,
        end_lineno: int,
    ) -> None:
        self.single_def = single_def
        self.all_defs = all_defs
        self.used = used
        self.has_side_effect = has_side_effect
        self.is_non_deterministic = is_non_deterministic
        self.ast_sig = ast_sig
        self.is_import = is_import
        self.lineno = lineno
        self.end_lineno = end_lineno


def _analyze_python_stmt(stmt: ast.stmt) -> _StmtInfo:
    """Analyze a single top-level Python AST statement for liveness and redundancy pruning."""
    used: set[str] = set()
    all_defs: set[str] = set()
    has_side_effect = False
    is_non_deterministic = False

    is_import = isinstance(stmt, (ast.Import, ast.ImportFrom))
    if isinstance(stmt, ast.Import):
        for alias in stmt.names:
            all_defs.add(alias.asname or alias.name.split(".")[0])
    elif isinstance(stmt, ast.ImportFrom):
        for alias in stmt.names:
            if alias.name != "*":
                all_defs.add(alias.asname or alias.name)
    elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        all_defs.add(stmt.name)

    for node in ast.walk(stmt):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                used.add(node.id)
            elif isinstance(node.ctx, ast.Store):
                all_defs.add(node.id)
            elif isinstance(node.ctx, ast.Del):
                # Treat `del x` as reading and modifying `x` so we never prune `x = ...` into a NameError
                used.add(node.id)
                all_defs.add(node.id)
                has_side_effect = True
        elif isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(
            node.ctx, (ast.Store, ast.Del)
        ):
            root = _root_name(node)
            if root is not None:
                all_defs.add(root)
                used.add(root)
            has_side_effect = True
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "inplace" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    has_side_effect = True
                    if isinstance(node.func, ast.Attribute):
                        root = _root_name(node.func.value)
                        if root is not None:
                            all_defs.add(root)
            if isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                if attr in _SIDE_EFFECT_CALLS:
                    has_side_effect = True
                if attr in _MUTATING_METHODS:
                    has_side_effect = True
                    root = _root_name(node.func.value)
                    if root is not None:
                        all_defs.add(root)
                if attr in _NON_DETERMINISTIC_CALLS:
                    is_non_deterministic = True
                elif attr == "sample":
                    # `pt.sample('penguins')` is deterministic; `df.sample(n)` without seed is not
                    recv = node.func.value
                    is_pt_sample = isinstance(recv, ast.Name) and recv.id in ("pt", "pytae")
                    has_seed = any(kw.arg == "seed" for kw in node.keywords)
                    if not is_pt_sample and not has_seed:
                        is_non_deterministic = True
                if attr == "eval_cli" and node.args and isinstance(node.args[0], ast.Constant):
                    cmd_str = str(node.args[0].value)
                    if _has_output_flag(cmd_str):
                        has_side_effect = True
                    if re.search(r"(?:^|\s)-sample(?:\s|$)", cmd_str) and not re.search(
                        r"(?:^|\s)-seed(?:\s|=)", cmd_str
                    ):
                        is_non_deterministic = True
                    used.update(_extract_eval_cli_uses(cmd_str))
            elif isinstance(node.func, ast.Name):
                fn = node.func.id
                if fn in _SIDE_EFFECT_CALLS:
                    has_side_effect = True
                if fn in _NON_DETERMINISTIC_CALLS:
                    is_non_deterministic = True

    single_def: str | None = None
    if isinstance(stmt, ast.Assign):
        if len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            single_def = stmt.targets[0].id
    elif isinstance(stmt, ast.AnnAssign):
        if isinstance(stmt.target, ast.Name) and stmt.value is not None:
            single_def = stmt.target.id

    return _StmtInfo(
        single_def=single_def,
        all_defs=all_defs,
        used=used,
        has_side_effect=has_side_effect,
        is_non_deterministic=is_non_deterministic,
        ast_sig=ast.dump(stmt, include_attributes=False),
        is_import=is_import,
        lineno=getattr(stmt, "lineno", 1),
        end_lineno=getattr(stmt, "end_lineno", getattr(stmt, "lineno", 1)),
    )


def _analyze_python_cell(py_code: str) -> tuple[str | None, set[str], bool]:
    """Return `(single_assigned_var, referenced_names, has_side_effect)` for a valid Python cell."""
    try:
        tree = ast.parse(py_code)
    except SyntaxError:
        return None, set(), True
    if not tree.body:
        return None, set(), False
    infos = [_analyze_python_stmt(s) for s in tree.body]
    used: set[str] = set()
    has_side_effect = False
    for info in infos:
        used.update(info.used)
        if info.has_side_effect:
            has_side_effect = True
    single_def = infos[0].single_def if len(infos) == 1 else None
    return single_def, used, has_side_effect


def _drop_line_ranges(source: str, ranges: list[tuple[int, int]]) -> str:
    """Remove 1-based inclusive `(start, end)` line ranges from `source`."""
    lines = source.splitlines()
    drop: set[int] = set()
    for s, e in ranges:
        for ln_no in range(s, e + 1):
            drop.add(ln_no)
    kept = [ln for idx, ln in enumerate(lines, start=1) if idx not in drop]
    # Trim leading/trailing blank lines left behind by removed statements
    while kept and not kept[0].strip():
        kept.pop(0)
    while kept and not kept[-1].strip():
        kept.pop()
    return "\n".join(kept)


def _prune_dead_and_duplicate_cells(pairs: list[tuple[str, str]]) -> tuple[list[tuple[str, str]], int]:
    """Iteratively prune duplicate imports/statements, dead overwritten assignments, and redundant re-reads."""
    current = list(pairs)
    total_pruned = 0

    while True:
        # Build flat statement list across all cells
        cell_trees: list[ast.Module | None] = []
        flat: list[tuple[int, int, _StmtInfo]] = []  # (cell_idx, stmt_idx, info)
        cell_stmt_counts: list[int] = []
        cell_can_partial: list[bool] = []

        for c_idx, (orig, py_code) in enumerate(current):
            try:
                tree = ast.parse(py_code)
            except SyntaxError:
                cell_trees.append(None)
                cell_stmt_counts.append(0)
                cell_can_partial.append(False)
                continue
            cell_trees.append(tree)
            cell_stmt_counts.append(len(tree.body))
            # Only partially prune multi-statement cells when orig is pure Python (no %pt / %%pt magics)
            has_magic = any(ln.lstrip().startswith("%") or "= %pt " in ln or "=%pt " in ln for ln in orig.splitlines())
            cell_can_partial.append(not has_magic)
            for s_idx, stmt in enumerate(tree.body):
                flat.append((c_idx, s_idx, _analyze_python_stmt(stmt)))

        n = len(flat)
        dead_flat: set[int] = set()

        # Pass A: Duplicate imports & consecutive identical pure statements
        seen_imports: dict[str, int] = {}
        for i in range(n):
            _ci, _si, info = flat[i]
            if info.is_import:
                prev_idx = seen_imports.get(info.ast_sig)
                if prev_idx is not None:
                    # Verify none of the imported aliases were overwritten between prev_idx and i
                    clobbered = any(
                        bool(flat[k][2].all_defs & info.all_defs)
                        for k in range(prev_idx + 1, i)
                        if k not in dead_flat
                    )
                    if not clobbered:
                        dead_flat.add(i)
                        continue
                seen_imports[info.ast_sig] = i
                continue

            if (
                i > 0
                and not info.has_side_effect
                and not info.is_non_deterministic
                and (info.single_def is None or info.single_def not in info.used)
                and not (info.all_defs & info.used)
            ):
                prev_i = i - 1
                while prev_i >= 0 and prev_i in dead_flat:
                    prev_i -= 1
                if prev_i >= 0 and flat[prev_i][2].ast_sig == info.ast_sig:
                    dead_flat.add(i)

        # Pass B: Dead overwritten single-variable assignments
        for i in range(n):
            if i in dead_flat:
                continue
            _ci, _si, info_i = flat[i]
            def_var = info_i.single_def
            if def_var is None or info_i.has_side_effect:
                continue
            for j in range(i + 1, n):
                if j in dead_flat:
                    continue
                _cj, _sj, info_j = flat[j]
                if def_var in info_j.used:
                    break
                if info_j.single_def == def_var:
                    dead_flat.add(i)
                    break
                if def_var in info_j.all_defs:
                    break

        # Pass C: Redundant idempotent re-assignments (e.g. `df = pt.read('a.csv')` after non-mutating reads)
        for j in range(n):
            if j in dead_flat:
                continue
            _cj, _sj, info_j = flat[j]
            def_var = info_j.single_def
            if (
                def_var is None
                or def_var in info_j.used
                or info_j.has_side_effect
                or info_j.is_non_deterministic
            ):
                continue
            watched = info_j.used | {def_var}
            for i in range(j - 1, -1, -1):
                if i in dead_flat:
                    continue
                _ci, _si, info_i = flat[i]
                if info_i.single_def == def_var and info_i.ast_sig == info_j.ast_sig:
                    dead_flat.add(j)
                    break
                if info_i.all_defs & watched:
                    break

        if not dead_flat:
            break

        # Group dead statements by cell
        dead_by_cell: dict[int, list[_StmtInfo]] = {}
        for flat_idx in dead_flat:
            c_idx, _s_idx, info = flat[flat_idx]
            dead_by_cell.setdefault(c_idx, []).append(info)

        next_pairs: list[tuple[str, str]] = []
        pruned_this_round = 0
        for c_idx, (orig, py_code) in enumerate(current):
            dead_stmts = dead_by_cell.get(c_idx)
            if not dead_stmts:
                next_pairs.append((orig, py_code))
                continue
            stmt_count = cell_stmt_counts[c_idx]
            if len(dead_stmts) >= stmt_count:
                pruned_this_round += 1
                continue
            if cell_can_partial[c_idx]:
                ranges = [(st.lineno, st.end_lineno) for st in dead_stmts]
                new_py = _drop_line_ranges(py_code, ranges)
                new_orig = _drop_line_ranges(orig, ranges) if orig.strip() == py_code.strip() else new_py
                if new_py.strip():
                    next_pairs.append((new_orig, new_py))
                pruned_this_round += len(dead_stmts)
            else:
                next_pairs.append((orig, py_code))

        if pruned_this_round == 0:
            break
        total_pruned += pruned_this_round
        current = next_pairs

    return current, total_pruned


def _infer_restore_events(history_cells: list[tuple[int, str]]) -> list[tuple[int, int]]:
    """Infer `(checkpoint_cell_idx, restore_cell_idx)` ranges from raw history lines."""
    cp_indices: dict[str, int] = {}
    cp_order: list[str] = []
    restores: list[tuple[int, int]] = []
    for idx, raw in history_cells:
        ln = raw.strip()
        m_cp = re.match(r"^%?checkpoint\s+([A-Za-z0-9_.-]+)", ln)
        if m_cp:
            name = m_cp.group(1)
            if name.lower() not in ("list", "rm", "drop", "delete", "diff"):
                cp_indices[name] = idx
                if name in cp_order:
                    cp_order.remove(name)
                cp_order.append(name)
            continue
        m_res = re.match(r"^%?restore(?:\s+([A-Za-z0-9_.-]+))?\s*$", ln)
        if m_res:
            target = m_res.group(1) or (cp_order[-1] if cp_order else None)
            if target and target in cp_indices:
                restores.append((cp_indices[target], idx))
    return restores


