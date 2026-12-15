"""Polars filtering, selection, sorting, slicing, deduplication, NA, and column hygiene ops."""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Sequence
from typing import Any, Literal

import polars as pl

from pytae._parsing import BinaryOp, FilterNode, NotOp, Predicate, _extract_arrange_specs, _rewrite_col_refs
from pytae._text import _ColRef
from pytae._text import format_column_hint as _format_column_hint
from pytae._text import unquote_name as _unquote_name
from pytae.engine.core import _df_columns, _df_schema, _ensure_eager
from pytae.engine.expr import _ast_to_polars_expr
from pytae.select import resolve_select_columns


def _cond_to_polars_expr(col: str, cond: Any, schema: pl.Schema | None = None) -> pl.Expr:
    """Convert a pytae filter condition tuple/value into a Polars Expression."""
    is_expr_or_lit = any(sym in col for sym in (".", "(", "+", "-", "*", "/", "%", " ")) or col.replace("-", "").isdigit()
    if schema is not None and col not in schema and is_expr_or_lit:
        cur_cols = set(schema.names())
        try:
            safe_expr, col_map = _rewrite_col_refs(col, cur_cols)
            parsed = ast.parse(safe_expr, mode="eval")
            col_expr = _ast_to_polars_expr(parsed, cur_cols, col_map, schema=schema)
            is_numeric = False
            is_string = False
            is_date = False
            is_datetime = False
        except Exception:
            col_expr = pl.col(col)
            is_numeric = False
            is_string = False
            is_date = False
            is_datetime = False
    else:
        col_expr = pl.col(col)
        is_numeric = schema is not None and col in schema and schema[col].is_numeric()
        is_string = schema is not None and col in schema and schema[col] in (pl.String, pl.Utf8)
        is_date = schema is not None and col in schema and schema[col] == pl.Date
        is_datetime = (
            schema is not None
            and col in schema
            and (schema[col] == pl.Datetime or getattr(schema[col], "base_type", None) == pl.Datetime)
        )

    def _coerce_val(val: Any) -> Any:
        if is_numeric and isinstance(val, str):
            try:
                return int(val)
            except ValueError:
                try:
                    return float(val)
                except ValueError:
                    pass
        elif is_string and not isinstance(val, (str, bytes)):
            if val is not None:
                raise TypeError(
                    f"filter(): column '{col}' has String type, but received {type(val).__name__} {val!r}. "
                    f"String values must be enclosed in quotes (e.g. {col} = '{val}')."
                )
        elif is_date and isinstance(val, str):
            from datetime import datetime

            try:
                return datetime.fromisoformat(val).date()
            except ValueError:
                pass
        elif is_datetime and isinstance(val, str):
            from datetime import datetime

            try:
                return datetime.fromisoformat(val)
            except ValueError:
                pass
        return val

    col_disp = f"[{col}]" if " " in col else col

    if cond is None or (isinstance(cond, str) and cond.strip().lower() in ("none", "null")):
        raise ValueError(
            f"filter(): checking for null values in dictionaries via None is not supported. "
            f"In line with 'one and only one obvious way', use 'is_null()' instead: "
            f"filter('{col_disp}.is_null()') or filter({{{col!r}: 'is_null()'}})."
        )

    if isinstance(cond, float) and math.isnan(cond):
        raise ValueError(
            f"filter(): checking for NaN values in dictionaries via float('nan') is not supported. "
            f"In line with 'one and only one obvious way', use 'is_null()' instead: "
            f"filter('{col_disp}.is_null()') or filter({{{col!r}: 'is_null()'}})."
        )

    if isinstance(cond, list):
        coerced_list = [_coerce_val(v) for v in cond]
        return col_expr.is_in(coerced_list)

    if isinstance(cond, tuple):
        if len(cond) == 1:
            raise ValueError(
                f"filter(): 1-tuple pattern {cond!r} on column {col!r} is not supported. "
                f"In line with 'one and only one obvious way', use predicate expressions instead, "
                f"e.g. filter('{col}.is_not_null()') or filter('{col}.is_null()')."
            )
        op_clean = cond[0].strip() if isinstance(cond[0], str) else cond[0]
        # Option 1: ("between", lo, hi) or ("between", (lo, hi))
        if op_clean == "between":
            if len(cond) == 2 and isinstance(cond[1], (tuple, list)) and len(cond[1]) == 2:
                lo, hi = cond[1]
            elif len(cond) == 3:
                _, lo, hi = cond
            else:
                raise ValueError(
                    f"filter(): 'between' expects (lower, upper) bounds, e.g. ('between', 10, 20) or ('between', (10, 20)), got {cond!r}"
                )
            return col_expr.is_between(_coerce_val(lo), _coerce_val(hi))

        if len(cond) == 2 and op_clean in (
            "isna",
            "notna",
            "is_null",
            "is_not_null",
            "is_nan",
            "is_not_nan",
            "in",
            "not in",
            "startswith",
            "endswith",
            "starts_with",
            "ends_with",
            "contains",
            "regex",
            "==",
            "!=",
            ">",
            ">=",
            "<",
            "<=",
        ):
            op = op_clean
            val = cond[1]
            if op in ("isna", "is_null", "notna", "is_not_null"):
                suggested_pred = f"{col_disp}.is_not_null()" if "not" in op else f"{col_disp}.is_null()"
                suggested_dict = f"{{{col!r}: 'is_not_null()'}}" if "not" in op else f"{{{col!r}: 'is_null()'}}"
                raise ValueError(
                    f"filter(): {op} checks in dictionaries via {cond!r} are not supported. "
                    f"In line with 'one and only one obvious way', use 'is_null()' or 'is_not_null()': "
                    f"filter({suggested_pred!r}) or filter({suggested_dict})."
                )
            if op in ("is_nan", "is_not_nan"):
                suggested_pred = f"{col_disp}.is_not_null()" if "not" in op else f"{col_disp}.is_null()"
                suggested_dict = f"{{{col!r}: 'is_not_null()'}}" if "not" in op else f"{{{col!r}: 'is_null()'}}"
                raise ValueError(
                    f"filter(): '{op}' is retired in favor of canonical 'is_null()' / 'is_not_null()'. "
                    f"Pytae normalizes all missing and non-finite values to null uniformly. "
                    f"Use filter({suggested_pred!r}) or filter({suggested_dict})."
                )
            if op == "in":
                vals = [_coerce_val(v) for v in val] if isinstance(val, (list, tuple)) else val
                return col_expr.is_in(vals)
            if op == "not in":
                vals = [_coerce_val(v) for v in val] if isinstance(val, (list, tuple)) else val
                return ~col_expr.is_in(vals)
            if op in ("startswith", "endswith"):
                canonical = "starts_with" if op == "startswith" else "ends_with"
                raise ValueError(
                    f"filter(): '{op}' is retired in favor of canonical '{canonical}'. "
                    f"Use ('{canonical}', ...) instead."
                )
            if op == "starts_with":
                if isinstance(val, (list, tuple)):
                    for v in val:
                        _coerce_val(v)
                    if not val:
                        return pl.lit(False)
                    return pl.any_horizontal([col_expr.cast(pl.String).str.starts_with(str(v)) for v in val])
                _coerce_val(val)
                return col_expr.cast(pl.String).str.starts_with(str(val))
            if op == "ends_with":
                if isinstance(val, (list, tuple)):
                    for v in val:
                        _coerce_val(v)
                    if not val:
                        return pl.lit(False)
                    return pl.any_horizontal([col_expr.cast(pl.String).str.ends_with(str(v)) for v in val])
                _coerce_val(val)
                return col_expr.cast(pl.String).str.ends_with(str(val))
            if op == "contains":
                if isinstance(val, (list, tuple)):
                    for v in val:
                        _coerce_val(v)
                    if not val:
                        return pl.lit(False)
                    return pl.any_horizontal([col_expr.cast(pl.String).str.contains(str(v), literal=True) for v in val])
                _coerce_val(val)
                return col_expr.cast(pl.String).str.contains(str(val), literal=True)
            if op == "regex":
                if isinstance(val, (list, tuple)):
                    for v in val:
                        _coerce_val(v)
                    if not val:
                        return pl.lit(False)
                    return pl.any_horizontal([col_expr.cast(pl.String).str.contains(str(v)) for v in val])
                _coerce_val(val)
                return col_expr.cast(pl.String).str.contains(str(val))

            if isinstance(val, _ColRef):
                if schema is not None and val in schema:
                    rhs = pl.col(str(val))
                else:
                    import difflib

                    avail = list(schema.names()) if schema is not None else []
                    close = difflib.get_close_matches(str(val), avail, n=1)
                    hint = f" (did you mean '{close[0]}'?)" if close else ""
                    raise KeyError(
                        f"column '{val}' not found in DataFrame{hint}. "
                        f"if you intended a string literal, quote it like '{val}'"
                    )
                if op == "==":
                    return col_expr == rhs
                if op == "!=":
                    return col_expr != rhs
                if op == ">":
                    return col_expr > rhs
                if op == ">=":
                    return col_expr >= rhs
                if op == "<":
                    return col_expr < rhs
                if op == "<=":
                    return col_expr <= rhs
            elif isinstance(val, pl.Expr):
                if op == "==":
                    return col_expr == val
                if op == "!=":
                    return col_expr != val
                if op == ">":
                    return col_expr > val
                if op == ">=":
                    return col_expr >= val
                if op == "<":
                    return col_expr < val
                if op == "<=":
                    return col_expr <= val

            cval = _coerce_val(val)
            if op == "==":
                if cval is None or str(cval).lower() in ("none", "null"):
                    suggested_pred = f"{col_disp}.is_null()"
                    suggested_dict = f"{{{col!r}: 'is_null()'}}"
                    raise ValueError(
                        f"filter(): null checks in dictionaries via {cond!r} are not supported. "
                        f"In line with 'one and only one obvious way', use 'is_null()': filter({suggested_pred!r}) or filter({suggested_dict})."
                    )
                if isinstance(cval, float) and math.isnan(cval):
                    suggested_pred = f"{col_disp}.is_null()"
                    suggested_dict = f"{{{col!r}: 'is_null()'}}"
                    raise ValueError(
                        f"filter(): NaN checks in dictionaries via {cond!r} are not supported. "
                        f"In line with 'one and only one obvious way', use 'is_null()': filter({suggested_pred!r}) or filter({suggested_dict})."
                    )
                return col_expr == cval
            if op == "!=":
                if cval is None or str(cval).lower() in ("none", "null"):
                    suggested_pred = f"{col_disp}.is_not_null()"
                    suggested_dict = f"{{{col!r}: 'is_not_null()'}}"
                    raise ValueError(
                        f"filter(): null checks in dictionaries via {cond!r} are not supported. "
                        f"In line with 'one and only one obvious way', use 'is_not_null()': filter({suggested_pred!r}) or filter({suggested_dict})."
                    )
                if isinstance(cval, float) and math.isnan(cval):
                    suggested_pred = f"{col_disp}.is_not_null()"
                    suggested_dict = f"{{{col!r}: 'is_not_null()'}}"
                    raise ValueError(
                        f"filter(): NaN checks in dictionaries via {cond!r} are not supported. "
                        f"In line with 'one and only one obvious way', use 'is_not_null()': filter({suggested_pred!r}) or filter({suggested_dict})."
                    )
                return col_expr != cval
            if op == ">":
                return col_expr > cval
            if op == ">=":
                return col_expr >= cval
            if op == "<":
                return col_expr < cval
            if op == "<=":
                return col_expr <= cval
        else:
            # Option 2: Multi-condition tuple on the same column: e.g. (">= 10", "<= 20")
            sub_exprs = [_cond_to_polars_expr(col, sub, schema=schema) for sub in cond]
            combined = sub_exprs[0]
            for s in sub_exprs[1:]:
                combined = combined & s
            return combined

    if isinstance(cond, str):
        cond_clean = cond.strip().lower()
        if cond_clean in ("is_null()", "isna()"):
            return col_expr.is_null()
        if cond_clean in ("is_not_null()", "notna()"):
            return col_expr.is_not_null()
        if cond_clean in ("is_nan()", "isnan()", "is_nan", "isnan", "nan"):
            raise ValueError(
                f"filter(): 'is_nan()' in dictionaries is retired in favor of canonical 'is_null()'. "
                f"Pytae normalizes all missing and non-finite values to null uniformly. Use filter({{{col!r}: 'is_null()'}}) or filter('{col_disp}.is_null()')."
            )
        if cond_clean in ("is_not_nan()", "not_nan()", "is_not_nan", "not_nan"):
            raise ValueError(
                f"filter(): 'is_not_nan()' in dictionaries is retired in favor of canonical 'is_not_null()'. "
                f"Pytae normalizes all missing and non-finite values to null uniformly. Use filter({{{col!r}: 'is_not_null()'}}) or filter('{col_disp}.is_not_null()')."
            )

        # Strict: Bare words without parentheses are strictly rejected to enforce 'is_null()' / 'is_not_null()'
        if cond_clean in ("is_null", "isna", "null", "none"):
            raise ValueError(
                f"filter(): checking for null values in dictionaries requires parentheses: 'is_null()'. "
                f"Use filter({{{col!r}: 'is_null()'}}) or filter('{col_disp}.is_null()')."
            )
        if cond_clean in ("is_not_null", "notna", "not_null", "not null"):
            raise ValueError(
                f"filter(): checking for non-null values in dictionaries requires parentheses: 'is_not_null()'. "
                f"Use filter({{{col!r}: 'is_not_null()'}}) or filter('{col_disp}.is_not_null()')."
            )

        if cond.strip().startswith("=") and not cond.strip().startswith("=="):
            val_part = cond.strip().lstrip("= ").strip()
            raise ValueError(
                f"filter(): single '=' is not supported for comparison. Use '==' instead (e.g. {col} == {val_part})."
            )

        # interval pattern: [lo, hi], (lo, hi), [lo, hi), (lo, hi]
        m = re.match(r"^([\[(])([^,]+),([^,]+)([\])])$", cond.strip())
        if m:
            b1 = m.group(2).strip()
            b2 = m.group(3).strip()
            raise ValueError(
                f"filter(): interval notation '{cond}' is not supported. "
                f"Use 'and' (e.g. {col} >= {b1} and {col} <= {b2}), or dict syntax '{col}: (\"between\", {b1}, {b2})'."
            )

        op_match = re.match(r"^(>=|<=|!=|==|>|<)\s*(.+)$", cond.strip())
        if op_match:
            op = op_match.group(1)
            sub_raw = op_match.group(2).strip()
            if len(sub_raw) >= 2 and sub_raw[0] in "'\"" and sub_raw[-1] == sub_raw[0]:
                sub_val = sub_raw[1:-1]
            else:
                try:
                    sub_val = ast.literal_eval(sub_raw)
                except (ValueError, SyntaxError):
                    sub_val = _ColRef(_unquote_name(sub_raw))
            return _cond_to_polars_expr(col, (op, sub_val), schema=schema)

    # Default direct scalar equality or column reference
    if isinstance(cond, _ColRef):
        if schema is not None and cond in schema:
            return col_expr == pl.col(str(cond))
        else:
            import difflib

            avail = list(schema.names()) if schema is not None else []
            close = difflib.get_close_matches(str(cond), avail, n=1)
            hint = f" (did you mean '{close[0]}'?)" if close else ""
            raise KeyError(
                f"column '{cond}' not found in DataFrame{hint}. "
                f"if you intended a string literal, quote it like '{cond}'"
            )
    if isinstance(cond, pl.Expr):
        return col_expr == cond

    return col_expr == _coerce_val(cond)


