"""pytae: Supercharged CLI and library tabular data manipulation tool.

A modern, fluent, Polars-backed tabular data wrangling grammar for Python.
"""

from __future__ import annotations

import os
import sys

# Configure mimalloc / jemalloc to return freed memory pages to the OS immediately
os.environ.setdefault("MIMALLOC_PURGE_DELAY", "0")
os.environ.setdefault("MIMALLOC_RESET_DECOMMIT", "1")
os.environ.setdefault("_RJEM_MALLOC_CONF", "muzzy_decay_ms:0,dirty_decay_ms:0")
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

from pytae.accessor import PandasPtAccessor, PolarsPtAccessor
from pytae.dataframe import DataFrame, GroupedDataFrame
from pytae.other_utilities import format_glimpse
from pytae.readers import (
    read,
    read_database,
    scan,
    to,
    write,
)
from pytae.select import everything
from pytae.validation import (
    DSLDiagnostic,
    PipelineValidationError,
    check_dsl_file,
    check_dsl_paths,
    check_dsl_string,
    validate_pipeline,
)

__version__ = "3.15.5"

DATA_PATH = Path(__file__).resolve().parent / "datasets"
_DATASET_NAMES = tuple(sorted(p.stem for p in DATA_PATH.glob("*.parquet")))
_cache: dict[str, DataFrame] = {}


def sample(
    data_or_name: Any = "penguins",
    n: int | None = None,
    frac: float | None = None,
    *,
    fraction: float | None = None,
    seed: int | None = None,
    random_state: int | None = None,
    with_replacement: bool = False,
    replace: bool = False,
    shuffle: bool = False,
) -> DataFrame:
    """Load a bundled sample dataset by name, or randomly sample rows from a DataFrame.

    Examples
    --------
    >>> # 1. Load bundled sample dataset:
    >>> penguins = pt.sample("penguins")
    >>> tips = pt.sample("tips")

    >>> # 2. Randomly sample rows from a DataFrame:
    >>> sampled = pt.sample(df, 5)
    >>> sampled = pt.sample(df, frac=0.1, seed=42)
    >>> sampled = df.pt.sample(5)
    """
    if isinstance(data_or_name, str) and (n is None and frac is None and fraction is None):
        if data_or_name in _DATASET_NAMES:
            if data_or_name not in _cache:
                _cache[data_or_name] = read(DATA_PATH / f"{data_or_name}.parquet")
            return _cache[data_or_name].copy()
        available = ", ".join(_DATASET_NAMES) or "(none)"
        raise KeyError(f"unknown dataset {data_or_name!r}; available: {available}")

    if not isinstance(data_or_name, str):
        if hasattr(data_or_name, "sample") and isinstance(data_or_name, (DataFrame, GroupedDataFrame)):
            return data_or_name.sample(
                n=n,
                frac=frac,
                fraction=fraction,
                seed=seed,
                random_state=random_state,
                with_replacement=with_replacement,
                replace=replace,
                shuffle=shuffle,
            )
        target_df = DataFrame(data_or_name)
        return target_df.sample(
            n=n,
            frac=frac,
            fraction=fraction,
            seed=seed,
            random_state=random_state,
            with_replacement=with_replacement,
            replace=replace,
            shuffle=shuffle,
        )

    if data_or_name in _DATASET_NAMES:
        loaded = sample(data_or_name)
        return loaded.sample(
            n=n,
            frac=frac,
            fraction=fraction,
            seed=seed,
            random_state=random_state,
            with_replacement=with_replacement,
            replace=replace,
            shuffle=shuffle,
        )
    available = ", ".join(_DATASET_NAMES) or "(none)"
    raise KeyError(f"unknown dataset {data_or_name!r}; available: {available}")


