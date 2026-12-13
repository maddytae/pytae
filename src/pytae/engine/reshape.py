"""Polars aggregation, pivoting, wide/long reshaping, and panel completion ops."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, cast

import polars as pl

from pytae._text import format_column_hint as _format_column_hint
from pytae._text import unquote_name as _unquote_name
from pytae.engine.core import _df_columns, _df_schema, _ensure_eager


def _polars_agg_expr(col: pl.Expr, func: str) -> pl.Expr:
    fn = func.lower()
    if fn == "sum":
        return col.sum()
    elif fn in ("mean", "avg"):
        return col.mean()
    elif fn in ("median",):
        return col.median()
    elif fn == "min":
        return col.min()
    elif fn == "max":
        return col.max()
    elif fn == "std":
        return col.std()
    elif fn == "var":
        return col.var()
    elif fn in ("len", "size", "n"):
        return pl.len().cast(pl.Int64)
    elif fn == "count":
        return col.count().cast(pl.Int64)
    elif fn == "first":
        return col.first()
    elif fn == "last":
        return col.last()
    elif fn in ("n_unique", "nunique"):
        return col.n_unique()
    else:
        raise ValueError(f"pivot_polars: unsupported aggregation function '{func}'")


def pivot_polars(
    df: pl.DataFrame,
    r: str | Sequence[str] | None = None,
    c: str | Sequence[str] | None = None,
    v: Any = None,
    a: str | None = None,
    dropna: bool = False,
    f_v: Any = None,
    _func_name: str = "pivot_polars",
    **kwargs: Any,
) -> pl.DataFrame:
    """Pivot a Polars DataFrame matching pytae's pivot semantics across all 4 geometric configurations."""
    if kwargs:
        raise TypeError(
            f"{_func_name}() got unexpected keyword argument(s): {list(kwargs.keys())}; only r, c, v, a, dropna, f_v are accepted"
        )

    df = _ensure_eager(df)

    all_cols = list(df.columns)

    def _norm(spec: Any) -> list[str]:
        if spec is None:
            return []
        if isinstance(spec, str):
            from pytae._text import tokenize as _tok

            return [
                _unquote_name(item.strip())
                for item in _tok(spec, ",", keep_quotes=True, track_brackets=True)
                if item.strip()
            ]
        if isinstance(spec, (list, tuple, set)):
            return [_unquote_name(item) if isinstance(item, str) else item for item in spec]
        return [str(spec)]

    r_cols = _norm(r)
    c_cols = _norm(c)

    if c_cols:
        for c_col in c_cols:
            if c_col in df.columns:
                vals = df[c_col].to_list()
                str_vals = ["nan" if x is None or (isinstance(x, float) and str(x) == "nan") else str(x) for x in vals]
                if len(set(vals)) != len(set(str_vals)):
                    raise ValueError("Pivoting would result in column headers that contain duplicate names")

    for col in r_cols:
        if col not in df.columns:
            import difflib

            close = difflib.get_close_matches(str(col), [str(x) for x in all_cols], n=1)
            hint = f" (did you mean '{close[0]}'?)" if close else ""
            raise KeyError(f"pivot(): r (rows) column '{col}' not found in DataFrame{hint}")

    for col in c_cols:
        if col not in df.columns:
            import difflib

            close = difflib.get_close_matches(str(col), [str(x) for x in all_cols], n=1)
            hint = f" (did you mean '{close[0]}'?)" if close else ""
            raise KeyError(f"pivot(): c (cols) column '{col}' not found in DataFrame{hint}")

    dim_counts: dict[str, int] = {}
    for col in r_cols + c_cols:
        dim_counts[col] = dim_counts.get(col, 0) + 1
    dups = [col for col, count in dim_counts.items() if count > 1]
    if dups:
        raise ValueError(f"pivot(): column(s) {dups} cannot appear multiple times in grouping dimensions (r/c)")

    from pytae._parsing import parse_pivot_metrics

    metrics = parse_pivot_metrics(v, a=a, df_cols=all_cols)
    if not metrics:
        raise ValueError("pivot(): value column 'v' is required (e.g. v='Sales')")

    for m in metrics:
        if m.src_col is not None and m.src_col not in df.columns:
            import difflib

            close = difflib.get_close_matches(str(m.src_col), [str(x) for x in all_cols], n=1)
            hint = f" (did you mean '{close[0]}'?)" if close else ""
            raise KeyError(f"pivot(): value column '{m.src_col}' not found in DataFrame{hint}")

    overlap = [
        m.src_col
        for m in metrics
        if m.src_col is not None and ((r_cols and m.src_col in r_cols) or (c_cols and m.src_col in c_cols))
    ]
    if overlap:
        if all(m.aggfunc in ("size", "len") for m in metrics if m.src_col in overlap):
            raise ValueError(
                f"pivot(): value column(s) {overlap} cannot also be in grouping dimensions (r/c). "
                "For row counts (a='count'), omit 'v' or specify a non-grouping column."
            )
        else:
            raise ValueError(f"pivot(): value column(s) {overlap} cannot also be in grouping dimensions (r/c)")

    out_names = [m.out_name for m in metrics]
    if len(out_names) != len(set(out_names)):
        v_dups = [name for name in dict.fromkeys(out_names) if out_names.count(name) > 1]
        raise ValueError(f"pivot(): value column(s) {v_dups} cannot appear multiple times in 'v'")

    if r_cols and not c_cols:
        for m in metrics:
            if m.out_name in r_cols:
                if m.aggfunc in ("size", "len"):
                    raise ValueError(
                        f"pivot(): count column name '{m.out_name}' collides with row grouping column. "
                        "For row counts (a='count'), omit 'v' or specify a non-colliding column name."
                    )
                else:
                    raise ValueError(
                        f"pivot(): resulting column header '{m.out_name}' collides with row grouping column."
                    )

    def _clean_null_col(r_df: pl.DataFrame) -> pl.DataFrame:
        if "null" in r_df.columns:
            return r_df.rename({"null": "nan"})
        return r_df

    work_df = df
    if dropna:
        dim_cols = r_cols + c_cols
        if dim_cols:
            work_df = work_df.drop_nulls(subset=dim_cols)

    if r_cols and c_cols:
        pivot_on = c_cols
        if len(c_cols) > 1:
            col_exprs = [pl.col(col).cast(pl.String) for col in c_cols]
            work_df = work_df.with_columns(pl.concat_str(col_exprs, separator="_").alias("__pt_c_key__"))
            pivot_on = ["__pt_c_key__"]

        need_prefix = len(metrics) > 1
        pivoted_dfs: list[pl.DataFrame] = []

        for m in metrics:
            prefix = m.out_name if need_prefix else None

            if m.src_col is None:
                m_df = work_df.with_columns(pl.lit(1).alias("__pt_n__"))
                val_col = "__pt_n__"
                agg_fn = "len"
            else:
                m_df = work_df
                val_col = m.src_col
                agg_fn = "len" if m.aggfunc in ("size", "len") else m.aggfunc

            native_aggs = ("min", "max", "first", "last", "mean", "median")
            if agg_fn in native_aggs:
                piv_m = m_df.pivot(
                    on=pivot_on[0] if len(pivot_on) == 1 else pivot_on,
                    index=r_cols,
                    values=val_col,
                    aggregate_function=cast(Any, agg_fn),
                    sort_columns=True,
                )
            else:
                grouped = m_df.group_by([*r_cols, *pivot_on]).agg(
                    _polars_agg_expr(pl.col(val_col), agg_fn).alias(val_col)
                )
                piv_m = grouped.pivot(
                    on=pivot_on[0] if len(pivot_on) == 1 else pivot_on,
                    index=r_cols,
                    values=val_col,
                    aggregate_function="first",
                    sort_columns=True,
                )

            data_cols = [c for c in piv_m.columns if c not in r_cols]
            if prefix:
                piv_m = piv_m.rename({c: f"{prefix}_{c}" for c in data_cols})
                data_cols = [f"{prefix}_{c}" for c in data_cols]

            if f_v is not None and not (isinstance(f_v, float) and str(f_v) == "nan"):
                piv_m = piv_m.with_columns([pl.col(c).fill_null(f_v) for c in data_cols])
            elif agg_fn in ("len", "count", "size") and f_v is None:
                piv_m = piv_m.with_columns([pl.col(c).fill_null(0) for c in data_cols])

            if agg_fn in ("len", "count", "size"):
                piv_m = piv_m.with_columns([pl.col(c).cast(pl.Int64) for c in data_cols])

            pivoted_dfs.append(piv_m)

        res = pivoted_dfs[0]
        for next_df in pivoted_dfs[1:]:
            res = res.join(next_df, on=r_cols, how="full", coalesce=True)

        res = res.sort(r_cols)
        return _clean_null_col(res)

    elif r_cols:
        exprs: list[pl.Expr] = []
        for m in metrics:
            if m.src_col is None or m.aggfunc in ("size", "len", "n"):
                expr = pl.len().cast(pl.Int64).alias(m.out_name)
            else:
                expr = _polars_agg_expr(pl.col(m.src_col), m.aggfunc).alias(m.out_name)
            exprs.append(expr)

        res = work_df.group_by(r_cols).agg(exprs).sort(r_cols)
        if f_v is not None and not (isinstance(f_v, float) and str(f_v) == "nan"):
            res = res.fill_null(f_v)
        return _clean_null_col(res)

    elif c_cols:
        pivot_on = c_cols
        if len(c_cols) > 1:
            col_exprs = [pl.col(col).cast(pl.String) for col in c_cols]
            work_df = work_df.with_columns(pl.concat_str(col_exprs, separator="_").alias("__pt_c_key__"))
            pivot_on = ["__pt_c_key__"]

        need_prefix = len(metrics) > 1
        if len(metrics) == 1:
            m = metrics[0]
            prefix = None

            if m.src_col is None:
                m_df = work_df.with_columns([pl.lit(1).alias("__pt_n__"), pl.lit(1).alias("__dummy__")])
                val_col = "__pt_n__"
                agg_fn = "len"
            else:
                m_df = work_df.with_columns(pl.lit(1).alias("__dummy__"))
                val_col = m.src_col
                agg_fn = "len" if m.aggfunc in ("size", "len") else m.aggfunc

            native_aggs = ("min", "max", "first", "last", "mean", "median")
            if agg_fn in native_aggs:
                piv_m = m_df.pivot(
                    on=pivot_on[0] if len(pivot_on) == 1 else pivot_on,
                    index="__dummy__",
                    values=val_col,
                    aggregate_function=cast(Any, agg_fn),
                    sort_columns=True,
                ).drop("__dummy__")
            else:
                grouped = m_df.group_by(["__dummy__", *pivot_on]).agg(
                    _polars_agg_expr(pl.col(val_col), agg_fn).alias(val_col)
                )
                piv_m = grouped.pivot(
                    on=pivot_on[0] if len(pivot_on) == 1 else pivot_on,
                    index="__dummy__",
                    values=val_col,
                    aggregate_function="first",
                    sort_columns=True,
                ).drop("__dummy__")

            data_cols = list(piv_m.columns)
            if prefix:
                piv_m = piv_m.rename({c: f"{prefix}_{c}" for c in data_cols})
                data_cols = [f"{prefix}_{c}" for c in data_cols]

            if f_v is not None and not (isinstance(f_v, float) and str(f_v) == "nan"):
                piv_m = piv_m.with_columns([pl.col(c).fill_null(f_v) for c in data_cols])
            elif agg_fn in ("len", "count", "size") and f_v is None:
                piv_m = piv_m.with_columns([pl.col(c).fill_null(0) for c in data_cols])

            if agg_fn in ("len", "count", "size"):
                piv_m = piv_m.with_columns([pl.col(c).cast(pl.Int64) for c in data_cols])

            return _clean_null_col(piv_m)
        else:
            rows: list[pl.DataFrame] = []
            for m in metrics:
                if m.src_col is None:
                    m_df = work_df.with_columns([pl.lit(1).alias("__pt_n__"), pl.lit(m.out_name).alias("metric")])
                    val_col = "__pt_n__"
                    agg_fn = "len"
                else:
                    m_df = work_df.with_columns(pl.lit(m.out_name).alias("metric"))
                    val_col = m.src_col
                    agg_fn = "len" if m.aggfunc in ("size", "len") else m.aggfunc

                native_aggs = ("min", "max", "first", "last", "mean", "median")
                if agg_fn in native_aggs:
                    piv_m = m_df.pivot(
                        on=pivot_on[0] if len(pivot_on) == 1 else pivot_on,
                        index="metric",
                        values=val_col,
                        aggregate_function=cast(Any, agg_fn),
                        sort_columns=True,
                    )
                else:
                    grouped = m_df.group_by(["metric", *pivot_on]).agg(
                        _polars_agg_expr(pl.col(val_col), agg_fn).alias(val_col)
                    )
                    piv_m = grouped.pivot(
                        on=pivot_on[0] if len(pivot_on) == 1 else pivot_on,
                        index="metric",
                        values=val_col,
                        aggregate_function="first",
                        sort_columns=True,
                    )
                rows.append(piv_m)

            res = pl.concat(rows, how="vertical_relaxed")
            data_cols = [c for c in res.columns if c != "metric"]
            if f_v is not None and not (isinstance(f_v, float) and str(f_v) == "nan"):
                res = res.with_columns([pl.col(c).fill_null(f_v) for c in data_cols])
            return _clean_null_col(res)

    else:
        exprs = []
        for m in metrics:
            if m.src_col is None or m.aggfunc in ("size", "len", "n"):
                expr = pl.len().cast(pl.Int64).alias(m.out_name)
            else:
                expr = _polars_agg_expr(pl.col(m.src_col), m.aggfunc).alias(m.out_name)
            exprs.append(expr)

        res = work_df.select(exprs)
        if f_v is not None and not (isinstance(f_v, float) and str(f_v) == "nan"):
            res = res.fill_null(f_v)
        return _clean_null_col(res)