def _eval_filter_node(node: FilterNode, schema: pl.Schema | None = None) -> pl.Expr:
    """Evaluate a FilterNode AST into a Polars expression."""
    if isinstance(node, BinaryOp):
        left_expr = _eval_filter_node(node.left, schema)
        right_expr = _eval_filter_node(node.right, schema)
        if node.op == "and":
            return left_expr & right_expr
        elif node.op == "or":
            return left_expr | right_expr
        raise ValueError(f"Unknown logical operator: {node.op}")
    elif isinstance(node, NotOp):
        return ~_eval_filter_node(node.operand, schema)
    elif isinstance(node, Predicate):
        col_expr = pl.col(node.col)
        cond = node.cond
        if isinstance(cond, tuple) and len(cond) == 2:
            op, _ = cond
            if isinstance(op, str):
                op_clean = op.strip().lower()
                if op_clean in ("isna", "is_null"):
                    return col_expr.is_null()
                if op_clean in ("notna", "is_not_null"):
                    return col_expr.is_not_null()
                if op_clean in ("is_nan", "isnan"):
                    raise ValueError(
                        "filter(): '.is_nan()' is retired in favor of canonical '.is_null()'. "
                        "Pytae normalizes all missing and non-finite values to null uniformly."
                    )
                if op_clean in ("is_not_nan", "not_nan"):
                    raise ValueError(
                        "filter(): '.is_not_nan()' is retired in favor of canonical '.is_not_null()'. "
                        "Pytae normalizes all missing and non-finite values to null uniformly."
                    )
        return _cond_to_polars_expr(node.col, node.cond, schema=schema)
    raise TypeError(f"Unknown filter node: {type(node)}")


