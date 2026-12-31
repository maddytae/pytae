# Changelog

All notable changes to this project are documented in this file.

## [4.1.1] - 2026-12-31

### Added
- **Unified Terminal Prompt (`%pytae` / `%py` / `%sql` / `:cmd` / shell) & `.pytae` / `.sql` Script Execution**:
  - Replaced legacy `:sh` / `:pytae` mode toggles with one unified prompt (shell & `:cmd` run on `1x Enter`, `%py`/`%sql`/`%pytae` run on `2x Enter` or `Ctrl+d`, multi-line `%pytae` executes sequentially and stays one `↑` history entry, `Ctrl+y` copies the clean multi-line command buffer without prompt or `Session` bleed).
  - Added **`.pytae`** editor support: syntax highlighting for `#` comments, strings, numbers, `-flags`, and `%`/`:` tokens; `Ctrl+d` / `F5` executes statements sequentially against live session tabs (respecting `\` continuations) and stops on the first error.
  - Added headless **`pytae report.pytae`**, **`pytae query.sql`** (direct file paths in `FROM`/`JOIN`), and **stdin heredoc** (`pytae <<'EOF' ... EOF`) execution from a normal OS shell; bare table names (e.g. `p`) print to stdout, and errors exit with code `1`.
  - Removed `:run` in favor of `Ctrl+d` / `F5` inside the editor (and `python test.py` / `pytae test.pytae` / `pytae test.sql` for standalone scripts).
- **Editor `VIEW` Find/Jump, `:replace`, & Select-All (`src/pytae/explore/editor.py`, `session_cmds.py`)**:
  - Added `/` case-insensitive find (`n`/`N` wrap) and `G` 1-indexed jump-to-line in Editor `VIEW` mode.
  - Added **`:replace <old> <new>`** (supports quoted strings with spaces) targeting the active or last editor tab.
  - Editor `EDIT` mode `Ctrl+a` now selects all without overwriting the clipboard (`Ctrl+c` copies while selected; `Backspace`/`Delete` clears; typing replaces; `Esc` deselects).
- **Table `H` Hide Column & Stats `Sum` (`table_handlers.py`, `state.py`, `formatting.py`)**:
  - **`H`** hides the focused column (refuses hiding the last visible column, shows `(N hidden)` indicator in the tab bar, restores via `u` undo, `0`, or `:refresh`, and survives `:rename` / `:reload -keep`).
  - Added **`Sum`** to the numeric `i` column stats drawer alongside `Nulls %` and `Top values`.
- **Session Bookmarks (`:save_session` / `:load_session` / `:sessions`, `*.pytae.json`)**:
  - Auto-appends `.pytae.json` when omitted; saves file-linked tables (`name`, `path`, `opts`), open editor file paths, JSON-safe `%py` variables (`int`, `float`, `str`, `bool`, `None`, `list`, `dict`), and `active_tab`. Pressing `Enter` on any `*.pytae.json` file in `browse/` loads it directly.
  - Added **`:sessions`** backed by a `recent_sessions` list (up to 20 absolute paths) in `~/.pytae/config.json`, updated automatically on every `:save_session` / `:load_session`. Prints `name | file_path` in `>`, skipping deleted files — **not** a full-disk scan for every `*.pytae.json`.
- **Inline Expandable Excel Workbooks, `E` Expand +1 & Recursive `/` Find in `browse/` (`src/pytae/explore/browser.py`)**:
  - `.xlsx`, `.xls`, `.xlsm`, and `.xlsb` workbooks show `▸`/`▾` and expand lazily inline like folders (`Enter` opens a sheet as `<stem>_<sheet>`, `a` opens all sheets, `Bksp`/`h`/`←` collapses, `0` collapses all). Single-sheet workbooks open directly.
  - **`E`** expands all currently visible collapsed folders 1 level per press (skipping `.git`, `__pycache__`, `node_modules`, and cache dirs); **`/`** searches recursively from the highlighted folder (or `root_dir`).
  - Added `.xlsb` zip detection (`xl/workbook.bin`) in `ExcelReader._load()` so missing `pyxlsb` surfaces a clear install error instead of `openpyxl`'s `File contains no valid workbook part`.
- **Smarter Shell Routing & TUI Consistency (`app.py`, `cmd_handlers.py`, `browser.py`, `editor.py`, `render.py`, `ui.py`)**:
  - Last executed command echoes dimmed (without repeated prompt prefix) right above the live prompt.
  - `cd` immediately syncs and displays `browse/` while keeping keyboard focus in Terminal.
  - Silent exit-0 shell commands stay on the current top tab and flash **`Ran: <cmd>`**; output or non-zero exit switches to `>`.
  - Unified `Esc` (closes bottom split across Table, `browse/`, Editor `VIEW`, `Session`, and Terminal), `?` quick help across all non-typing panes, and `U`/`D` paging in `Session`.
- **Contextual `u Undo` & Tab/Shift+Tab Cycling**:
  - **`Tab` / `Shift+Tab`** cycle forward/backward inside the `Tabs` zone only and are both gated behind `in_tab_nav_mode` (never steal focus from Terminal, `Session`, or Editor `EDIT`).
  - Table help ribbon now shows **`u Undo`** contextually when undo history exists, plus **`Shift+T Jump`**, **`h/l Col`**, and **`s/0 Sort/Reset`** in `Session`.
  - Cell peek overlay and column stats drawer render strictly on focused table tabs; table `-filter`/`-arrange` notices hide while focused in Terminal.
- **4-Zone Section Banners & Decoupled Theme Settings (`src/pytae/explore/render.py`, `themes.py`, `cmd_handlers.py`, `state.py`)**:
  - Split the interactive explorer (`pytae -i`) into 4 clear visual zones with aligned `│` dividers: **`Tabs` │ `Output`** on top, and **`~/repo` │ `Session`** on the bottom.
  - Added **`:tab_banner_color`** (tab pills row background, default `#E6EAE8` mist grey, independent of `Output`) and **`:active_tab_color`** (active tab pill inside `Tabs`, default `#52796F` muted sage), persisted to `~/.pytae/config.json` with Tab completion and `:help` entries.
  - Set the built-in default palette to **Forest & Slate** with **`#00B050`** active banner accent (`banner_color="#2F3E46"`, `banner_text_color="#F4F6F5"`, `active_color="#00B050"`, `tab_banner_color="#E6EAE8"`, `active_tab_color="#52796F"`).
  - Full-surface `:active_color` highlighting for the focused zone (including both `Output` and `>` when `Ctrl+o` is active).
- **4-Column Sortable `Session` Pane (`Ctrl+l`, renamed from `Items`/`Variables`)**:
  - Pinned header row (**`Item | Type | Size | Remarks`**) with centered `Session` title pill, 30% elastic width cap, compact full `Type` labels (`df`, `dir`, `output`, `editor`, `var`, `fn`, `mod`), true memory/byte sizes sorted numerically, and a proportional vertical scrollbar (`┃` / `│`) shown only when rows overflow.
  - Single-cell selection (no header highlight) and table-consistent sorting: `h`/`l` (`←`/`→`) pick a column, `s` cycles `asc → desc → off`, and `0` resets to default order.
- **Editor `VIEW` / `EDIT` Mode (`src/pytae/explore/editor.py`, `session_cmds.py`)**:
  - Files opened from `browse/` start in safe read-only **`VIEW`** mode with a steady non-blinking thin bar cursor (`\x1b[6 q`) and full syntax highlighting intact; arrows/`h,j,k,l`/`U,D`/`PgUp,PgDn`/`Home,End` navigate safely while editing keys are ignored.
  - Pressing **`i`** unlocks **`EDIT`** mode with a blinking thin bar cursor (`\x1b[5 q`); **`Esc`** returns to `VIEW` (`Esc` or `:` in `VIEW` focuses the terminal). `:edit <file>` and new scratch buffers start directly in `EDIT` mode. Terminal cleanup always resets cursor shape (`\x1b[0 q`).
- **Grouped `:drop` Targets (`src/pytae/explore/session_cmds.py`)**:
  - Added **`:drop tables`**, **`:drop editors`**, and **`:drop *`** (exact open tab names take precedence; `:drop *` keeps `browse/` open and clears `>`).
- **Unified Delimiter Auto-Sniffing & `.dat` Tabular Support (`src/pytae/readers.py`, `src/pytae/explore/browser.py`)**:
  - Added shared `sniff_delimited_sep()` using stdlib `csv.reader` over the first ~20 non-empty lines (16 KB cap) across `(",", "|", ";", "\t")`, scoring by modal column-count consistency so `.dat`-renamed-to-`.csv` files and quoted commas inside `|` rows parse cleanly across `get_reader()`, scan, and `_read_csv_impl`.
  - Added `.dat` to `browse/`'s tabular extensions so `.dat` files are sniffed as tables first with automatic fallback to text/preview.
- **Automatic `browse/` Refresh**:
  - `browse/` now refreshes automatically on focus (`activate_tab()`), after editor saves (`Ctrl+s` / `:w`), and when background shell commands finish (`rm`, `touch`, `mv`, scripts), preserving cursor selection by resolved `Path`.

### Changed & Improved
- **`Shift+Tab`** now rotates strictly among tabs inside the `Tabs` zone (`browse/` → tables/editors), skipping `Output` (`>`).
- **`qq` exit** now works from every non-typing pane — including `Session` (`Ctrl+l`) and editor `VIEW` mode (while `q` continues to type `'q'` in `EDIT` mode).
- **Grouped `:help` table** (`group | command | description`) distinguishing `Enter (sh>)` from `2xEnter / Ctrl+d (pytae>)`.
- **Tab bar separator** switched from box-drawing `│` to ASCII `|` inside the `Tabs` row to prevent vertical overflow below the light-grey bar.
- **Hardened `browse/` & Excel loading**: Added `> 2 MB` 500-line preview guard for large non-tabular text files, symlink-cycle protection in `_walk_dir()`, readable-vs-binary error separation, magic-bytes fallback (`OLE2` `.xls` vs `ZIP` `.xlsx`) in `ExcelReader._load()`, and surfaced real load errors instead of generic `"Binary file: ..."` messages.
- **Removed `:watch` & stale-file tracking (`!`)**: Deleted `:watch`, `_poll_watched_tabs`, `tab_watched`, and stat-tracking overhead (`is_source_stale` / `record_source_stat`). Pressing `Enter` in `browse/` on a table file always reloads from disk (reusing its tab name), while `Enter` on an already-open editor tab focuses it.

## [4.1.0] - 2026-12-17

### Added
- **Interactive Explorer (`pytae -i`) Session Commands & File-Link Tracking (`src/pytae/explore/`, `cli.py`, `cli_run.py`)**:
  - **`:tables`**: Displays a clean 2-column `table | file_path` list of all file-linked tables in `>`.
  - **`:refresh [tab]` & `:refresh_all`**: Persists each file-linked table's resolved absolute path and reader options (`-opts`, `sep`, `encoding`, `sheet_name`, `nrows`) so reloads survive both `!cd` and custom `-opts`. `:refresh [tab]` reloads one table with a fresh view and syncs its `%py` binding; `:refresh_all` reloads all file-linked tables, clears `>` and derived tables (releasing OS RAM), and keeps `%py` variables untouched.
  - **`:rename [old] <new>`**: Renames a tab in place while preserving its file link, reader options, view state, and `%py` binding.
  - **`:drop [tab ...]`**: Closes active (bare `:drop`) or named tab(s) / `>` and releases OS RAM directly from `pytae>`.
  - **`:clear_vars`**: Wipes all user `%py` session variables and releases OS RAM while keeping open tables intact (`%py del x` removes a single variable).
  - **`:` Tab Completion**: Pressing `Tab` after `:` completes session commands (`:tables`, `:refresh`, `:refresh_all`, `:rename`, `:drop`, `:clear_vars`, `:banner_color`, `:banner_text_color`, `:active_table_color`, `:output_color`, `:help`, `:q`) and their table arguments (`:refresh ` filters to file-linked tables only).
  - **Clipboard Import (`df = clip`)**: Import tabular data directly from the OS clipboard (Excel/Sheets/TSV/whitespace) as a derived tab.
  - **Separate 2-Column Help Tables (`?` & `:help`)**: `?` opens a searchable, scrollable 2-column `key | description` table of Table keybindings in `>` (2nd `?` toggles back); `:help` opens a 2-column `command | description` table of `:` Terminal commands in `>`.
- **Navigation, Freeze Panes & Interactive `Variables` Explorer**:
  - **`P` Freeze Panes**: Cycles inclusive prefix freeze (`Cols 1..c` behind `│` → `Rows 1..r` above `─` → `Both` → `Off`), reset cleanly by `0`.
  - **`T` Jump to Table**: Dedicated 1-key jump to any open table by name (keeping `/` strictly inside-table with empty-buffer `/` scope cycling: `/` col → `//` all → `///` header, plus `Tab` mid-query).
  - **Focusable 3-Column `Variables` Explorer (`Ctrl+l`)**: 3-column aligned layout (`name | shape/type | size/val`) with elastic width (`n` → `n + m`), `▸` active-table marker (cross-platform Windows/macOS parity), `sales*` modified indicator for file-linked tables, *italic* derived tables, `↑`/`↓`/`PgUp`/`PgDn` scrolling with `(start-end/total)` header indicator, and `Enter` to open a table or inspect a `%py` variable in `>`.
- **Personalization (`:banner_color`, `:banner_text_color`, `:active_table_color`, `:output_color`)**:
  - Colon-prefixed hex accent color settings persisted to `~/.pytae/config.json` with automatic contrast, persistent active-table pill across all focus contexts, and always-visible flush right-edge `>` pill when `:output_color` is set.
- **CI Release Guard (`.github/workflows/ci.yml`)**:
  - Enforces that PyPI publishing runs only for tagged commits merged into `origin/master`.

### Changed & Improved
- Restricted **`X`** strictly to clearing the `>` output tab (eliminating accidental single-keystroke closing of real tables; `:drop` handles closing tables).
- Expanded 2-column `>` tables (`:tables`'s `file_path` and `?`/`:help`'s `description`) to use full remaining terminal width, with left-truncation (`…/parent/file.csv`) on narrow terminals.
- Added contextual **`0 Reset`** (when formats/filters/sorts/zoom/freeze are active) and **`Tab/T Switch`** (when 2+ tables are open) to the bottom help ribbon, a right-aligned `:help` hint on the terminal banner, and a persistent right-aligned `│ (col k/m) │` indicator before ` > `.
- Added clear error messages for unknown bare words (e.g. `refresh` → suggests `:refresh`) and unknown `:` commands in `pytae>`.

## [4.0.3] - 2026-12-14

### Added
- **Interactive Explorer (`pytae -i`) Dual-Pane Workbench & UX Overhaul (`src/pytae/explore/`)**:
  - **60/40 Split-Pane Workbench with Live `Variables` HUD:** Pressing `:` opens a 60% table / 40% terminal split with a live 25% `Variables` explorer listing all open tables (dimensions & RAM) and `%py` scalars/collections/functions/modules. Explicit focus separation via `:` (Terminal), `Ctrl+w` (Table keeping split & draft open), and `Esc` (100% Table view).
  - **Pinned `>` Output Tab & Persistent `%py` / `%sql` / `@var`:** Toggle the pinned `>` output tab with `o`; run persistent `%py` blocks (DataFrames auto-open as tabs, `del x` removes variables), quote-free multi-line `%sql` across all open tabs, and `@var` expansion/inspection directly in `>`.
  - **Quick Filter (`f`/`F`), Cumulative Sort (`s`/`S`), & CLI Export (`Ctrl+y`):** AND-stacked quick cell filtering (`==` → `!=` keeping nulls → remove, with 0-row undo hint) and cumulative multi-column sorting (`▲1`/`▼2`) with a live multi-line (up to 3 lines) runnable `-filter ... -arrange ...` status bar and 1-line `Ctrl+y` clipboard copy.
  - **Streamlined Selection (`v`) & Copy (`c` / `a`):** `v` cycles **Block → Full Row → Full Column → Off** with monochrome light-grey highlighting and live `Count`/`Sum`/`Avg`; `c` copies cell or highlighted selection (with headers), `a` copies all visible rows (with headers), and `Esc` snaps back to the anchor cell.
  - **Personal Banner Colors (`banner_color` / `banner_text_color`):** Set hex accent colors directly from `pytae>` (e.g. `banner_color = '#54B949'`, `banner_text_color = '#FFFFFF'`, or `default`) persisted to `~/.pytae/config.json` with automatic luminance-based text contrast.
  - **Full `!shell` Output & `!history`:** Removed the 12-line truncation on `!cmd` (streams up to 10,000 lines directly into `>`), added native `!history` / `!history N` reading `$HISTFILE` / `~/.zsh_history` / `~/.bash_history`, and kept `!cd` silent in place.
  - **Accident-Proof Exit (`qq` / `:q`):** Table mode exits only on `qq` (any other key cancels without running a table action), Terminal mode exits on `:q` (not saved to history), and `Ctrl+c`, `Ctrl+z`, `Ctrl+\`, `Esc` never exit accidentally.
  - **Real OS RAM Release on `X`:** Closing a tab with `X` drops all container/namespace references and triggers OS heap reclamation (macOS `malloc_zone_pressure_relief`, Linux `malloc_trim`, Windows `_heapmin` + `SetProcessWorkingSetSize`).
  - **Universal View Reset (`0`):** Resets focused column format on 1st press and all formats, quick filters, sorts, and zoom back to the table's original state on 2nd press.
- **Interactive Explorer Guide (`docs/interactive.md`):** Added comprehensive top-level documentation for `pytae -i`, linked from `readme.md`, `docs/cli_cheatsheet.md`, `docs/pytae.md`, and the Copilot reference.

### Changed & Removed
- **Modularized `src/pytae/explore/`:** Split the ~2,200-line monolith into focused modules (`app.py`, `terminal.py`, `state.py`, `render.py`, `cmd_handlers.py`, `table_handlers.py`, `execution.py`, `formatting.py`, `themes.py`, `ui.py`).
- **Simplified TUI & CLI Surface:** Dropped `themes.json` theme switching (replaced by light/dark-adaptive default styling + optional `banner_color`/`banner_text_color`), SGR mouse capture (restoring native terminal selection/scroll), `Shift+Arrow` selection (`v` is the sole cross-platform path), Table-mode `Ctrl+r`, leftover Pandas-era raw-file fallback branches, and rejected `-i` combined with `-o` up front.

### Fixed
- Fixed `render_frame` emitting `\x1b[J` after repositioning the cursor to `pytae>` (and `Ctrl+r` history search), which erased row 2+ of the `Variables` pane and history match previews.
- Fixed stale column formats (e.g. `t` UPPER) leaking onto subsequent command outputs written to `>`.
- Hardened real-TTY input handling (SS3 arrows, multi-byte UTF-8, EOF/EIO recovery, disabled `VSUSP`/`VQUIT`/`VDSUSP`).
- Resolved audited bugs across CLI parsing/flag validation, readers, engine expressions, and `alias`/`mask` (backed by new regression tests in `tests/test_audit_regressions.py` and real-TTY PTY/msvcrt tests in `tests/test_explore.py`).

## [4.0.2] - 2026-12-09

### Added
- **Polars-Native Binning (`cut()` & `qcut()` in `src/pytae/engine/expr.py`)**:
  - Added `cut(x, breaks, labels=None, left_closed=False)` for fixed-boundary binning and `qcut(x, quantiles, labels=None, left_closed=False, allow_duplicates=True)` for quantile/equal-frequency binning inside `mutate()` and `-mutate` (including `.by()` / `-by` grouped windowing, `NaN` → `null` handling, and clear validation errors).
- **Interactive `-i` Formatting, WYSIWYG Copy, Live Selection Math & Live Reload (`src/pytae/explore.py`, `cli.py`, `cli_run.py`)**:
  - **Per-tab, per-column instant display formatting** (all single-keystroke, isolated per tab):
    - `,` — toggle thousands-comma grouping on focused numeric column
    - `p` — cycle `raw → % (×100) → bps (×10,000) → raw` on focused numeric column
    - `m` — cycle scale `raw → K → M → B → raw` on focused numeric column
    - `.` — cycle decimal precision `raw → 0dp → 1dp → … → 6dp → raw` on focused numeric column
    - `t` — cycle text case `raw → UPPER → lower → Proper → raw` (auto-trimmed when active; `raw` stays untrimmed to keep whitespace issues visible)
    - `0` — universal format reset (1st tap resets focused column; 2nd tap or when focused column is already raw resets all columns in the active tab)
  - **WYSIWYG clipboard copy (`c`/`C`, `r`/`R`, `a`/`A`):** Copies formatted values exactly as displayed on screen (zero-cost Rust fast path when unformatted; CLI `-o clip` remains raw).
  - **Live selection math:** Selecting any range with `v` + Arrows or `Shift+Arrows` shows live `Selection: N cells | Count: K | Sum: ... | Avg: ...` on the bottom status bar.
  - **`Ctrl+l` live reload:** Re-reads the active tab's backing file from disk (or re-runs `[out]` if active) without restarting `-i`.

## [4.0.1] - 2026-12-08

### Added & Improved
- **Fail-Proof Cross-Platform Path Resolution (`resolve_input_path` in `cli_parsing.py`, `readers.py`, `_cli_eval.py`, `explore.py`)**:
  - Automatically recovers Git Bash double-quote-collapsed UNC paths (`"\server\share\file.parquet"` → `"\\server\share\file.parquet"`), forward-slash UNC (`//server/share/...`), MSYS2-prefixed UNC (`C:/Program Files/Git/server/share/...`), relative Windows backslashes on macOS/Linux (`subdir\file.parquet`), `~` home expansion on CMD, and `$VAR`/`%VAR%` env vars.
  - Added backslash-safe `_split_cli_tokens()` in `_cli_eval.py` so Windows/UNC backslashes are preserved inside `pytae -i` `:` commands and `pt.eval_cli()`.
- **Interactive `-i` UX Polish (`src/pytae/explore.py`, `cli.py`, `cli_run.py`)**:
  - Added **`Ctrl+r`** reverse history search inside `:` across the 10,000-entry persisted history (`Enter` selects, `Ctrl+r`/`↑`/`↓` cycles matches, `Esc` cancels).
  - Added **`<` / `>`** horizontal page-scrolling for wide tables.
  - Expanded `:` command pane to a **50/50 split** with the table (`Esc` returns to 100% table view).
  - Compacted top banner to show table alias or filename stem only (`sales`, never the full path), live column position `(n r x m c, size, col k/m)`, and `· Sort: col(asc|desc)` only when sorted so `|` is reserved exclusively for separating tabs.

### Fixed
- Fixed `_run_pipeline_cmd` in `src/pytae/explore.py` overwriting a user table named `data` with the active tab when running commands like `pytae[t]> t = data -pivot "..."`.

## [4.0.0] - 2026-12-07

### Added
- **Interactive Terminal Mode (`pytae [files...] -i` in `src/pytae/explore.py`, `src/pytae/themes.json`, `cli.py`, `cli_run.py`)**:
  - Replaced `-browse` with **`-i`** (CLI-only interactive terminal data explorer & live pipeline REPL), supporting single files, multi-file aliases (`pytae ord=orders.parquet cust=customers.csv -i`), and bare **`pytae -i`** (empty canvas launching straight into `pytae>` to run `!ls`, `!cd`, or load tables with `p = sample:penguins` / `df = file.parquet`).
  - **Multi-table tabs & full RAM release:** Numbered `|`-separated tab bar (`PYTAE -i (default) :: ▸1:ord | 2:cust | 3:out`) with automatic windowing for 10+ tabs and per-tab RAM usage; switch tabs with **`Tab` / `Shift+Tab`** or **`1`–`9`**; close `[out]` safely with `x`, or close **any** tab (including the last remaining table) with `X` to immediately free its RAM (`gc.collect()`).
  - **Persistent 75/25 `:` split-pane REPL:** `pytae>` reserves the bottom 25% of the terminal and stays open after running commands for rapid iteration (`Esc` returns focus to the full-screen table and saves any non-empty draft to history). Features locked target tab (`pytae[ord]>`), **`Ctrl+p` / `Ctrl+n`** to peek at other loaded tables without changing the target, **`Ctrl+y`** to copy the flattened command to clipboard (with macOS `VDSUSP` disabled), **Tab completion** for CLI flags, tab aliases, themes, and column names (including names with spaces), in-place editing on command errors, and **persistent 10,000-command `↑`/`↓` history** in `~/.pytae/history.json`.
  - **3-scope `/` find & cell peek:** Press `/` to search values in the focused column, press `Tab` to cycle scopes (`Find in '<col>'` → `Find anywhere` → `Jump to column`), and `n`/`N` to cycle all matches (including substring column matches like `col_a` → `col_a_x`). Press `Enter` on any cell to peek its full untruncated value.
  - **Full-UI Themes (`src/pytae/themes.json` & `~/.pytae/themes.json`):** Ships 8 built-in themes (`default`, `light`, `dark`, `mono`, `ocean`, `forest`, `amber`, `nord`) with bold column defaults, auto-seeded into `~/.pytae/themes.json` on first launch for user customization (readable color names + `#rrggbb` hex). Switch intentionally via **`: theme <name>`** (persisted in `~/.pytae/theme`, live-reloaded, and displayed in the top banner).
  - **Mode-aware info bar & `?` quick-help drawer:** Clean `|`-separated bottom ribbon adapting to Table mode, `:` Command mode, and `/` Find mode, plus `?` to toggle a compact full keybinding cheat sheet.
- **Standalone In-Process CLI Runner (`src/pytae/_cli_eval.py`)**:
  - Extracted a lightweight, zero-IPython `eval_cli()` runner powering `pytae -i` (`:` live multi-line Pytae CLI prompt) and `pt.eval_cli()`.

### Removed (Breaking)
- **Retired IPython Workbench Extension & `ipython` Core Dependency**:
  - Removed `src/pytae/ipython_ext.py`, `src/pytae/workbench/` (`%pt`/`%%pt`, `%checkpoint`, `%restore`, `%status`, `%free`, `%set`, `%export`, `%exit -s`), CLI `-history` and `-load`, `docs/ipython.md`, and the `ipython>=8.0.0` core dependency (~4,100 lines and ~15 transitive packages removed).
  - `import pytae as pt` continues to work natively in Python, IPython, and Jupyter without custom magics, while **`pytae -i`** provides full interactive CLI exploration in the terminal.
- **Retired `-browse`**: Redirects clearly to `-i`.

## [3.15.5] - 2026-12-06

### Added
- **Interactive TUI Data Browser (`-browse` in `src/pytae/tui_browser.py`)**:
  - Added live multi-line Pytae CLI command prompt (`:`, IPython-style double-Enter / `Ctrl+D` execution running any Pytae pipeline such as `-filter`, `-select`, `-distinct`, `-mutate`, `-by`/`-agg`, `-sql`, `-o` against the original raw table with full cursor editing and `↑`/`↓` command history).
  - Added rectangular range selection (`Shift+Arrows` or `v` + arrows), symmetric clipboard copy (lowercase = data only, uppercase = with headers: `c`/`C` cell/col/selection, `r`/`R` row, `a`/`A` entire active/filtered table up to Excel's 1,048,576-row limit counting the header row), direct descending sort (`S`), inline column statistics popup (`i`), `x` view reset, and row/cell cursor highlighting.
- **Polars-Native `-diff` / `pt.diff()` & Exportable Row-Level Diff (`as_df=True` / `,rows`)**:
  - Rewrote `_compute_diff()` (`src/pytae/cli_run.py`) to run 100% natively in Polars (single-pass vectorized null counts, anti-join/inner-join key alignment, and vectorized tolerance comparisons), eliminating the Pandas conversion and memory spike on large datasets.
  - Added row-level diff DataFrame output via `df.diff(other, ..., as_df=True)`, `pt.diff(..., as_df=True)`, and CLI `-diff "other.parquet,on=id,rows"` returning `_diff_status` (`added_in_left`, `removed_in_left`, `changed`), keys/`_row_idx`, `_diff_cols`, and side-by-side `<col>_left`/`<col>_right` columns — supporting `-o mismatches.parquet` export and downstream verb chaining (`-filter`, `-head`, `-arrange`).
- **"Did You Mean?" Column Error Diagnostics (`src/pytae/_text.py`, `dataframe.py`, `engine/`, `plotting.py`, `cli_parsing.py`)**:
  - Added unified case-insensitive + fuzzy column suggestion helper (`suggest_column` / `format_column_hint`) across `distinct`, `dups`, `outliers`, `dropna`, `fillna`, `rename`, `count`, `by`, `wide`, `complete`, `diff(on=...)`, `Plotter`, and CLI `unknown_columns_message`.
- **Cross-Platform Path Resolution & Smart Export Pruning (`workbench/export.py`, `cli_parsing.py`)**:
  - Added cross-platform runtime & export path resolution (Windows, Git Bash, WSL, Cygwin, macOS, Linux) and fixed-point smart export pruning with redundant re-read deduplication.

### Changed & Improved
- **Lazy `pandas` Import for Faster CLI Cold Start (`src/pytae/_pandas_compat.py`, `accessor.py`, `dataframe.py`, `readers.py`, `other_utilities.py`, `cli_pipeline.py`, `cli_run.py`)**:
  - Removed eager top-level `import pandas` across core modules, cutting `import pytae` cold-start time by ~45% and keeping `pandas` unloaded for pure Polars Python and CLI pipelines.
  - Added a self-removing `sys.meta_path` post-import hook in `src/pytae/accessor.py` so `df.pt` and Pandas testing interop (`assert_frame_equal`, `pd.melt`) still register automatically whether `pandas` is imported before or after `pytae`.
- **Modular Polars Engine Package (`src/pytae/engine/`) & Expanded `mypy` Coverage (`pyproject.toml`)**:
  - Split monolithic `src/pytae/polars_engine.py` (3,231 lines) into focused submodules (`engine/core.py`, `engine/filtering.py`, `engine/expr.py`, `engine/reshape.py`, `engine/relational.py`, `engine/__init__.py`) while keeping `src/pytae/polars_engine.py` as a 100% backward-compatible re-export facade.
  - Resolved all type errors in the engine package and enabled strict `mypy` checking across `src/pytae/engine/` and `src/pytae/polars_engine.py`.

## [3.15.4] - 2026-12-01

### Added
- **Chainable `Plotter.facet(...)` with Multi-DataFrame Fan-Out, `order=`, & `titles=` (`src/pytae/plotting.py`)**:
  - Converted `Plotter.facet()` into a chainable instance method (`pt.Plotter(df, x="date", ...).facet(by="bank", ncols=2, order=[...], titles={...}, sharex=True).plot(...)`).
  - Added multi-DataFrame facet fan-out: calling `.plot(df_other, kind="line", secondary_y=True, ...)` on a faceted `Plotter` automatically slices `df_other` by the active facet column(s) across every panel, eliminating manual `for bank, ax` loops.
- **CLI `-facet` Flag & 3-Verb Plotting Grammar (`src/pytae/cli.py`, `src/pytae/cli_run.py`, `src/pytae/cli_help.py`)**:
  - Added `-facet SPEC` (`by=`, `rows=`, `cols=`, `ncols=`, `order=`, `titles=`, `sharex=`, `sharey=`, `figsize=`, `style=`) so CLI and Python share the exact same 3-verb grammar: `facet` → `plot` → `set`.

### Changed
- **Unified Reference Layers under `.plot(kind=...)` / `-plot`**:
  - Moved `hline`, `vline`, `hspan`, and `vspan` into `.plot(kind="hline" | "vline" | "hspan" | "vspan", ...)` (and CLI `-plot "kind=hline, y=0, ..."`), removing the 4 standalone `Plotter.hline()`/`.vline()`/`.hspan()`/`.vspan()` methods.
- **Retired Auto-Faceting Magic**:
  - Removed `Plotter.__new__` and `create_plot()` auto-faceting triggers (`by=` + `ncols=`), making `.facet()` / `-facet` the single canonical way to facet and keeping `by=` in `.plot()` unambiguously for series grouping.
  - Updated `docs/guides/plotting.md`, `docs/guides/cli_plots.md`, `docs/notebooks/plotting/plotting.ipynb`, `scripts/generate_reference.py`, and regenerated reference files.

## [3.15.3] - 2026-12-01

### Added
- **Panel & Time-Series Completion (`.complete()` / `pt.complete()` / `-complete`)**:
  - Turns implicit missing combinations into explicit rows via a Cartesian grid left-join (`df.complete("bank", "quarter", fill={"ecl": 0})`).
  - Supports explicit domain kwargs (`stage=["Stage 1", "Stage 2", "Stage 3"]`, `year=range(2020, 2026)`, `quarter=full_df["quarter"]`) preserving user-specified order even when values are absent from a filtered subset.
  - `fill=` (dict or scalar) fills **only newly inserted rows**, leaving pre-existing real `null`s untouched.
  - Supports per-group / nested completion via `df.by("country").complete("bank", "quarter", fill=0)` and CLI `-by country -complete "bank, quarter, fill=0"`.
- **CLI `-set` Flag & Multi-Layer `-plot` (`src/pytae/cli.py`, `src/pytae/cli_run.py`)**:
  - Added repeatable `-set SPEC` mirroring `Plotter.set()` (`xlabel`, `ylabel`, `yfmt`, `xfmt`, `ylim`, `xrot`, `grid`, `data_labels`, `on=all|primary|secondary|A|A^`) for 1-to-1 parity between Python and CLI.
  - Made `-plot` repeatable for layered and dual-axis CLI charts (`-plot "kind=bar, ..." -plot "kind=line, on=A^, ..." -set ... -o out.png`).
  - Extended `parse_kv_spec()` to parse Python tuple/list/dict literals (e.g. `ylim=(0, None)`, `stage=['Stage 1', 'Stage 2']`, `fill={'ecl': 0}`).
- **Grammar-of-Graphics Plotting Capabilities (`src/pytae/plotting.py`)**:
  - Added `kind="ribbon"` (`ymin=`, `ymax=`) for shaded confidence/range bands.
  - Added multi-channel column aesthetics: `color=`, `shape=`, `size=` on `kind="scatter"`, and `color=`, `linetype=` on `kind="line"`.
  - Added 2D multi-layer `Plotter.facet(df, rows=..., cols=...)` supporting deferred `.plot(...)` / `.hline(...)` chaining across every facet panel.
  - Changed `consolidate_legends` default to `"auto"` so dual-axis (`A` + `A^`) panels automatically merge their legends onto the primary panel (opt out with `consolidate_legends=False`).

### Changed
- **Stateless `Plotter.plot(df=None, *, kind="line", ...)` (Removed `Plotter.data()` & Kwarg Carryover)**:
  - Removed `Plotter.data()`, `last_kwargs`, and mutable sibling carryover; base data defaults are now passed explicitly to `Plotter(df, x=..., y=...)` and per-layer DataFrames are passed directly as `.plot(df_layer, kind=...)` without mutating `self.df`.
  - Updated `docs/guides/plotting.md`, `docs/guides/cli_plots.md`, `docs/guides/reshape.md`, `docs/notebooks/plotting/plotting.ipynb` (including a new 10-panel mosaic kitchen-sink showcase), `readme.md`, and generated reference files.

## [3.15.2] - 2026-11-30

### Fixed
- **Plotting Tick & Layout Hardening (`src/pytae/plotting.py`)**:
  - `Plotter.set()` now unconditionally persists `xrot`/`yrot` via `ax.tick_params(..., labelrotation=...)` and re-applies `xha` so Matplotlib's outward spine offset never resets tick label rotations to `0°`.
  - `_hide_spines()` now only calls `spine.set_position(("outward", offset))` when not already positioned, preserving custom per-tick properties set via `.apply()` across repeated layout passes.
  - `Plotter.set(on="all", ...)` now skips redundant shared x-axis tick mutations (`xticks`, `xticklabels`, `xtick_fn`, `xtick_every`) on secondary `^` twin axes when their primary axis is already targeted (preventing non-idempotent `xtick_fn` transforms from running twice).
  - `_plot_line(width=..., style=...)` now styles only the newly drawn lines instead of clobbering `.hline()`/`.vline()` reference lines or earlier plots.
  - `Plotter.set(data_labels=...)` is now idempotent (replaces prior data labels instead of stacking duplicates, and `data_labels=False` clears them).
  - `_plot_box()` now slices newly added box patches safely (`ax.patches[n_before:]`) so `.hspan()`/`.vspan()` patches are never recolored.

## [3.15.1] - 2026-11-30

### Added
- **Chainable Subplot Control API (`Plotter.set()`, `.apply()`, `.hline()`, `.vline()`, `.hspan()`, `.vspan()`)**:
  - Eliminates manual `for ax_key, ax in k.axd.items():` loops with smart selectors (`on="all" | "primary" | "secondary" | "^" | "A" | ["B", "C"]` and `exclude=`).
  - Supports scalar or per-subplot `dict` overrides (`title`, `xlim`, `ylim`, `xlabel`, `ylabel`, ticks/labels, `data_labels`).
  - **Auto-headroom & partial/symmetric limits**: `xmargin=`, `ymargin=`, partial bounds like `ylim=(0, None)`, and `ylim="symmetric"` / `xlim="symmetric"`.
  - **In-place tick thinning & transforms**: `xtick_every=N` and `xtick_fn=callable`.
  - **Automatic data labels**: `data_labels=` and `data_labels_kws=` annotate bars (`bar_label`), scatter points (skipping `NaN`), and line points (skipping `.hline()`/`.vline()` reference lines).
  - **Unified Pythonic formatters (`xfmt`, `yfmt`, `data_labels`)**: standard Python specs (`",.0f"`, `".1%"`), scaled percent (`"%"`, `".1f%"`), currency prefixes (`"$,.0f"`, `"$.2f"`), per-value compact (`"compact"`, `"compact:.2f"`, `"$compact"`), axis-uniform compact (`"compact_axis"`, `"$compact_axis"`), explicit unit scaling (`"K"`, `"M"`, `"B"`, `"T"`, `"$M:.2f"`), unsigned mirrored formatters (`"abs"`, `"abs_compact"`, `"$abs_compact"`), `{x:...}` templates, printf-style specs, 1-arg/2-arg callables, and `matplotlib.ticker.Formatter`.
  - **Per-bar category coloring**: single-series `kind="bar"` / `"barh"` accepts `color={category: color}` dicts.
  - **Per-panel legend merging**: `consolidate_legends="panel"` merges primary (`A`) and secondary (`A^`) handles into one legend per subplot.
  - **Memory cleanup**: `Plotter.close()` closes the underlying Matplotlib `Figure`.
- **Dedicated Plotting Guide (`docs/guides/plotting.md`)**: Comprehensive Python plotting reference covering conventions, entry points, `style={...}`, `.set()`, unified Pythonic formatting table, and worked dashboard examples.

### Changed & Fixed
- **Unified Figure Config via `Plotter(..., style=...)` & Automatic Layout**:
  - `style=` accepts `True` (pytae clean defaults), `False` (raw Matplotlib), a stylesheet `str`, or a `dict` combining pytae figure-level options and any valid `matplotlib.rcParams` key—always scoped via `plt.style.context(...)` without mutating global `rcParams`.
  - Layout, spine cleanup, and legends run automatically and idempotently on `.fig`, `_repr_png_()`, `.save()`, and `.show()`.
  - `.save()` now defaults to `bbox_inches="tight"`, consolidated figure legends default to centered `(0.5, -0.05)`, multi-panel `xlabel`/`ylabel` use `supxlabel`/`supylabel`, `Plotter.facet()` auto-scales `figsize`, heatmaps support `colorbar=False` with flush spines, grouped scatter renders legends by default and supports `cmap=` fallback, and unknown `kind` values raise a clear `ValueError`.
  - Prevented per-panel kwargs (`on`, `secondary_y`, `title`, `xlabel`, `ylabel`, `legend`) from bleeding into subsequent chained `.plot()` calls.
  - Unified `create_plot()` dispatch across `df.pt.plot()`, `pt.plot()`, and CLI `-plot` (fixing CLI auto-faceting and `save=` on faceted calls).
- **Documentation & Notebooks**: Re-executed `docs/notebooks/plotting/plotting.ipynb` with new Section 7 `.set()` examples, synced `cli_help.py`, `cheatsheet.py`, `docs/guides/cli_plots.md`, `docs/cli_cheatsheet.md`, `docs/pytae.md`, `readme.md`, and regenerated `reference/` files.

### Removed / Deprecated
- **Removed** `Plotter.finalize()`, `pt.finalize()`, `Plotter._last_active`, and CLI `-finalize` in favor of `Plotter(..., style={...})` and automatic layout.
- **Deprecated** `Plotter.configure()` (emits `DeprecationWarning` and delegates to `Plotter.set()`).

## [3.15.0] - 2026-11-24

### Added
- **Unified IPython History CLI & Cell-by-Cell Replay (`pytae -history`, `pytae <file> -load`)**:
  - `pytae -history [-n N]` lists recent IPython sessions from `history.sqlite` (plain formatted).
  - `pytae -history <id | ~N> [-clean]` inspects raw numbered cells or prints cleaned/pruned runnable Python to stdout.
  - `pytae -history -search <term> [-n N]` (also `-g`) searches across all past IPython sessions.
  - `pytae -history [id | ~N] -o <dest.py | dest.ipynb> [-relative]` exports cleaned scripts or notebooks (replaces retired CLI `pytae -export`).
  - `pytae -history <id | ~N> -load` and `pytae <script.py | notebook.ipynb> -load` launch interactive IPython replaying each cell via `run_cell(..., store_history=True)` so `%history`, ↑ arrow, `In`, and `%export` include all loaded cells.
  - `pytae -history -db <path>` (one-off) and `pytae -history -set-db <path | reset>` (persisted in `~/.pytae/config.json`; also supports `PYTAE_HISTORY_DB` env var) manage custom `history.sqlite` locations without touching `%set`.
- **Deterministic Human-Readable Aliasing (`-alias`, `pt.alias()`, `df.alias()`, `df.pt.alias()` in `src/pytae/alias.py`)**:
  - Replaces raw values or opaque cryptographic hashes with deterministic, readable pseudonyms using zero-dependency curated presets: `company` (`org`/`corp`), `name` (`person`), `email`, `city` (`place`/`region`), `alias` (default; `friendly`/`readable`/`product`), and `code` (`short`/`id`).
  - Controlled strictly by `-seed` (join-safe across tables, preserves nulls, automatically disambiguates collisions), cleanly decoupled from `-mask`/`-unmask`/`-vault` security workflows.
- **IPython Workbench Enhancements (`%pt` / `%%pt`)**:
  - **Multi-line SQL cell magic (`%%pt [target_var] -sql`)**: Query all live DataFrames in IPython's namespace with `@var` interpolation and `%export` support, without colliding with `jupysql`'s `%%sql`.
  - **In-process docs & cheatsheet (`%pt -doc <query>`, `%pt -cheatsheet`)**: Zero subprocess overhead inside IPython.
  - **Seamless in-memory `-join` and `-concat`**: Supports `%pt df1 -join "right=df2, on=id"`, chained pre-filters (`%pt df1 -filter "..." -join "right=df2, on=id"`), and `%pt a=df1 b=df2 -concat` directly on RAM DataFrames.
  - **Inline plot figure return & TUI browser title**: `%pt df -plot ...` returns the Matplotlib `Figure` inside IPython/Jupyter (and calls `.show()` on interactive GUI backends); `%pt df -browse` shows the DataFrame's variable name in the TUI header.
  - **Streamlined `%free` cleanup modes**: `%free -df` (all DataFrames), `%free -vars` (all user variables), and `%free *` (all DataFrames and user variables), always preserving imports (`pt`, `pd`) and function/class definitions.

### Changed & Refactored
- **Modular Workbench Package (`src/pytae/workbench/`)**: Split monolithic `src/pytae/workbench.py` into focused submodules (`system.py`, `settings.py`, `core.py`, `export.py`, `history.py`, `__init__.py`) with 100% backward-compatible re-exports.
- **Code Quality & Static Analysis**: Expanded `ruff` ruleset in `pyproject.toml` to `["E", "F", "I", "B", "UP"]` (bugbear + pyupgrade) and enabled `mypy` type checking on `src/pytae/readers.py`.
- **Documentation**: Added 5 Banking Risk & Finance Before → After examples to `docs/guides/mask.md`, documented `-history`/`-load` vs. IPython's built-in `%run -i` in `docs/ipython.md`, and refreshed `docs/cli_cheatsheet.md`, `docs/pytae.md`, `readme.md`, `cli_help.py`, `cheatsheet.py`, and shell completions.

### Removed / Retired
- Retired CLI `pytae -export` in favor of `pytae -history [id|~1] -o <out.py|out.ipynb>` (in-IPython `%export` and `%exit -s` remain unchanged).

## [3.14.9] - 2026-11-19

### Added
- **IPython & Jupyter Workbench (`src/pytae/workbench.py`, `src/pytae/ipython_ext.py`)**:
  - Auto-activates silently on `import pytae as pt` inside any active IPython or Jupyter session (zero IPython import overhead in CLI or plain Python scripts; `PYTAE_NO_IPYTHON_EXT=1` opt-out).
  - **`%pt` / `%%pt`**: Full in-process Pytae CLI pipeline execution across RAM DataFrames, disk paths, `clip`, `@var` interpolation, and `-sql` — strictly **immutable by default** (`res = %pt ...` or `%%pt res`).
  - **`%checkpoint <name>` & `%restore [name]`**: Atomic full-workbench snapshots (all DataFrames spilled to ephemeral Arrow IPC on disk at 0 MB RAM + all user data variables) with strict rollback, IPython `Out`/`_` cache scrubbing, and OS-level memory trimming (macOS `malloc_zone_pressure_relief`, Linux `malloc_trim`, Windows `SetProcessWorkingSetSize`).
  - **`%free [df1 ... | *]`**: Deletes target DataFrames, scrubs hidden references from IPython's `Out`/`_` cache, and returns RAM to the OS.
  - **`%status [table | checkpoint] [-v]`**: Unified workbench overview of tracked DataFrames, RAM, checkpoints, process RSS, and display settings.
  - **`%set [max_rows=... | save | reset]`**: Persistent display formatting (`~/.pytae/config.json`) hooked into IPython `text/plain` and Jupyter `text/html` formatters.
  - **`%export <path.py|path.ipynb> [-relative]` & `%exit -s [path] [-relative]`**: Exports clean runnable Python scripts (transpiling standard `%pt`/`%%pt` pipelines into fluent `DataFrame` chains, resolving local input paths to full absolute paths while keeping outputs as typed, and auto-inferring startup imports like `pt`, `pd`, `pl`, `np`, `Path`) or notebooks, automatically pruning errored cells, rolled-back branches, duplicates, dead overwritten assignments, and read-only previews.
  - **Post-hoc CLI export (`pytae -export [session_id|~1] -o <path>`)**: Lists and rescues past IPython sessions directly from `~/.ipython/profile_default/history.sqlite` with the exact same cleaner.
  - Context-aware Tab completion for `%pt` flags, DataFrames, column names, and checkpoints.
- **`DataFrame.round(decimals=0)`** (`src/pytae/dataframe.py`): Rounds all floating-point columns on both eager and lazy DataFrames.
- **Statistical Outlier Detection & Filtering Verb (`-outliers`, `df.outliers()`, `pt.outliers()`)** and **Duplicate Rows Verb (`-dups`, `df.dups()`, `pt.dups()`)**.

### Removed / Retired
- Retired the standalone custom REPL (`src/pytae/repl.py`, `src/pytae/transpiler.py`, `src/pytae/_highlight.py`, `src/pytae/repl_utils.py`, `docs/repl/`), `pytae -i`, `df.repl()`, `.pt` scripts (`-run`), and the `pyreadline3` dependency in favor of native IPython (`ipython>=8.0.0` core dependency) and `docs/ipython.md`.

### Added (earlier unreleased)
- **Statistical Outlier Detection & Filtering Verb (`-outliers`, `df.outliers()`, `pt.outliers()`)**:
  - Filter datasets directly to rows that are statistical outliers across numeric columns.
  - Three outlier detection algorithms supported:
    - `iqr` (Tukey's fences, default `k=1.5`): `Q1 - k*IQR` and `Q3 + k*IQR`.
    - `zscore` (Standard score, default `thresh=3.0`): `|x - mean| / std > threshold`.
    - `mad` (Median Absolute Deviation, default `thresh=3.5`): `0.6745 * |x - median| / mad > threshold`.
  - Invertible filtering via `drop=true` (or `invert=true`) to keep inliers / drop outliers.
  - Full group-scoping support when preceded by `-by` (e.g. `pytae data.parquet -by region -outliers sales` calculates outlier boundaries within each group via Polars window functions).
  - Multi-column outlier testing with `which=any|all`.
  - Automatic detection across all numeric columns when no column is specified (`-outliers`).
  - Available across CLI (`-outliers [spec]`), Python API (`df.outliers()`, `pt.outliers()`, `df.by().outliers()`, `df.pt.outliers()`), REPL (`-outliers`, `anomalies = orders -outliers sales`), and Transpiler.
- **Duplicate Rows Inspection Pipeline Verb (`-dups`, `df.dups()`, `pt.dups()`)**:
  - Filter datasets directly to rows that contain duplicate records, grouping matching duplicates together.
  - Bare `-dups`: filters to rows that have identical duplicates across all columns.
  - Subset `-dups "col1,col2"`: filters to rows sharing duplicate values on specified columns.
  - Strictly rejects singular `-dup` across CLI, REPL, and pipelines with clear guidance: `'-dup' is not supported; use '-dups' instead`.
  - Available across CLI (`-dups [cols]`), Python API (`df.dups(*cols)`, `pt.dups(df, *cols)`, `df.pt.dups(*cols)`), REPL (`-dups`, `dup_orders = orders -dups cust`), and Transpiler (exported scripts emit `.dups(...)`).
- **Parameterized REPL Pipeline Recipes (`def <name>[(<params>)] = <pipeline>`)**:
  - Define reusable transformation chains with custom parameters and default values: `def winsorize(col, min_val=0, max_val=1000) = -filter "$col >= $min_val" -mutate "$col = if_else($col > $max_val, $max_val, $col)"`.
  - Invoke parameterized recipes with positional, keyword, or default arguments via pipes (`q1 | winsorize(sales, 10)`, `q2 | winsorize(sales, max_val=500)`), bare invocations (`winsorize(sales, 10)`), or targeted execution (`q1 winsorize(sales, 10)`).
  - Parameter substitution supports `$param`, `${param}`, and `@param` tokens inside verb expressions.
  - Parameterized recipes transpile to typed, signature-matched Python functions on `export pipeline.py` (`def winsorize(df: pt.DataFrame, col, min_val=0, max_val=1000) -> pt.DataFrame:`).
  - Call sites transpile directly into Python calls with formatted argument literals (`q1_clean = winsorize(q1, 'sales', 10)`).
  - Full checkpoint snapshot persistence of parameter signatures across `checkpoint` and `restore`.

## [3.14.8] - 2026-11-16

### Standardized & Enhanced
- **Canonical Parentheses Syntax for Aggregations (`src/pytae/polars_engine.py`, `src/pytae/_parsing.py`)**:
  - Enforced "one and only one obvious way" for aggregation functions: `mean(col)`, `sum(col)`, `count()`, `count(col)`, `n_unique(col)` across `agg()` and `pivot()`.
  - Formally retired legacy colon syntax `col:func` (e.g. `body_mass_g:mean`, `sex:count`, `sales:sum`) with explicit, helpful `ValueError` messages directing users to canonical `func(col)`.
  - Standardized whole-table row counting on `count()` (or `n = count()`).
  - Multi-metric expressions support both individual functions `mean(Sales), sum(Sales)` and multi-function application `[mean, sum](Sales)`.
- **Canonical Column Negation in `select` (`src/pytae/select.py`)**:
  - Standardized column exclusion and range negation on `~col` and `~start:end` across CLI (`-select "~col"`), Python library (`df.select("~col")`), and pipeline transpilation.
  - Formally retired `!col` and `-col` negation with actionable error messages recommending `~col`.
- **TUI Browser & REPL Improvements (`src/pytae/tui/`)**:
  - Fixed TUI file browser viewport row calculation to avoid bottom line truncation and terminal overflow on small viewports.
  - Surface complete tracebacks and errors during REPL pipeline assignments instead of swallowing syntax issues.
  - Direct execution of `.sql` scripts in CLI without requiring `@` prefix.
- **Export & Windows Share Drive Hardening (`src/pytae/cli_run.py`)**:
  - Resolved path mangling on Windows UNC share drives and mapped network paths.
  - Restored full static type compliance under `mypy` for CLI runner routines.
- **Documentation & Notebook Refresh**:
  - Updated all reference guides, comparisons, CLI cheat sheets, benchmarks, and interactive tutorial notebooks to canonical `func(col)` and `~col` syntax.

## [3.14.7] - 2026-11-15

### Fixed & Enhanced
- **CLI & REPL Transpiler Improvements (`src/pytae/transpiler.py`, `src/pytae/repl.py`)**:
  - **Intermediate Pipeline Preservation**: Fixed bug where intermediate pipeline stages before `-o` (e.g. `data.csv -filter "x > 1" -o out.csv`) were omitted from transpiled Python code. All transformations are now chained cleanly into `df.to(...)`.
  - **In-Place Shorthand Assignments**: Supported in-place reassignment commands like `df = -filter "x > 1"`, generating idiomatic `df = df.filter("x > 1")` without falsely wrapping `-filter` as a non-existent file source in `pt.read()`.
  - **Full Argument Support for Pipelines**: Added keyword argument parsing and code generation for `-distinct` (`keep`, `subset`), `-dropna` (`how`, `subset`, `thresh`), and `-clean_columns` (`case`, `replace`, `drop_cols`).
  - **Fuzzy and Multi-Key Join Generation**: Added full parameter support for `-join` in code generation, correctly transpiling `fuzzy`, `score`, and composite join keys (`left_on`/`right_on` lists).
  - **`-concat` Pipeline Code Generation**: Added transpiler support for concatenation pipelines (`df.concat(...)`).
  - **Session Preloaded Table Export**: REPL session exports (`ctrl+c` / `export`) now automatically emit `pt.read(...)` statements for loaded tables tracked in `table_sources`, and cleanly alias `df` to avoid runtime `NameError`s.

### Added & Validated
- **Comprehensive Pandas Parity & Pytae Contract Test Suite (`tests/test_pandas_parity_and_contracts.py`)**:
  - Implemented comprehensive test coverage comparing Pytae against core Pandas idioms across filtering, grouping, aggregation, window functions, and pivoting.
  - Enforced and validated Pytae core contracts: Arrow `null` missing value normalization across inputs, clean Excel exports without `Unnamed: 0` index, single canonical verbs (`.to()`, `.fillna()`), `starts_with`/`ends_with` snake_case naming, and strict boolean negation with `not`.

## [3.14.6] - 2026-11-14

### Added & Standardized
- **Native Rolling Window Functions in `mutate()` (`src/pytae/polars_engine.py`)**:
  - Implemented vectorized moving window calculations: `rolling_mean`, `rolling_sum`, `rolling_std`, `rolling_var`, `rolling_min`, `rolling_max`, `rolling_median` along with their short aliases (`roll_mean`, `roll_sum`, etc.).
  - Supported both functional invocation `rolling_mean(col, window_size)` and method invocation `col.rolling_mean(window_size)`.
  - Added support for `min_periods` (with seamless dynamic fallback to Polars 2.0 `min_samples`), `center=True`, and group partitioning via `-by` / `.over(by)`.
- **Remote Cloud & HTTP File Ingestion (`src/pytae/readers.py`)**:
  - Direct ingestion across `pt.read()`, `pt.scan()`, and CLI for web URLs (`http://`, `https://`), Hugging Face Hub (`hf://`), and cloud object storage (`s3://`, `gs://`, `gcs://`).
  - Added HTTP/HTTPS streaming reader with in-memory buffer to support servers without HTTP byte-range support (such as GitHub raw endpoints).
  - Added direct `sample:<name>` URI resolution in Python `pt.read("sample:penguins")` matching CLI conventions.
- **Stratified & Group-Aware Sampling (`src/pytae/dataframe.py`, `src/pytae/cli_pipeline.py`, `src/pytae/cli_run.py`, `src/pytae/cli.py`)**:
  - Added stratified sampling across groups in Python via `df.by("species").sample(2, seed=42)` and `df.by("species").sample(prop=0.1, seed=42)`.
  - Added CLI group-aware sampling via `pytae data.parquet -by species -sample 2` and proportion sampling via `-sample 10%`.
  - Added `prop` parameter to `DataFrame.sample` and `GroupedDataFrame.sample`.
- **Key-Aware Fuzzy Joining (`src/pytae/polars_engine.py`, `src/pytae/dataframe.py`, `src/pytae/cli_parsing.py`, `src/pytae/cli_run.py`)**:
  - Added fuzzy string joining with configurable threshold: `df1.join(df2, on="company", fuzzy=0.85)`.
  - High performance via distinct-key matching ($N_{\text{unique}} \times M_{\text{unique}}$) with length pre-filtering, avoiding Cartesian row explosion.
  - Optional confidence score column tracking: `score="col_name"` (CLI `score=col_name`) recording the similarity score (`0.0`–`1.0`) with `null` for unmatched rows.
- **Repository Streamlining & Standalone Binary Retirement**:
  - Retired PyInstaller binary packaging scripts (`scripts/build_binary.py`) and automated GitHub Actions workflow (`.github/workflows/build_binaries.yml`) in favor of fast, modern, zero-config distribution via `uvx pytae` and `pipx install pytae`.
  - Removed binary `reference/pytae_docs.db` from repository tracking; the SQLite FTS5 documentation search index is now generated dynamically on demand into `~/.cache/pytae/pytae_docs.db` on first use.
- **Unified Missing Value Architecture & Hard Deprecation of `NaN` / `nans` (`src/pytae/dataframe.py`, `src/pytae/polars_engine.py`, `src/pytae/_parsing.py`, `src/pytae/cli_parsing.py`)**:
  - Normalized all missing values and IEEE 754 floating-point `NaN`s (`np.nan`, `float('nan')`) to Arrow `null` uniformly across all ingestion paths (Parquet, CSV, Excel, Python dicts, eager and lazy frames).
  - Added pre-normalization of missing values in dictionary ingestion (`_normalize_dict_nans`), enabling mixed integer lists (e.g. `[1, np.nan, 3]`) to natively construct as `Int64` with null without throwing Polars type errors.
  - Dynamically derived float columns in `mutate()` automatically normalize non-finite values (e.g. `0.0 / 0.0`, `sqrt(-1)`) to `null`, completely eliminating the Polars IEEE-754 `NaN > all numbers` ordering trap.
  - Hard-deprecated `nans`, `drop_nans`, and `fill_nans` in `dropna()` and `fillna()` with clear `ValueError` and `SystemExit` messages pointing users to standard `dropna()` and `fillna()`.
  - Retired `.fill_nan()` and `.fill_null()` methods on `DataFrame` and `GroupedDataFrame` in favor of canonical `.fillna()`.
  - Retired `.is_nan()`, `.is_not_nan()`, and `{col: is_nan()}` filter tokens in favor of canonical `.is_null()` and `.is_not_null()`.
- **Destination Verb Unification on `.to()` & Retirement of `.write()` (`src/pytae/dataframe.py`, `src/pytae/readers.py`, `src/pytae/accessor.py`)**:
  - Standardized on **`df.to()`** and **`pt.to()`** as the single canonical destination verb for all exports (file sinks, clipboard, and in-memory formats), establishing 1:1 symmetry with the CLI and REPL **`-o`** flag.
  - Retired `.write()` across `DataFrame`, `GroupedDataFrame`, `accessor.pt`, and `pt.write()` with clear `ValueError` diagnostics redirecting users to `.to()`.
- **Excel I/O & Multi-Sheet Workbooks (`.xlsx`, `.xls`) (`src/pytae/readers.py`, `src/pytae/dataframe.py`)**:
  - Added first-class Excel ingestion delegating to `pd.read_excel()` wrapped into `pytae.DataFrame`, automatically normalizing missing cells and `NaN` to `null`.
  - Enforced `index=False` by default on all Excel exports (`df.to("report.xlsx")`), preventing unwanted `Unnamed: 0` columns in generated spreadsheets.
  - Rendered all missing values as native clean blank spreadsheet cells rather than `#NUM!` errors or `NaN` strings.
  - Added multi-sheet Excel export from dictionaries via `pt.to({"Sheet1": df1, "Sheet2": df2}, "report.xlsx")`.
  - Maintained full interoperability with `pd.ExcelWriter` context managers for multi-stage workbook generation.
- **Naming Standardizations Across All Interfaces**:
  - Standardized on snake_case `starts_with` and `ends_with` across `select`, `filter`, `mutate`, and the CLI. Retired legacy `startswith` and `endswith` with actionable `ValueError` and `SystemExit` messages pointing to canonical syntax.
  - Standardized on `not` as the single unary boolean negation operator in `filter()` expressions (matching `and` and `or`). Retired `~` and `!` in filter predicates with helpful errors guiding users to `not`.
  - Enforced `count()` as the canonical row counting function and `count(col)` as non-null column counting in expressions. Retired legacy `n()` and bare `n` identifier row counting in expressions (`mutate`), eliminating column collision and shadowing bugs.
- **Filter Expression Enhancements (`src/pytae/_parsing.py`, `src/pytae/polars_engine.py`)**:
  - Added support for bare boolean columns in `filter()` (e.g. `df.filter("is_active")`, `df.filter("not is_active and in_stock")`).
  - Added support for chained comparisons in filter AST (e.g. `df.filter("0 < y < 10")`, `df.filter("0 <= y <= 5")`).
  - Added evaluation of left-hand side arithmetic expressions in filter predicates (e.g. `df.filter("x * 2 > 4")`, `df.filter("x % 2 == 0")`).
  - Supported unprefixed string methods on column references (e.g. `s.starts_with('ap')`, `s.contains('an')`) alongside `.str` accessors.
- **Math and Cumulative Mutations (`src/pytae/polars_engine.py`)**:
  - Fixed integer base exponentiation with negative powers (e.g. `y ** -1`, `2 ** y`) by automatically casting base and exponent to `pl.Float64`, preventing Polars unsigned integer conversion panics.
  - Added native vectorized Polars execution for cumulative transforms in `mutate()`: `cumsum`, `cum_sum`, `cummax`, `cum_max`, `cummin`, `cum_min`, `cumprod`, and `cum_prod`.

### Fixed
- **`DataFrame.dropna()` & `DataFrame.fillna()` String Splitting and KeyError Validation (`src/pytae/dataframe.py`, `src/pytae/polars_engine.py`)**:
  - Fixed bug where passing a string column name to `subset` (e.g. `df.dropna(subset="sex")` or `df.fillna(0, subset="sex")`) unpacked the string character-by-character into `['s', 'e', 'x']`.
  - Added support for comma-separated string specifications (e.g. `df.dropna("sex, island")` and `df.dropna(subset="sex, island")`).
  - `dropna_polars()` and `DataFrame.dropna()` now validate column existence against the DataFrame schema and raise a clean `KeyError` with missing column names rather than silently ignoring unknown columns.
- **`GroupedDataFrame` Grouping Preservation on Data Cleaning & Renaming (`src/pytae/dataframe.py`)**:
  - `GroupedDataFrame.dropna()` and `fillna()` now return a `GroupedDataFrame` preserving active grouping keys, preventing chained aggregations (`.agg(...)`) from collapsing into an ungrouped grand total.
  - `GroupedDataFrame.rename()` now updates active grouping keys and returns a `GroupedDataFrame`.
  - Implemented `GroupedDataFrame.__getitem__` to support column slicing and indexing.
- **Hard Removal of `GroupedDataFrame.to_pandas()` (`src/pytae/dataframe.py`, `src/pytae/accessor.py`)**:
  - Calling `.to_pandas()` on `GroupedDataFrame` now raises an explicit `AttributeError` redirecting to `df.to('pandas')`, eliminating the `AttributeError: 'LazyFrame' object has no attribute 'to_pandas'` crash on lazy frames.
  - Standardized `.to('pandas')` conversion across eager and lazy `GroupedDataFrame` objects.
- **`pt.diff()` Path & String Support (`src/pytae/__init__.py`, `src/pytae/cli_run.py`)**:
  - Fixed `pt.diff(left, right)` when `left` is a `str` or `pathlib.Path` file path so datasets are loaded via `read()` rather than constructing a 1-column single-character DataFrame or crashing with `TypeError`.
- **REPL Python Pipeline Transpilation (`src/pytae/repl.py`)**:
  - Updated `_transpile_pipeline_tokens_to_python()` to generate `.to(...)` instead of the non-existent `.save(...)` method.
  - Transpiles `-sort` and `-arrange` to Pytae's `.arrange(...)`.
  - Added support for transpiling `-by`, `-agg`, `-clean_columns`, `-rename`, and `-count` into fluent Python method calls.
- **JSON & Excel Output in `write_dataframe()` & CLI `-o` (`src/pytae/readers.py`)**:
  - Added `.json`, `.xlsx`, and `.xls` to `_WRITABLE_SUFFIXES` and implemented serialization branches in `write_dataframe()`.
  - Enables exporting to `.json` and `.xlsx` directly via CLI (e.g. `pytae data.parquet -o out.json` and `pytae data.parquet -o out.xlsx`).
- **CLI `-dropna` Scoping (`src/pytae/cli_run.py`)**:
  - Decoupled `args.dropna` from `-pivot` and `-plot` so top-level row filtering flags do not accidentally inject column string arguments into pivot or plot keyword options.
- **Escaped Quotes in Tokenizer (`src/pytae/_text.py`)**:
  - Handled backslash-escaped quotes (`\'` and `\"`) so escaped quotes inside string literals do not prematurely terminate quoted string tokens.
- **Accessor Deprecation Warnings (`src/pytae/accessor.py`)**:
  - Removed override in `PandasPtAccessor.to_clip()` so it inherits `_BasePtAccessor.to_clip()` and emits a consistent `DeprecationWarning`.

## [3.14.5] - 2026-11-13

### Added
- **Interactive Terminal Data Grid Browser (`-browse`) (`src/pytae/tui_browser.py`, `src/pytae/repl.py`, `src/pytae/cli.py`)**:
  - Full-screen alternate-screen buffer TUI data grid browser for both REPL (`pytae> -browse`) and CLI (`pytae data.parquet -browse`).
  - Features sticky row index and column header pins, horizontal and vertical scrolling with arrow keys and vi keys (`h`/`j`/`k`/`l`, `g`/`G`, `Ctrl-U`/`Ctrl-D`), dynamic terminal resizing (`SIGWINCH`), live column sorting (`s` to cycle ASC/DESC/None), and an in-grid help modal (`?`).
  - Safely falls back to formatted text output when stdout is non-interactive or redirected.
- **Direct Database & Cloud Ingestion URIs (`sqlite://`, `duckdb://`, `s3://`, `gcs://`) (`src/pytae/readers.py`, `src/pytae/repl.py`, `src/pytae/cli.py`, `src/pytae/cli_parsing.py`, `src/pytae/cli_run.py`)**:
  - Native connection string ingestion syntax in both REPL (`orders = sqlite://app.db:orders`, `cust = duckdb://analytics.duckdb:customers`, `lake = scan s3://bucket/data.parquet`) and CLI (`pytae sqlite://app.db:orders -head`).
  - SQLite ingestion powered by standard library `sqlite3` without extra driver dependencies; DuckDB ingestion powered by zero-copy Apache Arrow buffers.
  - Supports custom SQL queries via URI (e.g. `sqlite://app.db:SELECT id, amount FROM orders WHERE amount > 50`).
  - Native lazy pushdown scanning via `scan` (`orders = scan sqlite://app.db:orders`, `lake = scan s3://...`).
  - Cross-database relational joins on CLI (e.g. `pytae o=sqlite://app.db:orders c=duckdb://analytics.duckdb:customers -join right=c,on=customer_id:cust_id -head`).
- **Contextual SQL & Python Autocompletion in REPL (`src/pytae/repl.py`)**:
  - Contextual Tab autocompletion inside `sql { ... }` blocks (completing SQL keywords, loaded table names, column names, and table-qualified columns `tbl.col`).
  - Contextual Tab autocompletion inside `py { ... }` blocks (completing environment variables, attribute/methods like `df.head()`, library symbols like `pl.col()`, builtins, and keywords).
  - Clean in-place Tab candidate preview redraw directly below the prompt without repeating prompt rows or polluting terminal scrollback.
  - Pruned retired/unadvertised flag completions (`-pivot_longer`, `-pivot_wider`, `-unpivot`, `-group_by`, `-summarize`, `-slice`, `-where`, `-sort`) in favor of canonical verbs (`-long`, `-wide`, `-agg`, `-diff`, `-assert`, `-explode`).
- **Trailing Expression Auto-Display in Multiline `py { ... }` Blocks (`src/pytae/repl.py`)**:
  - AST-split execution in multi-line `py { ... }` blocks automatically evaluates and displays the return value of any trailing expression (e.g. `df.head()`, `df.describe()`, or calculations) in IPython/Jupyter style, while still updating persistent session tables when mutations occur.

## [3.14.4] - 2026-11-12

### Changed
- **Removed Deprecated `use` Alias (`src/pytae/repl.py`, `src/pytae/_highlight.py`, docs)**:
  - Removed the legacy `use <name>` alias in favor of `switch <name>`, returning a clear deprecation/removal hint redirecting to `switch <name>`.

### Fixed
- **Reproducible `py { ... }` Block Export & Import Deduplication (`src/pytae/repl.py`)**:
  - Replaced the literal `.to_pytae(` substring check in `_is_replayable_entry_static` with AST inspection so `py { ... }` blocks that directly assign/register Pytae DataFrames (e.g., `k = df.head(10)`) or define persistent imports, functions, or classes are included in `exit -s` and `export script` (`.py` and `.pt`), while pure inspection expressions (`py { print(df.shape) }`) stay omitted.
  - Persistent imports, helper functions, and classes added to `self._py_env` are now recorded in session history even when no table is registered in the same block.
  - Automatically registers top-level variables assigned inside `py` blocks for downstream `sql { ... }` script export resolution.
  - Deduplicates pre-loaded script header imports (`import pandas as pd`, `import polars as pl`, `import pytae as pt`) and repeated top-level imports across `py { ... }` blocks in exported `.py` scripts.
- **REPL Tab Completion Scope (`src/pytae/repl.py`)**:
  - Fixed trailing-space Tab completion after non-pipeline commands such as `switch <name> ` so it no longer suggests active table column names.

## [3.14.3] - 2026-11-11

### Added
- **Pre-Loaded `pd` & Session-Wide Persistent Imports (`src/pytae/repl.py`, `docs/repl/sql_python_interop.md`)**:
  - `pd` (Pandas) is now pre-loaded into the Python execution scope alongside `pl` (Polars), `pt` (Pytae), and `DataFrame`. You can use `pd.Series(...)` and Pandas utilities directly without `import pandas as pd`.
  - Modules imported via `import ...` or `from ... import ...` and custom functions/classes defined inside any `py { ... }` block persist across blocks throughout the entire REPL session until `exit`.
  - Helper functions retain full access to their imported module dependencies in subsequent blocks.
  - Ephemeral scratch data (NumPy arrays, lists, dicts, numbers, strings, intermediate DataFrames) continues to be purged between blocks to prevent RAM bloat.
  - Modules and functions can be explicitly removed with `del <name>` within a `py { ... }` block.
- **Strict `sql { ... }` Block Syntax & Non-Destructive Preview in REPL (`src/pytae/repl.py`, `src/pytae/__init__.py`)**:
  - Replaced `-sql "..."` in the REPL with symmetric, bracket-matched `sql { ... }` and `<var> = sql { ... }` syntax (CLI `-sql "..."` with `FROM data` / aliased tables remains unchanged).
  - Bare `sql { ... }` now executes non-destructively and prints a formatted table preview (like `-head`) without mutating the active DataFrame; `<var> = sql { ... }` assigns results into a named workbench table.
  - Strict brace enforcement redirects `-sql` and unbraced `sql ...` in the REPL with clear usage errors.
  - Extended `pt.sql(df_or_frames, query)` to accept a `dict` of named tables (`pt.sql({"c": c, "o": o}, ...)`) and fixed `.py` script export compilation for single- and multi-table SQL queries.
- **Live REPL Syntax Highlighting & Color Themes (`src/pytae/_highlight.py`, `src/pytae/repl.py`)**:
  - Zero-dependency, context-aware ANSI syntax highlighting across Pytae DSL, `sql { ... }` blocks, `py { ... }` blocks, live table names, `@variables`, and prompts.
  - Curated 256-color/ANSI themes (`default`, `monokai`, `dracula`, `nord`, `light`, `minimal`) selectable via `set theme = <name>`, with live sample previews (`set theme`) and persistence (`set save`).
  - Toggleable via `set syntax_highlight = on|off`, and automatically respects `NO_COLOR`, `TERM=dumb`, and Windows VT100 mode.

### Fixed
- **macOS / Unix Arrow Keys Printing `[A` (`src/pytae/repl.py`)**:
  - Replaced buffered `sys.stdin.read(1)` in `_console_input` with unbuffered `os.read(fd, 1)` + incremental UTF-8 decoding and `select.select([fd], ...)`, and switched `tty.setcbreak` to `termios.TCSADRAIN` so multi-byte escape sequences (`\x1b[A`, `\x1b[B`, etc.) are never split across Python's user-space buffer.

## [3.14.2] - 2026-11-11

### Added
- **Strict `py { ... }` Block Execution (`src/pytae/repl.py`, `docs/repl/sql_python_interop.md`)**:
  - Replaced the modal `in_py_block` state machine with unambiguous, bracket-matched `py { ... }` syntax.
  - Multi-line Python blocks can contain arbitrary blank lines and nested functions/loops without triggering accidental early execution.
  - Automatic indentation: pressing <kbd>Enter</kbd> inside a `py {` block indents code by 4 spaces (and +4 after `:` lines).
  - Common leading indentation is automatically stripped with `textwrap.dedent`.
  - Closing the block with `}` on its own line immediately completes and runs the block.
  - Bare `py` or unbraced expressions output a helpful error: `pytae error: Python commands must be enclosed in braces: py { ... }`.
  - Python stdout (`print(...)`) is cleanly captured and displayed alongside expression evaluations.
  - Standalone script exports (`export script pipeline.py`) strip `{ ... }` wrappers and output clean, idiomatic Python code.

### Fixed
- **Terminal Key Handling on macOS / Unix (`src/pytae/repl.py`)**:
  - Fixed an issue where the Return key on macOS/Linux terminals (`\n` under `cbreak` mode with default `ICRNL`) was erroneously mapped to `shift_enter`, causing unexpected trailing backslashes (`\`) to appear on every newline and trapping the REPL in an infinite input continuation loop.

## [3.14.1] - 2026-11-10

### Added
- **Universal `@` Rule for Session Variables (`src/pytae/repl.py`, `docs/repl/variables_config.md`)**:
  - Established the Universal `@` model: `@name = <value>` declares a session variable across all types (scalars, strings, paths, lists, dicts), while `name = <value>` declares an in-memory table.
  - Full support for assigning arbitrary paths, globs, UNC network shares, and Windows paths to variables (`@path = r"Z:\...\*.parquet"`).
  - Native Python raw string literal support (`r"..."` / `r'...'`) to prevent Windows backslash escaping errors.
  - Direct ingestion and lazy scanning from path variables: `df = @path`, `df = scan @path`, `load @path`, and `scan @path`.
  - Silent variable assignment on success (matching Python/IPython/Bash), eliminating noisy terminal clutter.
- **REPL Python (`py`) Block Upgrades (`src/pytae/repl.py`)**:
  - Soft-tab indentation: pressing <kbd>Tab</kbd> at the start of a line or with no completion matches inserts 4 spaces instead of being discarded.
  - Automatic indentation: pressing <kbd>Enter</kbd> after lines ending in `:` automatically indents the next prompt line by 4 spaces.
  - Clean double-<kbd>Enter</kbd> exit from multi-line `py` block mode.
  - Automatic fallback to `pl.concat(..., how="diagonal_relaxed")` in `GlobReader` when partitioned parquet files exhibit schema drift.
- **Universal I/O & Universal Export Standardization (`src/pytae/dataframe.py`, `src/pytae/readers.py`)**:
  - `pt.read()` and `pt.scan()` natively accept multi-file lists and glob strings (`pt.read(["a.parquet", "b.parquet"])`, `pt.read("data/*.parquet")`).
  - Unified export via `df.to(...)`: deprecated format-specific `.to_pandas()`, `.to_polars()`, `.to_clip()`, and `.to_pytae()` in favor of `df.to("pandas")`, `df.to("polars")`, `df.to("clip")`, `df.to("pytae")`.
  - Added new in-memory export targets: `df.to("records")`, `df.to("dict")`, `df.to("arrow")`, `df.to("numpy")`.
  - Added Hive-partitioned lake export: `df.to("lake", partition_by=["region", "year"])`.
- **CLI Shell Tab-Completion Generator (`src/pytae/completion.py`, `src/pytae/cli.py`)**:
  - Added `pytae --install-completion` and `pytae --completion [shell]` generating native completion scripts for Zsh, Bash, and Fish with dynamic flag, command, and file completion.
- **Cross-Platform Path Normalization Across All Shells & OSs (`src/pytae/repl.py`, `src/pytae/cli_parsing.py`)**:
  - Full support and automatic normalization for Windows drive paths, UNC network shares, Git Bash (`/c/...` & `//c/...`), WSL (`/mnt/c/...`), and Cygwin.

### Fixed
- **REPL Dead Assignment Pruning (`src/pytae/repl.py`)**:
  - Overwritten temporary variables in session history are automatically pruned during script export (`export session.py`).

## [3.14.0] - 2026-11-09

### Added
- **Interactive REPL Multiline Editing & Line Continuations (`src/pytae/repl.py`)**:
  - Full multiline command drafting and navigation support inside the interactive REPL shell.
  - Backslash (`\`) line continuations: pressing <kbd>Enter</kbd> or <kbd>Shift+Enter</kbd> after a backslash smoothly breaks long command chains into continuation prompts (`... `).
  - Inline continuation collapsing: inline backslashes (e.g. `-s species \ -s island`) are seamlessly collapsed upon execution and recorded as clean, unified single-line commands in session history.
  - Full multiline cursor navigation: <kbd>↑</kbd> and <kbd>↓</kbd> navigate across lines within the multi-line input buffer before cycling through history items.
- **Git Bash, MSYS2 & Windows Path Normalization (`src/pytae/cli_parsing.py`, `src/pytae/repl.py`)**:
  - Full support for Git Bash / MSYS2 drive mounts (`/c/path/...`, `//c/path/...`), WSL mounts (`/mnt/c/...`), and Cygwin (`/cygdrive/c/...`) across both CLI invocations and REPL table assignments (`df = /c/...`).
  - Handles both quoted and unquoted Git Bash paths with automatic translation to standard Windows drive paths (`C:/...`).
  - Added robust validation: nonexistent file paths report clear diagnostics instead of inadvertently creating session string variables.

### Fixed
- **REPL Documentation Navigation Links (`docs/repl/README.md`)**:
  - Fixed relative links in the REPL topic overview to correctly route to `checkpoints_history_replay.md`.

## [3.13.9] - 2026-11-08

### Changed & Reorganized
- **Simplified & Unified Documentation Architecture**:
  - Reorganized all documentation into a clean, shallow, intuitive folder structure with zero loss of recipes, code examples, or details:
    - `docs/guides/`: 19 comprehensive feature and CLI guides (`filter.md`, `mutate.md`, `agg.md`, etc.).
    - `docs/repl/`: 6 dedicated REPL subsystem and memory management manuals.
    - `docs/comparisons/`: 3 in-depth migration guides and Rosetta Stones for Pandas, dplyr, and SAS.
    - `docs/notebooks/`: Executable companion Jupyter notebooks for Python API verbs and plotting.
  - Updated SQLite FTS5 search indexer (`src/pytae/doc_search.py`) to index `docs/guides/` with fallback support.
  - Updated reference compilers (`scripts/generate_reference.py`) and regenerated `pytae_copilot_reference.txt`, `pytae_copilot_instructions.txt`, and `pytae_docs.db`.
  - Harmonized all cross-document relative links and master guide navigation across `docs/pytae.md`, `docs/cli_cheatsheet.md`, and `readme.md`.

## [3.13.8] - 2026-11-08

### Fixed
- **PyPI Documentation Link Resolution (`readme.md`)**:
  - Replaced relative documentation paths in `readme.md` with fully-qualified GitHub repository URLs (`https://github.com/maddytae/pytae/blob/master/...` and `tree/master/...`), resolving 404 dead links when rendered on PyPI project pages (`https://pypi.org/project/pytae/`).

## [3.13.7] - 2026-11-08

### Changed & Enforced
- **Canonical Script Execution Boundaries & Python Script Interception (`src/pytae/cli.py`)**:
  - Enforced "one and only one obvious way" for script execution: executing Python scripts via `pytae script.py` or `pytae -i script.py` is actively intercepted and halted with a clear diagnostic directing users to standard `python script.py` (headless) or `python -i script.py` (interactive Python REPL).
  - Clarified that `pytae pipeline.pt` (headless) and `pytae -i pipeline.pt` (replay and stay inside interactive REPL) are the exclusive mechanisms for native Pytae pipeline scripts.
- **Simplified In-Session Script Export (`src/pytae/repl.py`)**:
  - Canonicalized `export <path.pt|path.py> [-relative]` inside the REPL shell, removing the redundant `script` keyword (`export script <path>`) while preserving it as a backward-compatible alias.
  - Added optional `-relative` flag to `exit -s [path] [-relative]` for emitting portable relative dataset paths.

### Added
- **Flight Recorder CLI History Conversion (`pytae -export`)**:
  - Added CLI command `pytae -export <history.txt> -o <target.pt|target.py> [-relative]` to convert raw interactive flight recorder session logs into clean, reproducible `.pt` or `.py` scripts post-hoc.
- **Automated Regression Test Coverage (`tests/test_repl.py`)**:
  - Added test coverage for bare `export <path>` syntax, `-relative` path generation, Python script execution redirection diagnostics, and flight recorder CLI history exports.

### Documentation & Reference
- **Comprehensive Documentation Restructuring**:
  - Reorganized `readme.md`, `docs/pytae.md`, and `docs/cli_cheatsheet.md` to prioritize Python SDK, CLI pipelines, and REPL workflows with zero loss of recipes.
  - Fixed relative documentation links across `docs/comparisons_with_other_tools/` and `docs/benchmarks/`.
  - Updated detailed documentation in `docs/detailed_docs/repl/checkpoints_sessions.md` and `docs/detailed_docs/repl/memory_history_replay.md`.
  - Untracked workspace-specific configuration (`GEMINI.md`) from Git tracking.
  - Regenerated all reference databases and instructions (`reference/pytae_copilot_reference.txt`, `reference/pytae_copilot_instructions.txt`, `reference/pytae_docs.db`).

## [3.13.6] - 2026-11-07

### Fixed
- **Hermetic REPL Test Isolation (`tests/conftest.py`)**:
  - Added an autouse fixture isolating `PYTAE_HOME` to a pytest temporary directory, preventing test contamination from local developer configuration (`~/.pytae/config.json`) and eliminating accidental creation of `~/.pytae/` during automated test runs.
- **Runtime `NameError` in `get_sessions_dir()` (`src/pytae/repl.py`)**:
  - Restored `_CONFIGURED_SESSIONS_DIR: Path | None = None` at module level, resolving an unhandled `NameError: name '_CONFIGURED_SESSIONS_DIR' is not defined` when calling `get_sessions_dir()` directly.
- **Git Bash Path Normalization on Script Export**:
  - Fixed path resolution in `_export_session_history` (`exit -s <path>`) on Windows Git Bash environments via `normalize_git_bash_path`.

### Added
- **Interactive `set save` REPL Command**:
  - Added support for `set save` inside the REPL shell, enabling users to persist active display preferences (`max_rows`, `max_cols`, `float_precision`, `comma`) to `~/.pytae/config.json` for subsequent interactive sessions.

### Streamlined & Removed
- **Pruned Dead Disk Session Code**:
  - Removed uncalled legacy utilities from `src/pytae/repl.py`: `_safe_rmtree`, `_safe_table_filename`, and `_safe_ipc_filename`.
  - Removed unreachable `if getattr(args, "session", None)` branch from `src/pytae/cli.py`.
  - Unified `_export_session_history` logic with `_export_script`.
  - Updated `src/pytae/cli_help.py` and `src/pytae/cheatsheet.py` to remove references to retired disk session commands (`set load_session`, `set new_session`, `set save_session`, `checkpoint_format`).

## [3.13.5] - 2026-11-06

### Fixed
- **Grouped Sorting Respects Descending Order (`GroupedDataFrame.arrange`)**:
  - Extracted directional sort flags for `self._by` keys so `df.by('species').arrange('species desc')` faithfully sorts group columns descending instead of hardcoding ascending order.
- **Grouped Count Multi-Column Support (`GroupedDataFrame.count`)**:
  - Added `*cols` parameter to `GroupedDataFrame.count` so `df.by('species').count('island')` counts across both grouping and additional columns, eliminating the signature mismatch that previously bound column strings to truthy `sort=True`.
- **Grouped Projection Key Desynchronization**:
  - `GroupedDataFrame.__getattr__` now validates that all `self._by` columns remain in the resulting DataFrame. Operations projecting away group keys (such as `df.by('species').select('val')`) cleanly return flat DataFrames instead of returning broken GroupedDataFrames that fail on subsequent verbs.
- **Multi-Column Struct Tie-Breaking Validation (`with_ties=True`)**:
  - Added validation raising a clear `ValueError` when `with_ties=True` is combined with multiple sort columns having conflicting ascending/descending directions.
- **CLI Flag Strictness (`pytae -h`)**:
  - Removed `--ready` and `--verbose` from parser argument registration and `_CLI_FLAGS` to ensure 100% single-hyphen consistency across help output (`-ready`, `-v`, `-verbose`) and runtime argument parsing.
- **Suppress Non-Interactive Canvas Warnings in `Plotter.show()`**:
  - Guarded `plt.show()` against non-interactive Matplotlib backends (`agg`, `pdf`, `svg`, `cairo`), preventing `FigureCanvasAgg is non-interactive` warnings in headless test environments.

### Added
- **MCP Server Unit Tests (`tests/test_mcp_server.py`)**:
  - Added automated test coverage for the stdio Model Context Protocol (MCP) JSON-RPC 2.0 server (`initialize`, `ping`, `tools/list`, and `tools/call`).
- **Comprehensive Audit Test Suite (`tests/test_audit_v3135_fixes.py`)**:
  - Added dedicated unit tests covering grouped arrange descending keys, multi-column grouped count, projection safety, CLI flag registration, and tie-breaking validations.

### Documentation
- **Architecture & Plotting Documentation**:
  - Updated `docs/pytae.md` to document Pytae's native `Plotter` engine (`pytae.plotting.Plotter`), Seaborn integration, multi-panel facet grids, and mosaic layouts.
  - Clarified that `df.query()` is retired in Pytae in favor of `df.filter()`.
  - Added documentation for static DSL syntax verification (`pytae -check`), full-text search (`pytae -doc`), and persistent session management (`pytae -sessions`) in `docs/cli_cheatsheet.md` and `docs/detailed_docs/cli/other_utilities.md`.

## [3.13.4] - 2026-11-03

### Fixed
- **Cross-Platform Path Normalization on Python 3.11**:
  - Replaced eager `pathlib.Path` instantiation in `normalize_git_bash_path` with `os.path.exists()` and `os.path.splitext()` to prevent `NotImplementedError: cannot instantiate 'WindowsPath' on your system` when testing or simulating Windows environments on Linux/POSIX hosts in Python 3.11.
  - Added explicit `_force_nt=True` keyword support across `parse_input_target` and `_normalize_source`.

## [3.13.3] - 2026-11-03

### Fixed
- **Preserve In-Memory Workbench Tables across Session Creation (`set new_session`)**:
  - `set new_session = <name>` now retains loaded tables (`self.tables`, `self.current_df`) in active memory instead of aggressively wiping RAM.
  - Starting a new session creates a fresh, isolated checkpoint lineage in the session directory while allowing the user to immediately checkpoint active datasets without reloading them.
  - Displays workbench table status in confirmation output (e.g. `Started new session 'chamiya' at '...' (1 tables active in workbench)`).

### Changed
- **Unified Path-First Session Architecture**:
  - Eliminated the hidden global `~/.pytae/sessions/` directory entirely.
  - Sessions now default to the user's project working directory (`./<session_name>`), or any explicit path provided (`set new_session = <path>`, `set load_session = <path>`, `set save_session = <path>`).
  - Simplified session model to standard directories containing `session.json`, `checkpoints/`, and `.pytae_session` marker file.
- **Migrate User Directory Replay Scripts to `~/.pytae/code/` and Adopt `save_code`**:
  - Renamed user directory `~/.pytae/commands/` to `~/.pytae/code/` to better reflect clean, reproducible Python and pipeline code generation.
  - Adopted `save_code` as the primary setting name (e.g. `set save_code = pipeline.txt`), with full backward-compatibility for `save_commands` and `save_command`.
- **Strict `status session [-v]` Subcommand Convention**:
  - Unified REPL diagnostic inspection under bare category subcommands (`status session [-v]`, `status table [name] [-v]`, `status tables [-v]`, `status checkpoint [name]`, `status checkpoints [-v]`).
  - Rejects leading-hyphen subcommands (e.g. `status -session`) with clear guidance directing users to `status session`.
  - Bare `status` presents an organized category menu.

### Documentation
- Synchronized CLI cheatsheet (`docs/cli_cheatsheet.md`), interactive REPL guide (`docs/repl.md`), binary distribution guide (`docs/binary_distribution.md`), and reference artifacts (`reference/pytae_copilot_reference.txt`, `reference/pytae_copilot_instructions.txt`, `.github/copilot-instructions.md`, `pytae_docs.db`).

## [3.13.2] - 2026-11-03

### Removed
- **Retired Bare `diff` in REPL in Favor of Uniform `-diff`**:
  - Added `diff` to `_BARE_PIPELINE_VERBS`, strictly enforcing `-diff` (e.g. `-diff df1 df2 on=id` or `df1 -diff df2 on=id`) to maintain 100% syntactic uniformity where all dataset inspection and transformation operations use a leading single hyphen.
  - Bare `diff` is rejected with standard educational guidance pointing to `-diff`.
- **REPL Settings Pruning (`set null_repr`, `timing`, `color`, `echo`)**:
  - Removed `null_repr`, `timing`, `color`, and `echo` from REPL `set` configuration to eliminate visual clutter, reduce cognitive overhead, and focus the interactive settings surface strictly on session state, storage, and core tabular display.
- **VS Code Extension (`extensions/vscode-pytae`)**:
  - Removed the standalone VS Code extension, themes, and syntaxes to streamline repository maintenance and focus exclusively on the core Python package, CLI, REPL, and MCP integrations.
  - Updated release and contribution protocols accordingly.

### Fixed
- **Prevent Unhandled `SystemExit` from Aborting Interactive REPL on Validation / Syntax Errors**:
  - Intercepted `SystemExit` across pipeline argument parsing, specification extraction (`parse_scatter_spec`, `parse_bar_spec`, `parse_filter`, `parse_rename`, etc.), and CLI execution (`_process_path`, `_run_viz_op`).
  - Caught `(Exception, SystemExit)` in `PytaeRepl._run_pipeline_on_df`, `execute_line`, and the REPL interactive loop (`run()`).
  - Previously, Python's `except Exception:` missed `SystemExit` (which inherits from `BaseException`), causing invalid arguments (such as `-scatter "age,fare"`) to terminate the Python process and return to the host OS shell.
  - The REPL now cleanly prints the validation or syntax guidance message and remains active at the prompt.
- **Prevent Infinite Recursion in Pipeline Frame Resolution (`cli_pipeline.py`)**:
  - Replaced circular fallbacks between `polars_frame()` and `dataframe()` when Polars collection or column resolution fails, ensuring errors re-raise cleanly without recursion depth exhaustion.
- **Exclude Transient Clipboard Exports (`-o clip`) from Replay Scripts (`~/.pytae/commands/`)**:
  - Tightened `_is_replayable_entry` to inspect `-o` target arguments and ignore transient clipboard copies (`-o clip`, `-o clipboard`, and preview pipelines ending in `-head ... -o clip`).
  - Guarantees that only persistent disk file artifacts (`.parquet`, `.csv`, `.feather`, `.jsonl`) and state transformations are written to automated batch scripts, preventing failures or clipboard pollution during headless/CI batch replay while faithfully preserving all inputs in `~/.pytae/history/`.

### Added
- **Status & Pattern Filtering for Saved Sessions (`pytae -sessions [-ready] [pattern] [-v]`)**:
  - Added `-ready` flag to filter session listings across CLI (`pytae -sessions -ready`) and REPL (`sessions -ready`, `session list -ready`) to only healthy, accessible sessions, cleanly reporting any offline/unreachable sessions omitted from the view.
  - Added glob and wildcard pattern filtering (e.g. `pytae -sessions "*audit*"`, `sessions "*sales*" -ready -v`) to target specific sessions and inspect their checkpoints without wading through unrelated projects.
  - Added autocompletion support for `-ready` and session names in `sessions <TAB>` and `session list <TAB>`.
- **Rich In-REPL Checkpoint Details & Timestamps (`checkpoints [-v]`)**:
  - Checkpoint creation now persists exact ISO timestamps (`created_at`) in `meta.json`.
  - Upgraded the in-REPL `checkpoints` command to display checkpoint format (`[ipc]` or `[parquet]`), human-readable disk size, creation timestamp, and table shapes.
  - Added verbose checkpoint inspection (`checkpoints -v`) to break down individual constituent table filenames and exact disk footprints.
- **Key-Aligned Table Differences in REPL (`-diff [tbl1] tbl2 on=<key>`)**:
  - Enhanced the in-REPL `-diff` command with full primary and composite key alignment support via `on=<key>` or `-on <key>` (e.g. `-diff df1 df2 on=id`, `df1 -diff df2 on=id`, or `-diff "df2,on=id"`).
  - Aligns rows by key prior to cell-by-cell comparison, reporting matched, added, and removed keys alongside schema drift and value differences.
  - Fully synchronized with CLI `-diff` syntax and options (`-tol <N>`, `on=key1:key2`).
- **Non-Verbose vs. Verbose Session Listing (`pytae -sessions` & `sessions [-v]`)**:
  - Implemented clean dual-mode session inspection across CLI and REPL:
    - **Non-verbose mode** (default `pytae -sessions`, `sessions`, `session list`): Cleanly displays session name, filesystem path, and health status (`Ready` or `[Offline / Unreachable]`) without overwhelming checkpoint clutter.
    - **Verbose mode** (`pytae -sessions -v`, `pytae -sessions -verbose`, `sessions -v`, `sessions verbose`, `session list -v`): Provides comprehensive breakdown including total session disk footprint, last-updated timestamp, and detailed per-checkpoint inspection (checkpoint name, format `[ipc]` or `[parquet]`, size on disk, active table indicator, and individual constituent tables with shapes and filenames).
  - Added `-v` and `-verbose` tab-autocompletion for `sessions` and `session list` inside the REPL.
- **Checkpoint Format Re-Encoding & Future-Only Default (`set checkpoint_format = ... [, convert = all]`)**:
  - `set checkpoint_format = parquet` (or `ipc`) defaults to setting the format for future checkpoints with zero execution latency.
  - Automatically alerts the user if existing checkpoints remain in another format with instructions on how to re-encode them.
  - Added opt-in full checkpoint re-encoding via `set checkpoint_format = <fmt>, convert = all` (or standalone `set convert = all`):
    - Concurrently reads each existing checkpoint, writes the new format (`.parquet` or `.ipc`), unlinks old files, updates `meta.json`, and records before-and-after storage statistics (`_format_bytes`).
    - Fully preserves seamless `restore` capability across both formats.
    - Excluded from replay scripts to keep batch pipelines pure and lightweight.
- **Interactive Display Preferences in REPL (`set max_rows`, `max_cols`, `float_precision`, `comma`)**:
  - Added streamlined display preferences configurable on the fly via `set`:
    - `max_rows` (alias `rows`): Sets max rows displayed in table previews (`default`: 10).
    - `max_cols` (alias `cols`): Restricts column counts in wide table previews (`all`, `<int>`, `default`).
    - `float_precision` (alias `precision`): Controls floating-point decimal precision rendered in terminal tables (`auto`, `<int>`, `default`).
    - `comma`: Toggles thousands comma separators for large numeric values (integers and floats) in terminal table previews (`on`/`off`, default: `off`). Strictly display-only without alias clutter.
  - Guaranteed display-only semantics: neither `comma` nor `float_precision` modifies in-memory DataFrames or affects exports. Exporting to file (`-o result.parquet`, `-o result.csv`) or clipboard (`-o clip`) continues to paste raw, unrounded, unformatted numerical data.
  - Added seamless multi-setting syntax (e.g. `set max_rows = 20, comma = on, float_precision = 2`).
  - Bare `set` lists all active settings cleanly formatted and aligned.
  - Full tab-autocompletion support for all setting keys and candidate values.
  - Guaranteed pure replayability: all `set` commands are strictly excluded from exported command scripts (`~/.pytae/commands/` and `exit -s`), ensuring saved scripts remain 100% pure data transformation pipelines.
- **Consistent Session Keys in REPL (`set session_name` & `set session_load`)**:
  - Renamed `set session = <name>` to `set session_name = <name>` and `set load_session = <name>` to `set session_load = <name>` for uniform `session_*` prefix alignment alongside `set sessions_dir = <path>`.
  - Zero backward compatibility: legacy `set session` and `set load_session` are strictly rejected with clear educational guidance pointing to supported settings.
- **Full Active Session Migration Without Duplicates (`set sessions_dir = <path>`)**:
  - Relocating an active session now performs a complete, atomic migration from the default or existing directory to the new target directory.
  - Copies all checkpoints, disk IPC/Parquet files, and session metadata (`session.json`), updating in-memory pointers and filesystem references to the new destination.
  - Automatically unlinks and removes the previous session directory upon successful copy, preventing duplicate or ghost sessions from lingering in `~/.pytae/sessions/` or `pytae -sessions`.
- **Faithful Flight Recorder (`~/.pytae/history/`) vs Pure Replayable Scripts (`~/.pytae/commands/`)**:
  - Separated session tracking into two purpose-built logs:
    - `~/.pytae/history/history_<timestamp>.txt`: Unadulterated flight recorder capturing every input typed by the user, including previews (`-head`, `-tail`), status checks (`status`, `tables`), help queries, `# comments`, and exports.
    - `~/.pytae/commands/commands_<timestamp>.txt` (and target of `set save_commands`): Strictly replayable pipeline commands (pure assignments, transformations, and exports) stripped of comments, previews, and `set` settings for 100% automated script reproduction.
- **Unified `~/.pytae/` Directory Architecture & Resilient Session Inspection (`pytae -sessions`)**:
  - Unified all Pytae user state under a single root directory `~/.pytae/` with dedicated subdirectories:
    - `~/.pytae/sessions/` for persistent named sessions and checkpoints.
    - `~/.pytae/commands/` for saved command scripts.
    - `~/.pytae/history/` for readline history and interactive session flight recordings.
  - Enhanced `pytae -sessions` and REPL `sessions` command to prominently display the active sessions directory path, individual session filesystem locations, checkpoint names, sizes, and timestamps.
  - Implemented safe network share inspection: disconnected network drives or inaccessible session directories are cleanly marked as `[Offline / Unreachable]` without mutating or deleting records.
- **Clean Script Replay Without Prompt Clutter (`pytae -i < script.txt`)**:
  - Automatically detects when REPL `stdin` is redirected from a file (`stat.S_ISREG`), suppressing interactive `pytae>` prompts so replaying session scripts runs cleanly without bunched prompts (`pytae> pytae> pytae>`).
  - Suppresses interactive arrow navigation notices when running in script replay mode.
- **REPL Screen-Preview Protection Against Direct `-o`**:
  - Prevented silent failures when attempting to combine interactive preview commands (`-head`, `-tail`, `-sample`, `-describe`, `-glimpse`, `-schema`, `-shape`, `-cols`, `-dtype`, `-nulls`) with `-o`.
  - Displays clear educational guidance explaining that preview commands are for screen inspection, and guides users to assign to a table first (`k = df -head`) and then export (`k -o <target>`).
  - Rejects without polluting session command history.
  - Enabled targeted table exports (e.g. `k -o test.csv`) to be faithfully recorded in session command history.
- **REPL Session History Bare Output Capture (`-o <path>`)**:
  - Standalone `-o <path>` commands executed in the REPL are now faithfully recorded into session history upon success, ensuring table exports appear in auto-saved command scripts (`set save_commands = ...`).
- **Portable Forward Slash Canonicalization & Windows Backslash Protection**:
  - Session command history resolves file paths using portable forward slashes (`p.as_posix()`), preventing Python's POSIX `shlex` from swallowing Windows backslashes upon script replay.
  - REPL commands containing unquoted Windows backslash paths (e.g. `df = C:\Users\...`, `-o C:\Users\...`, or `load C:\Users\...`) are automatically pre-normalized before `shlex` tokenization, eliminating errors where paths were mangled into `C:UsersTAF3842...`.
  - Canonical paths with spaces are cleanly wrapped in double quotes without generating redundant nested quotes.
- **Renamed `set save` to `set save_commands` with Total `set` Command Exclusion**:
  - Renamed REPL configuration setting `save` to `save_commands` to explicitly communicate that it auto-saves the session command script on exit.
  - Retired legacy `set save` without backward compatibility to prevent ambiguity with table/data saving operations.
  - Excluded all `set` configuration commands (`set save_commands`, `set session`, `set checkpoint_format`, `set sessions_dir`, `set load_session`) from the exported script, guaranteeing that the generated script contains strictly pure, executable data pipeline commands.
- **Git Bash / MSYS POSIX Path Normalization on Windows**:
  - Automatically translates Git Bash MSYS virtual root mounts (e.g. `/c/Users/...`, `/d/...`) returned by `pwd` into native Windows paths (`C:/Users/...`, `D:/...`).
  - Works seamlessly across REPL table assignments (`df = /c/Users/...`), CLI positional inputs (`pytae /c/Users/...`), output redirection (`-o /c/Users/...`), relational verbs (`-join`, `-diff`), and Python API readers (`pt.read_parquet`).
  - Quotes `""` are required strictly when paths contain spaces (standard shell conventions); paths without spaces work directly unquoted.
  - Zero behavioral change on Linux/macOS (`os.name == 'posix'`) or standard Windows CMD/PowerShell paths.

## [3.13.1] - 2026-11-02

### Added
- **Unified Single-Hyphen Commands (`-doc`, `-mcp`, `-check`)**:
  - Enforced radical single-hyphen flag consistency across the entire CLI: `pytae -doc <query>`, `pytae -mcp`, and `pytae -check [paths...]`.
  - Retired bare subcommands (`doc`, `mcp`, `check`) with instant, educational redirect errors.
- **Unified Help & Search Routing (`pytae -help` + `pytae -doc`)**:
  - When querying exact flags (`pytae -help diff`, `pytae -help opts`), displays the authoritative parameter card with syntax and copy-paste examples.
  - When querying concepts, synonyms, or free-text phrases (`pytae -help unnest`, `pytae -help "diff on key"`), seamlessly falls back to full-text documentation search (SQLite FTS5 / BM25).
- **Automated Documentation Parity & Freshness Guard (`tests/test_docs_parity.py`)**:
  - Added automated test suite asserting 100% flag parity between the CLI argument parser and `KEYWORD_DOCS`.
  - Validates all documentation card attributes, syntax examples, and reference manual freshness on every test run.
- **Strict Reader Options Flag (`-opts`) & Excel Sheet Selection**:
  - Reader options flag is strictly `-opts` (rejects `-opt`).
  - Excel sheet selection is strictly passed via `-opts "sheet=..."` or targeted `alias:sheet=...`. Colon syntax (`file.xlsx:Sheet`) is cleanly rejected with guidance.
  - REPL reader options apply strictly per-assignment without cross-command pollution (removed persistent `set opts`).
- **Streamlined Reference Artifacts**:
  - Replaced the 2.1 MB monolithic raw dump (`pytae_reference.txt`) with curated, high-density reference manuals ready for Microsoft Copilot Studio: `pytae_copilot_reference.txt`, `pytae_copilot_reference.md`, `pytae_copilot_instructions.txt`.

## [3.13.0] - 2026-11-01

### Added
- **Readline Tab Autocompletion (`[Tab]`)**:
  - Context-aware tab completion in the REPL across commands, pipeline verbs, flags, table names, checkpoint names, column names, settings, and file paths.
  - Tailored completion delimiters (`" \t\n\"'=(),;[]"`) ensuring hyphenated flags, column names with underscores, and nested paths complete cleanly.
- **In-REPL Diff Command (`diff`)**:
  - Direct dataset comparison in the REPL: `diff <tbl1> <tbl2>` (compare two loaded tables), `diff <tbl2>` (compare active dataset against target), and `diff <tbl> <checkpoint>` (compare against a saved disk checkpoint).
  - Optional numeric float tolerance flag (`-tol <val>`).
- **Zero-Copy In-Memory Table Rename (`rename`)**:
  - Instant $O(1)$ key reassignment in memory via `rename <old_name> <new_name>` across loaded tables, tracking dictionaries, and the active cursor without copying underlying Arrow buffers.
  - Recorded in session history for deterministic batch replay.
- **Dedicated Table Switch (`use <name>`)**:
  - Explicit cursor switching via `use <name>` with bare `<name>` reserved for displaying table dimensions.
- **Unified Session Settings & Relocation (`set`)**:
  - Added `set load_session = <name>` for loading saved persistent sessions by clean identifier.
  - Atomic relocation: `set sessions_dir = <path>` relocates the active session and its checkpoints to the new directory; setting `sessions_dir` alone without an active session is cleanly rejected to avoid orphan configuration.
  - Single-line multi-property configuration supporting commas, semicolons, and spaces (e.g. `set load_session = project_x, sessions_dir = /Volumes/SSD`).
- **Pure Explicit SQL in REPL**:
  - Embedded Polars SQLContext strictly registers explicit user-assigned table names and saved checkpoints.
  - Eliminated synthetic aliases (`data`, `this`, `self`, fallback `df`), preventing variable shadowing and ensuring 100% ANSI SQL standard compliance.

## [3.12.9] - 2026-10-31

### Added
- **Interactive REPL Session Flight Recorder (`~/.pytae_history/`)**:
  - Automatically records full interactive REPL sessions to timestamped files: `~/.pytae_history/history_YYYY_MM_DD_HH_MM_SS.txt`.
  - Commands and user commentary are flushed to disk in real time, preventing data loss on disconnects or crashes.
  - Automatically unlinks empty session log files on exit if zero commands were executed.
- **Session History Export (`exit -s` & `history -s`)**:
  - Added `exit -s [path]` to export session history directly on exit (defaults to `./history.txt` in the current working directory).
  - Added `history -s [path]` to export session history mid-session without terminating the REPL.
  - Supports relative paths and tilde expansion (`~/...`), automatically creating destination directories as needed.
  - Added zero-command guard to prevent creating blank history files.
- **Pure Replayable Pipeline Philosophy**:
  - Preserves user comment lines (`# ...`) in history files and `history` command output.
  - Excludes syntax errors and non-mutating inspection commands (`-head`, `-tail`, `-shape`, etc.) from history files to guarantee clean, deterministic replays (`pytae -i < history.txt`).
  - Checkpoints are omitted from `.txt` script files while remaining visible in live terminal `history` banners.
  - Includes an explanatory note in the header of every session log file.
- **Zero-Dependency SQLite FTS5 Documentation Search & Stdio MCP Server**:
  - Added `pytae doc <query>` CLI command powered by pre-indexed SQLite FTS5 full-text search (`pytae_docs.db`).
  - Added `pytae mcp` stdio Model Context Protocol (MCP) server exposing `search_pytae_docs` and `get_pytae_cheatsheet` tools for AI agents and coding assistants.
  - Added Python API `pytae.doc(<query>)`.
- **REPL Uniform Benchmarking (`-time`)**:
  - Uniform `-time [N]` support across pipelines, inspections (`-head -time`, `-cols -time`), and table switches (`df1 -time`).
- **Copilot AI Instructions & Verification**:
  - Added execution verification and graceful fallback rule to `.github/copilot-instructions.md` and `reference/pytae_copilot_instructions.md`.

### Removed
- Retired fragile `history -cli` and `history -py` command synthesis flags in favor of reproducible, executable history scripts.

## [3.12.8] - 2026-10-28

### Added
- **REPL Session Directory Customization (`PYTAE_SESSIONS_DIR`)**:
  - Added comprehensive support and documentation for customizing the interactive REPL persistent session directory via the `PYTAE_SESSIONS_DIR` environment variable.
  - Configurable across Unix shells (`export PYTAE_SESSIONS_DIR`), Fish shell (`set -gx`), Windows PowerShell (`$env:PYTAE_SESSIONS_DIR`), and Python (`os.environ["PYTAE_SESSIONS_DIR"]`).
  - Added runtime disk path inspection via the REPL `session` command.
  - Updated CLI help for `pytae -session` and in-REPL help for `session save`.
  - Added dedicated reference manual section and FAQ 6.18 in `pytae_reference.txt` and `pytae_copilot_reference.md`.
- **REPL Documentation & Cheatsheet Enhancements**:
  - Updated `docs/repl.md` and `docs/cli_cheatsheet.md` with concrete configuration examples and Arrow IPC schema preservation details.

## [3.12.7] - 2026-10-28

### Added
- **Position-Aware Sequential `-by` Grouping in CLI**:
  - Implemented `action=_OrderedAppend` for `-by` in CLI arguments, preserving flag order across multi-stage operations.
  - Enables multiple distinct `-by` operations within a single chained CLI invocation (e.g. `pytae file -by island,species -agg ... -arrange ... -by island -head 2`).
  - Enforced single-shot zero-pollution scoping: each `-by` applies to the immediate next verb (`mutate`, `agg`, `head`, `tail`, `count`) and auto-clears to the clean table scope.
- **Top N per Group Recipes & Shell Quoting Documentation**:
  - Added comprehensive recipes and guides for Top N per group calculations in CLI, Python fluent chaining, and ANSI SQL across `docs/detailed_docs/cli/agg.md`, `docs/detailed_docs/cli/head_tail.md`, and `docs/cli_cheatsheet.md`.
  - Added explicit Shell Quoting Standards for Bash, Zsh, and PowerShell in `docs/detailed_docs/cli/filter.md`.
- **Microsoft Copilot Studio RAG & Agent Optimization**:
  - Added `reference/pytae_copilot_reference.md`: A curated, signal-only markdown knowledge base (15,000 lines) excluding raw pytest files and compiler AST visitors for optimal chunk retrieval in Microsoft Copilot Studio.
  - Added `reference/pytae_copilot_instructions.md`: Ready-to-paste system instructions prompt card.
  - Added the **Twin Proof Rule**: Instructs the agent to provide both a tailored solution on the user's dataset and an instant, runnable demonstration on a built-in sample dataset (`sample:penguins`).
- **Codified Release & Reference Regeneration Protocol**:
  - Added `Release & Publishing Protocol` to `contributing.md` and created workspace agent rule `.agents/rules/release_protocol.md` mandating automated reference regeneration on every release.

### Fixed
- **CLI Flag Overwrite Bug**:
  - Fixed an issue where repeating `-by` in CLI pipelines caused argparse to overwrite previous grouping keys, preventing multi-stage pipelines and top N per group slicing.

## [3.12.6] - 2026-10-27

### Added
- **REPL Non-Destructive Preview Framework & Explicit Assignment Mutation**:
  - Running pipeline commands (`-filter`, `-head`, `-distinct`, etc.) and targeted pipelines (`k -filter`, `k -head`) now previews results without mutating active or target DataFrames.
  - Mutations occur explicitly via assignment (`k = df`, `filtered_k = df -filter ...`, `k = k -filter ...`, `df = -filter ...`).
  - Previews output formatted tables directly matching CLI output parity rather than being suppressed.
- **Standalone Zero-Python Executable Packaging**:
  - Added `scripts/build_binary.py` supporting single-file binaries on Linux (`pytae-linux-x86_64`) and macOS ARM64 (`pytae-macos-arm64`), plus an optimized pre-extracted `--onedir` zip bundle on Windows (`pytae-windows-x64.zip`) for instant startup.
  - Added standalone binary release workflow in `.github/workflows/build_binaries.yml` targeting release publishing.
- **REPL Granular Table Reset (`reset <table_name>`)**:
  - Added ability to reset a single table back to its original loaded file state without affecting any other loaded workbench tables.

### Fixed
- **REPL `-distinct` Followed by `-head` Truncation**:
  - Fixed an issue where chained transformation flags inadvertently truncated the underlying DataFrame in-place.
- **Windows REPL Memory Management**:
  - Configured 64-bit Windows process working set trimming (`EmptyWorkingSet` / `SetProcessWorkingSetSize`) and disabled parquet memory mapping to prevent process RAM growth and return unmapped pages to the OS.
- **REPL Exception Shielding**:
  - Wrapped interactive runner loop to prevent unexpected command crashes from terminating active REPL sessions.

## [3.12.5] - 2026-10-26

### Added
- **Disk-Backed Session Checkpoints (Arrow IPC)**:
  - Checkpoints are now serialized to session temporary storage via high-performance, zero-copy Polars Arrow IPC (`.ipc`), consuming **0 MB of active RAM**.
  - On-demand streaming/querying from checkpoints (`-sql`, `py`, `-join`, and assignments) loads tables on-the-fly without keeping redundant copies pinned in RAM.
  - Cross-platform sanitized filenames ensure robust operation across Windows, macOS, and Linux without illegal character collision.

### Changed
- **Milestone Undo Baseline Reset on `checkpoint`**:
  - Running `checkpoint <name>` establishes an explicit milestone and immediately clears `self.undo_stack` and `self.redo_stack`.
  - All accumulated intermediate DataFrame clones from prior exploration are instantly dereferenced and reclaimed via `gc.collect()`.
  - Transformations performed *after* the checkpoint push to a fresh undo stack, allowing users to experiment and undo back to their milestone cleanly.
- **Strict RAM Isolation on `restore`**:
  - Running `restore <name>` completely purges all post-checkpoint tables, derived temporary tables, and undo history from memory.
  - Automatically reloads strictly the tables recorded in the checkpoint and triggers `gc.collect()`, guaranteeing that active RAM reflects the restored milestone only.
- **Immediate Memory Reclamation on `rm`**:
  - `rm <table_name>` and `rm *` delete in-memory table references and invoke `gc.collect()` to reclaim RAM immediately.
  - Checkpoints saved on disk remain completely independent and can restore removed tables at any time.
- **Disk File Deletion on Checkpoint Removal**:
  - `rm checkpoint <name>`, `checkpoint rm <name>`, `rm checkpoint *`, and `checkpoint rm *` safely remove the saved checkpoint files and directory trees from disk.
  - REPL exit and session close (`r.close()`) automatically clean up all temporary session checkpoint storage.

## [3.12.4] - 2026-10-26

### Fixed
- **Lazy Pipeline Preservation in `-plot`, `-describe`, and `-diff`**:
  - Fixed a critical issue in `_Pipeline.dataframe()` where `self._pldf` was only converted to pandas if it was an instance of `pl.DataFrame`. When operations such as `-filter`, `-mutate`, `-select`, or `-distinct` produced a `pl.LazyFrame`, `_Pipeline.dataframe()` silently fell back to re-reading the original file from disk, losing all prior pipeline transformations.
  - Updated `_Pipeline.dataframe()` to properly collect `self._pldf` via `self.polars_frame()` whenever present, guaranteeing that downstream operations (`-plot`, `-describe`, `-diff`) receive the fully filtered and transformed data.
- **CLI Reader Options Forwarded to REPL on `-i`**:
  - Reader CLI options (`-encoding`, `-dlim`, `-nrows`) are now preserved and forwarded when launching an interactive REPL session with `pytae <file> [options] -i`.
- **Unified Reader Schema Inference & Fallbacks**:
  - Synchronized CSV and text parsing fallback logic between CLI and REPL, ensuring identical schema inference, encoding handling (`latin1`, `cp1252`, etc.), and delayed type conversion.
- **Cross-Platform REPL Arrow Key & History Navigation**:
  - Added Windows terminal history and up/down arrow key navigation via `pyreadline3`.
  - Added Git Bash / MinTTY terminal support by parsing standard ANSI escape sequences (`\x1b[A`, `\x1b[B`).

### Changed
- **Strict Terminal Clearing (`clear`)**:
  - Standardized on the canonical `clear` command across the REPL shell and public Python API (`pt.clear()`, `r.clear()`).
  - Completely removed the `cls` alias from `pytae.__all__` and the public API.
  - REPL commands `cls`, `-cls`, `--cls`, `-clear`, or `--clear` are cleanly rejected with an immediate redirection message to `clear`.
- **Strict Wildcard Syntax for `rm`**:
  - Standardized memory table and checkpoint removal on `*` wildcard syntax: `rm *` (removes all in-memory tables) and `rm checkpoint *` (deletes all saved snapshots).
  - Legacy flag `-all` and bare argument `all` are cleanly rejected with clear guidance directing the user to `*`.
- **Strict Singular `rm checkpoint`**:
  - Enforced singular `rm checkpoint` strictly; plural `rm checkpoints` is rejected with immediate redirection to `rm checkpoint`.

### Added
- **Proactive Headless Linux Plotting Guidance**:
  - When `-plot` is run on Linux without `-o` and Matplotlib falls back to the headless `Agg` backend (unable to open a GUI window), `pytae` outputs actionable diagnostic guidance on `stderr` explaining how to install GUI libraries (`python3-tk`, `PyQt6`) or save to a file using `-o <file.png>`.

## [3.12.3] - 2026-10-25

### Fixed
- **PyPI Documentation Links**:
  - Replaced all relative document and directory links in `readme.md` with absolute GitHub repository URLs (`https://github.com/maddytae/pytae/blob/master/...` and `/tree/master/...`).
  - Resolves PyPI 404 navigation errors when users click documentation links directly on [pypi.org/project/pytae/](https://pypi.org/project/pytae/).
  - Added dedicated `Changelog` link to project URLs in package metadata.

## [3.12.2] - 2026-10-25

### Added
- **Session-Wide Checkpoint Architecture**:
  - `checkpoint <name>` freezes the state of the entire workbench session (all loaded DataFrames in memory, their file sources, and the active dataset pointer) completely independent of the active table.
  - `restore <name>` non-destructively restores the complete multi-table workbench to the checkpoint snapshot, removing intermediate tables created after the checkpoint and restoring the previous active dataset.
  - `checkpoints` displays a comprehensive breakdown of all tables frozen within each named snapshot (e.g., `maddy: df1 (344x7), df2 (244x7) [active: df2]`).
- **Inline Reader Options on REPL Assignment & Load**:
  - Both `<var> = <path>` and `load <path> as <alias>` now support inline reader flags directly from the prompt:
    - `-encoding <enc>`: Custom character encoding (e.g., `-encoding latin1`).
    - `-dlim <char>`: Custom column delimiter (e.g., `-dlim ";"`, `-dlim "\t"`).
    - `-nrows <N>`: Read row limit for exploratory sampling (e.g., `-nrows 1000`).
  - Examples: `df1 = raw_data.csv -encoding latin1 -dlim ";"` and `load sales.csv as df2 -nrows 500`.

## [3.12.1] - 2026-10-25

### Added
- **Automatic Bundled Sample Dataset Resolution**:
  - The CLI and REPL now automatically resolve bundled sample datasets (`penguins.parquet`, `tips.parquet`, `titanic.parquet`, etc.) without requiring an explicit path or `sample:` prefix.
  - Commands such as `df1=penguins.parquet`, `pytae penguins.parquet -shape`, or `load tips.parquet as df2` work directly out-of-the-box in any directory.

### Changed
- **REPL Multi-Table & Checkpoint State Separation**:
  - Cleanly distinguished in-memory tables from saved checkpoints. Checkpoints are kept in dedicated snapshot storage (`checkpoints`) and do not pollute the table prompt (`[df1, df2]`).
  - Single-table REPL prompt displays table name and dimensions (`pytae [df1: 344x7]>`), while multi-table REPL displays concise loaded tables (`pytae [df1, df2]>`).
  - `tables` displays source filenames and highlights the active table with an asterisk marker and `[active]` flag.

## [3.12.0] - 2026-10-25

### Added
- **Interactive REPL Shell (`pytae -i`, `pt.repl()`, `df.repl()`)**:
  - Implemented an interactive Read-Eval-Print Loop (REPL) for stateful data exploration, interactive debugging, and pipeline prototyping without repeatedly reloading datasets from disk.
  - **Two Dedicated Operation Modes**:
    - **Mode 1: Single-Table Exploration**: Focused session on a single active table with full rollback and checkpoint support (`pytae [df]>`).
    - **Mode 2: Multi-Table Workbench**: Ingest, manage, join, and query multiple tables simultaneously (`pytae [df1, df2]>`).
  - **Zero-Cost State Management & History**:
    - `reset`: Instantly restore the original dataset as loaded from disk ($O(1)$ memory reference switch, zero disk re-reads).
    - `undo`: Revert the last applied transformation step across session history.
    - `redo`: Re-apply the last undone transformation step.
    - `checkpoint <name>` / `restore <name>`: Freeze and restore named table states.
    - `checkpoints`: List all saved checkpoints with shapes and dimensions.
    - `history`: Display numbered sequence of applied transformations in the active session.
    - `tables`: List all loaded tables in Multi-Table Workbench mode with row counts, column counts, and memory footprints.
  - **Model 2 Clean Terminal Workflow**:
    - State mutations confirm with concise, clean shape confirmations (`-> df: 10,000 rows x 3 cols`) without spewing wide tables across the terminal.
    - Dedicated inspection flags (`-head`, `-tail`, `-sample`, `-shape`, `-cols`, `-dtype`, `-nulls`, `-glimpse`, `-describe`) provide non-destructive previews on demand.
  - **1:1 Parity with CLI Syntax**:
    - REPL commands accept the exact single-dash CLI flag syntax (`-filter`, `-mutate`, `-select`, `-arrange`, `-by ... -agg`, `-distinct`, `-dropna`, `-fillna`, `-mask`, `-unmask`, `-sql`).
    - Bare pipeline verbs (e.g. `filter`, `mutate`, `select`) and bare inspections (e.g. `head`, `shape`) are cleanly rejected with clear, helpful guidance directing users to single-dash CLI flags (`-filter`, `-head`).
  - **Integrated Multi-Table SQL & Python Expressions**:
    - `-sql "<query>"`: Execute vectorized ANSI SQL queries directly against loaded in-memory tables via Polars `SQLContext`.
    - `py <expr>`: Evaluate arbitrary Python expressions with `df` (pytae) and `pldf` (polars) in scope.
  - **Multi-Interface Support**:
    - CLI: `pytae <file> -i`, `pytae -i`, `pytae <file1> <file2> -i`, or pre-seeding pipelines `pytae <file> -filter ... -i`.
    - Python SDK: `pt.repl(df)`, `df.repl()`, and pandas `.pt` accessor `df.pt.repl()`, returning the final transformed DataFrame on exit.

### Changed
- **CLI Flag Single-Dash Standardization & Parity**:
  - Standardized all command-line interface flags to single hyphens (`-flag`) for consistent readability and cross-platform compatibility.
  - Double-dash flags (e.g. `--filter`, `--help`) raise clear, actionable diagnostic errors guiding users to the canonical single-dash syntax.
  - Retired confusing redundant aliases in favor of "One and Only One Obvious Way":
    - `-output` $\to$ `-o <target>`
    - `-od`, `-out-dir` $\to$ `-out_dir <dir>`
    - `-limit` $\to$ `-nrows <N>`
    - `-tolerance` $\to$ `-tol <threshold>`
    - `-repl`, `-interactive` $\to$ `-i`
    - `-examples` $\to$ `-cheatsheet`
- **Documentation Overhaul & Link Validation**:
  - `README.md` streamlined and modernized with interactive REPL highlighted as a core pillar alongside the Python Library and CLI.
  - Added structured Documentation Directory Table mapping every feature to its interactive Jupyter Notebook and CLI Markdown guide.
  - Audited and verified 100% of internal file links (148) and anchor links (221) across all documentation and guides.
- **Python Support Baseline & Security Hardening**:
  - Set minimum Python requirement to `requires-python = ">=3.11"`.
  - Upgraded transitive dependency `pillow` in `uv.lock` from legacy `12.3.0` to `13.0.0`, eliminating 39 Dependabot vulnerabilities.
  - Updated CI test matrix to Python 3.11–3.14.

## [3.11.0] - 2026-10-23

### Added
- **Sensitive Data Masking, Authenticated Encryption & Tokenization (`mask`, `unmask`, `-mask`, `-unmask`)**:
  - Implemented end-to-end PII and sensitive data protection supporting both one-way irreversible and two-way reversible workflows across the CLI and Python library (`pt.mask()`, `pt.unmask()`, `df.mask()`, `df.unmask()`, and pandas `.pt` accessors).
  - **One-Way Irreversible Masking**:
    - Cryptographic SHA-256 hashing (`col=hash` / `col=sha256`) for non-reversible anonymization.
    - Custom salt support (`-salt`, `salt=`) to thwart rainbow table and dictionary lookup attacks.
    - String and value redaction (`col=redact`), replacing non-null cell values with asterisks (`***`) or customizable redaction values.
  - **Reversible Option 1: Key-Based Authenticated Encryption**:
    - Zero-dependency authenticated symmetric stream cipher (HMAC-SHA256 CTR) using Python standard library (`hashlib`, `hmac`, `os.urandom`, `base64`).
    - Random per-cell initialization vectors (IVs) and HMAC integrity validation to prevent tampering and corruption.
    - Reversible via `-unmask "col" -key "password"` / `df.unmask(cols, key="password")`. Strictly raises clear error on incorrect key.
  - **Reversible Option 2: Pseudonym Tokenization with Persistent Vault**:
    - Pseudonym tokenization (`col=tokenize`, `-vault <path>`) generating consistent tokens (e.g. `user_0001`, `user_0002`).
    - Maintains entity relationships, frequency distributions, and table joinability across runs.
    - Persistent token vault supporting `.parquet`, `.csv`, `.ndjson`, and `.json`.
    - Type-aware: vault records native column data types (`Int64`, `Float64`, `String`, etc.), allowing `-unmask` / `df.unmask(..., vault=...)` to automatically cast columns back to their original data types upon restoration.
  - **CLI Pipeline Integration**:
    - Added CLI flags: `-mask`, `-unmask`, `-key`, `-salt`, `-vault`.
    - CLI keyword help documentation and aliases (`pytae -help mask`, `pytae -help unmask`).
    - Section 12 in cheatsheets (`pytae -cheatsheet`, `docs/cli_cheatsheet.md`).
    - Dedicated CLI guide: `docs/detailed_docs/cli/mask.md`.

## [3.10.5] - 2026-10-22

### Fixed
- **Robust CSV & Delimited Text Schema Inference and Conversion**:
  - Fixed `polars.exceptions.ComputeError` during CSV parsing and format conversion (e.g. `pytae *.csv -o parquet`) caused by Polars' default 100-row schema inference (`infer_schema_length=100`) misclassifying late-appearing floating-point decimal columns as integers (`i64`).
  - Set default `infer_schema_length=10000` across `CsvReader`, `TxtReader`, `pt.read_csv()`, and `pt.scan_csv()`.
  - Added resilient two-tier error fallback: if a `ComputeError` occurs during reader evaluation or lazy frame collection, pytae automatically retries with full-scan schema inference (`infer_schema_length=None`) and seamlessly falls back to robust pandas parsing with `low_memory=False` when necessary.
  - Optimized CLI pipeline format conversion (`-o parquet` / `-o csv`) to stream lazily via `sink_parquet()` while ensuring robust fallback if mixed schema exceptions arise.

## [3.10.4] - 2026-10-21

### Added
- **Unified Method-Token Standard for Null & NaN Filtering**:
  - Standardized missing value (`null`) and non-finite float (`NaN`) filtering on canonical Polars predicates across both string expressions and dictionaries in Python and CLI:
    - Missing data (`null`): `is_null()`, `is_not_null()`
    - Float non-finites (`NaN`): `is_nan()`, `is_not_nan()`
  - Supported in string expressions (`"sex.is_null()"`, `"score.is_nan()"`, `"[bill length mm].is_not_null()"`).
  - Supported in dictionaries (`{"sex": "is_null()"}`, `{"score": "is_nan()"}`, `{"bill length mm": "is_not_null()"}`) and CLI dictionaries (`-filter "{sex: is_null()}"`, `-filter "{score: is_nan()}"`).
  - Enables clean dynamic programmatic query construction without splitting filters into string and dict parts.

### Changed & Enforced
- **Strict Method-Token Validation ("No Forgiving")**:
  - Parentheses `()` are strictly required for method tokens in dictionaries (`"is_null()"`, `"is_nan()"`). Bare words without parentheses (`"is_null"`, `"nan"`) strictly raise `ValueError` with clear guidance.
  - Passing `None` or `float("nan")` in filter dictionaries strictly raises `ValueError` pointing users directly to `'is_null()'` or `'is_nan()'`.
  - Disallowed SQL-style `is null` / `is not null` in `-filter`, pointing users to `sex.is_null()` / `sex.is_not_null()` (or `-sql`).
  - Removed internal sentinel objects and exported sentinels from `__init__.py`, keeping the public API clean and zero-cost.

### Documentation
- Updated CLI filter guide (`docs/detailed_docs/cli/filter.md`), cheatsheets (`docs/cli_cheatsheet.md`, `src/pytae/cheatsheet.py`), and reference manual (`reference/pytae_reference.txt`).
- Updated interactive filter notebook (`docs/detailed_docs/library/filter.ipynb`) with dedicated working examples for null and NaN in expressions and dictionaries.
- Synchronized all 15 documentation notebooks with 100% clean execution.

## [3.10.3] - 2026-10-21

### Added
- **Unified `rcva` Reshaping Grammar Across `long`, `wide`, and `pivot`**:
  - Extended the canonical `rcva` grammar (`r=`, `c=`, `v=`) to `-long` and `df.long()` (with `r=` as the row identifier alias for `id_vars`).
  - Now all three table reshaping operations share identical parameter vocabulary:
    - `pivot`: `r` (row index), `c` (pivot columns), `v` (values), `a` (aggregation)
    - `wide`: `r` (row index), `c` (header source), `v` (values)
    - `long`: `r` (row identifiers to keep), `c` (unpivoted metric name), `v` (unpivoted value name)
- **Standardized Negation Prefix (`!col`)**:
  - Supported standard Unix/zsh exclamation prefix `!col` for column exclusions across `--select "!col1,!col2"` and `df.select("!col1", "!col2")`.
  - Completely avoids `argparse` flag collision issues with leading hyphens (e.g. `-sex` being misidentified as a CLI argument).
- **Lazy Streaming Out-of-Core Sinks**:
  - Implemented streaming file export for `pl.LazyFrame` in `write_dataframe` via native Polars sinks (`sink_parquet`, `sink_csv`, `sink_ndjson`).
  - Pipeline commands like `pytae data.parquet -filter ... -o out.parquet` now execute completely lazily via Polars' streaming engine without materializing intermediate tables into memory.

### Deprecated & Retired (Zero Backward Compatibility Cruft)
- **Exhaustive Deprecation Cleanup & Single Obvious Way Enforcement**:
  - Eliminated all lingering residue, documentation references, and legacy methods for previously deprecated features across the engine, CLI, notebooks, and reference manual.
  - Standardized missing value handling exclusively on `fillna(value, *cols, nans=True/False)` and `dropna(*cols, how='all'|'any', drop_nans=True/False)`. Completely removed legacy aliases (`fill_null`, `fill_nan`, `drop_nulls`, `drop_na`, `-handle_missing`).
  - Removed pandas-compatibility stub `df.query()` in favor of canonical `df.filter()`.
  - Updated `slice_max` and `slice_min` redirect errors to point directly to canonical `arrange(...).head(n)` / `arrange(...).tail(n)`.
  - Cleaned `__all__` in `__init__.py` to remove retired stub functions (`pick`, `read`, `scan`).
  - Enforced strict clipboard output validation (`-o clip` strictly; `-o clipboard` raises informative redirect error).
  - Cleaned CLI docs and reference manual to retire `-replace_values`, `-handle_missing`, `-info`, `-value_counts`, and `-pretty`.

### Optimized & Refactored
- **Native Polars Rust I/O Delegation**:
  - Refactored `ParquetReader.to_dataframe()`, `CsvReader.to_dataframe()`, and `TxtReader.to_dataframe()` in `readers.py` to delegate directly to Polars' native multithreaded Rust readers (`self.to_polars().to_pandas()`).
  - Bypassed legacy Python 200,000-row chunk concatenation for standard UTF-8 files, yielding 3x–5x faster CSV and Parquet ingestion.
- **Pure Relational Flat Table Architecture**:
  - Dropped fragile `_orig_index` tracking and restoration loops from DataFrame transformations, guaranteeing clean 1D RangeIndex tables with zero MultiIndex traps.
- **Pure Polars AST Expression Compilation**:
  - Refactored formula and predicate compilation (`_rewrite_col_refs`) in `_parsing.py` and `polars_engine.py` to be 100% native Polars expressions (`pl.Expr`) without legacy Python `eval()` fallbacks.

### Documentation
- **Comprehensive Notebook Re-Execution & Output Synchronization**:
  - Re-run and synchronized all 15 documentation Jupyter Notebooks (`.ipynb`) and reproducible benchmark figures.
  - Updated CLI Cheatsheet (`docs/cli_cheatsheet.md`, `src/pytae/cheatsheet.py`), in-terminal interactive help (`src/pytae/cli_help.py`), topic guides (`docs/detailed_docs/cli/`), and reference manual (`reference/pytae_reference.txt`).

## [3.10.1] - 2026-10-18

### Added
- **Interactive In-Terminal Visualizers (`-bar`, `-scatter`, `-corr`)**:
  - Horizontal bar charts via `-bar [COL] [VAL_COL]` (and Python `pt.bar()`, `df.bar()`) supporting:
    - Automatic categorical frequency distributions when a single column is specified (`pytae penguins.parquet -bar species`).
    - Numeric aggregation when two columns are provided (`pytae penguins.parquet -bar species body_mass_g`).
    - Multi-column comparison when multiple value columns are specified (`pytae penguins.parquet -bar species "bill_length_mm,bill_depth_mm"`).
  - Braille scatter plots via `-scatter X Y [OPTS]` (and Python `pt.scatter()`, `df.scatter()`) supporting:
    - High-resolution braille 2×4 dot sub-character grid rendering (`braille=True`).
    - Standard ASCII character fallback (`braille=False`).
    - Linear regression trendline fit with Pearson correlation coefficient display (`trend=True`).
    - Key bivariate summary statistics ($N$, $R$, $R^2$, slope, intercept, min/max).
  - Pearson correlation matrix heatmap via `-corr [COLS] [OPTS]` (and Python `pt.corr()`, `df.corr()`) supporting:
    - Automatic selection of all numeric columns when omitted.
    - Shaded terminal blocks (`█`, `▓`, `▒`, `░`) representing correlation strength and direction.
    - Pairwise ranked correlation table mode (`pairwise=True`).
  - Unified `width` parameter and summary statistics across all terminal visualizers (`-freq`, `-hist`, `-bar`, `-scatter`, `-corr`).
  - Dedicated CLI help topics: `pytae --help-topic bar`, `pytae --help-topic scatter`, and `pytae --help-topic corr`.

### Fixed
- **Strict String Quoting in `-filter` & `df.filter()`**:
  - Enforced strict string quoting for string columns in `polars_engine.py` and `cli_parsing.py`.
  - Non-string values (e.g. unquoted numbers `id = 9` or unquoted literals) passed to string columns now raise an explicit, actionable `TypeError` guiding the user to wrap strings in single quotes (e.g. `id = '9'`).
  - Eliminates silent, confusing lexicographical comparison bugs where numbers were auto-coerced to strings (such as `'10' < '9'`).
- **Terminal Table Output Truncation & DataFrame Formatting**:
  - Unwrapped `pytae.dataframe.DataFrame` to underlying Polars DataFrame in `_format_table` and `_apply_round` in `cli_run.py`.
  - Increased the default terminal table display threshold from 100 to 250 rows before truncating (`tbl_rows = max(n_rows, 10) if n_rows <= 250 else 10`), ensuring queries returning up to 250 rows (such as `-by x -agg y=col:sum -bar`) show all rows in full.
  - Stored raw Polars DataFrames in `pipeline._pldf` across `-freq`, `-hist`, `-bar`, and `-corr` for seamless downstream terminal rendering.

### Documentation
- **CLI & Library Plotting Documentation Separation**:
  - Renamed `docs/detailed_docs/cli/plotting.md` to `docs/detailed_docs/cli/cli_plots.md`.
  - Clarified documentation boundaries so `cli_plots.md` focuses purely on CLI terminal and headless plotting, while `plotting.ipynb` focuses entirely on the Python plotting library.
  - Updated `docs/detailed_docs/cli/filter.md` with explicit guidelines and alerts regarding strict string quoting requirements.

## [3.10.0] - 2026-10-17

### Added
- **Full Polars-Native Library & CLI Architecture**:
  - `pytae` is now natively and completely powered by **Polars** across both the Python library and CLI, sharing a unified core execution engine with zero code duplication.
  - First-class `pt.DataFrame` container backed directly by Polars `pl.DataFrame` (and `pl.LazyFrame`), delivering blazing-fast multithreaded SIMD vector execution.
  - Fluid chaining: calling `.pt` off any Pandas or Polars DataFrame enters `pt.DataFrame` on the first call, allowing subsequent chained verbs (`.by()`, `.mutate()`, `.filter()`, `.arrange()`, `.count()`, `.agg()`, `.pivot()`, `.plot()`) to be called directly without repeatedly invoking `.pt`.
  - Seamless universal reader `pt.read()` / `pt.scan()` with auto-detection of formats (`.parquet`, `.csv`, `.tsv`, `.jsonl`, `.ipc`, `.xlsx`) powered by Polars.
  - Native constructors: `pt(pandas_df)` or `pt(polars_df)` automatically detects and wraps tabular data into `pt.DataFrame`.
  - Effortless exports: `.to_pandas()`, `.to_polars()`, and `.to_clip()` (system clipboard export via Polars string serialization).
  - Preserved metadata and Pandas testing interoperability hooks (`pd.testing.assert_frame_equal` and `pd.melt`).
  - **Transparent Polars Verb Delegation**: `pt.DataFrame.__getattr__` dynamically forwards any Polars DataFrame/LazyFrame method (e.g. `.with_columns()`, `.slice()`, `.describe()`, `.explode()`) while auto-unwrapping `pt.DataFrame` inputs and auto-rewrapping Polars outputs to preserve fluent chaining.
- **First-Class `count` Verb Across Python Library & CLI**:
  - Introduced dedicated, first-class `count` verb across `DataFrame.count(*cols, sort=True, name="n")`, `GroupedDataFrame.count(sort=True, name="n")`, `pt.count(df, ...)`, Pandas and Polars `.pt.count(...)` accessors, and CLI flag `-count` / `--count`.
  - Intuitively defaults to sorting descending by the count column (`sort=True`) with output column `name="n"`, matching exploratory intuition.
  - Supports `sort=False` to preserve original encounter order, and `name="<name>"` to customize the count column name.
  - Calling `df.count()` without arguments outputs total row count in a single-row DataFrame.
  - Seamlessly integrates with single-shot grouping: `df.by("species").count()` or `pytae data.parquet -by species -count`.
  - Detects and cleanly rejects collisions where `name` matches an active grouping key with a friendly, actionable `ValueError`.
- **Canonical `count` Normalization in `agg`**:
  - `count` (and `count()`) is now the canonical operation name for row counting inside `agg()` and CLI `-agg`.
  - Supports custom destinations without awkward tautologies: `df.by("species").agg(total="count", avg_mass="body_mass_g:mean")` or string expressions `df.by("species").agg("total = count(), avg_mass = mean(body_mass_g)")`.
  - Preserves backward compatibility for `"n"`, `"n()"`, `"len"`, and `"size"` as aliases.
- **Zero-Data-Loss Safety Defaults**:
  - `df.dropna()`: bare call defaults to Zero-Data-Loss safety semantics (drops only 100% blank rows); targeted columns `df.dropna("a", "b")` drop rows missing any specified key (`how='any'`).
  - Differentiated float `NaN` and Arrow `null` cleaning via `drop_nans=True` (default), ensuring numeric floating-point `NaN` values are never missed.
  - `df.fillna()`: unified type-aware filling across numeric, string, boolean, and temporal columns.
  - Grouping and aggregation (`by`, `agg`, `pivot`, `freq`) default to `dropna=False`, ensuring missing, unclassified, or orphan records are never silently dropped.
- **Group-Aware & Proportion-Aware Row Slicing (`head` & `tail`)**:
  - `df.head()` and `df.tail()` (and standalone `pt.head()`, `pt.tail()`, and CLI `-head`, `-tail`) now provide comprehensive row slicing supporting:
    - Fixed row counts (`n=5`, `-head 5`).
    - Percentages and proportions (`prop=0.1`, `n="10%"`, `-head 10%`, `-head 0.1`).
    - Boundary tie-breaking (`with_ties=True`, `-head "3, ties=true"`).
    - Group awareness: `df.by("species").arrange("mass desc").head(3)` or `pytae penguins.parquet -by species -arrange "mass desc" -head 3`.
- **Native Polars Joins & Concatenation (`join`, `concat`)**:
  - `pt.join()`, `df.pt.join()`, `df.join()`: high-performance Polars join supporting inner, left, right, full, semi, anti, and cross joins, colon shorthand `on="left_key:right_key"`, auto-discovery of common join keys, and validation (`"1:1"`, `"1:m"`, `"m:1"`, `"m:m"`). Preserves `LazyFrame` query plans for predicate pushdown.
  - `pt.concat()`, `df.pt.concat()`, `df.concat()`: fast vertical and horizontal stacking with automatic schema mismatch handling (relaxed diagonal fallback) and automatic horizontal column deduplication.
- **Recoding & Advanced Window Functions in `mutate`**:
  - Categorical and value mapping via `mutate(status="map(code, {'A': 'Active', 'I': 'Inactive'})")`.
  - First and last window functions in grouped expressions: `df.by("id").mutate(first_val="first(val)", last_val="last(val)")`.
  - Multi-column transformations with `_` placeholder: `(col1, col2) = _ / 10`.
- **Reproducible Performance Benchmarks & Ecosystem Migration Guides**:
  - Dedicated comprehensive guides for migrating from [Pandas](docs/comparisons/comparison_to_pandas.md), [dplyr](docs/comparisons/comparison_to_dplyr.md), and [SAS](docs/comparisons/comparison_to_sas.md).
  - Self-contained, reproducible 5,000,000-row benchmark suite in [`docs/benchmarks/`](docs/benchmarks/README.md) (`run_benchmarks.py`, `benchmarks.ipynb`, and speedup visualizations).

### Removed & Breaking Changes ("One and Only One Obvious Way")
- **Complete Retirement of `pick` in Favor of Canonical `arrange().head()` / `arrange().tail()`**:
  - In adherence to *"One and Only One Obvious Way"*, the niche verb `pick` and CLI flag `-pick` have been completely removed across the Python library and CLI.
  - Slicing top records is simply `df.arrange("col desc").head(n)`.
  - Slicing bottom records is `df.arrange("col").head(n)` (or `df.arrange("col desc").tail(n)`).
  - Grouped extreme slicing is `df.by("g").arrange("col desc").head(n)`.
  - Calling `df.pick()`, `pt.pick()`, or CLI `-pick` raises an immediate, helpful redirect error guiding users to compose `arrange` and `head`/`tail`.
- **Removal of Obsolete `ungroup()`**:
  - In Polars and Pytae, `.by()` is an ephemeral, single-shot scoping context for the immediate next operation (`mutate()`, `agg()`, `count()`, `head()`, `tail()`).
  - Because grouping automatically clears upon operation completion and never persists on the resulting `DataFrame`, `ungroup()` was completely redundant and has been removed from `DataFrame`, accessors, and the public API.
  - Chaining from grouped calculations directly into whole-table calculations or new grouping keys works seamlessly without intermediate cleanup.
- **Clean Break: Eradication of `merge` in Favor of `join`**:
  - Renamed CLI flag `-merge` / `--merge` to `-join` / `--join` (`pytae -file "a.csv=a; b.csv=b" -join "left=a,right=b,on=id"`).
  - Eradicated `merge` keyword across Python library and CLI; use native `join` exclusively.
- **Zero-Data-Loss Safety Defaults Terminology**:
  - Standardized all documentation, docstrings, and error messages to use **"Zero-Data-Loss Safety Defaults"** (retiring internal "Option B" terminology).
- **Core Philosophy Standardization**:
  - Standardized core design philosophy across codebase, errors, and documentation on *"One and Only One Obvious Way"*.

## [3.9.0] - 2026-10-14

### Added
- **Native Vectorized Polars Execution Engine for CLI**:
  - Full multithreaded SIMD vectorization across readers and all core CLI verbs:
    - `-filter`: intervals, comparisons, set membership, string patterns.
    - `-select`: positive, slice, and negative exclusions.
    - `-arrange`: ascending/descending with nulls handling and spaced column names.
    - `-distinct`: deduplication with `keep=first|last|none`.
    - `-dropna`: row-level null drops.
    - `-rename`: fast column renaming.
    - `-pivot`: 1D, 2D, and whole-table pivot engine with rich metric expressions (`v="rev = sales:sum, orders = count"`), multi-func shorthand (`v="sales:[mean, sum]"`), optional `v` (defaults to row counts `'count'`), strict `f_v` fill parameter, and unprefixed 2D column headers for single metrics.
    - `-mutate`: AST expression compiler translating arithmetic, scientific notation (`1e6`), bracketed spaced columns (`[col name]`), `if_else`, functional `map()`, and `.over(by)` window functions into native Polars vector expressions.
    - `-pick`: extreme row selection (canonical verb replacing deprecated slice_max/min).
    - `-value_counts`: multi-column frequency counting with automated collision avoidance.
    - `-long` / `-wide`: fast unpivoting and 1-to-1 pivoting.
    - `-handle_missing`: type-aware vectorized null filling (mean/median/numeric, string fill & strip, preserving bool/datetime).
    - `-clean_columns`: vectorized header cleaning (strip, squeeze, fill, case, dedupe).
  - Native Polars readers for `.csv`, `.parquet`, `.txt`, `.jsonl` / `.ndjson`, and `.dat`.
  - Lazy dual-state caching in `_Pipeline` ensuring end-to-end vector execution without Pandas row materialization until final terminal display or plotting.
  - Transparent, resilient fallback to Pandas if any unsupported expression or construct is encountered.
  - 10x–20x performance improvement across CLI data processing tasks.
- **Pure Pandas Python Library**:
  - `pytae` Python library (`import pytae as pt`, `df.pt`) is 100% Pandas-based with zero Polars import overhead. Polars is exclusively isolated to the CLI pipeline.
- **Native Polars SQLContext**:
  - Replaced DuckDB in CLI multi-file `-sql` with native `polars.SQLContext`, eliminating external SQL dependencies and running queries directly on Polars DataFrames in memory.
- **CLI Native Boxed Tables & Auto-TTY Formatting**:
  - Direct Polars terminal table formatting when stdout is a TTY.
  - Clean TSV/whitespace streaming when piping to other tools or redirecting to files.
  - Silent deprecation of `-pretty` (rendered unnecessary by automatic TTY detection).
- **Fixed `-pick` Interaction with `show_all`**:
  - Ensured standalone `-pick` correctly suppresses full-dataset display without requiring an explicit `-head`.

### Removed & Breaking Changes ("One and Only One Obvious Way")
- **Eradicated `-slice_max` and `-slice_min` CLI flags**:
  - Eradicated completely in CLI; use `-pick "col desc"` or `-pick "col asc"` exclusively.
- **Removed `-group_by` in multi-file CLI**:
  - Removed in favor of canonical `-by`.
- **Strict `f_v` Fill Parameter in Pivot**:
  - Standardized on `f_v` exclusively across `pt.pivot()`, `df.pt.pivot()`, and CLI `-pivot`. Legacy aliases `fill` and `fill_value` are rejected with clear errors.
- **Pivot Column Header Naming**:
  - Single-metric 2D pivots no longer prefix column headers derived from `c` (e.g. `2020`, `2021` instead of `sales_sum_2020`). Prefixing is strictly reserved for multi-metric pivots (`len(metrics) > 1`).

## [3.8.4] - 2026-10-12

### Added
- **CLI Pipeline Timing & Benchmarking (`-time [N]` / `--time [N]`)**:
  - Bare `-time` (or `-time 1`) runs the pipeline once, prints normal output, and appends `Elapsed (1 run): <ms> ms`.
  - `-time N` (e.g., `-time 10` or `-time 1000`) runs the pipeline `N` times (printing normal stdout on the first run and suppressing duplicate stdout on runs `2..=N`) and prints `Elapsed (N runs): avg <ms> ms | min <ms> ms | max <ms> ms | total <ms> ms`.
  - Added dedicated CLI keyword help (`pytae -h time`).

## [3.8.3] - 2026-10-11

### Added
- **Multi-Column Transformations in `mutate` (`(col1, col2) = ...`)**:
  - Support transforming multiple columns simultaneously in both Python library `pt.mutate()` / `df.pt.mutate()` and CLI `-mutate`.
  - Placeholder `_` represents the current column being transformed:
    - In-place mutation: `(bill_length_mm, bill_depth_mm) = _ / 10`
    - Suffix / prefix column generation: `(bill_length_mm, bill_depth_mm)_cm = _ / 10`
    - Dynamic column selector predicates: `(startswith=bill_) = _ / 10`, `(dtype=numeric) = (_ - mean(_)) / std(_)`
- **Isolated Documentation Testing & Automation Tool**:
  - Added `scripts/update_doc_outputs.py` for headless execution in isolated temporary environments with pre-loaded sample datasets (`penguins`, `tips`, `titanic`, `diamonds`, `mpg`, `flights`).
  - Automatic conversion of tabular DataFrame outputs into native GitHub-Flavored Markdown (GFM) scrollable tables (`| col1 | col2 | ... |`).
  - Full output parity across all 31 Markdown documentation files in `docs/` and `docs/cli/`.

### Removed & Breaking Changes ("One and Only One Obvious Way")
- **Removed `qry` from Library and CLI**:
  - `pt.qry()`, `df.pt.qry()`, and module `pytae.qry` have been completely removed.
  - The CLI `-qry` / `--qry` flag has been removed. Passing `-qry` now produces an immediate clear error directing users to `-filter`.
  - Canonical row filtering is strictly `pt.filter()` / `df.pt.filter()` / `-filter`.

## [3.8.2] - 2026-10-07

### Added
- **`keep` Control in CLI `-distinct`**:
  - `-distinct` now supports `keep=` spec tokens: `keep=first` (default), `keep=last`, and `keep=false` (or `keep=none`).
  - Examples: `pytae penguins.parquet -distinct "species,island,keep=last"` or `pytae events.parquet -distinct "keep=last"`.

### Removed & Breaking Changes ("One and Only One Obvious Way")
- **Removed `dedupe` Backward Compatibility**:
  - The legacy `dedupe` function (`pt.dedupe`), DataFrame accessor method (`df.pt.dedupe`), and CLI flag (`-dedupe`) have been completely removed without backward compatibility.
  - Passing `-dedupe` on the CLI produces an immediate clear error directing users to `-distinct`.
  - Canonical deduplication is strictly `pt.distinct()` / `df.pt.distinct()` / `-distinct`.

## [3.8.1] - 2026-10-07

### Added
- **Standalone Grouping Verbs (`pt.by()`, `pt.ungroup()`)**:
  - Introduced standalone `pt.by(df, *cols)` / `df.pt.by(*cols)` and `pt.ungroup(df)` / `df.pt.ungroup()`.
  - Non-destructive execution: returns a shallow copy with isolated grouping metadata, preserving the input DataFrame unchanged.
- **Modernized Canonical Verbs (`filter`, `pick`, `distinct`)**:
  - `pt.filter()` / `df.pt.filter()` and CLI `-filter`: Canonical row filtering verb (with backwards-compatible `qry` deprecation alias).
  - `pt.pick()` / `df.pt.pick()` and CLI `-pick`: Canonical extreme row selection with `order='max'` and `order='min'` (with `slice_max`/`slice_min` deprecation aliases).
  - `pt.distinct()` / `df.pt.distinct()` and CLI `-distinct`: Canonical row deduplication verb (with `dedupe` deprecation alias).
- **Parquet & I/O Grouping Isolation**:
  - Automatic stripping of `_pt_by` metadata on write and read boundaries to prevent accidental grouping persistence across file serialization.

### Changed & Deprecated ("One and Only One Obvious Way")
- **Disallowed `by=` in Verbs**:
  - Verbs (`mutate`, `pick`, `agg`, `slice_max`, `slice_min`) strictly reject `by=` arguments with an explicit `TypeError` instructing users to use `pt.by(...)` or `.pt.by(...)`.
  - Terminal/collapsing verbs (`agg`) and slicing verbs (`pick`) automatically clear active grouping on output.
- **Notebook Multi-Line Pipeline Standards**:
  - All interactive documentation notebooks standardized so every chained method call starts on its own line.

## [3.8.0] - 2026-10-05

### Added
- **Row Sorting Verb (`arrange`)**:
  - Added `pt.arrange(df, *cols)` / `df.pt.arrange(*cols)` in the Python library and `-arrange SPEC` in the CLI.
  - Supports column reordering with explicit direction (`asc`, `desc`), leading minus shorthand (`-col`), and bracket notation `[col name]` for column names containing spaces.
- **Group-Aware Slicing Verbs (`slice_max`, `slice_min`)**:
  - Added `pt.slice_max(df, order_by, n=1, by=...)` / `df.pt.slice_max(...)` and `pt.slice_min(...)` / `df.pt.slice_min(...)`.
  - Added CLI flags `-slice_max SPEC` and `-slice_min SPEC` supporting `col:N`, `col,N`, `col,n=N`, and bracket notation `[col name]:N`.
  - Fully group-aware when combined with `-by` (or `by=...` in Python), returning the top/bottom records within each group.
- **Top-Level `-dropna [COLS]` in CLI**:
  - Consolidated row-filtering missing value drops to `-dropna [COLS]` matching pandas `df.dropna(subset=...)`.
  - Scoped `dropna=bool` remains supported inside `-pivot` and `-agg` specs.
- **Deduplication Flag (`-dedupe`)**:
  - Added CLI flag `-dedupe [COLS]` to drop duplicate rows across the intermediate DataFrame (or a specific column subset).

### Deprecated & Removed ("One and Only One Obvious Way")
- **`agg_df` $\rightarrow$ `agg`**:
  - Removed `df.pt.agg_df()` in favor of `df.pt.agg()` and `pt.agg()`. `df.pt.agg_df()` raises an explicit, helpful `AttributeError`.
  - Removed CLI `-agg_df` in favor of canonical `-agg`. Passing `-agg_df` yields a fatal CLI error pointing to `-agg`.
- **`-query` $\rightarrow$ `-qry`**:
  - Removed CLI `-query`. Passing `-query` raises an informative error pointing to `-qry`.
- **`-sort_by` / `-sort` $\rightarrow$ `-arrange`**:
  - Removed CLI `-sort_by` and `-sort`. Passing either raises an informative error pointing to `-arrange`.
- **`-unique` $\rightarrow$ `-dedupe`**:
  - Removed CLI `-unique`. Passing `-unique` raises an informative error pointing to `-dedupe`.
- **`-drop_na` $\rightarrow$ `-dropna`**:
  - Removed CLI `-drop_na`. Passing `-drop_na` raises an informative error pointing to `-dropna`.

## [3.7.3] - 2026-10-04

### Added
- **Transposed Summary (`glimpse`)**:
  - Added `-glimpse` to the CLI and `df.pt.glimpse(width=None)` / `pt.glimpse(df)` to the Python library (inspired by `dplyr::glimpse` and Polars).
  - Provides a transposed overview of rows count, columns count, column data types, and inline sample values.
  - In Python, returns the original DataFrame `self` for non-destructive inspection mid-pipeline.
- **Auto-Pipe Detection (CLI)**:
  - `pytae` automatically detects when data is piped via standard input (`stdin`) or redirected via shell, eliminating the requirement to pass a trailing `-` (e.g. `cat file.csv | pytae -head 5` works directly).
  - Explicit `-` continues to be fully supported for standard unix pipeline workflows.
- **Clipboard Ingestion (`pytae clip`)**:
  - Added `clip` as the canonical input target (`pytae clip [flags...]`).
  - Reads tabular data directly from the system clipboard into the pipeline via `pd.read_clipboard()`, with optional delimiter override via `-dlim`.
  - Strictly adheres to the "one and only one obvious way" philosophy: backward compatibility aliases `from_clip` and `clipboard` are removed.
- **Dedicated Row-Dropping Flag (`-drop_na`)**:
  - Added `-drop_na [COLS]` to the CLI pipeline.
  - Bare `-drop_na` drops rows containing `NaN` across any column; `-drop_na col1,col2` drops rows where specified columns are `NaN`.
  - Runs in the cleaning/filtering stage before aggregations and transformations.

## [3.7.2] - 2026-10-04

### Fixed
- **Documentation & PyPI Link Targets**:
  - Converted relative links in `readme.md` to absolute GitHub URLs so that documentation and Jupyter tutorial links resolve correctly on PyPI.

## [3.7.1] - 2026-10-04

### Documentation
- **Explicit Literal Constants with `pt.lit()`**:
  - Clarified that `pt.lit("str")` is used exclusively in Python `pt.mutate()` when assigning string constants that match existing column names to avoid column aliasing.
  - Clarified that `pt.lit()` is never required in the CLI or inside conditional expressions (`if_else`, `case_when`).

## [3.7.0] - 2026-09-29

### Added
- **2D Pivot Tables (`pt.pivot()` and CLI `-pivot`)**:
  - Full multi-dimensional Excel-style pivot table engine with universal `r`, `c`, `v`, `a` vocabulary.
  - Automatically resets index to standard `RangeIndex(0, 1, 2, ...)` with flat 1D string column headers.
  - Returns `int64` standard integers for count aggregations (`a="n"` / `a="size"`), with empty intersections filled as `0`.
  - Value column `v` is optional for row counts (`a="n"`).
  - Unobserved groupings across MultiIndexes are cleanly filtered without generating artificial Cartesian product rows.
  - Preserves hierarchical outer column keys across multi-column pivots (e.g. `2023_Q1`).
  - Validates duplicate dimensions in `r`/`c` and duplicate values in `v`.
- **Plotter Enhancements & Modernization**:
  - `Plotter.finalize()` accepts `title`, `xlabel`, `ylabel`, `tight_layout`, and stylesheet names via `style=`.
  - Added chainable `Plotter.show()` method for interactive inspection.
  - Supports plotting wide data directly with optional `y` (e.g. `df.pt.plot(kind="barh", x="day")`).
  - Seamlessly handles integer column coordinates when column index is integer-typed.
  - Safely links `sharex`/`sharey` across 3+ axes in mosaic layouts.
- **Aggregation & Reshaping**:
  - `agg_df` accepts comma-separated grouping strings (e.g. `by="day,sex"` or `by="species,island"`).
  - `wide()` supports reshaping when all columns are partitioned into `c` and `v` (no id columns).
  - `long()` supports bracketed multi-word column names in `cols` and `id_vars`.

### Changed & Refactored
- **Plotter Simplified (Path A)**:
  - Removed implicit aggregation and `aggfunc=`/`aggregate=` parameters from `Plotter`.
  - `Plotter` focuses exclusively on clean visualization—aggregate first with `df.pt.agg()` or `df.pt.pivot()`.
- **Strictly Honest Error Handling Principle**:
  - Standardized on *"Be generous in what you accept, but strictly honest when ambiguous"*.
  - Replaced magical column renaming with clear, descriptive `ValueError` and `TypeError` exceptions.
  - `agg_df` checks for duplicate output column names and collisions with grouping columns.
  - Grouped KDE/density requires at least 2 non-null observations per group, raising `ValueError` on singletons.
  - Validates that `by` column exists across all plot kinds (`line`, `bar`, `barh`, `area`, `scatter`, `kde`, `hist`, `box`).
  - CLI `-plot` wraps user errors cleanly with exit code 2.
  - `safe_reset_index()` raises `ValueError` when an index level name collides with an existing column.
  - `long()` raises `ValueError` if `cols` and `id_vars` overlap.
  - `wide()` raises `ValueError` if `c == v` or if `c`/`v` are in `index`, and strictly limits to 1-to-1 reshaping.
  - `qry()` raises `ValueError` when non-numeric interval bounds are passed to numeric columns.
  - `-rename` rejects conflicting mappings for the same column with a clear error.
  - `-value_counts` fails cleanly when both `count` and `n` exist in columns.
- **Uniform `dropna=False` Default**:
  - Standardized `dropna=False` default across all operations (`pivot`, `wide`, `agg`, `mutate`, `freq`, `value_counts`, and plotting).
  - When `dropna=True` is passed to `Plotter`, NA values in `x` or `by` are dropped cleanly before reshaping/plotting across heatmap, line, bar, barh, and area.

## [3.6.0] - 2026-09-27

### Breaking Changes
- **Grouped Mutations (`group_x` removed)**:
  - Folded grouped window mutations directly into `pt.mutate(df, by=...)` / `df.pt.mutate(by=...)`.
  - `group_x` is completely eliminated from the package namespace, DataFrame accessor, and CLI flags.
- **CLI `-drop` flag retired**:
  - Retired `-drop` in favor of unified negative column selection on `-select` (e.g. `-select -col1,-col2` or `-select exclude=col1,col2`).
- **CLI output routing unified under `-o, --output`**:
  - Removed redundant `-convert` and `-to_clip` flags.
  - `-o <filename>.<ext>`: exports to explicit file path (format inferred from extension: `csv`, `tsv`, `parquet`, `json`, `jsonl`, `xlsx`).
  - `-o <format>`: in-place conversion adjacent to source file (`csv`, `parquet`, `json`, `jsonl`, etc.) or batch conversion for glob matches (e.g. `pytae 'data/*.parquet' -o csv`).
  - `-o clip` / `-o clipboard`: copies result to clipboard while suppressing stdout.
  - Terminal non-DataFrame inspection flags (`-shape`, `-cols`, `-dtype`, `-nulls`, `-info`) are barred from tabular file export but support clipboard copy via `-o clip`.
- **Aggregation syntax standardized**:
  - Unified on `by=` parameter across library (`pt.agg(df, by="category", ...)`) and CLI (`-by category -agg ...`), deprecating auto-grouping and legacy pandas agg syntax.
- **Python Library Crosstab**:
  - Removed `pt.crosstab` from the Python library API in favor of pandas native `pd.crosstab` while keeping and expanding `-crosstab` in the CLI.

### Added
- **Library Verbs**:
  - `pt.mutate()` / `df.pt.mutate()`:
    - Added `by=` parameter for grouped window mutations.
    - Added `dropna=` keyword argument for grouped mutations to cleanly align output lengths with missing groups.
    - Accepted positional string expressions (`pt.mutate(df, "rev = price * qty")`) and plain dictionaries (`pt.mutate(df, {"rev": "price * qty"})`) alongside `**kwargs`.
  - `pt.select()` / `df.pt.select()`:
    - Support for negative column selection (e.g. `pt.select(df, "-col1", "-col2")`).
    - Added `exclude=` keyword argument for column exclusion.
    - Support `pt.everything` / `everything()` as either class or callable instance.
  - `pt.handle_missing()` / `df.pt.handle_missing()`:
    - Preserves categorical dtypes.
    - Added `numeric_fill` parameter for custom numeric placeholder replacement.
    - Added `cols=` parameter to target missing value imputation on specific subsets of columns.
  - `pt.shape` (`long()` / `wide()`):
    - `long()` supports melting non-numeric columns via explicit `cols` and `id_vars`.
    - `wide()` supports explicit index specification.
  - `safe_reset_index()` utility:
    - Safely resets DataFrame index, raising an informative ValueError if an index level name collides with an existing column to prevent ambiguous duplicate headers.
  - Standardized bracket syntax (`[Column Name]`) across all verbs and queries for columns with spaces and special characters.
  - Type checking: Added `py.typed` marker (PEP 561 compliance) for strict type checker integration.
- **CLI Features**:
  - Output directory `-od <DIR>`: directs outputs to a target directory with automatic stem collision avoidance.
  - Transparent gzip compression when output extension ends in `.gz` (e.g. `-o data.csv.gz`).
  - Dataset diffing via `-diff <other_file>` to compare schema and data between two datasets.
  - Streaming & chunked IO via `-chunk_size <N>` and `-progress [N]` progress bars.
  - Parquet metadata inspection via `-meta` without reading the entire dataset.
  - Built-in terminal pager `-p` for long and wide tabular outputs.
  - Unquoted wildcards and multiple positional files support for multi-file operations.
  - Enhanced `-crosstab`: added percentage calculations, margins, formatting, and row index preservation for downstream chaining (`-sort_by`, `-qry`, `-select`, `-head`).
- **Plotting Subsystem**:
  - Auto-faceting support for wrapped subplots and grid layouts.
  - Standalone `pt.finalize(**kwargs)` function for post-processing matplotlib figures.
  - Support for dictionary-based line styling and width mapping with integer/non-string series keys (`style={0: '--'}`).
- **Documentation & Testing**:
  - Modularized CLI guides into dedicated feature guides in `docs/cli/`.
  - Normalized all documentation filenames to lowercase (`readme.md`, `changelog.md`, `contributing.md`, `library.md`, `plotting.md`).
  - Added automated notebook runner `scripts/run_notebooks.py` covering all 8 tutorials across `docs/library/` and `docs/plotting/`.
  - Added full reference manual in `reference/pytae_reference.txt`.

### Fixed
- Fixed scalar conditions in `if_else` and `case_when` returning 0-d numpy arrays that boxed into length-1 Series, causing NaNs on remaining rows.
- Fixed duplicate column collisions on `_write_jsonl` and `sample` when exporting crosstab DataFrames.
- Fixed duplicate `is_clip` check in CLI `-crosstab` that overwrote rounded clipboard copies with raw unrounded values.
- Fixed clipboard export in `-head` and `-tail` to include row labels when working with indexed tables.
- Fixed `finalize()` font size reset on tick parameters to apply across both x and y axes after spine displacement.
- Fixed `qry()` handling for multiple conditions on the same column without overwriting previous conditions.
- Fixed delimited file readers scanning entire files for shape/dtype discovery when quoted newlines were present.
- Fixed heatmap numeric cell annotation contrast and luminance thresholding.
- Fixed duplicate row index collisions in grouped histogram and density plots.


## [3.5.2] - 2026-09-24

### Breaking Changes
- `to_clip()` has been removed from the package namespace (`pt.to_clip()`) and DataFrame accessor (`df.pt.to_clip()`). Clipboard copying is now attached directly as methods on `pd.DataFrame.to_clip()` and `pd.Series.to_clip()` upon `import pytae`, allowing direct calls like `df.to_clip()` and `df.head().to_clip()`.

### Added
- First-class `df.to_clip()` and `s.to_clip()` methods attached directly to `pd.DataFrame` and `pd.Series` on `import pytae`, restoring convenient clipboard copying without needing `.pt.` (`df.to_clip()` / `df.head().to_clip()`).
- Documented handling of spaced column names across verbs in `README.md` and `docs/LIBRARY.md` (dictionary unpacking for creation, bracketed/backtick identifiers for formulas).
- Added optional extras (`pytae[plot]`, `pytae[sql]`) to the `Install` section and added a Key Conventions & Syntax Cheat Sheet table in `README.md`.

## [3.5.1] - 2026-09-23

### Added
- Flexible argument support in `pt.qry()` and `df.pt.qry()`: accepts positional string expressions (e.g. `df.pt.qry("bill length mm > 40")`) and plain dictionaries (e.g. `df.pt.qry({"bill length mm": "> 40"})`) for querying columns with spaces without dictionary unpacking, alongside `**kwargs`.
- First-class CLI `-rename` support: can be used standalone or anywhere in a pipeline without requiring `-convert`.

### Changed
- Consolidated `docs/FLAGS.md` into `docs/CLI.md` with an integrated "Which flag should I use?" decision guide, polarity chaining patterns, and `c=`/`v=`/`a=` parameter conventions.

## [3.5.0] - 2026-09-22

### Breaking Changes
- **Python library: Strict keyword arguments only** for `qry()`, `mutate()`, and `agg_df()`.
  - Positional dictionaries or strings now immediately raise a helpful `TypeError` instructing users to use keyword arguments (e.g. `df.pt.mutate(bmi='...')`, `df.pt.qry(col='> 5')`, `df.pt.agg_df(body_mass_g='mean')`). File loading via `@filename.txt` remains supported as positional string.
  - Removed dictionary acceptance across `qry()`, `mutate()`, and `agg_df()`.
- **CLI: Strict separation between assignments (`=`) and translation mappings (`:`):**
  - Assignments (`-mutate`, `-agg_df`, `-qry`) strictly require `=`. Colon (`:`) is rejected and raises an informative error.
  - Translation mappings (`-rename`, `-replace_values`'s `v=`) strictly require `:` (`old:new`). Equals (`=`) is rejected and raises an informative error, directly matching Python dictionary syntax (`{'old': 'new'}`).

### Changed
- Library verbs are package functions (`import pytae as pt` then `pt.select(df, ...)`)
  **and** a DataFrame accessor (`df.pt.select(...).pt.agg_df(...)`). Mix with pandas
  methods: `df.rename(...).pt.agg_df(...)`. Notebooks use the accessor chain.
- Notebook formatting standard: every method call in a chain begins on its own line across all notebooks.

### Added
- `docs/FLAGS.md` — one-page "which flag?" card. Pytae kwargs stay `c=` / `v=` / `a=`.
- Ruff in CI (`ruff check src tests`) and mypy on 3.12 (`mypy` over `src/pytae`).
- `df.pt` DataFrame accessor; `@` locals in `df.pt.mutate()` resolve in the calling scope.
- Library `pt.sql(df, query)` / `df.pt.sql(query)` — same duckdb/`data` table as CLI `-sql`
  (`pip install pytae[sql]`). Extra keyword frames register as extra tables. Supports
  loading queries from `@query.txt` and bracketed/backtick column identifiers (`[col a]`, `` `col a` ``).
- Enhanced `pt.mutate()` / `df.pt.mutate()`:
  - Clean keyword arguments syntax (`col="expr"`, `col=callable`, or constants).
  - Supports loading mutation specs from file (`@specs.txt`), multiline specs, and comment lines starting with `#`.
  - Added built-in `coalesce(*cols, default)` functional helper for first non-null resolution.
  - `case_when()` now supports `default=` keyword argument and flat alternating pairs (`case_when(c1, v1, c2, v2, default=d)`).
  - Bracketed identifiers (`[col a]`) and backticks (`` `col a` ``) are now fully supported in Python eval fallback mode.
  - Added explicit `params=` dictionary for passing scoped variables without global/frame inspection.
- Enhanced `pt.agg_df()` / `df.pt.agg_df()`:
  - Accepts column keyword arguments directly (e.g. `df.pt.agg_df(body_mass_g="mean", count="n")`), with group columns and aggregated output columns following argument order.
- CLI enhancements:
  - Standardized on `=` for assignments (`-mutate`, `-agg_df`, `-qry`) and strict `:` for mappings (`-rename`, `-replace_values`).
  - `-sql` and `-mutate` support loading queries/specs from quoted and unquoted files (`@query.txt`, `'@query.txt'`) with relative, absolute, and Windows backslash paths.
  - `-sql` supports bracketed column names (`[col a]`).
  - `-qry` supports direct comparison expressions (`col > 5`), operator prefixes (`col = > 5`), and assignment delimiters (`col= > 3500`, `col=>3500`, `col=3500`).
  - `-concat` and `-merge` support unquoted comma-separated lists (`frames=a,b,c`, `on=id:id,code:code`).

## [3.4.3] - 2026-09-20

### Added
- CLI `-drop`: subtract exact column names at that point in the pipeline (`df.drop(columns=...)`).
  Names only — no `dtype=` / `contains=` / `regex=` / slices (those stay on `-select`). Remaining
  columns keep their order. Repeatable; missing names error with a typo hint; dropping every
  remaining column is an error.

### Documentation
- `docs/CLI.md`: `-mutate` example for string concat via `species.str.cat(island, sep='_')`
  (pandas `eval()` does not support `+` for strings).

## [3.4.2] - 2026-09-20

### Changed
- CLI specs are two families: **kwargs** (`key=value`, quote a value only when it contains a
  comma) and **names/mappings** (`a,b` lists and `name: payload` for `-qry`/`-mutate`/`-rename`
  / slices). Examples, help, and `docs/CLI.md` follow that; simple values are unquoted.
- `-sort_by` is one spec (`-sort_by "species,body_mass_g desc"`), not a column list plus a
  sibling `asc`/`desc` argv token.
- `-agg_df` no longer accepts Python list/dict literals. Use a name (`mean`), a comma list
  (`mean,sum`), or a mapping (`body_mass_g: mean, n: n`).
- `-dropna` is the only NA-key switch for `-group_x` and `-wide` as well (the `dropna=` spec
  keys are gone). `-group_x`'s undocumented `observed=` CLI key is gone too.
- `mutate()` / `-mutate` `case_when()`: the catch-all is a last argument with no colon
  (`case_when(x >= 4500: 'large', x >= 3500: 'medium', 'small')`), like SQL ELSE, not
  `True: 'small'`.

## [3.4.1] - 2026-09-20

### Changed
- CLI: an `unrecognized arguments: ...` error (typically caused by forgetting to wrap a
  multi-word `-select`/`-qry`/`-mutate`/etc. spec in shell quotes, so the shell splits it
  into extra argv tokens) now includes a hint to wrap the whole spec in quotes, when the
  leftover tokens look like plain words rather than another `-flag`. `docs/CLI.md`'s
  Quoting conventions section now explains the two separate layers of quoting (shell vs.
  pytae's own internal syntax) and fixes an inaccurate `-select` table row that implied
  quoting was required for column names with spaces (it never was — only an embedded
  comma requires it). CLI examples now wrap every `-select` spec in `""` the same
  way as `-qry`/`-mutate` (still optional when the spec has no spaces; one
  counterexample in Quoting conventions is left unquoted on purpose).

## [3.4.0] - 2026-09-20

### Added
- `mutate()` / `-mutate`: create or overwrite columns from a `qry()`-style spec string, each entry evaluated in order via pandas `eval()` — a plain formula per column, no lambda required (e.g. `df.mutate("bmi: body_mass_g / bill_length_mm ** 2")`, or `-mutate "bmi: body_mass_g / bill_length_mm ** 2"` on the CLI). Entries are `"new_col: expression"`, comma-separated for multiple in one call; quoting the key is optional (matches `-qry`), but column names *inside* the expression must stay unquoted, since `eval()` treats a quoted name as a string literal, not a column reference. Later entries can reference columns derived by earlier entries in the same call. New `notebooks/mutate.ipynb` walkthrough.
- `mutate()` / `-mutate`: dplyr-style `if_else(condition, true_value, false_value)` and `case_when(cond1: val1, cond2: val2, ..., True: default)` expression forms, e.g. `df.mutate("weight_class: if_else(body_mass_g > 4000, 'heavy', 'light')")` or `df.mutate("size_class: case_when(body_mass_g >= 4500: 'large', body_mass_g >= 3500: 'medium', True: 'small')")`. These are detected by name and evaluated via `np.where()`/`np.select()` instead of `eval()` (which cannot express conditionals). `case_when()` conditions are checked in order, first match wins; the literal `True` is an optional catch-all default (matches dplyr's `TRUE ~ default`) and must be listed last — unmatched rows are `NaN` without it. Branches with incompatible dtypes (e.g. a string branch and a numeric branch) fall back to an object array instead of crashing with numpy's `DTypePromotionError`.
- `mutate()`: expressions can reference a local variable from the calling scope with an `@` prefix (e.g. `df.mutate("heavy: body_mass_g >= @threshold")`), matching pandas `eval()`/`query()`'s own `@` convention. Library-only — `-mutate` on the CLI now gives a dedicated error naming this (`@` locals aren't available there since the CLI has no user Python scope to resolve them against).
- `qry()` / `-qry`: new tuple-condition operators — `('startswith', v)`, `('endswith', v)`, `('contains', v)`, `('regex', pattern)` for string matching (backed by pandas' `.str` accessor; missing values never match, `na=False`; `'contains'`/`'regex'` both search anywhere in the string like `re.search`, `'regex'` is `'contains'` with `regex=True`; `startswith`/`endswith` also accept a list of prefixes/suffixes), plus one-element-tuple null checks `('isna',)`/`('notna',)`. E.g. `df.qry({"species": ("startswith", "Ad")})` or `-qry "species: ('startswith', 'Ad')"` on the CLI.
- `Plotter.facet(df, by, ncols=None, **plot_kwargs)`: build a small-multiples grid, one axis per distinct value of `by`, plotting the same chart (`x=`/`y=`/`kind=`/etc.) on each group's own subset of rows. Grid defaults to a roughly square layout (`ceil(sqrt(n))` columns) when `ncols=` is omitted; when the group count doesn't tile the grid exactly (e.g. 5 groups in a 2-column grid needs 3 rows, one cell left over), the leftover cell(s) are left blank rather than becoming empty/unused axes. Each facet's axis is keyed by its group's stringified value (e.g. `plotter.axd["Adelie"]`) and titled with it by default (`titles=False` to disable); a `category`-dtype `by=` column keeps its own defined category order instead of being sorted (`sort=False` for first-appearance order on a plain column). `plotter.df` is restored to the full input frame afterward (not left as just the last group's subset); `ncols` less than 1 raises a clear error. Returns a regular `Plotter` — chain `.finalize()` etc. as usual. New docs/PLOTTING.md "Faceting" section.
- `Plotter`: each plot kind now validates its own required kwargs up front (e.g. `kind="scatter"` needs `x=`/`y=`, `kind="pie"` needs `by=`/`y=`, `kind="hist"`/`kind="kde"`/`kind="density"` need `column=` only — `by=` is optional for a single-column density, matching `hist`) and raises a clear `ValueError` naming what's missing, instead of a cryptic pandas `KeyError` surfacing later from deep inside pivoting.
- `Plotter.save(path, **kwargs)`: thin chainable wrapper around `fig.savefig(path, **kwargs)`.
- `Plotter.supported_kwargs(kind)`: lists which kwargs are ignored (with a warning) for a given plot kind, plus pytae's own control kwargs (`on=`, `print_data=`, `clip_data=`, `aggregate=`, …) that are never forwarded to pandas.
- `Plotter.finalize(style=True)`: set `style=False` to skip pytae's opinionated spine-hiding/blank-axis tick cleanup and leave matplotlib's own defaults untouched.

### Changed
- `Plotter` internals: the duplicated per-kind "filter kwargs + warn about unsupported ones" boilerplate across `_plot_scatter`/`_plot_hexbin`/`_plot_pie`/`_plot_line`/`_plot_other`/`_plot_density`/`_plot_hist` is now driven by one `_KIND_SPECS` table + a shared `_prepare_plot_kwargs()` helper — no behavior change, just less duplicated code (also fixes `_plot_other` computing the same pivot twice). `_adjust_ticks_and_spines()` now detects a blank/unplotted axis via matplotlib's own `Axes.has_data()` instead of pattern-matching its default tick label text (`['0.0', '0.2', ..., '1.0']`), which could previously misfire if real data happened to span exactly that range.
- `.dat` files now default to `latin-1` encoding (both reading and writing) instead of falling through to pandas' own inference. `.txt`/`.csv` are unaffected (still pandas' default inference); `-encoding`/`encoding=` still override it explicitly either way.
- `-clean_columns`'s `strip_special` now keeps the `fill` character in place instead of stripping it (it already removed all other punctuation, including quotes) — e.g. `-clean_columns "strip_special,fill='-'"` keeps `-` while still removing quotes/`%`/`$`/etc.
- New Quoting conventions section in `docs/pytae.md` summarizing where quoting matters (protecting an embedded comma/colon) vs where it's just optional/harmless.

### Documentation
- `notebooks/plotter.ipynb` significantly expanded: one clean example per plot kind on a different bundled dataset each, `aggregate=False`/`dropna=` controls, faceting variations (`sort=False`, category-dtype order, `titles=False`), per-axis legends, mosaic as a list-of-lists, an error-handling cookbook, and a "post-plot manipulation" section covering real-world dashboard patterns (building a mosaic by looping over groups, custom tick formatting, per-axis-type y-limits/percent formatters, reference lines that still land in a consolidated legend, mirrored/diverging-bar tick relabeling) plus general matplotlib fine control (data labels on bars, highlighting a single bar, shaded regions with annotated peaks, and an embedded inset zoom `Axes`).
- `docs/PLOTTING.md`'s "Enhancing a plot after finalize()" section expanded with worked examples for per-axis-type branching and data-labels/highlighting/annotations, matching the notebook.

### Performance
- `-sql`: when it's the first thing to touch the view, duckdb now scans the source `.parquet`/`.csv`/`.txt`/`.dat` file **directly** instead of first materializing it through pandas — measured ~2-4x faster on a 5M-row benchmark (parquet: ~1.5s → ~0.5s; CSV: ~2.5s → ~0.6s), and correctness-verified identical results. Falls back to the previous pandas-backed-view behavior (unchanged) when something earlier in the pipeline already ran, `-progress` was passed, the source is `.sas7bdat` (no native duckdb reader), or a non-UTF-8 `-encoding` was given.

### Fixed
A full-repo review (`.grok/full-review-2026-09-20.md`) surfaced ~20 issues; all were reproduced, verified, and fixed in this pass:
- `handle_missing()` no longer corrupts non-string `object` columns (e.g. bool/mixed-Python-object columns): only columns actually holding strings (including pandas' own dedicated string dtype) get `fillna`/`.str.strip()`; `fillna(0)` is now scoped to numeric columns only, so datetime/bool columns are left alone.
- `select(dtype="numeric"/"non_numeric")` and `exclude_dtype="numeric"` now include unsigned integers (`uint8/16/32/64`), matching pandas' own `select_dtypes(include="number")`.
- `select(dtype="datetime")` now includes timezone-aware datetime columns, not just naive ones.
- `select(dtype=(...))` (a tuple) is now accepted like a list, instead of raising `UnboundLocalError`.
- A column name containing `:` (e.g. `"a:b"`) is now matched exactly before `:` is treated as slice syntax.
- Integer column names no longer crash `select(contains=/startswith=/endswith=)` or `clean_columns()` — names are coerced to `str` first, same as the existing `regex=` path.
- `agg_df([...])` (single remaining aggregation, list form) now raises a clear error instead of silently overwriting a real column named `n` with row counts, when both are requested together.
- `clean_columns(dedupe=True)` no longer emits new duplicate names — a generated `_N` suffix is skipped if it collides with an existing column.
- `group_x()` now raises a clear error instead of silently overwriting an existing `n`/`x` column, and raises a friendly message (instead of pandas' raw `"No group keys passed!"`) when there are no non-numeric columns to group by and none were given explicitly.
- `replace_values(..., exact=False)` on a non-string column now raises a clear error instead of crashing with a raw `TypeError` (or silently no-op-ing).
- `-nrows` is no longer ignored by `-head`/`-tail`: both now route through the same `nrows`-aware load path when `-nrows` is set.
- Reading an empty parquet file with `-progress` or `-nrows` set no longer drops the column schema.
- CSV/TXT `shape()` (and therefore `-tail`) no longer miscounts rows when a field contains an embedded newline inside quotes; row counting now goes through the real CSV parser instead of counting raw physical lines. An empty CSV/TXT file now raises a friendly `ValueError` instead of pandas' raw `EmptyDataError`.
- `-merge how=cross` no longer requires `on=` (pandas cross joins don't take one); passing `on=` together with `how=cross` is now a clear error instead of a confusing pandas failure.
- `Plotter`'s pie chart no longer overwrites `self.df` with its aggregated 2-column frame — later `.plot()` calls in the same chain see the original data again, like every other plot kind.
- An unknown mosaic `on=` key now raises a clear error instead of silently drawing on axis `'A'`.
- `get_pivot_data()` no longer casts a datetime `x` column to `object` (which broke matplotlib's date locators) — only non-datetime x columns are cast.
- `pytae.sample()`/`sample_data[...]` now return a copy each time, so mutating a returned DataFrame no longer poisons later calls in the same process.
- `sample_data.keys()` now returns a plain tuple of dataset names instead of a bare `KeysView` repr.
- `long()` now raises a clear error when there are no numeric columns to melt, instead of silently returning an empty result.
- README.md/docs/LIBRARY.md's scatter example now uses `c=`/`cmap=` (which `kind="scatter"` actually reads) instead of `by=` (which it ignores).
- `-file`'s help text no longer claims it "requires -merge" (it also accepts `-concat`/`-sql` as the first op); `-dlim`'s help/docs no longer claim it applies to `.sas7bdat` (which has no delimiter concept); `-file`'s "need at least two entries" error message no longer name-drops `-merge` specifically.
- Added `.venv/` to `.gitignore`; added Python 3.11 to the CI test matrix so it matches the `classifiers` already listed in `pyproject.toml`.

A follow-up re-review (`.grok/full-review-rerun.md`) confirmed all of the above and found a handful of new issues in the same session's new APIs, also fixed:
- `mutate()`'s `if_else()`/`case_when()` no longer crash with numpy's `DTypePromotionError` when branches/choices have incompatible dtypes (e.g. a string branch and a numeric branch) — falls back to an object array.
- `qry()`'s string operators (`startswith`/`endswith`/`contains`/`regex`) on a non-string column now raise a clear `ValueError` naming the column and dtype instead of a raw pandas `AttributeError`; `startswith`/`endswith` now accept a list of prefixes/suffixes (coerced to the tuple pandas' own `.str.startswith()`/`.str.endswith()` expect) instead of raising `TypeError`.
- `Plotter.facet()` now restores `plotter.df` to the full input frame afterward (was left as just the last group's subset) and rejects `ncols < 1` instead of silently falling back to the default layout.
- `kind="kde"`/`"density"` no longer require `by=` — a single-column density works with just `column=`, matching `hist`.
- `-mutate` with an `@name` local-variable reference now gives a dedicated CLI error instead of a confusing "local variable is not defined" message; the `@` detector now ignores `@` characters inside quoted string literals (e.g. `-mutate "flag: s == 'a@b'"`), so it no longer misfires on emails or other literal `@` text.
- `-qry`: column-name keys can now be quoted or unquoted (`species: 'Adelie'` == `'species': 'Adelie'`), matching `-select`'s convention. Values still need Python-literal quoting when they're strings (e.g. `'Adelie'`); numbers/tuples/lists already worked unquoted.
- `-rename`: quoting an old/new name (e.g. `-rename "'old col':'new col'"`) previously left the literal quote characters in the parsed mapping, silently renaming nothing since no real column matched. Quoting is now optional and stripped if present, matching the rest of the CLI.
- `plot`/`dev` extras now include `scipy` (pandas' own `kind="kde"`/`"density"` backend imports it internally) — previously only the `notebooks` extra had it, so a `pip install pytae[dev]`/`pytae[plot]`-only environment could hit `ModuleNotFoundError: No module named 'scipy'` the moment a kde/density chart was actually rendered.

## [3.3.1] - 2026-09-13

### Changed
- **Breaking:** `-replace` renamed to `-replace_values`, matching the new `replace_values()` library method (see below). Same syntax/behavior, just the flag name.

### Added
- `clean_columns()` and `replace_values()` added to the library (`other_utilities.py`, registered on `pd.DataFrame`) — the same logic the `-clean_columns`/`-replace_values` CLI flags use, now callable directly in Python. `replace_values()` is named to avoid shadowing pandas' own `DataFrame.replace()`; its parameters (`v=`, `c=`, `exact=`) match the CLI flag's key names.

## [3.3.0] - 2026-09-13

### Added
- `-replace` flag: replace values at a point in the pipeline (pandas `replace()`). Value is `key=value` tokens: `v=` (required) an `old:new` mapping, `c=` (optional) restrict to specific columns, `exact=` (optional bool, default `true`) — `true` matches whole cell values, `false` matches a substring anywhere in the cell.
- `-clean_columns` flag: clean column header names, in a fixed order (`strip` -> `strip_special` -> `squeeze` -> `fill` -> `case` -> `dedupe`). Booleans accept a bare key as shorthand for `=true`; `fill` defaults to `'_'` when bare; `case` (`lower`/`upper`/`proper`) always needs a value.
- `-file`/`-merge`/`-concat` flags: a new multi-file pipeline mode. `-file "path1=alias1; path2=alias2"` loads two or more named files (with optional per-file `,dlim=`/`,encoding=` overrides) instead of the positional `path`; `-merge` (pandas `merge()`, repeatable) or `-concat` (pandas `concat()`, always resets the index, repeatable) then combine them — both accept the literal alias `df` to fold in one more file onto the running result. See `docs/CLI_MULTI_FILE.md`.
- `-sql` extended: usable as the founding op in `-file` mode instead of `-merge`/`-concat`, with every `-file` alias registered as its own queryable duckdb table (in addition to `df`, once something has produced a current view).
- `docs/CLI_MULTI_FILE.md`: dedicated reference for `-file`/`-merge`/`-concat`.
- `docs/PLOTTING.md`: dedicated `Plotter` reference with rendered example images (scatter, grouped bar, pie, secondary axis, multi-panel mosaic dashboard, post-`finalize()` axis looping) using pytae's bundled sample datasets.

### Changed
- The positional `path` argument is now optional — required only when not using `-file`; `-file` and the positional `path` are mutually exclusive.
- `src/pytae/cli.py` split into `cli.py` (argparse + main loop), `cli_parsing.py` (flag-value parsers), and `cli_pipeline.py` (`_Pipeline` + ordered argparse actions) — internal refactor, no behavior change.
- `README.md` restructured into three top-level sections, in order: CLI, Plotting, Library.
- `docs/CLI.md`: intro updated to mention `-replace`/`-clean_columns`/`-merge`/`-concat`; its Plotting and Multi-file sections now summarize and link out to the new dedicated `docs/PLOTTING.md`/`docs/CLI_MULTI_FILE.md` pages instead of holding the full reference inline.

## [3.2.0] - 2026-09-13

### Added
- `-sql` flag: run a real SQL query against the current view at that point in the pipeline, via `duckdb` (optional dependency, install with `pip install pytae[sql]`). The view is queryable as table `df` only — no file-derived alias, since the file is already named on the command line. `table` is a reserved SQL keyword and is deliberately **not** registered as an alias.
- `pytae[sql]` optional extra (`duckdb>=0.9`), needed for `-sql`.
- `pytae[plot]` optional extra (`matplotlib`), needed for `Plotter`.
- `scripts/run_notebooks.py` executes every notebook under `notebooks/` end-to-end and is wired up as a local pre-commit hook (`.githooks/pre-commit`, enable with `git config core.hooksPath .githooks`); deliberately **not** part of the `pytest` suite. `pytae[notebooks]` optional extra (`nbclient`, `nbformat`, `ipykernel`, `scipy`) provides what it needs to run.

### Changed
- Docs: `-rename` is now cross-linked from the `-sql` section as an alternative to escaping spaced column names, and surfaced in the Contents TOC (`Conversion — -convert / -rename`).

## [3.1.2]

### Added
- `-crosstab`'s `index=` now accepts a comma-separated list of columns for a multi-level row index (like `-group_by`); `columns=` stays single-column.
- `-crosstab`'s `margins_name=` to rename the totals row/column (requires `margins=true`).
- `-wide`'s `a=` now accepts `'n'` as an alias for pandas' `'size'` (group row count), matching `agg_df`'s convention — `-wide "c=...,v=...,a='n'"` now works as a one-step count matrix.
- `docs/CLI.md`: new "Pandas defaults vs pytae-specific" section, with `-wide` vs `-crosstab` and `-agg_df` vs `-group_by`+`-agg` comparison subsections.

### Fixed
- `docs/CLI.md`: a `-crosstab` example used `dropna=false` as a spec key, which was never actually supported — `dropna` is the shared top-level `-dropna` flag; corrected to `-crosstab "..." -dropna false`.
- `docs/CLI.md`: an early draft of the "Pandas defaults" table incorrectly listed `-dropna` as pytae-specific; it's pandas' own `dropna=` parameter (shared by `groupby()`/`value_counts()`/`crosstab()`), just exposed as one CLI flag instead of repeated per operation.

## [3.1.1]

### Added
- `-seed` flag: random seed for `-sample`, for reproducible rows.
- `-frac` flag: sample a fraction of rows instead of `-sample`'s row count.
- `-crosstab` flag: cross-tabulate two columns into a matrix (pandas `crosstab()`), with `values=`/`aggfunc=`, `normalize=`, and `margins=`; honors the shared `-dropna` flag.
- Integration tests against pytae's bundled sample datasets (`tests/conftest.py`, `tests/test_cli_sample_datasets.py`).

### Fixed
- `docs/CLI.md`: `-qry ... -select dtype=numeric -agg_df mean` recipe errored on real data (`-select dtype=numeric` strips every group-by column `-agg_df` needs); corrected to `-qry ... -agg_df mean`.
- `docs/CLI.md`: the `-wide` reshape examples referenced `tall.csv` before the example that creates it; reordered so it's created first.
- `README.md` / `docs/CLI.md`: dropped unnecessary `{}` braces from `-qry` examples (braces are optional).

### Changed
- `docs/CLI.md`: reorganized with a linked table of contents, real section headers, grouped flag-reference tables, and a new "Sample datasets" section showing how to use pytae's bundled datasets (`penguins`, `tips`, `titanic`, `diamonds`, `mpg`, `flights`, …) directly from the CLI.
- `docs/CLI.md`: examples now run against the real bundled `penguins.parquet` (and others) instead of a generic, unverifiable `data.parquet` placeholder.
