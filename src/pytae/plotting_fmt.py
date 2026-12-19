"""Axis tick and data-label formatting helpers extracted from `plotting.py`."""

from __future__ import annotations

import inspect
import math
import re
from typing import Any

import matplotlib.ticker as mticker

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