def _build_filter_expr(df: Any, conditions: Any, caller: str = "filter()") -> pl.Expr | None:
    """Build a combined boolean Polars expression from pytae filter specifications."""
    schema = _df_schema(df)
    if isinstance(conditions, FilterNode):
        return _eval_filter_node(conditions, schema)

    cond_items: list[Any]
    if isinstance(conditions, dict):
        cond_items = list(conditions.items())
    elif isinstance(conditions, list):
        cond_items = list(conditions)
    else:
        cond_items = [conditions]

    if not cond_items:
        return None

    combined_expr: pl.Expr | None = None
    for item in cond_items:
        if isinstance(item, FilterNode):
            expr = _eval_filter_node(item, schema)
        elif isinstance(item, dict):
            sub_expr: pl.Expr | None = None
            for c, val in item.items():
                e = _cond_to_polars_expr(c, val, schema=schema)
                sub_expr = e if sub_expr is None else (sub_expr & e)
            if sub_expr is None:
                continue
            expr = sub_expr
        elif isinstance(item, pl.Expr):
            expr = item
        elif isinstance(item, tuple) and len(item) == 2:
            col, cond = item
            if col == "__expr__" and isinstance(cond, pl.Expr):
                expr = cond
            else:
                expr = _cond_to_polars_expr(col, cond, schema=schema)
        else:
            raise TypeError(f"{caller}: unsupported condition item {item!r}")

        if expr is not None:
            combined_expr = expr if combined_expr is None else (combined_expr & expr)
    return combined_expr


