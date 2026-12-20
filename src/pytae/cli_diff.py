"""Dataset diff helpers (`-diff`) extracted from `cli_run.py`."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pytae._pandas_compat import is_pandas_df
from pytae.cli_parsing import normalize_git_bash_path
from pytae.readers import get_reader

_COMMON_ENCODINGS = ("utf-8", "utf-8-sig", "latin-1", "cp1252")


def _encoding_error_message(path: Path | str, encoding: str | None, exc: UnicodeError) -> str:
    used = encoding or "utf-8"
    suggestions = ", ".join(enc for enc in _COMMON_ENCODINGS if enc != used)
    return f"can't decode '{path}' with encoding '{used}'; try -encoding {suggestions}"


def _parse_diff_spec(
    raw_diff: str, default_tol: float = 0.0
) -> tuple[str, list[str] | None, float, float, bool]:
    """Parse `-diff` argument string, extracting optional `,on=...`, `,tol=...`, `,rtol=...`, and `,schema`."""
    from pytae._text import tokenize as _tok

    parts = [p.strip() for p in _tok(raw_diff, ",", keep_quotes=False, track_brackets=True) if p.strip()]
    if not parts:
        return raw_diff, None, default_tol, 0.0, False

    target_str = normalize_git_bash_path(parts[0])
    on_cols: list[str] | None = None
    tol = default_tol
    rtol = 0.0
    schema_only = False

    for tok in parts[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            k_clean = k.strip().lower()
            v_clean = v.strip().strip("\"'")
            if k_clean in ("on", "key", "keys"):
                on_cols = [c.strip() for c in v_clean.replace(":", ",").split(",") if c.strip()]
            elif k_clean in ("tol", "atol"):
                try:
                    tol = float(v_clean)
                except ValueError:
                    pass
            elif k_clean == "rtol":
                try:
                    rtol = float(v_clean)
                except ValueError:
                    pass
            elif k_clean == "schema":
                schema_only = v_clean.lower() not in ("false", "0", "no", "off")
            elif k_clean in ("rows", "as_df"):
                pass
        else:
            t_lower = tok.strip().strip("\"'").lower()
            if t_lower in ("schema", "schema_only", "schema-only"):
                schema_only = True
    return target_str, on_cols, tol, rtol, schema_only


def _diff_spec_wants_rows(raw_diff: str) -> bool:
    """Return True if a `-diff` spec requests a row-level diff DataFrame (e.g. `,rows` or `,as_df=true`)."""
    from pytae._text import tokenize as _tok

    parts = [p.strip() for p in _tok(raw_diff, ",", keep_quotes=False, track_brackets=True) if p.strip()]
    for tok in parts[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            if k.strip().lower() in ("rows", "as_df"):
                return v.strip().strip("\"'").lower() not in ("false", "0", "no", "off")
        else:
            if tok.strip().strip("\"'").lower() in ("rows", "as_df"):
                return True
    return False


def _parse_diff_arg(
    raw_diff: str, default_tol: float = 0.0
) -> tuple[str, list[str] | None, float, float]:
    """Parse `-diff` argument string, extracting optional `,on=...`, `,tol=...`, `,rtol=...`."""
    target_str, on_cols, tol, rtol, _ = _parse_diff_spec(raw_diff, default_tol=default_tol)
    return target_str, on_cols, tol, rtol


def _extract_polars_schema_and_nulls(
    obj: Any,
    default_name: str,
    *,
    sep: str | None = None,
    encoding: str | None = None,
) -> tuple[str, int, list[str], dict[str, str], dict[str, int]]:
    """Return (name, row_count, cols, dtypes_by_col, null_counts_by_col) using Polars lazy/eager inspection."""
    import polars as pl

    from pytae.dataframe import DataFrame as PytaeDataFrame

    if isinstance(obj, PytaeDataFrame):
        name = getattr(obj, "_name", default_name)
        obj = obj._df
    else:
        name = getattr(obj, "_name", default_name)

    if isinstance(obj, pl.LazyFrame):
        schema_map = obj.collect_schema()
        cols = list(schema_map.names())
        dtypes = {c: str(schema_map[c]) for c in cols}
        stats_df = obj.select(
            pl.len().alias("__pytae_len__"),
            *[pl.col(c).null_count().alias(c) for c in cols],
        ).collect()
        row_count = int(stats_df["__pytae_len__"][0]) if len(stats_df) else 0
        null_counts = {c: int(stats_df[c][0]) for c in cols}
        return name, row_count, cols, dtypes, null_counts

    if isinstance(obj, pl.DataFrame):
        cols = list(obj.columns)
        dtypes = {c: str(obj.schema[c]) for c in cols}
        row_count = len(obj)
        if row_count == 0 or not cols:
            null_counts = {c: 0 for c in cols}
        else:
            nc_row = obj.null_count().row(0)
            null_counts = {c: int(n) for c, n in zip(cols, nc_row)}
        return name, row_count, cols, dtypes, null_counts

    if is_pandas_df(obj):
        try:
            pldf = pl.from_pandas(obj)
            return _extract_polars_schema_and_nulls(pldf, name)
        except Exception:
            cols = [str(c) for c in obj.columns]
            dtypes = {str(c): str(obj[c].dtype) for c in obj.columns}
            row_count = len(obj)
            null_counts = {str(c): int(obj[c].isna().sum()) for c in obj.columns}
            return name, row_count, cols, dtypes, null_counts

    if hasattr(obj, "_to_pandas_internal"):
        return _extract_polars_schema_and_nulls(obj._to_pandas_internal(), name)
    if hasattr(obj, "to_pandas"):
        return _extract_polars_schema_and_nulls(obj.to_pandas(), name)

    right_path = Path(str(obj))
    if not right_path.exists() and not any(ch in str(right_path) for ch in "*?["):
        raise FileNotFoundError(f"Diff target not found: {right_path}")
    reader = get_reader(right_path, sep=sep, encoding=encoding)
    if hasattr(reader, "to_polars_lazy"):
        try:
            lf = reader.to_polars_lazy()
            return _extract_polars_schema_and_nulls(lf, right_path.name)
        except Exception:
            pass
    df = reader.to_dataframe()
    return _extract_polars_schema_and_nulls(df, right_path.name)


def _to_polars_for_diff(
    obj: Any,
    default_name: str,
    *,
    sep: str | None = None,
    encoding: str | None = None,
) -> tuple[Any, str]:
    """Load or unwrap *obj* into a Polars DataFrame and display name without touching Pandas when avoidable."""
    import polars as pl

    from pytae.dataframe import DataFrame as PytaeDataFrame

    if isinstance(obj, PytaeDataFrame):
        inner = obj._df.collect() if isinstance(obj._df, pl.LazyFrame) else obj._df
        return inner, getattr(obj, "_name", default_name)
    if isinstance(obj, pl.DataFrame):
        return obj, getattr(obj, "_name", default_name)
    if isinstance(obj, pl.LazyFrame):
        return obj.collect(), getattr(obj, "_name", default_name)
    if is_pandas_df(obj):
        return pl.from_pandas(obj), getattr(obj, "_name", default_name)
    if hasattr(obj, "to_polars") and callable(obj.to_polars):
        return obj.to_polars(), getattr(obj, "_name", default_name)

    target_path = Path(str(obj))
    if not target_path.exists() and not any(ch in str(target_path) for ch in "*?["):
        raise FileNotFoundError(f"Diff target not found: {target_path}")
    reader = get_reader(target_path, sep=sep, encoding=encoding)
    if hasattr(reader, "to_polars_lazy"):
        try:
            return reader.to_polars_lazy().collect(), target_path.name
        except Exception:
            pass
    if hasattr(reader, "to_polars"):
        try:
            return reader.to_polars(), target_path.name
        except Exception:
            pass
    return pl.from_pandas(reader.to_dataframe()), target_path.name


def _polars_na_expr(col_name: str, dtype: Any) -> Any:
    """Return a Polars expression matching null (and NaN for float columns)."""
    import polars as pl

    expr = pl.col(col_name).is_null()
    if dtype.is_float():
        expr = expr | pl.col(col_name).is_nan()
    return expr


def _polars_col_diff_exprs(
    l_name: str,
    r_name: str,
    l_dtype: Any,
    r_dtype: Any,
    *,
    tol: float,
    rtol: float,
) -> tuple[Any, Any | None]:
    """Return (is_diff_bool_expr, abs_diff_float_expr_or_None) for two aligned Polars columns."""
    import polars as pl

    is_num1 = l_dtype.is_numeric()
    is_num2 = r_dtype.is_numeric()
    both_na = _polars_na_expr(l_name, l_dtype) & _polars_na_expr(r_name, r_dtype)

    if is_num1 and is_num2:
        v1 = pl.col(l_name).cast(pl.Float64)
        v2 = pl.col(r_name).cast(pl.Float64)
        abs_diff = (v1 - v2).abs()
        if tol > 0 or rtol > 0:
            within_tol = (abs_diff <= (tol + rtol * v2.abs())).fill_null(False)
            match = both_na | within_tol
        else:
            eq = (v1 == v2).fill_null(False)
            match = both_na | eq
        return (~match), abs_diff

    # Non-numeric (or mixed numeric/non-numeric): compare directly if same dtype, else stringified
    if l_dtype == r_dtype:
        eq = (pl.col(l_name) == pl.col(r_name)).fill_null(False)
    else:
        eq = (pl.col(l_name).cast(pl.String) == pl.col(r_name).cast(pl.String)).fill_null(False)
    match = both_na | eq
    return (~match), None


def _compute_diff(
    left_df: Any,
    right_target: Any,
    left_name: str,
    *,
    on: str | Sequence[str] | None = None,
    tol: float = 0.0,
    rtol: float = 0.0,
    sep: str | None = None,
    encoding: str | None = None,
    schema: bool = False,
    as_df: bool = False,
) -> Any:
    """Compare the current pipeline result against another tabular file or DataFrame (Polars-native)."""
    import polars as pl

    from pytae._text import format_column_hint as _format_column_hint
    from pytae.dataframe import DataFrame as PytaeDataFrame

    if isinstance(right_target, str) and "," in right_target and not Path(right_target).exists():
        if _diff_spec_wants_rows(right_target):
            as_df = True
        parsed_target, parsed_on, parsed_tol, parsed_rtol, parsed_schema = _parse_diff_spec(
            right_target, default_tol=tol
        )
        right_target = parsed_target
        if on is None and parsed_on is not None:
            on = parsed_on
        tol = parsed_tol
        if rtol == 0.0 and parsed_rtol > 0.0:
            rtol = parsed_rtol
        if parsed_schema:
            schema = True

    if schema and not as_df:
        try:
            _, r1, cols1, dtypes1, nulls1 = _extract_polars_schema_and_nulls(
                left_df, left_name, sep=sep, encoding=encoding
            )
        except Exception as exc:
            return f"Cannot read left diff dataset '{left_name}': {exc}"

        try:
            right_name, r2, cols2, dtypes2, nulls2 = _extract_polars_schema_and_nulls(
                right_target, "<right>", sep=sep, encoding=encoding
            )
        except FileNotFoundError as exc:
            return str(exc)
        except UnicodeError as exc:
            return _encoding_error_message(Path(str(right_target)), encoding, exc)
        except Exception as exc:
            return f"Cannot read diff target '{right_target}': {exc}"

        c1 = len(cols1)
        c2 = len(cols2)
        schema_lines: list[str] = [
            "Comparing:",
            f"  Left (source):  {left_name} ({r1:,} rows, {c1} cols)",
            f"  Right (target): {right_name} ({r2:,} rows, {c2} cols)",
            "",
            "Shape:",
            f"  Rows: {r1:,} vs {r2:,} ({'+' if r1 >= r2 else ''}{r1 - r2:,})",
            f"  Cols: {c1} vs {c2} ({'+' if c1 >= c2 else ''}{c1 - c2})",
        ]

        added_cols = [c for c in cols1 if c not in cols2]
        removed_cols = [c for c in cols2 if c not in cols1]
        common_cols = [c for c in cols1 if c in cols2]

        schema_lines.append("")
        schema_lines.append("Columns:")
        if added_cols:
            schema_lines.append(f"  + Added in left ({len(added_cols)}):   {', '.join(added_cols)}")
        if removed_cols:
            schema_lines.append(f"  - Removed in left ({len(removed_cols)}): {', '.join(removed_cols)}")
        schema_lines.append(f"  Common ({len(common_cols)}):        {', '.join(common_cols)}")

        schema_dtype_diffs: list[str] = []
        for c in common_cols:
            d1 = dtypes1[c]
            d2 = dtypes2[c]
            if d1 != d2:
                schema_dtype_diffs.append(f"  * {c}: {d2} (right) -> {d1} (left)")

        schema_lines.append("")
        schema_lines.append("Schema Drift:")
        if schema_dtype_diffs:
            schema_lines.extend(schema_dtype_diffs)
        else:
            schema_lines.append("  None (all common columns have matching dtypes)")

        schema_null_diffs: list[str] = []
        for c in common_cols:
            n1 = nulls1[c]
            n2 = nulls2[c]
            if n1 != n2:
                schema_null_diffs.append(f"  * {c}: {n1:,} vs {n2:,} nulls ({'+' if n1 >= n2 else ''}{n1 - n2:,})")

        schema_lines.append("")
        schema_lines.append("Null Counts:")
        if schema_null_diffs:
            schema_lines.extend(schema_null_diffs)
        else:
            schema_lines.append("  None (all common columns have matching null counts)")

        schema_lines.append("")
        schema_lines.append("Values:")
        schema_lines.append("  Skipped (schema-only diff)")
        return "\n".join(schema_lines)

    try:
        left_pl, _ = _to_polars_for_diff(left_df, left_name, sep=sep, encoding=encoding)
    except Exception as exc:
        if as_df:
            raise
        return f"Cannot read left diff dataset '{left_name}': {exc}"

    try:
        right_pl, right_name = _to_polars_for_diff(right_target, "<right>", sep=sep, encoding=encoding)
    except FileNotFoundError as exc:
        if as_df:
            raise
        return str(exc)
    except UnicodeError as exc:
        if as_df:
            raise
        return _encoding_error_message(Path(str(right_target)), encoding, exc)
    except Exception as exc:
        if as_df:
            raise
        return f"Cannot read diff target '{right_target}': {exc}"

    r1, c1 = left_pl.shape
    r2, c2 = right_pl.shape
    cols1 = list(left_pl.columns)
    cols2 = list(right_pl.columns)

    key_cols: list[str] = []
    if on is not None:
        if isinstance(on, str):
            key_cols = [c.strip() for c in on.replace(":", ",").split(",") if c.strip()]
        else:
            key_cols = [str(c).strip() for c in on if str(c).strip()]
        missing_left = [k for k in key_cols if k not in cols1]
        missing_right = [k for k in key_cols if k not in cols2]
        if missing_left:
            msg = (
                f"Diff key column(s) {missing_left} not found in left dataset"
                f"{_format_column_hint(missing_left, cols1)} (available: {', '.join(cols1)})"
            )
            if as_df:
                raise KeyError(msg)
            return msg
        if missing_right:
            msg = (
                f"Diff key column(s) {missing_right} not found in right dataset"
                f"{_format_column_hint(missing_right, cols2)} (available: {', '.join(cols2)})"
            )
            if as_df:
                raise KeyError(msg)
            return msg

    added_cols = [c for c in cols1 if c not in cols2]
    removed_cols = [c for c in cols2 if c not in cols1]
    common_cols = [c for c in cols1 if c in cols2]

    # Row-level diff DataFrame mode (`as_df=True` / `-diff "...,rows"`)
    if as_df:
        compare_cols = [c for c in common_cols if c not in key_cols]
        parts: list[pl.DataFrame] = []
        if key_cols:
            l_dedup = left_pl.unique(subset=key_cols, keep="first", maintain_order=True)
            r_dedup = right_pl.unique(subset=key_cols, keep="first", maintain_order=True)

            only_left_rows = l_dedup.join(r_dedup.select(key_cols), on=key_cols, how="anti")
            only_right_rows = r_dedup.join(l_dedup.select(key_cols), on=key_cols, how="anti")
            matched = l_dedup.join(r_dedup, on=key_cols, how="inner", suffix="__pytae_r__")

            if only_left_rows.height > 0:
                exprs_l: list[pl.Expr] = [
                    pl.lit("added_in_left").alias("_diff_status"),
                    *[pl.col(k) for k in key_cols],
                    pl.lit("").alias("_diff_cols"),
                ]
                for c in compare_cols:
                    exprs_l.append(pl.col(c).alias(f"{c}_left"))
                    exprs_l.append(pl.lit(None, dtype=right_pl.schema[c]).alias(f"{c}_right"))
                parts.append(only_left_rows.select(exprs_l))

            if only_right_rows.height > 0:
                exprs_r: list[pl.Expr] = [
                    pl.lit("removed_in_left").alias("_diff_status"),
                    *[pl.col(k) for k in key_cols],
                    pl.lit("").alias("_diff_cols"),
                ]
                for c in compare_cols:
                    exprs_r.append(pl.lit(None, dtype=left_pl.schema[c]).alias(f"{c}_left"))
                    exprs_r.append(pl.col(c).alias(f"{c}_right"))
                parts.append(only_right_rows.select(exprs_r))

            if matched.height > 0 and compare_cols:
                diff_flags: list[pl.Expr] = []
                diff_names: list[pl.Expr] = []
                for c in compare_cols:
                    r_col = f"{c}__pytae_r__"
                    is_diff, _ = _polars_col_diff_exprs(
                        c, r_col, left_pl.schema[c], right_pl.schema[c], tol=tol, rtol=rtol
                    )
                    diff_flags.append(is_diff)
                    diff_names.append(pl.when(is_diff).then(pl.lit(c)).otherwise(pl.lit(None)))
                any_diff = pl.any_horizontal(diff_flags)
                diff_cols_str = pl.concat_list(diff_names).list.drop_nulls().list.join(", ").alias("_diff_cols")
                changed = matched.filter(any_diff)
                if changed.height > 0:
                    exprs_c: list[pl.Expr] = [
                        pl.lit("changed").alias("_diff_status"),
                        *[pl.col(k) for k in key_cols],
                        diff_cols_str,
                    ]
                    for c in compare_cols:
                        exprs_c.append(pl.col(c).alias(f"{c}_left"))
                        exprs_c.append(pl.col(f"{c}__pytae_r__").alias(f"{c}_right"))
                    parts.append(changed.select(exprs_c))

            if parts:
                return PytaeDataFrame(pl.concat(parts, how="diagonal_relaxed"))
            # Empty schema-preserving diff DataFrame
            empty_schema: dict[str, Any] = {"_diff_status": pl.String}
            for k in key_cols:
                empty_schema[k] = left_pl.schema[k]
            empty_schema["_diff_cols"] = pl.String
            for c in compare_cols:
                empty_schema[f"{c}_left"] = left_pl.schema[c]
                empty_schema[f"{c}_right"] = right_pl.schema[c]
            return PytaeDataFrame(pl.DataFrame(schema=empty_schema))

        # Positional row-level diff (no key_cols)
        if r1 != r2:
            raise ValueError(
                f"diff(as_df=True): row counts differ ({r1:,} vs {r2:,}); pass on='<key>' to align rows by key."
            )
        if not compare_cols or r1 == 0:
            return PytaeDataFrame(pl.DataFrame(schema={"_diff_status": pl.String, "_row_idx": pl.Int64, "_diff_cols": pl.String}))

        left_aliased = left_pl.select(compare_cols).with_row_index("_row_idx")
        right_aliased = right_pl.select([pl.col(c).alias(f"{c}__pytae_r__") for c in compare_cols])
        combined = pl.concat([left_aliased, right_aliased], how="horizontal")

        diff_flags = []
        diff_names = []
        for c in compare_cols:
            r_col = f"{c}__pytae_r__"
            is_diff, _ = _polars_col_diff_exprs(
                c, r_col, left_pl.schema[c], right_pl.schema[c], tol=tol, rtol=rtol
            )
            diff_flags.append(is_diff)
            diff_names.append(pl.when(is_diff).then(pl.lit(c)).otherwise(pl.lit(None)))

        any_diff = pl.any_horizontal(diff_flags)
        diff_cols_str = pl.concat_list(diff_names).list.drop_nulls().list.join(", ").alias("_diff_cols")
        changed = combined.filter(any_diff)
        select_exprs: list[pl.Expr] = [
            pl.lit("changed").alias("_diff_status"),
            pl.col("_row_idx").cast(pl.Int64),
            diff_cols_str,
        ]
        for c in compare_cols:
            select_exprs.append(pl.col(c).alias(f"{c}_left"))
            select_exprs.append(pl.col(f"{c}__pytae_r__").alias(f"{c}_right"))
        return PytaeDataFrame(changed.select(select_exprs))

    # Text summary report mode (default)
    lines: list[str] = [
        "Comparing:",
        f"  Left (source):  {left_name} ({r1:,} rows, {c1} cols)",
        f"  Right (target): {right_name} ({r2:,} rows, {c2} cols)",
        "",
        "Shape:",
        f"  Rows: {r1:,} vs {r2:,} ({'+' if r1 >= r2 else ''}{r1 - r2:,})",
        f"  Cols: {c1} vs {c2} ({'+' if c1 >= c2 else ''}{c1 - c2})",
    ]

    lines.append("")
    lines.append("Columns:")
    if added_cols:
        lines.append(f"  + Added in left ({len(added_cols)}):   {', '.join(added_cols)}")
    if removed_cols:
        lines.append(f"  - Removed in left ({len(removed_cols)}): {', '.join(removed_cols)}")
    lines.append(f"  Common ({len(common_cols)}):        {', '.join(common_cols)}")

    dtype_diffs: list[str] = []
    for c in common_cols:
        d1 = str(left_pl.schema[c])
        d2 = str(right_pl.schema[c])
        if d1 != d2:
            dtype_diffs.append(f"  * {c}: {d2} (right) -> {d1} (left)")

    lines.append("")
    lines.append("Schema Drift:")
    if dtype_diffs:
        lines.extend(dtype_diffs)
    else:
        lines.append("  None (all common columns have matching dtypes)")

    # Vectorized single-pass null counts in Polars
    null_diffs: list[str] = []
    if common_cols:
        l_null_row = left_pl.select([_polars_na_expr(c, left_pl.schema[c]).sum().alias(c) for c in common_cols]).row(0)
        r_null_row = right_pl.select([_polars_na_expr(c, right_pl.schema[c]).sum().alias(c) for c in common_cols]).row(0)
        for idx_c, c in enumerate(common_cols):
            n1 = int(l_null_row[idx_c] or 0)
            n2 = int(r_null_row[idx_c] or 0)
            if n1 != n2:
                null_diffs.append(f"  * {c}: {n1:,} vs {n2:,} nulls ({'+' if n1 >= n2 else ''}{n1 - n2:,})")

    if null_diffs:
        lines.append("")
        lines.append("Null Counts:")
        lines.extend(null_diffs)

    compare_cols = common_cols
    can_compare_values = (r1 == r2) and bool(common_cols)
    key_diff_found = False
    aligned_frame: pl.DataFrame | None = None

    if key_cols:
        lines.append("")
        lines.append(f"Key Alignment (on {', '.join(key_cols)}):")
        l_dedup = left_pl.unique(subset=key_cols, keep="first", maintain_order=True)
        r_dedup = right_pl.unique(subset=key_cols, keep="first", maintain_order=True)

        only_left_df = l_dedup.select(key_cols).join(r_dedup.select(key_cols), on=key_cols, how="anti")
        only_right_df = r_dedup.select(key_cols).join(l_dedup.select(key_cols), on=key_cols, how="anti")
        matched_df = l_dedup.join(r_dedup, on=key_cols, how="inner", suffix="__pytae_r__")

        lines.append(f"  Matched keys:    {matched_df.height:,}")
        if only_left_df.height > 0:
            key_diff_found = True
            sample_rows = only_left_df.sort(key_cols).head(5).rows()
            sample_left = [k[0] if len(k) == 1 else k for k in sample_rows]
            suffix = ", ..." if only_left_df.height > 5 else ""
            lines.append(f"  + Added in left ({only_left_df.height:,}):   {sample_left}{suffix}")
        if only_right_df.height > 0:
            key_diff_found = True
            sample_rows = only_right_df.sort(key_cols).head(5).rows()
            sample_right = [k[0] if len(k) == 1 else k for k in sample_rows]
            suffix = ", ..." if only_right_df.height > 5 else ""
            lines.append(f"  - Removed in left ({only_right_df.height:,}): {sample_right}{suffix}")

        compare_cols = [c for c in common_cols if c not in key_cols]
        if matched_df.height > 0 and compare_cols:
            aligned_frame = matched_df
            can_compare_values = True
        else:
            can_compare_values = False
    elif can_compare_values:
        aligned_frame = pl.concat(
            [
                left_pl.select(compare_cols),
                right_pl.select([pl.col(c).alias(f"{c}__pytae_r__") for c in compare_cols]),
            ],
            how="horizontal",
        )

    if can_compare_values and compare_cols and aligned_frame is not None:
        try:
            mismatches = 0
            col_mismatches: dict[str, tuple[int, float | None]] = {}
            agg_exprs: list[pl.Expr] = []
            max_cols: list[str] = []
            for c in compare_cols:
                r_col = f"{c}__pytae_r__"
                is_diff, abs_diff = _polars_col_diff_exprs(
                    c, r_col, left_pl.schema[c], right_pl.schema[c], tol=tol, rtol=rtol
                )
                agg_exprs.append(is_diff.sum().alias(f"__cnt__{c}"))
                if abs_diff is not None:
                    max_cols.append(c)
                    agg_exprs.append(pl.when(is_diff).then(abs_diff).otherwise(None).max().alias(f"__max__{c}"))

            stats = aligned_frame.select(agg_exprs)
            for c in compare_cols:
                cnt = int(stats[f"__cnt__{c}"][0] or 0)
                if cnt > 0:
                    max_d: float | None = None
                    if c in max_cols:
                        raw_max = stats[f"__max__{c}"][0]
                        if raw_max is not None and not (isinstance(raw_max, float) and raw_max != raw_max):
                            max_d = float(raw_max)
                    col_mismatches[c] = (cnt, max_d)
                    mismatches += cnt

            lines.append("")
            lines.append("Values:")
            if tol > 0 or rtol > 0:
                tol_desc = []
                if tol > 0:
                    tol_desc.append(f"threshold/atol={tol:g}")
                if rtol > 0:
                    tol_desc.append(f"rtol={rtol:g}")
                lines.append(f"  Tolerance: {', '.join(tol_desc)} (for numeric columns)")

            if mismatches == 0 and cols1 == cols2 and not key_diff_found and r1 == r2:
                if tol > 0 or rtol > 0:
                    lines.append("  Identical: all cell values match within tolerance.")
                else:
                    lines.append("  Identical: all cell values match exactly.")
            elif mismatches == 0:
                if tol > 0 or rtol > 0:
                    lines.append("  Matching: all cell values in common columns match within tolerance.")
                else:
                    lines.append("  Matching: all cell values in common columns match.")
            else:
                if tol > 0 or rtol > 0:
                    lines.append(
                        f"  Mismatches found in {mismatches:,} cells exceeding tolerance across common columns:"
                    )
                else:
                    lines.append(f"  Mismatches found in {mismatches:,} cells across common columns:")
                for c, (cnt, max_d) in col_mismatches.items():
                    if max_d is not None:
                        lines.append(f"    * {c}: {cnt:,} cell(s) differ (max diff: {max_d:g})")
                    else:
                        lines.append(f"    * {c}: {cnt:,} cell(s) differ")
        except Exception:
            pass
    elif r1 != r2 and not key_cols:
        lines.append("")
        lines.append("Values:")
        lines.append("  Row counts differ; pass on='<key>' to align rows by key.")

    return "\n".join(lines)
