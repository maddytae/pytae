"""Lightweight in-process Pytae CLI pipeline evaluator (zero IPython dependency).

Used by `explore.py` (`:` live command prompt) and `pt.eval_cli()`.
"""

from __future__ import annotations

import argparse
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl

from pytae._pandas_compat import is_pandas_df


def _to_polars_frame(obj: Any) -> pl.DataFrame | pl.LazyFrame:
    from pytae.dataframe import DataFrame as PytaeDataFrame

    if isinstance(obj, PytaeDataFrame):
        return obj._df
    if isinstance(obj, (pl.DataFrame, pl.LazyFrame)):
        return obj
    if is_pandas_df(obj):
        return pl.from_pandas(obj)
    return pl.DataFrame(obj)


def _is_frame(obj: Any) -> bool:
    from pytae.dataframe import DataFrame as PytaeDataFrame

    return isinstance(obj, (PytaeDataFrame, pl.DataFrame, pl.LazyFrame)) or is_pandas_df(obj)


def _split_cli_tokens(raw_cmd: str) -> list[str]:
    """Split a CLI command string into tokens while preserving Windows/UNC backslashes."""
    tokens: list[str] = []
    buf: list[str] = []
    in_quote: str | None = None
    i = 0
    n = len(raw_cmd)
    while i < n:
        ch = raw_cmd[i]
        if in_quote is not None:
            if ch == "\\" and i + 1 < n and raw_cmd[i + 1] == in_quote:
                buf.append(in_quote)
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
                i += 1
                continue
            buf.append(ch)
            i += 1
        else:
            if ch in ('"', "'"):
                in_quote = ch
                i += 1
            elif ch.isspace():
                if buf:
                    tokens.append("".join(buf))
                    buf = []
                i += 1
            else:
                buf.append(ch)
                i += 1
    if in_quote is not None:
        # Preserve shlex's clear ValueError on unclosed quotes
        return shlex.split(raw_cmd)
    if buf:
        tokens.append("".join(buf))
    return tokens


