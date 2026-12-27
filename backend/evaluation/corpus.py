from __future__ import annotations

import csv
import hashlib
import io
import random
import urllib.request
import zipfile
from dataclasses import dataclass, asdict
from pathlib import Path

from PIL import Image

EXTENSIONS = {".jpg", ".jpeg", ".png"}
COCO_ZIP_URL = "http://images.cocodataset.org/zips/val2017.zip"
COCO_IMAGE_URL = "http://images.cocodataset.org/val2017/{name}"
USER_AGENT = "mediatrust-evaluation/1.0"


@dataclass
class Source:
    source_id: str
    path: str
    sha256: str
    split: str          # train | val | test
    role: str           # reference | distractor
    width: int
    height: int
    origin: str         # coco-val2017 | local


def split_for(sha256: str, ratios: tuple[float, float, float]) -> str:
    """Stable train/val/test assignment from the content hash."""
    bucket = int(sha256[:8], 16) / 0xFFFFFFFF
    train, val, _ = ratios
    if bucket < train:
        return "train"
    if bucket < train + val:
        return "val"
    return "test"


def role_for(sha256: str, distractor_ratio: float) -> str:
    bucket = int(sha256[8:16], 16) / 0xFFFFFFFF
    return "distractor" if bucket < distractor_ratio else "reference"


def list_images(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in EXTENSIONS)


def build_sources(folder: Path, origin: str, ratios=(0.6, 0.2, 0.2), distractor_ratio=0.35,
                  min_side: int = 128) -> list[Source]:
    sources, seen = [], set()
    for path in list_images(folder):
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha in seen:
            continue
        try:
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                image.verify()
        except Exception:
            print(f"Ignoré (illisible): {path}")
            continue
        if min(width, height) < min_side:
            print(f"Ignoré (trop petit): {path}")
            continue
        seen.add(sha)
        sources.append(Source(
            source_id=sha[:16], path=str(path.resolve()), sha256=sha,
            split=split_for(sha, ratios), role=role_for(sha, distractor_ratio),
            width=width, height=height, origin=origin,
        ))
    return sources


def write_sources(sources: list[Source], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(Source.__dataclass_fields__))
        writer.writeheader()
        for source in sources:
            writer.writerow(asdict(source))


def read_sources(path: Path) -> list[Source]:
    with path.open(encoding="utf-8") as stream:
        return [Source(**{**row, "width": int(row["width"]), "height": int(row["height"])})
                for row in csv.DictReader(stream)]


class _HttpRangeFile(io.RawIOBase):
    """Read-only seekable view of a remote file using HTTP Range requests.

    ``zipfile`` only reads the central directory at the end of the archive, so
    listing COCO val2017 costs a few hundred kilobytes instead of 780 MB.
    """

    def __init__(self, url: str):
        self.url, self.position = url, 0
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=60) as response:
            self.size = int(response.headers["Content-Length"])

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}[whence]
        self.position = max(0, base + offset)
        return self.position

    def read(self, size=-1):
        if self.position >= self.size:
            return b""
        end = self.size - 1 if size is None or size < 0 else min(self.size - 1, self.position + size - 1)
        request = urllib.request.Request(self.url, headers={
            "Range": f"bytes={self.position}-{end}", "User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read()
        self.position += len(data)
        return data


def list_coco_val2017() -> list[str]:
    with zipfile.ZipFile(_HttpRangeFile(COCO_ZIP_URL)) as archive:
        return sorted(Path(name).name for name in archive.namelist() if name.lower().endswith(".jpg"))


def sample_coco(count: int, seed: int) -> list[str]:
    names = list_coco_val2017()
    return random.Random(seed).sample(names, min(count, len(names)))


def download_coco(names: list[str], destination: Path) -> list[Path]:
    """Download the named COCO val2017 images (already present files are kept)."""
    destination.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, name in enumerate(names, 1):
        target = destination / name
        if not target.exists():
            request = urllib.request.Request(COCO_IMAGE_URL.format(name=name), headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=120) as response:
                target.write_bytes(response.read())
        paths.append(target)
        if index % 100 == 0:
            print(f"  {destination.name}: {index}/{len(names)}")
    return paths
