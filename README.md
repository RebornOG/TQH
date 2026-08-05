# Tarkov Quest Helper

A manually-triggered helper for Escape from Tarkov players. Press a hotkey
while the in-game quest journal is open, and it takes a screenshot, OCRs the
quest name, looks it up on [tarkov.dev](https://tarkov.dev), and shows the
objectives and (if available) a map image on a dashboard window that lives
on your second monitor.

The UI is styled after Tarkov's own gunmetal-and-gold look (colors pulled
from tarkov.dev's site CSS) -- angular accent-strip cards, HUD-style corner
brackets, tagged objective rows -- rather than a generic app window.

> **Data source note:** tarkov.dev's GraphQL API (`api.tarkov.dev/graphql`)
> has been down for an extended period. Per the maintainer, the site itself
> now runs on the JSON REST API (`json.tarkov.dev`), not GraphQL, so this
> tool was switched to match -- see [`tarkov_api.py`](tarkov_helper/tarkov_api.py)
> for how localization/ID resolution is handled.

## Features

- **Persistent dashboard** on a monitor of your choice, idle until triggered,
  styled after Tarkov's own UI (dark gunmetal/gold, or a tan "dossier" light
  variant).
- **Global hotkeys** to capture and clear, both rebindable live from the app.
- **Manual search** -- type a quest name directly if OCR ever comes up empty
  or you just want to look something up without opening the journal.
- **Recent quests dropdown** -- jump back to anything you've looked up this
  session without re-capturing.
- **Tagged objectives** -- each objective is labeled by type (HANDOVER,
  ELIMINATE, EXTRACT, ...), color-coded for quick scanning.
- **Quest badges** -- trader, minimum level, Kappa/Lightkeeper requirement,
  shown right under the title.
- **Items needed** section, pulled from the API's structured objective data.
- **Wiki guide images** -- marked location/guide screenshots pulled straight
  from the quest's Escape from Tarkov wiki page (the same images you'd see
  browsing the wiki yourself), click any thumbnail to open it full-size.
- **Open Wiki** button -- one click to the full quest page for details this
  tool doesn't show (e.g. full item/reward breakdowns).
- **Copy Brief** button -- copies a full plain-text summary (name, trader,
  level, objectives, items, map) to your clipboard.
- **Status indicator** (idle / capturing / matched / not recognized) with a
  progress bar during capture, so you always know what the app is doing.
- **Quick pin toggle** in the header -- flip always-on-top without opening
  Settings.
- **Optional capture/error sound** -- an audible cue so you don't have to
  glance at the screen to know a capture finished (Windows only).
- **"Show OCR text"** on a failed match -- see exactly what OCR read, to help
  you tune `CAPTURE_REGION` or the confidence threshold.
- **In-app Settings dialog** (gear icon) -- hotkeys, monitor, window size,
  match confidence, theme, always-on-top, and sound, all applied live and
  saved to `settings.json` next to the app. No code edits or rebuilds needed.

## What this tool does NOT do

This is a strict design constraint, not a preference:

- No reading of the game's process memory.
- No code injection into the game.
- No automation of game input/actions.

It only takes screenshots (the same as a user pressing PrintScreen) and
displays a separate, independent overlay window. It has no more access to
the game than any other application on your desktop.

## Project structure

```
tarkov_helper/
  main.py          # entry point, hotkey listener, orchestration
  capture.py       # screenshot logic
  ocr.py           # image -> text, plus quest-name extraction/cleanup
  tarkov_api.py    # tarkov.dev JSON REST API client + quest fuzzy matching
  wiki.py          # best-effort location/guide images from the EFT wiki
  overlay.py       # dashboard window + Settings dialog rendering
  theme.py         # Tarkov-derived color palettes + objective-type tags
  config.py        # Settings dataclass, load/save to settings.json
  cache/           # local tarkov.dev data cache (auto-created)
  assets/maps/     # optional local map images (see below)
run.py                  # entry point used for the standalone .exe build
settings.json           # user settings (auto-created on first save; see Settings)
requirements.txt
requirements-dev.txt    # build-only deps (PyInstaller)
TarkovQuestHelper.spec  # PyInstaller build recipe
README.md
```

