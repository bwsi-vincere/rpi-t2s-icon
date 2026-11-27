"""Push-to-talk speech-to-emoji visual aid for the Raspberry Pi 4.3-inch HDMI display.

Hold the GPIO button (or the on-screen button) and speak. Vosk shows a live
preview while the button is held; on release the whole recording is
transcribed by the final engine (Whisper by default) and every recognized
word or phrase that maps to an emoji is shown in an ordered strip.
"""

import atexit
import collections
import csv
import json
import os
import queue
import signal
import subprocess
import threading
import time
import tkinter as tk
import warnings
import wave

import numpy as np
import pyaudio

import battery
import emoji_render
import stt_engines
import ui
from emoji_lookup import match_emojis

try:
    from gpiozero import Button as GpioButton
    from gpiozero import LED as GpioLED
    from gpiozero.exc import PinFactoryFallback
    warnings.simplefilter("ignore", PinFactoryFallback)  # quiet when not on a Pi
except ImportError:  # not on a Pi / gpiozero not installed
    GpioButton = None
    GpioLED = None


def running_on_pi():
    """True on a Raspberry Pi, where Linux exposes the board model in the device tree."""
    try:
        with open("/proc/device-tree/model", encoding="utf-8", errors="ignore") as model:
            return "raspberry pi" in model.read().lower()
    except OSError:
        return False


_PANEL_NAMES = {"wf-panel-pi", "lxpanel"}  # Wayland and X11 taskbars on Raspberry Pi OS
_stopped_panels = []


