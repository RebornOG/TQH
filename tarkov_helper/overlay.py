"""Dashboard window rendering + the in-app Settings/preview dialogs.

Pure display code -- reads nothing from and sends nothing to the game. The
dashboard opens once at startup on the configured monitor and stays open,
updating its content in place as quests are captured or searched for.

Styled to read as Tarkov UI (gunmetal/gold-on-black, angular panels, HUD
brackets) rather than a generic app -- colors come from theme.py, which was
pulled from tarkov.dev's own site CSS.
"""

from __future__ import annotations

import json
import math
import threading
import tkinter as tk
import webbrowser
from dataclasses import dataclass, field
from tkinter import messagebox, ttk
from typing import Callable

from PIL import Image, ImageDraw, ImageTk

from . import capture, config, progress
from . import theme as theme_module


@dataclass
class QuestView:
    """Everything the dashboard needs to render, decoupled from API/OCR shapes."""

    recognized: bool
    quest_id: str | None = None
    quest_name: str = ""
    trader_name: str | None = None
    match_confidence: float = 0.0
    min_player_level: int | None = None
    kappa_required: bool = False
    lightkeeper_required: bool = False
    objectives: list[tuple[str, str]] = field(default_factory=list)  # (type, description)
    required_items: list[str] = field(default_factory=list)
    map_name: str | None = None
    map_image_path: str | None = None
    location_images: list[dict[str, str]] = field(default_factory=list)
    unlocks_next: list[str] = field(default_factory=list)
    wiki_link: str | None = None
    not_recognized_reason: str = "Quest not recognized"
    raw_ocr_text: str = ""
    debug_capture_path: str | None = None


_STATUS_COLOR_KEYS = {
    "idle": "muted",
    "capturing": "warning",
    "matched": "success",
    "error": "error",
}

_MAX_OBJECTIVE_ROWS = 6
_MAX_WIKI_THUMBS = 4
_WIKI_THUMB_SIZE = (220, 150)
_SIDEBAR_WIDTH = 250


# Small generated tones rather than winsound.Beep() -- Beep() is a raw
# system-speaker square wave with no volume control (always harsh, always
# loud). These are real WAV tones instead: a single pure sine with a gentle
# pitch glide and a soft exponential decay, quiet by default -- closer to a
# subtle notification "tick" than an alert beep. Filenames carry a version
# suffix so a tuning change here doesn't silently keep serving old,
# already-cached (louder/harsher) audio from an earlier build.
_SOUND_SPECS = {
    # (filename, start_freq_hz, end_freq_hz, duration_s, peak_amplitude)
    "match": ("match_v2.wav", 520.0, 700.0, 0.13, 0.09),
    "error": ("error_v2.wav", 480.0, 340.0, 0.15, 0.08),
}


