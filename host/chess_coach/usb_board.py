"""Talk to the coach firmware over the USB serial port while Wi-Fi is unset."""

from __future__ import annotations

import argparse
from pathlib import Path

import serial


def _read_marker(port: serial.Serial, timeout_s: float = 20) -> tuple[str, int, bytes]:
    import time

    deadline = time.time() + timeout_s
    buffer = b""
    while time.time() < deadline:
        chunk = port.read(4096)
        if chunk:
            buffer += chunk
        if b"@@" not in buffer:
            continue
        for marker in (b"@@JPEG ", b"@@WAV "):
            start = buffer.find(marker)
            if start < 0:
                continue
            end = buffer.find(b"\n", start)
            if end < 0:
                break
            kind, size_text = buffer[start:end].decode("ascii", errors="replace").split()
            return kind, int(size_text), buffer[end + 1 :]
        text = buffer.decode("utf-8", errors="replace")
        for line in text.splitlines():
            if line.startswith("@@PONG") or line.startswith("@@OK") or line.startswith("@@ERR"):
                return line, 0, b""
    raise TimeoutError("The board did not answer on the USB serial port.")


def _read_binary_payload(port: serial.Serial, size: int, already: bytes, timeout_s: float = 25) -> bytes:
    import time

    # ESP-IDF's console stdout translates 0x0a (\n) into 0x0d 0x0a (\r\n),
    # so binary transfers arrive slightly larger than the declared length.
    # Read until the firmware's @@END sentinel and undo CRLF translation.
    buffer = already
    deadline = time.time() + timeout_s
    while time.time() < deadline and b"@@END" not in buffer:
        chunk = port.read(4096)
        if chunk:
            buffer += chunk
        elif len(buffer) >= size and (b"\r\n@@END" in buffer or b"\n@@END" in buffer):
            break
    end = buffer.find(b"\r\n@@END")
    if end < 0:
        end = buffer.find(b"\n@@END")
    if end < 0:
        end = buffer.find(b"@@END")
    raw = buffer[:end] if end >= 0 else buffer
    if len(raw) > size and b"\r\n" in raw:
        raw = raw.replace(b"\r\n", b"\n")
    return raw[:size]


def command(port_name: str, command_text: str, out: Path | None = None) -> str:
    import time

    port = serial.Serial(port_name, 115200, timeout=0.2)
    # Opening the port resets the board. Wait until the firmware says it is ready.
    ready = b""
    deadline = time.time() + 4
    while time.time() < deadline and b"coach-ready" not in ready:
        ready += port.read(512)
    port.reset_input_buffer()
    port.write((command_text.strip() + "\n").encode())
    kind, size, already = _read_marker(port)
    if size:
        payload = _read_binary_payload(port, size, already)
        if out is not None:
            out.write_bytes(payload)
        port.close()
        return f"{kind} {len(payload)} bytes -> {out}"
    port.close()
    return kind


def main() -> None:
    parser = argparse.ArgumentParser(description="USB serial commands for the connected coach board")
    parser.add_argument("--port", required=True, help="Serial port, for example COM5 or /dev/ttyACM0")
    parser.add_argument("command", choices=["ping", "capture", "record", "tone"])
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    target = Path(args.out) if args.out else None
    if args.command == "capture" and target is None:
        target = Path("board-frame.jpg")
    if args.command == "record" and target is None:
        target = Path("board-mic.wav")
    print(command(args.port, args.command, target))


if __name__ == "__main__":
    main()
