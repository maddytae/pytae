"""Quote-aware string splitting shared by mutate() and the CLI parser."""

from __future__ import annotations

import difflib
from collections.abc import Sequence


def suggest_column(missing: str, available: Sequence[str]) -> str | None:
    """Return the closest matching column name from *available* for a likely typo, or None."""
    avail_list = list(available)
    if not avail_list:
        return None
    # 1. Exact case-insensitive match first (e.g. 'SPECIES' -> 'species')
    missing_low = missing.lower()
    for col in avail_list:
        if col.lower() == missing_low:
            return col
    # 2. Direct fuzzy match
    close = difflib.get_close_matches(missing, avail_list, n=1, cutoff=0.6)
    if close:
        return close[0]
    # 3. Case-insensitive fuzzy match (e.g. 'Body_Mass' -> 'body_mass_g')
    low_map: dict[str, str] = {}
    for col in avail_list:
        low_map.setdefault(col.lower(), col)
    close_low = difflib.get_close_matches(missing_low, list(low_map.keys()), n=1, cutoff=0.6)
    if close_low:
        return low_map[close_low[0]]
    return None


def format_column_hint(missing: str | Sequence[str], available: Sequence[str]) -> str:
    """Return a parenthesized '(did you mean ...?)' suffix for one or more missing columns, or ''."""
    if isinstance(missing, str):
        suggestion = suggest_column(missing, available)
        return f" (did you mean '{suggestion}'?)" if suggestion else ""
    hints: list[str] = []
    for col in missing:
        suggestion = suggest_column(col, available)
        if suggestion:
            hints.append(f"'{col}' -> '{suggestion}'")
    if not hints:
        return ""
    if len(hints) == 1:
        # Single missing column: keep concise phrasing
        _, sug = hints[0].split(" -> ", 1)
        return f" (did you mean {sug}?)"
    return f" (did you mean: {', '.join(hints)}?)"


class _ColRef(str):
    """Sentinel string indicating an unquoted identifier meant to be resolved as a column reference."""

    pass


def tokenize(raw: str, seps: str, *, keep_quotes: bool = False, track_brackets: bool = False) -> list[str]:
    """Split raw into segments at top-level occurrences of any character in `seps`,
    respecting quotes (a matched quote pair is never split inside) and, if
    track_brackets, (), [], {} nesting depth. keep_quotes controls whether the quote
    characters themselves are kept in each segment's text (needed by callers that
    re-scan a segment for a second, nested split) or dropped as they're consumed.
    Every segment is returned (including empty ones) with surrounding whitespace
    stripped -- callers filter/validate as needed.
    """
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    depth = 0
    escape_count = 0
    for ch in raw:
        if quote:
            if ch == quote and escape_count % 2 == 0:
                quote = None
                if keep_quotes:
                    buf.append(ch)
            else:
                buf.append(ch)
            if ch == "\\":
                escape_count += 1
            else:
                escape_count = 0
            continue
        if ch in "'\"":
            quote = ch
            escape_count = 0
            if keep_quotes:
                buf.append(ch)
        elif track_brackets and ch in "([{":
            depth += 1
            buf.append(ch)
        elif track_brackets and ch in ")]}":
            depth -= 1
            buf.append(ch)
        elif depth == 0 and ch in seps:
            segments.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    segments.append("".join(buf).strip())
    return segments


def _is_enclosed_pair(raw: str, open_ch: str, close_ch: str) -> bool:
    if len(raw) < 2 or raw[0] != open_ch or raw[-1] != close_ch:
        return False
    if open_ch == close_ch:
        escaped = False
        for idx in range(1, len(raw)):
            ch = raw[idx]
            if escaped:
                escaped = False
                continue
            if ch == "\\":
                escaped = True
                continue
            if ch == open_ch:
                return idx == len(raw) - 1
        return False
    depth = 0
    quote: str | None = None
    escaped = False
    for idx, ch in enumerate(raw):
        if quote is not None:
            if escaped:
                escaped = False
                continue
            if ch == "\\":
                escaped = True
                continue
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return idx == len(raw) - 1
    return False


def unquote_name(raw: str) -> str:
    raw = raw.strip()
    changed = True
    while changed and len(raw) >= 2:
        changed = False
        if raw[0] in "'\"`" and _is_enclosed_pair(raw, raw[0], raw[0]):
            raw = raw[1:-1].strip()
            changed = True
        elif raw[0] == "[" and _is_enclosed_pair(raw, "[", "]"):
            raw = raw[1:-1].strip()
            changed = True
    return raw
