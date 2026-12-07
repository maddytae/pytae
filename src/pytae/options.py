"""Lightweight display configuration for Pytae (`pt.set_option`, `pt.get_option`, `pt.reset_options`)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_UNSET: Any = object()


def _config_path() -> Path:
    base = Path(os.environ.get("PYTAE_HOME", Path.home() / ".pytae"))
    return base / "config.json"


@dataclass
class DisplayOptions:
    """Formatting options for `pt.DataFrame` display in terminals, IPython, and Jupyter."""

    max_rows: int | None = None
    max_cols: int | None = None
    max_width: int | None = None
    float_precision: int | None = None
    comma: bool = False
    tbl_formatting: str | None = None

    def to_polars_config(self) -> dict[str, Any]:
        """Convert active non-default options to ``polars.Config`` keyword arguments."""
        cfg: dict[str, Any] = {}
        if self.max_rows is not None:
            cfg["tbl_rows"] = self.max_rows
        if self.max_cols is not None:
            cfg["tbl_cols"] = self.max_cols
        if self.max_width is not None:
            cfg["tbl_width_chars"] = self.max_width
        if self.float_precision is not None:
            cfg["float_precision"] = self.float_precision
        if self.comma:
            cfg["thousands_separator"] = ","
        if self.tbl_formatting is not None:
            cfg["tbl_formatting"] = self.tbl_formatting
        return cfg


_VALID_KEYS = frozenset({"max_rows", "max_cols", "max_width", "float_precision", "comma", "tbl_formatting"})
_OPTIONS = DisplayOptions()
_LOADED_FROM_DISK = False


def _load_saved_options() -> None:
    """Load persisted display options from ``~/.pytae/config.json`` if present (once per process)."""
    global _LOADED_FROM_DISK
    if _LOADED_FROM_DISK:
        return
    _LOADED_FROM_DISK = True
    path = _config_path()
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        for key in _VALID_KEYS:
            if key in data and data[key] is not None:
                _apply_single(key, data[key])
    except Exception:
        pass


def _apply_single(key: str, value: Any) -> None:
    if key not in _VALID_KEYS:
        valid = ", ".join(sorted(_VALID_KEYS))
        raise KeyError(f"Unknown pytae option {key!r}; valid options: {valid}")
    if key in ("max_rows", "max_cols", "max_width", "float_precision"):
        setattr(_OPTIONS, key, None if value is None else int(value))
    elif key == "comma":
        _OPTIONS.comma = bool(value)
    elif key == "tbl_formatting":
        _OPTIONS.tbl_formatting = None if value is None else str(value)


def _save_options() -> Path:
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            pass
    existing.update(asdict(_OPTIONS))
    path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    return path


def set_option(
    key: str | None = None,
    value: Any = _UNSET,
    *,
    save: bool = False,
    **kwargs: Any,
) -> dict[str, Any]:
    """Configure Pytae DataFrame display options.

    Examples
    --------
    >>> pt.set_option(max_rows=25, float_precision=2, comma=True)
    >>> pt.set_option("max_rows", 50)
    >>> pt.set_option(comma=True, save=True)  # persists to ~/.pytae/config.json
    """
    _load_saved_options()
    if key is not None:
        if value is _UNSET:
            raise TypeError("set_option(key, value) requires a value when passing a positional key")
        _apply_single(key, value)
    for k, v in kwargs.items():
        _apply_single(k, v)
    if save:
        _save_options()
    return asdict(_OPTIONS)


def get_option(key: str | None = None) -> Any:
    """Return a single Pytae display option value, or a dict of all options when *key* is None."""
    _load_saved_options()
    if key is None:
        return asdict(_OPTIONS)
    if key not in _VALID_KEYS:
        valid = ", ".join(sorted(_VALID_KEYS))
        raise KeyError(f"Unknown pytae option {key!r}; valid options: {valid}")
    return getattr(_OPTIONS, key)


def reset_options(*, save: bool = False) -> dict[str, Any]:
    """Reset all Pytae display options back to defaults."""
    global _OPTIONS, _LOADED_FROM_DISK
    _OPTIONS = DisplayOptions()
    _LOADED_FROM_DISK = True
    if save:
        _save_options()
    return asdict(_OPTIONS)


def get_polars_config() -> dict[str, Any]:
    """Return active ``polars.Config`` kwargs for rendering `pt.DataFrame`."""
    _load_saved_options()
    return _OPTIONS.to_polars_config()
