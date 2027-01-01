"""Command line tool for inspecting tabular files (parquet/csv/txt/sas7bdat) and converting between formats."""

from __future__ import annotations

import argparse
import os
import sys

# Configure mimalloc / memory allocators before ANY C-extension or Polars import
os.environ.setdefault("MIMALLOC_PURGE_DELAY", "0")
os.environ.setdefault("MIMALLOC_RESET_DECOMMIT", "1")
os.environ.setdefault("_RJEM_MALLOC_CONF", "muzzy_decay_ms:0,dirty_decay_ms:0")

from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from pathlib import Path
from typing import Any

from pytae.cli_parsing import (
    expand_paths,
    normalize_git_bash_path,
    parse_concat_arg,
    parse_filter,
    parse_head_limit,
    parse_input_target,
    parse_join_arg,
    parse_list_order,
    parse_positive_int,
    parse_reader_opts,
    parse_rename,
    parse_sample_arg,
    parse_schema_format,
    parse_select_spec,
)
from pytae.cli_pipeline import (
    _OrderedAppend,
    _OrderedFlag,
    _OrderedStore,
    _OrderedValue,
)
from pytae.cli_run import (
    NON_DF_TERMINAL_OPS,
    _encoding_error_message,
    _fail,
    _process_path,
)
from pytae.readers import get_reader, is_db_or_cloud_uri

try:
    __version__ = _pkg_version("pytae")
except PackageNotFoundError:
    __version__ = "0.0.0-dev"

_DATA_SUFFIXES = frozenset(
    (
        ".parquet",
        ".pq",
        ".csv",
        ".txt",
        ".dat",
        ".sas7bdat",
        ".jsonl",
        ".ndjson",
        ".gz",
        ".yaml",
        ".yml",
        ".xlsx",
        ".xls",
        ".xlsm",
        ".xlsb",
    )
)
_FORMAT_SHORTHANDS = frozenset(
    (
        "csv",
        "parquet",
        "pq",
        "txt",
        "dat",
        "jsonl",
        "ndjson",
        "csv.gz",
        "txt.gz",
        "dat.gz",
        "jsonl.gz",
        "ndjson.gz",
    )
)


def _is_path_like(token: str) -> bool:
    if token == "-":
        return True
    if token.startswith("-"):
        return False
    if is_db_or_cloud_uri(token):
        return True
    if "=" in token:
        _, _, rhs = token.partition("=")
        return _is_path_like(rhs.strip())
    if ":" in token and not token.startswith("sample:"):
        p_part, _, _ = token.rpartition(":")
        if len(p_part) > 1 or not p_part.isalpha():
            return _is_path_like(p_part.strip())
    if token.startswith("sample:"):
        return True
    if any(ch in token for ch in "*?[]"):
        return True
    if "/" in token or "\\" in token:
        return True
    p = Path(token)
    if p.exists():
        return True
    if p.suffix.lower() in _DATA_SUFFIXES:
        return True
    return False


_CLI_FLAGS = {
    "-version",
    "-v",
    "-verbose",
    "-cheatsheet",
    "-quick_start",
    "-quickstart",
    "-head",
    "-tail",
    "-shape",
    "-cols",
    "-dtype",
    "-nulls",
    "-schema",
    "-describe",
    "-meta",
    "-diff",
    "-distinct",
    "-dups",
    "-outliers",
    "-count",
    "-sample",
    "-seed",
    "-arrange",
    "-by",
    "-nrows",
    "-select",
    "-agg",
    "-fillna",
    "-dropna",
    "-glimpse",
    "-clean_columns",
    "-mask",
    "-unmask",
    "-alias",
    "-key",
    "-salt",
    "-vault",
    "-long",
    "-wide",
    "-complete",
    "-pivot",
    "-o",
    "-out_dir",
    "-dlim",
    "-encoding",
    "-rename",
    "-opts",
    "-filter",
    "-assert",
    "-explode",
    "-mutate",
    "-sql",
    "-join",
    "-concat",
    "-progress",
    "-time",
    "-pretty",
    "-pager",
    "-round",
    "-tol",
    "-h",
    "-help",
    "-fmt",
    "-freq",
    "-hist",
    "-bar",
    "-scatter",
    "-corr",
    "-facet",
    "-plot",
    "-set",
    "-i",
    "-doc",
    "-mcp",
    "-check",
}