class _SampleData(Mapping[str, DataFrame]):
    """Bundled datasets, loaded from parquet on first access."""

    def __call__(self, name: str = "penguins") -> DataFrame:
        return sample(name)

    def __getitem__(self, name: str) -> DataFrame:
        return sample(name)

    def __contains__(self, name: object) -> bool:
        return name in _DATASET_NAMES

    def __iter__(self):
        return iter(_DATASET_NAMES)

    def __len__(self) -> int:
        return len(_DATASET_NAMES)

    def keys(self) -> tuple[str, ...]:  # type: ignore[override]
        """Dataset names as a plain tuple (not a KeysView) so it's printable/readable
        directly, e.g. print(pytae.sample_data.keys())."""
        return _DATASET_NAMES


sample_data = _SampleData()


# -----------------------------------------------------------------------------
# Functional API (accepts Pytae DataFrame, Polars DataFrame, or Pandas DataFrame)
# -----------------------------------------------------------------------------


def select(df: Any, *args: Any, **kwargs: Any) -> DataFrame:
    return DataFrame(df).select(*args, **kwargs)


def filter(df: Any, *conditions: Any, params: dict[str, Any] | None = None, **kwargs: Any) -> DataFrame:
    return DataFrame(df).filter(*conditions, params=params, **kwargs)


def assert_(df: Any, *conditions: Any, params: dict[str, Any] | None = None, **kwargs: Any) -> DataFrame:
    return DataFrame(df).assert_(*conditions, params=params, **kwargs)


def explode(df: Any, *cols: Any) -> DataFrame:
    return DataFrame(df).explode(*cols)


def mutate(df: Any, *specs: Any, **kwargs: Any) -> DataFrame:
    if isinstance(df, GroupedDataFrame):
        return df.mutate(*specs, **kwargs)
    return DataFrame(df).mutate(*specs, **kwargs)


def arrange(df: Any, *specs: str, na_last: bool = True) -> DataFrame:
    return DataFrame(df).arrange(*specs, na_last=na_last)


def head(df: Any, n: int | str | None = None, *, prop: float | None = None, with_ties: bool = False) -> DataFrame:
    if isinstance(df, GroupedDataFrame):
        return df.head(n=n, prop=prop, with_ties=with_ties)
    return DataFrame(df).head(n=n, prop=prop, with_ties=with_ties)


def tail(df: Any, n: int | str | None = None, *, prop: float | None = None, with_ties: bool = False) -> DataFrame:
    if isinstance(df, GroupedDataFrame):
        return df.tail(n=n, prop=prop, with_ties=with_ties)
    return DataFrame(df).tail(n=n, prop=prop, with_ties=with_ties)


def distinct(df: Any, *cols: Any, keep: str = "first") -> DataFrame:
    return DataFrame(df).distinct(*cols, keep=keep)


def dups(df: Any, *cols: Any) -> DataFrame:
    return DataFrame(df).dups(*cols)


def outliers(
    df: Any,
    *cols: Any,
    method: str = "iqr",
    threshold: float | None = None,
    k: float | None = None,
    drop: bool = False,
    which: str = "any",
) -> DataFrame:
    if isinstance(df, GroupedDataFrame):
        return df.outliers(*cols, method=method, threshold=threshold, k=k, drop=drop, which=which)
    return DataFrame(df).outliers(*cols, method=method, threshold=threshold, k=k, drop=drop, which=which)


def count(df: Any, *cols: Any, sort: bool = True, name: str = "n") -> DataFrame:
    if isinstance(df, GroupedDataFrame):
        if cols:
            return df.by(*cols).count(sort=sort, name=name)
        return df.count(sort=sort, name=name)
    return DataFrame(df).count(*cols, sort=sort, name=name)


def dropna(
    df: Any,
    *cols: Any,
    subset: Any = None,
    how: str | None = None,
    nans: Any = None,
    drop_nans: Any = None,
    **kwargs: Any,
) -> DataFrame:
    return DataFrame(df).dropna(*cols, subset=subset, how=how, nans=nans, drop_nans=drop_nans, **kwargs)


def fillna(
    df: Any,
    value: Any = None,
    *cols: Any,
    subset: Any = None,
    nans: Any = None,
    **kwargs: Any,
) -> DataFrame:
    return DataFrame(df).fillna(value, *cols, subset=subset, nans=nans, **kwargs)


