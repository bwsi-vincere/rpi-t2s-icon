# H.E.A.R. Speech-to-Emoji Visual Aid

Push-to-talk visual aid for the H.E.A.R. project (Hearing Enhancement and Assistance Resource). Hold the push button, speak into the USB microphone, and release: the 4.3" screen shows the transcript and an emoji for each recognized word or phrase. Vosk shows live text while the button is held; Whisper (`whisper-base`) produces the final transcript after release.

The app needs the Raspberry Pi desktop. Tkinter cannot open a window over SSH alone.

## 1. Hardware and wiring

| Part | Connection |
|---|---|
| Push button + 10 kΩ resistor | Resistor from pin 11 (GPIO 17) to pin 1 (3.3 V); button from pin 11 to pin 9 (GND) |
| 5 mm LED + 220 Ω resistor | Pin 13 (GPIO 27) → 220 Ω → LED long leg; LED short leg → pin 14 (GND) |
| Mini USB microphone | Any USB port |
| 4.3" HDMI LCD | Micro-HDMI port 0, the one next to the USB-C power port |

Use the 3.3 V pins (1 or 17) only. Connecting a 5 V pin (2 or 4) to a GPIO pin can damage the Pi. Check that your UPS module does not use GPIO 17 or 27.

For other button wiring, change `BUTTON_WIRING` in `main.py`:

- `external-pull-up` (default): the wiring in the table above.
- `external-pull-down`: 10 kΩ from pin 11 to pin 9 (GND), button from pin 11 to pin 1 (3.3 V).
- `internal-pull-up`: no resistor, button from pin 11 to pin 9 (GND).

## 2. OS and first boot

1. Flash **Raspberry Pi OS (64-bit) with desktop** with Raspberry Pi Imager.
2. In the Imager customisation, set the user and password, Wi-Fi and locale. Enable SSH if you will copy files over the network.
3. Connect the LCD, microphone, button and LED, boot, and log in to the desktop.

## 3. System packages

```bash
sudo apt update
sudo apt install -y \
  python3-pip python3-venv python3-tk \
  python3-pyaudio python3-gpiozero python3-lgpio \
  portaudio19-dev git cmake tk-dev build-essential
```

- `python3-tk`: the GUI.
- `python3-pyaudio`: the microphone. Easier than building PyAudio with pip.
- `python3-gpiozero`, `python3-lgpio`: the button and LED.
- `cmake`, `tk-dev`, `build-essential`: only needed if pip has to build `tksvg` from source.

## 4. Project setup

Copy the `rpi-t2s-icon` folder to the Pi (USB drive, `scp` or `git clone`), then:

```bash
cd ~/rpi-t2s-icon
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`--system-site-packages` lets the venv use the PyAudio and gpiozero installed by apt.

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
| `LIVE_PREVIEW` | `True` | Vosk text while the button is held; needs `model/` |
| `MIC_DEVICE` | `None` | Default input. Set part of the device name, such as `"USB"`, if the wrong microphone is used |
| `BUTTON_PIN`, `BUTTON_WIRING` | `17`, `"external-pull-up"` | Must match the circuit in section 1 |
| `LED_PIN` | `27` | `None` if no LED is connected |
| `SHUTDOWN_HOLD_SECONDS` | `10` | Hold the button this long to shut down; `None` turns it off |
| `FULLSCREEN` | automatic | Fullscreen on the Pi, windowed on a PC. Escape leaves fullscreen |
| `WINDOW_SIZE` | `"800x480"` | Change it if your panel has another resolution |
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

On the Pi's own screen, from a desktop Terminal (not SSH):

```bash
cd ~/rpi-t2s-icon
source .venv/bin/activate
python main.py
```

The terminal should show `GPIO button ready on BCM 17 (external-pull-up)` and `Status LED ready on BCM 27`.

- Hold the button, speak, then release. The text and emoji appear after "Transcribing...".
- The LED blinks while the app starts or transcribes, stays on while listening, and turns off when it is ready for the next press. It keeps blinking after an error, with the message on screen.
- To power off, hold the button for 10 seconds. When the screen goes dark or shows "No signal", switch the power off. Because of this, keep each utterance shorter than 10 seconds.

## 9. Start on login

```bash
cd ~/rpi-t2s-icon
.venv/bin/python scripts/install_autostart.py
```

This writes `~/.config/autostart/hear.desktop` with this folder's paths and the venv's Python. The app starts at the next desktop login. `--remove` deletes the entry.

## 10. Troubleshooting

| Problem | Check |
|---|---|
| No window | Run from the Pi desktop, not SSH only; `python3-tk` installed |
| "Could not load whisper-base" | Internet on the first start, or copy `models/whisper/` from the PC |
| "Vosk preview disabled" in the terminal | Run `python scripts/fetch_vosk_model.py`, or set `LIVE_PREVIEW = False` |
| "Microphone error" | USB mic plugged in; `arecord -l`; `python scripts/list_mics.py`; `MIC_DEVICE` |
| "GPIO button unavailable" in the terminal | `sudo apt install python3-gpiozero python3-lgpio`; venv created with `--system-site-packages` |
| Records by itself, or a press does nothing | `BUTTON_WIRING` does not match the circuit in section 1 |
| LED never lights | LED long leg toward the resistor and pin 13; `LED_PIN`; terminal shows `Status LED ready on BCM 27` |
| "Shutdown failed" | Start the app from the desktop session, or shut down from the desktop menu |
| Slow after release | `FINAL_ENGINE = "whisper-tiny"` or `"vosk"`; close other apps |
| Words instead of pictures | Run `python scripts/fetch_openmoji.py`; `emoji/` must exist; `python scripts/check_icons.py` lists emoji without a picture |
| No icon for a spoken word | Only words in `icons.json` show icons; add the word to an icon's `terms` (section 11) |
| App stops at start with an `icons.json` message | Run `python scripts/check_icons.py`; it shows the line and column of the mistake |
| `pip install` fails on `tksvg` | `sudo apt install cmake tk-dev build-essential`, then retry |
| `ALSA lib ...` lines at start-up | Harmless audio-library messages |
| No picture or wrong size on the LCD | Follow the panel seller's Raspberry Pi setup notes, then set `WINDOW_SIZE` to the panel resolution |
| App does not start on login | Run `python main.py` from the Terminal to see the error; check that `~/.config/autostart/hear.desktop` exists |

## 11. Icon database (`icons.json`)

Icons come only from `icons.json`, the researchers' database of frequently used terms. Each line is one icon:

```json
{"label": "eat", "emoji": "🍽️", "category": "needs", "terms": ["eat", "food", "hungry", "lunch", "dinner"]}
```

- `terms`: the spoken words or phrases that show the icon. Case and punctuation do not matter, plural and -ed/-ing forms also match ("drinks", "drinking"), and final transcripts accept close misspellings of words with five or more letters.
- `label`: what the icon means; use it as the answer in the icon-recognition test.
- `emoji`: the picture, drawn from the OpenMoji set in `emoji/`. Paste the emoji character itself.
- `category`: for your own grouping; the app does not use it.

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

## On a PC

On a development PC the app runs windowed with the on-screen "Hold to speak" button; the GPIO button, LED and shutdown are skipped. `python scripts/compare_engines.py` compares the speech engines on saved recordings.
