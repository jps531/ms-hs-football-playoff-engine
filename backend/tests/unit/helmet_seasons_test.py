"""Unit tests for a helmet design's seasons as spans (backend.helpers.helmet_seasons)."""

from backend.api.models.requests import YearsWornRangeInput
from backend.helpers import helmet_seasons as hs


def S(*pairs):
    return [{"start": a, "end": b} for a, b in pairs]


def test_problems_with_spans_as_written():
    assert hs.span_problem(S((2009, 2013), (2022, None))) == ""
    assert hs.span_problem(None) == ""
    assert hs.span_problem(S((2013, 2009))) == "2013–2009 ends before it starts"
    assert hs.span_problem(S((2022, None), (2024, 2025))) == "Only the last span can be open (still worn)"
    assert hs.span_problem(S((2009, 2015), (2012, 2016))) == "Spans must be in order and apart"
    assert hs.span_problem(S((2022, 2024), (2009, 2013))) == "Spans must be in order and apart"
    assert hs.span_problem([YearsWornRangeInput(start=2009, end=2013)]) == ""


def test_seasons_worn_are_the_spans_else_first_to_last():
    assert hs.worn_spans(2009, 2026, S((2009, 2013), (2022, 2026))) == S((2009, 2013), (2022, 2026))
    assert hs.worn_spans(2025, None, None) == S((2025, None))
    assert hs.worn_spans(2009, 2015, S((2009, 2010), (2011, 2015))) == S((2009, 2015))  # touching spans join


def test_within_subtract_and_overlaps():
    worn = S((2009, 2013), (2022, None))
    assert hs.within(S((2010, 2010), (2024, 2024)), worn)
    assert hs.within(S((2030, None)), worn)
    assert not hs.within(S((2015, 2015)), worn)
    assert not hs.within(S((2012, 2014)), worn)
    assert hs.within(None, worn)
    assert hs.subtract(S((2025, None)), S((2026, None))) == S((2025, 2025))
    assert hs.subtract(S((2009, 2026)), S((2010, 2010), (2024, 2024))) == S((2009, 2009), (2011, 2023), (2025, 2026))
    assert hs.subtract(S((2010, 2010)), S((2009, 2013))) is None
    assert hs.subtract(S((2010, 2012)), []) == S((2010, 2012))
    assert hs.overlaps(S((2025, None)), S((2026, 2026)))
    assert not hs.overlaps(S((2022, 2024)), S((2025, None)))


def test_bounds_and_labels():
    assert hs.bounds(S((2009, 2013), (2022, None))) == (2009, None)
    assert hs.bounds([YearsWornRangeInput(start=2009, end=2013)]) == (2009, 2013)
    assert hs.label(S((2009, 2013), (2022, None), (2030, 2030))) == "2009–2013, 2022–"
    assert hs.label(S((2010, 2010), (2024, 2024))) == "2010, 2024"