def rename(df: Any, *args: Any, columns: dict[str, str] | None = None, **kwargs: Any) -> DataFrame:
    return DataFrame(df).rename(*args, columns=columns, **kwargs)


def sql(df: Any, query: str) -> DataFrame:
    """Execute ANSI SQL over a single DataFrame (as 'data') or a mapping of named frames."""
    if isinstance(df, dict):
        import polars as pl

        ctx_frames: dict[str, pl.DataFrame | pl.LazyFrame] = {}
        for name, tbl in df.items():
            if isinstance(tbl, DataFrame):
                ctx_frames[name] = tbl._df
            elif isinstance(tbl, (pl.DataFrame, pl.LazyFrame)):
                ctx_frames[name] = tbl
            else:
                ctx_frames[name] = DataFrame(tbl)._df
        res = pl.SQLContext(frames=ctx_frames).execute(query).collect()
        return DataFrame(res)
    return DataFrame(df).sql(query)


def by(df: Any, *cols: Any) -> GroupedDataFrame:
    return DataFrame(df).by(*cols)


def agg(df: Any, *specs: Any, a: Any = None, dropna: bool = False, **kwargs: Any) -> DataFrame:
    if "by" in kwargs or "_by" in kwargs:
        raise TypeError(
            "agg() does not accept 'by'. Set grouping beforehand using pt.by(df, 'col') or df.pt.by('col')."
        )
    if isinstance(df, GroupedDataFrame):
        return df.agg(*specs, a=a, dropna=dropna, **kwargs)
    return DataFrame(df).agg(*specs, a=a, dropna=dropna, **kwargs)


def pivot(
    df: Any,
    r: str | Sequence[str] | None = None,
    c: str | Sequence[str] | None = None,
    v: str | Sequence[str] | None = None,
    a: str | None = None,
    dropna: bool = False,
    f_v: Any = None,
    **kwargs: Any,
) -> DataFrame:
    return DataFrame(df).pivot(r=r, c=c, v=v, a=a, dropna=dropna, f_v=f_v, **kwargs)


def long(
    df: Any,
    cols: str | Sequence[str] | None = None,
    id_vars: str | Sequence[str] | None = None,
    c: str = "variable",
    v: str = "value",
    r: str | Sequence[str] | None = None,
) -> DataFrame:
    return DataFrame(df).long(cols=cols, id_vars=id_vars, c=c, v=v, r=r)


def wide(
    df: Any,
    r: str | Sequence[str] | None = None,
    c: str = "variable",
    v: str = "value",
    **kwargs: Any,
) -> DataFrame:
    return DataFrame(df).wide(r=r, c=c, v=v, **kwargs)


def complete(
    df: Any,
    *cols: str,
    fill: Any = None,
    **domains: Any,
) -> DataFrame:
    if isinstance(df, GroupedDataFrame):
        return df.complete(*cols, fill=fill, **domains)
    return DataFrame(df).complete(*cols, fill=fill, **domains)


def clean_columns(df: Any, **opts: Any) -> DataFrame:
    return DataFrame(df).clean_columns(**opts)


def mask(
    df: Any,
    spec: Any = None,
    *args: Any,
    key: str | None = None,
    salt: str | None = None,
    vault: str | Path | None = None,
    redact_val: str = "***",
    **kwargs: Any,
) -> DataFrame:
    return DataFrame(df).mask(spec, *args, key=key, salt=salt, vault=vault, redact_val=redact_val, **kwargs)


def unmask(
    df: Any,
    cols: Any = None,
    *args: Any,
    key: str | None = None,
    vault: str | Path | None = None,
    **kwargs: Any,
) -> DataFrame:
    return DataFrame(df).unmask(cols, *args, key=key, vault=vault, **kwargs)


def alias(
    df: Any,
    spec: Any = None,
    *args: Any,
    seed: int | str | None = None,
    **kwargs: Any,
) -> DataFrame:
    return DataFrame(df).alias(spec, *args, seed=seed, **kwargs)


