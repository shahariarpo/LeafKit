"""Page rasterization with PDFium and a small LRU cache.

Rendering returns PNG bytes instead of a ``QImage`` so this module stays
UI-free (AGENT.md section 3). The thumbnail view converts the PNG to a
``QPixmap`` on the GUI thread.

Rotation is applied on top of the page's own ``/Rotate``; PDFium already
accounts for the page's intrinsic rotation in ``get_size()``.
"""

from __future__ import annotations

import io
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium

from leafkit.core.errors import (
    CorruptPdfError,
    EncryptedPdfError,
    PageOutOfBoundsError,
)
from leafkit.core.fileio import check_input_file

VALID_ROTATIONS = (0, 90, 180, 270)

# PDFium is not thread-safe; serialize all document/render operations across
# background thumbnail loaders (Edit pages, Split, Merge).
_PDFIUM_LOCK = threading.Lock()


@dataclass(frozen=True)
class RenderKey:
    """Cache key: file, 0-based page, target width, and extra rotation."""

    path: str
    page: int
    width: int
    rotation: int


def render_page_png(
    path: Path,
    page_index: int,
    width: int,
    *,
    rotation: int = 0,
) -> bytes:
    """Render page ``page_index`` (0-based) to PNG bytes ``width`` pixels wide."""
    source = check_input_file(Path(path))
    if width < 1:
        raise ValueError("width must be at least 1 pixel")
    if rotation not in VALID_ROTATIONS:
        raise ValueError(f"rotation must be one of {VALID_ROTATIONS}, got {rotation}")

    with _PDFIUM_LOCK:
        document = _open_document(source)
        try:
            count = len(document)
            if page_index < 0 or page_index >= count:
                raise PageOutOfBoundsError(
                    f"Page {page_index + 1} is out of range: the document has {count} pages."
                )
            page = document[page_index]
            try:
                page_width, page_height = page.get_size()
                effective_width = page_height if rotation in (90, 270) else page_width
                if effective_width <= 0 or page_height <= 0:
                    raise CorruptPdfError(f"{source.name} has a page with no size.")
                try:
                    bitmap = page.render(scale=width / effective_width, rotation=rotation)
                except pdfium.PdfiumError as exc:
                    raise CorruptPdfError(
                        f"{source.name} could not render page {page_index + 1}."
                    ) from exc
                try:
                    # Copy pixel data out of PDFium's buffer before closing bitmap/page/document.
                    image = bitmap.to_pil().copy()
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            document.close()

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _open_document(path: Path) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        try:
            with pikepdf.open(path):
                pass
        except pikepdf.PasswordError as password_error:
            raise EncryptedPdfError(
                f"{path.name} is password-protected. LeafKit cannot open encrypted PDFs yet."
            ) from password_error
        except pikepdf.PdfError:
            pass
        raise CorruptPdfError(
            f"{path.name} is not a readable PDF. It may be damaged or not a PDF at all."
        ) from exc


class ThumbnailCache:
    """LRU cache of rendered PNG bytes, keyed by file/page/width/rotation."""

    def __init__(self, max_entries: int = 160) -> None:
        self._max_entries = max(1, max_entries)
        self._entries: OrderedDict[RenderKey, bytes] = OrderedDict()

    def key(self, path: Path, page_index: int, width: int, rotation: int = 0) -> RenderKey:
        return RenderKey(
            path=str(Path(path).resolve()),
            page=page_index,
            width=width,
            rotation=rotation,
        )

    def get_or_render(
        self,
        path: Path,
        page_index: int,
        width: int,
        *,
        rotation: int = 0,
    ) -> bytes:
        key = self.key(path, page_index, width, rotation)
        cached = self._entries.get(key)
        if cached is not None:
            self._entries.move_to_end(key)
            return cached
        data = render_page_png(path, page_index, width, rotation=rotation)
        self.put(key, data)
        return data

    def put(self, key: RenderKey, data: bytes) -> None:
        if key in self._entries:
            del self._entries[key]
        self._entries[key] = data
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: object) -> bool:
        return key in self._entries
