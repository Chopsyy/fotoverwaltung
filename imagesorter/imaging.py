"""Image decoding, thumbnails and cheap per-image analysis."""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

from . import config

Image.MAX_IMAGE_PIXELS = 300_000_000


def open_raw(path: Path) -> Image.Image:
    img = Image.open(path)
    img.load()
    return img


def normalized(img: Image.Image) -> Image.Image:
    """Apply EXIF orientation and convert to RGB."""
    img = ImageOps.exif_transpose(img)
    if img.mode != "RGB":
        img = img.convert("RGB")
    return img


def thumb_path(photo_id: int) -> Path:
    return config.THUMB_DIR / f"{photo_id // 1000:03d}" / f"{photo_id}.jpg"


def save_thumbnail(img: Image.Image, photo_id: int) -> None:
    target = thumb_path(photo_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    t = img.copy()
    t.thumbnail((config.THUMB_SIZE, config.THUMB_SIZE), Image.LANCZOS)
    t.save(target, "JPEG", quality=85)


def _dct_matrix(n: int) -> np.ndarray:
    k = np.arange(n)
    m = np.cos(np.pi * (2 * k[None, :] + 1) * k[:, None] / (2 * n))
    m[0] *= 1 / np.sqrt(2)
    return m * np.sqrt(2 / n)


_DCT32 = _dct_matrix(32)


def phash(img: Image.Image) -> int:
    """64-bit perceptual hash (DCT based), returned as signed int for SQLite."""
    small = np.asarray(img.convert("L").resize((32, 32), Image.LANCZOS), dtype=np.float64)
    dct = _DCT32 @ small @ _DCT32.T
    low = dct[:8, :8].flatten()
    med = np.median(low[1:])
    bits = 0
    for v in low:
        bits = (bits << 1) | int(v > med)
    return bits - (1 << 64) if bits >= (1 << 63) else bits


def hamming(a: int, b: int) -> int:
    return ((a ^ b) & ((1 << 64) - 1)).bit_count()


def blur_score(img: Image.Image) -> float:
    g = img.convert("L")
    g.thumbnail((512, 512))
    arr = np.asarray(g)
    return float(cv2.Laplacian(arr, cv2.CV_64F).var())


# Hue ranges in OpenCV scale (0..180).
_HUES = [("red", 0, 8), ("orange", 8, 20), ("yellow", 20, 34), ("green", 34, 85),
         ("cyan", 85, 100), ("blue", 100, 130), ("purple", 130, 150), ("pink", 150, 170), ("red", 170, 181)]


def dominant_colors(img: Image.Image, min_share: float = 0.12) -> str:
    small = np.asarray(img.resize((64, 64)), dtype=np.uint8)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV).reshape(-1, 3).astype(int)
    h, s, v = hsv[:, 0], hsv[:, 1], hsv[:, 2]
    names = np.empty(len(h), dtype=object)
    names[:] = "gray"
    names[v < 50] = "black"
    names[(v >= 200) & (s < 30)] = "white"
    chromatic = (v >= 50) & (s >= 60)
    for name, lo, hi in _HUES:
        names[chromatic & (h >= lo) & (h < hi)] = name
    brown = chromatic & (h >= 5) & (h < 22) & (v < 150)
    names[brown] = "brown"
    values, counts = np.unique(names, return_counts=True)
    share = counts / len(names)
    picked = [n for n, c in sorted(zip(values, share), key=lambda x: -x[1]) if c >= min_share]
    return ",".join(picked)
