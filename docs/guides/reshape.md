# CLI Feature Guide: Reshaping (Pure 1-to-1: `-long` & `-wide`)

[← Back to Master Reference](../pytae.md)

Pure structural 1-to-1 reshaping between long and wide formats without aggregation.

---

## Contents

- [Overview & Quick Reference](#overview--quick-reference)
- [Unpivoting Wide to Long (`-long`)](#unpivoting-wide-to-long--long)
- [Pivoting Long to Wide (`-wide`)](#pivoting-long-to-wide--wide)
  - [1. Pure 1-to-1 Unmelting](#1-pure-1-to-1-unmelting)
  - [2. Explicit Row Index (`r=`)](#2-explicit-row-index-r)
  - [3. Round-Trip Reshaping (`-long` → `-wide`)](#3-round-trip-reshaping--long---wide)
- [Unnesting List & Array Columns (`-explode`)](#unnesting-list--array-columns--explode)
- [When to Use `-pivot` Instead of `-wide`](#when-to-use--pivot-instead-of--wide)

---

## Overview & Quick Reference

`-long` and `-wide` are designed as a **strictly complementary, 1-to-1 reshaping pair**:

| Flag | Description | Key Parameters |
|---|---|---|
| `-long [SPEC]` | Melt numeric columns into rows | `r=` or `id_vars=` (fixed rows), `c=` (metric header), `v=` (value header), `cols=` (optional melt subset) |
| `-wide [SPEC]` | Pure 1-to-1 reshape: spread long rows into headers | `r=` (row index), `c=` (header source), `v=` (values) |

> [!IMPORTANT]
> **`-wide` is strictly for 1-to-1 reshaping without aggregation.** If your data has multiple rows per key combination and requires mathematical summarization (`mean`, `sum`, `count`/`n`), use **[`-pivot`](pivot.md)**.
> For row deduplication, see **[`-distinct`](distinct.md)**; for sorting rows, see **[`-arrange`](arrange.md)**.

---

## Unpivoting Wide to Long (`-long`)

Melts all numeric columns into row-wise key-value pairs (`variable` and `value`), keeping non-numeric identifier columns intact:

```bash
pytae penguins.parquet \
  -select "species,bill_length_mm,bill_depth_mm" \
  -long \
  -head 4
```

**Output:**

| species   | variable       |   value |
|:----------|:---------------|--------:|
| Adelie    | bill_length_mm |    39.1 |
| Adelie    | bill_length_mm |    39.5 |
| Adelie    | bill_length_mm |    40.3 |
| Adelie    | bill_length_mm |   nan   |

Using the unified `rcva` grammar with `r=`, `c=`, and `v=`:
```bash
pytae penguins.parquet -long "r=species,c=metric,v=measurement" -head 4
```

**Output:**

| species   | island    | sex    | metric         |   measurement |
|:----------|:----------|:-------|:---------------|--------------:|
| Adelie    | Torgersen | Male   | bill_length_mm |          39.1 |
| Adelie    | Torgersen | Female | bill_length_mm |          39.5 |
| Adelie    | Torgersen | Female | bill_length_mm |          40.3 |
| Adelie    | Torgersen | nan    | bill_length_mm |         nan   |

---

## Pivoting Long to Wide (`-wide`)

`-wide` performs pure structural un-melting (inverse of `-long`), pivoting values from column `c=` into separate column headers using values from `v=`.

### 1. Pure 1-to-1 Unmelting

Given a long dataset with unique row keys (such as `flights.parquet` with unique `year` + `month` pairs):

```bash
pytae flights.parquet -wide "c=month,v=passengers" -head 3
```

**Output:**

|   year |   Jan |   Feb |   Mar |   Apr |   May |   Jun |   Jul |   Aug |   Sep |   Oct |   Nov |   Dec |
|-------:|------:|------:|------:|------:|------:|------:|------:|------:|------:|------:|------:|------:|
|   1949 |   112 |   118 |   132 |   129 |   121 |   135 |   148 |   148 |   136 |   119 |   104 |   118 |
|   1950 |   115 |   126 |   141 |   135 |   125 |   149 |   170 |   170 |   158 |   133 |   114 |   140 |
|   1951 |   145 |   150 |   178 |   163 |   172 |   178 |   199 |   199 |   184 |   162 |   146 |   166 |

### 2. Explicit Row Index (`r=`)

By default, all columns other than `c` and `v` serve as row identifiers. Use `r=` to declare specific row index columns explicitly:

```bash
pytae flights.parquet -wide "r=year,c=month,v=passengers" -head 3
```

**Output:**

|   year |   Jan |   Feb |   Mar |   Apr |   May |   Jun |   Jul |   Aug |   Sep |   Oct |   Nov |   Dec |
|-------:|------:|------:|------:|------:|------:|------:|------:|------:|------:|------:|------:|------:|
|   1949 |   112 |   118 |   132 |   129 |   121 |   135 |   148 |   148 |   136 |   119 |   104 |   118 |
|   1950 |   115 |   126 |   141 |   135 |   125 |   149 |   170 |   170 |   158 |   133 |   114 |   140 |
|   1951 |   145 |   150 |   178 |   163 |   172 |   178 |   199 |   199 |   184 |   162 |   146 |   166 |

### 3. Round-Trip Reshaping (`-long` → `-wide`)

Because `-long` and `-wide` are strict 1-to-1 bijections, you can melt and immediately un-melt back to the original tabular structure:

```bash
pytae items.parquet \
  -long "c=variable,v=value" \
  -wide "c=variable,v=value"
```

**Output:**

| id | val1 | val2 |
|:---|---:|---:|
| row1 | 10.0 | 100.0 |
| row2 | 20.0 | 200.0 |
| row3 | 30.0 | 300.0 |

---

## Unnesting List & Array Columns (`-explode`)

When tables contain list, array, or iterable values in cells (such as tags, items, or JSON arrays), `-explode` flattens them into individual rows, duplicating non-exploded column values across each element.

```bash
# Unnest a single list/array column:
pytae events.parquet -explode tags

# Unnest multiple list columns simultaneously:
pytae orders.parquet -explode "items,quantities"
```

### Python API (`df.explode()` / `pt.explode()`)

```python
import pytae as pt

df = pt.read("events.parquet")

# Unnest via verb function:
flat = pt.explode(df, "tags")

# Or via DataFrame method chaining:
flat = df.explode("items", "quantities")

# Or via pandas accessor:
flat = df.pt.explode("tags")
```

---

## Panel & Time-Series Completion (`complete` / `-complete`)

Turns **implicit missing combinations** into **explicit rows** (inspired by `tidyr::complete()`) so `lag()`, `rolling_mean()`, and stacked/time-series plots never silently skip missing periods or categories.

### Python API (`df.complete()` / `df.by(...).complete()` / `pt.complete()`)

```python
import pytae as pt

# 1. Cross observed unique values (newly added rows get null)
df.complete("bank", "quarter")

# 2. Fill ONLY newly added rows (pre-existing real nulls stay untouched)
df.complete("bank", "quarter", fill={"ecl": 0})
df.complete("bank, quarter", fill=0)

# 3. Explicit domain kwargs (works even when a category/year has 0 rows in a subset)
df.complete(
    "bank",
    stage=["Stage 1", "Stage 2", "Stage 3"],
    year=range(2020, 2026),
    fill={"ecl": 0},
)

# 4. Borrow full domain from an unfiltered DataFrame
sub_df.complete("bank", quarter=full_df["quarter"], fill={"ecl": 0})

# 5. Per-group / nested completion (only crosses banks x quarters within each country)
df.by("country").complete("bank", "quarter", fill={"ecl": 0})
```

### CLI (`-complete`)

```bash
# Observed completion with scalar fill
pytae ecl.csv -complete "bank, quarter, fill=0" -o completed.csv

# Explicit domain list + dict fill
pytae ecl.csv -complete "bank, stage=['Stage 1', 'Stage 2', 'Stage 3'], fill={'ecl': 0}" -o completed.csv

# Grouped completion within each country
pytae ecl.csv -by country -complete "bank, quarter, fill=0" -o completed.csv
```

---

## When to Use `-pivot` Instead of `-wide`

| Scenario | Use `-wide` | Use `-pivot` |
|---|:---:|:---:|
| **Unique key-value pairs (1:1 un-melting)** | ✅ Yes | Optional |
| **Duplicate key-value combinations** | ❌ Raises error | ✅ Yes (aggregates) |
| **Mathematical summaries (`sum`, `mean`, etc.)** | ❌ Not supported | ✅ Yes (`a=sum`, `a=mean`) |
| **Two-way frequency counts (`a=count`)** | ❌ Not supported | ✅ Yes (`a=count`) |
| **Fill empty cells (`f_v=0`)** | ❌ (leaves `NaN`) | ✅ Yes (`f_v=0`) |

If duplicate keys are passed to `-wide`, `pytae` stops immediately and directs you to `-pivot`:

```text
pytae: error: wide() encountered duplicate entries for index [...] and column '...'. wide() is strictly for 1-to-1 reshaping without aggregation. Use pt.pivot() / -pivot to summarize or aggregate duplicate entries.
```

👉 See the complete **[2D Pivot Tables Guide](pivot.md)** for all multi-dimensional aggregation patterns.
