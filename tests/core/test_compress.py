"""Tests for compression presets and the no-savings guard."""

from __future__ import annotations

import io
import random
from collections.abc import Callable
from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from leafkit.core.compress import CompressionPreset, compress
from leafkit.core.errors import (
    CorruptPdfError,
    EncryptedPdfError,
    OutputExistsError,
    SameFileError,
)

PRESETS = list(CompressionPreset)


def _first_image(path: Path) -> dict[str, object]:
    with pikepdf.open(path) as pdf:
        stream = next(iter(pdf.pages[0].get_images().values()))
        return {
            "filter": str(stream.get("/Filter")),
            "width": int(stream.Width),
            "height": int(stream.Height),
        }


@pytest.mark.parametrize("preset", PRESETS)
def test_each_preset_shrinks_image_heavy_pdf(
    preset: CompressionPreset,
    image_heavy_pdf: Path,
    tmp_path: Path,
    digest: Callable[[Path], str],
    render_page: Callable[..., Image.Image],
) -> None:
    before = digest(image_heavy_pdf)

    result = compress(image_heavy_pdf, tmp_path / f"{preset.value}.pdf", preset)

    assert result.had_savings
    assert result.new_size < result.original_size
    assert result.kept_original is False
    assert result.savings_percent > 0
    assert digest(image_heavy_pdf) == before
    assert render_page(result.output).size[0] > 0
    assert _first_image(result.output)["filter"] == "/DCTDecode"


def test_strong_compresses_more_than_light(image_heavy_pdf: Path, tmp_path: Path) -> None:
    light = compress(image_heavy_pdf, tmp_path / "light.pdf", CompressionPreset.LIGHT)
    strong = compress(image_heavy_pdf, tmp_path / "strong.pdf", CompressionPreset.STRONG)

    assert strong.new_size < light.new_size


def test_strong_downsamples_to_preset_dpi(image_heavy_pdf: Path, tmp_path: Path) -> None:
    result = compress(image_heavy_pdf, tmp_path / "strong.pdf", CompressionPreset.STRONG)

    image = _first_image(result.output)
    # 1200 px over 3 inches (400 dpi) capped at 120 dpi -> 360 px.
    assert image["width"] == 360
    assert image["height"] == 360


def _rectangular_image_pdf(path: Path, size: tuple[int, int], page_size: tuple[int, int]) -> Path:
    """Build a one-page PDF with a non-square image filling the page."""
    rng = random.Random(11)
    image = Image.frombytes("RGB", size, rng.randbytes(size[0] * size[1] * 3))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=95)

    pdf = pikepdf.new()
    stream = pdf.make_stream(buffer.getvalue())
    stream.write(buffer.getvalue(), filter=pikepdf.Name("/DCTDecode"))
    stream.Type = pikepdf.Name("/XObject")
    stream.Subtype = pikepdf.Name("/Image")
    stream.Width, stream.Height = size
    stream.ColorSpace = pikepdf.Name("/DeviceRGB")
    stream.BitsPerComponent = 8
    page = pdf.add_blank_page(page_size=page_size)
    page.Resources = pikepdf.Dictionary({"/XObject": pikepdf.Dictionary({"/Im0": stream})})
    page.Contents = pdf.make_stream(
        f"q {page_size[0]} 0 0 {page_size[1]} 0 0 cm /Im0 Do Q".encode()
    )
    pdf.save(path)
    return path


def test_downsampling_keeps_both_axes_at_or_above_target(tmp_path: Path) -> None:
    # 1200x600 px over a 3x3 inch page: 400 dpi horizontally, 200 vertically.
    source = _rectangular_image_pdf(tmp_path / "wide.pdf", (1200, 600), (216, 216))

    result = compress(source, tmp_path / "strong.pdf", CompressionPreset.STRONG)

    image = _first_image(result.output)
    # Scale by the lower axis (200), so the vertical result stays at 120 dpi
    # instead of being pushed down to 60 dpi.
    assert image["width"] == 720
    assert image["height"] == 360


def test_text_only_pdf_is_never_grown(
    multipage_pdf: Path,
    tmp_path: Path,
    digest: Callable[[Path], str],
    render_page: Callable[..., Image.Image],
) -> None:
    before = digest(multipage_pdf)

    result = compress(multipage_pdf, tmp_path / "text.pdf")

    assert result.new_size <= result.original_size
    assert digest(multipage_pdf) == before
    assert render_page(result.output).size[0] > 0


def test_already_compressed_pdf_is_never_grown(
    already_compressed_pdf: Path,
    tmp_path: Path,
    render_page: Callable[..., Image.Image],
) -> None:
    result = compress(already_compressed_pdf, tmp_path / "recompressed.pdf")

    assert result.new_size <= result.original_size
    assert render_page(result.output).size[0] > 0


def test_tiny_images_are_left_alone(tiny_image_pdf: Path, tmp_path: Path) -> None:
    before = _first_image(tiny_image_pdf)

    result = compress(tiny_image_pdf, tmp_path / "tiny.pdf")

    assert _first_image(result.output) == before


def test_no_savings_copies_original_bytes(
    multipage_pdf: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def bloated_save(self: pikepdf.Pdf, path: Path, *args: object, **kwargs: object) -> None:
        Path(path).write_bytes(b"larger than the input" * 1000)

    monkeypatch.setattr(pikepdf.Pdf, "save", bloated_save)
    output = tmp_path / "guarded.pdf"

    result = compress(multipage_pdf, output)

    assert result.kept_original is True
    assert result.new_size == result.original_size
    assert result.savings_bytes == 0
    assert result.savings_percent == 0.0
    assert output.read_bytes() == multipage_pdf.read_bytes()


def test_result_reports_sizes_and_preset(image_heavy_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "balanced.pdf"

    result = compress(image_heavy_pdf, output, CompressionPreset.BALANCED)

    assert result.output == output
    assert result.preset is CompressionPreset.BALANCED
    assert result.original_size == image_heavy_pdf.stat().st_size
    assert result.new_size == output.stat().st_size
    assert result.savings_percent == pytest.approx(
        round(100.0 * result.savings_bytes / result.original_size, 1)
    )


def test_compress_refuses_existing_output(image_heavy_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "exists.pdf"
    output.write_bytes(b"keep")

    with pytest.raises(OutputExistsError):
        compress(image_heavy_pdf, output)

    assert output.read_bytes() == b"keep"


def test_compress_can_overwrite(image_heavy_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "exists.pdf"
    output.write_bytes(b"old")

    result = compress(image_heavy_pdf, output, overwrite=True)

    assert result.new_size < result.original_size
    assert output.stat().st_size == result.new_size


def test_compress_refuses_to_write_over_input(image_heavy_pdf: Path) -> None:
    with pytest.raises(SameFileError):
        compress(image_heavy_pdf, image_heavy_pdf)


def test_compress_reports_encrypted(encrypted_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(EncryptedPdfError):
        compress(encrypted_pdf, tmp_path / "out.pdf")


def test_compress_reports_corrupt(corrupt_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(CorruptPdfError):
        compress(corrupt_pdf, tmp_path / "out.pdf")


def test_compress_rejects_unknown_preset(multipage_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        compress(multipage_pdf, tmp_path / "out.pdf", "balanced")  # type: ignore[arg-type]
