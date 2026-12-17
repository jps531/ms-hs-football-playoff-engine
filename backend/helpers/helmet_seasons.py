"""A helmet design's seasons as spans: the seasons it was worn (``years_worn``, or ``year_first_worn`` to
``year_last_worn``) and the seasons it was the school's default (``primary_years``).

A span is ``{"start": 2009, "end": 2013}``; ``end`` None means still worn, and only the last span may be open.
Spans are kept sorted and apart (``2009–2013, 2022–2026``). The SQL side is ``helmet_covers_season`` and
``helmet_primary_in_season`` (init.sql).
"""

from __future__ import annotations

from typing import Any

Span = dict[str, int | None]
_OPEN = 10**6  # an open end, for arithmetic


def _pairs(spans: list[Any] | None) -> list[tuple[int, int]]:
    """*spans* (dicts or models with start/end) as sorted ``(start, end)`` pairs, an open end as _OPEN."""
    out = []
    for s in spans or []:
        start, end = (s["start"], s["end"]) if isinstance(s, dict) else (s.start, s.end)
        out.append((int(start), _OPEN if end is None else int(end)))
    return sorted(out)


def _spans(pairs: list[tuple[int, int]]) -> list[Span]:
    """Pairs back to spans, merging those that touch or overlap."""
    merged: list[list[int]] = []
    for start, end in sorted(pairs):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [{"start": s, "end": None if e >= _OPEN else e} for s, e in merged]


def span_problem(spans: list[Any] | None) -> str:
    """Why *spans* aren't usable as written ("" when they are): a span ending before it starts, spans out of
    order or overlapping, or an open span that isn't the last."""
    pairs = [
        (int(s["start"] if isinstance(s, dict) else s.start), s["end"] if isinstance(s, dict) else s.end)
        for s in spans or []
    ]
    for i, (start, end) in enumerate(pairs):
        if end is not None and end < start:
            return f"{start}–{end} ends before it starts"
        if end is None and i != len(pairs) - 1:
            return "Only the last span can be open (still worn)"
        if i and (pairs[i - 1][1] is None or pairs[i - 1][1] >= start):
            return "Spans must be in order and apart"
    return ""


def worn_spans(year_first_worn: int, year_last_worn: int | None, years_worn: list[Any] | None) -> list[Span]:
    """The seasons a design was worn: its spans when it has them, else its first to last season."""
    if years_worn:
        return _spans(_pairs(years_worn))
    return [{"start": year_first_worn, "end": year_last_worn}]


def within(inner: list[Any] | None, outer: list[Any] | None) -> bool:
    """Whether every season of *inner* is a season of *outer*."""
    out = _pairs(outer)
    return all(any(s >= a and e <= b for a, b in out) for s, e in _pairs(inner))


def subtract(spans: list[Any] | None, taken: list[Any] | None) -> list[Span] | None:
    """*spans* without the seasons in *taken*; None when nothing is left."""
    left = _pairs(spans)
    for ts, te in _pairs(taken):
        cut = []
        for s, e in left:
            if te < s or ts > e:
                cut.append((s, e))
                continue
            if s < ts:
                cut.append((s, ts - 1))
            if e > te:
                cut.append((te + 1, e))
        left = cut
    return _spans(left) or None


def overlaps(a: list[Any] | None, b: list[Any] | None) -> bool:
    """Whether *a* and *b* share a season."""
    return any(s <= f and t <= e for s, e in _pairs(a) for t, f in _pairs(b))


def bounds(spans: list[Any]) -> tuple[int, int | None]:
    """The first season of *spans* and its last (None when still worn): year_first_worn and year_last_worn."""
    pairs = _pairs(spans)
    return pairs[0][0], None if pairs[-1][1] >= _OPEN else pairs[-1][1]


def label(spans: list[Any] | None) -> str:
    """'2009–2013, 2022–' as people write it; a one-season span is its year."""
    return ", ".join(
        str(s["start"]) if s["end"] == s["start"] else f"{s['start']}–{'' if s['end'] is None else s['end']}"
        for s in _spans(_pairs(spans))
    )
