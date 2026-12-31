# CLI Feature Guide: Interactive Terminal Explorer (`-i`)

[← Back to Master Reference](pytae.md)

Explore one or more datasets interactively in your terminal with multi-file tabs, an on-demand 60/40 `:` Pytae/`%py`/`%sql` Terminal + live `Variables` HUD, quick filter/sort with CLI code generation, smart selection, WYSIWYG Excel-ready copy, and accident-proof exit.

---

## Contents

- [Launching the Explorer](#launching-the-explorer)
- [Layout & Focus Model](#layout--focus-model)
- [Multi-Table Tabs & Output Tab (`>`)](#multi-table-tabs--output-tab-)
- [Navigation, Search & Inspection](#navigation-search--inspection)
- [Per-Tab Display Formatting & Universal Reset (`0`)](#per-tab-display-formatting--universal-reset-0)
- [Quick Filter (`f`), Sort (`s`) & CLI Export (`Ctrl+y`)](#quick-filter-f-sort-s--cli-export-ctrly)
- [Selection (`v`), Copy (`c` / `a`) & File Export (`E`)](#selection-v-copy-c--a--file-export-e)
- [Interactive `:` Terminal & `Variables` HUD](#interactive--terminal--variables-hud)
  - [Pytae CLI Pipelines](#pytae-cli-pipelines)
  - [Persistent Python (`%py`) & `@var` Expansion](#persistent-python-py--var-expansion)
  - [Quote-Free Multi-Line SQL (`%sql`)](#quote-free-multi-line-sql-sql)
  - [Loading Tables, Shell Commands & History](#loading-tables-shell-commands--history)
- [Memory Management (`:drop`) & Safe Exit (`qq` / `:q`)](#memory-management-drop--safe-exit-qq--q)
- [Complete Keybinding Reference](#complete-keybinding-reference)

---

## Launching the Explorer

Launch `pytae -i` on an empty workspace, a single file, a built-in sample dataset, or multiple aliased files at once:

```bash
# Start empty (run !ls or load files from the ':' terminal)
pytae -i

# Explore a single file or built-in sample dataset
pytae sales.parquet -i
pytae sample:penguins -i

# Explore multiple tables side-by-side with aliases
pytae ord=orders.parquet cust=customers.csv -i

# Pre-transform data before opening the TUI
pytae sales.parquet -filter "amount > 0" -arrange "date desc" -i
```

> **Note:** `-i` is an interactive session and cannot be combined with `-o` (file output). To save data from inside `-i`, use `E` (export active table) or `-o` inside the `:` terminal.

---

## Layout & Focus Model

The explorer adapts cleanly to both light and dark terminals with two layout states:

- **100% Table View (default):** Full-screen spreadsheet view of the active table with top tab bar, column headers, dtypes, and bottom status/help ribbon.
- **60/40 Split View (opened with `:`):**
  - **Top 60%:** The active data table.
  - **Bottom 40%:** Split horizontally into the **`pytae>` Terminal** (left 75%) and the live **`Variables` HUD** (right 25%, showing all loaded tables with dimensions & memory usage plus `%py` scalars, collections, functions, and modules).

Focus switching is explicit and predictable:

| Key | Action |
|---|---|
| `:` | Open (or focus) the `pytae>` Terminal pane |
| `Ctrl+w` | Move focus to the Table pane (keeps the 60/40 split and any unfinished draft open) |
| `Ctrl+l` | Focus the `Variables` pane from Table or Terminal (`↑`/`↓`/`j`/`k` to scroll, `Enter` to open a table or inspect a `%py` variable in `>`) |
| `Esc` | Close the split and return to 100% Table view |

Visual focus cues:
- The **active table tab** is highlighted in the top bar (and bold when it is the active command target while typing in `:` or viewing `>`).
- `pytae>` is **bold** when the Terminal has focus and **dimmed** when focus is in the Table.

---

## Multi-Table Tabs & Output Tab (`>`)

When you load multiple files (at startup or via `name = ...` / `%py` inside `:`), each table gets its own tab in the top bar, alongside a pinned **`>`** output tab:

- **`Tab` / `Shift+Tab`**: Cycle forward/backward across real table tabs. Each tab remembers its own cursor position, scroll offsets, column formats, quick filters, sorts, and zoomed column.
- **`T`**: Open `Jump to table> ` to jump directly to any open table by name (substring, `"exact"`, or `~regex`).
- **`Ctrl+o`**: Toggle between the pinned **`>`** output tab (which displays results of pipelines, `%sql`, `%py`, `freq`/`hist` promotions, and `@var` inspections) and your last active real table.
- **`X` (on `>` only):** Clears the `>` output tab, releases its RAM, and returns to your active table (does nothing on real tables so you can't close data tabs by accident).
- **`:drop [tab ...]`** (in `:` terminal):
  - Bare **`:drop`** clears **`>`** if you're viewing `>`, or closes the active real table tab and releases its OS RAM (macOS `malloc_zone_pressure_relief`, Linux `malloc_trim`, Windows `_heapmin` + working-set trim).
  - **`:drop tab1 tab2`** closes one or more named tabs at once and frees their RAM.

---

## Navigation, Search & Inspection

### Cursor & Viewport Movement

| Key | Action |
|---|---|
| `Arrows` or `h` `j` `k` `l` | Move one cell left / down / up / right |
| `PgUp` / `PgDn` or `U` / `D` | Page up / down by one screen |
| `[` / `]` | Page left / right across wide column sets |
| `Home` / `End` | Jump to first / last row |
| `g` | Cycle through the 4 corners of the table (top-left → top-right → bottom-right → bottom-left) |
| `G` | Jump directly to a row or cell (`row` or `row,col`, 1-based) |
| `Enter` | Peek full untruncated cell value (useful for long strings, JSON, or lists) |
| `z` | Toggle full-width zoom on the focused column |
| `P` | Cycle freeze panes up to focused cell: **Cols `1..c`** (locked left behind `│`) → **Rows `1..r`** (locked top above `─`) → **Both** → **Off** (cleared by `0`) |
| `i` | Open inline column stats drawer; tap `i` a **second time** to promote full `freq` (categorical) or 10-bin `hist` with ASCII bars (numeric) into the `>` tab |
| `?` | Toggle 2-column Table keybindings help table in `>` (2nd `?` returns to your table) |

### Finding Values & Columns (`/`)

Press `/` to open the find bar:
- **`/` (while empty) or `Tab`** cycles inside-table search scope: **Current Column (`/`) → All Columns (`//`) → Column Header Names (`///`)** (`/` still types a literal `/` once you've entered any character, e.g. `12/15/2026`).
- Search syntax:
  - `abc` — case-insensitive substring match
  - `"exact"` — exact match
  - `~regex` — regular expression match
  - `null` — match null / missing values
- **`n` / `N`** jump to the next / previous match.

---

## Per-Tab Display Formatting & Universal Reset (`0`)

Format the focused column on the fly without mutating the underlying data. Every formatting toggle is stored **per tab** and applies to both on-screen rendering and WYSIWYG clipboard copy (`c` / `a`):

| Key | Effect on Focused Column |
|---|---|
| `,` | Toggle thousands separators (`1,234,567`) |
| `p` | Cycle rate formatting: `%` → `bps` → off |
| `m` | Cycle magnitude scaling: `K` → `M` → `B` → off |
| `.` | Cycle fixed decimal precision: `0dp` → `1dp` → `2dp` → `3dp` → `4dp` → `5dp` → `6dp` → auto |
| `t` | Cycle string case (auto-trimmed): `UPPER` → `lower` → `Proper` → raw |
| `0` | **Universal reset**: 1st press clears formatting on the focused column (if any); next press resets **all** column formats, quick filters, sorts, and column zoom back to the table's original state |

---

## Quick Filter (`f`), Sort (`s`) & CLI Export (`Ctrl+y`)

Interactively slice and sort tables directly from the grid while Pytae builds the exact reproducible CLI command for you:

- **`f`** (Filter on focused cell): Cycles through **include (`==`) → exclude (`!=`, preserving nulls) → remove filter** for the focused column. Filtering on multiple columns stacks with `AND`.
  - If a filter produces 0 rows (for example, filtering out `null` on an all-null column), an inline hint reminds you that **`f`** undoes the last filter and **`F`** clears all filters.
- **`F`**: Clear all quick filters on the active tab.
- **`s`**: Cycle cumulative multi-column sort on the focused column (`▲1` ascending → `▼1` descending → remove). Multiple sorted columns show their sort priority (`▲1`, `▼2`, …).
- **`S`**: Clear all quick sorts on the active tab.
- **Live CLI Bar & `Ctrl+y`**: Whenever quick filters or sorts are active, the bottom status area displays the equivalent runnable `-filter ... -arrange ...` pipeline (wrapping cleanly up to 3 lines). Press **`Ctrl+y`** to copy the complete single-line `pytae ... -filter ... -arrange ...` command to your clipboard.

---

## Selection (`v`), Copy (`c` / `a`) & File Export (`E`)

Selection uses a single cross-platform, keyboard-first workflow (native terminal mouse selection and scrollback remain untouched):

1. Press **`v`** to cycle selection mode from the current anchor cell:
   - **1st press:** Block (rectangular range) — extend with `Arrows` / `h,j,k,l`
   - **2nd press:** Full Row(s)
   - **3rd press:** Full Column(s)
   - **4th press:** Off
   - While a selection is active, the status bar displays live **`Count` / `Sum` / `Avg`** for the highlighted cells.
2. Copy or export:
   - **`c`**: Copy the focused cell (no selection) or the highlighted selection **with column headers** as Excel-ready WYSIWYG TSV. Keeps the selection highlighted so you can verify what was copied.
   - **`a`**: Copy **all visible rows** (respecting active filters/sorts/formatting) **with column headers** as TSV.
   - **`E`**: Export the active table's **raw typed data** (unformatted underlying values, respecting filters/sorts) to disk (`.parquet`, `.csv`, `.xlsx`, `.json`, etc.).
3. Press **`Esc`** (or **`Ctrl+c`**) to clear the selection and snap the cursor cleanly back to the anchor cell where the selection started.

---

## Interactive `:` Terminal & `Variables` HUD

Press **`:`** to open the 60/40 split with the `pytae>` prompt and the right-hand `Variables` HUD.

### Running & Editing Commands

| Key | Action |
|---|---|
| `Enter` | Insert newline in multi-line input; **press `Enter` twice** (on an empty trailing line) to execute |
| `Ctrl+d` | Execute immediately (single-line or multi-line) |
| `Tab` | Context-aware completion for `:` session commands & table args, CLI flags, column names, table names, and file paths (inserts 4-space indent inside `%py` blocks) |
| `Up` / `Down` | Navigate multi-line draft or recall command history |
| `Ctrl+l` | Focus the `Variables` pane (`↑`/`↓`/`j`/`k` to scroll, `Enter` to jump to table or inspect `%py` var in `>`) |
| `PgUp` / `PgDn` | Quick-scroll the `Variables` pane while staying in `pytae>` |
| `Ctrl+r` | Interactive reverse search across persistent 10,000-entry history |
| `Ctrl+a` / `Ctrl+e` | Jump to start / end of current line |
| `Ctrl+u` / `Ctrl+k` | Clear entire buffer / clear to end of line |
| `Ctrl+y` | Copy current command buffer to clipboard |
| `Ctrl+c` | Clear current draft (never exits the TUI) |
| `Ctrl+w` | Switch focus to the Table pane while keeping the split & draft open |
| `Esc` | Close the split and return to 100% Table view |

### Pytae CLI Pipelines

Run any Pytae CLI pipeline directly against the active target table (bold in the top bar) — results appear in the `>` output tab:

```text
pytae> -filter "fare > 50" -by pclass -agg "n=n(), avg_fare=mean(fare)" -arrange "avg_fare desc"
```

Assign the result to a new tab (or overwrite an existing tab) using `name = ...`:

```text
pytae> high_fare = -filter "fare > 50" -select pclass,sex,age,fare
```

Join or query across multiple open tabs by name:

```text
pytae> joined = ord cust -join "on=cust_id, how=left"
```

### Persistent Python (`%py`) & `@var` Expansion

Prefix a command with `%py` to execute Python in a persistent session namespace where `pt` (`pytae`), `pl` (`polars`), `df` (current target table), and every open table by name are pre-bound:

```text
pytae> %py
cutoff = 50
summary = titanic.filter(f"fare > {cutoff}").by("pclass").agg(n="n()")
```

- Any DataFrame assigned to a variable (like `summary` above) automatically appears as a **new table tab** and in the `Variables` HUD.
- Scalar/collection variables (like `cutoff`) appear in the `Variables` HUD and can be referenced in Pytae pipelines via `@cutoff` or inspected directly in `>` by typing `@cutoff`:
  ```text
  pytae> -filter "fare > @cutoff"
  pytae> @cutoff
  ```
- Remove a single `%py` variable at any time with standard Python `del`, or wipe all user `%py` variables at once with `:clear_vars` (without touching open tables):
  ```text
  pytae> %py del cutoff
  pytae> :clear_vars
  ```

### Quote-Free Multi-Line SQL (`%sql`)

Prefix a query with `%sql` to run native Polars SQL across any loaded tabs without shell quoting:

```text
pytae> %sql
SELECT pclass, COUNT(*) AS n, ROUND(AVG(fare), 2) AS avg_fare
FROM titanic
WHERE age IS NOT NULL
GROUP BY pclass
ORDER BY pclass
```

### Loading Tables, Refreshing, Shell Commands & History

Load files or built-in sample datasets into new tabs at any time (including `-opts`):

```text
pytae> penguins = sample:penguins
pytae> q1 = sales_q1.parquet
pytae> feb = report.xlsx -opts "sheet=Feb, skiprows=2"
pytae> pasted = clip                               # import table from clipboard (derived)
```

Track and reload file-linked tables with `-i` session commands:

| Command | Behavior |
|---|---|
| `:tables` | Lists all file-linked tables (`table` and `file_path`) in `>` |
| `:load <dir\|glob\|file> [-opts "..."]` | Loads all supported tabular files from a directory or glob (e.g. `:load .`, `:load data/*.csv`) as file-linked tabs |
| `:sh` | Switches the bottom prompt from `pytae>` to `sh>` mode (run shell commands without `!`; output streams into `>`; `exit` returns to `pytae>`) |
| `:reload [tab\|*] [-keep]` | Reloads active, named, or all (`*`) file-linked tables from disk with row/col delta notice (keeps derived tables & `>`; `-keep` retains filters, sorts, formats & cursor) |
| `:refresh [tab\|*]` | Resets active, named, or all (`*`) open tables (including derived tables and `>`) back to their original state without reloading from disk (same as `0` for active table) |
| `:rename [old] <new>` | Renames a tab in place while preserving its file link (1 arg renames the active table) |
| `:drop [tab\|tables\|editors\|*]` | Closes active, named, all table (`tables`), all editor (`editors`), or all (`*`) tabs (keeps `browse/`; clears `>`) and releases OS RAM |
| `:drop_derived` | Closes all derived tables and clears `>` to release OS RAM without reloading file-linked tables |
| `:clear_vars` | Clears all user `%py` variables (scalars, collections, functions, imports) and releases OS RAM while keeping open tables untouched (use `%py del x` to remove a single variable) |
| `:help` | Displays all `:` terminal commands and syntax in `>` |
| `:q` | Exits `pytae -i` (not saved to command history) |

Visual cues for file-linked vs. derived tables:
- **File-linked tables** appear upright in `Variables` and show **`sales*`** when quick filters (`f`), sorts (`s`), or column formats (`,`, `p`, `m`, `.`, `t`) are active; `*` clears on `0` / `:refresh` / `:reload`.
- **Derived tables** (created via `df = sales -head`, `%py`, `%sql`, or overwriting `sales = sales -filter ...`) are detached from any file path, appear in *italics* in `Variables`, never show `*`, and are cleared by `:drop_derived`.

Run non-interactive shell commands prefixed with `!` — full output (up to 10,000 lines) streams into the scrollable `>` output tab, `!history` (or `!history N`) reads your OS shell history (`$HISTFILE` / `~/.zsh_history` / `~/.bash_history`), and `!cd` updates the working directory silently in place (updating the middle banner path):

```text
pytae> !ls -lh
pytae> !history 30
pytae> !cd ../data
```

Command history persists across sessions (up to 10,000 entries) and is searchable with **`Ctrl+r`**.

### Customizing Banner Colors (`:banner_color` / `:banner_text_color` / `:active_color` / `:tab_banner_color` / `:active_tab_color`)

Personalize all 4 zone banners and tab pills directly from the terminal (persisted to `~/.pytae/config.json`, with automatic contrast when `:banner_text_color` is unset). Default palette is **Forest & Slate** with `#00B050` active accent:

```text
pytae> :banner_color = '#2F3E46'      # inactive section banners (Tabs, Output, ~/repo, Session)
pytae> :banner_text_color = '#F4F6F5' # banner text color
pytae> :active_color = '#00B050'      # active section banner (and both Output + > on Ctrl+o)
pytae> :tab_banner_color = '#E6EAE8'  # tab pills row background (does not affect Output)
pytae> :active_tab_color = '#52796F'  # active tab pill inside Tabs
pytae> :active_color = default        # reset any setting back to its built-in default
```

---

## Memory Management (`:drop`) & Safe Exit (`qq` / `:q`)

- **Releasing RAM mid-session (`:drop` / `:drop_derived`):** Closing large table tabs with `:drop` (or clearing derived tables with `:drop_derived`) drops all internal references (including the session namespace) and invokes OS memory reclamation so RSS drops back down immediately without restarting `pytae -i`.
- **Accident-proof exit (`qq` or `:q`):**
  - In **Table mode**, press **`q`** twice (`qq`) to exit — the first `q` prompts `Press q again to exit (any other key to cancel)` and any other key cancels cleanly without running a table action.
  - In the **`:` Terminal**, run **`:q`** (`2xEnter` or `Ctrl+d`) to exit directly (bare `q` does not exit, and `:q` is not saved to command history).
  - `Esc`, `Ctrl+c`, `Ctrl+z`, and `Ctrl+\` are intentionally disabled from exiting or suspending the TUI so you never lose a long exploratory session by accident.

---

## Complete Keybinding Reference

| Category | Key | Action |
|---|---|---|
| **Navigation** | `Arrows` / `h,j,k,l` | Move cursor |
| | `PgUp` / `PgDn` (`U` / `D`) | Page rows |
| | `[` / `]` | Page columns |
| | `Home` / `End` | First / last row |
| | `g` | Cycle 4 table corners |
| | `G` | Jump to `row` or `row,col` |
| **Tabs & Panes** | `Tab` / `Shift+Tab` | Cycle tabs inside the **`Tabs`** zone (next / prev; gated to `in_tab_nav_mode` so it never steals focus from Terminal/`Session`/Editor `EDIT`) |
| | `Shift+T` | Jump directly to an open table by name |
| | `Ctrl+b` | Focus **`browse/`** folder browser (re-opens at index 0 if closed; auto-refreshes on focus/save/`cd`/shell exit) |
| | `Ctrl+o` | Focus **`>`** output tab (highlights both `Output` and `>`) |
| | `Ctrl+t` | Open & focus **Terminal** (`:` also works outside editor) |
| | `Ctrl+l` | Focus **`Session`** HUD — 4-col sortable table (`Item \| Type \| Size \| Remarks`; `h`/`l` pick col, `s` sort `asc→desc→off`, `0` reset, `↑`/`↓`/`j`/`k`, `Enter` switch/inspect, `Ctrl+x` close/delete) |
| | `Ctrl+w` | Cycle focus: Terminal → Top pane → `>` → Session → Terminal |
| | `Ctrl+x` | Close active table/editor/`browse/` tab, clear `>`, or delete highlighted Session item |
| | `:drop [tab\|tables\|editors\|*]` | Clear `>` or close active, named, group, or all (`*`) tabs (keeps `browse/`) & release RAM |
| | `:save_session` / `:load_session <path>` | Save/restore file-linked tables, editor paths, JSON-safe `%py` vars, and `active_tab` (`*.pytae.json`, auto-appended; `Enter` in `browse/` loads it; records path in `recent_sessions`) |
| | `:sessions` | List up to 20 **recently saved or loaded** sessions (`name \| file_path`) tracked in `~/.pytae/config.json` (skips deleted files). Does **not** scan the disk for arbitrary `*.pytae.json` files |
| **Browser (`browse/`)** | `Enter` / `l` / `→` | Expand folder or multi-sheet Excel workbook (`.xlsx`/`.xls`/`.xlsm`/`.xlsb`), or open file (tables reload from disk; `.csv`/`.txt`/`.dat` auto-sniff `\|`/`;`/`\t`; already-open editors keep unsaved edits; `*.pytae.json` loads session; `Ctrl+c` opens 500-line preview) |
| | `/` | Recursive substring find from highlighted folder (or `root_dir`; skips `.git`/`__pycache__`/`node_modules`/caches) |
| | `a` (on Excel workbook) | Open all sheets as separate tabs (`<stem>_<sheet>`) |
| | `Bksp` / `h` / `←` | Collapse folder/workbook / jump to parent |
| | `E` / `0` / `.` | Expand visible folders +1 level / collapse all / toggle dotfiles |
| **Editor** | `i` / `Esc` | Unlock **`EDIT`** mode from `VIEW` (blinking bar `\x1b[5 q`) / return to **`VIEW`** (steady bar `\x1b[6 q`; `:edit` starts in `EDIT`) |
| | `Ctrl+s` / `Ctrl+d` | Save file (auto-refreshes `browse/`) / run `.py`, `.pytae`, `.sql`, `.sh`, `.bat`, `.cmd` |
| | `Ctrl+a` / `Ctrl+c` | Select all (EDIT, does not overwrite clipboard) / copy selection (`:y [a-b\|*]` copies lines without gutter) |
| | `Ctrl+n` | Toggle line-number gutter |
| **Inspect & Find** | `/` | Find (`abc`, `"exact"`, `~regex`, `null`; `/` when empty or `Tab` switches scope) |
| | `n` / `N` | Next / previous match |
| | `Enter` | Peek full cell content |
| | `z` | Zoom focused column |
| | `H` | Hide focused column (`0` / `:refresh` / `u` to restore) |
| | `P` | Cycle pin: Column → Row → Both → Off (cleared by `0`) |
| | `i` | Column stats drawer (2nd tap promotes `freq`/`hist` to `>`) |
| | `?` | Quick Help drawer |
| **Filter & Sort** | `f` / `F` | Quick cell filter (`==` → `!=` → off) / clear all filters |
| | `s` / `S` | Cumulative column sort (`▲` → `▼` → off) / clear all sorts |
| | `Ctrl+y` | Copy active `-filter ... -arrange ...` CLI command |
| **Formatting** | `,` | Toggle thousands separators |
| | `p` | Cycle `%` / `bps` / off |
| | `m` | Cycle `K` / `M` / `B` / off |
| | `.` | Cycle `0dp`–`6dp` / auto |
| | `t` | Cycle `UPPER` / `lower` / `Proper` / raw |
| | `0` | Reset focused column format → reset all formats, filters, sorts & zoom |
| | `u` | Undo last view change (filter, sort, format, zoom, pin, `0`, `:refresh`) |
| **Select & Copy** | `v` | Cycle Block → Row → Column → Off (live `Count`/`Sum`/`Avg`) |
| | `c` | Copy cell or selection (with headers, WYSIWYG TSV) |
| | `a` | Copy all visible rows (with headers, WYSIWYG TSV) |
| | `E` | Export raw typed table to disk |
| | `Esc` | Clear selection & snap back to anchor (or close split) |
| **Terminal** | `Ctrl+t` / `:` | Open / focus unified Terminal (plain=shell, `:`=session, `%py`/`%sql`/`%pytae`=live data) + **`Session`** HUD |
| | `Enter` / `2xEnter` | Shell & `:cmd` run on 1x `Enter` (`\` continues shell lines); `%py`/`%sql`/`%pytae` run on 2x `Enter` or `Ctrl+d` |
| | `Ctrl+y` | Copy pure multi-line command buffer (no prompt padding, no `Session` bleed) |
| | `Ctrl+w` | Cycle focus: Terminal → Top pane → `>` → Session → Terminal |
| | `Ctrl+r` | Reverse history search |
| | `Ctrl+c` | Cancel running command / clear draft / cancel submode (never exits) |
| **Exit** | `qq` / `:q` | Press `q` twice in any non-typing pane (Table, `browse/`, `Session`, Editor `VIEW`), or run `:q` in Terminal |

---

## Running `.pytae` Scripts Outside `-i`

From your normal OS shell (`zsh` / `bash`), run a saved `.pytae` file or pass a multi-line script via heredoc (don't use leading `%pytae` outside `-i`, because `%` is shell job-control syntax):

```bash
# Run a saved script
pytae report.pytae

# Or run directly via stdin heredoc
pytae <<'EOF'
p=sample:tips
p=-filter "sex=='Male' and size==3"
p
EOF
```

Each statement runs sequentially (ignoring `#` comments and blank lines, joining trailing `\`). A bare table name like `p` selects it as the output printed to stdout. Any error prints `pytae error (<source>, stmt N): ...` to stderr and exits with code `1`.
