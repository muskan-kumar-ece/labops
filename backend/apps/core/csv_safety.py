"""Shared CSV formula neutralization (CWE-1236) and UTF-8 CSV byte serializers."""

from __future__ import annotations

import csv
import io
from typing import Any

_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r", "\n")


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula triggers on exported CSV cells (CWE-1236)."""
    if value is None:
        return ""
    raw = str(value)
    if not raw:
        return ""
    stripped = raw.lstrip()
    if (
        raw[0] in _FORMULA_PREFIXES
        or stripped[:1] in _FORMULA_PREFIXES
        or any(line.lstrip()[:1] in _FORMULA_PREFIXES for line in raw.splitlines()[1:])
    ):
        return f"'{raw}"
    return raw


def render_csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    """Serialize sanitized UTF-8 CSV rows without unsafe spreadsheet formulas."""
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL)
    writer.writerow([sanitize_csv_cell(h) for h in headers])
    for row in rows:
        writer.writerow([sanitize_csv_cell(col) for col in row])
    return buf.getvalue().encode("utf-8")
