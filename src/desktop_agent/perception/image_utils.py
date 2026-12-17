"""Image helpers: encoding, hashing and comparison (Pillow + OpenCV)."""

from __future__ import annotations

import base64
import io

import cv2
import numpy as np
from PIL import Image

from ..models import Rect


def encode_data_uri(image: Image.Image, fmt: str = "JPEG", quality: int = 85) -> str:
    """Encode an image as a ``data:`` URI suitable for model image inputs."""
    buffer = io.BytesIO()
    fmt = fmt.upper()
    rgb = image.convert("RGB")
    if fmt == "JPEG":
        rgb.save(buffer, format="JPEG", quality=quality, optimize=True)
        mime = "image/jpeg"
    else:
        rgb.save(buffer, format="PNG", optimize=True)
        mime = "image/png"
    return f"data:{mime};base64,{base64.b64encode(buffer.getvalue()).decode('ascii')}"


def to_png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def resize_to_max_side(image: Image.Image, max_side: int) -> Image.Image:
    from .coordinates import scaled_size

    size = scaled_size(image.width, image.height, max_side)
    if size == image.size:
        return image
    return image.resize(size, Image.Resampling.LANCZOS)


def crop(image: Image.Image, region: Rect, origin: tuple[int, int] = (0, 0)) -> Image.Image:
    """Crop ``region`` (screen px) from ``image`` whose top-left is at screen ``origin``."""
    box = (
        max(0, region.left - origin[0]),
        max(0, region.top - origin[1]),
        min(image.width, region.right - origin[0]),
        min(image.height, region.bottom - origin[1]),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        raise ValueError("crop region lies outside the image")
    return image.crop(box)


def _gray_small(image: Image.Image, size: tuple[int, int]) -> np.ndarray:
    arr = np.asarray(image.convert("L"))
    return cv2.resize(arr, size, interpolation=cv2.INTER_AREA)


def dhash(image: Image.Image, hash_size: int = 8) -> int:
    """64-bit difference hash; stable for identical screens, cheap to compute."""
    small = _gray_small(image, (hash_size + 1, hash_size))
    diff = small[:, 1:] > small[:, :-1]
    value = 0
    for bit in diff.flatten():
        value = (value << 1) | int(bit)
    return value


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def diff_ratio(before: Image.Image, after: Image.Image, threshold: int = 25) -> float:
    """Fraction (0..1) of pixels that changed noticeably between two same-sized views."""
    size = (320, 180)
    a, b = _gray_small(before, size), _gray_small(after, size)
    changed = cv2.absdiff(a, b) > threshold
    return float(changed.mean())


def region_diff_ratio(
    before: Image.Image, after: Image.Image, region: Rect, origin: tuple[int, int] = (0, 0)
) -> float:
    """Like :func:`diff_ratio`, restricted to a screen region (both images share ``origin``)."""
    try:
        return diff_ratio(crop(before, region, origin), crop(after, region, origin))
    except ValueError:
        return 0.0
