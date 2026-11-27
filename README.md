# H.E.A.R. Speech-to-Emoji Visual Aid

Push-to-talk visual aid for the H.E.A.R. project (Hearing Enhancement and Assistance Resource). Hold the push button, speak into the USB microphone, and release: the 7" screen shows the transcript and an emoji for each recognized word or phrase. Vosk shows live text while the button is held; Whisper (`whisper-base`) produces the final transcript after release.

These steps are for a Raspberry Pi 4 Model B. You log in over SSH and clone the repo with a GitHub SSH key. The app still needs the Pi desktop: Tkinter cannot open a window in an SSH session that has no display.

## 1. Hardware and wiring

| Part | Connection |
|---|---|
| Push button + 10 kΩ resistor | Resistor from pin 11 (GPIO 17) to pin 1 (3.3 V); button from pin 11 to pin 9 (GND) |
| 5 mm LED + 220 Ω resistor | Pin 13 (GPIO 27) → 220 Ω → LED long leg; LED short leg → pin 14 (GND) |
| Mini USB microphone | Any USB port |
| 7" HDMI LCD, 1024×600 | Micro-HDMI port 0, the one next to the USB-C power port. If it is a touch screen, also connect its USB touch cable |

Use the 3.3 V pins (1 or 17) only. Connecting a 5 V pin (2 or 4) to a GPIO pin can damage the Pi. Check that your UPS module does not use GPIO 17 or 27.

For other button wiring, change `BUTTON_WIRING` in `main.py`:

- `external-pull-up` (default): the wiring in the table above.
- `external-pull-down`: 10 kΩ from pin 11 to pin 9 (GND), button from pin 11 to pin 1 (3.3 V).
- `internal-pull-up`: no resistor, button from pin 11 to pin 9 (GND).

## 2. OS and first boot

1. Flash **Raspberry Pi OS (64-bit) with desktop** with Raspberry Pi Imager. A Pi 4B needs the 64-bit image.
2. In the Imager customisation, set the user and password, Wi-Fi and locale, and enable SSH. Password authentication is enough for the first login.
3. Connect the LCD, microphone, button and LED, boot, and log in to the desktop once so the screen session exists. You can do the rest of the setup over SSH.

## 3. System packages

```bash
sudo apt update
sudo apt install -y \
  python3-pip python3-venv python3-tk \
  python3-pyaudio python3-gpiozero python3-lgpio \
  portaudio19-dev git cmake tcl-dev tk-dev build-essential
```

- `python3-tk`: the GUI.
- `python3-pyaudio`: the microphone. Easier than building PyAudio with pip.
- `python3-gpiozero`, `python3-lgpio`: the button and LED.
- `cmake`, `tcl-dev`, `tk-dev`, `build-essential`: compile `tksvg`. PyPI has no Pi wheel for it, so pip always builds it from source on a Pi 4B.

## 4. Clone with Git over SSH

From your PC, log in to the Pi. `<user>` and the password are the ones set in Raspberry Pi Imager. `<pi-ip>` is the address from `hostname -I` on the Pi, or from the router's client list.

```bash
ssh <user>@<pi-ip>
```

The Pi needs its own SSH key before GitHub will accept a clone. GitHub never uses the Pi login password for this.

```bash
ssh-keygen -t ed25519 -C "rpi4-hear" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub
```

Copy the whole printed line. On GitHub open **Settings → SSH and GPG keys → New SSH key**, paste it, and save. The GitHub account must be able to read `bwsi-vincere/rpi-t2s-icon`.

```bash
ssh -T git@github.com
```

Type `yes` the first time it asks to trust `github.com`. A greeting with your GitHub username means the key works. `Permission denied (publickey)` means that key is not on the account, or the account cannot see the repository.

```bash
cd ~
git clone git@github.com:bwsi-vincere/rpi-t2s-icon.git
cd ~/rpi-t2s-icon
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install scikit-build
pip install --no-build-isolation -r requirements.txt
```

`--system-site-packages` lets the venv use the PyAudio and gpiozero installed by apt.

