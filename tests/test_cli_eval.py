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


def test_split_cli_tokens_preserves_windows_and_unc_backslashes():
    """Verify `_split_cli_tokens` does not strip Windows/UNC backslashes while respecting quotes."""
    from pytae._cli_eval import _split_cli_tokens

    assert _split_cli_tokens(r'C:\Users\maddy\sales.parquet -head 10') == [
        r"C:\Users\maddy\sales.parquet",
        "-head",
        "10",
    ]
    assert _split_cli_tokens(r'"\\server\share\sales.parquet" -filter "' + "sex == 'Male'" + '"') == [
        r"\\server\share\sales.parquet",
        "-filter",
        "sex == 'Male'",
    ]
    assert _split_cli_tokens(r'-filter "name == \"Alice\""') == [
        "-filter",
        'name == "Alice"',
    ]


def test_resolve_input_path_cross_platform_unc_and_msys(tmp_path, monkeypatch):
    """Verify fail-proof path resolution for Git Bash collapsed UNC, MSYS prefixes, and relative backslashes."""
    from pytae.cli_parsing import resolve_input_path

    existing_unc = {r"\\server\share\sales.parquet"}

    # 1. Git Bash double-quote collapsed `\\server\share\...` -> `\server\share\...` recovers UNC!
    assert (
        resolve_input_path(
            r"\server\share\sales.parquet",
            _force_nt=True,
            _exists_fn=lambda p: p in existing_unc,
        )
        == r"\\server\share\sales.parquet"
    )

    # 2. Forward-slash UNC `//server/share/sales.parquet` -> `\\server\share\sales.parquet`
    assert (
        resolve_input_path(
            "//server/share/sales.parquet",
            _force_nt=True,
            _exists_fn=lambda p: p in existing_unc,
        )
        == r"\\server\share\sales.parquet"
    )

    # 3. MSYS2 silently prefixed `/server/share/sales.parquet` with `C:/Program Files/Git/...`
    assert (
        resolve_input_path(
            "C:/Program Files/Git/server/share/sales.parquet",
            _force_nt=True,
            _exists_fn=lambda p: p in existing_unc,
        )
        == r"\\server\share\sales.parquet"
    )

    # 4. Relative Windows backslash path on POSIX resolves to forward-slash file when it exists
    sub = tmp_path / "subdir"
    sub.mkdir()
    pq = sub / "sales.parquet"
    pq.write_bytes(b"")
    monkeypatch.chdir(tmp_path)
    assert resolve_input_path(r"subdir\sales.parquet") == "subdir/sales.parquet"

    # 5. Non-existent ordinary filename falls back cleanly without false UNC promotion
    assert (
        resolve_input_path("missing.parquet", _force_nt=True, _exists_fn=lambda _p: False)
        == "missing.parquet"
    )
