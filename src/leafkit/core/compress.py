"""PDF compression with quality presets.

Strategy:

1. Drop resources no page refers to, recompress Flate streams, and write
   object streams (the cheap baseline win, especially on saver-generated PDFs).
2. Downsample images that are stored at a higher resolution than the preset
   needs, and re-encode them as JPEG. Images that are already small, already
   efficient, or use unsupported encodings are left alone. Effective DPI is
   estimated from the page box, not from each image's placement matrix; this
   is conservative (a small placed image may be missed) but never scales an
   axis below the preset target. pikepdf 10.18.4 has no placement-rectangle
   API, so true placement geometry is deferred rather than guessed.
3. If the result is not smaller than the input, the original bytes are copied
   to the output instead ("no savings") so the user never gets a worse file.

Ghostscript is intentionally not bundled: it is AGPL-licensed, which conflicts
with shipping a closed app, and adds packaging complexity on Windows. It can
be revisited later as an optional external tool.
"""

from __future__ import annotations

import io
import shutil
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pikepdf
from PIL import Image

from leafkit.core.engine import open_pdf
from leafkit.core.errors import CorruptPdfError
from leafkit.core.fileio import (
    atomic_write,
    check_input_file,
    ensure_distinct,
    ensure_output_available,
)
from leafkit.core.progress import (
    CancelCheck,
    ProgressCallback,
    check_cancelled,
    report,
)

#: Ignore tiny images (icons, logos, thumbnails); resampling them wastes time
#: and usually makes the document bigger.
MIN_IMAGE_PIXELS = 40_000
MIN_IMAGE_BYTES = 8_192

#: Only these filters are decoded; everything else (JPX, CCITT, JBIG2, masks)
#: is passed through untouched.
_SUPPORTED_FILTERS = frozenset({"/FlateDecode", "/DCTDecode"})


class CompressionPreset(StrEnum):
    """Named trade-offs between quality and file size."""

    LIGHT = "light"
    BALANCED = "balanced"
    STRONG = "strong"


@dataclass(frozen=True)
class _PresetSettings:
    max_dpi: int
    jpeg_quality: int


_PRESET_SETTINGS: dict[CompressionPreset, _PresetSettings] = {
    CompressionPreset.LIGHT: _PresetSettings(max_dpi=300, jpeg_quality=90),
    CompressionPreset.BALANCED: _PresetSettings(max_dpi=200, jpeg_quality=82),
    CompressionPreset.STRONG: _PresetSettings(max_dpi=120, jpeg_quality=65),
}


@dataclass(frozen=True)
class CompressionResult:
    """Outcome of a compression run."""

    output: Path
    preset: CompressionPreset
    original_size: int
    new_size: int
    kept_original: bool

    @property
    def savings_bytes(self) -> int:
        """Bytes saved (0 when compression did not help)."""
        return max(0, self.original_size - self.new_size)

    @property
    def savings_percent(self) -> float:
        """Percentage saved, rounded to one decimal (0.0 when nothing was saved)."""
        if self.original_size <= 0:
            return 0.0
        return round(100.0 * self.savings_bytes / self.original_size, 1)

    @property
    def had_savings(self) -> bool:
        """True if the compressed file is smaller than the input."""
        return self.new_size < self.original_size


