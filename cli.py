"""CLI entry point for morsetap."""

import argparse
import sys
import threading
import time

from detector import (
    AccelerometerDetector,
    MicDetector,
    calibrate,
    load_config,
    LETTER_SILENCE_MS,
    WORD_SILENCE_MS,
)
from morse import decode_symbol
from network import receive_loop, send_message, start_receiver_thread


class TapSession:
    """Manages tap detection, decoding, and live feedback."""

    def __init__(self, use_accelerometer: bool = False):
        self.symbol_buffer: list[str] = []  # current dots/dashes
        self.message: str = ""
        self.last_tap_time: float = 0.0
        self._lock = threading.Lock()
        self._timer_thread: threading.Thread | None = None
        self._running = True

        if use_accelerometer:
            self.detector = AccelerometerDetector(self._on_dot, self._on_dash)
        else:
            self.detector = MicDetector(self._on_dot, self._on_dash)

    def _on_dot(self) -> None:
        with self._lock:
            self.symbol_buffer.append(".")
            self.last_tap_time = time.time()
        sys.stderr.write(".")
        sys.stderr.flush()

    def _on_dash(self) -> None:
        with self._lock:
            self.symbol_buffer.append("-")
            self.last_tap_time = time.time()
        sys.stderr.write("-")
        sys.stderr.flush()

    def _flush_letter(self) -> None:
        with self._lock:
            if self.symbol_buffer:
                symbol_str = "".join(self.symbol_buffer)
                letter = decode_symbol(symbol_str)
                self.message += letter
                self.symbol_buffer.clear()
                sys.stderr.write(f" [{letter}]")
                sys.stderr.flush()

    def _silence_monitor(self) -> None:
        """Background thread that watches for silence gaps to flush symbols."""
        last_word_break = 0.0
        while self._running:
            time.sleep(0.05)
            with self._lock:
                if not self.last_tap_time:
                    continue
                elapsed = (time.time() - self.last_tap_time) * 1000

            if elapsed > WORD_SILENCE_MS and self.last_tap_time > last_word_break:
                self._flush_letter()
                with self._lock:
                    if not self.message.endswith(" "):
                        self.message += " "
                last_word_break = self.last_tap_time
                sys.stderr.write(" ")
                sys.stderr.flush()
            elif elapsed > LETTER_SILENCE_MS:
                self._flush_letter()

    def start(self) -> None:
        config = load_config()
        if not config:
            print("No calibration found. Run `morsetap calibrate` first.", file=sys.stderr)
            sys.exit(1)

        self.detector.start()
        self._timer_thread = threading.Thread(target=self._silence_monitor, daemon=True)
        self._timer_thread.start()

    def stop(self) -> str:
        self._running = False
        self._flush_letter()
        self.detector.stop()
        return self.message.strip()


def cmd_calibrate(args: argparse.Namespace) -> None:
    calibrate()


def cmd_send(args: argparse.Namespace) -> None:
    session = TapSession(use_accelerometer=args.accelerometer)
    session.start()

    print("Tapping detected as morse. Press Enter to send, Ctrl-C to cancel.", file=sys.stderr)
    print(f"Target: {args.host}:{args.port}", file=sys.stderr)
    sys.stderr.write("\n> ")
    sys.stderr.flush()

    try:
        input()  # Block until Enter
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        session.stop()
        return

    message = session.stop()
    if message:
        print(f"\nSending: {message}", file=sys.stderr)
        try:
            send_message(args.host, args.port, message)
            print("Sent.", file=sys.stderr)
        except ConnectionRefusedError:
            print(f"Error: could not connect to {args.host}:{args.port}", file=sys.stderr)
            sys.exit(1)
    else:
        print("\nNo message to send.", file=sys.stderr)


def cmd_receive(args: argparse.Namespace) -> None:
    try:
        receive_loop(args.port)
    except KeyboardInterrupt:
        print("\nShutting down.", file=sys.stderr)


def cmd_chat(args: argparse.Namespace) -> None:
    session = TapSession(use_accelerometer=args.accelerometer)
    session.start()

    def on_incoming(msg: str) -> None:
        sys.stderr.write(f"\n  << {msg}\n> ")
        sys.stderr.flush()

    start_receiver_thread(args.port, on_incoming)

    print(f"Chat mode. Listening on port {args.port}, sending to {args.host}:{args.port}.", file=sys.stderr)
    print("Tap to compose. Press Enter to send each message. Ctrl-C to quit.", file=sys.stderr)
    sys.stderr.write("\n> ")
    sys.stderr.flush()

    try:
        while True:
            input()
            message = session.stop()
            if message:
                try:
                    send_message(args.host, args.port, message)
                    sys.stderr.write(f"  >> {message}\n> ")
                    sys.stderr.flush()
                except ConnectionRefusedError:
                    sys.stderr.write(f"  [connection refused]\n> ")
                    sys.stderr.flush()

            # Reset session for next message
            session = TapSession(use_accelerometer=args.accelerometer)
            session.start()
    except KeyboardInterrupt:
        session.stop()
        print("\nBye.", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="morsetap",
        description="Morse code via chassis taps — encode, decode, and send over the network.",
    )
    parser.add_argument(
        "--accelerometer",
        action="store_true",
        help="Use macOS accelerometer (spank binary) instead of microphone",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("calibrate", help="Calibrate tap thresholds")

    send_p = subparsers.add_parser("send", help="Tap morse and send over TCP")
    send_p.add_argument("host", help="Receiver hostname/IP")
    send_p.add_argument("port", type=int, help="Receiver port")

    recv_p = subparsers.add_parser("receive", help="Listen for incoming messages")
    recv_p.add_argument("port", type=int, help="Port to listen on")

    chat_p = subparsers.add_parser("chat", help="Bidirectional tap chat")
    chat_p.add_argument("host", help="Peer hostname/IP")
    chat_p.add_argument("port", type=int, help="Port for send/receive")

    args = parser.parse_args()

    commands = {
        "calibrate": cmd_calibrate,
        "send": cmd_send,
        "receive": cmd_receive,
        "chat": cmd_chat,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
