"""Keyword-level help documentation and example lookup for pytae CLI."""

from __future__ import annotations

import difflib
from typing import NamedTuple


class KeywordHelp(NamedTuple):
    name: str
    flag: str
    syntax: str
    summary: str
    description: str
    options: list[str]
    examples: list[str]
    see_also: list[str]


KEYWORD_DOCS: dict[str, KeywordHelp] = {
    "sql": KeywordHelp(
        name="sql",
        flag="-sql QUERY",
        syntax='pytae <path> -sql "<QUERY>" [other flags...]',
        summary="Run full analytical SQL queries via Polars SQLContext directly against data.",
        description=(
            "Executes zero-copy, vectorized SQL queries via embedded Polars SQLContext.\n"
            "- In single-file pipelines, the current dataset view is queryable as table `data`.\n"
            "- In multi-table pipelines (e.g. s=sales.parquet st=stores.parquet), each file alias is queryable directly by name.\n"
            '- Standard SQL identifier quoting applies: double quotes for names with spaces ("col a"),\n'
            "  and single quotes for string literals ('Gentoo').\n"
            "- To run queries from a file, pass the SQL file path directly (e.g. -sql query.sql)."
        ),
        options=[
            "`data` : Default in-memory table representing the current pipeline view.",
            "file.sql : Load SQL query string directly from an external SQL file.",
            "Polars SQL functions : Full support for CTEs, WINDOW functions, aggregate functions, and math.",
        ],
        examples=[
            'pytae penguins.parquet -sql "select species, island, body_mass_g from data where body_mass_g > 5000" -head 5',
            'pytae penguins.parquet -sql "select species, count(*) as n, round(avg(body_mass_g), 1) as avg_mass from data group by species"',
            'pytae penguins.parquet -sql "select [bill length mm], body_mass_g from data" -head 3',
            'pytae s=sales.parquet st=stores.parquet -sql "select s.*, st.city from s join st using (store_id)"',
            "pytae sales.parquet -sql queries/quarterly_report.sql -o report.csv",
        ],
        see_also=["-filter", "-agg", "-pivot", "-join"],
    ),
    "filter": KeywordHelp(
        name="filter",
        flag="-filter CONDITIONS",
        syntax='pytae <path> -filter "<CONDITIONS>"',
        summary="Filter DataFrame rows using expressions, interval bounds, and string checks.",
        description=(
            "Filters rows at this point in the pipeline using pytae filter().\n"
            "Supports equality ('=='), inequality ('>', '<=', '!='), boolean logic ('and', 'or', '()'),\n"
            "dict ranges, string matching (startswith, contains, regex), and column names with spaces."
        ),
        options=[
            "col == 'val' : Exact match (single quotes for string literals; '==' strictly enforced).",
            "col > 100 : Numeric comparison.",
            "col in ['A', 'B'] : Set membership.",
            "{'col': ('between', min, max)} : Option 1 native between range (min <= col <= max).",
            "{'col': (('>=', min), ('<=', max))} : Option 2 multi-condition tuple range.",
            "[col with spaces] > 50 : Bracket notation for column names containing spaces.",
        ],
        examples=[
            "pytae penguins.parquet -filter \"species == 'Gentoo' and body_mass_g > 5000\"",
            "pytae penguins.parquet -filter \"{'body_mass_g': ('between', 4000, 5000)}\" -shape",
            "pytae penguins.parquet -filter \"island in ['Biscoe', 'Dream']\"",
            "pytae data.csv -filter \"[customer name] == 'Acme Corp'\"",
        ],
        see_also=["-sql", "-select", "-dropna"],
    ),
    "select": KeywordHelp(
        name="select",
        flag="-select SPEC",
        syntax='pytae <path> -select "<SPEC>"',
        summary="Select, reorder, slice, or exclude columns.",
        description=(
            "Restricts and reorders columns at this point in the pipeline.\n"
            "Supports explicit column lists, contiguous slice ranges (start:end), negative drops (~col),\n"
            "and criteria matchers (contains=, starts_with=, ends_with=, regex=, dtype=)."
        ),
        options=[
            "col1,col2 : Keep specific columns in the exact order requested.",
            "start:end : Contiguous slice range (inclusive of both bounds).",
            "~col : Exclude specified columns from output.",
            "~start:end : Drop a contiguous range of columns.",
            "contains=substr : Match columns containing substring.",
            "starts_with=prefix : Match columns starting with prefix.",
            "ends_with=suffix : Match columns ending with suffix.",
            "regex=pattern : Match columns using regular expressions.",
            "dtype=numeric|datetime|category|bool : Filter columns by datatype.",
            "exclude_dtype=numeric : Exclude columns matching a datatype.",
        ],
        examples=[
            'pytae penguins.parquet -select "species,island,body_mass_g"',
            'pytae penguins.parquet -select "bill_length_mm:body_mass_g"',
            'pytae penguins.parquet -select "~sex,~year"',
            'pytae penguins.parquet -select "contains=bill, species"',
            'pytae penguins.parquet -select "dtype=numeric"',
        ],
        see_also=["-cols", "-filter", "-clean_columns"],
    ),
    "mutate": KeywordHelp(
        name="mutate",
        flag="-mutate SPEC",
        syntax='pytae <path> -mutate "<col1 = expr1, (colA, colB) = _ * 2>"',
        summary="Create, modify, or engineer columns using vectorized expressions, multi-column transforms, or grouped window transforms.",
        description=(
            "Evaluates column assignments sequentially from left to right.\n"
            "Expressions support standard arithmetic, boolean logic, pandas Series methods,\n"
            "multi-column transforms via '(col1, col2) = expr' or '(starts_with=prefix) = expr' using '_' as the column placeholder,\n"
            'and vectorized window aggregations when combined with -by (e.g. -by species -mutate "avg = mean(mass)").'
        ),
        options=[
            "new_col = expr : Define or overwrite a column calculated from existing columns.",
            "(col1, col2) = expr : Transform multiple columns in-place using '_' as the column placeholder.",
            "(col1, col2)_suffix = expr : Create new columns with a suffix (or prefix_(col1, col2)) without overwriting originals.",
            "(starts_with=..., dtype=numeric) = expr : Apply an expression across columns matched by select() predicates.",
            "[col with spaces] : Target or reference column headers that contain spaces.",
            "-by <col> : Evaluate window aggregations (mean, sum, min, max, std, var, n) per group without collapsing rows.",
            "cut(col, [b1, b2, ...], [labels], left_closed=False) : Fixed-break bucketing. k breaks define k+1 bins: (-inf, b1], (b1, b2], ..., (bk, +inf) (or left-closed [a, b) with left_closed=True).",
            "qcut(col, q, [labels], left_closed=False, allow_duplicates=True) : Equal-count quantile bucketing (integer q >= 2 like 4/10, or probability list like [0.25, 0.75]).",
        ],
        examples=[
            'pytae penguins.parquet -mutate "mass_kg = body_mass_g / 1000" -head 3',
            'pytae penguins.parquet -mutate "(bill_length_mm, bill_depth_mm) = _ / 10"',
            'pytae penguins.parquet -mutate "(starts_with=bill_)_cm = _ / 10"',
            'pytae penguins.parquet -by species -mutate "(dtype=numeric) = (_ - mean(_)) / std(_)"',
            'pytae penguins.parquet -by species -mutate "avg_mass = mean(body_mass_g), diff = body_mass_g - avg_mass"',
            "pytae penguins.parquet -mutate \"band = cut(body_mass_g, [3500, 4500], ['Light', 'Mid', 'Heavy'])\"",
            "pytae penguins.parquet -mutate \"mass_q = qcut(body_mass_g, 4, ['Q1', 'Q2', 'Q3', 'Q4'])\"",
            "pytae penguins.parquet -mutate \"source = '2024_survey'\"",
        ],
        see_also=["-agg", "-by", "-select"],
    ),
    "arrange": KeywordHelp(
        name="arrange",
        flag="-arrange SPEC",
        syntax='pytae <path> -arrange "<col1 [desc], -col2, ...>"',
        summary="Sort rows by one or more columns with inline ascending or descending directions.",
        description=(
            "Sorts rows by column specifications in order.\n"
            "Ascending is default; descending can be indicated via trailing 'desc', 'descending', or leading '-'."
        ),
        options=[
            "col : Ascending order.",
            "col desc : Descending order.",
            "-col : Descending order shorthand.",
            "[col with space] desc : Sort by spaced column header.",
        ],
        examples=[
            'pytae penguins.parquet -arrange "body_mass_g desc" -head 5',
            'pytae penguins.parquet -arrange "species, -body_mass_g"',
            'pytae penguins.parquet -arrange "island, bill_length_mm asc"',
        ],
        see_also=["-head", "-tail", "-by"],
    ),
    "pick": KeywordHelp(
        name="pick",
        flag="-pick (Removed)",
        syntax="Use -arrange ... -head N (or -by ... -arrange ... -head N) instead.",
        summary="Removed: use -arrange ... -head N (or -by ... -arrange ... -head N) instead.",
        description=(
            "The -pick verb has been removed in favor of composable sort and slice verbs:\n"
            "  - Whole table top N: -arrange '<col> desc' -head N\n"
            "  - Grouped top N:     -by <group> -arrange '<col> desc' -head N\n"
            "  - Percentage/ties:   -head 10% or -head '3, ties=true'"
        ),
        options=[],
        examples=[
            'pytae penguins.parquet -arrange "body_mass_g desc" -head 5',
            'pytae penguins.parquet -by species -arrange "body_mass_g desc" -head 2',
        ],
        see_also=["-arrange", "-head", "-tail", "-by"],
    ),
    "agg": KeywordHelp(
        name="agg",
        flag="-agg [AGGFUNC]",
        syntax="pytae <path> [-by <cols>] -agg [AGGFUNC]",
        summary="Aggregate numeric columns grouped by -by (or whole-table summary without -by).",
        description=(
            "Computes summary statistics on numeric columns.\n"
            "If -by is omitted, produces a whole-table grand total summary.\n"
            "Accepts a function name ('mean()'), a list ('mean(),sum(),count()'), or mapped expressions ('avg=mean(col),total=count()').\n"
            "By default, missing values (NaN) in group columns form their own group (dropna=False) to prevent silent data loss.\n"
            "To exclude rows with missing group keys, chain -dropna before -agg (e.g. -dropna species -by species -agg mean)."
        ),
        options=[
            "-by <cols> : Grouping column(s) (comma-separated).",
            "mean, sum, median, min, max, std, var : Built-in aggregation functions.",
            "count : Group row count (pure integer).",
            "col = func() : Column-specific mapping (e.g. 'body_mass_g = mean(), total = count()').",
            "dropna = bool : In-spec dropna setting (default: false preserves NA groups).",
        ],
        examples=[
            "pytae penguins.parquet -by species -agg mean",
            'pytae penguins.parquet -by "species,island" -agg "mean(),sum(),count()"',
            'pytae penguins.parquet -agg "mean(),count()"   # Whole-table summary (grand total)',
            'pytae penguins.parquet -by species -agg "total_mass = sum(body_mass_g), total = count()"',
            'pytae penguins.parquet -by sex -agg "body_mass_g = mean(), dropna = false"',
        ],
        see_also=["-by", "-pivot", "-mutate", "-dropna"],
    ),
    "pivot": KeywordHelp(
        name="pivot",
        flag="-pivot [KEY=VALUE,...]",
        syntax='pytae <path> -pivot "r=rows,c=cols,v=values,a=func,f_v=val"',
        summary="Create 2D Excel-style contingency tables and pivot matrices.",
        description=(
            "Full multi-dimensional pivot table engine across 1D, 2D, and table rollups.\n"
            "Metric column 'v' is optional; omitting 'v' automatically defaults to row counts ('count()').\n"
            "Supports rich metric mappings in v (e.g. mean(col), new_col=sum(col), total=count()).\n"
            "Flattens multi-level column hierarchies to clean 1D strings and resets index to RangeIndex.\n"
            "Missing combinations default to f_v (or 0 for row counts)."
        ),
        options=[
            "r=row_cols : Row grouping dimension(s).",
            "c=col_cols : Column dimension(s) to spread as headers (optional for 1D aggregations).",
            "v=spec : Metric specification (optional; defaults to row count 'count()' when omitted).",
            "a=func : Default aggregation function (default: sum; 'count()' for counts).",
            "f_v=val : Replacement for empty grid cells (default 0 for counts, NaN for metric averages).",
            "dropna=true|false : Whether to drop NA categories (default: false).",
        ],
        examples=[
            'pytae penguins.parquet -pivot "r=island,c=species"   # 2D cross-tabulation count matrix',
            'pytae penguins.parquet -pivot "r=island,sex"   # 1D frequency table',
            'pytae penguins.parquet -pivot "r=island,c=species,v=body_mass_g,a=mean"',
            "pytae penguins.parquet -pivot \"r=island,v='avg_mass=mean(body_mass_g), total=count()'\"   # 1D summary",
            "pytae penguins.parquet -pivot \"r=island,c=species,v='rev=sum(body_mass_g), orders=count()'\"",
            "pytae penguins.parquet -pivot \"r='species,island',c=sex,v=body_mass_g,a=median,f_v=0\"",
        ],
        see_also=["-agg", "-long", "-wide"],
    ),
    "long": KeywordHelp(
        name="long",
        flag="-long [KEY=VALUE,...]",
        syntax="pytae <path> -long [r=id_cols,c=var,v=val,cols=cols]",
        summary="Melt wide tables to tall format (pure 1-to-1 unpivoting without aggregation).",
        description=(
            "Melts columns into variable/value rows.\n"
            "If cols is omitted, automatically melts all numeric columns, keeping non-numeric as ID variables."
        ),
        options=[
            "r=cols (or id_vars=) : Identifier column(s) to preserve as rows (unified rcva grammar).",
            "c=name : Header column name for melted variables (default: 'variable').",
            "v=name : Value column name for measurements (default: 'value').",
            "cols=col1,col2 : Explicit columns to melt into rows.",
        ],
        examples=[
            "pytae penguins.parquet -long",
            'pytae penguins.parquet -long "r=species,c=metric,v=value"',
            'pytae penguins.parquet -long "c=measurement,v=value"',
            "pytae data.csv -long \"cols='q1,q2,q3,q4',c=quarter,v=revenue\"",
        ],
        see_also=["-wide", "-pivot"],
    ),
    "wide": KeywordHelp(
        name="wide",
        flag="-wide [KEY=VALUE,...]",
        syntax="pytae <path> -wide [c=var,v=val,r=id_cols]",
        summary="Spread tall rows into wide headers (pure 1-to-1 reshaping, reverse of -long).",
        description=(
            "Spreads unique key/value pairs back into columns without aggregating.\n"
            "Requires unique (r, c) pairs; if duplicates exist, use -pivot instead."
        ),
        options=[
            "c=name : Column whose distinct values become column headers (default: 'variable').",
            "v=name : Column containing cell values (default: 'value').",
            "r=cols : Explicit row identifier column(s) (default: all remaining columns).",
        ],
        examples=[
            "pytae tall.csv -wide",
            'pytae tall.csv -wide "c=metric,v=measurement"',
            'pytae tall.csv -wide "c=quarter,v=revenue,r=customer_id"',
        ],
        see_also=["-long", "-pivot"],
    ),
    "by": KeywordHelp(
        name="by",
        flag="-by COLUMNS",
        syntax="pytae <path> -by <COLUMNS> [operation]",
        summary="Set grouping columns for subsequent group-aware operations (-agg, -mutate, -head, -tail).",
        description=(
            "Partitions the dataset by one or more columns for subsequent operations.\n"
            "Works with -agg, window -mutate, and group-aware -head / -tail slicing."
        ),
        options=[
            "col : Single grouping column.",
            "col1,col2 : Multiple grouping columns (comma-separated).",
            "[col a], [col b] : Bracketed grouping columns with spaces.",
        ],
        examples=[
            "pytae penguins.parquet -by species -agg mean",
            'pytae penguins.parquet -by "species,island" -agg "mean,count"',
            'pytae penguins.parquet -by species -arrange "body_mass_g desc" -head 2',
            'pytae penguins.parquet -by species -mutate "avg = mean(body_mass_g)"',
        ],
        see_also=["-agg", "-mutate", "-head", "-tail"],
    ),
    "clean_columns": KeywordHelp(
        name="clean_columns",
        flag="-clean_columns SPEC",
        syntax='pytae <path> -clean_columns "<KEY=VALUE,...>"',
        summary="Systematically sanitize, normalize, and rename messy column headers.",
        description=(
            "Sanitizes headers in deterministic order:\nstrip -> strip_special -> squeeze -> fill -> case -> dedupe."
        ),
        options=[
            "strip : Trim leading/trailing whitespace (bare boolean flag).",
            "strip_special : Remove punctuation and symbols other than alphanumeric, underscore, or fill.",
            "squeeze : Collapse consecutive whitespace runs into single spaces.",
            "fill[=CHAR] : Replace spaces with character (bare 'fill' defaults to '_').",
            "case=lower|upper|proper : Transform letter casing.",
            "dedupe : Disambiguate duplicate column names with '_1', '_2' suffixes.",
        ],
        examples=[
            'pytae dirty.csv -clean_columns "strip,fill,case=lower,dedupe"',
            "pytae dirty.csv -clean_columns \"fill='_',case=lower\"",
            'pytae dirty.csv -clean_columns "case=upper"',
        ],
        see_also=["-rename", "-select", "-cols"],
    ),
    "rename": KeywordHelp(
        name="rename",
        flag="-rename SPEC",
        syntax='pytae <path> -rename "old1:new1,old2:new2"',
        summary="Rename one or more columns.",
        description=(
            "Renames columns at this point in the pipeline.\n"
            "Accepts comma-separated 'old:new' pairs. Validates that original columns exist."
        ),
        options=[
            "'old:new, ...' : One or more old_name:new_name mapping pairs.",
        ],
        examples=[
            'pytae penguins.parquet -rename "species:bird_species"',
            'pytae penguins.parquet -rename "bill_length_mm:culmen_length, bill_depth_mm:culmen_depth"',
        ],
        see_also=["-select", "-clean_columns"],
    ),
    "opts": KeywordHelp(
        name="opts",
        flag="-opts OPTS",
        syntax='pytae <path> -opts "key=value, ..."',
        summary="Pass reader-specific options (Excel sheet name, skiprows, headers, encodings).",
        description=(
            "Configures reader parsing options for data ingestion. For Excel files (.xlsx, .xls, .xlsm, .xlsb), "
            "sheet selection MUST be passed via -opts (e.g. -opts \"sheet=Feb\"). Options can be global or targeted "
            "to specific table aliases (e.g. -opts \"skiprows=1, cust:skiprows=3\")."
        ),
        options=[
            'sheet=<name_or_index> : Select Excel worksheet (e.g. "sheet=Feb" or "sheet=0").',
            "skiprows=<N> : Number of rows to skip at start of file.",
            "header=<row> : Row index (0-based) to use for column headers, or None for no header.",
            "<alias>:<opt>=<val> : Targeted option for a specific table alias in multi-file pipelines.",
        ],
        examples=[
            'pytae sales_2024.xlsx -opts "sheet=Feb"',
            'pytae data.xlsx -opts "sheet=RawData, skiprows=2, header=0"',
            'pytae ord=orders.xlsx cust=customers.xlsx -opts "ord:sheet=Q1, cust:skiprows=1" -join "on=cust_id"',
        ],
        see_also=["-dlim", "-encoding", "-fmt"],
    ),
    "join": KeywordHelp(
        name="join",
        flag="-join KEY=VALUE,...",
        syntax='pytae alias1=file1 alias2=file2 -join "on=key[,how=inner]"',
        summary="Join two datasets in the pipeline using Polars SIMD multithreading.",
        description=(
            "Combines two datasets by key columns. When left= and right= are omitted, defaults "
            "to the first two positional input tables. Repeatable to fold in additional files sequentially."
        ),
        options=[
            'on=col : Shared join key column (or \'on="col1,col2"\').',
            'left_on=col, right_on=col : Join keys with differing names (or \'on="left_col:right_col"\').',
            "how=inner|left|right|full|semi|anti|cross : Join method (default: 'inner').",
            "left=alias : Left dataset alias (or 'data' for current pipeline state).",
            "right=alias : Right dataset alias.",
            "validate=1:1|1:m|m:1|m:m : Join cardinality assertion.",
        ],
        examples=[
            'pytae o=orders.parquet u=users.csv -join "on=user_id"',
            'pytae a=a.csv b=b.csv -join "on=\'id:user_id\',how=left"',
        ],
        see_also=["-concat", "-sql", "-opts"],
    ),
    "concat": KeywordHelp(
        name="concat",
        flag="-concat [KEY=VALUE,...]",
        syntax="pytae f1=jan.csv f2=feb.csv -concat",
        summary="Stack multiple datasets vertically row-wise into one pipeline DataFrame.",
        description=(
            "Concatenates two or more datasets along rows using Polars. When called with no arguments, "
            "stacks all positional input tables in order."
        ),
        options=[
            "frames='alias1,alias2,...' : Optional comma-separated list of dataset aliases to stack.",
        ],
        examples=[
            "pytae m1=jan.csv m2=feb.csv m3=mar.csv -concat -o q1.parquet",
            'pytae m1=jan.csv m2=feb.csv m3=mar.csv -concat "frames=\'m1,m2\'"',
        ],
        see_also=["-join", "-opts"],
    ),
    "output": KeywordHelp(
        name="output",
        flag="-o TARGET",
        syntax="pytae <path> [operations] -o <TARGET> [-out_dir <DIR>]",
        summary="Export result to a file, batch format conversion, or clipboard.",
        description=(
            "Routes pipeline output to disk or system clipboard instead of stdout.\n"
            "Supports .parquet, .csv, .txt, .dat, .jsonl, .csv.gz, .jsonl.gz, and 'clip'."
        ),
        options=[
            "<filename> : Export single file to target path (e.g. out.parquet, out.csv).",
            "<format> : In-place or batch format conversion (e.g. -o parquet, -o csv).",
            "clip / clipboard : Copy tabular result directly to system clipboard as TSV.",
            "-out_dir <dir> : Destination folder for exported files.",
        ],
        examples=[
            "pytae penguins.parquet -filter \"species == 'Gentoo'\" -o gentoo.csv",
            "pytae *.csv -o parquet -out_dir converted/   # Batch convert all CSVs to Parquet",
            "pytae penguins.parquet -head 10 -o clip      # Copy 10 rows to clipboard",
        ],
        see_also=["-fmt", "-dlim", "-encoding", "-progress"],
    ),
    "freq": KeywordHelp(
        name="freq",
        flag="-freq COLUMN",
        syntax="pytae <path> -freq <COLUMN>",
        summary="Render in-terminal horizontal frequency bars with counts and percentages.",
        description=("Displays a text-based distribution chart for categorical columns directly in your terminal."),
        options=[
            "COLUMN : Categorical column name to profile.",
        ],
        examples=[
            "pytae penguins.parquet -freq species",
            "pytae penguins.parquet -freq island",
        ],
        see_also=["-hist", "-describe"],
    ),
    "hist": KeywordHelp(
        name="hist",
        flag="-hist COLUMN[:BINS]",
        syntax="pytae <path> -hist <COLUMN[:BINS]>",
        summary="Render in-terminal distribution histogram for numeric columns.",
        description=("Displays ASCII bar distribution and bin counts for numeric columns."),
        options=[
            "COLUMN : Numeric column to bin.",
            "COLUMN:BINS : Optional bin count (default: 10, e.g. body_mass_g:15).",
        ],
        examples=[
            "pytae penguins.parquet -hist body_mass_g",
            'pytae penguins.parquet -hist "body_mass_g:15"',
            "pytae penguins.parquet -hist bill_length_mm:5",
        ],
        see_also=["-freq", "-describe", "-bar", "-scatter"],
    ),
    "bar": KeywordHelp(
        name="bar",
        flag="-bar [SPEC]",
        syntax='pytae <path> -bar [COLUMN | "CAT:VAL" | "VAL,limit=(min,max),pct=true,width=N"]',
        summary="Render in-terminal horizontal bars for metric values across categories.",
        description=(
            "Displays ASCII bar visualizations for metric values (averages, sums, metrics).\n"
            "Automatically selects 1 numeric and 1 non-numeric column when run bare on a 2-column table.\n"
            "Preserves table row order and metadata columns intact, appending 'Bar' to the far right."
        ),
        options=[
            "COLUMN : Metric column to visualize (keeps other columns as context).",
            "CAT:VAL : Explicit category and value columns.",
            "limit=(min,max) : Optional custom bounds for scaling (default: 0 to max).",
            "pct=true|false : Whether to append percentage of total to each bar (default: false).",
            "width=N : Maximum character width of bars (default: 20).",
        ],
        examples=[
            "pytae penguins.parquet -by island -agg avg_mass=mean(body_mass_g) -bar",
            "pytae penguins.parquet -by species -agg avg_mass=mean(body_mass_g) -bar avg_mass",
            'pytae penguins.parquet -by island -agg avg_mass=mean(body_mass_g) -bar "pct=true"',
            'pytae summary.csv -bar "island:avg_mass,limit=(3000,5000)"',
        ],
        see_also=["-freq", "-hist", "-scatter", "-corr"],
    ),
    "scatter": KeywordHelp(
        name="scatter",
        flag="-scatter [SPEC]",
        syntax='pytae <path> -scatter ["X:Y" | "X:Y,width=W,height=H,limit_x=(min,max),limit_y=(min,max)"]',
        summary="Render in-terminal 2D Unicode Braille scatter plot for bivariate data.",
        description=(
            "High-resolution 2D terminal scatter plot using Unicode Braille subpixels (2x4 per cell).\n"
            "Automatically picks 2 numeric columns if the table contains exactly two.\n"
            "Displays X/Y axis ticks and a summary footer with point counts and Pearson correlation (r)."
        ),
        options=[
            "X:Y : Numeric columns for X and Y axes.",
            "width=N : Canvas width in terminal characters (default: 50).",
            "height=N : Canvas height in terminal lines (default: 15).",
            "limit_x=(min,max) : Custom limits for X-axis.",
            "limit_y=(min,max) : Custom limits for Y-axis.",
        ],
        examples=[
            'pytae penguins.parquet -scatter "bill_length_mm:bill_depth_mm"',
            'pytae penguins.parquet -select "bill_length_mm,bill_depth_mm" -scatter',
            'pytae penguins.parquet -scatter "bill_length_mm:bill_depth_mm,width=60,height=20"',
        ],
        see_also=["-corr", "-hist", "-bar", "-plot"],
    ),
    "corr": KeywordHelp(
        name="corr",
        flag="-corr [SPEC]",
        syntax='pytae <path> -corr [pairs | "target=COLUMN" | "method=spearman"]',
        summary="Render pairwise correlation matrix or ranked pairs for numeric columns.",
        description=(
            "Computes pairwise correlations across numeric columns with pairwise null handling.\n"
            "Defaults to a symmetric NxN matrix view; use 'pairs' for a ranked list of unique pairs\n"
            "with visual strength bars, or 'target=col' to screen all features against one target."
        ),
        options=[
            "pairs : Output ranked unique pairs sorted descending by absolute correlation.",
            "target=COL : Correlate all other numeric columns against a single target column.",
            "method=pearson|spearman : Correlation algorithm (default: pearson).",
        ],
        examples=[
            "pytae penguins.parquet -corr",
            "pytae penguins.parquet -corr pairs",
            'pytae penguins.parquet -corr "target=body_mass_g"',
            'pytae penguins.parquet -corr "pairs,method=spearman"',
        ],
        see_also=["-scatter", "-bar", "-describe"],
    ),
    "meta": KeywordHelp(
        name="meta",
        flag="-meta",
        syntax="pytae <file.parquet> -meta",
        summary="Display Parquet metadata (row groups, column statistics, compression, schema) without loading data.",
        description=(
            "Zero-cost inspection: reads only the file footer to output Parquet schema,\n"
            "row counts, row group boundaries, compression codec, and min/max column statistics."
        ),
        options=[],
        examples=[
            "pytae sales.parquet -meta",
        ],
        see_also=["-shape", "-cols", "-dtype", "-glimpse"],
    ),
    "diff": KeywordHelp(
        name="diff",
        flag="-diff SPEC [-tol N]",
        syntax='pytae <file1> -diff <file2> [-tol N]  OR  pytae <file1> -diff "<file2>,on=<key>[,tol=N]"',
        summary="Compare schema and values between two tabular datasets.",
        description=(
            "Compares column lists, types, row counts, null counts, and value differences "
            "between two datasets. By default, rows are compared positionally (0 vs 0, 1 vs 1). "
            "When rows may be inserted, deleted, or reordered, use 'on=key' to align rows by "
            "primary or composite keys before comparing non-key cells."
        ),
        options=[
            "PATH : Target file path to compare against (positional row comparison).",
            '"PATH,on=key" : Key-aware alignment on a primary key column (detects added/removed keys).',
            '"PATH,on=k1:k2" : Composite key alignment on multiple columns separated by colons.',
            '"PATH,tol=N" or -tol N : Numeric absolute tolerance threshold (e.g. tol=0.001 or tol=1e-4).',
            '"PATH,rtol=N" : Relative numeric tolerance threshold for floating-point comparisons.',
            '"PATH,schema" : Fast schema, row-count, and null-count diff without cell comparisons.',
            '"PATH,rows" (or as_df=true) : Return a DataFrame of differing rows (_diff_status, keys/_row_idx, _diff_cols, <col>_left/<col>_right) that can be piped or exported with -o.',
        ],
        examples=[
            "pytae current.parquet -diff previous.parquet",
            "pytae current.parquet -diff previous.parquet -tol 0.001",
            'pytae current.parquet -diff "previous.parquet,on=customer_id"',
            'pytae current.parquet -diff "previous.parquet,on=store_id:product_id,tol=1e-4"',
            'pytae current.parquet -diff "previous.parquet,on=id,rows" -o mismatches.parquet',
        ],
        see_also=["-tol", "-meta", "-cols", "-dtype"],
    ),
    "tol": KeywordHelp(
        name="tol",
        flag="-tol N",
        syntax="pytae <file1> -diff <file2> -tol <N>",
        summary="Set numeric threshold / tolerance for -diff.",
        description=(
            "Specifies an absolute numeric threshold for cell-by-cell comparisons in -diff. "
            "Numeric cells differing by less than or equal to N are treated as matching."
        ),
        options=[
            "N : Floating-point threshold (e.g. 0.001, 1e-4).",
        ],
        examples=[
            "pytae current.parquet -diff previous.parquet -tol 0.001",
            "pytae current.parquet -diff previous.parquet -tol 1e-5",
        ],
        see_also=["-diff"],
    ),
    "i": KeywordHelp(
        name="i",
        flag="-i",
        syntax="pytae [path ...] -i",
        summary="Launch full-screen interactive terminal data explorer and live ':' pipeline REPL.",
        description=(
            "Launches an interactive full-screen alternate-screen buffer data explorer.\n"
            "- Bare `pytae -i` opens directly into the `pytae>` prompt so you can run `!ls`/`!cd` or load tables (`p = sample:penguins`, `df = file.parquet`).\n"
            "- Sticky row index and column header pins while scrolling with arrow keys, PageUp/PageDown, `[`/`]` column paging, `g` 4-corner cycle, `G` jump `row,col`, and vi keys (h/j/k/l, u/d).\n"
            "- Multi-file tabs: pass multiple files (`pytae ord=orders.parquet cust=customers.csv -i`) or assign tabs inside `:` (`name = path.parquet` or `name = -filter ...`), switch real tables with `Tab`/`Shift+Tab`, and toggle the pinned `>` output tab with `o`.\n"
            "- On-demand 60/40 `:` Terminal + live `Variables` HUD (75/25 split on wide terminals): run Pytae CLI pipelines, `%py` (persistent Python namespace with DataFrame auto-tabbing and `@var` expansion/inspection), `%sql` (quote-free multi-line SQL), and `!shell` commands. `2xEnter`/`Ctrl+d` runs, `Ctrl+w` moves focus to Table, `:` returns to Terminal preserving draft, `Ctrl+r` searches persistent history (`~/.pytae/history.json`), `Ctrl+c` clears draft, and `Esc` returns to 100% Table view.\n"
            "- Quick find & cell peek: press `/` (`abc` substring, `\"exact\"`, `~regex`, `null`; `Tab` cycles col -> all -> header; `n`/`N` cycles matches), `z` zooms column width, and `Enter` peeks a cell's full untruncated value.\n"
            "- Live exploration: `f`/`F` AND-stacked quick cell filter (`==` -> `!=` keeping nulls -> remove), `s`/`S` cumulative multi-column sort (`▲1`/`▼2`), `Ctrl+y` copies the runnable `-filter ... -arrange ...` CLI snippet, and `i` opens column stats (2nd tap promotes full `freq` or 10-bin `hist` to `>`).\n"
            "- Per-tab instant formatting on the focused column: `,` commas, `p` `%`/`bps`, `m` `K`/`M`/`B`, `.` `0dp`-`6dp`, `t` `UPPER`/`lower`/`Proper` (auto-trimmed), and `0` universal reset (focused col -> all formats, filters, sorts & zoom).\n"
            "- Selection, copy & export: `v` cycles **Block -> Full Row -> Full Column -> Off** with live `Count`/`Sum`/`Avg` math; `c` copies cell or highlighted selection (with headers), `a` copies all visible/filtered rows (with headers), `E` exports raw typed data to disk, `:drop` closes active/named tab(s) & frees OS RAM (or clears `>`), `?` toggles quick help, and `qq` (or `:q` in `:` terminal) exits safely."
        ),
        options=[
            "Arrow keys / h,j,k,l / [,] / g / G : Move cursor (`[`/`]` page cols, `g` 4-corner cycle, `G` jump row,col, `Enter` peek cell).",
            "Tab / Shift+Tab / T / o : Cycle real table tabs (`Tab`/`Shift+Tab`), jump to a table by name (`T`), or toggle pinned `>` output tab (`o`).",
            ": / Ctrl+w / Ctrl+l / Esc : Focus `pytae>` Terminal (`:`), Table (`Ctrl+w`), `Variables` explorer (`Ctrl+l`; `↑`/`↓` + `Enter` to open/inspect), or close back to 100% Table (`Esc`).",
            "v : Cycle selection Block -> Row -> Col -> Off with live Count/Sum/Avg (`Esc` snaps back to anchor cell).",
            "c / a / E / Ctrl+y : Copy cell or selection with headers (`c`), all visible rows with headers (`a`), export raw typed data (`E`), or copy filter/sort CLI (`Ctrl+y`).",
            "/ / n / N : Find inside table (`abc`, `\"exact\"`, `~regex`, `null`; `/` when empty or `Tab` cycles col -> all -> header).",
            "f / F, s / S : Quick AND-stacked cell filter (`f`/`F`) and cumulative multi-column sort (`s`/`S`).",
            "i / z : Inline stats drawer (2nd tap `i`: full `freq`/`hist` in `>`) and column zoom (`z`).",
            ", / p / m / . / t / 0 : Per-tab focused-column formatting (commas, %/bps, K/M/B, 0-6dp, case+trim, `0` reset to original).",
            ":drop [tab ...] : Clear `>` output or close active/named tab(s) and release OS RAM.",
            "? : Toggle quick-help keybinding drawer.",
            "qq / :q : Press `q` twice (or type `:q` in `:` terminal) to exit (`Esc`, `Ctrl+c`, `Ctrl+z` never exit accidentally).",
        ],
        examples=[
            "pytae -i",
            "pytae data.parquet -i",
            'pytae data.parquet -filter "body_mass_g > 4000" -i',
            "pytae ord=orders.parquet cust=customers.csv -i",
        ],
        see_also=["-head", "-tail", "-glimpse", "-describe"],
    ),
    "head": KeywordHelp(
        name="head",
        flag="-head [LIMIT]",
        syntax="pytae <path> [-by <cols>] -head [LIMIT]",
        summary="Print the first N rows or proportion (default: 5), group-aware with -by.",
        description=(
            "Limits the working DataFrame to the first N rows or proportion of rows.\n"
            "When paired with -by, extracts top rows per group. When paired with -arrange, selects top records."
        ),
        options=[
            "N : Number of rows (default: 5, e.g. -head 10).",
            "P% : Proportion of rows (e.g. -head 10% or -head 0.1).",
            "'N, ties=true' : Include all boundary ties from preceding -arrange.",
            "-by <cols> : Extract top rows within each group.",
        ],
        examples=[
            "pytae penguins.parquet -head",
            "pytae penguins.parquet -head 10",
            "pytae penguins.parquet -head 10%",
            'pytae penguins.parquet -arrange "body_mass_g desc" -head 3',
            'pytae penguins.parquet -by species -arrange "body_mass_g desc" -head 2',
            'pytae penguins.parquet -arrange "body_mass_g desc" -head "3, ties=true"',
        ],
        see_also=["-tail", "-arrange", "-by", "-sample"],
    ),
    "tail": KeywordHelp(
        name="tail",
        flag="-tail [LIMIT]",
        syntax="pytae <path> [-by <cols>] -tail [LIMIT]",
        summary="Print the last N rows or proportion (default: 5), group-aware with -by.",
        description=(
            "Limits the working DataFrame to the last N rows or proportion of rows.\n"
            "When paired with -by, extracts bottom rows per group."
        ),
        options=[
            "N : Number of rows (default: 5, e.g. -tail 10).",
            "P% : Proportion of rows (e.g. -tail 10% or -tail 0.1).",
            "'N, ties=true' : Include all boundary ties from preceding -arrange.",
            "-by <cols> : Extract bottom rows within each group.",
        ],
        examples=[
            "pytae penguins.parquet -tail",
            "pytae penguins.parquet -tail 10",
            "pytae penguins.parquet -tail 10%",
            'pytae penguins.parquet -arrange "body_mass_g desc" -tail 3',
            'pytae penguins.parquet -by species -arrange "body_mass_g desc" -tail 2',
        ],
        see_also=["-head", "-arrange", "-by", "-sample"],
    ),
    "shape": KeywordHelp(
        name="shape",
        flag="-shape",
        syntax="pytae <path> -shape",
        summary="Print dataset dimensions as (rows, cols).",
        description="Prints (rows, cols) dimensions. For Parquet files, reads metadata instantly without loading rows into RAM.",
        options=[],
        examples=[
            "pytae penguins.parquet -shape",
            "pytae penguins.parquet -filter \"species == 'Gentoo'\" -shape",
        ],
        see_also=["-head", "-cols", "-meta"],
    ),
    "cols": KeywordHelp(
        name="cols",
        flag="-cols [ORDER]",
        syntax="pytae <path> -cols [asc|desc]",
        summary="Print column header names.",
        description="Prints column headers in file order (default) or sorted alphabetically (asc|desc).",
        options=[
            "asc : Sort alphabetically A-Z.",
            "desc : Sort alphabetically Z-A.",
        ],
        examples=[
            "pytae penguins.parquet -cols",
            "pytae penguins.parquet -cols asc",
        ],
        see_also=["-dtype", "-shape", "-select"],
    ),
    "dtype": KeywordHelp(
        name="dtype",
        flag="-dtype [ORDER]",
        syntax="pytae <path> -dtype [asc|desc]",
        summary="Print column datatypes.",
        description="Prints column names and their pandas datatypes.",
        options=["asc|desc : Sort alphabetically by column name."],
        examples=[
            "pytae penguins.parquet -dtype",
            "pytae penguins.parquet -dtype asc",
        ],
        see_also=["-cols", "-glimpse", "-nulls"],
    ),
    "nulls": KeywordHelp(
        name="nulls",
        flag="-nulls [ORDER]",
        syntax="pytae <path> -nulls [asc|desc]",
        summary="Print count and percentage of missing (NaN/null) values per column.",
        description="Counts nulls per column to quickly spot missing data.",
        options=["asc|desc : Sort alphabetically by column name."],
        examples=[
            "pytae penguins.parquet -nulls",
            "pytae penguins.parquet -nulls desc",
        ],
        see_also=["-dropna", "-fillna"],
    ),
    "schema": KeywordHelp(
        name="schema",
        flag="-schema",
        syntax="pytae <path> -schema",
        summary="Print concise schema summary: columns, dtypes, null counts/percentages, and cardinality.",
        description=(
            "Renders a compact, complete tabular overview of the dataset schema, including column names, "
            "data types, missing count and percentage, and distinct unique count per column."
        ),
        options=[],
        examples=[
            "pytae penguins.parquet -schema",
            'pytae a=a.parquet b=b.parquet -join "left=a,right=b,on=id" -schema',
        ],
        see_also=["-cols", "-dtype", "-nulls", "-glimpse", "-describe"],
    ),
    "sample": KeywordHelp(
        name="sample",
        flag="-sample [SPEC]",
        syntax="pytae <path> -sample [N|P%|P] [-seed S]",
        summary="Sample rows by count, fraction, or percentage with optional random seed.",
        description=(
            "Extracts a random sample of rows from the dataset.\n"
            "Accepts an integer count (e.g. -sample 10), a decimal fraction (e.g. -sample 0.05), "
            "or a percentage string (e.g. -sample 5%).\n"
            "Use -seed for reproducible sampling."
        ),
        options=[
            "N : Integer number of rows to sample (default: 5).",
            "P% : Percentage of rows to sample (e.g. -sample 10% or -sample 5%).",
            "P : Decimal fraction of rows to sample (e.g. -sample 0.1 for 10%).",
            "-seed N : Random integer seed for deterministic, reproducible sampling.",
        ],
        examples=[
            "pytae penguins.parquet -sample",
            "pytae penguins.parquet -sample 10",
            "pytae penguins.parquet -sample 5% -seed 42",
            "pytae penguins.parquet -sample 0.1",
        ],
        see_also=["-head", "-tail", "-arrange"],
    ),
    "dropna": KeywordHelp(
        name="dropna",
        flag="-dropna [COLS]",
        syntax='pytae <path> -dropna ["col1,col2"]',
        summary="Drop rows containing missing (NaN/null) values.",
        description=(
            "Zero-Data-Loss safety default: Bare -dropna defaults to how='all' (drops only 100% blank rows);\n"
            "-dropna 'col1,col2' drops rows missing any specified column (how='any');\n"
            "-dropna how=any drops rows with any missing value across the entire dataset;\n"
            "-dropna 'col1,col2,how=all' drops rows only if all specified columns are missing."
        ),
        options=[
            "Bare flag : Drop row only if ALL columns contain null (how='all', Zero Data Loss default).",
            '"col1,col2" : Drop row if ANY specified column contains null (how=\'any\', target default).',
            "how=any : Drop row if ANY column across the table contains null (complete cases).",
            "how=all : Drop row only if ALL columns across the table are null (bare flag equivalent).",
            '"col1,col2,how=all" : Drop row only if ALL specified columns contain null simultaneously.',
        ],
        examples=[
            "pytae penguins.parquet -dropna",
            'pytae penguins.parquet -dropna "sex, body_mass_g"',
            "pytae penguins.parquet -dropna how=any",
            'pytae penguins.parquet -dropna "sex, body_mass_g, how=all"',
        ],
        see_also=["-fillna", "-nulls"],
    ),
    "fillna": KeywordHelp(
        name="fillna",
        flag="-fillna SPEC",
        syntax='pytae <path> -fillna "<SPEC>"',
        summary="Fill missing values with a scalar, column mapping, or column subset.",
        description=(
            "Fills null/missing values across the DataFrame or in specific columns.\n"
            "- A scalar value fills all type-appropriate columns (e.g. 0 for numeric, 'missing' for string).\n"
            "- A column mapping 'col1:val1, col2:val2' fills specified columns with specific values.\n"
            "- A value followed by columns 'val, col1, col2' fills specific columns with that scalar."
        ),
        options=[
            "VAL : Scalar value to fill matching columns (e.g. 0, 'missing').",
            "'col1:val1, col2:val2' : Column-specific fill values.",
            "'val, col1, col2' : Fill specific columns with the given scalar value.",
        ],
        examples=[
            "pytae penguins.parquet -fillna 0",
            'pytae penguins.parquet -fillna "missing"',
            'pytae penguins.parquet -fillna "sex:unknown, body_mass_g:0"',
            'pytae penguins.parquet -fillna "0, bill_length_mm, body_mass_g"',
        ],
        see_also=["-dropna", "-nulls"],
    ),
    "distinct": KeywordHelp(
        name="distinct",
        flag="-distinct [SPEC]",
        syntax='pytae <path> -distinct ["col1,col2[,keep=first|last|false]"]',
        summary="Drop duplicate rows (across all or specific columns, with keep control).",
        description="Drops duplicate records, with configurable duplicate retention (first, last, or drop all).",
        options=[
            "Bare flag : Deduplicate across all columns (default keep=first).",
            '"col1,col2" : Deduplicate restricted to specified subset of columns.',
            "keep=first : Keep first occurrence of duplicates (default).",
            "keep=last : Keep last occurrence of duplicates.",
            "keep=false / keep=none : Drop all occurrences of duplicates.",
        ],
        examples=[
            'pytae penguins.parquet -select "species,island" -distinct',
            'pytae penguins.parquet -distinct "species,island"',
            'pytae penguins.parquet -distinct "species,island,keep=last"',
            'pytae penguins.parquet -distinct "keep=last"',
        ],
        see_also=["-dropna", "-filter"],
    ),
    "dups": KeywordHelp(
        name="dups",
        flag="-dups [SPEC]",
        syntax='pytae <path> -dups ["col1,col2"]',
        summary="Filter to duplicate rows (across all or specific columns).",
        description="Retains all rows that have duplicate records, sorted by the checked columns so duplicates appear grouped together.",
        options=[
            "Bare flag : Find duplicate rows across all columns.",
            '"col1,col2" : Find duplicate rows sharing values on specified subset of columns.',
        ],
        examples=[
            "pytae orders.parquet -dups",
            'pytae orders.parquet -dups "cust_id"',
            'pytae orders.parquet -dups "cust_id,order_date"',
        ],
        see_also=["-distinct", "-count", "-freq"],
    ),
    "outliers": KeywordHelp(
        name="outliers",
        flag="-outliers [SPEC]",
        syntax='pytae <path> -outliers ["col[,method=iqr|zscore|mad][,k=1.5][,drop=true]"]',
        summary="Filter to statistical outlier rows (or inliers if drop=true).",
        description=(
            "Detects and filters rows containing statistical outliers across numeric columns.\n"
            "Supported methods:\n"
            "- iqr: Tukey's fences (Q1 - k*IQR, Q3 + k*IQR), default k=1.5\n"
            "- zscore: Standard score (|x - mean| / std > threshold), default threshold=3.0\n"
            "- mad: Median Absolute Deviation (0.6745 * |x - med| / mad > threshold), default threshold=3.5\n"
            "Supports group-scoped threshold calculation when preceded by -by."
        ),
        options=[
            "Bare flag : Detect outliers across all numeric columns.",
            '"col" : Detect outliers in specified column.',
            '"col1,col2" : Detect outliers across multiple columns (default any).',
            "method=iqr|zscore|mad : Outlier detection algorithm (default: iqr).",
            "k=<num> / thresh=<num> : Multiplier / threshold value.",
            "drop=true / invert=true : Invert filter to retain inliers (drop outliers).",
            "which=any|all : Whether outlier in any or all specified columns.",
        ],
        examples=[
            "pytae orders.parquet -outliers sales",
            'pytae orders.parquet -outliers "sales,method=zscore,thresh=3"',
            'pytae orders.parquet -outliers "sales,k=3,drop=true"',
            'pytae orders.parquet -by region -outliers sales',
        ],
        see_also=["-filter", "-describe", "-hist", "-by"],
    ),
    "count": KeywordHelp(
        name="count",
        flag="-count [SPEC]",
        syntax='pytae <path> -count ["col1,col2[,sort=true|false][,name=n]"]',
        summary="Count occurrences of unique combinations of columns (or total rows).",
        description=(
            "Counts occurrences of unique combinations of columns, sorted descending by count by default.\n"
            "- Bare flag: counts total rows (or counts by -by columns if placed after -by).\n"
            "- Specified columns: counts occurrences of unique combinations of those columns.\n"
            "- sort=false: preserves original encounter order.\n"
            "- name=<name>: customizes the output count column name (default 'n')."
        ),
        options=[
            "Bare flag : Count total rows (or groups if preceded by -by).",
            '"col1,col2" : Count occurrences of unique combinations of specified columns.',
            "sort=false : Preserve encounter order instead of sorting descending by count.",
            "name=<name> : Custom column name for the count tally (default 'n').",
        ],
        examples=[
            "pytae penguins.parquet -count species",
            'pytae penguins.parquet -count "species,island"',
            'pytae penguins.parquet -count "species,sort=false"',
            'pytae penguins.parquet -count "species,name=total"',
            "pytae penguins.parquet -by species -count",
            "pytae penguins.parquet -count",
        ],
        see_also=["-agg", "-distinct", "-by", "-freq"],
    ),
    "pretty": KeywordHelp(
        name="pretty",
        flag="-pretty",
        syntax="pytae <path> [operations] -pretty",
        summary="Force boxed UTF-8 table rendering regardless of output target.",
        description="Renders output using boxed UTF-8 borders, even when piped or redirected.",
        options=[],
        examples=[
            "pytae penguins.parquet -head 5",
        ],
        see_also=["-pager", "-round"],
    ),
    "pager": KeywordHelp(
        name="pager",
        flag="-pager",
        syntax="pytae <path> [operations] -pager",
        summary="Pipe output through system pager ($PAGER or less).",
        description="Pipes wide or long output through the terminal pager for comfortable scrolling.",
        options=[],
        examples=[
            "pytae large.parquet -describe -pager",
            "pytae penguins.parquet -head 50 -pager",
        ],
        see_also=["-pretty"],
    ),
    "round": KeywordHelp(
        name="round",
        flag="-round N",
        syntax="pytae <path> [operations] -round <N>",
        summary="Round numeric columns to N decimal places before printing.",
        description="Rounds numeric float columns to N decimal places; non-numeric columns remain untouched.",
        options=["N : Number of decimal places."],
        examples=[
            "pytae penguins.parquet -by species -agg mean -round 2",
            "pytae penguins.parquet -describe -round 1",
        ],
        see_also=["-pretty", "-agg"],
    ),
    "time": KeywordHelp(
        name="time",
        flag="-time [N]",
        syntax="pytae <path> [operations] -time [N]",
        summary="Measure and print pipeline execution time over 1 or N runs.",
        description=(
            "Measures wall-clock execution time of the full CLI pipeline.\n"
            "- Bare '-time' (or '-time 1') runs the pipeline once and prints the elapsed time.\n"
            "- '-time N' (e.g. '-time 10') executes the full pipeline N times (printing normal output\n"
            "  on the first run) and reports average, minimum, maximum, and total execution time."
        ),
        options=[
            "Bare flag : Run once and report elapsed time.",
            "N : Positive integer number of benchmark runs (reports avg, min, max, and total).",
        ],
        examples=[
            "pytae penguins.parquet -shape -time",
            "pytae penguins.parquet -by species -agg mean -time 10",
        ],
        see_also=["-progress"],
    ),
    "check": KeywordHelp(
        name="check",
        flag="-check [PATHS...]",
        syntax="pytae -check [PATH...]",
        summary="Statically inspect Python files and check pytae DSL expressions for syntax errors.",
        description=(
            "Statically parses Python scripts (using ast.parse) and validates all pytae DSL expressions\n"
            "passed to .mutate(), .filter(), .select(), .arrange(), and .agg().\n"
            "Catches unclosed parentheses, malformed case_when() tuples, retired syntax,\n"
            "and invalid operators before running code. Perfect for CI and git pre-commit hooks."
        ),
        options=[
            "PATHS : One or more Python files or directories to recursively inspect (default: current directory).",
        ],
        examples=[
            "pytae -check pipeline.py",
            "pytae -check src/ tests/",
            "pytae -check",
        ],
        see_also=["-mutate", "-filter", "-select"],
    ),
    "doc": KeywordHelp(
        name="doc",
        flag="-doc QUERY",
        syntax="pytae -doc <keyword or query>",
        summary="Search documentation, guides, and Python API using SQLite FTS5 (BM25).",
        description=(
            "Searches full-text documentation index across CLI flags, Python API verbs, recipes, "
            "and detailed guides. Supports natural language queries, multi-word phrases, and synonyms."
        ),
        options=[
            "QUERY : Keyword, topic, or phrase (e.g. 'explode', 'diff on key', 'grouped percentiles').",
        ],
        examples=[
            "pytae -doc explode",
            'pytae -doc "diff on key"',
            'pytae -doc "case when"',
        ],
        see_also=["-help", "-cheatsheet", "-mcp"],
    ),
    "mcp": KeywordHelp(
        name="mcp",
        flag="-mcp",
        syntax="pytae -mcp",
        summary="Launch Model Context Protocol (MCP) stdio server for AI agents.",
        description=(
            "Starts an in-memory JSON-RPC 2.0 stdio Model Context Protocol (MCP) server exposing "
            "pytae documentation search and cheatsheet tools directly to Cursor, VS Code, and Copilot."
        ),
        options=[],
        examples=[
            "pytae -mcp",
        ],
        see_also=["-doc", "-help"],
    ),
    "mask": KeywordHelp(
        name="mask",
        flag="-mask SPEC",
        syntax='pytae <path> -mask "<SPEC>" [-key <KEY>] [-salt <SALT>] [-vault <PATH>]',
        summary="Mask sensitive columns using hashing, redaction, key-based encryption, or tokenization.",
        description=(
            "Mask sensitive columns using one-way cryptographic hashing (hash/sha256), "
            "redaction (redact), key-based reversible authenticated encryption (encrypt), "
            "or reversible pseudonym tokenization with a lookup vault (tokenize)."
        ),
        options=[
            "col=hash : One-way cryptographic SHA-256 hash (supports optional -salt).",
            "col=redact : Replace non-null values with '***'.",
            "col=encrypt : Reversible authenticated encryption (requires -key).",
            "col=tokenize : Reversible pseudonym tokenization saved to -vault.",
            "-key <SECRET> : Secret key for reversible encryption/decryption.",
            "-salt <SALT> : Optional salt for one-way hashing.",
            "-vault <PATH> : Vault mapping file (.parquet, .csv, .json) for tokenization.",
        ],
        examples=[
            'pytae users.csv -mask "email=hash, ssn=redact"',
            'pytae users.csv -mask "ssn=encrypt, email=encrypt" -key "MyKey123" -o masked.parquet',
            'pytae users.csv -mask "name=tokenize, ssn=tokenize" -vault vault.parquet -o dev.parquet',
            'pytae users.csv -mask "email=hash" -salt "company_salt"',
        ],
        see_also=["-unmask", "-key", "-vault", "-salt"],
    ),
    "unmask": KeywordHelp(
        name="unmask",
        flag="-unmask COLS",
        syntax='pytae <path> -unmask "<COLS>" [-key <KEY>] [-vault <PATH>]',
        summary="Unmask, decrypt, or de-tokenize columns previously protected with -mask.",
        description=(
            "Unmask / decrypt / de-tokenize columns that were previously masked using "
            "-key (authenticated decryption) or -vault (tokenization lookup)."
        ),
        options=[
            "COLS : Comma-separated column names to unmask.",
            "-key <SECRET> : Secret key used to decrypt encrypted columns.",
            "-vault <PATH> : Path to the vault mapping file used during tokenization.",
        ],
        examples=[
            'pytae masked.parquet -unmask "ssn, email" -key "MyKey123"',
            'pytae dev.parquet -unmask "name, ssn" -vault vault.parquet',
            'pytae dev.parquet -unmask "name, ssn" -key "MyKey123" -vault vault.parquet',
        ],
        see_also=["-mask", "-alias", "-key", "-vault"],
    ),
    "alias": KeywordHelp(
        name="alias",
        flag="-alias SPEC",
        syntax='pytae <path> -alias "<SPEC>" [-seed N]',
        summary="Replace raw or hashed column values with deterministic, human-readable aliases.",
        description=(
            "Maps sensitive or already-hashed column values into readable, deterministic pseudonyms\n"
            "using curated zero-dependency presets (`company`, `name`, `email`, `city`, `alias`, `code`).\n"
            "Controlled strictly by `-seed` for presentation/readability (join-safe across tables with the\n"
            "same `-seed`, auto-disambiguates collisions). Use `-mask` / `-unmask` for security."
        ),
        options=[
            'col=company (or org/corp) : e.g. "Good Weather Corp", "Silver Cedar LLC".',
            'col=name (or person) : e.g. "Jordan Brooks", "Maya Lin".',
            'col=email : e.g. "jordan.brooks@goodweather.example".',
            'col=city (or place/region) : e.g. "Northbrook", "Clearwater".',
            'col=alias (default; or friendly/readable/product) : e.g. "Calm River".',
            'col=code (or short/id) : e.g. "A7K-492".',
            "-seed <N> : Reproducible seed to rotate readable alias mapping.",
        ],
        examples=[
            'pytae sales.parquet -alias "customer=company, rep=name" -seed 42',
            'pytae hashed.parquet -alias "cust_hash=company, email=email" -seed 7',
            'pytae hashed.parquet -mutate "display = customer_name" -alias "display=company" -seed 42',
        ],
        see_also=["-mask", "-unmask", "-seed"],
    ),
    "assert": KeywordHelp(
        name="assert",
        flag="-assert CONDITIONS",
        syntax='pytae <path> -assert "<CONDITIONS>"',
        summary="Validate that all rows satisfy data quality conditions, failing fast on violation.",
        description=(
            "Evaluates pytae filter expressions across all rows at this point in the pipeline.\n"
            "If all rows pass, the DataFrame continues unchanged. If any row violates the condition\n"
            "(or evaluates to null), execution stops with a detailed summary and sample failing rows."
        ),
        options=[
            "col > 0 : Assert numeric bounds.",
            "col.is_not_null() : Assert non-null constraint.",
            "col in ['A', 'B'] : Assert allowed categorical values.",
        ],
        examples=[
            'pytae penguins.parquet -assert "body_mass_g > 0"',
            'pytae orders.parquet -assert "order_id.is_not_null() and amount >= 0" -o valid.parquet',
        ],
        see_also=["-filter", "-dropna", "-nulls"],
    ),
    "explode": KeywordHelp(
        name="explode",
        flag="-explode COLUMNS",
        syntax='pytae <path> -explode "<COLUMNS>"',
        summary="Unnest / explode list or array columns into one row per element.",
        description=(
            "Expands list-typed or array-typed columns vertically so each element becomes its own row,\n"
            "repeating values in other columns."
        ),
        options=[
            "col : Explode a single list column.",
            "col1,col2 : Simultaneously explode multiple aligned list columns.",
        ],
        examples=[
            "pytae events.parquet -explode tags",
            'pytae orders.parquet -explode "items,quantities"',
        ],
        see_also=["-long", "-wide", "-mutate"],
    ),
    "describe": KeywordHelp(
        name="describe",
        flag="-describe",
        syntax="pytae <path> [operations] -describe",
        summary="Compute summary statistics for all numeric and categorical columns.",
        description=(
            "Calculates descriptive statistics including count, nulls, mean, std, min, "
            "25%, 50% (median), 75%, and max across DataFrame columns."
        ),
        options=[],
        examples=[
            "pytae sample:penguins -describe",
            "pytae sample:tips -describe",
        ],
        see_also=["-shape", "-cols", "-nulls", "-glimpse"],
    ),
    "glimpse": KeywordHelp(
        name="glimpse",
        flag="-glimpse",
        syntax="pytae <path> [operations] -glimpse",
        summary="Transposed overview of columns, data types, and sample head values.",
        description=(
            "Provides an ergonomic vertical transposed view of the table schema, similar to "
            "dplyr's glimpse() or tibble inspection. Useful for wide tables with dozens of columns."
        ),
        options=[],
        examples=[
            "pytae sample:penguins -glimpse",
            "pytae sample:titanic -glimpse",
        ],
        see_also=["-describe", "-cols", "-dtype", "-shape"],
    ),
    "nrows": KeywordHelp(
        name="nrows",
        flag="-nrows N",
        syntax="pytae <path> -nrows <N>",
        summary="Limit the number of rows read from the source dataset file.",
        description=(
            "Reads only the first N rows at ingestion time. For large files (CSV, Parquet), "
            "this accelerates preview and exploration without parsing the entire file into memory."
        ),
        options=[
            "N : Integer row limit to ingest (e.g. -nrows 1000).",
        ],
        examples=[
            "pytae penguins.parquet -nrows 50 -describe",
            "pytae large.csv -nrows 100 -cols",
        ],
        see_also=["-head", "-sample", "-shape"],
    ),
    "dlim": KeywordHelp(
        name="dlim",
        flag="-dlim CHAR",
        syntax="pytae <path> -dlim <CHAR>",
        summary="Specify custom column delimiter character for delimited text files.",
        description=(
            "Sets the separator character for CSV/TSV/DAT files. Supports escaped sequences like '\\t' "
            "for tabs or '|' for pipe-delimited files."
        ),
        options=[
            "CHAR : Field delimiter character (e.g. ',' or '\\t' or '|').",
        ],
        examples=[
            'pytae data.tsv -dlim "\\t" -head 5',
            'pytae export.dat -dlim "|" -shape',
        ],
        see_also=["-encoding", "-fmt", "-opts"],
    ),
    "encoding": KeywordHelp(
        name="encoding",
        flag="-encoding CODEC",
        syntax="pytae <path> -encoding <CODEC>",
        summary="Specify text character encoding for reading or writing text files.",
        description=(
            "Configures text character encoding (e.g. 'utf-8', 'latin-1', 'cp1252', 'iso-8859-1'). "
            "Useful when ingesting legacy European or Windows text files with special characters."
        ),
        options=[
            "CODEC : Encoding name (e.g. 'utf-8', 'latin-1', 'cp1252').",
        ],
        examples=[
            "pytae legacy.csv -encoding latin-1 -head 5",
            "pytae windows.txt -encoding cp1252 -o clean.parquet",
        ],
        see_also=["-dlim", "-fmt", "-opts"],
    ),
    "fmt": KeywordHelp(
        name="fmt",
        flag="-fmt FORMAT",
        syntax="pytae <path> -fmt <FORMAT>",
        summary="Explicitly specify input file format when piping from stdin or using extensionless files.",
        description=(
            "Overrides format autodetection. Supports 'parquet', 'csv', 'tsv', 'jsonl', 'ndjson', 'arrow', 'excel'."
        ),
        options=[
            "FORMAT : File format identifier (e.g. 'csv', 'parquet', 'jsonl').",
        ],
        examples=[
            "cat stream.csv | pytae - -fmt csv -shape",
            "pytae raw_blob -fmt parquet -head 5",
        ],
        see_also=["-o", "-dlim", "-encoding"],
    ),
    "complete": KeywordHelp(
        name="complete",
        flag="-complete SPEC",
        syntax='pytae <path> [-by <grp>] -complete "<col1>, <col2>[, <col3>=[...], fill=0]"',
        summary="Turn implicit missing combinations into explicit rows (panel/time-series completion).",
        description=(
            "Crosses specified columns into a complete Cartesian grid and left-joins the data onto it. "
            "Supports explicit domain lists (e.g. stage=['Stage 1', 'Stage 2', 'Stage 3']), optional fill= "
            "(scalar or dict, applied only to newly inserted rows), and preceding -by for per-group completion."
        ),
        options=[
            "<col1>, <col2> : Columns whose observed unique non-null values form the completion grid.",
            "<col>=[v1, v2, ...] : Explicit domain list (preserves order even if values are absent in the subset).",
            "fill=<scalar|dict> : Value(s) to fill ONLY newly inserted rows (pre-existing nulls stay untouched).",
            "-by <grp> : Perform completion independently within each group.",
        ],
        examples=[
            'pytae ecl.csv -complete "bank, quarter, fill=0"',
            'pytae ecl.csv -complete "bank, stage=[\'Stage 1\', \'Stage 2\', \'Stage 3\'], fill={\'ecl\': 0}"',
            'pytae ecl.csv -by country -complete "bank, quarter, fill=0"',
        ],
        see_also=["-fillna", "-pivot", "-wide", "-long"],
    ),
    "facet": KeywordHelp(
        name="facet",
        flag="-facet SPEC",
        syntax='pytae <path> -facet "by=<col>, ncols=<n>[, order=[...], sharex=true]" -plot "kind=..." [-set "..."]',
        summary="Split a -plot chart into a 1D (by=) or 2D (rows=, cols=) small-multiples grid.",
        description=(
            "Mirrors Plotter.facet() in the CLI. Must precede -plot, allowing by= inside -plot to remain "
            "free for series hue/stacking and supporting multi-layer faceted charts."
        ),
        options=[
            "by=<col>, ncols=<n> : 1D facet grid across unique values of <col>.",
            "rows=<col>, cols=<col> : 2D facet grid.",
            "order=[v1, v2, ...] : Custom panel ordering.",
            "sharex=true, sharey=true, figsize=(w, h), style=<str> : Shared scales and figure styling.",
        ],
        examples=[
            'pytae sample:penguins -facet "rows=island, cols=sex, sharex=true, sharey=true" -plot "kind=scatter, x=bill_length_mm, y=bill_depth_mm, color=species" -set "on=all, grid=both" -o grid.png',
            'pytae ecl.csv -facet "by=bank, ncols=2" -plot "kind=bar, x=quarter, y=value, by=stage, stacked=true" -plot "kind=hline, y=0, linestyle=--" -set "on=primary, yfmt=compact" -o ecl.png',
        ],
        see_also=["-plot", "-set"],
    ),
    "plot": KeywordHelp(
        name="plot",
        flag="-plot SPEC",
        syntax='pytae <path> -plot "kind=<type>, x=<col>[, y=<col>, by=<col>, style=<style>]"',
        summary="Generate publication-grade Matplotlib plots (line, bar, scatter, box, hist, kde, heatmap, etc.).",
        description=(
            "Creates visual data charts via pytae Plotter with automatic spine/layout cleanup. "
            "Kinds include: line, bar, barh, area, scatter, hexbin, pie, box, hist, kde, density, heatmap."
        ),
        options=[
            "kind=<type> : Chart type (line, bar, barh, area, scatter, hexbin, pie, box, hist, kde, heatmap).",
            "x=<col> : X-axis column name (or value column for hist/kde).",
            "y=<col> : Y-axis column name (optional for 1D distributions or wide data).",
            "by=<col> : Grouping / hue categorical column (use -facet to split into panels).",
            "title=<str> : Chart or figure title.",
            "xlabel=<str>, ylabel=<str> : Axis labels.",
            "style=<bool|str> : True (pytae clean defaults), False (raw matplotlib), or matplotlib stylesheet name.",
            "save=<path> : Save image directly to file (or use -o plot.png).",
        ],
        examples=[
            'pytae sample:penguins -plot "kind=scatter, x=bill_length_mm, y=body_mass_g, by=species" -o scatter.png',
            'pytae sample:penguins -facet "by=species, ncols=3" -plot "kind=scatter, x=bill_length_mm, y=body_mass_g" -set "on=all, grid=both" -o facet.png',
            'pytae sample:penguins -plot "kind=hist, x=body_mass_g, style=seaborn-v0_8-whitegrid" -o hist.png',
            'pytae sample:tips -by day -agg "avg_bill=mean(total_bill)" -plot "kind=bar, x=day, y=avg_bill" -set "title=\'Avg Bill\', yfmt=\'$,.0f\', xrot=0" -o bar.png',
        ],
        see_also=["-set", "-hist", "-bar", "-scatter", "-corr"],
    ),
    "quick_start": KeywordHelp(
        name="quick_start",
        flag="-quick_start",
        syntax="pytae -quick_start",
        summary="Interactive quick-start tutorial and essential cheat sheet recipes.",
        description=(
            "Provides an instant cheat sheet of core Pytae CLI verbs, interactive `-i` controls,\n"
            "and built-in sample dataset commands."
        ),
        options=[
            "pytae -cheatsheet : Display full terminal quick-reference cheatsheet.",
            "pytae sample:penguins -i : Launch the interactive terminal data explorer.",
        ],
        examples=[
            "pytae -quick_start",
            "pytae sample:penguins -i",
        ],
        see_also=["-help", "-cheatsheet", "-i"],
    ),
    "set": KeywordHelp(
        name="set",
        flag="-set SPEC",
        syntax='pytae <path> -plot "..." -set "xlabel=..., yfmt=..., xrot=0"',
        summary="Configure CLI -plot axes, labels, limits, tick formatting, grids, and data labels.",
        description=(
            "In CLI pipelines (`-set`, must follow `-plot`), mirrors `Plotter.set()` to style axes, labels, "
            "formatters (`yfmt`, `xfmt`), limits (`ylim`, `xlim`), tick rotation (`xrot`), grids, and `data_labels`."
        ),
        options=[
            "on=all|primary|secondary|A|A^ : Target subplot(s) for styling.",
            "title=, xlabel=, ylabel=, xfmt=, yfmt=, xlim=, ylim=, xrot=, grid=, data_labels=, fontsize=.",
        ],
        examples=[
            'pytae sample:tips -by day -agg "avg=mean(total_bill)" -plot "kind=bar, x=day, y=avg" -set "xlabel=Day, ylabel=Bill, yfmt=\'$,.0f\', xrot=0" -o bill.png',
        ],
        see_also=["-plot", "-facet"],
    ),
}

