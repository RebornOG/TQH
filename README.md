# Tarkov Quest Helper

A manually-triggered helper for Escape from Tarkov players. Press a hotkey
while the in-game quest journal is open, and it takes a screenshot, OCRs the
quest name, looks it up on [tarkov.dev](https://tarkov.dev), and shows the
objectives and (if available) a map image on a dashboard window that lives
on your second monitor.

The UI is styled after Tarkov's own gunmetal-and-gold look (colors pulled
from tarkov.dev's site CSS) -- a sidebar with recent quests, angular
accent-strip cards, HUD-style corner brackets, tagged objective rows --
rather than a generic app window. OCR runs on Windows' own built-in engine,
so the packaged `.exe` needs nothing installed to work out of the box.

> **Data source note:** tarkov.dev's GraphQL API (`api.tarkov.dev/graphql`)
> has been down for an extended period. Per the maintainer, the site itself
> now runs on the JSON REST API (`json.tarkov.dev`), not GraphQL, so this
> tool was switched to match -- see [`tarkov_api.py`](tarkov_helper/tarkov_api.py)
> for how localization/ID resolution is handled.

## Features

- **Persistent dashboard** on a monitor of your choice, idle until triggered,
  styled after Tarkov's own UI (dark gunmetal/gold, or a tan "dossier" light
  variant), with a sidebar for search/recent quests/quick actions.
- **System tray icon** -- shows current status on hover, a right-click menu
  (Show/Hide, Capture Now, Clear, Pin, Theme, Settings, Quit), and a native
  Windows notification on a match/error when the dashboard is hidden. The
  window's close button hides to tray instead of quitting; use the tray
  menu's Quit to actually exit.
- **Zero-install OCR** -- uses Windows' own OCR engine by default, so the
  packaged `.exe` needs nothing else installed to work.
- **Global hotkeys** to capture and clear, both rebindable live from the app.
- **Visual capture region selector** -- drag a box around the quest panel
  right from Settings instead of guessing coordinates; the default with no
  region set captures the full virtual desktop (all monitors) so it never
  silently reads the wrong screen.
- **Manual search** -- type a quest name directly if OCR ever comes up empty
  or you just want to look something up without opening the journal.
- **Recent quests sidebar list**, persisted across restarts -- click any
  entry to instantly re-show it (re-resolved from the local cache, no
  network round-trip).
- **Tagged objectives** -- each objective is labeled by type (HANDOVER,
  ELIMINATE, EXTRACT, ...), color-coded for quick scanning.
- **Mark Complete button** -- a manual toggle on each quest to track your own
  progress; the button and the Kappa/Lightkeeper sidebar counters below both
  reflect it, and the state persists across restarts. This is entirely
  self-reported -- the tool never reads game state, so "complete" means
  "you clicked the button," not anything detected in-game (see `progress.py`).
- **"Unlocks next" card** -- shows which quest(s) turning in the current one
  will make available, pulled from tarkov.dev's task requirement graph.
- **Kappa/Lightkeeper progress tracker** -- a sidebar counter showing how
  many Kappa- and Lightkeeper-required quests you've marked complete so far
  out of the total, driven entirely by the Mark Complete button above.
- **Quest badges** -- trader, minimum level, Kappa/Lightkeeper requirement,
  shown right under the title.
- **Items needed** section, pulled from the API's structured objective data.
- **Wiki guide images** -- marked location/guide screenshots pulled straight
  from the quest's Escape from Tarkov wiki page, shown as a larger thumbnail
  gallery. Click one to open an **in-app preview** (not your browser) --
  starts with the cached thumbnail instantly, then swaps in a
  higher-resolution version once it's fetched in the background.
- **Open Wiki** button -- one click to the full quest page for details this
  tool doesn't show (e.g. full item/reward breakdowns).
- **Copy Brief** button -- copies a full plain-text summary (name, trader,
  level, objectives, items, map) to your clipboard.
- **Status indicator** (idle / capturing / matched / not recognized) with a
  pulsing dot and progress bar during capture, so you always know what the
  app is doing.
