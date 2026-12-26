"""Create labeled similarity-evaluation variants from user-provided originals."""
import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageEnhance


EXTENSIONS = {".jpg", ".jpeg", ".png"}


def generate(source: Path, destination: Path) -> int:
    destination.mkdir(parents=True, exist_ok=True)
    manifest_path = destination / "variants.jsonl"
    count = 0
    with manifest_path.open("w", encoding="utf-8") as manifest:
        for path in sorted(p for p in source.rglob("*") if p.is_file() and p.suffix.lower() in EXTENSIONS):
            with Image.open(path) as image:
                original = image.convert("RGB")
            stem = "__".join(path.relative_to(source).with_suffix("").parts) + f"__src_{path.suffix.lower().lstrip('.')}"
            variants = []
            jpeg_path = destination / f"{stem}__jpeg_q70.jpg"
            original.save(jpeg_path, format="JPEG", quality=70, optimize=True)
            variants.append((jpeg_path, "jpeg_compression_q70"))

            width, height = original.size
            resized = original.resize((max(1, round(width * .7)), max(1, round(height * .7))), Image.Resampling.LANCZOS)
            resized_path = destination / f"{stem}__resize_70.png"
            resized.save(resized_path)
            variants.append((resized_path, "resize_70_percent"))

            if width >= 10 and height >= 10:
                margin_x, margin_y = max(1, width // 10), max(1, height // 10)
                cropped_path = destination / f"{stem}__crop_80.png"
                original.crop((margin_x, margin_y, width - margin_x, height - margin_y)).save(cropped_path)
                variants.append((cropped_path, "center_crop_80_percent"))

            for factor, suffix in ((.8, "dark"), (1.2, "bright")):
                changed = ImageEnhance.Brightness(original).enhance(factor)
                changed_path = destination / f"{stem}__{suffix}.png"
                changed.save(changed_path)
                variants.append((changed_path, f"brightness_{factor}"))

            original_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            for variant_path, operation in variants:
                manifest.write(json.dumps({
                    "source": str(path.resolve()), "source_sha256": original_hash,
                    "variant": str(variant_path.resolve()), "operation": operation,
                }, ensure_ascii=False) + "\n")
                count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Dossier contenant les images JPG/JPEG/PNG originales")
    parser.add_argument("destination", type=Path, help="Dossier distinct ou seront ecrites les variantes")
    args = parser.parse_args()
    if not args.source.is_dir():
        parser.error("Le dossier source n'existe pas")
    if args.destination.resolve() == args.source.resolve():
        parser.error("Le dossier destination doit etre distinct du dossier source")
    if args.destination.resolve().is_relative_to(args.source.resolve()):
        parser.error("La destination ne peut pas etre a l'interieur du dossier source")
    print(f"Variantes generees: {generate(args.source, args.destination)}")


if __name__ == "__main__":
    main()
