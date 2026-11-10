"""Download the OpenMoji colour SVG set into the ``emoji/`` folder.

Usage:
    python scripts/fetch_openmoji.py            # latest release
    python scripts/fetch_openmoji.py 15.1.0     # specific release tag

The zip is about 5 MB and extracts to a few thousand ``<CODEPOINTS>.svg``
files that ``emoji_render.py`` loads on demand.
"""

import io
import json
import os
import sys
import urllib.request
import zipfile

ASSET_NAME = "openmoji-svg-color.zip"
RELEASES_API = "https://api.github.com/repos/hfg-gmuend/openmoji/releases"
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EMOJI_DIR = os.path.join(BASE_DIR, "emoji")


def asset_url(tag=None):
    if tag:
        return (
            f"https://github.com/hfg-gmuend/openmoji/releases/download/"
            f"{tag}/{ASSET_NAME}"
        )
    with urllib.request.urlopen(f"{RELEASES_API}/latest") as response:
        release = json.load(response)
    for asset in release["assets"]:
        if asset["name"] == ASSET_NAME:
            print(f"Using OpenMoji {release['tag_name']}")
            return asset["browser_download_url"]
    raise SystemExit(f"{ASSET_NAME} not found in latest release")


def download(url):
    print(f"Downloading {url}")
    with urllib.request.urlopen(url) as response:
        total = int(response.headers.get("Content-Length") or 0)
        buffer = io.BytesIO()
        read = 0
        while True:
            chunk = response.read(1 << 16)
            if not chunk:
                break
            buffer.write(chunk)
            read += len(chunk)
            if total:
                print(f"\r  {read / total:6.1%}", end="", flush=True)
    print()
    buffer.seek(0)
    return buffer


def extract(buffer):
    os.makedirs(EMOJI_DIR, exist_ok=True)
    count = 0
    with zipfile.ZipFile(buffer) as archive:
        for member in archive.infolist():
            if member.is_dir() or not member.filename.lower().endswith(".svg"):
                continue
            # Flatten any folder structure; keep only the file name.
            target = os.path.join(EMOJI_DIR, os.path.basename(member.filename))
            with archive.open(member) as src, open(target, "wb") as dst:
                dst.write(src.read())
            count += 1
    print(f"Extracted {count} SVG files to {EMOJI_DIR}")


def main():
    tag = sys.argv[1] if len(sys.argv) > 1 else None
    extract(download(asset_url(tag)))


if __name__ == "__main__":
    main()
