"""Open the app by itself every time the Raspberry Pi is switched on.

Usage (on the Pi, from the project folder):
    .venv/bin/python scripts/install_autostart.py            # set it up, then: sudo reboot
    .venv/bin/python scripts/install_autostart.py --no-system  # only the autostart entry
    .venv/bin/python scripts/install_autostart.py --remove   # stop opening the app at boot

It does four things:
1. Boots straight to the desktop and logs in automatically (raspi-config).
2. Keeps the screen from going blank, and enables I2C for the battery level.
3. Writes ~/.local/bin/hear-start, which starts main.py with this .venv,
   writes its output to logs/autostart.log, and restarts it if it crashes.
4. Adds ~/.config/autostart/hear.desktop so the desktop runs hear-start at login.

Run it with the same ``.venv`` Python you use for ``main.py``.
"""

import argparse
import os
import shlex
import shutil
import stat
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_PY = os.path.join(BASE_DIR, "main.py")
HOME = os.path.expanduser("~")
LAUNCHER = os.path.join(HOME, ".local", "bin", "hear-start")
DESKTOP_FILE = os.path.join(HOME, ".config", "autostart", "hear.desktop")
UNSAFE_CHARS = set('"`$\\% ')  # these would need escaping in a desktop entry's Exec line

# raspi-config non-interactive settings: 0 turns an option on, 1 turns it off.
SYSTEM_SETTINGS = (
    (["do_boot_behaviour", "B4"], "boot to the desktop and log in automatically"),
    (["do_blanking", "1"], "keep the screen on (no blanking)"),
    (["do_i2c", "0"], "enable I2C for the battery percentage"),
)


def launcher_script(python, main_py, workdir):
    q = shlex.quote
    return f"""#!/bin/bash
# Written by scripts/install_autostart.py: starts the H.E.A.R. app at login.
cd {q(workdir)} || exit 1
mkdir -p logs
LOG=logs/autostart.log
if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 1000000 ]; then
    mv "$LOG" logs/autostart.old.log
fi

# Only one copy, even if the desktop runs this twice.
exec 9>"${{XDG_RUNTIME_DIR:-/tmp}}/hear-start.lock"
flock -n 9 || exit 0

sleep 3  # let the desktop, sound and USB devices finish starting
while true; do
    echo "=== $(date) starting main.py" >>"$LOG"
    {q(python)} -u {q(main_py)} >>"$LOG" 2>&1
    code=$?
    [ "$code" -eq 0 ] && break  # closed on purpose
    echo "=== $(date) main.py stopped with code $code; restarting in 5 s" >>"$LOG"
    sleep 5
done
"""


def desktop_entry(launcher, workdir):
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=H.E.A.R.\n"
        "Comment=Push-to-talk speech-to-text with picture icons\n"
        f"Exec={launcher}\n"
        f"Path={workdir}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def configure_system():
    if shutil.which("raspi-config") is None:
        print("raspi-config not found; set desktop auto-login yourself.")
        return False
    ok = True
    for args, description in SYSTEM_SETTINGS:
        command = ["sudo", "raspi-config", "nonint", *args]
        try:
            result = subprocess.run(command, timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            result, ok = None, False
            print(f"  could not {description}: {exc}")
        if result is not None:
            if result.returncode == 0:
                print(f"  {description}: done")
            else:
                ok = False
                print(f"  could not {description} (exit {result.returncode})")
    return ok


def remove():
    for path in (DESKTOP_FILE, LAUNCHER):
        if os.path.exists(path):
            os.remove(path)
            print(f"Removed {path}")
        else:
            print(f"Nothing to remove: {path} does not exist")
    print("The Pi still logs in to the desktop automatically; change that in "
          "sudo raspi-config (System Options, Boot / Auto Login) if you want.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remove", action="store_true", help="stop opening the app at boot")
    parser.add_argument("--no-system", action="store_true",
                        help="skip auto-login, screen blanking and I2C settings")
    args = parser.parse_args()

    if not sys.platform.startswith("linux"):
        raise SystemExit("Run this on the Raspberry Pi; autostart is Linux-only.")
    if args.remove:
        remove()
        return

    for path in (sys.executable, MAIN_PY, LAUNCHER, BASE_DIR):
        if UNSAFE_CHARS & set(path):
            raise SystemExit(f"Move the project to a path without spaces or any of "
                             f"{' '.join(sorted(UNSAFE_CHARS - {' '}))}: {path}")
    if sys.prefix == sys.base_prefix:
        print(f"Warning: {sys.executable} is not a virtual environment. Run this with "
              ".venv/bin/python so the app finds its packages at boot.")

    if not args.no_system:
        print("Pi settings (asks for your password if sudo needs it):")
        if not configure_system():
            print("Some settings failed. Set them in sudo raspi-config: System Options > "
                  "Boot / Auto Login > Desktop Autologin, Display Options > Screen Blanking > "
                  "No, Interface Options > I2C > Yes.")

    os.makedirs(os.path.dirname(LAUNCHER), exist_ok=True)
    with open(LAUNCHER, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(launcher_script(sys.executable, MAIN_PY, BASE_DIR))
    os.chmod(LAUNCHER, os.stat(LAUNCHER).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"Wrote {LAUNCHER}")

    os.makedirs(os.path.dirname(DESKTOP_FILE), exist_ok=True)
    with open(DESKTOP_FILE, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(desktop_entry(LAUNCHER, BASE_DIR))
    print(f"Wrote {DESKTOP_FILE}")
    print("Done. Run: sudo reboot   (the app opens a few seconds after the desktop appears)")
    print(f"If it does not open, read {os.path.join(BASE_DIR, 'logs', 'autostart.log')}")


if __name__ == "__main__":
    main()