def _write_tone(path, start_freq: float, end_freq: float, duration: float,
                 amplitude: float, sample_rate: int = 22050) -> None:
    import struct
    import wave

    path.parent.mkdir(parents=True, exist_ok=True)
    n = max(int(sample_rate * duration), 1)
    frames = bytearray()
    phase = 0.0
    for i in range(n):
        frac = i / n
        freq = start_freq + (end_freq - start_freq) * frac
        phase += 2 * math.pi * freq / sample_rate
        attack = min(1.0, i / max(n * 0.2, 1))
        decay = (1 - frac) ** 1.8  # smooth, non-percussive fade-out
        sample = amplitude * attack * decay * math.sin(phase)
        frames += struct.pack("<h", int(max(-1.0, min(1.0, sample)) * 32767))
    with wave.open(str(path), "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sample_rate)
        f.writeframes(bytes(frames))


def _ensure_sound(kind: str):
    spec = _SOUND_SPECS.get(kind)
    if spec is None:
        return None
    filename, start_freq, end_freq, duration, amplitude = spec
    path = config.CACHE_DIR / "sounds" / filename
    if not path.exists():
        try:
            _write_tone(path, start_freq, end_freq, duration, amplitude)
        except OSError:
            return None
    return path


def _play_beep(kind: str) -> None:
    if not config.settings.sound_enabled:
        return
    try:
        import winsound
    except ImportError:
        return

    def _play() -> None:
        path = _ensure_sound(kind)
        if path is None:
            return
        try:
            winsound.PlaySound(str(path), winsound.SND_FILENAME)
        except OSError:
            pass

    threading.Thread(target=_play, daemon=True).start()


def _build_app_icon(t: dict[str, str], size: int = 64) -> Image.Image:
    """A small reticle/scope glyph, drawn procedurally -- no bundled asset."""
    img = Image.new("RGB", (size, size), t["card"])
    draw = ImageDraw.Draw(img)
    cx, cy, r = size // 2, size // 2, size // 2 - max(size // 6, 4)
    w = max(size // 22, 1)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=t["accent"], width=w)
    draw.line([cx - r - w * 3, cy, cx + r + w * 3, cy], fill=t["accent"], width=w)
    draw.line([cx, cy - r - w * 3, cx, cy + r + w * 3], fill=t["accent"], width=w)
    draw.ellipse([cx - w, cy - w, cx + w, cy + w], fill=t["accent"])
    return img


def _draw_view_brackets(canvas: tk.Canvas, size: int, color: str) -> None:
    gap, length, width = 10, 22, 3
    coords = [
        (gap, gap, 1, 1),
        (size - gap, gap, -1, 1),
        (gap, size - gap, 1, -1),
        (size - gap, size - gap, -1, -1),
    ]
    for x, y, dx, dy in coords:
        canvas.create_line(x, y, x + dx * length, y, fill=color, width=width)
        canvas.create_line(x, y, x, y + dy * length, fill=color, width=width)


def _fade_in(window: tk.Toplevel, duration_ms: int = 140, steps: int = 10) -> None:
    """Subtle fade-in for dialogs/popups. No-op if the platform can't do alpha."""
    try:
        window.attributes("-alpha", 0.0)
    except tk.TclError:
        return
    step_delay = max(duration_ms // steps, 1)

    def step(i: int = 0) -> None:
        if not window.winfo_exists():
            return
        try:
            window.attributes("-alpha", min(1.0, (i + 1) / steps))
        except tk.TclError:
            return
        if i + 1 < steps:
            window.after(step_delay, lambda: step(i + 1))

    step()


class QuestDashboard:
    """Owns the single persistent Tk window for the app's lifetime."""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Tarkov Quest Helper")
        self.root.minsize(760, 540)

        self.style = ttk.Style(self.root)
        self.style.theme_use("clam")

        self._recent_names: list[str] = self._load_recent()
        self._map_photo: ImageTk.PhotoImage | None = None
        self._icon_photo: ImageTk.PhotoImage | None = None
        self._sidebar_icon_photo: ImageTk.PhotoImage | None = None
        self._current_view: QuestView | None = None
        self._debug_visible = False
        self._current_status_key = "idle"
        self._pulse_on = False
        self._pending_from_recent = False

        # Callbacks main.py wires up after construction.
        self.on_search: Callable[[str], None] | None = None
        self.on_hotkeys_changed: Callable[[], None] | None = None
        self.on_preview_request: Callable[[dict, "ImagePreview"], None] | None = None
        self.on_status_changed: Callable[[str, str], None] | None = None  # (key, text)
        self.on_theme_changed: Callable[[str], None] | None = None
        self.on_reset_progress: Callable[[], None] | None = None
        self.on_quest_completed_changed: Callable[[], None] | None = None

        self._map_max_size = self._compute_geometry()
        self._build_widgets()
        self.apply_theme()
        self.apply_topmost()
        self.show_idle()

        self.root.bind("<Configure>", self._on_resize)

    # -- persistence: recent quests ------------------------------------

    def _recent_cache_path(self):
        return config.CACHE_DIR / "recent_quests.json"

    def _load_recent(self) -> list[str]:
        path = self._recent_cache_path()
        if not path.exists():
            return []
        try:
            names = json.loads(path.read_text(encoding="utf-8"))
            return [n for n in names if isinstance(n, str)][: config.RECENT_HISTORY_SIZE]
        except (OSError, json.JSONDecodeError):
            return []

    def _save_recent(self) -> None:
        config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            self._recent_cache_path().write_text(json.dumps(self._recent_names), encoding="utf-8")
        except OSError:
            pass

    def _remember_recent(self, name: str) -> None:
        self._recent_names = [name] + [n for n in self._recent_names if n != name]
        self._recent_names = self._recent_names[: config.RECENT_HISTORY_SIZE]
        self._refresh_recent_listbox()
        self._save_recent()

    def _refresh_recent_listbox(self) -> None:
        self._recent_listbox.delete(0, "end")
        for name in self._recent_names:
            self._recent_listbox.insert("end", name)

    def update_progress_counters(
        self, kappa_seen: int, kappa_total: int, lightkeeper_seen: int, lightkeeper_total: int,
    ) -> None:
        """Self-reported: counts quests looked up in this tool, not actual
        in-game completion (see progress.py).
        """
        self._kappa_label.configure(text=f"KAPPA        {kappa_seen}/{kappa_total} done")
        self._lightkeeper_label.configure(
            text=f"LIGHTKEEPER  {lightkeeper_seen}/{lightkeeper_total} done"
        )

    def reset_progress(self) -> None:
        """Clear self-reported progress and recent-quest history (e.g. new wipe)."""
        progress.reset_all()
        self._recent_names = []
        self._refresh_recent_listbox()
        self._save_recent()
        if self.on_reset_progress:
            self.on_reset_progress()

    # -- placement -----------------------------------------------------

    def _compute_geometry(self) -> tuple[int, int]:
        try:
            rect = capture.get_monitor_rect(config.settings.dashboard_monitor_index)
        except ValueError as exc:
            print(f"[overlay] {exc} Falling back to monitor "
                  f"{config.settings.dashboard_fallback_monitor_index}.")
            rect = capture.get_monitor_rect(config.settings.dashboard_fallback_monitor_index)

        width = int(rect["width"] * config.settings.dashboard_size_fraction)
        height = int(rect["height"] * config.settings.dashboard_size_fraction)
        x = rect["left"] + (rect["width"] - width) // 2
        y = rect["top"] + (rect["height"] - height) // 2
        self.root.geometry(f"{width}x{height}+{x}+{y}")

        content_width = width - _SIDEBAR_WIDTH - 100
        return content_width, int(height * 0.32)

    def reposition(self) -> None:
        self._map_max_size = self._compute_geometry()

    def apply_topmost(self) -> None:
        self.root.attributes("-topmost", config.settings.always_on_top)
        if hasattr(self, "_pin_btn"):
            self._pin_btn.configure(text="■  PINNED" if config.settings.always_on_top
                                     else "□  UNPINNED")

    # -- widget construction (built once, updated in place) ----------------

    def _card(self, parent: tk.Widget, accent_key: str = "accent") -> tuple[tk.Frame, tk.Frame]:
        """A left-accent-strip card: returns (outer_row, content_frame)."""
        row = tk.Frame(parent)
        strip = tk.Frame(row, width=4)
        strip.pack(side="left", fill="y")
        content = tk.Frame(row)
        content.pack(side="left", fill="both", expand=True, padx=(14, 0))
        row._strip = strip  # stash for theming
        row._accent_key = accent_key
        return row, content

    def _build_widgets(self) -> None:
        main_row = tk.Frame(self.root)
        main_row.pack(fill="both", expand=True)

        self._sidebar = self._build_sidebar(main_row)
        self._sidebar.pack(side="left", fill="y")

        self._divider = tk.Frame(main_row, width=2)
        self._divider.pack(side="left", fill="y")

        content = tk.Frame(main_row)
        content.pack(side="left", fill="both", expand=True)
        self._content = content

        self._status_bar = tk.Frame(content)
        self._status_bar.pack(fill="x")
        status_inner = tk.Frame(self._status_bar)
        status_inner.pack(fill="x", padx=24, pady=16)

        self._status_dot = tk.Canvas(status_inner, width=10, height=10, highlightthickness=0)
        self._status_dot.pack(side="left")
        self._status_dot_id = self._status_dot.create_oval(1, 1, 9, 9, outline="")

        self._status_label = tk.Label(status_inner, text="", font=("Segoe UI", 10, "bold"))
        self._status_label.pack(side="left", padx=(10, 0))

        self._debug_capture_path: str | None = None
        self._debug_capture_btn = tk.Button(
            status_inner, text="DEBUG CAPTURE", relief="flat", bd=0, cursor="hand2",
            command=self._open_debug_capture, font=("Segoe UI", 9, "bold"), padx=10, pady=3,
            state="disabled",
        )
        self._debug_capture_btn.pack(side="right")

        self._body = tk.Frame(content)
        self._body.pack(fill="both", expand=True, padx=24, pady=(6, 20))

        self._idle_frame = self._build_idle_frame(self._body)
        self._capturing_frame = self._build_capturing_frame(self._body)
        self._not_recognized_frame = self._build_not_recognized_frame(self._body)
        self._quest_frame = self._build_quest_frame(self._body)

    def _build_sidebar(self, parent: tk.Frame) -> tk.Frame:
        sidebar = tk.Frame(parent, width=_SIDEBAR_WIDTH)
        sidebar.pack_propagate(False)

        top = tk.Frame(sidebar)
        top.pack(fill="x", padx=18, pady=(20, 4))
        self._sidebar_icon_label = tk.Label(top, borderwidth=0)
        self._sidebar_icon_label.pack(side="left")
        tk.Label(top, text="TARKOV\nQUEST HELPER", font=("Segoe UI Semibold", 11, "bold"),
                 justify="left", anchor="w").pack(side="left", padx=(10, 0))

        self._sidebar_divider1 = tk.Frame(sidebar, height=2)
        self._sidebar_divider1.pack(fill="x", padx=18, pady=(14, 16))

        search_wrap = tk.Frame(sidebar)
        search_wrap.pack(fill="x", padx=18)
        self._search_var = tk.StringVar()
        self._search_entry = tk.Entry(
            search_wrap, textvariable=self._search_var, relief="flat", bd=0,
            font=("Segoe UI", 10), highlightthickness=1,
        )
        self._search_entry.pack(fill="x", ipady=7, ipadx=6)
        self._search_entry.bind("<Return>", lambda _e: self._submit_search())

        self._search_btn = tk.Button(
            search_wrap, text="SEARCH QUEST", relief="flat", bd=0, cursor="hand2",
            command=self._submit_search, font=("Segoe UI", 9, "bold"), pady=7,
        )
        self._search_btn.pack(fill="x", pady=(8, 0))

        progress_label_row = tk.Frame(sidebar)
        progress_label_row.pack(fill="x", padx=18, pady=(20, 6))
        tk.Label(progress_label_row, text="PROGRESS", font=("Segoe UI", 9, "bold")).pack(
            side="left"
        )
        self._progress_section_label = progress_label_row.winfo_children()[0]

        progress_wrap = tk.Frame(sidebar)
        progress_wrap.pack(fill="x", padx=18)
        self._kappa_label = tk.Label(
            progress_wrap, text="KAPPA        --/-- done", font=("Segoe UI", 10), anchor="w"
        )
        self._kappa_label.pack(fill="x", pady=(0, 2))
        self._lightkeeper_label = tk.Label(
            progress_wrap, text="LIGHTKEEPER  --/-- done", font=("Segoe UI", 10), anchor="w"
        )
        self._lightkeeper_label.pack(fill="x")

        recent_label_row = tk.Frame(sidebar)
        recent_label_row.pack(fill="x", padx=18, pady=(20, 6))
        tk.Label(recent_label_row, text="RECENT QUESTS", font=("Segoe UI", 9, "bold")).pack(
            side="left"
        )
        self._recent_label = recent_label_row.winfo_children()[0]

        recent_wrap = tk.Frame(sidebar)
        recent_wrap.pack(fill="both", expand=True, padx=18)
        self._recent_listbox = tk.Listbox(
            recent_wrap, relief="flat", bd=0, highlightthickness=0,
            font=("Segoe UI", 10), activestyle="none", selectmode="browse",
        )
        self._recent_listbox.pack(fill="both", expand=True)
        self._recent_listbox.bind("<<ListboxSelect>>", self._on_recent_listbox_select)
        self._refresh_recent_listbox()

        bottom = tk.Frame(sidebar)
        bottom.pack(fill="x", padx=18, pady=18, side="bottom")
        self._sidebar_divider2 = tk.Frame(sidebar)
        self._sidebar_divider2.pack(fill="x", padx=18, pady=(0, 0), side="bottom")

        self._pin_btn = self._sidebar_button(bottom, "PIN", self.toggle_pin)
        self._pin_btn.pack(fill="x", pady=(0, 6))
        self._theme_btn = self._sidebar_button(bottom, "TOGGLE THEME", self.toggle_theme)
        self._theme_btn.pack(fill="x", pady=(0, 6))
        self._settings_btn = self._sidebar_button(bottom, "⚙ SETTINGS", self.open_settings)
        self._settings_btn.pack(fill="x")

        return sidebar

    def _sidebar_button(self, parent: tk.Frame, text: str, command) -> tk.Button:
        btn = tk.Button(
            parent, text=text, relief="flat", bd=0, cursor="hand2", command=command,
            font=("Segoe UI", 9, "bold"), pady=8,
        )
        self._bind_hover(btn, "button_bg", "button_hover")
        return btn

    def _bind_hover(self, widget: tk.Widget, normal_key: str, hover_key: str) -> None:
        widget.bind("<Enter>", lambda _e: widget.configure(bg=self._theme[hover_key]))
        widget.bind("<Leave>", lambda _e: widget.configure(bg=self._theme[normal_key]))

    def _build_idle_frame(self, parent: tk.Frame) -> tk.Frame:
        f = tk.Frame(parent)
        inner = tk.Frame(f)
        inner.pack(expand=True)

        self._idle_canvas = tk.Canvas(inner, width=140, height=140, highlightthickness=0)
        self._idle_canvas.pack()

        self._idle_heading = tk.Label(inner, text="AWAITING CAPTURE", font=("Segoe UI", 16, "bold"))
        self._idle_heading.pack(pady=(16, 4))
        self._idle_hint = tk.Label(inner, text="", font=("Segoe UI", 10), justify="center")
        self._idle_hint.pack()
        return f

    def _build_capturing_frame(self, parent: tk.Frame) -> tk.Frame:
        f = tk.Frame(parent)
        inner = tk.Frame(f)
        inner.pack(expand=True)
        tk.Label(inner, text="SCANNING...", font=("Segoe UI", 16, "bold")).pack(pady=(0, 14))
        self._progress = ttk.Progressbar(
            inner, mode="indeterminate", length=280, style="Accent.Horizontal.TProgressbar",
        )
        self._progress.pack()
        return f

    def _build_not_recognized_frame(self, parent: tk.Frame) -> tk.Frame:
        f = tk.Frame(parent)
        row, content = self._card(f, "error")
        row.pack(fill="x", anchor="n")
        self._nr_card_row = row

        self._nr_heading = tk.Label(content, text="TARGET NOT IDENTIFIED",
                                     font=("Segoe UI", 15, "bold"), anchor="w", justify="left")
        self._nr_heading.pack(fill="x", pady=(10, 4))

        self._nr_label = tk.Label(content, text="", font=("Segoe UI", 11), anchor="w",
                                   justify="left", wraplength=1)
        self._nr_label.pack(fill="x", pady=(0, 10))

        self._nr_debug_btn = tk.Button(
            content, text="SHOW OCR TEXT", relief="flat", bd=0, cursor="hand2",
            command=self._toggle_debug, font=("Segoe UI", 9, "bold"), padx=10, pady=4,
        )
        self._nr_debug_btn.pack(anchor="w", pady=(0, 10))

        self._nr_debug_text = tk.Text(content, height=8, wrap="word", relief="flat", borderwidth=0)
        self._nr_debug_text.configure(state="disabled")
        # not packed until toggled
        return f

    def _build_quest_frame(self, parent: tk.Frame) -> tk.Frame:
        f = tk.Frame(parent)
        canvas = tk.Canvas(f, highlightthickness=0)
        scrollbar = ttk.Scrollbar(f, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._quest_canvas = canvas

        scroll_frame = tk.Frame(canvas)
        self._quest_scroll_frame = scroll_frame
        window_id = canvas.create_window((0, 0), window=scroll_frame, anchor="nw")

        def _on_frame_configure(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _on_canvas_configure(e):
            canvas.itemconfig(window_id, width=e.width)

        scroll_frame.bind("<Configure>", _on_frame_configure)
        canvas.bind("<Configure>", _on_canvas_configure)
        canvas.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

        # --- header card: title + badges + confidence pill ---
        header_row, header_content = self._card(scroll_frame, "accent")
        header_row.pack(fill="x", pady=(0, 14))

        title_row = tk.Frame(header_content)
        title_row.pack(fill="x", pady=(10, 6))
        self._quest_title = tk.Label(title_row, text="", font=("Segoe UI", 22, "bold"),
                                      anchor="w", justify="left", wraplength=1)
        self._quest_title.pack(side="left", fill="x", expand=True)
        self._confidence_badge = tk.Label(title_row, text="", font=("Segoe UI", 9, "bold"),
                                           padx=8, pady=3)
        self._confidence_badge.pack(side="right", anchor="ne")

        badges_row = tk.Frame(header_content)
        badges_row.pack(fill="x", pady=(0, 12))
        self._trader_badge = self._make_badge(badges_row)
        self._level_badge = self._make_badge(badges_row)
        self._kappa_badge = self._make_badge(badges_row)
        self._lk_badge = self._make_badge(badges_row)

        complete_row = tk.Frame(header_content)
        complete_row.pack(fill="x", pady=(0, 12))
        # Self-reported only -- this app never reads game state, so this is
        # a manual bookkeeping button, not real completion detection.
        self._complete_btn = tk.Button(
            complete_row, text="MARK COMPLETE", relief="flat", bd=0, cursor="hand2",
            command=self._toggle_quest_complete, font=("Segoe UI", 9, "bold"), padx=14, pady=7,
        )
        self._complete_btn.pack(side="left")

        # --- objectives card ---
        obj_row, obj_content = self._card(scroll_frame, "accent")
        obj_row.pack(fill="x", pady=(0, 14))
        tk.Label(obj_content, text="OBJECTIVES", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(10, 8)
        )
        self._objective_rows = []
        for _ in range(_MAX_OBJECTIVE_ROWS):
            row_f = tk.Frame(obj_content)
            tag = tk.Label(row_f, text="", font=("Consolas", 8, "bold"), padx=6, pady=2)
            tag.pack(side="left", anchor="n", padx=(0, 8), pady=(2, 6))
            desc = tk.Label(row_f, text="", font=("Segoe UI", 11), anchor="w",
                             justify="left", wraplength=1)
            desc.pack(side="left", fill="x", expand=True, pady=(0, 6))
            self._objective_rows.append((row_f, tag, desc))
        self._obj_content = obj_content

        # --- items needed card ---
        self._items_row, items_content = self._card(scroll_frame, "warning")
        tk.Label(items_content, text="ITEMS NEEDED", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(10, 6)
        )
        self._items_label = tk.Label(items_content, text="", font=("Segoe UI", 11),
                                      anchor="w", justify="left", wraplength=1)
        self._items_label.pack(fill="x", pady=(0, 10))

        # --- unlocks next card ---
        self._unlocks_row, unlocks_content = self._card(scroll_frame, "success")
        tk.Label(unlocks_content, text="UNLOCKS NEXT", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(10, 6)
        )
        self._unlocks_label = tk.Label(unlocks_content, text="", font=("Segoe UI", 11),
                                        anchor="w", justify="left", wraplength=1)
        self._unlocks_label.pack(fill="x", pady=(0, 10))

        # --- map card ---
        map_row, map_content = self._card(scroll_frame, "accent")
        self._map_row = map_row
        map_row.pack(fill="x", pady=(0, 14))
        tk.Label(map_content, text="LOCATION", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(10, 6)
        )
        self._map_name_label = tk.Label(map_content, text="", font=("Segoe UI", 11),
                                         anchor="w", justify="left")
        self._map_name_label.pack(fill="x")
        self._map_label = tk.Label(map_content, borderwidth=0)
        self._map_label.pack(pady=(8, 0), anchor="w")

        self._wiki_images_heading = tk.Label(
            map_content, text="WIKI GUIDE IMAGES (CLICK TO PREVIEW)", font=("Segoe UI", 9, "bold"),
        )
        self._wiki_thumb_frame = tk.Frame(map_content)
        self._wiki_thumbs: list[tk.Label] = []
        self._wiki_thumb_photos: list[ImageTk.PhotoImage] = []
        for _ in range(_MAX_WIKI_THUMBS):
            lbl = tk.Label(self._wiki_thumb_frame, borderwidth=0, cursor="hand2")
            self._wiki_thumbs.append(lbl)
        self._map_content = map_content

        # --- actions ---
        actions = tk.Frame(scroll_frame)
        actions.pack(fill="x", pady=(0, 10))
        self._copy_btn = self._action_button(actions, "COPY BRIEF", self._copy_brief)
        self._copy_btn.pack(side="left")
        self._wiki_btn = self._action_button(actions, "OPEN WIKI", self._open_wiki)
        self._wiki_btn.pack(side="left", padx=(8, 0))
        self._action_button(actions, "CLEAR", self.show_idle).pack(side="right")

        return f

    def _make_badge(self, parent: tk.Frame) -> tk.Label:
        return tk.Label(parent, text="", font=("Segoe UI", 9, "bold"), padx=8, pady=3)

    def _action_button(self, parent: tk.Frame, text: str, command) -> tk.Button:
        btn = tk.Button(
            parent, text=text, relief="flat", bd=0, cursor="hand2", command=command,
            font=("Segoe UI", 9, "bold"), padx=14, pady=7,
        )
        self._bind_hover(btn, "button_bg", "button_hover")
        return btn

    def _on_mousewheel(self, event: tk.Event) -> None:
        if self._quest_frame.winfo_ismapped():
            self._quest_canvas.yview_scroll(int(-event.delta / 120), "units")

    # -- styling -------------------------------------------------------

    def apply_theme(self) -> None:
        t = theme_module.get_theme(config.settings.theme)
        self._theme = t
        self.root.configure(bg=t["bg"])

        self._icon_photo = ImageTk.PhotoImage(_build_app_icon(t))
        self.root.iconphoto(True, self._icon_photo)
        self._sidebar_icon_photo = ImageTk.PhotoImage(_build_app_icon(t, size=36))
        self._sidebar_icon_label.configure(image=self._sidebar_icon_photo)

        s = self.style
        s.configure("TFrame", background=t["bg"])
        s.configure("TScrollbar", background=t["card"], troughcolor=t["bg"],
                    bordercolor=t["border"], arrowcolor=t["muted"])
        s.configure("TCombobox", fieldbackground=t["entry_bg"], foreground=t["fg"],
                    background=t["entry_bg"], arrowcolor=t["accent"], bordercolor=t["border"])
        s.map("TCombobox",
              fieldbackground=[("readonly", t["entry_bg"])],
              foreground=[("readonly", t["fg"])],
              background=[("readonly", t["entry_bg"])])
        self.root.option_add("*TCombobox*Listbox.background", t["entry_bg"])
        self.root.option_add("*TCombobox*Listbox.foreground", t["fg"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", t["accent"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", t["card"])

        s.configure("TScale", background=t["bg"], troughcolor=t["entry_bg"],
                    bordercolor=t["bg"], lightcolor=t["accent"], darkcolor=t["accent"])
        s.configure("Accent.Horizontal.TProgressbar", background=t["accent"],
                    troughcolor=t["card"], bordercolor=t["card"], lightcolor=t["accent"],
                    darkcolor=t["accent"])

        def bg(widget, key="bg"):
            widget.configure(bg=t[key])

        # sidebar
        bg(self.root)
        bg(self._sidebar, "card")
        for frame in (self._sidebar.winfo_children()[0], self._sidebar.winfo_children()[2],
                      self._sidebar.winfo_children()[3], self._sidebar.winfo_children()[4],
                      self._sidebar.winfo_children()[5], self._sidebar.winfo_children()[7]):
            bg(frame, "card")
        self._sidebar_icon_label.configure(bg=t["card"])
        top_title = self._sidebar.winfo_children()[0].winfo_children()[1]
        top_title.configure(bg=t["card"], fg=t["fg"])
        self._sidebar_divider1.configure(bg=t["border"])
        self._divider.configure(bg=t["accent"])

        self._search_entry.configure(bg=t["entry_bg"], fg=t["fg"], insertbackground=t["fg"],
                                      highlightbackground=t["border"], highlightcolor=t["accent"])
        self._search_btn.configure(bg=t["accent"], fg=t["card"], activebackground=t["accent_hover"],
                                    activeforeground=t["card"])
        self._bind_hover(self._search_btn, "accent", "accent_hover")

        self._progress_section_label.configure(bg=t["card"], fg=t["muted"])
        self._kappa_label.configure(bg=t["card"], fg=t["fg_dim"])
        self._lightkeeper_label.configure(bg=t["card"], fg=t["fg_dim"])

        self._recent_label.configure(bg=t["card"], fg=t["muted"])
        self._recent_listbox.configure(
            bg=t["card"], fg=t["fg_dim"], selectbackground=t["accent"],
            selectforeground=t["card"], highlightthickness=0,
        )

        bottom = self._sidebar.winfo_children()[-1]
        bg(bottom, "card")
        self._sidebar_divider2.configure(bg=t["border"], height=2)
        for btn in (self._pin_btn, self._theme_btn, self._settings_btn):
            btn.configure(bg=t["button_bg"], fg=t["fg_dim"], activebackground=t["button_hover"],
                          activeforeground=t["fg"])

        # status bar
        bg(self._status_bar, "card")
        bg(self._status_bar.winfo_children()[0], "card")
        self._status_dot.configure(bg=t["card"])
        self._status_label.configure(bg=t["card"], fg=t["muted"])
        self._debug_capture_btn.configure(
            bg=t["button_bg"], fg=t["muted"],
            activebackground=t["button_hover"], activeforeground=t["fg"],
            disabledforeground=t["border"],
        )
        self._bind_hover(self._debug_capture_btn, "button_bg", "button_hover")

        # body containers
        for w in (self._content, self._body, self._idle_frame, self._capturing_frame,
                  self._not_recognized_frame, self._quest_frame):
            bg(w)
        bg(self._idle_frame.winfo_children()[0])
        bg(self._capturing_frame.winfo_children()[0])
        self._idle_canvas.configure(bg=t["bg"])
        self._idle_heading.configure(bg=t["bg"], fg=t["accent"])
        self._idle_hint.configure(bg=t["bg"], fg=t["muted"])
        self.root.after_idle(self._redraw_idle_canvas)

        self._quest_canvas.configure(bg=t["bg"])
        bg(self._quest_scroll_frame)

        self._style_card(self._nr_card_row, t)
        bg(self._nr_card_row.winfo_children()[1], "card")
        self._nr_heading.configure(bg=t["card"], fg=t["error"])
        self._nr_label.configure(bg=t["card"], fg=t["fg_dim"])
        self._nr_debug_btn.configure(bg=t["button_bg"], fg=t["fg_dim"],
                                      activebackground=t["button_hover"], activeforeground=t["fg"])
        self._nr_debug_text.configure(bg=t["card_alt"], fg=t["muted"], font=("Consolas", 9),
                                       insertbackground=t["fg"])

        self._theme_quest_widgets(t)

        self._set_status(self._status_label.cget("text"), self._current_status_key)

        if self.on_theme_changed:
            self.on_theme_changed(config.settings.theme)

    def _style_card(self, row: tk.Frame, t: dict[str, str]) -> None:
        row.configure(bg=t["bg"])
        row._strip.configure(bg=t[row._accent_key])
        content = row.winfo_children()[1]
        content.configure(bg=t["card"])

    def _theme_quest_widgets(self, t: dict[str, str]) -> None:
        for child in self._quest_scroll_frame.winfo_children():
            if isinstance(child, tk.Frame) and hasattr(child, "_strip"):
                self._style_card(child, t)
                content = child.winfo_children()[1]
                self._retheme_children(content, t["card"], t)
        self._retheme_children(self._quest_scroll_frame.winfo_children()[-1], t["bg"], t,
                                is_actions=True)

        self._quest_title.configure(bg=t["card"], fg=t["fg"])
        self._confidence_badge.configure(bg=t["success"], fg=t["card"])
        for badge in (self._trader_badge, self._level_badge, self._kappa_badge, self._lk_badge):
            badge.configure(bg=t["accent_dim"], fg=t["accent"])

        self._apply_complete_button_style(
            progress.is_quest_completed(self._current_view.quest_id) if self._current_view else False
        )

        for row_f, tag, desc in self._objective_rows:
            row_f.configure(bg=t["card"])
            desc.configure(bg=t["card"], fg=t["fg_dim"])

        self._map_name_label.configure(bg=t["card"], fg=t["muted"])
        self._map_label.configure(bg=t["card"])
        self._items_label.configure(bg=t["card"], fg=t["fg_dim"])
        self._unlocks_label.configure(bg=t["card"], fg=t["fg_dim"])
        self._wiki_images_heading.configure(bg=t["card"], fg=t["muted"])
        self._wiki_thumb_frame.configure(bg=t["card"])
        for lbl in self._wiki_thumbs:
            lbl.configure(bg=t["card"])

    def _retheme_children(self, widget: tk.Widget, bg_color: str, t: dict[str, str],
                           is_actions: bool = False) -> None:
        widget.configure(bg=bg_color)
        for child in widget.winfo_children():
            if isinstance(child, tk.Button) and is_actions:
                child.configure(bg=t["button_bg"], fg=t["fg_dim"],
                                 activebackground=t["button_hover"], activeforeground=t["fg"])
            if isinstance(child, tk.Frame):
                self._retheme_children(child, bg_color, t, is_actions)
        for child in widget.winfo_children():
            if isinstance(child, tk.Label) and child not in (
                self._quest_title, self._map_name_label, self._items_label,
                self._unlocks_label, self._wiki_images_heading,
            ):
                child.configure(bg=bg_color)

    def _redraw_idle_canvas(self) -> None:
        self._idle_canvas.delete("all")
        _draw_view_brackets(self._idle_canvas, 140, self._theme["accent"])
        cx = cy = 70
        self._idle_canvas.create_oval(cx - 4, cy - 4, cx + 4, cy + 4,
                                       outline=self._theme["accent"], width=2)

    # -- render states -------------------------------------------------

    def _show_only(self, frame: tk.Frame) -> None:
        for f in (self._idle_frame, self._capturing_frame,
                  self._not_recognized_frame, self._quest_frame):
            f.pack_forget()
        frame.pack(fill="both", expand=True)
        if frame is self._capturing_frame:
            self._progress.start(12)
        else:
            self._progress.stop()

    def _set_status(self, text: str, key: str) -> None:
        self._current_status_key = key
        color = self._theme[_STATUS_COLOR_KEYS.get(key, "muted")]
        self._status_label.configure(text=text, fg=color)
        self._status_dot.itemconfig(self._status_dot_id, fill=color)
        if key == "capturing" and not self._pulse_on:
            self._pulse_on = True
            self._pulse_step()
        elif key != "capturing":
            self._pulse_on = False
        if self.on_status_changed:
            self.on_status_changed(key, text)

    def _pulse_step(self) -> None:
        if not self._pulse_on or self._current_status_key != "capturing":
            self._pulse_on = False
            return
        current = self._status_dot.itemcget(self._status_dot_id, "fill")
        full, dim = self._theme["warning"], self._theme["card"]
        self._status_dot.itemconfig(self._status_dot_id, fill=(dim if current == full else full))
        self.root.after(450, self._pulse_step)

    def show_idle(self) -> None:
        self._current_view = None
        self._map_photo = None
        self._idle_hint.configure(
            text=f"Press {config.settings.capture_hotkey.upper()} in-game to capture,\n"
                 f"or search for a quest by name in the sidebar."
        )
        self._set_status("IDLE", "idle")
        self._show_only(self._idle_frame)

    def show_capturing(self) -> None:
        self._pending_from_recent = False
        self._set_status("CAPTURING...", "capturing")
        self._show_only(self._capturing_frame)

    def render(self, view: QuestView | None) -> None:
        self._set_debug_capture(view.debug_capture_path if view else None)
        if view is None:
            self.show_idle()
        elif not view.recognized:
            self._show_not_recognized(view)
        else:
            self._show_quest(view)

    def _set_debug_capture(self, path: str | None) -> None:
        self._debug_capture_path = path
        self._debug_capture_btn.configure(state="normal" if path else "disabled")

    def _open_debug_capture(self) -> None:
        if self._debug_capture_path:
            ImagePreview(self, self._debug_capture_path, title="Last capture (detected region in red)")

    def _show_not_recognized(self, view: QuestView) -> None:
        self._current_view = view
        self._map_photo = None
        self._debug_visible = False
        self._nr_debug_text.pack_forget()
        self._nr_debug_btn.configure(text="SHOW OCR TEXT")

        self._nr_label.configure(text=view.not_recognized_reason)
        self._nr_debug_text.configure(state="normal")
        self._nr_debug_text.delete("1.0", "end")
        self._nr_debug_text.insert("1.0", view.raw_ocr_text or "(no text captured)")
        self._nr_debug_text.configure(state="disabled")

        self._set_status("NOT RECOGNIZED", "error")
        self._show_only(self._not_recognized_frame)
        if not self._pending_from_recent:
            _play_beep("error")
        self._pending_from_recent = False

    def _toggle_debug(self) -> None:
        self._debug_visible = not self._debug_visible
        if self._debug_visible:
            self._nr_debug_text.pack(fill="both", expand=True, pady=(0, 10))
            self._nr_debug_btn.configure(text="HIDE OCR TEXT")
        else:
            self._nr_debug_text.pack_forget()
            self._nr_debug_btn.configure(text="SHOW OCR TEXT")

    def _show_quest(self, view: QuestView) -> None:
        t = self._theme
        self._current_view = view
        if not self._pending_from_recent:
            self._remember_recent(view.quest_name)

        self._set_status(f"MATCHED ({view.match_confidence:.0%})", "matched")

        self._quest_title.configure(text=view.quest_name.upper())
        self._confidence_badge.configure(text=f"{view.match_confidence:.0%} MATCH")

        for badge in (self._trader_badge, self._level_badge, self._kappa_badge, self._lk_badge):
            badge.pack_forget()
        if view.trader_name:
            self._trader_badge.configure(text=view.trader_name.upper())
            self._trader_badge.pack(side="left", padx=(0, 6))
        if view.min_player_level:
            self._level_badge.configure(text=f"LVL {view.min_player_level}+")
            self._level_badge.pack(side="left", padx=(0, 6))
        if view.kappa_required:
            self._kappa_badge.configure(text="KAPPA")
            self._kappa_badge.pack(side="left", padx=(0, 6))
        if view.lightkeeper_required:
            self._lk_badge.configure(text="LIGHTKEEPER")
            self._lk_badge.pack(side="left", padx=(0, 6))

        self._apply_complete_button_style(progress.is_quest_completed(view.quest_id))
        self._complete_btn.configure(state="normal" if view.quest_id else "disabled")

        for row_f, tag, desc in self._objective_rows:
            row_f.pack_forget()
        for (obj_type, description), (row_f, tag, desc) in zip(
            view.objectives, self._objective_rows
        ):
            label, color_key = theme_module.get_objective_tag(obj_type)
            tag.configure(text=label, bg=t[color_key], fg=t["card"] if color_key != "muted" else t["fg"])
            desc.configure(text=description, bg=t["card"], fg=t["fg_dim"])
            row_f.pack(fill="x", anchor="w")
        if not view.objectives:
            row_f, tag, desc = self._objective_rows[0]
            tag.configure(text="", bg=t["card"])
            desc.configure(text="(No objective text available)", bg=t["card"], fg=t["fg_dim"])
            row_f.pack(fill="x", anchor="w")

        if view.required_items:
            self._items_row.pack(fill="x", pady=(0, 14), before=self._map_row)
            self._items_label.configure(text="\n".join(f"•  {i}" for i in view.required_items))
        else:
            self._items_row.pack_forget()

        if view.unlocks_next:
            self._unlocks_row.pack(fill="x", pady=(0, 14), before=self._map_row)
            self._unlocks_label.configure(text="\n".join(f"•  {n}" for n in view.unlocks_next))
        else:
            self._unlocks_row.pack_forget()

        self._map_name_label.configure(text=view.map_name or "Unknown")
        if view.map_image_path:
            try:
                img = Image.open(view.map_image_path)
                img.thumbnail(self._map_max_size)
                self._map_photo = ImageTk.PhotoImage(img)
                self._map_label.configure(image=self._map_photo)
            except OSError:
                self._map_photo = None
                self._map_label.configure(image="")
        else:
            self._map_photo = None
            self._map_label.configure(image="")

        self._wiki_thumb_frame.pack_forget()
        self._wiki_images_heading.pack_forget()
        for lbl in self._wiki_thumbs:
            lbl.pack_forget()
            lbl.unbind("<Button-1>")
        self._wiki_thumb_photos = []
        if view.location_images:
            for lbl, info in zip(self._wiki_thumbs, view.location_images):
                try:
                    img = Image.open(info["path"])
                    img.thumbnail(_WIKI_THUMB_SIZE)
                    photo = ImageTk.PhotoImage(img)
                except OSError:
                    continue
                self._wiki_thumb_photos.append(photo)
                lbl.configure(image=photo, bg=t["card"])
                lbl.pack(side="left", padx=(0, 10), pady=(0, 10))
                self._bind_thumb_hover(lbl)
                lbl.bind("<Button-1>", lambda _e, i=info: self._open_preview(i))
            if self._wiki_thumb_photos:
                self._wiki_images_heading.pack(anchor="w", pady=(14, 8))
                self._wiki_thumb_frame.pack(fill="x", pady=(0, 12), anchor="w")

        self._wiki_btn.configure(state="normal" if view.wiki_link else "disabled")

        self._show_only(self._quest_frame)
        # Force geometry + scrollregion to resolve synchronously (rather than
        # waiting for Tk's next idle pass) before resetting scroll -- avoids
        # a stale/blank-looking canvas if a screenshot or repaint catches the
        # window mid-relayout right after a state swap.
        self._quest_scroll_frame.update_idletasks()
        self._quest_canvas.configure(scrollregion=self._quest_canvas.bbox("all"))
        self._quest_canvas.yview_moveto(0)
        if not self._pending_from_recent:
            _play_beep("match")
        self._pending_from_recent = False

    def _apply_complete_button_style(self, done: bool) -> None:
        t = self._theme
        if done:
            self._complete_btn.configure(text="✓ COMPLETED", bg=t["success"], fg=t["card"],
                                          activebackground=t["success"], activeforeground=t["card"])
        else:
            self._complete_btn.configure(text="MARK COMPLETE", bg=t["button_bg"], fg=t["fg_dim"],
                                          activebackground=t["button_hover"], activeforeground=t["fg"])

    def _toggle_quest_complete(self) -> None:
        # Self-reported only -- the app has no way to know what you've
        # actually done in the game.
        if not self._current_view or not self._current_view.quest_id:
            return
        quest_id = self._current_view.quest_id
        done = not progress.is_quest_completed(quest_id)
        progress.set_quest_completed(quest_id, done)
        self._apply_complete_button_style(done)
        if self.on_quest_completed_changed:
            self.on_quest_completed_changed()

    def _bind_thumb_hover(self, lbl: tk.Label) -> None:
        lbl.configure(highlightthickness=2, highlightbackground=self._theme["card"])
        lbl.bind("<Enter>", lambda _e: lbl.configure(highlightbackground=self._theme["accent"]))
        lbl.bind("<Leave>", lambda _e: lbl.configure(highlightbackground=self._theme["card"]))

    # -- interactions ----------------------------------------------------

    def toggle_pin(self) -> None:
        config.settings.always_on_top = not config.settings.always_on_top
        config.settings.save()
        self.apply_topmost()

    def toggle_theme(self) -> None:
        config.settings.theme = "light" if config.settings.theme == "dark" else "dark"
        config.settings.save()
        self.apply_theme()

    def _trigger_lookup(self, name: str, from_recent: bool = False) -> None:
        if self.on_search is None:
            return
        self.show_capturing()  # resets self._pending_from_recent to False
        self._pending_from_recent = from_recent
        self.on_search(name)

    def _submit_search(self) -> None:
        text = self._search_var.get().strip()
        if text:
            self._trigger_lookup(text)

    def _on_recent_listbox_select(self, _event=None) -> None:
        selection = self._recent_listbox.curselection()
        if not selection:
            return
        name = self._recent_listbox.get(selection[0])
        # Revisiting a recent entry shouldn't re-sort the list out from under
        # you or play the match sound -- it's not a new capture, just a look
        # back at something already found.
        self._trigger_lookup(name, from_recent=True)

    def _open_wiki(self) -> None:
        if self._current_view and self._current_view.wiki_link:
            webbrowser.open(self._current_view.wiki_link)

    def _open_preview(self, info: dict) -> None:
        title = info.get("title", "").replace("File:", "")
        preview = ImagePreview(self, info["path"], title=title)
        if self.on_preview_request:
            self.on_preview_request(info, preview)

    def _copy_brief(self) -> None:
        v = self._current_view
        if not v:
            return
        lines = [v.quest_name]
        if v.trader_name:
            lines.append(f"Trader: {v.trader_name}")
        if v.min_player_level:
            lines.append(f"Min level: {v.min_player_level}")
        if v.kappa_required:
            lines.append("Kappa required")
        if v.lightkeeper_required:
            lines.append("Lightkeeper required")
        if v.objectives:
            lines.append("")
            lines.append("Objectives:")
            lines.extend(f"- {desc}" for _type, desc in v.objectives)
        if v.required_items:
            lines.append("")
            lines.append("Items needed:")
            lines.extend(f"- {i}" for i in v.required_items)
        if v.map_name:
            lines.append("")
            lines.append(f"Map: {v.map_name}")

        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(lines))
        original = self._copy_btn.cget("text")
        self._copy_btn.configure(text="COPIED!")
        self.root.after(1200, lambda: self._copy_btn.configure(text=original))

    def _on_resize(self, event: tk.Event) -> None:
        if event.widget is not self.root:
            return
        wrap_width = max(event.width - _SIDEBAR_WIDTH - 100, 200)
        for lbl in (self._idle_hint, self._nr_label, self._quest_title, self._items_label,
                    self._unlocks_label):
            lbl.configure(wraplength=wrap_width)
        for _row_f, _tag, desc in self._objective_rows:
            desc.configure(wraplength=max(wrap_width - 100, 160))

    # -- dialogs ---------------------------------------------------

    def open_settings(self) -> None:
        SettingsPanel(self)


class ImagePreview:
    """In-window image viewer for a wiki guide image, opened on thumbnail click.

    Not a separate OS window -- a backdrop + card placed on top of the
    dashboard's own content via .place(), so the preview visually stays
    "inside" the app instead of popping a second window. Shows the
    already-cached thumbnail immediately, then main.py (via
    dashboard.on_preview_request) can call set_image() again once a
    higher-resolution rendition has been fetched in the background.
    """

    def __init__(self, dashboard: QuestDashboard, image_path: str, title: str = ""):
        self.dashboard = dashboard
        root = dashboard.root
        t = theme_module.get_theme(config.settings.theme)

        self.backdrop = tk.Frame(root, bg="black")
        self.backdrop.place(x=0, y=0, relwidth=1, relheight=1)
        self.backdrop.lift()

        self.card = tk.Frame(self.backdrop, bg=t["card"], highlightthickness=2,
                              highlightbackground=t["accent"])
        self.card.place(relx=0.5, rely=0.5, anchor="center")

        bar = tk.Frame(self.card, bg=t["card"])
        bar.pack(fill="x")
        tk.Label(bar, text=title.upper() or "PREVIEW", bg=t["card"], fg=t["fg_dim"],
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=14, pady=10)
        close_btn = tk.Button(
            bar, text="✕  CLOSE", command=self.close, relief="flat", bd=0, cursor="hand2",
            bg=t["card"], fg=t["fg_dim"], activebackground=t["button_hover"],
            activeforeground=t["fg"], font=("Segoe UI", 9, "bold"), padx=10,
        )
        close_btn.pack(side="right", padx=8)
        close_btn.bind("<Enter>", lambda _e: close_btn.configure(fg=t["error"]))
        close_btn.bind("<Leave>", lambda _e: close_btn.configure(fg=t["fg_dim"]))

        self._image_label = tk.Label(self.card, bg=t["card"])
        self._image_label.pack(padx=18, pady=(0, 18))
        self._photo: ImageTk.PhotoImage | None = None

        self.set_image(image_path)

        # click the dimmed backdrop (not the card) to dismiss
        self.backdrop.bind("<Button-1>", lambda _e: self.close())
        self.card.bind("<Button-1>", lambda _e: "break")
        self._escape_token = root.bind("<Escape>", lambda _e: self.close(), add="+")

    def set_image(self, path: str) -> None:
        if not self.winfo_exists():
            return
        try:
            img = Image.open(path)
        except OSError:
            return

        # Scale to the same target box every time, whether this is the small
        # cached thumbnail shown instantly or the higher-res version swapped
        # in moments later -- img.thumbnail() only ever shrinks, so sizing
        # each call independently made the preview visibly grow when the
        # sharper image arrived instead of just looking crisper in place.
        box_w, box_h = self._target_box()
        scale = min(box_w / img.width, box_h / img.height)
        size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        img = img.resize(size, Image.Resampling.LANCZOS)

        self._photo = ImageTk.PhotoImage(img)
        self._image_label.configure(image=self._photo)

    def _target_box(self) -> tuple[int, int]:
        root = self.dashboard.root
        max_w = max(root.winfo_width() - 160, 400)
        max_h = max(root.winfo_height() - 160, 300)
        return min(max_w, 1300), min(max_h, 900)

    def winfo_exists(self) -> bool:
        return self.backdrop.winfo_exists()

    def close(self) -> None:
        if self.winfo_exists():
            self.dashboard.root.unbind("<Escape>", self._escape_token)
            self.backdrop.destroy()


class _ScreenOverlayBase(tk.Toplevel):
    """Shared plumbing for the region selector and color picker: a real,
    normally-decorated window (title bar, taskbar entry, native close
    button) sized to cover the virtual desktop.

    Earlier versions used an undecorated (overrideredirect) borderless
    window instead, combined with iconifying the dashboard right before
    creating it. On Windows that combination could end up with the overlay
    never actually receiving focus or input -- an invisible-but-present
    window with no way to click through it and, because it had no window
    chrome at all, no way to close it either. A normal window can't get
    stuck like that: there's always a real, OS-drawn close button.

    Any exception during setup destroys the (possibly half-built) window
    and reports cancellation instead of leaving a broken window on screen.
    """

    def _init_overlay(self, on_cancelled) -> dict | None:
        self.on_cancelled = on_cancelled
        self.title("Tarkov Quest Helper")
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())

        try:
            rect = capture.get_virtual_desktop_rect()
            self.geometry(f"{rect['width']}x{rect['height']}+{rect['left']}+{rect['top']}")
            return rect
        except Exception:  # noqa: BLE001 -- never leave a broken window on screen
            self.destroy()
            if on_cancelled:
                on_cancelled()
            return None

    def _cancel(self) -> None:
        self.destroy()
        if self.on_cancelled:
            self.on_cancelled()


class RegionSelector(_ScreenOverlayBase):
    """Drag out a capture region on a real (decorated) full-desktop window.

    This is what actually fixes "it scanned the wrong text" -- restricting
    capture to just the in-game task detail panel means OCR only ever sees
    the clicked quest's title, instead of every trader name, tab label, and
    other quest in the list competing for attention.
    """

    def __init__(self, master: tk.Misc, on_selected, on_cancelled=None):
        super().__init__(master)
        self.on_selected = on_selected
        rect = self._init_overlay(on_cancelled)
        if rect is None:
            return
        self._origin = (rect["left"], rect["top"])

        top_bar = tk.Frame(self, bg="#141414")
        top_bar.pack(fill="x")
        tk.Label(
            top_bar, text="Drag a box around the quest panel  --  Esc or Cancel to abort",
            bg="#141414", fg="white", font=("Segoe UI", 11, "bold"),
        ).pack(side="left", padx=14, pady=10)
        tk.Button(top_bar, text="CANCEL", command=self._cancel, relief="flat", bd=0,
                  cursor="hand2", bg="#2a2a2d", fg="white", padx=12, pady=4,
                  ).pack(side="right", padx=10)

        self.canvas = tk.Canvas(self, bg="black", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)

        self._start: tuple[int, int] | None = None
        self._rect_id: int | None = None
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.lift()
        self.focus_force()

    def _on_press(self, event: tk.Event) -> None:
        self._start = (event.x, event.y)
        if self._rect_id is not None:
            self.canvas.delete(self._rect_id)
        self._rect_id = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline="#d2af78", width=2
        )

    def _on_drag(self, event: tk.Event) -> None:
        if self._start is not None and self._rect_id is not None:
            x0, y0 = self._start
            self.canvas.coords(self._rect_id, x0, y0, event.x, event.y)

    def _on_release(self, event: tk.Event) -> None:
        if self._start is None:
            return
        x0, y0 = self._start
        x1, y1 = event.x, event.y
        left, top = min(x0, x1), min(y0, y1)
        width, height = abs(x1 - x0), abs(y1 - y0)
        self.destroy()

        if width < 20 or height < 20:
            if self.on_cancelled:
                self.on_cancelled()
            return

        region = {
            "left": self._origin[0] + left,
            "top": self._origin[1] + top,
            "width": width,
            "height": height,
        }
        self.on_selected(region)


class ColorPicker(_ScreenOverlayBase):
    """Shows a live screenshot on a real (decorated) window to click on --
    measures the actual pixel color at the click instead of guessing one.

    This exists because highlight.py's default color range is a guess (no
    way to sample a user's actual screen from here), and a guess can
    legitimately miss a real game's exact tint. Clicking the real
    highlighted row's background calibrates detection against a real,
    known-correct value instead.
    """

    def __init__(self, master: tk.Misc, on_picked, on_cancelled=None):
        super().__init__(master)
        self.on_picked = on_picked
        rect = self._init_overlay(on_cancelled)
        if rect is None:
            return

        try:
            self._screenshot = capture.capture_screen(region=rect)
            self._photo = ImageTk.PhotoImage(self._screenshot)
        except Exception:  # noqa: BLE001 -- never leave a broken window on screen
            self.destroy()
            if on_cancelled:
                on_cancelled()
            return

        top_bar = tk.Frame(self, bg="#141414")
        top_bar.pack(fill="x")
        tk.Label(
            top_bar, text="Click the highlighted quest row's background  --  Esc or Cancel to abort",
            bg="#141414", fg="white", font=("Segoe UI", 11, "bold"),
        ).pack(side="left", padx=14, pady=10)
        tk.Button(top_bar, text="CANCEL", command=self._cancel, relief="flat", bd=0,
                  cursor="hand2", bg="#2a2a2d", fg="white", padx=12, pady=4,
                  ).pack(side="right", padx=10)

        self.canvas = tk.Canvas(self, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)

        self.canvas.bind("<Button-1>", self._on_click)
        self.lift()
        self.focus_force()

    def _on_click(self, event: tk.Event) -> None:
        try:
            color = tuple(self._screenshot.getpixel((event.x, event.y))[:3])
        except (IndexError, ValueError):
            color = None
        self.destroy()
        if color:
            self.on_picked(color)
        elif self.on_cancelled:
            self.on_cancelled()


class SettingsPanel:
    """In-window settings editor. Applies + persists to settings.json on Save.

    Not a separate OS window -- a backdrop + card placed on top of the
    dashboard's own content via .place(), same approach as ImagePreview,
    so it visually stays "inside" the app. The form area scrolls
    independently so the panel always fits regardless of the dashboard's
    current window size.
    """

    def __init__(self, dashboard: QuestDashboard):
        self.dashboard = dashboard
        root = dashboard.root
        t = theme_module.get_theme(config.settings.theme)
        self.t = t

        self.backdrop = tk.Frame(root, bg="black")
        self.backdrop.place(x=0, y=0, relwidth=1, relheight=1)
        self.backdrop.lift()

        self.card = tk.Frame(self.backdrop, bg=t["bg"], highlightthickness=2,
                              highlightbackground=t["accent"])
        self.card.place(relx=0.5, rely=0.5, anchor="center", width=480, relheight=0.85)

        header = tk.Frame(self.card, bg=t["bg"])
        header.pack(fill="x", padx=24, pady=(20, 0))
        tk.Label(header, text="SETTINGS", font=("Segoe UI", 13, "bold"),
                 bg=t["bg"], fg=t["accent"]).pack(side="left")
        close_btn = tk.Button(header, text="✕", command=self.close, relief="flat", bd=0,
                               cursor="hand2", bg=t["bg"], fg=t["fg_dim"], font=("Segoe UI", 11, "bold"))
        close_btn.pack(side="right")
        close_btn.bind("<Enter>", lambda _e: close_btn.configure(fg=t["error"]))
        close_btn.bind("<Leave>", lambda _e: close_btn.configure(fg=t["fg_dim"]))

        body_wrap = tk.Frame(self.card, bg=t["bg"])
        body_wrap.pack(fill="both", expand=True, padx=(24, 8), pady=12)
        canvas = tk.Canvas(body_wrap, bg=t["bg"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(body_wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        form = tk.Frame(canvas, bg=t["bg"], padx=0, pady=0)
        window_id = canvas.create_window((0, 0), window=form, anchor="nw")
        form.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(window_id, width=e.width))
        canvas.bind(
            "<MouseWheel>",
            lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"),
        )

        s = config.settings
        self._pending_region = dict(s.capture_region) if s.capture_region else None
        self._pending_highlight_color = list(s.highlight_color) if s.highlight_color else None

        self._capture_hotkey = tk.StringVar(value=s.capture_hotkey)
        self._dismiss_hotkey = tk.StringVar(value=s.dismiss_hotkey)
        self._theme_var = tk.StringVar(value=s.theme)
        self._always_on_top = tk.BooleanVar(value=s.always_on_top)
        self._sound_enabled = tk.BooleanVar(value=s.sound_enabled)
        self._threshold = tk.DoubleVar(value=s.match_confidence_threshold)
        self._size_fraction = tk.DoubleVar(value=s.dashboard_size_fraction)

        self._monitors = capture.list_monitors()
        monitor_labels = [
            f"{i}: {m['width']}x{m['height']}"
            f"{' (primary)' if m.get('is_primary') else ''} -- {m.get('name', '?')}"
            for i, m in enumerate(self._monitors, start=1)
        ]
        self._monitor_var = tk.StringVar()
        current_idx = s.dashboard_monitor_index
        if 1 <= current_idx <= len(monitor_labels):
            self._monitor_var.set(monitor_labels[current_idx - 1])
        elif monitor_labels:
            self._monitor_var.set(monitor_labels[0])

        row = 0

        def add_row(label: str, widget: tk.Widget) -> None:
            nonlocal row
            tk.Label(form, text=label, bg=t["bg"], fg=t["fg_dim"],
                     font=("Segoe UI", 10)).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=6)
            widget.grid(row=row, column=1, sticky="ew", pady=6)
            row += 1

        form.columnconfigure(1, weight=1)

        def entry(var):
            return tk.Entry(form, textvariable=var, bg=t["entry_bg"], fg=t["fg"],
                             insertbackground=t["fg"], relief="flat", highlightthickness=1,
                             highlightbackground=t["border"], highlightcolor=t["accent"])

        add_row("Capture hotkey", entry(self._capture_hotkey))
        add_row("Dismiss / clear hotkey", entry(self._dismiss_hotkey))
        add_row(
            "Dashboard monitor",
            ttk.Combobox(form, textvariable=self._monitor_var, values=monitor_labels,
                         state="readonly"),
        )

        capture_monitor_labels = ["All monitors (default)"] + monitor_labels
        self._capture_monitor_var = tk.StringVar()
        cap_idx = s.capture_monitor_index
        if cap_idx and 1 <= cap_idx <= len(monitor_labels):
            self._capture_monitor_var.set(monitor_labels[cap_idx - 1])
        else:
            self._capture_monitor_var.set(capture_monitor_labels[0])
        add_row(
            "Capture monitor",
            ttk.Combobox(form, textvariable=self._capture_monitor_var,
                         values=capture_monitor_labels, state="readonly"),
        )

        region_frame = tk.Frame(form, bg=t["bg"])
        self._region_label = tk.Label(region_frame, text=self._region_summary(),
                                       bg=t["bg"], fg=t["muted"], font=("Segoe UI", 9),
                                       anchor="w", wraplength=220, justify="left")
        self._region_label.pack(side="left", fill="x", expand=True)
        region_btns = tk.Frame(region_frame, bg=t["bg"])
        region_btns.pack(side="left", padx=(8, 0))
        tk.Button(region_btns, text="SELECT...", relief="flat", bd=0, cursor="hand2",
                  bg=t["button_bg"], fg=t["fg_dim"], font=("Segoe UI", 8, "bold"),
                  padx=8, pady=4, command=self._select_region).pack(side="top", fill="x")
        tk.Button(region_btns, text="CLEAR", relief="flat", bd=0, cursor="hand2",
                  bg=t["button_bg"], fg=t["fg_dim"], font=("Segoe UI", 8, "bold"),
                  padx=8, pady=4, command=self._clear_region).pack(side="top", fill="x", pady=(4, 0))
        add_row("Capture region", region_frame)

        color_frame = tk.Frame(form, bg=t["bg"])
        self._color_label = tk.Label(color_frame, text=self._highlight_color_summary(),
                                      bg=t["bg"], fg=t["muted"], font=("Segoe UI", 9),
                                      anchor="w", wraplength=220, justify="left")
        self._color_label.pack(side="left", fill="x", expand=True)
        color_btns = tk.Frame(color_frame, bg=t["bg"])
        color_btns.pack(side="left", padx=(8, 0))
        tk.Button(color_btns, text="CALIBRATE...", relief="flat", bd=0, cursor="hand2",
                  bg=t["button_bg"], fg=t["fg_dim"], font=("Segoe UI", 8, "bold"),
                  padx=8, pady=4, command=self._calibrate_highlight_color).pack(side="top", fill="x")
        tk.Button(color_btns, text="RESET", relief="flat", bd=0, cursor="hand2",
                  bg=t["button_bg"], fg=t["fg_dim"], font=("Segoe UI", 8, "bold"),
                  padx=8, pady=4, command=self._reset_highlight_color).pack(side="top", fill="x", pady=(4, 0))
        add_row("Highlight color", color_frame)

        size_frame = tk.Frame(form, bg=t["bg"])
        ttk.Scale(size_frame, from_=0.5, to=1.0, variable=self._size_fraction,
                  orient="horizontal").pack(side="left", fill="x", expand=True)
        self._size_readout = tk.Label(size_frame, text="", bg=t["bg"], fg=t["muted"], width=5)
        self._size_readout.pack(side="left", padx=(8, 0))
        self._size_fraction.trace_add("write", self._update_size_readout)
        self._update_size_readout()
        add_row("Dashboard size", size_frame)

        thresh_frame = tk.Frame(form, bg=t["bg"])
        ttk.Scale(thresh_frame, from_=0.3, to=0.95, variable=self._threshold,
                  orient="horizontal").pack(side="left", fill="x", expand=True)
        self._thresh_readout = tk.Label(thresh_frame, text="", bg=t["bg"], fg=t["muted"], width=5)
        self._thresh_readout.pack(side="left", padx=(8, 0))
        self._threshold.trace_add("write", self._update_thresh_readout)
        self._update_thresh_readout()
        add_row("Match confidence", thresh_frame)

        add_row(
            "Theme",
            ttk.Combobox(form, textvariable=self._theme_var, values=["dark", "light"],
                         state="readonly"),
        )
        add_row("Always on top", tk.Checkbutton(form, variable=self._always_on_top, bg=t["bg"],
                                                 activebackground=t["bg"]))
        add_row("Capture/error sound", tk.Checkbutton(form, variable=self._sound_enabled, bg=t["bg"],
                                                        activebackground=t["bg"]))

        reset_frame = tk.Frame(form, bg=t["bg"])
        tk.Label(
            reset_frame,
            text="Clears self-reported quest completions and recent-quest "
            "history. Use at the start of a new wipe.",
            bg=t["bg"], fg=t["muted"], font=("Segoe UI", 9), anchor="w",
            wraplength=220, justify="left",
        ).pack(side="left", fill="x", expand=True)
        tk.Button(reset_frame, text="RESET...", relief="flat", bd=0, cursor="hand2",
                  bg=t["button_bg"], fg=t["error"], font=("Segoe UI", 8, "bold"),
                  padx=8, pady=4, command=self._confirm_reset_progress).pack(
            side="left", padx=(8, 0)
        )
        add_row("Progress (new wipe)", reset_frame)

        footer = tk.Frame(self.card, bg=t["bg"])
        footer.pack(fill="x", padx=24, pady=(0, 18))
        tk.Button(footer, text="CANCEL", relief="flat", bd=0, cursor="hand2",
                  bg=t["button_bg"], fg=t["fg_dim"], font=("Segoe UI", 9, "bold"),
                  padx=14, pady=6, command=self.close).pack(side="right", padx=(8, 0))
        tk.Button(footer, text="SAVE", relief="flat", bd=0, cursor="hand2",
                  bg=t["accent"], fg=t["card"], font=("Segoe UI", 9, "bold"),
                  padx=14, pady=6, command=self._save).pack(side="right")

    def _update_size_readout(self, *_args) -> None:
        self._size_readout.configure(text=f"{self._size_fraction.get():.0%}")

    def _update_thresh_readout(self, *_args) -> None:
        self._thresh_readout.configure(text=f"{self._threshold.get():.0%}")

    def _region_summary(self) -> str:
        r = self._pending_region
        if not r:
            return "Full screen (all monitors) -- default, no setup needed"
        return f"{r['width']}x{r['height']} at ({r['left']}, {r['top']})"

    def _select_region(self) -> None:
        # RegionSelector needs the real screen visible, so hide the whole
        # dashboard window (this panel is just a Frame inside it -- hiding
        # the root hides us too, no separate step needed, and there's no
        # modal grab to worry about since this was never a Toplevel).
        self.dashboard.root.withdraw()

        def restore() -> None:
            self.dashboard.root.deiconify()
            self.dashboard.root.lift()
            self.dashboard.root.focus_force()

        def done(region: dict) -> None:
            self._pending_region = region
            self._region_label.configure(text=self._region_summary())
            restore()

        def cancelled() -> None:
            restore()

        # give the window manager a beat to actually hide the dashboard
        # before covering the screen, so the game (or whatever's behind us)
        # is visible in the selector.
        self.dashboard.root.after(200, lambda: RegionSelector(self.dashboard.root, done, cancelled))

    def _clear_region(self) -> None:
        self._pending_region = None
        self._region_label.configure(text=self._region_summary())

    def _highlight_color_summary(self) -> str:
        c = self._pending_highlight_color
        if not c:
            return "Not calibrated -- using a generic guessed color range"
        return f"Calibrated: RGB({c[0]}, {c[1]}, {c[2]})"

    def _calibrate_highlight_color(self) -> None:
        self.dashboard.root.withdraw()

        def restore() -> None:
            self.dashboard.root.deiconify()
            self.dashboard.root.lift()
            self.dashboard.root.focus_force()

        def done(color: tuple[int, int, int]) -> None:
            self._pending_highlight_color = list(color)
            self._color_label.configure(text=self._highlight_color_summary())
            restore()

        def cancelled() -> None:
            restore()

        self.dashboard.root.after(200, lambda: ColorPicker(self.dashboard.root, done, cancelled))

    def _reset_highlight_color(self) -> None:
        self._pending_highlight_color = None
        self._color_label.configure(text=self._highlight_color_summary())

    def _confirm_reset_progress(self) -> None:
        if messagebox.askyesno(
            "Reset progress",
            "Clear completed-quests and recent-quest history?\n\n"
            "This can't be undone.",
            parent=self.card,
        ):
            self.dashboard.reset_progress()

    def close(self) -> None:
        if self.backdrop.winfo_exists():
            self.backdrop.destroy()

    def _save(self) -> None:
        s = config.settings
        hotkeys_changed = (
            s.capture_hotkey != self._capture_hotkey.get().strip()
            or s.dismiss_hotkey != self._dismiss_hotkey.get().strip()
        )

        s.capture_hotkey = self._capture_hotkey.get().strip() or s.capture_hotkey
        s.dismiss_hotkey = self._dismiss_hotkey.get().strip() or s.dismiss_hotkey
        s.theme = self._theme_var.get()
        s.always_on_top = self._always_on_top.get()
        s.sound_enabled = self._sound_enabled.get()
        s.match_confidence_threshold = round(self._threshold.get(), 2)
        s.dashboard_size_fraction = round(self._size_fraction.get(), 2)
        s.capture_region = self._pending_region
        s.highlight_color = self._pending_highlight_color

        label = self._monitor_var.get()
        if label:
            s.dashboard_monitor_index = int(label.split(":")[0])

        cap_label = self._capture_monitor_var.get()
        s.capture_monitor_index = (
            int(cap_label.split(":")[0]) if cap_label and ":" in cap_label else None
        )

        s.save()

        self.dashboard.apply_theme()
        self.dashboard.apply_topmost()
        self.dashboard.reposition()
        if hotkeys_changed and self.dashboard.on_hotkeys_changed:
            self.dashboard.on_hotkeys_changed()

        self.close()
