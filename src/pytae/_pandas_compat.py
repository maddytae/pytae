"""Lazy Pandas compatibility helpers to avoid eager `import pandas` at startup."""

from __future__ import annotations

import sys
from typing import Any


def import_pandas() -> Any:
    """Import and return the ``pandas`` module on demand."""
    import pandas as pd

    return pd


def is_pandas_df(obj: Any) -> bool:
    """Return True if *obj* is a ``pandas.DataFrame`` without importing pandas."""
    pd = sys.modules.get("pandas")
    if pd is None:
        return False
    return isinstance(obj, pd.DataFrame)


def is_pandas_series(obj: Any) -> bool:
    """Return True if *obj* is a ``pandas.Series`` without importing pandas."""
    pd = sys.modules.get("pandas")
    if pd is None:
        return False
    return isinstance(obj, pd.Series)


def is_pandas_obj(obj: Any) -> bool:
    """Return True if *obj* is a ``pandas.DataFrame`` or ``pandas.Series`` without importing pandas."""
    pd = sys.modules.get("pandas")
    if pd is None:
        return False
    return isinstance(obj, (pd.DataFrame, pd.Series))


class LazyPandasProxy:
    """Lightweight proxy that imports ``pandas`` only upon first attribute access.

    Use ``is_pandas_df()`` / ``is_pandas_series()`` for ``isinstance`` checks so
    type checks never trigger an eager import.
    """

    def __getattr__(self, name: str) -> Any:
        pd = import_pandas()
        return getattr(pd, name)


lazy_pd = LazyPandasProxy()
