"""Text -> emoji lookup table and matcher.

This module has no Tk dependency so it can be imported and tested anywhere.
The table comes from ``icons.json``, the researchers' icon database: each
entry maps spoken terms to one emoji. With ``"fallback_to_emoji_names"`` on,
the ``emoji`` package's CLDR names and GitHub-style aliases fill in words the
database does not cover.
"""

import difflib
import json
import os
import re
from functools import lru_cache

import emoji

SKIN_TONE_MODIFIERS = {chr(cp) for cp in range(0x1F3FB, 0x1F400)}
MAX_PHRASE_WORDS = 3
FUZZY_CUTOFF = 0.85
FUZZY_MIN_LENGTH = 5  # applies to both the spoken word and the matched term
ICONS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons.json")


def normalize_term(text):
    """Lower-case and keep only alphanumeric words separated by single spaces."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


# Function words that should never produce an emoji on their own.
IGNORED_SPEECH_WORDS = {
    "a", "am", "an", "and", "are", "as", "at", "be", "been", "but",
    "by", "can", "could", "do", "does", "for", "from", "had", "has",
    "have", "he", "her", "here", "hers", "him", "his", "how", "i",
    "if", "in", "into", "is", "it", "its", "me", "my", "of", "on",
    "or", "our", "ours", "please", "she", "show", "that", "the",
    "their", "theirs", "them", "they", "this", "those", "to", "us",
    "was", "we", "were", "what", "when", "where", "which", "who",
    "will", "with", "would", "you", "your", "yours", "some", "very",
    "just", "so", "too", "really", "then", "than", "now", "there",
    "also", "about", "because", "get", "got", "put", "take", "make",
    "made", "going", "gonna", "let", "lets", "um", "uh", "oh", "yeah",
}

def load_icon_database(path=ICONS_PATH):
    """Read the icon database. Returns ({normalized term: emoji}, fallback flag)."""
    try:
        with open(path, encoding="utf-8-sig") as handle:  # Windows editors may add a BOM
            data = json.load(handle)
    except FileNotFoundError:
        raise ValueError(f"Icon database not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} line {exc.lineno} column {exc.colno}: {exc.msg}") from None
    if not isinstance(data, dict) or not isinstance(data.get("icons"), list):
        raise ValueError(f'{path}: expected an object with an "icons" list')

    terms = {}
    for number, icon in enumerate(data["icons"], start=1):
        if not isinstance(icon, dict):
            raise ValueError(f"{path}: icon {number} is not an object")
        name = icon.get("label") or f"icon {number}"
        char = icon.get("emoji")
        char = char.strip() if isinstance(char, str) else ""
        if not char:
            raise ValueError(f"{path}: {name!r} has no emoji")
        spoken = icon.get("terms")
        if not isinstance(spoken, list) or not spoken:
            raise ValueError(f"{path}: {name!r} has no terms")
        for raw in spoken:
            term = normalize_term(str(raw))
            if not term:
                raise ValueError(f"{path}: {name!r} has an empty term {raw!r}")
            if terms.setdefault(term, char) != char:
                print(f"{path}: {term!r} is listed under two icons; using the first")
    return terms, data.get("fallback_to_emoji_names") is True


ICON_TERMS, FALLBACK_TO_EMOJI_NAMES = load_icon_database()


def load_icon_info(path=ICONS_PATH):
    """{emoji: (label, category)} from the icon database, for the display."""
    with open(path, encoding="utf-8-sig") as handle:
        icons = json.load(handle)["icons"]
    return {
        icon["emoji"].strip(): (icon.get("label") or "", icon.get("category") or "")
        for icon in icons
    }


ICON_INFO = load_icon_info()


def icon_info(char):
    """Label and category of an emoji from icons.json; ("", "") for fallback emoji."""
    return ICON_INFO.get(char, ("", ""))
# Words the researchers listed must never be skipped as filler.
IGNORED_SPEECH_WORDS.difference_update(word for term in ICON_TERMS for word in term.split())
MAX_PHRASE_WORDS = max([MAX_PHRASE_WORDS] + [len(term.split()) for term in ICON_TERMS])


def _build_lookup():
    lookup = {}
    fully_qualified = emoji.STATUS["fully_qualified"]
    for char, data in emoji.EMOJI_DATA.items():
        if data["status"] != fully_qualified:
            continue
        if any(c in SKIN_TONE_MODIFIERS for c in char):
            continue
        names = [data["en"]] + list(data.get("alias", []))
        for name in names:
            term = normalize_term(name)
            if not term:
                continue
            lookup.setdefault(term, char)
            # ":dog_face:" should also answer to plain "dog".
            if term.endswith(" face"):
                lookup.setdefault(term[: -len(" face")], char)
    # The researchers' icon database takes precedence.
    lookup.update(ICON_TERMS)
    return lookup


EMOJI_LOOKUP = _build_lookup() if FALLBACK_TO_EMOJI_NAMES else dict(ICON_TERMS)
_ALL_TERMS = tuple(EMOJI_LOOKUP)
_FUZZY_TERMS = tuple(
    term for term in _ALL_TERMS
    if " " not in term and len(term) >= FUZZY_MIN_LENGTH
)


def _stem_variants(word):
    """Cheap suffix stripping so 'dogs', 'sleeping', 'walked' still match."""
    variants = []
    if word.endswith("ies") and len(word) > 4:
        variants.append(word[:-3] + "y")
    if word.endswith("ing") and len(word) > 4:
        variants.append(word[:-3])
        variants.append(word[:-3] + "e")
        if len(word) > 5 and word[-4] == word[-5]:
            variants.append(word[:-4])  # running -> run
    if word.endswith("ed") and len(word) > 3:
        variants.append(word[:-2])
        variants.append(word[:-1])
    if word.endswith("es") and len(word) > 3:
        variants.append(word[:-2])
    if word.endswith("s") and len(word) > 2:
        variants.append(word[:-1])
    return variants


@lru_cache(maxsize=4096)
def lookup_phrase(phrase, fuzzy=True):
    """Return the emoji for a normalized phrase, or None."""
    if phrase in EMOJI_LOOKUP:
        return EMOJI_LOOKUP[phrase]

    words = phrase.split()
    if not words:
        return None
    head, last = words[:-1], words[-1]
    for variant in _stem_variants(last):
        candidate = " ".join(head + [variant])
        if candidate in EMOJI_LOOKUP:
            return EMOJI_LOOKUP[candidate]

    if fuzzy and len(words) == 1 and len(phrase) >= FUZZY_MIN_LENGTH:
        matches = difflib.get_close_matches(
            phrase, _FUZZY_TERMS, n=1, cutoff=FUZZY_CUTOFF
        )
        if matches:
            return EMOJI_LOOKUP[matches[0]]
    return None


def match_emojis(text, fuzzy=True):
    """Map recognized speech to an ordered list of ``(phrase, emoji)`` pairs.

    Greedy left-to-right scan, longest phrase first. Each word contributes to
    at most one emoji; unmatched words are dropped. Use ``fuzzy=False`` on
    partial (streaming) results, ``fuzzy=True`` on the final result.
    """
    words = normalize_term(text).split()
    results = []
    i = 0
    while i < len(words):
        matched = False
        for length in range(min(MAX_PHRASE_WORDS, len(words) - i), 0, -1):
            chunk = words[i:i + length]
            if all(word in IGNORED_SPEECH_WORDS for word in chunk):
                continue
            phrase = " ".join(chunk)
            char = lookup_phrase(phrase, fuzzy)
            if char:
                results.append((phrase, char))
                i += length
                matched = True
                break
        if not matched:
            i += 1
    return results


def find_emoji(text, fuzzy=True):
    """Convenience: the first emoji for ``text`` or None."""
    matches = match_emojis(text, fuzzy)
    return matches[0][1] if matches else None
