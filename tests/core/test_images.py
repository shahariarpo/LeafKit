"""Core tests for batch image-to-PDF conversion."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from leafkit.core.errors import (
    ImageInputError,
    ImageOptionError,
    OperationCancelled,
    OutputExistsError,
)
from leafkit.core.images import (
    FitMode,
    ImageOptions,
    PageOrientation,
    PageSize,
    images_to_pdf,
    natural_sort_key,
    sorted_images,
)


def _image(path: Path, size=(40, 20), *, color=(255, 0, 0), mode="RGB") -> Path:
    Image.new(mode, size, color).save(path)
    return path


def _exif_image(path: Path, orientation: int, *, size=(40, 20)) -> Path:
    image = Image.new("RGB", size, "red")
    exif = image.getexif()
    exif[274] = orientation
    image.save(path, exif=exif)
    return path


def _page_count(path: Path) -> int:
    with pikepdf.open(path) as pdf:
        return len(pdf.pages)


def _image_box(page: pikepdf.Page) -> tuple[float, float, float, float]:
    content = bytes(page.Contents.read_bytes())
    match = re.search(rb"q\s+([-\d.]+) 0 0 ([-\d.]+) ([-\d.]+) ([-\d.]+) cm", content)
    assert match is not None, content[:200]
    return tuple(float(value) for value in match.groups())


def test_natural_sort_orders_numbers_before_lexical_digits() -> None:
    paths = [Path(name) for name in ("img10.png", "img2.png", "img1.png", "Img02.png")]
    assert [path.name for path in sorted_images(paths)] == [
        "img1.png",
        "img2.png",
        "Img02.png",
        "img10.png",
    ]
    assert natural_sort_key("img2.png") < natural_sort_key("img10.png")


def test_mixed_formats_skip_corrupt_and_open_in_viewer(tmp_path: Path, render_page) -> None:
    images = [
        _image(tmp_path / "photo.jpg"),
        _image(tmp_path / "shot.png", color=(0, 255, 0)),
        _image(tmp_path / "pic.webp", color=(0, 0, 255)),
        _image(tmp_path / "scan.bmp", color=(255, 255, 0)),
        _image(tmp_path / "page.tif", color=(255, 0, 255)),
    ]
    bad = tmp_path / "broken.jpg"
    bad.write_bytes(b"not an image")
    original = hashlib.sha256(images[0].read_bytes()).hexdigest()

    result = images_to_pdf([*images, bad], tmp_path / "mixed.pdf")

    assert result.converted == 5
    assert result.total == 6
    assert [item.path for item in result.failed] == [bad]
    assert "broken.jpg" in result.failed[0].reason
    assert result.outputs == [tmp_path / "mixed.pdf"]
    assert _page_count(result.outputs[0]) == 5
    assert render_page(result.outputs[0]).size[0] > 0
    assert hashlib.sha256(images[0].read_bytes()).hexdigest() == original


def test_exif_rotation_keeps_jpeg_lossless(tmp_path: Path) -> None:
    source = _exif_image(tmp_path / "rotated.jpg", 6)
    raw = source.read_bytes()

    result = images_to_pdf([source], tmp_path / "out.pdf")

    with pikepdf.open(result.outputs[0]) as pdf:
        page = pdf.pages[0]
        assert int(page.get("/Rotate", 0)) == 90
        image = page.Resources.XObject["/Im0"]
        assert image.get("/Filter") == pikepdf.Name("/DCTDecode")
        assert bytes(image.read_raw_bytes()) == raw


def test_mirrored_exif_is_transposed_by_pillow(tmp_path: Path, render_page) -> None:
    image = Image.new("RGB", (40, 20))
    image.paste((255, 0, 0), (0, 0, 20, 20))
    image.paste((0, 0, 255), (20, 0, 40, 20))
    exif = image.getexif()
    exif[274] = 2  # mirror horizontally
    source = tmp_path / "mirror.jpg"
    image.save(source, exif=exif)

    result = images_to_pdf([source], tmp_path / "out.pdf")

    with pikepdf.open(result.outputs[0]) as pdf:
        page = pdf.pages[0]
        assert int(page.get("/Rotate", 0)) == 0
        assert page.Resources.XObject["/Im0"].get("/Filter") == pikepdf.Name("/FlateDecode")
    rendered = render_page(result.outputs[0], scale=1).convert("RGB")
    assert rendered.getpixel((5, 7))[2] > 200  # blue side moved to the left
    assert rendered.getpixel((25, 7))[0] > 200


def test_invalid_exif_orientation_is_ignored(tmp_path: Path) -> None:
    source = _exif_image(tmp_path / "invalid.jpg", 0)

    result = images_to_pdf([source], tmp_path / "out.pdf")

    assert result.converted == 1
    assert _page_count(result.outputs[0]) == 1


def test_transparent_png_is_flattened_onto_white(tmp_path: Path, render_page) -> None:
    source = tmp_path / "alpha.png"
    Image.new("RGBA", (40, 20), (255, 0, 0, 128)).save(source)

    result = images_to_pdf([source], tmp_path / "out.pdf")

    with pikepdf.open(result.outputs[0]) as pdf:
        assert "/SMask" not in pdf.pages[0].Resources.XObject["/Im0"]
    pixel = render_page(result.outputs[0], scale=1).convert("RGB").getpixel((15, 7))
    assert pixel[0] > 200
    assert 100 < pixel[1] < 190
    assert 100 < pixel[2] < 190


def test_fixed_page_sizes_fit_modes_and_margins(tmp_path: Path) -> None:
    source = _image(tmp_path / "wide.png", size=(80, 20))

    fit = images_to_pdf(
        [source],
        tmp_path / "fit.pdf",
        ImageOptions(page_size=PageSize.A4, orientation=PageOrientation.PORTRAIT),
    )
    fill = images_to_pdf(
        [source],
        tmp_path / "fill.pdf",
        ImageOptions(
            page_size=PageSize.A4,
            orientation=PageOrientation.PORTRAIT,
            fit_mode=FitMode.FILL,
        ),
    )
    margin = images_to_pdf(
        [source],
        tmp_path / "margin.pdf",
        ImageOptions(page_size=PageSize.A4, orientation=PageOrientation.PORTRAIT, margin_mm=10),
    )

    with pikepdf.open(fit.outputs[0]) as pdf:
        page = pdf.pages[0]
        assert float(page.MediaBox[2]) == pytest.approx(595.2756, abs=0.01)
        assert float(page.MediaBox[3]) == pytest.approx(841.8898, abs=0.01)
        fit_width = _image_box(page)[0]
    with pikepdf.open(fill.outputs[0]) as pdf:
        fill_width = _image_box(pdf.pages[0])[0]
    with pikepdf.open(margin.outputs[0]) as pdf:
        margin_width = _image_box(pdf.pages[0])[0]

    assert fill_width > fit_width  # fill crops overflow instead of letterboxing
    assert margin_width < fit_width


def test_stretch_distorts_to_the_fixed_page(tmp_path: Path) -> None:
    source = _image(tmp_path / "wide.png", size=(80, 20))
    options = ImageOptions(
        page_size=PageSize.A4, orientation=PageOrientation.LANDSCAPE, fit_mode=FitMode.STRETCH
    )

    result = images_to_pdf([source], tmp_path / "out.pdf", options)

    with pikepdf.open(result.outputs[0]) as pdf:
        page = pdf.pages[0]
        width, height = _image_box(page)[:2]
        assert width / height == pytest.approx(
            float(page.MediaBox[2]) / float(page.MediaBox[3]), rel=0.01
        )


def test_one_pdf_per_image_and_collision_handling(tmp_path: Path) -> None:
    first = _image(tmp_path / "a.jpg")
    second = _image(tmp_path / "b.png")
    options = ImageOptions(one_pdf_per_image=True, output_dir=tmp_path / "parts")

    result = images_to_pdf([first, second], options=options)

    assert [path.name for path in result.outputs] == ["a.pdf", "b.pdf"]
    assert all(_page_count(path) == 1 for path in result.outputs)

    with pytest.raises(OutputExistsError):
        images_to_pdf([first], options=options)
    replaced = images_to_pdf([first], options=options, overwrite=True)
    assert replaced.outputs == [tmp_path / "parts" / "a.pdf"]

    nested = tmp_path / "other" / "a.jpg"
    nested.parent.mkdir()
    _image(nested)
    with pytest.raises(ImageOptionError, match="same output file"):
        images_to_pdf([first, nested], options=options)


def test_cancellation_leaves_no_partial_files(tmp_path: Path) -> None:
    images = [_image(tmp_path / f"img{i}.png") for i in range(4)]
    calls = 0

    def cancelled() -> bool:
        nonlocal calls
        calls += 1
        return calls > 2

    with pytest.raises(OperationCancelled):
        images_to_pdf(images, tmp_path / "out.pdf", cancelled=cancelled)

    assert not (tmp_path / "out.pdf").exists()
    assert not list(tmp_path.glob(".leafkit-img-*"))


def test_all_sources_bad_fails_with_reasons(tmp_path: Path) -> None:
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"nope")

    with pytest.raises(ImageInputError, match=r"bad\.png"):
        images_to_pdf([bad], tmp_path / "out.pdf")

    with pytest.raises(ImageInputError, match="at least one image"):
        images_to_pdf([], tmp_path / "out.pdf")


def test_invalid_options_are_rejected(tmp_path: Path) -> None:
    source = _image(tmp_path / "a.png")
    with pytest.raises(ImageOptionError, match="margin"):
        images_to_pdf([source], tmp_path / "out.pdf", ImageOptions(margin_mm=-1))
    with pytest.raises(ImageOptionError, match="output folder"):
        images_to_pdf([source], options=ImageOptions(one_pdf_per_image=True))


def test_large_batch_reports_stable_progress(tmp_path: Path) -> None:
    images = [_image(tmp_path / f"img{i:03}.png", size=(8, 8)) for i in range(101)]
    updates: list[tuple[int, int]] = []

    result = images_to_pdf(
        images, tmp_path / "many.pdf", progress=lambda done, total: updates.append((done, total))
    )

    assert result.converted == 101
    assert _page_count(result.outputs[0]) == 101
    assert updates[0] == (0, 101)
    assert updates[-1] == (101, 101)
    assert all(total == 101 for _, total in updates)