def long_polars(
    df: pl.DataFrame,
    cols: str | Sequence[str] | None = None,
    id_vars: str | Sequence[str] | None = None,
    c: str = "variable",
    v: str = "value",
    r: str | Sequence[str] | None = None,
    **kwargs: Any,
) -> pl.DataFrame:
    """Unpivot a Polars DataFrame from wide to long format."""
    if kwargs:
        raise TypeError(f"long_polars() got unexpected keyword argument(s): {list(kwargs.keys())}")
    if r is not None:
        if id_vars is not None:
            raise ValueError("long(): cannot specify both 'r' and 'id_vars'")
        id_vars = r

    all_cols = _df_columns(df)

    def _norm_spec(spec: str | Sequence[str] | None, param_name: str) -> list[str] | None:
        if spec is None:
            return None
        if isinstance(spec, str):
            from pytae._text import tokenize as _tok

            items = [
                _unquote_name(item.strip())
                for item in _tok(spec, ",", keep_quotes=True, track_brackets=True)
                if item.strip()
            ]
        elif isinstance(spec, (list, tuple, set)):
            items = [_unquote_name(item) if isinstance(item, str) else item for item in spec]
        else:
            raise TypeError(f"{param_name} must be a column name or sequence of names, got {type(spec).__name__}")
        for item in items:
            if item not in all_cols:
                import difflib

                close = difflib.get_close_matches(str(item), [str(col) for col in all_cols], n=1)
                hint = f" (did you mean '{close[0]}'?)" if close else ""
                raise KeyError(f"long(): {param_name} column '{item}' not found in DataFrame{hint}")
        return items

    melt_cols = _norm_spec(cols, "cols")
    keep_ids = _norm_spec(id_vars, "id_vars")

    if melt_cols is not None and keep_ids is not None:
        overlap = set(melt_cols).intersection(keep_ids)
        if overlap:
            raise ValueError(f"long(): column(s) {sorted(overlap)} cannot appear in both 'cols' and 'id_vars'")

    if melt_cols is not None:
        if keep_ids is None:
            keep_ids = [col for col in all_cols if col not in melt_cols]
    elif keep_ids is not None:
        melt_cols = [col for col in all_cols if col not in keep_ids]
        if not melt_cols:
            raise ValueError("long(): no columns left to melt after keeping id_vars")
    else:
        schema = _df_schema(df)
        numeric_cols = [col for col, dtype in schema.items() if dtype.is_numeric()]
        if not numeric_cols:
            raise ValueError(
                "long(): no numeric columns to melt. "
                "Specify columns to melt via cols= (e.g. df.pt.long(cols=['q1', 'q2'])) "
                "or id_vars= (e.g. df.pt.long(id_vars=['id']))."
            )
        melt_cols = numeric_cols
        keep_ids = [col for col in all_cols if col not in melt_cols]

    if c == v:
        raise ValueError(
            f"long(): output variable column 'c' ({c!r}) and value column 'v' ({v!r}) cannot have the same name"
        )
    if c in keep_ids:
        raise ValueError(f"long(): output variable column 'c' ({c!r}) collides with kept id column(s)")
    if v in keep_ids:
        raise ValueError(f"long(): output value column 'v' ({v!r}) collides with kept id column(s)")
    if v in melt_cols:
        raise ValueError(f"long(): output value column 'v' ({v!r}) collides with melted column(s)")

    return df.unpivot(on=melt_cols, index=keep_ids, variable_name=c, value_name=v)