def eval_cli(
    cmd: str,
    ns: dict[str, Any] | None = None,
    *,
    output_fn: Callable[[str], None] = print,
) -> Any:
    """Evaluate a Pytae CLI pipeline string in-process against disk paths or in-memory DataFrames."""
    from pytae.cli import (
        _normalize_cli_args,
        build_parser,
        parse_concat_arg,
        parse_filter,
        parse_join_arg,
        parse_rename,
        parse_select_spec,
    )
    from pytae.cli_run import NON_DF_TERMINAL_OPS, _diff_spec_wants_rows, _process_path
    from pytae.dataframe import DataFrame as PytaeDataFrame

    raw_cmd = cmd.strip()
    if not raw_cmd:
        return None

    tokens = _split_cli_tokens(raw_cmd)
    namespace = ns if ns is not None else {}
    memory_tables_pl: dict[str, pl.DataFrame | pl.LazyFrame] = {
        k: _to_polars_frame(v)
        for k, v in namespace.items()
        if not k.startswith("_") and _is_frame(v)
    }

    source_df: pl.DataFrame | pl.LazyFrame | None = None
    source_name = "data"
    cli_tokens: list[str] = []
    extra_named_memory: dict[str, pl.DataFrame | pl.LazyFrame] = {}

    seen_flag = False
    for tok in tokens:
        if not seen_flag and not tok.startswith("-"):
            if tok in memory_tables_pl:
                if source_df is None and not extra_named_memory:
                    source_df = memory_tables_pl[tok]
                    source_name = tok
                    cli_tokens.append("<memory>")
                else:
                    extra_named_memory[tok] = memory_tables_pl[tok]
                    cli_tokens.append(f"{tok}=<memory:{tok}>")
                continue
            if "=" in tok:
                alias, _, rhs = tok.partition("=")
                if rhs in memory_tables_pl:
                    extra_named_memory[alias] = memory_tables_pl[rhs]
                    cli_tokens.append(f"{alias}=<memory:{alias}>")
                    continue
            cli_tokens.append(tok)
            continue
        seen_flag = True
        cli_tokens.append(tok)

    # Standalone `-sql` across all namespace DataFrames and disk file paths (when no trailing pipeline flags follow)
    if source_df is None and cli_tokens and cli_tokens[0] == "-sql" and len(cli_tokens) == 2:
        from pytae.cli_parsing import normalize_sql
        from pytae.explore.execution import _register_sql_file_refs

        raw_sql = normalize_sql(cli_tokens[1])

        def _build_sql_ctx() -> pl.SQLContext:
            c = pl.SQLContext()
            for tname, tframe in memory_tables_pl.items():
                c.register(tname, tframe)
            return c

        ctx = _build_sql_ctx()
        resolved_sql = _register_sql_file_refs(raw_sql, ctx, memory_tables_pl, csv_infer_schema=True)
        if not memory_tables_pl and resolved_sql == raw_sql:
            raise ValueError("No DataFrames found in namespace for -sql query.")
        try:
            sql_res = ctx.execute(resolved_sql, eager=True)
        except pl.exceptions.ComputeError as exc:
            if "could not parse" not in str(exc).lower():
                raise
            ctx = _build_sql_ctx()
            resolved_sql = _register_sql_file_refs(raw_sql, ctx, memory_tables_pl, csv_infer_schema=False)
            sql_res = ctx.execute(resolved_sql, eager=True)
        return PytaeDataFrame(sql_res.collect() if isinstance(sql_res, pl.LazyFrame) else sql_res)

    exec_argv = _normalize_cli_args(cli_tokens)
    parser = build_parser(exit_on_error=False)
    parser.repl_output_fn = output_fn  # type: ignore[attr-defined]
    known_flags = set(parser._option_string_actions.keys())
    # Validate flag-like tokens up front (skipping values of preceding option flags)
    # and glue any option value starting with `-` as `flag=val` so argparse never misparses `--` / `-N/A`.
    glued_argv: list[str] = []
    expect_val = False
    expect_val_optional = False
    for tok in exec_argv:
        if expect_val:
            expect_val = False
            is_opt = expect_val_optional
            expect_val_optional = False
            if is_opt and tok.startswith("-") and tok.split("=", 1)[0] in known_flags:
                pass  # next token is itself a known flag, not a value for the optional-arg flag
            else:
                if tok.startswith("-") and glued_argv:
                    glued_argv[-1] = f"{glued_argv[-1]}={tok}"
                else:
                    glued_argv.append(tok)
                continue
        if tok.startswith("-") and len(tok) > 1 and not tok[1].isdigit() and tok not in ("--", "-h", "--help"):
            flag_key = tok.split("=", 1)[0]
            if flag_key not in known_flags:
                import difflib

                bare_map = {f.lstrip("-"): f for f in sorted(known_flags)}
                raw_m = difflib.get_close_matches(flag_key.lstrip("-"), sorted(bare_map), n=3, cutoff=0.6)
                matches = [bare_map[m] for m in raw_m]
                if matches:
                    raise ValueError(f"Unknown flag '{flag_key}'. Did you mean: {', '.join(matches)}?")
                raise ValueError(f"Unknown flag '{flag_key}'.")
            if "=" not in tok:
                act = parser._option_string_actions[flag_key]
                if act.nargs != 0:
                    expect_val = True
                    expect_val_optional = act.nargs == "?"
        glued_argv.append(tok)
    exec_argv = glued_argv
    try:
        args, extras = parser.parse_known_args(exec_argv)
        if extras:
            raise ValueError(f"Unrecognized arguments: {' '.join(extras)}")
    except (argparse.ArgumentError, SystemExit) as exc:
        raise ValueError(f"pytae syntax error: {exc}") from None

    try:
        rename_specs = [parse_rename(raw) for raw in (args.rename or [])]
        select_specs = [parse_select_spec(raw) for raw in (args.select or [])]
        filter_specs = [parse_filter(raw) for raw in (args.filter or [])]
        mutate_specs = list(args.mutate or [])
        sql_specs = list(args.sql or [])
        join_specs = [parse_join_arg(raw) for raw in (args.join or [])]
        concat_specs = [parse_concat_arg(raw) for raw in (args.concat or [])]
    except SystemExit as exc:
        raise ValueError(str(exc)) from None
    op_order = getattr(args, "op_order", [])

    diff_is_rows = args.diff is not None and _diff_spec_wants_rows(str(args.diff))
    has_terminal_non_df = any(
        op in NON_DF_TERMINAL_OPS and not (op == "diff" and diff_is_rows) for op in op_order
    ) or any(
        [
            args.shape,
            args.cols is not None,
            args.dtype is not None,
            args.nulls is not None,
            args.schema is not None,
            args.describe,
            args.glimpse,
            args.interactive,
            args.meta,
            args.diff is not None and not diff_is_rows,
            args.freq is not None,
            args.hist is not None,
            args.bar is not None,
            args.scatter is not None,
            args.corr is not None,
            args.facet is not None,
            args.plot is not None,
            args.plot_set is not None,
            args.output is not None,
        ]
    )

    raw_paths = args.path if isinstance(args.path, list) else ([args.path] if args.path else [])
    frames_map: dict[str, Any] | None = None
    if extra_named_memory or join_specs or concat_specs or args.diff is not None or sql_specs:
        frames_map = {}
        if source_df is not None:
            frames_map[source_name] = source_df.collect() if isinstance(source_df, pl.LazyFrame) else source_df
        for alias, frm in extra_named_memory.items():
            frames_map[alias] = frm.collect() if isinstance(frm, pl.LazyFrame) else frm
        # Only pull in other namespace tables if not doing an explicit-target `-concat`
        if not (concat_specs and frames_map):
            for tname, frm in memory_tables_pl.items():
                if tname not in frames_map:
                    frames_map[tname] = frm.collect() if isinstance(frm, pl.LazyFrame) else frm

    target_path: Path | None
    if source_df is not None:
        target_path = Path("<memory>")
        args._memory_df = source_df
        args._table_name = source_name
    elif frames_map is not None:
        target_path = None
    elif raw_paths:
        first_p = str(raw_paths[0])
        if first_p.lower() == "clip":
            from pytae.readers import read as pt_read

            clip_df = pt_read("clip")
            target_path = Path("<memory>")
            args._memory_df = _to_polars_frame(clip_df)
            args._table_name = "clip"
        else:
            target_path = Path(first_p)
    else:
        raise ValueError("pytae: no input DataFrame or file path provided.")

    args.in_repl = True
    args.repl = True
    args.quiet = not has_terminal_non_df
    args.output_fn = output_fn if has_terminal_non_df else (lambda _s: None)

    failed = _process_path(
        target_path,
        args,
        parser,
        batch=True,
        show_all=False,
        select_specs=select_specs,
        filter_specs=filter_specs,
        mutate_specs=mutate_specs,
        sql_specs=sql_specs,
        rename_specs=rename_specs,
        frames=frames_map,
        join_specs=join_specs,
        concat_specs=concat_specs,
    )

    if failed:
        return None

    if has_terminal_non_df:
        res_fig: Any = getattr(args, "_result_fig", None)
        if res_fig is not None:
            return res_fig
        # Tabular inspection ops (-hist, -freq, -bar, -corr, -schema, -describe) still populate _result_frame;
        # return that DataFrame when no file/clipboard sink (-o) was requested so `-i` renders them in the grid!
        res_tbl: Any = getattr(args, "_result_frame", None)
        if res_tbl is not None and args.output is None and any(
            [
                args.hist is not None,
                args.freq is not None,
                args.bar is not None,
                args.corr is not None,
                args.schema is not None,
                args.describe,
            ]
        ):
            if isinstance(res_tbl, pl.LazyFrame):
                return PytaeDataFrame(res_tbl.collect())
            if isinstance(res_tbl, pl.DataFrame):
                return PytaeDataFrame(res_tbl)
            return PytaeDataFrame(pl.from_pandas(res_tbl))
        return None

    res_frame: Any = getattr(args, "_result_frame", None)
    if res_frame is None:
        return None
    if isinstance(res_frame, pl.LazyFrame):
        if source_df is not None and isinstance(source_df, pl.LazyFrame):
            return PytaeDataFrame(res_frame)
        return PytaeDataFrame(res_frame.collect())
    if isinstance(res_frame, pl.DataFrame):
        return PytaeDataFrame(res_frame)
    return PytaeDataFrame(pl.from_pandas(res_frame))
