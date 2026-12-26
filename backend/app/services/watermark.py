from __future__ import annotations

import hashlib
import hmac
import binascii

import cv2
import numpy as np


# Mid-frequency coefficient pairs in independent DCT blocks.
COEFFICIENT_PAIRS = (((2, 3), (3, 2)), ((1, 4), (4, 1)), ((2, 4), (4, 2)),
                     ((1, 3), (3, 1)), ((2, 5), (5, 2)))
MAX_REPETITIONS = 5
MIN_COEFFICIENT_GAP = 24.0


def _plane(image_bytes: bytes):
    image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError("OpenCV ne peut pas décoder l'image")
    alpha = image[:, :, 3].copy() if image.ndim == 3 and image.shape[2] == 4 else None
    if image.ndim == 2:
        bgr = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    elif image.shape[2] == 4:
        bgr = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    elif image.shape[2] == 3:
        bgr = image
    else:
        raise ValueError("Nombre de canaux d'image non pris en charge")
    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    return ycrcb, ycrcb[:, :, 0].astype(np.float32), alpha


def _slot_order(key: bytes, height: int, width: int, capacity: int, count: int) -> list[int]:
    message = f"mediatrust-dct-v1:{height}:{width}".encode("ascii")
    chosen: list[int] = []
    seen: set[int] = set()
    counter = 0
    while len(chosen) < count:
        digest = hmac.new(key, message + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        slot = int.from_bytes(digest[:8], "big") % capacity
        if slot not in seen:
            seen.add(slot)
            chosen.append(slot)
        counter += 1
    return chosen


def _payload_bits(watermark_id: str) -> str:
    if len(watermark_id) != 16:
        raise ValueError("L'identifiant du tatouage doit contenir 16 caractères hexadécimaux")
    try:
        checksum = binascii.crc_hqx(bytes.fromhex(watermark_id), 0xFFFF)
        return f"{(int(watermark_id, 16) << 16) | checksum:080b}"
    except ValueError as exc:
        raise ValueError("L'identifiant du tatouage doit être hexadécimal") from exc


def _apply_slots(plane: np.ndarray, slots: list[int], bits: str, repetitions: int, write: bool) -> tuple[str, float]:
    rows, cols = plane.shape[0] // 8, plane.shape[1] // 8
    observed = [[] for _ in bits]
    for replica in range(repetitions):
        for bit_index, bit in enumerate(bits):
            slot = slots[replica * len(bits) + bit_index]
            block_index, pair_index = divmod(slot, len(COEFFICIENT_PAIRS))
            row, col = divmod(block_index, cols)
            y, x = row * 8, col * 8
            block = cv2.dct(plane[y:y + 8, x:x + 8])
            (a, b) = COEFFICIENT_PAIRS[pair_index]
            difference = float(block[a]) - float(block[b])
            if write:
                target = MIN_COEFFICIENT_GAP if bit == "1" else -MIN_COEFFICIENT_GAP
                if (bit == "1" and difference < MIN_COEFFICIENT_GAP) or (bit == "0" and difference > -MIN_COEFFICIENT_GAP):
                    midpoint = (float(block[a]) + float(block[b])) / 2
                    block[a], block[b] = midpoint + target / 2, midpoint - target / 2
                    plane[y:y + 8, x:x + 8] = cv2.idct(block)
            else:
                observed[bit_index].append("1" if difference >= 0 else "0")
    if write:
        return bits, 1.0
    decoded = "".join("1" if bit_votes.count("1") > len(bit_votes) / 2 else "0" for bit_votes in observed)
    confidence = sum(max(votes.count("0"), votes.count("1")) / len(votes) for votes in observed) / len(observed)
    return decoded, confidence


def insert_watermark(image_bytes: bytes, watermark_id: str, key: bytes) -> bytes:
    ycrcb, plane, alpha = _plane(image_bytes)
    height, width = plane.shape
    rows, cols = height // 8, width // 8
    payload = _payload_bits(watermark_id)
    capacity = rows * cols * len(COEFFICIENT_PAIRS)
    repetitions = min(MAX_REPETITIONS, capacity // len(payload))
    if repetitions < 1:
        raise ValueError("L'image est trop petite pour insérer le tatouage DCT (minimum indicatif : 32 × 32 pixels)")
    slots = _slot_order(key, height, width, capacity, repetitions * len(payload))
    _apply_slots(plane, slots, payload, repetitions, write=True)
    ycrcb[:, :, 0] = np.clip(plane, 0, 255).astype(np.uint8)
    bgr = cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)
    output = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA) if alpha is not None else bgr
    if alpha is not None:
        output[:, :, 3] = alpha
    suffix = ".png" if image_bytes[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg"
    params = [cv2.IMWRITE_JPEG_QUALITY, 95] if suffix == ".jpg" else [cv2.IMWRITE_PNG_COMPRESSION, 3]
    success, encoded = cv2.imencode(suffix, output, params)
    if not success:
        raise RuntimeError("OpenCV n'a pas pu encoder l'image tatouée")
    return encoded.tobytes()


def extract_watermark(image_bytes: bytes, key: bytes) -> dict:
    _, plane, _ = _plane(image_bytes)
    height, width = plane.shape
    rows, cols = height // 8, width // 8
    bit_count = 80
    capacity = rows * cols * len(COEFFICIENT_PAIRS)
    repetitions = min(MAX_REPETITIONS, capacity // bit_count)
    if repetitions < 1:
        return {"watermark_id": None, "confidence": 0.0, "checksum_valid": False, "recognized": False}
    slots = _slot_order(key, height, width, capacity, repetitions * bit_count)
    bits, confidence = _apply_slots(plane, slots, "0" * bit_count, repetitions, write=False)
    payload = int(bits, 2)
    watermark_id = f"{payload >> 16:016x}"
    expected_checksum = binascii.crc_hqx(bytes.fromhex(watermark_id), 0xFFFF)
    checksum_valid = (payload & 0xFFFF) == expected_checksum
    return {
        "watermark_id": watermark_id if checksum_valid else None,
        "confidence": round(confidence, 4),
        "checksum_valid": checksum_valid,
        "recognized": checksum_valid,
    }