def wide_polars(
    df: Any,
    r: str | Sequence[str] | None = None,
    c: str = "variable",
    v: str = "value",
    **kwargs: Any,
) -> pl.DataFrame:
    """Reshape a long Polars DataFrame into wide format (1-to-1 pivot)."""
    df = _ensure_eager(df)
    for bad_arg in ("a", "agg", "aggfunc", "dropna"):
        if bad_arg in kwargs:
            raise ValueError(
                f"wide() does not support '{bad_arg}'. wide() is strictly for 1-to-1 reshaping "
                "without aggregation. Use pt.pivot() / -pivot for multi-dimensional aggregation."
            )

    if kwargs:
        raise TypeError(f"wide() got unexpected keyword argument(s): {list(kwargs.keys())}; only r, c, v are accepted")

    c = _unquote_name(c)
    if v is None:
        raise ValueError(
            "wide(): value column 'v' cannot be None. Specify the column to spread via v= (e.g. v='value')."
        )
    v = _unquote_name(v)
    if c == v:
        raise ValueError(f"wide(): 'c' and 'v' cannot be the same column ('{c}')")
    if c not in df.columns:
        raise KeyError(f"wide(): columns 'c' column '{c}' not found in DataFrame{_format_column_hint(c, df.columns)}")
    if v not in df.columns:
        raise KeyError(f"wide(): values 'v' column '{v}' not found in DataFrame{_format_column_hint(v, df.columns)}")

    if r is not None:
        if isinstance(r, str):
            from pytae._text import tokenize as _tok

            r_cols = [
                _unquote_name(col.strip()) for col in _tok(r, ",", keep_quotes=True, track_brackets=True) if col.strip()
            ]
        else:
            r_cols = [_unquote_name(col) if isinstance(col, str) else col for col in r]
        for col in r_cols:
            if col not in df.columns:
                raise KeyError(f"wide(): row 'r' column '{col}' not found in DataFrame{_format_column_hint(col, df.columns)}")
        if c in r_cols:
            raise ValueError(f"wide(): column 'c' ('{c}') cannot also be in row 'r' columns")
        if v is not None and v in r_cols:
            raise ValueError(f"wide(): column 'v' ('{v}') cannot also be in row 'r' columns")
    else:
        r_cols = [col for col in df.columns if col not in [c, v]]

    distinct_c_vals = set(str(x) for x in df[c].unique().to_list())
    colliding = [col for col in r_cols if str(col) in distinct_c_vals]
    if colliding:
        raise ValueError(
            f"Resetting index failed: index level name(s) {colliding} collide with existing column name(s). "
            "Rename the column or index before resetting."
        )

    if not r_cols:
        if df[c].n_unique() != len(df):
            raise ValueError(
                f"wide() encountered duplicate entries for row 'r' [] and column '{c}'. "
                "wide() is strictly for 1-to-1 reshaping without aggregation. "
                "Use pt.pivot() / -pivot to summarize or aggregate duplicate entries."
            )
        dummy_col = "_wide_synth_idx_"
        while dummy_col in df.columns:
            dummy_col += "_"
        df_with_idx = df.with_columns(pl.lit(0).alias(dummy_col))
        try:
            return df_with_idx.pivot(
                on=c,
                index=dummy_col,
                values=v,
                sort_columns=True,
            ).drop(dummy_col)
        except Exception as exc:
            raise ValueError(
                f"wide() encountered duplicate entries for row 'r' [] and column '{c}'. "
                "wide() is strictly for 1-to-1 reshaping without aggregation. "
                "Use pt.pivot() / -pivot to summarize or aggregate duplicate entries."
            ) from exc

    try:
        res = df.pivot(
            on=c,
            index=r_cols,
            values=v,
            sort_columns=True,
        )
        if r_cols:
            res = res.sort(r_cols)
        return res
    except Exception as exc:
        raise ValueError(
            f"wide() encountered duplicate entries for row 'r' {r_cols} and column '{c}'. "
            "wide() is strictly for 1-to-1 reshaping without aggregation. "
            "Use pt.pivot() / -pivot to summarize or aggregate duplicate entries."
        ) from exc


