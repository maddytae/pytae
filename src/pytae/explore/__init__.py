"""Terminal-native interactive data explorer (`pytae -i`) package."""

from __future__ import annotations

import shutil

from .app import explore_dataframe
from .execution import (
    _complete_cmd_token,
    _load_or_eval_tab_rhs,
    _run_pipeline_cmd,
    _run_py_magic,
    _run_sql_magic,
)
from .formatting import (
    _format_cell_display,
    _format_cwd_compact,
)
from .themes import (
    _DEFAULT_HISTORY_LIMIT,
    _DEFAULT_THEME,
    _EXCEL_MAX_ROWS,
    _OUTPUT_TAB,
    _TAB_ACTIVE_STYLE,
    _load_cmd_history,
    _save_cmd_history,
    _Theme,
)
from .ui import (
    _format_help_overlay,
    _format_help_ribbon,
    _format_tab_bar,
    _format_tab_bar_ansi,
)

__all__ = [
    "_DEFAULT_HISTORY_LIMIT",
    "_DEFAULT_THEME",
    "_EXCEL_MAX_ROWS",
    "_OUTPUT_TAB",
    "_TAB_ACTIVE_STYLE",
    "_Theme",
    "_complete_cmd_token",
    "_format_cell_display",
    "_format_cwd_compact",
    "_format_help_overlay",
    "_format_help_ribbon",
    "_format_tab_bar",
    "_format_tab_bar_ansi",
    "_load_cmd_history",
    "_load_or_eval_tab_rhs",
    "_run_pipeline_cmd",
    "_run_py_magic",
    "_run_sql_magic",
    "_save_cmd_history",
    "explore_dataframe",
    "shutil",
]
