"""One shared fixed-width table formatter for CLI and report output.

Both the threshold-proposal report (this plan) and the screener report (plan
02-06) render the same kind of pandas-free fixed-width table. Keeping a single
:func:`format_table` in one place removes the class of column-padding bugs that
pure string concatenation invites (RESEARCH "Don't Hand-Roll"), and lets a test
pin the alignment once for every caller.
"""

from __future__ import annotations

__all__ = ["format_table"]

_VALID_ALIGNS = {"l", "r", "c"}


def _pad(cell: object, width: int, align: str) -> str:
    text = str(cell)
    if align == "r":
        return text.rjust(width)
    if align == "c":
        return text.center(width)
    return text.ljust(width)


def format_table(
    headers: list[str],
    rows: list[list[str]],
    aligns: list[str] | None = None,
) -> str:
    """Render ``rows`` as a fixed-width table under ``headers``.

    Column widths are the maximum of the header and every cell (ragged cell
    lengths are padded, never truncated). ``aligns`` is one of ``"l"``, ``"r"``,
    ``"c"`` per column and defaults to left-aligned. Every row must have exactly
    ``len(headers)`` cells — a mismatch raises rather than silently shifting
    columns, because a misaligned report is worse than a loud error.
    """
    column_count = len(headers)
    if aligns is None:
        aligns = ["l"] * column_count
    if len(aligns) != column_count:
        raise ValueError(f"aligns has {len(aligns)} entries for {column_count} columns")
    for align in aligns:
        if align not in _VALID_ALIGNS:
            raise ValueError(f"unknown alignment {align!r}; expected one of l/r/c")

    widths = [len(header) for header in headers]
    for row in rows:
        if len(row) != column_count:
            raise ValueError(f"row has {len(row)} cells, expected {column_count}: {row!r}")
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(str(cell)))

    lines = [
        "  ".join(
            _pad(header, widths[index], aligns[index]) for index, header in enumerate(headers)
        ),
        "  ".join("-" * width for width in widths),
    ]
    for row in rows:
        lines.append(
            "  ".join(_pad(cell, widths[index], aligns[index]) for index, cell in enumerate(row))
        )
    return "\n".join(lines)
