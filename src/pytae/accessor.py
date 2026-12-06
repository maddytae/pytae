"""DataFrame accessor `df.pt` registered on both Polars and Pandas DataFrames.

Allows entering Pytae's fluent grammar directly:
    df.pt.filter("amount > 0").by("region").mutate(prev="shift(amount, 1)").arrange("amount desc")
"""

from __future__ import annotations

import importlib.abc
import sys
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

import polars as pl

from pytae.dataframe import DataFrame, GroupedDataFrame, _plot_impl

if TYPE_CHECKING:
    import pandas as pd


class _BasePtAccessor:
    """Shared base accessor forwarding Pytae's fluent grammar to `pytae.DataFrame`."""

    def __init__(self, obj: Any) -> None:
        self._obj = obj

    def filter(self, *conditions: Any, params: dict[str, Any] | None = None, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).filter(*conditions, params=params, **kwargs)

    def assert_(self, *conditions: Any, params: dict[str, Any] | None = None, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).assert_(*conditions, params=params, **kwargs)

    def explode(self, *cols: Any) -> DataFrame:
        return DataFrame(self._obj).explode(*cols)

    def select(self, *names: Any, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).select(*names, **kwargs)

    def arrange(self, *specs: str, na_last: bool = True) -> DataFrame:
        return DataFrame(self._obj).arrange(*specs, na_last=na_last)

    def distinct(self, *cols: Any, keep: str = "first") -> DataFrame:
        return DataFrame(self._obj).distinct(*cols, keep=keep)

    def dups(self, *cols: Any) -> DataFrame:
        return DataFrame(self._obj).dups(*cols)

    def outliers(self, *cols: Any, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).outliers(*cols, **kwargs)

    def count(self, *cols: Any, sort: bool = True, name: str = "n") -> DataFrame:
        return DataFrame(self._obj).count(*cols, sort=sort, name=name)

    def dropna(self, *cols: Any, subset: Any = None, how: str | None = None, nans: Any = None, drop_nans: Any = None, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).dropna(*cols, subset=subset, how=how, nans=nans, drop_nans=drop_nans, **kwargs)

    def fillna(self, value: Any = None, *cols: Any, subset: Any = None, nans: Any = None, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).fillna(value, *cols, subset=subset, nans=nans, **kwargs)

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
        return DataFrame(self._obj).diff(other, on=on, tol=tol, rtol=rtol, schema=schema, as_df=as_df)

    def head(
        self,
        n: int | str | None = None,
        *,
        prop: float | None = None,
        with_ties: bool = False,
    ) -> DataFrame:
        return DataFrame(self._obj).head(n=n, prop=prop, with_ties=with_ties)

    def tail(
        self,
        n: int | str | None = None,
        *,
        prop: float | None = None,
        with_ties: bool = False,
    ) -> DataFrame:
        return DataFrame(self._obj).tail(n=n, prop=prop, with_ties=with_ties)


    def sample(
        self,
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
        return DataFrame(self._obj).sample(
            n=n,
            frac=frac,
            fraction=fraction,
            seed=seed,
            random_state=random_state,
            with_replacement=with_replacement,
            replace=replace,
            shuffle=shuffle,
        )

    def by(self, *cols: Any) -> GroupedDataFrame:
        return DataFrame(self._obj).by(*cols)

    def mutate(self, *specs: Any, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).mutate(*specs, **kwargs)

    def rename(self, *args: Any, columns: dict[str, str] | None = None, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).rename(*args, columns=columns, **kwargs)

    def sql(self, query: str) -> DataFrame:
        return DataFrame(self._obj).sql(query)

    def schema_df(self) -> DataFrame:
        return DataFrame(self._obj).schema_df()

    def agg(self, *specs: Any, a: Any = None, dropna: bool = False, **kwargs: Any) -> DataFrame:
        if "by" in kwargs or "_by" in kwargs:
            raise TypeError(
                "df.pt.agg() does not accept 'by'. Set grouping beforehand using pt.by(df, 'col') or df.pt.by('col')."
            )
        return DataFrame(self._obj).agg(*specs, a=a, dropna=dropna, **kwargs)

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
        return DataFrame(self._obj).pivot(r=r, c=c, v=v, a=a, dropna=dropna, f_v=f_v, **kwargs)

    def long(
        self,
        cols: str | Sequence[str] | None = None,
        id_vars: str | Sequence[str] | None = None,
        c: str = "variable",
        v: str = "value",
        r: str | Sequence[str] | None = None,
    ) -> DataFrame:
        return DataFrame(self._obj).long(cols=cols, id_vars=id_vars, c=c, v=v, r=r)

    def complete(self, *cols: str, fill: Any = None, **domains: Any) -> DataFrame:
        return DataFrame(self._obj).complete(*cols, fill=fill, **domains)

    def wide(
        self,
        r: str | Sequence[str] | None = None,
        c: str = "variable",
        v: str = "value",
        **kwargs: Any,
    ) -> DataFrame:
        return DataFrame(self._obj).wide(r=r, c=c, v=v, **kwargs)

    def clean_columns(self, **opts: Any) -> DataFrame:
        return DataFrame(self._obj).clean_columns(**opts)

    def mask(self, spec: Any = None, *args: Any, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).mask(spec, *args, **kwargs)

    def unmask(self, cols: Any = None, *args: Any, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).unmask(cols, *args, **kwargs)

    def alias(self, spec: Any = None, *args: Any, **kwargs: Any) -> DataFrame:
        return DataFrame(self._obj).alias(spec, *args, **kwargs)

    def cols(self, ascending: bool | None = True) -> list[str]:
        return DataFrame(self._obj).cols(ascending=ascending)

    def glimpse(self, width: int | None = None) -> Any:
        from pytae.other_utilities import format_glimpse

        print(format_glimpse(self._obj, width=width))
        return self._obj

    def freq(self, col: str | None = None, dropna: bool = False, width: int = 20) -> DataFrame:
        return DataFrame(self._obj).freq(col=col, dropna=dropna, width=width)

    def hist(self, col: str | None = None, bins: int = 10, width: int = 20) -> DataFrame:
        return DataFrame(self._obj).hist(col=col, bins=bins, width=width)

    def bar(
        self,
        cat: str | None = None,
        val: str | None = None,
        *,
        limit: tuple[float, float] | list[float] | None = None,
        pct: bool = False,
        width: int = 20,
    ) -> DataFrame:
        return DataFrame(self._obj).bar(cat=cat, val=val, limit=limit, pct=pct, width=width)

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
        return DataFrame(self._obj).scatter(x=x, y=y, width=width, height=height, limit_x=limit_x, limit_y=limit_y)

    def corr(
        self,
        target: str | None = None,
        *,
        cols: list[str] | None = None,
        pairs: bool = False,
        method: str = "pearson",
    ) -> DataFrame:
        return DataFrame(self._obj).corr(target=target, cols=cols, pairs=pairs, method=method)

    def pipe(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return DataFrame(self._obj).pipe(func, *args, **kwargs)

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
        **kwargs: Any,
    ) -> DataFrame:
        return DataFrame(self._obj).join(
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

    def concat(
        self,
        *others: Any,
        how: str = "vertical",
        axis: int | str | None = None,
        **kwargs: Any,
    ) -> DataFrame:
        return DataFrame(self._obj).concat(*others, how=how, axis=axis, **kwargs)

    def to(self, target: Any, **kwargs: Any) -> Any:
        return DataFrame(self._obj).to(target, **kwargs)

    def write(self, target: Any, **kwargs: Any) -> Any:
        raise ValueError(
            "write(): '.pt.write()' is retired in favor of canonical '.pt.to()'. "
            "In line with 'one and only one obvious way', use s.pt.to(target)."
        )

    def plot(self, *args: Any, **kwargs: Any) -> Any:
        return _plot_impl(self._obj, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(DataFrame(self._obj), name)


@pl.api.register_dataframe_namespace("pt")
@pl.api.register_lazyframe_namespace("pt")
class PolarsPtAccessor(_BasePtAccessor):
    """Polars DataFrame and LazyFrame accessor entering Pytae's fluent data manipulation pipeline."""

    pass


class PandasPtAccessor(_BasePtAccessor):
    """Pandas DataFrame accessor providing a seamless zero-friction bridge into Pytae's Polars engine."""

    def safe_reset_index(self) -> pd.DataFrame:
        from pytae.other_utilities import safe_reset_index

        return safe_reset_index(self._obj)


_pandas_accessor_registered = False


def register_pandas_accessor() -> None:
    """Register ``df.pt`` on ``pandas.DataFrame`` (idempotent, requires pandas already imported)."""
    global _pandas_accessor_registered
    if _pandas_accessor_registered:
        return
    pd = sys.modules.get("pandas")
    if pd is None:
        return
    try:
        pd.api.extensions.register_dataframe_accessor("pt")(PandasPtAccessor)
        from pytae.dataframe import _register_pandas_interop

        _register_pandas_interop()
        _pandas_accessor_registered = True
    except Exception:
        pass


class _PandasPostImportLoader(importlib.abc.Loader):
    """Wrapper loader that registers PandasPtAccessor immediately after pandas finishes loading."""

    def __init__(self, wrapped: Any) -> None:
        self._wrapped = wrapped

    def create_module(self, spec: Any) -> Any:
        if hasattr(self._wrapped, "create_module"):
            return self._wrapped.create_module(spec)
        return None

    def exec_module(self, module: Any) -> None:
        self._wrapped.exec_module(module)
        register_pandas_accessor()


class _PandasAccessorImportHook(importlib.abc.MetaPathFinder):
    """Zero-overhead import hook that registers ``df.pt`` if the user imports pandas after pytae."""

    def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
        if fullname != "pandas":
            return None
        # Remove self immediately to avoid recursion and leave zero ongoing overhead
        try:
            sys.meta_path.remove(self)
        except ValueError:
            pass
        for finder in list(sys.meta_path):
            if hasattr(finder, "find_spec"):
                spec = finder.find_spec(fullname, path, target)
                if spec is not None and spec.loader is not None and hasattr(spec.loader, "exec_module"):
                    spec.loader = _PandasPostImportLoader(spec.loader)
                    return spec
        return None


if "pandas" in sys.modules:
    register_pandas_accessor()
else:
    sys.meta_path.insert(0, _PandasAccessorImportHook())
