"""Tests for the page-range parser."""

from __future__ import annotations

import pytest

from leafkit.core.errors import InvalidPageRangeError, PageOutOfBoundsError
from leafkit.core.ranges import PageRange, parse_page_ranges


@pytest.mark.parametrize(
    ("spec", "count", "expected"),
    [
        ("1", 5, [(1, 1)]),
        ("3", 5, [(3, 3)]),
        ("1-3", 5, [(1, 3)]),
        ("1-3, 5, 8-end", 10, [(1, 3), (5, 5), (8, 10)]),
        ("  2 , 4-4 ", 4, [(2, 2), (4, 4)]),
        ("3-end", 3, [(3, 3)]),
        ("2-END", 4, [(2, 4)]),
        ("1-end", 7, [(1, 7)]),
    ],
)
def test_parses_valid_specs(spec: str, count: int, expected: list[tuple[int, int]]) -> None:
    parsed = parse_page_ranges(spec, count)
    assert [(page_range.start, page_range.stop) for page_range in parsed] == expected


@pytest.mark.parametrize(
    "spec",
    [
        "",
        "   ",
        "1,",
        ",1",
        "1,,2",
        "0",
        "0-2",
        "3-1",
        "1.5",
        "abc",
        "1-",
        "-2",
        "1-2-3",
        "end",
        "1-end-end",
        "1-end-1",
        "1 - ",
    ],
)
def test_rejects_invalid_specs(spec: str) -> None:
    with pytest.raises(InvalidPageRangeError):
        parse_page_ranges(spec, 5)


@pytest.mark.parametrize("spec", ["6", "4-6"])
def test_rejects_out_of_bounds_pages(spec: str) -> None:
    with pytest.raises(PageOutOfBoundsError):
        parse_page_ranges(spec, 5)


def test_out_of_bounds_is_more_specific_error() -> None:
    with pytest.raises(PageOutOfBoundsError):
        parse_page_ranges("4-6", 5)


def test_rejects_document_without_pages() -> None:
    with pytest.raises(InvalidPageRangeError):
        parse_page_ranges("1", 0)


def test_page_range_label() -> None:
    assert PageRange(3, 3).label == "3"
    assert PageRange(3, 7).label == "3-7"


def test_page_range_page_numbers_are_one_based() -> None:
    assert list(PageRange(2, 4).page_numbers()) == [2, 3, 4]


def test_page_range_rejects_zero_and_reversed() -> None:
    with pytest.raises(InvalidPageRangeError):
        PageRange(0, 2)
    with pytest.raises(InvalidPageRangeError):
        PageRange(4, 2)