def filter_polars(df: Any, conditions: Any) -> Any:
    """Filter a Polars DataFrame or LazyFrame using pytae filter specifications."""
    combined_expr = _build_filter_expr(df, conditions, caller="filter()")
    if combined_expr is None:
        return df
    return df.filter(combined_expr)


def assert_polars(df: Any, conditions: Any, raw_desc: str = "") -> Any:
    """Validate that all rows in a Polars DataFrame or LazyFrame satisfy the given conditions."""
    combined_expr = _build_filter_expr(df, conditions, caller="assert_()")
    if combined_expr is None:
        return df

    materialized = _ensure_eager(df)
    total_rows = len(materialized)
    if total_rows == 0:
        return df

    violation_expr = (~combined_expr) | combined_expr.is_null()
    failing = materialized.filter(violation_expr)
    fail_count = len(failing)
    if fail_count > 0:
        desc_part = f" ({raw_desc})" if raw_desc else ""
        sample_str = str(failing.head(5))
        raise ValueError(
            f"assert failed{desc_part}: {fail_count:,} of {total_rows:,} row(s) violated condition.\n"
            f"Sample failing rows:\n{sample_str}"
        )
    return df


def explode_polars(df: Any, *cols: Any) -> Any:
    """Explode list/array-like columns into multiple rows (one per element)."""
    import difflib

    from pytae.cli_parsing import parse_columns

    resolved: list[str] = []
    for item in cols:
        if isinstance(item, str):
            resolved.extend(parse_columns(item))
        elif isinstance(item, (list, tuple)):
            for sub in item:
                if isinstance(sub, str):
                    resolved.extend(parse_columns(sub))
                else:
                    resolved.append(str(sub))
        elif item is not None:
            resolved.append(str(item))

    if not resolved:
        raise ValueError("explode() requires at least one column name")

    avail = _df_columns(df)
    avail_set = set(avail)
    for c in resolved:
        if c not in avail_set:
            close = difflib.get_close_matches(c, avail, n=1)
            hint = f" (did you mean '{close[0]}'?)" if close else ""
            raise KeyError(f"explode: column '{c}' not found in DataFrame{hint}")

    return df.explode(resolved)


