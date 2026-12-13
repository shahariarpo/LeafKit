"""Tests for page rasterization and the thumbnail cache."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from leafkit.core import render
from leafkit.core.errors import CorruptPdfError, EncryptedPdfError, PageOutOfBoundsError
from leafkit.core.render import ThumbnailCache, render_page_png


def _png_size(data: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(data)).size


def test_renders_requested_width(mixed_size_pdf: Path) -> None:
    png = render_page_png(mixed_size_pdf, 0, 200)

    assert _png_size(png) == (200, 259)


def test_renders_landscape_page(mixed_size_pdf: Path) -> None:
    png = render_page_png(mixed_size_pdf, 1, 200)

    assert _png_size(png) == (200, 155)


def test_extra_rotation_swaps_dimensions(mixed_size_pdf: Path) -> None:
    png = render_page_png(mixed_size_pdf, 0, 200, rotation=90)

    assert _png_size(png) == (200, 155)


def test_rejects_out_of_bounds_page(mixed_size_pdf: Path) -> None:
    with pytest.raises(PageOutOfBoundsError):
        render_page_png(mixed_size_pdf, 3, 100)


def test_rejects_negative_page(mixed_size_pdf: Path) -> None:
    with pytest.raises(PageOutOfBoundsError):
        render_page_png(mixed_size_pdf, -1, 100)


def test_rejects_invalid_width(mixed_size_pdf: Path) -> None:
    with pytest.raises(ValueError):
        render_page_png(mixed_size_pdf, 0, 0)


def test_rejects_invalid_rotation(mixed_size_pdf: Path) -> None:
    with pytest.raises(ValueError):
        render_page_png(mixed_size_pdf, 0, 100, rotation=45)


def test_reports_encrypted(encrypted_pdf: Path) -> None:
    with pytest.raises(EncryptedPdfError):
        render_page_png(encrypted_pdf, 0, 100)


def test_reports_corrupt(corrupt_pdf: Path) -> None:
    with pytest.raises(CorruptPdfError):
        render_page_png(corrupt_pdf, 0, 100)


def test_cache_reuses_rendered_page(mixed_size_pdf: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake_render(path: Path, page: int, width: int, *, rotation: int = 0) -> bytes:
        calls.append(page)
        return b"png"

    monkeypatch.setattr(render, "render_page_png", fake_render)
    cache = ThumbnailCache(max_entries=4)

    cache.get_or_render(mixed_size_pdf, 0, 100)
    cache.get_or_render(mixed_size_pdf, 0, 100)

    assert calls == [0]
    assert len(cache) == 1


def test_cache_key_includes_width_and_rotation(
    mixed_size_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[int, int, int]] = []

    def fake_render(path: Path, page: int, width: int, *, rotation: int = 0) -> bytes:
        calls.append((page, width, rotation))
        return b"png"

    monkeypatch.setattr(render, "render_page_png", fake_render)
    cache = ThumbnailCache(max_entries=8)

    cache.get_or_render(mixed_size_pdf, 0, 100)
    cache.get_or_render(mixed_size_pdf, 0, 200)
    cache.get_or_render(mixed_size_pdf, 0, 100, rotation=90)

    assert len(calls) == 3


def test_cache_evicts_least_recently_used(
    mixed_size_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        render,
        "render_page_png",
        lambda path, page, width, *, rotation=0: f"png-{page}-{width}".encode(),
    )
    cache = ThumbnailCache(max_entries=2)

    cache.get_or_render(mixed_size_pdf, 0, 100)
    cache.get_or_render(mixed_size_pdf, 1, 100)
    cache.get_or_render(mixed_size_pdf, 2, 100)

    assert len(cache) == 2
    assert cache.key(mixed_size_pdf, 0, 100) not in cache


def test_cache_clear(mixed_size_pdf: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "render_page_png", lambda path, page, width, *, rotation=0: b"png")
    cache = ThumbnailCache()
    cache.get_or_render(mixed_size_pdf, 0, 100)

    cache.clear()

    assert len(cache) == 0