def agg_polars(
    df: Any,
    *specs: Any,
    by: list[str] | Sequence[str] | None = None,
    a: Any = None,
    dropna: bool = False,
    **kwargs: Any,
) -> Any:
    """Aggregate a Polars DataFrame or LazyFrame by group or across the whole table."""
    if "by" in kwargs or "_by" in kwargs:
        raise TypeError(
            "agg() does not accept 'by'. Set grouping beforehand using pt.by(df, 'col') or df.pt.by('col')."
        )

    if isinstance(a, dict):
        raise TypeError("agg() no longer accepts dictionaries. Use kwargs (col='sum') or strings.")
    for s in specs:
        if isinstance(s, dict):
            raise TypeError("agg() no longer accepts dictionaries. Use kwargs (col='sum') or strings.")

    if a is not None and specs:
        raise TypeError("agg(): multiple values for aggregation spec: both positional args and 'a' were provided")

    by_cols: list[str] = list(by) if by else []
    work_df = df
    if by_cols and dropna:
        work_df = work_df.drop_nulls(subset=by_cols)

    exprs: list[pl.Expr] = []
    output_names: list[str] = []

    def _add_expr(e: pl.Expr, name: str) -> None:
        if name in by_cols:
            raise ValueError(f"agg(): output column name '{name}' collides with group column '{name}'")
        if name in output_names:
            raise ValueError(f"agg(): output column name '{name}' is duplicated in aggregation specification")
        output_names.append(name)
        exprs.append(e.alias(name))

    active_kwargs: dict[str, Any] = {}
    remaining_specs: list[Any] = []

    raw_items = list(specs)
    if a is not None:
        if specs:
            raise TypeError("agg(): multiple values for aggregation spec: both positional args and 'a' were provided")
        raw_items = [a] if not isinstance(a, (list, tuple)) else list(a)

    for item in raw_items:
        if isinstance(item, str) and ("=" in item or ":" in item):
            from pytae.cli_parsing import parse_agg

            parsed = parse_agg(item)
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    if k in active_kwargs:
                        raise ValueError(f"agg(): output column name '{k}' is duplicated in aggregation specification")
                    active_kwargs[k] = v
            else:
                remaining_specs.append(item)
        else:
            remaining_specs.append(item)

    if kwargs:
        for k, v in kwargs.items():
            if k in active_kwargs:
                raise ValueError(f"agg(): output column name '{k}' is duplicated in aggregation specification")
            active_kwargs[k] = v

    if "__dropna__" in active_kwargs:
        dropna = active_kwargs.pop("__dropna__")
        if by_cols and dropna:
            work_df = work_df.drop_nulls(subset=by_cols)
    if "dropna" in active_kwargs:
        dropna = active_kwargs.pop("dropna")
        if by_cols and dropna:
            work_df = work_df.drop_nulls(subset=by_cols)

    if active_kwargs and remaining_specs and specs:
        raise ValueError("agg(): cannot mix whole-frame aggregation with keyword arguments")

    if active_kwargs:
        for out_name, val in active_kwargs.items():
            clean_out = _unquote_name(out_name)
            val_str = val.strip() if isinstance(val, str) else ""
            val_norm = re.sub(r"\(\s*\)$", "", val_str).lower() if val_str else ""

            if isinstance(val, str) and ":" in val:
                src, fn_str = val.split(":", 1)
                src = _unquote_name(src.strip())
                fn_name = fn_str.strip()
                raise ValueError(
                    f"agg(): '{val}' syntax is retired in favor of canonical '{fn_name}({src})'. "
                    f"In line with 'one and only one obvious way', use '{fn_name}({src})' instead (e.g. {clean_out}='{fn_name}({src})')."
                )
            elif isinstance(val, str):
                fn_call_m = re.match(r"^(\w+)\(([^)]*)\)$", val.strip())
                if fn_call_m:
                    fn_name = fn_call_m.group(1).strip().lower()
                    inner_arg = fn_call_m.group(2).strip()
                    if not inner_arg:
                        if fn_name in ("n", "count", "size", "len"):
                            if "n" in by_cols and clean_out == "n":
                                raise ValueError("agg(): count 'n' collides with group column 'n'")
                            _add_expr(pl.len().cast(pl.Int64), clean_out)
                        else:
                            _add_expr(_polars_agg_expr(pl.col(clean_out), fn_name), clean_out)
                    else:
                        src = _unquote_name(inner_arg)
                        _add_expr(_polars_agg_expr(pl.col(src), fn_name), clean_out)
                else:
                    if val_norm in ("n", "count", "size", "len") or val in (["n"], ["count"], ("n",), ("count",)):
                        if "n" in by_cols and clean_out == "n":
                            raise ValueError("agg(): count 'n' collides with group column 'n'")
                        _add_expr(pl.len().cast(pl.Int64), clean_out)
                    else:
                        fn_list = [f.strip() for f in val.split(",") if f.strip()]
                        if len(fn_list) > 1:
                            example_aliases = ", ".join(f"{clean_out}_{f}='{f}({clean_out})'" for f in fn_list)
                            raise ValueError(
                                f"agg(): multiple aggregation functions in '{clean_out}={val}' cannot be applied without explicit aliases. "
                                "Pytae prohibits creating column names on the fly. "
                                f"Use explicit aliases: {example_aliases}"
                            )
                        _add_expr(_polars_agg_expr(pl.col(clean_out), fn_list[0]), clean_out)
            elif isinstance(val, (list, tuple)):
                fn_list = list(val)
                if len(fn_list) > 1:
                    example_aliases = ", ".join(f"{clean_out}_{f}='{f}({clean_out})'" for f in fn_list)
                    raise ValueError(
                        f"agg(): list of aggregation functions in '{clean_out}={val}' cannot be applied without explicit aliases. "
                        "Pytae prohibits creating column names on the fly. "
                        f"Use explicit aliases: {example_aliases}"
                    )
                _add_expr(_polars_agg_expr(pl.col(clean_out), fn_list[0]), clean_out)
            else:
                raise ValueError(f"agg(): unsupported kwargs specification {clean_out}={val!r}")
    else:
        items_to_process = remaining_specs if remaining_specs else ["sum"]
        flat_fns: list[str] = []
        for item in items_to_process:
            if isinstance(item, (list, tuple)):
                for sub in item:
                    sub_str = str(sub).strip()
                    sub_norm = re.sub(r"\(\s*\)$", "", sub_str).strip()
                    if "," in sub_norm:
                        flat_fns.extend([p.strip() for p in sub_norm.split(",") if p.strip()])
                    else:
                        flat_fns.append(sub_norm)
            elif isinstance(item, str):
                item_norm = re.sub(r"\(\s*\)$", "", item).strip()
                if "," in item_norm:
                    flat_fns.extend([p.strip() for p in item_norm.split(",") if p.strip()])
                else:
                    flat_fns.append(item_norm)
            else:
                flat_fns.append(str(item).strip())

        known_aggs = {
            "sum",
            "mean",
            "median",
            "min",
            "max",
            "std",
            "var",
            "first",
            "last",
            "n",
            "count",
            "size",
            "nunique",
            "n_unique",
        }
        for fn in flat_fns:
            if fn not in known_aggs:
                raise ValueError(f"agg(): unsupported aggregation function or invalid syntax '{fn}'")

        unique_fns = list(dict.fromkeys(flat_fns))
        has_n = any(f in ("n", "count", "size") for f in unique_fns)
        rem_fns = [f for f in unique_fns if f not in ("n", "count", "size")]
        num_cols = [c for c, dt in _df_schema(work_df).items() if dt.is_numeric() and c not in by_cols]

        if len(rem_fns) > 1:
            raise ValueError(
                f"agg(): multiple metric functions ({', '.join(repr(f) for f in rem_fns)}) cannot be applied across columns without explicit aliases. "
                "Pytae prohibits creating column names on the fly (e.g. '{col}_{fn}'). "
                "Use Paradigm 2 with explicit aliases instead: e.g. .agg(n='count()', avg_col='mean(col)', sum_col='sum(col)')"
            )

        if has_n and "n" in num_cols:
            raise ValueError(
                "agg(): cannot compute 'n' (row count) because the input already has a numeric column named 'n'"
            )
        if has_n and "n" in by_cols:
            raise ValueError("agg(): count 'n' collides with group column 'n'")

        if has_n:
            _add_expr(pl.len().cast(pl.Int64), "n")

        for c in num_cols:
            for fn in rem_fns:
                _add_expr(_polars_agg_expr(pl.col(c), fn), c)

    if not exprs:
        raise ValueError("agg(): no aggregation expressions could be constructed")

    if by_cols:
        res = work_df.group_by(by_cols).agg(exprs).sort(by_cols, nulls_last=True)
    else:
        res = work_df.select(exprs)
    return res


