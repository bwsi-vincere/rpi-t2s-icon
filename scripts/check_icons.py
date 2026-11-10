"""Check icons.json, the researchers' icon database, after editing it.

Usage:
    python scripts/check_icons.py              # the project's icons.json
    python scripts/check_icons.py other.json   # another file

Errors (bad JSON, a missing emoji or terms, one term under two icons) stop
the app or make it unpredictable; fix them before copying the file to the
Pi. Warnings point at icons that will look wrong or be ambiguous in the
icon-recognition test. Exits with status 1 when there are errors.
"""

import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import emoji_lookup  # noqa: E402
except ValueError as exc:  # the project's own icons.json is broken
    raise SystemExit(f"Error: {exc}")
import emoji_render  # noqa: E402


def main():
    path = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else emoji_lookup.ICONS_PATH
    try:
        emoji_lookup.load_icon_database(path)
    except ValueError as exc:
        raise SystemExit(f"Error: {exc}")
    with open(path, encoding="utf-8-sig") as handle:
        data = json.load(handle)

    errors, warnings = [], []
    pictures = emoji_render.assets_available()
    labels_by_term = defaultdict(list)
    labels_by_emoji = defaultdict(list)
    for number, icon in enumerate(data["icons"], start=1):
        label = icon.get("label") or f"icon {number}"
        if not icon.get("label"):
            warnings.append(f"icon {number} has no label, the answer for the icon-recognition test")
        char = icon["emoji"].strip()
        labels_by_emoji[char].append(label)
        for raw in icon["terms"]:
            labels_by_term[emoji_lookup.normalize_term(str(raw))].append(label)
        if pictures and emoji_render.emoji_path(char) is None:
            warnings.append(f"{label!r} {char} has no OpenMoji picture; the screen shows the word")

    for term, labels in sorted(labels_by_term.items()):
        if len(set(labels)) > 1:
            errors.append(f"{term!r} is listed under {', '.join(labels)}; only the first is used")
        elif len(labels) > 1:
            warnings.append(f"{term!r} is listed twice under {labels[0]!r}")
    for char, labels in labels_by_emoji.items():
        if len(labels) > 1:
            warnings.append(f"{char} is the picture for {', '.join(labels)}, "
                            "so the icon-recognition test cannot tell them apart")
    if not pictures:
        warnings.append("emoji/ is missing, so pictures were not checked "
                        "(run python scripts/fetch_openmoji.py)")
    if not isinstance(data.get("fallback_to_emoji_names", False), bool):
        errors.append('"fallback_to_emoji_names" must be true or false')

    for message in errors:
        print(f"Error: {message}")
    for message in warnings:
        print(f"Warning: {message}")
    print(f"{path}: {len(data['icons'])} icons, {len(labels_by_term)} terms, "
          f"fallback_to_emoji_names = {data.get('fallback_to_emoji_names') is True}; "
          f"{len(errors)} errors, {len(warnings)} warnings")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
