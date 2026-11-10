"""Download a Vosk speech model into the ``model/`` folder.

Usage:
    python scripts/fetch_vosk_model.py                                # small US English model
    python scripts/fetch_vosk_model.py vosk-model-en-us-0.22-lgraph   # larger, more accurate
    python scripts/fetch_vosk_model.py --force                        # replace an existing model/

The zip's top-level folder is stripped so ``model/am``, ``model/conf`` and
``model/graph`` sit directly in ``model/``, where ``stt_engines.py`` loads
them. Model list: https://alphacephei.com/vosk/models
"""

import argparse
import os
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile

MODELS_URL = "https://alphacephei.com/vosk/models"
DEFAULT_MODEL = "vosk-model-small-en-us-0.15"
REQUIRED_DIRS = ("am", "conf", "graph")
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_DIR = os.path.join(BASE_DIR, "model")


def download(url, target):
    print(f"Downloading {url}")
    with urllib.request.urlopen(url) as response:
        total = int(response.headers.get("Content-Length") or 0)
        read = 0
        while True:
            chunk = response.read(1 << 16)
            if not chunk:
                break
            target.write(chunk)
            read += len(chunk)
            if total:
                print(f"\r  {read / total:6.1%}", end="", flush=True)
    print()
    target.seek(0)


def extract(archive_file, staging):
    """Unpack into ``staging`` without the zip's top-level folder."""
    if os.path.isdir(staging):
        shutil.rmtree(staging)
    os.makedirs(staging)
    root = os.path.realpath(staging)
    count = 0
    with zipfile.ZipFile(archive_file) as archive:
        for member in archive.infolist():
            parts = member.filename.replace("\\", "/").split("/", 1)
            if member.is_dir() or len(parts) < 2 or not parts[1]:
                continue
            target = os.path.realpath(os.path.join(staging, parts[1]))
            if os.path.commonpath([root, target]) != root:
                raise SystemExit(f"Unsafe path in archive: {member.filename}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with archive.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    missing = [name for name in REQUIRED_DIRS if not os.path.isdir(os.path.join(staging, name))]
    if missing:
        raise SystemExit(f"Not a Vosk model: {', '.join(missing)} missing from the archive")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", nargs="?", default=DEFAULT_MODEL,
                        help=f"model name from {MODELS_URL} (default: {DEFAULT_MODEL})")
    parser.add_argument("--force", action="store_true", help="replace an existing model/ folder")
    args = parser.parse_args()

    if os.path.isdir(MODEL_DIR) and os.listdir(MODEL_DIR) and not args.force:
        raise SystemExit(f"{MODEL_DIR} already has files. Re-run with --force to replace them.")

    url = f"{MODELS_URL}/{args.name}.zip"
    staging = MODEL_DIR + ".partial"
    with tempfile.TemporaryFile() as archive_file:
        try:
            download(url, archive_file)
        except urllib.error.URLError as exc:
            raise SystemExit(f"Could not download {url}: {exc}")
        count = extract(archive_file, staging)
    if os.path.isdir(MODEL_DIR):
        shutil.rmtree(MODEL_DIR)
    os.replace(staging, MODEL_DIR)
    print(f"Installed {args.name} in {MODEL_DIR} ({count} files)")


if __name__ == "__main__":
    main()
