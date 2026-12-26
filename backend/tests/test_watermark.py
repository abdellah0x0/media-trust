import io

from PIL import Image

from app.services.watermark import extract_watermark, insert_watermark


def png_bytes():
    buffer = io.BytesIO()
    image = Image.new("RGB", (128, 128))
    pixels = image.load()
    for y in range(image.height):
        for x in range(image.width):
            pixels[x, y] = ((x * 3 + y) % 256, (y * 2) % 256, (x + y * 2) % 256)
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_dct_watermark_round_trips_identifier():
    key = bytes(range(32))
    marked = insert_watermark(png_bytes(), "9f2a1bc4d5037e81", key)
    extracted = extract_watermark(marked, key)
    assert extracted["recognized"]
    assert extracted["watermark_id"] == "9f2a1bc4d5037e81"


def test_wrong_watermark_key_does_not_recognize_identifier():
    marked = insert_watermark(png_bytes(), "9f2a1bc4d5037e81", bytes(range(32)))
    assert extract_watermark(marked, b"x" * 32)["recognized"] is False
