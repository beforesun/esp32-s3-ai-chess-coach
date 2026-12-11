"""Stand in for the H2E Core while the board file is still unset.

Example:
    python -m chess_coach.device_sim --frame path/to/frame.jpg
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import httpx


def run(host: str, frame_path: Path | None, once: bool) -> None:
    client = httpx.Client(base_url=host.rstrip("/"), timeout=10)
    hello = {
        "firmware": "h2e-chess-coach-sim",
        "target": "esp32s3",
        "board_config_complete": 0,
        "camera": "simulator has no camera pins",
        "audio": "simulator saves WAV replies on this computer",
        "missing": "BOARD_CONFIG_COMPLETE",
    }
    client.post("/api/device/hello", json=hello)
    seen_play = False
    while True:
        pending = client.get("/api/device/pending").json()
        action = pending.get("action", "idle")
        if action == "capture" and frame_path is not None:
            files = {"frame": (frame_path.name, frame_path.read_bytes(), "image/jpeg")}
            client.post("/api/device/frame", files=files)
        elif action == "play" and not seen_play:
            wav = client.get("/api/device/play")
            if wav.status_code == 200:
                target = Path("device-reply.wav")
                target.write_bytes(wav.content)
                print(f"Saved spoken reply to {target.resolve()}")
                client.post("/api/device/play-done")
                seen_play = True
        elif action == "idle":
            seen_play = False
        if once and action == "idle" and seen_play:
            break
        if once and action == "idle" and frame_path is None:
            break
        time.sleep(0.5)


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate the H2E Core device link")
    parser.add_argument("--host", default="http://127.0.0.1:8000")
    parser.add_argument("--frame", default="", help="JPEG or PNG to upload when capture is requested")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    frame = Path(args.frame) if args.frame else None
    run(args.host, frame, args.once)


if __name__ == "__main__":
    main()
