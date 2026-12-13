"""Parsing and validation of page-range strings.

The syntax is 1-based and inclusive, matching what a user types into the split
dialog: ``1-3, 5, 8-end``. ``end`` always means the last page of the document.
"""

from __future__ import annotations

from dataclasses import dataclass

from leafkit.core.errors import InvalidPageRangeError, PageOutOfBoundsError


@dataclass(frozen=True)
class PageRange:
    """An inclusive, 1-based range of pages."""

    start: int
    stop: int

    def __post_init__(self) -> None:
        if self.start < 1:
            raise InvalidPageRangeError(f"Pages are numbered from 1, got {self.start}.")
        if self.stop < self.start:
            raise InvalidPageRangeError(f"Reversed page range {self.start}-{self.stop}.")

    @property
    def label(self) -> str:
        """Short human-readable form, e.g. ``3`` or ``3-7``."""
        return str(self.start) if self.start == self.stop else f"{self.start}-{self.stop}"

    def page_numbers(self) -> range:
        """Return the 1-based page numbers in this range."""
        return range(self.start, self.stop + 1)


def parse_page_ranges(spec: str, page_count: int) -> list[PageRange]:
    """Parse ``spec`` into ranges, validating against a document of ``page_count`` pages."""
    if page_count < 1:
        raise InvalidPageRangeError("The document has no pages.")

    text = spec.strip()
    if not text:
        raise InvalidPageRangeError("Enter at least one page or range, e.g. 1-3, 5, 8-end.")

    ranges: list[PageRange] = []
    for chunk in text.split(","):
        token = chunk.strip()
        if not token:
            raise InvalidPageRangeError(f"Empty range in {spec!r}.")
        ranges.append(_parse_token(token, page_count))
    return ranges


def _parse_token(token: str, page_count: int) -> PageRange:
    if "-" in token:
        left, _, right = token.partition("-")
        left = left.strip()
        right = right.strip()
        if not left.isdigit():
            raise InvalidPageRangeError(f"Invalid range {token!r}: missing start page.")
        start = int(left)
        if right.lower() == "end":
            stop = page_count
        elif right.isdigit():
            stop = int(right)
        else:
            raise InvalidPageRangeError(f"Invalid range {token!r}: missing end page.")
    elif token.isdigit():
        start = stop = int(token)
    else:
        raise InvalidPageRangeError(f"Invalid page or range {token!r}.")

    if start < 1 or stop < 1:
        raise InvalidPageRangeError(f"Pages are numbered from 1, got {token!r}.")
    if stop < start:
        raise InvalidPageRangeError(f"Reversed page range {token!r}.")
    if stop > page_count:
        raise PageOutOfBoundsError(
            f"Page {stop} is out of range: the document has {page_count} pages."
        )
    return PageRange(start=start, stop=stop)