def select_polars(df: Any, names: list[str], kwargs: dict) -> Any:
    """Select and order columns in a Polars DataFrame or LazyFrame using pytae selection syntax."""
    target_cols = resolve_select_columns(_df_columns(df), _df_schema(df), *names, **kwargs)
    return df.select(target_cols)


def arrange_polars(df: Any, spec: str, na_last: bool = True) -> Any:
    """Sort rows in a Polars DataFrame or LazyFrame by one or more column expressions."""
    cols, asc = _extract_arrange_specs((spec,), available_cols=set(_df_columns(df)))
    descending = [not a for a in asc]
    return df.sort(cols, descending=descending, nulls_last=na_last)


def distinct_polars(df: Any, cols: list[str] | None = None, keep: str | bool = "first") -> Any:
    """Drop duplicate rows in a Polars DataFrame or LazyFrame."""
    pl_keep: Literal["first", "last", "any", "none"]
    if keep == "first":
        pl_keep = "first"
    elif keep == "last":
        pl_keep = "last"
    elif keep is False or keep == "none":
        pl_keep = "none"
    else:
        pl_keep = "any"
    return df.unique(subset=cols if cols else None, keep=pl_keep, maintain_order=True)


def dups_polars(df: Any, cols: Sequence[str] | None = None) -> Any:
    """Filter to duplicate rows in a Polars DataFrame or LazyFrame.

    If `cols` is provided, filters to rows that share duplicate values on the specified columns.
    Otherwise, filters to rows that have identical duplicates across all columns.
    Matching rows are sorted by the checked columns so duplicate records appear grouped together.
    """
    import polars as pl

    all_cols = _df_columns(df)
    if cols:
        cols_to_check = [str(c) for c in cols if c]
        available_set = set(all_cols)
        unknown = [c for c in cols_to_check if c not in available_set]
        if unknown:
            raise KeyError(f"dups(): unknown column(s) {unknown}{_format_column_hint(unknown, list(available_set))}")
    else:
        cols_to_check = all_cols

    if not cols_to_check:
        return df

    return df.filter(pl.struct(cols_to_check).is_duplicated()).sort(cols_to_check)


def outliers_polars(
    df: Any,
    cols: Sequence[str] | None = None,
    method: str = "iqr",
    threshold: float | None = None,
    drop: bool = False,
    which: str = "any",
    by_cols: Sequence[str] | None = None,
) -> Any:
    """Filter rows in a Polars DataFrame or LazyFrame to statistical outliers (or inliers if drop=True).

    Parameters
    ----------
    df : pl.DataFrame or pl.LazyFrame
    cols : Sequence[str] | None
        Columns to test for outliers. If None or empty, tests all numeric columns.
    method : {'iqr', 'zscore', 'mad'}
        Method for outlier detection:
        - 'iqr': Tukey's fences (Q1 - k*IQR, Q3 + k*IQR), default k=1.5
        - 'zscore': Standard score (|x - mean| / std > threshold), default threshold=3.0
        - 'mad': Median Absolute Deviation (0.6745 * |x - med| / mad > threshold), default threshold=3.5
    threshold : float | None
        Multiplier / threshold. Defaults to 1.5 for IQR, 3.0 for z-score, 3.5 for MAD.
    drop : bool
        If True, returns inliers (drops outliers). If False, returns outlier rows.
    which : {'any', 'all'}
        Whether a row is an outlier if it exceeds thresholds in any or all specified columns.
    by_cols : Sequence[str] | None
        Optional grouping columns for group-scoped outlier thresholds.
    """
    import functools
    import operator

    import polars as pl

    schema = _df_schema(df)
    if cols:
        cols_to_check = [str(c) for c in cols if c]
        for c in cols_to_check:
            if c not in schema:
                raise KeyError(f"outliers(): unknown column '{c}'{_format_column_hint(c, list(schema.keys()))}")
            if not schema[c].is_numeric():
                raise TypeError(f"outliers(): column '{c}' is not numeric ({schema[c]})")
    else:
        ignore = set(by_cols or [])
        cols_to_check = [col for col, dt in schema.items() if dt.is_numeric() and col not in ignore]
        if not cols_to_check:
            raise ValueError("outliers(): no numeric columns found in DataFrame")

    method_low = method.lower()
    if method_low in ("iqr", "tukey"):
        thresh = 1.5 if threshold is None else float(threshold)
    elif method_low in ("zscore", "z"):
        thresh = 3.0 if threshold is None else float(threshold)
    elif method_low in ("mad", "modified_zscore", "mod_zscore"):
        thresh = 3.5 if threshold is None else float(threshold)
    else:
        raise ValueError(f"outliers(): unknown method '{method}'. Expected 'iqr', 'zscore', or 'mad'")

    if thresh <= 0:
        raise ValueError(f"outliers(): threshold must be a positive number, got {thresh}")

    conds: list[pl.Expr] = []
    for c in cols_to_check:
        c_expr = pl.col(c)
        if method_low in ("iqr", "tukey"):
            q1 = c_expr.quantile(0.25)
            q3 = c_expr.quantile(0.75)
            iqr = q3 - q1
            lower = q1 - thresh * iqr
            upper = q3 + thresh * iqr
            outlier_expr = c_expr.is_not_null() & ((c_expr < lower) | (c_expr > upper)).fill_null(False)
        elif method_low in ("zscore", "z"):
            mean = c_expr.mean()
            std = c_expr.std()
            z = pl.when(std > 0).then(((c_expr - mean) / std).abs()).otherwise(0.0)
            outlier_expr = c_expr.is_not_null() & (z > thresh).fill_null(False)
        else:  # mad
            median = c_expr.median()
            mad = (c_expr - median).abs().median()
            mod_z = pl.when(mad > 0).then(0.6745 * (c_expr - median).abs() / mad).otherwise(0.0)
            outlier_expr = c_expr.is_not_null() & (mod_z > thresh).fill_null(False)

        if by_cols:
            outlier_expr = outlier_expr.over(list(by_cols))

        conds.append(outlier_expr)

    if not conds:
        return df

    if which.lower() == "all":
        combined = functools.reduce(operator.and_, conds)
    else:
        combined = functools.reduce(operator.or_, conds)

    final_cond = ~combined if drop else combined
    return df.filter(final_cond)


