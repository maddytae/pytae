"""Core Polars frame unwrapping, schema inspection, and conversion helpers."""

from __future__ import annotations

from typing import Any

import polars as pl


def _unwrap_frame(df: Any) -> Any:
    """Unwrap inner frame from pytae DataFrame or wrapper objects."""
    if hasattr(df, "_df") and not isinstance(df, (pl.DataFrame, pl.LazyFrame)):
        return df._df
    return df


def _df_columns(df: Any) -> list[str]:
    """Return column names of any frame (LazyFrame, DataFrame, or wrapper) without materializing rows."""
    df = _unwrap_frame(df)
    if isinstance(df, pl.LazyFrame):
        return df.collect_schema().names()
    if hasattr(df, "columns"):
        cols = df.columns
        return list(cols() if callable(cols) else cols)
    return list(_df_schema(df).names())


def _df_schema(df: Any) -> pl.Schema:
    """Return the Polars schema of any frame (LazyFrame, DataFrame, or wrapper) without materializing rows."""
    df = _unwrap_frame(df)
    if isinstance(df, pl.LazyFrame):
        return df.collect_schema()
    if hasattr(df, "schema") and isinstance(df.schema, pl.Schema):
        return df.schema
    import pandas as pd

    if isinstance(df, pd.DataFrame):
        return pl.from_pandas(df.head(0)).schema
    return pl.DataFrame(df).schema


def _ensure_eager(df: Any) -> Any:
    """Ensure a Polars LazyFrame or pytae Lazy wrapper is materialized as an eager DataFrame."""
    if hasattr(df, "_df") and not isinstance(df, (pl.DataFrame, pl.LazyFrame)):
        inner = df._df
        if isinstance(inner, pl.LazyFrame):
            return inner.collect()
        return inner
    if isinstance(df, pl.LazyFrame):
        return df.collect()
    return df


def _to_polars_frame(obj: Any) -> pl.DataFrame | pl.LazyFrame:
    """Convert any tabular input (Pytae DataFrame, Pandas DataFrame, Polars DataFrame/LazyFrame, dict) to Polars."""
    if isinstance(obj, (pl.DataFrame, pl.LazyFrame)):
        return obj
    if hasattr(obj, "_to_polars_internal"):
        return obj._to_polars_internal()
    if hasattr(obj, "_df") and isinstance(obj._df, (pl.DataFrame, pl.LazyFrame)):
        return obj._df
    if hasattr(obj, "to_polars"):
        return obj.to_polars()
    if hasattr(obj, "to_pandas"):
        import pandas as pd

        return pl.from_pandas(obj.to_pandas())
    try:
        import pandas as pd

        if isinstance(obj, pd.DataFrame):
            return pl.from_pandas(obj)
    except Exception:
        pass
    return pl.DataFrame(obj)