def hide_desktop_panel():
    """Stop the Pi taskbar so the fullscreen window covers the whole screen.

    The desktop restarts the bar through lwrespawn, so that watcher is stopped
    too. ``restore_desktop_panel`` brings the bar back.
    """
    if not running_on_pi():
        return
    try:
        listing = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True,
                                 text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Could not hide the taskbar: {exc}")
        return
    supervisors, panels = [], []
    for line in listing.stdout.splitlines()[1:]:
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        pid, args = int(parts[0]), parts[1]
        bases = {os.path.basename(token) for token in args.split()}
        if not bases & _PANEL_NAMES:
            continue
        (supervisors if "lwrespawn" in bases else panels).append((pid, bases & _PANEL_NAMES))
    for pid, names in supervisors + panels:
        for name in names - {"lwrespawn"}:
            if name not in _stopped_panels:
                _stopped_panels.append(name)
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def restore_desktop_panel():
    """Start the taskbar again after ``hide_desktop_panel``."""
    global _stopped_panels
    names, _stopped_panels = _stopped_panels, []
    for name in names:
        try:
            subprocess.Popen([name], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            print(f"Could not restore the taskbar ({name}): {exc}")


# --- CONFIGURATION ---
FINAL_ENGINE = "whisper-base"  # vosk | whisper-tiny | whisper-base | whisper-small
LIVE_PREVIEW = True       # Vosk text while the button is held (needs model/)
WHISPER_PROMPT = None     # e.g. "toilet, medicine, hungry" to bias vocabulary
# Whisper keeps the whole utterance, like the Vosk preview. Recordings with no
# detected speech still come back empty, so silence does not become a sentence.
WHISPER_VAD_FILTER = False      # True cuts pauses out first, and can cut words with them
WHISPER_DROP_UNSURE = False     # True drops low-confidence parts, including real mumbled words
WHISPER_KEEP_CONTEXT = False    # True decodes each part with the one before; repeats phrases
WHISPER_BEAM_SIZE = 1 if running_on_pi() else 5  # 1 is about 3x faster on the Pi's CPU
WHISPER_THREADS = 3 if running_on_pi() else 4    # leaves one Pi core for the mic, button and screen
ANIMATION_MS = 100 if running_on_pi() else 60    # rings, dots and level bars redraw this often
MIC_DEVICE = None         # None = default input, or part of the device name
MIC_RETRIES = 30          # at boot, keep looking for the USB mic this many times...
MIC_RETRY_SECONDS = 2     # ...this far apart
CHUNK_SECONDS = 0.125
PREVIEW_INTERVAL_SECONDS = 0.5  # live text; updating faster stalls a long sentence on the Pi
MAX_SPEECH_SECONDS = 60          # a hold longer than this ends by itself, so the Pi cannot wedge
PRE_ROLL_SECONDS = 0.5    # audio kept from just before the press
TAIL_SECONDS = 0.4        # audio kept after the release
MIN_SPEECH_SECONDS = 0.3
QUIET_PEAK = 0.01         # below this the recording is treated as too quiet
SAVE_RECORDINGS = True    # recordings/*.wav, logs/transcripts.csv and logs/response_times.csv
BUTTON_PIN = 17           # BCM GPIO 17 (physical pin 11); wire it as BUTTON_WIRING says
BUTTON_WIRING = "external-pull-up"  # external-pull-up | external-pull-down | internal-pull-up
LED_PIN = 27              # BCM GPIO 27 (pin 13) -> 220 ohm -> LED -> GND (pin 14); None = no LED
FULLSCREEN = running_on_pi()  # fills the 7" HDMI LCD on the Pi; windowed on a PC
WINDOW_SIZE = "1024x600"  # 7" HDMI LCD resolution; the layout scales to it (designed at 800x480)
HIDE_CURSOR = running_on_pi()  # no mouse pointer over the app on the device
DISPLAY_MODE = "text+icons"  # text+icons | text | icons (the paper compares text+icons with text)
BATTERY_SOURCE = "auto"   # auto | sysfs | pisugar | max17040 | cw2015 | hat_e | ina219 | windows | demo | none
BATTERY_CELLS = 1         # Li-ion cells in series: 1 for the 3.7 V battery in the proposal
BATTERY_POLL_SECONDS = 20
AUTO_SHUTDOWN_PERCENT = 5  # power off safely when this low and not charging; None = never

# Button wiring -> gpiozero options. Use the 3.3 V pins (1 or 17), never 5 V.
BUTTON_WIRING_OPTIONS = {
    # 10k resistor GPIO to 3.3 V, button GPIO to GND: pressed reads LOW
    "external-pull-up": {"pull_up": None, "active_state": False},
    # 10k resistor GPIO to GND, button GPIO to 3.3 V: pressed reads HIGH
    "external-pull-down": {"pull_up": None, "active_state": True},
    # no resistor, the Pi's internal pull-up, button GPIO to GND
    "internal-pull-up": {"pull_up": True},
}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RECORDINGS_DIR = os.path.join(BASE_DIR, "recordings")
LOG_PATH = os.path.join(BASE_DIR, "logs", "transcripts.csv")
TIMES_PATH = os.path.join(BASE_DIR, "logs", "response_times.csv")

IDLE_TEXT = "Hold the button and speak"
MESSAGE_PICTURES = {        # friendly picture for each "try again" message
    "short": "\u23F1\uFE0F",   # stopwatch
    "quiet": "\U0001F509",     # speaker, low volume
    "none": "\U0001F914",      # thinking face
    "failed": "\U0001F504",    # arrows: try again
}


def mic_level(data):
    """0..1 loudness of one 16-bit chunk: -50 dBFS is silent, -10 dBFS is full."""
    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(samples * samples))) if len(samples) else 0.0
    return min(1.0, max(0.0, (20 * np.log10(rms + 1e-6) + 50) / 40))


