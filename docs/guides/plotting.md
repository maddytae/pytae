# Library Feature Guide: Plotting & Dashboards (`plotting`)

[← Back to Master Reference](../pytae.md) | [Interactive Notebook](../notebooks/plotting/plotting.ipynb) | [CLI Plotting Guide](cli_plots.md)

`pytae`'s Python plotting engine (`Plotter`, `pt.plot`, `df.plot`) is a fluent, stateless Grammar-of-Graphics wrapper around Matplotlib and `pandas.DataFrame.plot()` designed for exploratory charts and multi-panel dashboards without boilerplate.

---

## Contents

- [Core Design Conventions](#core-design-conventions)
- [Entry Points](#entry-points)
- [Supported Plot Kinds & Control Kwargs](#supported-plot-kinds--control-kwargs)
- [Layouts, Dual Axes & Auto-Faceting](#layouts-dual-axes--auto-faceting)
- [Figure Styling & `style={...}` Reference](#figure-styling--style-reference)
- [Subplot Control Without `for ax` Loops](#subplot-control-without-for-ax-loops)
- [Inspection, Export & Memory Hygiene](#inspection-export--memory-hygiene)

---

## Core Design Conventions

1. **No hidden aggregation**: `Plotter` never silently aggregates rows (passing `aggfunc=` or `aggregate=` raises a `ValueError`). Aggregate or reshape first with `df.by(...).agg(...)` or `df.pivot(...)`, then plot the exact data you produced.
2. **Compute in Polars, render in Matplotlib**: `Plotter` accepts `pytae.DataFrame`, Polars `DataFrame`, or pandas `DataFrame`, converting to pandas only at render time.
3. **Automatic layout & styling (no `.finalize()`)**: Clean spines, legend management, `tight_layout` / `subplots_adjust`, and scoped `rcParams` are applied automatically and idempotently whenever you display in Jupyter (`_repr_png_()`), call `.save()` / `.show()`, or access `.fig`.
4. **Scoped styling only**: Passing a stylesheet or `rcParams` overrides via `style=` uses `plt.style.context(...)` and **never** mutates global `matplotlib.rcParams`.
5. **Stateless layers (no `.data()`, no kwarg bleed)**: Base data encodings passed to `Plotter(df, x=..., y=...)` act as explicit defaults for all layers, while every `.plot(df, kind=..., ...)` call is stateless—neither per-panel controls (`on`, `secondary_y`, `title`, `xlabel`, `ylabel`, `legend`) nor sibling layer encodings ever bleed into subsequent layers.

---

## Entry Points

All entry points share the same unified `.plot(kind=...)` engine (matching CLI `-plot "kind=..."`) and return a `Plotter`:

```python
import pytae as pt

tips = pt.sample("tips")

# 1. DataFrame method (fluent wrangle -> plot)
(
    tips.by("day", "sex").agg(avg_bill="mean(total_bill)")
    .plot(kind="bar", x="day", y="avg_bill", by="sex", title="Average Bill by Day")
)

# 2. Standalone function
pt.plot(tips, kind="scatter", x="total_bill", y="tip", color="sex")

# 3. Plotter class (multi-layer, multi-panel layouts, custom style dict, subplot controls)
k = pt.Plotter(mosaic="AB", figsize=(11, 4.5), style={"consolidate_legends": True})
```

---

## Stateless Layered Grammar (`.plot(df, kind=...)`)

Every `.plot(df=None, *, kind="line", ...)` call adds an independent layer that inherits explicit base defaults from `Plotter(df, x=..., y=...)` with **zero hidden sibling carryover**:

- **Kinds**: `"bar"`, `"barh"`, `"line"`, `"scatter"`, `"area"`, `"box"`, `"hist"`, `"kde"` / `"density"`, `"heatmap"`, `"pie"`, `"hexbin"`, `"ribbon"` (`ymin=`, `ymax=`)
- **Per-layer DataFrames**: pass an optional `df` as the first positional arg (`.plot(df_bars, kind="bar", y="Value")`) without mutating `self.df`.
- **Multi-channel aesthetics**:
  - `scatter`: `color="<col>"`, `shape="<col>"`, `size="<col>"`
  - `line`: `color="<col>"`, `linetype="<col>"`
  - String values matching a column in `df.columns` map to visual cycles automatically; other strings are treated as literal Matplotlib values (`color="black"`, `linetype=":"`).
- **1D & 2D Multi-layer Facets**: `Plotter(df, ...).facet(rows="island", cols="sex")` (or 1D `.facet(by="bank", ncols=2, order=[...], titles={...})`) supports deferred multi-layer and multi-DataFrame chaining—`.plot(kind="ribbon", ...).plot(df_line, kind="line", secondary_y=True, ...).plot(kind="hline", y=0)` fans out automatically across every facet panel!

```python
# Layered dual-axis dashboard with shared x="Quarter"
(
    pt.Plotter(x="Quarter", figsize=(10, 5), style={"consolidate_legends": "panel"})
    .plot(df_bars, kind="bar", y="Value", by="Metric", stacked=True, color=col_bar)
    .plot(df_ratio, kind="line", y="CET1%", on="A^", color="black", linestyle=":")
    .plot(kind="hline", y=0, color="black", linestyle="--", linewidth=0.6)
    .set(on="primary", yfmt="$abs_compact", xrot=90, xlabel="")
    .set(on="secondary", ymargin=0.15, ylim=(0, None), yfmt="%")
)

# Multi-channel scatter + 2D facet grid
(
    pt.Plotter(penguins, sharex=True, sharey=True)
    .facet(rows="island", cols="sex")
    .plot(kind="scatter", x="bill_length_mm", y="bill_depth_mm", color="species", size="body_mass_g")
    .set(on="all", grid="both")
)
```

---

## Supported Plot Kinds & Control Kwargs

Unsupported `kind` values raise a `ValueError` listing all valid kinds.

| `kind` | Required Kwargs | Notes |
|---|---|---|
| `line` | `x=` | Wide data (`y` optional) or tidy `(x, y, by)`; supports `style=`/`width=` dicts |
| `bar`, `barh`, `area` | `x=` | Wide data (`y` optional) or tidy `(x, y, by)`; `stacked=True` supported; single-series `bar`/`barh` supports per-category `color={cat: color}` dicts |
| `scatter` | `x=`, `y=` | Discrete `by=` (auto legend + `palette`/`cmap`) or continuous `c=` + `cmap=` |
| `hexbin` | `x=`, `y=` | Dense bivariate binning (`gridsize=`, `cmap=`) |
| `pie` | `by=`, `y=` | Requires unique categories (aggregate first); supports `colors=` / `palette=` |
| `box` | `y=` | Unaggregated distributions; optional grouping via `x=` or `by=` |
| `hist` | `column=` or `x=` | Optional `by=` for overlapping group histograms |
| `kde`, `density` | `column=` or `x=` | Requires ≥2 non-null observations per group |
| `heatmap` | *(none)* | Numeric matrix, `x=` index + numeric cols, or tidy `(x, by, y)`; `annot=True`, `fmt=".2f"`, `colorbar=True/False` |

### Pytae Control Kwargs (`.plot(...)` & CLI `-plot`)

| Kwarg | Purpose |
|---|---|
| `on` | Target mosaic key (default `"A"`) or twin axis (`"A^"`) |
| `secondary_y` | `True` routes to `<on>^` twin y-axis |
| `palette` | Named Matplotlib colormap/palette for discrete categories (e.g. `"tab10"`, `"Set2"`) |
| `xlabel`, `ylabel` | Per-axis label overrides (prefer `.set()` for consistent axis styling) |
| `annot`, `fmt` | Heatmap cell value annotations and format specifier |
| `print_data` | Print the exact DataFrame plotted to stdout |
| `clip_data` | Copy the plotted DataFrame to the system clipboard |

Inspect per-kind support programmatically with `Plotter.supported_kwargs(kind)`.

---

## Layouts, Dual Axes & Auto-Faceting

### Grid & Mosaic Layouts
```python
# Simple grid without writing a mosaic string (creates axes "A", "B", "C", "D")
p = pt.Plotter(nrows=2, ncols=2, figsize=(10, 7), sharex=True)

# Arbitrary ASCII mosaic layout ('.' leaves cells blank)
p = pt.Plotter(
    mosaic="""
    AAB
    AAC
    """,
    figsize=(12, 6),
)
```

### Secondary Y-Axis (`^`)
Append `^` to any panel key (or pass `secondary_y=True`) to create a shared-x twin y-axis:

```python
(
    pt.Plotter(x="quarter", figsize=(9, 4.5), style={"consolidate_legends": "panel"})
    .plot(df_bar, kind="bar", on="A", y="amount")
    .plot(df_line, kind="line", on="A^", y="ratio", color="red")
)
```

### Auto-Faceting (Small Multiples)
Passing `by=` (or `col=`) together with `ncols=` (or `facet=True`), or 2D `rows=` / `cols=`, to `df.plot(...)`, `pt.plot(...)`, or chaining `.facet(...)` on `pt.Plotter(df, ...)` automatically builds a facet grid and auto-scales `figsize` when omitted:

```python
penguins = pt.sample("penguins")
penguins.plot(
    kind="scatter",
    x="bill_length_mm",
    y="bill_depth_mm",
    by="species",
    ncols=3,
    sharex=True,
    sharey=True,
    title="Bill Dimensions by Species",
)
```

---

## Figure Styling & `style={...}` Reference

`Plotter(..., style=...)` accepts four forms:

- **`style=True`** *(default)*: pytae's minimal defaults (`axes.spines.top: False`, `axes.spines.right: False`, `legend.frameon: False`, `savefig.bbox: "tight"`, `5pt` outward spine offset except on heatmaps, blank mosaic cell hiding, `tight_layout=True`).
- **`style=False`**: raw Matplotlib (no `rcParams` overrides, no spine/tick cleanup).
- **`style="seaborn-v0_8-whitegrid"`** *(any Matplotlib stylesheet `str`)*: scoped via `plt.style.context(...)` + pytae's defaults.
- **`style={...}`** *(a `dict`)*: combines **pytae figure-level keys** and **any `matplotlib.rcParams` key** in one dict. Unknown keys raise `ValueError`.

### Pytae Keys in `style={...}`

| Key | Default | Description |
|---|---|---|
| `theme` | `None` | Optional Matplotlib stylesheet name when combining with dict overrides |
| `clean_spines` | `True` | Hide top/right spines and blank mosaic axes |
| `spine_offset` | `5` | Outward spine offset in points (`0` for flush; heatmaps always stay flush) |
| `title` | `None` | `fig.suptitle` on multi-panel figures, or axis title on single-panel figures |
| `title_kws` | `None` | Dict forwarded to `suptitle` / `set_title` (e.g. `{"fontsize": 14, "fontweight": "bold"}`) |
| `xlabel`, `ylabel` | `None` | `fig.supxlabel`/`supylabel` on multi-panel figures, or axis labels on single-panel |
| `legend` | `True` | Master legend toggle |
| `legend_primary` | `True` | Show legends on primary axes |
| `legend_secondary` | `True` | Show legends on secondary (`^`) axes |
| `legend_loc` | `"best"` | Legend location |
| `legend_frameon` | `False` | Legend border frame |
| `legend_ncols` | `10` | Columns for consolidated legends |
| `legend_fontsize` | `None` | Font size for legends |
| `legend_bbox_to_anchor` | `None` | Anchor for per-axis / `"panel"` legends |
| `consolidate_legends` | `"auto"` | `"auto"` (auto-merges dual-axis `A`+`A^` panels), `False` (per axis), `True` / `"figure"` (one figure legend), or `"panel"` |
| `bbox_to_anchor` | `(0.5, -0.05)` | Anchor for `"figure"` consolidated legend |
| `hide_secondary_y` | `False` | Hide right ticks/labels/spine on `^` axes |
| `tight_layout` | `True` | `bool` or `dict` of `fig.tight_layout(...)` kwargs (e.g. `{"h_pad": 2.4, "w_pad": 2.0}`) |
| `subplots_adjust` | `None` | Dict of `fig.subplots_adjust(...)` kwargs (overrides `tight_layout` when set) |
| *Any `matplotlib.rcParams` key* | — | E.g. `"font.size": 10`, `"axes.grid": True`, `"grid.alpha": 0.3`, `"figure.figsize": (10, 5)` |

---

## Subplot Control Without `for ax` Loops

In Matplotlib, every subplot in a grid or mosaic (`"A"`, `"B"`, `"X"`, …) is an `Axes` object in `k.axd`, and every secondary y-axis (`"A^"`, `"B^"`, …) is a twin `Axes` object in `k.axd`.

`.set()`, `.apply()`, and reference layers (`.plot(kind="hline" | "vline" | "hspan" | "vspan", ...)`) **run the `for ax_key, ax in k.axd.items():` loop internally** across all subplots matching `on=` and `exclude=`, and can be chained multiple times in any order:

| Manual Matplotlib `for` loop | Chainable `Plotter` equivalent |
|---|---|
| `for ax in k.fig.axes:` *(all subplots + twin axes)* | `.set(on="all", xticks=..., xticklabels=..., xrot=90, xlabel="")` |
| `for key, ax in k.axd.items(): if key != "X" and "^" not in key:` *(all primary subplots except `X`)* | `.set(on="primary", exclude="X", ylim=(low, high))` |
| `for key, ax in k.axd.items(): if key.endswith("^"):` *(all secondary y-axes)* | `.set(on="secondary", ylim=(0, 20), yfmt="%")` |
| `for key, ax in k.axd.items(): if key in ["B", "C"]:` *(specific subplots)* | `.set(on=["B", "C"], xticks=..., xticklabels=...)` |
| Different value per subplot (`if key == "A": ... elif key == "B": ...`) | Pass a `dict` keyed by subplot name: `.set(title={"A": "Panel A", "B": "Panel B"})` |

### Axis Selectors (`on=` and `exclude=`)
- `on="all"` *(default)* — every subplot and secondary (`^`) axis in `k.axd` (excluding colorbars)
- `on="primary"` — only main subplots (keys without `^`)
- `on="secondary"` or `on="^"` — only twin y-axis overlays (keys with `^`)
- `on="A"` or `on=["A", "B"]` — explicit subplot key(s)
- `exclude="X"` or `exclude=["X", "X^"]` — skip specific subplot(s) (e.g. a summary panel with a different scale)

### `.set(...)`
Declaratively sets properties across matched axes *(note: `.configure()` is a deprecated alias for `.set()`)*. Supports scalar values **or** per-panel dicts (`title={"A": "Panel A", "B": "Panel B"}`, `ylim={"A": (0, None), "B": "symmetric"}`, etc.):

- **Limits & margins**:
  - `xlim`, `ylim`: `(low, high)`, partial bounds like `(0, None)` (pin bottom to 0, auto top), `"symmetric"` (mirrors `[-M, +M]` around 0), or per-subplot `dict`.
  - `xmargin`, `ymargin`: fractional padding around data (e.g. `ymargin=0.15, ylim=(0, None)` gives 15% headroom above the max while pinning bottom at 0).
- **Ticks & labels**:
  - `xticks`, `yticks`, `xticklabels`, `yticklabels`, `xrot`, `yrot`, `xha`, `fontsize`, `xlabel`, `ylabel`, `title`, `title_kws`.
  - `xtick_every=N`: show every `N`th x-tick label (blanks out the rest in place).
  - `xtick_fn=callable`: transform existing x-tick labels in place (e.g. `xtick_fn=lambda s: s if "Q4" in s else ""`).
- **Unified Pythonic formatting (`xfmt`, `yfmt`, and `data_labels`)**:
  Every format string below works identically in `xfmt`, `yfmt`, and `data_labels`:

  | Category | Format string | Example input → output |
  |---|---|---|
  | **Fixed decimals** | `".0f"`, `".1f"`, `".2f"` | `12.5` → `"12.50"` |
  | **Thousands separator** | `",.0f"`, `",.2f"` | `1_250_000` → `"1,250,000"` |
  | **Explicit sign** | `"+.1f"`, `"+,.0f"` | `12.5` → `"+12.5"` |
  | **Scientific / sig-figs** | `".2e"`, `".3g"` | `1_250_000` → `"1.25e+06"` |
  | **Currency (`$`, `€`, `£`)** | `"$,.0f"`, `"$.2f"`, `"€,.0f"` | `-1250` → `"-$1,250"` |
  | **Fractional percent (`0–1`)** | `".0%"`, `".1%"`, `".2%"` | `0.125` → `"12.5%"` |
  | **Scaled percent (`0–100`)** | `"%"`, `".0f%"`, `".1f%"`, `"+.1f%"` | `12.5` → `"12.5%"` |
  | **Compact per-value (`K`/`M`/`B`/`T`)** | `"compact"`, `"compact:.0f"`, `"compact:.2f"` | `500_000` → `"500K"`, `1_250_000` → `"1.2M"` / `"1.25M"` |
  | **Compact uniform per-axis** | `"compact_axis"`, `"$compact_axis:.1f"` | On `0..2M` axis: `500_000` → `"0.5M"`, `2_000_000` → `"2M"` |
  | **Explicit unit scaling** | `"K"`, `"M"`, `"B"`, `"T"`, `"$M"`, `"$B:.2f"` | `500_000` with `"M"` → `"0.5M"`, `1_250_000_000` with `"$B:.2f"` → `"$1.25B"` |
  | **Unsigned (mirrored axes)** | `"abs"`, `"abs_compact"`, `"$abs_compact"`, `"$abs_M"`, `"abs_compact_axis"` | `-1_250_000` → `"1.2M"`, `"$1.2M"` |
  | **Python / Matplotlib template** | `"{x:.1f} bps"`, `"${x:,.0f}M"`, `"{x:+.1f}%"` | `12.5` → `"12.5 bps"` |
  | **Printf-style** | `"%.1f"`, `"%.1f%%"` | `12.5` → `"12.5%"` |
  | **Custom callable / Formatter** | `lambda v: f"${v / 1e6:.1f}MM"` or `mticker.Formatter` | `1_250_000` → `"$1.2MM"` (also accounting negatives, custom units, etc.) |

- **Data value labels**:
  - `data_labels=` (`True` | any format above | per-subplot `dict`) & `data_labels_kws=` (`dict`): automatically annotates bars (`ax.bar_label`), scatter points (`ax.annotate`, skipping `NaN`), and line points (skipping `hline`/`vline` reference lines).
- **Grid & scales**: `grid` (`bool` | `"x"` | `"y"` | `"both"`), `xscale`, `yscale`.

### `.apply(fn, on="all", exclude=None)`
Escape hatch for custom Matplotlib helpers. Automatically calls `fn(ax)` for 1-arg callables or `fn(ax_key, ax)` for 2-arg callables.

### Reference Lines & Shaded Bands (`kind="hline" | "vline" | "hspan" | "vspan"`)
Draw horizontal/vertical reference lines or shaded bands across matched axes (`on="primary"` by default):
```python
(
    k.plot(kind="hline", y=0, on="primary", color="black", linestyle="--", linewidth=0.6)
    .plot(kind="vspan", xmin=4, xmax=12, on="D", color="steelblue", alpha=0.12, label="Forecast Horizon")
    .plot(kind="hspan", ymin=8.0, ymax=12.0, on="secondary", color="green", alpha=0.1)
)
```

### Worked Dashboard Example
```python
(
    pt.Plotter(
        mosaic="AB\nCD",
        figsize=(12, 8),
        style={
            "title": "Quarterly Ratios by Bank",
            "title_kws": {"fontsize": 14, "fontweight": "bold"},
            "consolidate_legends": "panel",
            "tight_layout": {"h_pad": 2.5, "w_pad": 2.0},
            "axes.grid": True,
            "grid.alpha": 0.25,
        },
    )
    .plot(df_bars, kind="bar", on="A", x="quarter", y="amount", by="component", stacked=True)
    .plot(df_line, kind="line", on="A^", x="quarter", y="ratio", color="crimson")
    .plot(kind="hline", y=0, on="primary", color="black", linestyle="--", linewidth=0.6)
    .set(on="all", xlabel="", xrot=90, xha="right", fontsize=8)
    .set(on="primary", exclude="D", ylim=(-1e9, 1e9), yfmt="$compact")
    .set(on="secondary", ylim=(0, 20), yfmt="%")
    .save("dashboard.png", dpi=150)
)
```

---

## Inspection, Export & Memory Hygiene

- **Inspect plotted data**: `p.get_data("A")` (or `p.get_data("A^")`) returns the exact DataFrame plotted on that axis.
- **Export**: `p.save("chart.png", dpi=150)` defaults to `bbox_inches="tight"` so consolidated legends and rotated labels match Jupyter output. You can also pass `save="chart.png"` directly to `df.plot(...)` or `pt.plot(...)`.
- **Interactive display**: `p.show()` opens a desktop Matplotlib window when using an interactive backend.
- **Close figures in batch loops**: call `p.close()` to release the underlying Matplotlib `Figure` when generating many charts in a script or server.
