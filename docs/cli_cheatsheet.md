# Pytae CLI Cheat Sheet & Cookbook

The definitive quick-reference guide and recipe cookbook for the `pytae` Unix command-line tool.

---

## 1. ⚡ Quick File Inspection & Metadata

Inspect Parquet, CSV, TSV, JSONL, and SAS7BDAT datasets with zero startup overhead:

```bash
# Print row and column dimensions (zero-cost on Parquet)
pytae data.parquet -shape

# Interactive full-screen terminal data explorer (tabs, live ':' CLI prompt, range copy, stats)
pytae data.parquet -i

# Run a multi-line .pytae script headlessly from your OS shell
pytae report.pytae

# Or run multi-line Pytae directly via stdin heredoc (avoid leading '%' in zsh/bash)
pytae <<'EOF'
p=sample:tips
p=-filter "sex=='Male' and size==3"
p
EOF

# Preview the first or last 5 rows (custom limit optional)
pytae data.parquet -head
pytae data.parquet -head 10
pytae data.parquet -tail 5

# View column names in file order, or sorted alphabetically
pytae data.parquet -cols
pytae data.parquet -cols asc

# View column data types
pytae data.parquet -dtype

# View null count and missingness per column
pytae data.parquet -nulls
pytae data.parquet -nulls desc

# Transposed overview of columns, dtypes, and sample values
pytae data.parquet -glimpse

# Statistical summary (count, mean, std, min, percentiles, max)
pytae data.parquet -describe

# Compact schema summary (dtypes, null count and %, cardinality)
pytae data.parquet -schema

# Inspect low-level Parquet metadata (row groups, compression, statistics)
pytae data.parquet -meta

# Random sampling (reproducible with -seed; supports count, fraction, or percentage)
pytae data.parquet -sample 10 -seed 42
pytae data.parquet -sample 5%
pytae data.parquet -sample 0.05
```

---

## 2. 🔍 Row Filtering & Slicing (`-filter`)

Filter rows cleanly using operator expressions, ranges, set membership, or column comparisons:

```bash
# Exact match (strict '==' enforced; string values must be quoted with single quotes inside double quotes)
pytae data.parquet -filter "species == 'Gentoo'"
pytae data.parquet -filter "currency == 'CAD' and reporting_date in ['2026-09-30', '2026-08-31']"

# Numeric comparison operators (>, <, >=, <=, !=) and boolean logic (and, or, parens)
pytae data.parquet -filter "body_mass_g > 5000"
pytae data.parquet -filter "body_mass_g >= 3500 and flipper_length_mm < 210"
pytae data.parquet -filter "(species == 'Adelie' or species == 'Chinstrap') and body_mass_g > 4000"

# Column-to-column comparison (reconcile IDs, detect limit breaches)
pytae loans.parquet -filter "exposure > limit"
pytae loans.parquet -filter "tranche_id == deal_id"

# Ranges & Intervals (Option 1 native between or Option 2 multi-condition tuple dicts)
pytae data.parquet -filter "{'body_mass_g': ('between', 3000, 3500)}"
pytae data.parquet -filter "{'body_mass_g': (('>=', 3000), ('<=', 3500))}"
pytae data.parquet -filter "body_mass_g >= 3000 and body_mass_g <= 3500"

# List set membership (in, not in)
pytae data.parquet -filter "species in ['Adelie', 'Chinstrap']"
pytae data.parquet -filter "species not in ['Gentoo']"

# Null checks (universal 'is_null()' / 'is_not_null()' in expressions and dicts; all missing and NaN values normalize to null)
pytae data.parquet -filter "sex.is_not_null()"
pytae data.parquet -filter "sex.is_null()"
pytae data.parquet -filter "{'sex': 'is_null()'}"
pytae data.parquet -filter "{'sex': 'is_not_null()'}"

# Columns with parentheses or spaces
pytae data.parquet -filter "counterparty_class_(irb) == 'Sovereigns'"
pytae data.parquet -filter "[counterparty class (irb)].is_not_null()"

# Inline assertions (validates all rows satisfy conditions; fails fast on violation)
pytae data.parquet -assert "body_mass_g > 0 and id.is_not_null()"
pytae orders.parquet -assert "order_id.is_not_null() and amount >= 0" -o valid.parquet

# Drop rows containing missing values (Zero Data Loss: bare flag defaults to how='all')
pytae data.parquet -dropna                               # Drops only 100% empty rows (how='all')
pytae data.parquet -dropna how=any                       # Drops rows missing ANY column (strict complete cases)
pytae data.parquet -dropna "body_mass_g, sex"            # Drops rows missing body_mass_g OR sex (how='any')
pytae data.parquet -dropna "body_mass_g, sex, how=all"   # Drops rows missing BOTH body_mass_g AND sex (how='all')
```