## Setup

### 1. Install Tesseract OCR (system binary)

`pytesseract` is a wrapper around the Tesseract binary -- it does not bundle
it. Install it separately:

- **Windows**: download and run the installer from the
  [UB-Mannheim Tesseract build](https://github.com/UB-Mannheim/tesseract/wiki).
  Note the install path (default `C:\Program Files\Tesseract-OCR\tesseract.exe`).
- **macOS**: `brew install tesseract`
- **Linux**: `sudo apt install tesseract-ocr` (or your distro's equivalent)

If the binary isn't on your `PATH`, set `TESSERACT_CMD` in
[`tarkov_helper/config.py`](tarkov_helper/config.py) to its full path.

### 2. Install Python dependencies

```bash
pip install -r requirements.txt
```

`Pillow` is listed explicitly even though it's technically pulled in by
`pytesseract` -- this project also uses it directly for screenshot
conversion and map-image rendering.

### 3. Verify the pipeline against a saved screenshot (do this first)

Before trying live hotkey capture, validate OCR + matching + rendering
against a real screenshot of your quest journal:

```bash
python -m tarkov_helper.main --test-image path\to\your\screenshot.png
```

This runs the full pipeline once (OCR -> fuzzy match against tarkov.dev ->
dashboard) and prints what it matched (or why it didn't) to the terminal.
Use this to tune OCR/matching before moving to live mode.

### 4. Pick your second-monitor index

The dashboard is a persistent window that opens on a specific monitor at
startup. mss (the screenshot library) does not guarantee monitor index 1 is
your primary display -- enumeration order depends on your OS/drivers. Check
yours first:

```bash
python -m tarkov_helper.main --list-monitors
```

This prints each detected monitor's index, resolution, position, and
whether it's primary. You'll pick the monitor by this same index from the
Settings dialog once the app is running (or set `dashboard_monitor_index`
directly in `settings.json`).

### 5. Live mode

Once the test pipeline reliably recognizes your screenshots:

```bash
python -m tarkov_helper.main
```

The dashboard opens immediately on your configured monitor and sits idle.
Open the quest journal in-game to a specific quest and press **F9**
(default) -- the dashboard updates in place with the objectives, items
needed, and map. Press **F10** to clear it back to idle. You can also type
a quest name into the search bar at any time instead of capturing. The
window stays open the whole session; close it normally (or Ctrl+C the
terminal) to quit.

Click the **⚙ Settings** button in the top-right to change hotkeys, the
target monitor, window size, match confidence, theme, or always-on-top --
changes apply immediately and are saved to `settings.json`.

> Windows note: the `keyboard` library's global hook sometimes requires
> running the terminal as Administrator to catch key presses while a
> game has focus.

### 6. (Optional) Build a standalone .exe

Once you're happy running it from source, you can package it into a single
Windows executable so it launches without needing Python installed:

```bash
pip install -r requirements-dev.txt
pyinstaller TarkovQuestHelper.spec
```

This produces `dist\TarkovQuestHelper.exe`. It's a plain console app (not
`--windowed`) so you still see the "listening" / capture / error output in
a console window -- useful while you're still tuning things. Everything
else works the same: `TarkovQuestHelper.exe --list-monitors`,
`--test-image path\to\shot.png`, `--refresh-cache`, or no args for live
mode.

Tesseract still has to be installed separately on any machine that runs the
.exe -- PyInstaller bundles the Python app, not that binary.

If you'd rather have no console window at all, edit `TarkovQuestHelper.spec`
(change `console=True` to `console=False`) and rebuild -- you'll lose
visibility into errors and hotkey status, so it's worth doing only after
you've confirmed everything works.

## Configuration

Most day-to-day settings are editable from the **⚙ Settings** dialog in the
app (hotkeys, monitor, window size, match confidence, theme, always-on-top).
Saving writes them to `settings.json` next to `run.py` (or next to the
`.exe`, when running the packaged build) and applies them immediately --
hotkeys are re-registered, the window re-themed and repositioned, no
restart required.

A couple of options aren't in the dialog and are set directly in
[`tarkov_helper/config.py`](tarkov_helper/config.py) (defaults) or by hand
in `settings.json`:

- `capture_region` -- `null`/`None` for full screen, or a `{"top", "left",
  "width", "height"}` object to capture just the journal panel (faster +
  more accurate OCR than full screen).
- `tesseract_cmd` -- path to the Tesseract binary if not on `PATH`.
- `dashboard_fallback_monitor_index` -- used if your configured monitor
  isn't available (e.g. you unplug it).

Delete `settings.json` to reset everything to defaults.

## How matching works

1. OCR extracts the top few non-empty lines of text from the capture (manual
   search uses the typed text as the sole candidate instead).
2. Each candidate line is fuzzy-matched (via `difflib`) against every quest
   name returned by tarkov.dev.
3. The best-scoring match is used if it clears the match confidence setting
   (Settings dialog, default 0.6); otherwise the dashboard reports "quest
   not recognized" rather than showing a low-confidence guess -- use "Show
   OCR text" there to see what was actually read.

Quest, map, trader, and item data are cached locally under
`tarkov_helper/cache/` (`tasks.json`, `maps.json`, `traders.json`,
`items.json`) for 24 hours (`QUEST_CACHE_TTL_SECONDS`) to avoid re-fetching
on every hotkey press -- the item catalog alone is a large download
(~15MB raw from the API, trimmed down before caching). Force a refresh with
`--refresh-cache`.

## Map images

The tarkov.dev API doesn't expose a map image URL, so map art comes from
two places:

1. **Wiki guide images** (automatic, no setup) -- `wiki.py` fetches every
   image on the quest's Escape from Tarkov wiki page via the MediaWiki API
   and filters out obvious non-content images (icons, banners) by filename
   and size. There's no API field marking "this is the location screenshot",
   so this is a best-effort heuristic, not guaranteed data -- some quests
   (especially ones with no specific location objective) will show nothing
   here, and occasionally an unrelated image slips through the filter.
   Results are cached locally for 7 days (`WIKI_IMAGE_CACHE_TTL_SECONDS`)
   since wiki content rarely changes; thumbnails are downloaded once to
   `tarkov_helper/cache/wiki_thumbs/`. Click any thumbnail to open the
   full-resolution original in your browser.
2. **Your own local images** (optional, manual) -- drop an image named
   `<normalizedName>.jpg` (or `.png`) into `tarkov_helper/assets/maps/`,
   e.g. `factory.jpg`, `customs.jpg`, `woods.jpg`, to have it shown as the
   primary map for any quest on that map.

If neither is available, the dashboard falls back to showing the map name
as plain text.

Objective coordinates (where available from the API) are fetched but not
yet drawn as a marker on top of an image in v1 -- see
`tarkov_api.find_objective_zone()` as the extension point for that.

## Extending OCR accuracy

`ocr.py` defines an `OCREngine` interface. `TesseractEngine` is the v1
default. If OCR accuracy on your quest journal screenshots is poor, there's
a placeholder `EasyOCREngine` class to implement (`pip install easyocr`
first -- this adds a fairly heavy dependency, including `torch`, so it's
left unimplemented until it's actually needed).

## Known v1 limitations

- Objective lists show *all* of a matched quest's objectives, not just the
  ones you haven't completed yet -- the tool has no way to know your quest
  progress without reading game state, which it deliberately never does.
- Wiki guide images are heuristically filtered, not structured data -- a
  quest with no location objective may show none, and rarely an unrelated
  image can slip through (see "Map images" above).
- OCR accuracy depends heavily on in-game UI scale/resolution and capture
  region; narrowing `CAPTURE_REGION` to just the journal panel will help.
- Manual search and wiki image lookups both require internet access; the
  dashboard surfaces network failures rather than hanging silently, but
  there's no offline mode.
