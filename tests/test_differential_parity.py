"""Differential parity tests: verify `pytae` verbs match raw Polars & pandas on tricky edge cases."""

from __future__ import annotations

import math

import pandas as pd
import polars as pl
import pytest

import pytae as pt


def _assert_frames_equal_polars(actual_pt: pt.DataFrame, expected_pl: pl.DataFrame, *, sort_by: list[str] | None = None) -> None:
    act = actual_pt._df.collect() if isinstance(actual_pt._df, pl.LazyFrame) else actual_pt._df
    exp = expected_pl
    if sort_by:
        act = act.sort(sort_by, nulls_last=True)
        exp = exp.sort(sort_by, nulls_last=True)
    assert act.columns == exp.columns
    assert act.shape == exp.shape
    for c in act.columns:
        av = act[c].to_list()
        ev = exp[c].to_list()
        assert len(av) == len(ev)
        for a_i, e_i in zip(av, ev):
            if isinstance(a_i, float) and isinstance(e_i, float):
                if math.isnan(e_i):
                    assert math.isnan(a_i), f"col {c}: expected NaN, got {a_i!r}"
                else:
                    assert a_i == pytest.approx(e_i, rel=1e-9, abs=1e-12), f"col {c}: {a_i!r} != {e_i!r}"
            else:
                assert a_i == e_i, f"col {c}: {a_i!r} != {e_i!r}"


def test_filter_nulls_empty_and_strings():
    raw = pl.DataFrame(
        {
            "grp": ["a", "b", None, "a", ""],
            "x": [1.0, float("nan"), None, 5.0, float("inf")],
            "all_null": [None, None, None, None, None],
        },
        schema={"grp": pl.Utf8, "x": pl.Float64, "all_null": pl.Float64},
    )
    pdf = raw.to_pandas()
    t = pt.DataFrame(raw)

    # Numeric comparison must exclude BOTH nulls and NaNs (matches pandas & SQL semantics;
    # note raw Polars returns True for `NaN > 2`).
    res_gt = t.filter("x > 2")
    assert res_gt["x"].to_list() == pdf[pdf["x"] > 2]["x"].tolist()

    # pytae normalizes float NaN -> null at construction, matching SQL/pandas missing semantics
    norm_raw = raw.with_columns(pl.col("x").fill_nan(None))
    _assert_frames_equal_polars(t.filter('grp == ""'), norm_raw.filter(pl.col("grp") == ""))
    _assert_frames_equal_polars(t.filter("grp.isna()"), norm_raw.filter(pl.col("grp").is_null()))
    _assert_frames_equal_polars(t.filter("grp.notna()"), norm_raw.filter(pl.col("grp").is_not_null()))

    # All-null column filtering
    _assert_frames_equal_polars(t.filter("all_null.isna()"), norm_raw.filter(pl.col("all_null").is_null()))
    assert t.filter("all_null.notna()").shape == (0, 3)


def test_filter_empty_dataframe():
    empty = pl.DataFrame({"k": pl.Series([], dtype=pl.Utf8), "v": pl.Series([], dtype=pl.Int64)})
    t = pt.DataFrame(empty)
    _assert_frames_equal_polars(t.filter("v > 0"), empty)
    _assert_frames_equal_polars(t.arrange("v"), empty)
    _assert_frames_equal_polars(t.distinct("k"), empty)
    _assert_frames_equal_polars(t.dropna(), empty)


def test_arrange_nulls_and_ties():
    raw = pl.DataFrame({"k": ["b", None, "a", "a", "c"], "v": [2, 10, 3, 1, None]})
    t = pt.DataFrame(raw)

    exp_asc = raw.sort(["k", "v"], descending=[False, False], nulls_last=True)
    _assert_frames_equal_polars(t.arrange("k", "v"), exp_asc)

    exp_desc = raw.sort(["k", "v"], descending=[True, False], nulls_last=True)
    _assert_frames_equal_polars(t.arrange("k desc", "v"), exp_desc)


def test_distinct_keep_first_and_last():
    raw = pl.DataFrame({"k": ["a", "b", "a", None, None], "v": [1, 2, 3, 4, 5]})
    t = pt.DataFrame(raw)

    _assert_frames_equal_polars(
        t.distinct("k", keep="first"),
        raw.unique(subset=["k"], keep="first", maintain_order=True),
    )
    _assert_frames_equal_polars(
        t.distinct("k", keep="last"),
        raw.unique(subset=["k"], keep="last", maintain_order=True),
    )