---

## 3. 🛠 Feature Engineering & Mutation (`-mutate`)

Derive and overwrite columns using vectorized Polars SIMD expressions:

```bash
# Basic arithmetic formulas
pytae data.parquet -mutate "mass_kg = body_mass_g / 1000.0"

# Sequential assignments (later columns reference earlier ones)
pytae data.parquet -mutate "mass_kg = body_mass_g / 1000.0, mass_lbs = mass_kg * 2.20462"

# Conditional branching: if_else(condition, true_val, false_val)
pytae data.parquet -mutate "size = if_else(body_mass_g > 4000, 'Large', 'Small')"

# Multi-condition branching: case_when
pytae data.parquet -mutate "tier = case_when(body_mass_g > 5000, 'Heavy', body_mass_g > 3500, 'Medium', default='Light')"

# Fixed-break bucketing: cut(col, [breaks], [labels], left_closed=False)
# k breaks define k+1 bins:
#   - left_closed=False (default): (-inf, 18], (18, 35], (35, 65], (65, +inf)
#   - left_closed=True:            [-inf, 18), [18, 35), [35, 65), [65, +inf)
pytae data.parquet -mutate "age_band = cut(age, [18, 35, 65])"
pytae data.parquet -mutate "age_band = cut(age, [18, 35, 65], ['<18', '18-34', '35-64', '65+'], left_closed=True)"

# Equal-count quantile bucketing: qcut(col, q, [labels], left_closed=False, allow_duplicates=True)
#   - Integer q >= 2 (e.g. 4 = quartiles, 10 = deciles) requires q labels
#   - Probability list (e.g. [0.25, 0.75]) requires len(probs)+1 labels
pytae data.parquet -mutate "mass_q = qcut(body_mass_g, 4, ['Q1', 'Q2', 'Q3', 'Q4'])"
pytae data.parquet -mutate "tier = qcut(body_mass_g, [0.25, 0.75], ['Low', 'Mid', 'High'])"
pytae data.parquet -by species -mutate "mass_q = qcut(body_mass_g, 4, ['Q1', 'Q2', 'Q3', 'Q4'])"

# Categorical mapping & recoding: map(col, {dict}, default=...)
# (Strict boolean safety: mapping booleans preserves Boolean dtype)
pytae data.parquet -mutate "is_heavy = map(species, {'Gentoo': True}, default=False)"
pytae data.parquet -mutate "region = map(island, {'Biscoe': 'South', 'Dream': 'North'}, default='Other')"

# String functions: .str.lower(), .str.upper(), .str.slice(), .str.replace()
pytae data.parquet -mutate "species_lower = species.str.lower()"

# Unbracketed special-character columns (parentheses, hyphens)
pytae data.parquet -mutate "diff = irba_unsecured_lgd_(1g00) - post_crm_lgd_(2a)"

# Dynamic column referencing via col()
pytae data.parquet -mutate "target_copy = col('body_mass_g') * 1.5"
```

---

## 4. 🎯 Column Selection & Renaming (`-select`, `-rename`)