- **Quick pin/theme toggles** in the sidebar -- flip always-on-top or
  dark/light without opening Settings.
- **Optional match/error chimes** -- two short, soft generated tones (not a
  raw system beep) so you don't have to glance at the screen to know a
  capture finished. Only plays for genuinely new captures/searches, not
  when you revisit something from Recent Quests (Windows only).
- **"Show OCR text"** on a failed match -- see exactly what OCR read, to help
  you tune `CAPTURE_REGION` or the confidence threshold.
- **In-app Settings dialog** (gear icon) -- hotkeys, monitor, window size,
  match confidence, theme, always-on-top, and sound, all applied live and
  saved to `settings.json` next to the app. No code edits or rebuilds needed.
- **Reset progress** (Settings > Progress) -- one button (with a confirm
  step) to clear marked-complete quests and Recent Quests history all at
  once, for starting a fresh wipe. There's no automatic wipe detection --
  the app has no way to know one happened.
- Subtle motion throughout (dialog fade-ins, button hover states, a status
  pulse while capturing) -- kept light on purpose, not flashy.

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
  highlight.py     # detects the game's own highlighted-quest-row tint
  ocr.py           # image -> text, plus quest-name extraction/cleanup
  tarkov_api.py    # tarkov.dev JSON REST API client + quest fuzzy matching
  wiki.py          # best-effort location/guide images from the EFT wiki
  tray.py          # system tray icon (status, menu, notifications)
  progress.py      # self-reported quest-completion tracking, local only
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

### 1. Install Python dependencies

```bash
pip install -r requirements.txt
```

OCR defaults to **Windows' own OCR engine** (via `winocr`/`winsdk`) -- it
ships with Windows 10/11, so there's nothing extra to install. Requires
Windows 10 (2004+) or Windows 11. `Pillow` is listed explicitly even though
it's also a `pytesseract` dependency -- this project uses it directly for
screenshot conversion and map-image rendering. See "Extending/changing OCR"
below if you'd rather use Tesseract.

### 2. Verify the pipeline against a saved screenshot (do this first)

Before trying live hotkey capture, validate OCR + matching + rendering
against a real screenshot of your quest journal:

```bash
python -m tarkov_helper.main --test-image path\to\your\screenshot.png
```