# Aliases mapping alternative names to canonical keyword entries
KEYWORD_ALIASES: dict[str, str] = {
    "quickstart": "quick_start",
    "-quickstart": "quick_start",
    "--quickstart": "quick_start",
    "quick_start": "quick_start",
    "-quick_start": "quick_start",
    "--quick_start": "quick_start",
    "cheatsheet": "quick_start",
    "-cheatsheet": "quick_start",
    "--cheatsheet": "quick_start",
    "seed": "sample",
    "-seed": "sample",
    "--seed": "sample",
    "frac": "sample",
    "-frac": "sample",
    "--frac": "sample",
    "progress": "output",
    "-progress": "output",
    "--progress": "output",
    "v": "output",
    "-v": "output",
    "verbose": "output",
    "-verbose": "output",
    "--verbose": "output",
    "explore": "i",
    "-explore": "i",
    "tui": "i",
    "-tui": "i",
    "-i": "i",
    "--interactive": "i",
    "interactive": "i",
    "-repl": "repl",
    "--repl": "repl",
    "o": "output",
    "-o": "output",
    "--output": "output",
    "export": "history",
    "-export": "history",
    "-history": "history",
    "--history": "history",
    "load": "history",
    "-load": "history",
    "--load": "history",
    "run": "repl",
    "-run": "repl",
    "limit": "nrows",
    "-limit": "nrows",
    "--limit": "nrows",
    "out_dir": "output",
    "-out_dir": "output",
    "--out_dir": "output",
    "sort": "arrange",
    "-sort": "arrange",
    "sort_by": "arrange",
    "-sort_by": "arrange",
    "qry": "filter",
    "-qry": "filter",
    "query": "filter",
    "-query": "filter",
    "-mask": "mask",
    "--mask": "mask",
    "-alias": "alias",
    "--alias": "alias",
    "-unmask": "unmask",
    "--unmask": "unmask",
    "key": "mask",
    "-key": "mask",
    "--key": "mask",
    "vault": "mask",
    "-vault": "mask",
    "--vault": "mask",
    "salt": "mask",
    "-salt": "mask",
    "--salt": "mask",
}


