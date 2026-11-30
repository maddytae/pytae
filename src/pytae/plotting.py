from __future__ import annotations

import contextlib
import inspect
import io
import math
import string
import warnings
from typing import Any

import matplotlib
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd


def _check_no_aggregation(kwargs: dict[str, Any]) -> None:
    if "aggfunc" in kwargs or "aggregate" in kwargs:
        raise ValueError(
            "Plotter does not perform aggregation. "
            "Aggregate your DataFrame first using df.pt.agg(...) or df.pt.pivot(...) before plotting."
        )


def _to_pandas(df: Any) -> Any:
    """Convert Polars/pytae/Arrow-backed DataFrames to pandas DataFrame if needed."""
    if df is None or isinstance(df, (pd.DataFrame, str, list, tuple)):
        return df
    if hasattr(df, "_to_pandas_internal"):
        return df._to_pandas_internal()
    if hasattr(df, "to") and callable(df.to):
        return df.to("pandas")
    if hasattr(df, "to_pandas"):
        return df.to_pandas()
    return df


# Valid plot kinds supported by Plotter.
_VALID_KINDS: frozenset[str] = frozenset(
    {"line", "bar", "barh", "area", "scatter", "hexbin", "pie", "box", "hist", "kde", "density", "heatmap"}
)

# Minimal pytae rcParams defaults applied via scoped plt.style.context (never mutates global rcParams).
_PYTAE_RC: dict[str, Any] = {
    "axes.spines.top": False,
    "axes.spines.right": False,
    "legend.frameon": False,
    "savefig.bbox": "tight",
}

# All figure-level style/layout keys accepted inside Plotter(..., style={...}).
_STYLE_DEFAULTS: dict[str, Any] = {
    "theme": None,
    "clean_spines": True,
    "spine_offset": 5,
    "title": None,
    "title_kws": None,
    "xlabel": None,
    "ylabel": None,
    "legend": True,
    "legend_primary": True,
    "legend_secondary": True,
    "legend_loc": "best",
    "legend_frameon": False,
    "legend_ncols": 10,
    "legend_fontsize": None,
    "legend_bbox_to_anchor": None,
    "consolidate_legends": False,  # False | True / "figure" | "panel"
    "bbox_to_anchor": (0.5, -0.05),
    "hide_secondary_y": False,
    "tight_layout": True,  # bool | dict
    "subplots_adjust": None,  # dict | None
}

# Figure-level keys that flat callers (like CLI -plot) can pass alongside chart kwargs.
_FLAT_STYLE_KEYS: frozenset[str] = frozenset(_STYLE_DEFAULTS.keys()) - {"title", "xlabel", "ylabel", "legend"}

# pytae's own control kwargs -- these drive Plotter's behavior directly and are
# never forwarded to pandas.plot() (see _prepare_plot_kwargs/_filter_plot_kwargs).
_CONTROL_KWARGS = [
    "on",
    "print_data",
    "clip_data",
    "secondary_y",
    "xlabel",
    "ylabel",
    "palette",
    "annot",
    "fmt",
]

# Per-axis kwargs that should NEVER bleed into subsequent chained .plot() calls.
_NO_CARRYOVER_KWARGS = frozenset(
    {"on", "secondary_y", "title", "xlabel", "ylabel", "legend", "print_data", "clip_data"}
)

# Per-kind config: `strip` = last_kwargs keys to remove before calling pandas'
# own .plot(kind=...) (pytae-only knobs that aren't real pandas.plot() kwargs for
# that kind); `unsupported` = {kwarg: warning message} for kwargs that don't
# apply to this kind at all (warned about, then dropped via `strip`).
_KIND_SPECS: dict[str, dict[str, Any]] = {
    "scatter": {
        "strip": ["dropna", *_CONTROL_KWARGS],
        "unsupported": {
            "dropna": "The 'dropna' argument is not applicable to scatter plots and will be ignored.",
        },
    },
    "hexbin": {
        "strip": ["by", "dropna", *_CONTROL_KWARGS],
        "unsupported": {
            "dropna": "The 'dropna' argument is not applicable to hex plots and will be ignored.",
            "by": "Use 'c' and 'cmap' to split the hex plot by a particular column. The 'by' argument will be ignored.",
        },
    },
    "pie": {
        "strip": ["x", "by", "dropna", *_CONTROL_KWARGS],
        "unsupported": {},
    },
    "line": {
        "strip": ["y", "by", "dropna", *_CONTROL_KWARGS],
        "unsupported": {},
    },
    "box": {
        "strip": ["x", "y", "by", "dropna", "column", *_CONTROL_KWARGS],
        "unsupported": {
            "dropna": "The 'dropna' argument is not applicable to box plots and will be ignored.",
        },
    },
    "heatmap": {
        "strip": ["x", "y", "by", "dropna", "column", *_CONTROL_KWARGS],
        "unsupported": {},
    },
    "other": {
        "strip": ["y", "by", "dropna", *_CONTROL_KWARGS],
        "unsupported": {},
    },
    "kde": {
        "strip": ["x", "y", "by", "dropna", "column", *_CONTROL_KWARGS],
        "unsupported": {},
    },
    "hist": {
        "strip": ["x", "y", "by", "dropna", "column", *_CONTROL_KWARGS],
        "unsupported": {},
    },
}
_KIND_SPECS["density"] = _KIND_SPECS["kde"]  # 'kde' and 'density' are aliases

# Kwargs each kind needs set (via .data()/.plot(x=, y=, by=, column=, ...)) before
# it can render at all -- checked up front so a missing one raises a clear pytae
# error instead of a cryptic pandas KeyError deep inside pandas.
_REQUIRED_KWARGS: dict[str, list[str]] = {
    "scatter": ["x", "y"],
    "hexbin": ["x", "y"],
    "line": ["x"],
    "other": ["x"],
    "box": ["y"],
    "pie": ["by", "y"],
    "kde": ["column"],
    "density": ["column"],
    "hist": ["column"],
    "heatmap": [],
}


def _validate_mpl_stylesheet(name: str) -> None:
    try:
        with plt.style.context(name):
            pass
    except (OSError, ValueError) as exc:
        raise ValueError(f"Plotter: stylesheet '{name}' not recognized by matplotlib") from exc


def _parse_style(style: Any) -> tuple[dict[str, Any], list[Any]]:
    """Parse `style` into `(style_opts, rc_context_list)`.

    `style` may be:
      - `True` (default): pytae clean defaults (`_PYTAE_RC` + spine/tick cleanup).
      - `False`: raw matplotlib (no `rcParams` overrides, no spine/tick cleanup).
      - `str`: matplotlib stylesheet name + pytae defaults (scoped via `plt.style.context`).
      - `dict`: any combination of pytae figure-level keys (`_STYLE_DEFAULTS`) and
        matplotlib `rcParams` keys. Unknown keys raise `ValueError`.
    """
    opts = dict(_STYLE_DEFAULTS)
    rc_context: list[Any] = []

    if style is False:
        opts["clean_spines"] = False
        return opts, rc_context

    if style is True or style is None:
        rc_context.append(_PYTAE_RC)
        return opts, rc_context

    if isinstance(style, str):
        _validate_mpl_stylesheet(style)
        opts["theme"] = style
        rc_context.extend([style, _PYTAE_RC])
        return opts, rc_context

    if isinstance(style, dict):
        rc_overrides: dict[str, Any] = {}
        for k, v in style.items():
            if k in _STYLE_DEFAULTS:
                opts[k] = v
            elif k in matplotlib.rcParams:
                rc_overrides[k] = v
            else:
                raise ValueError(f"Plotter: unknown style key '{k}'")

        theme = opts.get("theme")
        if theme is not None:
            if not isinstance(theme, str):
                raise ValueError(f"Plotter: style 'theme' must be a stylesheet string, got {type(theme).__name__}")
            _validate_mpl_stylesheet(theme)
            rc_context.append(theme)

        if opts["clean_spines"]:
            rc_context.append(_PYTAE_RC)

        if rc_overrides:
            rc_context.append(rc_overrides)

        return opts, rc_context

    raise TypeError(f"Plotter: 'style' must be bool, str, or dict, got {type(style).__name__}")


_UNIT_SCALES: dict[str, float] = {
    "T": 1e12,
    "B": 1e9,
    "M": 1e6,
    "K": 1e3,
}

_CURRENCY_PREFIXES: tuple[str, ...] = ("$", "€", "£")


def _pick_compact_unit(magnitude: float) -> tuple[float, str]:
    for suffix, threshold in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if magnitude >= threshold:
            return threshold, suffix
    return 1.0, ""


def _format_scaled_num(
    val: float,
    scale: float,
    suffix: str,
    spec: str | None = None,
    *,
    prefix: str = "",
    unsigned: bool = False,
) -> str:
    if not math.isfinite(val):
        return str(val)
    sign = "" if (unsigned or val >= 0) else "-"
    scaled = abs(val) / scale
    if spec is not None:
        num_txt = format(scaled, spec)
    elif suffix:
        num_txt = f"{scaled:.1f}".rstrip("0").rstrip(".")
    elif scaled == int(scaled):
        num_txt = str(int(scaled))
    else:
        num_txt = f"{scaled:.2g}"
    return f"{sign}{prefix}{num_txt}{suffix}"


def _format_compact(val: float, spec: str | None = None, *, prefix: str = "", unsigned: bool = False) -> str:
    if not math.isfinite(val):
        return str(val)
    scale, suffix = _pick_compact_unit(abs(val))
    return _format_scaled_num(val, scale, suffix, spec=spec, prefix=prefix, unsigned=unsigned)


def _format_scaled_pct(val: float, _pos: Any = None) -> str:
    if not math.isfinite(val):
        return str(val)
    if val == int(val):
        return f"{int(val)}%"
    return f"{val:.1f}%"


def _format_abs(val: float, _pos: Any = None) -> str:
    if not math.isfinite(val):
        return str(val)
    a = abs(val)
    if a == int(a):
        return str(int(a))
    return f"{a:.2g}"


