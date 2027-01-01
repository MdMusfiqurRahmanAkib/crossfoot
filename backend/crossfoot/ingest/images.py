from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

from ..config import settings
from ..errors import DocumentError
from ..layout import Page
from .ocr import read_image


def _open(path: Path) -> Image.Image:
    Image.MAX_IMAGE_PIXELS = None  # our own limit below gives a readable error instead
    try:
        im = Image.open(path)
    except (UnidentifiedImageError, OSError, SyntaxError) as e:
        raise DocumentError("corrupt_file", "The image cannot be opened. It is damaged or incomplete.") from e
    if im.width * im.height > settings().max_image_megapixels * 1_000_000:
        raise DocumentError("too_large", f"The image is {im.width} x {im.height}, over the {settings().max_image_megapixels} MP limit.")
    return im


def count_frames(path: Path) -> int:
    return getattr(_open(path), "n_frames", 1)


def load_frame(path: Path, index: int) -> tuple[np.ndarray, list[str]]:
    """One TIFF page (or the only image) as BGR, with EXIF rotation applied."""
    notes: list[str] = []
    im = _open(path)
    try:
        im.seek(index)
        im.load()
    except (OSError, EOFError, SyntaxError, ValueError) as strict:
        # A photo cut short in transfer often still has most of its rows. Read what is there and say so.
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        try:
            im = _open(path)
            im.seek(index)
            im.load()
            notes.append("image file is cut short, the bottom may be missing")
        except Exception as e:
            raise DocumentError("corrupt_file", "The image data is damaged and cannot be decoded.") from (e or strict)
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = False

    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        white = Image.new("RGBA", im.size, "white")
        im = Image.alpha_composite(white, im)
    elif im.mode.startswith(("I", "F")):
        a = np.asarray(im, dtype=float)
        a = (a - a.min()) / max(float(np.ptp(a)), 1e-9) * 255
        im = Image.fromarray(a.astype("uint8"))
    return cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR), notes


def read_frame(path: Path, index: int) -> Page:
    img, notes = load_frame(path, index)
    res = read_image(img)
    if notes and not res.words:
        raise DocumentError("corrupt_file", "The image is cut short and nothing on the remaining part can be read.")
    h, w = img.shape[:2]
    if 45 < res.angle < 135 or 225 < res.angle < 315:
        w, h = h, w
    return Page(index + 1, w, h, res.words, "ocr", res.confidence, res.angle, notes=notes + res.notes)
