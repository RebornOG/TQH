"""Image -> text, plus quest-name candidate extraction/cleanup.

Only reads pixels from an already-captured screenshot image. No game
interaction of any kind happens here.
"""

from __future__ import annotations

import re
from typing import Protocol

from PIL import Image

from . import config


class OCREngine(Protocol):
    def image_to_text(self, image: Image.Image) -> str:
        ...


class TesseractEngine:
    """Primary v1 OCR backend, via pytesseract + the system Tesseract binary."""

    def __init__(self, tesseract_cmd: str | None = None):
        import pytesseract

        self._pytesseract = pytesseract
        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    def image_to_text(self, image: Image.Image) -> str:
        return self._pytesseract.image_to_string(image)


class EasyOCREngine:
    """Extension point for swapping in easyocr if Tesseract accuracy is poor.

    Not implemented in v1 (would add the `easyocr` + `torch` dependencies,
    which aren't on the approved list yet). To enable: `pip install easyocr`,
    implement image_to_text() below, and set config.OCR_BACKEND = "easyocr".
    """

    def __init__(self):
        raise NotImplementedError(
            "EasyOCR backend is a placeholder extension point, not wired up "
            "in v1. Implement image_to_text() here to enable it."
        )

    def image_to_text(self, image: Image.Image) -> str:
        raise NotImplementedError


def get_engine(backend: str | None = None) -> OCREngine:
    backend = backend or config.settings.ocr_backend
    if backend == "tesseract":
        return TesseractEngine(config.settings.tesseract_cmd)
    if backend == "easyocr":
        return EasyOCREngine()
    raise ValueError(f"Unknown OCR backend: {backend!r}")


_WHITESPACE_RE = re.compile(r"[ \t]+")


def clean_line(line: str) -> str:
    return _WHITESPACE_RE.sub(" ", line.strip())


def extract_candidate_lines(text: str, max_candidates: int = 5) -> list[str]:
    """Return the top non-trivial, cleaned lines of OCR'd text, in order.

    The quest name usually appears near the top of the captured region, but
    trader names or UI chrome can land above it and OCR noise is common, so
    callers should fuzzy-match against several candidate lines rather than
    trusting only the first one.
    """
    candidates: list[str] = []
    for raw_line in text.splitlines():
        line = clean_line(raw_line)
        if len(line) < 3:
            continue
        candidates.append(line)
        if len(candidates) >= max_candidates:
            break
    return candidates


def image_to_text(image: Image.Image, backend: str | None = None) -> str:
    return get_engine(backend).image_to_text(image)
