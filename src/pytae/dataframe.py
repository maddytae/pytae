"""Pytae DataFrame: A first-class tabular data frame powered natively by Polars."""

from __future__ import annotations

import math
import platform
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import polars as pl

from pytae._parsing import _extract_arrange_specs, _parse_filter_string, _parse_mutate_spec_entries
from pytae._text import format_column_hint as _format_column_hint
from pytae._text import unquote_name as _unquote_name
from pytae.polars_engine import (
    _df_columns,
    _df_schema,
    _ensure_eager,
    agg_polars,
    arrange_polars,
    assert_polars,
    clean_columns_polars,
    complete_polars,
    concat_polars,
    count_polars,
    distinct_polars,
    dropna_polars,
    dups_polars,
    explode_polars,
    fillna_polars,
    filter_polars,
    join_polars,
    long_polars,
    mutate_polars,
    outliers_polars,
    pivot_polars,
    select_polars,
    slice_head_polars,
    slice_tail_polars,
    sql_polars,
    wide_polars,
)


def _normalize_dict_nans(d: Any) -> Any:
    """Normalize NaN floats in dictionary inputs to None (Arrow null)."""
    if isinstance(d, dict):
        out = {}
        for k, v in d.items():
            if isinstance(v, (list, tuple)):
                out[k] = [
                    None if isinstance(x, float) and math.isnan(x) else x
                    for x in v
                ]
            else:
                out[k] = v
        return out
    return d


def _clean_nans_to_null(df: pl.DataFrame | pl.LazyFrame) -> pl.DataFrame | pl.LazyFrame:
    """Ensure all floating-point NaNs are normalized to Arrow nulls."""
    try:
        schema = _df_schema(df)
        float_cols = [c for c, dt in schema.items() if dt.is_float()]
        if float_cols:
            return df.with_columns([pl.col(c).fill_nan(None).alias(c) for c in float_cols])
    except Exception:
        pass
    return df


def _copy_to_clipboard(text: str) -> None:
    """Copy text to the system clipboard via pbcopy/clip/xclip."""
    system = platform.system()
    if system == "Darwin":
        cmd = ["pbcopy"]
    elif system == "Windows":
        cmd = ["clip"]
    else:
        cmd = ["xclip", "-selection", "clipboard"]
    try:
        subprocess.run(cmd, input=text.encode("utf-8"), check=True)
    except Exception:
        pass


class ColumnNames(list[str]):
    """A list of column names with helper compatibility attributes like .name and .tolist()."""

    @property
    def name(self) -> None:
        return None

    def tolist(self) -> list[str]:
        return list(self)

    def to_list(self) -> list[str]:
        return list(self)

    def get_indexer_for(self, target: Any) -> Any:
        try:
            import pandas as pd

            return pd.Index(self).get_indexer_for(target)
        except Exception:
            return [self.index(x) if x in self else -1 for x in target]


class _IlocIndexer:
    """Row/column indexer for compatibility with Pandas iloc syntax."""

    def __init__(self, df: DataFrame):
        self._df = df

    def _eager_df(self) -> pl.DataFrame:
        raw = self._df._df
        return _ensure_eager(raw)

    def __getitem__(self, item: Any) -> Any:
        edf = self._eager_df()
        if isinstance(item, int):
            row_dict = edf.row(item, named=True)
            import pandas as pd

            return pd.Series(row_dict)
        elif isinstance(item, tuple) and len(item) == 2:
            row_idx, col_idx = item
            if isinstance(col_idx, int):
                col_name = edf.columns[col_idx]
                return edf[row_idx, col_name]
            elif isinstance(col_idx, str):
                return edf[row_idx, col_idx]
        return edf[item]

    def __setitem__(self, item: Any, value: Any) -> None:
        edf = self._eager_df()
        if isinstance(item, tuple) and len(item) == 2:
            row_idx, col_idx = item
            if isinstance(col_idx, int):
                col_name = edf.columns[col_idx]
            else:
                col_name = str(col_idx)
            s_list = edf[col_name].to_list()
            s_list[row_idx] = value
            self._df._df = edf.with_columns(pl.Series(col_name, s_list))


class _LocIndexer:
    """Row/column label-based indexer for compatibility with Pandas loc syntax."""

    def __init__(self, df: DataFrame):
        self._df = df

    def __getitem__(self, item: Any) -> Any:
        import polars as pl

        if isinstance(item, tuple):
            rows = item[0]
            if isinstance(rows, pl.Series):
                rows = rows.to_pandas()
            item = (rows, *item[1:])
        elif isinstance(item, pl.Series):
            item = item.to_pandas()
        return self._df._to_pandas_internal().loc[item]


if not hasattr(pl.Series, "iloc"):
    pl.Series.iloc = property(lambda self: self)  # type: ignore[attr-defined]
if not hasattr(pl.Series, "isna"):
    pl.Series.isna = lambda self: self.is_null()  # type: ignore[attr-defined]
if not hasattr(pl.Series, "isnull"):
    pl.Series.isnull = lambda self: self.is_null()  # type: ignore[attr-defined]
if not hasattr(pl.Series, "tolist"):
    pl.Series.tolist = pl.Series.to_list  # type: ignore[attr-defined]

_orig_datatype_eq = pl.DataType.__eq__


def _compat_datatype_eq(self: pl.DataType, other: Any) -> bool:
    if _orig_datatype_eq(self, other):
        return True
    if isinstance(other, str):
        name = self.__class__.__name__.lower()
        other_clean = other.lower().replace("dtype", "")
        return other_clean in (name, f"pl.{name}")
    return False


pl.DataType.__eq__ = _compat_datatype_eq


_PURGED_DATAFRAME_METHODS = frozenset({
    "to_pandas",
    "to_polars",
    "to_clip",
    "to_pytae",
    "to_parquet",
    "to_csv",
    "pick",
    "slice_max",
    "slice_min",
    "query",
    "agg_df",
})


