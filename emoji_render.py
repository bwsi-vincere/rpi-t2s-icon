"""Render emoji characters as Tk images from OpenMoji SVG files via tksvg.

OpenMoji names each SVG by its codepoint sequence in upper-case hex joined
with dashes, e.g. ``1F436.svg`` or ``1F468-200D-1F692.svg``. Run
``scripts/fetch_openmoji.py`` once to populate ``EMOJI_DIR``.
"""

import os

import tksvg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EMOJI_DIR = os.path.join(BASE_DIR, "emoji")
VARIATION_SELECTOR = "\ufe0f"

_image_cache = {}


def emoji_filename_candidates(char):
    """Possible OpenMoji filenames for an emoji string, most specific first."""
    full = "-".join(f"{ord(c):X}" for c in char)
    stripped = "-".join(f"{ord(c):X}" for c in char if c != VARIATION_SELECTOR)
    candidates = [full + ".svg"]
    if stripped and stripped != full:
        candidates.append(stripped + ".svg")
    return candidates


def emoji_path(char):
    """Return the path of the SVG for ``char`` or None if it is not available."""
    for filename in emoji_filename_candidates(char):
        path = os.path.join(EMOJI_DIR, filename)
        if os.path.isfile(path):
            return path
    return None


def assets_available():
    return os.path.isdir(EMOJI_DIR) and any(
        name.lower().endswith(".svg") for name in os.listdir(EMOJI_DIR)
    )


def get_emoji_image(char, width, master=None):
    """Return a cached ``tksvg.SvgImage`` for ``char`` scaled to ``width`` px.

    Must be called after ``tk.Tk()`` exists. Returns None when the SVG is
    missing so callers can fall back to showing the word as text.
    """
    key = (char, width)
    if key in _image_cache:
        return _image_cache[key]

    path = emoji_path(char)
    if path is None:
        _image_cache[key] = None
        return None
    try:
        image = tksvg.SvgImage(file=path, scaletowidth=width, master=master)
    except Exception as exc:  # corrupt file, tksvg load failure, ...
        print(f"Could not load emoji SVG {path}: {exc}")
        image = None
    _image_cache[key] = image
    return image
