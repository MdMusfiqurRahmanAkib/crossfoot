"""OCR for scans and photos.

PP-OCR runs through ONNX Runtime and the weights ship inside the rapidocr wheel, so there is
no system package to install. On 20 real receipts it recovered 97.5% of the printed amounts
against 71.1% for Tesseract 5 at about 2.5 times the cost per page. docs/decisions.md has
the full comparison.
"""

from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass
from statistics import median

import cv2
import numpy as np

from ..config import settings
from ..layout import Word

log = logging.getLogger(__name__)
_engine = None
_lock = threading.Lock()


def _ocr():
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr import RapidOCR

            logging.getLogger("RapidOCR").setLevel(logging.WARNING)
            _engine = RapidOCR(
                params={
                    "Global.log_level": "warning",
                    "EngineConfig.onnxruntime.intra_op_num_threads": settings().ocr_threads,
                }
            )
    return _engine


@dataclass
class OcrResult:
    words: list[Word]
    confidence: float
    angle: float
    notes: list[str]


def read_image(img: np.ndarray) -> OcrResult:
    """OCR one BGR image. Boxes come back in the pixel space of the deskewed image."""
    notes: list[str] = []
    h, w = img.shape[:2]

    scale = 1.0
    if min(h, w) < 600:
        scale = min(3.0, 900 / min(h, w))
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        notes.append("low resolution, enlarged before reading")

    quarter = 0
    boxes, texts, scores = _run(img)
    if _mostly_vertical(boxes):
        quarter, img, (boxes, texts, scores) = _best_quarter_turn(img, (boxes, texts, scores))
        if quarter:
            notes.append(f"page was sideways, turned {quarter} degrees")

    if texts and np.mean(scores) < 0.75 or not texts:
        again = _run(_enhance(img))
        if _evidence(again) > _evidence((boxes, texts, scores)) * 1.05:
            boxes, texts, scores = again
            notes.append("poor contrast, enhanced before reading")

    if not texts:
        return OcrResult([], 0.0, float(quarter), [*notes, "no text found on the page"])

    skew = _skew(boxes)
    if abs(skew) >= 0.3:
        boxes = _rotate_points(boxes, skew, img.shape[1], img.shape[0])
    if abs(skew) >= 1:
        notes.append(f"straightened by {abs(skew):.1f} degrees")

    words: list[Word] = []
    for box, text, score in zip(boxes, texts, scores):
        words.extend(_split(text, box / scale, float(score)))
    weight = [len(t) for t in texts]
    conf = float(np.average(scores, weights=weight))
    return OcrResult(words, conf, quarter + skew, notes)


def _run(img):
    res = _ocr()(img)
    if res.boxes is None or res.txts is None:
        return np.zeros((0, 4, 2)), [], []
    return np.asarray(res.boxes, dtype=float), list(res.txts), list(res.scores)


def _evidence(result) -> float:
    _, texts, scores = result
    return sum(len(t) * s for t, s in zip(texts, scores))


def _enhance(img):
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    # dividing by a heavy blur flattens shadows and folds without deciding on a threshold
    background = cv2.medianBlur(cv2.dilate(grey, np.ones((7, 7))), 31)
    flat = cv2.divide(grey, background, scale=255)
    flat = cv2.createCLAHE(2.0, (8, 8)).apply(flat)
    return cv2.cvtColor(flat, cv2.COLOR_GRAY2BGR)


def _mostly_vertical(boxes) -> bool:
    if len(boxes) < 4:
        return False
    tall = sum(np.linalg.norm(b[3] - b[0]) > 1.5 * np.linalg.norm(b[1] - b[0]) for b in boxes)
    return tall > 0.6 * len(boxes)


def _best_quarter_turn(img, current):
    best = (0, img, current)
    for degrees, code in ((90, cv2.ROTATE_90_CLOCKWISE), (270, cv2.ROTATE_90_COUNTERCLOCKWISE)):
        turned = cv2.rotate(img, code)
        result = _run(turned)
        if _evidence(result) > _evidence(best[2]):
            best = (degrees, turned, result)
    return best


def _skew(boxes) -> float:
    """Median slope of the wide text boxes, in degrees. Positive means text runs downhill."""
    angles = []
    for b in boxes:
        dx, dy = b[1] - b[0]
        if dx > 3 * np.linalg.norm(b[3] - b[0]):
            angles.append(math.degrees(math.atan2(dy, dx)))
    return float(median(angles)) if len(angles) >= 3 else 0.0


def _rotate_points(boxes, degrees, w, h):
    """Straighten the coordinates. The recogniser already coped with the tilt, so the
    pixels never need a second pass; only the geometry has to be level."""
    a = math.radians(-degrees)
    centre = np.array([w / 2, h / 2])
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return (boxes - centre) @ rot.T + centre


def _split(text: str, box, score: float) -> list[Word]:
    """PP-OCR returns whole text lines. Share the box out between words by character count."""
    x0, x1 = float(box[:, 0].min()), float(box[:, 0].max())
    y0, y1 = float((box[0][1] + box[1][1]) / 2), float((box[2][1] + box[3][1]) / 2)
    step = (x1 - x0) / max(len(text), 1)
    words, pos = [], 0
    for token in text.split(" "):
        if token:
            words.append(Word(token, x0 + pos * step, y0, x0 + (pos + len(token)) * step, y1, score))
        pos += len(token) + 1
    return words


def straighten(img: np.ndarray, angle: float) -> np.ndarray:
    """Turn an image the way read_image did, so stored boxes line up with what is shown."""
    quarter = 90 if 45 < angle < 135 else 270 if 225 < angle < 315 else 0
    if quarter:
        code = cv2.ROTATE_90_CLOCKWISE if quarter == 90 else cv2.ROTATE_90_COUNTERCLOCKWISE
        img = cv2.rotate(img, code)
    skew = angle - quarter
    if abs(skew) >= 0.3:
        h, w = img.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2, h / 2), skew, 1.0)
        img = cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))
    return img
