from __future__ import annotations

import io
import random
from dataclasses import dataclass
from typing import Callable

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps


@dataclass(frozen=True)
class Transform:
    name: str
    family: str
    apply: Callable[[Image.Image, random.Random], tuple[Image.Image, str]]


def _jpeg(quality: int):
    return lambda image, _rng: (image, f"JPEG:{quality}")


def _resize(scale: float):
    def apply(image, _rng):
        width, height = image.size
        size = (max(16, round(width * scale)), max(16, round(height * scale)))
        return image.resize(size, Image.Resampling.LANCZOS), "JPEG:90"
    return apply


def _crop(keep: float, centered: bool):
    def apply(image, rng):
        width, height = image.size
        new_w, new_h = max(16, round(width * keep)), max(16, round(height * keep))
        if centered:
            left, top = (width - new_w) // 2, (height - new_h) // 2
        else:
            left, top = rng.randint(0, width - new_w), rng.randint(0, height - new_h)
        return image.crop((left, top, left + new_w, top + new_h)), "JPEG:90"
    return apply


def _rotate(degrees: float, crop_borders: bool):
    def apply(image, rng):
        angle = degrees * rng.choice((-1, 1))
        rotated = image.rotate(angle, resample=Image.Resampling.BICUBIC, expand=not crop_borders)
        if crop_borders:
            # Remove the black corners introduced by the rotation.
            width, height = image.size
            margin = 0.5 * abs(angle) / 45
            mx, my = round(width * margin * 0.5), round(height * margin * 0.5)
            rotated = rotated.crop((mx, my, width - mx, height - my))
        return rotated, "JPEG:90"
    return apply


def _brightness(factor):
    return lambda image, _rng: (ImageEnhance.Brightness(image).enhance(factor), "JPEG:90")


def _contrast(factor):
    return lambda image, _rng: (ImageEnhance.Contrast(image).enhance(factor), "JPEG:90")


def _saturation(factor):
    return lambda image, _rng: (ImageEnhance.Color(image).enhance(factor), "JPEG:90")


def _blur(radius):
    return lambda image, _rng: (image.filter(ImageFilter.GaussianBlur(radius)), "JPEG:90")


def _sharpen(image, _rng):
    return image.filter(ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3)), "JPEG:90"


def _grayscale(image, _rng):
    return ImageOps.grayscale(image).convert("RGB"), "JPEG:90"


def _noise(sigma):
    def apply(image, rng):
        import numpy as np
        generator = np.random.default_rng(rng.randrange(2**32))
        array = np.asarray(image, dtype=np.float32)
        noisy = np.clip(array + generator.normal(0, sigma, array.shape), 0, 255).astype("uint8")
        return Image.fromarray(noisy), "JPEG:90"
    return apply


def _sepia(image, _rng):
    gray = ImageOps.grayscale(image)
    return ImageOps.colorize(gray, black=(40, 26, 13), white=(255, 240, 192)), "JPEG:90"


def _flip(image, _rng):
    return ImageOps.mirror(image), "JPEG:90"


