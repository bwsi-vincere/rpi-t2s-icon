"""Push-to-talk speech-to-emoji visual aid for the Raspberry Pi 4.3-inch HDMI display.

Hold the GPIO button (or the on-screen button) and speak. Vosk shows a live
preview while the button is held; on release the whole recording is
transcribed by the final engine (Whisper by default) and every recognized
word or phrase that maps to an emoji is shown in an ordered strip.
"""

import collections
import csv
import json
import os
import queue
import subprocess
import threading
import time
import tkinter as tk
import warnings
import wave

import numpy as np
import pyaudio

import emoji_render
import stt_engines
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


# --- CONFIGURATION ---
FINAL_ENGINE = "whisper-base"  # vosk | whisper-tiny | whisper-base | whisper-small
LIVE_PREVIEW = True       # Vosk text while the button is held (needs model/)
WHISPER_PROMPT = None     # e.g. "toilet, medicine, hungry" to bias vocabulary
MIC_DEVICE = None         # None = default input, or part of the device name
CHUNK_SECONDS = 0.125
PRE_ROLL_SECONDS = 0.5    # audio kept from just before the press
TAIL_SECONDS = 0.4        # audio kept after the release
MIN_SPEECH_SECONDS = 0.3
QUIET_PEAK = 0.01         # below this the recording is treated as too quiet
SAVE_RECORDINGS = True    # recordings/*.wav, logs/transcripts.csv and logs/response_times.csv
BUTTON_PIN = 17           # BCM GPIO 17 (physical pin 11); wire it as BUTTON_WIRING says
BUTTON_WIRING = "external-pull-up"  # external-pull-up | external-pull-down | internal-pull-up
LED_PIN = 27              # BCM GPIO 27 (pin 13) -> 220 ohm -> LED -> GND (pin 14); None = no LED
SHUTDOWN_HOLD_SECONDS = 10  # hold the GPIO button this long to power off safely; None = never
FULLSCREEN = running_on_pi()  # fills the 4.3" HDMI LCD on the Pi; windowed on a PC
WINDOW_SIZE = "800x480"   # 4.3" HDMI LCD resolution; change for other panels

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

BG = "#2E3440"
FG = "#ECEFF4"
ACCENT = "#88C0D0"
MUTED = "#4C566A"

IDLE_EMOJI = "\U0001F3A4"  # microphone
IDLE_TEXT = "Hold the button and speak"


class VisualAidApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Speech to Emoji")
        self.root.geometry(WINDOW_SIZE)
        self.root.configure(bg=BG)
        if FULLSCREEN:
            self.root.attributes("-fullscreen", True)
        self.root.bind("<Escape>", lambda _e: self.root.attributes("-fullscreen", False))
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.message_queue = queue.Queue()
        self.job_queue = queue.Queue()
        self.running = True
        self.ready = False
        self.recording = threading.Event()
        self.transcribing = threading.Event()
        self.trial = {}  # perf_counter times of the current press, release and screen updates

        # --- UI ---
        self.status_label = tk.Label(
            root, text="Loading speech engine...", font=("Arial", 14),
            fg=ACCENT, bg=BG,
        )
        self.status_label.pack(pady=(10, 0))

        self.text_label = tk.Label(
            root, text="", font=("Arial", 24, "bold"), fg=FG, bg=BG,
            wraplength=760, justify="center", height=3,
        )
        self.text_label.pack(pady=(6, 4), fill="x")

        self.strip = tk.Frame(root, bg=BG)
        self.strip.pack(expand=True)

        self.speak_button = tk.Button(
            root, text="Hold to speak", font=("Arial", 18, "bold"),
            fg=FG, bg=MUTED, activebackground=ACCENT, relief="flat",
            padx=30, pady=8, state=tk.DISABLED,
        )
        self.speak_button.pack(pady=(4, 14))
        # Press-and-hold behaviour, mirroring the GPIO button.
        self.speak_button.bind("<ButtonPress-1>", lambda _e: self.start_recording())
        self.speak_button.bind("<ButtonRelease-1>", lambda _e: self.stop_recording())

        if not emoji_render.assets_available():
            print("Emoji SVGs not found. Run: python scripts/fetch_openmoji.py")
        self.show_idle()

        # --- Hardware button and status LED (optional) ---
        self.gpio_button = None
        if GpioButton is not None:
            try:
                self.gpio_button = GpioButton(
                    BUTTON_PIN, bounce_time=0.05, **BUTTON_WIRING_OPTIONS[BUTTON_WIRING],
                )
                # These callbacks run on a gpiozero thread: they only touch
                # the Event and the queue, never Tk widgets.
                self.gpio_button.when_pressed = self.start_recording
                self.gpio_button.when_released = self.stop_recording
                if SHUTDOWN_HOLD_SECONDS:
                    self.gpio_button.hold_time = SHUTDOWN_HOLD_SECONDS
                    self.gpio_button.when_held = self.request_shutdown
                print(f"GPIO button ready on BCM {BUTTON_PIN} ({BUTTON_WIRING})")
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

        # --- Speech thread ---
        self.stt_thread = threading.Thread(target=self.recognize_speech, daemon=True)
        self.stt_thread.start()
        self.root.after(50, self.process_queue)

    # ------------------------------------------------------------------ control
    def start_recording(self):
        """Begin capturing speech. Safe to call from any thread."""
        if self.ready and not self.recording.is_set() and not self.transcribing.is_set():
            self.trial = {"pressed": time.perf_counter()}
            self.recording.set()

    def stop_recording(self):
        """Finish capturing speech. Safe to call from any thread."""
        if self.recording.is_set():
            self.trial["released"] = time.perf_counter()
            self.recording.clear()
            self.message_queue.put(("status", "Processing..."))

    def on_close(self):
        self.running = False
        self.recording.clear()
        self.job_queue.put(None)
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
        """Long press on the GPIO button. Runs on a gpiozero thread."""
        self.message_queue.put(("shutdown",))

    def shutdown(self):
        """Power the Pi off cleanly so the slide switch never cuts a running system."""
        self.running = False
        self.ready = False
        self.recording.clear()
        self.set_led("off")
        self.status_label.config(text="Shutting down. Switch off when the screen goes dark.")
        self.speak_button.config(state=tk.DISABLED)
        self.root.update_idletasks()
        for command in (["systemctl", "poweroff"], ["sudo", "-n", "shutdown", "-h", "now"]):
            try:
                if subprocess.run(command, timeout=15).returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"{' '.join(command)} failed: {exc}")
        self.status_label.config(text="Shutdown failed. Close the app and use the desktop menu.")

    # ---------------------------------------------------------------------- UI
    def process_queue(self):
        """Drain messages from the speech thread and update the UI."""
        try:
            while True:
                message = self.message_queue.get_nowait()
                kind = message[0]
                if kind == "ready":
                    self.ready = True
                    self.status_label.config(text=message[1])
                    self.speak_button.config(state=tk.NORMAL, bg=MUTED, text="Hold to speak")
                    self.set_led("off")
                elif kind == "recording_started":
                    self.status_label.config(text="Listening...")
                    self.text_label.config(text="")
                    self.clear_strip()
                    self.speak_button.config(bg=ACCENT, text="Release when done")
                    self.set_led("on")
                elif kind == "partial":
                    text_shown, icons_shown = self.update_ui(message[1], message[2])
                    self.trial.setdefault("live_text", text_shown)
                    if icons_shown is not None:
                        self.trial.setdefault("live_icons", icons_shown)
                elif kind == "transcript":
                    text_shown, icons_shown = self.update_ui(message[1], message[2])
                    self.status_label.config(text="Hold the button to speak again")
                    self.speak_button.config(bg=MUTED, text="Hold to speak")
                    self.set_led("off")
                    if message[3] is not None:
                        self.log_response_times(message[3], message[1], message[2],
                                                text_shown, icons_shown)
                elif kind == "transcribing":
                    self.status_label.config(text="Transcribing...")
                    self.speak_button.config(bg=MUTED, text="Please wait")
                    self.set_led("blink")
                elif kind == "no_speech":
                    self.show_idle(message[1] if len(message) > 1 else "No speech detected. Try again.")
                    self.speak_button.config(bg=MUTED, text="Hold to speak")
                    self.set_led("off")
                elif kind == "status":
                    self.status_label.config(text=message[1])
                elif kind == "error":
                    self.ready = False
                    self.status_label.config(text=message[1])
                    self.speak_button.config(state=tk.DISABLED)
                    self.set_led("blink")
                elif kind == "shutdown":
                    self.shutdown()
                    return
        except queue.Empty:
            pass
        if self.running:
            self.root.after(50, self.process_queue)

    def show_idle(self, status=IDLE_TEXT):
        self.status_label.config(text=status)
        self.text_label.config(text="")
        self.clear_strip()
        image = emoji_render.get_emoji_image(IDLE_EMOJI, 150, master=self.root)
        if image is not None:
            label = tk.Label(self.strip, image=image, bg=BG)
            label.image = image
        else:
            label = tk.Label(self.strip, text="MIC", font=("Arial", 40, "bold"), fg=MUTED, bg=BG)
        label.grid(row=0, column=0)

    def clear_strip(self):
        for child in self.strip.winfo_children():
            child.destroy()

    def update_ui(self, text, matches):
        """Show the transcript, then rebuild the emoji strip; return when each was drawn."""
        self.text_label.config(text=text[:1].upper() + text[1:])
        self.root.update_idletasks()
        text_shown = time.perf_counter()
        self.clear_strip()
        if not matches:
            return text_shown, None

        # 7 x 96 px fits two rows; fall back to 64 px / three rows when busy.
        if len(matches) <= 14:
            size, per_row, max_rows = 96, 7, 2
        else:
            size, per_row, max_rows = 64, 11, 3
        matches = matches[-(per_row * max_rows):]  # keep the most recent

        for index, (phrase, char) in enumerate(matches):
            row, col = divmod(index, per_row)
            image = emoji_render.get_emoji_image(char, size, master=self.root)
            if image is not None:
                label = tk.Label(self.strip, image=image, bg=BG)
                label.image = image
            else:  # no SVG for this emoji: show the word instead
                label = tk.Label(
                    self.strip, text=phrase, font=("Arial", 14), fg=ACCENT, bg=BG,
                    width=max(6, size // 10), wraplength=size,
                )
            label.grid(row=row, column=col, padx=4, pady=4)
        self.root.update_idletasks()
        return text_shown, time.perf_counter()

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
        return preview, stt_engines.load_engine(FINAL_ENGINE, prompt=WHISPER_PROMPT)

    def open_microphone(self, audio):
        """Open the input at 16 kHz if possible, else at the device's own rate."""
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

        for rate in (stt_engines.TARGET_RATE, int(info["defaultSampleRate"])):
            frames = int(rate * CHUNK_SECONDS)
            try:
                stream = audio.open(
                    format=pyaudio.paInt16, channels=1, rate=rate, input=True,
                    input_device_index=device_index, frames_per_buffer=frames,
                )
                return stream, rate, frames
            except Exception as exc:
                print(f"Could not open microphone at {rate} Hz: {exc}")
        raise RuntimeError("no usable sample rate")

    def recognize_speech(self):
        """Background loop: microphone -> preview + recording buffer -> worker."""
        try:
            preview_engine, final_engine = self.load_engines()
        except Exception as exc:
            print("Speech engine error:", exc)
            self.message_queue.put(("error", f"Could not load {FINAL_ENGINE}. See terminal."))
            return

        audio = pyaudio.PyAudio()
        try:
            stream, rate, frames = self.open_microphone(audio)
        except Exception as exc:
            print("Microphone error:", exc)
            audio.terminate()
            self.message_queue.put(("error", "Microphone error. Check the USB mic."))
            return

        worker = threading.Thread(
            target=self.transcribe_worker, args=(final_engine, preview_engine), daemon=True,
        )
        worker.start()
        self.message_queue.put(("ready", IDLE_TEXT))

        pre_roll = collections.deque(maxlen=max(1, round(PRE_ROLL_SECONDS / CHUNK_SECONDS)))
        tail_chunks = max(1, round(TAIL_SECONDS / CHUNK_SECONDS))
        state = "idle"
        tail_left = 0
        chunks = []
        recognizer = None
        preview_parts = []
        last_sent = None

        while self.running:
            try:
                data = stream.read(frames, exception_on_overflow=False)
                held = self.recording.is_set()

                if state == "idle":
                    if not held:
                        pre_roll.append(data)
                        continue
                    state = "recording"
                    chunks = list(pre_roll) + [data]
                    pre_roll.clear()
                    preview_parts = []
                    last_sent = None
                    recognizer = preview_engine.recognizer(rate) if preview_engine else None
                    self.message_queue.put(("recording_started",))
                    feed = chunks
                else:
                    chunks.append(data)
                    feed = [data]
                    if state == "recording" and not held:
                        state, tail_left = "tail", tail_chunks
                    elif state == "tail" and held:
                        state = "recording"
                    elif state == "tail":
                        tail_left -= 1
                        if tail_left <= 0:
                            if recognizer is not None:
                                final = json.loads(recognizer.FinalResult()).get("text", "")
                                preview_parts.append(final)
                            preview_text = " ".join(p for p in preview_parts if p).strip()
                            self.transcribing.set()
                            self.message_queue.put(("transcribing",))
                            self.job_queue.put((b"".join(chunks), rate, preview_text))
                            state, chunks, recognizer = "idle", [], None
                            continue

                if recognizer is None:
                    continue
                partial = ""
                for piece in feed:
                    if recognizer.AcceptWaveform(piece):
                        part = json.loads(recognizer.Result()).get("text", "")
                        if part:
                            preview_parts.append(part)
                        partial = ""
                    else:
                        partial = json.loads(recognizer.PartialResult()).get("partial", "")
                text = " ".join(preview_parts + ([partial] if partial else [])).strip()
                if text and text != last_sent and state == "recording":
                    last_sent = text
                    self.message_queue.put(("partial", text, match_emojis(text, fuzzy=False)))
            except Exception as exc:
                print("Audio stream error:", exc)
                self.message_queue.put(("error", "Audio stream error. Check the microphone."))
                break

        stream.stop_stream()
        stream.close()
        audio.terminate()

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
                stamp = None
                if SAVE_RECORDINGS:
                    stamp = self.save_recording(speech, duration, seconds, preview_text, text, matches)
                if text:
                    self.finish_job(("transcript", text, matches, stamp))
                else:
                    self.finish_job(("no_speech", "No speech detected. Try again."))
            except Exception as exc:
                print("Transcription error:", exc)
                self.finish_job(("no_speech", "Transcription failed. Try again."))

    def finish_job(self, message):
        self.transcribing.clear()
        self.message_queue.put(message)

    def save_recording(self, speech, duration, seconds, preview_text, text, matches):
        os.makedirs(RECORDINGS_DIR, exist_ok=True)
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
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
        return stamp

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
            os.sync()


if __name__ == "__main__":
    root = tk.Tk()
    app = VisualAidApp(root)
    root.mainloop()