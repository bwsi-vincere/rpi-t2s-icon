"""Run several speech engines over the same recordings and compare them.

Usage:
    python scripts/compare_engines.py                       # all recordings/*.wav
    python scripts/compare_engines.py clip1.wav clip2.wav
    python scripts/compare_engines.py --engines vosk whisper-base whisper-small

To score accuracy, put what was really said in a text file next to the
recording with the same name (``recordings/20261026-141000.txt``). The
script then prints the word error rate (WER) per engine; lower is better.
"""

import argparse
import glob
import os
import re
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import stt_engines  # noqa: E402
from emoji_lookup import match_emojis  # noqa: E402

DEFAULT_ENGINES = ["vosk", "whisper-base", "whisper-small"]


def load_wav(path):
    with wave.open(path, "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError(f"{path}: only 16-bit PCM WAV is supported")
        channels, rate = wav.getnchannels(), wav.getframerate()
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1).astype(np.int16)
    return stt_engines.pcm16_to_float(data.tobytes(), rate)


def words(text):
    return re.findall(r"[a-z0-9']+", text.lower())


def word_error_rate(reference, hypothesis):
    ref, hyp = words(reference), words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    row = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, start=1):
        prev, row[0] = row[0], i
        for j, hyp_word in enumerate(hyp, start=1):
            cur = row[j]
            row[j] = min(row[j] + 1, row[j - 1] + 1, prev + (ref_word != hyp_word))
            prev = cur
    return row[-1] / len(ref)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", help="WAV files (default: recordings/*.wav)")
    parser.add_argument("--engines", nargs="+", default=DEFAULT_ENGINES,
                        choices=list(stt_engines.ENGINES))
    args = parser.parse_args()

    files = args.files or sorted(glob.glob(os.path.join(stt_engines.BASE_DIR, "recordings", "*.wav")))
    if not files:
        raise SystemExit("No recordings found. Use the app with SAVE_RECORDINGS = True first.")

    clips = []
    for path in files:
        reference_path = os.path.splitext(path)[0] + ".txt"
        reference = None
        if os.path.exists(reference_path):
            with open(reference_path, encoding="utf-8") as handle:
                reference = handle.read().strip()
        clips.append((path, load_wav(path), reference))

    totals = {}
    for name in args.engines:
        print(f"\nLoading {name}...")
        engine = stt_engines.load_engine(name)
        errors, ref_words, seconds_total, audio_total = 0.0, 0, 0.0, 0.0
        for path, audio, reference in clips:
            text, seconds = stt_engines.timed_transcribe(engine, audio)
            duration = len(audio) / stt_engines.TARGET_RATE
            seconds_total += seconds
            audio_total += duration
            emojis = "".join(char for _, char in match_emojis(text))
            line = f"  {os.path.basename(path)}  {seconds:5.1f}s  {text!r}  {emojis}"
            if reference is not None:
                wer = word_error_rate(reference, text)
                errors += wer * len(words(reference))
                ref_words += len(words(reference))
                line += f"  WER {wer:.0%}"
            print(line)
        totals[name] = (
            errors / ref_words if ref_words else None,
            seconds_total / audio_total if audio_total else 0.0,
        )
        del engine

    print("\nSummary (WER lower is better; speed is seconds of compute per second of audio)")
    for name, (wer, speed) in totals.items():
        wer_text = f"{wer:.1%}" if wer is not None else "n/a (no .txt references)"
        print(f"  {name:14}  WER {wer_text:>24}  speed {speed:.2f}x")


if __name__ == "__main__":
    main()