class VisualAidApp:
    def __init__(self, root):
        self.root = root
        self.root.title("H.E.A.R.")
        self.root.geometry(WINDOW_SIZE)
        self.root.configure(bg=ui.BG)
        if FULLSCREEN:
            self.root.attributes("-fullscreen", True)
            atexit.register(restore_desktop_panel)
            hide_desktop_panel()
            # The desktop can restart the bar once before its watcher is gone.
            self.root.after(1500, hide_desktop_panel)
        self.root.bind("<Escape>", self.leave_fullscreen)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.message_queue = queue.Queue()
        self.job_queue = queue.Queue()
        self.running = True
        self.ready = False
        self.recording = threading.Event()
        self.transcribing = threading.Event()
        self.trial = {}  # perf_counter times of the current press, release and screen updates
        self.state = "loading"
        self.battery_low_readings = 0
        self.live_cards = None
        self.preview_queue = queue.Queue()
        self.preview_text = ""
        self.presses = 0
        self.press_lock = threading.Lock()

        if not emoji_render.assets_available():
            print("Emoji SVGs not found. Run: python scripts/fetch_openmoji.py")

        # --- UI: header, sentence, picture stage, footer ---
        if FULLSCREEN:
            width, height = root.winfo_screenwidth(), root.winfo_screenheight()
        else:
            width, height = (int(n) for n in WINDOW_SIZE.lower().split("x"))
        ui.fix_scaling(root, ui.layout_scale(width, height))
        if HIDE_CURSOR:
            root.configure(cursor="none")
        font = ui.pick_font(root)
        self.header = ui.Header(root, font)
        self.header.pack(fill="x")
        self.transcript = ui.Transcript(root, font)
        self.transcript.pack(fill="x")

        footer = tk.Frame(root, bg=ui.BG, height=ui.px(50))
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        self.level_meter = ui.LevelMeter(footer)
        self.level_meter.pack(side="left", padx=(ui.px(16), 0))
        # The on-screen button stands in for the GPIO button on a PC; see below.
        self.speak_button = tk.Button(
            footer, text="Hold to speak", font=(font, 15, "bold"),
            fg="#FFFFFF", bg=ui.BUTTON_BG, activeforeground="#FFFFFF",
            activebackground=ui.BUTTON_ACTIVE, relief="flat", padx=ui.px(18), pady=ui.px(4),
            state=tk.DISABLED, cursor="none" if HIDE_CURSOR else "hand2",
        )
        self.speak_button.bind("<ButtonPress-1>", lambda _e: self.start_recording())
        self.speak_button.bind("<ButtonRelease-1>", lambda _e: self.stop_recording())
        self.status_label = tk.Label(footer, text="", font=(font, 16, "bold"),
                                     fg=ui.MUTED_FG, bg=ui.BG)
        self.status_label.pack(side="left", expand=True)

        self.stage = ui.Stage(root, font)
        self.stage.pack(fill="both", expand=True)
        self.set_state("loading", "Loading speech engine...")

        # --- Hardware button and status LED (optional) ---
        self.gpio_button = None
        if GpioButton is not None:
            try:
                self.gpio_button = GpioButton(
                    BUTTON_PIN, bounce_time=0.05, **BUTTON_WIRING_OPTIONS[BUTTON_WIRING],
                )
                # These callbacks run on a gpiozero thread: they only touch
                # the Event and the queue, never Tk widgets or the LED.
                self.gpio_button.when_pressed = self.on_gpio_pressed
                self.gpio_button.when_released = self.on_gpio_released
                print(f"GPIO button ready on BCM {BUTTON_PIN} ({BUTTON_WIRING})")
                if self.gpio_button.is_pressed:
                    # Nobody touches the button at start-up, so this is the wiring.
                    print(f"WARNING: BCM {BUTTON_PIN} reads pressed while untouched. Check the "
                          f"10k resistor and button wiring, or BUTTON_WIRING.")
            except Exception as exc:
                print(f"GPIO button unavailable ({exc}); using on-screen button only")

        self.led = None
        if GpioLED is not None and LED_PIN is not None:
            try:
                self.led = GpioLED(LED_PIN)
                print(f"Status LED ready on BCM {LED_PIN}")
            except Exception as exc:
                print(f"Status LED unavailable ({exc})")
        self.set_led("blink")  # until the speech engine is ready
        if self.gpio_button is None:
            self.speak_button.pack(side="right", padx=(0, ui.px(14)))

        # --- Speech and battery threads ---
        self.stt_thread = threading.Thread(target=self.recognize_speech, daemon=True)
        self.stt_thread.start()
        threading.Thread(target=self.watch_battery, daemon=True).start()
        self.root.after(50, self.process_queue)
        self.root.after(ANIMATION_MS, self.animate)

    # ------------------------------------------------------------------ control
    def on_gpio_pressed(self):
        print(f"GPIO button pressed (app state: {self.state})")
        self.start_recording()

    def on_gpio_released(self):
        print("GPIO button released")
        self.stop_recording()

    def start_recording(self):
        """Begin capturing speech. Safe to call from any thread."""
        if not self.ready:
            print(f"Press ignored: not ready yet (state: {self.state})")
            self.message_queue.put(("status", "Still starting up... please wait"))
            return
        if self.transcribing.is_set():
            print("Press ignored: still transcribing the last recording")
            self.message_queue.put(("status", "Still thinking... press again in a moment"))
            return
        with self.press_lock:
            if not self.recording.is_set():
                self.trial = {"pressed": time.perf_counter()}
                self.presses += 1
                self.recording.set()

    def stop_recording(self):
        """Finish capturing speech. Safe to call from any thread."""
        if self.recording.is_set():
            self.trial["released"] = time.perf_counter()
            self.recording.clear()
            self.message_queue.put(("released",))

    def gpio_button_is_up(self):
        """True only when the hardware button is present and reads released."""
        if self.gpio_button is None:
            return False
        try:
            return not self.gpio_button.is_pressed
        except Exception:
            return False

    def leave_fullscreen(self, _event=None):
        """Escape: leave fullscreen and put the taskbar back."""
        self.root.attributes("-fullscreen", False)
        restore_desktop_panel()

    def on_close(self):
        self.running = False
        self.recording.clear()
        self.job_queue.put(None)
        restore_desktop_panel()
        if self.gpio_button is not None:
            self.gpio_button.close()
        if self.led is not None:
            self.led.close()
        self.root.destroy()

    def set_led(self, state):
        """Mirror the app state on the status LED: "on", "blink" or "off"."""
        if self.led is None:
            return
        if state == "on":
            self.led.on()
        elif state == "blink":
            self.led.blink(on_time=0.2, off_time=0.2)
        else:
            self.led.off()

    def request_shutdown(self):
        """Low battery. The speak button does not call this."""
        self.message_queue.put(("shutdown",))

    def shutdown(self):
        """Power the Pi off cleanly so the slide switch never cuts a running system."""
        self.running = False
        self.ready = False
        self.recording.clear()
        self.set_led("off")
        self.set_state("shutdown", "Shutting down. Switch off when the screen goes dark.")
        self.stage.show_picture("\U0001F44B", "shutdown")  # waving hand
        self.transcript.show("Goodbye!", muted=True)
        self.root.update_idletasks()
        for command in (["systemctl", "poweroff"], ["sudo", "-n", "shutdown", "-h", "now"]):
            try:
                if subprocess.run(command, timeout=15).returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"{' '.join(command)} failed: {exc}")
        self.status_label.config(text="Shutdown failed. Close the app and use the desktop menu.")

    # ---------------------------------------------------------------------- UI
    def set_state(self, state, hint=None):
        """Header pill, footer hint, level meter and button for one app state."""
        self.state = state
        self.header.set_state(state)
        if hint is not None:
            self.status_label.config(text=hint)
        self.level_meter.set_active(state == "listening")
        if state != "listening":
            self.stage.level = 0.0
        if state == "listening":
            self.speak_button.config(bg=ui.BUTTON_ACTIVE, text="Release when done")
        elif state == "thinking":
            self.speak_button.config(bg=ui.BUTTON_BG, text="Please wait")
        elif state in ("ready", "result", "message"):
            self.speak_button.config(state=tk.NORMAL, bg=ui.BUTTON_BG, text="Hold to speak")
        else:
            self.speak_button.config(state=tk.DISABLED)

    def process_queue(self):
        """Drain messages from the speech and battery threads and update the UI."""
        batch = []
        try:
            while True:
                batch.append(self.message_queue.get_nowait())
        except queue.Empty:
            pass
        # A release must reach the screen even when live updates are waiting.
        if any(item[0] in ("released", "transcribing", "transcript", "no_speech", "error")
               for item in batch):
            batch = [item for item in batch if item[0] != "partial"]
        for message in batch:
            kind = message[0]
            if kind == "ready":
                print("Ready: hold the button to speak")
                self.ready = True
                self.show_idle(message[1])
                self.set_led("off")
            elif kind == "recording_started":
                self.transcript.show("")
                self.stage.show_microphone("listening")
                self.set_state("listening", "Listening... let go when you finish")
                self.set_led("on")
            elif kind == "partial":
                if self.state != "listening":
                    continue  # a release already moved on; drawing this would bring Listening back
                text_shown, icons_shown = self.update_ui(message[1], message[2], live=True)
                self.trial.setdefault("live_text", text_shown)
                if icons_shown is not None:
                    self.trial.setdefault("live_icons", icons_shown)
            elif kind == "level":
                self.level_meter.set_level(message[1])
                self.stage.level = message[1]
            elif kind == "transcript":
                text_shown, icons_shown = self.update_ui(message[1], message[2])
                self.set_state("result", "Hold the button to speak again")
                self.set_led("off")
                if message[3] is not None:
                    self.log_response_times(message[3], message[1], message[2],
                                            text_shown, icons_shown)
            elif kind in ("released", "transcribing"):
                # The release shows Thinking at once; the audio loop confirms it a moment later.
                if kind == "released" and self.state != "listening":
                    continue
                if self.state != "thinking":
                    if self.stage.mode != "cards":
                        self.stage.show_thinking()
                    self.set_state("thinking", "Thinking...")
                    self.set_led("blink")
            elif kind == "no_speech":
                self.show_message(message[1] if len(message) > 1 else "No speech detected. Try again.")
                self.set_led("off")
            elif kind == "status":
                self.status_label.config(text=message[1])
            elif kind == "battery":
                self.on_battery(*message[1:])
            elif kind == "error":
                self.ready = False
                self.stage.show_picture("\u26A0\uFE0F", "error")  # warning sign
                self.transcript.show(message[1], muted=True)
                self.set_state("error", "Ask a grown-up to check the device")
                self.set_led("blink")
            elif kind == "shutdown":
                self.shutdown()
                return
        if self.running:
            self.root.after(50, self.process_queue)

    def watch_battery(self):
        """Background loop: read the UPS module and post the level to the UI."""
        monitor = battery.BatteryMonitor(BATTERY_SOURCE, BATTERY_CELLS)
        if monitor.source is None:
            if BATTERY_SOURCE not in (None, "none"):
                print("Battery level unavailable:", monitor.detail)
            self.message_queue.put(("battery", None, None, "unread"))
            return
        cells = f", {monitor.cells}-cell pack" if monitor.source == "ina219" else ""
        print(f"Battery level from {monitor.source}{cells}")
        while self.running:
            percent, charging = monitor.read()
            self.message_queue.put(("battery", percent, charging, monitor.source))
            time.sleep(BATTERY_POLL_SECONDS)

    def on_battery(self, percent, charging, source):
        indicator = self.header.battery
        if source in (None, "unread"):
            indicator.set(None, None)
            return
        indicator.set(percent, charging)
        if percent is None:
            return
        low = percent <= indicator.LOW and not charging
        if low and self.state in ("ready", "result", "message"):
            self.status_label.config(text="Battery low. Please charge the device.")

        real_hardware = source not in ("demo", "windows") and running_on_pi()
        if (AUTO_SHUTDOWN_PERCENT is not None and real_hardware
                and percent <= AUTO_SHUTDOWN_PERCENT and not charging):
            self.battery_low_readings += 1
        else:
            self.battery_low_readings = 0
        # Three readings in a row, so one voltage dip under load does not power off.
        if (self.battery_low_readings >= 3 and not self.recording.is_set()
                and not self.transcribing.is_set()):
            print(f"Battery at {percent:.0f}%: shutting down to protect the SD card")
            self.shutdown()

    def animate(self):
        """Breathing rings, bouncing dots, level bars, card slide-in, low-battery blink."""
        if not self.running:
            return
        now = time.monotonic()
        self.stage.tick(now, self.stage.level)
        self.level_meter.tick(now)
        self.header.battery.tick(now)
        self.root.after(ANIMATION_MS, self.animate)

    def show_idle(self, hint=IDLE_TEXT):
        self.transcript.show("")
        self.stage.show_microphone("ready")
        self.set_state("ready", hint)

    def show_message(self, text):
        """A friendly picture and a short "try again" line instead of an empty screen."""
        lowered = text.lower()
        key = ("short" if "short" in lowered else "quiet" if "quiet" in lowered
               else "failed" if "failed" in lowered else "none")
        self.stage.show_picture(MESSAGE_PICTURES[key])
        self.transcript.show(text, muted=True)
        self.set_state("message", "Hold the button and try again")

    def update_ui(self, text, matches, live=False):
        """Show the sentence, then the picture cards; return when each was drawn."""
        show_text = DISPLAY_MODE in ("text+icons", "text")
        show_icons = DISPLAY_MODE in ("text+icons", "icons")
        text_shown = icons_shown = None
        if show_text:
            self.transcript.show(text[:1].upper() + text[1:], matches,
                                 highlight=show_icons)
            self.root.update_idletasks()
            text_shown = time.perf_counter()
        if not show_icons or not matches:
            if not live:
                if show_icons:  # nothing in icons.json matched: a speech balloon, not stale cards
                    self.stage.show_picture("\U0001F4AC", "result")
                else:           # text-only condition of the study: no pictures at all
                    self.stage.clear()
            return text_shown, None
        cards = [char for _phrase, char in matches]
        if live and self.stage.mode == "cards" and cards == self.live_cards:
            return text_shown, None  # same pictures as before; redrawing them is slow on the Pi
        self.live_cards = cards if live else None
        self.stage.show_cards(matches, animate=not live)
        self.root.update_idletasks()
        icons_shown = time.perf_counter()
        return text_shown, icons_shown

    # ------------------------------------------------------------------ speech
    def load_engines(self):
        """Return (preview Vosk engine or None, final engine)."""
        preview = None
        final_kind = stt_engines.ENGINES[FINAL_ENGINE][0]
        if LIVE_PREVIEW or final_kind == "vosk":
            try:
                preview = stt_engines.VoskEngine()
            except Exception as exc:
                if final_kind == "vosk":
                    raise
                print("Vosk preview disabled:", exc)

        if final_kind == "vosk":
            return preview, preview
        self.message_queue.put((
            "status",
            f"Loading {FINAL_ENGINE} (first run downloads the model)...",
        ))
        return preview, stt_engines.load_engine(
            FINAL_ENGINE, prompt=WHISPER_PROMPT, beam_size=WHISPER_BEAM_SIZE,
            cpu_threads=WHISPER_THREADS,
            vad_filter=WHISPER_VAD_FILTER,
            drop_unsure=WHISPER_DROP_UNSURE, keep_context=WHISPER_KEEP_CONTEXT,
        )

    def open_microphone(self, audio):
        """Open the USB mic. On the Pi its raw device often rejects 16 kHz."""
        device_index = None
        if MIC_DEVICE is not None:
            for index in range(audio.get_device_count()):
                info = audio.get_device_info_by_index(index)
                if info["maxInputChannels"] > 0 and MIC_DEVICE.lower() in info["name"].lower():
                    device_index = index
                    break
            else:
                print(f"No input device matching {MIC_DEVICE!r}; using default")
        info = (audio.get_device_info_by_index(device_index) if device_index is not None
                else audio.get_default_input_device_info())
        print(f"Microphone: {info['name']}")

        native = int(info.get("defaultSampleRate") or 0)
        rates = []
        for rate in (stt_engines.TARGET_RATE, native, 48000, 44100, 32000, 22050):
            if rate > 0 and rate not in rates:
                rates.append(rate)
        device = device_index if device_index is not None else info.get("index")
        supported = [rate for rate in rates if self.mic_rate_supported(audio, device, rate)]
        # A failed 16 kHz open can stall the next one, so skip it unless nothing else works.
        attempt = supported or [rate for rate in rates if rate != stt_engines.TARGET_RATE] or rates
        for rate in attempt:
            frames = int(rate * CHUNK_SECONDS)
            try:
                stream = audio.open(
                    format=pyaudio.paInt16, channels=1, rate=rate, input=True,
                    input_device_index=device_index, frames_per_buffer=frames,
                )
                if rate == stt_engines.TARGET_RATE:
                    print(f"Microphone opened at {rate} Hz")
                else:
                    print(f"Microphone opened at {rate} Hz; speech engines use "
                          f"{stt_engines.TARGET_RATE} Hz")
                return stream, rate, frames
            except Exception as exc:
                print(f"Could not open microphone at {rate} Hz: {exc}")
        raise RuntimeError("no usable sample rate")

    def mic_rate_supported(self, audio, device, rate):
        try:
            audio.is_format_supported(
                rate, input_device=device, input_channels=1, input_format=pyaudio.paInt16,
            )
            return True
        except Exception:
            return False

    def recognize_speech(self):
        """Background loop: microphone -> preview + recording buffer -> worker."""
        try:
            preview_engine, final_engine = self.load_engines()
        except Exception as exc:
            print("Speech engine error:", exc)
            self.message_queue.put(("error", f"Could not load {FINAL_ENGINE}. See terminal."))
            return

        # At boot the USB mic and the audio service can appear after the app starts.
        # PortAudio only lists devices when it starts, so each attempt starts it again.
        # plughw converts 16 kHz onto a mic that only captures at 44.1 or 48 kHz.
        if os.name != "nt":
            os.environ["PA_ALSA_PLUGHW"] = "1"
        for attempt in range(MIC_RETRIES + 1):
            audio = pyaudio.PyAudio()
            try:
                stream, rate, frames = self.open_microphone(audio)
                break
            except Exception as exc:
                print("Microphone error:", exc)
                audio.terminate()
            if attempt == MIC_RETRIES or not self.running:
                self.message_queue.put(("error", "Microphone error. Check the USB mic."))
                return
            self.message_queue.put(("status", "Waiting for the microphone..."))
            time.sleep(MIC_RETRY_SECONDS)

        worker = threading.Thread(
            target=self.transcribe_worker, args=(final_engine, preview_engine), daemon=True,
        )
        worker.start()
        self.message_queue.put(("ready", IDLE_TEXT))

        if preview_engine is not None and LIVE_PREVIEW:
            threading.Thread(target=self.run_preview, args=(preview_engine,), daemon=True).start()

        # This loop only reads the mic and watches the button. Vosk runs on its own
        # thread: on the Pi it can fall behind, and here that delayed the release.
        pre_roll = collections.deque(maxlen=max(1, round(PRE_ROLL_SECONDS / CHUNK_SECONDS)))
        tail_chunks = max(1, round(TAIL_SECONDS / CHUNK_SECONDS))
        state = "idle"
        tail_left = 0
        chunks = []
        session = 0
        seen_presses = self.presses
        speech_started = None
        up_reads = 0

        while self.running:
            try:
                data = stream.read(frames, exception_on_overflow=False)
                held = self.recording.is_set()
                if held and self.gpio_button_is_up():
                    # gpiozero can drop the release edge when the contacts bounce.
                    up_reads += 1
                    if up_reads >= 2:
                        print("Button is up but its release was missed; stopping")
                        self.stop_recording()
                        held = False
                else:
                    up_reads = 0
                if (held and state == "recording" and speech_started is not None
                        and time.monotonic() - speech_started > MAX_SPEECH_SECONDS):
                    self.stop_recording()  # the button is still down, but the Pi must move on
                    held = False
                if held:
                    self.message_queue.put(("level", mic_level(data)))

                if state == "idle":
                    if not held:
                        pre_roll.append(data)
                        with self.press_lock:
                            presses, down = self.presses, self.recording.is_set()
                        if presses != seen_presses and not down:
                            # Pressed and let go between two reads: nothing was recorded.
                            seen_presses = presses
                            self.message_queue.put(
                                ("no_speech", "Too short. Hold the button while you speak."))
                        continue
                    seen_presses = self.presses
                    state = "recording"
                    session += 1
                    speech_started = time.monotonic()
                    chunks = list(pre_roll) + [data]
                    pre_roll.clear()
                    self.preview_text = ""
                    self.preview_queue.put(("start", session, rate, b"".join(chunks)))
                    self.message_queue.put(("recording_started",))
                    continue

                chunks.append(data)
                if state == "recording":
                    if held:
                        self.preview_queue.put(("audio", session, data))
                    else:
                        state, tail_left = "tail", tail_chunks
                        self.transcribing.set()
                        self.preview_queue.put(("end", session))
                        self.message_queue.put(("transcribing",))
                elif held:  # pressed again during the short tail: keep the same recording
                    state = "recording"
                else:
                    tail_left -= 1
                    if tail_left <= 0:
                        self.job_queue.put((b"".join(chunks), rate, self.preview_text))
                        state, chunks = "idle", []
                        speech_started = None
            except Exception as exc:
                print("Audio stream error:", exc)
                self.message_queue.put(("error", "Audio stream error. Check the microphone."))
                break

        stream.stop_stream()
        stream.close()
        audio.terminate()

    def run_preview(self, preview_engine):
        """Vosk live text while the button is held. Falls behind safely on a slow Pi."""
        recognizer = None
        current = None
        parts = []
        last_sent = None
        last_partial = 0.0
        while self.running:
            item = self.preview_queue.get()
            kind, session = item[0], item[1]
            if kind == "start":
                current, parts, last_sent = session, [], None
                recognizer = preview_engine.recognizer(item[2])
                data = item[3]
                last_partial = 0.0  # show the first words straight away
            elif kind == "end":
                if session == current:
                    recognizer, current = None, None
                continue
            else:
                if session != current or recognizer is None or not self.recording.is_set():
                    continue  # released: drop the backlog so the next press starts fresh
                data = item[2]
            if recognizer.AcceptWaveform(data):
                part = json.loads(recognizer.Result()).get("text", "")
                if part:
                    parts.append(part)
            # PartialResult re-decodes the whole utterance: run it a few times a second,
            # and skip it while audio is waiting so the text catches up.
            now = time.monotonic()
            partial = ""
            if (now - last_partial >= PREVIEW_INTERVAL_SECONDS
                    and self.preview_queue.qsize() < 3 and self.recording.is_set()):
                last_partial = now
                partial = json.loads(recognizer.PartialResult()).get("partial", "")
            text = " ".join(parts + ([partial] if partial else [])).strip()
            if text and text != last_sent and session == current and self.recording.is_set():
                last_sent = text
                self.preview_text = text
                self.message_queue.put(("partial", text, match_emojis(text, fuzzy=False)))

    def transcribe_worker(self, final_engine, preview_engine):
        """Run the final engine on each finished recording."""
        while True:
            job = self.job_queue.get()
            if job is None:
                return
            data, rate, preview_text = job
            try:
                speech = stt_engines.pcm16_to_float(data, rate)
                duration = len(speech) / stt_engines.TARGET_RATE
                peak = float(np.max(np.abs(speech))) if len(speech) else 0.0
                if duration < MIN_SPEECH_SECONDS:
                    self.finish_job(("no_speech", "Too short. Hold the button while you speak."))
                    continue
                if peak < QUIET_PEAK:
                    self.finish_job(("no_speech", "Too quiet. Move closer to the microphone."))
                    continue

                text, seconds = stt_engines.timed_transcribe(final_engine, speech)
                print(f"[{FINAL_ENGINE}] {duration:.1f}s audio, {seconds:.1f}s: {text!r}"
                      f" (preview: {preview_text!r})")
                matches = match_emojis(text, fuzzy=True) if text else []
                stamp = time.strftime("%Y%m%d-%H%M%S") if SAVE_RECORDINGS else None
                # Show the result first; writing to the SD card can take a moment.
                if text:
                    self.finish_job(("transcript", text, matches, stamp))
                else:
                    self.finish_job(("no_speech", "No speech detected. Try again."))
                if SAVE_RECORDINGS:
                    self.save_recording(stamp, speech, duration, seconds, preview_text, text, matches)
            except Exception as exc:
                print("Transcription error:", exc)
                self.finish_job(("no_speech", "Transcription failed. Try again."))

    def finish_job(self, message):
        self.transcribing.clear()
        self.message_queue.put(message)

    def save_recording(self, stamp, speech, duration, seconds, preview_text, text, matches):
        os.makedirs(RECORDINGS_DIR, exist_ok=True)
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        wav_path = os.path.join(RECORDINGS_DIR, f"{stamp}.wav")
        with wave.open(wav_path, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(stt_engines.TARGET_RATE)
            wav.writeframes(stt_engines.float_to_pcm16(speech))

        new_file = not os.path.exists(LOG_PATH)
        with open(LOG_PATH, "a", newline="", encoding="utf-8") as log:
            writer = csv.writer(log)
            if new_file:
                writer.writerow(["time", "wav", "engine", "audio_s", "transcribe_s",
                                 "preview", "final", "emojis"])
            writer.writerow([
                stamp, os.path.basename(wav_path), FINAL_ENGINE, f"{duration:.2f}",
                f"{seconds:.2f}", preview_text, text, "".join(char for _, char in matches),
            ])
        if hasattr(os, "sync"):
            os.sync()  # on the SD card before the power switch can cut it

    def log_response_times(self, stamp, text, matches, text_shown, icons_shown):
        """Append this trial's response times to logs/response_times.csv (Tk thread)."""
        trial = self.trial
        pressed, released = trial.get("pressed"), trial.get("released")
        if pressed is None or released is None:
            return  # a new press already replaced this trial

        def gap(start, end):
            return f"{end - start:.3f}" if start is not None and end is not None else ""

        os.makedirs(os.path.dirname(TIMES_PATH), exist_ok=True)
        new_file = not os.path.exists(TIMES_PATH)
        with open(TIMES_PATH, "a", newline="", encoding="utf-8") as log:
            writer = csv.writer(log)
            if new_file:
                writer.writerow(["time", "engine", "text", "emojis", "button_held_s",
                                 "first_live_text_s", "first_live_icons_s",
                                 "text_after_release_s", "icons_after_release_s",
                                 "text_after_press_s", "icons_after_press_s"])
            writer.writerow([
                stamp, FINAL_ENGINE, text, "".join(char for _, char in matches),
                gap(pressed, released),
                gap(pressed, trial.get("live_text")), gap(pressed, trial.get("live_icons")),
                gap(released, text_shown), gap(released, icons_shown),
                gap(pressed, text_shown), gap(pressed, icons_shown),
            ])
        if hasattr(os, "sync"):
            # Off the Tk thread: a sync here froze the screen for a moment.
            threading.Thread(target=os.sync, daemon=True).start()


if __name__ == "__main__":
    root = tk.Tk()
    app = VisualAidApp(root)
    root.mainloop()