def count_polars(
    df: Any,
    cols: Sequence[str] | None = None,
    sort: bool = True,
    name: str = "n",
) -> Any:
    """Count occurrences of unique combinations of columns (or total rows)."""
    import polars as pl

    col_list = list(cols) if cols else []
    if col_list:
        if name in col_list:
            raise ValueError(
                f"count(): count column '{name}' collides with group column '{name}'. "
                f"Use name='...' to specify a distinct output column name."
            )
        schema = _df_schema(df)
        for c in col_list:
            if c not in schema:
                raise KeyError(f"count(): unknown column '{c}'{_format_column_hint(c, list(schema.keys()))}")
        counted = df.group_by(col_list, maintain_order=True).agg(pl.len().cast(pl.Int64).alias(name))
        if sort:
            counted = counted.sort(name, descending=True)
        return counted
    else:
        if isinstance(df, pl.LazyFrame):
            return df.select(pl.len().cast(pl.Int64).alias(name))
        return pl.DataFrame({name: pl.Series(name, [len(df)], dtype=pl.Int64)})


def dropna_polars(
    df: Any,
    cols: list[str] | Sequence[str] | None = None,
    *,
    how: str | None = None,
    nans: Any = None,
    drop_nans: Any = None,
    **kwargs: Any,
) -> Any:
    """Drop rows containing missing values (Arrow null).

    Zero-Data-Loss Safety Defaults:
    - If `cols` is None/empty: defaults to how='all' (only drop completely empty rows).
    - If `cols` is specified: defaults to how='any' (drop rows missing any of the specified columns).
    - `how` can be explicitly 'any' or 'all' to override.
    """
    if nans is not None or drop_nans is not None or "nans" in kwargs or "drop_nans" in kwargs:
        raise ValueError(
            "dropna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly. Use dropna() without 'nans'."
        )

    import polars as pl

    schema = _df_schema(df)
    if cols is not None:
        raw_cols = [cols] if isinstance(cols, str) else list(cols)
        norm_cols: list[str] = []
        for c in raw_cols:
            if isinstance(c, str) and "," in c:
                norm_cols.extend([part.strip() for part in c.split(",") if part.strip()])
            else:
                norm_cols.append(str(c).strip())
        missing = [c for c in norm_cols if c not in schema]
        if missing:
            raise KeyError(f"dropna: column(s) {missing} not found in DataFrame{_format_column_hint(missing, list(schema.keys()))}")
        target_cols = norm_cols
    else:
        target_cols = list(schema.names())

    if not target_cols:
        return df

    effective_how = how.lower() if how else ("all" if cols is None else "any")
    if effective_how not in ("any", "all"):
        raise ValueError(f"dropna: invalid 'how' argument '{how}'. Must be 'any' or 'all'")

    is_null_exprs = []
    for c in target_cols:
        dt = schema[c]
        if dt.is_float():
            is_null_exprs.append(pl.col(c).is_null() | pl.col(c).is_nan())
        else:
            is_null_exprs.append(pl.col(c).is_null())

    if len(is_null_exprs) == 1:
        cond = ~is_null_exprs[0]
    elif effective_how == "all":
        cond = ~pl.all_horizontal(is_null_exprs)
    else:
        cond = ~pl.any_horizontal(is_null_exprs)

    return df.filter(cond)


