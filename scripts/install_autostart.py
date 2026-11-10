"""Start the app automatically when the Raspberry Pi desktop logs in.

Usage (on the Pi, with the project's virtual environment active):
    python scripts/install_autostart.py            # write ~/.config/autostart/hear.desktop
    python scripts/install_autostart.py --remove   # stop starting the app on login

The entry points at this folder and at the Python running this script, so
run it with the same ``.venv`` you use for ``main.py``.
"""

import argparse
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_PY = os.path.join(BASE_DIR, "main.py")
DESKTOP_FILE = os.path.join(os.path.expanduser("~"), ".config", "autostart", "hear.desktop")
UNSAFE_CHARS = set('"`$\\%')  # these would need desktop-entry escaping in Exec


def desktop_entry(python, main_py, workdir):
    for path in (python, main_py):
        if UNSAFE_CHARS & set(path):
            raise SystemExit(f"Move the project to a path without any of "
                             f"{' '.join(sorted(UNSAFE_CHARS))}: {path}")
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=HEAR Speech to Emoji\n"
        "Comment=Push-to-talk speech-to-emoji visual aid\n"
        f'Exec="{python}" "{main_py}"\n'
        f"Path={workdir}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remove", action="store_true", help="delete the autostart entry")
    args = parser.parse_args()

    if not sys.platform.startswith("linux"):
        raise SystemExit("Run this on the Raspberry Pi; desktop autostart entries are Linux-only.")

    if args.remove:
        if os.path.exists(DESKTOP_FILE):
            os.remove(DESKTOP_FILE)
            print(f"Removed {DESKTOP_FILE}")
        else:
            print(f"Nothing to remove: {DESKTOP_FILE} does not exist")
        return

    if sys.prefix == sys.base_prefix:
        print(f"Warning: {sys.executable} is not a virtual environment. Run this with the "
              "project's .venv Python so the app finds its installed packages at login.")
    os.makedirs(os.path.dirname(DESKTOP_FILE), exist_ok=True)
    with open(DESKTOP_FILE, "w", encoding="utf-8") as handle:
        handle.write(desktop_entry(sys.executable, MAIN_PY, BASE_DIR))
    print(f"Wrote {DESKTOP_FILE}; the app starts at the next desktop login.")


if __name__ == "__main__":
    main()
