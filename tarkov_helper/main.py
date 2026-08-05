"""Entry point: orchestration, and (once validated) the global hotkey listener.

This module never touches the game process -- it only takes screenshots
(capture.py, same as a user pressing PrintScreen) and shows a separate
overlay window (overlay.py). No memory reading, no code injection, no
automation of game input.

Recommended order of operations (see README.md):
  1. Validate the pipeline against a saved screenshot:
       python -m tarkov_helper.main --test-image path/to/screenshot.png
  2. Only once that reliably recognizes your quest journal screenshots,
       try live mode:
       python -m tarkov_helper.main
"""

from __future__ import annotations

import argparse
import ctypes
import sys
import threading

from PIL import Image

from . import capture, config, highlight, ocr, overlay, progress, tarkov_api, wiki


def _find_local_map_image(normalized_name: str | None) -> str | None:
    if not normalized_name:
        return None
    for ext in (".jpg", ".jpeg", ".png"):
        candidate = config.MAP_IMAGE_DIR / f"{normalized_name}{ext}"
        if candidate.exists():
            return str(candidate)
    return None


def _build_location_images(wiki_link: str | None) -> list[dict[str, str]]:
    """Best-effort marked-location screenshots from the quest's wiki page.

    Never raises -- wiki.py already swallows its own network errors, and a
    quest simply showing no location images is an existing, handled case.
    """
    results = []
    for info in wiki.get_location_images(wiki_link):
        path = wiki.get_cached_thumbnail(info["thumb_url"])
        if path:
            results.append({"path": path, "full_url": info["full_url"], "title": info["title"]})
    return results


def _view_for_match(
    match: tarkov_api.QuestMatch,
    all_tasks: list[dict],
    raw_ocr_text: str = "",
    debug_capture_path: str | None = None,
) -> overlay.QuestView:
    task = match.task
    map_info = task.get("map") or {}
    trader_info = task.get("trader") or {}
    wiki_link = task.get("wikiLink")

    return overlay.QuestView(
        recognized=True,
        quest_id=task.get("id"),
        quest_name=task["name"],
        trader_name=trader_info.get("name"),
        match_confidence=match.score,
        min_player_level=task.get("minPlayerLevel"),
        kappa_required=bool(task.get("kappaRequired")),
        lightkeeper_required=bool(task.get("lightkeeperRequired")),
        objectives=tarkov_api.summarize_objectives(task),
        required_items=tarkov_api.summarize_required_items(task),
        map_name=map_info.get("name"),
        map_image_path=_find_local_map_image(map_info.get("normalizedName")),
        location_images=_build_location_images(wiki_link),
        unlocks_next=tarkov_api.find_unlocks(task, all_tasks),
        wiki_link=wiki_link,
        raw_ocr_text=raw_ocr_text,
        debug_capture_path=debug_capture_path,
    )


_DEBUG_CAPTURE_PATH = config.CACHE_DIR / "debug" / "last_capture.png"


def _extract_lines(
    image: Image.Image, exclude_rect: tuple[int, int, int, int] | None = None,
) -> tuple[list, str, str | None]:
    """OCR the capture, preferring the game's own highlighted-row tint over
    guessing from text size across the whole screen.

    The task list highlights whichever quest is selected with a distinct
    yellow-olive row tint (see highlight.py) -- when that band is found,
    OCR only reads that one row, which is a much stronger signal for "the
    quest you actually selected" than picking the largest text anywhere on
    screen, and works even when several quests are listed at once. Falls
    back to whole-image OCR if no band is found or it yields no usable
    text, so this never makes a working capture worse.

    exclude_rect (image-local pixel coords) blanks out the dashboard's own
    window before scanning for the highlight tint -- this app's own accent
    color falls in the same hue/sat/val range as the game's row highlight,
    so the always-on-top dashboard being visible in the capture would
    otherwise risk matching itself instead of the game.

    Always writes a debug overlay image (the band it found, if any, drawn
    on the capture) to a fixed path, returned as the third item -- lets you
    see exactly what was detected instead of only reading OCR text.
    """
    band = highlight.find_highlighted_band(image, exclude_rect=exclude_rect)
    debug_path: str | None = None
    try:
        highlight.save_debug_overlay(image, band, _DEBUG_CAPTURE_PATH, exclude_rect=exclude_rect)
        debug_path = str(_DEBUG_CAPTURE_PATH)
    except OSError:
        pass

    if band:
        lines = ocr.image_to_lines(image.crop(band))
        if ocr.extract_candidate_lines(lines):
            text = "\n".join(line for line, _height in lines)
            return lines, f"[Used highlighted quest row]\n{text}", debug_path

    lines = ocr.image_to_lines(image)
    text = "\n".join(line for line, _height in lines)
    return lines, f"[No highlighted row detected -- scanned full capture]\n{text}", debug_path


