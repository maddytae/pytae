"""Unit and integration tests for terminal-native interactive -explore."""

from __future__ import annotations

import re

import polars as pl
import pytest

from pytae.explore import _TAB_ACTIVE_STYLE
from pytae.explore import explore_dataframe as _raw_explore_dataframe


def explore_dataframe(*args, shell_mode: bool = False, **kwargs):
    """Test helper defaulting to `pytae>` mode for existing REPL tests."""
    return _raw_explore_dataframe(*args, shell_mode=shell_mode, **kwargs)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def test_tui_browser_smoke_with_keys(capsys):
    """Verify browse_dataframe renders, sorts columns, and exits cleanly via mock keys."""
    df = pl.DataFrame(
        {
            "id": [1, 2, 3, 4, 5],
            "val": [10.5, 20.0, 5.0, 30.0, 15.0],
            "name": ["apple", "banana", "cherry", "date", "elderberry"],
        }
    )

    # Sequence: down -> right -> sort asc -> sort desc -> sort off -> verify esc/q+down don't exit -> q q
    keys = iter(["down", "right", "s", "s", "s", "esc", "q", "down", "q", "q"])
    explore_dataframe(df, title="test_table", input_fn=lambda: next(keys))
    captured = capsys.readouterr()
    assert " test_table " in _strip_ansi(captured.out)
    assert "| (col 1/3)  │    >    " in _strip_ansi(captured.out)
    assert "\x1b[38;2;244;246;245;48;2;47;62;70m   >    \x1b[0m" in captured.out
    assert "Press q again to exit" in captured.out