Select, reorder, and drop columns with flexible pattern matching:

```bash
# Explicit column selection and reordering
pytae data.parquet -select "species,island,body_mass_g"

# Drop columns using exclamation mark negation (!col)
pytae data.parquet -select "!sex,!year"

# Pattern and prefix matching
pytae data.parquet -select "starts_with=bill_"
pytae data.parquet -select "ends_with=_mm"
pytae data.parquet -select "contains=length"

# Select by data type
pytae data.parquet -select "dtype=float"
pytae data.parquet -select "exclude_dtype=string"

# Rename columns (old_name:new_name)
pytae data.parquet -rename "body_mass_g:weight_g,bill_length_mm:beak_len"

# Automated header cleaning (strip whitespace, snake_case, deduplicate)
pytae messy.csv -clean_columns "strip,fill=_,case=lower,dedupe"
```

---

## 5. 📊 In-Terminal Visualizations

Generate instant ASCII/Unicode charts directly in your terminal:

```bash
# Frequency table of a categorical column
pytae data.parquet -freq species

# In-terminal frequency bar chart
pytae data.parquet -freq species -bar

# In-terminal distribution histogram (custom bins optional)
pytae data.parquet -hist body_mass_g
pytae data.parquet -hist body_mass_g:20

# In-terminal scatter plot
pytae data.parquet -scatter "bill_length_mm:bill_depth_mm"

# Correlation matrix
pytae data.parquet -corr

# Generate publication-quality Matplotlib figures headlessly
pytae data.parquet -by species -agg "avg_mass=mean(body_mass_g)" \
  -plot "kind=bar, x=species, y=avg_mass, title='Avg Mass'" -o chart.png
```

---

## 6. 📈 Aggregation & Grouping (`-by`, `-agg`)

Perform blazing-fast grouped calculations:

```bash
# Group-by count
pytae data.parquet -by species -count

# Multiple aggregations per group
pytae data.parquet -by species -agg "avg_mass=mean(body_mass_g), max_flipper=max(flipper_length_mm), total=count()"

# Multi-column grouping
pytae data.parquet -by "species,island" -agg "mean_mass=mean(body_mass_g)"

# Deduplicate rows across key columns
pytae data.parquet -distinct "species,island"

# Sort rows by multiple columns with directions
pytae data.parquet -arrange "species asc, body_mass_g desc"

# Sequential -by with single-shot zero-pollution scoping (each -by scopes the next verb, then resets)
pytae sales.parquet -by region -mutate "regional_mean=mean(sales)" -mutate "global_mean=mean(sales)" -by dept -mutate "dept_mean=mean(sales)"

# Top N per group in a single CLI command (e.g. top 2 species by avg body mass for each island)
pytae penguins.parquet -by island,species -agg "avg_mass=mean(body_mass_g)" -arrange "island, avg_mass desc" -by island -head 2
```

---

## 7. 🔄 Reshaping & Pivoting (`-long`, `-wide`, `-pivot`)

Reshape tables without writing complex code:

```bash
# Melt wide table into long form (unpivot): r (id rows), c (header name), v (values)
pytae data.parquet -long "r=species,island, c=metric, v=value"

# Reshape long table back to wide (1-to-1 un-melt): r, c, v
pytae long.parquet -wide "r=species, c=metric, v=value"

# 2D Pivot table with aggregation: r (rows), c (columns), v (values), a (aggregation)
pytae data.parquet -pivot "r=species, c=island, v=body_mass_g, a=mean"

# Explode / unnest list-like or array columns into multiple rows (one element per row)
pytae events.parquet -explode tags
pytae orders.parquet -explode "items,quantities"
```

---

## 8. 🔗 Multi-File Relational Operations (`-join`, `-concat`, `-sql`, `-opts`)

Combine multiple datasets seamlessly with natural positional syntax (`alias=path` or bare paths):

