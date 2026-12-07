"""Tests for pt.set_option / pt.get_option / pt.reset_options and pt.eval_cli (zero IPython dependency)."""

from __future__ import annotations

import pytest

import pytae as pt


def test_set_get_reset_options(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTAE_HOME", str(tmp_path))
    pt.reset_options()

    # Keyword style
    opts = pt.set_option(max_rows=15, float_precision=2, comma=True)
    assert opts["max_rows"] == 15
    assert opts["float_precision"] == 2
    assert opts["comma"] is True
    assert pt.get_option("max_rows") == 15
    assert pt.get_option("comma") is True

    # Positional style
    pt.set_option("max_cols", 8)
    assert pt.get_option("max_cols") == 8

    # Applies to DataFrame repr
    df = pt.DataFrame({"val": [12345.6789]})
    rendered = repr(df)
    assert "12,345.68" in rendered

    # Persistence to PYTAE_HOME/config.json
    pt.set_option(float_precision=3, save=True)
    cfg_file = tmp_path / "config.json"
    assert cfg_file.exists()
    assert '"float_precision": 3' in cfg_file.read_text(encoding="utf-8")

    # Unknown option raises KeyError
    with pytest.raises(KeyError, match="Unknown pytae option"):
        pt.set_option("not_a_real_option", 1)

    with pytest.raises(KeyError, match="Unknown pytae option"):
        pt.get_option("not_a_real_option")

    # Reset restores defaults
    pt.reset_options()
    assert pt.get_option("max_rows") is None
    assert pt.get_option("comma") is False


def test_eval_cli_in_process_without_ipython():
    df = pt.sample("penguins")
    res = pt.eval_cli('data -filter "sex == \'Male\'" -select "species, island" -distinct', {"data": df})
    assert isinstance(res, pt.DataFrame)
    assert res.shape[1] == 2
    assert set(res.columns) == {"species", "island"}

    # Standalone SQL across multiple frames in namespace
    a = pt.DataFrame({"id": [1, 2], "v": [10, 20]})
    b = pt.DataFrame({"id": [2, 3], "w": [200, 300]})
    sql_res = pt.eval_cli(' -sql "SELECT a.id, a.v, b.w FROM a JOIN b ON a.id = b.id"', {"a": a, "b": b})
    assert isinstance(sql_res, pt.DataFrame)
    assert sql_res.shape == (1, 3)
    assert sql_res["w"][0] == 200