This runs the full pipeline once (OCR -> fuzzy match against tarkov.dev ->
dashboard) and prints what it matched (or why it didn't) to the terminal.
Use this to tune OCR/matching before moving to live mode.

### 3. Pick your second-monitor index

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

### 4. Live mode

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

Click **⚙ SETTINGS** in the sidebar to change hotkeys, the target monitor,
window size, match confidence, theme, or always-on-top -- changes apply
immediately and are saved to `settings.json`. **PIN** and **TOGGLE THEME**
in the sidebar are one-click shortcuts for the two settings you're likely
to flip most often.

> Windows note: the `keyboard` library's global hook sometimes requires
> running the terminal as Administrator to catch key presses while a
> game has focus.

### 5. (Optional) Build a standalone .exe

Once you're happy running it from source, you can package it into a single
Windows executable so it launches without needing Python installed:

```bash
pip install -r requirements-dev.txt
pyinstaller TarkovQuestHelper.spec
```

This produces `dist\TarkovQuestHelper.exe`. It's a windowed build --
no console window pops up alongside the dashboard. Everything works the
same as running from source: `TarkovQuestHelper.exe --list-monitors`,
`--test-image path\to\shot.png`, `--refresh-cache`, or no args for live
mode -- those flags just won't have anywhere visible to print output to
(there's no console to print to), so use `--test-image` from source
(`python -m tarkov_helper.main`) if you need to see match/error text while
tuning things.

Nothing else needs installing on the machine that runs the `.exe` --
OCR uses Windows' built-in engine, bundled automatically by PyInstaller.

If you want the console back (e.g. to debug something in the packaged
build specifically), edit `TarkovQuestHelper.spec` and change
`console=False` back to `console=True`, then rebuild.

## Configuration

Most day-to-day settings are editable from the **⚙ Settings** dialog in the
app: hotkeys, dashboard monitor, window size, match confidence, theme,
always-on-top, sound, capture monitor, capture region, and highlight
color calibration. Saving writes them to `settings.json` next to `run.py`
(or next to the `.exe`, when running the packaged build) and applies them
immediately -- hotkeys are re-registered, the window re-themed and
repositioned, no restart required.

A couple of options aren't in the dialog and are set directly in
[`tarkov_helper/config.py`](tarkov_helper/config.py) (defaults) or by hand
in `settings.json`:

- `ocr_backend` -- `"windows"` (default) or `"tesseract"`; see
  "Extending/changing OCR" below.
- `tesseract_cmd` -- path to the Tesseract binary if not on `PATH` (only
  used when `ocr_backend` is `"tesseract"`).
- `dashboard_fallback_monitor_index` -- used if your configured monitor
  isn't available (e.g. you unplug it).

Delete `settings.json` to reset everything to defaults.

## Improving recognition accuracy

**The default, zero-setup flow is: highlight or open a quest in-game and
press F9.** With no capture region configured, that captures the full
virtual desktop and looks for the game's own yellow-olive row-highlight
tint first, reading just that quest -- correctly picking out the one
you've selected even from a list of several, with nothing to configure. If
no highlighted row is found, it falls back to ranking OCR'd text by size
instead (the selected quest's title is normally the biggest text in a
detail panel). That's the intended way to use this tool; requiring manual
setup before it works at all would defeat the point of a hotkey-driven
helper.

If a capture picks the wrong quest (not "not recognized," but the *wrong
one*), click **DEBUG CAPTURE** in the top-right of the dashboard -- always
available after any capture, whether it matched or not. It opens the exact
image the app scanned, with the region it actually OCR'd outlined in red
(and the dashboard's own excluded window outlined in blue, if it was
visible). This is the fastest way to tell what actually happened: whether
the highlight detection grabbed the wrong row, grabbed no row and fell
back to full-screen scanning, or read the right row but matched to the
wrong quest.

If a specific capture doesn't get recognized *at all*, use **"Show OCR
text"** on the "not recognized" result -- it shows exactly what was read,
so you can tell whether OCR missed the title entirely (usually an in-game
UI scale/resolution issue) or whether it read the title fine but the quest
just isn't confidently matched (worth checking against "Known v1
limitations" below -- a very recent quest can genuinely be missing from
tarkov.dev's data).

**If highlighted-row detection isn't finding the row at all** (DEBUG
CAPTURE shows no red box), the generic guessed color range in
`highlight.py` just doesn't match your actual game's tint closely enough
-- brightness/gamma settings, HDR, and monitor color profiles all shift
the real value. Fix this properly with **Settings > Highlight color >
CALIBRATE...**: it shows a live screenshot full-screen, you click directly
on a highlighted quest row's background, and it measures the *real* pixel
color at that point instead of guessing -- detection then centers on that
exact value. This is the actual fix if detection is missing a real
highlight; the fallback (ranking by text size) is a safety net for when no
highlight is visible at all, not a substitute for calibration.

Two more optional accuracy boosters, neither required for the tool to work:

- **Settings > Capture monitor** -- limit capture to one specific monitor
  instead of the full virtual desktop. Cuts out unrelated content on other
  monitors (browser windows, this app's own dashboard, etc.) without the
  effort of drawing an exact region.
- **Settings > Capture region > SELECT...** -- pin capture to one exact
  panel by dragging a box around it, for when you want maximum precision.

## How matching works

1. **Highlighted-row detection first** (`highlight.py`) -- the in-game task
   list tints whichever quest you have selected with a distinct
   yellow-olive row highlight. The capture is scanned for that tint; if
   found, OCR reads *only* that row, which correctly identifies the one
   quest you selected even when several are listed on screen at once (no
   manual capture region needed). The dashboard's own window is blanked out
   before scanning -- its accent color sits in the same hue/saturation
   range as the game's highlight, so the always-on-top dashboard being
   visible in the capture would otherwise risk falsely matching itself.
   This is a color heuristic, not a UI-aware feature -- if a future game
   update shifts the exact tint, this may need retuning (see the thresholds
   at the top of `highlight.py`, and use DEBUG CAPTURE to check what it's
   actually seeing).
2. If no highlighted row is found (or it yields no usable text), OCR falls
   back to the *whole* capture instead, with candidate lines ranked largest
   text first (the quest title is normally the biggest text in a detail
   panel) -- manual search uses the typed text as the sole candidate
   instead of either of these.
3. Each candidate line is fuzzy-matched (via `difflib`) against every quest
   name returned by tarkov.dev, with the raw ratio penalized by how
   different the two lengths are -- otherwise a much shorter quest name can
   score deceptively high just for being a clean substring of a longer,
   unrelated query (e.g. searching "fuel crisis" matching the much shorter,
   wrong quest "Crisis"), which used to slip through as a false positive.
4. The best-scoring match is used if it clears the match confidence setting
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
   `tarkov_helper/cache/wiki_thumbs/`. Click any thumbnail to open it in an
   in-app preview window (a higher-resolution version loads in the
   background and swaps in automatically).
2. **Your own local images** (optional, manual) -- drop an image named
   `<normalizedName>.jpg` (or `.png`) into `tarkov_helper/assets/maps/`,
   e.g. `factory.jpg`, `customs.jpg`, `woods.jpg`, to have it shown as the
   primary map for any quest on that map.

If neither is available, the dashboard falls back to showing the map name
as plain text.

Objective coordinates (where available from the API) are fetched but not
yet drawn as a marker on top of an image in v1 -- see
`tarkov_api.find_objective_zone()` as the extension point for that.

## Extending/changing OCR

`ocr.py` defines an `OCREngine` interface with three implementations:

- `WindowsOcrEngine` (default, `ocr_backend: "windows"`) -- Windows'
  built-in OCR via `winocr`/`winsdk`. Nothing to install; this is what
  makes the zero-setup `.exe` possible. Windows 10 (2004+) / 11 only.
- `TesseractEngine` (`ocr_backend: "tesseract"`) -- if you already have
  [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) installed and
  prefer it, set `ocr_backend` to `"tesseract"` in `settings.json` (and
  `tesseract_cmd` if it's not on your `PATH`).
- `EasyOCREngine` -- placeholder extension point, not implemented (would
  add `easyocr` + `torch`, a fairly heavy dependency, so it's left for if
  it's ever actually needed).

If accuracy on your quest journal screenshots is poor with the default
engine, set a capture region first (see "Improving recognition accuracy"
above) -- that tends to matter more than which OCR engine you use.

## Known v1 limitations

- Objective lists always show *all* of a matched quest's objectives -- the
  tool has no way to know which ones you've actually done without reading
  game state, which it deliberately never does. Quest-level completion
  (Mark Complete button, Kappa/Lightkeeper counters) is entirely
  self-reported and persisted locally; it reflects what you've clicked, not
  anything detected in-game.
- Wiki guide images are heuristically filtered, not structured data -- a
  quest with no location objective may show none, and rarely an unrelated
  image can slip through (see "Map images" above).
- OCR accuracy depends heavily on in-game UI scale/resolution; setting a
  capture region (Settings) helps far more than anything else.
- Manual search and wiki image lookups both require internet access; the
  dashboard surfaces network failures rather than hanging silently, but
  there's no offline mode.
- The quest list is only as current as tarkov.dev's community-maintained
  database. A very recently added/changed quest can genuinely be missing
  from the data entirely for a while after a game update -- "quest not
  recognized" in that case isn't a matching bug, there's nothing to match
  against yet. `--refresh-cache` gets you the latest tarkov.dev has, not
  necessarily the latest the game has.
- If Escape from Tarkov runs in true exclusive fullscreen (not Borderless
  Windowed), Windows can prevent *any* other window -- including this
  dashboard, even pinned -- from drawing on top of it, regardless of
  always-on-top settings. If the dashboard never seems to appear, check the
  game's display mode first.