def compress(
    input: Path,
    output: Path,
    preset: CompressionPreset = CompressionPreset.BALANCED,
    *,
    overwrite: bool = False,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> CompressionResult:
    """Compress ``input`` into ``output`` using ``preset``.

    If compression does not reduce the file size, the original is copied to
    ``output`` unchanged and ``CompressionResult.kept_original`` is true.
    """
    source = check_input_file(Path(input))
    output = Path(output)
    ensure_distinct(source, output)
    ensure_output_available(output, overwrite=overwrite)
    if not isinstance(preset, CompressionPreset):
        raise ValueError(f"Unknown compression preset: {preset!r}")
    settings = _PRESET_SETTINGS[preset]
    original_size = source.stat().st_size

    try:
        with open_pdf(source) as pdf:
            total = len(pdf.pages) + 1  # pages to scan, then writing the output
            report(progress, 0, total)
            pdf.remove_unreferenced_resources()
            _recompress_images(pdf, settings, progress=progress, cancelled=cancelled, total=total)
            check_cancelled(cancelled)
            atomic_write(
                output,
                lambda temp_path: pdf.save(
                    temp_path,
                    compress_streams=True,
                    recompress_flate=True,
                    object_stream_mode=pikepdf.ObjectStreamMode.generate,
                ),
                overwrite=overwrite,
            )
    except pikepdf.PdfError as exc:
        raise CorruptPdfError(f"{source.name} could not be compressed: it may be damaged.") from exc

    new_size = output.stat().st_size
    kept_original = False
    if new_size >= original_size:
        # Never hand back a bigger file: replace our output with an exact copy
        # of the input and report no savings.
        atomic_write(
            output,
            lambda temp_path: shutil.copyfile(source, temp_path),
            overwrite=True,
        )
        new_size = original_size
        kept_original = True

    report(progress, total, total)
    return CompressionResult(
        output=output,
        preset=preset,
        original_size=original_size,
        new_size=new_size,
        kept_original=kept_original,
    )


def _recompress_images(
    pdf: pikepdf.Pdf,
    settings: _PresetSettings,
    *,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
    total: int,
) -> None:
    """Downsample and re-encode eligible images in place."""
    usage: dict[tuple[int, int], tuple[pikepdf.Stream, float]] = {}

    for index, page in enumerate(pdf.pages, start=1):
        check_cancelled(cancelled)
        media = page.mediabox
        width_inches = float(media[2] - media[0]) / 72
        height_inches = float(media[3] - media[1]) / 72
        if width_inches <= 0 or height_inches <= 0:
            report(progress, index, total)
            continue
        for stream in page.get_images().values():
            if not _is_eligible_image(stream):
                continue
            width = int(stream.Width)
            height = int(stream.Height)
            # Scale by the lower axis so neither axis drops below max_dpi.
            effective_dpi = min(width / width_inches, height / height_inches)
            key = stream.objgen
            previous = usage.get(key)
            # With several placements, protect the largest displayed size,
            # which is the one with the lowest effective DPI.
            if previous is None or effective_dpi < previous[1]:
                usage[key] = (stream, effective_dpi)
        report(progress, index, total)

    for stream, effective_dpi in usage.values():
        check_cancelled(cancelled)
        _shrink_image(stream, effective_dpi, settings)


def _is_eligible_image(stream: pikepdf.Stream) -> bool:
    if stream.get("/Subtype") != pikepdf.Name("/Image"):
        return False
    if bool(stream.get("/ImageMask")) or "/SMask" in stream or "/Mask" in stream:
        return False
    if int(stream.get("/BitsPerComponent", 8)) != 8:
        return False
    filters = _filter_names(stream)
    if filters and not filters <= _SUPPORTED_FILTERS:
        return False
    if len(filters) > 1:
        return False
    width = int(stream.get("/Width", 0))
    height = int(stream.get("/Height", 0))
    if width <= 0 or height <= 0:
        return False
    if width * height < MIN_IMAGE_PIXELS:
        return False
    return len(stream.read_raw_bytes()) >= MIN_IMAGE_BYTES


def _filter_names(stream: pikepdf.Stream) -> set[str]:
    value = stream.get("/Filter")
    if value is None:
        return set()
    if isinstance(value, pikepdf.Array):
        return {str(name) for name in value}
    return {str(value)}


def _shrink_image(stream: pikepdf.Stream, effective_dpi: float, settings: _PresetSettings) -> None:
    width = int(stream.Width)
    height = int(stream.Height)
    scale = min(1.0, settings.max_dpi / effective_dpi)
    target_width = max(1, round(width * scale))
    target_height = max(1, round(height * scale))

    try:
        image = pikepdf.PdfImage(stream).as_pil_image(apply_mask=False)
    except Exception:
        # Unsupported encodings must not abort the whole run.
        return

    image = _flatten(image)
    if image is None:
        return
    if (target_width, target_height) != image.size:
        image = image.resize((target_width, target_height), Image.Resampling.LANCZOS)

    encoded = _encode_jpeg(image, settings.jpeg_quality)
    if encoded is None:
        return
    if len(encoded) >= len(stream.read_raw_bytes()):
        return

    stream.write(encoded, filter=pikepdf.Name("/DCTDecode"))
    stream.Width = target_width
    stream.Height = target_height
    stream.BitsPerComponent = 8
    stream.ColorSpace = pikepdf.Name(_color_space_name(image.mode))
    if "/Decode" in stream:
        del stream["/Decode"]
    if "/DecodeParms" in stream:
        del stream["/DecodeParms"]


def _flatten(image: Image.Image) -> Image.Image | None:
    """Return an L/RGB/CMYK image suitable for JPEG, or None to skip it."""
    if image.mode in {"L", "RGB", "CMYK"}:
        return image
    if image.mode == "1":
        return None
    if image.mode in {"RGBA", "LA", "PA"}:
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image.convert("RGB"), mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


def _encode_jpeg(image: Image.Image, quality: int) -> bytes | None:
    buffer = io.BytesIO()
    options: dict[str, object] = {"format": "JPEG", "quality": quality, "optimize": True}
    if image.mode in {"RGB", "CMYK"}:
        options["progressive"] = True
    try:
        image.save(buffer, **options)
    except OSError:
        return None
    return buffer.getvalue()


def _color_space_name(mode: str) -> str:
    if mode == "L":
        return "/DeviceGray"
    if mode == "CMYK":
        return "/DeviceCMYK"
    return "/DeviceRGB"
