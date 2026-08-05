"""tarkov.dev JSON REST API client: fetch, localize, cache, and fuzzy-match quests.

Originally built against tarkov.dev's GraphQL API (api.tarkov.dev/graphql),
but that endpoint has been down for an extended period. Per the tarkov.dev
maintainer, the site itself now runs on the JSON REST API
(json.tarkov.dev), not GraphQL, so this module was switched to match --
same idea (fetch quest data, resolve names, cache locally), different wire
format.

The REST API's localization scheme: a base response (e.g. `/regular/tasks`)
has translatable fields filled with placeholder strings (typically
"<id> <field>"), and a companion `_en` response is a flat dict mapping
those exact placeholder strings to real English text. `_localize()` below
does a blanket recursive substitution rather than parsing the response's
`translations` JSONPath list -- simpler, no JSONPath dependency, and safe
because the placeholder strings can't collide with real content.

Cross-references (trader/map/item IDs -> names) are resolved into each
task after fetching, so the rest of the app can keep treating a task like
a single self-contained object.
"""

from __future__ import annotations

import difflib
import json
import time
from dataclasses import dataclass
from typing import Any

import requests

from . import config

BASE_URL = "https://json.tarkov.dev"
GAME_MODE = "regular"  # tarkov.dev also serves "pve" and "pvp-season"


class TarkovApiError(RuntimeError):
    pass


@dataclass
class QuestMatch:
    task: dict[str, Any]
    score: float
    matched_candidate: str


def _get(path: str, timeout: int = 30) -> dict[str, Any]:
    url = f"{BASE_URL}/{GAME_MODE}/{path}"
    try:
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise TarkovApiError(f"Failed to reach tarkov.dev API ({url}): {exc}") from exc
    return resp.json()


# Keys whose values are IDs/references, never translatable display text.
# Excluding them from localization matters because a raw ID string can
# coincidentally *be* the translation key for some other field -- verified
# case: an objective's own "id" is literally used as the translation key
# for its "description", so a blanket string replace was silently
# overwriting every objective's id with its description text.
_ID_KEYS = frozenset({"id", "trader", "map", "task", "items", "questItem", "markerItem"})


def _localize(obj: Any, translations: dict[str, str]) -> Any:
    if isinstance(obj, dict):
        return {
            k: (v if k in _ID_KEYS else _localize(v, translations))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_localize(v, translations) for v in obj]
    if isinstance(obj, str):
        return translations.get(obj, obj)
    return obj


def _fetch_localized(path: str) -> Any:
    """Fetch a base endpoint + its English translations, localized in place."""
    base = _get(path)
    translations = _get(f"{path}_en").get("data", {})
    return _localize(base.get("data"), translations)


def _fetch_maps_lookup() -> dict[str, dict[str, Any]]:
    # The maps endpoint's data is a wrapper ({"maps": {...}, "goonReports":
    # [...], "mobs": {...}, ...}), same pattern as tasks/items -- not a flat
    # id-keyed dict on its own.
    maps = (_fetch_localized("maps") or {}).get("maps", {})
    return {
        mid: {"id": mid, "name": m.get("name"), "normalizedName": m.get("normalizedName")}
        for mid, m in maps.items()
    }


def _fetch_traders_lookup() -> dict[str, dict[str, Any]]:
    traders = _fetch_localized("traders") or {}
    return {
        tid: {"id": tid, "name": t.get("name"), "normalizedName": t.get("normalizedName")}
        for tid, t in traders.items()
    }


def _fetch_items_lookup() -> dict[str, dict[str, Any]]:
    # Localizing the unwrapped catalog (not the raw {"items": {...}} envelope
    # via _fetch_localized) matters here specifically: the envelope's own
    # wrapper key is spelled "items", identical to the ID-reference key
    # _ID_KEYS excludes for objective item lists, so localizing the envelope
    # as-is would skip the whole catalog and leave every item's name/
    # shortName as its raw, untranslated "<id> Name" placeholder string.
    raw = _get("items")
    translations = _get("items_en").get("data", {})
    items = _localize((raw.get("data") or {}).get("items", {}), translations)
    return {
        iid: {"id": iid, "name": it.get("name"), "shortName": it.get("shortName")}
        for iid, it in items.items()
    }


def _resolve_task(task: dict[str, Any], maps: dict, traders: dict, items: dict) -> dict[str, Any]:
    """Replace ID references (trader/map/items) with the resolved objects
    the rest of the app expects, mirroring the old GraphQL response shape.
    """
    task = dict(task)
    trader_id = task.get("trader")
    task["trader"] = traders.get(trader_id, {"name": None}) if trader_id else None

    map_id = task.get("map")
    task["map"] = maps.get(map_id) if map_id else None

    resolved_objectives = []
    for obj in task.get("objectives") or []:
        obj = dict(obj)
        if obj.get("items"):
            obj["items"] = [items.get(iid, {"name": iid, "shortName": iid}) for iid in obj["items"]]
        resolved_objectives.append(obj)
    task["objectives"] = resolved_objectives

    return task


def _cache_paths() -> dict[str, Any]:
    return {
        "tasks": config.CACHE_DIR / "tasks.json",
        "maps": config.CACHE_DIR / "maps.json",
        "traders": config.CACHE_DIR / "traders.json",
        "items": config.CACHE_DIR / "items.json",
    }


