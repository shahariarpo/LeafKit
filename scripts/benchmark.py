"""Reproducible performance check for the numbers recorded in README.md.

Usage, from the repository root:

    .venv/bin/python scripts/benchmark.py

Generates its inputs in a temporary directory, so the repository stays small.
Expect a couple of minutes on a laptop; the 200 MB compression case dominates.
"""

from __future__ import annotations

import os
import platform
import tempfile
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import pikepdf

from leafkit import __version__
from leafkit.core.compress import CompressionPreset, compress
from leafkit.core.engine import merge, page_count
from leafkit.core.pagedoc import PagePlan
from leafkit.core.render import render_page_png

T = TypeVar("T")

LETTER = (612.0, 792.0)
COMPRESS_TARGET_BYTES = 200 * 1024 * 1024
COMPRESS_PIXELS = (3000, 2000)


def timed(action: Callable[[], T]) -> tuple[T, float]:
    started = time.perf_counter()
    result = action()
    return result, time.perf_counter() - started


def make_pdf(path: Path, pages: int) -> Path:
    with pikepdf.new() as pdf:
        for _ in range(pages):
            pdf.add_blank_page(page_size=LETTER)
        pdf.save(path)
    return path


def add_noise_page(pdf: pikepdf.Pdf) -> None:
    """Add one full-page photo-like image that compression cannot ignore."""
    width, height = COMPRESS_PIXELS
    raw = os.urandom(width * height * 3)
    image = pdf.make_stream(zlib.compress(raw, 1))
    image.Type = pikepdf.Name.XObject
    image.Subtype = pikepdf.Name.Image
    image.Width = width
    image.Height = height
    image.ColorSpace = pikepdf.Name.DeviceRGB
    image.BitsPerComponent = 8
    image.Filter = pikepdf.Name.FlateDecode
    page = pdf.add_blank_page(page_size=LETTER)
    page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=image))
    page.Contents = pdf.make_stream(b"q 612 0 0 792 0 0 cm /Im0 Do Q")


def make_large_pdf(path: Path, target_bytes: int) -> Path:
    with pikepdf.new() as pdf:
        while True:
            for _ in range(12):
                add_noise_page(pdf)
            pdf.save(path)
            if path.stat().st_size >= target_bytes:
                return path


def machine() -> str:
    cpu = "unknown CPU"
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        cpu = platform.processor() or cpu
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
    return (
        f"{platform.system()} {platform.release()} ({platform.machine()}), "
        f"{cpu}, {memory:.0f} GiB RAM, Python {platform.python_version()}, "
        f"LeafKit {__version__}"
    )


def main() -> int:
    print(f"LeafKit {__version__} benchmark")
    print(f"Machine: {machine()}")
    print()

    with tempfile.TemporaryDirectory(prefix="leafkit-bench-") as temp:
        work = Path(temp)

        big = make_pdf(work / "500-pages.pdf", 500)
        plan, open_seconds = timed(lambda: PagePlan.from_pdf(big))
        _, render_seconds = timed(lambda: render_page_png(big, 0, 180))

        sources = [make_pdf(work / f"part-{index:02d}.pdf", 25) for index in range(20)]
        merged_path = work / "merged.pdf"
        _, merge_seconds = timed(lambda: merge(sources, merged_path))
        merged_pages = page_count(merged_path)

        large = make_large_pdf(work / "large.pdf", COMPRESS_TARGET_BYTES)
        original_mb = large.stat().st_size / 1024**2
        result, compress_seconds = timed(
            lambda: compress(large, work / "large-compressed.pdf", CompressionPreset.BALANCED)
        )
        new_mb = result.new_size / 1024**2

        print(f"Open 500-page PDF (PagePlan.from_pdf): {open_seconds:8.2f} s")
        print(f"Render first thumbnail (180 px):       {render_seconds:8.2f} s")
        print(f"Merge 20 files / {merged_pages} pages:               {merge_seconds:8.2f} s")
        print(
            f"Compress {original_mb:6.1f} MB -> {new_mb:5.1f} MB (Balanced): "
            f"{compress_seconds:8.2f} s ({result.savings_percent:.0f}% saved)"
        )
        print()
        assert plan.page_count == 500

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