def test_tui_browser_live_command_and_reset(capsys):
    """Verify live `:` Pytae CLI pipeline prompt, error resilience, history (↑/↓), and reset (`x`)."""
    df = pl.DataFrame(
        {
            "id": [1, 2, 3, 4, 5],
            "val": [10.5, 20.0, 5.0, 30.0, 15.0],
            "name": ["apple", "banana", "cherry", "date", "elderberry"],
        }
    )

    keys = iter([
        ":",
        *'-filter "val > 12"',
        "enter",
        "enter",
        # Multi-line pipeline on original raw_df (Enter = newline, 2nd Enter on blank line = run)
        ":",
        "\x15",  # Ctrl-U clears pre-filled command
        *'-select "name"',
        "enter",
        *"-head 2",
        "enter",
        "enter",
        # Recall previous command via Up arrow in history & run via Ctrl-D
        ":",
        "\x15",
        "up",
        "up",
        "\x04",
        # Invalid command keeps ':' open with buffer intact for easy in-place editing; Esc closes & saves draft
        ":",
        "\x15",
        *'-filter "nonexistent_col > 1"',
        "enter",
        "enter",
        "esc",
        # Direct descending sort on focused col
        "S",
        # Close [out] tab ('X') -> returns to raw cmd_test tab
        "X",
        "q", "q",
    ])
    explore_dataframe(df, title="cmd_test", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    plain_out = _strip_ansi(out)
    assert " cmd_test " in plain_out
    assert "| (col 1/3)  │    >    " in plain_out
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out
    assert "unknown column(s): 'nonexistent_col'" in out
    assert " cmd_test " in plain_out
    assert "| (col 1/3)  │    >    " in plain_out
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out
    assert "qq\x1b[0;90m Exit" in out


def test_tui_browser_column_stats_overlay(capsys):
    """Verify `i` toggles column stats for numeric and string columns."""
    df = pl.DataFrame(
        {
            "val": [10.0, 20.0, 30.0, None],
            "cat": ["a", "a", "b", "c"],
        }
    )

    # Open stats on numeric col 'val', close with 'esc', move right to 'cat', open stats, close with 'esc', quit
    keys = iter(["i", "esc", "right", "i", "esc", "q", "q"])
    explore_dataframe(df, title="stats_test", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "Column Stats :: 'val'" in out
    assert "Nulls: 1 (25.0%)" in out
    assert "Median:" in out
    assert "Column Stats :: 'cat'" in out
    assert "Top values:" in out


def test_tui_browser_copy_cell_col_and_row(capsys):
    """Verify `c` copies focused cell, `v` cycles Block -> Row -> Col, and `c` copies selection with headers."""
    df = pl.DataFrame(
        {
            "id": [1, 2],
            "val": [10.5, 20.0],
            "name": ["apple", "banana"],
        }
    )
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    # Move right to 'val':
    # 1) `c` -> single cell '10.5'
    # 2) `v`, `v`, `v`, `c`, `esc` -> Block -> Row -> Col -> copy full 'val' column -> Esc clears & stays on (0, 'val')
    # 3) `down`, `v`, `v`, `c`, `esc` -> Block -> Row -> copy full row 2 -> Esc clears & returns to anchor
    keys = iter(["right", "c", "v", "v", "v", "c", "esc", "down", "v", "v", "c", "esc", "q", "q"])
    explore_dataframe(df, title="copy_test", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert copied == [
        "10.5",
        "val\n10.5\n20.0",
        "id\tval\tname\n2\t20.0\tbanana",
    ]
    assert "Copied cell 'val'[1]" in out
    assert "Copied selection (2 rows x 1 cols)" in out
    assert "Copied selection (1 rows x 3 cols)" in out


def test_tui_browser_range_selection_shift_arrows_and_v(capsys):
    """Verify Shift+Arrows and `v` rectangular selection copy with headers via `c`."""
    df = pl.DataFrame(
        {
            "id": [1, 2, 3],
            "val": [10.5, 20.0, 30.0],
            "name": ["apple", "banana", "cherry"],
        }
    )
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    # 1. `v` Block from (0,0) -> (1,1): copy with headers ('c'), then Esc returns cursor to anchor (0,0)!
    # 2. Move to (1,1), press 'v', move down & right to (2,2): copy with headers ('c'), Esc returns to (1,1) ('20.0'), copy cell ('c')
    keys = iter([
        "v",
        "down",
        "right",
        "c",
        "esc",    # returns to anchor (0,0)
        "down",
        "right",  # move to (1,1)
        "v",
        "down",
        "right",  # extend to (2,2)
        "c",      # copy 2x2 selection (selection stays highlighted!)
        "esc",    # dismisses selection & returns cursor to anchor (1,1) = '20.0'
        "c",      # verify active cell is back at anchor ('20.0')!
        "q", "q",
    ])
    explore_dataframe(df, title="range_test", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert copied == [
        "id\tval\n1\t10.5\n2\t20.0",
        "val\tname\n20.0\tbanana\n30.0\tcherry",
        "20.0",
    ]
    assert "Selected: 2x2" in out
    assert "Copied selection (2 rows x 2 cols)" in out


def test_tui_browser_command_cursor_editing(capsys):
    """Verify Left/Right/Home/End/Backspace/Delete mid-string cursor editing in `:` prompt."""
    df = pl.DataFrame(
        {
            "id": [1, 2, 3, 4],
            "val": [5, 15, 25, 35],
        }
    )

    # Type '-filter "val > 99"', move left 3 chars (before 99"), delete '99', insert '20' -> matches 2 rows
    keys = iter([
        ":",
        *'-filter "val > 99"',
        "left",
        "left",
        "left",
        "delete",
        "delete",
        *"20",
        "end",
        "enter",
        "enter",
        "esc",
        "q", "q",
    ])
    explore_dataframe(df, title="cursor_test", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert '-filter "val > 20"' in out
    assert " cursor_test " in _strip_ansi(out)
    assert "| (col 1/2)  │    >    " in _strip_ansi(out)
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out


def test_tui_browser_copy_all_and_header_aware_row_limit(capsys):
    """Verify `a` copies entire filtered table with headers and enforces header-aware row cap."""
    df = pl.DataFrame(
        {
            "id": [1, 2, 3],
            "val": [10.0, 20.0, 30.0],
        }
    )
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    # With max_copy_rows=3:
    # - `a` on 3 rows needs 4 lines (header + 3 rows) -> blocked!
    # - Filter to 2 rows via `:` (`-filter "val >= 20"`), then `a` needs 3 lines (header + 2 rows) -> allowed!
    keys = iter([
        "a",
        ":",
        *'-filter "val >= 20"',
        "enter",
        "enter",
        "esc",
        "a",
        "q", "q",
    ])
    explore_dataframe(
        df,
        title="copy_all_test",
        input_fn=lambda: next(keys),
        clipboard_fn=_mock_copy,
        max_copy_rows=3,
    )
    out = capsys.readouterr().out
    assert "Table too large for clipboard (3 rows > 2 limit)" in out
    assert "Copied all (2 rows x 2 cols)" in out
    assert copied == [
        "id\tval\n2\t20.0\n3\t30.0",
    ]


def test_tui_browser_multi_table_tabs_and_cross_table_join(capsys):
    """Verify multi-table tabs (`[` / `]`) and cross-table `-join` / `-sql` inside `:`."""
    ord_df = pl.DataFrame({"order_id": [101, 102], "cid": [1, 2], "amt": [50, 75]})
    cust_df = pl.DataFrame({"cid": [1, 2], "name": ["Alice", "Bob"]})

    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    # Start on [ord], switch right to [cust] with ']', switch back with '[', run cross-table -join, copy all ('A'), quit
    keys = iter([
        "\t",
        "shift_tab",
        ":",
        *'-join "left=ord, right=cust, on=cid, how=left"',
        "enter",
        "enter",
        "esc",
        "a",
        "q", "q",
    ])
    explore_dataframe(
        {"ord": ord_df, "cust": cust_df},
        input_fn=lambda: next(keys),
        clipboard_fn=_mock_copy,
    )
    out = capsys.readouterr().out
    plain_out = _strip_ansi(out)
    assert f"{_TAB_ACTIVE_STYLE} ord \x1b[0m" in out
    assert " ord | cust " in plain_out
    assert f"{_TAB_ACTIVE_STYLE} cust \x1b[0m" in out
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out
    assert copied == ["order_id\tcid\tamt\tname\n101\t1\t50\tAlice\n102\t2\t75\tBob"]


def test_tui_browser_many_tabs_windowing():
    """Verify tab bar windows cleanly when >10 tables are loaded."""
    from pytae.explore import _format_tab_bar

    names = [f"table_{i}" for i in range(1, 16)]
    bar = _format_tab_bar(names, active_idx=7, max_chars=36)
    assert "▸table_8" in bar
    assert "(8/15)" in bar
    assert "…" in bar


def test_cli_multi_file_explore_dispatch_and_retired_browse(capsys):
    """Verify `pytae sample:penguins sample:tips -i` works and retired `-browse`/`-explore` redirect."""
    from pytae import cli

    rc = cli.main(["sample:penguins", "sample:tips", "-i"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "penguins (344 rows x 7 cols)" in out

    with pytest.raises(SystemExit) as exc:
        cli.main(["sample:penguins", "-browse"])
    assert exc.value.code == 2
    assert "'-browse' has been retired; use '-i' instead" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc2:
        cli.main(["sample:penguins", "-explore"])
    assert exc2.value.code == 2
    assert "'-explore' has been renamed to '-i'" in capsys.readouterr().err


def test_tui_browser_tab_assignment_from_file_and_pipeline(tmp_path, capsys):
    """Verify `name = file.parquet` and `name = -select ...` create usable tabs inside `:`."""
    extra_pq = tmp_path / "extra.parquet"
    pl.DataFrame({"id": [1, 2], "tag": ["x", "y"]}).write_parquet(extra_pq)

    base_df = pl.DataFrame({"id": [1, 2, 3], "val": [10, 20, 30]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        # 1. Create tab 'sub' from a pipeline (pytae> stays open after execution!)
        ":",
        *'sub = -filter "val >= 20" -select "id, val"',
        "enter",
        "enter",
        # 2. Load external file into tab 'ext' directly without re-pressing ':'
        *f"ext = {extra_pq}",
        "enter",
        "enter",
        # 3. Join the two newly created tabs, Esc back to table, and copy result
        *'-join "left=sub, right=ext, on=id, how=inner"',
        "enter",
        "enter",
        "esc",
        "a",
        "q", "q",
    ])
    explore_dataframe(base_df, title="base", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    plain_out = _strip_ansi(out)
    assert " sub " in plain_out
    assert " ext " in plain_out
    assert copied == ["id\tval\ttag\n2\t20\ty"]


def test_explore_close_tab_with_drop(capsys):
    """Verify `:drop` closes active tabs all the way down to empty canvas and `X` does nothing."""
    df1 = pl.DataFrame({"a": [1, 2]})
    df2 = pl.DataFrame({"b": [3, 4]})

    # Start on [t1], `X` must NOT close; `:drop` closes t1 -> switches to t2; `:drop` closes t2 -> empty canvas
    keys = iter(["X", ":", *":drop", "\x04", *":drop", "\x04", "esc", "q", "q"])
    explore_dataframe({"t1": df1, "t2": df2}, input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    plain_out = _strip_ansi(out)
    assert " t2 " in plain_out
    assert "browse/" in plain_out


def test_explore_hist_and_freq_render_in_grid(capsys):
    """Verify `: -hist <col>` and `: -freq <col>` render directly as tables inside `-explore`."""
    import pytae as pt

    df = pt.sample("penguins")._df
    keys = iter([
        ":",
        *"-hist body_mass_g",
        "enter",
        "enter",
        *"-freq species",
        "enter",
        "enter",
        "esc",
        "q", "q",
    ])
    explore_dataframe(df, title="penguins", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "Distribution" in out
    assert "Adelie" in out
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out


def test_explore_shell_bang_commands(tmp_path, capsys, monkeypatch):
    """Verify `!pwd`, `!cd`, and multi-line `!` shell commands work inside `:`."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "alpha.txt").write_text("a")
    (tmp_path / "beta.txt").write_text("b")

    df = pl.DataFrame({"x": [1, 2]})
    keys = iter([
        ":",
        *"!pwd",
        "enter",
        "enter",
        *"!ls -1",
        "enter",
        "enter",
        "esc",  # dismiss multi-line shell output overlay
        "q", "q",
    ])
    explore_dataframe(df, title="shell_test", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert str(tmp_path.resolve())[:40] in out
    assert "alpha.txt" in out
    assert "beta.txt" in out


def test_explore_scatter_renders_in_bottom_drawer(capsys):
    """Verify `: -scatter` renders its multi-line ASCII plot cleanly in the bottom drawer."""
    import pytae as pt

    df = pt.sample("penguins")._df
    keys = iter([
        ":",
        *"-scatter bill_length_mm:bill_depth_mm",
        "enter",
        "enter",
        "esc",
        "q", "q",
    ])
    explore_dataframe(df, title="penguins", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "bill_depth_mm" in out
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out


def test_explore_retains_out_tab_across_tab_switches(capsys):
    """Verify unassigned `:` goes to `[out]` tab while `[t1]` stays raw, and `X` closes `[out]`."""
    df1 = pl.DataFrame({"id": [1, 2, 3], "val": [10, 20, 30]})
    df2 = pl.DataFrame({"k": ["a", "b"]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    # Filter t1 -> opens [out] (2 rows); switch to t1 ('[' -> t2, '[' -> t1), copy t1 ('A' -> 3 raw rows!);
    # switch back to [out] (']' -> t2, ']' -> out), copy [out] ('A' -> 2 rows!);
    # switch to t1 and press 'x' -> closes [out] safely without closing t1!
    keys = iter([
        ":",
        *'-filter "val >= 20"',
        "enter",
        "enter",
        "esc",
        "\x0f",   # jump to [output] (already on [output], stays)
        "shift_tab",  # > -> browse/
        "shift_tab",  # browse/ -> t1
        "a",      # copy t1 (full 3 rows)
        "\t",     # Tab cycles real tables only (t1 -> t2, skipping [output]!)
        "\t",     # t2 -> t1
        "\x0f",   # jump back to [output] (still retained: 2 filtered rows!)
        "a",      # copy [output]
        ":", *":drop", "\x04", "esc",  # clear [output] (frees RAM, stays pinned, returns to t1)
        "a",      # copy t1 (full 3 rows)
        "q", "q",
    ])
    explore_dataframe({"t1": df1, "t2": df2}, input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    assert copied == [
        "id\tval\n1\t10\n2\t20\n3\t30",
        "id\tval\n2\t20\n3\t30",
        "id\tval\n1\t10\n2\t20\n3\t30",
    ]


def test_explore_tab_completion_enter_peek_and_slash_find(capsys):
    """Verify Tab completion in `:`, Enter full cell peek, and `/` 3-scope find (`Tab` cycles col -> all -> header)."""
    long_text = "prefix_" + ("X" * 60) + "_suffix"
    df = pl.DataFrame(
        {
            "survived": [1, 0, 1, 0],
            "embarked": ["C", "S", "Q", "S"],
            "note": ["short", long_text, "target_alpha", "target_beta"],
            "body_mass_g": [3000, 4000, 5000, 6000],
        }
    )
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        # 1. Jump to column 'embarked' via `/` + Tab + Tab (header scope)
        "/",
        "\t",
        "\t",
        *"em",
        "enter",
        # 2. Search 'S' in focused col 'embarked' (must stay on 'embarked', NOT jump to 'survived'!)
        "/",
        *"S",
        "enter",
        "c",  # copies 'S' from embarked[2]
        # 3. Search 'target_' anywhere via `/` + Tab (all scope), jump to next match with 'n', copy cell -> 'target_beta'
        "/",
        "\t",
        *"target_",
        "enter",
        "n",
        "c",
        # 4. Move up to row 2 ('long_text') in 'note', press Enter to peek full untruncated cell, then Esc
        "up",
        "up",
        "enter",
        "esc",
        # 5. Inside `:`, Tab-complete '-filt' -> '-filter' and 'body_m' -> 'body_mass_g' and run!
        ":",
        *"-filt",
        "\t",
        *' "body_m',
        "\t",
        *' >= 5000"',
        "enter",
        "enter",
        "esc",
        "q", "q",
    ])
    explore_dataframe(df, title="ux_test", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert "Cell 'note'[2]:" in out
    assert "_suffix" in out
    assert copied == ["S", "target_beta"]
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out


def test_explore_find_column_cycles_substring_matches(capsys):
    """Verify `/` Jump to column matches both `col_a` and `col_a_x` and cycles via `n`/`N`."""
    df = pl.DataFrame(
        {
            "id": [1, 2],
            "col_a": ["a1", "a2"],
            "other": ["o1", "o2"],
            "col_a_x": ["ax1", "ax2"],
        }
    )
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "down",  # move to row 2 (index 1)
        "/",
        "\t",  # all
        "\t",  # header (Jump to column)
        *"col_a",
        "enter",  # lands on exact match 'col_a', row 2 stays intact
        "c",  # copies 'a2'
        "n",  # cycles to 'col_a_x', row 2 stays intact
        "c",  # copies 'ax2'
        "N",  # cycles back to 'col_a'
        "c",  # copies 'a2'
        "q", "q",
    ])
    explore_dataframe(df, title="col_find", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert copied == ["a2", "ax2", "a2"]
    assert "Column 1/2: 'col_a'" in out
    assert "Column 2/2: 'col_a_x'" in out


def test_explore_bare_empty_launch_help_overlay_and_ram_free(capsys):
    """Verify bare `pytae -i` (empty start), `?` help overlay, and RAM-freeing notice on `X`."""
    from pytae import cli

    # Non-TTY CLI invocation of bare `pytae -i` exits cleanly with message
    rc = cli.main(["-i"])
    assert rc == 0
    assert "interactive terminal required" in capsys.readouterr().out

    # Interactive empty canvas starts in `:` prompt; load two tabs, open `?` help, close one with `X`
    keys = iter([
        *"p = sample:penguins",
        "enter",
        "enter",
        *"t = sample:tips",
        "enter",
        "enter",
        "esc",
        "?",  # open quick help
        "?",  # close quick help
        ":", *":drop t", "\x04", "esc",  # close tab 't' and free its RAM
        "q", "q",
    ])
    explore_dataframe(None, title="pytae", allow_empty=True, input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "browse/" in out
    assert "Arrows / h,j,k,l" in out
    assert " p " in _strip_ansi(out)


def test_explore_ctrl_w_tab_switches_target_table(capsys):
    """Verify switching tabs via Ctrl+w + Tab updates `target:` automatically (ignoring [out])."""
    ord_df = pl.DataFrame({"order_id": [1, 2], "amt": [10, 50]})
    cust_df = pl.DataFrame({"cid": [1, 2], "name": ["Alice", "Bob"]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        ":",          # opens on 'ord' (target: ord)
        "\x17",       # Ctrl+w -> Terminal -> table focus
        "tab",        # Tab -> switch to 'cust' (target automatically becomes 'cust')
        ":",          # : -> back to pytae> terminal
        *'-filter "name == \'Bob\'"',
        "enter",
        "enter",
        "esc",
        "a",          # copy resulting [out] table -> should be the filtered 'cust' row!
        "q", "q",
    ])
    explore_dataframe({"ord": ord_df, "cust": cust_df}, input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert f"{_TAB_ACTIVE_STYLE} cust \x1b[0m" in out  # target table keeps active pill while viewing `>`
    assert "target:" not in out
    assert " pytae> " in out
    assert copied == ["cid\tname\n2\tBob"]


def test_explore_persistent_cmd_history_and_cap(tmp_path, capsys, monkeypatch):
    """Verify `:` history persists across sessions and respects the cap (default 10,000)."""
    from pytae.explore import _DEFAULT_HISTORY_LIMIT, _load_cmd_history, _save_cmd_history

    assert _DEFAULT_HISTORY_LIMIT == 10_000
    hist_file = tmp_path / "history.json"
    df = pl.DataFrame({"x": [1, 2, 3]})

    # Session 1: run a filter command, exit
    keys1 = iter([":", *'-filter "x >= 2"', "enter", "enter", "esc", "q", "q"])
    explore_dataframe(df, title="h1", input_fn=lambda: next(keys1), history_path=hist_file)
    assert _load_cmd_history(hist_file) == ['-filter "x >= 2"']

    # Session 2: press ':' -> Up arrow recalls Session 1's command -> run via Ctrl+d
    keys2 = iter([":", "up", "\x04", "esc", "q", "q"])
    explore_dataframe(df, title="h2", input_fn=lambda: next(keys2), history_path=hist_file)
    out = capsys.readouterr().out
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out

    # Cap enforcement via PYTAE_HISTORY_SIZE
    monkeypatch.setenv("PYTAE_HISTORY_SIZE", "3")
    _save_cmd_history(["cmd1", "cmd2", "cmd3", "cmd4", "cmd5"], hist_file)
    assert _load_cmd_history(hist_file) == ["cmd3", "cmd4", "cmd5"]


def test_explore_tab_completion_with_spaced_column_names():
    """Verify Tab completion handles column names containing spaces (e.g. `col first`)."""
    from pytae.explore import _complete_cmd_token

    cols = ["col first", "col second", "foo_bar", "flag_x"]
    # 1. Trailing space after `col ` lists all matching spaced columns
    b1, c1, msg1 = _complete_cmd_token('-pivot "r=col ', len('-pivot "r=col '), cols, ["t1"])
    assert b1 == '-pivot "r=col '
    assert "col first" in msg1 and "col second" in msg1

    # 2. Typing `f` after `col ` completes specifically to `col first` (not `foo_bar`/`flag_x`)
    b2, c2, msg2 = _complete_cmd_token('-pivot "r=col f', len('-pivot "r=col f'), cols, ["t1"])
    assert b2 == '-pivot "r=col first'
    assert c2 == len(b2)
    assert msg2 == ""

    # 3. Works after comma + space (`-select "foo_bar, col s`) and inside backticks
    b3, _, _ = _complete_cmd_token('-select "foo_bar, col s', len('-select "foo_bar, col s'), cols, ["t1"])
    assert b3 == '-select "foo_bar, col second'

    b4, _, _ = _complete_cmd_token('-filter "`col f', len('-filter "`col f'), cols, ["t1"])
    assert b4 == '-filter "`col first'

    # 4. Normal multi-word expressions still fall back to single-word completion
    b5, _, msg5 = _complete_cmd_token('-filter "foo_bar > 1 and f', len('-filter "foo_bar > 1 and f'), cols, ["t1"])
    assert "foo_bar" in msg5 and "flag_x" in msg5


def test_cli_single_file_i_uses_alias_or_stem_not_full_path(tmp_path, capsys):
    """Verify `pytae data=/long/path/sales.parquet -i` shows `data` and `/long/path/sales.parquet` shows `sales`."""
    from pytae import cli

    nested = tmp_path / "very" / "deep" / "folder"
    nested.mkdir(parents=True)
    pq_path = nested / "sales.parquet"
    pl.DataFrame({"x": [1, 2]}).write_parquet(pq_path)

    # Explicit alias -> shows `data`, never the full path
    rc1 = cli.main([f"data={pq_path}", "-i"])
    assert rc1 == 0
    out1 = capsys.readouterr().out
    assert "--- data (2 rows x 1 cols) ---" in out1
    assert str(nested) not in out1

    # No alias -> shows stem `sales` (not `sales.parquet`, not full path)
    rc2 = cli.main([str(pq_path), "-i"])
    assert rc2 == 0
    out2 = capsys.readouterr().out
    assert "--- sales (2 rows x 1 cols) ---" in out2
    assert "sales.parquet" not in out2
    assert str(nested) not in out2


def test_explore_user_table_named_data_not_clobbered_by_active_tab():
    """Verify a user table named `data` is not overwritten by the active tab `t` inside `:`."""
    from pytae.explore import _load_or_eval_tab_rhs

    data_df = pl.DataFrame(
        {
            "col_r": ["r1", "r1", "r2"],
            "col_c": ["c1", "c2", "c1"],
            "col_v": [10, 20, 30],
        }
    )
    t_df = pl.DataFrame({"other_only": [1, 2]})

    # Active locked tab is `t`, while user runs `t = data -pivot "r=col_r,c=col_c,v=col_v"`
    res, err = _load_or_eval_tab_rhs(
        t_df,
        'data -pivot "r=col_r,c=col_c,v=col_v"',
        tables={"data": data_df, "t": t_df},
    )
    assert err is None
    assert res is not None
    assert set(res.columns) == {"col_r", "c1", "c2"}
    assert res.shape == (2, 3)


def test_explore_ctrl_r_history_search_and_col_paging(tmp_path, capsys):
    """Verify `Ctrl+r` searches command history inside `:` and `<` / `>` page columns on wide tables."""
    hist_file = tmp_path / "history.json"
    hist_file.write_text('["-select \\"c1, c2\\"", "-filter \\"c1 > 0\\"", "-head 1"]\n', encoding="utf-8")

    # Wide table with 12 columns so `<` / `>` page-scroll across columns
    wide_df = pl.DataFrame({f"c{i}": [i, i + 10] for i in range(1, 13)})
    keys = iter([
        "]",  # page right across columns
        "[",  # page back to col 1
        ":",
        "\x12",  # Ctrl+r: enter history search
        *"filt",  # matches `-filter "c1 > 0"`
        "enter",  # accept match into pytae> buffer
        "\x04",  # execute via Ctrl+d
        "esc",
        "q", "q",
    ])
    explore_dataframe(wide_df, title="wide", input_fn=lambda: next(keys), history_path=hist_file)
    out = capsys.readouterr().out
    assert "History search> filt" in out
    assert "col 1/12)" in out
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out


def test_explore_comma_pct_bps_decimal_formatting_and_wysiwyg_copy(capsys):
    """Verify `,`, `p` (pct->bps->raw), `.` format active col, WYSIWYG copy works, and `v` shows live math."""
    df = pl.DataFrame(
        {
            "year": [2024, 2025],
            "amt": [142857392.45819, 100.0],
            "rate": [0.004523, 0.125],
        }
    )
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "right",  # move to 'amt' (leave 'year' unformatted!)
        ",",  # comma ON for 'amt' -> 142,857,392.46
        ".",  # 0dp for 'amt' -> 142,857,392
        "c",  # WYSIWYG copy cell -> '142,857,392'
        "right",  # move to 'rate'
        "p",  # 1st p -> pct: 0.45%
        "c",  # WYSIWYG copy -> '0.45%'
        "p",  # 2nd p -> bps: 45.23 bps
        "c",  # WYSIWYG copy -> '45.23 bps'
        "v", "v", "c", "esc",  # WYSIWYG row copy -> 'year\tamt\trate\n2024\t142,857,392\t45.23 bps'
        "left",  # back to 'amt'
        "m",  # K -> 142,857K (0dp still active!)
        "m",  # M -> 143M
        "c",  # WYSIWYG copy -> '143M'
        "0",  # 1st '0' resets ONLY 'amt' back to raw
        "0",  # 2nd '0' resets ALL remaining columns ('rate') back to raw
        "v", "v", "c", "esc",  # raw row copy -> 'year\tamt\trate\n2024\t142857392.45819\t0.004523'
        "v",  # start visual range selection at (0, amt)
        "down",  # select both rows of 'amt'
        "esc",
        "q", "q",
    ])
    explore_dataframe(df, title="fmt_test", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert "2,024" not in out  # 'year' stays unformatted!
    assert "142,857,392.46" in out
    assert "0.45%" in out
    assert "45.23 bps" in out
    assert "143M" in out
    assert "Reset format for 'amt' to raw" in out
    assert "Reset all column formats to raw" in out
    assert "Count: 2, Sum: 142,857,492.46, Avg: 71,428,746.23" in out
    assert copied == [
        "142,857,392",
        "0.45%",
        "45.23 bps",
        "year\tamt\trate\n2024\t142,857,392\t45.23 bps",
        "143M",
        "year\tamt\trate\n2024\t142857392.45819\t0.004523",
    ]


def test_explore_per_tab_formats_isolated(tmp_path):
    """Verify formatting is isolated per tab across Tab switches."""
    pq = tmp_path / "sales.parquet"
    pl.DataFrame({"amt": [1_500_000.0, 2_000_000.0]}).write_parquet(pq)
    fees_df = pl.DataFrame({"amt": [25.0, 50.0]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "m",   # K
        "m",   # M -> 1.50M on sales
        "c",          # copies '1.50M'
        "tab",        # switch to 'fees' tab
        "c",          # 'amt' in fees must stay raw '25.0'!
        "tab",        # fees -> browse/
        "tab",        # browse/ -> sales
        "c",          # 'amt' in sales still formatted '1.50M'!
        "q", "q",
    ])
    explore_dataframe(
        {"sales": pl.read_parquet(pq), "fees": fees_df},
        input_fn=lambda: next(keys),
        clipboard_fn=_mock_copy,
    )
    assert copied == ["1.50M", "25.0", "1.50M"]


def test_explore_text_case_toggle_t_with_trim_and_reset(capsys):
    """Verify `t` cycles string columns through UPPER -> lower -> Proper (auto-trimmed) -> raw, with WYSIWYG copy."""
    df = pl.DataFrame({"city": ["  new YORK  ", "san francisco"]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "c",  # raw: preserves dirty whitespace so you can spot it
        "t",  # UPPER (trimmed)
        "c",
        "t",  # lower (trimmed)
        "c",
        "t",  # Proper (trimmed)
        "c",
        "0",  # reset back to raw
        "c",
        "q", "q",
    ])
    explore_dataframe(df, title="str_test", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert "NEW YORK" in out
    assert "New York" in out
    assert copied == ["  new YORK  ", "NEW YORK", "new york", "New York", "  new YORK  "]


def test_explore_find_column_jump_always_scrolls_into_view(capsys):
    """Verify `/` Jump-to-column + `n`/`N` always brings the matched wide column on-screen."""
    data: dict[str, list[object]] = {}
    # 10 narrow columns first so initial visible_cols count is large (~6 cols)
    for i in range(10):
        data[f"c{i}"] = [i, i + 1]
    # Followed by wide filler + wide matching columns (only ~2 fit per 80-col screen)
    expected_hits: list[tuple[str, str]] = []
    for k in range(1, 6):
        data[f"wide_filler_{k:02d}_aaaaaaaaaaaa"] = [f"filler_val_{k:02d}_aaaaaaaaaa", "x"]
        col_name = f"abc_wide_col_{k:02d}_target_xx"
        cell_val = f"MATCH_VAL_{k:02d}"
        data[col_name] = [cell_val, "y"]
        expected_hits.append((col_name, cell_val))

    df = pl.DataFrame(data)
    keys = iter([
        "/",
        "\t",  # col -> all
        "\t",  # all -> header (Jump to column)
        "a",
        "b",
        "c",
        "enter",  # match 1/5
        "n",      # match 2/5
        "n",      # match 3/5
        "n",      # match 4/5
        "n",      # match 5/5
        "N",      # back to match 4/5
        "q", "q",
    ])
    explore_dataframe(df, title="wide_tbl", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    frames = out.split("\x1b[H")
    for idx, (col_name, cell_val) in enumerate(expected_hits, start=1):
        # Find the frame where Column idx/5 is active
        matching_frames = [f for f in frames if f"Column {idx}/5: '{col_name}'" in f]
        assert matching_frames, f"Expected status for match {idx}/5 ({col_name})"
        # The matched column's header and cell value must be visibly rendered in that exact frame
        assert col_name[:18] in matching_frames[-1], f"Header '{col_name}' off-screen on match {idx}/5"
        assert cell_val in matching_frames[-1], f"Cell '{cell_val}' off-screen on match {idx}/5"


def test_explore_quick_filter_f_cycle_stack_nulls_and_clear_F(capsys):
    """Verify `f` cycles == -> != (keeping nulls) -> clear, stacks across cols, handles nulls, and `F` clears all."""
    df = pl.DataFrame(
        {
            "species": ["Adelie", "Gentoo", "Gentoo", None],
            "island": ["Torgersen", "Biscoe", "Dream", "Biscoe"],
            "mass": [3700, 5000, 4800, 4200],
        }
    )
    other = pl.DataFrame({"species": ["Chinstrap"], "island": ["Dream"], "mass": [3900]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "down",   # row 1: species='Gentoo', island='Biscoe'
        "f",      # 1st f on species: species == 'Gentoo' (2 rows)
        "a",      # copy filtered table (2 rows)
        "right",  # move to island ('Biscoe')
        "f",      # stack island == 'Biscoe' (1 row: Gentoo + Biscoe)
        "a",      # copy stacked table (1 row)
        "left",   # back to species
        "f",      # 2nd f on species: flip to species != 'Gentoo' (with island=='Biscoe' -> keeps None/Biscoe row!)
        "a",      # copy (1 row: None, Biscoe, 4200)
        "\t",     # switch to tab 2 ('other'): must NOT be filtered
        "a",      # copy tab 2 (1 row: Chinstrap)
        "\t",     # other -> browse/
        "\t",     # browse/ -> back to tab 1: filters must still be active
        "F",      # clear all quick filters (back to 4 rows)
        "a",      # copy all 4 rows
        "down",
        "down",
        "down",   # row 3: species=None
        "f",      # 1st f on null: species is null (1 row)
        "a",
        "f",      # 2nd f on null: species not null (3 rows)
        "a",
        "f",      # 3rd f on null: clear (4 rows)
        "q", "q",
    ])
    explore_dataframe(
        df,
        title="penguins",
        tables={"penguins": df, "other": other},
        input_fn=lambda: next(keys),
        clipboard_fn=_mock_copy,
    )
    out = capsys.readouterr().out
    assert "-filter \"species == 'Gentoo'\" (2 r · Ctrl+y copy)" in out
    assert "-filter \"species == 'Gentoo' and island == 'Biscoe'\" (1 r · Ctrl+y copy)" in out
    assert "-filter \"species != 'Gentoo' and island == 'Biscoe'\" (1 r · Ctrl+y copy)" in out
    assert "Cleared all filters (4 r)" in out
    assert '-filter "species.isna()" (1 r · Ctrl+y copy)' in out
    assert '-filter "species.notna()" (3 r · Ctrl+y copy)' in out
    # Verify exact row counts copied at each stage (data rows + 1 header line)
    assert [len(c.splitlines()) - 1 for c in copied] == [2, 1, 1, 1, 4, 1, 3]
    # Verify species != 'Gentoo' kept the null row!
    assert copied[2] == "species\tisland\tmass\n\tBiscoe\t4200"


def test_explore_cumulative_sort_s_and_clear_S(capsys):
    """Verify `s` cycles asc->desc->remove cumulatively across cols, shows priority marks, and `S` clears all."""
    df = pl.DataFrame(
        {
            "grp": ["B", "A", "B", "A"],
            "val": [10, 20, 30, 5],
        }
    )
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "s",      # 1st tap on grp -> grp (asc)
        "right",  # move to val
        "s",      # 1st tap on val -> grp (asc), val (asc)
        "s",      # 2nd tap on val -> grp (asc), val (desc)
        "\x19",   # Ctrl+y copies runnable -arrange snippet
        "a",      # copy sorted table: A/20, A/5, B/30, B/10
        "s",      # 3rd tap on val -> remove val; grp (asc) remains
        "s",      # add val (asc) again
        "S",      # clear all sorts -> original order B/10, A/20, B/30, A/5
        "a",      # copy original order
        "q", "q",
    ])
    explore_dataframe(df, title="sort_tbl", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert '-arrange "grp"' in out
    assert '-arrange "grp, val"' in out
    assert '-arrange "grp, val desc"' in out
    assert "▲1" in out
    assert "▼2" in out
    assert "Cleared all sorts" in out
    assert copied[0] == '-arrange "grp, val desc"'
    assert copied[1] == "grp\tval\nA\t20\nA\t5\nB\t30\nB\t10"
    assert copied[2] == "grp\tval\nB\t10\nA\t20\nB\t30\nA\t5"


def test_explore_i_stats_and_second_tap_freq_or_hist(capsys):
    """Verify `i` opens inline stats drawer and 2nd tap `i` opens freq (non-numeric) or hist (numeric) in 'result'."""
    df = pl.DataFrame(
        {
            "grp": ["A", "B", "A", "A", "C"] * 20,
            "score": [float(i) if i % 25 != 0 else None for i in range(100)],
        }
    )
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "i",      # 1st tap on 'grp' -> inline stats drawer
        "i",      # 2nd tap on 'grp' -> full freq in 'result' tab
        "a",      # copy '>' with headers
        "tab",    # > -> browse/
        "tab",    # browse/ -> main tab
        "right",  # focus 'score' (numeric)
        "i",      # 1st tap on 'score' -> inline stats drawer
        "i",      # 2nd tap on 'score' -> full 10-bin hist in 'result' tab
        "a",      # copy 'result' with headers
        "q", "q",
    ])
    explore_dataframe(df, title="bd_tbl", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert "Freq of 'grp' (3 rows from 100 r)" in out
    assert "Hist of 'score' (11 rows from 100 r)" in out
    # Non-numeric freq: header + A(60, 60.0%), B(20), C(20)
    cat_lines = copied[0].splitlines()
    assert cat_lines[0] == "grp\tcount\tpct\tcum_pct\tbar"
    assert cat_lines[1].startswith("A\t60\t60.0\t60.0\t")
    # Numeric hist: header + 10 equal-width bins + (null/NaN) row
    num_lines = copied[1].splitlines()
    assert num_lines[0] == "bin\tcount\tpct\tcum_pct\tbar"
    assert any("(null/NaN)\t4\t4.0\t" in ln for ln in num_lines)


def test_explore_zoom_z_jump_hash_and_save_w(tmp_path, capsys):
    """Verify `z` zooms column width, `#` jumps to row/col, and `w` saves active filtered/sorted view."""
    long_val = "PREFIX_" + ("X" * 45) + "_END"  # 56 chars (> 38 cap)
    df = pl.DataFrame(
        {
            "id": list(range(1, 61)),
            "tag": ["keep" if i % 2 == 0 else "drop" for i in range(1, 61)],
            "notes": [long_val if i == 1 else f"row_{i}" for i in range(1, 61)],
        }
    )
    out_csv = tmp_path / "nested" / "subset.csv"
    out_pq = tmp_path / "subset.parquet"

    keys = iter([
        "right",
        "right",  # focus 'notes' (col 3)
        "z",      # zoom 'notes' -> full 56-char string visible
        "z",      # unzoom 'notes'
        "G",
        *list("50,tag"),
        "enter",  # jump to row 50, col 'tag' (value 'keep')
        "f",      # filter tag == 'keep' (30 rows)
        "left",   # focus 'id'
        "s",
        "s",      # sort id desc (60, 58, ..., 2)
        "E",
        *list(str(out_csv)),
        "enter",
        "E",
        *list(str(out_pq)),
        "enter",
        "q", "q",
    ])
    explore_dataframe(df, title="ops", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "Zoomed 'notes' to full width" in out
    assert "Unzoomed 'notes'" in out
    assert long_val in out
    assert "Jumped to row 50, col 2/3 ('tag')" in out
    assert out_csv.exists()
    assert out_pq.exists()
    saved_csv = pl.read_csv(out_csv)
    saved_pq = pl.read_parquet(out_pq)
    assert saved_csv.shape == (30, 3)
    assert saved_csv["id"].to_list()[:3] == [60, 58, 56]
    assert saved_pq.shape == (30, 3)
    assert saved_pq["id"].to_list()[:3] == [60, 58, 56]


def test_explore_find_exact_quotes_and_case_sensitive_regex(capsys):
    """Verify `/` supports plain ci-sub, `\"exact\"` ci-exact, `~regex`, and `null` matching."""
    df = pl.DataFrame(
        {
            "code": ["us", "US", "USA", "eu_us", None],
            "Rev_USD": [1, 2, 3, 4, 5],
            "rev_eur": [5, 6, 7, 8, 9],
        }
    )
    keys = iter([
        "/",
        *list('"us"'),
        "enter",  # ci exact -> 2 matches ("us", "US"), NOT "USA" or "eu_us"
        "/",
        *list("null"),
        "enter",  # matches actual null cell (row 5)
        "/",
        *list("~^US$"),
        "enter",  # case-sensitive exact regex -> 1 match ("US")
        "/",
        "\t",     # col -> all
        "\t",     # all -> header
        *list("~^Rev_"),
        "enter",  # case-sensitive header regex -> only 'Rev_USD' (not 'rev_eur')
        "/",
        *list("~[unclosed"),
        "enter",  # invalid regex -> clean error message
        "q", "q",
    ])
    explore_dataframe(df, title="re_tbl", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "Match 1/2 in 'code'" in out
    assert "Match 1/1 in 'code'" in out
    assert "Column 'Rev_USD'" in out
    assert "Invalid regex:" in out


def test_explore_py_and_sql_magics_persistent_ns_and_auto_tabs(capsys):
    """Verify `%py` persists imports/vars, auto-creates tabs on `foo = <df>`, and `%sql` runs multi-line SQL."""
    df = pl.DataFrame({"grp": ["A", "B", "A"], "val": [10, 20, 30]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    def _type_multiline(text: str) -> list[str]:
        seq: list[str] = []
        for ch in text:
            seq.append("enter" if ch == "\n" else ch)
        return seq

    keys = iter([
        ":",
        # 1) %py: import math + persist scalar k = 5
        *_type_multiline("%py\nimport math\nk = 5"),
        "\x04",
        # 2) %py: reuse math & k without re-importing, assign foo = DataFrame -> auto-creates tab 'foo'
        *_type_multiline("%py\nfoo = df.mutate(scaled=f'val * {int(math.sqrt(25)) + k}')"),
        "\x04",
        "esc",  # exit cmd mode to copy active 'foo' tab
        "a",    # copy 'foo' with headers
        ":",
        # 3) %sql: multi-line SQL with no outer quotes across tabs -> creates tab 'agg_sql'
        *_type_multiline("agg_sql = %sql\nSELECT grp, SUM(scaled) AS tot\nFROM foo\nGROUP BY grp\nORDER BY grp"),
        "\x04",
        "esc",
        "a",    # copy 'agg_sql' with headers
        "q", "q",
    ])
    explore_dataframe(df, title="sales", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    plain = _strip_ansi(out)
    assert " foo " in plain
    assert " agg_sql " in plain
    assert copied[0] == "grp\tval\tscaled\nA\t10\t100\nB\t20\t200\nA\t30\t300"
    assert copied[1] == "grp\ttot\nA\t400\nB\t200"


def test_explore_py_auto_indent_tab_and_smart_dedent(capsys):
    """Verify `%py` auto-indents 4 spaces after `:`, smart-dedents on Backspace, and runs on double-Enter."""
    df = pl.DataFrame({"x": [1, 2, 3]})
    keys = iter([
        ":",
        *list("%py"),
        "enter",
        *list("total = 0"),
        "enter",
        *list("for i in range(5):"),
        "enter",  # auto-indents 4 spaces
        *list("total += i"),
        "enter",  # preserves 4 spaces
        "backspace",  # smart-dedents 4 spaces back to col 0
        *list("print(f'SUM={total}')"),
        "enter",
        "enter",  # double-Enter executes!
        "esc",    # return to table mode
        "q", "q",
    ])
    explore_dataframe(df, title="indent_tbl", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "SUM=10" in out


def test_explore_ctrl_w_toggles_table_and_cmd_focus_preserving_draft(capsys):
    """Verify `Ctrl+w` switches focus to the table pane (f/s work) while keeping the split & draft open."""
    df = pl.DataFrame({"grp": ["A", "B", "A"], "val": [10, 20, 30]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        ":",
        *list("-filter \"grp == '"),  # half-written command draft!
        "\x17",   # Ctrl+w -> focus moves to table pane while split & draft stay visible
        "f",      # filter table in-place on grp == 'A' (2 rows)
        "right",  # focus 'val'
        "s",
        "s",      # sort val desc (30, 10)
        "a",      # copy filtered+sorted table while split is open
        ":",      # : -> back to Terminal with exact draft preserved!
        *list("B'\""),  # finish typing the command!
        "\x04",   # execute -filter "grp == 'B'" -> [out] (1 row: B, 20)
        "esc",    # close cmd pane
        "a",      # copy [out]
        "q", "q",
    ])
    explore_dataframe(df, title="sales", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    from pytae.explore import _format_cwd_compact

    cwd_lbl = _format_cwd_compact(56) or "~"
    assert f"\x1b[1;38;2;244;246;245;48;2;0;176;80m {cwd_lbl} " in out  # Whole terminal banner gets active_color when Terminal is active
    assert f"{_TAB_ACTIVE_STYLE} sales \x1b[0m" in out  # Active table pill uses clean grey background
    assert "\x1b[1m pytae> " in out                    # pytae> bold (adaptive fg) when terminal is active
    assert "\x1b[90m pytae> " in out                   # pytae> greyed out when table is active (Ctrl+w)
    assert "-filter \"grp == 'A'\" -arrange \"val desc\" (2 r · Ctrl+y copy)" in out
    assert copied[0] == "grp\tval\nA\t30\nA\t10"
    assert copied[1] == "grp\tval\nB\t20"


def test_explore_g_cycles_four_corners_clockwise(capsys):
    """Verify `g` walks (R1,C1) -> (R1,Clast) -> (Rlast,Clast) -> (Rlast,C1) -> (R1,C1)."""
    df = pl.DataFrame({"c1": ["TL", "M1", "BL"], "c2": ["TM", "MM", "BM"], "c3": ["TR", "M3", "BR"]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "down",
        "right",  # start in middle ('MM')
        "g", "c",  # (R1, C1) -> 'TL'
        "g", "c",  # (R1, Clast) -> 'TR'
        "g", "c",  # (Rlast, Clast) -> 'BR'
        "g", "c",  # (Rlast, C1) -> 'BL'
        "g", "c",  # back to (R1, C1) -> 'TL'
        "q", "q",
    ])
    explore_dataframe(df, title="corners", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    assert copied == ["TL", "TR", "BR", "BL", "TL"]


def test_explore_table_first_and_50_50_terminal_output_routing(capsys):
    """Verify table-first launch, `:` opens clean 50/50 terminal, and all outputs (-dtype, errors) route to [output]."""
    df = pl.DataFrame({"grp": ["A", "B", "A"], "val": [10, 20, 30]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        ":",             # open 50/50 terminal on demand
        *list("-head 2"),
        "\x04",          # runs -> [output] highlighted
        *list('k = -filter "val > 15"'),
        "\x04",          # creates tab 'k' and highlights 'k'
        *list("-dtype"),
        "\x04",          # routes (column, dtype) table to [output] — no popup drawer!
        *list('-filter "bad_col > 1"'),
        "\x04",          # error shown in terminal below pytae>
        "\x15",          # Ctrl+u clear failed cmd
        *list("-histy val"),
        "\x04",          # typo starting with -h gives helpful suggestion, not 'syntax error: 0'
        "\x15",
        "esc",           # collapse 50/50 split back to 100% table view
        "tab",           # > -> browse/
        "tab",           # browse/ -> sales
        "tab",           # sales -> k
        "a",             # copy 'k' tab (2 rows: B/20, A/30)
        "q", "q",
    ])
    explore_dataframe(df, title="sales", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    plain = _strip_ansi(out)
    assert "\x1b[1;38;2;244;246;245;48;2;0;176;80m   >    \x1b[0m" in out
    assert f"{_TAB_ACTIVE_STYLE} sales \x1b[0m" in out  # target table keeps active pill while viewing `>`
    assert "target:" not in plain
    assert "column" in plain and "dtype" in plain
    assert "unknown column(s): 'bad_col'" in plain
    assert "Unknown flag '-histy'. Did you mean: -hist?" in plain
    assert copied == ["grp\tval\nB\t20\nA\t30"]


def test_explore_variables_sidebar_75_25_split(capsys, monkeypatch):
    """Verify the 25% right Variables HUD shows tables, %py vars, modules, and %sql tables on wide terminals."""
    import os

    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((120, 30)),
    )
    df = pl.DataFrame({"grp": ["A", "B", "A"], "val": [10, 20, 30]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        ":",
        *("enter" if ch == "\n" else ch for ch in "%py\nimport math\nrate = 0.25\nxs = 'B'\nitems = [1, 2, 3]"),
        "\x04",
        *list('at_res = -filter "grp == @xs"'),
        "\x04",
        *list("@items"),
        "\x04",
        *list("sub = %sql SELECT * FROM sales WHERE val >= 20"),
        "\x04",
        "esc",
        "tab",        # sub -> browse/
        "tab",        # browse/ -> sales
        "tab",        # sales -> at_res
        "a",
        "q", "q",
    ])
    explore_dataframe(df, title="sales", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    plain = _strip_ansi(capsys.readouterr().out)
    assert " Session " in plain
    assert "sales" in plain and "3x2" in plain
    assert "sub" in plain and "2x2" in plain
    assert "at_res" in plain and "1x2" in plain
    assert "rate" in plain and "float" in plain and "0.25" in plain
    assert "items" in plain and "list" in plain and "[3]" in plain
    assert "math" in plain and "mod" in plain
    assert copied == ["grp\tval\nB\t20"]


def test_explore_zero_resets_filters_sorts_zoom_and_formats_to_original(capsys):
    """Verify `0` reverts formats, `f` filters, `s` sorts, and `z` zoom back to the original table state."""
    df = pl.DataFrame({"grp": ["B", "A", "B"], "amt": [1000, 2000, 3000]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "f",      # filter grp == 'B' (2 rows)
        "right",  # focus 'amt'
        "s",
        "s",      # sort amt desc (3000, 1000)
        ",",      # add comma format (3,000)
        "z",      # zoom 'amt'
        "a",      # copy modified state: B\t3,000 / B\t1,000
        "0",      # 1st tap: resets focused col 'amt' format/zoom
        "0",      # 2nd tap: resets ALL filters, sorts, formats, zoom -> original 3 rows!
        "a",      # copy original state
        "q", "q",
    ])
    explore_dataframe(df, title="orig_tbl", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert "Reset 'orig_tbl' to original state (3 r)" in out
    assert copied == ["grp\tamt\nB\t3,000\nB\t1,000", "grp\tamt\nB\t1000\nA\t2000\nB\t3000"]


def test_tui_browser_fallback_empty_table():
    """Verify empty or None table exits with clear message."""
    outputs: list[str] = []
    explore_dataframe(None, output_fn=outputs.append)
    assert any("no data to explore" in o for o in outputs)

    outputs.clear()
    empty_df = pl.DataFrame({"a": []})
    explore_dataframe(empty_df, title="empty", output_fn=outputs.append)
    assert any("empty table" in o for o in outputs)


# ---------------------------------------------------------------------------
# Unit tests for explore submodules (execution, formatting, ui)
# ---------------------------------------------------------------------------


def test_expand_at_vars_edge_cases():
    """Verify @_var expansion handles scalars, containers, emails, missing vars, and non-scalar objects."""
    import math

    from pytae.explore.execution import _expand_at_vars

    ns = {
        "xs": "Biscoe",
        "n": 42,
        "flag": True,
        "empty": None,
        "grp": ("A", "B"),
        "df_obj": pl.DataFrame({"a": [1]}),
        "mod": math,
    }
    assert _expand_at_vars("-filter \"island == @xs and val > @n\"", ns) == "-filter \"island == 'Biscoe' and val > 42\""
    assert _expand_at_vars("-filter \"ok == @flag and z == @empty\"", ns) == "-filter \"ok == True and z == None\""
    assert _expand_at_vars("-filter \"g.isin(@grp)\"", ns) == "-filter \"g.isin(['A', 'B'])\""
    # Email addresses must NOT be expanded
    assert _expand_at_vars("-filter \"email == 'a@xs.com'\"", ns) == "-filter \"email == 'a@xs.com'\""
    # Unknown variables and non-scalar objects (DataFrames, modules) are left untouched
    assert _expand_at_vars("@missing @df_obj @mod", ns) == "@missing @df_obj @mod"
    assert _expand_at_vars("-head 5", None) == "-head 5"


def test_build_column_breakdown_numeric_constant_and_categorical():
    """Verify 2nd-tap `i` breakdown produces hist for numeric (including constant) and freq for categorical."""
    from pytae.explore.formatting import _build_column_breakdown

    df = pl.DataFrame({
        "cat": ["A", "B", "A", None, "A"],
        "num": [10, 20, 30, 40, 50],
        "const": [7, 7, 7, 7, 7],
    })
    freq_df, kind_cat = _build_column_breakdown(df, "cat")
    assert kind_cat == "freq"
    assert freq_df["cat"][0] == "A"
    assert freq_df["count"][0] == 3
    assert None in freq_df["cat"].to_list()

    hist_df, kind_num = _build_column_breakdown(df, "num")
    assert kind_num == "hist"
    assert hist_df["count"].sum() == 5
    assert "bar" in hist_df.columns

    const_df, kind_const = _build_column_breakdown(df, "const")
    assert kind_const == "hist"
    assert const_df["count"].sum() == 5


def test_apply_quick_filters_and_sort_nulls_and_cli_snippet():
    """Verify `!=` preserves nulls, null filters work, multi-col sort works, and CLI snippet is valid."""
    from pytae.explore.formatting import _apply_quick_filters_and_sort, _build_pytae_view_cli

    df = pl.DataFrame({
        "grp": ["A", "B", None, "A"],
        "val": [30, 10, 20, 10],
        "gross amt": [1, 2, 3, 4],
    })
    # `!= 'A'` MUST preserve null rows (B and None remain)
    out_ne = _apply_quick_filters_and_sort(df, {"grp": ("!=", "A")}, [("val", True)])
    assert out_ne["grp"].to_list() == [None, "B"]
    assert out_ne["val"].to_list() == [20, 10]

    # `== None` selects only null rows; `!= None` drops nulls
    out_is_null = _apply_quick_filters_and_sort(df, {"grp": ("==", None)}, [])
    assert out_is_null.shape == (1, 3)
    out_not_null = _apply_quick_filters_and_sort(df, {"grp": ("!=", None)}, [("grp", False), ("val", True)])
    assert out_not_null["grp"].to_list() == ["A", "A", "B"]
    assert out_not_null["val"].to_list() == [30, 10, 10]

    # Runnable CLI snippet handles non-identifier column names and null predicates
    snippet = _build_pytae_view_cli(
        {"grp": ("!=", None), "gross amt": ("==", 2)},
        [("val", True), ("grp", False)],
    )
    assert "-filter" in snippet
    assert "`gross amt` == 2" in snippet
    assert "grp.notna()" in snippet
    assert '-arrange "val desc, grp"' in snippet


def test_variables_pane_lines_and_tab_bar_ansi_rendering():
    """Verify Variables HUD formatting and active/inactive tab bar ANSI pills."""
    import math

    from pytae.explore.themes import _DEFAULT_THEME, _OUTPUT_TAB, _TAB_ACTIVE_STYLE
    from pytae.explore.ui import _build_variables_pane_lines, _format_tab_bar_ansi

    frames = {
        "sales": pl.DataFrame({"a": [1, 2], "b": ["x", "y"]}),
        _OUTPUT_TAB: pl.DataFrame({"out": ["ok"]}),
    }
    py_ns = {
        "x": "hello",
        "k": 123,
        "d": {"a": 1, "b": 2},
        "lst": [1, 2, 3],
        "math": math,
        "_private": 999,
    }
    rows = _build_variables_pane_lines(["sales", _OUTPUT_TAB], frames, py_ns, pane_w=32)
    lines = [txt for txt, _ in rows]
    joined = "\n".join(lines)
    assert "sales" in joined and "2x2" in joined
    assert "> " in joined and "1x1" in joined
    assert "x" in joined and "str" in joined and "'hello'" in joined
    assert "d" in joined and "dict" in joined and "[2]" in joined
    assert "lst" in joined and "list" in joined and "[3]" in joined
    assert "math" in joined and "mod" in joined
    assert "_private" not in joined
    assert all(len(ln) <= 32 for ln in lines)

    theme = _DEFAULT_THEME
    bar_table_focus, _ = _format_tab_bar_ansi(
        ["sales", _OUTPUT_TAB], 0, theme, max_chars=80, pane_focused=True
    )
    assert f"{_TAB_ACTIVE_STYLE} sales \x1b[0m" in bar_table_focus
    bar_term_focus, _ = _format_tab_bar_ansi(
        ["sales", _OUTPUT_TAB], 0, theme, max_chars=80, pane_focused=False
    )
    assert "\x1b[1;30;48;2;230;234;232m sales \x1b[0m" in bar_term_focus  # bold text without competing active pill when unfocused
    assert "\x1b[30;48;2;230;234;232m > \x1b[0m" in bar_table_focus
    bar_out_focus, _ = _format_tab_bar_ansi(
        ["sales", _OUTPUT_TAB], 1, theme, max_chars=80, pane_focused=True
    )
    assert f"{_TAB_ACTIVE_STYLE} > \x1b[0m" in bar_out_focus


# ---------------------------------------------------------------------------
# End-to-end TUI regression tests for v4.0.3 features & refactored tab helpers
# ---------------------------------------------------------------------------


def test_explore_py_del_variable_and_at_var_inspect_types(capsys):
    """Verify bare `@var` inspection for str/dict and `%py del x` deletion."""
    df = pl.DataFrame({"a": [1, 2]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        ":",
        *("enter" if ch == "\n" else ch for ch in "%py\nx = 'abc'\nd = {'k1': 10, 'k2': 20}"),
        "\x04",
        *list("@x"),
        "\x04",
        "\x0f",  # Ctrl+o -> focus `>` output tab
        "a",     # copy 'abc'
        ":",     # : -> back to terminal
        *list("@d"),
        "\x04",
        "\x0f",
        "a",     # copy key/value table
        ":",     # : -> back to terminal
        *list("%py del x"),
        "\x04",
        *list("@x"),
        "\x04",  # should error: Variable 'x' is not defined.
        "\x15",
        "esc",
        "q", "q",
    ])
    explore_dataframe(df, title="t", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    plain = _strip_ansi(capsys.readouterr().out)
    assert copied[0] == "x\nabc"
    assert copied[1] == "key\tvalue\nk1\t10\nk2\t20"
    assert "Variable 'x' is not defined." in plain


def test_explore_i_two_tap_freq_and_hist_breakdown(capsys):
    """Verify 2-tap `i` promotes freq on categorical col and hist on numeric col into `[output]`."""
    df = pl.DataFrame({
        "species": ["Adelie", "Gentoo", "Adelie", "Adelie"],
        "mass": [3000, 5000, 3200, 3400],
    })
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "i",      # 1st tap: inline stats drawer on 'species'
        "i",      # 2nd tap: freq breakdown -> [output]
        "a",      # copy freq table
        "tab",        # > -> browse/
        "tab",        # browse/ -> penguins
        "right",  # move to numeric 'mass'
        "i",      # 1st tap: inline stats drawer on 'mass'
        "i",      # 2nd tap: hist breakdown -> [output]
        "a",      # copy hist table
        "q", "q",
    ])
    explore_dataframe(df, title="penguins", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = _strip_ansi(capsys.readouterr().out)
    assert "Freq of 'species'" in out
    assert "Hist of 'mass'" in out
    assert copied[0].startswith("species\tcount\t")
    assert "Adelie\t3\t" in copied[0]
    assert "bin\tcount\t" in copied[1]


def test_explore_shift_e_export_raw_typed_data(tmp_path):
    """Verify `E` exports raw typed data (not formatted display strings) while respecting active filters."""
    df = pl.DataFrame({"grp": ["A", "B", "A"], "amt": [1000, 2500, 3000]})
    out_csv = tmp_path / "filtered.csv"
    out_pq = tmp_path / "filtered.parquet"

    keys = iter([
        "f",      # filter grp == 'A' (rows 1000, 3000)
        "right",  # focus 'amt'
        ",",      # display as 1,000 / 3,000
        "m",      # display as 1.0K / 3.0K
        "E",
        *list(str(out_csv)),
        "enter",
        "E",
        *list(str(out_pq)),
        "enter",
        "q", "q",
    ])
    explore_dataframe(df, title="sales", input_fn=lambda: next(keys))

    csv_df = pl.read_csv(out_csv)
    pq_df = pl.read_parquet(out_pq)
    assert csv_df["grp"].to_list() == ["A", "A"]
    assert csv_df["amt"].to_list() == [1000, 3000]
    assert pq_df["amt"].dtype.is_integer()
    assert pq_df["amt"].to_list() == [1000, 3000]


def test_explore_drop_tabs_and_clear_output_tab(capsys):
    """Verify `:drop` clears `>`, closes real tabs, and handles empty state cleanly."""
    df1 = pl.DataFrame({"a": [1, 2]})
    df2 = pl.DataFrame({"b": [10, 20]})
    keys = iter([
        ":",
        *list("-head 1"),
        "\x04",          # populates `>`
        *list(":drop"),
        "\x04",          # clears `>`, returns to 't1'
        *list(":drop"),
        "\x04",          # closes 't1', switches to 't2'
        *list(":drop"),
        "\x04",          # closes last real table 't2', lands on empty `>`
        *list("-head 1"),
        "\x04",          # no real table loaded -> clean error message
        "\x15",
        "esc",
        "q", "q",
    ])
    explore_dataframe(
        {"t1": df1, "t2": df2},
        input_fn=lambda: next(keys),
    )
    plain = _strip_ansi(capsys.readouterr().out)
    assert "browse/" in plain
    assert "No table loaded yet" in plain


def test_explore_tab_view_state_persistence_across_switches():
    """Verify per-tab filters and cursor positions are preserved independently across Tab/Shift+Tab/o."""
    df1 = pl.DataFrame({"grp": ["A", "B", "A"], "val": [10, 20, 30]})
    df2 = pl.DataFrame({"city": ["NYC", "LA", "CHI"], "pop": [8, 4, 3]})
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "f",          # on t1: filter grp == 'A' (2 rows: 10, 30)
        "down",       # row 1 ('A', 30)
        "right",      # col 1 ('val' = 30)
        "tab",        # switch to t2
        "down",       # row 1 ('LA')
        "down",       # row 2 ('CHI')
        "\x0f",       # switch to [output]
        "tab",        # > -> browse/
        "tab",        # browse/ -> t1
        "tab",        # t1 -> t2 (should still be at 'CHI'!)
        "c",          # copy focused cell on t2 -> 'CHI'
        "tab",        # t2 -> browse/
        "tab",        # browse/ -> t1 (should still be filtered & on '30'!)
        "c",          # copy focused cell on t1 -> '30'
        "a",          # copy filtered t1 -> 2 rows only
        "q", "q",
    ])
    explore_dataframe(
        {"t1": df1, "t2": df2},
        input_fn=lambda: next(keys),
        clipboard_fn=_mock_copy,
    )
    assert copied == ["CHI", "30", "grp\tval\nA\t10\nA\t30"]


def test_explore_narrow_terminal_hides_variables_pane_gracefully(capsys, monkeypatch):
    """Verify narrow terminals (< 100 cols) hide the Variables sidebar cleanly without errors."""
    import os

    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((76, 24)),
    )
    df = pl.DataFrame({"a": [1, 2, 3]})
    keys = iter([
        ":",
        *list("%py x = 42"),
        "\x04",
        *list("@x"),
        "\x04",
        "esc",
        "q", "q",
    ])
    explore_dataframe(df, title="narrow", input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert " Session " not in plain
    assert "42" in plain


def test_explore_find_regex_exact_and_null_modes():
    """Verify `/` search supports plain substring, `"exact"`, `~regex`, and `null` matching with `n`/`N`."""
    df = pl.DataFrame({
        "txt": ["alpha", "AlphaBeta", None, "beta", "ALPHA"],
    })
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "/", *list('"alpha"'), "enter", "c",   # exact ci match -> 'alpha', 'ALPHA'
        "n", "c",                               # next exact match -> 'ALPHA'
        "/", *list("~Alpha.*"), "enter", "c",   # case-sensitive regex -> 'AlphaBeta'
        "/", *list("null"), "enter", "c",       # null match -> '' (or 'null')
        "q", "q",
    ])
    explore_dataframe(df, title="search_tbl", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    assert copied[0] == "alpha"
    assert copied[1] == "ALPHA"
    assert copied[2] == "AlphaBeta"
    assert copied[3] in ("", "null")


def test_explore_batch1_bug_regressions(capsys):
    """Regression tests for empty-msg exceptions, single-tab -sql, %py df tab, Date/quote CLI, inf hist, and List find."""
    import datetime

    from pytae.explore.formatting import (
        _build_column_breakdown,
        _build_pytae_view_cli,
        _format_cell_display,
    )

    # 1. Multi-line cell sanitized in single_line grid display
    assert _format_cell_display("line1\nline2", single_line=True) == "line1↵line2"
    # 2. Date & double-quote string quick-filter CLI
    cli_s = _build_pytae_view_cli(
        {"d": ("==", datetime.date(2024, 1, 15)), "s": ("==", 'a"b')},
        [],
    )
    assert "d == '2024-01-15'" in cli_s
    assert "s == 'a\\\"b'" in cli_s
    # 3. 2nd-tap `i` hist tolerates inf / -inf
    h_df, h_kind = _build_column_breakdown(pl.DataFrame({"x": [1.0, 2.0, float("inf"), float("-inf")]}), "x")
    assert h_kind == "hist" and h_df["count"].sum() == 4

    # 4. End-to-end: empty-message `%py assert False`, single-tab `-sql`, `%py df = ...`, `/` all on List col
    df = pl.DataFrame({"a": ["hello", "world"], "tags": [["x"], ["y"]]})
    copied: list[str] = []
    keys = iter([
        ":",
        *list("%py assert False"),
        "\x04",   # must NOT crash with IndexError!
        "\x15",
        *list('-sql "SELECT a FROM df WHERE a = \'world\'"'),
        "\x04",   # single-tab -sql sees 'df' by name!
        "\x0f",
        "a",
        ":",
        *list("%py df = df.head(1)"),
        "\x04",   # updates real tab named 'df'
        "esc",
        "/", "\t", *list("hello"), "enter",  # '/' all scope skips List col cleanly
        "c",
        "q", "q",
    ])
    explore_dataframe(
        df,
        title="df",
        input_fn=lambda: next(keys),
        clipboard_fn=lambda txt: (copied.append(txt), True)[1],
    )
    plain = _strip_ansi(capsys.readouterr().out)
    assert "AssertionError" in plain
    assert copied == ["a\nworld", "hello"]


def test_explore_visual_selection_c_C_copy_and_live_math(capsys):
    """Verify `v` visual range selection copies only the selected block with `c`/`C` and shows live math."""
    df = pl.DataFrame({
        "c1": [10, 20, 30],
        "c2": [100, 200, 300],
        "c3": [1, 2, 3],
    })
    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    keys = iter([
        "v",      # anchor at (0, 0) -> Block
        "down",   # extend to row 1
        "right",  # extend to col 1 -> 2x2 block: [10, 100 / 20, 200]
        "c",      # copy selected block WITH headers (rectangle stays highlighted!)
        "esc",    # dismiss selection & return to anchor (0, 0)
        "v",      # Block
        "v",      # Row (full row 0)
        "c",      # copy full row 0 WITH headers
        "v",      # Col (full col c1 — cycling straight from Row!)
        "c",      # copy full col c1 WITH header
        "esc",    # dismiss selection & return to anchor (0, 0)
        "q", "q",
    ])
    explore_dataframe(df, title="grid", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    plain = _strip_ansi(capsys.readouterr().out)
    assert copied == [
        "c1\tc2\n10\t100\n20\t200",
        "c1\tc2\tc3\n10\t100\t1",
        "c1\n10\n20\n30",
    ]
    assert "330" in plain
    assert "82.5" in plain
    assert "Selected: 2x2" in plain


# ---------------------------------------------------------------------------
# Real-TTY, PTY, escape-sequence, resize, EOF, and Windows msvcrt edge cases
# ---------------------------------------------------------------------------


def test_decode_escape_seq_csi_ss3_and_sgr_mouse():
    """Verify POSIX escape-sequence decoder handles CSI, SS3 (tmux/xterm), Shift+Tab, and SGR mouse."""
    from pytae.explore.app import _decode_escape_seq

    # Standard CSI & tmux/xterm SS3 arrows and Home/End
    assert _decode_escape_seq("[A") == "up"
    assert _decode_escape_seq("OA") == "up"
    assert _decode_escape_seq("[B") == "down"
    assert _decode_escape_seq("OB") == "down"
    assert _decode_escape_seq("[C") == "right"
    assert _decode_escape_seq("OC") == "right"
    assert _decode_escape_seq("[D") == "left"
    assert _decode_escape_seq("OD") == "left"
    assert _decode_escape_seq("[H") == "home"
    assert _decode_escape_seq("OH") == "home"
    assert _decode_escape_seq("[1~") == "home"
    assert _decode_escape_seq("[F") == "end"
    assert _decode_escape_seq("OF") == "end"
    assert _decode_escape_seq("[4~") == "end"
    assert _decode_escape_seq("[3~") == "delete"
    assert _decode_escape_seq("[5~") == "page_up"
    assert _decode_escape_seq("[6~") == "page_down"
    assert _decode_escape_seq("[Z") == "shift_tab"
    assert _decode_escape_seq("[9;2u") == "shift_tab"

    # Unknown escapes (Shift+Arrows, Ctrl+Arrows, SGR mouse, etc.) are safely ignored (never close `:`)
    assert _decode_escape_seq("[1;2A") == ""
    assert _decode_escape_seq("[<65;10;5M") == ""
    assert _decode_escape_seq("[999~") == ""
    assert _decode_escape_seq("[1;5D") == ""


def test_explore_real_pty_escape_sequences_mouse_utf8_and_termios_restore(monkeypatch):
    """Drive explore_dataframe() through a genuine POSIX PTY with raw escape/mouse/UTF-8 bytes."""
    import os
    import select
    import sys
    import threading
    import time

    if sys.platform == "win32":
        pytest.skip("POSIX pty test")

    import pty
    import termios

    master_fd, slave_fd = pty.openpty()
    orig_attrs = termios.tcgetattr(slave_fd)
    slave_in = os.fdopen(os.dup(slave_fd), "rb", buffering=0)
    slave_out = os.fdopen(os.dup(slave_fd), "w", encoding="utf-8", buffering=1)
    captured_out = bytearray()

    def _drain_master() -> None:
        while True:
            try:
                r, _, _ = select.select([master_fd], [], [], 0.05)
                if not r:
                    if stop_drain.is_set():
                        break
                    continue
                chunk_b = os.read(master_fd, 4096)
                if not chunk_b:
                    break
                captured_out.extend(chunk_b)
            except OSError:
                break

    stop_drain = threading.Event()
    drainer = threading.Thread(target=_drain_master, daemon=True)
    drainer.start()

    copied: list[str] = []

    def _mock_copy(text: str) -> bool:
        copied.append(text)
        return True

    def _feed_keys() -> None:
        time.sleep(0.05)
        # CSI right, SS3 down (tmux), filter `f`, Ctrl+y (`\x19`) to copy CLI, UTF-8 `/` search, Esc, `Q`
        seq = (
            b"\x1b[C"                # right -> col 'val'
            b"\x1bOB"                # SS3 down -> row 1 (val=20)
            b"\x1b[<65;5;5M"         # SGR mouse wheel down
            b"f"                     # filter on focused cell
            b"\x1a"                  # Ctrl+z (tests VSUSP disabled — must NOT suspend!)
            b"\x19"                  # Ctrl+y (tests VDSUSP/IEXTEN disabled on macOS/BSD!)
            b"/" + "café".encode() + b"\r"
            b"\x1b"                  # bare Esc
        )
        os.write(master_fd, seq)
        time.sleep(0.12)
        os.write(master_fd, b"qq")

    feeder = threading.Thread(target=_feed_keys, daemon=True)
    feeder.start()

    try:
        monkeypatch.setattr(sys, "stdin", slave_in)
        monkeypatch.setattr(sys, "stdout", slave_out)
        df = pl.DataFrame({"name": ["café", "tea", "latte"], "val": [10, 20, 30]})
        explore_dataframe(df, title="pty_tbl", input_fn=None, clipboard_fn=_mock_copy)
    finally:
        feeder.join(timeout=2)
        stop_drain.set()
        drainer.join(timeout=2)
        restored_attrs = termios.tcgetattr(slave_fd)
        slave_in.close()
        slave_out.close()
        os.close(slave_fd)
        os.close(master_fd)

    # 1. termios restored cleanly (mask transient macOS kernel PENDIN bit in lflag)
    pendin = getattr(termios, "PENDIN", 0)
    assert (restored_attrs[3] & ~pendin) == (orig_attrs[3] & ~pendin)
    assert restored_attrs[6] == orig_attrs[6]  # VDSUSP & control chars restored
    # 2. Alternate screen cleanly disabled on exit (no SGR mouse capture emitted)
    decoded = captured_out.decode("utf-8", errors="replace")
    assert "\x1b[?25h\x1b[?1049l" in decoded
    assert "\x1b[?1000h" not in decoded
    # 3. Ctrl+y reached the TUI and copied the active `-filter` snippet
    assert any("-filter" in c for c in copied)


def test_explore_real_pty_eof_disconnect_exits_cleanly(monkeypatch):
    """Verify closing the PTY master mid-session (SSH/tmux disconnect EOF) exits cleanly without hanging."""
    import os
    import sys
    import threading
    import time

    if sys.platform == "win32":
        pytest.skip("POSIX pty test")

    import pty

    master_fd, slave_fd = pty.openpty()
    slave_in = os.fdopen(os.dup(slave_fd), "rb", buffering=0)
    slave_out = os.fdopen(os.dup(slave_fd), "w", encoding="utf-8", buffering=1)

    def _disconnect() -> None:
        time.sleep(0.08)
        try:
            os.close(master_fd)
        except OSError:
            pass

    t = threading.Thread(target=_disconnect, daemon=True)
    t.start()
    try:
        monkeypatch.setattr(sys, "stdin", slave_in)
        monkeypatch.setattr(sys, "stdout", slave_out)
        explore_dataframe(pl.DataFrame({"a": [1, 2]}), title="eof_tbl", input_fn=None)
    finally:
        t.join(timeout=2)
        for closer in (slave_in.close, slave_out.close):
            try:
                closer()
            except OSError:
                pass
        os.close(slave_fd)


def test_explore_mid_session_terminal_resize_extreme_shrink_and_grow(monkeypatch):
    """Verify live terminal resize (120x30 -> tiny 30x8 -> 140x40) mid-interaction never crashes."""
    import os

    sizes = [
        os.terminal_size((120, 30)),
        os.terminal_size((30, 8)),
        os.terminal_size((30, 8)),
        os.terminal_size((140, 40)),
    ]
    call_idx = {"i": 0}

    def _dynamic_size(fallback=(80, 24)):
        idx = min(call_idx["i"], len(sizes) - 1)
        call_idx["i"] += 1
        return sizes[idx]

    monkeypatch.setattr("pytae.explore.shutil.get_terminal_size", _dynamic_size)

    df = pl.DataFrame({f"col_{i}": list(range(20)) for i in range(10)})
    keys = iter([
        "]",      # jump columns right while wide
        ":",      # open terminal while shrinking to 30x8
        *list("-head 3"),
        "\x04",   # execute while tiny
        "esc",    # back to table while growing back to 140x40
        "g",      # 4-corner jump
        "q", "q",
    ])
    explore_dataframe(df, title="resize_tbl", input_fn=lambda: next(keys))
    assert call_idx["i"] >= 4


def test_explore_non_tty_stdin_stdout_falls_back_gracefully(monkeypatch):
    """Verify non-TTY (piped) stdin/stdout prints static preview and exits cleanly without termios."""
    import io
    import sys

    class _NonTty(io.StringIO):
        def isatty(self) -> bool:
            return False

    monkeypatch.setattr(sys, "stdin", _NonTty())
    monkeypatch.setattr(sys, "stdout", _NonTty())

    outputs: list[str] = []
    df = pl.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]})
    explore_dataframe(df, title="piped", input_fn=None, output_fn=outputs.append)
    joined = "\n".join(outputs)
    assert "piped (3 rows x 2 cols)" in joined
    assert "x" in joined


def test_explore_win32_msvcrt_key_decoding(monkeypatch):
    """Verify Windows `msvcrt` key decoding path handles extended arrow keys, Enter, Esc, and quit."""
    import io
    import sys
    import types

    class _FakeTty(io.StringIO):
        def isatty(self) -> bool:
            return True

    byte_stream = iter([
        b"\xe0", b"M",  # right -> col 'b'
        b"\xe0", b"P",  # down -> row 1 ('y')
        b"c",           # copy focused cell ('y')
        b"q", b"q",     # qq quit
    ])
    fake_msvcrt = types.ModuleType("msvcrt")
    fake_msvcrt.getch = lambda: next(byte_stream)  # type: ignore[attr-defined]

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(sys, "stdin", _FakeTty())
    monkeypatch.setattr(sys, "stdout", _FakeTty())

    copied: list[str] = []
    df = pl.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    explore_dataframe(
        df,
        title="win_tbl",
        input_fn=None,
        clipboard_fn=lambda txt: (copied.append(txt), True)[1],
    )
    assert copied == ["y"]


def test_explore_accident_proof_exit_ctrl_c_and_qq(capsys):
    """Verify Ctrl+c never exits, q+n cancels safely, and qq exits cleanly."""
    df = pl.DataFrame({"a": [1, 2, 3]})
    events: list[str | type[BaseException]] = [
        ":",
        "x", "y", "z",       # half-typed command draft
        KeyboardInterrupt,   # Ctrl+c in terminal clears draft, keeps split open, does NOT exit
        "esc",               # close split back to table
        KeyboardInterrupt,   # Ctrl+c in table does NOT exit -> shows hint
        "q",                 # 1st q -> shows confirmation notice, does NOT exit
        "n",                 # any non-q key cancels without running table action
        "q",                 # 1st q again
        "q",                 # 2nd consecutive q -> exits cleanly!
    ]
    it = iter(events)

    def _next_event() -> str:
        ev = next(it)
        if ev is KeyboardInterrupt:
            raise KeyboardInterrupt
        assert isinstance(ev, str)
        return ev

    explore_dataframe(df, title="safe_exit", input_fn=_next_event)
    plain = _strip_ansi(capsys.readouterr().out)
    assert "Press q twice to exit" in plain
    assert "Press q again to exit" in plain


def test_explore_terminal_colon_q_and_not_bare_q(tmp_path):
    """Verify `:q` in `:` terminal exits cleanly without saving to history, while `q` does not exit."""
    df = pl.DataFrame({"a": [1, 2, 3]})
    hist_file = tmp_path / "tui_hist.json"

    # 1. `q` in terminal does NOT exit; `:q` + 2xEnter exits and is NOT saved to history
    keys = iter([
        ":",
        "q", "enter", "enter",          # bare `q` must NOT exit (errors & keeps draft)
        "\x15",                         # Ctrl+u clear draft
        ":", "q", "enter", "enter",     # `:q` exits cleanly
    ])
    explore_dataframe(df, title="term_quit", input_fn=lambda: next(keys), history_path=hist_file)
    if hist_file.exists():
        saved = hist_file.read_text(encoding="utf-8")
        assert '":q"' not in saved

    # 2. `:q` + Ctrl+d also exits immediately
    keys2 = iter([":", ":", "q", "\x04"])
    explore_dataframe(df, title="term_quit_ctrld", input_fn=lambda: next(keys2), history_path=hist_file)


def test_variables_pane_not_erased_by_clear_to_eos_after_cursor_move(capsys, monkeypatch):
    """Regression: `\\x1b[J` must run BEFORE repositioning cursor to `pytae>` (or history search)
    so row 2+ of the Variables pane (`titanic`, etc.) are never erased."""
    import os

    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((120, 30)),
    )
    penguins = pl.DataFrame({"species": ["Adelie", "Gentoo"]})
    titanic = pl.DataFrame({"survived": [0, 1, 1], "fare": [7.25, 71.28, 8.05]})
    keys = iter([":", "\x12", "esc", "esc", "q", "q"])
    explore_dataframe({"penguins": penguins, "titanic": titanic}, input_fn=lambda: next(keys))
    raw_out = capsys.readouterr().out
    # Split into rendered frames (each starts with \x1b[H)
    cmd_frames = [f for f in raw_out.split("\x1b[H") if "\x1b[?25h" in f]
    assert cmd_frames, "Expected at least one frame with visible command/history cursor"
    for frame in cmd_frames:
        assert frame.rfind("\x1b[J") < frame.find("\x1b[?25h"), (
            "\\x1b[J emitted after cursor positioning would erase Variables pane & history preview"
        )
    plain = _strip_ansi(raw_out)
    assert "penguins" in plain
    assert "titanic" in plain


def test_explore_banner_color_set_persist_and_reset(capsys, tmp_path):
    """Verify `banner_color='#54B949'` styles both banners with auto-contrast, persists, and resets."""
    df = pl.DataFrame({"a": [1, 2, 3]})
    cfg = tmp_path / "config.json"

    # 1. Set bright green '#54B949', override text color to '#FFFFFF', active pill '#2B5B84'
    keys1 = iter([
        ":",
        *":banner_color='#54B949'", "enter", "enter",
        *":banner_text_color='#FFFFFF'", "enter", "enter",
        *":active_color='#2B5B84'", "enter", "enter",
        "esc", "q", "q",
    ])
    explore_dataframe(df, title="t1", input_fn=lambda: next(keys1), config_path=cfg)
    out1 = capsys.readouterr().out
    assert "\x1b[30;48;2;84;185;73m" in out1
    assert "\x1b[1;38;2;255;255;255;48;2;43;91;132m" in out1  # active section banner #2B5B84
    assert "\x1b[1;38;2;255;255;255;48;2;82;121;111m t1 \x1b[0m" in out1   # active tab pill default sage #52796F
    assert cfg.is_file()
    cfg_txt = cfg.read_text(encoding="utf-8")
    assert "#54B949" in cfg_txt
    assert "#FFFFFF" in cfg_txt
    assert "#2B5B84" in cfg_txt

    # 2. Next session reloads all three automatically, then resets them
    keys2 = iter([
        ":",
        *":active_color = default", "enter", "enter",
        *":banner_text_color = default", "enter", "enter",
        *":banner_color = '#1E3A5F'", "enter", "enter",
        *":banner_color = 'nope'", "enter", "enter",
        "\x15",  # Ctrl+u clear invalid draft
        *":banner_color = default", "enter", "enter",
        *":banner_text_color = '#54B949'", "enter", "enter",
        *":banner_text_color = default", "enter", "enter",
        "esc", "q", "q",
    ])
    explore_dataframe(df, title="t1", input_fn=lambda: next(keys2), config_path=cfg)
    out2 = capsys.readouterr().out
    assert "\x1b[38;2;255;255;255;48;2;84;185;73m" in out2  # loaded from config.json
    assert "\x1b[97;48;2;30;58;95m" in out2                 # dark bg -> auto bright white fg
    assert "\x1b[38;2;84;185;73;48;2;47;62;70m" in out2  # text-only tint on default Forest & Slate bg
    assert "Invalid banner_color" in _strip_ansi(out2)
    assert "\x1b[38;2;244;246;245;48;2;47;62;70m" in out2  # reverted to default Forest & Slate banner
    assert "Banner color" not in _strip_ansi(out2)
    cfg_after = cfg.read_text(encoding="utf-8")
    assert "banner_color" not in cfg_after
    assert "banner_text_color" not in cfg_after
    assert "active_color" not in cfg_after


def test_shell_history_command_reads_histfile(tmp_path, monkeypatch):
    """Verify `!history` reads $HISTFILE (stripping zsh extended timestamps) without 12-line cap."""
    from pytae.explore.execution import _run_shell_cmd

    hist_f = tmp_path / ".zsh_history"
    lines_in = [f": {1700000000 + i}:0;cmd_{i}" for i in range(1, 26)]
    hist_f.write_text("\n".join(lines_in) + "\n", encoding="utf-8")
    monkeypatch.setenv("HISTFILE", str(hist_f))
    out_lines, notice = _run_shell_cmd("!history")
    assert notice == ""
    assert len(out_lines) == 25
    assert "cmd_1" in out_lines[0]
    assert "cmd_25" in out_lines[-1]
    assert ": 1700000001:0;" not in out_lines[0]


def test_output_tab_clears_stale_formats_on_new_command(capsys):
    """Regression: pressing `t` (UPPER) on `>` must not leak onto subsequent command outputs."""
    df = pl.DataFrame({"a": [1, 2]})
    keys = iter([
        ":",
        *"!echo hello_first", "enter", "enter",
        "\x0f",  # focus output tab (`>`)
        "t",     # toggle UPPER on `output` col
        ":",
        *"!echo hello_second", "enter", "enter",
        "esc", "q", "q",
    ])
    explore_dataframe(df, title="fmt_leak", input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert "HELLO_FIRST" in plain
    assert "hello_second" in plain
    assert "HELLO_SECOND" not in plain


def test_explore_refresh_tables_marker_and_refresh_all(capsys, tmp_path, monkeypatch):
    """Verify :tables, :reload [tab|*], :refresh [tab|*], sales* marker, italic derived tables, and -opts/!cd survival."""
    import os

    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((120, 30)),
    )
    sales_csv = tmp_path / "sales.csv"
    sales_csv.write_text("id;amt\n1;10\n2;20\n", encoding="utf-8")
    other_dir = tmp_path / "sub"
    other_dir.mkdir()

    # Load sales with custom sep=";" and check:
    # 1. Sorting/formatting marks `sales*`, derived `df = sales -head 1` is italic without `*`
    # 2. `:tables` lists only `sales` (not `df`)
    # 3. Overwriting CSV on disk + `:refresh *` resets view state WITHOUT reloading `999` and keeps `df` & `>`
    # 4. `!cd sub` + `:reload sales` reloads updated row (999) with sep=";" and clears `*`
    # 5. `:reload *` reloads `sales`, keeps derived `df`, and keeps `%py cutoff = 50`
    # 6. Overwriting `sales = sales -filter "amt > 0"` detaches its file link so `:reload sales` errors
    events = [
        ":",
        *f'sales = "{sales_csv}" -opts "sep=;"', "enter", "enter",
        *"df = sales -head 1", "enter", "enter",
        *"%py cutoff = 50", "enter", "enter",
        "\x17",  # focus Table (`df`)
        "tab",           # df -> browse/
        "tab",           # browse/ -> pytae
        "tab",           # pytae -> sales
        "s",             # sort `sales` -> marks `sales*`
        ":",
        *":tables", "enter", "enter",
        *f"!cd {other_dir}", "enter", "enter",
    ]

    # Mid-stream hook to mutate sales.csv right before `:refresh *` and `:reload`
    phase = {"step": 0}
    tail_events = [
        *":refresh *", "enter", "enter",
        *":reload sales", "enter", "enter",
        *":reload *", "enter", "enter",
        *"@cutoff", "enter", "enter",
        *'sales = sales -filter "amt > 0"', "enter", "enter",
        *":reload sales", "enter", "enter",
        "esc", "q", "q",
    ]
    it_head = iter(events)
    it_tail = iter(tail_events)

    def _next_key() -> str:
        if phase["step"] == 0:
            try:
                return next(it_head)
            except StopIteration:
                # Update sales.csv on disk with new row before :refresh * / :reload
                sales_csv.write_text("id;amt\n1;10\n2;20\n3;999\n", encoding="utf-8")
                phase["step"] = 1
        return next(it_tail)

    orig_cwd = os.getcwd()
    try:
        explore_dataframe(pl.DataFrame(), allow_empty=True, input_fn=_next_key)
    finally:
        os.chdir(orig_cwd)

    raw_out = capsys.readouterr().out
    plain = _strip_ansi(raw_out)
    assert "sales*" in plain
    assert "df*" not in plain
    assert "\x1b[3m df " in raw_out             # derived table `df` rendered in italics in Variables
    assert "file_path" in plain
    assert str(sales_csv.resolve())[:25] in plain  # `:tables` showed resolved path
    assert "Reset all 3 table(s) to original state" in plain
    assert "999" in plain                       # `:reload sales` reloaded updated file after `!cd` with sep=";"
    assert "50" in plain                        # `%py cutoff = 50` survived `:reload *`
    assert "'sales' is not linked to a file" in plain  # detached after `sales = sales -filter ...`


def test_explore_refresh_all_keeps_derived_and_output_without_reloading(capsys, tmp_path):
    """Verify `:refresh *` resets filters/sorts/formats across all tabs without reloading disk or dropping derived/>."""
    sales_csv = tmp_path / "sales.csv"
    sales_csv.write_text("id,amt\n1,10\n2,20\n", encoding="utf-8")
    phase = {"step": 0}
    head = [
        ":",
        *f'sales = "{sales_csv}"', "enter", "enter",
        *"derived = sales -head 1", "enter", "enter",
        "\x17",  # focus Table (`derived`)
        "s",          # sort `derived`
        "shift_tab",  # switch to `sales`
        "s",          # sort `sales` -> marks `sales*`
        ":",
        *":tables", "enter", "enter",
    ]
    tail = [
        *":refresh *", "enter", "enter",
        "esc", "q", "q",
    ]
    it_head = iter(head)
    it_tail = iter(tail)

    def _next_key() -> str:
        if phase["step"] == 0:
            try:
                return next(it_head)
            except StopIteration:
                sales_csv.write_text("id,amt\n1,10\n2,20\n3,777\n", encoding="utf-8")
                phase["step"] = 1
        return next(it_tail)

    explore_dataframe(pl.DataFrame(), allow_empty=True, input_fn=_next_key)
    plain = _strip_ansi(capsys.readouterr().out)
    assert "Reset all 3 table(s) to original state" in plain
    assert "777" not in plain
    assert "derived" in plain


def test_explore_unknown_bare_and_colon_commands_error(capsys):
    """Verify bare unknown words (`reload`, `refresh`), removed `:reload_all`/`:refresh_all` (no hint), and unknown `:foo`."""
    df = pl.DataFrame({"a": [1, 2]})
    keys = iter([
        ":",
        *"reload", "enter", "enter",
        "\x15",
        *":reload_all", "enter", "enter",
        "\x15",
        *":refresh_all", "enter", "enter",
        "\x15",
        *":bogus", "enter", "enter",
        "\x15",
        "esc", "q", "q",
    ])
    explore_dataframe(df, title="err_test", input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert "did you mean ':reload'?" in plain
    assert "Unknown command ':reload_all'" in plain
    assert "Unknown command ':refresh_all'" in plain
    assert "Unknown command ':bogus'" in plain


def test_explore_rename_drop_and_help_commands(capsys, tmp_path):
    """Verify :rename preserves file link, :drop closes multiple tabs, and :help renders reference in >."""
    csv_f = tmp_path / "long_quarterly_sales_v2.csv"
    csv_f.write_text("k,v\na,1\nb,2\n", encoding="utf-8")
    keys = iter([
        ":",
        *f'long_quarterly_sales_v2 = "{csv_f}"', "enter", "enter",
        *":rename long_quarterly_sales_v2 sales", "enter", "enter",
        *"d1 = sales -head 1", "enter", "enter",
        *"d2 = sales -tail 1", "enter", "enter",
        *":tables", "enter", "enter",
        *":drop d1 d2", "enter", "enter",
        *":help", "enter", "enter",
        "esc", "q", "q",
    ])
    explore_dataframe(pl.DataFrame(), allow_empty=True, input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert "sales" in plain
    assert "file_path" in plain
    assert ":reload [tab|*] [-keep]" in plain
    assert ":refresh [tab|*] / 0" in plain
    assert ":rename [old] <new>" in plain
    assert ":drop [tab|tables|editors|*]" in plain


def test_explore_tables_full_width_and_left_truncate_on_narrow_term(capsys, tmp_path, monkeypatch):
    """Verify :tables expands file_path to remaining width on wide terminals and left-truncates on narrow ones."""
    import os

    nested = tmp_path / "very_long_folder_segment_one" / "very_long_folder_segment_two"
    nested.mkdir(parents=True)
    pq_file = nested / "quarterly_sales_final.csv"
    pq_file.write_text("a,b\n1,2\n", encoding="utf-8")

    # Narrow 60-col terminal -> left-truncates with `…`, keeping rightmost filename visible
    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((60, 24)),
    )
    keys = iter([":", *f'sales = "{pq_file}"', "enter", "enter", *":tables", "enter", "enter", "esc", "q", "q"])
    explore_dataframe(pl.DataFrame(), allow_empty=True, input_fn=lambda: next(keys))
    plain_narrow = _strip_ansi(capsys.readouterr().out)
    assert "…" in plain_narrow
    assert "quarterly_sales_final.csv" in plain_narrow


def test_explore_X_clears_output_only_and_elastic_variables_width(capsys, monkeypatch):
    """Verify `X` clears `>` only (never closes real tables) and Variables pane auto-expands for long names."""
    import os

    from pytae.explore.ui import _calc_variables_pane_width

    long_name = "quarterly_revenue_summary_2026_final_v2"
    df_long = pl.DataFrame({"a": [1, 2, 3]})
    # Elastic width: short name stays compact, long name expands past old 42-col cap on 180-col terminal
    w_short = _calc_variables_pane_width(["t1"], {"t1": df_long}, {}, 180)
    w_long = _calc_variables_pane_width([long_name], {long_name: df_long}, {}, 180)
    assert w_short == 36
    assert w_long > 42

    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((180, 30)),
    )
    keys = iter([
        ":", *"-head 1", "\x04",    # populate `>`
        "esc",                      # focus `>` in table mode
        "\x18",                     # on `>` -> clears `>` and returns to `long_name`
        ":",                        # reopen split to render Variables pane
        "esc",
        "\x18",                     # on `long_name` -> closes `long_name`
        "q", "q",
    ])
    explore_dataframe({long_name: df_long}, input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert "browse/" in plain
    assert long_name in plain


def test_colon_tab_completion_clip_import_and_P_pin(capsys, monkeypatch):
    """Verify `:` Tab completion, `df = clip` derived import, and `P` pin col/row/both/off."""
    import os

    from pytae.explore.execution import _complete_cmd_token

    # 1. `:` Tab completion (commands + file-linked arg filtering for :reload vs :drop)
    buf, cur, _ = _complete_cmd_token(":tabl", 5, ["a"], ["sales", "derived", ">"], file_linked_tabs=["sales"])
    assert (buf, cur) == (":tables", 7)
    buf2, cur2, _ = _complete_cmd_token(":reload s", 9, ["a"], ["sales", "derived", ">"], file_linked_tabs=["sales"])
    assert (buf2, cur2) == (":reload sales", 13)
    # :reload must NOT complete derived table
    buf3, cur3, _ = _complete_cmd_token(":reload d", 9, ["a"], ["sales", "derived", ">"], file_linked_tabs=["sales"])
    assert (buf3, cur3) == (":reload d", 9)
    # :drop DOES complete derived table
    buf4, cur4, _ = _complete_cmd_token(":drop d", 7, ["a"], ["sales", "derived", ">"], file_linked_tabs=["sales"])
    assert (buf4, cur4) == (":drop derived", 13)
    # :ref completes straight to :refresh
    buf5, cur5, _ = _complete_cmd_token(":ref", 4, ["a"], ["sales", "derived", ">"], file_linked_tabs=["sales"])
    assert (buf5, cur5) == (":refresh", 8)

    # 2. `df = clip` loads from clipboard as derived (not in :tables)
    monkeypatch.setattr(
        "pytae.explore.execution._read_clipboard_df",
        lambda: pl.DataFrame({"k": [1, 2], "v": [10, 20]}),
    )
    keys_clip = iter([":", *"pasted = clip", "enter", "enter", *":tables", "enter", "enter", "esc", "q", "q"])
    explore_dataframe(None, allow_empty=True, input_fn=lambda: next(keys_clip))
    plain_clip = _strip_ansi(capsys.readouterr().out)
    assert "pasted" in plain_clip
    assert "(no file-linked tables)" in plain_clip

    # 3. `P` cycles Prefix Freeze: Cols 1..c -> Rows 1..r -> Both -> Off, and `0` unpins
    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((80, 16)),
    )
    wide_df = pl.DataFrame({f"col_{i:02d}": [f"r{r}_c{i}" for r in range(30)] for i in range(10)})
    keys_pin = iter([
        "right",                 # focus col_01 (2nd col)
        "P",                     # pin cols 1..2 (col_00, col_01)
        "]", "]",                # scroll far right -> col_00 & col_01 stay pinned behind `│`
        "down",                  # focus row #2
        "P",                     # switch to pin rows 1..2
        "page_down",             # scroll down -> rows 1..2 stay pinned above `─`
        "P",                     # pin both cols & rows
        "0",                     # universal reset unpins both
        "q", "q",
    ])
    explore_dataframe(wide_df, title="wide_pin", input_fn=lambda: next(keys_pin))
    plain_pin = _strip_ansi(capsys.readouterr().out)
    assert "Pinned cols 1..2 ('col_01')" in plain_pin
    assert "Pinned rows 1..2" in plain_pin
    assert "+ rows 1..2" in plain_pin
    assert "│" in plain_pin
    assert "Reset 'wide_pin' to original state" in plain_pin


def test_explore_clear_vars_command_and_completion(capsys):
    """Verify `:clear_vars` wipes %py variables while keeping open tables intact and supports Tab completion."""
    from pytae.explore.execution import _complete_cmd_token

    buf, cur, _ = _complete_cmd_token(":cl", 3, ["a"], ["t1", ">"])
    assert (buf, cur) == (":clear_vars", 11)

    df = pl.DataFrame({"a": [1, 2, 3]})
    keys = iter([
        ":",
        *"%py cutoff = 50; items = [1, 2]", "enter", "enter",
        *"@cutoff", "enter", "enter",
        *":clear_vars", "enter", "enter",
        *"@cutoff", "enter", "enter",  # must now raise 'not defined'
        "\x15",
        "esc", "q", "q",
    ])
    explore_dataframe(df, title="t1", input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert "50" in plain
    assert "Variable 'cutoff' is not defined" in plain
    assert " t1 " in plain


def test_explore_find_slash_recycle_and_literal_slash(capsys):
    """Verify `/` when find buffer is empty cycles col -> all -> header, while literal `/` works mid-query."""
    df = pl.DataFrame({"date": ["12/15/2026", "01/01/2026"], "city": ["Boston", "Seattle"]})
    keys = iter([
        "/", *"12/15", "enter",           # col scope with literal `/` inside query
        "/", "/", *"Seattle", "enter",    # `//` cycles to all-columns scope
        "/", "/", "/", *"city", "enter",  # `///` cycles to header jump scope
        "q", "q",
    ])
    explore_dataframe(df, title="find_slash", input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert "Find anywhere [/ or Tab: scope]>" in plain
    assert "Jump to column [/ or Tab: scope]>" in plain
    assert "Column 'city'" in plain

    # Multi-table: dedicated `T` jumps directly to `sales_q1`
    keys_multi = iter([
        "T", *"sales", "enter",
        "q", "q",
    ])
    explore_dataframe(
        {
            "alpha": pl.DataFrame({"x": [1]}),
            "sales_q1": pl.DataFrame({"rev": [42]}),
            "titanic": pl.DataFrame({"pclass": [3]}),
        },
        input_fn=lambda: next(keys_multi),
    )
    plain_m = _strip_ansi(capsys.readouterr().out)
    assert "Jump to table>" in plain_m
    assert "Table 'sales_q1'" in plain_m
    assert "42" in plain_m


def test_explore_variables_pane_scrolls_with_pgup_pgdn(capsys, monkeypatch):
    """Verify PgUp/PgDn in `:` mode scrolls Variables pane and shows (start-end/total) in header."""
    import os

    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((120, 22)),
    )
    many_tables = {f"tbl_{i:02d}": pl.DataFrame({"a": [i]}) for i in range(1, 16)}
    keys = iter([
        ":",
        "page_down", "page_down", "page_down",  # scroll Variables down to reveal tbl_15
        "page_up",                              # scroll back up
        "esc", "q", "q",
    ])
    explore_dataframe(many_tables, input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert "Session (1-" in plain
    assert "/17)" in plain
    assert "tbl_15" in plain


def test_explore_ctrl_l_variables_focus_scroll_and_enter(capsys, monkeypatch):
    """Verify Ctrl+l focuses Variables pane, Up/Down scrolls, Enter opens table or inspects %py var."""
    import os

    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((120, 22)),
    )
    many_tables = {f"tbl_{i:02d}": pl.DataFrame({"val": [i * 100]}) for i in range(1, 13)}
    keys = iter([
        ":",
        *"%py secret = 'hello_var'", "enter", "enter",
        "\x0c",        # Ctrl+l -> focus Variables pane
        "end",         # jump to last entry (`secret`)
        "enter",       # inspect `secret` in `>`
        "\x0c",        # Ctrl+l -> back to Variables
        "home",        # jump to `browse/`
        "down", "down", "down",  # move to `tbl_03`
        "enter",       # open `tbl_03` (val == 300)
        "esc", "q", "q",
    ])
    explore_dataframe(many_tables, input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert "Open/Inspect" in plain
    assert "hello_var" in plain
    assert "300" in plain


def test_multiline_filter_sort_notice_and_left_truncated_ctrl_y(capsys, monkeypatch):
    """Verify long filter+sort CLI wraps up to 3 lines while Ctrl+y copies full CLI and shows 1-line left-truncated notice."""
    import os

    from pytae.explore.formatting import _format_copied_cli_notice, _format_view_cli_notice

    # Unit checks for 3-line wrap & 1-line left-truncated Copied CLI
    filters = {
        "species_name": ("==", "Adelie"),
        "island_name": ("==", "Torgersen"),
        "gender_label": ("==", "Male"),
    }
    sorts = [("body_mass_grams", True), ("flipper_length_mm", False)]
    wrapped = _format_view_cli_notice(filters, sorts, 42, max_width=60, max_lines=3)
    w_lines = wrapped.splitlines()
    assert 2 <= len(w_lines) <= 3
    assert all(len(ln) <= 58 for ln in w_lines)
    assert "(42 r · Ctrl+y copy)" in w_lines[-1]

    copied_msg = _format_copied_cli_notice(
        '-filter "species_name == \'Adelie\' and island_name == \'Torgersen\'" -arrange "body_mass_grams desc"',
        max_width=60,
    )
    assert "\n" not in copied_msg
    assert copied_msg.startswith("Copied CLI: …")
    assert copied_msg.endswith('body_mass_grams desc"')

    # End-to-end TUI check at narrow 60-col width (both 100% table view and split view via `:` + Ctrl+w)
    monkeypatch.setattr(
        "pytae.explore.shutil.get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((60, 24)),
    )
    df = pl.DataFrame({
        "species_name": ["Adelie", "Gentoo"],
        "island_name": ["Torgersen", "Biscoe"],
        "body_mass_grams": [3750, 5000],
    })
    copied: list[str] = []

    keys = iter([
        "f",      # filter species_name == 'Adelie'
        "right",
        "f",      # filter island_name == 'Torgersen'
        "right",
        "s", "s", # sort body_mass_grams desc -> spills onto 2+ lines at 60 cols
        ":",      # open split
        "\x17",  # Ctrl+w -> table focus with split open (should also spill cleanly!)
        "\x19",   # Ctrl+y copies FULL command, shows 1-line left-truncated notice
        "esc",    # close split
        "q", "q",
    ])
    explore_dataframe(
        df,
        title="wide_filter",
        input_fn=lambda: next(keys),
        clipboard_fn=lambda txt: (copied.append(txt), True)[1],
    )
    plain = _strip_ansi(capsys.readouterr().out)
    assert copied == [
        '-filter "species_name == \'Adelie\' and island_name == \'Torgersen\'" -arrange "body_mass_grams desc"'
    ]
    assert '-arrange "body_mass_grams desc"' in plain
    assert "Copied CLI: …" in plain


def test_explore_X_actually_releases_dataframe_references_mid_session():
    """Verify pressing `X` drops ALL references (including caller dict & `%py` py_ns) while TUI is still open."""
    import gc
    import weakref

    big_df = pl.DataFrame({"x": list(range(10_000))})
    small_df = pl.DataFrame({"y": [1, 2]})
    weak_big = weakref.ref(big_df)
    owned = {"big": big_df, "small": small_df}
    del big_df, small_df

    alive_after_X: list[bool] = []
    seq = [
        ":",
        *list("%py z = 1"),  # injects `big` and `df` into py_ns!
        "\x04",
        *list(":drop big"),  # close `big` -> MUST drop every reference including py_ns!
        "\x04",
        "esc",
        "CHECK_WEAKREF",
        "q", "q",
    ]
    it = iter(seq)

    def _next_key() -> str:
        k = next(it)
        if k == "CHECK_WEAKREF":
            gc.collect()
            alive_after_X.append(weak_big() is not None)
            return next(it)
        return k

    explore_dataframe(owned, input_fn=_next_key, consume_input=True)
    assert owned == {}
    assert alive_after_X == [False]


def test_explore_all_null_column_zero_row_filter_hint_and_undo(capsys):
    """Verify filtering an all-null col to 0 rows shows the inline undo hint and 3rd-tap `f` restores rows."""
    df = pl.DataFrame({"empty_col": [None, None, None], "id": [1, 2, 3]})
    copied: list[str] = []
    keys = iter([
        "f",      # 1st tap: empty_col.isna() -> 3 rows
        "f",      # 2nd tap: empty_col.notna() -> 0 rows + inline undo hint
        "f",      # 3rd tap: removes filter -> back to 3 rows!
        "a",      # copy restored 3 rows
        "q", "q",
    ])
    explore_dataframe(
        df,
        title="nulls_tbl",
        input_fn=lambda: next(keys),
        clipboard_fn=lambda txt: (copied.append(txt), True)[1],
    )
    plain = _strip_ansi(capsys.readouterr().out)
    assert "0 rows match active filter(s)." in plain
    assert "Press 'f' to undo on the filtered column" in plain
    assert len(copied[0].splitlines()) - 1 == 3


def test_explore_reload_delta_keep_view_and_drop_derived(capsys, tmp_path):
    """Verify :reload delta notice, :reload -keep, :drop_derived (no disk reload), and :reload * delta notice."""
    sales_csv = tmp_path / "sales.csv"
    sales_csv.write_text("id,amt\n1,10\n2,20\n", encoding="utf-8")
    phase = {"step": 0}
    head = [
        ":",
        *f'sales = "{sales_csv}"', "enter", "enter",
        *"derived = sales -head 1", "enter", "enter",
        *"%py cutoff = 99", "enter", "enter",
        "\x17",  # focus table (`derived`)
        "shift_tab",  # switch to `sales`
        "s",          # sort `sales` (marks `sales*`)
        ":",
    ]
    mid = [
        *":drop_derived", "enter", "enter",
        *":reload sales -keep", "enter", "enter",
    ]
    tail = [
        *":reload *", "enter", "enter",
        "esc", "q", "q",
    ]
    it_head = iter(head)
    it_mid = iter(mid)
    it_tail = iter(tail)

    def _next_key() -> str:
        if phase["step"] == 0:
            try:
                return next(it_head)
            except StopIteration:
                sales_csv.write_text("id,amt\n1,10\n2,20\n3,30\n", encoding="utf-8")
                phase["step"] = 1
        if phase["step"] == 1:
            try:
                return next(it_mid)
            except StopIteration:
                sales_csv.write_text("id,amt\n1,10\n2,20\n3,30\n4,40\n", encoding="utf-8")
                phase["step"] = 2
        return next(it_tail)

    explore_dataframe(pl.DataFrame(), allow_empty=True, input_fn=_next_key)
    plain = _strip_ansi(capsys.readouterr().out)
    assert "Dropped 2 derived, cleared '>'" in plain
    assert "Reloaded 'sales' (3x2, +1r/+0c)" in plain
    assert "Reloaded 1 (+1r/+0c)" in plain


def test_explore_reload_keep_drops_removed_col_filter(capsys, tmp_path):
    """Verify :reload -keep drops filters on removed columns while keeping surviving sorts/formats."""
    csv_f = tmp_path / "t.csv"
    csv_f.write_text("id,amt\n1,10\n2,20\n", encoding="utf-8")
    phase = {"step": 0}
    head = [
        ":",
        *f't = "{csv_f}"', "enter", "enter",
        "\x17",  # focus table (`t`)
        "s",     # sort `id`
        "l",     # move to `amt`
        "f",     # filter `amt`
        ":",
    ]
    tail = [
        *":reload t -keep", "enter", "enter",
        "esc", "q", "q",
    ]
    it_head = iter(head)
    it_tail = iter(tail)

    def _next_key() -> str:
        if phase["step"] == 0:
            try:
                return next(it_head)
            except StopIteration:
                csv_f.write_text("id,other\n1,100\n2,200\n", encoding="utf-8")
                phase["step"] = 1
        return next(it_tail)

    explore_dataframe(pl.DataFrame(), allow_empty=True, input_fn=_next_key)
    plain = _strip_ansi(capsys.readouterr().out)
    assert "Reloaded 't' (2x2, +0r/+0c), dropped 1 filter(s)" in plain


def test_explore_refresh_resets_view_state(tmp_path):
    """Verify :refresh resets active table view state without reloading."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.state import _ExploreState

    csv_f = tmp_path / "sales.csv"
    csv_f.write_text("id,amt\n1,10\n2,20\n", encoding="utf-8")
    df = pl.read_csv(csv_f)
    st = _ExploreState(
        tab_names=["sales", ">"],
        tab_frames={"sales": df, ">": pl.DataFrame()},
        title="sales",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="sales",
        cmd_target_tab="sales",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_sources={"sales": str(csv_f)},
    )
    st.tab_sorts["sales"] = [("amt", True)]
    assert st.tab_marker("sales") == "*"
    _exec_cmd_expr(st, ":refresh")
    assert not st.tab_sorts.get("sales")
    assert st.tab_marker("sales") == ""
    assert "Reset 'sales' to original state" in st.notice_msg


def test_explore_diff_against_open_tab_alias():
    """Verify `-diff <tab>` resolves in-memory open tabs in the TUI instead of looking for a file path."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.state import _ExploreState

    p = pl.DataFrame({"species": ["Adelie", "Chinstrap"], "bill_length_mm": [39.1, 46.5]})
    m = pl.DataFrame({"mpg": [21.0, 22.8], "cyl": [6, 4]})
    st = _ExploreState(
        tab_names=["penguins", "mpg", ">"],
        tab_frames={"penguins": p, "mpg": m, ">": pl.DataFrame()},
        title="penguins",
        active_tab_idx=0,
        raw_df=p,
        display_df=p,
        last_source_tab="penguins",
        cmd_target_tab="penguins",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
    )
    _exec_cmd_expr(st, "-diff mpg")
    out_text = "\n".join(st.tab_frames[">"]["output"].to_list())
    assert "Right (target): mpg" in out_text
    assert "Rows: 2 vs 2 (+0)" in out_text


def test_explore_multitable_tab_completion_and_sql_join():
    """Verify Tab completes open tab names after -diff/-join/-concat and -sql sees other open tabs."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.execution import _complete_cmd_token
    from pytae.explore.state import _ExploreState

    # Tab completion after -diff, -join, -concat (excluding `>`)
    buf1, cur1, _ = _complete_cmd_token("-diff m", 7, ["species"], ["penguins", "mpg", ">"])
    assert (buf1, cur1) == ("-diff mpg", 9)
    buf2, cur2, msg2 = _complete_cmd_token("-diff ", 6, ["species"], ["penguins", "mpg", ">"])
    assert (buf2, cur2) == ("-diff ", 6)
    assert "penguins" in msg2 and "mpg" in msg2 and ">" not in msg2
    buf3, cur3, _ = _complete_cmd_token("-join p", 7, ["id"], ["penguins", "mpg", ">"])
    assert (buf3, cur3) == ("-join penguins", 14)
    buf4, cur4, _ = _complete_cmd_token('-concat "penguins,m', 19, ["id"], ["penguins", "mpg", ">"])
    assert (buf4, cur4) == ('-concat "penguins,mpg', 21)

    # -sql against active table can join another open tab
    left = pl.DataFrame({"id": [1, 2], "lval": [10, 20]})
    right = pl.DataFrame({"id": [1, 2], "rval": [100, 200]})
    st = _ExploreState(
        tab_names=["left_t", "right_t", ">"],
        tab_frames={"left_t": left, "right_t": right, ">": pl.DataFrame()},
        title="left_t",
        active_tab_idx=0,
        raw_df=left,
        display_df=left,
        last_source_tab="left_t",
        cmd_target_tab="left_t",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
    )
    _exec_cmd_expr(st, '-sql "SELECT l.id, l.lval, r.rval FROM left_t l JOIN right_t r ON l.id = r.id ORDER BY l.id"')
    res_df = st.tab_frames[">"]
    assert res_df.shape == (2, 3)
    assert res_df["rval"].to_list() == [100, 200]


def test_explore_multitable_cli_parity_matrix():
    """Parity matrix: every multi-table CLI flag (-diff, -join, -concat, -sql) works against open tabs in -i."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.state import _ExploreState

    a = pl.DataFrame({"id": [1, 2], "val": [10, 20]})
    b = pl.DataFrame({"id": [1, 2], "val": [10, 25]})
    st = _ExploreState(
        tab_names=["t_a", "t_b", ">"],
        tab_frames={"t_a": a, "t_b": b, ">": pl.DataFrame()},
        title="t_a",
        active_tab_idx=0,
        raw_df=a,
        display_df=a,
        last_source_tab="t_a",
        cmd_target_tab="t_a",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
    )
    # 1. -diff
    _exec_cmd_expr(st, "-diff t_b")
    assert "Right (target): t_b" in "\n".join(st.tab_frames[">"]["output"].to_list())
    # 2. -join
    _exec_cmd_expr(st, '-join "left=t_a,right=t_b,on=id,how=inner"')
    assert st.tab_frames[">"].shape == (2, 3)
    # 3. -concat
    _exec_cmd_expr(st, '-concat "frames=t_a,t_b"')
    assert st.tab_frames[">"].shape == (4, 2)
    # 4. -sql
    _exec_cmd_expr(st, '-sql "SELECT a.id, a.val AS av, b.val AS bv FROM t_a a JOIN t_b b ON a.id = b.id ORDER BY a.id"')
    assert st.tab_frames[">"]["bv"].to_list() == [10, 25]


def test_explore_spaced_path_tables_and_reload(tmp_path):
    """Verify file paths with spaces work cleanly across :tables and :reload."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.state import _ExploreState

    spaced_dir = tmp_path / "my data folder"
    spaced_dir.mkdir()
    csv_f = spaced_dir / "quarterly sales.csv"
    csv_f.write_text("id,amt\n1,10\n", encoding="utf-8")
    df = pl.read_csv(csv_f)
    st = _ExploreState(
        tab_names=["sales", ">"],
        tab_frames={"sales": df, ">": pl.DataFrame()},
        title="sales",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="sales",
        cmd_target_tab="sales",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_sources={"sales": str(csv_f)},
    )

    _exec_cmd_expr(st, ":tables")
    assert str(csv_f) in st.tab_frames[">"]["file_path"].to_list()

    csv_f.write_text("id,amt\n1,10\n2,20\n", encoding="utf-8")
    _exec_cmd_expr(st, ":reload sales")
    assert st.tab_frames["sales"].shape == (2, 2)


def test_explore_load_dir_glob_opts_and_sh(tmp_path):
    """Verify :load <dir|glob> loads supported files as linked tabs, skips non-tabular files, and :sh sets pending_shell."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.state import _ExploreState

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "alpha.csv").write_text("id;v\n1;10\n", encoding="utf-8")
    (data_dir / "beta-2.csv").write_text("id;v\n2;20\n", encoding="utf-8")
    (data_dir / "notes.txt").write_text("ignore me", encoding="utf-8")

    st = _ExploreState(
        tab_names=[">"],
        tab_frames={">": pl.DataFrame()},
        title=">",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab=">",
        cmd_target_tab="",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
    )

    _exec_cmd_expr(st, f':load "{data_dir}" -opts "sep=;"')
    assert "alpha" in st.tab_frames
    assert "beta_2" in st.tab_frames
    assert "notes" not in st.tab_frames
    assert st.tab_frames["alpha"].shape == (1, 2)
    assert st.tab_frames["beta_2"]["v"].to_list() == [20]
    assert "alpha" in st.tab_sources
    assert st.notice_msg == "Loaded 2 file(s)"

    # Re-loading via glob deduplicates colliding tab names
    _exec_cmd_expr(st, f':load "{data_dir}/*.csv" -opts "sep=;"')
    assert "alpha_2" in st.tab_frames
    assert "beta_2_2" in st.tab_frames
    assert st.notice_msg == "Loaded 2 file(s)"

    # `:sh` and `:pytae` mode toggles are retired in favor of the unified prompt
    with pytest.raises(ValueError, match="Unknown command ':sh'"):
        _exec_cmd_expr(st, ":sh")
    with pytest.raises(ValueError, match="Unknown command ':pytae'"):
        _exec_cmd_expr(st, ":pytae")

    st.shell_mode = True
    _exec_cmd_expr(st, "echo HELLO_FROM_SH_MODE")
    assert "HELLO_FROM_SH_MODE" in "\n".join(st.tab_frames[">"]["output"].to_list())
    assert st.shell_mode is True


def test_explore_shell_path_tab_completion(tmp_path, monkeypatch):
    """Verify Tab completes filesystem files/dirs in `sh>` mode and after `:load`."""
    from pytae.explore.execution import _complete_cmd_token, _complete_shell_path

    sub = tmp_path / "reports"
    sub.mkdir()
    (sub / "annual.csv").write_text("a\n1\n", encoding="utf-8")
    (tmp_path / "sales.csv").write_text("a\n1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    buf1, cur1, _ = _complete_shell_path("cat sal", 7)
    assert buf1 == "cat sales.csv" and cur1 == len(buf1)

    buf2, cur2, _ = _complete_shell_path("cd rep", 6)
    assert buf2.startswith("cd reports") and buf2[-1] in ("/", "\\") and cur2 == len(buf2)

    buf3, cur3, _ = _complete_cmd_token(":load rep", 9, ["a"], ["t", ">"])
    assert buf3.startswith(":load reports") and buf3[-1] in ("/", "\\") and cur3 == len(buf3)


def test_explore_sh_mode_single_enter_and_backslash_continuation():
    """Verify `sh>` runs commands on 1x Enter, continues on trailing `\\`, and exits on 1x Enter `exit`."""
    from pytae.explore.cmd_handlers import handle_cmd_key
    from pytae.explore.state import _ExploreState

    st = _ExploreState(
        tab_names=[">"],
        tab_frames={">": pl.DataFrame()},
        title=">",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab=">",
        cmd_target_tab="",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        shell_mode=True,
    )
    noop_copy = lambda _s: True

    # Trailing backslash inserts newline instead of executing
    st.cmd_buf = "echo a \\"
    st.cmd_cursor = len(st.cmd_buf)
    handle_cmd_key(st, "enter", noop_copy)
    assert "\n" in st.cmd_buf
    assert st.shell_mode is True

    # Single Enter executes immediately
    st.cmd_buf = "echo SINGLE_ENTER_OK"
    st.cmd_cursor = len(st.cmd_buf)
    handle_cmd_key(st, "enter", noop_copy)
    assert st.cmd_buf == ""
    assert "SINGLE_ENTER_OK" in "\n".join(st.tab_frames[">"]["output"].to_list())


def test_explore_table_undo_u_and_UD_paging():
    """Verify `u` undoes sort/filter/format/0/:refresh cleanly, and `U`/`D` page up/down."""
    from pytae.explore.session_cmds import _exec_session_cmd
    from pytae.explore.state import _ExploreState
    from pytae.explore.table_handlers import handle_table_key

    df = pl.DataFrame({"grp": ["b", "a", "a", "c"], "val": [20, 10, 30, 40]})
    st = _ExploreState(
        tab_names=["sales", ">"],
        tab_frames={"sales": df, ">": pl.DataFrame()},
        title="sales",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="sales",
        cmd_target_tab="sales",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
    )
    kw = dict(visible_data_rows=2, visible_cols=2, max_row_offset=2, max_notice_lines=1, term_w=100, term_h=24, copy_fn=lambda _: True, max_copy_rows=100)

    # U/D paging
    handle_table_key(st, "D", **kw)
    assert st.selected_row_idx == 2
    handle_table_key(st, "U", **kw)
    assert st.selected_row_idx == 0

    # Nothing to undo initially
    handle_table_key(st, "u", **kw)
    assert st.notice_msg == "Nothing to undo"

    # Sort -> filter -> 0 reset -> undo restores filter+sort -> undo restores sort -> undo restores original
    handle_table_key(st, "s", **kw)
    assert st.tab_sorts["sales"] == [("grp", False)]
    handle_table_key(st, "f", **kw)
    assert "grp" in st.tab_filters["sales"]
    handle_table_key(st, "0", **kw)
    assert not st.tab_filters.get("sales") and not st.tab_sorts.get("sales")

    handle_table_key(st, "u", **kw)
    assert st.notice_msg == "Undone"
    assert "grp" in st.tab_filters["sales"] and st.tab_sorts["sales"] == [("grp", False)]

    handle_table_key(st, "u", **kw)
    assert not st.tab_filters.get("sales") and st.tab_sorts["sales"] == [("grp", False)]

    handle_table_key(st, "u", **kw)
    assert not st.tab_sorts.get("sales")

    # :refresh is also undoable with `u`
    handle_table_key(st, "s", **kw)
    _exec_session_cmd(st, ":refresh", ":refresh")
    assert not st.tab_sorts.get("sales")
    handle_table_key(st, "u", **kw)
    assert st.tab_sorts["sales"] == [("grp", False)]


def test_explore_editor_tab_edit_indent_save_run_and_render(tmp_path):
    """Verify :edit opens a script tab with line numbers, auto-indent, Ctrl+s save, F5/:run, and * dirty marker."""
    from pytae.explore.editor import handle_editor_key, render_editor_viewport
    from pytae.explore.session_cmds import _exec_session_cmd
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _DEFAULT_THEME

    sales = pl.DataFrame({"id": [1, 2], "amt": [10, 20]})
    st = _ExploreState(
        tab_names=["sales", ">"],
        tab_frames={"sales": sales, ">": pl.DataFrame()},
        title="sales",
        active_tab_idx=0,
        raw_df=sales,
        display_df=sales,
        last_source_tab="sales",
        cmd_target_tab="sales",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
    )

    script_p = tmp_path / "calc.py"
    _exec_session_cmd(st, f':edit "{script_p}"', f':edit "{script_p}"')
    assert st.title == "calc.py"
    assert st.is_editor_tab("calc.py")
    assert st.cmd_mode is False
    assert st.cmd_target_tab == "sales"  # stays pointing at data table

    buf = st.tab_editors["calc.py"]
    for ch in "def f():":
        handle_editor_key(st, buf, ch, 10)
    handle_editor_key(st, buf, "enter", 10)
    assert buf.lines == ["def f():", "    "]
    assert buf.cursor_col == 4
    assert st.tab_marker("calc.py") == "*"

    for ch in "return 1":
        handle_editor_key(st, buf, ch, 10)
    handle_editor_key(st, buf, "enter", 10)
    assert buf.lines[2] == ""  # dedented after return

    # Ctrl+s saves and clears dirty marker
    handle_editor_key(st, buf, "\x13", 10)
    assert script_p.exists()
    assert st.tab_marker("calc.py") == ""

    # Ctrl+a selects all (without overwriting clipboard); Ctrl+c copies pure code without line numbers or │ gutter
    copied_ed: list[str] = []
    handle_editor_key(st, buf, "\x01", 10, copy_fn=lambda txt: (copied_ed.append(txt), True)[1])
    assert copied_ed == []
    handle_editor_key(st, buf, "ctrl_c", 10, copy_fn=lambda txt: (copied_ed.append(txt), True)[1])
    assert copied_ed == [buf.text]
    assert "│" not in copied_ed[0]
    handle_editor_key(st, buf, "esc", 10)

    # Render shows line numbers & syntax highlighting (ON by default)
    ed_lines, cur_seq = render_editor_viewport(buf, 80, 5, _DEFAULT_THEME, base_row=2, focused=True, show_line_numbers=True)
    plain = _strip_ansi("\n".join(ed_lines))
    assert "  1 │ def f():" in plain
    assert "  2 │     return 1" in plain
    assert "\x1b[" in cur_seq

    # Ctrl+n toggles gutter off/on so OS mouse drag grabs pure code
    handle_editor_key(st, buf, "\x0e", 10)
    assert st.editor_line_numbers is False
    ed_no_num, _ = render_editor_viewport(buf, 80, 5, _DEFAULT_THEME, base_row=2, focused=True, show_line_numbers=False)
    plain_no_num = _strip_ansi("\n".join(ed_no_num))
    assert "│" not in plain_no_num
    assert plain_no_num.startswith("def f():")
    handle_editor_key(st, buf, "\x0e", 10)
    assert st.editor_line_numbers is True

    # :y [line | start-end | *] copies pure code lines
    yanked: list[str] = []
    import pytae.explore.session_cmds as _sc

    orig_copy = _sc._default_clipboard_copy
    _sc._default_clipboard_copy = lambda txt: (yanked.append(txt), True)[1]
    try:
        buf.lines = ["line1", "line2", "line3"]
        buf.cursor_row = 1
        _exec_session_cmd(st, ":y", ":y")
        assert yanked[-1] == "line2"
        _exec_session_cmd(st, ":y 1-2", ":y 1-2")
        assert yanked[-1] == "line1\nline2"
        _exec_session_cmd(st, ":y 3", ":y 3")
        assert yanked[-1] == "line3"
        _exec_session_cmd(st, ":y *", ":y *")
        assert yanked[-1] == "line1\nline2\nline3"
    finally:
        _sc._default_clipboard_copy = orig_copy

    # Execute `.py` via subprocess runner: handles `if __name__ == '__main__'`, `argparse`, `sys.exit(0)`, no `py_ns` leak
    buf.lines = [
        "import argparse, sys",
        "if __name__ == '__main__':",
        "    argparse.ArgumentParser().parse_args()",
        "    for i in range(3):",
        "        print(f'row_{i}')",
        "    sys.exit(0)",
    ]
    buf.dirty = True
    handle_editor_key(st, buf, "f5", 10)
    assert st.title == ">"
    assert st.tab_frames[">"]["output"].to_list() == ["row_0", "row_1", "row_2"]
    assert "i" not in st.py_ns

    # Ctrl+o from editor -> `>` -> Ctrl+o returns to the exact editor tab
    from pytae.explore.table_handlers import handle_table_key

    handle_editor_key(st, buf, "\x0f", 10)
    assert st.title == ">"
    handle_table_key(
        st, "\x0f",
        visible_data_rows=5, visible_cols=2, max_row_offset=0, max_notice_lines=1,
        term_w=100, term_h=24, copy_fn=lambda _: True, max_copy_rows=100,
    )
    assert st.title == "calc.py"

    # Ctrl+d in `>` also jumps right back to the editor tab it was run from
    handle_editor_key(st, buf, "\x0f", 10)
    assert st.title == ">"
    handle_table_key(
        st, "\x04",
        visible_data_rows=5, visible_cols=2, max_row_offset=0, max_notice_lines=1,
        term_w=100, term_h=24, copy_fn=lambda _: True, max_copy_rows=100,
    )
    assert st.title == "calc.py"

    # :run has been removed (use Ctrl+d / F5 inside the editor)
    with pytest.raises(ValueError, match="Unknown command ':run calc.py'"):
        _exec_session_cmd(st, ":run calc.py", ":run calc.py")

    # :drop removes the editor tab cleanly
    _exec_session_cmd(st, ":drop calc.py", ":drop calc.py")
    assert not st.is_editor_tab("calc.py")
    assert "calc.py" not in st.tab_frames

    # Bare :edit creates scratch.py when none open, returns to last_editor_tab when open, and :w saves it
    _exec_session_cmd(st, ":edit", ":edit")
    assert st.title == "scratch.py"
    st.tab_editors["scratch.py"].lines = ["x = 42"]
    st.tab_editors["scratch.py"].dirty = True
    st.activate_tab("sales", restore_view=True, update_target=True)
    _exec_session_cmd(st, ":edit", ":edit")
    assert st.title == "scratch.py"
    saved_out = tmp_path / "saved_scratch.py"
    _exec_session_cmd(st, f':w "{saved_out}"', f':w "{saved_out}"')
    assert saved_out.exists() and saved_out.read_text(encoding="utf-8").strip() == "x = 42"
    assert st.tab_marker("scratch.py") == ""


def test_explore_browse_folder_browser_tab(tmp_path, monkeypatch):
    """Verify :browse renders inline expandable tree jailed to cwd, supports collapse/0/dotfiles/open/Ctrl+b/Ctrl+x."""
    from pytae.explore.browser import handle_browser_key, render_browser_viewport, toggle_browse_tab
    from pytae.explore.session_cmds import _exec_session_cmd
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _DEFAULT_THEME

    sub = tmp_path / "sub"
    deep = sub / "deep"
    deep.mkdir(parents=True)
    (sub / "data.csv").write_text("k,v\n1,10\n2,20\n", encoding="utf-8")
    (tmp_path / "script.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".secret").write_text("hidden\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    st = _ExploreState(
        tab_names=[">"],
        tab_frames={">": pl.DataFrame()},
        title=">",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab=">",
        cmd_target_tab="",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
    )
    _exec_session_cmd(st, ":browse", ":browse")
    assert st.title == "browse/"
    assert st.is_browser_tab("browse/")
    b = st.tab_browsers["browse/"]
    labels = [e[0] for e in b.entries]
    assert "▸ sub/" in labels and "  script.py" in labels
    assert not any(".secret" in lbl for lbl in labels)

    # `.` toggles hidden dotfiles
    handle_browser_key(st, b, ".", 10)
    assert any(".secret" in e[0] for e in b.entries)
    handle_browser_key(st, b, ".", 10)
    assert not any(".secret" in e[0] for e in b.entries)

    # Expand sub/ inline with Enter
    b.selected_idx = [e[0] for e in b.entries].index("▸ sub/")
    handle_browser_key(st, b, "enter", 10)
    labels = [e[0] for e in b.entries]
    assert "▾ sub/" in labels
    assert "▸ deep/" in labels
    assert "  data.csv" in labels

    # Render shows expanded tree
    rendered = _strip_ansi("\n".join(render_browser_viewport(b, 80, 10, _DEFAULT_THEME, focused=True)))
    assert "▾ sub/" in rendered and "data.csv" in rendered

    # Open script.py -> opens as new editor tab; browse/ stays open
    b.selected_idx = [e[0] for e in b.entries].index("  script.py")
    handle_browser_key(st, b, "enter", 10)
    assert st.title == "script.py" and st.is_editor_tab("script.py")
    assert "browse/" in st.tab_browsers

    # Return to browse/ -> open data.csv inside expanded sub/ as file-linked table tab
    st.activate_tab("browse/", restore_view=True, update_target=False)
    b.selected_idx = [e[0] for e in b.entries].index("  data.csv")
    handle_browser_key(st, b, "enter", 10)
    assert st.title == "data" and "data" in st.tab_sources
    assert st.tab_frames["data"].shape == (2, 2)

    # `0` collapses all expanded folders
    st.activate_tab("browse/", restore_view=True, update_target=False)
    handle_browser_key(st, b, "0", 10)
    assert not b.expanded
    assert "▸ sub/" in [e[0] for e in b.entries]

    # Expand then collapse with `left`
    b.selected_idx = [e[0] for e in b.entries].index("▸ sub/")
    handle_browser_key(st, b, "right", 10)
    assert sub.resolve() in b.expanded
    handle_browser_key(st, b, "left", 10)
    assert sub.resolve() not in b.expanded

    # Ctrl+x closes browse/ cleanly; Ctrl+b re-opens it at index 0 and toggles back
    handle_browser_key(st, b, "\x18", 10)
    assert not st.is_browser_tab("browse/")
    assert "browse/" not in st.tab_names
    toggle_browse_tab(st)
    assert st.title == "browse/" and st.tab_names[0] == "browse/"
    toggle_browse_tab(st)
    assert st.title == "browse/"  # stays on browse/ (no toggling away)

    # Any text file (e.g. .sh) opens in editor and runs via Ctrl+d; binary files are skipped cleanly
    sh_f = tmp_path / "hello.sh"
    sh_f.write_text("echo HELLO_SH_RUN\n", encoding="utf-8")
    bin_f = tmp_path / "blob.bin"
    bin_f.write_bytes(b"\x89PNG\x00\x00\x00")
    toggle_browse_tab(st)
    b = st.tab_browsers["browse/"]
    b.refresh()
    b.selected_idx = [e[0] for e in b.entries].index("  hello.sh")
    handle_browser_key(st, b, "enter", 10)
    assert st.title == "hello.sh" and st.tab_editors["hello.sh"].lang == "sh"
    from pytae.explore.editor import run_editor_buffer

    run_editor_buffer(st, st.tab_editors["hello.sh"])
    assert st.title == ">"
    assert "HELLO_SH_RUN" in "\n".join(st.tab_frames[">"]["output"].to_list())

    toggle_browse_tab(st)
    b = st.tab_browsers["browse/"]
    b.selected_idx = [e[0] for e in b.entries].index("  blob.bin")
    handle_browser_key(st, b, "enter", 10)
    assert st.title == ">" and "Binary file:" in st.notice_msg


def test_explore_default_shell_mode_and_dynamic_prompt(capsys, tmp_path, monkeypatch):
    """Verify default launch uses unified prompt with dynamic cwd, 1x Enter runs shell, and %pytae runs pipelines."""
    monkeypatch.chdir(tmp_path)
    keys = iter([
        ":",
        *"echo SHELL_DEFAULT_OK", "enter",
        *"%pytae -head 1", "enter", "enter",
        "esc", "q", "q",
    ])
    _raw_explore_dataframe(pl.DataFrame({"a": [1, 2]}), title="t", input_fn=lambda: next(keys))
    plain = _strip_ansi(capsys.readouterr().out)
    assert tmp_path.name in plain
    assert "SHELL_DEFAULT_OK" in plain
    assert "%py/%sql/%pytae Data" in plain


def test_shell_streaming_ansi_strip_and_guards():
    """Verify streaming updates, ANSI stripping, Ctrl+c cancel, venv guard, and interactive cmd guard."""
    import sys

    from pytae.explore.execution import _run_shell_cmd

    # Venv switch guard notice
    lines_v, notice_v = _run_shell_cmd("!deactivate")
    assert lines_v == [] and "Switch virtualenvs before launching" in notice_v

    # Interactive command guardrails
    lines_i, notice_i = _run_shell_cmd("!vim test.py")
    assert lines_i == [] and "Interactive command" in notice_i
    lines_g, notice_g = _run_shell_cmd("!git commit")
    assert lines_g == [] and "Interactive command" in notice_g
    lines_p, notice_p = _run_shell_cmd("!python")
    assert lines_p == [] and "Interactive command" in notice_p

    # ANSI escape stripping + streaming callback
    py_exe = sys.executable
    seen_updates: list[list[str]] = []
    cmd = f'!{py_exe} -c "import time; print(\'\\x1b[32mline1\\x1b[0m\'); time.sleep(0.15); print(\'line2\')"'
    out_lines, notice_ok = _run_shell_cmd(cmd, on_update=lambda snap: seen_updates.append(snap))
    assert notice_ok == ""
    assert out_lines == ["line1", "line2"]
    assert all("\x1b[" not in ln for ln in out_lines)

    # Ctrl+c cancellation terminates running command cleanly
    cancel_calls = 0

    def _cancel_after_tick() -> bool:
        nonlocal cancel_calls
        cancel_calls += 1
        return cancel_calls >= 3

    _, notice_c = _run_shell_cmd(f'!{py_exe} -c "import time; time.sleep(10)"', check_cancel=_cancel_after_tick)
    assert notice_c.startswith("Cancelled:")


def test_active_color_applies_to_browse_and_output(capsys, tmp_path):
    """Verify :active_color styles active browse/ and > tabs the same as tables and editors."""
    cfg = tmp_path / "config.json"
    keys = iter([
        ":",
        *":active_color='#2B5B84'", "enter", "enter",
        "\x02",  # focus browse/
        "\x0f",  # focus >
        "q", "q",
    ])
    explore_dataframe(pl.DataFrame({"a": [1]}), title="t1", input_fn=lambda: next(keys), config_path=cfg)
    out = capsys.readouterr().out
    assert "\x1b[1;38;2;244;246;245;48;2;43;91;132m" in out  # active section banner #2B5B84
    assert "\x1b[1;38;2;244;246;245;48;2;82;121;111m browse/ \x1b[0m" in out  # active tab pill default sage #52796F
    assert "\x1b[1;38;2;244;246;245;48;2;43;91;132m Output \x1b[0m" in out  # active Output banner #2B5B84
    assert "\x1b[1;38;2;244;246;245;48;2;43;91;132m   >    \x1b[0m" in out  # > cell shares Output active banner color #2B5B84
    assert "#2B5B84" in cfg.read_text(encoding="utf-8")


def test_sql_magic_supports_disk_file_paths_and_joins(tmp_path):
    """Verify _run_sql_magic resolves unquoted/quoted disk file paths and joins them with open tabs."""
    from pytae.explore.execution import _run_sql_magic

    csv_f = tmp_path / "extra.csv"
    csv_f.write_text("id,label\n1,alpha\n2,beta\n", encoding="utf-8")
    pq_dir = tmp_path / "sub dir"
    pq_dir.mkdir()
    pq_f = pq_dir / "vals.parquet"
    pl.DataFrame({"id": [1, 2], "val": [10, 20]}).write_parquet(pq_f)

    # Unquoted CSV path joined with open tab + quoted parquet path with spaces
    open_tabs = {"left_t": pl.DataFrame({"id": [1, 2], "score": [100, 200]})}
    q_join = f"SELECT l.id, e.label, l.score FROM left_t l JOIN {csv_f} e ON l.id = e.id ORDER BY l.id"
    res1 = _run_sql_magic(q_join, open_tabs, "left_t")
    assert res1["label"].to_list() == ["alpha", "beta"]
    assert res1["score"].to_list() == [100, 200]

    q_pq = f"SELECT id, val FROM '{pq_f}' WHERE val > 10"
    res2 = _run_sql_magic(q_pq, open_tabs, "left_t")
    assert res2.to_dict(as_series=False) == {"id": [2], "val": [20]}


def test_sniff_delimited_sep_pipe_csv_quoted_commas_and_dat(tmp_path):
    """Verify sniff_delimited_sep detects pipe/semicolon/tab in .csv and .dat files even with quoted commas."""
    from pytae.explore.browser import _TABULAR_EXTS
    from pytae.readers import get_reader, sniff_delimited_sep

    assert ".dat" in _TABULAR_EXTS

    # .dat renamed to .csv with pipe separator and quoted commas inside values
    p_csv = tmp_path / "renamed.csv"
    p_csv.write_text(
        'id|name|amt\n1|"Smith, John"|10\n2|"Doe, Jane"|20\n',
        encoding="utf-8",
    )
    assert sniff_delimited_sep(p_csv) == "|"
    df_csv = get_reader(p_csv).to_polars()
    assert df_csv.columns == ["id", "name", "amt"]
    assert df_csv["name"].to_list() == ["Smith, John", "Doe, Jane"]

    # Real .dat file with semicolon separator
    p_dat = tmp_path / "export.dat"
    p_dat.write_text("a;b;c\n1;2;3\n4;5;6\n", encoding="utf-8")
    assert sniff_delimited_sep(p_dat) == ";"
    df_dat = get_reader(p_dat).to_polars()
    assert df_dat.columns == ["a", "b", "c"]
    assert df_dat.shape == (2, 3)

    # Leading comment/banner line before pipe rows in .csv
    p_hdr = tmp_path / "commented.csv"
    p_hdr.write_text("# exported 2026-01-01, raw dump\nid|val\n1|100\n2|200\n", encoding="utf-8")
    assert sniff_delimited_sep(p_hdr) == "|"


def test_browser_robustness_symlink_cycle_and_refresh_preserves_selection(tmp_path):
    """Verify BrowserState survives symlink cycles and keeps cursor on the same file across refresh()."""
    from pytae.explore.browser import BrowserState

    (tmp_path / "a.csv").write_text("x\n1\n", encoding="utf-8")
    (tmp_path / "b.csv").write_text("x\n2\n", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    loop_link = sub / "back_to_root"
    try:
        loop_link.symlink_to(tmp_path)
    except OSError:
        loop_link = None

    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    b.expanded.add(sub.resolve())
    if loop_link is not None:
        b.expanded.add(loop_link.resolve())
    b.refresh()

    # Select b.csv, then reveal hidden file `.hidden.csv` above it -> cursor must stay on b.csv
    b_idx = next(i for i, (_, p, _, _, _) in enumerate(b.entries) if p.name == "b.csv")
    b.selected_idx = b_idx
    (tmp_path / ".hidden.csv").write_text("x\n0\n", encoding="utf-8")
    b.show_hidden = True
    b.refresh()
    assert b.entries[b.selected_idx][1].name == "b.csv"


def test_explore_drop_groups_and_wildcard(tmp_path):
    """Verify :drop tables, :drop editors, :drop *, and exact-name-wins collision."""
    from pytae.explore.browser import BrowserState
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame
    from pytae.explore.state import _ExploreState

    df = pl.DataFrame({"a": [1, 2]})
    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    ed = EditorBuffer(name="notes.py", path=None, lines=["x = 1"], lang="py")
    st = _ExploreState(
        tab_names=["browse/", "t1", "t2", "notes.py", ">"],
        tab_frames={
            "browse/": _empty_editor_frame(),
            "t1": df,
            "t2": df,
            "notes.py": _empty_editor_frame(),
            ">": df,
        },
        title="t1",
        active_tab_idx=1,
        raw_df=df,
        display_df=df,
        last_source_tab="t1",
        cmd_target_tab="t1",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_browsers={"browse/": b},
        tab_editors={"notes.py": ed},
    )

    # :drop tables drops t1, t2 and clears >, keeps browse/ and notes.py
    _exec_cmd_expr(st, ":drop tables")
    assert st.tab_names == ["browse/", "notes.py", ">"]
    assert st.tab_frames[">"].is_empty()
    assert st.notice_msg == "Dropped 2 tab(s)"

    # :drop editors drops notes.py, keeps browse/
    _exec_cmd_expr(st, ":drop editors")
    assert st.tab_names == ["browse/", ">"]
    assert st.notice_msg == "Dropped 1 tab(s)"

    # :drop * drops both table and editor tabs, clears >, keeps browse/
    st.tab_names = ["browse/", "tables", "app.py", ">"]
    st.tab_frames["tables"] = df
    st.tab_frames["app.py"] = _empty_editor_frame()
    st.tab_frames[">"] = df
    st.tab_editors["app.py"] = EditorBuffer(name="app.py", path=None, lines=["pass"], lang="py")

    # Exact tab name wins over group keyword
    _exec_cmd_expr(st, ":drop tables")
    assert st.tab_names == ["browse/", "app.py", ">"]

    # :drop * drops remaining app.py and clears >, keeps browse/
    _exec_cmd_expr(st, ":drop *")
    assert st.tab_names == ["browse/", ">"]
    assert st.tab_frames[">"].is_empty()
    assert st.notice_msg == "Dropped 1 tab(s)"


def test_variables_pane_vertical_scrollbar_only_when_overflowing():
    """Verify the Items/Variables pane shows a vertical scrollbar only when rows overflow the pane height."""
    from pytae.explore.render import render_frame
    from pytae.explore.state import _ExploreState

    df = pl.DataFrame({"a": [1]})
    # Few items -> fits cleanly -> no scrollbar thumb '┃'
    st_short = _ExploreState(
        tab_names=["t1", ">"],
        tab_frames={"t1": df, ">": pl.DataFrame()},
        title="t1",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="t1",
        cmd_target_tab="t1",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        vars_mode=True,
    )
    frame_short, *_ = render_frame(st_short, 120, 30)
    assert "┃" not in _strip_ansi(frame_short)

    # Many items -> overflows -> scrollbar thumb '┃' and track '│' appear
    many_names = [f"t{i}" for i in range(25)]
    st_long = _ExploreState(
        tab_names=[*many_names, ">"],
        tab_frames={**{n: df for n in many_names}, ">": pl.DataFrame()},
        title="t0",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="t0",
        cmd_target_tab="t0",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        vars_mode=True,
    )
    frame_long, *_ = render_frame(st_long, 120, 24)
    plain_long = _strip_ansi(frame_long)
    assert "┃" in plain_long


def test_editor_view_mode_from_browse_and_edit_via_i_or_colon_edit(tmp_path):
    """Verify browse/ opens editors in safe VIEW mode (unlock with `i`, Esc back to VIEW), while :edit starts in EDIT."""
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame, handle_editor_key
    from pytae.explore.state import _ExploreState

    script = tmp_path / "demo.py"
    script.write_text("line1 = 1\nline2 = 2\n", encoding="utf-8")
    buf = EditorBuffer.from_file(script)
    assert buf.editing is False

    st = _ExploreState(
        tab_names=["demo.py", ">"],
        tab_frames={"demo.py": _empty_editor_frame(), ">": pl.DataFrame()},
        title="demo.py",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="demo.py",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_editors={"demo.py": buf},
    )

    # VIEW mode: j moves cursor down safely without editing; x/backspace/enter ignored
    handle_editor_key(st, buf, "j", 10)
    assert buf.cursor_row == 1
    handle_editor_key(st, buf, "x", 10)
    handle_editor_key(st, buf, "backspace", 10)
    handle_editor_key(st, buf, "enter", 10)
    assert buf.dirty is False
    assert buf.lines == ["line1 = 1", "line2 = 2"]

    # `i` enters EDIT mode -> typing mutates buffer
    handle_editor_key(st, buf, "i", 10)
    assert buf.editing is True
    handle_editor_key(st, buf, "#", 10)
    assert buf.dirty is True
    assert buf.lines[1].startswith("#")

    # Esc in EDIT returns to VIEW mode (does not jump to terminal)
    handle_editor_key(st, buf, "esc", 10)
    assert buf.editing is False
    assert st.cmd_mode is False

    # Esc or : in VIEW focuses terminal
    handle_editor_key(st, buf, ":", 10)
    assert st.cmd_mode is True

    # VIEW mode uses steady bar cursor (\x1b[6 q) with syntax highlighting intact; EDIT uses blinking bar (\x1b[5 q)
    from pytae.explore.editor import render_editor_viewport
    from pytae.explore.themes import _DEFAULT_THEME

    buf.editing = False
    view_lines, cur_view = render_editor_viewport(buf, 80, 10, _DEFAULT_THEME, base_row=1, focused=True)
    assert cur_view.endswith("\x1b[6 q\x1b[?25h")
    assert _DEFAULT_THEME.header_sel not in view_lines[buf.cursor_row]
    buf.editing = True
    edit_lines, cur_edit = render_editor_viewport(buf, 80, 10, _DEFAULT_THEME, base_row=1, focused=True)
    assert cur_edit.endswith("\x1b[5 q\x1b[?25h")
    assert _DEFAULT_THEME.header_sel not in edit_lines[buf.cursor_row]


def test_qq_exits_from_vars_and_editor_view_mode(tmp_path):
    """Verify qq exits from Items/Variables pane and editor VIEW mode, while q still types in EDIT mode."""
    from pytae.explore.cmd_handlers import handle_vars_key
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame, handle_editor_key
    from pytae.explore.state import _ExploreState

    script = tmp_path / "demo.py"
    script.write_text("x = 1\n", encoding="utf-8")
    buf = EditorBuffer.from_file(script)
    st = _ExploreState(
        tab_names=["demo.py", ">"],
        tab_frames={"demo.py": _empty_editor_frame(), ">": pl.DataFrame()},
        title="demo.py",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="demo.py",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_editors={"demo.py": buf},
    )

    # Items/Variables pane: q then q exits
    st.vars_mode = True
    assert handle_vars_key(st, "q") is False
    assert st.quit_confirm is True
    assert handle_vars_key(st, "q") is True

    # Editor VIEW mode: q then q exits
    st.vars_mode = False
    buf.editing = False
    assert handle_editor_key(st, buf, "q", 10) is False
    assert st.quit_confirm is True
    assert handle_editor_key(st, buf, "q", 10) is True

    # Editor EDIT mode: q types literal 'q'
    buf.editing = True
    assert handle_editor_key(st, buf, "q", 10) is False
    assert st.quit_confirm is False
    assert buf.lines[0].startswith("q")


def test_items_pane_4col_header_and_hl_s_0_sorting(tmp_path):
    """Verify Items pane has Item/Type/Size/Remarks header, compact type codes, numeric Size sort, and h/l+s+0 keys."""
    from pytae.explore.browser import BrowserState
    from pytae.explore.cmd_handlers import handle_vars_key
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame
    from pytae.explore.render import render_frame
    from pytae.explore.state import _ExploreState
    from pytae.explore.ui import _collect_variables_items

    df_big = pl.DataFrame({"x": list(range(1000))})
    df_small = pl.DataFrame({"x": [1]})
    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    ed = EditorBuffer(name="a.py", path=None, lines=["print(1)"], lang="py")

    st = _ExploreState(
        tab_names=["browse/", "small", "big", "a.py", ">"],
        tab_frames={
            "browse/": _empty_editor_frame(),
            "small": df_small,
            "big": df_big,
            "a.py": _empty_editor_frame(),
            ">": pl.DataFrame(),
        },
        title="small",
        active_tab_idx=1,
        raw_df=df_small,
        display_df=df_small,
        last_source_tab="small",
        cmd_target_tab="small",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        vars_mode=True,
        tab_browsers={"browse/": b},
        tab_editors={"a.py": ed},
        py_ns={"k": 42},
    )

    items = _collect_variables_items(
        st.tab_names,
        st.tab_frames,
        st.py_ns,
        editor_tabs=st.tab_editors,
        browser_tabs=st.tab_browsers,
    )
    by_name = {it[0]: it for it in items}
    assert by_name["browse/"][3] == "dir"
    assert by_name["small"][3] == "df"
    assert by_name["a.py"][3] == "editor"
    assert by_name[">"][3] == "output"
    assert by_name["k"][3] == "var"

    # Pinned header shows Item, Type, Size, Remarks
    frame, *_ = render_frame(st, 140, 26)
    plain = _strip_ansi(frame)
    for col in ("Item", "Type", "Size", "Remarks"):
        assert col in plain

    # Move right twice (Item -> Type -> Size), press s -> Size asc, s -> Size desc (big first), s -> off, 0 -> reset
    handle_vars_key(st, "l")
    handle_vars_key(st, "l")
    assert st.vars_col_idx == 2
    handle_vars_key(st, "s")
    assert st.vars_sort == (2, False)
    handle_vars_key(st, "s")
    assert st.vars_sort == (2, True)
    sorted_items = _collect_variables_items(
        st.tab_names,
        st.tab_frames,
        st.py_ns,
        editor_tabs=st.tab_editors,
        browser_tabs=st.tab_browsers,
        sort=st.vars_sort,
    )
    assert sorted_items[0][0] == "big"
    frame_sorted, *_ = render_frame(st, 140, 26)
    assert "Size▼" in _strip_ansi(frame_sorted)
    handle_vars_key(st, "s")
    assert st.vars_sort is None
    st.vars_sort = (0, True)
    handle_vars_key(st, "0")
    assert st.vars_sort is None


    # :edit <existing_file> starts immediately in EDIT mode
    from pytae.explore.session_cmds import _exec_session_cmd

    other = tmp_path / "other.py"
    other.write_text("z = 9\n", encoding="utf-8")
    _exec_session_cmd(st, f':edit "{other}"', f':edit "{other}"')
    assert st.tab_editors["other.py"].editing is True


def test_editor_save_refreshes_browse_tab(tmp_path):
    """Verify Ctrl+s in an editor tab refreshes open browse/ tabs so new files appear immediately."""
    from pytae.explore.browser import BrowserState
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame, handle_editor_key
    from pytae.explore.state import _ExploreState

    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    b.refresh()
    new_f = tmp_path / "test.py"
    ed = EditorBuffer(name="test.py", path=str(new_f), lines=["print(1)"], editing=True, lang="py")
    st = _ExploreState(
        tab_names=["browse/", "test.py", ">"],
        tab_frames={"browse/": _empty_editor_frame(), "test.py": _empty_editor_frame(), ">": pl.DataFrame()},
        title="test.py",
        active_tab_idx=1,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="test.py",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_browsers={"browse/": b},
        tab_editors={"test.py": ed},
    )
    assert all(p.name != "test.py" for _, p, _, _, _ in b.entries)
    handle_editor_key(st, ed, "\x13", 10)  # Ctrl+s
    assert new_f.is_file()
    assert any(p.name == "test.py" for _, p, _, _, _ in b.entries)

    # Removing the file externally and switching back to browse/ via activate_tab refreshes it automatically
    new_f.unlink()
    st.activate_tab("browse/", restore_view=True, update_target=False, clear_selection=True)
    assert all(p.name != "test.py" for _, p, _, _, _ in b.entries)


def test_last_cmd_echo_above_live_prompt():
    """Verify the last executed command is echoed dimmed right above the live prompt (max 2 lines)."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.render import render_frame
    from pytae.explore.state import _ExploreState

    df = pl.DataFrame({"a": [1]})
    st = _ExploreState(
        tab_names=["t1", ">"],
        tab_frames={"t1": df, ">": pl.DataFrame()},
        title="t1",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="t1",
        cmd_target_tab="t1",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        shell_mode=True,
    )
    _exec_cmd_expr(st, "echo FIRST_CMD")
    assert st.last_cmd_echo == (True, "echo FIRST_CMD")
    f1, *_ = render_frame(st, 120, 26)
    assert "echo FIRST_CMD" in _strip_ansi(f1)

    # New command replaces previous echoed command (at most 1 previous + 1 live prompt)
    _exec_cmd_expr(st, "echo SECOND_CMD")
    assert st.last_cmd_echo == (True, "echo SECOND_CMD")
    f2, *_ = render_frame(st, 120, 26)
    p2 = _strip_ansi(f2)
    assert "echo SECOND_CMD" in p2
    assert "echo FIRST_CMD" not in p2


def test_sh_and_pytae_mode_toggles_removed():
    """Verify retired :sh and :pytae commands raise Unknown command in favor of the unified prompt."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.state import _ExploreState

    st = _ExploreState(
        tab_names=[">"],
        tab_frames={">": pl.DataFrame()},
        title=">",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab=">",
        cmd_target_tab="",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        shell_mode=True,
    )
    with pytest.raises(ValueError, match="Unknown command ':sh'"):
        _exec_cmd_expr(st, ":sh")
    with pytest.raises(ValueError, match="Unknown command ':pytae'"):
        _exec_cmd_expr(st, ":pytae")


def test_browse_slash_filter(tmp_path):
    """Verify `/` in browse/ filters live, Enter locks, and Esc clears filter back to full tree."""
    from pytae.explore.browser import BrowserState, handle_browser_key, render_browser_viewport
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _DEFAULT_THEME

    (tmp_path / "sales_2025.csv").write_text("a\n1\n", encoding="utf-8")
    (tmp_path / "sales_2026.csv").write_text("a\n2\n", encoding="utf-8")
    (tmp_path / "costs.csv").write_text("a\n3\n", encoding="utf-8")
    sub = tmp_path / "archive"
    sub.mkdir()
    (sub / "sales_old.csv").write_text("a\n0\n", encoding="utf-8")

    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    b.refresh()
    assert len(b.entries) == 4
    st = _ExploreState(
        tab_names=["browse/", ">"],
        tab_frames={"browse/": pl.DataFrame(), ">": pl.DataFrame()},
        title="browse/",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="browse/",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_browsers={"browse/": b},
    )

    # Start on a file -> searches recursively from root_dir, including collapsed archive/
    b.selected_idx = next(i for i, (_, p, _, _, _) in enumerate(b.entries) if p.name == "costs.csv")
    handle_browser_key(st, b, "/", 10)
    assert b.filter_mode is True
    for ch in "sales":
        handle_browser_key(st, b, ch, 10)
    assert [it[0].strip() for it in b.entries] == ["sales_2025.csv", "sales_2026.csv", "archive/sales_old.csv"]
    rendered = "\n".join(render_browser_viewport(b, 80, 10, _DEFAULT_THEME, focused=True))
    assert "[/sales_]" in _strip_ansi(rendered)

    handle_browser_key(st, b, "enter", 10)
    assert b.filter_mode is False
    assert len(b.entries) == 3

    handle_browser_key(st, b, "esc", 10)
    assert b.filter_query == ""
    assert len(b.entries) == 4

    # Start on a folder (archive/) -> searches recursively inside archive/ only
    b.selected_idx = next(i for i, (_, p, d, _, _) in enumerate(b.entries) if d and p.name == "archive")
    handle_browser_key(st, b, "/", 10)
    for ch in "sales":
        handle_browser_key(st, b, ch, 10)
    assert [it[0].strip() for it in b.entries] == ["sales_old.csv"]


def test_cd_syncs_browse_and_silent_bg_job_keeps_top_tab(tmp_path, monkeypatch):
    """Verify cd updates browse/ root_dir immediately, and silent exit-0 bg jobs do not switch to >."""
    import time

    from pytae.explore.browser import BrowserState
    from pytae.explore.cmd_handlers import _run_shell_streaming
    from pytae.explore.state import _ExploreState

    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "inner.csv").write_text("x\n1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    b.refresh()
    df = pl.DataFrame({"a": [1]})
    st = _ExploreState(
        tab_names=["browse/", "t1", ">"],
        tab_frames={"browse/": pl.DataFrame(), "t1": df, ">": pl.DataFrame()},
        title="t1",
        active_tab_idx=1,
        raw_df=df,
        display_df=df,
        last_source_tab="t1",
        cmd_target_tab="t1",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        shell_mode=True,
        is_tty_input=True,
        tab_browsers={"browse/": b},
    )

    # cd updates browse/ root_dir and switches top pane to browse/ (keeping focus in Terminal)
    _run_shell_streaming(st, "cd sub", "cd sub")
    assert b.root_dir == sub.resolve()
    assert any(p.name == "inner.csv" for _, p, _, _, _ in b.entries)
    assert st.title == "browse/"
    assert st.cmd_mode is True

    # Silent exit-0 command stays on t1 (never switches top pane to >) and flashes Ran: <cmd>
    st.activate_tab("t1", restore_view=False, update_target=True, clear_selection=True)
    _run_shell_streaming(st, "true", "true")
    assert st.title == "t1"
    deadline = time.monotonic() + 3.0
    while st.bg_job is not None and time.monotonic() < deadline:
        if st.bg_job.poll(st):
            st.bg_job = None
            break
        time.sleep(0.02)
    assert st.title == "t1"
    assert st.notice_msg == "Ran: true"

    # Command with output switches top pane to >
    _run_shell_streaming(st, "echo HI_OUT", "echo HI_OUT")
    deadline = time.monotonic() + 3.0
    while st.bg_job is not None and time.monotonic() < deadline:
        if st.bg_job.poll(st):
            st.bg_job = None
            break
        time.sleep(0.02)
    assert st.title == ">"
    assert "HI_OUT" in "\n".join(st.tab_frames[">"]["output"].to_list())



def test_browse_excel_sheet_picker(tmp_path):
    """Verify multi-sheet Excel workbooks expand inline like folders in browse/ and support Enter / a / h."""
    import pandas as pd

    from pytae.explore.browser import BrowserState, handle_browser_key, render_browser_viewport
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _DEFAULT_THEME

    wb = tmp_path / "report.xlsx"
    with pd.ExcelWriter(wb, engine="openpyxl") as writer:
        pd.DataFrame({"x": [1, 2]}).to_excel(writer, sheet_name="Jan", index=False)
        pd.DataFrame({"x": [3, 4]}).to_excel(writer, sheet_name="Feb", index=False)

    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    b.refresh()
    assert b.entries[0][0].startswith("▸ report.xlsx")
    st = _ExploreState(
        tab_names=["browse/", ">"],
        tab_frames={"browse/": pl.DataFrame(), ">": pl.DataFrame()},
        title="browse/",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="browse/",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_browsers={"browse/": b},
    )

    # Enter expands workbook inline to show sheets
    handle_browser_key(st, b, "enter", 10)
    assert wb.resolve() in b.excel_expanded
    assert b.excel_expanded[wb.resolve()] == ["Jan", "Feb"]
    assert [it[0].strip() for it in b.entries] == ["▾ report.xlsx", "Jan", "Feb"]
    tree_out = "\n".join(render_browser_viewport(b, 80, 10, _DEFAULT_THEME, focused=True))
    assert "sheet" in _strip_ansi(tree_out)

    # Move down to Jan and press Enter -> opens just report_Jan
    handle_browser_key(st, b, "j", 10)
    handle_browser_key(st, b, "enter", 10)
    assert "report_Jan" in st.tab_frames
    assert st.tab_source_opts["report_Jan"]["sheet_name"] == "Jan"

    # Collapse back via h on workbook row, then `a` opens all sheets
    handle_browser_key(st, b, "k", 10)
    handle_browser_key(st, b, "h", 10)
    assert wb.resolve() not in b.excel_expanded
    handle_browser_key(st, b, "a", 10)
    assert "report_Feb" in st.tab_frames
    assert st.tab_source_opts["report_Feb"]["sheet_name"] == "Feb"


def test_save_and_load_session_pytae_json(tmp_path):
    """Verify :save_session / :load_session auto-append .pytae.json, save tables/editors/JSON-safe vars, and load in browse/."""
    import math

    from pytae.explore.browser import BrowserState, _open_selected_entry
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame
    from pytae.explore.state import _ExploreState

    csv_f = tmp_path / "sales.csv"
    csv_f.write_text("id|amt\n1|10\n2|20\n", encoding="utf-8")
    ed_f = tmp_path / "notes.py"
    ed_f.write_text("x = 1\n", encoding="utf-8")
    sess_base = tmp_path / "q4"
    sess_file = tmp_path / "q4.pytae.json"

    df = pl.read_csv(csv_f, separator="|")
    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    ed = EditorBuffer.from_file(ed_f)
    st = _ExploreState(
        tab_names=["browse/", "sales", "notes.py", ">"],
        tab_frames={"browse/": _empty_editor_frame(), "sales": df, "notes.py": _empty_editor_frame(), ">": pl.DataFrame()},
        title="sales",
        active_tab_idx=1,
        raw_df=df,
        display_df=df,
        last_source_tab="sales",
        cmd_target_tab="sales",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        tab_sources={"sales": str(csv_f)},
        tab_source_opts={"sales": {"sep": "|"}},
        tab_browsers={"browse/": b},
        tab_editors={"notes.py": ed},
        py_ns={"cutoff": 50, "tags": ["a", "b"], "math": math},
    )

    _exec_cmd_expr(st, f':save_session "{sess_base}"')
    assert sess_file.is_file()
    assert "Saved 'q4.pytae.json'" in st.notice_msg

    # Load into a fresh state via :load_session (without extension)
    st2 = _ExploreState(
        tab_names=["browse/", ">"],
        tab_frames={"browse/": _empty_editor_frame(), ">": pl.DataFrame()},
        title="browse/",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="browse/",
        cmd_target_tab="",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        tab_browsers={"browse/": BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)},
    )
    _exec_cmd_expr(st2, f':load_session "{sess_base}"')
    assert "sales" in st2.tab_frames and st2.tab_frames["sales"].shape == (2, 2)
    assert "notes.py" in st2.tab_editors
    assert st2.py_ns["cutoff"] == 50
    assert st2.py_ns["tags"] == ["a", "b"]
    assert "math" not in st2.py_ns  # non-JSON module skipped cleanly
    assert st2.title == "sales"

    # Also auto-loads on Enter in browse/
    st3 = _ExploreState(
        tab_names=["browse/", ">"],
        tab_frames={"browse/": _empty_editor_frame(), ">": pl.DataFrame()},
        title="browse/",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="browse/",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_browsers={"browse/": BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)},
    )
    _open_selected_entry(st3, st3.tab_browsers["browse/"], forced_target=sess_file)
    assert "sales" in st3.tab_frames
    assert st3.py_ns["cutoff"] == 50


def test_editor_view_find_and_jump_line():
    """Verify editor VIEW mode supports `/` find (`n`/`N` wrap) and `G` jump-to-line."""
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame, handle_editor_key
    from pytae.explore.state import _ExploreState

    buf = EditorBuffer(
        name="demo.py",
        lines=["alpha = 1", "beta = 2", "ALPHA_TWO = 3", "gamma = 4", "end_alpha = 5"],
        editing=False,
        lang="py",
    )
    st = _ExploreState(
        tab_names=["demo.py", ">"],
        tab_frames={"demo.py": _empty_editor_frame(), ">": pl.DataFrame()},
        title="demo.py",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="demo.py",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_editors={"demo.py": buf},
    )

    # `/` find case-insensitive
    handle_editor_key(st, buf, "/", 10)
    assert buf.find_mode is True
    for ch in "alpha":
        handle_editor_key(st, buf, ch, 10)
    handle_editor_key(st, buf, "enter", 10)
    assert buf.find_mode is False
    assert (buf.cursor_row, buf.cursor_col) == (0, 0)
    assert "Match 1/3" in st.notice_msg

    # `n` next, `N` prev wrap
    handle_editor_key(st, buf, "n", 10)
    assert buf.cursor_row == 2
    assert "Match 2/3" in st.notice_msg
    handle_editor_key(st, buf, "n", 10)
    assert buf.cursor_row == 4
    handle_editor_key(st, buf, "n", 10)
    assert buf.cursor_row == 0
    handle_editor_key(st, buf, "N", 10)
    assert buf.cursor_row == 4

    # `G` jump to line (1-indexed, clamped)
    handle_editor_key(st, buf, "G", 10)
    assert buf.jump_mode is True
    handle_editor_key(st, buf, "3", 10)
    handle_editor_key(st, buf, "enter", 10)
    assert buf.jump_mode is False
    assert buf.cursor_row == 2
    assert "Line 3/5" in st.notice_msg

    # Clamp past end
    handle_editor_key(st, buf, "G", 10)
    for ch in "99":
        handle_editor_key(st, buf, ch, 10)
    handle_editor_key(st, buf, "enter", 10)
    assert buf.cursor_row == 4


def test_table_hide_column_undo_and_reset():
    """Verify `H` hides the focused column, refuses hiding last column, and restores via `u` / `0`."""
    from pytae.explore.render import render_frame
    from pytae.explore.state import _ExploreState
    from pytae.explore.table_handlers import handle_table_key

    df = pl.DataFrame({"a": [1, 2], "b": [3, 4], "c": [5, 6]})
    st = _ExploreState(
        tab_names=["t", ">"],
        tab_frames={"t": df, ">": pl.DataFrame()},
        title="t",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="t",
        cmd_target_tab="t",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
    )

    def _press(k: str) -> None:
        handle_table_key(
            st,
            k,
            visible_data_rows=10,
            visible_cols=[0, 1, 2],
            max_row_offset=0,
            max_notice_lines=2,
            term_w=100,
            term_h=24,
            copy_fn=lambda _s: True,
            max_copy_rows=1000,
        )

    _press("right")  # focus 'b'
    _press("H")
    assert st.display_df.columns == ["a", "c"]
    assert "Hid 'b' (1 hidden" in st.notice_msg
    frame_ansi, *_ = render_frame(st, 100, 24)
    assert "(1 hidden)" in _strip_ansi(frame_ansi)

    # Hide 'c', then try hiding last column 'a'
    _press("H")
    assert st.display_df.columns == ["a"]
    _press("H")
    assert st.display_df.columns == ["a"]
    assert "Cannot hide last visible column" in st.notice_msg

    # `u` undo restores 'c'
    _press("u")
    assert st.display_df.columns == ["a", "c"]

    # `0` reset restores all columns
    _press("0")
    assert st.display_df.columns == ["a", "b", "c"]
    assert not st.tab_hidden_cols.get("t")


def test_replace_command_on_editor_tab():
    """Verify `:replace <old> <new>` replaces literal occurrences (incl. quoted spaces) and marks buffer dirty."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame
    from pytae.explore.state import _ExploreState

    buf = EditorBuffer(
        name="script.py",
        lines=['msg = "hello world"', 'print("hello world")'],
        editing=False,
        lang="py",
    )
    st = _ExploreState(
        tab_names=["script.py", ">"],
        tab_frames={"script.py": _empty_editor_frame(), ">": pl.DataFrame()},
        title="script.py",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="script.py",
        cmd_target_tab="",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        tab_editors={"script.py": buf},
        last_editor_tab="script.py",
    )

    _exec_cmd_expr(st, ':replace "hello world" "hi pytae"')
    assert buf.dirty is True
    assert buf.lines == ['msg = "hi pytae"', 'print("hi pytae")']
    assert "Replaced 2 occurrence(s) in 'script.py'" in st.notice_msg

    _exec_cmd_expr(st, ":replace nonexistent foo")
    assert "No matches for 'nonexistent' in 'script.py'" in st.notice_msg


def test_stats_drawer_includes_sum():
    """Verify numeric column stats drawer includes Sum alongside Nulls percentage."""
    from pytae.explore.formatting import _format_column_stats

    df = pl.DataFrame({"amt": [10.0, 20.0, None, 30.0]})
    lines = _format_column_stats(df, "amt")
    joined = "\n".join(lines)
    assert "Nulls: 1 (25.0%)" in joined
    assert "Sum: 60" in joined


def test_recent_sessions_list_and_deleted_skip(tmp_path):
    """Verify :sessions lists recent_sessions from config.json (most-recent-first, deduped, cap 20, skips deleted)."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _OUTPUT_TAB, _load_recent_sessions, _record_recent_session

    cfg = tmp_path / "config.json"
    st = _ExploreState(
        tab_names=[_OUTPUT_TAB],
        tab_frames={_OUTPUT_TAB: pl.DataFrame()},
        title=_OUTPUT_TAB,
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab=_OUTPUT_TAB,
        cmd_target_tab="",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        config_path=cfg,
    )

    # Empty state explains it does not scan disk
    _exec_cmd_expr(st, ":sessions")
    out_empty = st.tab_frames[_OUTPUT_TAB]["output"][0]
    assert "does not scan disk" in out_empty

    # Save two sessions across different folders, delete one, check :sessions skips deleted
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    _exec_cmd_expr(st, f':save_session "{dir_a / "alpha"}"')
    _exec_cmd_expr(st, f':save_session "{dir_b / "beta"}"')
    assert _load_recent_sessions(cfg) == [
        str((dir_b / "beta.pytae.json").resolve()),
        str((dir_a / "alpha.pytae.json").resolve()),
    ]
    (dir_a / "alpha.pytae.json").unlink()
    _exec_cmd_expr(st, ":sessions")
    out_df = st.tab_frames[_OUTPUT_TAB]
    assert out_df.columns == ["name", "file_path"]
    assert out_df["name"].to_list() == ["beta"]
    assert "not a disk scan" in st.notice_msg

    # Loading beta keeps it deduplicated at front; cap at 20
    _exec_cmd_expr(st, f':load_session "{dir_b / "beta"}"')
    for i in range(25):
        _record_recent_session(tmp_path / f"s_{i}.pytae.json", cfg)
    assert len(_load_recent_sessions(cfg)) == 20


def test_unified_prompt_pytae_py_sql_without_mode_switch():
    """Verify %pytae, %py, and %sql execute directly from default shell_mode=True without toggling modes."""
    from pytae.explore.cmd_handlers import _exec_cmd_expr, handle_cmd_key
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _OUTPUT_TAB

    df = pl.DataFrame({"dept": ["A", "B", "A"], "amt": [10, 20, 30]})
    st = _ExploreState(
        tab_names=["sales", _OUTPUT_TAB],
        tab_frames={"sales": df, _OUTPUT_TAB: pl.DataFrame()},
        title="sales",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="sales",
        cmd_target_tab="sales",
        cmd_mode=True,
        cmd_pane_open=True,
        cmd_history=[],
        shell_mode=True,
    )

    # %pytae assignment + filter
    _exec_cmd_expr(st, '%pytae big = -filter "amt >= 20"')
    assert st.shell_mode is True
    assert "big" in st.tab_frames
    assert st.tab_frames["big"]["amt"].to_list() == [20, 30]

    # %sql query
    _exec_cmd_expr(st, "%sql SELECT dept, COUNT(*) AS n FROM sales GROUP BY dept ORDER BY dept")
    assert st.shell_mode is True
    assert st.tab_frames[_OUTPUT_TAB]["n"].to_list() == [2, 1]

    # %py execution
    _exec_cmd_expr(st, "%py total_amt = int(sales['amt'].sum())")
    assert st.shell_mode is True
    assert st.py_ns["total_amt"] == 60

    # Tab completion for %s -> "%sql "
    st.cmd_buf = "%s"
    st.cmd_cursor = 2
    handle_cmd_key(st, "\t", lambda _s: True)
    assert st.cmd_buf == "%sql "

    # %py, %sql, and %pytae use 2x Enter (1st Enter inserts newline; 2nd executes)
    st.cmd_buf = "%pytae -head 1"
    st.cmd_cursor = len(st.cmd_buf)
    handle_cmd_key(st, "enter", lambda _s: True)
    assert "\n" in st.cmd_buf
    handle_cmd_key(st, "enter", lambda _s: True)
    assert st.cmd_buf == ""
    assert st.tab_frames[_OUTPUT_TAB].height == 1

    # Multi-line %pytae block runs each statement sequentially (like .pytae) and stays ONE history entry
    multi = "%pytae\nhigh = -filter \"amt >= 20\"\ntop1 = -head 1"
    _exec_cmd_expr(st, multi)
    assert st.shell_mode is True
    assert st.tab_frames["high"]["amt"].to_list() == [20, 30]
    assert st.tab_frames["top1"].height == 1
    assert st.cmd_history[-1] == multi


def test_pytae_editor_buffer_run_and_error_reporting():
    """Verify .pytae files detect lang='pytae', run multi-statement scripts against live tabs, and stop on error."""
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame, _split_pytae_statements, run_editor_buffer
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _OUTPUT_TAB

    script = "\n".join([
        "# Filter and sort",
        'high = -filter "amt >= 20" \\',
        '       -arrange "amt desc"',
        "",
        "%sql SELECT COUNT(*) AS n FROM high",
    ])
    stmts = _split_pytae_statements(script)
    assert len(stmts) == 2

    df = pl.DataFrame({"dept": ["A", "B", "A"], "amt": [10, 20, 30]})
    buf = EditorBuffer(name="job.pytae", lines=script.splitlines(), lang="pytae")
    st = _ExploreState(
        tab_names=["sales", "job.pytae", _OUTPUT_TAB],
        tab_frames={"sales": df, "job.pytae": _empty_editor_frame(), _OUTPUT_TAB: pl.DataFrame()},
        title="job.pytae",
        active_tab_idx=1,
        raw_df=df,
        display_df=df,
        last_source_tab="sales",
        cmd_target_tab="sales",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        shell_mode=True,
        tab_editors={"job.pytae": buf},
    )
    run_editor_buffer(st, buf)
    assert st.shell_mode is True  # restored
    assert "high" in st.tab_frames
    assert st.tab_frames["high"]["amt"].to_list() == [30, 20]
    assert st.tab_frames[_OUTPUT_TAB]["n"].to_list() == [2]
    assert "Ran 'job.pytae' (2 statement(s))" in st.notice_msg

    # Stops on first error with statement number
    bad = EditorBuffer(name="bad.pytae", lines=['-filter "no_such_col == 1"'], lang="pytae")
    run_editor_buffer(st, bad)
    assert "Error in 'bad.pytae' (stmt 1):" in st.notice_msg


def test_editor_ctrl_a_select_all_and_delete():
    """Verify Ctrl+a in EDIT mode selects all (and copies), Backspace/Delete clears buffer, Esc cancels."""
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame, handle_editor_key
    from pytae.explore.state import _ExploreState

    copied: list[str] = []
    buf = EditorBuffer(name="note.py", lines=["a = 1", "b = 2"], editing=True, lang="py")
    st = _ExploreState(
        tab_names=["note.py", ">"],
        tab_frames={"note.py": _empty_editor_frame(), ">": pl.DataFrame()},
        title="note.py",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="note.py",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_editors={"note.py": buf},
    )

    handle_editor_key(st, buf, "\x01", 10, copy_fn=lambda s: (copied.append(s) or True))
    assert buf.selected_all is True
    assert copied == []  # Ctrl+a does NOT overwrite clipboard

    # Ctrl+c copies while selected
    handle_editor_key(st, buf, "ctrl_c", 10, copy_fn=lambda s: (copied.append(s) or True))
    assert copied == ["a = 1\nb = 2"]
    assert buf.selected_all is True

    # Esc deselects without leaving EDIT mode
    handle_editor_key(st, buf, "esc", 10)
    assert buf.selected_all is False
    assert buf.editing is True

    # Ctrl+a then Backspace clears entire buffer
    handle_editor_key(st, buf, "\x01", 10, copy_fn=lambda _s: True)
    handle_editor_key(st, buf, "backspace", 10)
    assert buf.lines == [""]
    assert (buf.cursor_row, buf.cursor_col) == (0, 0)
    assert buf.dirty is True
    assert buf.selected_all is False


def test_cli_run_pytae_file_and_stdin_heredoc(tmp_path, capsys, monkeypatch):
    """Verify `pytae script.pytae` and `pytae <<'EOF'` run headlessly and print the resulting table."""
    import io

    from pytae.cli import main

    csv_f = tmp_path / "mini.csv"
    csv_f.write_text("sex,size\nMale,3\nFemale,2\nMale,4\n", encoding="utf-8")
    script = tmp_path / "job.pytae"
    script.write_text(
        f'p = "{csv_f}"\np = -filter "sex == \'Male\' and size == 3"\np\n',
        encoding="utf-8",
    )

    rc = main([str(script)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Male" in out
    assert "Female" not in out

    # Stdin heredoc
    monkeypatch.setattr("sys.stdin", io.StringIO(script.read_text(encoding="utf-8")))
    rc2 = main([])
    assert rc2 == 0
    out2 = capsys.readouterr().out
    assert "Male" in out2
    assert "Female" not in out2

    # Error returns exit code 1 with statement number
    bad = tmp_path / "bad.pytae"
    bad.write_text(f'p = "{csv_f}"\n-filter "nope == 1"\n', encoding="utf-8")
    rc3 = main([str(bad)])
    assert rc3 == 1
    err3 = capsys.readouterr().err
    assert "stmt 2" in err3

    # Headless `pytae query.sql` querying a file directly from disk
    pq_f = tmp_path / "mini.parquet"
    pl.read_csv(csv_f).write_parquet(pq_f)
    sql_f = tmp_path / "q.sql"
    sql_f.write_text(f"SELECT * FROM '{pq_f}' WHERE sex = 'Male' AND size = 3\n", encoding="utf-8")
    rc4 = main([str(sql_f)])
    assert rc4 == 0
    out4 = capsys.readouterr().out
    assert "Male" in out4
    assert "Female" not in out4


def test_browser_E_expands_one_level_per_press(tmp_path):
    """Verify `E` in browse/ expands visible collapsed folders 1 level per press, skipping __pycache__/node_modules."""
    from pytae.explore.browser import BrowserState, handle_browser_key
    from pytae.explore.editor import _empty_editor_frame
    from pytae.explore.state import _ExploreState

    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c" / "deep.csv").write_text("x\n1\n", encoding="utf-8")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)

    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    b.refresh()
    st = _ExploreState(
        tab_names=["browse/", ">"],
        tab_frames={"browse/": _empty_editor_frame(), ">": pl.DataFrame()},
        title="browse/",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="browse/",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_browsers={"browse/": b},
    )

    # 1st E: expands `a/` (skips `node_modules/`), reveals `b/`
    handle_browser_key(st, b, "E", 20)
    names_1 = [e[1].name for e in b.entries]
    assert "b" in names_1
    assert "c" not in names_1
    assert "pkg" not in names_1

    # 2nd E: expands `b/`, reveals `c/`
    handle_browser_key(st, b, "E", 20)
    names_2 = [e[1].name for e in b.entries]
    assert "c" in names_2
    assert "deep.csv" not in names_2

    # 3rd E: expands `c/`, reveals `deep.csv`
    handle_browser_key(st, b, "E", 20)
    names_3 = [e[1].name for e in b.entries]
    assert "deep.csv" in names_3

    # 0 collapses all back
    handle_browser_key(st, b, "0", 20)
    assert not b.expanded


def test_tui_consistency_esc_help_paging_and_editor_ribbon(tmp_path):
    """Verify Esc closes split in browse/ & Editor VIEW, ? opens help everywhere, U/D page Session, and Editor ribbon Ctrl+a label."""
    from pytae.explore.browser import BrowserState, handle_browser_key
    from pytae.explore.cmd_handlers import handle_vars_key
    from pytae.explore.editor import EditorBuffer, _empty_editor_frame, handle_editor_key
    from pytae.explore.render import render_frame
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _OUTPUT_TAB

    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    b.refresh()
    ed = EditorBuffer(name="a.py", lines=["x = 1"], editing=False, lang="py")
    st = _ExploreState(
        tab_names=["browse/", "a.py", _OUTPUT_TAB],
        tab_frames={"browse/": _empty_editor_frame(), "a.py": _empty_editor_frame(), _OUTPUT_TAB: pl.DataFrame()},
        title="browse/",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="browse/",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=True,
        cmd_history=[],
        tab_browsers={"browse/": b},
        tab_editors={"a.py": ed},
        py_ns={f"v{i}": i for i in range(10)},
    )

    # Esc in browse/ closes bottom split instead of focusing Terminal
    handle_browser_key(st, b, "esc", 20)
    assert st.cmd_pane_open is False and st.cmd_mode is False

    # ? in browse/ opens help in >
    handle_browser_key(st, b, "?", 20)
    assert st.title == _OUTPUT_TAB and st.tab_cmds.get(_OUTPUT_TAB) == "?"

    # Editor VIEW: Esc closes split; ribbon says Copy All; EDIT ribbon says Sel All; ? opens help
    st.activate_tab("a.py", restore_view=False, update_target=False)
    st.cmd_pane_open = True
    handle_editor_key(st, ed, "esc", 20)
    assert st.cmd_pane_open is False and st.cmd_mode is False
    f_view, *_ = render_frame(st, 140, 24)
    assert "Copy All" in _strip_ansi(f_view)
    ed.editing = True
    f_edit, *_ = render_frame(st, 140, 24)
    assert "Sel All" in _strip_ansi(f_edit)
    ed.editing = False
    handle_editor_key(st, ed, "?", 20)
    assert st.title == _OUTPUT_TAB and st.tab_cmds.get(_OUTPUT_TAB) == "?"

    # Session: U/D page up/down and ? opens help
    st.vars_mode = True
    st.vars_idx = 0
    handle_vars_key(st, "D")
    assert st.vars_idx == 5
    handle_vars_key(st, "U")
    assert st.vars_idx == 0
    handle_vars_key(st, "?")
    assert st.vars_mode is False and st.title == _OUTPUT_TAB and st.tab_cmds.get(_OUTPUT_TAB) == "?"


def test_browser_sqlite_expand_open_reload_and_open_all(tmp_path):
    """Verify SQLite .db files expand inline in browse/, open tables, reload via db_table, and `a` opens all."""
    import sqlite3

    from pytae.explore.browser import BrowserState, handle_browser_key
    from pytae.explore.editor import _empty_editor_frame
    from pytae.explore.execution import _reload_source_df
    from pytae.explore.state import _ExploreState
    from pytae.explore.themes import _OUTPUT_TAB

    db_path = tmp_path / "shop.db"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE customers (id INTEGER, name TEXT)")
    con.execute("INSERT INTO customers VALUES (1, 'Alice'), (2, 'Bob')")
    con.execute("CREATE TABLE orders (oid INTEGER, total REAL)")
    con.execute("INSERT INTO orders VALUES (10, 99.5)")
    con.commit()
    con.close()

    b = BrowserState(name="browse/", cwd=tmp_path, root_dir=tmp_path)
    b.refresh()
    st = _ExploreState(
        tab_names=["browse/", _OUTPUT_TAB],
        tab_frames={"browse/": _empty_editor_frame(), _OUTPUT_TAB: pl.DataFrame()},
        title="browse/",
        active_tab_idx=0,
        raw_df=pl.DataFrame(),
        display_df=pl.DataFrame(),
        last_source_tab="browse/",
        cmd_target_tab="",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
        tab_browsers={"browse/": b},
    )

    # Enter expands shop.db inline showing customers & orders
    handle_browser_key(st, b, "enter", 20)
    assert db_path.resolve() in b.db_expanded
    assert b.db_expanded[db_path.resolve()] == ["customers", "orders"]

    # Move down to `customers` child row and open it
    handle_browser_key(st, b, "down", 20)
    handle_browser_key(st, b, "enter", 20)
    assert "shop_customers" in st.tab_frames
    assert st.tab_frames["shop_customers"]["name"].to_list() == ["Alice", "Bob"]
    assert st.tab_source_opts["shop_customers"]["db_table"] == "customers"
    # _reload_source_df supports db_table for :reload & :load_session
    reloaded = _reload_source_df(str(db_path), {"db_table": "orders"})
    assert reloaded["total"].to_list() == [99.5]

    # Back to browse/, move to shop.db, press `a` to open all tables, then `0` collapses all
    st.activate_tab("browse/", restore_view=False, update_target=False)
    b.selected_idx = 0
    handle_browser_key(st, b, "a", 20)
    assert "shop_orders" in st.tab_frames
    handle_browser_key(st, b, "0", 20)
    assert not b.db_expanded


def test_table_inline_expression_filter_and_cli_export():
    """Verify `\\` inline column filter supports comparisons, null checks, ~regex, in-lists, undo, and Ctrl+y CLI."""
    from pytae.explore.cmd_handlers import handle_submode_key
    from pytae.explore.state import _ExploreState
    from pytae.explore.table_handlers import handle_table_key

    df = pl.DataFrame({"city": ["NYC", "Boston", "Austin", None], "amt": [10, 50, 120, 200]})
    st = _ExploreState(
        tab_names=["t", ">"],
        tab_frames={"t": df, ">": pl.DataFrame()},
        title="t",
        active_tab_idx=0,
        raw_df=df,
        display_df=df,
        last_source_tab="t",
        cmd_target_tab="t",
        cmd_mode=False,
        cmd_pane_open=False,
        cmd_history=[],
    )
    copied: list[str] = []

    def _press_tbl(k: str) -> None:
        handle_table_key(
            st,
            k,
            visible_data_rows=10,
            visible_cols=[0, 1],
            max_row_offset=0,
            max_notice_lines=2,
            term_w=120,
            term_h=24,
            copy_fn=lambda s: (copied.append(s) or True),
            max_copy_rows=1000,
        )

    def _apply_expr(expr: str) -> None:
        _press_tbl("\\")
        assert st.filter_expr_mode is True
        for ch in expr:
            handle_submode_key(st, ch, 10)
        handle_submode_key(st, "enter", 10)
        assert st.filter_expr_mode is False

    # 1. Numeric comparison on `amt`
    _press_tbl("right")
    _apply_expr(">= 50")
    assert st.display_df["amt"].to_list() == [50, 120, 200]

    # 2. Stack regex filter on `city`
    _press_tbl("left")
    _apply_expr("~^a|ny")
    assert st.display_df["city"].to_list() == ["Austin"]

    # 3. Ctrl+y exports runnable CLI snippet
    _press_tbl("\x19")
    assert copied and "amt >= 50" in copied[-1] and "str.contains" in copied[-1]

    # 4. Undo removes last filter, `in` filter works, `F` clears all
    _press_tbl("u")
    assert st.display_df["amt"].to_list() == [50, 120, 200]
    _apply_expr("in Boston, NYC")
    assert st.display_df["city"].to_list() == ["Boston"]
    _press_tbl("F")
    assert st.display_df.height == 4


def test_cli_dir_interactive_roots_browse(tmp_path, monkeypatch):
    """Verify `pytae <dir> -i` changes cwd to <dir> and launches interactive explorer in browse/."""
    from pathlib import Path

    from pytae.cli import main

    sub = tmp_path / "my_folder"
    sub.mkdir()
    seen_cwd: list[Path] = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "pytae.explore.explore_dataframe",
        lambda *_a, **_kw: seen_cwd.append(Path.cwd().resolve()),
    )
    rc = main([str(sub), "-i"])
    assert rc == 0
    assert seen_cwd == [sub.resolve()]












