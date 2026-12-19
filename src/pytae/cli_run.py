"""Execute one CLI pipeline: display/convert/agg ops against a file or named frames."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pytae._pandas_compat import is_pandas_df, is_pandas_obj, is_pandas_series, lazy_pd
from pytae.cli_parsing import (
    normalize_git_bash_path,
    parse_agg,
    parse_clean_columns_arg,
    parse_columns,
    parse_fillna_spec,
    parse_kv_spec,
    parse_long_arg,
    parse_pivot_arg,
    parse_wide_arg,
    unknown_columns_message,
)

if TYPE_CHECKING:
    import pandas as pd
else:
    pd = lazy_pd
from pytae.cli_pipeline import _Pipeline
from pytae.polars_engine import _ensure_eager
from pytae.readers import (
    DataFrameReader,
    StdinReader,
    _split_path_suffixes,
    get_reader,
    is_db_or_cloud_uri,
    write_dataframe,
)


def _apply_round(df: Any, ndigits: int | None) -> Any:
    """Round numeric columns to ndigits; non-numeric columns pass through unchanged."""
    import polars as pl

    df = _ensure_eager(df)
    if ndigits is None:
        return df
    if is_pandas_df(df):
        return df.round(ndigits)
    try:
        import polars.selectors as cs

        if isinstance(df, pl.DataFrame):
            return df.with_columns(cs.numeric().round(ndigits))
    except Exception:
        pass
    return df


def _format_table(
    df: Any,
    *,
    index: bool | None = None,
    pretty: bool = False,
    is_tty: bool | None = None,
    tbl_rows: int | None = None,
) -> str:
    """Render tabular data directly using Polars.

    Auto-detects TTY output:
    - Interactive terminal (isatty): renders Polars default boxed table with shape & dtypes.
    - Piped / redirected (not isatty): renders bare unbordered plain text without shape or dtype headers.
    """
    if is_tty is None:
        is_tty = hasattr(sys.stdout, "isatty") and sys.stdout.isatty()

    import polars as pl

    df = _ensure_eager(df)

    if is_tty:
        if isinstance(df, pl.DataFrame):
            pldf = df
        elif is_pandas_df(df):
            if index is None:
                index = not (isinstance(df.index, pd.RangeIndex) and df.index.name is None)
            try:
                pldf = pl.from_pandas(df.reset_index() if index else df)
            except Exception:
                return df.to_string(index=index)
        else:
            return str(df)

        n_rows = len(pldf)
        if tbl_rows is None:
            tbl_rows = max(n_rows, 10) if n_rows <= 25 else 10
        with pl.Config(tbl_rows=tbl_rows):
            return str(pldf)

    # Non-TTY / Piped / Redirected: Bare output
    if is_pandas_df(df):
        if index is None:
            index = not (isinstance(df.index, pd.RangeIndex) and df.index.name is None)
        return df.to_string(index=index)

    if isinstance(df, pl.DataFrame):
        if len(df) == 0:
            return f"Empty DataFrame\nColumns: {list(df.columns)}\nIndex: []"
        if len(df) <= 1000:
            return df.to_pandas().to_string(index=False)
        with pl.Config(
            tbl_formatting="NOTHING",
            tbl_hide_column_data_types=True,
            tbl_hide_dataframe_shape=True,
            tbl_width_chars=10_000,
            tbl_rows=-1,
            tbl_cols=-1,
        ):
            return "\n".join(line.strip() for line in str(df).splitlines())

    return str(df)


def _split_width_arg(flag: str, arg: str | None) -> tuple[str | None, int]:
    width = 20
    if arg and ",width=" in arg:
        c_part, _, w_part = arg.partition(",width=")
        try:
            return c_part.strip(), int(w_part.strip())
        except ValueError:
            raise SystemExit(f"{flag}: invalid width='{w_part.strip()}'; expected positive integer") from None
    return arg, width


def _run_viz_op(flag: str, func: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return func(*args, **kwargs)
    except KeyError as exc:
        raise SystemExit(str(exc)) from None
    except ValueError as exc:
        raise SystemExit(f"{flag}: {exc}") from None


def _compute_freq(source_df: Any, col: str | None, dropna: bool) -> Any:
    from pytae.other_utilities import freq

    target_col, width = _split_width_arg("-freq", col)
    return _run_viz_op("-freq", freq, source_df, col=target_col, dropna=dropna, width=width)


def _compute_hist(source_df: Any, hist_arg: str | None) -> Any:
    from pytae.other_utilities import hist

    target_arg, width = _split_width_arg("-hist", hist_arg)
    return _run_viz_op("-hist", hist, source_df, col=target_arg, width=width)


def _compute_bar(source_df: Any, bar_arg: str | None) -> Any:
    from pytae.cli_parsing import parse_bar_spec
    from pytae.other_utilities import bar

    spec = parse_bar_spec(bar_arg)
    return _run_viz_op(
        "-bar",
        bar,
        source_df,
        cat=spec["cat"],
        val=spec["val"],
        limit=spec["limit"],
        pct=spec["pct"],
        width=spec["width"],
    )


def _compute_scatter(source_df: Any, scatter_arg: str | None) -> str:
    from pytae.cli_parsing import parse_scatter_spec
    from pytae.other_utilities import scatter

    spec = parse_scatter_spec(scatter_arg)
    return _run_viz_op(
        "-scatter",
        scatter,
        source_df,
        x=spec["x"],
        y=spec["y"],
        width=spec["width"],
        height=spec["height"],
        limit_x=spec["limit_x"],
        limit_y=spec["limit_y"],
    )


def _compute_corr(source_df: Any, corr_arg: str | None) -> Any:
    from pytae.cli_parsing import parse_corr_spec
    from pytae.other_utilities import corr

    spec = parse_corr_spec(corr_arg)
    return _run_viz_op(
        "-corr",
        corr,
        source_df,
        target=spec["target"],
        pairs=spec["pairs"],
        method=spec["method"],
    )


def _copy_to_clipboard(text: str) -> None:
    """Copy text to the system clipboard via pbcopy/clip/xclip; warns on stderr if none is available."""
    text = text.rstrip("\r\n")
    if sys.platform == "darwin":
        cmd = ["pbcopy"]
    elif sys.platform == "win32":
        cmd = ["clip"]
    else:
        cmd = ["xclip", "-selection", "clipboard"]
    try:
        subprocess.run(cmd, input=text.encode(), check=True)
    except (OSError, subprocess.CalledProcessError):
        try:
            import pandas.io.clipboard as cb

            cb.copy(text)
        except Exception:
            print("pytae: unable to copy to clipboard (no clipboard utility found)", file=sys.stderr)


def _copy_df_to_clipboard(df: Any, index: bool = False, header: bool = True) -> None:
    """Copy a DataFrame or Series to the system clipboard as TSV without a trailing newline."""
    if hasattr(df, "to_pandas"):
        pdf = df.to_pandas()
    else:
        pdf = df
    if hasattr(pdf, "to_clipboard"):
        try:
            if is_pandas_series(pdf):
                pdf.to_clipboard(index=index, header=header)
            else:
                pdf.to_clipboard(index=index)
        except Exception:
            pass
    if is_pandas_obj(pdf):
        tsv = pdf.to_csv(sep="\t", index=index, header=header)
    else:
        import polars as pl

        if isinstance(df, pl.DataFrame):
            tsv = df.to_pandas().to_csv(sep="\t", index=index, header=header)
        else:
            tsv = str(df)
    _copy_to_clipboard(tsv.rstrip("\r\n"))


def _output_text(text: str, args: argparse.Namespace) -> None:
    """Output text to stdout, piping through pydoc.pager if -pager is requested."""
    output_fn = getattr(args, "output_fn", None)
    if output_fn is not None:
        output_fn(text)
        return
    if getattr(args, "pager", False):
        import pydoc

        pydoc.pager(text)
    else:
        try:
            print(text)
        except UnicodeEncodeError:
            encoding = getattr(sys.stdout, "encoding", None) or "ascii"
            if hasattr(sys.stdout, "buffer"):
                sys.stdout.buffer.write((text + "\n").encode(encoding, errors="replace"))
            else:
                print(text.encode(encoding, errors="replace").decode(encoding))


def _format_bytes(num: int | float) -> str:
    """Format byte counts into human-readable strings (e.g. 1.2 KB, 3.4 MB)."""
    val = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(val) < 1024.0:
            return f"{val:3.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} PB"


def _extract_metadata(path: Path, *, sep: str | None = None, encoding: str | None = None) -> str:
    """Extract file metadata without scanning full row data (fastest on Parquet)."""
    if not path.exists():
        return f"File not found: {path}"
    suffix, compression = _split_path_suffixes(path)
    file_bytes = path.stat().st_size
    lines: list[str] = [f"File: {path.name}", f"File size: {_format_bytes(file_bytes)}"]
    if suffix in (".parquet", ".pq"):
        try:
            import pyarrow.parquet as pa_parquet

            pf = pa_parquet.ParquetFile(path)
            md = pf.metadata
            lines.append(f"Format: Parquet (version {md.format_version})")
            lines.append(f"Rows: {md.num_rows:,}")
            lines.append(f"Columns: {md.num_columns}")
            lines.append(f"Row groups: {md.num_row_groups}")
            codecs: set[str] = set()
            total_uncompressed = 0
            for j in range(md.num_row_groups):
                rg = md.row_group(j)
                total_uncompressed += rg.total_byte_size
                for i in range(md.num_columns):
                    codecs.add(str(rg.column(i).compression))
            codec_str = ", ".join(sorted(codecs)) if codecs else "None"
            lines.append(f"Compression: {codec_str}")
            lines.append(f"Uncompressed data size: {_format_bytes(total_uncompressed)}")
            ratio = (file_bytes / total_uncompressed * 100) if total_uncompressed else 100
            lines.append(f"Space saving: {100 - ratio:.1f}%")
            lines.append("")
            lines.append("Schema:")
            schema = pf.schema_arrow
            max_name_len = max(len(name) for name in schema.names) if schema.names else 10
            lines.append(f"  {'#':<4} {'Column':<{max_name_len}}  {'Type'}")
            lines.append(f"  {'-' * 4} {'-' * max_name_len}  {'-' * 20}")
            for idx, field in enumerate(schema):
                lines.append(f"  {idx:<4} {field.name:<{max_name_len}}  {field.type}")
        except Exception as exc:
            lines.append(f"Error reading Parquet metadata: {exc}")
    else:
        fmt_name = (
            "CSV"
            if suffix == ".csv"
            else ("JSON Lines" if suffix in (".jsonl", ".ndjson") else suffix.lstrip(".").upper())
        )
        comp_str = f" ({compression})" if compression else ""
        lines.append(f"Format: {fmt_name}{comp_str}")
        try:
            reader = get_reader(path, sep=sep, encoding=encoding)
            cols = reader.columns()
            lines.append(f"Columns: {len(cols)}")
            lines.append(f"Column names: {', '.join(cols[:15])}{'...' if len(cols) > 15 else ''}")
        except UnicodeError as exc:
            lines.append(f"Error reading encoding: {_encoding_error_message(path, encoding, exc)}")
        except Exception as exc:
            lines.append(f"Error reading column info: {exc}")
    return "\n".join(lines)


from pytae.cli_diff import (  # noqa: E402,F401
    _compute_diff,
    _diff_spec_wants_rows,
    _extract_polars_schema_and_nulls,
    _parse_diff_arg,
    _parse_diff_spec,
    _polars_col_diff_exprs,
    _polars_na_expr,
    _to_polars_for_diff,
)


# Ops whose pandas equivalent does not return a DataFrame (shape -> tuple, cols -> Index,
# dtype -> Series, nulls -> Series, info() -> None, meta -> str, diff -> str). Like real method
# chaining, nothing can follow them except -o clip.
NON_DF_TERMINAL_OPS = frozenset({"shape", "cols", "dtype", "nulls", "meta", "diff", "glimpse", "scatter"})


def _list_order_names(names, order):
    if order == "asc":
        return sorted(names)
    if order == "desc":
        return sorted(names, reverse=True)
    return list(names)


def _list_order_index(series: pd.Series, order) -> pd.Series:
    if order == "asc":
        return series.sort_index(ascending=True)
    if order == "desc":
        return series.sort_index(ascending=False)
    return series


def cmd_convert(
    df: Any,
    source: Path,
    output: Path | None,
    *,
    rename: dict[str, str] | None = None,
    sep: str | None = None,
    encoding: str | None = None,
    progress: bool = False,
    announce: bool = True,
    chunk_size: int = 200_000,
    index: bool | None = None,
    output_fn: Callable[[str], None] | None = None,
) -> None:
    if rename:
        if is_pandas_df(df):
            df = df.rename(columns=rename)
        elif hasattr(df, "rename"):
            df = df.rename(rename)
    dest = output if output is not None else source.with_suffix(".csv")
    if dest.resolve() == source.resolve():
        raise SystemExit(
            f"refusing to overwrite the source file '{source}'; "
            f"specify a different format or an explicit path with -o/--output"
        )
    existed_before = dest.exists()
    try:
        write_dataframe(df, dest, sep=sep, encoding=encoding, progress=progress, chunk_size=chunk_size, index=index)
    except Exception as exc:
        if not existed_before and dest.exists():
            dest.unlink(missing_ok=True)
        raise SystemExit(str(exc)) from exc
    if announce:
        import polars as pl

        if isinstance(df, pl.LazyFrame):
            if dest.suffix in (".parquet", ".pq") and dest.exists():
                import pyarrow.parquet as pa_parquet

                num_rows = pa_parquet.ParquetFile(dest).metadata.num_rows
            elif dest.suffix in (".csv", ".tsv", ".txt") and dest.exists():
                scan_sep = sep or ("\t" if dest.suffix in (".tsv", ".txt") else ",")
                num_rows = pl.scan_csv(dest, separator=scan_sep).select(pl.len()).collect().item()
            elif dest.suffix in (".jsonl", ".ndjson") and dest.exists():
                num_rows = pl.scan_ndjson(dest).select(pl.len()).collect().item()
            else:
                num_rows = df.select(pl.len()).collect().item()
        else:
            num_rows = len(df)
        msg = f"Wrote {num_rows} rows to {dest}"
        if output_fn is not None:
            output_fn(msg)
        else:
            print(msg)


def _fail(parser: argparse.ArgumentParser, batch: bool, msg: str) -> bool:
    """Abort immediately outside batch mode; in batch mode, warn on stderr and signal failure instead."""
    if not batch:
        parser.error(msg)
    repl_fn = getattr(parser, "repl_output_fn", None)
    if repl_fn is not None:
        repl_fn(f"pytae: {msg}")
    else:
        print(f"pytae: {msg}", file=sys.stderr)
    return True


_COMMON_ENCODINGS = ("utf-8", "utf-8-sig", "latin-1", "cp1252")


def _encoding_error_message(path: Path | str, encoding: str | None, exc: UnicodeError) -> str:
    used = encoding or "utf-8"
    suggestions = ", ".join(enc for enc in _COMMON_ENCODINGS if enc != used)
    return f"can't decode '{path}' with encoding '{used}'; try -encoding {suggestions}"


def _resolve_alias(
    alias: str, frames: dict[str, Any], pipeline: _Pipeline, flag: str
) -> tuple[Any | None, str | None]:
    """Look up a -join/-concat alias: an input table alias, or 'data' for the pipeline's current
    result so far (lets repeated -join/-concat calls fold in one more file at a time).
    Returns (frame, error_message)."""
    if alias == "data":
        if pipeline._df is None and pipeline._pldf is None:
            return None, f"{flag}: 'data' isn't available yet — nothing has produced a pipeline result yet"
        return pipeline.dataframe(), None
    if alias in frames:
        return frames[alias], None
    if alias == "df":
        return None, f"{flag}: 'df' is not a valid alias; use 'data' for the pipeline's current result"
    return None, f"{flag}: unknown alias '{alias}'"


def _process_path(
    path: Path | str | None,
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    batch: bool,
    *,
    show_all: bool,
    select_specs: list[tuple[list[str], dict]],
    filter_specs: list[Any] | None = None,
    mutate_specs: list[str] | None = None,
    sql_specs: list[str] | None = None,
    rename_specs: list[dict[str, str]] | None = None,
    frames: dict[str, Any] | None = None,
    join_specs: list[dict] | None = None,
    concat_specs: list[dict] | None = None,
    qry_specs: list[list[tuple[str, Any]]] | None = None,
    reader_opts: dict[str, Any] | None = None,
) -> bool:
    """Run every requested display/export/-agg action against one file, or (when frames
    is given, i.e. -file/-join mode) against named in-memory frames instead. Returns True
    if an error occurred."""
    join_specs = join_specs or []
    concat_specs = concat_specs or []
    if frames is None:
        chunk_size = getattr(args, "chunk_size", None) or 200_000
        reader: Any
        if str(path).lower() == "clip":
            try:
                clip_sep = args.dlim if args.dlim else r"\s+"
                clip_df = pd.read_clipboard(sep=clip_sep)
            except Exception as exc:
                return _fail(parser, batch, f"clipboard error: {exc}")
            reader = DataFrameReader(clip_df, path="<clipboard>")
            pipeline = _Pipeline(
                reader,
                nrows=args.nrows,
                progress=args.progress,
                chunk_size=chunk_size,
            )
        elif str(path) == "-":
            data_bytes = sys.stdin.buffer.read()
            try:
                reader = StdinReader(
                    data_bytes,
                    fmt=getattr(args, "fmt", None),
                    sep=args.dlim,
                    encoding=args.encoding,
                    chunk_size=chunk_size,
                )
            except (ValueError, ImportError) as exc:
                return _fail(parser, batch, str(exc))

            pipeline = _Pipeline(
                reader,
                nrows=args.nrows,
                progress=args.progress,
                chunk_size=chunk_size,
            )
        elif str(path) == "<memory>":
            mem_df = getattr(args, "_memory_df", None)
            reader = DataFrameReader(mem_df, path="<memory>")
            pipeline = _Pipeline(
                reader,
                nrows=args.nrows,
                progress=args.progress,
                chunk_size=chunk_size,
            )
        elif str(path).startswith("sample:"):
            from pytae import _DATASET_NAMES, DATA_PATH

            sample_name = str(path)[7:].strip().removesuffix(".parquet")
            sample_file = DATA_PATH / f"{sample_name}.parquet"
            if not sample_file.exists():
                available = ", ".join(_DATASET_NAMES)
                return _fail(parser, batch, f"unknown sample dataset '{sample_name}'. Available: {available}")

            opts = dict(reader_opts or {})
            sep_val = opts.pop("sep", None) or opts.pop("delimiter", None) or args.dlim
            enc_val = opts.pop("encoding", None) or args.encoding
            chunk_val = opts.pop("chunk_size", None) or chunk_size
            sheet_name_val = opts.pop("sheet_name", None)
            try:
                reader = get_reader(
                    sample_file,
                    sep=sep_val,
                    encoding=enc_val,
                    chunk_size=chunk_val,
                    sheet_name=sheet_name_val,
                    **opts,
                )
            except (ValueError, ImportError) as exc:
                return _fail(parser, batch, str(exc))

            pipeline = _Pipeline(
                reader,
                nrows=args.nrows,
                progress=args.progress,
                chunk_size=chunk_size,
            )
        elif path is not None and is_db_or_cloud_uri(str(path)):
            opts = dict(reader_opts or {})
            sep_val = opts.pop("sep", None) or opts.pop("delimiter", None) or args.dlim
            enc_val = opts.pop("encoding", None) or args.encoding
            chunk_val = opts.pop("chunk_size", None) or chunk_size
            try:
                reader = get_reader(
                    path,
                    sep=sep_val,
                    encoding=enc_val,
                    chunk_size=chunk_val,
                    **opts,
                )
            except (ValueError, ImportError, FileNotFoundError) as exc:
                return _fail(parser, batch, str(exc))

            pipeline = _Pipeline(
                reader,
                nrows=args.nrows,
                progress=args.progress,
                chunk_size=chunk_size,
            )
        elif path is None or not Path(path).exists():
            from pytae import DATA_PATH

            p_obj = Path(path) if path is not None else None
            candidate = DATA_PATH / p_obj.name if p_obj is not None else None
            if candidate is None or not candidate.exists():
                candidate = DATA_PATH / f"{p_obj.stem}.parquet" if p_obj is not None else None
            if candidate is not None and candidate.exists():
                opts = dict(reader_opts or {})
                sep_val = opts.pop("sep", None) or opts.pop("delimiter", None) or args.dlim
                enc_val = opts.pop("encoding", None) or args.encoding
                chunk_val = opts.pop("chunk_size", None) or chunk_size
                sheet_name_val = opts.pop("sheet_name", None)
                try:
                    reader = get_reader(
                        candidate,
                        sep=sep_val,
                        encoding=enc_val,
                        chunk_size=chunk_val,
                        sheet_name=sheet_name_val,
                        **opts,
                    )
                except (ValueError, ImportError) as exc:
                    return _fail(parser, batch, str(exc))

                pipeline = _Pipeline(
                    reader,
                    nrows=args.nrows,
                    progress=args.progress,
                    chunk_size=chunk_size,
                )
            else:
                return _fail(parser, batch, f"file not found: {path}")
        else:
            opts = dict(reader_opts or {})
            sep_val = opts.pop("sep", None) or opts.pop("delimiter", None) or args.dlim
            enc_val = opts.pop("encoding", None) or args.encoding
            chunk_val = opts.pop("chunk_size", None) or chunk_size
            sheet_name_val = opts.pop("sheet_name", None)
            try:
                reader = get_reader(
                    path,
                    sep=sep_val,
                    encoding=enc_val,
                    chunk_size=chunk_val,
                    sheet_name=sheet_name_val,
                    **opts,
                )
            except (ValueError, ImportError) as exc:
                return _fail(parser, batch, str(exc))

            pipeline = _Pipeline(
                reader,
                nrows=args.nrows,
                progress=args.progress,
                chunk_size=chunk_size,
            )
    else:
        pipeline = _Pipeline(frames=frames)
        mem_df = getattr(args, "_memory_df", None)
        if mem_df is not None:
            import polars as pl

            pipeline._pldf = mem_df.collect() if isinstance(mem_df, pl.LazyFrame) else mem_df

    out_target = str(args.output).strip() if args.output is not None else None
    image_exts = (".png", ".svg", ".pdf", ".jpg", ".jpeg", ".webp", ".tif", ".tiff")
    is_image_out = out_target is not None and any(out_target.lower().endswith(ext) for ext in image_exts)
    is_clip = out_target is not None and out_target.lower() in ("clip", "clipboard")
    is_file = out_target is not None and not is_clip and not is_image_out
    clip_action = None
    emit_stdout = not is_clip and not is_file and not is_image_out and not getattr(args, "quiet", False)

    if show_all:
        frame = pipeline.current_frame()
        rounded = _apply_round(frame, args.round_ndigits)
        if emit_stdout:
            _output_text(_format_table(rounded, pretty=args.pretty), args)
        if is_clip:
            df = rounded.to_pandas() if hasattr(rounded, "to_pandas") else rounded
            clip_action = lambda d=df: _copy_df_to_clipboard(d, index=False)

    op_order = getattr(args, "op_order", [])
    last_idx = max((i for i, op in enumerate(op_order) if op != "by"), default=-1)
    op_values = getattr(args, "_op_values", {})
    op_iters = {k: iter(v) for k, v in op_values.items()}

    raw_by = getattr(args, "by", None)
    by_list = list(raw_by) if isinstance(raw_by, (list, tuple)) else ([raw_by] if raw_by else [])
    by_iter = iter(by_list)
    current_by: list[str] | None = None

    def _next_op_val(op_name: str, fallback: Any = None) -> Any:
        it = op_iters.get(op_name)
        if it is not None:
            try:
                return next(it)
            except StopIteration:
                pass
        return fallback

    select_iter = iter(select_specs)
    filter_iter = iter(filter_specs if filter_specs is not None else (qry_specs or []))
    mutate_iter = iter(mutate_specs or [])
    sql_iter = iter(sql_specs or [])
    rename_iter = iter(rename_specs or [])
    join_iter = iter(join_specs or [])
    concat_iter = iter(concat_specs or [])

    def should_print(idx: int) -> bool:
        return emit_stdout and idx == last_idx

    def emit_frame(idx: int) -> None:
        nonlocal clip_action
        if not (should_print(idx) or is_clip):
            return
        frame = pipeline.current_frame()
        rounded = _apply_round(frame, args.round_ndigits)
        if should_print(idx):
            _output_text(_format_table(rounded, pretty=args.pretty), args)
        if is_clip:
            df = rounded.to_pandas() if hasattr(rounded, "to_pandas") else rounded
            clip_action = lambda d=df: _copy_df_to_clipboard(d, index=False)

    _BY_CONSUMING_OR_PASSTHROUGH_OPS = frozenset({"mutate", "agg", "count", "head", "tail", "sample", "arrange", "by", "outliers", "complete"})
    current_plotter: Any = None
    current_plotter_save_path: str | None = None

    def _flush_plotter(idx: int) -> None:
        nonlocal current_plotter, current_plotter_save_path
        if current_plotter is None:
            return
        import matplotlib

        p = current_plotter
        save_kw = current_plotter_save_path
        current_plotter = None
        current_plotter_save_path = None

        if save_kw:
            p.save(save_kw)
            print(f"Saved plot to {save_kw}")
        elif is_image_out:
            assert out_target is not None
            dest_path = Path(out_target)
            if args.out_dir is not None:
                args.out_dir.mkdir(parents=True, exist_ok=True)
                dest_path = args.out_dir / dest_path.name
            p.save(dest_path)
            print(f"Saved plot to {dest_path}")
        elif should_print(idx):
            in_repl = bool(getattr(args, "in_repl", False))
            if in_repl:
                args._result_fig = p.fig
            bk = matplotlib.get_backend().lower()
            if bk in ("agg", "template"):
                if not in_repl:
                    print(
                        "Note: Matplotlib is using the headless 'Agg' backend, so no interactive GUI window can be shown.\n"
                        "To display interactive plot windows on Linux:\n"
                        "  - Install Tkinter: sudo apt install python3-tk (or sudo dnf install python3-tkinter)\n"
                        "  - Or install PyQt: pip install PyQt6\n"
                        "  - Or save the plot directly to an image: -o plot.png",
                        file=sys.stderr,
                    )
            else:
                p.show()

    for idx, op in enumerate(op_order):
        if current_by is not None and op not in _BY_CONSUMING_OR_PASSTHROUGH_OPS:
            return _fail(parser, batch, "-by requires -agg, -mutate, -head, -tail, -count, or -sample to follow it")

        if op == "by":
            by_val = next(by_iter, None)
            if by_val:
                current_by = parse_columns(by_val) if isinstance(by_val, str) else list(by_val)
            else:
                current_by = None
        elif op == "select":
            names, kwargs = next(select_iter)
            err = pipeline.apply_select(names, kwargs)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "rename":
            err = pipeline.apply_rename(next(rename_iter))
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "filter":
            err = pipeline.apply_filter(next(filter_iter), flag_name="-filter")
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "assert":
            assert_val = _next_op_val("assert", getattr(args, "assert_specs", None))
            if isinstance(assert_val, list):
                assert_val = assert_val[0] if assert_val else ""
            err = pipeline.apply_assert(str(assert_val or ""))
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "explode":
            explode_val = _next_op_val("explode", getattr(args, "explode", None))
            if isinstance(explode_val, list):
                explode_val = explode_val[0] if explode_val else ""
            err = pipeline.apply_explode(str(explode_val or ""))
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "mutate":
            by_cols = current_by
            if by_cols:
                avail_cols = pipeline.columns()
                if any(c not in avail_cols for c in by_cols):
                    return _fail(parser, batch, unknown_columns_message("-by", by_cols, avail_cols))
            err = pipeline.apply_mutate(next(mutate_iter), by=by_cols, dropna=False)
            current_by = None
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "sql":
            err = pipeline.apply_sql(next(sql_iter))
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "join":
            spec = next(join_iter)
            if frames is None:
                return _fail(parser, batch, "-join requires multiple input tables (e.g. pytae t1 t2 -join ...)")
            left_name = spec.get("left")
            right_name = spec.get("right")
            if not left_name and (pipeline._pldf is not None or pipeline._df is not None):
                left_name = "data"
            if not left_name or not right_name:
                frame_keys = list(frames.keys())
                if len(frame_keys) >= 2:
                    left_name = left_name or frame_keys[0]
                    right_name = right_name or frame_keys[1]
                else:
                    return _fail(parser, batch, "-join: expected at least two input tables")
            left_df, err = _resolve_alias(left_name, frames, pipeline, "-join")
            if err or left_df is None:
                return _fail(parser, batch, err or "-join: missing left frame")
            right_df, err = _resolve_alias(right_name, frames, pipeline, "-join")
            if err or right_df is None:
                return _fail(parser, batch, err or "-join: missing right frame")
            if spec["how"] == "cross":
                pass  # cross joins don't take on=/left_on=/right_on=
            elif spec["on"] is not None:
                missing = [c for c in spec["on"] if c not in left_df.columns or c not in right_df.columns]
                if missing:
                    return _fail(parser, batch, f"-join: on= column(s) not in both frames: {', '.join(missing)}")
            else:
                missing_left = [c for c in spec["left_on"] if c not in left_df.columns]
                missing_right = [c for c in spec["right_on"] if c not in right_df.columns]
                if missing_left:
                    return _fail(
                        parser, batch, unknown_columns_message("-join (left)", missing_left, list(left_df.columns))
                    )
                if missing_right:
                    return _fail(
                        parser, batch, unknown_columns_message("-join (right)", missing_right, list(right_df.columns))
                    )
            import polars as pl

            left_pl = left_df if isinstance(left_df, pl.DataFrame) else pl.from_pandas(left_df)
            right_pl = right_df if isinstance(right_df, pl.DataFrame) else pl.from_pandas(right_df)
            how: Any = "full" if spec["how"] == "outer" else spec["how"]
            val_map = {
                "1:1": "1:1",
                "one_to_one": "1:1",
                "1:m": "1:m",
                "one_to_many": "1:m",
                "m:1": "m:1",
                "many_to_one": "m:1",
                "m:m": "m:m",
                "many_to_many": "m:m",
            }
            validate_arg: Any = val_map.get(spec["validate"], "m:m") if spec["validate"] else "m:m"
            from pytae.polars_engine import join_polars

            try:
                res_pl = join_polars(
                    left_pl,
                    right_pl,
                    on=spec["on"],
                    left_on=spec["left_on"],
                    right_on=spec["right_on"],
                    how=how,
                    validate=validate_arg,
                    fuzzy=spec.get("fuzzy"),
                    score=spec.get("score"),
                )
            except Exception as exc:
                return _fail(parser, batch, f"-join: {exc}")
            pipeline._pldf = res_pl
            pipeline._df = None
            if should_print(idx):
                print(_format_table(_apply_round(res_pl, args.round_ndigits), pretty=args.pretty))
            if is_clip:
                df = res_pl.to_pandas()
                clip_action = lambda d=df: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=False)
        elif op == "concat":
            spec = next(concat_iter)
            if frames is None:
                return _fail(parser, batch, "-concat requires multiple input tables (e.g. pytae t1 t2 -concat ...)")
            concat_frames = spec.get("frames") or list(frames.keys())
            dfs = []
            for alias in concat_frames:
                df, err = _resolve_alias(alias, frames, pipeline, "-concat")
                if err or df is None:
                    return _fail(parser, batch, err or f"-concat: missing frame '{alias}'")
                dfs.append(df)
            import polars as pl

            pl_dfs = [df if isinstance(df, pl.DataFrame) else pl.from_pandas(df) for df in dfs]
            try:
                res_pl = pl.concat(pl_dfs, how="diagonal_relaxed")
            except Exception as exc:
                return _fail(parser, batch, f"-concat: {exc}")
            pipeline._pldf = res_pl
            pipeline._df = None
            if should_print(idx):
                _output_text(_format_table(_apply_round(res_pl, args.round_ndigits), pretty=args.pretty), args)
            if is_clip:
                df = res_pl.to_pandas()
                clip_action = lambda d=df: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=False)
        elif op == "shape":
            shape_str = str(pipeline.shape())
            if should_print(idx):
                _output_text(shape_str, args)
            if is_clip:
                clip_action = lambda s=shape_str: _copy_to_clipboard(s)
        elif op == "cols":
            names = _list_order_names(pipeline.columns(), args.cols)
            if should_print(idx):
                _output_text("\n".join(names), args)
            if is_clip:
                clip_action = lambda n=names: _copy_df_to_clipboard(pd.Series(n), index=False, header=False)
        elif op == "dtype":
            dtypes = _list_order_index(pipeline.dtypes(), args.dtype)
            if should_print(idx):
                _output_text(dtypes.to_string(), args)
            if is_clip:
                dtype_df = pd.DataFrame({"Column": dtypes.index, "Type": dtypes.values})
                clip_action = lambda d=dtype_df: _copy_df_to_clipboard(d, index=False)
        elif op == "nulls":
            nulls_s = pipeline.polars_frame().null_count().to_pandas().iloc[0]
            nulls = _list_order_index(nulls_s, args.nulls)
            if should_print(idx):
                _output_text(nulls.to_string(), args)
            if is_clip:
                nulls_df = pd.DataFrame({"Column": nulls.index, "Nulls": nulls.values})
                clip_action = lambda d=nulls_df: _copy_df_to_clipboard(d, index=False)
        elif op == "schema":
            from pytae.other_utilities import format_schema, schema_dataframe

            raw_schema_fmt = _next_op_val("schema", getattr(args, "schema", None))
            schema_fmt = (
                "table"
                if (raw_schema_fmt is None or isinstance(raw_schema_fmt, bool) or not str(raw_schema_fmt).strip())
                else str(raw_schema_fmt).strip().lower()
            )
            tbl_name = (
                getattr(args, "_table_name", None)
                or (Path(path).stem if path is not None and str(path) not in ("<memory>", "<joined>", "-") else "data")
            )
            schema_str = format_schema(
                pipeline.polars_frame(),
                is_tty=getattr(args, "pretty", False) or None,
                fmt=schema_fmt,
                table_name=str(tbl_name),
            )
            if should_print(idx):
                _output_text(schema_str, args)
            if schema_fmt == "table":
                schema_df = schema_dataframe(pipeline.polars_frame())
                if is_clip:
                    clip_action = lambda d=schema_df: _copy_df_to_clipboard(d, index=False)
                elif is_file and out_target is not None and Path(out_target).suffix.lower() in (".txt", ".md", ".log"):
                    dest = Path(out_target)
                    out_dir = getattr(args, "out_dir", None)
                    if out_dir is not None and not dest.is_absolute():
                        dest = out_dir / dest
                    dest.write_text(schema_str + "\n", encoding="utf-8")
                    output_fn = getattr(args, "output_fn", None)
                    if output_fn is not None:
                        output_fn(f"Wrote schema to {dest}")
                    else:
                        print(f"Wrote schema to {dest}")
                    return False
                pipeline._pldf = schema_df
                pipeline._df = None
            else:
                if is_clip:
                    clip_action = lambda s=schema_str: _copy_to_clipboard(s)
                elif is_file and out_target is not None:
                    dest = Path(out_target)
                    out_dir = getattr(args, "out_dir", None)
                    if out_dir is not None and not dest.is_absolute():
                        dest = out_dir / dest
                    dest.write_text(schema_str + "\n", encoding="utf-8")
                    output_fn = getattr(args, "output_fn", None)
                    if output_fn is not None:
                        output_fn(f"Wrote schema ({schema_fmt}) to {dest}")
                    else:
                        print(f"Wrote schema ({schema_fmt}) to {dest}")
                    return False
        elif op == "describe":
            described = pipeline.dataframe().describe()
            pipeline._df = described
            if should_print(idx):
                _output_text(
                    _format_table(_apply_round(described, args.round_ndigits), index=True, pretty=args.pretty), args
                )
            if is_clip:
                clip_action = lambda d=described: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=True)
        elif op == "interactive":
            from pytae.explore import explore_dataframe

            is_last_op = idx == len(op_order) - 1
            raw_sources = getattr(args, "_table_sources", None)
            raw_source_opts = getattr(args, "_table_source_opts", None)
            if frames and len(frames) > 1 and pipeline._pldf is None and pipeline._df is None:
                owned_frames = dict(frames)
                if is_last_op:
                    frames.clear()
                explore_dataframe(
                    owned_frames,
                    title="multi-table",
                    output_fn=lambda msg: _output_text(msg, args),
                    table_sources=dict(raw_sources) if isinstance(raw_sources, dict) else None,
                    table_source_opts=dict(raw_source_opts) if isinstance(raw_source_opts, dict) else None,
                    consume_input=is_last_op,
                )
            else:
                if getattr(args, "_table_name", None):
                    explore_title = str(args._table_name)
                elif path is not None and str(path) not in ("-", "<memory>", "clip"):
                    explore_title = Path(path).stem or Path(path).name
                else:
                    explore_title = str(path) if path is not None else "pipeline"
                cur_frame = pipeline.current_frame()
                owned_tables = dict(frames) if (frames and len(frames) > 1) else None
                single_sources: dict[str, str] = dict(raw_sources) if isinstance(raw_sources, dict) else {}
                single_source_opts: dict[str, dict[str, Any]] = (
                    dict(raw_source_opts) if isinstance(raw_source_opts, dict) else {}
                )
                if path is not None and str(path) not in ("-", "<memory>", "clip"):
                    p_str = str(path)
                    if not p_str.startswith("sample:") and "://" not in p_str and not any(ch in p_str for ch in "*?["):
                        try:
                            p_str = str(Path(p_str).resolve())
                        except OSError:
                            pass
                    single_sources.setdefault(explore_title, p_str)
                    if explore_title not in single_source_opts:
                        s_opts: dict[str, Any] = {}
                        if getattr(args, "opts", None):
                            from pytae.cli_parsing import parse_reader_opts

                            g_opts, t_opts = parse_reader_opts(args.opts)
                            s_opts.update(g_opts)
                            s_opts.update(t_opts.get(explore_title, {}))
                        if getattr(args, "dlim", None) is not None:
                            s_opts.setdefault("sep", args.dlim)
                        if getattr(args, "encoding", None) is not None:
                            s_opts.setdefault("encoding", args.encoding)
                        if getattr(args, "nrows", None) is not None:
                            s_opts.setdefault("nrows", args.nrows)
                        single_source_opts[explore_title] = s_opts
                if is_last_op:
                    pipeline._pldf = None
                    pipeline._df = None
                    if frames:
                        frames.clear()
                    # Hand off via a consumable dict so _process_path retains zero references
                    # to cur_frame while explore_dataframe() is running (allowing X to free RAM).
                    owned_all: dict[str, Any] = {explore_title: cur_frame}
                    if owned_tables:
                        for t_k, t_v in owned_tables.items():
                            owned_all.setdefault(str(t_k), t_v)
                    del cur_frame, owned_tables
                    explore_dataframe(
                        owned_all,
                        title=explore_title,
                        output_fn=lambda msg: _output_text(msg, args),
                        table_sources=single_sources or None,
                        table_source_opts=single_source_opts or None,
                        consume_input=True,
                    )
                else:
                    explore_dataframe(
                        cur_frame,
                        title=explore_title,
                        output_fn=lambda msg: _output_text(msg, args),
                        tables=owned_tables,
                        table_sources=single_sources or None,
                        table_source_opts=single_source_opts or None,
                    )
        elif op == "glimpse":
            from pytae.other_utilities import format_glimpse

            glimpse_str = format_glimpse(pipeline.current_frame())
            if should_print(idx):
                _output_text(glimpse_str, args)
            if is_clip:
                clip_action = lambda s=glimpse_str: _copy_to_clipboard(s)
        elif op == "meta":
            from pytae.cli_parsing import resolve_input_path

            if path is not None and str(path).startswith("sample:"):
                sample_name = str(path)[7:].strip().removesuffix(".parquet")
                path_for_meta = DATA_PATH / f"{sample_name}.parquet"
            elif path is not None:
                path_for_meta = Path(resolve_input_path(str(path)))
            else:
                path_for_meta = Path("<joined>")
            meta_str = _extract_metadata(
                path_for_meta, sep=args.dlim, encoding=args.encoding
            )
            if should_print(idx):
                _output_text(meta_str, args)
            if is_clip:
                clip_action = lambda s=meta_str: _copy_to_clipboard(s)
        elif op == "diff":
            diff_tol = getattr(args, "tol", None) or 0.0
            raw_diff_str = str(args.diff)
            target_str, on_cols, eff_tol, eff_rtol, is_schema_diff = _parse_diff_spec(
                raw_diff_str, default_tol=diff_tol
            )
            is_rows_diff = _diff_spec_wants_rows(raw_diff_str)
            left_source: Any
            if is_schema_diff:
                if (
                    pipeline._df is None
                    and pipeline._pldf is None
                    and pipeline._reader is not None
                    and hasattr(pipeline._reader, "to_polars_lazy")
                ):
                    try:
                        left_source = pipeline.polars_lazy_frame()
                    except Exception:
                        left_source = pipeline.current_frame()
                else:
                    left_source = pipeline.current_frame()
            else:
                left_source = pipeline.current_frame()
            right_target: Any = raw_diff_str
            diff_on: Any = None
            diff_rtol: float = 0.0
            if frames and target_str in frames:
                from pytae.dataframe import DataFrame as _PytaeDF

                r_obj = frames[target_str]
                if isinstance(r_obj, _PytaeDF):
                    right_target = r_obj
                else:
                    right_target = _PytaeDF(r_obj)
                    right_target._name = target_str
                diff_on = on_cols
                diff_tol = eff_tol
                diff_rtol = eff_rtol
            diff_res = _compute_diff(
                left_source,
                right_target,
                Path(path).name if path is not None else "<pipeline>",
                on=diff_on,
                tol=diff_tol,
                rtol=diff_rtol,
                sep=args.dlim,
                encoding=args.encoding,
                schema=is_schema_diff,
                as_df=is_rows_diff,
            )
            if is_rows_diff:
                pipeline._pldf = diff_res._df if hasattr(diff_res, "_df") else diff_res
                pipeline._df = None
                if should_print(idx):
                    _output_text(
                        _format_table(_apply_round(diff_res, args.round_ndigits), pretty=args.pretty), args
                    )
                if is_clip:
                    clip_action = lambda d=diff_res: _copy_df_to_clipboard(
                        _apply_round(d, args.round_ndigits), index=False
                    )
            else:
                if should_print(idx):
                    _output_text(diff_res, args)
                if is_clip:
                    clip_action = lambda s=diff_res: _copy_to_clipboard(s)
        elif op == "freq":
            freq_col = _next_op_val("freq", getattr(args, "freq", None))
            source_df = pipeline.current_frame()
            result = _compute_freq(source_df, freq_col, args.dropna is True)
            pipeline._pldf = result._df if hasattr(result, "_df") else result
            pipeline._df = None
            if should_print(idx):
                _output_text(_format_table(_apply_round(result, args.round_ndigits), pretty=args.pretty), args)
            if is_clip:
                clip_action = lambda d=result: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=False)
        elif op == "hist":
            hist_arg = _next_op_val("hist", getattr(args, "hist", None))
            source_df = pipeline.current_frame()
            result = _compute_hist(source_df, hist_arg)
            pipeline._pldf = result._df if hasattr(result, "_df") else result
            pipeline._df = None
            if should_print(idx):
                _output_text(
                    _format_table(_apply_round(result, args.round_ndigits), pretty=args.pretty, tbl_rows=250), args
                )
            if is_clip:
                clip_action = lambda d=result: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=False)
        elif op == "bar":
            bar_arg = _next_op_val("bar", getattr(args, "bar", None))
            source_df = pipeline.current_frame()
            result = _compute_bar(source_df, bar_arg)
            pipeline._pldf = result._df if hasattr(result, "_df") else result
            pipeline._df = None
            if should_print(idx):
                _output_text(
                    _format_table(_apply_round(result, args.round_ndigits), pretty=args.pretty, tbl_rows=250), args
                )
            if is_clip:
                clip_action = lambda d=result: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=False)
        elif op == "scatter":
            scatter_arg = _next_op_val("scatter", getattr(args, "scatter", None))
            source_df = pipeline.current_frame()
            scatter_str = _compute_scatter(source_df, scatter_arg)
            if should_print(idx):
                _output_text(scatter_str, args)
            if is_clip:
                clip_action = lambda s=scatter_str: _copy_to_clipboard(s)
        elif op == "corr":
            corr_arg = _next_op_val("corr", getattr(args, "corr", None))
            source_df = pipeline.current_frame()
            result = _compute_corr(source_df, corr_arg)
            pipeline._pldf = result._df if hasattr(result, "_df") else result
            pipeline._df = None
            if should_print(idx):
                _output_text(_format_table(_apply_round(result, args.round_ndigits), pretty=args.pretty), args)
            if is_clip:
                clip_action = lambda d=result: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=False)
        elif op == "distinct":
            distinct_val = _next_op_val("distinct", getattr(args, "distinct", None))
            err = pipeline.apply_distinct(distinct_val)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "dups":
            dups_val = _next_op_val("dups", getattr(args, "dups", None))
            err = pipeline.apply_dups(dups_val)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "outliers":
            by_cols = current_by
            outliers_val = _next_op_val("outliers", getattr(args, "outliers", None))
            err = pipeline.apply_outliers(outliers_val, by_cols=by_cols)
            current_by = None
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "count":
            by_cols = current_by
            count_val = _next_op_val("count", getattr(args, "count", None))
            err = pipeline.apply_count(count_val, by_cols=by_cols)
            current_by = None
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "head":
            by_cols = current_by
            if by_cols:
                avail_cols = pipeline.columns()
                if any(c not in avail_cols for c in by_cols):
                    return _fail(parser, batch, unknown_columns_message("-by", by_cols, avail_cols))
            head_val = _next_op_val("head", args.head)
            try:
                frame = pipeline.head(head_val, by=by_cols)
            except Exception as exc:
                return _fail(parser, batch, f"-head: {exc}")
            current_by = None
            if hasattr(frame, "collect"):
                frame = frame.collect()
            if should_print(idx):
                _output_text(
                    _format_table(
                        _apply_round(frame, args.round_ndigits), pretty=args.pretty, tbl_rows=max(len(frame), 10)
                    ),
                    args,
                )
            if is_clip:
                df = frame.to_pandas() if hasattr(frame, "to_pandas") else frame
                clip_idx = not (isinstance(df.index, pd.RangeIndex) and df.index.name is None)
                clip_action = lambda d=df, ci=clip_idx: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=ci)
        elif op == "tail":
            by_cols = current_by
            if by_cols:
                avail_cols = pipeline.columns()
                if any(c not in avail_cols for c in by_cols):
                    return _fail(parser, batch, unknown_columns_message("-by", by_cols, avail_cols))
            tail_val = _next_op_val("tail", args.tail)
            try:
                frame = pipeline.tail(tail_val, by=by_cols)
            except Exception as exc:
                return _fail(parser, batch, f"-tail: {exc}")
            current_by = None
            if hasattr(frame, "collect"):
                frame = frame.collect()
            if should_print(idx):
                _output_text(
                    _format_table(
                        _apply_round(frame, args.round_ndigits), pretty=args.pretty, tbl_rows=max(len(frame), 10)
                    ),
                    args,
                )
            if is_clip:
                df = frame.to_pandas() if hasattr(frame, "to_pandas") else frame
                clip_idx = not (isinstance(df.index, pd.RangeIndex) and df.index.name is None)
                clip_action = lambda d=df, ci=clip_idx: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=ci)
        elif op == "sample":
            by_cols = current_by
            if by_cols:
                avail_cols = pipeline.columns()
                if any(c not in avail_cols for c in by_cols):
                    return _fail(parser, batch, unknown_columns_message("-by", by_cols, avail_cols))
            sample_val = _next_op_val("sample", args.sample)
            if isinstance(sample_val, tuple) and len(sample_val) == 2:
                sample_n, sample_frac = sample_val
            elif isinstance(sample_val, float):
                sample_n, sample_frac = None, sample_val
            else:
                sample_n, sample_frac = (int(sample_val) if sample_val is not None else 5), None
            sampled = pipeline.sample(sample_n or 5, seed=args.seed, frac=sample_frac, by_cols=by_cols)
            current_by = None
            n = len(sampled)
            if should_print(idx):
                _output_text(
                    _format_table(_apply_round(sampled, args.round_ndigits), pretty=args.pretty, tbl_rows=max(n, 10))
                    if n
                    else "(no rows)",
                    args,
                )
            if is_clip and n:
                df = sampled.to_pandas() if hasattr(sampled, "to_pandas") else sampled
                clip_action = lambda d=df: _copy_df_to_clipboard(_apply_round(d, args.round_ndigits), index=False)
        elif op == "arrange":
            arrange_val = _next_op_val("arrange", getattr(args, "arrange", None))
            err = pipeline.apply_arrange(arrange_val)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "agg":
            agg_val = _next_op_val("agg", args.agg)
            if isinstance(agg_val, str):
                parse_agg(agg_val)
            by_cols = current_by
            avail_cols = pipeline.columns()
            if by_cols and any(c not in avail_cols for c in by_cols):
                return _fail(parser, batch, unknown_columns_message("-by", by_cols, avail_cols))
            try:
                from pytae.polars_engine import agg_polars

                pl_res = agg_polars(pipeline.polars_frame(), agg_val, by=by_cols, dropna=False)
                pipeline._pldf = pl_res
                pipeline._df = None
            except Exception as e:
                return _fail(parser, batch, str(e))
            current_by = None
            emit_frame(idx)
        elif op == "fillna":
            val_str = _next_op_val("fillna", args.fillna)
            try:
                fill_val, fill_cols, fill_nans = parse_fillna_spec(
                    val_str, flag_name="-fillna", available_cols=pipeline.columns()
                )
            except SystemExit as exc:
                return _fail(parser, batch, str(exc))
            err = pipeline.apply_fillna(fill_val, cols=fill_cols)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "dropna":
            dropna_val = _next_op_val("dropna", getattr(args, "dropna", None))
            err = pipeline.apply_dropna(dropna_val)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "clean_columns":
            cc_val = _next_op_val("clean_columns", args.clean_columns)
            opts = parse_clean_columns_arg(cc_val)
            try:
                from pytae.polars_engine import clean_columns_polars

                pl_res = clean_columns_polars(pipeline.polars_frame(), **opts)
                pipeline._pldf = pl_res
                pipeline._df = None
            except Exception:
                from pytae.other_utilities import clean_columns

                result = clean_columns(pipeline.dataframe(), **opts)
                pipeline._df = result
                pipeline._pldf = None
            emit_frame(idx)
        elif op == "mask":
            mask_val = _next_op_val("mask", getattr(args, "mask", None))
            err = pipeline.apply_mask(mask_val, key=args.key, salt=args.salt, vault=args.vault)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "unmask":
            unmask_val = _next_op_val("unmask", getattr(args, "unmask", None))
            err = pipeline.apply_unmask(unmask_val, key=args.key, vault=args.vault)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "alias":
            alias_val = _next_op_val("alias", getattr(args, "alias", None))
            err = pipeline.apply_alias(alias_val, seed=args.seed)
            if err:
                return _fail(parser, batch, err)
            emit_frame(idx)
        elif op == "long":
            long_val = _next_op_val("long", args.long)
            long_kwargs = parse_long_arg(long_val)
            cols_arg = long_kwargs.get("cols")
            avail_cols = pipeline.columns()
            if cols_arg:
                cols_list = parse_columns(cols_arg) if isinstance(cols_arg, str) else list(cols_arg)
                missing = [c for c in cols_list if c not in avail_cols]
                if missing:
                    return _fail(parser, batch, unknown_columns_message("-long", missing, avail_cols))
            try:
                from pytae.polars_engine import long_polars

                pl_res = long_polars(pipeline.polars_frame(), **long_kwargs)
                pipeline._pldf = pl_res
                pipeline._df = None
            except Exception as exc:
                return _fail(parser, batch, str(exc))
            emit_frame(idx)
        elif op == "wide":
            wide_val = _next_op_val("wide", args.wide)
            wide_kwargs = parse_wide_arg(wide_val)
            to_check = [wide_kwargs.get("c", "variable"), wide_kwargs.get("v", "value")]
            r_cols = wide_kwargs.get("r")
            if r_cols:
                to_check.extend(parse_columns(r_cols) if isinstance(r_cols, str) else list(r_cols))
            avail_cols = pipeline.columns()
            missing = [c for c in to_check if c not in avail_cols]
            if missing:
                return _fail(parser, batch, unknown_columns_message("-wide", missing, avail_cols))
            try:
                from pytae.polars_engine import wide_polars

                pl_res = wide_polars(pipeline.polars_frame(), **wide_kwargs)
                pipeline._pldf = pl_res
                pipeline._df = None
            except Exception as exc:
                return _fail(parser, batch, str(exc))
            emit_frame(idx)
        elif op == "pivot":
            pivot_val = _next_op_val("pivot", getattr(args, "pivot", None))
            pivot_kwargs = parse_pivot_arg(pivot_val)
            to_check = []
            for k in ("r", "c"):
                val = pivot_kwargs.get(k)
                if val:
                    to_check.extend(parse_columns(val) if isinstance(val, str) else list(val))
            if pivot_kwargs.get("v"):
                from pytae._parsing import parse_pivot_metrics

                parsed_metrics = parse_pivot_metrics(pivot_kwargs["v"], a=pivot_kwargs.get("a"))
                for m in parsed_metrics:
                    if m.src_col is not None:
                        to_check.append(m.src_col)
            available_cols = pipeline.columns()
            missing = [col for col in to_check if col not in available_cols]
            if missing:
                return _fail(parser, batch, unknown_columns_message("-pivot", missing, available_cols))
            try:
                from pytae.polars_engine import pivot_polars

                pl_res = pivot_polars(pipeline.polars_frame(), **pivot_kwargs)
                pipeline._pldf = pl_res
                pipeline._df = None
            except Exception as exc:
                return _fail(parser, batch, str(exc))
            emit_frame(idx)
        elif op == "complete":
            complete_spec = _next_op_val("complete", None)
            parsed_complete = parse_kv_spec(complete_spec, flag="-complete")
            fill_val = parsed_complete.pop("fill", None)
            pos_cols = [k for k, v in parsed_complete.items() if v is True]
            domain_kwargs = {k: v for k, v in parsed_complete.items() if v is not True}
            by_for_complete = current_by
            current_by = None
            from pytae.polars_engine import complete_polars

            try:
                res_pl = complete_polars(
                    pipeline.current_frame(),
                    *pos_cols,
                    fill=fill_val,
                    by=by_for_complete,
                    **domain_kwargs,
                )
                pipeline._pldf = res_pl
                pipeline._df = None
            except Exception as exc:
                return _fail(parser, batch, str(exc))
            emit_frame(idx)
        elif op == "facet":
            facet_spec = _next_op_val("facet", None)
            if current_plotter is not None:
                return _fail(parser, batch, "-facet must be called before -plot")
            next_op = op_order[idx + 1] if idx + 1 < len(op_order) else None
            if next_op != "plot":
                return _fail(parser, batch, "-facet requires a following -plot")

            facet_kwargs = parse_kv_spec(facet_spec, flag="-facet")
            source_df = pipeline.dataframe()
            import matplotlib

            if is_image_out:
                matplotlib.use("Agg")

            from pytae.plotting import _FLAT_STYLE_KEYS, Plotter

            flat_style = {k: facet_kwargs.pop(k) for k in list(facet_kwargs) if k in _FLAT_STYLE_KEYS}
            style_arg = facet_kwargs.pop("style", True)
            if flat_style:
                if isinstance(style_arg, dict):
                    style_arg = {**style_arg, **flat_style}
                elif isinstance(style_arg, str):
                    style_arg = {"theme": style_arg, **flat_style}
                elif style_arg is False:
                    style_arg = {"clean_spines": False, **flat_style}
                else:
                    style_arg = flat_style

            figsize_arg = facet_kwargs.pop("figsize", None)
            sharex_arg = facet_kwargs.pop("sharex", False)
            sharey_arg = facet_kwargs.pop("sharey", False)
            try:
                current_plotter = Plotter(
                    source_df,
                    figsize=figsize_arg,
                    sharex=sharex_arg,
                    sharey=sharey_arg,
                    style=style_arg,
                ).facet(**facet_kwargs)
            except Exception as exc:
                return _fail(parser, batch, str(exc))
        elif op == "plot":
            plot_spec = _next_op_val("plot", None)
            plot_kwargs = parse_kv_spec(plot_spec, flag="-plot")
            save_kw = plot_kwargs.pop("save", None)
            if save_kw is not None:
                current_plotter_save_path = str(save_kw)

            source_df = pipeline.dataframe()
            import matplotlib

            next_op = op_order[idx + 1] if idx + 1 < len(op_order) else None
            will_continue_plot = next_op in ("plot", "set")
            if is_image_out or current_plotter_save_path or (not will_continue_plot and not should_print(idx)):
                matplotlib.use("Agg")

            from pytae.plotting import create_plot

            try:
                if current_plotter is None:
                    current_plotter = create_plot(source_df, **plot_kwargs)
                else:
                    kind = plot_kwargs.pop("kind", "line")
                    if kind in ("hline", "vline", "hspan", "vspan"):
                        current_plotter.plot(kind=kind, **plot_kwargs)
                    else:
                        current_plotter.plot(source_df, kind=kind, **plot_kwargs)
            except Exception as exc:
                return _fail(parser, batch, str(exc))

            if not will_continue_plot:
                _flush_plotter(idx)
        elif op == "set":
            set_spec = _next_op_val("set", None)
            if current_plotter is None:
                return _fail(parser, batch, "-set requires a preceding -plot")
            set_kwargs = parse_kv_spec(set_spec, flag="-set")
            try:
                current_plotter.set(**set_kwargs)
            except Exception as exc:
                return _fail(parser, batch, str(exc))

            next_op = op_order[idx + 1] if idx + 1 < len(op_order) else None
            if next_op not in ("plot", "set"):
                _flush_plotter(idx)

    if current_by is not None:
        return _fail(parser, batch, "-by requires -agg, -mutate, -head, -tail, -count, or -sample to follow it")

    if is_clip and clip_action is not None:
        clip_action()
        if getattr(args, "in_repl", False):
            output_fn = getattr(args, "output_fn", None)
            if output_fn is not None:
                if getattr(args, "schema", False):
                    output_fn("Copied schema to system clipboard.")
                elif getattr(args, "shape", False):
                    output_fn("Copied shape to system clipboard.")
                elif getattr(args, "cols", False):
                    output_fn("Copied column names to system clipboard.")
                elif getattr(args, "dtype", False):
                    output_fn("Copied dtypes to system clipboard.")
                elif getattr(args, "nulls", False):
                    output_fn("Copied null counts to system clipboard.")
                elif getattr(args, "describe", False):
                    output_fn("Copied summary statistics to system clipboard.")
                elif getattr(args, "glimpse", False):
                    output_fn("Copied glimpse to system clipboard.")
                else:
                    curr_f = pipeline.current_frame()
                    n = curr_f.shape[0] if hasattr(curr_f, "shape") else len(curr_f)
                    output_fn(f"Copied {n:,} rows to system clipboard.")
    elif is_file:
        assert out_target is not None
        fmt = out_target.lower()
        out_dir = getattr(args, "out_dir", None)
        valid_formats = (
            "csv",
            "parquet",
            "pq",
            "ipc",
            "arrow",
            "feather",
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
        if fmt in valid_formats:
            if path is None or str(path) == "-":
                return _fail(
                    parser,
                    batch,
                    f"-o {out_target}: when reading from STDIN or -file mode, an explicit output file path is required",
                )
            ext = ".parquet" if fmt == "pq" else f".{fmt}"
            path_obj = Path(path) if path is not None else Path("<joined>")
            clean_name = path_obj.name[:-3] if path_obj.name.lower().endswith(".gz") else path_obj.name
            dest_name = f"{Path(clean_name).stem}{ext}"
            dest = (out_dir / dest_name) if out_dir is not None else path_obj.with_name(dest_name)
        else:
            dest = Path(out_target)
            if out_dir is not None and not dest.is_absolute():
                dest = out_dir / dest

        import polars as pl

        if (
            args.round_ndigits is None
            and pipeline._df is None
            and not pipeline._progress
            and pipeline._reader is not None
            and hasattr(pipeline._reader, "to_polars_lazy")
        ) or (args.round_ndigits is None and isinstance(pipeline._pldf, pl.LazyFrame)):
            df_to_write = pipeline.polars_lazy_frame()
        else:
            df_to_write = _apply_round(pipeline.current_frame(), args.round_ndigits)
        try:
            cmd_convert(
                df_to_write,
                Path(path) if path is not None else Path("<joined>"),
                dest,
                sep=args.dlim,
                encoding=args.encoding,
                progress=args.progress,
                announce=True,
                chunk_size=getattr(args, "chunk_size", None) or 200_000,
                output_fn=getattr(args, "output_fn", None),
            )
        except SystemExit as exc:
            return _fail(parser, batch, str(exc))

    if getattr(args, "repl", False) or str(path) == "<memory>":
        import polars as pl

        is_lazy_source = (
            hasattr(pipeline, "_reader")
            and hasattr(pipeline._reader, "_df")
            and isinstance(pipeline._reader._df, pl.LazyFrame)
        )
        if is_lazy_source and not getattr(args, "collect", False):
            args._result_frame = pipeline.polars_lazy_frame()
        else:
            args._result_frame = pipeline.current_frame()
    args._result_pipeline = pipeline
    return False
