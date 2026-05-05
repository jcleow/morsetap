"""Tap detection backends: microphone and accelerometer."""

import json
import subprocess
import sys
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

import numpy as np

CONFIG_PATH = Path.home() / ".morsetap.json"

SAMPLE_RATE = 44100
BLOCK_SIZE = 512
COOLDOWN_MS = 120
LETTER_SILENCE_MS = 600
WORD_SILENCE_MS = 1400

# Spectral filter: ratio of low-freq energy to high-freq energy must exceed this
SPECTRAL_RATIO_THRESHOLD = 1.5


def load_config() -> dict:
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {}


def save_config(config: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(config, indent=2))


class Detector(ABC):
    """Base class for tap detectors."""

    def __init__(self, on_dot: Callable, on_dash: Callable):
        self.on_dot = on_dot
        self.on_dash = on_dash
        self._running = False

    @abstractmethod
    def start(self) -> None:
        ...

    @abstractmethod
    def stop(self) -> None:
        ...


class MicDetector(Detector):
    """Detect taps via microphone amplitude + spectral filtering."""

    def __init__(self, on_dot: Callable, on_dash: Callable):
        super().__init__(on_dot, on_dash)
        self._stream = None
        self._last_tap_time = 0.0
        self._keyboard_active_until = 0.0
        self._key_listener = None

        config = load_config()
        self.dot_threshold = config.get("dot_threshold", 0.1)
        self.dash_threshold = config.get("dash_threshold", 0.4)

    def _on_input_event(self) -> None:
        """Mark keyboard/trackpad activity for gating."""
        self._keyboard_active_until = time.time() + 0.08

    def _start_key_listener(self) -> None:
        from pynput import keyboard, mouse

        def on_key_press(key):
            self._on_input_event()

        def on_click(x, y, button, pressed):
            self._on_input_event()

        self._key_listener = keyboard.Listener(on_press=on_key_press)
        self._mouse_listener = mouse.Listener(on_click=on_click)
        self._key_listener.start()
        self._mouse_listener.start()

    def _stop_key_listener(self) -> None:
        if self._key_listener:
            self._key_listener.stop()
        if hasattr(self, "_mouse_listener") and self._mouse_listener:
            self._mouse_listener.stop()

    def _is_tap_spectral(self, block: np.ndarray) -> bool:
        """Return True if the block's spectral profile matches a chassis tap (low-freq dominant)."""
        fft = np.abs(np.fft.rfft(block))
        freqs = np.fft.rfftfreq(len(block), 1.0 / SAMPLE_RATE)

        low_mask = freqs < 500
        high_mask = freqs > 2000

        low_energy = np.sum(fft[low_mask] ** 2) if np.any(low_mask) else 0
        high_energy = np.sum(fft[high_mask] ** 2) if np.any(high_mask) else 1e-10

        return low_energy / high_energy > SPECTRAL_RATIO_THRESHOLD

    def _audio_callback(self, indata, frames, time_info, status):
        if not self._running:
            return

        now = time.time()

        # Keyboard gating
        if now < self._keyboard_active_until:
            return

        block = indata[:, 0]
        amplitude = np.max(np.abs(block))

        # Cooldown check
        elapsed_ms = (now - self._last_tap_time) * 1000
        if elapsed_ms < COOLDOWN_MS:
            return

        if amplitude > self.dot_threshold:
            # Spectral filter
            if not self._is_tap_spectral(block):
                return

            self._last_tap_time = now
            if amplitude > self.dash_threshold:
                self.on_dash()
            else:
                self.on_dot()

    def start(self) -> None:
        import sounddevice as sd

        self._running = True
        self._start_key_listener()
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            blocksize=BLOCK_SIZE,
            channels=1,
            callback=self._audio_callback,
        )
        self._stream.start()

    def stop(self) -> None:
        self._running = False
        if self._stream:
            self._stream.stop()
            self._stream.close()
        self._stop_key_listener()


class AccelerometerDetector(Detector):
    """Detect taps via macOS accelerometer using the `spank` binary."""

    def __init__(self, on_dot: Callable, on_dash: Callable):
        super().__init__(on_dot, on_dash)
        self._process = None
        self._thread = None
        self._last_tap_time = 0.0

        config = load_config()
        self.dot_threshold = config.get("dot_threshold", 0.1)
        self.dash_threshold = config.get("dash_threshold", 0.4)

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._process = subprocess.Popen(
                ["spank", "--stream"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except FileNotFoundError:
            print(
                "Error: `spank` binary not found. Install from https://github.com/taigrr/spank",
                file=sys.stderr,
            )
            self._running = False
            return

        while self._running and self._process.poll() is None:
            line = self._process.stdout.readline().strip()
            if not line:
                continue
            try:
                magnitude = float(line)
            except ValueError:
                continue

            now = time.time()
            elapsed_ms = (now - self._last_tap_time) * 1000
            if elapsed_ms < COOLDOWN_MS:
                continue

            if magnitude > self.dot_threshold:
                self._last_tap_time = now
                if magnitude > self.dash_threshold:
                    self.on_dash()
                else:
                    self.on_dot()

    def stop(self) -> None:
        self._running = False
        if self._process:
            self._process.terminate()


def calibrate() -> dict:
    """Run calibration: user taps 3 soft then 3 hard. Returns config dict."""
    import sounddevice as sd

    print("=== Morsetap Calibration ===", file=sys.stderr)
    print("Tap the chassis 3 times SOFTLY (for dots)...", file=sys.stderr)

    amplitudes: list[float] = []
    phase_count = [0]
    phase = ["soft"]
    done = threading.Event()

    last_tap = [0.0]

    def callback(indata, frames, time_info, status):
        now = time.time()
        if (now - last_tap[0]) * 1000 < COOLDOWN_MS:
            return
        block = indata[:, 0]
        amp = float(np.max(np.abs(block)))
        if amp > 0.02:  # above noise floor
            last_tap[0] = now
            amplitudes.append(amp)
            phase_count[0] += 1
            print(f"  tap {phase_count[0]}/3 ({phase[0]}): amplitude={amp:.4f}", file=sys.stderr)
            if phase_count[0] == 3 and phase[0] == "soft":
                phase[0] = "hard"
                phase_count[0] = 0
                print("\nNow tap 3 times HARD (for dashes)...", file=sys.stderr)
            elif phase_count[0] == 3 and phase[0] == "hard":
                done.set()

    stream = sd.InputStream(
        samplerate=SAMPLE_RATE,
        blocksize=BLOCK_SIZE,
        channels=1,
        callback=callback,
    )
    stream.start()
    done.wait()
    stream.stop()
    stream.close()

    # Cluster: first 3 are soft, last 3 are hard
    soft_amps = amplitudes[:3]
    hard_amps = amplitudes[3:6]

    soft_mean = np.mean(soft_amps)
    hard_mean = np.mean(hard_amps)

    # dot_threshold: just above noise, below soft taps
    dot_threshold = max(0.02, soft_mean * 0.6)
    # dash_threshold: midpoint between soft and hard means
    dash_threshold = (soft_mean + hard_mean) / 2.0

    config = {
        "dot_threshold": round(float(dot_threshold), 4),
        "dash_threshold": round(float(dash_threshold), 4),
        "soft_mean": round(float(soft_mean), 4),
        "hard_mean": round(float(hard_mean), 4),
    }

    save_config(config)
    print(f"\nCalibration saved to {CONFIG_PATH}", file=sys.stderr)
    print(f"  DOT threshold: {config['dot_threshold']}", file=sys.stderr)
    print(f"  DASH threshold: {config['dash_threshold']}", file=sys.stderr)

    return config
