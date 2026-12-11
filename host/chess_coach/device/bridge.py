"""What the Core should do next. Playback blocks a new recording."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class DeviceBridge:
    action: str = "idle"
    play_wav: bytes | None = None
    playback_active: bool = False
    connected: bool = False
    last_seen: float = 0.0
    hello: dict = field(default_factory=dict)
    last_frame: bytes | None = None
    last_audio: bytes | None = None

    def mark_seen(self) -> None:
        self.connected = True
        self.last_seen = time.time()

    def hello_from(self, payload: dict) -> None:
        self.hello = payload
        self.mark_seen()

    def pending(self) -> dict:
        self.mark_seen()
        if self.playback_active or self.action == "play":
            return {"action": "play"}
        if self.action == "record" and self.playback_active:
            return {"action": "idle"}
        return {"action": self.action}

    def request_capture(self) -> None:
        if self.action != "play":
            self.action = "capture"

    def request_record(self) -> bool:
        if self.playback_active or self.action == "play":
            return False
        self.action = "record"
        return True

    def stop_record(self) -> None:
        if self.action == "record":
            self.action = "idle"

    def submit_frame(self, payload: bytes) -> None:
        self.last_frame = payload
        self.mark_seen()
        if self.action == "capture":
            self.action = "idle"

    def submit_audio(self, payload: bytes) -> None:
        self.last_audio = payload
        self.mark_seen()
        if self.action == "record":
            self.action = "idle"

    def queue_play(self, wav: bytes) -> None:
        self.play_wav = wav
        self.playback_active = True
        self.action = "play"

    def take_playback(self) -> bytes | None:
        self.mark_seen()
        return self.play_wav

    def play_done(self) -> None:
        playing = self.playback_active or self.action == "play"
        self.playback_active = False
        self.play_wav = None
        if self.action == "play":
            self.action = "idle"
        if playing:
            self.mark_seen()

    def status(self) -> dict:
        age = None if not self.last_seen else round(time.time() - self.last_seen, 1)
        fresh = self.connected and age is not None and age < 8
        return {
            "connected": fresh,
            "last_seen_seconds": age,
            "action": "play" if self.playback_active else self.action,
            "playback": self.playback_active,
            "hello": self.hello,
        }
