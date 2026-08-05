"""Image -> text, plus quest-name candidate extraction/cleanup.

Only reads pixels from an already-captured screenshot image. No game
interaction of any kind happens here.
"""

from __future__ import annotations

import re
from typing import Protocol

from PIL import Image

from . import config

# A single OCR'd line of text plus its rendered height in pixels (0 if the
# backend can't report one). Height is what lets us guess "this is probably
# the quest title" -- in the in-game task panel, the selected quest's name
# is rendered in the largest font on screen, larger than any surrounding
# trader/description/UI text.
OcrLine = tuple[str, float]


class OCREngine(Protocol):
    def image_to_text(self, image: Image.Image) -> str:
        ...

    def image_to_lines(self, image: Image.Image) -> list[OcrLine]:
        ...


class WindowsOcrEngine:
    """Default backend: Windows' own OCR engine (Windows.Media.Ocr via winocr).

    Ships as part of Windows 10/11 -- no external binary to install or
    bundle, which is what makes a single-file .exe with zero setup possible.
    """

    def __init__(self, lang: str = "en"):
        import winocr

        self._winocr = winocr
        self._lang = lang

    def _recognize(self, image: Image.Image) -> dict:
        return self._winocr.recognize_pil_sync(image, lang=self._lang)

    def image_to_text(self, image: Image.Image) -> str:
        return self._recognize(image).get("text", "")

    def image_to_lines(self, image: Image.Image) -> list[OcrLine]:
        result = self._recognize(image)
        lines: list[OcrLine] = []
        for line in result.get("lines", []):
            text = line.get("text", "")
            words = line.get("words", [])
            height = max(
                (w.get("bounding_rect", {}).get("height", 0) for w in words),
                default=0.0,
            )
            lines.append((text, float(height)))
        return lines


class TesseractEngine:
    """Optional backend, via pytesseract + a separately-installed Tesseract
    binary. Requires the user to install Tesseract themselves (see README)
    -- kept as an option for anyone who already has it set up and prefers
    it, but WindowsOcrEngine is the zero-setup default.
    """

    def __init__(self, tesseract_cmd: str | None = None):
        import pytesseract

        self._pytesseract = pytesseract
        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    def image_to_text(self, image: Image.Image) -> str:
        return self._pytesseract.image_to_string(image)

    def image_to_lines(self, image: Image.Image) -> list[OcrLine]:
        # pytesseract can report per-word bounding boxes via image_to_data,
        # but grouping words back into lines with a height is more work than
        # this optional/legacy backend warrants -- treat every line as the
        # same height so extract_candidate_lines falls back to top-to-bottom
        # order for this backend instead of size-based ranking.
        return [(line, 0.0) for line in self.image_to_text(image).splitlines()]


class EasyOCREngine:
    """Extension point for swapping in easyocr if accuracy is poor.

    Not implemented in v1 (would add the `easyocr` + `torch` dependencies,
    which aren't on the approved list yet). To enable: `pip install easyocr`,
    implement image_to_text() below, and set config.settings.ocr_backend =
    "easyocr".
    """

    def __init__(self):
        raise NotImplementedError(
            "EasyOCR backend is a placeholder extension point, not wired up "
            "in v1. Implement image_to_text() here to enable it."
        )

    def image_to_text(self, image: Image.Image) -> str:
        raise NotImplementedError

    def image_to_lines(self, image: Image.Image) -> list[OcrLine]:
        raise NotImplementedError


def get_engine(backend: str | None = None) -> OCREngine:
    backend = backend or config.settings.ocr_backend
    if backend == "windows":
        return WindowsOcrEngine()
    if backend == "tesseract":
        return TesseractEngine(config.settings.tesseract_cmd)
    if backend == "easyocr":
        return EasyOCREngine()
    raise ValueError(f"Unknown OCR backend: {backend!r}")


_WHITESPACE_RE = re.compile(r"[ \t]+")


def clean_line(line: str) -> str:
    return _WHITESPACE_RE.sub(" ", line.strip())


def extract_candidate_lines(lines: list[OcrLine], max_candidates: int = 20) -> list[str]:
    """Return cleaned candidate lines, largest-text-first.

    The quest name is usually the biggest text in the captured panel (the
    game renders the selected quest's title larger than trader names,
    descriptions, or other UI chrome), so ranking by reported line height
    puts the real title candidate first even when it isn't the topmost
    line in reading order. Lines with no height info (e.g. the Tesseract
    backend) keep their original top-to-bottom order via a stable sort.
    """
    cleaned: list[OcrLine] = []
    for text, height in lines:
        line = clean_line(text)
        if len(line) < 3:
            continue
        cleaned.append((line, height))

    cleaned.sort(key=lambda item: item[1], reverse=True)
    return [line for line, _height in cleaned[:max_candidates]]


def image_to_text(image: Image.Image, backend: str | None = None) -> str:
    return get_engine(backend).image_to_text(image)


def image_to_lines(image: Image.Image, backend: str | None = None) -> list[OcrLine]:
    return get_engine(backend).image_to_lines(image)