def complete_polars(
    frame: pl.DataFrame | pl.LazyFrame,
    *cols: str,
    fill: Any = None,
    by: Sequence[str] | None = None,
    **domains: Any,
) -> pl.DataFrame:
    """Turn implicit missing combinations into explicit rows via a Cartesian grid left-join.

    Parameters
    ----------
    frame : pl.DataFrame | pl.LazyFrame
        Input table.
    *cols : str
        Column names whose observed unique non-null values form the completion grid.
        Supports comma-separated strings (e.g. ``"bank, quarter"``).
    fill : Any, optional
        Value(s) to fill ONLY in newly created missing-combination rows (pre-existing nulls
        in ``frame`` are preserved). Pass a ``dict`` (e.g. ``{"ecl": 0}``) or a scalar
        (e.g. ``0``) to fill compatible non-key columns. Defaults to ``None`` (leave null).
    by : Sequence[str] | None, optional
        Grouping columns for per-group / nested completion.
    **domains : Any
        Explicit domain overrides for specific columns, e.g.
        ``stage=["Stage 1", "Stage 2", "Stage 3"]``, ``year=range(2020, 2026)``,
        or ``quarter=full_df["quarter"]``. Preserves explicit list order.
    """
    df = frame.collect() if isinstance(frame, pl.LazyFrame) else frame
    orig_cols = list(df.columns)
    col_set = set(orig_cols)

    pos_cols: list[str] = []
    for c in cols:
        if isinstance(c, str) and "," in c:
            pos_cols.extend([part.strip() for part in c.split(",") if part.strip()])
        else:
            pos_cols.append(str(c).strip())

    by_cols = list(by) if by else []
    for bc in by_cols:
        if bc not in col_set:
            raise KeyError(f"complete(): group column '{bc}' not found in DataFrame{_format_column_hint(bc, list(col_set))}")

    key_specs: list[tuple[str, Any]] = []
    seen: set[str] = set()
    for c in pos_cols:
        if c not in col_set:
            raise KeyError(f"complete(): column '{c}' not found in DataFrame{_format_column_hint(c, list(col_set))}")
        if c in domains:
            raise ValueError(f"complete(): column '{c}' specified both positionally and as a domain keyword")
        if c not in seen:
            seen.add(c)
            key_specs.append((c, None))

    for c, vals in domains.items():
        if c not in col_set:
            raise KeyError(f"complete(): column '{c}' not found in DataFrame{_format_column_hint(c, list(col_set))}")
        if c not in seen:
            seen.add(c)
            key_specs.append((c, vals))

    if not key_specs:
        raise ValueError("complete(): at least one column must be specified")

    if isinstance(fill, Mapping):
        for fc in fill:
            if fc not in col_set:
                raise KeyError(f"complete(): fill column '{fc}' not found in DataFrame{_format_column_hint(fc, list(col_set))}")

    if df.is_empty() and all(vals is None for _, vals in key_specs):
        return df

    def _to_domain_series(sub_df: pl.DataFrame, col: str, explicit: Any) -> pl.Series:
        target_dtype = df.schema[col]
        if explicit is not None:
            if isinstance(explicit, pl.Series):
                raw_vals = explicit.drop_nulls().to_list()
            elif hasattr(explicit, "to_list") and not isinstance(explicit, (str, bytes)):
                # pandas Series / Index / numpy array
                raw_vals = [v for v in explicit.to_list() if v is not None and v == v]
            elif isinstance(explicit, (str, bytes)):
                raw_vals = [explicit]
            else:
                raw_vals = [v for v in explicit if v is not None and v == v]
            # Preserve exact user-specified order while deduplicating
            deduped = list(dict.fromkeys(raw_vals))
            if not deduped:
                return pl.Series(col, [], dtype=target_dtype)
            s = pl.Series(col, deduped)
            if s.dtype != target_dtype:
                try:
                    s = s.cast(target_dtype)
                except Exception:
                    s = s.cast(target_dtype, strict=False)
            return s
        return sub_df[col].drop_nulls().unique(maintain_order=True).sort()

    key_cols = [c for c, _ in key_specs]
    protected_cols = set(key_cols) | set(by_cols)

    def _complete_one(sub_df: pl.DataFrame, fixed_by_vals: dict[str, Any] | None = None) -> pl.DataFrame:
        grid: pl.DataFrame | None = None
        for col, explicit in key_specs:
            s = _to_domain_series(sub_df, col, explicit)
            part_df = pl.DataFrame({col: s})
            grid = part_df if grid is None else grid.join(part_df, how="cross")

        assert grid is not None
        if fixed_by_vals:
            for bc, bval in fixed_by_vals.items():
                if bc not in grid.columns:
                    grid = grid.with_columns(pl.lit(bval).cast(df.schema[bc]).alias(bc))
            join_keys = [c for c in [*by_cols, *key_cols] if c in grid.columns]
            # Deduplicate join_keys preserving order
            join_keys = list(dict.fromkeys(join_keys))
        else:
            join_keys = key_cols

        marker = "_pytae_complete_existing_"
        while marker in col_set:
            marker += "_"

        marked = sub_df.with_columns(pl.lit(True).alias(marker))
        joined = grid.join(marked, on=join_keys, how="left")

        if fill is not None:
            fill_exprs: list[pl.Expr] = []
            if isinstance(fill, Mapping):
                for fc, fval in fill.items():
                    fill_exprs.append(
                        pl.when(pl.col(marker).is_null())
                        .then(pl.lit(fval).cast(df.schema[fc], strict=False))
                        .otherwise(pl.col(fc))
                        .alias(fc)
                    )
            else:
                for col_name in orig_cols:
                    if col_name in protected_cols:
                        continue
                    dt = df.schema[col_name]
                    is_compat = (
                        (isinstance(fill, bool) and dt == pl.Boolean)
                        or (isinstance(fill, (int, float)) and not isinstance(fill, bool) and dt.is_numeric())
                        or (isinstance(fill, str) and dt in (pl.Utf8, pl.String))
                    )
                    if is_compat:
                        fill_exprs.append(
                            pl.when(pl.col(marker).is_null())
                            .then(pl.lit(fill).cast(dt, strict=False))
                            .otherwise(pl.col(col_name))
                            .alias(col_name)
                        )
            if fill_exprs:
                joined = joined.with_columns(fill_exprs)

        return joined.drop(marker).select(orig_cols)

    if by_cols:
        if df.is_empty():
            return df
        parts = df.partition_by(by_cols, maintain_order=True)
        completed_parts: list[pl.DataFrame] = []
        for part in parts:
            fixed = {bc: part[bc][0] for bc in by_cols}
            completed_parts.append(_complete_one(part, fixed_by_vals=fixed))
        return pl.concat(completed_parts, how="vertical")

    return _complete_one(df)
