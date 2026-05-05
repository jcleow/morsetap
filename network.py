"""TCP networking for sending/receiving morse messages."""

import socket
import sys
import threading
import time
from typing import Callable


def send_message(host: str, port: int, message: str) -> None:
    """Connect to a receiver and send a message."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.connect((host, port))
        sock.sendall(message.encode("utf-8"))


def receive_loop(port: int, on_message: Callable[[str, str], None] | None = None) -> None:
    """Listen for TCP connections and print received messages. Blocks forever."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", port))
    server.listen(5)
    print(f"Listening on port {port}...", file=sys.stderr)

    try:
        while True:
            conn, addr = server.accept()
            threading.Thread(
                target=_handle_connection, args=(conn, addr, on_message), daemon=True
            ).start()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()


def _handle_connection(
    conn: socket.socket, addr: tuple, on_message: Callable[[str, str], None] | None
) -> None:
    with conn:
        data = conn.recv(4096)
        if data:
            message = data.decode("utf-8", errors="replace")
            timestamp = time.strftime("%H:%M:%S")
            if on_message:
                on_message(f"[{timestamp}] {addr[0]}: {message}")
            else:
                print(f"[{timestamp}] {addr[0]}: {message}")


def start_receiver_thread(port: int, on_message: Callable[[str], None]) -> threading.Thread:
    """Start receiving in a background thread. Returns the thread."""
    t = threading.Thread(target=receive_loop, args=(port, on_message), daemon=True)
    t.start()
    return t
