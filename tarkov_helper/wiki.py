"""Best-effort quest location/guide images from the Escape from Tarkov wiki.

Quest wiki pages (escapefromtarkov.fandom.com) aren't structured data --
there's no API field marking "this image is the location screenshot" --
so this fetches every image on a quest's wiki page via the MediaWiki API
and filters out obvious non-content images (icons, banners) by filename
and size. What's left is usually the guide/location screenshots editors
attached to the page. Never raises: any failure just means no wiki images,
which the dashboard already handles like any other quest with no map art.

Results (including downloaded thumbnails) are cached locally, since wiki
content changes rarely.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import requests

from . import config

WIKI_API_URL = "https://escapefromtarkov.fandom.com/api.php"
USER_AGENT = "TarkovQuestHelper/1.0 (local desktop tool, no server-side use)"
THUMB_WIDTH = 480
MIN_DIMENSION = 200

_EXCLUDE_NAME_RE = re.compile(r"banner|icon|logo", re.IGNORECASE)


def _get(params: dict[str, Any]) -> dict[str, Any]:
    resp = requests.get(
        WIKI_API_URL, params={**params, "format": "json"}, timeout=20,
        headers={"User-Agent": USER_AGENT},
    )
    resp.raise_for_status()
    return resp.json()


def _page_title(wiki_link: str) -> str | None:
    path = urlparse(wiki_link).path  # e.g. "/wiki/Debut"
    if "/wiki/" not in path:
        return None
    return unquote(path.split("/wiki/", 1)[1])


def _looks_like_guide_image(title: str, width: int, height: int) -> bool:
    if width < MIN_DIMENSION or height < MIN_DIMENSION:
        return False
    if _EXCLUDE_NAME_RE.search(title):
        return False
    return True


def _fetch_page_images(title: str) -> list[dict[str, str]]:
    listing = _get({"action": "parse", "page": title, "prop": "images"})
    filenames = listing.get("parse", {}).get("images", [])
    if not filenames:
        return []

    file_titles = "|".join(f"File:{name}" for name in filenames)
    info = _get({
        "action": "query", "titles": file_titles, "prop": "imageinfo",
        "iiprop": "url|size", "iiurlwidth": THUMB_WIDTH,
    })
    pages = info.get("query", {}).get("pages", {})

    results = []
    for page in pages.values():
        imageinfo = page.get("imageinfo")
        if not imageinfo:
            continue
        ii = imageinfo[0]
        name = page.get("title", "")
        width, height = ii.get("width", 0), ii.get("height", 0)
        if not _looks_like_guide_image(name, width, height):
            continue
        results.append({
            "title": name,
            "full_url": ii.get("url", ""),
            "thumb_url": ii.get("thumburl") or ii.get("url", ""),
        })

    def relevance(item: dict[str, str]) -> int:
        t = item["title"].lower()
        return 0 if ("map" in t or "location" in t) else 1

    results.sort(key=relevance)
    return results


def _index_cache_path() -> Path:
    return config.CACHE_DIR / "wiki_images.json"


def _load_index_cache() -> dict[str, Any]:
    path = _index_cache_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_index_cache(cache: dict[str, Any]) -> None:
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _index_cache_path().write_text(json.dumps(cache), encoding="utf-8")


def get_location_images(wiki_link: str | None, max_images: int = 4) -> list[dict[str, str]]:
    """Return up to max_images {"title","full_url","thumb_url"} dicts."""
    if not wiki_link:
        return []
    title = _page_title(wiki_link)
    if not title:
        return []

    cache = _load_index_cache()
    entry = cache.get(title)
    if entry and time.time() - entry["fetched_at"] <= config.WIKI_IMAGE_CACHE_TTL_SECONDS:
        return entry["images"][:max_images]

    try:
        images = _fetch_page_images(title)
    except (requests.RequestException, KeyError, ValueError):
        return entry["images"][:max_images] if entry else []

    cache[title] = {"fetched_at": time.time(), "images": images}
    _save_index_cache(cache)
    return images[:max_images]


def _thumb_cache_path(url: str) -> Path:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    ext = Path(urlparse(url).path).suffix or ".jpg"
    return config.CACHE_DIR / "wiki_thumbs" / f"{digest}{ext}"


def get_cached_thumbnail(url: str) -> str | None:
    """Download (once) and return a local file path for a thumbnail URL."""
    if not url:
        return None
    dest = _thumb_cache_path(url)
    if dest.exists():
        return str(dest)
    try:
        resp = requests.get(url, timeout=20, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
    except requests.RequestException:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(resp.content)
    return str(dest)


def get_larger_rendition(file_title: str, width: int = 1400) -> str | None:
    """Fetch (once, cached) a bigger rendition of a wiki image, for the
    in-app preview dialog -- the small gallery thumbnails are only
    THUMB_WIDTH px wide, too soft to view large.
    """
    title = file_title if file_title.startswith("File:") else f"File:{file_title}"
    try:
        info = _get({
            "action": "query", "titles": title, "prop": "imageinfo",
            "iiprop": "url", "iiurlwidth": width,
        })
        page = next(iter(info.get("query", {}).get("pages", {}).values()), {})
        imageinfo = page.get("imageinfo")
        if not imageinfo:
            return None
        url = imageinfo[0].get("thumburl") or imageinfo[0].get("url")
    except (requests.RequestException, KeyError, StopIteration):
        return None
    return get_cached_thumbnail(url)