def _normalize_cli_args(argv: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "-progress":
            if i + 1 < len(argv):
                nxt = argv[i + 1]
                try:
                    int(nxt)
                    out.append(arg)
                    out.append(nxt)
                    i += 2
                    continue
                except ValueError:
                    out.append("-progress=200000")
                    i += 1
                    continue
            else:
                out.append("-progress=200000")
                i += 1
                continue
        elif arg == "-time":
            if i + 1 < len(argv):
                nxt = argv[i + 1]
                try:
                    int(nxt)
                    out.append(arg)
                    out.append(nxt)
                    i += 2
                    continue
                except ValueError:
                    if nxt.startswith("-") or _is_path_like(nxt) or nxt == "clip":
                        out.append("-time=1")
                        i += 1
                        continue
                    out.append(arg)
                    out.append(nxt)
                    i += 2
                    continue
            else:
                out.append("-time=1")
                i += 1
                continue
        elif arg == "-schema":
            if i + 1 < len(argv):
                nxt = argv[i + 1]
                if nxt.startswith("-") or _is_path_like(nxt) or nxt in ("clip", "<memory>"):
                    out.append("-schema=table")
                    i += 1
                    continue
                out.append(arg)
                out.append(nxt)
                i += 2
                continue
            else:
                out.append("-schema=table")
                i += 1
                continue
        elif arg == "-select" and "=" not in arg:
            if i + 1 < len(argv):
                nxt = argv[i + 1]
                if nxt.startswith("-") and nxt not in _CLI_FLAGS:
                    out.append(f"-select={nxt}")
                    i += 2
                    continue
        out.append(arg)
        i += 1
    return out


def _is_stdin_piped() -> bool:
    """Check if standard input is attached to a real pipe or redirected stream."""
    stdin = sys.stdin
    # If pytest is capturing stdin without input provided, DontReadFromInput is used
    if getattr(stdin, "__class__", None) and stdin.__class__.__module__.startswith("_pytest"):
        return False
    try:
        if stdin.isatty():
            return False
        fileno = getattr(stdin, "fileno", None)
        if fileno is not None:
            try:
                import os

                return not os.isatty(fileno())
            except Exception:
                pass
        return True
    except Exception:
        return False


class _CheatsheetAction(argparse.Action):
    """Custom action to print terminal cheatsheet and exit."""

    def __init__(
        self,
        option_strings: Sequence[str],
        dest: str = argparse.SUPPRESS,
        default: Any = argparse.SUPPRESS,
        help: str | None = None,
    ) -> None:
        super().__init__(option_strings=option_strings, dest=dest, default=default, nargs=0, help=help)

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        from pytae.cheatsheet import CHEATSHEET_TEXT

        try:
            sys.stdout.write(CHEATSHEET_TEXT)
        except UnicodeEncodeError:
            encoding = getattr(sys.stdout, "encoding", None) or "ascii"
            if hasattr(sys.stdout, "buffer"):
                sys.stdout.buffer.write(CHEATSHEET_TEXT.encode(encoding, errors="replace"))
            else:
                sys.stdout.write(CHEATSHEET_TEXT.encode(encoding, errors="replace").decode(encoding))
        parser.exit(0)


class PytaeParser(argparse.ArgumentParser):
    """Custom parser that normalizes optional-value flags such as -progress and negative -select specs."""

    def parse_known_args(  # type: ignore[override]
        self,
        args: Sequence[str] | None = None,
        namespace: argparse.Namespace | None = None,
    ) -> tuple[argparse.Namespace, list[str]]:
        if args is None:
            args = sys.argv[1:]
        args_list = list(args)
        skip_next = False
        for arg in args_list:
            if skip_next:
                skip_next = False
                continue
            if arg.startswith("--"):
                base = arg.split("=")[0]
                single_name = "-" + base.lstrip("-")
                if base in ("--help", "--h"):
                    self.error(f"'{arg}' uses double hyphens; pytae uses '-help' or '-h'.")
                elif single_name in _CLI_FLAGS:
                    self.error(f"'{arg}' uses double hyphens; pytae uses single hyphen '{single_name}'.")
                else:
                    self.error(f"'{arg}' is not recognized; pytae flags use single hyphen (e.g. '{single_name}').")
            elif arg.startswith("-") and "=" not in arg:
                act = self._option_string_actions.get(arg)
                if act is not None and act.nargs != 0:
                    skip_next = True
        normalized = _normalize_cli_args(args_list)
        return super().parse_known_args(normalized, namespace)


def build_parser(exit_on_error: bool = True) -> argparse.ArgumentParser:
    parser = PytaeParser(
        prog="pytae",
        description="Inspect and convert parquet/csv/txt/dat/sas7bdat files (glob patterns convert multiple files at once), or read a Databricks table / remote SSH file via a .yaml connection config.",
        allow_abbrev=False,
        exit_on_error=exit_on_error,
        add_help=False,
    )
    parser.add_argument(
        "path",
        nargs="*",
        default=None,
        help="path to a .parquet, .csv, .txt, .dat, or .sas7bdat file, "
        "'clip' to read from system clipboard, "
        "a .yaml/.yml connection config (Databricks table or remote SSH file), "
        "or glob patterns/multiple files for batch operations; "
        "omit when piping from stdin or using named inputs (alias=source) with -join/-concat/-sql",
    )
    parser.add_argument("-h", "-help", action="help", help="show this help message and exit")
    parser.add_argument("-version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "-cheatsheet",
        "-quick_start",
        "-quickstart",
        action=_CheatsheetAction,
        help="print CLI quick-reference cheat sheet and cookbook recipes",
    )
    parser.add_argument(
        "-head",
        nargs="?",
        const=5,
        type=parse_head_limit,
        default=None,
        metavar="LIMIT",
        action=_OrderedValue,
        help="print the first N rows or proportion, group-aware with -by (default 5)",
    )
    parser.add_argument(
        "-tail",
        nargs="?",
        const=5,
        type=parse_head_limit,
        default=None,
        metavar="LIMIT",
        action=_OrderedValue,
        help="print the last N rows or proportion, group-aware with -by (default 5)",
    )
    parser.add_argument("-shape", action=_OrderedFlag, help="print (rows, cols)")
    parser.add_argument(
        "-cols",
        nargs="?",
        const="file",
        default=None,
        metavar="ORDER",
        type=parse_list_order,
        action=_OrderedValue,
        help="print column names; optional asc|desc sorts names (default: file order)",
    )
    parser.add_argument(
        "-dtype",
        nargs="?",
        const="file",
        default=None,
        metavar="ORDER",
        type=parse_list_order,
        action=_OrderedValue,
        help="print column dtypes; optional asc|desc sorts by name (default: file order)",
    )
    parser.add_argument(
        "-nulls",
        nargs="?",
        const="file",
        default=None,
        metavar="ORDER",
        type=parse_list_order,
        action=_OrderedValue,
        help="print null/NaN count per column; optional asc|desc sorts by name (default: file order)",
    )
    parser.add_argument(
        "-schema",
        nargs="?",
        const="table",
        default=None,
        metavar="FORMAT",
        type=parse_schema_format,
        action=_OrderedValue,
        help="print concise schema summary or generate DDL/model (optional format: sql, bq, pydantic, json)",
    )
    parser.add_argument(
        "-describe",
        dest="describe",
        action=_OrderedFlag,
        help="print pandas describe() summary (count/mean/std/min/quartiles/max)",
    )
    parser.add_argument(
        "-i",
        dest="interactive",
        action=_OrderedFlag,
        help="launch interactive terminal data explorer with multi-file tabs, live ':' CLI prompt, range copy, and stats",
    )
    parser.add_argument(
        "-glimpse",
        dest="glimpse",
        action=_OrderedFlag,
        help="print a transposed overview of DataFrame columns, dtypes, and sample values",
    )
    parser.add_argument(
        "-meta",
        dest="meta",
        action=_OrderedFlag,
        help="display Parquet metadata (row groups, column statistics, compression, schema) without loading data",
    )
    parser.add_argument(
        "-diff",
        dest="diff",
        default=None,
        metavar="SPEC",
        action=_OrderedStore,
        help="compare schema and contents against another dataset file (supports 'PATH,on=key', 'PATH,tol=N'; or use -tol)",
    )
    parser.add_argument(
        "-freq",
        dest="freq",
        action=_OrderedStore,
        default=None,
        metavar="COLUMN",
        help="render horizontal frequency bars with counts and percentages for a categorical column",
    )
    parser.add_argument(
        "-hist",
        dest="hist",
        action=_OrderedStore,
        default=None,
        metavar="COLUMN[:BINS]",
        help="render an in-terminal distribution histogram for a numeric column (e.g. -hist mass or -hist mass:10)",
    )
    parser.add_argument(
        "-bar",
        dest="bar",
        nargs="?",
        const="",
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help="render in-terminal horizontal bars for metric values, "
        'e.g. -bar, -bar avg_mass, -bar "island:avg_mass", or -bar "avg_mass,limit=(0,5000),pct=true"',
    )
    parser.add_argument(
        "-scatter",
        dest="scatter",
        nargs="?",
        const="",
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help="render an in-terminal 2D Braille scatter plot for two numeric columns, "
        'e.g. -scatter, -scatter "x:y", or -scatter "x:y,width=60,height=20"',
    )
    parser.add_argument(
        "-corr",
        dest="corr",
        nargs="?",
        const="",
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help="render pairwise correlation matrix or ranked pairs for numeric columns, "
        'e.g. -corr, -corr pairs, -corr "target=body_mass_g", or -corr "pairs,method=spearman"',
    )
    parser.add_argument(
        "-distinct",
        dest="distinct",
        nargs="?",
        const="",
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help='drop duplicate rows, optionally restricted to specific columns and keep mode, e.g. -distinct, -distinct "col1,col2", or -distinct "keep=last"',
    )
    parser.add_argument(
        "-dups",
        dest="dups",
        nargs="?",
        const="",
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help='filter to duplicate rows, optionally restricted to specific columns, e.g. -dups or -dups "col1,col2"',
    )
    parser.add_argument(
        "-outliers",
        dest="outliers",
        nargs="?",
        const="",
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help='filter to statistical outlier rows, e.g. -outliers sales, -outliers "sales,k=3", or -outliers "sales,method=zscore"',
    )
    parser.add_argument(
        "-count",
        dest="count",
        nargs="?",
        const="",
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help="count occurrences of unique combinations of columns (or rows per group if after -by), "
        'e.g. -count species, -count "species,island", or -count "species,sort=false,name=total"',
    )
    parser.add_argument(
        "-sample",
        nargs="?",
        const=(5, None),
        type=parse_sample_arg,
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help="sample N rows (e.g. -sample 10), fraction (e.g. -sample 0.05), or percentage (e.g. -sample 5%%) (default: 5 rows)",
    )
    parser.add_argument(
        "-seed",
        dest="seed",
        type=int,
        default=None,
        metavar="N",
        help="random seed for -sample, for reproducible rows (default: random each run)",
    )
    parser.add_argument(
        "-arrange",
        dest="arrange",
        default=None,
        metavar="SPEC",
        action=_OrderedStore,
        help='sort rows by one or more columns with direction, e.g. -arrange "species,mass desc"',
    )
    parser.add_argument(
        "-by",
        dest="by",
        action=_OrderedAppend,
        default=None,
        metavar="COLUMNS",
        help="grouping columns (comma-separated), e.g. -by species or -by 'species,island'. "
        "Used by -agg, -mutate, -head, -tail.",
    )
    parser.add_argument(
        "-nrows",
        dest="nrows",
        type=parse_positive_int,
        default=None,
        metavar="N",
        help="cap the number of rows loaded (default: no cap)",
    )
    parser.add_argument(
        "-select",
        dest="select",
        action=_OrderedAppend,
        default=None,
        metavar="SPEC",
        help="restrict columns at this point in the pipeline (union of tokens in one SPEC): "
        "names, start:end slices, ~negated names/slices (~col, ~start:end), and key=value (dtype, "
        "contains, startswith, endswith, regex, exclude_dtype); repeat to filter remaining columns, "
        'including after -agg/-long/-wide, e.g. -select "~species" or -select "contains=bill"',
    )
    parser.add_argument(
        "-agg",
        dest="agg",
        nargs="?",
        const="sum",
        default=None,
        metavar="AGGFUNC",
        action=_OrderedValue,
        help="aggregate numeric columns using pytae agg; if -by is given, groups by those columns; "
        "without -by, computes a whole-table summary (grand total). "
        "Accepts a name (mean), a comma list (mean,sum,count), or column mappings "
        "(v1 = sum(), total = sum(v1), n = count()). Defaults to sum.",
    )
    parser.add_argument(
        "-fillna",
        dest="fillna",
        nargs="?",
        const=".",
        default=None,
        metavar="SPEC",
        action=_OrderedValue,
        help="fill missing values using pytae fillna(): scalar fill value (e.g. 0 or '.'), "
        "column mapping (e.g. 'a:0, b:N/A'), or 'val, col1, col2' (e.g. '0, a, b')",
    )
    parser.add_argument(
        "-dropna",
        dest="dropna",
        nargs="?",
        const="",
        default=None,
        metavar="COLS",
        action=_OrderedValue,
        help="drop rows containing missing values (bare -dropna drops completely empty rows; "
        '-dropna "col1,col2" drops rows where specified columns are missing; '
        "-dropna how=any drops rows where any column is missing)",
    )
    parser.add_argument(
        "-clean_columns",
        dest="clean_columns",
        action=_OrderedStore,
        metavar="KEY=VALUE,...",
        help="clean column header names, in order strip -> strip_special -> squeeze -> "
        "fill -> case -> dedupe: strip/squeeze/strip_special/dedupe are bools (bare "
        'key means true, e.g. "strip"), fill[=STR] replaces whitespace in a header '
        "(bare \"fill\" defaults to '_', omit entirely for no fill), "
        "case=lower|upper|proper (always needs a value); e.g. "
        '"strip,fill,case=lower" or "fill=\'$\',case=proper,dedupe=true"',
    )
    parser.add_argument(
        "-mask",
        dest="mask",
        action=_OrderedStore,
        metavar="SPEC",
        help="mask, redact, encrypt, or tokenize sensitive columns; e.g. "
        "'-mask \"email=hash, ssn=redact, name=encrypt\"' or '-mask \"user=tokenize\" -vault map.parquet'",
    )
    parser.add_argument(
        "-unmask",
        dest="unmask",
        action=_OrderedStore,
        metavar="COLS",
        help="unmask, decrypt, or de-tokenize sensitive columns; e.g. "
        '\'-unmask "name, ssn" -key "secret"\' or \'-unmask "user" -vault map.parquet\'',
    )
    parser.add_argument(
        "-alias",
        dest="alias",
        action=_OrderedStore,
        metavar="SPEC",
        help="replace raw or hashed column values with deterministic human-readable aliases "
        "(presets: company, name, email, city, alias, code); controlled by -seed; "
        'e.g. \'-alias "customer=company, rep=name" -seed 42\'',
    )
    parser.add_argument(
        "-key",
        dest="key",
        default=None,
        metavar="SECRET",
        help="secret key / passphrase for reversible -mask 'col=encrypt' and -unmask 'col'",
    )
    parser.add_argument(
        "-salt",
        dest="salt",
        default=None,
        metavar="SALT",
        help="optional salt string for one-way cryptographic hashing with -mask 'col=hash'",
    )
    parser.add_argument(
        "-vault",
        dest="vault",
        default=None,
        metavar="PATH",
        help="path to secure tokenization vault mapping file (.parquet, .csv, .json); used with -mask 'col=tokenize' and -unmask",
    )
    parser.add_argument(
        "-long",
        dest="long",
        nargs="?",
        const="",
        default=None,
        metavar="KEY=VALUE,...",
        action=_OrderedValue,
        help="melt numeric columns to long form (pytae long()); defaults c=variable, v=value; e.g. c=metric,v=reading",
    )
    parser.add_argument(
        "-wide",
        dest="wide",
        nargs="?",
        const="",
        default=None,
        metavar="KEY=VALUE,...",
        action=_OrderedValue,
        help="pivot long form to wide for 1-to-1 reshaping (pytae wide()); defaults c=variable, v=value; "
        "for aggregation or 2D contingency tables, use -pivot",
    )
    parser.add_argument(
        "-complete",
        dest="complete",
        default=None,
        metavar="SPEC",
        action=_OrderedAppend,
        help='turn implicit missing combinations into explicit rows (pytae complete()); e.g. -complete "bank, quarter, fill=0"',
    )
    parser.add_argument(
        "-pivot",
        dest="pivot",
        nargs="?",
        const="",
        default=None,
        metavar="KEY=VALUE,...",
        action=_OrderedValue,
        help="2-D pivot table (pytae pivot()); r=row_cols (optional), c=col_cols "
        "(optional), v=value_cols (optional; defaults to counts), a=aggfunc (default sum; n=size), "
        'dropna=false (default), f_v=val; e.g. -pivot "r=Region,c=Year,v=Sales,a=sum"',
    )
    parser.add_argument(
        "-o",
        dest="output",
        default=None,
        metavar="TARGET",
        help="output destination: a file path (e.g. 'out.csv', 'out.parquet'), "
        "a format for in-place or batch conversion ('csv', 'parquet', 'txt', 'dat', 'jsonl', 'csv.gz', 'jsonl.gz'), "
        "or 'clip' to copy to system clipboard",
    )
    parser.add_argument(
        "-out_dir",
        dest="out_dir",
        type=Path,
        default=None,
        metavar="DIR",
        help="target directory for exported files (created if it does not exist); requires -o/--output",
    )
    parser.add_argument(
        "-fmt",
        dest="fmt",
        default=None,
        metavar="FORMAT",
        help="input format when reading from STDIN or extensionless files: csv, parquet, jsonl, txt, tsv",
    )
    parser.add_argument(
        "-dlim",
        dest="dlim",
        default=None,
        metavar="CHAR",
        help="field delimiter for reading/writing .csv/.txt/.dat (default: ',' for .csv, "
        "tab for .txt, '|' for .dat); not used for .parquet or .sas7bdat",
    )
    parser.add_argument(
        "-encoding",
        dest="encoding",
        default=None,
        metavar="ENC",
        help="text encoding for .csv/.txt/.dat/.sas7bdat, e.g. latin-1 "
        "(default: latin-1 for .sas7bdat and .dat, pandas infer for .csv/.txt); "
        "not used for .parquet",
    )
    parser.add_argument(
        "-rename",
        dest="rename",
        action=_OrderedAppend,
        default=None,
        metavar="OLD:NEW,...",
        help='rename columns at this point in the pipeline (or during conversion), e.g. "old_a:new_a,old_b:new_b"',
    )
    parser.add_argument(
        "-opts",
        dest="opts",
        default=None,
        metavar="SPEC",
        help="reader options for file ingestion as key=value pairs, e.g. -opts 'skiprows=2, usecols=\"A:E\"' or targeted 'cust:skiprows=3'",
    )
    parser.add_argument(
        "-filter",
        dest="filter",
        action=_OrderedAppend,
        default=None,
        metavar="CONDITIONS",
        help="filter rows at this point in the pipeline using pytae filter(); conditions like \"col = 'val', col > 5\"",
    )
    parser.add_argument(
        "-assert",
        dest="assert_specs",
        action=_OrderedAppend,
        default=None,
        metavar="CONDITIONS",
        help="validate that all rows satisfy conditions at this point in the pipeline (raises error on violation), "
        'e.g. -assert "amount >= 0 and id.is_not_null()"',
    )
    parser.add_argument(
        "-explode",
        dest="explode",
        action=_OrderedAppend,
        default=None,
        metavar="COLUMNS",
        help='explode list/array-like columns into multiple rows (one per element), e.g. -explode tags or -explode "tags,items"',
    )
    parser.add_argument(
        "-mutate",
        dest="mutate",
        action=_OrderedAppend,
        default=None,
        metavar="SPEC",
        help="create/overwrite columns at this point in the pipeline using pytae mutate(); "
        '"new_col = expression" or multi-column "(col1, col2) = _ * 2" entries, comma-separated; '
        "column names in the expression stay unquoted (or bracketed [col name] for spaces), e.g. "
        '"bmi = body_mass_g / bill_length_mm ** 2" or "(starts_with=bill_) = _ / 10"',
    )
    parser.add_argument(
        "-sql",
        dest="sql",
        action=_OrderedAppend,
        default=None,
        metavar="QUERY",
        help="run a SQL query (via Polars SQLContext) against the current view at this point in "
        "the pipeline; in single-file mode the view is queryable as table `data`; "
        "in multi-table mode (e.g. pytae ord=orders.xlsx cust=customers.csv -sql '...'), "
        "each input table is queryable directly by its alias",
    )
    parser.add_argument(
        "-join",
        dest="join",
        action=_OrderedAppend,
        default=None,
        metavar="KEY=VALUE,...",
        help="join two frames into the pipeline (Polars join()); repeatable, to fold in "
        "one more file at a time; key=value tokens: left=/right= (optional — defaults to first two input "
        "tables, or 'data' for the pipeline's current result so far), "
        "on= (required; shared column name(s), or 'left:right' pairs if they "
        "differ between sides — quote on= if it has more than one column/pair, e.g. "
        "\"on='col a:cola,colb:colb'\"), how= (optional, default 'inner': "
        "inner/left/right/full/semi/anti/cross), validate= (optional, e.g. 1:1, 1:m)",
    )
    parser.add_argument(
        "-concat",
        dest="concat",
        nargs="?",
        const="",
        action=_OrderedAppend,
        default=None,
        metavar="FRAMES",
        help="stack frames row-wise into the pipeline (Polars concat()); repeatable; optional comma-separated list of table aliases "
        "(or 'data' for current result); defaults to all positional input tables in order, e.g. -concat or -concat 'Jan,Feb,Mar'",
    )
    parser.add_argument(
        "-facet",
        dest="facet",
        action=_OrderedAppend,
        default=None,
        metavar="SPEC",
        help='split -plot into a 1D (by=..., ncols=...) or 2D (rows=..., cols=...) small-multiples grid; must precede -plot; e.g. -facet "by=bank, ncols=2, sharex=true"',
    )
    parser.add_argument(
        "-plot",
        dest="plot",
        action=_OrderedAppend,
        default=None,
        metavar="SPEC",
        help='render visualization using pytae Plotter; repeatable for layered charts; e.g. -plot "kind=scatter, x=col1, y=col2, color=grp"',
    )
    parser.add_argument(
        "-set",
        dest="plot_set",
        action=_OrderedAppend,
        default=None,
        metavar="SPEC",
        help='configure axes, labels, limits, ticks, and formatters on the active -plot figure; repeatable; e.g. -set "xlabel=Day, ylabel=Bill, yfmt=\'$,.0f\', xrot=0, grid=y"',
    )
    parser.add_argument(
        "-progress",
        nargs="?",
        const=200_000,
        type=parse_positive_int,
        default=None,
        metavar="N",
        help="show row-count progress while converting large files (default: 200000 rows per chunk; optional N sets chunk size)",
    )
    parser.add_argument(
        "-time",
        dest="time",
        nargs="?",
        const=1,
        type=parse_positive_int,
        default=None,
        metavar="N",
        help="measure and print pipeline execution time (default: 1 run; optional N runs the pipeline N times and reports avg/min/max/total)",
    )
    parser.add_argument(
        "-pretty",
        action="store_true",
        help="table formatting is now automatically detected (boxed table for terminal, bare unbordered for pipes)",
    )
    parser.add_argument(
        "-pager",
        action="store_true",
        help="pipe long table or inspect outputs through system pager ($PAGER or less)",
    )
    parser.add_argument(
        "-round",
        dest="round_ndigits",
        type=int,
        default=None,
        metavar="N",
        help="round numeric columns to N decimal places before printing/copying; "
        "non-numeric columns are left unchanged",
    )
    parser.add_argument(
        "-tol",
        dest="tol",
        type=float,
        default=None,
        metavar="N",
        help="numeric difference tolerance / threshold for dataset comparison (-diff); e.g. -tol 0.001 or -tol 1e-4",
    )
    parser.add_argument(
        "-v",
        "-verbose",
        dest="verbose",
        action="store_true",
        help="enable verbose output",
    )
    return parser


def _format_duration_ms(secs: float) -> str:
    ms = secs * 1000.0
    if secs >= 1.0:
        return f"{ms:.2f} ms ({secs:.3f} s)"
    return f"{ms:.2f} ms"


def _format_timing_summary(durations: list[float]) -> str:
    n = len(durations)
    if n <= 1:
        d = durations[0] if durations else 0.0
        return f"Elapsed (1 run): {_format_duration_ms(d)}"
    total = sum(durations)
    avg = total / n
    mn = min(durations)
    mx = max(durations)
    return (
        f"Elapsed ({n} runs): avg {_format_duration_ms(avg)} | "
        f"min {_format_duration_ms(mn)} | "
        f"max {_format_duration_ms(mx)} | "
        f"total {_format_duration_ms(total)}"
    )


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else list(argv)

    # Shell completion generators: `pytae --completion [shell]` and `pytae --install-completion`
    if raw_argv and raw_argv[0] in ("--completion", "-completion"):
        from pytae.completion import run_completion

        return run_completion(raw_argv[1:])

    if raw_argv and raw_argv[0] in ("--install-completion", "-install-completion"):
        from pytae.completion import run_install_completion

        return run_install_completion(raw_argv[1:])

    # First-run interactive TTY completion hint
    from pytae.completion import check_first_run_hint

    check_first_run_hint()

    # Legacy bare subcommand redirects (strictly retired in favor of single-hyphen flags)
    if raw_argv and raw_argv[0] == "doc":
        parser = build_parser()
        parser.error("'pytae doc' has been retired; use 'pytae -doc' instead (e.g. pytae -doc explode)")

    if raw_argv and raw_argv[0] == "mcp":
        parser = build_parser()
        parser.error("'pytae mcp' has been retired; use 'pytae -mcp' instead")

    if raw_argv and raw_argv[0] == "check":
        parser = build_parser()
        parser.error("'pytae check' has been retired; use 'pytae -check' instead")

    if raw_argv and raw_argv[0] == "repl":
        parser = build_parser()
        parser.error("The standalone REPL has been retired; use IPython with 'import pytae as pt'.")

    # Static DSL syntax check flag: `pytae -check [paths...]`
    if raw_argv and raw_argv[0] in ("-check", "--check"):
        from pytae.validation import run_cli_check

        return run_cli_check(raw_argv[1:])

    # Documentation search flag: `pytae -doc [query...]`
    if raw_argv and raw_argv[0] in ("-doc", "--doc"):
        from pytae.doc_search import cli_doc_search

        return cli_doc_search(raw_argv[1:])

    # MCP server flag: `pytae -mcp`
    if raw_argv and raw_argv[0] in ("-mcp", "--mcp"):
        from pytae.doc_search import run_mcp_server

        return run_mcp_server()

    # Retired REPL / .pt script flags
    if raw_argv and raw_argv[0] in ("--interactive", "-interactive", "-repl", "--repl"):
        parser = build_parser()
        parser.error("The standalone REPL has been retired; use 'pytae <path> -i' for interactive exploration.")

    if raw_argv and raw_argv[0] in ("-run", "--run"):
        parser = build_parser()
        parser.error("'.pt' scripts and '-run' have been retired; use Python scripts ('.py') or IPython ('%export').")

    if raw_argv and raw_argv[0] in ("-save", "--save"):
        sys.stderr.write("pytae error: '-save' is not a CLI option; use '-o <file>'.\n")
        return 1

    if len(raw_argv) == 1 and raw_argv[0].lower().endswith(".py"):
        sys.stderr.write(f"pytae error: '{raw_argv[0]}' is a Python script; run with 'python {raw_argv[0]}'.\n")
        return 1

    if len(raw_argv) == 1 and raw_argv[0].lower().endswith(".pytae"):
        script_path = Path(raw_argv[0])
        if not script_path.is_file():
            sys.stderr.write(f"pytae error: Script file not found: '{raw_argv[0]}'\n")
            return 1
        from pytae.explore.editor import run_pytae_script_headless

        return run_pytae_script_headless(script_path.read_text(encoding="utf-8"), str(script_path))

    if len(raw_argv) == 1 and raw_argv[0].lower().endswith(".sql"):
        sql_path = Path(raw_argv[0])
        if not sql_path.is_file():
            sys.stderr.write(f"pytae error: SQL file not found: '{raw_argv[0]}'\n")
            return 1
        from pytae.explore.execution import _run_sql_magic
        from pytae.explore.terminal import _err_line

        try:
            res_df = _run_sql_magic(sql_path.read_text(encoding="utf-8"), {}, "")
            sys.stdout.write(f"{res_df}\n")
            return 0
        except Exception as exc:
            sys.stderr.write(f"pytae error ({sql_path}): {_err_line(exc)}\n")
            return 1

    if not raw_argv and not sys.stdin.isatty():
        try:
            script_text = sys.stdin.read()
        except OSError:
            script_text = ""
        if script_text.strip():
            from pytae.explore.editor import run_pytae_script_headless

            return run_pytae_script_headless(script_text, "<stdin>")

    if len(raw_argv) == 1 and raw_argv[0].lower().endswith(".pt"):
        parser = build_parser()
        parser.error("'.pt' scripts have been retired; use Python scripts ('.py') or IPython ('%export').")

    # Check for keyword-specific help: `pytae -help <keyword>` or `pytae -h <keyword>`
    if len(raw_argv) >= 2 and raw_argv[0] in ("-h", "--help", "-help") and not raw_argv[1].startswith("-"):
        from pytae.cli_help import get_keyword_help

        topic = " ".join(raw_argv[1:])
        msg = get_keyword_help(topic)
        print(msg)
        return 0

    parser = build_parser()

    retired_redirects = [
        (("-output",), "'-output' is not recognized; use '-o <target>' instead"),
        (("-od",), "'-od' is not recognized; use '-out_dir <dir>' instead"),
        (("-out-dir",), "'-out-dir' is not recognized; use '-out_dir <dir>' instead"),
        (("-examples",), "'-examples' is not recognized; use '-cheatsheet' instead"),
        (("-browse",), "'-browse' has been retired; use '-i' instead"),
        (("-explore",), "'-explore' has been renamed to '-i'"),
        (("-limit",), "'-limit' is not recognized; use '-nrows <N>' instead"),
        (("-tolerance",), "'-tolerance' is not recognized; use '-tol <threshold>' instead"),
        (("-repl", "-interactive"), "The standalone REPL has been retired; use 'pytae <path> -i' instead"),
        (("-query",), "'-query' has been removed; use '-filter' instead"),
        (("-qry",), "'-qry' has been removed; use '-filter' instead"),
        (("-unique",), "'-unique' has been removed; use '-distinct' instead"),
        (("-dedupe",), "'-dedupe' has been removed; use '-distinct' instead"),
        (("-dup", "--dup"), "'-dup' is not supported; use '-dups' instead"),
        (("-outlier", "--outlier"), "'-outlier' is not supported; use '-outliers' instead"),
        (("-sort_by", "-sort"), "'-sort_by' has been deprecated; use '-arrange' instead"),
        (("-agg_df",), "'-agg_df' has been removed; use '-agg' instead"),
        (("-to_clip",), "'-to_clip' has been removed; use '-o clip' instead"),
        (("-convert",), "'-convert' has been removed; use '-o <filename>' or '-o <format>' instead"),
        (("-slice_max",), "'-slice_max' has been removed; use '-arrange ... -head N' instead"),
        (
            ("-slice_min",),
            "'-slice_min' has been removed; use '-arrange ... -tail N' (or '-arrange ... desc -head N') instead",
        ),
        (
            ("-pick",),
            "'-pick' has been removed; use '-arrange ... -head N' (or '-by ... -arrange ... -head N') instead",
        ),
        (("-group_by",), "'-group_by' has been removed; use '-by' instead"),
        (("-groupby",), "'-groupby' has been removed; use '-by' instead"),
        (("-handle_missing",), "'-handle_missing' has been removed; use '-fillna' instead"),
        (("-fill_null",), "'-fill_null' has been removed; use '-fillna' instead"),
        (("-fill_nan",), "'-fill_nan' has been removed; use '-fillna' instead"),
        (("-drop_nulls",), "'-drop_nulls' has been removed; use '-dropna' instead"),
        (("-drop_na",), "'-drop_na' has been removed; use '-dropna' instead"),
        (("-value_counts",), "'-value_counts' has been removed; use '-freq' instead"),
        (("-info",), "'-info' has been removed; use '-glimpse' instead"),
        (
            ("-replace_values",),
            "'-replace_values' has been removed; use '-mutate' with map() or .str.replace() instead",
        ),
        (
            ("-session", "--session", "-sessions"),
            "'-session' has been removed; use IPython with 'import pytae as pt' and '%checkpoint <name>' / '%export'",
        ),
        (
            ("-s",),
            "'-s' is not recognized; use IPython with 'import pytae as pt' and '%checkpoint <name>' / '%export'",
        ),
        (("-opt",), "'-opt' is not recognized; use '-opts' instead"),
        (("-frac",), "-frac is deprecated and removed; use '-sample <val>' (e.g. -sample 0.05 or -sample 5%)"),
        (
            ("-diff_schema", "-diff-schema"),
            "'-diff_schema' is not recognized; use '-diff \"<target>,schema\"' instead",
        ),
    ]
    # Check retired flags only on actual flag positions (skip values of preceding option flags)
    flag_position_tokens: list[str] = []
    skip_val = False
    for tok in raw_argv:
        if skip_val:
            skip_val = False
            continue
        flag_position_tokens.append(tok)
        if tok.startswith("-") and "=" not in tok:
            act = parser._option_string_actions.get(tok)
            if act is not None and act.nargs not in (0, "?"):
                skip_val = True
    for aliases, msg in retired_redirects:
        if any(arg in aliases or any(arg.startswith(f"{a}=") for a in aliases) for arg in flag_position_tokens):
            parser.error(msg)

    args, extras = parser.parse_known_args(argv)
    if args.interactive and args.output:
        parser.error("-i cannot be combined with -o; export inside -i with E or -o in ':'")
    if extras:
        path_extras = [e for e in extras if _is_path_like(e)]
        if path_extras:
            if args.path is None:
                args.path = []
            elif not isinstance(args.path, list):
                args.path = [args.path]
            args.path.extend(path_extras)
            extras = [e for e in extras if not _is_path_like(e)]

        if extras:
            msg = f"unrecognized arguments: {' '.join(extras)}"
            if extras and all(not e.startswith("-") for e in extras):
                # likely an unquoted value with a space (e.g. a column name) split by the
                # shell into separate argv tokens -- the whole spec needs one pair of quotes
                msg += (
                    "\nIf this is part of a value with a space (e.g. a column name), wrap the "
                    'whole spec in quotes, e.g. -select "col a,col b" -- see docs/guides/select.md.'
                )
            parser.error(msg)

    has_progress = args.progress is not None
    chunk_size = args.progress or 200_000
    args.progress = has_progress
    args.chunk_size = chunk_size

    op_order = getattr(args, "op_order", [])
    last_idx = len(op_order) - 1
    diff_produces_df = False
    if "diff" in op_order:
        from pytae.cli_run import _diff_spec_wants_rows

        diff_produces_df = _diff_spec_wants_rows(str(args.diff or ""))
    for idx, op in enumerate(op_order):
        if op in NON_DF_TERMINAL_OPS and not (op == "diff" and diff_produces_df) and idx != last_idx:
            parser.error(
                f"-{op} does not return a DataFrame/Series, so no flag may follow it "
                f"(except '-o clip'; matches pandas: you can't chain another call off "
                f"df.shape/df.columns/df.dtypes/df.glimpse())"
            )

    out_target = str(args.output).strip() if args.output is not None else None
    if out_target is not None:
        out_target = normalize_git_bash_path(out_target)
    if out_target is not None and out_target.lower() == "clipboard":
        parser.error("'-o clipboard' is not supported; use '-o clip' instead")
    args.output = out_target
    is_clip = out_target is not None and out_target.lower() == "clip"
    is_file = out_target is not None and not is_clip

    if args.out_dir is not None:
        if args.output is None:
            parser.error("-out_dir requires -o/--output")
        if is_clip:
            parser.error("-out_dir cannot be used with '-o clip'")
        args.out_dir.mkdir(parents=True, exist_ok=True)

    if is_file and any(op in NON_DF_TERMINAL_OPS for op in op_order):
        from pytae.cli_run import _diff_spec_wants_rows

        non_df_ops = [
            op
            for op in op_order
            if op in NON_DF_TERMINAL_OPS and not (op == "diff" and _diff_spec_wants_rows(str(args.diff or "")))
        ]
        if non_df_ops:
            bad_op = non_df_ops[0]
            parser.error(
                f"-{bad_op} does not produce a tabular DataFrame, so it cannot be exported to a file; "
                f"use '-o clip' or view in terminal"
            )

    raw_paths = args.path if isinstance(args.path, list) else ([args.path] if args.path else [])

    if not raw_paths:
        if args.interactive:
            from pytae.explore import explore_dataframe

            explore_dataframe(None, title="pytae", allow_empty=True)
            return 0
        if _is_stdin_piped():
            raw_paths = ["-"]
            args.path = ["-"]
        else:
            parser.error("the following arguments are required: path")

    if args.interactive and len(raw_paths) == 1 and not any(
        getattr(args, attr, None)
        for attr in ("filter", "mutate", "select", "agg", "arrange", "sql", "join", "concat", "head", "tail")
    ):
        dir_cand = Path(os.path.expandvars(os.path.expanduser(raw_paths[0])))
        if dir_cand.is_dir():
            from pytae.explore import explore_dataframe

            os.chdir(dir_cand.resolve())
            explore_dataframe(None, title="pytae", allow_empty=True)
            return 0

    is_relational = bool(args.join or args.concat or ((args.sql or args.interactive) and len(raw_paths) > 1))

    if args.meta and (is_relational or len(raw_paths) > 1):
        parser.error("-meta cannot be used with multiple files")
    if args.join and len(raw_paths) < 2:
        parser.error("-join requires at least two input tables")
    if args.concat and len(raw_paths) < 2 and not any(ch in str(raw_paths[0]) for ch in "*?["):
        parser.error("-concat requires at least two input tables")
    if is_relational:
        if not op_order or op_order[0] not in ("join", "sql", "concat", "interactive"):
            parser.error("multi-table mode requires -join, -concat, -sql, or -i as its first operation")
        if is_file and out_target is not None and out_target.lower() in _FORMAT_SHORTHANDS:
            parser.error(f"-o {out_target}: in multi-table mode, an explicit output file path is required")

    show_all = not any(
        [
            args.shape,
            args.cols,
            args.dtype,
            args.nulls,
            args.schema,
            args.describe,
            args.interactive,
            args.glimpse,
            args.distinct is not None,
            args.dups is not None,
            args.outliers is not None,
            args.count is not None,
            args.freq is not None,
            args.hist is not None,
            args.bar is not None,
            args.scatter is not None,
            args.corr is not None,
            args.head is not None,
            args.tail is not None,
            args.sample is not None,
            args.arrange is not None,
            args.agg is not None,
            args.fillna is not None,
            args.dropna is not None,
            args.long is not None,
            args.wide is not None,
            args.complete is not None,
            args.pivot is not None,
            args.select,
            args.filter,
            args.assert_specs,
            args.explode,
            args.mutate,
            args.sql,
            args.rename,
            args.clean_columns is not None,
            args.mask is not None,
            args.unmask is not None,
            args.alias is not None,
            args.assert_specs,
            args.explode,
            args.join,
            args.concat,
            args.meta,
            args.diff is not None,
            args.facet is not None,
            args.plot is not None,
            args.plot_set is not None,
        ]
    )

    wants_df = any(
        [
            args.cols,
            args.dtype,
            args.nulls,
            args.schema,
            args.describe,
            args.interactive,
            show_all,
            args.distinct is not None,
            args.dups is not None,
            args.outliers is not None,
            args.count is not None,
            args.freq is not None,
            args.hist is not None,
            args.bar is not None,
            args.corr is not None,
            args.head is not None,
            args.tail is not None,
            args.sample is not None,
            args.arrange is not None,
            args.agg is not None,
            args.fillna is not None,
            args.dropna is not None,
            args.long is not None,
            args.wide is not None,
            args.complete is not None,
            args.pivot is not None,
            args.clean_columns is not None,
            args.mask is not None,
            args.unmask is not None,
            args.alias is not None,
            args.assert_specs,
            args.explode,
            args.join,
            args.concat,
            args.facet is not None,
            args.plot is not None,
            args.plot_set is not None,
        ]
    )
    if is_clip and args.shape and wants_df:
        parser.error(
            "-o clip can't combine -shape (not a DataFrame/Series) with a DataFrame-producing flag "
            "like -head/-tail/-cols/-dtype/-nulls/-describe/-distinct/-dups/-outliers/-count/-sample/-arrange/"
            "-agg/-fillna/-long/-wide/-pivot/-clean_columns/-join/-concat/-freq/-hist/-bar/-corr/-plot; "
            "run -shape separately"
        )
    if (
        args.by is not None
        and args.agg is None
        and not args.mutate
        and args.complete is None
        and args.head is None
        and args.tail is None
        and args.count is None
        and args.sample is None
        and args.outliers is None
    ):
        parser.error("-by requires -agg, -mutate, -head, -tail, -count, or -sample to follow it")
    if args.tol is not None and args.diff is None:
        parser.error("-tol requires -diff")
    if args.unmask is not None and not args.key and not args.vault:
        parser.error("-unmask requires -key/--key (for encryption) and/or -vault/--vault (for tokenization)")

    try:
        rename_specs = [parse_rename(raw) for raw in (args.rename or [])]
        select_specs = [parse_select_spec(raw) for raw in (args.select or [])]
        filter_specs = [parse_filter(raw) for raw in (args.filter or [])]
        mutate_specs = list(args.mutate or [])
        sql_specs = list(args.sql or [])
        join_specs = [parse_join_arg(raw) for raw in (args.join or [])]
        concat_specs = [parse_concat_arg(raw) for raw in (args.concat or [])]
    except ValueError as exc:
        parser.error(str(exc))

    paths: list[Path | str] = []
    batch = False
    if not is_relational:
        try:
            paths = expand_paths(raw_paths)
        except ValueError as exc:
            parser.error(str(exc))
        batch = len(paths) > 1

        if batch and args.output is not None:
            if is_clip:
                parser.error("-o clip cannot be used with multiple matched files")
            if out_target is not None and out_target.lower() not in _FORMAT_SHORTHANDS:
                parser.error(
                    "-o/--output with multiple matched files requires a format (e.g. '-o csv' or '-o parquet'), "
                    "not a single file path"
                )
            assert out_target is not None
            fmt = out_target.lower()
            ext = ".parquet" if fmt == "pq" else f".{fmt}"
            dest_map: dict[Path, Path | str] = {}
            for p in paths:
                p_obj = Path(p)
                clean_name = p_obj.name[:-3] if p_obj.name.lower().endswith(".gz") else p_obj.name
                dest_name = f"{Path(clean_name).stem}{ext}"
                dest = (
                    (args.out_dir / dest_name).resolve()
                    if args.out_dir is not None
                    else p_obj.with_name(dest_name).resolve()
                )
                if dest in dest_map:
                    parser.error(
                        f"-o {out_target}: multiple input files resolve to the same destination path '{dest}': "
                        f"'{dest_map[dest]}' and '{p}'"
                    )
                dest_map[dest] = p

    def _execute_once() -> int:
        if is_relational:
            global_opts, targeted_opts = parse_reader_opts(getattr(args, "opts", None))
            frames: dict[str, Any] = {}
            frame_sources: dict[str, str] = {}
            frame_source_opts: dict[str, dict[str, Any]] = {}
            aliases_seen: set[str] = set()
            for raw_tok in raw_paths:
                try:
                    entry = parse_input_target(raw_tok)
                except ValueError as exc:
                    parser.error(str(exc))
                alias = entry["alias"]
                if alias in aliases_seen:
                    parser.error(f"duplicate alias '{alias}'; assign explicit aliases like 'a={raw_tok}'")
                aliases_seen.add(alias)
                raw_entry = entry["path"].strip()
                if is_db_or_cloud_uri(raw_entry):
                    entry_path = raw_entry
                elif raw_entry.startswith("sample:"):
                    from pytae import _DATASET_NAMES, DATA_PATH

                    sample_name = raw_entry[7:].strip().removesuffix(".parquet")
                    sample_file = DATA_PATH / f"{sample_name}.parquet"
                    if not sample_file.exists():
                        available = ", ".join(_DATASET_NAMES)
                        parser.error(f"unknown sample dataset '{sample_name}'. Available: {available}")
                    entry_path = sample_file
                else:
                    entry_path = Path(entry["path"])
                    if not entry_path.exists() and not any(ch in str(entry_path) for ch in "*?["):
                        from pytae import DATA_PATH

                        candidate = DATA_PATH / entry_path.name
                        if not candidate.exists():
                            candidate = DATA_PATH / f"{entry_path.stem}.parquet"
                        if candidate.exists():
                            entry_path = candidate
                        else:
                            parser.error(f"file not found: {entry_path}")
                opts = dict(global_opts)
                opts.update(targeted_opts.get(alias, {}))
                sep_val = opts.pop("sep", None) or opts.pop("delimiter", None) or args.dlim
                enc_val = opts.pop("encoding", None) or args.encoding
                chunk_val = opts.pop("chunk_size", None) or args.chunk_size or 200_000
                sheet_name_val = opts.pop("sheet_name", None)
                try:
                    reader = get_reader(
                        entry_path,
                        sep=sep_val,
                        encoding=enc_val,
                        chunk_size=chunk_val,
                        sheet_name=sheet_name_val,
                        **opts,
                    )
                except ValueError as exc:
                    parser.error(str(exc))
                try:
                    if args.progress:
                        frames[alias] = reader.to_dataframe(
                            nrows=args.nrows, progress=args.progress, chunk_size=args.chunk_size or 200_000
                        )
                    else:
                        frames[alias] = reader.to_polars(nrows=args.nrows)
                    frame_sources[alias] = (
                        raw_entry
                        if raw_entry.startswith("sample:") or is_db_or_cloud_uri(raw_entry)
                        else str(entry_path.resolve() if isinstance(entry_path, Path) else entry_path)
                    )
                    reload_opts: dict[str, Any] = dict(opts)
                    if sep_val is not None:
                        reload_opts["sep"] = sep_val
                    if enc_val is not None:
                        reload_opts["encoding"] = enc_val
                    if chunk_val is not None:
                        reload_opts["chunk_size"] = chunk_val
                    if sheet_name_val is not None:
                        reload_opts["sheet_name"] = sheet_name_val
                    if args.nrows is not None:
                        reload_opts["nrows"] = args.nrows
                    frame_source_opts[alias] = reload_opts
                except UnicodeError as exc:
                    parser.error(_encoding_error_message(entry_path, args.encoding, exc))
                except Exception as exc:
                    if "utf-8" in str(exc).lower():
                        parser.error(
                            _encoding_error_message(
                                entry_path, args.encoding, UnicodeDecodeError("utf-8", b"", 0, 1, str(exc))
                            )
                        )
                    parser.error(str(exc))
            args._table_sources = frame_sources
            args._table_source_opts = frame_source_opts
            failed = _process_path(
                None,
                args,
                parser,
                False,
                show_all=show_all,
                select_specs=select_specs,
                filter_specs=filter_specs,
                mutate_specs=mutate_specs,
                sql_specs=sql_specs,
                rename_specs=rename_specs,
                frames=frames,
                join_specs=join_specs,
                concat_specs=concat_specs,
            )
            return 1 if failed else 0

        code = 0
        global_opts, targeted_opts = parse_reader_opts(getattr(args, "opts", None))
        for idx_p, path in enumerate(paths):
            if batch:
                print(f"== {path} ==")
            opts = dict(global_opts)
            if idx_p < len(raw_paths):
                try:
                    t = parse_input_target(raw_paths[idx_p])
                    opts.update(targeted_opts.get(t["alias"], {}))
                    args._table_name = t["alias"]
                except ValueError as exc:
                    parser.error(str(exc))
            try:
                failed = _process_path(
                    path,
                    args,
                    parser,
                    batch,
                    show_all=show_all,
                    select_specs=select_specs,
                    filter_specs=filter_specs,
                    mutate_specs=mutate_specs,
                    sql_specs=sql_specs,
                    rename_specs=rename_specs,
                    reader_opts=opts,
                )
            except UnicodeDecodeError as exc:
                failed = _fail(parser, batch, _encoding_error_message(path, args.encoding, exc))
            except UnicodeEncodeError as exc:
                failed = _fail(
                    parser,
                    batch,
                    f"pytae: console encoding error: cannot display Unicode characters with encoding '{getattr(sys.stdout, 'encoding', 'unknown')}'; please set PYTHONUTF8=1 or use a UTF-8 console: {exc}",
                )
            if failed:
                code = 1
        return code

    if args.time is None:
        return _execute_once()

    import contextlib
    import io as _io
    import time as _time

    runs = args.time
    durations: list[float] = []
    exit_code = 0
    for run_idx in range(runs):
        t0 = _time.perf_counter()
        if run_idx == 0:
            exit_code = _execute_once()
        else:
            with contextlib.redirect_stdout(_io.StringIO()):
                exit_code = _execute_once()
        durations.append(_time.perf_counter() - t0)
        if exit_code != 0:
            break
    if exit_code == 0:
        print(_format_timing_summary(durations))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