`tksvg` is source-only. Its `setup.py` imports `scikit-build`, and a normal `pip install` builds it in an empty environment, so metadata generation fails with `No module named 'skbuild'`. Installing `scikit-build` first, then passing `--no-build-isolation`, lets that import succeed and CMake compile the extension. The first run of that command takes a few minutes.

After the repo changes on GitHub, update the Pi with:

```bash
cd ~/rpi-t2s-icon
git pull
```

A USB drive or `scp` still works if GitHub SSH is not available. Put the folder at `~/rpi-t2s-icon` and start at the `python3 -m venv` line.

## 5. Assets (not in git)

```bash
python scripts/fetch_openmoji.py      # emoji pictures -> emoji/
python scripts/fetch_vosk_model.py    # live-preview model -> model/
```

- `fetch_vosk_model.py` installs `vosk-model-small-en-us-0.15`. To try the more accurate model, run `python scripts/fetch_vosk_model.py --force vosk-model-en-us-0.22-lgraph`. If the live text then lags behind speech on the Pi, go back with `python scripts/fetch_vosk_model.py --force`.
- Whisper `base.en` (about 140 MB) downloads into `models/whisper/` the first time the app starts, so the first start needs internet. To skip the download, copy `models/whisper/` from a PC that has already run the app. `small.en` is about 460 MB.

## 6. Settings in `main.py`

The settings block is at the top of `main.py`.

| Setting | Value | Notes |
|---|---|---|
| `FINAL_ENGINE` | `"whisper-base"` | Final transcript after release. `"vosk"` matches the paper's methodology; `"whisper-tiny"` is faster; `"whisper-small"` is more accurate but slower |
| `WHISPER_VAD_FILTER`, `WHISPER_DROP_UNSURE`, `WHISPER_KEEP_CONTEXT` | `False`, `False`, `False` | Whisper transcribes the whole recording, so it no longer stops after the first sentence or drops a soft clause. A recording with no detected speech still comes back empty. Setting the first two to `True` cuts pauses and unsure parts, which also drops real words; `WHISPER_KEEP_CONTEXT = True` makes Whisper repeat phrases |
| `LIVE_PREVIEW` | `True` | Vosk text while the button is held; needs `model/` |
| `MIC_DEVICE` | `None` | Default input. Set part of the device name, such as `"USB"`, if the wrong microphone is used |
| `BUTTON_PIN`, `BUTTON_WIRING` | `17`, `"external-pull-up"` | Must match the circuit in section 1 |
| `LED_PIN` | `27` | `None` if no LED is connected |
| `SHUTDOWN_TAPS` | `5` | Quick presses of the speak button, each within `SHUTDOWN_TAP_GAP_SECONDS`, to shut down. A press longer than `SHUTDOWN_TAP_SECONDS` is speech, not a tap. `None` turns it off |
| `FULLSCREEN` | automatic | Fullscreen on the Pi, with the desktop taskbar hidden. Escape leaves fullscreen and brings the taskbar back. Windowed on a PC |
| `WINDOW_SIZE` | `"1024x600"` | Window size on a PC. On the Pi the app fills the screen, and the layout scales to the screen's resolution |
| `HIDE_CURSOR` | automatic | Hides the mouse pointer on the Pi |
| `MIC_RETRIES`, `MIC_RETRY_SECONDS` | `30`, `2` | At boot, keeps looking for the USB microphone for about a minute |
| `DISPLAY_MODE` | `"text+icons"` | `"text"` hides the pictures and `"icons"` hides the sentence, for comparing text and icons against text alone (section 13) |
| `BATTERY_SOURCE` | `"auto"` | Where the battery percentage comes from (section 13). `"demo"` cycles fake levels for testing |
| `BATTERY_CELLS` | `1` | Li-ion cells in series, for voltage-based readings |
| `AUTO_SHUTDOWN_PERCENT` | `5` | Shuts the Pi down cleanly when the battery is this low and not charging; `None` turns it off |
| `SAVE_RECORDINGS` | `True` | Saves the research data described in section 12 |