def _parse_shorthand_fmt(fmt: str) -> tuple[str, str | None, str, bool]:
    """Parse optional currency prefix, `abs_` modifier, base token, and `:spec` precision.

    Examples:
      `"$compact:.2f"` -> `("compact", ".2f", "$", False)`
      `"$abs_B:.1f"`   -> `("B", ".1f", "$", True)`
      `"compact_axis"` -> `("compact_axis", None, "", False)`
    """
    prefix = ""
    rest = fmt
    if rest and rest[0] in _CURRENCY_PREFIXES:
        prefix = rest[0]
        rest = rest[1:]
    unsigned = False
    if rest.startswith("abs_"):
        unsigned = True
        rest = rest[4:]
    spec: str | None = None
    if ":" in rest and not rest.startswith("{"):
        token, spec = rest.split(":", 1)
    else:
        token = rest
    return token, spec, prefix, unsigned


def _format_value(val: Any, fmt: Any) -> str:
    """Unified Pythonic value formatter shared by `xfmt`, `yfmt`, and `data_labels`."""
    try:
        num = float(val)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(num):
        return ""
    if fmt is True:
        return f"{num:.1f}"
    if callable(fmt):
        try:
            return str(fmt(num))
        except TypeError:
            return str(fmt(num, None))
    if not isinstance(fmt, str):
        return str(num)

    # Standard Python / Matplotlib StrMethodFormatter template e.g. "{x:.1f} bps"
    if "{x" in fmt:
        return fmt.format(x=num)

    # Bare scaled percent (0-100 values)
    if fmt == "%":
        return _format_scaled_pct(num)

    # Printf-style e.g. "%.1f" or "%.1f%%"
    if fmt.startswith("%"):
        return fmt % num

    # Scaled percent with explicit Python float spec e.g. ".1f%", "+.1f%"
    if fmt.endswith("%") and len(fmt) >= 2 and fmt[-2] in "fFgGdDeE":
        return f"{format(num, fmt[:-1])}%"

    # Bare unsigned
    if fmt == "abs":
        return _format_abs(num)

    token, spec, prefix, unsigned = _parse_shorthand_fmt(fmt)
    if token in ("compact", "si"):
        return _format_compact(num, spec=spec, prefix=prefix, unsigned=unsigned)
    if token in _UNIT_SCALES:
        return _format_scaled_num(num, _UNIT_SCALES[token], token, spec=spec, prefix=prefix, unsigned=unsigned)

    # Currency-prefixed standard Python format spec e.g. "$,.0f", "€.2f"
    if prefix:
        sign = "" if (unsigned or num >= 0) else "-"
        return f"{sign}{prefix}{format(abs(num), fmt[len(prefix):])}"

    return format(num, fmt)