def build_quest_view(
    image: Image.Image, exclude_rect: tuple[int, int, int, int] | None = None,
) -> overlay.QuestView:
    """Run OCR -> fuzzy match -> view-model, for a single captured image."""
    lines, text, debug_path = _extract_lines(image, exclude_rect=exclude_rect)
    candidates = ocr.extract_candidate_lines(lines)

    if not candidates:
        return overlay.QuestView(
            recognized=False,
            not_recognized_reason="No text detected in capture",
            raw_ocr_text=text,
            debug_capture_path=debug_path,
        )

    tasks = tarkov_api.get_all_tasks()
    match = tarkov_api.find_best_match(candidates, tasks)

    if match is None:
        return overlay.QuestView(
            recognized=False,
            not_recognized_reason=(
                f'Quest not recognized (closest OCR text: "{candidates[0]}")'
            ),
            raw_ocr_text=text,
            debug_capture_path=debug_path,
        )

    return _view_for_match(match, tasks, raw_ocr_text=text, debug_capture_path=debug_path)


def _progress_counts(all_tasks: list[dict]) -> tuple[int, int, int, int]:
    """(kappa_done, kappa_total, lightkeeper_done, lightkeeper_total), where
    "done" means marked complete with the Mark Complete button (see
    progress.py) -- self-reported, never read from the game.
    """
    completed = progress.get_completed_quest_ids()
    kappa_total = kappa_done = lightkeeper_total = lightkeeper_done = 0
    for task in all_tasks:
        task_id = task.get("id")
        if task.get("kappaRequired"):
            kappa_total += 1
            if task_id in completed:
                kappa_done += 1
        if task.get("lightkeeperRequired"):
            lightkeeper_total += 1
            if task_id in completed:
                lightkeeper_done += 1
    return kappa_done, kappa_total, lightkeeper_done, lightkeeper_total


def _refresh_progress_counters(dashboard: overlay.QuestDashboard) -> None:
    """Recompute Kappa/Lightkeeper counters and push them to the sidebar.

    Safe to call from a background thread -- only the final UI update is
    marshalled onto the Tk thread. Swallows API errors since this is a
    best-effort sidebar refresh, not something that should ever interrupt
    the main capture/search flow.
    """
    try:
        tasks = tarkov_api.get_all_tasks()
    except tarkov_api.TarkovApiError:
        return
    counts = _progress_counts(tasks)
    dashboard.root.after(0, lambda: dashboard.update_progress_counters(*counts))


def build_quest_view_from_name(name: str) -> overlay.QuestView:
    """Look up a quest by typed name, bypassing OCR entirely (manual search)."""
    tasks = tarkov_api.get_all_tasks()
    match = tarkov_api.find_best_match([name], tasks)

    if match is None:
        return overlay.QuestView(
            recognized=False,
            not_recognized_reason=f'No quest found matching "{name}"',
        )

    return _view_for_match(match, tasks)


def _wire_preview(dashboard: overlay.QuestDashboard) -> None:
    """Fetch a larger rendition of a wiki image in the background once the
    preview dialog is already showing the small cached thumbnail.
    """

    def handle_preview_request(info: dict, dialog) -> None:
        def worker() -> None:
            larger_path = wiki.get_larger_rendition(info["title"])
            if larger_path:
                dashboard.root.after(
                    0, lambda: dialog.set_image(larger_path) if dialog.winfo_exists() else None
                )

        threading.Thread(target=worker, daemon=True).start()

    dashboard.on_preview_request = handle_preview_request


