"""PDF fixtures for core tests.

Every PDF is generated on the fly so the repository stays small and the
fixtures are reproducible. Session scope: core functions only read them.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pikepdf
import pytest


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
