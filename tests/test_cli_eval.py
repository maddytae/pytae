"""Tests for pt.eval_cli (in-process CLI pipeline evaluation, zero IPython dependency)."""

from __future__ import annotations

import pytae as pt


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