On a Pi 4 the first start is slow while Whisper loads, and each transcript takes a few seconds after release. `whisper-small` takes noticeably longer.

## 7. Check the microphone

```bash
arecord -l
arecord -d 3 -f S16_LE -r 16000 -c 1 -D plughw:1,0 test.wav   # card,device from arecord -l
aplay test.wav
python scripts/list_mics.py USB
```

`list_mics.py` lists the inputs the app can open (`*` marks the default) and shows which one `MIC_DEVICE = "USB"` would pick.

## 8. Run

On the Pi's HDMI screen, open a desktop Terminal and run:

```bash
cd ~/rpi-t2s-icon
source .venv/bin/activate
python main.py
```

If you are already in that folder over SSH and someone is logged in on the desktop, this sends the window to the LCD:

```bash
DISPLAY=:0 python main.py
```

A display or authorization error means the desktop is on Wayland. Use the desktop Terminal on the Pi for the three lines above. An SSH session by itself has no screen for Tkinter.

The terminal should show `GPIO button ready on BCM 17 (external-pull-up)` and `Status LED ready on BCM 27`.

- Hold the button, speak, then release. The sentence and picture cards appear after "Thinking...".
- The LED blinks while the app starts or transcribes, stays on while listening, and turns off when it is ready for the next press. It keeps blinking after an error, with the message on screen.
- To power off, press the button five times quickly. The footer counts down the remaining presses. Holding the button speaks, as usual, and does not shut down. When the screen goes dark or shows "No signal", switch the power off.

## 9. Open the app at boot

Check first that `python main.py` works from the desktop Terminal (section 8). Then:

```bash
cd ~/rpi-t2s-icon
.venv/bin/python scripts/install_autostart.py
sudo reboot
```

After the reboot, the Pi goes straight to the desktop without asking for a password, and the app opens full screen a few seconds later. The script:

- sets **Desktop Autologin**, turns off **screen blanking** and enables **I2C** for the battery level, through `raspi-config`;
- writes `~/.local/bin/hear-start`, which runs `main.py` with this `.venv`, writes all output to `logs/autostart.log`, and restarts the app 5 seconds after a crash;
- writes `~/.config/autostart/hear.desktop`, which runs `hear-start` when the desktop starts.

Press Escape to leave fullscreen; the taskbar comes back, and you can close the window from there. Closing it does not restart it; reboot to open it again. Use `--no-system` to change only the autostart files and leave the Pi settings alone, and `--remove` to stop opening the app at boot. Move the project folder to a path without spaces before running the script.

## 10. Troubleshooting

| Problem | Check |
|---|---|
| No window | Someone must be logged in on the Pi desktop; `python3-tk` installed. `DISPLAY=:0` only works from SSH when that desktop is on X11 |
| "Could not load whisper-base" | Internet on the first start, or copy `models/whisper/` from the PC |
| "Vosk preview disabled" in the terminal | Run `python scripts/fetch_vosk_model.py`, or set `LIVE_PREVIEW = False` |
| "Microphone error" | USB mic plugged in; `arecord -l`; `python scripts/list_mics.py`; `MIC_DEVICE`. At boot the app waits about a minute for the mic first |
| "GPIO button unavailable" in the terminal | `sudo apt install python3-gpiozero python3-lgpio`; venv created with `--system-site-packages` |
| Records by itself, or a press does nothing | `BUTTON_WIRING` does not match the circuit in section 1 |
| LED never lights | LED long leg toward the resistor and pin 13; `LED_PIN`; terminal shows `Status LED ready on BCM 27` |
| "Shutdown failed" | Start the app from the desktop session, or shut down from the desktop menu |
| Slow after release | `FINAL_ENGINE = "whisper-tiny"` or `"vosk"`; close other apps |
| Words instead of pictures | Run `python scripts/fetch_openmoji.py`; `emoji/` must exist; `python scripts/check_icons.py` lists emoji without a picture |
| No icon for a spoken word | Only words in `icons.json` show icons; add the word to an icon's `terms` (section 11) |
| App stops at start with an `icons.json` message | Run `python scripts/check_icons.py`; it shows the line and column of the mistake |
| `No module named 'skbuild'` or `pip install` fails on `tksvg` | `sudo apt install cmake tcl-dev tk-dev build-essential`, then `pip install scikit-build` and `pip install --no-build-isolation -r requirements.txt` |
| `ALSA lib ...` lines at start-up | Harmless audio-library messages |
| No picture, or the desktop does not fill the 7" LCD | Check Preferences > Screen Configuration shows 1024x600. If not, add ` video=HDMI-A-1:1024x600@60` to the end of the single line in `/boot/firmware/cmdline.txt` and reboot, or follow the panel seller's Raspberry Pi notes |
| App does not open at boot | Read `logs/autostart.log`; run `~/.local/bin/hear-start` from the desktop Terminal to see the error; check that `~/.config/autostart/hear.desktop` exists and the Pi logs in to the desktop by itself |
| App keeps restarting | `logs/autostart.log` shows the error each time; fix it, or run `.venv/bin/python scripts/install_autostart.py --remove` while you work on it |