def fillna_polars(
    df: Any,
    value: Any = None,
    *cols: Any,
    subset: Any = None,
    nans: Any = None,
    **kwargs: Any,
) -> Any:
    """Fill missing values (Arrow null) in a Polars DataFrame or LazyFrame."""
    if nans is not None or "nans" in kwargs or "fill_nans" in kwargs or "drop_nans" in kwargs:
        raise ValueError(
            "fillna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly. Use fillna() without 'nans'."
        )

    import polars as pl

    if value is None and kwargs:
        value = dict(kwargs)

    if value is None:
        raise TypeError("fillna() missing required argument: 'value'")

    schema = _df_schema(df)
    raw_target = (
        [subset]
        if isinstance(subset, str)
        else (list(subset) if subset is not None else (list(cols) if cols else None))
    )
    if raw_target is not None:
        target_cols = []
        for c in raw_target:
            if isinstance(c, str) and "," in c:
                target_cols.extend([part.strip() for part in c.split(",") if part.strip()])
            else:
                target_cols.append(str(c).strip())
        missing = [c for c in target_cols if c not in schema]
        if missing:
            raise KeyError(f"fillna: column(s) {missing} not found in DataFrame{_format_column_hint(missing, list(schema.keys()))}")
    else:
        target_cols = None

    def _fill_col_expr(c: str, dt: pl.DataType, fill_val: Any) -> pl.Expr:
        if dt.is_float() and isinstance(fill_val, (int, float)) and not isinstance(fill_val, bool):
            return pl.col(c).fill_nan(fill_val).fill_null(fill_val)
        if dt == pl.Categorical and isinstance(fill_val, str):
            return pl.col(c).cast(pl.String).fill_null(fill_val).cast(pl.Categorical)
        if dt == pl.Null:
            target_dt = (
                pl.String
                if isinstance(fill_val, str)
                else (
                    pl.Boolean
                    if isinstance(fill_val, bool)
                    else (pl.Float64 if isinstance(fill_val, float) else pl.Int64)
                )
            )
            return pl.col(c).cast(target_dt).fill_null(fill_val)
        return pl.col(c).fill_null(fill_val)

    # If value is a string with col:val or col=val pairs matching schema columns
    if isinstance(value, str) and not target_cols and (":" in value or "=" in value):
        from pytae._text import tokenize as _tok

        tokens = [t.strip() for t in _tok(value, ",", keep_quotes=True, track_brackets=True) if t.strip()]
        parsed_map: dict[str, Any] = {}
        is_mapping = bool(tokens)
        for tok in tokens:
            sep = ":" if ":" in tok else ("=" if "=" in tok else None)
            if not sep:
                is_mapping = False
                break
            k_raw, v_raw = tok.split(sep, 1)
            k_clean = _unquote_name(k_raw.strip())
            if k_clean not in schema:
                is_mapping = False
                break
            v_strip = v_raw.strip()
            try:
                v_val = ast.literal_eval(v_strip)
            except Exception:
                v_val = _unquote_name(v_strip)
            parsed_map[k_clean] = v_val
        if is_mapping:
            value = parsed_map

    # 1. Dictionary fill: {col_name: fill_value}
    if isinstance(value, dict):
        missing = [str(c) for c in value if str(c) not in schema]
        if missing:
            raise KeyError(f"fillna: column(s) {missing} not found in DataFrame{_format_column_hint(missing, list(schema.keys()))}")
        exprs = [_fill_col_expr(str(col_name), schema[str(col_name)], fill_val) for col_name, fill_val in value.items()]
        return df.with_columns(exprs) if exprs else df

    # 2. Targeted subset/cols with a scalar value
    if target_cols:
        missing = [str(c) for c in target_cols if str(c) not in schema]
        if missing:
            raise KeyError(f"fillna: column(s) {missing} not found in DataFrame{_format_column_hint(missing, list(schema.keys()))}")
        exprs = [_fill_col_expr(str(c), schema[str(c)], value) for c in target_cols]
        return df.with_columns(exprs) if exprs else df

    # 3. Whole-table fill with scalar value (scoped to compatible column types)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        exprs = [_fill_col_expr(c, dt, value) for c, dt in schema.items() if dt.is_numeric()]
        return df.with_columns(exprs) if exprs else df

    if isinstance(value, str):
        exprs = [
            _fill_col_expr(c, dt, value)
            for c, dt in schema.items()
            if dt in (pl.String, pl.Utf8, pl.Null, pl.Categorical)
        ]
        return df.with_columns(exprs) if exprs else df

    if isinstance(value, bool):
        exprs = [_fill_col_expr(c, dt, value) for c, dt in schema.items() if dt == pl.Boolean]
        return df.with_columns(exprs) if exprs else df

    return df.fill_null(value)


def rename_polars(df: Any, mapping: dict[str, str]) -> Any:
    """Rename columns in a Polars DataFrame or LazyFrame."""
    return df.rename(mapping)


def sql_polars(df: Any, query: str) -> Any:
    """Execute a SQL query against a Polars DataFrame or LazyFrame (registered as 'data' and 'self')."""
    from pytae.cli_parsing import normalize_sql

    normalized_query = normalize_sql(query)
    polars_query = re.sub(r"\bin\s*\[(.*?)\]", r"in (\1)", normalized_query, flags=re.IGNORECASE)
    ctx = pl.SQLContext(frames={"data": df, "self": df})
    res_lazy = ctx.execute(polars_query)
    return res_lazy if isinstance(df, pl.LazyFrame) else res_lazy.collect()


