"""Speech-to-text engines with a common interface.

Each engine takes 16 kHz mono float32 audio (numpy array, -1..1) and returns
the recognized text. ``main.py`` uses one engine for the final transcript;
``scripts/compare_engines.py`` runs several over the same recordings.
"""

import json
import os
import time

import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TARGET_RATE = 16000
VOSK_MODEL_PATH = os.path.join(BASE_DIR, "model")
WHISPER_DIR = os.path.join(BASE_DIR, "models", "whisper")

# name -> (kind, model id)
ENGINES = {
    "vosk": ("vosk", VOSK_MODEL_PATH),
    "whisper-tiny": ("whisper", "tiny.en"),
    "whisper-base": ("whisper", "base.en"),
    "whisper-small": ("whisper", "small.en"),
}


def resample(audio, rate):
    """Linear resample to 16 kHz. Good enough for speech recognition."""
    if rate == TARGET_RATE or len(audio) == 0:
        return audio
    duration = len(audio) / rate
    target_len = int(round(duration * TARGET_RATE))
    src_x = np.linspace(0.0, duration, num=len(audio), endpoint=False)
    dst_x = np.linspace(0.0, duration, num=target_len, endpoint=False)
    return np.interp(dst_x, src_x, audio).astype(np.float32)


def pcm16_to_float(data, rate):
    audio = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    return resample(audio, rate)


def float_to_pcm16(audio):
    return (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def normalize(audio, target_peak=0.9, max_gain=20.0):
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if peak <= 0.0:
        return audio
    gain = min(target_peak / peak, max_gain)
    return (audio * gain).astype(np.float32) if gain > 1.0 else audio


class VoskEngine:
    def __init__(self, model_path=VOSK_MODEL_PATH):
        from vosk import Model, SetLogLevel
        SetLogLevel(-1)
        self.model = Model(model_path)

    def recognizer(self, rate=TARGET_RATE):
        from vosk import KaldiRecognizer
        return KaldiRecognizer(self.model, rate)

    def transcribe(self, audio):
        recognizer = self.recognizer()
        data = float_to_pcm16(audio)
        step = TARGET_RATE // 4 * 2  # 250 ms of 16-bit samples
        parts = []
        for start in range(0, len(data), step):
            if recognizer.AcceptWaveform(data[start:start + step]):
                parts.append(json.loads(recognizer.Result()).get("text", ""))
        parts.append(json.loads(recognizer.FinalResult()).get("text", ""))
        return " ".join(p for p in parts if p).strip()


class WhisperEngine:
    """Whisper through faster-whisper.

    The defaults keep every part of the utterance, like the Vosk preview:
    silence is not cut out, unsure segments are kept, and timestamps are on so
    Whisper keeps going after the first sentence. A recording with no detected
    speech returns "" instead of an invented sentence. ``vad_filter=True`` and
    ``drop_unsure=True`` are stricter but drop real words; ``keep_context=True``
    makes Whisper repeat phrases ("water water").
    """

    def __init__(self, model_id, prompt=None, beam_size=5, cpu_threads=4,
                 vad_filter=False, drop_unsure=False, keep_context=False):
        from faster_whisper import WhisperModel
        os.makedirs(WHISPER_DIR, exist_ok=True)
        self.model = WhisperModel(
            model_id, device="cpu", compute_type="int8",
            cpu_threads=cpu_threads, download_root=WHISPER_DIR,
        )
        self.prompt = prompt
        self.beam_size = beam_size
        self.vad_filter = vad_filter
        self.drop_unsure = drop_unsure
        self.keep_context = keep_context

    @staticmethod
    def has_speech(audio):
        """True if the voice detector finds any speech in the recording.

        Used only as a yes/no gate: Whisper invents sentences for near-silent
        recordings, but the whole recording is still transcribed when there is
        speech, because the detector's boundaries clip real words.
        """
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        return bool(get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=500)))

    def transcribe(self, audio):
        audio = normalize(audio)
        if not self.has_speech(audio):
            return ""
        options = {}
        if self.vad_filter:
            options["vad_parameters"] = {"min_silence_duration_ms": 500}
        segments, _info = self.model.transcribe(
            audio,
            language="en",
            beam_size=self.beam_size,
            vad_filter=self.vad_filter,
            condition_on_previous_text=self.keep_context,
            without_timestamps=False,  # text-only decoding often stops after one sentence
            initial_prompt=self.prompt,
            **options,
        )
        texts = []
        for segment in segments:
            # Whisper invents text ("Thank you.") on near-silent audio.
            if self.drop_unsure and segment.no_speech_prob > 0.6 and segment.avg_logprob < -1.0:
                continue
            texts.append(segment.text.strip())
        return " ".join(t for t in texts if t).strip()


def load_engine(name, **kwargs):
    if name not in ENGINES:
        raise ValueError(f"Unknown engine {name!r}. Choose from: {', '.join(ENGINES)}")
    kind, model_id = ENGINES[name]
    if kind == "vosk":
        return VoskEngine(model_id)
    return WhisperEngine(model_id, **kwargs)


def timed_transcribe(engine, audio):
    start = time.perf_counter()
    text = engine.transcribe(audio)
    return text, time.perf_counter() - start