## 11. Icon database (`icons.json`)

Icons come only from `icons.json`, the researchers' database of frequently used terms. Each line is one icon:

```json
{"label": "eat", "emoji": "🍽️", "category": "needs", "terms": ["eat", "food", "hungry", "lunch", "dinner"]}
```

- `terms`: the spoken words or phrases that show the icon. Case and punctuation do not matter, plural and -ed/-ing forms also match ("drinks", "drinking"), and final transcripts accept close misspellings of words with five or more letters.
- `label`: what the icon means; use it as the answer in the icon-recognition test.
- `emoji`: the picture, drawn from the OpenMoji set in `emoji/`. Paste the emoji character itself.
- `category`: groups the icons and sets the card colour (for example blue for needs, red for safety). The colours are in `CATEGORY_COLORS` in `ui.py`; a new category gets a plain card until it is added there.

The file starts with 196 icons for what teachers and parents say to the children: greetings and answers, questions (what, where, who, why), feelings, daily needs, health and body, hearing and communication (hearing aid, sign language, slow, fast), classroom instructions and objects, play, people, places and travel, food, safety (danger, fire, earthquake, typhoon, flood), weather and time, and colours. Philippine school words are included: CR, comfort room, canteen, recess, flag ceremony, ma'am, sir, seatwork, school service, jeepney, tricycle, merienda and sari-sari store. Every icon has its own emoji, so the icon-recognition test has one answer per picture. A few pictures are symbols to teach once: the arrows for go, come, tomorrow and yesterday, the soon arrow for later, and 100 for test.

Some words are left out on purpose because no emoji shows them clearly: line up, glue, eraser, table, head, please, and numbers. They still appear in the sentence above the strip. Any other word that is not in an icon's `terms` also shows no icon, so add the words and sentences from your test script. The speech models write English only, so Filipino words such as "kain" or "tubig" will not match. Longer phrases win over single words, so "thank you" is matched before "thank" and "don't touch" before "don't". Setting `"fallback_to_emoji_names": true` also matches about 2,900 emoji names, which is wider but less predictable.

After every edit, run:

```bash
python scripts/check_icons.py
```

It reports JSON mistakes with their line and column, terms listed under two icons, emoji without an OpenMoji picture, and icons that share a picture, which the icon-recognition test cannot tell apart.

## 12. Research logs

With `SAVE_RECORDINGS = True`, each trial adds:

- `recordings/<time>.wav`: the audio.
- `logs/transcripts.csv`: the live (Vosk) and final text, for speech-recognition accuracy (research question 1).
- `logs/response_times.csv`: response times in seconds, for research question 3. Trials that end in "Too short", "Too quiet" or "No speech" are not added.

| Columns | From | To |
|---|---|---|
| `button_held_s` | press | release |
| `first_live_text_s`, `first_live_icons_s` | press | first live text, first live icon on screen |
| `text_after_release_s`, `icons_after_release_s` | release | final text, final icons on screen |
| `text_after_press_s`, `icons_after_press_s` | press | final text, final icons on screen; closest to the proposal's stopwatch measurement, which starts when the speaker begins |