```bash
# Inner, left, right, or outer joins (left & right default to first two frames)
pytae ord=orders.parquet cust=customers.csv \
  -join "on=customer_id, how=left" \
  -head 10

# Stack datasets vertically (concat / union — frames default to all inputs)
pytae a=q1.parquet b=q2.parquet c=q3.parquet -concat -shape

# Stack multiple Excel sheets via targeted -opts
pytae jan=sales.xlsx feb=sales.xlsx -concat -opts "jan:sheet=Jan, feb:sheet=Feb" -shape

# Pass reader options globally or target specific tables
pytae ord=orders.xlsx cust=customers.csv \
  -join "on=cust_id" \
  -opts "ord:sheet=Q1, skiprows=1, cust:skiprows=3"

# Run analytical ANSI SQL directly across named table aliases
pytae s=sales.parquet st=stores.csv \
  -sql "SELECT st.region, SUM(s.amount) as total FROM s JOIN st ON s.store_id = st.id GROUP BY 1 ORDER BY 2 DESC"

# Load globbed multi-file partitions into a named alias
pytae all_parts="parts/*.parquet" st=stores.csv \
  -join "left=all_parts, right=st, on=store_id, how=left"
```

---

## 8b. 🗄️ Direct Database & Cloud Ingestion (`sqlite://`, `duckdb://`, `s3://`, `gcs://`)

Query SQLite/DuckDB databases and cloud data lakes directly with zero-copy Arrow and native lazy pushdown:

```bash
# Query SQLite tables or custom queries
pytae sqlite://app.db:orders -head
pytae sqlite://app.db:"SELECT id, amount FROM orders WHERE amount > 50" -head

# Query DuckDB tables or custom queries
pytae duckdb://analytics.duckdb:customers -head

# Scan cloud data lakes directly with lazy pushdown (s3://, gcs://, gs://)
pytae s3://bucket/data.parquet -filter "status == 'complete'" -head
pytae gcs://bucket/data.parquet -head

# Cross-database relational join across SQLite and DuckDB
pytae o=sqlite://app.db:orders c=duckdb://analytics.duckdb:customers \
  -join "right=c, on=customer_id:cust_id" -head
```

---

## 9. 💾 Format Conversions & Sinks (`-o`)

Convert effortlessly between `.parquet`, `.csv`, `.tsv`, `.dat`, `.jsonl`, `.xlsx`, and `.sas7bdat`:

```bash
# Convert specific Excel sheet to snappy compressed Parquet
pytae sales.xlsx -opts "sheet=Jan" -o jan.parquet

# Convert SAS7BDAT to snappy compressed Parquet
pytae legacy.sas7bdat -o clean.parquet

# Convert Parquet to CSV
pytae data.parquet -o export.csv

# Batch convert all CSV files in a directory to Parquet
pytae "raw/*.csv" -o parquet -out_dir "clean/"

# Specify delimiter or encoding
pytae data.txt -dlim "\t" -encoding latin-1 -o data.parquet

# Copy filtered results directly to system clipboard
pytae data.parquet -filter "species == 'Gentoo'" -head 10 -o clip
```

---

## 10. 🧪 Drift & Difference Detection (`-diff`)

Compare two datasets for schema, row count, null count, and numerical cell drift:

```bash
# Compare schema and values between two files
pytae baseline.parquet -diff current.parquet

# Tolerance threshold for floating-point calculations (absolute & relative)
pytae baseline.parquet -diff current.parquet -tol 1e-4

# Key-aware row alignment (reconcile by primary/composite keys, detect added/removed keys & cell diffs)
pytae baseline.parquet -diff "current.parquet,on=id,tol=1e-4"
pytae baseline.parquet -diff "current.parquet,on=id:cust_id,tol=0.01"

# Export row-level mismatches as a DataFrame (or chain -filter / -head)
pytae baseline.parquet -diff "current.parquet,on=id,rows" -o mismatches.parquet

# Compare with custom delimiter or encoding
pytae left.csv -diff right.csv -dlim "," -tol 0.001
```

