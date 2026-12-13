"""In-memory page arrangement used by the editor.

The UI lets users rotate, delete, and reorder pages before anything is written
to disk. A :class:`PagePlan` is an immutable description of the output: which
source page goes where, plus an extra rotation per page. Every edit returns a
new plan, which makes undo/redo a matter of keeping the old tuple.

Saving copies the source pages into a fresh document, so the input file is
never modified. All page numbers inside this module are 0-based positions in
the plan; the user-facing 1-based numbers live in the UI and error messages.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

import pikepdf

from leafkit.core.engine import open_pdf, page_count
from leafkit.core.errors import (
    InvalidRotationError,
    PageOutOfBoundsError,
    PageSelectionError,
)
from leafkit.core.fileio import atomic_write, check_input_file, ensure_distinct

VALID_ROTATIONS = (0, 90, 180, 270)


@dataclass(frozen=True)
class PageEntry:
    """One output page: a source page index plus an extra rotation."""

    page: int
    rotation: int = 0

    def __post_init__(self) -> None:
        if self.page < 0:
            raise PageOutOfBoundsError(f"Page {self.page + 1} is out of range.")
        if self.rotation not in VALID_ROTATIONS:
            raise InvalidRotationError(
                f"Rotation must be one of {VALID_ROTATIONS}, got {self.rotation}."
            )


@dataclass(frozen=True)
class PagePlan:
    """Ordered output pages, all taken from ``source``."""

    source: Path
    entries: tuple[PageEntry, ...]

    # -- construction --------------------------------------------------

    @classmethod
    def from_pdf(cls, path: Path) -> PagePlan:
        """Read ``path`` and lay its pages out in the original order."""
        source = check_input_file(Path(path))
        total = page_count(source)
        return cls(source=source, entries=tuple(PageEntry(page) for page in range(total)))

    # -- inspection ----------------------------------------------------

    def __len__(self) -> int:
        return len(self.entries)

    @property
    def page_count(self) -> int:
        return len(self.entries)

    @property
    def is_identity(self) -> bool:
        """True if this plan describes the source document unchanged."""
        return self.entries == tuple(PageEntry(page) for page in range(len(self.entries)))

    def rotation_for(self, row: int) -> int:
        """Extra rotation applied to the page currently at ``row``."""
        self._check_row(row)
        return self.entries[row].rotation

    # -- edits ---------------------------------------------------------

    def rotated(self, rows: Iterable[int], delta: int) -> PagePlan:
        """Add ``delta`` degrees to the given rows (negative turns left)."""
        if delta % 90 != 0:
            raise InvalidRotationError(f"Rotation must be a multiple of 90, got {delta}.")
        selected = self._validated_rows(rows)
        if delta % 360 == 0 or not selected:
            return self
        entries = list(self.entries)
        for row in selected:
            entry = entries[row]
            entries[row] = replace(entry, rotation=(entry.rotation + delta) % 360)
        return replace(self, entries=tuple(entries))

    def without(self, rows: Iterable[int]) -> PagePlan:
        """Remove the given rows, keeping at least one page."""
        selected = self._validated_rows(rows)
        if not selected:
            return self
        if len(selected) == len(self.entries):
            raise PageSelectionError("Cannot delete every page: a PDF needs at least one page.")
        drop = set(selected)
        return replace(
            self,
            entries=tuple(entry for row, entry in enumerate(self.entries) if row not in drop),
        )

    def moved(self, rows: Iterable[int], target: int) -> PagePlan:
        """Move the given rows so they are inserted before ``target``.

        ``target`` is an insertion index in the current layout: 0 puts the pages
        first, ``len(self.entries)`` puts them last.
        """
        selected = self._validated_rows(rows)
        if not selected:
            return self
        if target < 0 or target > len(self.entries):
            raise PageOutOfBoundsError(
                f"Drop position {target} is out of range: "
                f"the document has {len(self.entries)} pages."
            )
        moving = [self.entries[row] for row in selected]
        moving_rows = set(selected)
        remaining = [entry for row, entry in enumerate(self.entries) if row not in moving_rows]
        insert_at = target - sum(1 for row in selected if row < target)
        insert_at = max(0, min(insert_at, len(remaining)))
        entries = tuple(remaining[:insert_at] + moving + remaining[insert_at:])
        if entries == self.entries:
            return self
        return replace(self, entries=entries)

    # -- output --------------------------------------------------------

    def save(self, output: Path, *, overwrite: bool = False) -> Path:
        """Write the planned pages to ``output``; ``source`` is untouched."""
        if not self.entries:
            raise PageSelectionError("Cannot save a document with no pages.")
        output = Path(output)
        ensure_distinct(self.source, output)

        with open_pdf(self.source) as source_pdf, pikepdf.new() as destination:
            for entry in self.entries:
                destination.pages.append(source_pdf.pages[entry.page])
                _set_extra_rotation(destination.pages[-1], entry.rotation)
            atomic_write(
                output,
                lambda temp_path: destination.save(temp_path),
                overwrite=overwrite,
            )
        return output

    def _validated_rows(self, rows: Iterable[int]) -> list[int]:
        selected = sorted({int(row) for row in rows})
        for row in selected:
            self._check_row(row)
        return selected

    def _check_row(self, row: int) -> None:
        if row < 0 or row >= len(self.entries):
            raise PageOutOfBoundsError(
                f"Page {row + 1} is out of range: the document has {len(self.entries)} pages."
            )


def _set_extra_rotation(page: pikepdf.Page, extra: int) -> None:
    """Set ``page``'s /Rotate to its intrinsic angle plus ``extra``."""
    intrinsic = int(page.get("/Rotate", 0))
    total = (intrinsic + extra) % 360
    if total == 0:
        if "/Rotate" in page.obj:
            del page.obj["/Rotate"]
    else:
        page.obj.Rotate = total