The `time` value is the same in all three places, so each timing row can be traced to its WAV file and transcript. Times are taken after the app has drawn the change, text first and then icons; the panel's own refresh (about 1/60 s) is not included.

Mean and standard deviation, using the proposal's population formulas, per engine and per recognized sentence:

```bash
python scripts/summarize_times.py
```

## 13. Screen and battery

The screen follows the paper's call for simple, child-friendly visuals with text and icons together:

- **Header**: the app name, a coloured badge for what the device is doing (Ready, Listening, Thinking, Try again), and the battery percentage.
- **Sentence**: large, rounded letters (Andika if installed: `sudo apt install fonts-sil-andika`). Each word that has a picture is underlined in the same colour as its card, so the child can link word and picture.
- **Picture cards**: one rounded card per icon in sentence order, coloured by category, with the icon's label under the picture. Cards slide in when the final sentence arrives. Up to 5 cards fit in one row and up to 12 in two rows, keeping the newest.
- **Feedback pictures**: a microphone with slow rings when ready, faster rings and a sound meter while listening, a thinking face while transcribing, and a friendly picture with a short message for "Too quiet", "Too short" and "No speech" instead of an empty screen.

For the comparison of text and icons against text alone, set `DISPLAY_MODE = "text"` for the text-only sessions and `"text+icons"` for the others. Note which mode was used for each session, because `response_times.csv` does not record it.

### Battery percentage

The battery icon turns yellow at 50 % and red at 20 %, blinks when it is low, and shows a lightning bolt while charging. Below 20 % the footer asks for a charge. At `AUTO_SHUTDOWN_PERCENT` (three readings in a row, not while recording) the Pi shuts down cleanly so the SD card is not damaged when the battery cuts out.

Many UPS boards only light LEDs and give the Pi no battery reading. The icon then shows `--%`, and the terminal prints the reason. `BATTERY_SOURCE = "auto"` tries, in order:

| Source | Hardware | Setup |
|---|---|---|
| `sysfs` | UPS with a Linux driver (`/sys/class/power_supply/*/capacity`) | none |
| `pisugar` | PiSugar 2/3 | install the PiSugar power manager |
| `max17040` | UPS HAT with a MAX17040/17048 fuel gauge at I2C `0x36` (Geekworm X7xx) | enable I2C |
| `cw2015` | Single-cell board with a CW2015 fuel gauge at I2C `0x62` (UPS-Lite and many 3.7 V modules) | enable I2C |
| `hat_e` | Waveshare UPS HAT (E), I2C `0x2d`, which reports a percentage itself | enable I2C |
| `ina219` | INA219 at `0x40`–`0x45` (Waveshare UPS HAT (B) at `0x42`). The percentage is the same formula as Waveshare's `INA219.py`: `(voltage - 6) / 2.4 × 100` for the two-cell HAT (B), and `(voltage - 3) / 1.2 × 100` for one cell | enable I2C |

No extra Python package is required for I2C. Enable it with `sudo raspi-config` (Interface Options, I2C), reboot, and test with `python battery.py`. It prints the chip it found and the percentage. If the line says no chip answered, run `i2cdetect -y 1`: an empty table means this UPS board has no data connection, only LEDs, and cannot show a real percentage. An INA219 breakout (VIN+ and VIN- in series with the battery positive lead, SDA to pin 3, SCL to pin 5, VCC to 3.3 V) adds a voltage-based percentage. On a UPS HAT (B), `python battery.py` should print the same percentage as Waveshare's `INA219.py`. That percentage comes from voltage, so it sits higher than the true charge while the pack is charging.

## On a PC

On a development PC the app runs windowed with the on-screen "Hold to speak" button; the GPIO button, LED and shutdown are skipped. A laptop shows its own battery; set `BATTERY_SOURCE = "demo"` to see the low and charging states. `python scripts/compare_engines.py` compares the speech engines on saved recordings.