def _text_overlay(image, rng):
    out = image.copy()
    draw = ImageDraw.Draw(out)
    width, height = out.size
    band = max(12, height // 10)
    top = rng.choice((0, height - band))
    draw.rectangle((0, top, width, top + band), fill=(0, 0, 0))
    draw.text((band // 3, top + band // 4), "@repost_account  #viral  2026", fill=(255, 255, 255))
    return out, "JPEG:85"


def _logo_overlay(image, rng):
    out = image.copy()
    draw = ImageDraw.Draw(out)
    width, height = out.size
    size = max(16, min(width, height) // 6)
    x = rng.randint(0, width - size)
    y = rng.randint(0, height - size)
    draw.ellipse((x, y, x + size, y + size), fill=(230, 30, 40), outline=(255, 255, 255), width=3)
    return out, "JPEG:90"


def _screenshot(scale: float):
    """Simulate a phone/desktop screenshot: UI bars, margins, rescale, PNG."""
    def apply(image, rng):
        width, height = image.size
        content = image.resize((max(16, round(width * scale)), max(16, round(height * scale))),
                               Image.Resampling.BILINEAR)
        cw, ch = content.size
        bar = max(10, ch // 12)
        side = max(4, cw // 20)
        canvas_color = rng.choice(((255, 255, 255), (18, 18, 18), (240, 242, 245)))
        canvas = Image.new("RGB", (cw + 2 * side, ch + 3 * bar), canvas_color)
        canvas.paste(content, (side, 2 * bar))
        draw = ImageDraw.Draw(canvas)
        ui = (120, 120, 120) if canvas_color[0] > 128 else (200, 200, 200)
        draw.rectangle((0, 0, canvas.width, bar), fill=ui)                    # status bar
        draw.text((side, bar // 4), "12:04  4G  87%", fill=canvas_color)
        draw.rectangle((side, bar + 2, canvas.width - side, 2 * bar - 2), outline=ui)  # address bar
        draw.text((side, ch + 2 * bar + bar // 4), "Like  Comment  Share", fill=ui)
        # Slight gamma shift from display colour management.
        gamma = rng.uniform(0.92, 1.08)
        canvas = canvas.point(lambda value: int(255 * ((value / 255) ** gamma)))
        return canvas, "PNG"
    return apply


def _format_png(image, _rng):
    return image, "PNG"


def _format_png_then_jpeg(image, _rng):
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    with Image.open(buffer) as png:
        return png.convert("RGB"), "JPEG:80"


def _chain(*steps):
    def apply(image, rng):
        fmt = "JPEG:90"
        for step in steps:
            image, fmt = step(image, rng)
            if fmt.startswith("JPEG"):
                # Re-encode between steps like a real re-publication chain.
                image = decode(encode(image, fmt))
        return image, fmt
    return apply


TRANSFORMS: list[Transform] = [
    Transform("jpeg_q90", "jpeg", _jpeg(90)),
    Transform("jpeg_q70", "jpeg", _jpeg(70)),
    Transform("jpeg_q50", "jpeg", _jpeg(50)),
    Transform("jpeg_q30", "jpeg", _jpeg(30)),
    Transform("jpeg_q15", "jpeg", _jpeg(15)),
    Transform("resize_75", "resize", _resize(0.75)),
    Transform("resize_50", "resize", _resize(0.50)),
    Transform("resize_25", "resize", _resize(0.25)),
    Transform("resize_150", "resize", _resize(1.50)),
    Transform("crop_center_90", "crop", _crop(0.90, True)),
    Transform("crop_center_75", "crop", _crop(0.75, True)),
    Transform("crop_random_75", "crop", _crop(0.75, False)),
    Transform("crop_random_60", "crop", _crop(0.60, False)),
    Transform("crop_random_50", "crop", _crop(0.50, False)),
    Transform("rotate_2_crop", "rotation", _rotate(2, True)),
    Transform("rotate_5_crop", "rotation", _rotate(5, True)),
    Transform("rotate_10_crop", "rotation", _rotate(10, True)),
    Transform("rotate_5_expand", "rotation", _rotate(5, False)),
    Transform("brightness_070", "filter", _brightness(0.70)),
    Transform("brightness_130", "filter", _brightness(1.30)),
    Transform("contrast_070", "filter", _contrast(0.70)),
    Transform("contrast_140", "filter", _contrast(1.40)),
    Transform("saturation_000", "filter", _saturation(0.0)),
    Transform("saturation_180", "filter", _saturation(1.8)),
    Transform("grayscale", "filter", _grayscale),
    Transform("sepia", "filter", _sepia),
    Transform("blur_1", "filter", _blur(1.0)),
    Transform("blur_3", "filter", _blur(3.0)),
    Transform("sharpen", "filter", _sharpen),
    Transform("noise_8", "filter", _noise(8)),
    Transform("noise_20", "filter", _noise(20)),
    Transform("flip_horizontal", "flip", _flip),
    Transform("overlay_text", "overlay", _text_overlay),
    Transform("overlay_logo", "overlay", _logo_overlay),
    Transform("screenshot_100", "screenshot", _screenshot(1.0)),
    Transform("screenshot_60", "screenshot", _screenshot(0.6)),
    Transform("format_png", "format", _format_png),
    Transform("format_png_jpeg", "format", _format_png_then_jpeg),
    Transform("combo_crop_jpeg_resize", "combined", _chain(_crop(0.8, False), _jpeg(60), _resize(0.6))),
    Transform("combo_rotate_bright_jpeg", "combined", _chain(_rotate(3, True), _brightness(1.2), _jpeg(50))),
    Transform("combo_screenshot_jpeg", "combined", _chain(_screenshot(0.7), _jpeg(60))),
    Transform("combo_overlay_crop_jpeg", "combined", _chain(_text_overlay, _crop(0.85, True), _jpeg(55))),
]

BY_NAME = {transform.name: transform for transform in TRANSFORMS}
FAMILIES = sorted({transform.family for transform in TRANSFORMS})

# Light transforms applied to negatives so they are not all pristine files.
NEGATIVE_TRANSFORMS = ["jpeg_q70", "resize_50", "crop_center_90", "screenshot_60"]


def encode(image: Image.Image, fmt: str) -> bytes:
    buffer = io.BytesIO()
    if fmt.startswith("JPEG"):
        quality = int(fmt.split(":")[1]) if ":" in fmt else 90
        image.convert("RGB").save(buffer, format="JPEG", quality=quality)
    else:
        image.save(buffer, format="PNG")
    return buffer.getvalue()


def decode(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as image:
        return image.convert("RGB")


def apply_transform(image: Image.Image, name: str, seed: int) -> tuple[bytes, str]:
    """Return (encoded bytes, file suffix) for the named transform."""
    transform = BY_NAME[name]
    rng = random.Random(f"{seed}:{name}")
    out, fmt = transform.apply(image.convert("RGB"), rng)
    return encode(out, fmt), (".jpg" if fmt.startswith("JPEG") else ".png")
