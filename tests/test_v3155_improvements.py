"""Tests for v3.15.5 engineering, performance, and UX improvements:
1. Lazy pandas import & zero-overhead post-import accessor registration.
2. Polars-native diff + exportable row-level diff DataFrame (`as_df=True` / `-diff "...,rows"`).
3. "Did You Mean?" column typo diagnostics (fuzzy + case-insensitive).
4. Modular `pytae.engine` package with 100% `pytae.polars_engine` facade parity.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

import pytae as pt
from pytae import cli


def _run_py(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )


# ---------------------------------------------------------------------------
# 1. Lazy pandas import & post-import accessor hook
# ---------------------------------------------------------------------------


def test_import_pytae_and_polars_pipeline_does_not_load_pandas():
    proc = _run_py(
        "import sys, pytae as pt; "
        "df = pt.sample('penguins').filter('body_mass_g > 4000').by('species').agg(avg='mean(body_mass_g)'); "
        "a = pt.DataFrame({'id': [1, 2], 'v': [1.0, 2.0]}); "
        "b = pt.DataFrame({'id': [1, 2], 'v': [1.0, 3.0]}); "
        "_ = a.diff(b); "
        "_ = a.diff(b, as_df=True); "
        "assert 'pandas' not in sys.modules, f'pandas unexpectedly loaded!'; "
        "print('OK', df.shape)"
    )
    assert "OK (3, 2)" in proc.stdout


def test_pandas_accessor_registers_when_pandas_imported_after_pytae():
    proc = _run_py(
        "import pytae as pt; "
        "import pandas as pd; "
        "from pandas.testing import assert_frame_equal; "
        "pdf = pd.DataFrame({'a': [1, 2, 3], 'b': [10, 20, 30]}); "
        "res = pdf.pt.filter('a > 1'); "
        "assert_frame_equal(res, pd.DataFrame({'a': [2, 3], 'b': [20, 30]})); "
        "print('AFTER_OK', res.shape)"
    )
    assert "AFTER_OK (2, 2)" in proc.stdout


def test_pandas_accessor_registers_when_pandas_imported_before_pytae():
    proc = _run_py(
        "import pandas as pd; "
        "import pytae as pt; "
        "pdf = pd.DataFrame({'a': [1, 2, 3]}); "
        "res = pdf.pt.filter('a >= 2'); "
        "print('BEFORE_OK', res.shape)"
    )
    assert "BEFORE_OK (2, 1)" in proc.stdout


# ---------------------------------------------------------------------------
# 2. Polars-native diff + row-level diff DataFrame (`as_df=True` / `,rows`)
# ---------------------------------------------------------------------------


def test_diff_as_df_positional_and_tolerance():
    left = pt.DataFrame({"id": [1, 2, 3], "val": [10.0, 20.05, 30.0], "tag": ["a", "b", "c"]})
    right = pt.DataFrame({"id": [1, 2, 3], "val": [10.0, 20.00, 30.0], "tag": ["a", "b", "x"]})

    diff_df = left.diff(right, as_df=True)
    assert isinstance(diff_df, pt.DataFrame)
    assert diff_df.shape[0] == 2
    assert list(diff_df["_diff_status"]) == ["changed", "changed"]
    assert list(diff_df["_row_idx"]) == [1, 2]
    assert list(diff_df["_diff_cols"]) == ["val", "tag"]
    assert list(diff_df["val_left"]) == [20.05, 30.0]
    assert list(diff_df["val_right"]) == [20.00, 30.0]

    # With tol=0.1, row 1 (val diff 0.05) matches and only row 2 (tag diff) remains
    diff_tol = left.diff(right, tol=0.1, as_df=True)
    assert diff_tol.shape[0] == 1
    assert list(diff_tol["_row_idx"]) == [2]
    assert list(diff_tol["_diff_cols"]) == ["tag"]

    # Identical datasets return 0 rows
    empty_diff = left.diff(left, as_df=True)
    assert empty_diff.shape[0] == 0


def test_diff_as_df_key_aligned():
    left = pt.DataFrame({"id": [1, 2, 3], "val": [10.0, 25.0, 30.0]})
    right = pt.DataFrame({"id": [2, 3, 4], "val": [20.0, 30.0, 40.0]})

    diff_df = pt.diff(left, right, on="id", as_df=True)
    assert isinstance(diff_df, pt.DataFrame)
    statuses = dict(zip(diff_df["id"].to_list(), diff_df["_diff_status"].to_list()))
    assert statuses == {1: "added_in_left", 4: "removed_in_left", 2: "changed"}

    changed_row = diff_df.filter("_diff_status == 'changed'")
    assert changed_row.shape[0] == 1
    assert changed_row["_diff_cols"][0] == "val"
    assert changed_row["val_left"][0] == 25.0
    assert changed_row["val_right"][0] == 20.0


def test_cli_diff_rows_export_and_chaining(tmp_path, capsys):
    f1 = tmp_path / "left.parquet"
    f2 = tmp_path / "right.parquet"
    out_pq = tmp_path / "mismatches.parquet"

    pt.DataFrame({"id": [1, 2, 3], "val": [10.0, 25.0, 30.0]}).to(f1)
    pt.DataFrame({"id": [2, 3, 4], "val": [20.0, 30.0, 40.0]}).to(f2)

    rc = cli.main([str(f1), "-diff", f"{f2},on=id,rows", "-o", str(out_pq)])
    assert rc == 0
    assert out_pq.exists()
    exported = pt.read(out_pq)
    assert exported.shape[0] == 3
    assert set(exported["_diff_status"].to_list()) == {"added_in_left", "removed_in_left", "changed"}

    # Chaining downstream -filter on -diff ...,rows
    rc2 = cli.main([str(f1), "-diff", f"{f2},on=id,rows", "-filter", "_diff_status == 'changed'", "-shape"])
    assert rc2 == 0
    out = capsys.readouterr().out
    assert "(1," in out


# ---------------------------------------------------------------------------
# 3. "Did You Mean?" column typo diagnostics
# ---------------------------------------------------------------------------


def test_column_typo_diagnostics_fuzzy_and_case_insensitive():
    df = pt.sample("penguins")

    with pytest.raises(KeyError, match=r"did you mean 'species'\?"):
        df.by("specie").count()

    with pytest.raises(KeyError, match=r"did you mean 'species'\?"):
        df.distinct("SPECIES")

    with pytest.raises(KeyError, match=r"did you mean 'body_mass_g'\?"):
        df.dropna("body_mass")

    with pytest.raises(KeyError, match=r"did you mean 'body_mass_g'\?"):
        df.fillna(0, "body_mass")

    with pytest.raises(KeyError, match=r"did you mean 'body_mass_g'\?"):
        df.rename(body_mass="mass")

    with pytest.raises(KeyError, match=r"did you mean 'species'\?"):
        df.complete("specie", "island")

    with pytest.raises(KeyError, match=r"did you mean 'body_mass_g'\?"):
        df.dups("body_mass")

    with pytest.raises(KeyError, match=r"did you mean 'body_mass_g'\?"):
        df.outliers("body_mass")

    # Diff missing key suggestion
    msg = df.diff(df, on="specie")
    assert "did you mean 'species'?" in msg


# ---------------------------------------------------------------------------
# 4. Modular pytae.engine package & facade parity
# ---------------------------------------------------------------------------


def test_engine_submodules_and_polars_engine_facade_parity():
    import pytae.engine as engine
    import pytae.engine.core as eng_core
    import pytae.engine.expr as eng_expr
    import pytae.engine.filtering as eng_filtering
    import pytae.engine.relational as eng_relational
    import pytae.engine.reshape as eng_reshape
    import pytae.polars_engine as facade

    assert hasattr(eng_core, "_df_columns")
    assert hasattr(eng_filtering, "filter_polars")
    assert hasattr(eng_expr, "mutate_polars")
    assert hasattr(eng_reshape, "complete_polars")
    assert hasattr(eng_relational, "join_polars")

    for name in facade.__all__:
        assert getattr(facade, name) is getattr(engine, name)