def run_test_pipeline(image_path: str) -> None:
    """Run the full pipeline once against a saved screenshot and show the dashboard.

    Opens the dashboard window (on the configured monitor) with the result
    and blocks until you close it. This is the intended way to validate OCR
    + matching + rendering before trying live hotkey capture.
    """
    image = capture.load_image(image_path)
    try:
        view = build_quest_view(image)
    except tarkov_api.TarkovApiError as exc:
        view = overlay.QuestView(recognized=False, not_recognized_reason=str(exc))

    if view.recognized:
        print(f"Matched: {view.quest_name!r} (confidence {view.match_confidence:.2f})")
    else:
        print(f"No match: {view.not_recognized_reason}")

    dashboard = overlay.QuestDashboard()
    _wire_preview(dashboard)
    dashboard.on_reset_progress = lambda: _refresh_progress_counters(dashboard)
    dashboard.on_quest_completed_changed = lambda: _refresh_progress_counters(dashboard)
    dashboard.render(view)
    _refresh_progress_counters(dashboard)
    dashboard.root.mainloop()


def _capture_origin() -> tuple[int, int]:
    """Top-left of whatever capture_screen() will actually capture --
    mirrors its region > monitor > full-desktop priority order, so
    on-screen coordinates (e.g. the dashboard's own window) can be
    translated into the captured image's pixel coordinates correctly.
    """
    region = config.settings.capture_region
    if region:
        return region["left"], region["top"]
    if config.settings.capture_monitor_index is not None:
        rect = capture.get_monitor_rect(config.settings.capture_monitor_index)
        return rect["left"], rect["top"]
    rect = capture.get_virtual_desktop_rect()
    return rect["left"], rect["top"]


def _dashboard_exclude_rect(dashboard: overlay.QuestDashboard) -> tuple[int, int, int, int] | None:
    """The dashboard's own window, in the capture's pixel coordinates.

    Must be read on the Tk thread. Returns None if the window is hidden
    (nothing to exclude) or its geometry looks unset.
    """
    root = dashboard.root
    try:
        if not root.winfo_viewable():
            return None
        x, y, w, h = root.winfo_x(), root.winfo_y(), root.winfo_width(), root.winfo_height()
    except Exception:  # noqa: BLE001 -- geometry read is best-effort
        return None
    if w <= 1 or h <= 1:
        return None
    origin_x, origin_y = _capture_origin()
    return (x - origin_x, y - origin_y, x - origin_x + w, y - origin_y + h)


