"""Locally-tracked quest completion: quests you've explicitly marked done
with the "Mark Complete" button, so you can track progress toward Kappa/
Lightkeeper.

This is deliberately self-reported, not read from the game -- the app never
reads game state, so "completed" means "you clicked Mark Complete," nothing
more. The game has no idea this bookkeeping exists.

Persisted to cache/progress.json. Not tied to a specific wipe (there's no
reliable way to detect a wipe from outside the game) -- reset manually via
Settings > Reset Progress when a new wipe starts.
"""

from __future__ import annotations

import json

from . import config

_PROGRESS_FILE = config.CACHE_DIR / "progress.json"


def _load() -> dict:
    if not _PROGRESS_FILE.exists():
        return {"completed_quest_ids": []}
    try:
        data = json.loads(_PROGRESS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"completed_quest_ids": []}
    data.setdefault("completed_quest_ids", [])
    return data


def _save(data: dict) -> None:
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _PROGRESS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def is_quest_completed(quest_id: str | None) -> bool:
    if not quest_id:
        return False
    return quest_id in _load()["completed_quest_ids"]


def set_quest_completed(quest_id: str | None, done: bool) -> None:
    if not quest_id:
        return
    data = _load()
    ids = set(data["completed_quest_ids"])
    if done:
        ids.add(quest_id)
    else:
        ids.discard(quest_id)
    data["completed_quest_ids"] = sorted(ids)
    _save(data)


def get_completed_quest_ids() -> set[str]:
    return set(_load()["completed_quest_ids"])


def reset_all() -> None:
    """Clear completed-quest progress. Recent-quests history (overlay.py's
    own persistence) is cleared separately since it's a plain sidebar
    convenience, not "progress" in this sense.
    """
    _save({"completed_quest_ids": []})
