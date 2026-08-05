"""Dashboard window rendering + the in-app Settings dialog.

Pure display code -- reads nothing from and sends nothing to the game. The
dashboard opens once at startup on the configured monitor and stays open,
updating its content in place as quests are captured or searched for.

Styled to read as Tarkov UI (gunmetal/gold-on-black, angular panels, HUD
brackets) rather than a generic app -- colors come from theme.py, which was
pulled from tarkov.dev's own site CSS.
"""

from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from collections import deque
from dataclasses import dataclass, field
from tkinter import ttk
from typing import Callable

from PIL import Image, ImageDraw, ImageTk

from . import capture, config
from . import theme as theme_module


@dataclass
class QuestView:
    """Everything the dashboard needs to render, decoupled from API/OCR shapes."""

    recognized: bool
    quest_name: str = ""
    trader_name: str | None = None
    match_confidence: float = 0.0
    min_player_level: int | None = None
    kappa_required: bool = False
    lightkeeper_required: bool = False
    objectives: list[tuple[str, str]] = field(default_factory=list)
    required_items: list[str] = field(default_factory=list)
    map_name: str | None = None
    map_image_path: str | None = None
    location_images: list[dict[str, str]] = field(default_factory=list)
    wiki_link: str | None = None
    not_recognized_reason: str = "Quest not recognized"
    raw_ocr_text: str = ""


_STATUS_COLOR_KEYS = {
    "idle": "muted",
    "capturing": "warning",
    "matched": "success",
    "error": "error",
}

_MAX_OBJECTIVE_ROWS = 6


def _spaced(text: str) -> str:
    return " ".join(text)


def _play_beep(kind: str) -> None:
    if not config.settings.sound_enabled:
        return
    try:
        import winsound
    except ImportError:
        return

    freq, dur = {"match": (880, 110), "error": (300, 150), "click": (600, 40)}.get(
        kind, (600, 60)
    )
    threading.Thread(target=lambda: winsound.Beep(freq, dur), daemon=True).start()


def _build_app_icon(t: dict[str, str]) -> Image.Image:
    """A small reticle/scope glyph, drawn procedurally -- no bundled asset."""
    size = 64
    img = Image.new("RGB", (size, size), t["card"])
    draw = ImageDraw.Draw(img)
    cx, cy, r = size // 2, size // 2, size // 2 - 12
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=t["accent"], width=3)
    draw.line([cx - r - 8, cy, cx + r + 8, cy], fill=t["accent"], width=2)
    draw.line([cx, cy - r - 8, cx, cy + r + 8], fill=t["accent"], width=2)
    draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=t["accent"])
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