def get_keyword_help(query: str) -> str:
    """Look up keyword-specific help for a CLI flag or keyword name.

    If the query matches an exact CLI flag or alias, returns its detailed reference card.
    If not, automatically falls back to full-text documentation search (FTS5 / BM25).
    """
    clean = query.strip().lstrip("-").lower()
    canonical = KEYWORD_ALIASES.get(clean, clean)
    doc = KEYWORD_DOCS.get(canonical)

    if doc is None:
        # 1. Try full-text documentation search (FTS5 BM25)
        try:
            from pytae.doc_search import format_search_results, search_docs

            results = search_docs(query, limit=3)
            if results:
                return (
                    f"No exact flag match for '{query}'. Showing documentation search results:\n\n"
                    f"{format_search_results(results)}"
                )
        except Exception:
            pass

        # 2. Fallback to closest flag suggestions
        available = sorted(list(KEYWORD_DOCS.keys()))
        matches = difflib.get_close_matches(clean, available, n=2, cutoff=0.6)
        hint = f" (did you mean: {', '.join('-' + m for m in matches)}?)" if matches else ""
        return (
            f"No dedicated help topic for keyword '{query}'{hint}.\n"
            f"Available keywords with help: {', '.join('-' + k for k in available)}\n"
            f"Run 'pytae -doc <phrase>' to search documentation, or 'pytae -help' to see all flags."
        )

    lines: list[str] = [
        "=" * 80,
        f"PYTAE CLI KEYWORD HELP: -{doc.name}",
        "=" * 80,
        f"FLAG:     {doc.flag}",
        f"SYNTAX:   {doc.syntax}",
        f"SUMMARY:  {doc.summary}",
        "",
        "DESCRIPTION:",
        doc.description,
        "",
    ]

    if doc.options:
        lines.append("PARAMETERS & OPTIONS:")
        for opt in doc.options:
            lines.append(f"  • {opt}")
        lines.append("")

    lines.append("EXAMPLES:")
    for ex in doc.examples:
        lines.append(f"  $ {ex}")
    lines.append("")

    if doc.see_also:
        lines.append(f"SEE ALSO: {', '.join(doc.see_also)}")
        lines.append("")

    lines.append("=" * 80)
    return "\n".join(lines)