def schema(df: Any, fmt: str | None = None, *, table_name: str = "data") -> Any:
    """Return the schema summary as a 4-column DataFrame, or DDL/model string when fmt is specified."""
    if fmt is not None and fmt.strip().lower() not in ("", "table", "default", "summary"):
        from pytae.other_utilities import format_schema

        return format_schema(df, fmt=fmt, table_name=table_name)
    return DataFrame(df).schema_df()


def cols(df: Any, ascending: bool | None = True) -> list[str]:
    return DataFrame(df).cols(ascending=ascending)


def glimpse(df: Any, width: int | None = None) -> DataFrame:
    return DataFrame(df).glimpse(width=width)


def freq(df: Any, col: str | None = None, dropna: bool = False, width: int = 20) -> DataFrame:
    return DataFrame(df).freq(col=col, dropna=dropna, width=width)


def hist(df: Any, col: str | None = None, bins: int = 10, width: int = 20) -> DataFrame:
    return DataFrame(df).hist(col=col, bins=bins, width=width)


def bar(
    df: Any,
    cat: str | None = None,
    val: str | None = None,
    *,
    limit: tuple[float, float] | list[float] | None = None,
    pct: bool = False,
    width: int = 20,
) -> DataFrame:
    return DataFrame(df).bar(cat=cat, val=val, limit=limit, pct=pct, width=width)


def scatter(
    df: Any,
    x: str | None = None,
    y: str | None = None,
    *,
    width: int = 50,
    height: int = 15,
    limit_x: tuple[float, float] | list[float] | None = None,
    limit_y: tuple[float, float] | list[float] | None = None,
) -> str:
    return DataFrame(df).scatter(x=x, y=y, width=width, height=height, limit_x=limit_x, limit_y=limit_y)


def corr(
    df: Any,
    target: str | None = None,
    *,
    cols: list[str] | None = None,
    pairs: bool = False,
    method: str = "pearson",
) -> DataFrame:
    return DataFrame(df).corr(target=target, cols=cols, pairs=pairs, method=method)


def join(
    left: Any,
    other: Any,
    on: str | Sequence[str] | None = None,
    how: str = "inner",
    *,
    left_on: str | Sequence[str] | None = None,
    right_on: str | Sequence[str] | None = None,
    suffix: str = "_right",
    suffixes: tuple[str, str] | None = None,
    validate: str = "m:m",
    coalesce: bool | None = None,
    **kwargs: Any,
) -> DataFrame:
    return DataFrame(left).join(
        other,
        on=on,
        how=how,
        left_on=left_on,
        right_on=right_on,
        suffix=suffix,
        suffixes=suffixes,
        validate=validate,
        coalesce=coalesce,
        **kwargs,
    )


def diff(
    left: Any,
    right: Any,
    tol: float = 0.0,
    rtol: float = 0.0,
    *,
    on: str | Sequence[str] | None = None,
    schema: bool = False,
    as_df: bool = False,
) -> Any:
    """Compare schema and contents between two datasets with optional key alignment, tolerance, and row-level DataFrame output."""
    from pathlib import Path

    from pytae.cli_run import _compute_diff, _diff_spec_wants_rows, _parse_diff_spec

    is_schema = schema
    is_rows = as_df
    if isinstance(right, str) and "," in right:
        if not is_schema:
            _, _, _, _, is_schema = _parse_diff_spec(right, default_tol=tol)
        if not is_rows:
            is_rows = _diff_spec_wants_rows(right)

    left_name = "<left>"
    if isinstance(left, (str, Path)):
        from pytae.readers import get_reader, read

        left_path = Path(left)
        left_name = left_path.name
        if is_schema and not is_rows:
            reader = get_reader(left_path)
            left_source: Any = (
                reader.to_polars_lazy() if hasattr(reader, "to_polars_lazy") else read(left_path)._df
            )
            return _compute_diff(left_source, right, left_name, on=on, tol=tol, rtol=rtol, schema=True, as_df=False)
        left_df = read(left_path)
    elif isinstance(left, DataFrame):
        left_df = left
    else:
        left_df = DataFrame(left)

    return _compute_diff(
        left_df._df,
        right,
        left_name,
        on=on,
        tol=tol,
        rtol=rtol,
        schema=is_schema,
        as_df=is_rows,
    )


