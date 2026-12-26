import io

import cv2
import numpy as np
import pytest
from PIL import Image

from app.services.comparison import compare_images


def source_image():
    rng = np.random.default_rng(1234)
    image = rng.integers(0, 256, (256, 256, 3), dtype=np.uint8)
    cv2.rectangle(image, (30, 30), (220, 220), (250, 40, 20), 4)
    cv2.circle(image, (128, 128), 50, (10, 240, 70), 5)
    return image


def encode(image, fmt="PNG", quality=95):
    output = io.BytesIO()
    options = {"quality": quality} if fmt == "JPEG" else {}
    Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)).save(output, format=fmt, **options)
    return output.getvalue()


@pytest.mark.parametrize("variant", ["jpeg", "resize", "crop", "brightness"])
def test_ssim_and_heatmap_cover_common_image_transformations(variant):
    original = source_image()
    if variant == "jpeg":
        submitted = encode(original, "JPEG", 78)
    elif variant == "resize":
        submitted = encode(cv2.resize(original, (180, 180), interpolation=cv2.INTER_AREA))
    elif variant == "crop":
        submitted = encode(original[20:236, 20:236])
    else:
        submitted = encode(cv2.convertScaleAbs(original, alpha=0.82, beta=16))
    result = compare_images(encode(original), submitted)
    assert result["ssim"] > 0.72
    assert result["alignment"] in {"resize", "orb_homography"}
    assert result["difference_map"].startswith(b"\x89PNG\r\n\x1a\n")


def test_unrelated_image_has_lower_ssim():
    first = np.zeros((128, 128, 3), dtype=np.uint8)
    second = np.full((128, 128, 3), 245, dtype=np.uint8)
    assert compare_images(encode(first), encode(second))["ssim"] < 0.5
