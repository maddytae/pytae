"""Unit and integration tests for terminal-native interactive -browse."""

from __future__ import annotations

import polars as pl

from pytae.tui_browser import browse_dataframe


def test_tui_browser_smoke_with_keys(capsys):
    """Verify browse_dataframe renders, sorts columns, and exits cleanly via mock keys."""
    df = pl.DataFrame(
        {
            "id": [1, 2, 3, 4, 5],
            "val": [10.5, 20.0, 5.0, 30.0, 15.0],
            "name": ["apple", "banana", "cherry", "date", "elderberry"],
        }
    )

    # Sequence: down -> right -> sort asc -> sort desc -> reset sort ('x') -> quit
    keys = iter(["down", "right", "s", "s", "x", "q"])
    browse_dataframe(df, title="test_table", input_fn=lambda: next(keys))
    captured = capsys.readouterr()
    assert "PYTAE WORKBENCH BROWSER :: test_table" in captured.out
    assert "Rows: 1–" in captured.out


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
        # Invalid command should show notice without crashing
        ":",
        "\x15",
        *'-filter "nonexistent_col > 1"',
        "enter",
        "enter",
        # Direct descending sort on focused col
        "S",
        # Reset pipeline + sort ('x')
        "x",
        "q",
    ])
    browse_dataframe(df, title="cmd_test", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "3/5 rows" in out
    assert "Applied: 2 rows x 1 cols" in out
    assert "unknown column(s): 'nonexistent_col'" in out
    assert "View reset" in out


def test_tui_browser_column_stats_overlay(capsys):
    """Verify `i` toggles column stats for numeric and string columns."""
    df = pl.DataFrame(
        {
            "val": [10.0, 20.0, 30.0, None],
            "cat": ["a", "a", "b", "c"],
        }
    )

    # Open stats on numeric col 'val', close with 'i', move right to 'cat', open stats, close with 'esc', quit
    keys = iter(["i", "i", "right", "i", "esc", "q"])
    browse_dataframe(df, title="stats_test", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert "Column Stats :: 'val'" in out
    assert "Nulls: 1 (25.0%)" in out
    assert "Median:" in out
    assert "Column Stats :: 'cat'" in out
    assert "Top values:" in out


def test_tui_browser_copy_cell_col_and_row(capsys):
    """Verify `c`/`C` copy cell/col and `r`/`R` copy row without/with headers."""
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

    # Move right to 'val', copy cell ('c'), copy col ('C'), move down to row 2, copy row ('r') & row+header ('R'), quit
    keys = iter(["right", "c", "C", "down", "r", "R", "q"])
    browse_dataframe(df, title="copy_test", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert copied == [
        "10.5",
        "val\n10.5\n20.0",
        "2\t20.0\tbanana",
        "id\tval\tname\n2\t20.0\tbanana",
    ]
    assert "Copied cell 'val'[1]" in out
    assert "Copied column 'val' (2 rows + header)" in out
    assert "Copied row #2 (3 cols, no headers)" in out
    assert "Copied row #2 (3 cols, with headers)" in out


def test_tui_browser_range_selection_shift_arrows_and_v(capsys):
    """Verify Shift+Arrows and `v` rectangular selection copy with (`C`) and without (`c`) headers."""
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

    # 1. Shift+Arrows from (0,0) -> (1,1): copy with headers ('C')
    # 2. Move to (1,1), press 'v', move down & right to (2,2): copy without headers ('c'), quit
    keys = iter([
        "shift_down",
        "shift_right",
        "C",
        "v",
        "down",
        "right",
        "c",
        "q",
    ])
    browse_dataframe(df, title="range_test", input_fn=lambda: next(keys), clipboard_fn=_mock_copy)
    out = capsys.readouterr().out
    assert copied == [
        "id\tval\n1\t10.5\n2\t20.0",
        "20.0\tbanana\n30.0\tcherry",
    ]
    assert "Selected: 2x2" in out
    assert "Copied selection (2 rows x 2 cols, with headers)" in out
    assert "Copied selection (2 rows x 2 cols, no headers)" in out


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
        "q",
    ])
    browse_dataframe(df, title="cursor_test", input_fn=lambda: next(keys))
    out = capsys.readouterr().out
    assert 'Cmd: -filter "val > 20"' in out
    assert "2/4 rows" in out


def test_tui_browser_copy_all_and_header_aware_row_limit(capsys):
    """Verify `A`/`a` copy entire filtered table and enforce header-aware row cap."""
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
    # - `A` on 3 rows needs 4 lines (header + 3 rows) -> blocked!
    # - `a` on 3 rows needs 3 lines (no header) -> allowed!
    # - Filter to 2 rows via `:` (`-filter "val >= 20"`), then `A` needs 3 lines (header + 2 rows) -> allowed!
    keys = iter([
        "A",
        "a",
        ":",
        *'-filter "val >= 20"',
        "enter",
        "enter",
        "A",
        "q",
    ])
    browse_dataframe(
        df,
        title="copy_all_test",
        input_fn=lambda: next(keys),
        clipboard_fn=_mock_copy,
        max_copy_rows=3,
    )
    out = capsys.readouterr().out
    assert "Table too large for clipboard (3 rows > 2 limit)" in out
    assert "Copied all (3 rows x 2 cols, no headers)" in out
    assert "Copied all (2 rows x 2 cols, with headers)" in out
    assert copied == [
        "1\t10.0\n2\t20.0\n3\t30.0",
        "id\tval\n2\t20.0\n3\t30.0",
    ]


def test_tui_browser_fallback_empty_table():
    """Verify empty or None table exits with clear message."""
    outputs: list[str] = []
    browse_dataframe(None, output_fn=outputs.append)
    assert any("no data to browse" in o for o in outputs)

    outputs.clear()
    empty_df = pl.DataFrame({"a": []})
    browse_dataframe(empty_df, title="empty", output_fn=outputs.append)
    assert any("empty table" in o for o in outputs)
