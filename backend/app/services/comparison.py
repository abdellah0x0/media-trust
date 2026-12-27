from __future__ import annotations

import cv2
import numpy as np
from skimage.metrics import structural_similarity


def _gray(data: bytes) -> np.ndarray:
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError("OpenCV ne peut pas decoder une image a comparer")
    max_side = max(image.shape)
    if max_side > 2048:
        scale = 2048 / max_side
        image = cv2.resize(image, (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale))), interpolation=cv2.INTER_AREA)
    return image


def compare_images(reference_bytes: bytes, submitted_bytes: bytes) -> dict:
    """Align a submitted image to a registered source and compute SSIM plus a heatmap.

    ORB features are not mirror-invariant, so a horizontally flipped copy used
    to get a very low SSIM. When the direct alignment is not conclusive, the
    mirrored submission is also tried and kept if it is clearly better.
    """
    reference = _gray(reference_bytes)
    submitted = _gray(submitted_bytes)
    result = _compare_gray(reference, submitted)
    result["mirrored"] = False
    if result["ssim"] < 0.9:
        mirrored = _compare_gray(reference, cv2.flip(submitted, 1))
        if mirrored["ssim"] > result["ssim"] + 0.05:
            mirrored["alignment"] += "_mirrored"
            mirrored["mirrored"] = True
            result = mirrored
    return result


def _compare_gray(reference: np.ndarray, submitted: np.ndarray) -> dict:
    height, width = reference.shape
    method = "resize"
    valid = np.ones((height, width), dtype=np.uint8) * 255

    # A robust feature alignment helps with translation, small rotations and crops.
    orb = cv2.ORB_create(nfeatures=1800, scaleFactor=1.2, nlevels=8)
    key_ref, desc_ref = orb.detectAndCompute(reference, None)
    key_sub, desc_sub = orb.detectAndCompute(submitted, None)
    if desc_ref is not None and desc_sub is not None and len(desc_ref) >= 6 and len(desc_sub) >= 6:
        pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(desc_sub, desc_ref, k=2)
        good = [pair[0] for pair in pairs if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance]
        if len(good) >= 6:
            source_points = np.float32([key_sub[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
            target_points = np.float32([key_ref[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
            transform, inliers = cv2.findHomography(source_points, target_points, cv2.RANSAC, 4.0)
            if transform is not None and inliers is not None and int(inliers.sum()) >= 6:
                aligned = cv2.warpPerspective(submitted, transform, (width, height), flags=cv2.INTER_LINEAR)
                source_mask = np.ones(submitted.shape, dtype=np.uint8) * 255
                valid = cv2.warpPerspective(source_mask, transform, (width, height), flags=cv2.INTER_NEAREST)
                if np.count_nonzero(valid) >= reference.size * 0.10:
                    method = "orb_homography"
                else:
                    valid = np.ones((height, width), dtype=np.uint8) * 255
                    aligned = cv2.resize(submitted, (width, height), interpolation=cv2.INTER_AREA if submitted.size > reference.size else cv2.INTER_LINEAR)
            else:
                aligned = cv2.resize(submitted, (width, height), interpolation=cv2.INTER_AREA if submitted.size > reference.size else cv2.INTER_LINEAR)
        else:
            aligned = cv2.resize(submitted, (width, height), interpolation=cv2.INTER_AREA if submitted.size > reference.size else cv2.INTER_LINEAR)
    else:
        aligned = cv2.resize(submitted, (width, height), interpolation=cv2.INTER_AREA if submitted.size > reference.size else cv2.INTER_LINEAR)

    # For a downscaled copy, compare at the submitted resolution. Upscaling
    # cannot recover detail removed by area averaging. Keep the original
    # dimensions in the report and use the higher-scoring alignment.
    reference_size = {"width": width, "height": height}
    sh, sw = submitted.shape
    if sw >= 7 and sh >= 7 and sw < width and sh < height and abs(sw / sh - width / height) < 0.01:
        reduced = cv2.resize(reference, (sw, sh), interpolation=cv2.INTER_AREA)
        reduced_score = structural_similarity(reduced, submitted, data_range=255)
        current_score = structural_similarity(reference, aligned, data_range=255, full=True)[1]
        current_mask = valid > 0
        current_mean = float(np.mean(current_score[current_mask])) if current_mask.any() else 0.0
        if reduced_score > current_mean:
            reference, aligned = reduced, submitted
            valid = np.full(submitted.shape, 255, dtype=np.uint8)
            method = "resize"

    score, similarity_map = structural_similarity(reference, aligned, data_range=255, full=True)
    mask = valid > 0
    if mask.any():
        score = float(np.mean(similarity_map[mask]))
    diff = cv2.absdiff(reference, aligned)
    heat = cv2.applyColorMap(diff, cv2.COLORMAP_TURBO)
    heat[~mask] = (0, 0, 0)
    max_side = max(heat.shape[:2])
    if max_side > 1600:
        scale = 1600 / max_side
        heat = cv2.resize(heat, (max(1, round(heat.shape[1] * scale)), max(1, round(heat.shape[0] * scale))), interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".png", heat)
    if not ok:
        raise RuntimeError("Impossible de creer la carte des differences")
    return {
        "ssim": round(float(score), 6),
        "alignment": method,
        "reference_size": reference_size,
        "submitted_size": {"width": int(submitted.shape[1]), "height": int(submitted.shape[0])},
        "difference_map": encoded.tobytes(),
    }
