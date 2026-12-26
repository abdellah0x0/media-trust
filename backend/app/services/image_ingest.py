import hashlib
import io
from dataclasses import dataclass

import imagehash
from PIL import Image, UnidentifiedImageError


ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png"}
FORMAT_EXTENSIONS = {"JPEG": {".jpg", ".jpeg"}, "PNG": {".png"}}


@dataclass(frozen=True)
class ImageFacts:
    sha256: str
    phash: str
    dhash: str
    image_format: str
    suffix: str
    width: int
    height: int


def inspect_image(data: bytes, filename: str, max_bytes: int) -> ImageFacts:
    """Validate bytes as a supported image and compute its exact/perceptual fingerprints."""
    if not data:
        raise ValueError("Le fichier est vide")
    if len(data) > max_bytes:
        raise ValueError("Le fichier dépasse la taille maximale autorisée")
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix not in ALLOWED_EXTENSIONS:
        raise ValueError("Formats autorisés : JPG, JPEG et PNG")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in FORMAT_EXTENSIONS or suffix not in FORMAT_EXTENSIONS[image.format]:
                raise ValueError("L'extension ne correspond pas au format réel de l'image")
            if image.width * image.height > 40_000_000:
                raise ValueError("La résolution de l'image dépasse la limite autorisée")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            return ImageFacts(
                sha256=hashlib.sha256(data).hexdigest(),
                phash=str(imagehash.phash(image)),
                dhash=str(imagehash.dhash(image)),
                image_format=image.format,
                suffix=suffix,
                width=image.width,
                height=image.height,
            )
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("Le fichier n'est pas une image valide") from exc
