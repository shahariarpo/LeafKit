"""Typed exceptions raised by the core.

The UI layer turns these into plain-language messages; callers should never
need to inspect ``pikepdf`` exceptions directly.
"""

from __future__ import annotations

from collections.abc import Sequence


class LeafKitError(Exception):
    """Base class for every error raised by LeafKit's core."""


class OperationCancelled(LeafKitError):
    """A long-running operation stopped because the user cancelled it."""


class InputFileError(LeafKitError):
    """An input path is missing, is not a file, or cannot be read."""


class PdfError(LeafKitError):
    """Base class for problems while reading or writing a PDF."""


class EncryptedPdfError(PdfError):
    """The PDF is password-protected and cannot be opened without a password."""


class CorruptPdfError(PdfError):
    """The file is not a PDF or is too damaged to read."""


class PageSelectionError(LeafKitError):
    """A page selection (range, number, or order) is invalid."""


class InvalidPageRangeError(PageSelectionError):
    """A page range string could not be parsed."""


class PageOutOfBoundsError(PageSelectionError):
    """A page number is outside the document."""


class InvalidRotationError(PageSelectionError):
    """A rotation angle is not 90, 180, or 270 degrees."""


class OutputError(LeafKitError):
    """Base class for problems with the output location."""


class OutputExistsError(OutputError):
    """The output path already exists and overwriting was not requested."""


class CommitRollbackError(OutputError):
    """A multi-file commit failed, and restoring or cleaning up also failed."""

    def __init__(
        self,
        commit_error: BaseException | None,
        rollback_errors: Sequence[BaseException],
    ) -> None:
        messages = []
        if commit_error is not None:
            messages.append(f"Could not write all outputs: {commit_error}")
        if rollback_errors:
            details = "; ".join(str(error) for error in rollback_errors)
            messages.append(f"Cleanup also failed: {details}")
        super().__init__(" ".join(messages) or "Output cleanup failed.")
        self.commit_error = commit_error
        self.rollback_errors = tuple(rollback_errors)


class SameFileError(OutputError):
    """The output path refers to the same file as an input path."""


class ImageInputError(LeafKitError):
    """The image batch cannot be started or no image could be converted."""


class CorruptImageError(ImageInputError):
    """An input is not a readable image."""


class ImageOptionError(ImageInputError):
    """An image conversion option is invalid."""