def test_fillna_and_dropna_parity():
    raw = pl.DataFrame(
        {
            "a": [1.0, None, 3.0, None],
            "b": ["x", None, "z", "w"],
        }
    )
    t = pt.DataFrame(raw)

    _assert_frames_equal_polars(
        t.fillna({"a": 0.0, "b": "missing"}),
        raw.with_columns(pl.col("a").fill_null(0.0), pl.col("b").fill_null("missing")),
    )
    _assert_frames_equal_polars(t.dropna(how="all"), raw.drop_nulls(subset=[]).filter(~pl.all_horizontal(pl.all().is_null())))
    _assert_frames_equal_polars(t.dropna(subset=["a"]), raw.drop_nulls(subset=["a"]))


def test_agg_groupby_matches_polars_and_pandas():
    raw = pl.DataFrame(
        {
            "grp": ["a", "a", "b", "b", "c"],
            "v": [10, 20, 30, None, 50],
        }
    )
    t = pt.DataFrame(raw)
    res = t.by("grp").agg("s = sum(v), n = count(v)")
    exp = raw.group_by("grp").agg(
        pl.col("v").sum().alias("s"),
        pl.col("v").count().alias("n"),
    )
    _assert_frames_equal_polars(res, exp, sort_by=["grp"])

    # Cross-check against pandas
    pd_res = raw.to_pandas().groupby("grp", as_index=False).agg(s=("v", "sum"), n=("v", "count"))
    pd_exp = pl.from_pandas(pd_res).with_columns(pl.col("s").cast(pl.Int64))
    _assert_frames_equal_polars(res, pd_exp, sort_by=["grp"])


def test_join_duplicate_and_missing_keys():
    left = pl.DataFrame({"k": [1, 1, 2, None], "lv": ["a", "b", "c", "d"]})
    right = pl.DataFrame({"k": [1, 3, None], "rv": [10, 30, 40]})
    tl = pt.DataFrame(left)
    tr = pt.DataFrame(right)

    # Inner join matches Polars on duplicate keys (and excludes null keys by default)
    exp_inner = left.join(right, on="k", how="inner")
    _assert_frames_equal_polars(tl.join(tr, on="k", how="inner"), exp_inner, sort_by=["k", "lv", "rv"])

    # Left join preserves unmatched rows with nulls
    exp_left = left.join(right, on="k", how="left")
    _assert_frames_equal_polars(tl.join(tr, on="k", how="left"), exp_left, sort_by=["k", "lv"])


def test_mutate_and_select_with_spaced_and_unicode_columns():
    raw = pl.DataFrame({"unit price": [10, 20], "café": [2, 3], "select": [1, 0]})
    t = pt.DataFrame(raw)
    res = t.select("unit price", "café", "select")
    _assert_frames_equal_polars(res, raw)

    mut = t.mutate("doubled = `unit price` * 2")
    exp = raw.with_columns((pl.col("unit price") * 2).alias("doubled"))
    _assert_frames_equal_polars(mut, exp)


def test_long_wide_roundtrip():
    raw = pl.DataFrame({"id": [1, 2], "q1": [10, 20], "q2": [30, 40]})
    t = pt.DataFrame(raw)
    long_df = t.long(r="id", c="quarter", v="sales")
    assert long_df.shape == (4, 3)

    wide_df = long_df.wide(r="id", c="quarter", v="sales")
    _assert_frames_equal_polars(wide_df, raw, sort_by=["id"])


def test_diff_numeric_tolerance_and_key_alignment():
    a = pl.DataFrame({"id": [1, 2], "x": [1.0, 2.0]})
    b = pl.DataFrame({"id": [2, 1], "x": [2.0001, 1.0]})

    # Strict diff catches numeric difference even when row order differs
    strict_txt = pt.DataFrame(a).diff(b, on="id", tol=0.0)
    assert "x" in strict_txt and "differ" in strict_txt

    # Tolerant diff treats values within tol as equal
    tol_txt = pt.DataFrame(a).diff(b, on="id", tol=1e-3)
    assert "differ" not in tol_txt