def concat(
    items: Sequence[Any],
    how: str = "vertical",
    axis: int | str | None = None,
    **kwargs: Any,
) -> DataFrame:
    from pytae.polars_engine import concat_polars

    res = concat_polars(items, how=how, axis=axis, **kwargs)
    return DataFrame(res)


def doc(query: str = "", limit: int = 3) -> None:
    """Search Pytae documentation, CLI flags, Python API verbs, syntax rules, and cookbooks."""
    from pytae.doc_search import format_search_results, search_docs

    results = search_docs(query, limit=limit)
    print(format_search_results(results, query=query))


class _VerbDescriptor:
    def __init__(self, func: Any) -> None:
        self.func = func

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        return self.func

    def __set__(self, instance: Any, value: Any) -> None:
        pass


# Make module callable as pt(data) -> DataFrame, and dispatch verbs via descriptors to prevent submodule shadowing
class _PytaeModule(ModuleType):
    def __call__(self, data: Any = None) -> DataFrame:
        return DataFrame(data)


for _k, _v in list(globals().items()):
    if callable(_v) and not _k.startswith("_") and isinstance(_v, type(select)):
        setattr(_PytaeModule, _k, _VerbDescriptor(_v))
_PytaeModule.check_dsl = _VerbDescriptor(check_dsl_string)  # type: ignore[attr-defined]


sys.modules[__name__].__class__ = _PytaeModule


def __getattr__(name: str) -> Any:
    if name in ("Plotter", "plot"):
        try:
            from . import plotting

            return getattr(plotting, name)
        except ImportError as exc:
            raise ImportError(f"{name} requires matplotlib. Install with: pip install 'pytae[plot]'") from exc
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def eval_cli(cmd: str, ns: dict[str, Any] | None = None) -> Any:
    """Evaluate a Pytae CLI pipeline string in-process (used by exported `.py` scripts)."""
    from pytae.workbench import Workbench

    wb = Workbench(load_config=False)
    try:
        return wb.run_pt(cmd, ns if ns is not None else {})
    finally:
        wb.cleanup()


def _auto_register_ipython() -> None:
    """Auto-register Pytae magics & formatters when imported inside an active IPython/Jupyter shell."""
    if "IPython" not in sys.modules or os.environ.get("PYTAE_NO_IPYTHON_EXT"):
        return
    try:
        from IPython import get_ipython

        ip = get_ipython()
        if ip is not None and not hasattr(ip, "_pytae_workbench"):
            from pytae.ipython_ext import register_ipython_workbench

            register_ipython_workbench(ip)
    except Exception:
        pass


_auto_register_ipython()


def clear() -> None:
    """Clear the terminal screen."""
    import os

    try:
        os.system("cls" if os.name == "nt" else "clear")
    except Exception:
        sys.stdout.write("\033[H\033[2J")
        sys.stdout.flush()


__all__ = [
    "DataFrame",
    "GroupedDataFrame",
    "read",
    "scan",
    "to",
    "write",
    "read_database",
    "sample_data",
    "sample",
    "select",
    "filter",
    "assert_",
    "explode",
    "by",
    "mutate",
    "rename",
    "sql",
    "arrange",
    "head",
    "tail",
    "distinct",
    "dups",
    "outliers",
    "count",
    "dropna",
    "fillna",
    "diff",
    "agg",
    "join",
    "concat",
    "long",
    "wide",
    "complete",
    "pivot",
    "cols",
    "schema",
    "freq",
    "glimpse",
    "format_glimpse",
    "hist",
    "bar",
    "scatter",
    "corr",
    "clean_columns",
    "mask",
    "unmask",
    "clear",
    "doc",
    "everything",
    "validate_pipeline",
    "PipelineValidationError",
    "check_dsl_string",
    "check_dsl_file",
    "check_dsl_paths",
    "DSLDiagnostic",
    "PolarsPtAccessor",
    "PandasPtAccessor",
    "eval_cli",
]