class QuestDashboard:
    """Owns the single persistent Tk window for the app's lifetime."""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Tarkov Quest Helper")
        self.root.minsize(620, 520)

        self.style = ttk.Style(self.root)
        self.style.theme_use("clam")

        self._history: deque[QuestView] = deque(maxlen=config.RECENT_HISTORY_SIZE)
        self._map_photo: ImageTk.PhotoImage | None = None
        self._icon_photo: ImageTk.PhotoImage | None = None
        self._current_view: QuestView | None = None
        self._debug_visible = False
        self._current_status_key = "idle"

        # Callbacks main.py wires up after construction.
        self.on_search: Callable[[str], None] | None = None
        self.on_hotkeys_changed: Callable[[], None] | None = None

        self._map_max_size = self._compute_geometry()
        self._build_widgets()
        self.apply_theme()
        self.apply_topmost()
        self.show_idle()

        self.root.bind("<Configure>", self._on_resize)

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

        return width - 100, int(height * 0.30)

    def reposition(self) -> None:
        self._map_max_size = self._compute_geometry()

    def apply_topmost(self) -> None:
        self.root.attributes("-topmost", config.settings.always_on_top)
        if hasattr(self, "_pin_btn"):
            self._pin_btn.configure(text="■ PINNED" if config.settings.always_on_top
                                     else "□ UNPINNED")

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
        # --- header bar ---
        self._header = tk.Frame(self.root)
        self._header.pack(fill="x")
        header_inner = tk.Frame(self._header)
        header_inner.pack(fill="x", padx=20, pady=14)

        self._title_strip = tk.Frame(header_inner, width=4, height=18)
        self._title_strip.pack(side="left", fill="y")
        tk.Label(
            header_inner, text="TARKOV QUEST HELPER",
            font=("Segoe UI Semibold", 12, "bold"), bd=0,
        ).pack(side="left", padx=(10, 0))
        self._app_title_label = header_inner.winfo_children()[-1]

        self._settings_btn = tk.Button(
            header_inner, text="⚙ SETTINGS", relief="flat", bd=0, cursor="hand2",
            command=self.open_settings, font=("Segoe UI", 9, "bold"), padx=12, pady=4,
        )
        self._settings_btn.pack(side="right")

        self._pin_btn = tk.Button(
            header_inner, text="PIN", relief="flat", bd=0, cursor="hand2",
            command=self._toggle_pin, font=("Segoe UI", 9, "bold"), padx=12, pady=4,
        )
        self._pin_btn.pack(side="right", padx=(0, 8))

        self._status_dot = tk.Canvas(header_inner, width=10, height=10, highlightthickness=0)
        self._status_dot.pack(side="right", padx=(0, 10))
        self._status_dot_id = self._status_dot.create_oval(1, 1, 9, 9, outline="")

        self._status_label = tk.Label(header_inner, text="", font=("Segoe UI", 10, "bold"))
        self._status_label.pack(side="right", padx=(0, 10))

        self._header_border = tk.Frame(self.root, height=2)
        self._header_border.pack(fill="x")

        # --- search / recent row ---
        search_row = tk.Frame(self.root)
        search_row.pack(fill="x", padx=24, pady=(18, 0))

        self._search_var = tk.StringVar()
        self._search_entry = tk.Entry(
            search_row, textvariable=self._search_var, relief="flat", bd=0,
            font=("Segoe UI", 11), highlightthickness=1,
        )
        self._search_entry.pack(side="left", fill="x", expand=True, ipady=6, ipadx=8)
        self._search_entry.bind("<Return>", lambda _e: self._submit_search())

        self._search_btn = tk.Button(
            search_row, text="SEARCH", relief="flat", bd=0, cursor="hand2",
            command=self._submit_search, font=("Segoe UI", 9, "bold"), padx=14,
        )
        self._search_btn.pack(side="left", padx=(8, 0), fill="y")

        self._recent_var = tk.StringVar()
        self._recent_combo = ttk.Combobox(
            search_row, textvariable=self._recent_var, state="readonly", width=22,
        )
        self._recent_combo.set("RECENT QUESTS")
        self._recent_combo.pack(side="left", padx=(8, 0))
        self._recent_combo.bind("<<ComboboxSelected>>", self._on_recent_selected)

        # --- body: swappable frames ---
        self._body = tk.Frame(self.root)
        self._body.pack(fill="both", expand=True, padx=24, pady=(20, 20))

        self._idle_frame = self._build_idle_frame(self._body)
        self._capturing_frame = self._build_capturing_frame(self._body)
        self._not_recognized_frame = self._build_not_recognized_frame(self._body)
        self._quest_frame = self._build_quest_frame(self._body)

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

        # --- map card ---
        map_row, map_content = self._card(scroll_frame, "accent")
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
            map_content, text="WIKI GUIDE IMAGES", font=("Segoe UI", 9, "bold"),
        )
        self._wiki_thumb_frame = tk.Frame(map_content)
        self._wiki_thumbs: list[tk.Label] = []
        self._wiki_thumb_photos: list[ImageTk.PhotoImage] = []
        for _ in range(4):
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
        lbl = tk.Label(parent, text="", font=("Segoe UI", 9, "bold"), padx=8, pady=3)
        return lbl

    def _action_button(self, parent: tk.Frame, text: str, command) -> tk.Button:
        return tk.Button(
            parent, text=text, relief="flat", bd=0, cursor="hand2", command=command,
            font=("Segoe UI", 9, "bold"), padx=14, pady=7,
        )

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

        s = self.style
        s.configure("TFrame", background=t["bg"])
        s.configure("TScrollbar", background=t["card"], troughcolor=t["bg"],
                    bordercolor=t["border"], arrowcolor=t["muted"])
        s.configure("TCombobox", fieldbackground=t["entry_bg"], foreground=t["fg"],
                    background=t["entry_bg"], arrowcolor=t["accent"], bordercolor=t["border"])
        # 'clam' ignores plain fieldbackground/foreground for readonly comboboxes
        # (our recent-quests + settings dropdowns are all readonly) unless the
        # state is mapped explicitly.
        s.map("TCombobox",
              fieldbackground=[("readonly", t["entry_bg"])],
              foreground=[("readonly", t["fg"])],
              background=[("readonly", t["entry_bg"])])
        # the dropdown popup list is a plain tk Listbox, styled via option db.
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

        # header
        bg(self.root)
        bg(self._header, "card")
        bg(self._header.winfo_children()[0], "card")
        self._title_strip.configure(bg=t["accent"])
        self._app_title_label.configure(bg=t["card"], fg=t["fg_dim"])
        self._header_border.configure(bg=t["accent"])
        for btn in (self._settings_btn, self._pin_btn):
            btn.configure(bg=t["button_bg"], fg=t["fg_dim"], activebackground=t["button_hover"],
                          activeforeground=t["fg"])
        self._status_dot.configure(bg=t["card"])
        self._status_label.configure(bg=t["card"], fg=t["muted"])

        # search
        bg(self._search_entry.master)
        self._search_entry.configure(bg=t["entry_bg"], fg=t["fg"], insertbackground=t["fg"],
                                      highlightbackground=t["border"], highlightcolor=t["accent"])
        self._search_btn.configure(bg=t["accent"], fg=t["card"], activebackground=t["accent_hover"],
                                    activeforeground=t["card"])

        # body containers
        for w in (self._body, self._idle_frame, self._capturing_frame,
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

    def _style_card(self, row: tk.Frame, t: dict[str, str]) -> None:
        row.configure(bg=t["bg"])
        row._strip.configure(bg=t[row._accent_key])
        content = row.winfo_children()[1]
        content.configure(bg=t["card"])

    def _theme_quest_widgets(self, t: dict[str, str]) -> None:
        # Walk the quest frame's cards and retheme each one + its children.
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

        for row_f, tag, desc in self._objective_rows:
            row_f.configure(bg=t["card"])
            desc.configure(bg=t["card"], fg=t["fg_dim"])
            # tag color depends on its objective type, re-applied on render

        self._map_name_label.configure(bg=t["card"], fg=t["muted"])
        self._map_label.configure(bg=t["card"])
        self._items_label.configure(bg=t["card"], fg=t["fg_dim"])

    def _retheme_children(self, widget: tk.Widget, bg_color: str, t: dict[str, str],
                           is_actions: bool = False) -> None:
        widget.configure(bg=bg_color)
        for child in widget.winfo_children():
            if isinstance(child, tk.Button) and is_actions:
                child.configure(bg=t["button_bg"], fg=t["fg_dim"],
                                 activebackground=t["button_hover"], activeforeground=t["fg"])
            elif isinstance(child, tk.Label):
                pass  # headings themed individually below
            if isinstance(child, tk.Frame):
                self._retheme_children(child, bg_color, t, is_actions)
        # heading labels (first Label child of each card content) get bg + accent fg
        for child in widget.winfo_children():
            if isinstance(child, tk.Label) and child not in (
                self._quest_title, self._map_name_label, self._items_label,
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

    def show_idle(self) -> None:
        self._current_view = None
        self._map_photo = None
        self._idle_hint.configure(
            text=f"Press {config.settings.capture_hotkey.upper()} in-game to capture,\n"
                 f"or search for a quest by name above."
        )
        self._set_status("IDLE", "idle")
        self._show_only(self._idle_frame)

    def show_capturing(self) -> None:
        self._set_status("CAPTURING...", "capturing")
        self._show_only(self._capturing_frame)

    def render(self, view: QuestView | None) -> None:
        if view is None:
            self.show_idle()
        elif not view.recognized:
            self._show_not_recognized(view)
        else:
            self._show_quest(view)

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
        _play_beep("error")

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
        if not self._history or self._history[0].quest_name != view.quest_name:
            self._history.appendleft(view)
            self._recent_combo.configure(values=[v.quest_name for v in self._history])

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

        for row_f, tag, desc in self._objective_rows:
            row_f.pack_forget()
        for (obj_type, description), (row_f, tag, desc) in zip(
            view.objectives, self._objective_rows
        ):
            label, color_key = theme_module.get_objective_tag(obj_type)
            tag.configure(text=label, bg=t[color_key], fg=t["card"] if color_key != "muted" else t["fg"])
            desc.configure(text=description)
            row_f.pack(fill="x", anchor="w")
        if not view.objectives:
            row_f, tag, desc = self._objective_rows[0]
            tag.configure(text="", bg=t["card"])
            desc.configure(text="(No objective text available)")
            row_f.pack(fill="x", anchor="w")

        if view.required_items:
            self._items_row.pack(fill="x", pady=(0, 14), before=self._map_row_widget())
            self._items_label.configure(text="\n".join(f"•  {i}" for i in view.required_items))
        else:
            self._items_row.pack_forget()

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
                    img.thumbnail((150, 100))
                    photo = ImageTk.PhotoImage(img)
                except OSError:
                    continue
                self._wiki_thumb_photos.append(photo)
                lbl.configure(image=photo, bg=t["card"])
                lbl.pack(side="left", padx=(0, 8))
                full_url = info["full_url"]
                lbl.bind("<Button-1>", lambda _e, u=full_url: webbrowser.open(u))
            if self._wiki_thumb_photos:
                self._wiki_images_heading.pack(anchor="w", pady=(14, 6))
                self._wiki_thumb_frame.pack(fill="x", pady=(0, 12), anchor="w")

        self._wiki_btn.configure(state="normal" if view.wiki_link else "disabled")

        self._show_only(self._quest_frame)
        self._quest_canvas.yview_moveto(0)
        _play_beep("match")

    def _map_row_widget(self) -> tk.Frame:
        # The map card frame, used as the `before=` anchor for the items card
        # so pack order stays: header, objectives, items, map, actions.
        for child in self._quest_scroll_frame.winfo_children():
            if child is not self._items_row and hasattr(child, "_strip") \
                    and child._accent_key == "accent" and child.winfo_children()[1] is self._map_name_label.master:
                return child
        return self._items_row

    # -- interactions ----------------------------------------------------

    def _toggle_pin(self) -> None:
        config.settings.always_on_top = not config.settings.always_on_top
        config.settings.save()
        self.apply_topmost()

    def _submit_search(self) -> None:
        text = self._search_var.get().strip()
        if not text or self.on_search is None:
            return
        self.show_capturing()
        self.on_search(text)

    def _on_recent_selected(self, _event=None) -> None:
        name = self._recent_var.get()
        for v in self._history:
            if v.quest_name == name:
                self._show_quest(v)
                break

    def _open_wiki(self) -> None:
        if self._current_view and self._current_view.wiki_link:
            webbrowser.open(self._current_view.wiki_link)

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
        wrap_width = max(event.width - 100, 200)
        for lbl in (self._idle_hint, self._nr_label, self._quest_title, self._items_label):
            lbl.configure(wraplength=wrap_width)
        for _row_f, _tag, desc in self._objective_rows:
            desc.configure(wraplength=max(wrap_width - 80, 160))

    # -- settings dialog ---------------------------------------------------

    def open_settings(self) -> None:
        SettingsDialog(self)


class SettingsDialog(tk.Toplevel):
    """Modal settings editor. Applies + persists to settings.json on Save."""

    def __init__(self, dashboard: QuestDashboard):
        super().__init__(dashboard.root)
        self.dashboard = dashboard
        self.title("Settings")
        self.resizable(False, False)
        self.transient(dashboard.root)
        self.grab_set()

        t = theme_module.get_theme(config.settings.theme)
        self.configure(bg=t["bg"])

        form = tk.Frame(self, bg=t["bg"], padx=24, pady=20)
        form.pack(fill="both", expand=True)

        tk.Label(form, text="SETTINGS", font=("Segoe UI", 13, "bold"),
                 bg=t["bg"], fg=t["accent"]).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 14))

        s = config.settings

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

        row = 1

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

        button_row = tk.Frame(form, bg=t["bg"])
        button_row.grid(row=row, column=0, columnspan=2, sticky="e", pady=(16, 0))
        tk.Button(button_row, text="CANCEL", relief="flat", bd=0, cursor="hand2",
                  bg=t["button_bg"], fg=t["fg_dim"], font=("Segoe UI", 9, "bold"),
                  padx=14, pady=6, command=self.destroy).pack(side="right", padx=(8, 0))
        tk.Button(button_row, text="SAVE", relief="flat", bd=0, cursor="hand2",
                  bg=t["accent"], fg=t["card"], font=("Segoe UI", 9, "bold"),
                  padx=14, pady=6, command=self._save).pack(side="right")

    def _update_size_readout(self, *_args) -> None:
        self._size_readout.configure(text=f"{self._size_fraction.get():.0%}")

    def _update_thresh_readout(self, *_args) -> None:
        self._thresh_readout.configure(text=f"{self._threshold.get():.0%}")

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

        label = self._monitor_var.get()
        if label:
            s.dashboard_monitor_index = int(label.split(":")[0])

        s.save()

        self.dashboard.apply_theme()
        self.dashboard.apply_topmost()
        self.dashboard.reposition()
        if hotkeys_changed and self.dashboard.on_hotkeys_changed:
            self.dashboard.on_hotkeys_changed()

        self.destroy()
