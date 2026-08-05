"""Screenshot capture.

Uses `mss` to grab a screenshot exactly like an OS-level PrintScreen would --
this module never touches the game process, its memory, or its window
handle. It only reads pixels off the screen.
"""

from __future__ import annotations

from PIL import Image
import mss

from . import config


def capture_screen(region: dict | None = None) -> Image.Image:
    """Capture the screen (or a region) and return it as a PIL Image.

    region: optional dict with keys top/left/width/height (mss format).
    Falls back, in order, to config.settings.capture_region (an exact
    pixel box), then config.settings.capture_monitor_index (one whole
    monitor), then the full virtual desktop (all monitors combined) --
    NOT just "monitor 1", since the game could be running on any monitor
    and guessing wrong would silently OCR the wrong screen entirely.
    """
    if region is None:
        region = config.settings.capture_region
    if region is None and config.settings.capture_monitor_index is not None:
        region = get_monitor_rect(config.settings.capture_monitor_index)

    with mss.mss() as sct:
        monitor = region if region is not None else sct.monitors[0]
        raw = sct.grab(monitor)
        return Image.frombytes("RGB", raw.size, raw.rgb)


def get_virtual_desktop_rect() -> dict:
    """Bounding box of all monitors combined (mss index 0)."""
    with mss.mss() as sct:
        return sct.monitors[0]


def load_image(path: str) -> Image.Image:
    """Load an image from disk (used for the hardcoded test-image pipeline)."""
    return Image.open(path).convert("RGB")


def list_monitors() -> list[dict]:
    """Return per-monitor geometry/info, 1-indexed to match get_monitor_rect.

    mss does not guarantee the primary monitor is index 1 -- enumeration
    order depends on the OS/drivers. Use this (or `--list-monitors` on the
    CLI, or the Settings dialog's monitor picker) to find the right index
    rather than assuming.
    """
    with mss.mss() as sct:
        return sct.monitors[1:]


def get_monitor_rect(index: int) -> dict:
    """Return {top, left, width, height} for the given mss monitor index.

    Index 1 is the primary monitor, 2 the next one, etc. (mss's index 0 is
    the bounding box of all monitors combined, not a real display).
    """
    with mss.mss() as sct:
        monitors = sct.monitors
        if index < 1 or index >= len(monitors):
            raise ValueError(
                f"Monitor index {index} not available; "
                f"{len(monitors) - 1} monitor(s) detected (valid indices: "
                f"1..{len(monitors) - 1})."
            )
        return monitors[index]
