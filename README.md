# morsetap

A CLI tool for inputting Morse code by physically tapping your laptop chassis, decoding it to text, and sending it over the network.

## Install

```bash
cd morsetap
pip install -r requirements.txt
```

On macOS, you may need to grant microphone access to your terminal app.

### Optional: Accelerometer backend (macOS Apple Silicon)

Install the [spank](https://github.com/taigrr/spank) binary for much more reliable tap detection via the built-in accelerometer:

```bash
brew install taigrr/tap/spank
```

Then pass `--accelerometer` to any command.

## Usage

### Calibrate (required on first run)

```bash
python cli.py calibrate
```

Prompts you to tap 3 soft (dots) and 3 hard (dashes). Saves thresholds to `~/.morsetap.json`.

### Send a message

```bash
python cli.py send 192.168.1.50 9000
```

Tap morse on your chassis. Dots and dashes appear on stderr as you tap. Press Enter to send the decoded message over TCP.

### Receive messages

```bash
python cli.py receive 9000
```

Listens on the given port. Prints each incoming message with a timestamp.

### Bidirectional chat

```bash
python cli.py chat 192.168.1.50 9000
```

Tap to compose, Enter to send. Incoming messages print inline. Both peers should run `chat` pointed at each other.

### Using the accelerometer

```bash
python cli.py --accelerometer send 192.168.1.50 9000
```

## Why typing breaks naive versions

A naive amplitude-based tap detector fires on every keystroke because key presses also produce sharp impulses through the chassis. morsetap uses two countermeasures:

1. **Keyboard gating**: A `pynput` listener tracks all key and trackpad events globally. Any tap detected within 80ms of a keyboard/mouse event is suppressed.

2. **Spectral filter**: Each audio block is FFT'd. A tap only counts if low-frequency energy (<500 Hz) dominates high-frequency energy (>2 kHz). Keyboard clicks are bright/clicky with lots of high-frequency content, while chassis taps are dull thuds concentrated in the low end.

Together, these filters eliminate virtually all false positives from normal laptop use.

## Morse reference

- Dot: soft tap
- Dash: hard tap
- Letter boundary: 600ms silence
- Word boundary: 1400ms silence
