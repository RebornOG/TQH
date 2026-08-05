"""Detect Tarkov's own "highlighted/selected" row tint in a capture, so OCR
can be pointed at exactly the quest you have selected instead of guessing
from text size across the whole screen.

The in-game task list tints the highlighted row with a muted yellow-olive
overlay (visible in the "SIDE" quest list even before opening a specific
quest's detail panel). This scans a downscaled copy of the capture for a
horizontal band matching that tint and returns its bounding box in the
original image's pixel coordinates, so the caller can crop + OCR just that
row -- directly identifying the one quest among several that you actually
have selected, without needing a manually configured capture region.

This is a best-effort color heuristic, not a UI-aware feature: a future
game UI update could shift the exact tint and need these thresholds
retuned. It's meant to run *before* falling back to whole-image, largest-
text-first OCR (see main.py), not replace that fallback.
"""

from __future__ import annotations

import colorsys

from PIL import Image

from . import config

# Generic guessed HSV thresholds for a muted yellow-olive row-highlight
# tint, used until the real color is calibrated (Settings > Calibrate
# Highlight Color). Deliberately wide -- screen capture compression,
# monitor color profiles, and the game's own brightness/gamma settings all
# shift the exact values, and a false negative (falls back to the old
# behavior) is a much smaller problem than a false positive (crops to the
# wrong row).
_DEFAULT_HUE_RANGE = (32.0, 72.0)   # degrees: yellow -> olive
_DEFAULT_SAT_RANGE = (0.10, 0.65)   # muted tint, not vivid/saturated yellow
_DEFAULT_VAL_RANGE = (0.12, 0.60)   # darkened, blended into the dark UI

# Tolerance band built around a *calibrated* color (measured from an actual
# click on the user's own screen via the color picker) -- tighter than the
# generic guess above since it's centered on a real, known-correct value.
_CALIBRATED_HUE_TOLERANCE = 14.0
_CALIBRATED_SAT_TOLERANCE = 0.22
_CALIBRATED_VAL_TOLERANCE = 0.20

_ANALYSIS_WIDTH = 480         # downscale before scanning -- speed, not precision
_COLUMN_STEP = 2              # sample every other column at the analysis width
_MIN_ROW_MATCH_FRACTION = 0.35  # fraction of a sampled row that must match
_MIN_BAND_HEIGHT_PX = 4       # ignore single-pixel-line noise at analysis scale
_BAND_PADDING_FRACTION = 0.15  # extra vertical margin around the detected band


def _active_ranges() -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    calibrated = config.settings.highlight_color
    if not calibrated or len(calibrated) != 3:
        return _DEFAULT_HUE_RANGE, _DEFAULT_SAT_RANGE, _DEFAULT_VAL_RANGE

    r, g, b = calibrated
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    hue = h * 360
    return (
        (hue - _CALIBRATED_HUE_TOLERANCE, hue + _CALIBRATED_HUE_TOLERANCE),
        (max(0.0, s - _CALIBRATED_SAT_TOLERANCE), min(1.0, s + _CALIBRATED_SAT_TOLERANCE)),
        (max(0.0, v - _CALIBRATED_VAL_TOLERANCE), min(1.0, v + _CALIBRATED_VAL_TOLERANCE)),
    )


def _matches_highlight(r: int, g: int, b: int, ranges) -> bool:
    hue_range, sat_range, val_range = ranges
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    hue = h * 360
    return (
        hue_range[0] <= hue <= hue_range[1]
        and sat_range[0] <= s <= sat_range[1]
        and val_range[0] <= v <= val_range[1]
    )


def find_highlighted_band(
    image: Image.Image, exclude_rect: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) of the highlighted row in `image`'s
    own pixel coordinates, spanning the full width (the tint spans the
    whole row, across every column of the task list). None if no
    sufficiently confident band is found.

    exclude_rect, if given (in the same pixel coordinates as `image`), is
    blanked out before scanning. This exists specifically because this
    app's own dashboard uses a muted gold/khaki accent color for badge
    backgrounds that falls inside the same hue/sat/val range as the game's
    row highlight -- if the always-on-top dashboard is visible in the
    capture (the common case), it can otherwise false-positive match
    against its own UI instead of the game.
    """
    if image.width == 0 or image.height == 0:
        return None

    scale = min(1.0, _ANALYSIS_WIDTH / image.width)
    small = image.convert("RGB").resize(
        (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
    )

    if exclude_rect:
        from PIL import ImageDraw

        ex_left, ex_top, ex_right, ex_bottom = (int(c * scale) for c in exclude_rect)
        ImageDraw.Draw(small).rectangle(
            [ex_left, ex_top, ex_right, ex_bottom], fill=(32, 32, 32)
        )

    pixels = small.load()
    w, h = small.size
    sampled_columns = max(1, len(range(0, w, _COLUMN_STEP)))
    ranges = _active_ranges()

    row_scores = []
    for y in range(h):
        matches = sum(
            1 for x in range(0, w, _COLUMN_STEP) if _matches_highlight(*pixels[x, y], ranges)
        )
        row_scores.append(matches / sampled_columns)

    best_start, best_end = -1, -1
    run_start = None
    for y, score in enumerate(row_scores + [0.0]):
        if score >= _MIN_ROW_MATCH_FRACTION:
            if run_start is None:
                run_start = y
        elif run_start is not None:
            if (y - run_start) > (best_end - best_start):
                best_start, best_end = run_start, y
            run_start = None

    if best_start < 0 or (best_end - best_start) < _MIN_BAND_HEIGHT_PX:
        return None

    pad = max(1, int((best_end - best_start) * _BAND_PADDING_FRACTION))
    top = max(0, int((best_start - pad) / scale))
    bottom = min(image.height, int((best_end + pad) / scale))
    return 0, top, image.width, bottom


def save_debug_overlay(
    image: Image.Image, band: tuple[int, int, int, int] | None, path,
    exclude_rect: tuple[int, int, int, int] | None = None,
) -> None:
    """Save a downscaled copy of `image` with the detected band (if any)
    and the excluded region (if any) drawn on top, so what this module
    actually saw can be checked visually instead of guessed at blind.
    """
    from PIL import ImageDraw

    preview = image.convert("RGB")
    max_dim = 1600
    if max(preview.size) > max_dim:
        ratio = max_dim / max(preview.size)
        preview = preview.resize((max(1, int(preview.width * ratio)), max(1, int(preview.height * ratio))))
        sx = sy = ratio
    else:
        sx = sy = 1.0

    draw = ImageDraw.Draw(preview)
    if exclude_rect:
        left, top, right, bottom = (c * sx for c in exclude_rect)
        draw.rectangle([left, top, right, bottom], outline=(80, 80, 255), width=4)
    if band:
        left, top, right, bottom = (c * sx for c in band)
        draw.rectangle([left, top, right, bottom], outline=(255, 40, 40), width=4)

    path.parent.mkdir(parents=True, exist_ok=True)
    preview.save(path)