def _cache_is_fresh() -> bool:
    tasks_path = _cache_paths()["tasks"]
    if not tasks_path.exists():
        return False
    age = time.time() - tasks_path.stat().st_mtime
    return age <= config.QUEST_CACHE_TTL_SECONDS


def _load_cache() -> list[dict[str, Any]] | None:
    if not _cache_is_fresh():
        return None
    try:
        with open(_cache_paths()["tasks"], encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _write_cache(tasks: list[dict[str, Any]], maps: dict, traders: dict, items: dict) -> None:
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    paths = _cache_paths()
    with open(paths["tasks"], "w", encoding="utf-8") as f:
        json.dump(tasks, f)
    with open(paths["maps"], "w", encoding="utf-8") as f:
        json.dump(maps, f)
    with open(paths["traders"], "w", encoding="utf-8") as f:
        json.dump(traders, f)
    with open(paths["items"], "w", encoding="utf-8") as f:
        json.dump(items, f)


def _fetch_all_tasks() -> list[dict[str, Any]]:
    maps = _fetch_maps_lookup()
    traders = _fetch_traders_lookup()
    items = _fetch_items_lookup()

    raw_tasks = (_fetch_localized("tasks") or {}).get("tasks", {})
    tasks = [_resolve_task(t, maps, traders, items) for t in raw_tasks.values()]

    _write_cache(tasks, maps, traders, items)
    return tasks


def get_all_tasks(force_refresh: bool = False) -> list[dict[str, Any]]:
    """Return the full quest list, using the local cache when it's fresh."""
    if not force_refresh:
        cached = _load_cache()
        if cached is not None:
            return cached
    return _fetch_all_tasks()


def _match_score(candidate_lower: str, name_lower: str) -> float:
    """difflib ratio, penalized by how different the two lengths are.

    Plain SequenceMatcher.ratio() is length-normalized in a way that lets a
    much shorter candidate score deceptively high against a longer query
    just by being a clean substring -- e.g. "fuel crisis" vs "Crisis"
    scores 0.71 on ratio() alone despite "Crisis" accounting for barely
    half the query and dropping an entire word. Multiplying by the
    shorter/longer length ratio pushes mismatched-length pairs down
    sharply while leaving same-length (or near-same-length, e.g. minor OCR
    noise) pairs essentially untouched.
    """
    ratio = difflib.SequenceMatcher(None, candidate_lower, name_lower).ratio()
    shorter, longer = sorted((len(candidate_lower), len(name_lower)))
    if longer == 0:
        return 0.0
    return ratio * (shorter / longer)


def find_best_match(
    candidates: list[str],
    tasks: list[dict[str, Any]],
    threshold: float | None = None,
) -> QuestMatch | None:
    """Fuzzy-match OCR candidate lines against known quest names.

    Tries every candidate line against every quest name and keeps the best
    scoring pair. Returns None if nothing clears `threshold` -- callers
    should treat that as "quest not recognized" rather than guessing.
    """
    if threshold is None:
        threshold = config.settings.match_confidence_threshold
    best: QuestMatch | None = None

    for candidate in candidates:
        candidate_lower = candidate.lower()
        for task in tasks:
            name = task.get("name") or ""
            score = _match_score(candidate_lower, name.lower())
            if best is None or score > best.score:
                best = QuestMatch(task=task, score=score, matched_candidate=candidate)

    if best is None or best.score < threshold:
        return None
    return best


def summarize_objectives(task: dict[str, Any], max_items: int = 6) -> list[tuple[str, str]]:
    """Build (type, description) pairs for the task's objectives.

    `type` is the API's raw objective type string (e.g. "giveItem", "shoot",
    "extract") used for tagging in the UI.
    """
    lines = []
    for obj in task.get("objectives", [])[:max_items]:
        desc = (obj.get("description") or "").strip()
        if desc:
            lines.append((obj.get("type") or "", desc))
    return lines


def find_unlocks(task: dict[str, Any], all_tasks: list[dict[str, Any]]) -> list[str]:
    """Names of tasks that list `task` as a requirement -- i.e. what
    turning this one in opens up next.
    """
    task_id = task.get("id")
    if not task_id:
        return []
    names = []
    for other in all_tasks:
        if other.get("id") == task_id:
            continue
        reqs = other.get("taskRequirements") or []
        if any(r.get("task") == task_id for r in reqs):
            names.append(other.get("name") or "")
    return [n for n in names if n]


def summarize_required_items(task: dict[str, Any]) -> list[str]:
    """Build short lines for items the task's objectives call for handing in.

    Only covers `giveItem`-style objectives (TaskObjectiveItem), which is
    the data the API actually gives us structured item/count info for.
    """
    lines = []
    for obj in task.get("objectives", []):
        items = obj.get("items")
        count = obj.get("count")
        if not items:
            continue
        names = " or ".join(i.get("shortName") or i.get("name") or "?" for i in items)
        fir = " (FiR)" if obj.get("foundInRaid") else ""
        if count:
            lines.append(f"{names} x{count}{fir}")
        else:
            lines.append(f"{names}{fir}")
    return lines


def find_objective_zone(task: dict[str, Any]) -> dict[str, Any] | None:
    """Return the first objective zone with a position, if any.

    Used to decide whether/where to mark a location on the map image.
    """
    for obj in task.get("objectives", []):
        for zone in obj.get("zones") or []:
            if zone.get("position"):
                return zone
    return None
