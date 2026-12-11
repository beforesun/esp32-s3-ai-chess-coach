"""whisper.cpp and Piper. Missing binaries leave text on the phone page."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from collections.abc import Callable
from pathlib import Path

import httpx
import websockets

from chess_coach.config import AppConfig

logger = logging.getLogger("chess_coach.speech")
logging.getLogger("websockets").setLevel(logging.WARNING)

_VOICE_CACHE: dict[str, tuple[bytes, int]] = {}
_VOICE_CACHE_LOCK = threading.Lock()
_LIVE_MODEL = "models/gemini-3.8-live"


def speech_status(config: AppConfig) -> dict:
    whisper = bool(config.whisper_bin and config.whisper_model and Path(config.whisper_bin).exists() and Path(config.whisper_model).exists())
    piper = bool(config.piper_bin and config.piper_model and Path(config.piper_bin).exists() and Path(config.piper_model).exists())
    if not config.whisper_bin:
        whisper_detail = "Set speech.whisper_bin and speech.whisper_model to a whisper.cpp build."
    elif whisper:
        whisper_detail = "whisper.cpp is configured."
    else:
        whisper_detail = "The whisper.cpp binary or model path does not exist."
    if not config.piper_bin:
        piper_detail = "Set speech.piper_bin and speech.piper_model. The page will show text until then."
    elif piper:
        piper_detail = "Piper is configured."
    else:
        piper_detail = "The Piper binary or voice model path does not exist."
    return {
        "stt": whisper,
        "tts": piper,
        "stt_detail": whisper_detail,
        "tts_detail": piper_detail,
    }


def transcribe(config: AppConfig, wav_bytes: bytes) -> str:
    status = speech_status(config)
    if not status["stt"]:
        raise RuntimeError(status["stt_detail"])
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source = root / "utterance.wav"
        source.write_bytes(wav_bytes)
        output = root / "utterance"
        command = [
            config.whisper_bin,
            "-m",
            config.whisper_model,
            "-f",
            str(source),
            "-nt",
            "-of",
            str(output),
            "--output-txt",
        ]
        try:
            completed = subprocess.run(command, check=False, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("whisper.cpp timed out while transcribing.") from exc
        if completed.returncode != 0:
            logger.warning("whisper.cpp failed: %s", completed.stderr[-400:])
            raise RuntimeError("whisper.cpp could not transcribe that recording.")
        text_path = output.with_suffix(".txt")
        if text_path.exists():
            return text_path.read_text(encoding="utf-8").strip()
        return completed.stdout.strip()


def _to_board_rate(raw: bytes, rate_out: int = 16000, gain: float = 1.0) -> bytes:
    """The board speaker is 16 kHz mono. Laptop voices arrive at other rates."""
    import io

    import numpy as np

    with wave.open(io.BytesIO(raw), "rb") as source:
        rate = source.getframerate()
        channels = source.getnchannels()
        width = source.getsampwidth()
        frames = source.readframes(source.getnframes())
    if width != 2 or not frames:
        return raw
    samples = np.frombuffer(frames, dtype=np.int16)
    if channels > 1:
        samples = samples.reshape(-1, channels)[:, 0]
    if rate != rate_out and len(samples) > 1:
        target = max(1, int(len(samples) * rate_out / rate))
        indexes = np.linspace(0, len(samples) - 1, target).astype(np.int32)
        samples = samples[indexes]
    if gain < 0.999:
        scaled = np.clip(samples.astype(np.float32) * gain, -32767, 32767)
        samples = scaled.astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate_out)
        handle.writeframes(samples.astype(np.int16).tobytes())
    return buffer.getvalue()


def board_wav(raw: bytes, gain: float = 1.0) -> bytes:
    """16 kHz mono for the board speaker. The laptop keeps the original rate."""
    return _to_board_rate(raw, gain=max(0.0, min(1.0, gain)))


def _json_message(raw: bytes | str) -> dict | None:
    if isinstance(raw, bytes):
        if not raw.startswith(b"{"):
            return None
        raw = raw.decode("utf-8")
    try:
        message = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return message if isinstance(message, dict) else None


def _wav_from_pcm(pcm: bytes, rate: int) -> bytes:
    if len(pcm) % 2:
        pcm = pcm[:-1]
    import io

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def wav_from_pcm(pcm: bytes, rate: int) -> bytes:
    return _wav_from_pcm(pcm, rate)


def _pcm_from_wav(raw: bytes) -> tuple[bytes, int]:
    import io

    with wave.open(io.BytesIO(raw), "rb") as source:
        rate = source.getframerate()
        frames = source.readframes(source.getnframes())
    return frames, rate


async def _stream_live(
    config: AppConfig,
    text: str,
    cancel: threading.Event,
    on_chunk: Callable[[bytes, int], None],
) -> bool:
    """Stream Fenrir PCM as soon as each piece arrives. Jack uses this same Live voice."""
    key = config.gemini_api_key.strip()
    if not key:
        return False
    voice = getattr(config, "gemini_voice", "") or "Fenrir"
    uri = (
        "wss://generativelanguage.googleapis.com/ws/"
        "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
        f"?key={key}"
    )
    setup = {
        "setup": {
            "model": _LIVE_MODEL,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}
                },
            },
            "systemInstruction": {
                "parts": [
                    {
                        "text": (
                            "You are a voice. Speak the user's sentence exactly, "
                            "in a clear normal speaking voice. "
                            "Do not add words, whispers, music, or sound effects."
                        )
                    }
                ]
            },
        }
    }
    heard = 0
    try:
        async with websockets.connect(uri, max_size=8_000_000, open_timeout=15) as socket:
            await socket.send(json.dumps(setup))
            opened = _json_message(await asyncio.wait_for(socket.recv(), 15))
            if not opened or "setupComplete" not in opened:
                logger.warning("Gemini Live setup was rejected")
                return False
            await socket.send(
                json.dumps(
                    {
                        "clientContent": {
                            "turns": [
                                {
                                    "role": "user",
                                    "parts": [
                                        {
                                            "text": (
                                                "Say exactly this sentence and nothing else: "
                                                + text
                                            )
                                        }
                                    ],
                                }
                            ],
                            "turnComplete": True,
                        }
                    }
                )
            )
            deadline = time.monotonic() + 45
            last_audio = None
            while time.monotonic() < deadline:
                if cancel.is_set():
                    return heard > 0
                try:
                    raw = await asyncio.wait_for(socket.recv(), 0.5)
                except asyncio.TimeoutError:
                    if last_audio is not None and time.monotonic() - last_audio > 3.0:
                        return True
                    continue
                message = _json_message(raw)
                if not message:
                    continue
                content = message.get("serverContent") or {}
                turn = content.get("modelTurn") or {}
                for part in turn.get("parts") or []:
                    inline = part.get("inlineData") or {}
                    encoded = inline.get("data")
                    if not encoded:
                        continue
                    chunk = base64.b64decode(encoded)
                    if len(chunk) < 4:
                        continue
                    mime = str(inline.get("mimeType") or "")
                    rate = 24000
                    if "rate=" in mime:
                        rate = int(mime.split("rate=")[1].split(";")[0])
                    if len(chunk) % 2:
                        chunk = chunk[:-1]
                    on_chunk(chunk, rate)
                    heard += len(chunk)
                    last_audio = time.monotonic()
                if content.get("turnComplete"):
                    break
    except Exception as exc:
        logger.warning("Gemini Live voice failed: %s", type(exc).__name__)
        return heard > 0
    if heard < 1000:
        logger.warning("Gemini Live voice returned no audio")
        return False
    return True


def _deepseek_voice(config: AppConfig, text: str) -> bytes | None:
    """One-shot speech via DeepSeek TTS (returns WAV)."""
    key = config.deepseek_api_key.strip()
    if not key:
        return None
    base = config.deepseek_base_url.rstrip("/")
    voice = (getattr(config, "deepseek_voice", "") or "tide").strip()
    try:
        response = httpx.post(
            f"{base}/v1/tools/tts",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "text": text,
                "voice_id": voice,
                "format": "wav",
            },
            timeout=20,
        )
        response.raise_for_status()
    except Exception as exc:
        logger.warning("DeepSeek voice failed: %s", type(exc).__name__)
        return None
    if not response.content.startswith(b"RIFF"):
        return None
    return response.content


def _openai_voice(config: AppConfig, text: str) -> bytes | None:
    """One-shot speech. The whole clip comes back in one response."""
    key = config.openai_api_key.strip()
    if not key:
        return None
    try:
        response = httpx.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": "gpt-4o-mini-tts",
                "voice": "ash",
                "input": text,
                "response_format": "wav",
            },
            timeout=20,
        )
        response.raise_for_status()
    except Exception as exc:
        logger.warning("OpenAI voice failed: %s", type(exc).__name__)
        return None
    if not response.content.startswith(b"RIFF"):
        return None
    return response.content


def speak(
    config: AppConfig,
    text: str,
    cancel: threading.Event,
    on_chunk: Callable[[bytes, int], None],
) -> None:
    """Send spoken audio to on_chunk as it arrives. A new move cancels the previous line."""
    if not text.strip() or cancel.is_set():
        return
    if config.deepseek_api_key.strip():
        cache_key = f"deepseek:{config.deepseek_voice}:{text}"
    elif config.openai_api_key.strip():
        cache_key = f"ash:{text}"
    else:
        cache_key = f"fenrir:{text}"
    with _VOICE_CACHE_LOCK:
        cached = _VOICE_CACHE.get(cache_key)
    if cached is not None:
        on_chunk(cached[0], cached[1])
        return
    parts: list[bytes] = []
    rate_holder = {"rate": 24000}

    def forward(chunk: bytes, rate: int) -> None:
        if cancel.is_set() or len(chunk) < 2:
            return
        parts.append(chunk)
        rate_holder["rate"] = rate
        on_chunk(chunk, rate)

    produced = False
    spoken = _deepseek_voice(config, text)
    if spoken and not cancel.is_set():
        pcm, rate = _pcm_from_wav(spoken)
        forward(pcm, rate)
        produced = bool(pcm)
    if not produced and not cancel.is_set():
        spoken = _openai_voice(config, text)
        if spoken and not cancel.is_set():
            pcm, rate = _pcm_from_wav(spoken)
            forward(pcm, rate)
            produced = bool(pcm)
    if not produced and not cancel.is_set():
        produced = asyncio.run(_stream_live(config, text, cancel, forward))
    if not produced and not cancel.is_set():
        fallback = _gemini_voice(config, text)
        if fallback and not cancel.is_set():
            pcm, rate = _pcm_from_wav(fallback)
            forward(pcm, rate)
            produced = bool(pcm)
    if not produced and not cancel.is_set() and speech_status(config)["tts"]:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "reply.wav"
            command = [config.piper_bin, "--model", config.piper_model, "--output_file", str(target)]
            try:
                completed = subprocess.run(command, input=text, text=True, capture_output=True, check=False, timeout=60)
            except subprocess.TimeoutExpired:
                logger.warning("Piper timed out after 60s")
                completed = None
            if completed is not None and completed.returncode == 0 and target.exists() and not cancel.is_set():
                pcm, rate = _pcm_from_wav(_to_board_rate(target.read_bytes()))
                forward(pcm, rate)
                produced = bool(pcm)
            elif completed is not None and completed.returncode != 0:
                logger.warning("Piper failed: %s", completed.stderr[-400:])
    if produced and parts and not cancel.is_set():
        with _VOICE_CACHE_LOCK:
            if len(_VOICE_CACHE) >= 24:
                _VOICE_CACHE.pop(next(iter(_VOICE_CACHE)))
            _VOICE_CACHE[cache_key] = (b"".join(parts), rate_holder["rate"])


def _gemini_voice(config: AppConfig, text: str) -> bytes | None:
    """Speak with Gemini's own voice. Jack used this same Fenrir voice."""
    key = config.gemini_api_key.strip()
    if not key:
        return None
    voice = getattr(config, "gemini_voice", "") or "Fenrir"
    model = "gemini-3.1-flash-tts-preview"
    try:
        response = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            params={"key": key},
            json={
                "contents": [{"parts": [{"text": text}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
                },
            },
            timeout=40,
        )
    except Exception as exc:
        logger.warning("Gemini voice request failed: %s", type(exc).__name__)
        return None
    if response.status_code != 200:
        logger.warning("Gemini voice failed: %s", response.status_code)
        return None
    pcm = b""
    rate = 24000
    candidates = response.json().get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts", []) if candidates else []
    for part in parts:
        inline = part.get("inlineData") or {}
        encoded = inline.get("data")
        if not encoded:
            continue
        pcm += base64.b64decode(encoded)
        mime = str(inline.get("mimeType") or "")
        if "rate=" in mime:
            rate = int(mime.split("rate=")[1].split(";")[0])
    if not pcm:
        return None
    import io

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def synthesize(config: AppConfig, text: str) -> bytes | None:
    if not text.strip():
        return None
    parts: list[bytes] = []
    rate = 24000

    def on_chunk(chunk: bytes, sample_rate: int) -> None:
        nonlocal rate
        parts.append(chunk)
        rate = sample_rate

    speak(config, text, threading.Event(), on_chunk)
    if not parts:
        return None
    return _wav_from_pcm(b"".join(parts), rate)


def tone_wav(frequency: float = 440.0, seconds: float = 0.5, rate: int = 16000) -> bytes:
    import io
    import math
    import struct

    count = int(rate * seconds)
    samples = []
    for index in range(count):
        value = int(12000 * math.sin(2 * math.pi * frequency * index / rate))
        samples.append(struct.pack("<h", value))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"".join(samples))
    return buffer.getvalue()


def which_tool(name: str) -> str:
    return shutil.which(name) or ""