def run_live() -> None:
    """Open the dashboard and listen for the global hotkeys."""
    import keyboard  # imported lazily so --test-image doesn't require it at all

    dashboard = overlay.QuestDashboard()
    _wire_preview(dashboard)
    dashboard.on_reset_progress = lambda: _refresh_progress_counters(dashboard)
    dashboard.on_quest_completed_changed = lambda: _refresh_progress_counters(dashboard)
    threading.Thread(target=lambda: _refresh_progress_counters(dashboard), daemon=True).start()

    def run_in_worker(job) -> None:
        def worker() -> None:
            try:
                view = job()
            except Exception as exc:  # noqa: BLE001 - surface any failure on the dashboard
                view = overlay.QuestView(
                    recognized=False, not_recognized_reason=f"Error: {exc}"
                )
            dashboard.root.after(0, lambda: dashboard.render(view))

        threading.Thread(target=worker, daemon=True).start()

    def handle_capture() -> None:
        def on_tk_thread() -> None:
            dashboard.show_capturing()
            exclude_rect = _dashboard_exclude_rect(dashboard)
            run_in_worker(lambda: build_quest_view(capture.capture_screen(), exclude_rect=exclude_rect))

        dashboard.root.after(0, on_tk_thread)

    def handle_dismiss() -> None:
        dashboard.root.after(0, dashboard.show_idle)

    def handle_search(name: str) -> None:
        run_in_worker(lambda: build_quest_view_from_name(name))

    hotkey_handles: list = []

    def register_hotkeys() -> None:
        # keyboard.unhook_all_hotkeys() breaks if called before any hotkey has
        # ever been registered (hits an uninitialized internal attribute), so
        # track our own handles and remove only those instead.
        for handle in hotkey_handles:
            keyboard.remove_hotkey(handle)
        hotkey_handles.clear()

        hotkey_handles.append(keyboard.add_hotkey(config.settings.capture_hotkey, handle_capture))
        hotkey_handles.append(keyboard.add_hotkey(config.settings.dismiss_hotkey, handle_dismiss))
        print(
            f"Listening: [{config.settings.capture_hotkey}] capture, "
            f"[{config.settings.dismiss_hotkey}] clear."
        )

    dashboard.on_search = handle_search
    dashboard.on_hotkeys_changed = register_hotkeys

    # --- system tray -------------------------------------------------
    # Optional and never fatal: if pystray can't initialize for some reason,
    # the app still runs identically, just without a tray icon -- the
    # window's close button falls back to actually closing it in that case.
    tray_icon = None
    window_visible = {"value": True}

    def hide_window() -> None:
        dashboard.root.withdraw()
        window_visible["value"] = False

    def show_window() -> None:
        dashboard.root.deiconify()
        dashboard.root.lift()
        dashboard.root.focus_force()
        window_visible["value"] = True

    def toggle_window() -> None:
        (hide_window if window_visible["value"] else show_window)()

    def quit_app() -> None:
        if tray_icon is not None:
            tray_icon.stop()
        dashboard.root.after(0, dashboard.root.destroy)

    try:
        from . import tray as tray_module

        tray_icon = tray_module.TrayIcon(
            on_toggle_window=lambda: dashboard.root.after(0, toggle_window),
            on_capture=handle_capture,
            on_clear=handle_dismiss,
            on_toggle_pin=lambda: dashboard.root.after(0, dashboard.toggle_pin),
            on_toggle_theme=lambda: dashboard.root.after(0, dashboard.toggle_theme),
            on_settings=lambda: dashboard.root.after(0, dashboard.open_settings),
            on_quit=quit_app,
            is_window_visible=lambda: window_visible["value"],
            is_pinned=lambda: config.settings.always_on_top,
            initial_theme=config.settings.theme,
        )
    except Exception as exc:  # noqa: BLE001 -- tray icon is a nice-to-have, never fatal
        print(f"Tray icon unavailable ({exc}); the close button will close the app normally.")
        tray_icon = None

    if tray_icon is not None:
        def handle_status_changed(key: str, text: str) -> None:
            tray_icon.set_status(key, text)
            # Only pop a notification if you can't already see the result --
            # avoid double-announcing something that's plainly on screen.
            if key in ("matched", "error") and not window_visible["value"]:
                tray_icon.notify(text)

        dashboard.on_status_changed = handle_status_changed
        dashboard.on_theme_changed = tray_icon.set_theme
        dashboard.root.protocol("WM_DELETE_WINDOW", hide_window)
        tray_icon.run_detached()

    register_hotkeys()
    print("Tarkov Quest Helper is running. Ctrl+C in this terminal to quit.")
    dashboard.root.mainloop()

    if tray_icon is not None:
        tray_icon.stop()


def _declare_dpi_awareness() -> None:
    """Tell Windows this app handles its own scaling.

    Without this, on any display scaled above 100% (very common -- 125%/
    150% is a default on plenty of monitors) Windows bitmap-stretches the
    whole Tk window after the fact instead of letting it render at native
    resolution. That can show up as blurry text, misaligned widgets, or
    stray blank regions that don't match the layout Tk actually computed --
    must run before any Tk window is created.
    """
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()  # older Windows fallback
        except (AttributeError, OSError):
            pass


def main() -> None:
    _declare_dpi_awareness()

    parser = argparse.ArgumentParser(description="Tarkov Quest Helper")
    parser.add_argument(
        "--test-image",
        metavar="PATH",
        help="Run the pipeline once against a screenshot file instead of "
        "listening for the hotkey.",
    )
    parser.add_argument(
        "--refresh-cache",
        action="store_true",
        help="Force-refresh the local tarkov.dev quest cache before running.",
    )
    parser.add_argument(
        "--list-monitors",
        action="store_true",
        help="Print detected monitor indices/names/resolutions and exit "
        "(use this to configure the dashboard monitor, in Settings or "
        "settings.json).",
    )
    args = parser.parse_args()

    if args.list_monitors:
        for i, mon in enumerate(capture.list_monitors(), start=1):
            primary = " (primary)" if mon.get("is_primary") else ""
            name = mon.get("name", "?")
            print(f"{i}: {mon['width']}x{mon['height']} at "
                  f"({mon['left']},{mon['top']}) -- {name}{primary}")
        return

    if args.refresh_cache:
        tarkov_api.get_all_tasks(force_refresh=True)

    if args.test_image:
        run_test_pipeline(args.test_image)
    else:
        run_live()


if __name__ == "__main__":
    main()
