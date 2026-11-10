"""List the microphones PyAudio can open, to choose ``MIC_DEVICE`` in main.py.

Usage:
    python scripts/list_mics.py          # all inputs; * marks the default
    python scripts/list_mics.py USB      # which input MIC_DEVICE = "USB" would pick
"""

import sys

import pyaudio


def input_devices(audio):
    for index in range(audio.get_device_count()):
        info = audio.get_device_info_by_index(index)
        if info["maxInputChannels"] > 0:
            yield index, info


def main():
    wanted = sys.argv[1] if len(sys.argv) > 1 else None
    audio = pyaudio.PyAudio()
    try:
        try:
            default_index = audio.get_default_input_device_info()["index"]
        except OSError:
            default_index = None
        devices = list(input_devices(audio))
        if not devices:
            raise SystemExit("No input devices found. Is the USB microphone plugged in?")
        for index, info in devices:
            marker = "*" if index == default_index else " "
            host = audio.get_host_api_info_by_index(info["hostApi"])["name"]
            print(f"{marker} {index:2}  {info['name']}  ({host}, {info['maxInputChannels']} ch, "
                  f"{int(info['defaultSampleRate'])} Hz)")
        if wanted is not None:
            # Same rule as main.open_microphone: first input whose name contains it.
            match = next((info["name"] for _, info in devices
                          if wanted.lower() in info["name"].lower()), None)
            if match:
                print(f'\nMIC_DEVICE = "{wanted}" picks: {match}')
            else:
                print(f'\nMIC_DEVICE = "{wanted}" matches nothing; main.py would use the default input')
    finally:
        audio.terminate()


if __name__ == "__main__":
    main()
