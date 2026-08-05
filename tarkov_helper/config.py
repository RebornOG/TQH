"""Configuration for Tarkov Quest Helper.

User-editable options (hotkeys, theme, monitor, thresholds, ...) live in
`settings` below and persist to a small JSON file next to the app, so they
can be changed from the in-app Settings dialog -- or by hand -- without
rebuilding the .exe. Anything that isn't meant to be end-user tunable
(cache paths, the API URL) stays a plain module constant.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

# --- App-relative paths (not user settings) ---------------------------------
if getattr(sys, "frozen", False):
    _APP_DIR = Path(sys.executable).resolve().parent
else:
    _APP_DIR = Path(__file__).resolve().parent.parent

SETTINGS_FILE = _APP_DIR / "settings.json"

CACHE_DIR = Path(__file__).resolve().parent / "cache"
QUEST_CACHE_TTL_SECONDS = 24 * 60 * 60  # 24 hours
WIKI_IMAGE_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60  # wiki content changes rarely
MAP_IMAGE_DIR = Path(__file__).resolve().parent / "assets" / "maps"

RECENT_HISTORY_SIZE = 8


@dataclass
class Settings:
    # Hotkeys -- `keyboard` library syntax, e.g. "f9", "ctrl+shift+q".
    capture_hotkey: str = "f9"
    dismiss_hotkey: str = "f10"

    # Screenshot capture, in priority order: capture_region (exact pixel
    # box) > capture_monitor_index (one whole monitor) > None (the full
    # virtual desktop, every monitor combined).
    capture_region: dict | None = None
    capture_monitor_index: int | None = None

    # OCR: "windows" (default, built into Windows 10/11, nothing to install)
    # or "tesseract" (requires a separate Tesseract install; see README).
    tesseract_cmd: str | None = None
    ocr_backend: str = "windows"

    # Fuzzy matching: minimum difflib ratio (0-1) to accept a quest match.
    match_confidence_threshold: float = 0.6

    # Highlight-row detection: the real [r, g, b] of the game's selected-
    # quest row tint, measured via Settings > Calibrate Highlight Color.
    # None until calibrated, in which case highlight.py falls back to a
    # generic guessed color range.
    highlight_color: list[int] | None = None

    # Dashboard placement/appearance
    dashboard_monitor_index: int = 2
    dashboard_fallback_monitor_index: int = 1
    dashboard_size_fraction: float = 0.9
    theme: str = "dark"
    always_on_top: bool = True
    sound_enabled: bool = True

    @classmethod
    def load(cls) -> "Settings":
        if SETTINGS_FILE.exists():
            try:
                raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return cls()
            known_fields = {f.name for f in fields(cls)}
            return cls(**{k: v for k, v in raw.items() if k in known_fields})
        return cls()

    def save(self) -> None:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


settings = Settings.load()