def _make_formatter(fmt: Any, *, ax: Any = None, axis: str = "y") -> mticker.Formatter:
    """Build a matplotlib Formatter from a Pythonic format string, callable, or Formatter."""
    if isinstance(fmt, mticker.Formatter):
        return fmt
    if callable(fmt):
        try:
            params = [
                p
                for p in inspect.signature(fmt).parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            if len(params) == 1:
                return mticker.FuncFormatter(lambda v, _p, f=fmt: str(f(v)))
        except (TypeError, ValueError):
            pass
        return mticker.FuncFormatter(fmt)
    if isinstance(fmt, str):
        token, spec, prefix, unsigned = _parse_shorthand_fmt(fmt)
        if token == "compact_axis":
            if ax is not None:

                def _axis_compact(v: float, _pos: Any = None) -> str:
                    lo, hi = ax.get_ylim() if axis == "y" else ax.get_xlim()
                    scale, suffix = _pick_compact_unit(max(abs(lo), abs(hi)))
                    return _format_scaled_num(v, scale, suffix, spec=spec, prefix=prefix, unsigned=unsigned)

                return mticker.FuncFormatter(_axis_compact)
            return mticker.FuncFormatter(
                lambda v, _p, s=spec, pr=prefix, u=unsigned: _format_compact(v, spec=s, prefix=pr, unsigned=u)
            )
        return mticker.FuncFormatter(lambda v, _p, f=fmt: _format_value(v, f))
    raise TypeError(f"Plotter: formatter must be str, callable, or matplotlib.ticker.Formatter, got {type(fmt).__name__}")


def _format_data_label(val: Any, fmt: Any) -> str:
    """Format a single numeric value for bar/scatter/line data labels."""
    return _format_value(val, fmt)


def _clear_data_labels(ax: Any) -> None:
    """Remove any data labels previously created by `_add_data_labels()`."""
    for txt in list(ax.texts):
        if getattr(txt, "_pytae_data_label", False):
            txt.remove()


def _add_data_labels(ax: Any, fmt: Any, kws: dict[str, Any] | None = None) -> None:
    """Idempotently annotate bar containers, scatter collections, or line points on `ax`."""
    _clear_data_labels(ax)
    extra = dict(kws or {})
    if ax.containers:
        bar_kws = {"fontsize": 8, "padding": 3, **extra}
        for container in ax.containers:
            raw_vals = getattr(container, "datavalues", None)
            if raw_vals is None:
                raw_vals = [patch.get_height() for patch in container]
            labels = [_format_data_label(v, fmt) for v in raw_vals]
            for txt in ax.bar_label(container, labels=labels, **bar_kws):
                txt._pytae_data_label = True
        return

    if ax.collections:
        ann_kws = {"textcoords": "offset points", "xytext": (0, 6), "ha": "center", "fontsize": 8, **extra}
        for coll in ax.collections:
            if not hasattr(coll, "get_offsets"):
                continue
            for pt_xy in coll.get_offsets():
                if len(pt_xy) < 2:
                    continue
                x_pos, y_pos = pt_xy[0], pt_xy[1]
                try:
                    y_f = float(y_pos)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(y_f):
                    continue
                text = _format_data_label(y_f, fmt)
                if text:
                    ann = ax.annotate(text, (x_pos, y_f), **ann_kws)
                    ann._pytae_data_label = True
        return

    ann_kws = {"textcoords": "offset points", "xytext": (0, 6), "ha": "center", "fontsize": 8, **extra}
    for line in ax.get_lines():
        if getattr(line, "_pytae_refline", False):
            continue
        for x_pos, y_pos in zip(line.get_xdata(), line.get_ydata()):
            try:
                y_f = float(y_pos)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(y_f):
                continue
            text = _format_data_label(y_f, fmt)
            if text:
                ann = ax.annotate(text, (x_pos, y_f), **ann_kws)
                ann._pytae_data_label = True


def _normalize_col_label(c: object) -> str:
    if c is None or (isinstance(c, float) and np.isnan(c)) or pd.isna(c):
        return "nan"
    if isinstance(c, (float, np.floating)) and float(c).is_integer():
        return str(int(c))
    return str(c)


def _holds_integer(cols: pd.Index) -> bool:
    return getattr(cols, "dtype", None) is not None and getattr(cols.dtype, "kind", None) in "iu"


def _remap_coord_if_needed(cols: pd.Index, val: Any) -> Any:
    if not isinstance(val, bool) and isinstance(val, (int, np.integer)) and val in cols:
        if _holds_integer(cols):
            return val
        if hasattr(cols, "_holds_integer") and cols._holds_integer():
            return val
        loc = cols.get_loc(val)
        if isinstance(loc, slice):
            return loc.start
        if isinstance(loc, np.ndarray):
            return int(np.where(loc)[0][0])
        return loc
    return val


def _reshape_by_to_wide(
    df: pd.DataFrame, x: Any, by: Any, y: Any, kind_name: str, dropna: bool = False
) -> pd.DataFrame:
    """Reshape tidy (x, by, y) into wide columns per 'by' category without aggregation."""
    sub = df[[x, by, y]].copy()
    if dropna:
        sub = sub.dropna(subset=[x, by])
    if sub[[x, by]].duplicated().any():
        raise ValueError(
            f"Plotter: cannot plot {kind_name} with by='{by}' because duplicate ({x}, {by}) pairs exist. "
            "Aggregate first using df.pt.pivot(...) or df.pt.agg(...) before plotting."
        )
    raw_piv = sub.pivot(index=x, columns=by, values=y)
    norm_x = _normalize_col_label(x)
    for col in raw_piv.columns:
        if _normalize_col_label(col) == norm_x:
            raise ValueError(
                f"Plotter: category '{col}' in 'by={by}' collides with x-axis column name '{x}'. "
                "Rename the category or x-axis column to avoid ambiguous plot data."
            )
    res = raw_piv.reset_index()
    res.columns.name = None
    return res


class Plotter:
    """
    Fluent, chainable Matplotlib wrapper for pytae DataFrames.

    Chain `.data()` -> `.plot()` -> `.set()` / `.apply()` / `.hline()` / `.vline()` / `.hspan()` / `.vspan()` -> `.save()` / `.show()`.
    Figure-level layout, legend consolidation, and scoped `rcParams` overrides live in `style={...}`
    and are applied automatically whenever the figure is displayed, saved, or accessed via `.fig`.
    """

    def __new__(cls, *args, **kwargs):
        df = args[0] if args else kwargs.get("df")
        by_col = kwargs.get("by") if kwargs.get("by") is not None else kwargs.get("col")
        has_facet_trigger = kwargs.get("ncols") is not None or kwargs.get("facet") is True or "col" in kwargs
        is_plot_call = bool({"kind", "x", "y", "column"}.intersection(kwargs.keys()))

        df = _to_pandas(df)

        if (
            not kwargs.get("_is_facet_grid")
            and isinstance(df, pd.DataFrame)
            and by_col is not None
            and by_col in df
            and has_facet_trigger
            and is_plot_call
        ):
            if "mosaic" in kwargs or (len(args) > 1 and args[1] is not None):
                raise ValueError("Cannot combine 'mosaic' with faceting ('by' with 'ncols'/'facet'/'col').")
            if "nrows" in kwargs:
                raise ValueError(
                    "Cannot combine 'nrows' with faceting ('by' with 'ncols'/'facet'/'col'). Use 'ncols' to control grid columns."
                )

            facet_kwargs = dict(kwargs)
            facet_kwargs.pop("df", None)
            facet_kwargs.pop("by", None)
            facet_kwargs.pop("col", None)
            facet_kwargs.pop("facet", None)
            ncols = facet_kwargs.pop("ncols", None)
            return cls.facet(df, by=by_col, ncols=ncols, **facet_kwargs)

        return super().__new__(cls)

    def __init__(
        self,
        df=None,
        mosaic=None,
        figsize=None,
        sharex=False,
        sharey=False,
        nrows=None,
        ncols=None,
        style: bool | str | dict[str, Any] = True,
        **kwargs,
    ):
        _check_no_aggregation(kwargs)
        if getattr(self, "_initialized", False):
            return
        self._initialized = True

        self._style_opts, self._rc_context = _parse_style(style)
        self._layout_dirty = True
        self._fig_legend: Any = None
        self._configured_axes: dict[str, set[str]] = {}
        self._configured_xha: dict[str, str] = {}

        df = _to_pandas(df)
        if df is not None and not isinstance(df, pd.DataFrame):
            # df was passed as mosaic string or grid list e.g. Plotter("AB")
            if mosaic is None:
                mosaic = df
                df = None

        if mosaic is None and (nrows is not None or ncols is not None):
            nrows = nrows or 1
            ncols = ncols or 1
            labels = string.ascii_uppercase
            grid = []
            idx = 0
            for _r in range(nrows):
                row = []
                for _c in range(ncols):
                    label = labels[idx] if idx < len(labels) else f"ax_{idx}"
                    row.append(label)
                    idx += 1
                grid.append(row)
            mosaic = grid

        if mosaic is None:
            mosaic = """
            A
            """

        with self._style_context():
            self._fig, self.axd = plt.subplot_mosaic(
                mosaic=mosaic, figsize=figsize, sharex=sharex, sharey=sharey
            )

        self.last_kwargs: dict[str, Any] = {}
        self.df: pd.DataFrame | None = None
        self.plot_kwargs_store: dict[str, dict[str, Any]] = {}
        self.tables: dict[str, pd.DataFrame] = {}
        self.ax: Any = None
        if df is not None:
            self.data(df)
        plt.close(self._fig)

        plot_keys = {"kind", "x", "y", "column"}
        plot_kwargs = {k: v for k, v in kwargs.items() if k != "_is_facet_grid"}
        if plot_keys.intersection(plot_kwargs.keys()):
            if self.df is not None:
                self.plot(**plot_kwargs)
        elif plot_kwargs:
            unexpected = ", ".join(repr(k) for k in plot_kwargs.keys())
            raise TypeError(f"Plotter.__init__() got unexpected keyword argument(s): {unexpected}")

    def _style_context(self):
        if self._rc_context:
            return plt.style.context(self._rc_context)
        return contextlib.nullcontext()

    @property
    def fig(self):
        """Return the matplotlib Figure, applying layout/styling automatically if dirty."""
        if self._layout_dirty:
            self._apply_layout()
        return self._fig

    def _repr_png_(self) -> bytes:
        """Render figure as PNG bytes for automatic display in Jupyter notebooks."""
        buf = io.BytesIO()
        self.fig.savefig(buf, format="png", bbox_inches="tight")
        return buf.getvalue()

    @property
    def pt(self) -> Plotter:
        """Allow consistent fluent chaining using the .pt namespace."""
        return self

    def data(self, df: Any) -> Plotter:
        self.df = _to_pandas(df)
        self.last_kwargs = {}  # Reset kwargs when new data is chained
        return self

    def get_data(self, on: str = "A") -> pd.DataFrame:
        """Retrieve the DataFrame plotted on the specified axis key."""
        if on in self.tables:
            return self.tables[on]
        for k, v in self.tables.items():
            if k == on or k.rstrip("^") == on:
                return v
        raise KeyError(f"No plotted data found for axis {on!r}; available: {list(self.tables)}")

    @classmethod
    def facet(
        cls,
        df: Any,
        by: Any,
        *,
        ncols: int | None = None,
        sort: bool = True,
        titles: bool = True,
        figsize: tuple[float, float] | None = None,
        sharex: bool = False,
        sharey: bool = False,
        style: bool | str | dict[str, Any] = True,
        **plot_kwargs,
    ) -> Plotter:
        """Build a small-multiples grid, one axis per distinct value of `by`, and plot
        the same chart (**plot_kwargs, e.g. x=/y=/kind=) on each facet's own subset of rows.
        """
        _check_no_aggregation(plot_kwargs)
        df = _to_pandas(df)
        if isinstance(df[by].dtype, pd.CategoricalDtype):
            present = set(df[by].dropna().unique())
            groups = [g for g in df[by].cat.categories if g in present]
        else:
            groups = list(pd.unique(df[by].dropna()))
            if sort:
                groups = sorted(groups)
        if not groups:
            raise ValueError(f"facet: no groups found in column '{by}'")

        keys = [str(g) for g in groups]
        if len(set(keys)) != len(keys):
            raise ValueError(f"facet: group values in '{by}' produce duplicate axis keys once stringified: {keys}")

        if ncols is not None and ncols < 1:
            raise ValueError(f"facet: ncols must be at least 1, got {ncols}")
        ncols = ncols or math.ceil(math.sqrt(len(groups)))
        nrows = math.ceil(len(groups) / ncols)
        cells = keys + ["."] * (nrows * ncols - len(keys))
        grid = [cells[i : i + ncols] for i in range(0, len(cells), ncols)]

        if figsize is None:
            figsize = (min(4.0 * ncols, 20.0), min(3.2 * nrows, 18.0))

        plot_kwargs = dict(plot_kwargs)
        if "mosaic" in plot_kwargs:
            raise ValueError("Cannot combine 'mosaic' with faceting. Faceting generates its own layout grid.")
        if "nrows" in plot_kwargs:
            raise ValueError("Cannot combine 'nrows' with faceting. Use 'ncols' to control grid columns.")
        plot_kwargs.pop("mosaic", None)
        plot_kwargs.pop("nrows", None)
        plot_kwargs.pop("on", None)
        suptitle = plot_kwargs.pop("suptitle", None) or plot_kwargs.pop("title", None)

        effective_style = style
        if suptitle is not None:
            if isinstance(style, dict):
                effective_style = {**style, "title": style.get("title") or str(suptitle)}
            elif isinstance(style, str):
                effective_style = {"theme": style, "title": str(suptitle)}
            elif style is False:
                effective_style = {"clean_spines": False, "title": str(suptitle)}
            else:
                effective_style = {"title": str(suptitle)}

        plotter = cls(
            mosaic=grid,
            figsize=figsize,
            sharex=sharex,
            sharey=sharey,
            style=effective_style,
            _is_facet_grid=True,
        )
        for group, key in zip(groups, keys):
            plotter.data(df[df[by] == group]).plot(on=key, **plot_kwargs)
            if titles:
                plotter.axd[key].set_title(str(group))
        plotter.df = df
        plotter._initialized = True
        plotter._layout_dirty = True
        return plotter

    def plot(self, **kwargs) -> Plotter:
        self._update_kwargs(kwargs)
        self._validate_required_kwargs()
        ax = self._get_target_axis()

        with self._style_context():
            if self.kind == "scatter":
                self._plot_scatter(ax)
            elif self.kind == "hexbin":
                self._plot_hexbin(ax)
            elif self.kind == "line":
                self._plot_line(ax)
            elif self.kind in ("kde", "density"):
                self._plot_density(ax)
            elif self.kind == "pie":
                self._plot_pie(ax)
            elif self.kind == "hist":
                self._plot_hist(ax)
            elif self.kind == "box":
                self._plot_box(ax)
            elif self.kind == "heatmap":
                self._plot_heatmap(ax)
            else:
                self._plot_other(ax)

        self._layout_dirty = True
        return self

    def _update_kwargs(self, kwargs: dict[str, Any]) -> None:
        _check_no_aggregation(kwargs)
        self.print_data = kwargs.get("print_data", False)
        self.clip_data = kwargs.get("clip_data", False)

        new_kind = kwargs.get("kind", self.current_kind if hasattr(self, "current_kind") else "line")
        if new_kind not in _VALID_KINDS:
            raise ValueError(
                f"Plotter: unsupported kind '{new_kind}'. Supported kinds: {sorted(_VALID_KINDS)}"
            )

        if hasattr(self, "current_kind") and self.current_kind != new_kind:
            self.last_kwargs = {}
        self.current_kind = new_kind

        # Carry over data/encoding kwargs, but never per-axis controls like on/secondary_y/title/legend.
        base_kwargs = {k: v for k, v in self.last_kwargs.items() if k not in _NO_CARRYOVER_KWARGS}
        combined_kwargs = {**base_kwargs, **kwargs}
        self._current_call_kwargs = dict(combined_kwargs)
        self._current_call_kwargs["kind"] = new_kind

        self.last_kwargs = {k: v for k, v in combined_kwargs.items() if k not in _NO_CARRYOVER_KWARGS}
        self.last_kwargs["kind"] = new_kind

        self.x = combined_kwargs.get("x", None)
        self.y = combined_kwargs.get("y", None)
        self.by = combined_kwargs.get("by", None)
        col_arg = combined_kwargs.get("column", None)
        self.column = col_arg if col_arg is not None else self.x
        self.kind = new_kind

        if self.kind == "box":
            self.y = self.y if self.y is not None else self.column
            self.x = self.x if self.x is not None else self.by

        self.dropna = combined_kwargs.get("dropna", False)

    def _get_target_axis(self):
        ax_key = self._current_call_kwargs.get("on", "A")
        if self._current_call_kwargs.get("secondary_y") and not ax_key.endswith("^"):
            ax_key = f"{ax_key}^"
        if "^" in ax_key:
            base_key = ax_key.rstrip("^")
            if base_key not in self.axd:
                raise ValueError(f"Unknown mosaic key '{base_key}'; available: {list(self.axd)}")
            ax = self.axd[base_key]
            if not hasattr(ax, "right_ax"):
                with self._style_context():
                    right_ax = ax.twinx()
                right_ax.set_label(ax_key)
                ax.right_ax = right_ax
                if ax_key not in self.axd:
                    self.axd[ax_key] = right_ax
                else:
                    warnings.warn(
                        f"Axis '{ax_key}' already exists in axd; using existing axis instead of creating new one.",
                        stacklevel=2,
                    )
                    right_ax = self.axd[ax_key]
            else:
                right_ax = ax.right_ax
            return right_ax
        if ax_key not in self.axd:
            raise ValueError(f"Unknown mosaic key '{ax_key}'; available: {list(self.axd)}")
        return self.axd[ax_key]

    def _validate_required_kwargs(self) -> None:
        spec_key = self.kind if self.kind in _REQUIRED_KWARGS else "other"
        missing = [name for name in _REQUIRED_KWARGS[spec_key] if getattr(self, name, None) is None]
        if missing:
            needed = ", ".join(f"{name}=" for name in missing)
            raise ValueError(f"Plotter: kind='{self.kind}' needs {needed}")

    def _prepare_plot_kwargs(self, spec_key: str) -> dict[str, Any]:
        spec = _KIND_SPECS[spec_key]
        for key, message in spec["unsupported"].items():
            if key in self._current_call_kwargs:
                warnings.warn(message, stacklevel=2)
        return {k: v for k, v in self._current_call_kwargs.items() if k not in spec["strip"]}

    def _apply_axis_labels(self, ax) -> None:
        xlabel = self._current_call_kwargs.get("xlabel")
        ylabel = self._current_call_kwargs.get("ylabel")
        if xlabel is not None:
            ax.set_xlabel(xlabel)
        if ylabel is not None:
            ax.set_ylabel(ylabel)

    def _get_palette_colors(self, categories, palette=None, explicit_colors=None):
        """Map category names to colors from an explicit dict, list, or named matplotlib colormap/palette."""
        if isinstance(explicit_colors, dict):
            color_map = {}
            for k, v in explicit_colors.items():
                color_map[k] = v
                color_map[str(k)] = v
            return color_map
        if isinstance(explicit_colors, str):
            return {cat: explicit_colors for cat in categories}
        if isinstance(explicit_colors, (list, tuple)):
            return {cat: explicit_colors[i % len(explicit_colors)] for i, cat in enumerate(categories)}

        palette = palette or "tab10"
        try:
            cmap = plt.get_cmap(palette)
        except (ValueError, AttributeError):
            warnings.warn(f"Unknown palette '{palette}', falling back to 'tab10'.", stacklevel=2)
            cmap = plt.get_cmap("tab10")

        n = len(categories)
        if hasattr(cmap, "colors") and len(cmap.colors) >= n:
            return {cat: cmap.colors[i] for i, cat in enumerate(categories)}
        if n <= 1:
            return {categories[0]: cmap(0.5)}
        return {cat: cmap(i / max(n - 1, 1)) for i, cat in enumerate(categories)}

    def _plot_scatter(self, ax) -> None:
        """Plot a scatter chart with support for continuous 'c' or discrete 'by' categories."""
        plot_dict = self._prepare_plot_kwargs("scatter")
        self._store_plot_kwargs(ax, plot_dict)
        k = self.df.copy()

        if self.by is not None:
            if self.by not in k.columns:
                raise KeyError(f"Plotter: column '{self.by}' for 'by' not found in DataFrame")
            if isinstance(k[self.by].dtype, pd.CategoricalDtype):
                present = set(k[self.by].dropna().unique())
                groups = [g for g in k[self.by].cat.categories if g in present]
            else:
                groups = list(pd.unique(k[self.by].dropna()))

            palette_name = self._current_call_kwargs.get("palette") or self._current_call_kwargs.get("cmap")
            color_arg = self._current_call_kwargs.get("color")
            color_map = self._get_palette_colors(groups, palette=palette_name, explicit_colors=color_arg)

            scatter_kwargs = dict(plot_dict)
            for non_scatter in [
                "x",
                "y",
                "by",
                "kind",
                "title",
                "color",
                "c",
                "cmap",
                "legend",
                "grid",
                "logx",
                "logy",
                "rot",
                "fontsize",
                "colormap",
                "colorbar",
                "xlim",
                "ylim",
            ]:
                scatter_kwargs.pop(non_scatter, None)

            s_arg = scatter_kwargs.pop("s", 20)
            marker = scatter_kwargs.pop("marker", "o")
            alpha = scatter_kwargs.pop("alpha", 0.8)

            for group in groups:
                grp_mask = k[self.by] == group
                grp_df = k[grp_mask]
                grp_color = color_map.get(group) if isinstance(color_map, dict) else None
                if isinstance(s_arg, str) and s_arg in k.columns:
                    grp_s = k.loc[grp_mask, s_arg].to_numpy()
                elif hasattr(s_arg, "__len__") and not isinstance(s_arg, (str, bytes)):
                    grp_s = np.asarray(s_arg)[grp_mask.to_numpy()]
                else:
                    grp_s = s_arg

                ax.scatter(
                    grp_df[self.x],
                    grp_df[self.y],
                    label=str(group),
                    color=grp_color,
                    s=grp_s,
                    marker=marker,
                    alpha=alpha,
                    **scatter_kwargs,
                )
            if plot_dict.get("grid"):
                ax.grid(True)
            if plot_dict.get("logx"):
                ax.set_xscale("log")
            if plot_dict.get("logy"):
                ax.set_yscale("log")
            if "xlim" in plot_dict:
                ax.set_xlim(plot_dict["xlim"])
            if "ylim" in plot_dict:
                ax.set_ylim(plot_dict["ylim"])
            rot = plot_dict.get("rot")
            fontsize = plot_dict.get("fontsize")
            if rot is not None:
                ax.tick_params(axis="x", labelrotation=rot)
            if fontsize is not None:
                ax.tick_params(axis="both", labelsize=fontsize)
            if plot_dict.get("legend", True):
                ax.legend(frameon=self._style_opts["legend_frameon"])
            self.ax = ax
            if self._current_call_kwargs.get("title"):
                ax.set_title(self._current_call_kwargs["title"])
            if self._current_call_kwargs.get("xlabel") is None and self.x is not None:
                ax.set_xlabel(str(self.x))
            if self._current_call_kwargs.get("ylabel") is None and self.y is not None:
                ax.set_ylabel(str(self.y))
            self._apply_axis_labels(ax)
            self._handle_data_output(k, ax)
            return

        c = plot_dict.get("c", None)
        if c is not None:
            try:
                is_in_cols = c in k.columns
            except TypeError:
                is_in_cols = False
            if is_in_cols and not pd.api.types.is_numeric_dtype(k[c]):
                k[c] = k[c].astype("category")
        for coord in ("x", "y"):
            if coord in plot_dict:
                plot_dict[coord] = _remap_coord_if_needed(k.columns, plot_dict[coord])
        self.ax = k.plot(ax=ax, **plot_dict)
        self._apply_axis_labels(ax)
        self._handle_data_output(k, ax)

    def _plot_pie(self, ax) -> None:
        """Plot a pie chart."""
        plot_dict = self._prepare_plot_kwargs("pie")
        self._store_plot_kwargs(ax, plot_dict)
        cat_col = self.by if self.by is not None else self.x
        if cat_col is not None and cat_col in self.df.columns:
            sub = self.df[[cat_col, self.y]].copy()
            if self.dropna:
                sub = sub.dropna(subset=[cat_col])
            if sub[cat_col].duplicated().any():
                raise ValueError(
                    f"Plotter: pie chart category '{cat_col}' has duplicate entries. "
                    "Aggregate first using df.pt.agg(...) or df.pt.freq(...) before plotting."
                )
            if not self.dropna and sub[cat_col].isna().any():
                sub[cat_col] = sub[cat_col].fillna("NaN")
            pie_df = sub.set_index(cat_col)[[self.y]]
        else:
            pie_df = self.df[[self.y]]

        if "colors" in self._current_call_kwargs:
            color_arg = self._current_call_kwargs["colors"]
            if isinstance(color_arg, (list, tuple)):
                plot_dict["colors"] = color_arg
            elif isinstance(color_arg, dict):
                plot_dict["colors"] = [color_arg.get(category, "grey") for category in pie_df.index]
        elif "palette" in self._current_call_kwargs:
            colors = self._get_palette_colors(list(pie_df.index), palette=self._current_call_kwargs["palette"])
            plot_dict["colors"] = [colors.get(category, "grey") for category in pie_df.index]
        self.ax = pie_df.plot(ax=ax, **plot_dict)
        self._apply_axis_labels(ax)
        self._handle_data_output(pie_df, ax)

    def _plot_hexbin(self, ax) -> None:
        """Plot a hexbin chart."""
        plot_dict = self._prepare_plot_kwargs("hexbin")
        self._store_plot_kwargs(ax, plot_dict)
        for coord in ("x", "y"):
            if coord in plot_dict:
                plot_dict[coord] = _remap_coord_if_needed(self.df.columns, plot_dict[coord])
        self.ax = self.df.plot(ax=ax, **plot_dict)
        self._apply_axis_labels(ax)
        self._handle_data_output(self.df, ax)

    def _plot_line(self, ax) -> None:
        """Plot a line chart."""
        plot_dict = self._prepare_plot_kwargs("line")
        self._store_plot_kwargs(ax, plot_dict)
        style = plot_dict.pop("style", None)
        width = plot_dict.pop("width", None)
        color_map = plot_dict.pop("color", None)
        palette = self._current_call_kwargs.get("palette")

        plot_data = self.df.copy()
        if self.by is not None:
            if self.by not in plot_data.columns:
                raise KeyError(f"Plotter: column '{self.by}' for 'by' not found in DataFrame")
            if self.y is None:
                raise ValueError(f"Plotter: kind='line' with by='{self.by}' needs y=")
            if self.x is not None:
                plot_data = _reshape_by_to_wide(plot_data, self.x, self.by, self.y, "line", dropna=self.dropna)
        elif self.x is not None and self.y is not None:
            y_cols = list(self.y) if isinstance(self.y, (list, tuple)) else [self.y]
            cols = [self.x] + [c for c in y_cols if c != self.x and c in plot_data.columns]
            plot_data = plot_data[cols]
            if self.dropna and self.x in plot_data.columns:
                plot_data = plot_data.dropna(subset=[self.x])
        elif self.x is not None:
            if self.dropna and self.x in plot_data.columns:
                plot_data = plot_data.dropna(subset=[self.x])

        data_cols = [c for c in plot_data.columns if c != self.x]

        if color_map and isinstance(color_map, dict):
            color_list = [color_map.get(col, None) for col in data_cols]
            plot_dict["color"] = color_list
        elif palette:
            colors = self._get_palette_colors(data_cols, palette=palette)
            plot_dict["color"] = [colors.get(c) for c in data_cols]
        elif color_map is not None:
            plot_dict["color"] = color_map

        if style is not None and not isinstance(style, dict):
            plot_dict["style"] = style
        if width is not None and not isinstance(width, dict):
            plot_dict["linewidth"] = width

        if "x" in plot_dict:
            plot_dict["x"] = _remap_coord_if_needed(plot_data.columns, plot_dict["x"])
        n_lines_before = len(ax.get_lines())
        self.ax = plot_data.plot(ax=ax, **plot_dict)
        new_lines = self.ax.get_lines()[n_lines_before:]
        if style is not None and isinstance(style, dict):
            style_lookup = {str(k): v for k, v in style.items()}
            style_lookup.update(style)
            for line in new_lines:
                lbl = line.get_label()
                if lbl in style_lookup:
                    line.set_linestyle(style_lookup[lbl])
        if width is not None:
            if isinstance(width, dict):
                width_lookup = {str(k): v for k, v in width.items()}
                width_lookup.update(width)
                for line in new_lines:
                    lbl = line.get_label()
                    if lbl in width_lookup:
                        line.set_linewidth(width_lookup[lbl])
            else:
                for line in new_lines:
                    line.set_linewidth(width)
        self._apply_axis_labels(ax)
        self._handle_data_output(plot_data, ax)

    def _plot_box(self, ax) -> None:
        """Plot a box chart showing unaggregated distributions per group or single column."""
        plot_dict = self._prepare_plot_kwargs("box")
        self._store_plot_kwargs(ax, plot_dict)
        val_col = self.y
        cat_col = self.x if self.x is not None else self.by

        if cat_col is not None:
            if cat_col not in self.df.columns:
                raise KeyError(f"Plotter: column '{cat_col}' not found in DataFrame")
            if isinstance(self.df[cat_col].dtype, pd.CategoricalDtype):
                present = set(self.df[cat_col].dropna().unique())
                categories = [c for c in self.df[cat_col].cat.categories if c in present]
            else:
                categories = list(pd.unique(self.df[cat_col].dropna()))
            cols = {
                str(cat): self.df.loc[self.df[cat_col] == cat, val_col].reset_index(drop=True) for cat in categories
            }
            box_df = pd.DataFrame(cols)
        else:
            box_df = self.df[[val_col]]

        palette = self._current_call_kwargs.get("palette")
        color_arg = self._current_call_kwargs.get("color")
        if palette or color_arg:
            plot_dict["patch_artist"] = True
            plot_dict.pop("color", None)

        n_before = len(ax.patches)
        self.ax = box_df.plot(ax=ax, **plot_dict)

        if palette or color_arg:
            colors = self._get_palette_colors(list(box_df.columns), palette=palette, explicit_colors=color_arg)
            new_patches = ax.patches[n_before:]
            for patch, col in zip(new_patches, box_df.columns):
                if col in colors:
                    patch.set_facecolor(colors[col])

        self._apply_axis_labels(ax)
        self._handle_data_output(box_df, ax)

    def _plot_heatmap(self, ax) -> None:
        """Plot a 2D heatmap matrix (correlation matrix or pivoted data)."""
        plot_dict = self._prepare_plot_kwargs("heatmap")
        self._store_plot_kwargs(ax, plot_dict)
        cmap = self._current_call_kwargs.get("cmap", self._current_call_kwargs.get("palette", "viridis"))
        annot = self._current_call_kwargs.get("annot", False)
        fmt = self._current_call_kwargs.get("fmt", ".2f")
        show_colorbar = self._current_call_kwargs.get("colorbar", True)

        imshow_kwargs = {}
        for key in ["vmin", "vmax", "interpolation", "origin", "norm", "alpha"]:
            if key in self._current_call_kwargs:
                imshow_kwargs[key] = self._current_call_kwargs[key]

        if self.x is not None and self.by is not None and self.y is not None:
            wide_df = _reshape_by_to_wide(self.df, self.x, self.by, self.y, "heatmap", dropna=self.dropna)
            matrix = wide_df.set_index(self.x)
        elif self.x is not None and self.x in self.df.columns:
            sub = self.df.dropna(subset=[self.x]) if self.dropna else self.df
            matrix = sub.set_index(self.x).select_dtypes(include="number")
        else:
            matrix = self.df.select_dtypes(include="number")
            if self.dropna:
                matrix = matrix.dropna(how="all")

        if matrix.empty:
            raise ValueError("Plotter: heatmap requires numeric columns to plot.")

        im = ax.imshow(matrix.values, cmap=cmap, aspect="auto", **imshow_kwargs)
        ax.set_xticks(range(len(matrix.columns)))
        ax.set_xticklabels([str(c) for c in matrix.columns], rotation=45, ha="right")
        ax.set_yticks(range(len(matrix.index)))
        ax.set_yticklabels([str(idx) for idx in matrix.index])

        if annot:
            for i in range(len(matrix.index)):
                for j in range(len(matrix.columns)):
                    val = matrix.iloc[i, j]
                    is_num = isinstance(val, (int, float, np.integer, np.floating)) and not isinstance(
                        val, (bool, np.bool_)
                    )
                    text_str = format(val, fmt) if is_num else str(val)
                    is_nan = is_num and (np.isnan(val) if isinstance(val, (float, np.floating)) else False)
                    if is_num and not is_nan:
                        rgba = im.cmap(im.norm(val))
                        luminance = 0.299 * rgba[0] + 0.587 * rgba[1] + 0.114 * rgba[2]
                        text_color = "white" if luminance < 0.5 else "black"
                    else:
                        text_color = "white"
                    ax.text(j, i, text_str, ha="center", va="center", color=text_color)

        if show_colorbar:
            self._fig.colorbar(im, ax=ax)
        if self._current_call_kwargs.get("title"):
            ax.set_title(self._current_call_kwargs["title"])
        self._apply_axis_labels(ax)
        self.ax = ax
        self._handle_data_output(matrix, ax)

    # bar, barh, area
    def _plot_other(self, ax) -> None:
        plot_dict = self._prepare_plot_kwargs("other")
        self._store_plot_kwargs(ax, plot_dict)
        plot_data = self.df.copy()
        if self.by is not None:
            if self.by not in plot_data.columns:
                raise KeyError(f"Plotter: column '{self.by}' for 'by' not found in DataFrame")
            if self.y is None:
                raise ValueError(f"Plotter: kind='{self.kind}' with by='{self.by}' needs y=")
            if self.x is not None:
                plot_data = _reshape_by_to_wide(plot_data, self.x, self.by, self.y, self.kind, dropna=self.dropna)
        elif self.x is not None and self.y is not None:
            y_cols = list(self.y) if isinstance(self.y, (list, tuple)) else [self.y]
            cols = [self.x] + [c for c in y_cols if c != self.x and c in plot_data.columns]
            plot_data = plot_data[cols]
            if self.dropna and self.x in plot_data.columns:
                plot_data = plot_data.dropna(subset=[self.x])
        elif self.x is not None:
            if self.dropna and self.x in plot_data.columns:
                plot_data = plot_data.dropna(subset=[self.x])

        if self.x is not None and self.x in plot_data.columns and self.kind in ("bar", "barh"):
            if not pd.api.types.is_datetime64_any_dtype(plot_data[self.x]):
                plot_data[self.x] = plot_data[self.x].astype("object")

        palette = self._current_call_kwargs.get("palette")
        data_cols = [c for c in plot_data.columns if c != self.x]
        category_bar_colors: dict[Any, Any] | None = None
        if (
            self.kind in ("bar", "barh")
            and self.by is None
            and len(data_cols) == 1
            and self.x is not None
            and self.x in plot_data.columns
            and isinstance(plot_dict.get("color"), dict)
            and data_cols[0] not in plot_dict["color"]
        ):
            category_bar_colors = plot_dict.pop("color")

        if palette and "color" not in plot_dict and category_bar_colors is None:
            colors = self._get_palette_colors(data_cols, palette=palette)
            plot_dict["color"] = [colors.get(c) for c in data_cols]
        if "x" in plot_dict:
            plot_dict["x"] = _remap_coord_if_needed(plot_data.columns, plot_dict["x"])
        n_before = len(ax.patches)
        self.ax = plot_data.plot(ax=ax, **plot_dict)
        if category_bar_colors is not None:
            str_map = {str(k): v for k, v in category_bar_colors.items()}
            new_patches = ax.patches[n_before:]
            for patch, cat in zip(new_patches, plot_data[self.x]):
                c = category_bar_colors.get(cat, str_map.get(str(cat)))
                if c is not None:
                    patch.set_facecolor(c)
        self._apply_axis_labels(ax)
        self._handle_data_output(plot_data, ax)

    # kde, density
    def _plot_density(self, ax) -> None:
        """Plot a density or KDE chart."""
        plot_dict = self._prepare_plot_kwargs("density")
        self._store_plot_kwargs(ax, plot_dict)
        if self.by is not None:
            if self.by not in self.df.columns:
                raise KeyError(f"Plotter: column '{self.by}' for 'by' not found in DataFrame")
            sub = self.df[[self.by, self.column]].copy()
            if self.dropna:
                sub = sub.dropna(subset=[self.by])
            sub["__row__"] = sub.groupby(self.by, dropna=False).cumcount()
            k = sub.pivot(index="__row__", columns=self.by, values=self.column)
            k.index.name = None
            k.columns.name = None
            too_small = [col for col in k.columns if k[col].count() < 2]
            if too_small:
                raise ValueError(
                    f"Plotter: kde/density plot requires at least two non-null observations in each group. "
                    f"Group(s) with fewer observations: {too_small}"
                )
        else:
            k = self.df[[self.column]]
            if k[self.column].count() < 2:
                raise ValueError("Plotter: kde/density plot requires at least two non-null observations.")
        palette = self._current_call_kwargs.get("palette")
        if palette and "color" not in plot_dict:
            colors = self._get_palette_colors(list(k.columns), palette=palette)
            plot_dict["color"] = [colors.get(c) for c in k.columns]
        self.ax = k.plot(ax=ax, **plot_dict)
        self._apply_axis_labels(ax)
        self._handle_data_output(k, ax)

    # hist
    def _plot_hist(self, ax) -> None:
        """Plot a histogram."""
        plot_dict = self._prepare_plot_kwargs("hist")
        self._store_plot_kwargs(ax, plot_dict)
        if self.by is not None:
            if self.by not in self.df.columns:
                raise KeyError(f"Plotter: column '{self.by}' for 'by' not found in DataFrame")
            sub = self.df[[self.by, self.column]].copy()
            if self.dropna:
                sub = sub.dropna(subset=[self.by])
            sub["__row__"] = sub.groupby(self.by, dropna=False).cumcount()
            k = sub.pivot(index="__row__", columns=self.by, values=self.column)
            k.index.name = None
            k.columns.name = None
        else:
            k = self.df[[self.column]]
        palette = self._current_call_kwargs.get("palette")
        if palette and "color" not in plot_dict:
            colors = self._get_palette_colors(list(k.columns), palette=palette)
            plot_dict["color"] = [colors.get(c) for c in k.columns]
        self.ax = k.plot(ax=ax, **plot_dict)
        self._apply_axis_labels(ax)
        self._handle_data_output(k, ax)

    # ------------------------------------------------------------------
    # Subplot control API: .set(), .apply(), .hline(), .vline(), .hspan(), .vspan()
    # ------------------------------------------------------------------

    def _resolve_axes(
        self, on: str | list[str] | tuple[str, ...] = "all", exclude: str | list[str] | tuple[str, ...] | None = None
    ) -> list[tuple[str, Any]]:
        """Resolve an axis selector (`'all'`, `'primary'`, `'secondary'`/`'^'`, key, or list of keys)."""
        exclude_set: set[str] = set()
        if isinstance(exclude, str):
            exclude_set.add(exclude)
        elif exclude is not None:
            exclude_set.update(exclude)

        if isinstance(on, str):
            if on == "all":
                matched = [(k, ax) for k, ax in self.axd.items() if "<colorbar>" not in k]
            elif on == "primary":
                matched = [(k, ax) for k, ax in self.axd.items() if "^" not in k and "<colorbar>" not in k]
            elif on in ("secondary", "^"):
                matched = [(k, ax) for k, ax in self.axd.items() if "^" in k and "<colorbar>" not in k]
                if not matched:
                    warnings.warn("Plotter: no secondary ('^') axes exist yet.", stacklevel=3)
            elif on in self.axd:
                matched = [(on, self.axd[on])]
            else:
                raise ValueError(f"Unknown mosaic key '{on}'; available: {list(self.axd)}")
        elif isinstance(on, (list, tuple, set)):
            matched = []
            for key in on:
                if key not in self.axd:
                    raise ValueError(f"Unknown mosaic key '{key}'; available: {list(self.axd)}")
                matched.append((key, self.axd[key]))
        else:
            raise TypeError(f"Plotter: 'on' must be str or sequence of keys, got {type(on).__name__}")

        return [(k, ax) for k, ax in matched if k not in exclude_set]

    def set(
        self,
        on: str | list[str] | tuple[str, ...] = "all",
        *,
        exclude: str | list[str] | tuple[str, ...] | None = None,
        xlim: Any = None,
        ylim: Any = None,
        xmargin: float | None = None,
        ymargin: float | None = None,
        xlabel: Any = None,
        ylabel: Any = None,
        title: Any = None,
        title_kws: dict[str, Any] | None = None,
        xticks: Any = None,
        yticks: Any = None,
        xticklabels: Any = None,
        yticklabels: Any = None,
        xtick_every: int | None = None,
        xtick_fn: Any = None,
        xrot: float | None = None,
        yrot: float | None = None,
        xha: str | None = None,
        fontsize: float | None = None,
        xfmt: Any = None,
        yfmt: Any = None,
        grid: bool | str | None = None,
        xscale: str | None = None,
        yscale: str | None = None,
        data_labels: Any = None,
        data_labels_kws: dict[str, Any] | None = None,
    ) -> Plotter:
        """Declaratively configure properties across matched subplots in `self.axd`. Chainable.

        Replaces manual `for ax_key, ax in k.axd.items():` loops by iterating over all
        subplots/twin axes selected by `on=` and `exclude=`:
        - `on="all"` (default): every subplot and secondary (`^`) axis (excluding colorbars)
        - `on="primary"`: only main subplots (keys without `^`)
        - `on="secondary"` / `"^"`: only secondary twin y-axes (keys with `^`)
        - `on="A"` or `on=["B", "C"]`: explicit subplot key(s)
        - `exclude="X"` / `["X", "X^"]`: skip specific subplot(s)

        Per-subplot values (`xlim`, `ylim`, `xlabel`, `ylabel`, `title`, `xticks`, `yticks`,
        `xticklabels`, `yticklabels`) accept either a scalar applied to all matched subplots
        or a `dict` keyed by subplot label (e.g. `title={"A": "Panel A", "B": "Panel B"}`).
        """
        targets = self._resolve_axes(on=on, exclude=exclude)

        def _pick(val: Any, key: str) -> tuple[bool, Any]:
            if val is None:
                return False, None
            if isinstance(val, dict):
                if key in val:
                    return True, val[key]
                return False, None
            return True, val

        if xtick_every is not None and (not isinstance(xtick_every, int) or isinstance(xtick_every, bool) or xtick_every < 1):
            raise ValueError(f"Plotter.set(): xtick_every must be a positive int, got {xtick_every!r}")
        if xtick_fn is not None and not callable(xtick_fn):
            raise TypeError(f"Plotter.set(): xtick_fn must be callable, got {type(xtick_fn).__name__}")

        target_keys = {k for k, _ in targets}
        for ax_key, ax in targets:
            cfg_set = self._configured_axes.setdefault(ax_key, set())
            skip_shared_x = "^" in ax_key and ax_key.rstrip("^") in target_keys

            if xmargin is not None:
                ax.margins(x=xmargin)
                ax.autoscale_view(scalex=True, scaley=False)
            if ymargin is not None:
                ax.margins(y=ymargin)
                ax.autoscale_view(scalex=False, scaley=True)

            ok, v = _pick(xlim, ax_key)
            if ok:
                if v == "symmetric":
                    lo, hi = ax.get_xlim()
                    bound = max(abs(lo), abs(hi))
                    if bound > 0:
                        ax.set_xlim(-bound, bound)
                else:
                    ax.set_xlim(v[0], v[1])
                cfg_set.add("xlim")

            ok, v = _pick(ylim, ax_key)
            if ok:
                if v == "symmetric":
                    lo, hi = ax.get_ylim()
                    bound = max(abs(lo), abs(hi))
                    if bound > 0:
                        ax.set_ylim(-bound, bound)
                else:
                    ax.set_ylim(v[0], v[1])
                cfg_set.add("ylim")

            ok, v = _pick(xlabel, ax_key)
            if ok:
                ax.set_xlabel(v)
                cfg_set.add("xlabel")

            ok, v = _pick(ylabel, ax_key)
            if ok:
                ax.set_ylabel(v)
                cfg_set.add("ylabel")

            ok, v = _pick(title, ax_key)
            if ok:
                ax.set_title(v, **(title_kws or {}))
                cfg_set.add("title")

            if not skip_shared_x:
                ok, v = _pick(xticks, ax_key)
                if ok:
                    ax.set_xticks(v)

            ok, v = _pick(yticks, ax_key)
            if ok:
                ax.set_yticks(v)

            if not skip_shared_x:
                ok, v = _pick(xticklabels, ax_key)
                if ok:
                    lbl_kw: dict[str, Any] = {}
                    if xrot is not None:
                        lbl_kw["rotation"] = xrot
                    if xha is not None:
                        lbl_kw["ha"] = xha
                    if fontsize is not None:
                        lbl_kw["fontsize"] = fontsize
                    ax.set_xticklabels(v, **lbl_kw)
                    cfg_set.add("xticklabels")

                if xtick_fn is not None or xtick_every is not None:
                    cur_ticks = ax.get_xticks()
                    cur_labels = [lbl.get_text() for lbl in ax.get_xticklabels()]
                    if xtick_fn is not None:
                        cur_labels = [str(xtick_fn(s)) for s in cur_labels]
                    if xtick_every is not None:
                        cur_labels = [s if idx % xtick_every == 0 else "" for idx, s in enumerate(cur_labels)]
                    lbl_kw = {}
                    if xrot is not None:
                        lbl_kw["rotation"] = xrot
                    if xha is not None:
                        lbl_kw["ha"] = xha
                    if fontsize is not None:
                        lbl_kw["fontsize"] = fontsize
                    ax.set_xticks(cur_ticks)
                    ax.set_xticklabels(cur_labels, **lbl_kw)
                    cfg_set.add("xticklabels")

                if xrot is not None:
                    # Persist labelrotation in tick_params so spine.set_position(('outward', ...)) never resets it to 0
                    ax.tick_params(axis="x", labelrotation=xrot)
                    cfg_set.add("xrot")
                if xha is not None:
                    self._configured_xha[ax_key] = xha
                    for lbl in ax.get_xticklabels():
                        lbl.set_ha(xha)

            ok, v = _pick(yticklabels, ax_key)
            if ok:
                lbl_kw = {}
                if yrot is not None:
                    lbl_kw["rotation"] = yrot
                if fontsize is not None:
                    lbl_kw["fontsize"] = fontsize
                ax.set_yticklabels(v, **lbl_kw)
                cfg_set.add("yticklabels")

            if yrot is not None:
                ax.tick_params(axis="y", labelrotation=yrot)
                cfg_set.add("yrot")

            if fontsize is not None:
                ax.tick_params(axis="both", labelsize=fontsize)
                cfg_set.add("fontsize")

            if xfmt is not None:
                ax.xaxis.set_major_formatter(_make_formatter(xfmt, ax=ax, axis="x"))

            if yfmt is not None:
                ax.yaxis.set_major_formatter(_make_formatter(yfmt, ax=ax, axis="y"))

            if grid is not None:
                if isinstance(grid, bool):
                    ax.grid(grid)
                elif grid in ("x", "y", "both"):
                    ax.grid(True, axis=grid)
                else:
                    raise ValueError(f"Plotter.set(): grid must be bool or 'x'/'y'/'both', got {grid!r}")

            if xscale is not None:
                ax.set_xscale(xscale)
            if yscale is not None:
                ax.set_yscale(yscale)

            ok, v = _pick(data_labels, ax_key)
            if ok:
                if v is False:
                    _clear_data_labels(ax)
                else:
                    _add_data_labels(ax, v, data_labels_kws)

        self._layout_dirty = True
        return self

    def configure(self, *args: Any, **kwargs: Any) -> Plotter:
        """Deprecated alias for `Plotter.set()`."""
        warnings.warn(
            "Plotter.configure() is deprecated and will be removed in a future release; use Plotter.set() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.set(*args, **kwargs)

    def apply(
        self,
        fn,
        on: str | list[str] | tuple[str, ...] = "all",
        *,
        exclude: str | list[str] | tuple[str, ...] | None = None,
    ) -> Plotter:
        """Apply a custom function `fn(ax)` (or `fn(ax_key, ax)` if `fn` takes 2 positional args) to matched axes."""
        targets = self._resolve_axes(on=on, exclude=exclude)
        takes_two = False
        try:
            params = [
                p
                for p in inspect.signature(fn).parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            takes_two = len(params) >= 2
        except (TypeError, ValueError):
            takes_two = False

        for ax_key, ax in targets:
            if takes_two:
                fn(ax_key, ax)
            else:
                fn(ax)

        self._layout_dirty = True
        return self

    def hline(
        self,
        y: float,
        on: str | list[str] | tuple[str, ...] = "primary",
        *,
        exclude: str | list[str] | tuple[str, ...] | None = None,
        **kwargs,
    ) -> Plotter:
        """Draw a horizontal reference line across matched axes. Chainable."""
        for _ax_key, ax in self._resolve_axes(on=on, exclude=exclude):
            line = ax.axhline(y=y, **kwargs)
            line._pytae_refline = True
        self._layout_dirty = True
        return self

    def vline(
        self,
        x: Any,
        on: str | list[str] | tuple[str, ...] = "primary",
        *,
        exclude: str | list[str] | tuple[str, ...] | None = None,
        **kwargs,
    ) -> Plotter:
        """Draw a vertical reference line across matched axes. Chainable."""
        for _ax_key, ax in self._resolve_axes(on=on, exclude=exclude):
            line = ax.axvline(x=x, **kwargs)
            line._pytae_refline = True
        self._layout_dirty = True
        return self

    def hspan(
        self,
        ymin: float,
        ymax: float,
        on: str | list[str] | tuple[str, ...] = "primary",
        *,
        exclude: str | list[str] | tuple[str, ...] | None = None,
        alpha: float = 0.15,
        color: str = "grey",
        **kwargs,
    ) -> Plotter:
        """Shade a horizontal band `[ymin, ymax]` across matched axes. Chainable."""
        for _ax_key, ax in self._resolve_axes(on=on, exclude=exclude):
            ax.axhspan(ymin, ymax, alpha=alpha, color=color, **kwargs)
        self._layout_dirty = True
        return self

    def vspan(
        self,
        xmin: Any,
        xmax: Any,
        on: str | list[str] | tuple[str, ...] = "primary",
        *,
        exclude: str | list[str] | tuple[str, ...] | None = None,
        alpha: float = 0.15,
        color: str = "grey",
        **kwargs,
    ) -> Plotter:
        """Shade a vertical band `[xmin, xmax]` across matched axes. Chainable."""
        for _ax_key, ax in self._resolve_axes(on=on, exclude=exclude):
            ax.axvspan(xmin, xmax, alpha=alpha, color=color, **kwargs)
        self._layout_dirty = True
        return self

    # ------------------------------------------------------------------
    # Data output, layout & legend management
    # ------------------------------------------------------------------

    def _handle_data_output(self, data: pd.DataFrame, ax=None) -> None:
        if ax is not None:
            self.tables[ax.get_label()] = data
        if self.print_data:
            print(data)
        if self.clip_data:
            try:
                data.to_clipboard(index=False)
            except Exception as exc:
                warnings.warn(f"Plotter: failed to copy data to clipboard: {exc}", stacklevel=2)

    def _collect_handles_and_legends(self):
        handles = []
        labels = []
        seen = set()

        for ax in self._fig.axes:
            ax_label = ax.get_label()
            if ax_label in self.plot_kwargs_store and not self.plot_kwargs_store[ax_label].get("legend", True):
                continue

            h, l = ax.get_legend_handles_labels()
            for handle, label in zip(h, l):
                label = label.replace(" (right)", "")
                identifier = (label, type(handle))
                if identifier not in seen:
                    handles.append(handle)
                    labels.append(label)
                    seen.add(identifier)

        return handles, labels

    def _store_plot_kwargs(self, ax, plot_dict: dict[str, Any]) -> None:
        d = dict(plot_dict)
        d["kind"] = self.kind
        self.plot_kwargs_store[ax.get_label()] = d

    def _apply_layout(self) -> None:
        """Idempotently apply figure-level styling, spine cleanup, legends, and spacing."""
        opts = self._style_opts
        plot_axes = [
            ax
            for k, ax in self.axd.items()
            if "<colorbar>" not in k and not k.endswith("^")
        ]

        title = opts.get("title")
        title_kws = opts.get("title_kws") or {}
        if title is not None:
            if len(plot_axes) == 1:
                if not plot_axes[0].get_title():
                    plot_axes[0].set_title(title, **title_kws)
            else:
                self._fig.suptitle(title, **title_kws)

        xlabel = opts.get("xlabel")
        ylabel = opts.get("ylabel")
        if xlabel is not None:
            if len(plot_axes) == 1:
                ax_key = plot_axes[0].get_label()
                if "xlabel" not in self._configured_axes.get(ax_key, set()):
                    plot_axes[0].set_xlabel(xlabel)
            else:
                self._fig.supxlabel(xlabel)
        if ylabel is not None:
            if len(plot_axes) == 1:
                ax_key = plot_axes[0].get_label()
                if "ylabel" not in self._configured_axes.get(ax_key, set()):
                    plot_axes[0].set_ylabel(ylabel)
            else:
                self._fig.supylabel(ylabel)

        if opts.get("clean_spines", True):
            spine_offset = opts.get("spine_offset", 5)
            self._hide_spines(spine_offset=spine_offset)
            self._adjust_ticks_and_spines()
            for ax in self._fig.axes:
                ax_label = ax.get_label()
                if "<colorbar>" in ax_label or ax_label == "":
                    continue
                stored = self.plot_kwargs_store.get(ax_label, {})
                kind = stored.get("kind", "")
                cfg_set = self._configured_axes.get(ax_label, set())
                rot = stored.get("rot")
                fontsize = stored.get("fontsize")
                if rot is None and kind == "bar":
                    rot = 90
                elif rot is None and kind == "barh":
                    rot = 0
                target_axis = "y" if kind == "barh" else "x"
                rot_cfg_key = "yrot" if target_axis == "y" else "xrot"
                if fontsize is not None and "fontsize" not in cfg_set:
                    ax.tick_params(axis="both", labelsize=fontsize)
                if rot is not None and rot_cfg_key not in cfg_set:
                    ax.tick_params(axis=target_axis, labelrotation=rot)
                if ax_label in self._configured_xha:
                    ha_val = self._configured_xha[ax_label]
                    for lbl in ax.get_xticklabels():
                        lbl.set_ha(ha_val)

        consolidate = opts.get("consolidate_legends", False)
        if consolidate is True:
            consolidate_mode = "figure"
        elif consolidate in (False, None):
            consolidate_mode = "none"
        elif consolidate in ("figure", "panel"):
            consolidate_mode = consolidate
        else:
            raise ValueError(
                f"Plotter: consolidate_legends must be False, True, 'figure', or 'panel', got {consolidate!r}"
            )

        self._manage_legend(
            consolidate_mode=consolidate_mode,
            legend=opts.get("legend", True),
            legend_primary=opts.get("legend_primary", True),
            legend_secondary=opts.get("legend_secondary", True),
            legend_loc=opts.get("legend_loc", "best"),
            legend_frameon=opts.get("legend_frameon", False),
            legend_ncols=opts.get("legend_ncols", 10),
            legend_fontsize=opts.get("legend_fontsize"),
            legend_bbox_to_anchor=opts.get("legend_bbox_to_anchor"),
        )

        # Remove any previous figure-level legend before redrawing (idempotent)
        if self._fig_legend is not None:
            with contextlib.suppress(Exception):
                self._fig_legend.remove()
            self._fig_legend = None

        if opts.get("hide_secondary_y", False):
            for ax_key, ax in self.axd.items():
                if "^" in ax_key:
                    ax.tick_params(axis="y", labelright=False, right=False)
                    ax.spines["right"].set_visible(False)

        bbox_to_anchor = opts.get("bbox_to_anchor", (0.5, -0.05))
        subplots_adjust = opts.get("subplots_adjust")
        tight_layout = opts.get("tight_layout", True)

        if subplots_adjust:
            self._fig.subplots_adjust(**subplots_adjust)
        elif tight_layout:
            if isinstance(tight_layout, dict):
                self._fig.tight_layout(**tight_layout)
            elif consolidate_mode == "figure" and bbox_to_anchor[1] < 0:
                self._fig.tight_layout(rect=(0, 0.08, 1, 1))
            else:
                self._fig.tight_layout()

        if opts.get("legend", True) and consolidate_mode == "figure":
            handles, labels = self._collect_handles_and_legends()
            if handles:
                leg_kw: dict[str, Any] = {
                    "loc": "upper center",
                    "bbox_to_anchor": bbox_to_anchor,
                    "ncol": opts.get("legend_ncols", 10),
                    "frameon": opts.get("legend_frameon", False),
                }
                if opts.get("legend_fontsize") is not None:
                    leg_kw["fontsize"] = opts["legend_fontsize"]
                self._fig_legend = self._fig.legend(handles, labels, **leg_kw)

        self._layout_dirty = False

    def show(self) -> Plotter:
        """Display the figure interactively. Chainable."""
        fig = self.fig
        try:
            import matplotlib._pylab_helpers as pylab_helpers

            manager = getattr(fig.canvas, "manager", None)
            if manager is None or manager.num not in pylab_helpers.Gcf.figs:
                dummy = plt.figure()
                new_manager = dummy.canvas.manager
                if new_manager is not None:
                    new_manager.canvas.figure = fig
                    fig.set_canvas(new_manager.canvas)
        except Exception:
            pass
        backend = plt.get_backend().lower()
        if backend not in ("agg", "pdf", "ps", "svg", "cairo"):
            plt.show()
        return self

    def save(self, path, **kwargs) -> Plotter:
        """Save the figure (thin wrapper around fig.savefig()). Defaults to bbox_inches='tight'. Chainable."""
        kwargs.setdefault("bbox_inches", "tight")
        self.fig.savefig(path, **kwargs)
        return self

    def close(self) -> None:
        """Close the underlying matplotlib Figure to release memory."""
        plt.close(self._fig)

    @classmethod
    def supported_kwargs(cls, kind: str) -> dict[str, list[str]]:
        """Describe which kwargs are ignored (with a warning) for a given plot `kind`,
        and which pytae-only control kwargs are never forwarded to pandas.plot()."""
        spec_key = "density" if kind == "kde" else kind
        spec = _KIND_SPECS.get(spec_key, _KIND_SPECS["other"])
        return {
            "unsupported": sorted(spec["unsupported"]),
            "pytae_controls": sorted(set(spec["strip"]) - set(spec["unsupported"])),
        }

    def _hide_spines(self, spine_offset: float = 5) -> None:
        for ax in self._fig.axes:
            ax_label = ax.get_label()
            if "<colorbar>" in ax_label or ax_label == "":
                continue
            kind = self.plot_kwargs_store.get(ax_label, {}).get("kind", "")
            if kind == "heatmap":
                continue

            if spine_offset:
                target_pos = ("outward", spine_offset)
                for side in ("top", "bottom", "left", "right"):
                    if ax.spines[side].get_position() != target_pos:
                        ax.spines[side].set_position(target_pos)

            for spine in ax.spines.values():
                spine.set_visible(False)

    def _adjust_ticks_and_spines(self) -> None:
        for ax in self._fig.axes:
            ax_label = ax.get_label()
            if "<colorbar>" in ax_label or ax_label == "":
                continue
            kind = self.plot_kwargs_store.get(ax_label, {}).get("kind", "")
            if kind == "heatmap":
                continue

            blank = not ax.has_data()
            for spine, axis, label_position in [
                ("top", ax.xaxis, "top"),
                ("bottom", ax.xaxis, "bottom"),
                ("left", ax.yaxis, "left"),
                ("right", ax.yaxis, "right"),
            ]:
                labels = ax.get_xticklabels() if axis == ax.xaxis else ax.get_yticklabels()
                labels = [label.get_text() for label in labels if label.get_text()]

                if label_position == axis.get_label_position() and labels and not blank:
                    ax.spines[spine].set_visible(True)

                if blank:
                    tick_params_position = (
                        "labeltop"
                        if label_position == "top"
                        else (
                            "labelbottom"
                            if label_position == "bottom"
                            else ("labelleft" if label_position == "left" else "labelright")
                        )
                    )
                    ax.tick_params(
                        axis="x" if axis == ax.xaxis else "y", which="both", length=0, **{tick_params_position: False}
                    )

    def _manage_legend(
        self,
        consolidate_mode: str = "none",
        legend: bool = True,
        legend_primary: bool = True,
        legend_secondary: bool = True,
        legend_loc: str = "best",
        legend_frameon: bool = False,
        legend_ncols: int = 10,
        legend_fontsize: float | None = None,
        legend_bbox_to_anchor: tuple[float, float] | None = None,
    ) -> None:
        if consolidate_mode == "panel":
            for ax_key, ax in self.axd.items():
                if "<colorbar>" in ax_key or "^" in ax_key:
                    continue
                sec_ax = self.axd.get(f"{ax_key}^")
                if sec_ax is not None and sec_ax.get_legend():
                    sec_ax.get_legend().remove()

                if not legend:
                    if ax.get_legend():
                        ax.get_legend().remove()
                    continue

                h1, l1 = ax.get_legend_handles_labels()
                h2, l2 = sec_ax.get_legend_handles_labels() if sec_ax is not None else ([], [])
                handles = list(h1) + list(h2)
                labels = [lbl.replace(" (right)", "") for lbl in list(l1) + list(l2)]
                if handles:
                    leg_kw: dict[str, Any] = {
                        "frameon": legend_frameon,
                        "loc": legend_loc,
                    }
                    if legend_bbox_to_anchor is not None:
                        leg_kw["bbox_to_anchor"] = legend_bbox_to_anchor
                        leg_kw["ncol"] = min(legend_ncols, len(handles))
                    if legend_fontsize is not None:
                        leg_kw["fontsize"] = legend_fontsize
                    ax.legend(handles, labels, **leg_kw)
                elif ax.get_legend():
                    ax.get_legend().remove()
            return

        for ax in self._fig.axes:
            ax_label = ax.get_label()
            is_secondary = "^" in ax_label

            handles, labels = ax.get_legend_handles_labels()
            labels = [label.replace(" (right)", "") for label in labels]

            stored_legend = self.plot_kwargs_store.get(ax_label, {}).get("legend", True)
            should_display_legend = False
            if legend and stored_legend:
                if is_secondary and legend_secondary:
                    should_display_legend = True
                elif not is_secondary and legend_primary:
                    should_display_legend = True

            if should_display_legend and consolidate_mode == "none" and handles:
                leg_kw = {"frameon": legend_frameon, "loc": legend_loc}
                if legend_fontsize is not None:
                    leg_kw["fontsize"] = legend_fontsize
                if legend_bbox_to_anchor is not None:
                    leg_kw["bbox_to_anchor"] = legend_bbox_to_anchor
                ax.legend(handles, labels, **leg_kw)

            if ax.get_legend() and (consolidate_mode != "none" or not should_display_legend):
                ax.get_legend().remove()

            if consolidate_mode == "none" and ax_label in self.plot_kwargs_store:
                if self.plot_kwargs_store[ax_label].get("kind") == "pie":
                    if ax.get_legend():
                        ax.get_legend().remove()


def create_plot(df: Any, *args: Any, **kwargs: Any) -> Plotter:
    """Unified entry point for `df.pt.plot(...)`, `pt.plot(...)`, and CLI `-plot`.

    Handles Polars/pytae conversion, auto-faceting, `save=`, and figure-level `style=` routing.
    """
    pdf = _to_pandas(df)
    if not isinstance(pdf, pd.DataFrame):
        pdf = pd.DataFrame(pdf)

    save_path = kwargs.pop("save", None)

    # Allow flat figure-level style kwargs (e.g. from CLI `-plot "..., consolidate_legends=true"`)
    flat_style = {k: kwargs.pop(k) for k in list(kwargs) if k in _FLAT_STYLE_KEYS}
    if flat_style:
        existing_style = kwargs.get("style", True)
        if isinstance(existing_style, dict):
            kwargs["style"] = {**existing_style, **flat_style}
        elif isinstance(existing_style, str):
            kwargs["style"] = {"theme": existing_style, **flat_style}
        elif existing_style is False:
            kwargs["style"] = {"clean_spines": False, **flat_style}
        else:
            kwargs["style"] = flat_style

    by_col = kwargs.get("by") if kwargs.get("by") is not None else kwargs.get("col")
    has_facet_trigger = kwargs.get("ncols") is not None or kwargs.get("facet") is True or "col" in kwargs
    is_plot_call = bool({"kind", "x", "y", "column"}.intersection(kwargs.keys()))

    if by_col is not None and by_col in pdf.columns and has_facet_trigger and is_plot_call:
        if "mosaic" in kwargs or (len(args) > 0 and args[0] is not None):
            raise ValueError("Cannot combine 'mosaic' with faceting ('by' with 'ncols'/'facet'/'col').")
        if "nrows" in kwargs:
            raise ValueError(
                "Cannot combine 'nrows' with faceting ('by' with 'ncols'/'facet'/'col'). Use 'ncols' to control grid columns."
            )

        facet_kwargs = dict(kwargs)
        facet_kwargs.pop("by", None)
        facet_kwargs.pop("col", None)
        facet_kwargs.pop("facet", None)
        ncols = facet_kwargs.pop("ncols", None)
        plotter = Plotter.facet(pdf, by=by_col, ncols=ncols, **facet_kwargs)
    else:
        plotter_keys = {"mosaic", "figsize", "aggregate", "sharex", "sharey", "nrows", "ncols", "style"}
        init_kwargs = {k: v for k, v in kwargs.items() if k in plotter_keys}
        plot_kwargs = {k: v for k, v in kwargs.items() if k not in plotter_keys}

        plotter = Plotter(*args, **init_kwargs)
        plotter.data(pdf)
        if plot_kwargs:
            plotter.plot(**plot_kwargs)

    if save_path:
        plotter.save(save_path)
    return plotter


def plot(df: pd.DataFrame, *args, **kwargs) -> Plotter:
    """Create a pytae Plotter pre-loaded with `df`, optionally executing a plot.

    Parameters:
    -----------
    df : pd.DataFrame
        The DataFrame to plot.
    *args :
        Positional arguments passed to Plotter constructor (e.g. mosaic).
    **kwargs :
        Plotter constructor arguments (mosaic, figsize, sharex, sharey, style)
        or .plot() parameters (kind, x, y, by, palette, save, etc.).

    Examples:
    ---------
    >>> import pytae as pt
    >>> tips = pt.sample("tips")
    >>> tips.pt.agg("day", total_bill="mean").pt.plot(kind="bar", x="day", y="total_bill")
    """
    return df.pt.plot(*args, **kwargs)