---

## 11. 🚰 Unix Shell Piping

Integrate seamlessly into standard Unix command-line pipelines:

```bash
# Pipe raw CSV data from standard input (use '-' as path)
cat raw_stream.csv | pytae - -fmt csv -shape

# Pipe through grep, awk, or less
pytae data.parquet -filter "body_mass_g > 4000" | grep "Biscoe" | less

# Shell output redirection
pytae data.parquet -select "species,body_mass_g" -arrange "body_mass_g desc" > top_penguins.txt

# Inspect compressed archives directly
pytae archive.csv.gz -shape -head 5
```

---

## 12. 🎭 Sensitive Data Masking, Aliasing, Encryption & Tokenization (`-mask`, `-unmask`, `-alias`)

Secure, redact, encrypt, tokenize, or replace sensitive/hashed columns with deterministic human-readable aliases:

```bash
# 1. One-way Cryptographic SHA-256 Hashing
pytae users.csv -mask "email=hash, user_id=sha256"

# One-way Hashing with Custom Salt
pytae users.csv -mask "email=hash" -salt "company_secret_salt_2026"

# 2. Character & String Redaction (replaces with '***')
pytae users.csv -mask "ssn=redact, credit_card=redact"

# 3. Readable Deterministic Aliasing (-alias; works on raw values OR opaque hashes, -seed only)
# Presets: company, name, email, city, alias (default), code
pytae sales.parquet -alias "customer=company, rep=name, email=email" -seed 42
pytae hashed.parquet -mutate "display_name = customer_name" -alias "display_name=company" -seed 42

# 3. Option 1: Reversible Authenticated Encryption (-key)
# Encrypt sensitive columns using authenticated AES/HMAC stream encryption
pytae users.csv -mask "ssn=encrypt, notes=encrypt" -key "MyStrongSecretPassphrase" -o secure.parquet

# Reversible Decryption with -unmask and -key
pytae secure.parquet -unmask "ssn, notes" -key "MyStrongSecretPassphrase"

# 4. Option 2: Reversible Pseudonym Tokenization with Persistent Vault (-vault)
# Maps unique values to consistent pseudonym tokens (e.g., user_0001) while preserving joins
pytae users.csv -mask "user=tokenize" -vault "user_vault.parquet" -o anonymized.parquet

# De-tokenize back to original values using the vault
pytae anonymized.parquet -unmask "user" -vault "user_vault.parquet"

# Mixed Multi-Column Strategy
pytae customers.csv -mask "email=hash, ssn=encrypt, name=tokenize" -key "SecretKey" -vault "names.parquet" -o clean.parquet
```

---

## 13. 🖥️ Interactive Terminal Data Explorer (`-i`)

Explore one or more datasets interactively in your terminal with multi-file tabs, an on-demand 60/40 `:` Pytae/`%py`/`%sql` Terminal + live `Variables` HUD, quick filter/sort, smart selection, and Excel-ready copy:

```bash
pytae -i                                         # Start empty, run !ls or load via ':'
pytae data.parquet -i
pytae ord=orders.parquet cust=customers.csv -i   # Multi-file tabs (Tab / Shift+Tab / o)
```

