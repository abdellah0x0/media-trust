import io

import pytest
from PIL import Image

from app.services.image_ingest import inspect_image


def make_image(fmt="PNG", color=(20, 130, 180)):
    output = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(output, format=fmt)
    return output.getvalue()


@pytest.mark.parametrize(("fmt", "name"), [("PNG", "photo.png"), ("JPEG", "photo.jpg"), ("JPEG", "photo.jpeg")])
def test_supported_images_are_fingerprinted(fmt, name):
    facts = inspect_image(make_image(fmt), name, 100_000)
    assert len(facts.sha256) == 64
    assert len(facts.phash) == 16
    assert len(facts.dhash) == 16
    assert (facts.width, facts.height) == (32, 24)


def test_mismatched_extension_is_rejected():
    with pytest.raises(ValueError, match="extension"):
        inspect_image(make_image("PNG"), "photo.jpg", 100_000)


def test_invalid_image_is_rejected():
    with pytest.raises(ValueError, match="valide"):
        inspect_image(b"not an image", "photo.png", 100_000)


def test_unsupported_extension_and_size_are_rejected():
    with pytest.raises(ValueError, match="Formats autorisés"):
        inspect_image(make_image(), "photo.gif", 100_000)
    with pytest.raises(ValueError, match="taille maximale"):
        inspect_image(make_image(), "photo.png", 10)


def test_identical_bytes_have_identical_sha256():
    raw = make_image()
    assert inspect_image(raw, "one.png", 100_000).sha256 == inspect_image(raw, "two.png", 100_000).sha256
