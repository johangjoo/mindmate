from __future__ import annotations

import sounddevice as sd


def main() -> None:
    devices = sd.query_devices()
    default_input, default_output = sd.default.device

    print(f"[default input] {default_input}")
    print(f"[default output] {default_output}")
    print("")

    for index, device in enumerate(devices):
        name = str(device["name"])
        max_input_channels = int(device["max_input_channels"])
        max_output_channels = int(device["max_output_channels"])
        default_samplerate = int(float(device["default_samplerate"]))
        print(
            f"[{index}] {name} | "
            f"in={max_input_channels} | "
            f"out={max_output_channels} | "
            f"default_rate={default_samplerate}"
        )


if __name__ == "__main__":
    main()