**Inside `-i`:**
- **`Arrows` / `h,j,k,l` / `[` `]` / `g` / `G`**: Move cursor (`[`/`]` pages wide columns, `g` cycles 4 corners, `G` jumps `row,col`, `Enter` peeks full cell, `z` zooms column)
- **`Tab`/`Shift+Tab` / `Shift+T` / `Ctrl+o` / `Ctrl+b`**: Cycle tabs inside `Tabs` (`Tab` next, `Shift+Tab` prev), jump to a table by name (`Shift+T`), toggle **`Output`** (`Ctrl+o`), or focus **`browse/`** (`Ctrl+b`, recursive `/` find, inline Excel sheet expansion, auto-refreshes on focus/save/`cd`/shell exit)
- **`:` / `Ctrl+t` / `Ctrl+w` / `Ctrl+l` / `Esc`**: Open/focus Terminal (`:`/`Ctrl+t`), cycle zones (`Ctrl+w`), or focus 4-col sortable **`Session`** pane (`Ctrl+l`: `Item | Type | Size | Remarks`, `h`/`l` + `s` + `0`, vertical scrollbar); `sh>` runs on `Enter`, `pytae>` runs on `2xEnter`/`Ctrl+d` (`Ctrl+r` searches 10k history; `Ctrl+c` cancels/clears)
- **`/` / `n` / `N`**: Find inside table (`abc` substring, `"exact"`, `~regex`, `null`; `/` when empty or `Tab` cycles col → all → header)
- **`f` / `F` & `s` / `S`**: AND-stacked quick cell filter (`==` → `!=` keeping nulls → remove) and cumulative multi-column sort (`▲1`/`▼2`), with live runnable `-filter ... -arrange ...` CLI bar (`Ctrl+y` copies full CLI)
- **`i`**: Inline column stats drawer (2nd tap `i` promotes full `freq` or 10-bin `hist` with ASCII bars to `>`); **`?`**: Quick-help drawer
- **`,` / `p` / `m` / `.` / `t` / `0`**: Per-tab instant display formatting on focused column — `,` commas, `p` `%`/`bps`, `m` `K`/`M`/`B`, `.` `0dp`–`6dp`, `t` `UPPER`/`lower`/`Proper` (auto-trimmed), `0` universal reset (focused col → all formats, filters, sorts & zoom)
- **`v` & `c` / `a` / `E`**: `v` cycles **Block → Full Row → Full Column → Off** with live **`Count` / `Sum` / `Avg`** (`Esc` snaps back to anchor); `c` copies cell or highlighted selection (with headers), `a` copies all visible rows (with headers, WYSIWYG TSV), `E` exports raw typed data to disk
- **`:drop [tab|tables|editors|*]` / `:drop_derived` / `:tables` / `:reload` / `:refresh` / `:rename` / `:help`**: Close active, named, group, or all (`*`) tabs (keeps `browse/`; clears `>`), drop derived tables & `>` (`:drop_derived`), list file-linked paths (`:tables`), reload from disk (`:reload [tab|*] [-keep]`), reset view state without reloading (`:refresh [tab|*]`), rename tabs in place (`:rename`), or view grouped terminal help (`:help`); **`qq`** (any non-typing pane) or **`:q`** (terminal): Accident-proof exit

👉 **Full Guide:** [Interactive Terminal Explorer (`-i`) Guide](interactive.md)

---

## 14. 📖 Documentation Search & MCP Server (`doc`, `mcp`)

Search documentation, CLI flags, Python API verbs, and syntax rules instantly from your terminal or AI coding assistant:

```bash
# Search by keyword or verb
pytae -doc explode
pytae -doc assert
pytae -doc "diff on key"

# Search by concept or natural language (BM25 full-text ranking)
pytae -doc "flatten list"
pytae -doc "schema drift"
pytae -doc "grouped percentiles"

# Launch Model Context Protocol (MCP) server for Copilot, Cursor, or VS Code
pytae -mcp

# Static DSL syntax check (validates pipeline flags and expressions without loading data)
pytae -check pipeline.sh
pytae -check "pytae data.parquet -filter 'amount > 0' -select id,amount"
```

---

## 15. ⚡ Shell Tab Completion (`--install-completion`)

Enable rich tab completion for flags and tabular files in your shell (Zsh, Bash, Fish):

```bash
# Auto-detect $SHELL and install tab completion:
pytae --install-completion

# Output completion script directly to stdout (e.g. for dynamic sourcing):
pytae --completion zsh
pytae --completion bash
pytae --completion fish
```

---

👉 **For Python Library Reference**: See [docs/pytae.md](pytae.md) or import directly via `import pytae as pt`.
