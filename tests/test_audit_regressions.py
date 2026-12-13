"""Regression tests for audited CLI, parsing, engine, reader, and alias/mask bug fixes."""

from __future__ import annotations

import polars as pl
import pytest

import pytae as pt
from pytae._cli_eval import eval_cli
from pytae.cli import main as cli_main
from pytae.cli_parsing import parse_input_target


def test_eval_cli_flag_validator_skips_option_values():
    """Option values starting with '-' or '--' must not be rejected as unknown flags."""
    df = pt.DataFrame({"a": [-5, 0, 5], "s": ["x", None, "y"]})
    ns = {"df": df}

    res_f = eval_cli('df -filter "a > 0"', ns)
    assert res_f._df["a"].to_list() == [5]

    res_fill = eval_cli('df -fillna "--"', ns)
    assert res_fill._df["s"].to_list() == ["x", "--", "y"]

    res_fill2 = eval_cli('df -fillna "-N/A"', ns)
    assert res_fill2._df["s"].to_list() == ["x", "-N/A", "y"]

    res_sql = eval_cli('df -sql "-- leading SQL comment\nSELECT a FROM data WHERE a > 0"', ns)
    assert res_sql._df["a"].to_list() == [5]


def test_eval_cli_standalone_sql_with_trailing_flags_and_concat_isolation():
    """Standalone -sql must honor trailing flags; -concat must not pull in unrelated namespace tables."""
    t1 = pt.DataFrame({"a": [1, 2, 3]})
    t2 = pt.DataFrame({"a": [4, 5]})
    t3 = pt.DataFrame({"a": [99]})
    ns = {"t1": t1, "t2": t2, "t3": t3}

    # Concat of t1 and t2 must have 5 rows (not 6 including t3!)
    res_c = eval_cli("t1 t2 -concat", ns)
    assert len(res_c._df) == 5

    # Standalone -sql with trailing -head 1 must return 1 row
    res_s = eval_cli('-sql "SELECT * FROM t1" -head 1', ns)
    assert len(res_s._df) == 1


def test_cli_rejects_i_with_o(tmp_path):
    """-i and -o must be mutually exclusive with a clear error."""
    pq = tmp_path / "in.parquet"
    pl.DataFrame({"a": [1, 2]}).write_parquet(pq)
    out = tmp_path / "out.csv"
    with pytest.raises(SystemExit) as exc:
        cli_main([str(pq), "-i", "-o", str(out)])
    assert exc.value.code != 0
    assert not out.exists()


def test_cli_compute_error_does_not_silently_fallback_to_raw_file(tmp_path):
    """A runtime Polars compute error in -mutate must NOT silently write raw unfiltered source."""
    pq = tmp_path / "bad.parquet"
    pl.DataFrame({"a": ["not_a_num", "2"], "b": [1, 5]}).write_parquet(pq)
    out = tmp_path / "out.parquet"
    with pytest.raises(SystemExit):
        cli_main([str(pq), "-filter", "b < 3", "-mutate", "x = int(a)", "-o", str(out)])
    assert not out.exists()


def test_cli_dropna_col_does_not_affect_subsequent_freq(capsys):
    """-dropna species -freq sex must NOT drop null rows of 'sex' when 'species' has no nulls."""
    rc = cli_main(["sample:penguins", "-dropna", "species", "-freq", "sex"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "null" in out.lower() or "none" in out.lower() or "11" in out


def test_cli_meta_on_sample_dataset(capsys):
    """sample:penguins -meta must resolve DATA_PATH instead of reporting File not found."""
    rc = cli_main(["sample:penguins", "-meta"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "File not found" not in out


def test_parse_input_target_preserves_hive_paths_and_urls():
    """Hive-partitioned paths and query-string URLs containing '=' must not be split as alias=path."""
    hive = parse_input_target("data/year=2024/part.parquet")
    assert hive["alias"] == "part"
    assert "year=2024" in hive["path"]

    url = parse_input_target("https://example.com/data.csv?token=abc")
    assert url["path"] == "https://example.com/data.csv?token=abc"

    aliased = parse_input_target("ord=orders.parquet")
    assert aliased["alias"] == "ord"


def test_readers_sep_tsv_glob_and_stdin_json_array(tmp_path):
    """pt.read() supports sep=, auto-detects .tsv/.dat, wraps globs in pt.DataFrame, and StdinReader handles JSON arrays."""
    from pytae.readers import StdinReader

    semi = tmp_path / "semi.csv"
    semi.write_text("a;b\n1;2\n3;4\n")
    df_semi = pt.read(semi, sep=";")
    assert isinstance(df_semi, pt.DataFrame)
    assert df_semi._df.columns == ["a", "b"]

    tsv = tmp_path / "data.tsv"
    tsv.write_text("x\ty\n10\t20\n")
    df_tsv = pt.read(tsv)
    assert isinstance(df_tsv, pt.DataFrame)
    assert df_tsv._df.columns == ["x", "y"]

    p1 = tmp_path / "p_1.parquet"
    pl.DataFrame({"k": [1, 2]}).write_parquet(p1)
    df_glob = pt.read(str(tmp_path / "p_*.parquet"))
    assert isinstance(df_glob, pt.DataFrame)

    sr = StdinReader(b'[{"a": 1},\n{"a": 2}]')
    assert len(sr.to_dataframe()) == 2


def test_engine_round_negative_rolling_center_pivot_and_fuzzy_zero_matches():
    """Verify round(x, -2), rolling_mean(x, 3, True), mixed-dtype pivot without r=, and 0-match fuzzy join."""
    df = pt.DataFrame({"x": [1234.0, 2345.0, 3456.0], "g": ["a", "a", "b"]})
    r = df.mutate("r = round(x, -2)")._df["r"].to_list()
    assert r == [1200.0, 2300.0, 3500.0]

    rm = df.mutate("m = rolling_mean(x, 3, True)")._df["m"].to_list()
    assert rm[0] is None and rm[2] is None and rm[1] == pytest.approx(2345.0)

    piv = df.pivot(c="g", v="n(), mean(x)")._df
    assert piv.shape[0] == 2

    left = pt.DataFrame({"k": ["zzzzzz"]})
    right = pt.DataFrame({"k": ["aaaaaa"], "v": [1]})
    fj = left.join(right, on="k", how="left", fuzzy=0.95)._df
    assert fj["v"].to_list() == [None]


def test_boolean_alias_mask_unmask_and_validate_pipeline(tmp_path):
    """Boolean columns must work cleanly in alias(), mask()/unmask(), and validate_pipeline()."""
    from pytae.validation import validate_pipeline

    df = pt.DataFrame({"flag": [True, False, None]})
    aliased = df.alias("flag=code")._df["flag"].to_list()
    assert aliased[0] != "true" and aliased[1] != "false" and aliased[2] is None

    vault = tmp_path / "vault.json"
    masked = pt.mask(df, "flag=tokenize", vault=vault)
    m_vals = masked._df["flag"].to_list()
    assert m_vals[0].startswith("flag_") and m_vals[1].startswith("flag_")

    unmasked = pt.unmask(masked, "flag", vault=vault)._df["flag"].to_list()
    assert unmasked == [True, False, None]

    # validate_pipeline maps bool -> pl.Boolean (not pl.Int64)
    res = validate_pipeline(lambda d: d, {"flag": bool})
    assert res._df.collect_schema()["flag"] == pl.Boolean
