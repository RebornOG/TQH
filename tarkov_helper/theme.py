"""Color palettes for the dashboard UI.

Colors are pulled from tarkov.dev's actual site CSS (gunmetal/gold-on-black)
for "dark", and from the tan/khaki "dossier" look of the in-game quest
journal for "light" -- both meant to read as Tarkov UI, not a generic app.
"""

import re

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0a0a0a",
        "card": "#1b1919",
        "card_alt": "#202024",
        "fg": "#f0f0f0",
        "fg_dim": "#c7c5b3",
        "muted": "#8a8a86",
        "accent": "#d2af78",
        "accent_hover": "#e6c58c",
        "accent_dim": "#5a4c34",
        "success": "#6a9a66",
        "error": "#cd1e2f",
        "warning": "#ca8a00",
        "border": "#33302a",
        "entry_bg": "#141414",
        "button_bg": "#1e1e20",
        "button_hover": "#2a2a2d",
    },
    "light": {
        "bg": "#c9c0a4",
        "card": "#ded6bc",
        "card_alt": "#d3caae",
        "fg": "#2b2416",
        "fg_dim": "#4a3f2a",
        "muted": "#6b5f47",
        "accent": "#8a5a1e",
        "accent_hover": "#a56f28",
        "accent_dim": "#b89a6a",
        "success": "#3f6b2f",
        "error": "#8c1f1f",
        "warning": "#8a5a10",
        "border": "#a89878",
        "entry_bg": "#f2ead4",
        "button_bg": "#cabb95",
        "button_hover": "#bcac86",
    },
}

# Objective-type -> (label, theme color key). Falls back to a generic
# "OBJECTIVE" tag in muted color for any type not listed here.
OBJECTIVE_TAGS: dict[str, tuple[str, str]] = {
    "giveItem": ("HANDOVER", "accent"),
    "findItem": ("FIND", "accent"),
    "plantItem": ("PLANT", "warning"),
    "shoot": ("ELIMINATE", "error"),
    "mark": ("MARK", "accent"),
    "extract": ("EXTRACT", "success"),
    "visit": ("VISIT", "muted"),
    "useItem": ("USE", "accent"),
    "buildWeapon": ("BUILD", "accent"),
    "experience": ("EXPERIENCE", "muted"),
    "playerLevel": ("LEVEL", "muted"),
    "skill": ("SKILL", "muted"),
    "traderLevel": ("TRADER", "muted"),
    "traderStanding": ("STANDING", "muted"),
    "taskStatus": ("PREREQUISITE", "muted"),
}


def get_theme(name: str) -> dict[str, str]:
    return THEMES.get(name, THEMES["dark"])


def get_objective_tag(obj_type: str) -> tuple[str, str]:
    if obj_type in OBJECTIVE_TAGS:
        return OBJECTIVE_TAGS[obj_type]
    # Fallback: turn "someCamelType" into "SOME CAMEL TYPE".
    spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", obj_type or "objective").upper()
    return spaced, "muted"