def slice_head_polars(
    df: Any,
    n: int | None = None,
    prop: float | None = None,
    with_ties: bool = False,
    by: list[str] | None = None,
    sort_cols: list[str] | None = None,
    sort_desc: list[bool] | None = None,
) -> Any:
    """Slice the first n rows or proportion of rows, optionally per group and with boundary ties."""
    return _slice_bound_polars(
        df,
        n=n,
        prop=prop,
        with_ties=with_ties,
        by=by,
        sort_cols=sort_cols,
        sort_desc=sort_desc,
        is_head=True,
    )


def slice_tail_polars(
    df: Any,
    n: int | None = None,
    prop: float | None = None,
    with_ties: bool = False,
    by: list[str] | None = None,
    sort_cols: list[str] | None = None,
    sort_desc: list[bool] | None = None,
) -> Any:
    """Slice the last n rows or proportion of rows, optionally per group and with boundary ties."""
    return _slice_bound_polars(
        df,
        n=n,
        prop=prop,
        with_ties=with_ties,
        by=by,
        sort_cols=sort_cols,
        sort_desc=sort_desc,
        is_head=False,
    )


def _slice_bound_polars(
    df: Any,
    n: int | None = None,
    prop: float | None = None,
    with_ties: bool = False,
    by: list[str] | None = None,
    sort_cols: list[str] | None = None,
    sort_desc: list[bool] | None = None,
    is_head: bool = True,
) -> Any:
    op_name = "head" if is_head else "tail"
    if n is not None and prop is not None:
        raise ValueError(f"{op_name}: specify either 'n' or 'prop', not both")

    if n is None and prop is None:
        n = 5

    if prop is not None:
        if not (0 < prop <= 1):
            raise ValueError(f"{op_name}: 'prop' must be between 0 and 1, got {prop}")

    if n is not None:
        if n < 0:
            raise ValueError(f"{op_name}: 'n' cannot be negative, got {n}")
        if n == 0:
            return df.head(0)

    if with_ties and not sort_cols:
        raise ValueError("with_ties=True requires calling df.arrange() beforehand to determine tie-breaking order.")

    df_cols = _df_columns(df)
    if by:
        unknown_by = [c for c in by if c not in df_cols]
        if unknown_by:
            raise KeyError(f"{op_name}: grouping column(s) {unknown_by} not found in DataFrame{_format_column_hint(unknown_by, df_cols)}")

    if with_ties:
        assert sort_cols is not None
        assert sort_desc is not None
        if len(sort_cols) > 1 and len(set(sort_desc)) > 1:
            raise ValueError(
                "with_ties=True across multiple sort columns requires all sort columns to have the "
                "same direction (all ascending or all descending)."
            )
        if len(sort_cols) == 1:
            target = pl.col(sort_cols[0])
            desc = sort_desc[0] if is_head else not sort_desc[0]
        else:
            target = pl.struct(sort_cols)
            desc = sort_desc[0] if is_head else not sort_desc[0]

        rank_expr = target.rank(method="min", descending=desc)
        if by:
            rank_expr = rank_expr.over(by)

        if prop is not None:
            len_expr = pl.len().over(by) if by else pl.len()
            cutoff = (len_expr * prop).floor().cast(pl.Int64).clip(lower_bound=1)
            return df.filter(rank_expr <= cutoff)
        else:
            assert n is not None
            return df.filter(rank_expr <= n)

    if by:
        if prop is not None:
            grp_len = pl.len().over(by)
            cutoff = (grp_len * prop).floor().cast(pl.Int64).clip(lower_bound=1)
            row_nr = pl.int_range(1, pl.len() + 1).over(by)
            if is_head:
                return df.filter(row_nr <= cutoff)
            else:
                return df.filter(row_nr > (grp_len - cutoff))
        else:
            assert n is not None
            if is_head:
                return df.group_by(by, maintain_order=True).head(n)
            else:
                return df.group_by(by, maintain_order=True).tail(n)

    # Ungrouped
    if prop is not None:
        total_len = pl.len()
        cutoff = (total_len * prop).floor().cast(pl.Int64).clip(lower_bound=1)
        row_nr = pl.int_range(1, pl.len() + 1)
        if is_head:
            return df.filter(row_nr <= cutoff)
        else:
            return df.filter(row_nr > (total_len - cutoff))
    else:
        assert n is not None
        if is_head:
            return df.head(n)
        else:
            return df.tail(n)


def clean_columns_polars(df: Any, **opts: Any) -> Any:
    """Clean column header names in a Polars DataFrame or LazyFrame."""
    from pytae.other_utilities import clean_column_names

    old_cols = _df_columns(df)
    new_cols = clean_column_names(old_cols, **opts)
    if new_cols == old_cols:
        return df
    if len(set(new_cols)) < len(new_cols):
        raise ValueError("clean_columns resulted in duplicate column names; set dedupe=True to auto-disambiguate")
    mapping = dict(zip(old_cols, new_cols))
    return df.rename(mapping)
