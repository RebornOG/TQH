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
import threading

from PIL import Image

from . import capture, config, ocr, overlay, tarkov_api, wiki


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


def _view_for_match(match: tarkov_api.QuestMatch, raw_ocr_text: str = "") -> overlay.QuestView:
    task = match.task
    map_info = task.get("map") or {}
    trader_info = task.get("trader") or {}
    wiki_link = task.get("wikiLink")

    return overlay.QuestView(
        recognized=True,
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
        wiki_link=wiki_link,
        raw_ocr_text=raw_ocr_text,
    )


def build_quest_view(image: Image.Image) -> overlay.QuestView:
    """Run OCR -> fuzzy match -> view-model, for a single captured image."""
    text = ocr.image_to_text(image)
    candidates = ocr.extract_candidate_lines(text)

    if not candidates:
        return overlay.QuestView(
            recognized=False,
            not_recognized_reason="No text detected in capture",
            raw_ocr_text=text,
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
        )

    return _view_for_match(match, raw_ocr_text=text)


def build_quest_view_from_name(name: str) -> overlay.QuestView:
    """Look up a quest by typed name, bypassing OCR entirely (manual search)."""
    tasks = tarkov_api.get_all_tasks()
    match = tarkov_api.find_best_match([name], tasks)

    if match is None:
        return overlay.QuestView(
            recognized=False,
            not_recognized_reason=f'No quest found matching "{name}"',
        )

    return _view_for_match(match)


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
    dashboard.render(view)
    dashboard.root.mainloop()


def run_live() -> None:
    """Open the dashboard and listen for the global hotkeys."""
    import keyboard  # imported lazily so --test-image doesn't require it at all

    dashboard = overlay.QuestDashboard()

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
        dashboard.root.after(0, dashboard.show_capturing)
        run_in_worker(lambda: build_quest_view(capture.capture_screen()))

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

    register_hotkeys()
    print("Tarkov Quest Helper is running. Ctrl+C in this terminal to quit.")
    dashboard.root.mainloop()


def main() -> None:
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
