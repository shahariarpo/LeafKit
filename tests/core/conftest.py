"""PDF fixtures for core tests.

Every PDF is generated on the fly so the repository stays small and the
fixtures are reproducible. Session scope: core functions only read them.
"""

from __future__ import annotations

import hashlib
import io
import random
from collections.abc import Callable
from pathlib import Path

import pikepdf
import pytest
from PIL import Image


@pytest.fixture(scope="session")
def sample_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("pdfs")


def _make_pdf(path: Path, sizes: list[tuple[int, int]]) -> Path:
    pdf = pikepdf.new()
    for width, height in sizes:
        pdf.add_blank_page(page_size=(width, height))
    pdf.save(path)
    return path


@pytest.fixture(scope="session")
def one_page_pdf(sample_dir: Path) -> Path:
    return _make_pdf(sample_dir / "normal.pdf", [(612, 792)])


@pytest.fixture(scope="session")
def multipage_pdf(sample_dir: Path) -> Path:
    return _make_pdf(sample_dir / "multipage.pdf", [(612, 792)] * 5)


@pytest.fixture(scope="session")
def mixed_size_pdf(sample_dir: Path) -> Path:
    return _make_pdf(
        sample_dir / "mixed.pdf",
        [(612, 792), (792, 612), (400, 400)],
    )


@pytest.fixture(scope="session")
def encrypted_pdf(sample_dir: Path) -> Path:
    path = sample_dir / "encrypted.pdf"
    pdf = pikepdf.new()
    pdf.add_blank_page()
    pdf.save(path, encryption=pikepdf.Encryption(owner="owner", user="secret", R=6))
    return path


@pytest.fixture(scope="session")
def corrupt_pdf(sample_dir: Path) -> Path:
    path = sample_dir / "corrupt.pdf"
    path.write_bytes(b"%PDF-1.7\n" + b"this is not a real PDF body\n" * 50)
    return path


@pytest.fixture(scope="session")
def digest() -> Callable[[Path], str]:
    def _digest(path: Path) -> str:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    return _digest


def _noise_image(size: int) -> Image.Image:
    rng = random.Random(2024)
    return Image.frombytes("RGB", (size, size), rng.randbytes(size * size * 3))


def _image_pdf(
    path: Path,
    image: Image.Image,
    page_size_pt: int,
    *,
    jpeg_quality: int | None = None,
) -> Path:
    """Build a one-page PDF whose single XObject is ``image``."""
    pdf = pikepdf.new()
    if jpeg_quality is None:
        data = image.tobytes()
    else:
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=jpeg_quality)
        data = buffer.getvalue()

    stream = pdf.make_stream(data)
    if jpeg_quality is not None:
        stream.write(data, filter=pikepdf.Name("/DCTDecode"))
    stream.Type = pikepdf.Name("/XObject")
    stream.Subtype = pikepdf.Name("/Image")
    stream.Width, stream.Height = image.size
    stream.ColorSpace = pikepdf.Name("/DeviceRGB")
    stream.BitsPerComponent = 8

    page = pdf.add_blank_page(page_size=(page_size_pt, page_size_pt))
    page.Resources = pikepdf.Dictionary({"/XObject": pikepdf.Dictionary({"/Im0": stream})})
    page.Contents = pdf.make_stream(
        f"q {page_size_pt} 0 0 {page_size_pt} 0 0 cm /Im0 Do Q".encode()
    )
    pdf.save(path)
    return path


@pytest.fixture(scope="session")
def image_heavy_pdf(sample_dir: Path) -> Path:
    # 1200 px over 3 inches = 400 dpi, so every preset should downsample it.
    return _image_pdf(sample_dir / "image-heavy.pdf", _noise_image(1200), 216)


@pytest.fixture(scope="session")
def already_compressed_pdf(sample_dir: Path) -> Path:
    # 800 px over 4 inches = 200 dpi, i.e. at the Balanced threshold.
    return _image_pdf(
        sample_dir / "already-compressed.pdf", _noise_image(800), 288, jpeg_quality=50
    )


@pytest.fixture(scope="session")
def tiny_image_pdf(sample_dir: Path) -> Path:
    # 100x100 px is below the "too small to bother" threshold.
    return _image_pdf(sample_dir / "tiny-image.pdf", _noise_image(100), 72)


@pytest.fixture(scope="session")
def render_page() -> Callable[..., Image.Image]:
    def _render(path: Path, page_index: int = 0, scale: float = 0.5) -> Image.Image:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(str(path))
        try:
            return document[page_index].render(scale=scale).to_pil()
        finally:
            document.close()

    return _render
