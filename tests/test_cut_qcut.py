"""Tests for cut() and qcut() bucketing functions in mutate() and CLI -mutate."""

from __future__ import annotations

import pytest

import pytae as pt
from pytae import cli


def test_cut_basic_and_custom_labels():
    df = pt.DataFrame({"name": ["Alice", "Bob", "Carol", "Dave"], "age": [16, 18, 35, 72]})

    # Default left_closed=False -> bins are (-inf, 18], (18, 35], (35, 65], (65, +inf)
    res = df.mutate(band="cut(age, [18, 35, 65], ['<=18', '19-35', '36-65', '65+'])")
    assert res["band"].to_list() == ["<=18", "<=18", "19-35", "65+"]

    # left_closed=True -> bins are [-inf, 18), [18, 35), [35, 65), [65, +inf)
    res_lc = df.mutate(band="cut(age, [18, 35, 65], ['<18', '18-34', '35-64', '65+'], left_closed=True)")
    assert res_lc["band"].to_list() == ["<18", "18-34", "35-64", "65+"]

    # Auto-generated interval labels when labels omitted
    res_auto = df.mutate(band="cut(age, [18, 35, 65])")
    assert res_auto["band"].to_list() == ["(-inf, 18]", "(-inf, 18]", "(18, 35]", "(65, inf]"]


def test_cut_negative_breaks_and_nulls_and_nan():
    df = pt.DataFrame({"x": [-5.0, 0.0, 5.0, None, float("nan")]})
    res = df.mutate(b="cut(x, [-1, 1], ['neg', 'zero', 'pos'])")
    assert res["b"].to_list() == ["neg", "zero", "pos", None, None]


def test_qcut_int_and_prob_list_and_grouped():
    df = pt.DataFrame({"grp": ["A", "A", "A", "A", "B", "B", "B", "B"], "v": [10, 20, 30, 40, 100, 200, 300, 400]})

    # Integer quantiles (4 quartiles) with custom labels
    res = df.mutate(q="qcut(v, 4, ['Q1', 'Q2', 'Q3', 'Q4'])")
    assert res["q"].to_list() == ["Q1", "Q1", "Q2", "Q2", "Q3", "Q3", "Q4", "Q4"]

    # Explicit probability breakpoints
    res_p = df.mutate(tier="qcut(v, [0.25, 0.75], ['Low', 'Mid', 'High'])")
    assert res_p["tier"].to_list() == ["Low", "Low", "Mid", "Mid", "Mid", "Mid", "High", "High"]

    # Grouped qcut: quartiles computed independently within each group
    res_g = df.by("grp").mutate(q="qcut(v, 2, ['Bottom', 'Top'])")
    assert res_g["q"].to_list() == ["Bottom", "Bottom", "Top", "Top", "Bottom", "Bottom", "Top", "Top"]


def test_qcut_allows_duplicates_by_default():
    # Zero-inflated / tied column should not crash with default allow_duplicates=True
    df = pt.DataFrame({"v": [0, 0, 0, 0, 0, 10, 20, 30]})
    res = df.mutate(q="qcut(v, 4)")
    assert res.shape == (8, 2)
    assert res["q"].null_count() == 0


def test_cut_and_qcut_validation_errors():
    df = pt.DataFrame({"age": [10, 20, 30, 40]})

    # Wrong label count (3 breaks require 4 labels, not 3)
    with pytest.raises(ValueError, match="expected 4 labels for 3 breaks"):
        df.mutate(b="cut(age, [18, 35, 65], ['a', 'b', 'c'])")

    # Unsorted breaks
    with pytest.raises(ValueError, match="strictly increasing"):
        df.mutate(b="cut(age, [65, 18])")

    # Invalid integer quantiles
    with pytest.raises(ValueError, match="must be >= 2"):
        df.mutate(q="qcut(age, 1)")

    # Out-of-range probability
    with pytest.raises(ValueError, match="strictly between 0 and 1"):
        df.mutate(q="qcut(age, [0.0, 0.5, 1.0])")


def test_cut_and_qcut_cli_mutate(tmp_path, capsys):
    pq = tmp_path / "people.parquet"
    pt.DataFrame({"name": ["A", "B", "C", "D"], "age": [12, 25, 45, 70]}).to(pq)

    rc = cli.main(
        [
            str(pq),
            "-mutate",
            "age_band = cut(age, [18, 35, 65], ['<18', '18-34', '35-64', '65+'], left_closed=True), q = qcut(age, 2, ['Low', 'High'])",
            "-head",
            "4",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "<18" in out
    assert "18-34" in out
    assert "35-64" in out
    assert "65+" in out
    assert "Low" in out
    assert "High" in out
