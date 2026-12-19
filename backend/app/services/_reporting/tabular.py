from __future__ import annotations

import csv
import re
import unicodedata
from datetime import date, datetime
from io import BytesIO

from app.services.report_export_limits import (
    MAX_SYNC_EXPORT_BYTES,
    enforce_sync_export_byte_limit,
    enforce_sync_export_row_limit,
)

_CSV_FORMULA_TRIGGERS = ("=", "+", "-", "@")
_CSV_LEADING_RISK_CHARS = ("=", "+", "-", "@", "\t", "\r", "\n", "\x0b", "\x0c")
_CSV_NEWLINE_SPLIT_RE = re.compile(r"(\r\n|\r|\n|\x0b|\x0c|\x85|\u2028|\u2029)")
_CSV_INVISIBLE_FORMAT_CHARS = frozenset(("\ufeff", "\u200b", "\u200c", "\u200d", "\u2060"))


def _is_ignorable_csv_prefix_char(ch: str) -> bool:
    return (
        ch.isspace()
        or ord(ch) < 0x20
        or ch in _CSV_INVISIBLE_FORMAT_CHARS
        or unicodedata.category(ch) in {"Cc", "Cf"}
    )


def _lstrip_csv_ignorable(value: str) -> str:
    index = 0
    length = len(value)
    while index < length and _is_ignorable_csv_prefix_char(value[index]):
        index += 1
    return value[index:]


def _format_export_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _sanitize_csv_cell(value: str) -> str:
    """
    Prevent CSV formula injection by neutralizing risky leading characters
    (including after leading Unicode whitespace, C0 control chars, and
    invisible format characters) and multiline formula triggers across
    ASCII, VT/FF, and Unicode line breaks.
    """
    if not value:
        return value

    if _CSV_NEWLINE_SPLIT_RE.search(value):
        parts = _CSV_NEWLINE_SPLIT_RE.split(value)
        for index in range(2, len(parts), 2):
            segment = parts[index]
            stripped_segment = _lstrip_csv_ignorable(segment)
            if stripped_segment and stripped_segment[0] in _CSV_FORMULA_TRIGGERS:
                parts[index] = f"'{segment}"
        value = "".join(parts)

    stripped = _lstrip_csv_ignorable(value)
    if (
        value[0] in _CSV_LEADING_RISK_CHARS
        or ord(value[0]) < 0x20
        or (stripped and stripped[0] in _CSV_FORMULA_TRIGGERS)
    ):
        return f"'{value}"
    return value


def generate_tabular_csv(headers: list[str], rows: list[list[object]]) -> bytes:
    enforce_sync_export_row_limit(len(rows))
    buffer = BytesIO()

    class _Writer:
        def write(self, chunk: str) -> int:
            encoded = chunk.encode("utf-8")
            enforce_sync_export_byte_limit(buffer.tell() + len(encoded), maximum=MAX_SYNC_EXPORT_BYTES)
            buffer.write(encoded)
            return len(chunk)

    writer = csv.writer(_Writer())
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_sanitize_csv_cell(_format_export_value(cell)) for cell in row])

    return buffer.getvalue()