class DataFrame:
    """High-performance tabular data frame powered by Polars, exposing Pytae's fluent grammar."""

    def __init__(
        self,
        data: Any = None,
        orig_col_map: dict[str, Any] | None = None,
        _last_sort_cols: list[str] | None = None,
        _last_sort_desc: list[bool] | None = None,
    ) -> None:
        self._orig_col_map: dict[str, Any] = dict(orig_col_map) if orig_col_map else {}
        self._col_collisions: set[str] = set()
        self._object_series: dict[str, Any] = {}
        self._orig_index: list[Any] | None = None
        if hasattr(data, "index") and not callable(getattr(data, "index", None)):
            idx = data.index
            if type(idx).__name__ == "RangeIndex" and getattr(idx, "start", 0) == 0 and getattr(idx, "step", 1) == 1 and getattr(idx, "name", None) is None:
                self._orig_index = None
            else:
                self._orig_index = list(idx)
        self._last_sort_cols: list[str] | None = _last_sort_cols
        self._last_sort_desc: list[bool] | None = _last_sort_desc

        def _extract_object_series(pdf: Any) -> dict[str, Any]:
            return {str(col): pdf[col] for col in pdf.columns if pdf[col].dtype == object}

        def _extract_index(pdf: Any) -> list[Any] | None:
            idx = pdf.index
            if type(idx).__name__ == "RangeIndex" and getattr(idx, "start", 0) == 0 and getattr(idx, "step", 1) == 1 and getattr(idx, "name", None) is None:
                return None
            return list(idx)

        if isinstance(data, (pl.DataFrame, pl.LazyFrame)):
            self._df = data
        elif isinstance(data, DataFrame):
            self._df = data._df
            if not self._orig_col_map:
                self._orig_col_map = dict(data._orig_col_map)
            self._col_collisions = set(data._col_collisions)
            self._object_series = dict(data._object_series)
            self._orig_index = data._orig_index
            if self._last_sort_cols is None:
                self._last_sort_cols = data._last_sort_cols
                self._last_sort_desc = data._last_sort_desc
        elif isinstance(data, GroupedDataFrame):
            self._df = data._df
            self._orig_index = data._orig_index
            if self._last_sort_cols is None:
                self._last_sort_cols = data._last_sort_cols
                self._last_sort_desc = data._last_sort_desc
        elif hasattr(data, "to_pandas") and not isinstance(data, (str, Path)):
            try:
                from pytae._pandas_compat import is_pandas_df

                if is_pandas_df(data):
                    self._orig_col_map = {str(c): c for c in data.columns}
                    self._object_series = _extract_object_series(data)
                    self._orig_index = _extract_index(data)
                    try:
                        self._df = pl.from_pandas(data)
                    except Exception:
                        df_c = data.copy()
                        for col in df_c.columns:
                            if df_c[col].dtype == object:
                                df_c[col] = df_c[col].astype(str)
                        self._df = pl.from_pandas(df_c)
                else:
                    pdf = data.to_pandas()
                    self._orig_col_map = {str(c): c for c in pdf.columns}
                    self._object_series = _extract_object_series(pdf)
                    self._orig_index = _extract_index(pdf)
                    try:
                        self._df = pl.from_pandas(pdf)
                    except Exception:
                        df_c = pdf.copy()
                        for col in df_c.columns:
                            if df_c[col].dtype == object:
                                df_c[col] = df_c[col].astype(str)
                        self._df = pl.from_pandas(df_c)
            except Exception:
                self._df = pl.DataFrame(data)
        elif data is None:
            self._df = pl.DataFrame()
        else:
            try:
                from pytae._pandas_compat import is_pandas_df

                if is_pandas_df(data):
                    self._orig_col_map = {str(c): c for c in data.columns}
                    self._object_series = _extract_object_series(data)
                    self._orig_index = _extract_index(data)
                    try:
                        self._df = pl.from_pandas(data)
                    except Exception:
                        df_c = data.copy()
                        for col in df_c.columns:
                            if df_c[col].dtype == object:
                                df_c[col] = df_c[col].astype(str)
                        self._df = pl.from_pandas(df_c)
                else:
                    self._df = pl.DataFrame(_normalize_dict_nans(data))
            except Exception:
                self._df = pl.DataFrame(_normalize_dict_nans(data))

        self._df = _clean_nans_to_null(self._df)

    # -------------------------------------------------------------------------
    # Core Properties & Representation
    # -------------------------------------------------------------------------

    @property
    def pt(self) -> DataFrame:
        """Allow fluid chaining whether or not .pt is repeated."""
        return self

    @property
    def is_lazy(self) -> bool:
        """Return True if this DataFrame is backed by a lazy Polars execution plan."""
        return isinstance(self._df, pl.LazyFrame)

    def lazy(self) -> DataFrame:
        """Convert eager DataFrame to a lazy execution plan."""
        if isinstance(self._df, pl.LazyFrame):
            return self
        return DataFrame(self._df.lazy(), orig_col_map=self._orig_col_map)

    def collect(self, **kwargs: Any) -> DataFrame:
        """Execute the lazy plan and materialize into an eager DataFrame."""
        if isinstance(self._df, pl.LazyFrame):
            return DataFrame(self._df.collect(**kwargs), orig_col_map=self._orig_col_map)
        return self

    def explain(self, *args: Any, **kwargs: Any) -> str:
        """Return the unoptimized or optimized physical plan as a string."""
        if isinstance(self._df, pl.LazyFrame):
            return self._df.explain(*args, **kwargs)
        return self._df.lazy().explain(*args, **kwargs)

    @property
    def attrs(self) -> dict[str, Any]:
        """Custom metadata attribute dictionary."""
        return {}

    @property
    def shape(self) -> tuple[int, int]:
        if self.is_lazy:
            n_rows = self._df.select(pl.len()).collect().item()
            n_cols = len(self._df.collect_schema().names())
            return (n_rows, n_cols)
        return self._df.shape

    @property
    def columns(self) -> ColumnNames:
        cols = self._df.collect_schema().names() if self.is_lazy else self._df.columns
        if self._orig_col_map:
            return ColumnNames([self._orig_col_map.get(c, c) for c in cols])
        return ColumnNames(cols)

    @property
    def dtypes(self) -> list[pl.DataType]:
        if self.is_lazy:
            return list(self._df.collect_schema().values())
        return list(self._df.dtypes)

    @property
    def schema(self) -> pl.Schema:
        if self.is_lazy:
            return self._df.collect_schema()
        return self._df.schema

    @property
    def index(self) -> Any:
        return self._orig_index if self._orig_index is not None else range(len(self))

    @property
    def iloc(self) -> _IlocIndexer:
        return _IlocIndexer(self)

    @property
    def loc(self) -> _LocIndexer:
        return _LocIndexer(self)

    def copy(self, deep: bool = True) -> DataFrame:
        df = DataFrame(self._df.clone(), orig_col_map=self._orig_col_map)
        df._orig_index = list(self._orig_index) if self._orig_index is not None else None
        return df

    def clone(self) -> DataFrame:
        return self.copy()

    def equals(self, other: Any) -> bool:
        if isinstance(other, DataFrame):
            left = _ensure_eager(self._df)
            right = _ensure_eager(other._df)
            return left.equals(right)
        try:
            return self._to_pandas_internal().equals(other)
        except Exception:
            return False

    @property
    def values(self) -> Any:
        return self.to_numpy()

    def to_numpy(self, *args: Any, **kwargs: Any) -> Any:
        edf = _ensure_eager(self._df)
        return edf.to_numpy(*args, **kwargs)

    def select_dtypes(self, *args: Any, **kwargs: Any) -> DataFrame:
        """Filter columns based on data types."""
        from pytae.select import _matches_dtype

        include = kwargs.get("include", args[0] if len(args) > 0 else None)
        exclude = kwargs.get("exclude", args[1] if len(args) > 1 else None)
        matched = list(self.columns)
        schema = self.schema
        if include is not None:
            matched = [c for c in matched if _matches_dtype(schema[c], include)]
        if exclude is not None:
            matched = [c for c in matched if not _matches_dtype(schema[c], exclude)]
        return self.select(*matched)

    def safe_reset_index(self) -> DataFrame:
        """Polars DataFrames have no index; returns self."""
        return self

    def isna(self) -> Any:
        """Check for missing values, delegating to Pandas for 100% API compatibility."""
        return self._to_pandas_internal().isna()

    def isnull(self) -> Any:
        """Alias for isna()."""
        return self._to_pandas_internal().isnull()

    def sort_values(
        self,
        by: Any = None,
        ascending: bool = True,
        na_position: str = "last",
        **kwargs: Any,
    ) -> DataFrame:
        """Pandas-compatible sort_values, delegating to Polars sort."""
        descending = not ascending if isinstance(ascending, bool) else [not a for a in ascending]
        nulls_last = na_position == "last"
        by_cols = [by] if isinstance(by, str) else list(by)
        return DataFrame(self._df.sort(by_cols, descending=descending, nulls_last=nulls_last))


    def __len__(self) -> int:
        if self.is_lazy:
            return self._df.select(pl.len()).collect().item()
        return len(self._df)

    def __iter__(self) -> Any:
        return iter(self.columns)

    def __getitem__(self, item: Any) -> Any:
        if self.is_lazy:
            if isinstance(item, str):
                return DataFrame(self._df.select(item))
            if isinstance(item, (list, tuple)):
                return DataFrame(self._df.select(list(item)))
            return DataFrame(self._df.select(item))
        if isinstance(item, pl.Series) and item.dtype == pl.Boolean:
            return DataFrame(self._df.filter(item), orig_col_map=self._orig_col_map)
        if isinstance(item, (list, tuple)) and item and isinstance(item[0], bool):
            return DataFrame(self._df.filter(pl.Series(item)), orig_col_map=self._orig_col_map)
        col_key = (
            str(item) if not isinstance(item, (pl.Series, list, tuple)) and str(item) in self._df.columns else item
        )
        if isinstance(col_key, int) and col_key not in self._df.columns:
            raise KeyError(col_key)
        res = self._df[col_key]
        if isinstance(res, pl.DataFrame):
            return DataFrame(res, orig_col_map=self._orig_col_map)
        return res

    def __repr__(self) -> str:
        from pytae.options import get_polars_config

        cfg = get_polars_config()
        if cfg:
            with pl.Config(**cfg):
                return repr(self._df)
        return repr(self._df)

    def _repr_html_(self) -> str:
        if self.is_lazy:
            return f"<pre>{self.explain()}</pre>"
        from pytae.options import get_polars_config

        cfg = get_polars_config()
        if cfg:
            with pl.Config(**cfg):
                return self._df._repr_html_()
        return self._df._repr_html_()

    def head(
        self,
        n: int | str | None = None,
        *,
        prop: float | None = None,
        with_ties: bool = False,
    ) -> DataFrame:
        """Return the first n rows, proportion of rows, or top boundary ties."""
        from pytae.cli_parsing import SliceSpec, parse_head_limit

        if isinstance(n, str):
            spec = parse_head_limit(n, flag_name="head")
            n = spec.n
            if prop is None:
                prop = spec.prop
            if not with_ties:
                with_ties = spec.with_ties
        elif isinstance(n, float):
            if prop is None and 0 < n <= 1:
                prop = n
                n = None
        elif isinstance(n, SliceSpec):
            prop = n.prop
            with_ties = n.with_ties
            n = n.n
        elif n is None and prop is None:
            n = 5
        return DataFrame(
            slice_head_polars(
                self._df,
                n=n,
                prop=prop,
                with_ties=with_ties,
                by=None,
                sort_cols=self._last_sort_cols,
                sort_desc=self._last_sort_desc,
            ),
            orig_col_map=self._orig_col_map,
            _last_sort_cols=self._last_sort_cols,
            _last_sort_desc=self._last_sort_desc,
        )

    def tail(
        self,
        n: int | str | None = None,
        *,
        prop: float | None = None,
        with_ties: bool = False,
    ) -> DataFrame:
        """Return the last n rows, proportion of rows, or bottom boundary ties."""
        from pytae.cli_parsing import SliceSpec, parse_head_limit

        if isinstance(n, str):
            spec = parse_head_limit(n, flag_name="tail")
            n = spec.n
            if prop is None:
                prop = spec.prop
            if not with_ties:
                with_ties = spec.with_ties
        elif isinstance(n, float):
            if prop is None and 0 < n <= 1:
                prop = n
                n = None
        elif isinstance(n, SliceSpec):
            prop = n.prop
            with_ties = n.with_ties
            n = n.n
        elif n is None and prop is None:
            n = 5
        return DataFrame(
            slice_tail_polars(
                self._df,
                n=n,
                prop=prop,
                with_ties=with_ties,
                by=None,
                sort_cols=self._last_sort_cols,
                sort_desc=self._last_sort_desc,
            ),
            orig_col_map=self._orig_col_map,
            _last_sort_cols=self._last_sort_cols,
            _last_sort_desc=self._last_sort_desc,
        )

    def sample(
        self,
        n: int | None = None,
        frac: float | None = None,
        *,
        fraction: float | None = None,
        prop: float | None = None,
        seed: int | None = None,
        random_state: int | None = None,
        with_replacement: bool = False,
        replace: bool = False,
        shuffle: bool = False,
    ) -> DataFrame:
        """Randomly sample rows from the DataFrame.

        Parameters
        ----------
        n : int, optional
            Number of rows to sample. Defaults to 5 if neither n nor frac/fraction is provided.
        frac, fraction : float, optional
            Fraction of axis items to return (0.0 to 1.0).
        seed, random_state : int, optional
            Seed for reproducible random sampling.
        with_replacement, replace : bool, default False
            Allow sampling with replacement.
        shuffle : bool, default False
            Whether to shuffle the sampled rows.
        """
        effective_frac = frac if frac is not None else (fraction if fraction is not None else prop)
        effective_seed = seed if seed is not None else random_state
        effective_replace = with_replacement or replace

        eager_df = self._df.collect() if self.is_lazy else self._df
        if effective_frac is not None:
            sampled = eager_df.sample(
                fraction=effective_frac,
                with_replacement=effective_replace,
                shuffle=shuffle,
                seed=effective_seed,
            )
        else:
            n_val = 5 if n is None else n
            n_rows = len(eager_df)
            sample_n = min(n_val, n_rows) if not effective_replace else n_val
            sampled = (
                eager_df.sample(
                    n=sample_n,
                    with_replacement=effective_replace,
                    shuffle=shuffle,
                    seed=effective_seed,
                )
                if sample_n > 0
                else eager_df.head(0)
            )
        return DataFrame(sampled, orig_col_map=self._orig_col_map)

    def __getattr__(self, name: str) -> Any:
        # Do not intercept private/dunder attributes, uninitialized _df, or purged methods
        if name.startswith("_") or not hasattr(self, "_df") or name in _PURGED_DATAFRAME_METHODS:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
        try:
            attr = getattr(self._df, name)
        except AttributeError:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'") from None

        if callable(attr):

            def _polars_method_wrapper(*args: Any, **kwargs: Any) -> Any:
                clean_args = [
                    a._df
                    if isinstance(a, DataFrame)
                    else (a.to_polars() if hasattr(a, "to_polars") and not isinstance(a, (str, Path)) else a)
                    for a in args
                ]
                clean_kwargs = {
                    k: (
                        v._df
                        if isinstance(v, DataFrame)
                        else (v.to_polars() if hasattr(v, "to_polars") and not isinstance(v, (str, Path)) else v)
                    )
                    for k, v in kwargs.items()
                }
                res = attr(*clean_args, **clean_kwargs)
                if isinstance(res, (pl.DataFrame, pl.LazyFrame)):
                    return DataFrame(res)
                return res

            return _polars_method_wrapper
        return attr

    def join(
        self,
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
        fuzzy: float | bool | None = None,
        score: str | bool | None = None,
        **kwargs: Any,
    ) -> DataFrame:
        """Join this DataFrame with another tabular dataset using native Polars multithreading.

        Parameters
        ----------
        other : DataFrame | pl.DataFrame | pd.DataFrame | pl.LazyFrame | Any
            The other table to join with.
        on : str | Sequence[str] | None
            Join key column(s). Can be a single column string, comma-separated string,
            list of columns, or colon-delimited mapping (e.g. ``"id:user_id"``).
            If omitted and ``left_on``/``right_on`` are not specified, joins on common columns.
        how : str, default "inner"
            Type of join: ``"inner"``, ``"left"``, ``"right"``, ``"full"``,
            ``"semi"``, ``"anti"``, or ``"cross"``.
        left_on : str | Sequence[str] | None
            Key column(s) in the left table.
        right_on : str | Sequence[str] | None
            Key column(s) in the right table.
        suffix : str, default "_right"
            Suffix added to overlapping column names in the right frame.
        suffixes : tuple[str, str] | None, default None
            Suffixes added to overlapping column names: ``(left_suffix, right_suffix)``.
        validate : str, default "m:m"
            Validation check: ``"1:1"``, ``"1:m"``, ``"m:1"``, or ``"m:m"``.
        coalesce : bool | None, default None
            Whether to coalesce join keys. Defaults to True when keys match, or False
            when ``left_on != right_on`` to preserve both keys.
        fuzzy : float | bool | None, default None
            Similarity threshold for key-aware fuzzy joining (0.0 to 1.0, e.g. 0.85).
            Defaults to 0.85 when passed as True.
        score : str | bool | None, default None
            Optional column name to store match confidence score (e.g. score="match_score").

        Returns
        -------
        DataFrame
            Joined Pytae DataFrame. Retains lazy execution if both frames are lazy.
        """
        res = join_polars(
            self._df,
            other,
            on=on,
            how=how,
            left_on=left_on,
            right_on=right_on,
            suffix=suffix,
            suffixes=suffixes,
            validate=validate,
            coalesce=coalesce,
            fuzzy=fuzzy,
            score=score,
            **kwargs,
        )
        return DataFrame(res)

    def concat(
        self,
        *others: Any,
        how: str = "vertical",
        axis: int | str | None = None,
        **kwargs: Any,
    ) -> DataFrame:
        """Concatenate this DataFrame with one or more other DataFrames vertically or horizontally.

        Parameters
        ----------
        *others : Any
            One or more DataFrames, Polars DataFrames, or Pandas DataFrames to stack.
        how : str, default "vertical"
            Concatenation strategy: ``"vertical"`` (stacks rows; falls back to ``"diagonal_relaxed"`` if
            schemas differ), ``"horizontal"``, ``"diagonal"``, or ``"diagonal_relaxed"``.
        axis : int | str | None, default None
            ``0`` or ``"vertical"`` for rows, ``1`` or ``"horizontal"`` for columns.

        Returns
        -------
        DataFrame
            Concatenated Pytae DataFrame.
        """
        all_dfs = [self._df, *others]
        res = concat_polars(all_dfs, how=how, axis=axis, **kwargs)
        return DataFrame(res)

    # -------------------------------------------------------------------------
    # Fluent Transformation Verbs
    # -------------------------------------------------------------------------

    def filter(self, *conditions: Any, params: dict[str, Any] | None = None, **kwargs: Any) -> DataFrame:
        """Filter rows using conditions (string expressions or dictionaries)."""
        if any(callable(c) for c in conditions):
            if kwargs or params or len(conditions) > 1:
                raise TypeError("callable/lambda predicates cannot be mixed with other filter arguments")
            cond = conditions[0]
            eager_self = self.collect() if self.is_lazy else self
            mask = cond(eager_self)
            if isinstance(mask, pl.Series):
                return DataFrame(eager_self._df.filter(mask))
            elif hasattr(mask, "values"):
                return DataFrame(eager_self._df.filter(pl.Series(mask.values)))
            else:
                return DataFrame(eager_self._df.filter(pl.Series(list(mask))))

        import inspect

        _here = inspect.currentframe()
        caller_frame = None if _here is None else _here.f_back
        del _here
        while caller_frame is not None:
            name = caller_frame.f_globals.get("__name__") or ""
            if name != "pytae" and not name.startswith("pytae."):
                break
            caller_frame = caller_frame.f_back
        frame_vars: dict[str, Any] = {}
        if caller_frame is not None:
            frame_vars.update(caller_frame.f_globals)
            frame_vars.update(caller_frame.f_locals)
        del caller_frame

        if params is None:
            params = kwargs.pop("_params", None)
        if "params" in kwargs:
            p_val = kwargs.pop("params")
            if params is None and isinstance(p_val, dict):
                params = p_val

        if kwargs:
            first_k = next(iter(kwargs))
            first_v = kwargs[first_k]
            example_val = repr(first_v) if isinstance(first_v, (str, int, float)) else "'...'"
            raise TypeError(
                f"filter(): keyword arguments are not supported (received {list(kwargs.keys())}). "
                f"Equality comparisons strictly require '==' to avoid '=' assignment ambiguity. "
                f'Use a string expression (e.g. df.filter("{first_k} == {example_val}")) '
                f"or a dictionary (e.g. df.filter({{{repr(first_k)}: {example_val}}}))"
            )

        merged_params = dict(frame_vars)
        if params:
            merged_params.update(params)

        cond_pairs: list[Any] = []
        for cond in conditions:
            if isinstance(cond, str):
                cond_pairs.append(_parse_filter_string(cond, params=merged_params))
            elif isinstance(cond, dict):
                cond_pairs.append(cond)
            elif isinstance(cond, (list, tuple)) and cond and isinstance(cond[0], tuple):
                cond_pairs.extend(cond)  # type: ignore[arg-type]
            elif isinstance(cond, tuple) and len(cond) == 2:
                cond_pairs.append(cond)  # type: ignore[arg-type]

        return DataFrame(filter_polars(self._df, cond_pairs))

    def assert_(self, *conditions: Any, params: dict[str, Any] | None = None, **kwargs: Any) -> DataFrame:
        """Validate that all rows satisfy the given filter conditions, raising ValueError on violation."""
        import inspect

        _here = inspect.currentframe()
        caller_frame = None if _here is None else _here.f_back
        del _here
        while caller_frame is not None:
            name = caller_frame.f_globals.get("__name__") or ""
            if name != "pytae" and not name.startswith("pytae."):
                break
            caller_frame = caller_frame.f_back
        frame_vars: dict[str, Any] = {}
        if caller_frame is not None:
            frame_vars.update(caller_frame.f_globals)
            frame_vars.update(caller_frame.f_locals)
        del caller_frame

        if params is None:
            params = kwargs.pop("_params", None)
        if "params" in kwargs:
            p_val = kwargs.pop("params")
            if params is None and isinstance(p_val, dict):
                params = p_val

        if kwargs:
            first_k = next(iter(kwargs))
            first_v = kwargs[first_k]
            example_val = repr(first_v) if isinstance(first_v, (str, int, float)) else "'...'"
            raise TypeError(
                f"assert_(): keyword arguments are not supported (received {list(kwargs.keys())}). "
                f'Use a string expression (e.g. df.assert_("{first_k} == {example_val}")) '
                f"or a dictionary (e.g. df.assert_({{{repr(first_k)}: {example_val}}}))"
            )

        merged_params = dict(frame_vars)
        if params:
            merged_params.update(params)

        cond_pairs: list[Any] = []
        raw_descs: list[str] = []
        for cond in conditions:
            if isinstance(cond, str):
                cond_pairs.append(_parse_filter_string(cond, params=merged_params))
                raw_descs.append(cond)
            elif isinstance(cond, dict):
                cond_pairs.append(cond)
                raw_descs.append(repr(cond))
            elif isinstance(cond, (list, tuple)) and cond and isinstance(cond[0], tuple):
                cond_pairs.extend(cond)  # type: ignore[arg-type]
                raw_descs.append(repr(cond))
            elif isinstance(cond, tuple) and len(cond) == 2:
                cond_pairs.append(cond)  # type: ignore[arg-type]
                raw_descs.append(repr(cond))

        assert_polars(self._df, cond_pairs, raw_desc=", ".join(raw_descs))
        return self

    def explode(self, *cols: Any) -> DataFrame:
        """Explode list/array-like columns into multiple rows (one row per element)."""
        return DataFrame(explode_polars(self._df, *cols), orig_col_map=self._orig_col_map)

    def select(self, *names: Any, **kwargs: Any) -> DataFrame:
        """Select, reorder, slice, and drop columns using Pytae selection grammar."""
        return DataFrame(select_polars(self._df, list(names), kwargs), orig_col_map=self._orig_col_map)

    def arrange(self, *specs: str, na_last: bool = True) -> DataFrame:
        """Sort rows by one or more column expressions (e.g. 'col1, -col2 desc')."""
        spec_str = ",".join(specs)
        cols, asc = _extract_arrange_specs((spec_str,), available_cols=set(_df_columns(self._df)))
        descending = [not a for a in asc]
        sorted_df = arrange_polars(self._df, spec_str, na_last=na_last)
        res = DataFrame(sorted_df, orig_col_map=self._orig_col_map)
        res._last_sort_cols = cols
        res._last_sort_desc = descending
        return res

    def distinct(self, *cols: Any, keep: str = "first") -> DataFrame:
        """Deduplicate rows across all or specific columns with keep='first'|'last'|'none'."""
        for c in cols:
            if isinstance(c, (list, tuple, set)):
                raise TypeError(
                    f"distinct() takes column names as positional arguments, e.g. distinct('a', 'b'). "
                    f"Lists are not accepted, got {type(c).__name__}."
                )
        if cols:
            avail = set(self.columns)
            missing = [str(c) for c in cols if str(c) not in avail]
            if missing:
                raise KeyError(f"distinct: column(s) {missing} not found in DataFrame{_format_column_hint(missing, avail)}")
        return DataFrame(distinct_polars(self._df, list(cols), keep=keep))

    def dups(self, *cols: Any) -> DataFrame:
        """Filter to duplicate rows across all or specific columns.

        Parameters
        ----------
        *cols : str
            Columns to check for duplicates. If omitted, checks all columns.

        Returns
        -------
        DataFrame
            A DataFrame containing all rows that have duplicates, sorted by the checked columns.
        """
        for c in cols:
            if isinstance(c, (list, tuple, set)):
                raise TypeError(
                    f"dups() takes column names as positional arguments, e.g. dups('a', 'b'). "
                    f"Lists are not accepted, got {type(c).__name__}."
                )
        if cols:
            avail = set(self.columns)
            missing = [str(c) for c in cols if str(c) not in avail]
            if missing:
                raise KeyError(f"dups: column(s) {missing} not found in DataFrame{_format_column_hint(missing, avail)}")
        return DataFrame(dups_polars(self._df, [str(c) for c in cols]))

    def outliers(
        self,
        *cols: Any,
        method: str = "iqr",
        threshold: float | None = None,
        k: float | None = None,
        drop: bool = False,
        which: str = "any",
    ) -> DataFrame:
        """Filter to statistical outlier rows across specified numeric columns.

        Parameters
        ----------
        *cols : str
            Columns to check for outliers. If omitted, checks all numeric columns.
        method : {'iqr', 'zscore', 'mad'}, default 'iqr'
            Outlier detection method:
            - 'iqr': Tukey's fences (Q1 - k*IQR, Q3 + k*IQR), default k=1.5
            - 'zscore': Standard score (|x - mean| / std > threshold), default threshold=3.0
            - 'mad': Median Absolute Deviation (0.6745 * |x - med| / mad > threshold), default threshold=3.5
        threshold : float, optional
            Multiplier / threshold for the specified method.
        k : float, optional
            Alias for threshold.
        drop : bool, default False
            If True, drops outliers (retaining inliers). If False, filters to outliers.
        which : {'any', 'all'}, default 'any'
            When checking multiple columns, whether a row is considered an outlier
            if it is an outlier in 'any' column or 'all' columns.
        """
        thresh = k if threshold is None else threshold
        for c in cols:
            if isinstance(c, (list, tuple, set)):
                raise TypeError(
                    f"outliers() takes column names as positional arguments, e.g. outliers('a', 'b'). "
                    f"Lists are not accepted, got {type(c).__name__}."
                )
        if cols:
            avail = set(self.columns)
            missing = [str(c) for c in cols if str(c) not in avail]
            if missing:
                raise KeyError(f"outliers: column(s) {missing} not found in DataFrame{_format_column_hint(missing, avail)}")
        cols_list = [str(c) for c in cols] if cols else None
        res_df = outliers_polars(
            self._df,
            cols=cols_list,
            method=method,
            threshold=thresh,
            drop=drop,
            which=which,
        )
        return DataFrame(res_df, orig_col_map=self._orig_col_map)

    def count(self, *cols: Any, sort: bool = True, name: str = "n") -> DataFrame:
        """Count occurrences of unique combinations of columns (or total rows).

        Parameters
        ----------
        *cols : str
            Columns to count distinct combinations of. If omitted, counts total rows.
        sort : bool, default True
            Whether to sort results descending by the count column.
        name : str, default "n"
            The name of the count column in the output.
        """
        for c in cols:
            if isinstance(c, (list, tuple, set)):
                raise TypeError(
                    f"count() takes column names as positional arguments, e.g. count('a', 'b'). "
                    f"Lists are not accepted, got {type(c).__name__}."
                )
        resolved: list[str] = []
        for c in cols:
            if isinstance(c, str):
                if "," in c:
                    resolved.extend([_unquote_name(part.strip()) for part in c.split(",") if part.strip()])
                else:
                    resolved.append(_unquote_name(c.strip()))
            else:
                resolved.append(str(c))
        return DataFrame(count_polars(self._df, cols=resolved, sort=sort, name=name))

    def dropna(
        self,
        *cols: Any,
        subset: Any = None,
        how: str | None = None,
        nans: Any = None,
        drop_nans: Any = None,
        **kwargs: Any,
    ) -> DataFrame:
        """Drop rows containing missing values (Arrow null).

        Zero-Data-Loss Safety Defaults:
        - Without arguments: drops completely empty rows (all columns null, how='all').
        - With column names: drops rows where any of the specified columns are null (how='any').
        - Pass how='any' or how='all' to explicitly override.
        """
        if nans is not None or drop_nans is not None or "nans" in kwargs or "drop_nans" in kwargs:
            raise ValueError(
                "dropna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly. Use dropna() without 'nans'."
            )
        raw_target = (
            [subset]
            if isinstance(subset, str)
            else (list(subset) if subset is not None else (list(cols) if cols else None))
        )
        resolved: list[str] | None = None
        if raw_target is not None:
            resolved = []
            for c in raw_target:
                if isinstance(c, str) and "," in c:
                    resolved.extend([part.strip() for part in c.split(",") if part.strip()])
                else:
                    resolved.append(str(c).strip())
            avail = set(self.columns)
            missing = [c for c in resolved if c not in avail]
            if missing:
                raise KeyError(f"dropna: column(s) {missing} not found in DataFrame{_format_column_hint(missing, avail)}")
        return DataFrame(dropna_polars(self._df, cols=resolved, how=how))

    def fillna(
        self,
        value: Any = None,
        *cols: Any,
        subset: Any = None,
        nans: Any = None,
        **kwargs: Any,
    ) -> DataFrame:
        """Fill missing values (Arrow null).

        Parameters
        ----------
        value : scalar, dict, or str, optional
            Fill value, dictionary mapping column names to fill values, or
            comma-separated ``"col:val"`` string.
        *cols : str
            Column names to fill (if value is a scalar).
        subset : sequence of str, optional
            Alternative way to specify columns.
        **kwargs : Any
            Per-column fill values as keyword arguments (e.g. ``df.fillna(a=0, b="N/A")``).
        """
        if nans is not None or "nans" in kwargs or "fill_nans" in kwargs or "drop_nans" in kwargs:
            raise ValueError(
                "fillna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly. Use fillna() without 'nans'."
            )
        raw_target = (
            [subset]
            if isinstance(subset, str)
            else (list(subset) if subset is not None else (list(cols) if cols else None))
        )
        resolved: list[str] | None = None
        if raw_target is not None:
            resolved = []
            for c in raw_target:
                if isinstance(c, str) and "," in c:
                    resolved.extend([part.strip() for part in c.split(",") if part.strip()])
                else:
                    resolved.append(str(c).strip())
            avail = set(self.columns)
            missing = [c for c in resolved if c not in avail]
            if missing:
                raise KeyError(f"fillna: column(s) {missing} not found in DataFrame{_format_column_hint(missing, avail)}")
        return DataFrame(fillna_polars(self._df, value, *(resolved or ()), subset=None, **kwargs))

    def fill_nan(self, *args: Any, **kwargs: Any) -> DataFrame:
        """Retired method."""
        raise ValueError("'fill_nan' is retired. Pytae normalizes all missing and non-finite values to null uniformly. Use 'fillna()' instead.")

    def fill_null(self, *args: Any, **kwargs: Any) -> DataFrame:
        """Retired method."""
        raise ValueError("'fill_null' is retired in favor of canonical 'fillna()'.")

    def diff(
        self,
        other: Any,
        tol: float = 0.0,
        rtol: float = 0.0,
        *,
        on: str | Sequence[str] | None = None,
        schema: bool = False,
        as_df: bool = False,
    ) -> Any:
        """Compare schema and contents against another DataFrame or dataset file with optional tolerance.

        Parameters
        ----------
        other : DataFrame, pl.DataFrame, pd.DataFrame, str, or Path
            Dataset or file path to compare against.
        on : str or Sequence[str], optional
            Key column(s) to align rows before comparing cell values and reporting added/removed keys.
        tol : float, default 0.0
            Absolute numeric threshold / tolerance for numeric comparisons.
        rtol : float, default 0.0
            Relative numeric threshold / tolerance for numeric comparisons.
        schema : bool, default False
            If True, compare schema, row counts, and null counts only without cell-by-cell comparison.
        as_df : bool, default False
            If True, return a DataFrame of differing rows (`_diff_status`, keys/`_row_idx`, `_diff_cols`,
            and side-by-side `<col>_left` / `<col>_right` columns) instead of a text report.

        Returns
        -------
        str or DataFrame
            A structured human-readable comparison report, or a DataFrame of differing rows when `as_df=True`.
        """
        from pytae.cli_run import _compute_diff

        return _compute_diff(self._df, other, "<left>", on=on, tol=tol, rtol=rtol, schema=schema, as_df=as_df)


    def by(self, *cols: Any) -> GroupedDataFrame:
        """Establish a grouping context for subsequent .mutate(), .agg(), or .head()/.tail() operations."""
        if not cols:
            raise ValueError("df.pt.by() takes at least one column name")
        for c in cols:
            if c is None:
                raise TypeError("df.pt.by(None) is not supported")
            if isinstance(c, (list, tuple, set)):
                raise TypeError(
                    f"df.pt.by() takes column names as positional arguments, e.g. df.pt.by('a', 'b'). "
                    f"Lists are not accepted, got {type(c).__name__}."
                )
        resolved: list[str] = []
        for c in cols:
            if isinstance(c, str):
                if "," in c:
                    resolved.extend([_unquote_name(part.strip()) for part in c.split(",") if part.strip()])
                else:
                    resolved.append(_unquote_name(c.strip()))
            else:
                resolved.append(str(c))
        return GroupedDataFrame(
            self._df,
            resolved,
            orig_col_map=self._orig_col_map,
            orig_index=self._orig_index,
            _last_sort_cols=self._last_sort_cols,
            _last_sort_desc=self._last_sort_desc,
        )

    def mutate(self, *specs: Any, **kwargs: Any) -> DataFrame:
        """Create, derive, or transform columns using vectorized expressions, if_else, map, or callables.

        Parameters
        ----------
        *specs : str | dict
            Formula strings (e.g. ``"ratio = x / y, status = 'active'"``) or dictionaries of column assignments.
        **kwargs : Any
            Column assignments as keywords. Values can be:
            - String expressions: ``ratio="x / y"``
            - Constants: ``flag=True, count=0``
            - Conditionals: ``status="if_else(x > 0, 'pos', 'neg')"``
            - Dynamic column selection: ``colx="if_else(@var == 'yes', cola, colb)"``
            - Dictionary recoding: ``code="map(species, {'Adelie': 'AD'})"``
            - Python callables: ``metric=lambda d: d["a"] * 2``

        Notes
        -----
        - **Referencing External Variables (``@var``)**: Prefix local Python variables with ``@``
          to disambiguate them from DataFrame columns (e.g. ``"colx = if_else(@var == 'yes', cola, colb)"``).
        - **Logical Operators**: In string formulas, use natural ``or`` and ``and``. In callables (``lambda d:``),
          use bitwise ``|`` and ``&`` with parentheses ``(d['a'] > 1) | (d['b'] > 2)``.
        - **Left-to-Right Evaluation**: Columns created on the left can be used immediately by expressions on the right.

        Examples
        --------
        >>> df = pt.DataFrame({"cola": [10, 20], "colb": [100, 200]})
        >>> var = "yes"
        >>> df.mutate("colx = if_else(@var == 'yes', cola, colb)")
        >>> df.mutate(total="cola + colb", tax="total * 0.08")
        """
        if "by" in kwargs or "_by" in kwargs:
            raise TypeError(
                "df.pt.mutate() does not accept 'by'. Set grouping beforehand using pt.by(df, 'col') or df.pt.by('col')."
            )

        if not specs and not kwargs:
            raise ValueError(
                'mutate() expects at least one column specification (kwargs or string expressions), e.g. "col = expr"'
            )

        import inspect

        _here = inspect.currentframe()
        caller_frame = None if _here is None else _here.f_back
        del _here
        while caller_frame is not None:
            name = caller_frame.f_globals.get("__name__") or ""
            if name != "pytae" and not name.startswith("pytae."):
                break
            caller_frame = caller_frame.f_back
        frame_vars: dict[str, Any] = {}
        if caller_frame is not None:
            frame_vars.update(caller_frame.f_globals)
            frame_vars.update(caller_frame.f_locals)
        del caller_frame

        params = kwargs.pop("_params", None)
        if params is None and "params" in kwargs and isinstance(kwargs["params"], dict):
            params = kwargs.pop("params")

        merged_params = dict(frame_vars)
        if params:
            merged_params.update(params)

        steps: list[tuple[str, Any]] = []
        current_spec: dict[str, Any] = {}

        for s in specs:
            if isinstance(s, str):
                entries = _parse_mutate_spec_entries(s)
                for k, v, _ in entries:
                    current_spec[k] = v
            elif isinstance(s, dict):
                for k, v in s.items():
                    current_spec[str(k)] = v
            elif callable(s):
                raise TypeError(
                    "mutate() expects callables as keyword arguments with the column name, "
                    "e.g. df.pt.mutate(new_col=lambda d: d['x'] * 2)"
                )
            else:
                raise TypeError(f"mutate() received unexpected positional argument of type {type(s).__name__}.")

        for k, v in kwargs.items():
            if callable(v):
                if current_spec:
                    steps.append(("spec", current_spec))
                    current_spec = {}
                steps.append(("callable", (k, v)))
            else:
                current_spec[k] = v

        if current_spec:
            steps.append(("spec", current_spec))

        res = self
        for step_type, step_data in steps:
            if step_type == "spec":
                res_df = mutate_polars(res._df, step_data, by=None, params=merged_params) if step_data else res._df
                res = DataFrame(res_df, orig_col_map=res._orig_col_map)
                res._orig_index = self._orig_index
            elif step_type == "callable":
                col_name, fn = step_data
                col_res = fn(res)
                if isinstance(col_res, (pl.Series, pl.Expr)):
                    new_series = col_res.alias(col_name)
                elif hasattr(col_res, "to_numpy"):
                    new_series = pl.Series(col_name, col_res.to_numpy())
                else:
                    new_series = pl.Series(col_name, list(col_res))
                new_map = dict(res._orig_col_map)
                new_map[col_name] = col_name
                res = DataFrame(res._df.with_columns(new_series), orig_col_map=new_map)
                res._orig_index = self._orig_index

        return res

    def rename(self, *args: Any, columns: dict[str, str] | None = None, **kwargs: Any) -> DataFrame:
        """Rename columns using string mapping ('old:new, old2:new2'), dict, or keyword arguments."""
        mapping: dict[str, str] = {}
        for arg in args:
            if isinstance(arg, dict):
                for k, v in arg.items():
                    mapping[str(k)] = str(v)
            elif isinstance(arg, str):
                for pair in arg.split(","):
                    pair = pair.strip()
                    if not pair:
                        continue
                    if ":" in pair:
                        old_raw, new_raw = pair.split(":", 1)
                    elif "=" in pair:
                        raise ValueError(
                            f"invalid rename mapping '{pair}'; use ':' (e.g. 'old:new') or keyword arguments"
                        )
                    else:
                        raise ValueError(f"invalid rename mapping '{pair}'; expected 'old:new'")
                    old_clean = _unquote_name(old_raw.strip())
                    new_clean = _unquote_name(new_raw.strip())
                    if old_clean in mapping and mapping[old_clean] != new_clean:
                        raise ValueError(
                            f"conflicting rename mappings for '{old_clean}': '{mapping[old_clean]}' and '{new_clean}'"
                        )
                    mapping[old_clean] = new_clean
            else:
                raise TypeError(f"rename() expects string, dict, or keyword arguments, got {type(arg).__name__}")
        if columns:
            for k, v in columns.items():
                mapping[str(k)] = str(v)
        if kwargs:
            for k, v in kwargs.items():
                mapping[str(k)] = str(v)
        if not mapping:
            return self
        avail = set(self._df.collect_schema().names() if self.is_lazy else self._df.columns)
        missing = [old for old in mapping if old not in avail]
        if missing:
            raise KeyError(f"rename: column(s) {missing} not found in DataFrame{_format_column_hint(missing, avail)}")
        new_df = self._df.rename(mapping)
        new_col_map = dict(self._orig_col_map)
        for _old, new in mapping.items():
            new_col_map[new] = new
        res = DataFrame(new_df, orig_col_map=new_col_map)
        res._orig_index = self._orig_index
        return res

    def sql(self, query: str) -> DataFrame:
        """Execute a SQL query against this DataFrame (registered as 'data' and 'self' in Polars SQLContext)."""
        return DataFrame(sql_polars(self._df, query))

    def agg(self, *specs: Any, a: Any = None, dropna: bool = False, **kwargs: Any) -> DataFrame:
        """Aggregate numeric columns or compute custom metrics across the whole DataFrame."""
        if "by" in kwargs or "_by" in kwargs:
            raise TypeError(
                "df.pt.agg() does not accept 'by'. Set grouping beforehand using pt.by(df, 'col') or df.pt.by('col')."
            )
        return DataFrame(agg_polars(self._df, *specs, by=None, a=a, dropna=dropna, **kwargs))

    def pivot(
        self,
        r: str | Sequence[str] | None = None,
        c: str | Sequence[str] | None = None,
        v: str | Sequence[str] | None = None,
        a: str | None = None,
        dropna: bool = False,
        f_v: Any = None,
        **kwargs: Any,
    ) -> DataFrame:
        c_list = [c] if isinstance(c, str) else (list(c) if c else [])
        for col in c_list:
            col_s = str(col)
            if col_s in self._col_collisions:
                raise ValueError("Pivoting would result in column headers that contain duplicate names")
            if col_s in self._object_series:
                import pandas as pd

                vals = self._object_series[col_s].tolist()
                str_vals = ["nan" if pd.isna(x) else str(x) for x in vals]
                if len(set(vals)) != len(set(str_vals)):
                    self._col_collisions.add(col_s)
                    raise ValueError("Pivoting would result in column headers that contain duplicate names")
        return DataFrame(
            pivot_polars(self._df, r=r, c=c, v=v, a=a, dropna=dropna, f_v=f_v, _func_name="pivot", **kwargs)
        )

    def long(
        self,
        cols: str | Sequence[str] | None = None,
        id_vars: str | Sequence[str] | None = None,
        c: str = "variable",
        v: str = "value",
        r: str | Sequence[str] | None = None,
    ) -> DataFrame:
        """Reshape DataFrame from wide to long format (unpivot/melt)."""
        if r is not None:
            if id_vars is not None:
                raise ValueError("long() cannot accept both 'r' and 'id_vars'")
            id_vars = r
        return DataFrame(long_polars(self._df, cols=cols, id_vars=id_vars, c=c, v=v))

    def wide(
        self,
        r: str | Sequence[str] | None = None,
        c: str = "variable",
        v: str = "value",
        **kwargs: Any,
    ) -> DataFrame:
        """Reshape DataFrame from long to wide format (1-to-1 un-melt)."""
        return DataFrame(wide_polars(self._df, r=r, c=c, v=v, **kwargs))

    def complete(
        self,
        *cols: str,
        fill: Any = None,
        **domains: Any,
    ) -> DataFrame:
        """Turn implicit missing combinations into explicit rows.

        Parameters
        ----------
        *cols : str
            Column names whose observed unique values form the completion grid.
        fill : Any, optional
            Dict ``{"col": val}`` or scalar ``val`` to fill ONLY newly inserted rows
            (pre-existing nulls are preserved). Defaults to ``None`` (leave null).
        **domains : Any
            Explicit domain overrides, e.g. ``stage=["Stage 1", "Stage 2", "Stage 3"]``
            or ``year=range(2020, 2026)``.
        """
        return DataFrame(complete_polars(self._df, *cols, fill=fill, **domains))

    def clean_columns(
        self,
        *,
        strip: bool = False,
        strip_special: bool = False,
        squeeze: bool = False,
        fill: str | None = None,
        case: str | None = None,
        dedupe: bool = False,
    ) -> DataFrame:
        """Clean and normalize column header names."""
        return DataFrame(
            clean_columns_polars(
                self._df,
                strip=strip,
                strip_special=strip_special,
                squeeze=squeeze,
                fill=fill,
                case=case,
                dedupe=dedupe,
            )
        )

    def mask(
        self,
        spec: Any = None,
        *args: Any,
        key: str | None = None,
        salt: str | None = None,
        vault: Any = None,
        redact_val: str = "***",
        **kwargs: Any,
    ) -> DataFrame:
        """Mask, redact, encrypt, or tokenize sensitive columns."""
        from pytae.mask import mask

        return mask(self, spec, *args, key=key, salt=salt, vault=vault, redact_val=redact_val, **kwargs)

    def unmask(
        self,
        cols: Any = None,
        *args: Any,
        key: str | None = None,
        vault: Any = None,
        **kwargs: Any,
    ) -> DataFrame:
        """Unmask / decrypt / de-tokenize columns in the DataFrame."""
        from pytae.mask import unmask

        return unmask(self, cols, *args, key=key, vault=vault, **kwargs)

    def alias(
        self,
        spec: Any = None,
        *args: Any,
        seed: int | str | None = None,
        **kwargs: Any,
    ) -> DataFrame:
        """Replace raw or hashed column values with deterministic human-readable aliases."""
        from pytae.alias import alias

        return alias(self, spec, *args, seed=seed, **kwargs)

    def cols(self, ascending: bool | None = True) -> list[str]:
        """Return sorted or natural column names."""
        columns = list(self.columns)
        if ascending is True:
            return sorted(columns)
        elif ascending is False:
            return sorted(columns, reverse=True)
        elif ascending is None:
            return columns
        else:
            raise ValueError(f"Invalid ascending value '{ascending}'. Must be True, False, or None")

    def glimpse(self, width: int | None = None) -> DataFrame:
        """Print an R tibble / tidyverse-style schema and preview of the DataFrame."""
        from pytae.other_utilities import format_glimpse

        print(format_glimpse(self, width=width))
        return self

    def schema_df(self, fmt: str | None = None, *, table_name: str = "data") -> Any:
        """Return the schema summary as a 4-column DataFrame, or DDL/model string when fmt is specified."""
        if fmt is not None and fmt.strip().lower() not in ("", "table", "default", "summary"):
            from pytae.other_utilities import format_schema

            return format_schema(self, fmt=fmt, table_name=table_name)
        from pytae.other_utilities import schema_dataframe

        return DataFrame(schema_dataframe(self))

    def freq(self, col: str | None = None, dropna: bool = False, width: int = 20) -> DataFrame:
        """Calculate frequency distribution of unique column values."""
        from pytae.other_utilities import freq as _freq

        return DataFrame(_freq(self._df, col=col, dropna=dropna, width=width))

    def hist(self, col: str | None = None, bins: int = 10, width: int = 20) -> DataFrame:
        """Compute a binned distribution histogram with ASCII bars and percentages for a numeric column."""
        from pytae.other_utilities import hist as _hist

        return DataFrame(_hist(self._df, col=col, bins=bins, width=width))

    def round(self, decimals: int = 0) -> DataFrame:
        """Round all floating-point columns to `decimals` decimal places."""
        schema = _df_schema(self._df)
        float_cols = [c for c, dt in schema.items() if dt.is_float()]
        if not float_cols:
            return DataFrame(self._df, orig_col_map=self._orig_col_map)
        rounded = self._df.with_columns([pl.col(c).round(decimals).alias(c) for c in float_cols])
        return DataFrame(rounded, orig_col_map=self._orig_col_map)

    def bar(
        self,
        cat: str | None = None,
        val: str | None = None,
        *,
        limit: tuple[float, float] | list[float] | None = None,
        pct: bool = False,
        width: int = 20,
    ) -> DataFrame:
        """Compute an in-terminal bar representation for a numeric column across categories."""
        from pytae.other_utilities import bar as _bar

        return DataFrame(_bar(self._df, cat=cat, val=val, limit=limit, pct=pct, width=width))

    def scatter(
        self,
        x: str | None = None,
        y: str | None = None,
        *,
        width: int = 50,
        height: int = 15,
        limit_x: tuple[float, float] | list[float] | None = None,
        limit_y: tuple[float, float] | list[float] | None = None,
    ) -> str:
        """Render an in-terminal 2D Unicode Braille scatter plot for two numeric columns."""
        from pytae.other_utilities import scatter as _scatter

        return _scatter(self._df, x=x, y=y, width=width, height=height, limit_x=limit_x, limit_y=limit_y)

    def corr(
        self,
        target: str | None = None,
        *,
        cols: list[str] | None = None,
        pairs: bool = False,
        method: str = "pearson",
    ) -> DataFrame:
        """Compute pairwise correlation matrix or ranked pairs for numeric columns."""
        from pytae.other_utilities import corr as _corr

        return DataFrame(_corr(self._df, target=target, cols=cols, pairs=pairs, method=method))

    def pipe(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Apply a callable function taking DataFrame as its first argument."""
        return func(self, *args, **kwargs)

    # -------------------------------------------------------------------------
    # Interop & Export
    # -------------------------------------------------------------------------

    def _to_pandas_internal(self, *args: Any, **kwargs: Any) -> Any:
        """Internal conversion to pandas DataFrame."""
        import pandas as pd

        eager_df = self._df.collect() if self.is_lazy else self._df
        pdf = eager_df.to_pandas(*args, **kwargs)
        if self._orig_index is not None and len(self._orig_index) == len(pdf):
            pdf.index = pd.Index(self._orig_index)
        if self._orig_col_map:
            pdf.columns = [self._orig_col_map.get(c, c) for c in pdf.columns]
        return pdf



    def _to_polars_internal(self) -> pl.DataFrame:
        """Internal conversion to polars DataFrame."""
        if self.is_lazy:
            return self._df.collect()
        return self._df

    def _to_clip_internal(self) -> None:
        """Internal copy DataFrame to system clipboard via TSV without trailing newline."""
        eager_df = self._df.collect() if self.is_lazy else self._df
        from pytae.cli_run import _copy_df_to_clipboard

        _copy_df_to_clipboard(eager_df, index=False)

    def to(self, target: Any, **kwargs: Any) -> Any:
        """Universal destination method for exporting data or converting formats.

        Destination can be:
        1. File path (.parquet, .csv, .xlsx, .ipc, .arrow, .ndjson, .jsonl, .json)
           or directory with `partition_by=[...]` for Hive-partitioned lakes.
           Sinks or writes to file and returns `self` for continuous chaining.
        2. "clip" or "clipboard"
           Copies TSV representation to system clipboard and returns `self`.
        3. "pandas" or "pd"
           Converts to pandas.DataFrame.
        4. "polars" or "pl"
           Converts to polars.DataFrame.
        5. "records" or "rows"
           Converts to list of row dictionaries: [{"col": val}, ...].
        6. "dict" or "columns"
           Converts to column dictionary: {"col": [val, ...]}.
        7. "arrow" or "pyarrow"
           Converts to pyarrow.Table with zero copy.
        8. "numpy" or "np"
           Converts to numpy.ndarray.
        9. "pytae" or "pt"
           Returns `self`.

        Examples:
            df.to("output.parquet")
            df.to("lake_dir", partition_by=["year", "region"])
            df.to("output.csv")
            df.to("clip")
            records = df.to("records")
            tbl = df.to("arrow")
            pdf = df.to("pandas")
            pldf = df.to("polars")
        """
        if isinstance(target, str):
            low = target.lower().strip()
            if low in ("pandas", "pd"):
                return self._to_pandas_internal(**kwargs)
            elif low in ("polars", "pl"):
                return self._to_polars_internal()
            elif low in ("pytae", "pt"):
                return self
            elif low in ("clip", "clipboard"):
                self._to_clip_internal()
                return self
            elif low in ("records", "rows"):
                eager = self._df.collect() if self.is_lazy else self._df
                return eager.to_dicts()
            elif low in ("dict", "dicts", "columns"):
                eager = self._df.collect() if self.is_lazy else self._df
                return eager.to_dict(as_series=kwargs.get("as_series", False))
            elif low in ("arrow", "pyarrow", "table"):
                eager = self._df.collect() if self.is_lazy else self._df
                return eager.to_arrow()
            elif low in ("numpy", "np"):
                return self.to_numpy(**kwargs)

        from pytae.readers import _normalize_source
        norm_target = _normalize_source(target)
        p = Path(norm_target)
        suffix = p.suffix.lower()

        # Handle format override if provided
        fmt = kwargs.pop("format", kwargs.pop("fmt", None))
        if fmt:
            suffix = "." + fmt.lower().lstrip(".")

        kwargs.pop("index", None)

        # Handle partitioned parquet write (partition_by) or directory target without extension
        partition_by = kwargs.get("partition_by")
        if partition_by is not None or (suffix == "" and not p.suffix):
            eager = self._df.collect() if self.is_lazy else self._df
            eager.write_parquet(norm_target, **kwargs)
            return self

        if suffix in (".parquet", ".pq"):
            if self.is_lazy:
                try:
                    self._df.sink_parquet(norm_target, **kwargs)
                    return self
                except Exception:
                    self._df.collect().write_parquet(norm_target, **kwargs)
                    return self
            self._df.write_parquet(norm_target, **kwargs)
            return self

        elif suffix in (".csv", ".tsv", ".txt"):
            if suffix == ".tsv" and "separator" not in kwargs and "sep" not in kwargs:
                kwargs["separator"] = "\t"
            if "sep" in kwargs and "separator" not in kwargs:
                kwargs["separator"] = kwargs.pop("sep")
            if self.is_lazy:
                try:
                    self._df.sink_csv(norm_target, **kwargs)
                    return self
                except Exception:
                    self._df.collect().write_csv(norm_target, **kwargs)
                    return self
            self._df.write_csv(norm_target, **kwargs)
            return self

        elif suffix in (".ipc", ".arrow", ".feather"):
            if self.is_lazy:
                try:
                    self._df.sink_ipc(norm_target, **kwargs)
                    return self
                except Exception:
                    self._df.collect().write_ipc(norm_target, **kwargs)
                    return self
            self._df.write_ipc(norm_target, **kwargs)
            return self

        elif suffix in (".ndjson", ".jsonl"):
            if self.is_lazy:
                try:
                    self._df.sink_ndjson(norm_target, **kwargs)
                    return self
                except Exception:
                    self._df.collect().write_ndjson(norm_target, **kwargs)
                    return self
            self._df.write_ndjson(norm_target, **kwargs)
            return self

        elif suffix == ".json":
            eager = self.collect() if self.is_lazy else self
            eager._df.write_json(norm_target, **kwargs)
            return self

        elif suffix in (".xlsx", ".xls"):
            opts = dict(kwargs)
            opts.setdefault("index", False)
            self._to_pandas_internal().to_excel(norm_target, **opts)
            return self

        else:
            from pytae.readers import write_dataframe
            write_dataframe(self, p, **kwargs)
            return self

    def write(self, target: Any, **kwargs: Any) -> Any:
        """Retired alias for universal .to(target, **kwargs)."""
        raise ValueError(
            "write(): '.write()' is retired in favor of canonical '.to()'. "
            "In line with 'one and only one obvious way', use df.to(target)."
        )


    def plot(self, *args: Any, **kwargs: Any) -> Any:
        """Create visualizations using Pytae Plotter."""
        return _plot_impl(self._to_pandas_internal(), *args, **kwargs)


class GroupedDataFrame:
    """A lazy grouped container backed by a Polars DataFrame or LazyFrame and grouping key columns."""

    def __init__(
        self,
        df: Any,
        by_cols: list[str],
        orig_col_map: dict[str, Any] | None = None,
        orig_index: Any = None,
        _last_sort_cols: list[str] | None = None,
        _last_sort_desc: list[bool] | None = None,
    ) -> None:
        self._df = df
        self._by = by_cols
        self._orig_col_map = orig_col_map or {}
        self._orig_index = orig_index
        self._last_sort_cols = _last_sort_cols
        self._last_sort_desc = _last_sort_desc

    @property
    def pt(self) -> GroupedDataFrame:
        """Allow fluid chaining whether or not .pt is repeated."""
        return self

    @property
    def attrs(self) -> dict[str, Any]:
        return {"_pt_by": tuple(self._by)}

    def by(self, *cols: Any) -> GroupedDataFrame:
        """Overwrite grouping with new keys."""
        return DataFrame(
            self._df,
            orig_col_map=self._orig_col_map,
            _last_sort_cols=self._last_sort_cols,
            _last_sort_desc=self._last_sort_desc,
        ).by(*cols)


    def __len__(self) -> int:
        if isinstance(self._df, pl.LazyFrame):
            return self._df.select(pl.len()).collect().item()
        return len(self._df)

    def __getitem__(self, item: Any) -> Any:
        df = DataFrame(
            self._df,
            orig_col_map=self._orig_col_map,
            _last_sort_cols=self._last_sort_cols,
            _last_sort_desc=self._last_sort_desc,
        )
        df._orig_index = self._orig_index
        res = df[item]
        if isinstance(res, DataFrame):
            res_cols = set(res.columns)
            valid_by = [c for c in self._by if c in res_cols]
            if valid_by:
                return GroupedDataFrame(
                    res._df,
                    by_cols=valid_by,
                    orig_col_map=res._orig_col_map,
                    orig_index=res._orig_index,
                    _last_sort_cols=res._last_sort_cols,
                    _last_sort_desc=res._last_sort_desc,
                )
        return res

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name in _PURGED_DATAFRAME_METHODS:
            raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")
        df = DataFrame(
            self._df,
            orig_col_map=self._orig_col_map,
            _last_sort_cols=self._last_sort_cols,
            _last_sort_desc=self._last_sort_desc,
        )
        df._orig_index = self._orig_index
        attr = getattr(df, name)
        if callable(attr):

            def wrapper(*args: Any, **kwargs: Any) -> Any:
                res = attr(*args, **kwargs)
                if isinstance(res, DataFrame):
                    res_cols = set(res.columns)
                    valid_by = [c for c in self._by if c in res_cols]
                    if valid_by:
                        return GroupedDataFrame(
                            res._df,
                            by_cols=valid_by,
                            orig_col_map=res._orig_col_map,
                            orig_index=res._orig_index,
                            _last_sort_cols=res._last_sort_cols,
                            _last_sort_desc=res._last_sort_desc,
                        )
                    return res
                return res

            return wrapper
        return attr

    def arrange(self, *specs: str, na_last: bool = True) -> GroupedDataFrame:
        """Sort rows within groups or across groups while preserving grouping context."""
        spec_str = ",".join(specs)
        cols, asc = _extract_arrange_specs((spec_str,), available_cols=set(_df_columns(self._df)))
        descending = [not a for a in asc]
        by_desc = [descending[cols.index(c)] if c in cols else False for c in self._by]
        rest_cols = [c for c in cols if c not in self._by]
        rest_desc = [descending[cols.index(c)] for c in rest_cols]
        all_cols = self._by + rest_cols
        all_desc = by_desc + rest_desc
        sorted_df = self._df.sort(all_cols, descending=all_desc, nulls_last=na_last)
        return GroupedDataFrame(
            sorted_df,
            by_cols=self._by,
            orig_col_map=self._orig_col_map,
            orig_index=self._orig_index,
            _last_sort_cols=cols,
            _last_sort_desc=descending,
        )

    def outliers(
        self,
        *cols: Any,
        method: str = "iqr",
        threshold: float | None = None,
        k: float | None = None,
        drop: bool = False,
        which: str = "any",
    ) -> DataFrame:
        """Filter to statistical outlier rows computed within established groups."""
        thresh = k if threshold is None else threshold
        for c in cols:
            if isinstance(c, (list, tuple, set)):
                raise TypeError(
                    f"outliers() takes column names as positional arguments, e.g. outliers('a', 'b'). "
                    f"Lists are not accepted, got {type(c).__name__}."
                )
        cols_list = [str(c) for c in cols] if cols else None
        res_df = outliers_polars(
            self._df,
            cols=cols_list,
            method=method,
            threshold=thresh,
            drop=drop,
            which=which,
            by_cols=self._by,
        )
        return DataFrame(res_df, orig_col_map=self._orig_col_map)

    def mutate(self, *specs: Any, **kwargs: Any) -> DataFrame:
        """Calculate windowed mutations across the established groups."""
        if "by" in kwargs or "_by" in kwargs:
            raise TypeError(
                "df.pt.mutate() does not accept 'by'. Set grouping beforehand using pt.by(df, 'col') or df.pt.by('col')."
            )

        if not specs and not kwargs:
            raise ValueError(
                'mutate() expects at least one column specification (kwargs or string expressions), e.g. "col = expr"'
            )

        dropna = kwargs.pop("dropna", False)

        import inspect

        _here = inspect.currentframe()
        caller_frame = None if _here is None else _here.f_back
        del _here
        while caller_frame is not None:
            name = caller_frame.f_globals.get("__name__") or ""
            if name != "pytae" and not name.startswith("pytae."):
                break
            caller_frame = caller_frame.f_back
        frame_vars: dict[str, Any] = {}
        if caller_frame is not None:
            frame_vars.update(caller_frame.f_globals)
            frame_vars.update(caller_frame.f_locals)
        del caller_frame

        params = kwargs.pop("_params", None)
        if params is None and "params" in kwargs and isinstance(kwargs["params"], dict):
            params = kwargs.pop("params")

        merged_params = dict(frame_vars)
        if params:
            merged_params.update(params)

        steps: list[tuple[str, Any]] = []
        current_spec: dict[str, Any] = {}

        for s in specs:
            if isinstance(s, str):
                entries = _parse_mutate_spec_entries(s)
                for k, v, _ in entries:
                    current_spec[k] = v
            elif isinstance(s, dict):
                for k, v in s.items():
                    current_spec[str(k)] = v
            elif callable(s):
                raise TypeError(
                    "mutate() expects callables as keyword arguments with the column name, "
                    "e.g. df.pt.mutate(new_col=lambda d: d['x'] * 2)"
                )
            else:
                raise TypeError(f"mutate() received unexpected positional argument of type {type(s).__name__}.")

        for k, v in kwargs.items():
            if callable(v):
                if current_spec:
                    steps.append(("spec", current_spec))
                    current_spec = {}
                steps.append(("callable", (k, v)))
            else:
                current_spec[k] = v

        if current_spec:
            steps.append(("spec", current_spec))

        res = DataFrame(self._df, orig_col_map=self._orig_col_map)
        res._orig_index = self._orig_index

        for step_type, step_data in steps:
            if step_type == "spec":
                res_df = (
                    mutate_polars(res._df, step_data, by=self._by, params=merged_params, dropna=dropna)
                    if step_data
                    else res._df
                )
                res = DataFrame(res_df, orig_col_map=res._orig_col_map)
                res._orig_index = self._orig_index
            elif step_type == "callable":
                col_name, fn = step_data
                pdf = res._to_pandas_internal()
                pieces = []
                for _, group in pdf.groupby(self._by, sort=False, dropna=dropna):
                    import pandas as pd

                    part_res = fn(group)
                    if isinstance(part_res, pd.Series):
                        pieces.append(part_res)
                    elif hasattr(part_res, "__iter__") and not isinstance(part_res, (str, bytes)):
                        pieces.append(pd.Series(list(part_res), index=group.index))
                    else:
                        pieces.append(pd.Series([part_res] * len(group), index=group.index))
                import pandas as pd

                full_col = pd.concat(pieces).reindex(pdf.index)
                new_map = dict(res._orig_col_map)
                new_map[col_name] = col_name
                res = DataFrame(res._df.with_columns(pl.Series(col_name, full_col.to_numpy())), orig_col_map=new_map)
                res._orig_index = self._orig_index

        return res

    def agg(self, *specs: Any, a: Any = None, dropna: bool = False, **kwargs: Any) -> DataFrame:
        """Aggregate numeric columns or compute metrics grouped by the established keys."""
        if "by" in kwargs or "_by" in kwargs:
            raise TypeError(
                "df.pt.agg() does not accept 'by'. Set grouping beforehand using pt.by(df, 'col') or df.pt.by('col')."
            )
        return DataFrame(agg_polars(self._df, *specs, by=self._by, a=a, dropna=dropna, **kwargs))

    def count(self, *cols: Any, sort: bool = True, name: str = "n") -> DataFrame:
        """Count occurrences per group for the established grouping keys, optionally partitioned by additional columns."""
        if cols and isinstance(cols[0], bool) and len(cols) == 1:
            sort = cols[0]
            cols = ()
        for c in cols:
            if isinstance(c, (list, tuple, set)):
                raise TypeError(
                    f"count() takes column names as positional arguments, e.g. count('a', 'b'). "
                    f"Lists are not accepted, got {type(c).__name__}."
                )
        resolved_cols = self._by + [str(c) for c in cols if str(c) not in self._by]
        return DataFrame(count_polars(self._df, cols=resolved_cols, sort=sort, name=name))

    def rename(self, *args: Any, columns: dict[str, str] | None = None, **kwargs: Any) -> GroupedDataFrame:
        """Rename columns using string mapping, dict, or keyword arguments, preserving grouping keys."""
        df_wrapper = DataFrame(self._df, orig_col_map=self._orig_col_map)
        df_wrapper._orig_index = self._orig_index
        renamed = df_wrapper.rename(*args, columns=columns, **kwargs)
        mapping: dict[str, str] = {}
        from pytae._parsing import parse_rename_spec

        for arg in args:
            if isinstance(arg, dict):
                mapping.update({str(k): str(v) for k, v in arg.items()})
            elif isinstance(arg, str):
                mapping.update(parse_rename_spec(arg))
        if columns:
            mapping.update({str(k): str(v) for k, v in columns.items()})
        if kwargs:
            mapping.update({str(k): str(v) for k, v in kwargs.items()})
        updated_by = [mapping.get(c, c) for c in self._by]
        return GroupedDataFrame(
            renamed._df,
            by_cols=updated_by,
            orig_col_map=renamed._orig_col_map,
            orig_index=renamed._orig_index,
            _last_sort_cols=renamed._last_sort_cols,
            _last_sort_desc=renamed._last_sort_desc,
        )

    def sql(self, query: str) -> DataFrame:
        """Execute a SQL query against this DataFrame."""
        return DataFrame(sql_polars(self._df, query))

    def dropna(
        self,
        *cols: Any,
        subset: Any = None,
        how: str | None = None,
        nans: Any = None,
        drop_nans: Any = None,
        **kwargs: Any,
    ) -> GroupedDataFrame:
        """Drop rows containing missing values (Arrow null), preserving grouping."""
        if nans is not None or drop_nans is not None or "nans" in kwargs or "drop_nans" in kwargs:
            raise ValueError(
                "dropna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly. Use dropna() without 'nans'."
            )
        raw_target = (
            [subset]
            if isinstance(subset, str)
            else (list(subset) if subset is not None else (list(cols) if cols else None))
        )
        resolved: list[str] | None = None
        if raw_target is not None:
            resolved = []
            for c in raw_target:
                if isinstance(c, str) and "," in c:
                    resolved.extend([part.strip() for part in c.split(",") if part.strip()])
                else:
                    resolved.append(str(c).strip())
            avail = set(self.columns)
            missing = [c for c in resolved if c not in avail]
            if missing:
                raise KeyError(f"dropna: column(s) {missing} not found in DataFrame{_format_column_hint(missing, avail)}")
        res_df = dropna_polars(self._df, cols=resolved, how=how)
        return GroupedDataFrame(
            res_df,
            by_cols=self._by,
            orig_col_map=self._orig_col_map,
            orig_index=self._orig_index,
            _last_sort_cols=self._last_sort_cols,
            _last_sort_desc=self._last_sort_desc,
        )

    def complete(
        self,
        *cols: str,
        fill: Any = None,
        **domains: Any,
    ) -> DataFrame:
        """Turn implicit missing combinations into explicit rows within each group."""
        return DataFrame(complete_polars(self._df, *cols, fill=fill, by=self._by, **domains))

    def fillna(
        self,
        value: Any = None,
        *cols: Any,
        subset: Any = None,
        nans: Any = None,
        **kwargs: Any,
    ) -> GroupedDataFrame:
        """Fill missing values (Arrow null), preserving grouping."""
        if nans is not None or "nans" in kwargs or "fill_nans" in kwargs or "drop_nans" in kwargs:
            raise ValueError(
                "fillna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly. Use fillna() without 'nans'."
            )
        raw_target = (
            [subset]
            if isinstance(subset, str)
            else (list(subset) if subset is not None else (list(cols) if cols else None))
        )
        resolved: list[str] | None = None
        if raw_target is not None:
            resolved = []
            for c in raw_target:
                if isinstance(c, str) and "," in c:
                    resolved.extend([part.strip() for part in c.split(",") if part.strip()])
                else:
                    resolved.append(str(c).strip())
            avail = set(self.columns)
            missing = [c for c in resolved if c not in avail]
            if missing:
                raise KeyError(f"fillna: column(s) {missing} not found in DataFrame{_format_column_hint(missing, avail)}")
        res_df = fillna_polars(self._df, value, *(resolved or ()), subset=None, **kwargs)
        return GroupedDataFrame(
            res_df,
            by_cols=self._by,
            orig_col_map=self._orig_col_map,
            orig_index=self._orig_index,
            _last_sort_cols=self._last_sort_cols,
            _last_sort_desc=self._last_sort_desc,
        )

    def fill_nan(self, *args: Any, **kwargs: Any) -> GroupedDataFrame:
        """Retired method."""
        raise ValueError("'fill_nan' is retired. Pytae normalizes all missing and non-finite values to null uniformly. Use 'fillna()' instead.")

    def fill_null(self, *args: Any, **kwargs: Any) -> GroupedDataFrame:
        """Retired method."""
        raise ValueError("'fill_null' is retired in favor of canonical 'fillna()'.")

    def head(
        self,
        n: int | str | None = None,
        *,
        prop: float | None = None,
        with_ties: bool = False,
    ) -> DataFrame:
        """Select top n rows or proportion per group, returning an ungrouped DataFrame."""
        from pytae.cli_parsing import SliceSpec, parse_head_limit

        if isinstance(n, str):
            spec = parse_head_limit(n, flag_name="head")
            n = spec.n
            if prop is None:
                prop = spec.prop
            if not with_ties:
                with_ties = spec.with_ties
        elif isinstance(n, float):
            if prop is None and 0 < n <= 1:
                prop = n
                n = None
        elif isinstance(n, SliceSpec):
            prop = n.prop
            with_ties = n.with_ties
            n = n.n
        elif n is None and prop is None:
            n = 5
        return DataFrame(
            slice_head_polars(
                self._df,
                n=n,
                prop=prop,
                with_ties=with_ties,
                by=self._by,
                sort_cols=self._last_sort_cols,
                sort_desc=self._last_sort_desc,
            ),
            orig_col_map=self._orig_col_map,
        )

    def tail(
        self,
        n: int | str | None = None,
        *,
        prop: float | None = None,
        with_ties: bool = False,
    ) -> DataFrame:
        """Select bottom n rows or proportion per group, returning an ungrouped DataFrame."""
        from pytae.cli_parsing import SliceSpec, parse_head_limit

        if isinstance(n, str):
            spec = parse_head_limit(n, flag_name="tail")
            n = spec.n
            if prop is None:
                prop = spec.prop
            if not with_ties:
                with_ties = spec.with_ties
        elif isinstance(n, float):
            if prop is None and 0 < n <= 1:
                prop = n
                n = None
        elif isinstance(n, SliceSpec):
            prop = n.prop
            with_ties = n.with_ties
            n = n.n
        elif n is None and prop is None:
            n = 5
        return DataFrame(
            slice_tail_polars(
                self._df,
                n=n,
                prop=prop,
                with_ties=with_ties,
                by=self._by,
                sort_cols=self._last_sort_cols,
                sort_desc=self._last_sort_desc,
            ),
            orig_col_map=self._orig_col_map,
        )


    def sample(
        self,
        n: int | None = None,
        frac: float | None = None,
        *,
        fraction: float | None = None,
        prop: float | None = None,
        seed: int | None = None,
        random_state: int | None = None,
        with_replacement: bool = False,
        replace: bool = False,
        shuffle: bool = False,
    ) -> DataFrame:
        """Sample rows from each group established by pt.by()."""
        effective_frac = frac if frac is not None else (fraction if fraction is not None else prop)
        effective_seed = seed if seed is not None else random_state
        effective_replace = with_replacement or replace
        n_val = 5 if n is None and effective_frac is None else n

        eager_df = _ensure_eager(self._df)
        parts = []
        for _, sub_df in eager_df.group_by(self._by):
            if effective_frac is not None:
                parts.append(
                    sub_df.sample(
                        fraction=effective_frac,
                        with_replacement=effective_replace,
                        shuffle=shuffle,
                        seed=effective_seed,
                    )
                )
            else:
                sample_n = min(n_val, len(sub_df)) if not effective_replace else n_val
                parts.append(
                    sub_df.sample(
                        n=sample_n,
                        with_replacement=effective_replace,
                        shuffle=shuffle,
                        seed=effective_seed,
                    )
                    if sample_n > 0
                    else sub_df.head(0)
                )
        res = pl.concat(parts) if parts else eager_df.head(0)
        return DataFrame(res, orig_col_map=self._orig_col_map)

    def write(self, *args: Any, **kwargs: Any) -> Any:
        raise ValueError(
            "write(): '.write()' is retired in favor of canonical '.to()'. "
            "In line with 'one and only one obvious way', use df.to(target)."
        )

    def __repr__(self) -> str:
        return f"<GroupedDataFrame by={self._by}>\n{self._df}"

    def _repr_html_(self) -> str:
        return f"<p><strong>Grouped by:</strong> {', '.join(self._by)}</p>{self._df._repr_html_()}"


def _plot_impl(pdf: Any, *args: Any, **kwargs: Any) -> Any:
    """Shared Plotter bridge implementation delegating to pytae.plotting.create_plot."""
    try:
        from pytae.plotting import create_plot
    except ImportError as exc:
        raise ImportError("plot() requires matplotlib. Install with: pip install 'pytae[plot]'") from exc

    return create_plot(pdf, *args, **kwargs)


# -----------------------------------------------------------------------------
# Pandas Testing Interop Hook (registered lazily when pandas is imported)
# -----------------------------------------------------------------------------
_pandas_interop_registered = False


def _register_pandas_interop() -> None:
    """Register pytae interop shims on pandas (assert_frame_equal, pd.melt) once pandas is loaded."""
    global _pandas_interop_registered
    if _pandas_interop_registered:
        return
    import sys

    pd = sys.modules.get("pandas")
    if pd is None:
        return
    try:
        import pandas._testing.asserters as _asserters

        _orig_assert_frame_equal = _asserters.assert_frame_equal

        def _pt_assert_frame_equal(left: Any, right: Any, *args: Any, **kwargs: Any) -> Any:
            if hasattr(left, "_to_pandas_internal"):
                left = left._to_pandas_internal()
            elif hasattr(left, "to_pandas"):
                left = left.to_pandas()
            if hasattr(right, "_to_pandas_internal"):
                right = right._to_pandas_internal()
            elif hasattr(right, "to_pandas"):
                right = right.to_pandas()
            return _orig_assert_frame_equal(left, right, *args, **kwargs)

        _asserters.assert_frame_equal = _pt_assert_frame_equal
        import pandas.testing as _pd_testing

        _pd_testing.assert_frame_equal = _pt_assert_frame_equal

        _orig_pd_melt = getattr(pd, "melt", None)
        if _orig_pd_melt is not None:

            def _compat_pd_melt(frame: Any, *args: Any, **kwargs: Any) -> Any:
                if hasattr(frame, "_to_pandas_internal") and not isinstance(frame, pd.DataFrame):
                    frame = frame._to_pandas_internal()
                elif hasattr(frame, "to_pandas") and not isinstance(frame, pd.DataFrame):
                    frame = frame.to_pandas()
                return _orig_pd_melt(frame, *args, **kwargs)

            pd.melt = _compat_pd_melt
            import pandas.core.reshape.melt as _prm

            _prm.melt = _compat_pd_melt
        _pandas_interop_registered = True
    except Exception:
        pass
