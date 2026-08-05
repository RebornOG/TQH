"""System tray icon: status at a glance and quick actions without keeping
the dashboard window open.

pystray runs its own event loop on a background thread (via run_detached(),
meant exactly for pairing with another toolkit's mainloop -- here, Tk's).
Tk itself is not thread-safe, so this module never touches dashboard/Tk
state directly: every action is a plain callback supplied by main.py, which
is responsible for marshaling the actual work back onto the Tk thread
(typically via root.after()). This module only owns pystray's own icon/menu
state, which is safe to read/write from its own thread.
"""

from __future__ import annotations

from typing import Callable

import pystray
from PIL import ImageDraw

from . import theme as theme_module
from .overlay import _build_app_icon

_STATUS_DOT_KEYS = {
    "idle": None,
    "capturing": "warning",
    "matched": "success",
    "error": "error",
}

_APP_NAME = "Tarkov Quest Helper"


def _build_tray_image(theme_name: str, status_key: str):
    t = theme_module.get_theme(theme_name)
    img = _build_app_icon(t, size=64).convert("RGBA")

    color_key = _STATUS_DOT_KEYS.get(status_key)
    if color_key:
        draw = ImageDraw.Draw(img)
        r = 13
        cx = cy = img.width - r - 1
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=t[color_key],
                     outline=t["card"], width=3)
    return img


class TrayIcon:
    """Thin wrapper around pystray.Icon with the app's menu/status baked in."""

    def __init__(
        self,
        *,
        on_toggle_window: Callable[[], None],
        on_capture: Callable[[], None],
        on_clear: Callable[[], None],
        on_toggle_pin: Callable[[], None],
        on_toggle_theme: Callable[[], None],
        on_settings: Callable[[], None],
        on_quit: Callable[[], None],
        is_window_visible: Callable[[], bool],
        is_pinned: Callable[[], bool],
        initial_theme: str = "dark",
    ):
        self._is_window_visible = is_window_visible
        self._is_pinned = is_pinned
        self._theme_name = initial_theme
        self._status_key = "idle"
        self._status_text = "Idle"

        menu = pystray.Menu(
            pystray.MenuItem(
                lambda _item: "Hide Dashboard" if self._is_window_visible() else "Show Dashboard",
                self._handler(on_toggle_window),
                default=True,
            ),
            pystray.MenuItem("Capture Now", self._handler(on_capture)),
            pystray.MenuItem("Clear", self._handler(on_clear)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                lambda _item: "Unpin" if self._is_pinned() else "Pin (always on top)",
                self._handler(on_toggle_pin),
            ),
            pystray.MenuItem("Toggle Theme", self._handler(on_toggle_theme)),
            pystray.MenuItem("Settings...", self._handler(on_settings)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._handler(on_quit)),
        )

        self._icon = pystray.Icon(
            "TarkovQuestHelper",
            _build_tray_image(self._theme_name, self._status_key),
            f"{_APP_NAME} -- Idle",
            menu=menu,
        )

    @staticmethod
    def _handler(callback: Callable[[], None]):
        def _run(_icon, _item):
            callback()
        return _run

    def run_detached(self) -> None:
        """Start the tray icon on its own background thread.

        Call this after the Tk root exists but before (or interleaved with)
        entering mainloop() -- it does not block.
        """
        self._icon.run_detached()

    def stop(self) -> None:
        self._icon.stop()

    def set_theme(self, theme_name: str) -> None:
        self._theme_name = theme_name
        self._refresh_image()

    def set_status(self, status_key: str, text: str) -> None:
        self._status_key = status_key
        self._status_text = text
        self._icon.title = f"{_APP_NAME} -- {text}"
        self._refresh_image()

    def notify(self, message: str, title: str | None = None) -> None:
        if pystray.Icon.HAS_NOTIFICATION:
            try:
                self._icon.notify(message, title or _APP_NAME)
            except OSError:
                pass

    def _refresh_image(self) -> None:
        self._icon.icon = _build_tray_image(self._theme_name, self._status_key)
