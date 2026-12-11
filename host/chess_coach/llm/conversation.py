"""Optional Ollama or Gemini answers. Opponent play does not use this module."""

from __future__ import annotations

import base64
import logging
import re
import time

import chess
import httpx

from chess_coach.config import AppConfig
from chess_coach.game.engine import AnalysisLine
from chess_coach.llm.validate import validate_speech

logger = logging.getLogger("chess_coach.llm")


def _boost_quiet(wav: bytes) -> bytes:
    """Raise a quiet microphone clip so the words are easier to hear."""
    import io
    import wave

    import numpy as np

    try:
        with wave.open(io.BytesIO(wav), "rb") as source:
            rate = source.getframerate()
            channels = source.getnchannels()
            width = source.getsampwidth()
            frames = source.readframes(source.getnframes())
    except wave.Error:
        return wav
    if width != 2 or channels < 1 or not frames:
        return wav
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32)
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if peak < 400 or peak > 18000:
        return wav
    boosted = np.clip(samples * min(8.0, 18000 / peak), -32767, 32767).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(boosted.tobytes())
    return buffer.getvalue()


def _line_text(board: chess.Board, line: AnalysisLine) -> str:
    scratch = board.copy(stack=False)
    words = []
    for move in line.pv[:6]:
        if move not in scratch.legal_moves:
            break
        words.append(scratch.san(move))
        scratch.push(move)
    if line.mate is not None:
        score = f"mate in {line.mate}"
    else:
        score = f"{line.cp / 100:.1f} pawns for White"
    return f"{' '.join(words)} ({score})"


def chess_context(board: chess.Board, history: list[str], question: str, lines: list[AnalysisLine]) -> str:
    side = "White" if board.turn == chess.WHITE else "Black"
    moves = " ".join(history[-12:]) if history else "none"
    if lines:
        best = _line_text(board, lines[0])
        others = "; ".join(_line_text(board, line) for line in lines[1:3]) or "none"
    else:
        best = "none"
        others = "none"
    return (
        f"FEN: {board.fen()}\n"
        f"Side to move: {side}\n"
        f"Moves so far: {moves}\n"
        f"Best engine line: {best}\n"
        f"Other good lines: {others}\n"
        f"The best line is from the chess engine on this computer. Teach from it. "
        f"Do not recommend a different first move.\n"
        f"Question: {question}"
    )


def _photo_prompt(previous_fen: str, expected: str = "") -> str:
    both = ""
    if expected:
        both = (
            f"The coach's piece should now be played: {expected}. "
            "The player should also have made one move of their own. "
            "List both changes.\n"
        )
    return (
        "Look at this photo of a physical chessboard. The board may be rotated. "
        "Light-colored pieces are White. Dark-colored pieces are Black. "
        "Ignore the table and any other chess picture.\n"
        "The position already recorded is:\n"
        f"{_piece_list(previous_fen)}\n"
        f"{both}"
        "List only the pieces in the photo that are on a different square. "
        "Write each change as the origin square, a hyphen, and the destination square, like e2-e4. "
        "If the photo matches the recorded position, reply NONE."
    )


def _piece_list(fen: str) -> str:
    try:
        board = chess.Board(fen) if fen else chess.Board()
    except ValueError:
        board = chess.Board()
    lines = []
    names = {
        chess.PAWN: "pawns",
        chess.KNIGHT: "knights",
        chess.BISHOP: "bishops",
        chess.ROOK: "rooks",
        chess.QUEEN: "queen",
        chess.KING: "king",
    }
    for color, side in ((chess.WHITE, "White"), (chess.BLACK, "Black")):
        for piece_type, name in names.items():
            squares = [
                chess.square_name(square)
                for square in chess.SQUARES
                if board.piece_at(square) == chess.Piece(piece_type, color)
            ]
            if squares:
                lines.append(f"{side} {name}: {', '.join(squares)}")
    return "\n".join(lines)


SYSTEM = (
    "You are a chess coach speaking aloud to a player at a physical board. "
    "Use the engine lines in the message as the facts. Explain the idea in plain words. "
    "Name the best move, then say why in one or two sentences. "
    "Stay under 70 words. Do not ask for images or audio."
)


class Conversation:
    def __init__(self, config: AppConfig):
        self.config = config
        self.available = False
        self.detail = "Language model is off. Engine answers still work."
        self._checked = False

    def status(self) -> dict:
        self.ensure_checked()
        return {
            "provider": self.config.llm_provider,
            "available": self.available,
            "detail": self.detail,
            "model": self._model_name(),
        }

    def _model_name(self) -> str:
        if self.config.llm_provider == "ollama":
            return self.config.ollama_model
        if self.config.llm_provider == "deepseek":
            return self.config.deepseek_model
        if self.config.llm_provider == "gemini":
            return self.config.gemini_model
        return ""

    def ensure_checked(self) -> None:
        if self._checked:
            return
        self._checked = True
        provider = self.config.llm_provider
        if provider in {"", "none"}:
            self.available = False
            self.detail = "Language model is off. Engine answers still work."
            return
        if provider == "ollama":
            self.available = self._ollama_ready()
            return
        if provider == "deepseek":
            self.available = self._deepseek_ready()
            return
        if provider == "gemini":
            self.available = self._gemini_ready()
            return
        self.available = False
        self.detail = f"Unknown language-model provider {provider}."

    def _ollama_ready(self) -> bool:
        model = self.config.ollama_model.strip()
        if not model:
            self.detail = "Set llm.ollama_model to a model that is already pulled."
            return False
        try:
            response = httpx.get(self.config.ollama_url.rstrip("/") + "/api/tags", timeout=3)
            response.raise_for_status()
            names = [item.get("name", "") for item in response.json().get("models", [])]
        except Exception as exc:
            self.detail = f"Ollama did not answer: {exc}"
            return False
        if model not in names and not any(name.split(":")[0] == model for name in names):
            self.detail = f"Ollama is up, and {model} is not in its model list."
            return False
        self.detail = f"Ollama model {model} is available."
        return True

    def _deepseek_ready(self) -> bool:
        key = self.config.deepseek_api_key.strip()
        model = self.config.deepseek_model.strip() or "deepseek-flash"
        if not key:
            self.detail = "Set DEEPSEEK_API_KEY or llm.deepseek_api_key."
            return False
        self.detail = f"DeepSeek model {model} is configured."
        return True

    def _ask_deepseek(self, prompt: str) -> str:
        base = self.config.deepseek_base_url.rstrip("/")
        model = self.config.deepseek_model.strip() or "deepseek-flash"
        response = httpx.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {self.config.deepseek_api_key.strip()}"},
            json={
                "model": model,
                "thinking": {"type": "disabled"},
                "messages": [
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": 160,
            },
            timeout=30,
        )
        response.raise_for_status()
        choices = response.json().get("choices") or []
        if not choices:
            return ""
        return str((choices[0].get("message") or {}).get("content") or "")

    def _gemini_ready(self) -> bool:
        model = self.config.gemini_model.strip()
        key = self.config.gemini_api_key.strip()
        if not key or not model:
            self.detail = "Set GEMINI_API_KEY and llm.gemini_model. The host will check that model id."
            return False
        try:
            response = httpx.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"key": key},
                timeout=10,
            )
            response.raise_for_status()
            names = [item.get("name", "") for item in response.json().get("models", [])]
        except Exception as exc:
            safe_msg = re.sub(r"([?&]key=)[^&\s'\"]+", r"\1***", str(exc))
            self.detail = f"Gemini model list was not available: {safe_msg}"
            return False
        if not any(name == model or name.endswith("/" + model) for name in names):
            self.detail = f"The configured Gemini model {model} is not in the account model list."
            return False
        self.detail = f"Gemini model {model} is listed for this key."
        return True

    def ask(self, board: chess.Board, history: list[str], question: str, lines: list[AnalysisLine]) -> str | None:
        self.ensure_checked()
        if not self.available:
            return None
        prompt = chess_context(board, history, question, lines)
        try:
            if self.config.llm_provider == "ollama":
                text = self._ask_ollama(prompt)
            elif self.config.llm_provider == "deepseek":
                text = self._ask_deepseek(prompt)
            elif self.config.llm_provider == "gemini":
                text = self._ask_gemini(prompt)
            else:
                return None
        except Exception as exc:
            logger.warning("Language model request failed: %s", exc)
            return None
        if not text:
            return None
        return validate_speech(board, text.strip())

    def _ask_ollama(self, prompt: str) -> str:
        response = httpx.post(
            self.config.ollama_url.rstrip("/") + "/api/chat",
            json={
                "model": self.config.ollama_model,
                "stream": False,
                "messages": [
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=60,
        )
        response.raise_for_status()
        return str(response.json().get("message", {}).get("content", ""))

    def friendly_line(self, facts: str) -> str:
        """One short spoken reply. Empty if neither model answers in time."""
        instruction = (
            "Write one or two sentences a friend would say across a chessboard. "
            "Sound different from a script. Do not say confirmed, playable, or the engine prefers. "
            "Use only the facts. If the facts say to ask whether to take the move back, "
            "ask that and do not announce another move.\n"
            f"{facts}"
        )
        if self.config.deepseek_api_key.strip():
            base = self.config.deepseek_base_url.rstrip("/")
            model = self.config.deepseek_model.strip() or "deepseek-flash"
            text = self._quick_chat(
                f"{base}/chat/completions",
                self.config.deepseek_api_key.strip(),
                {
                    "model": model,
                    "thinking": {"type": "disabled"},
                    "messages": [{"role": "user", "content": instruction}],
                    "max_tokens": 120,
                },
            )
            if text:
                return text
        if self.config.openai_api_key.strip():
            text = self._quick_chat(
                "https://api.openai.com/v1/chat/completions",
                self.config.openai_api_key,
                {
                    "model": "gpt-4o-mini",
                    "messages": [{"role": "user", "content": instruction}],
                    "max_completion_tokens": 80,
                },
            )
            if text:
                return text
        if self.config.gemini_api_key.strip():
            text = self._quick_chat(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
                self.config.gemini_api_key,
                {"contents": [{"role": "user", "parts": [{"text": instruction}]}]},
                gemini=True,
            )
            if text:
                return text
        return ""

    def _quick_chat(self, url: str, key: str, payload: dict, gemini: bool = False) -> str:
        try:
            if gemini:
                response = httpx.post(url, params={"key": key}, json=payload, timeout=8)
            else:
                response = httpx.post(
                    url,
                    headers={"Authorization": f"Bearer {key}"},
                    json=payload,
                    timeout=8,
                )
            response.raise_for_status()
        except Exception as exc:
            logger.warning("Friendly line failed: %s", type(exc).__name__)
            return ""
        if gemini:
            candidates = response.json().get("candidates") or []
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            return "".join(str(part.get("text", "")) for part in parts).strip()
        return str(response.json()["choices"][0]["message"].get("content") or "").strip()

    def _ask_gemini(self, prompt: str) -> str:
        model = self.config.gemini_model
        response = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            params={"key": self.config.gemini_api_key},
            json={
                "systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            },
            timeout=60,
        )
        response.raise_for_status()
        candidates = response.json().get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        return "".join(str(part.get("text", "")) for part in parts)

    def hear_words(self, wav: bytes) -> str:
        """Turn a short setup answer from the board microphone into text."""
        self.ensure_checked()
        wav = _boost_quiet(wav)
        heard = self._hear_deepseek(wav)
        if heard:
            return heard
        heard = self._hear_openai(wav)
        if heard:
            return heard
        return self._hear_gemini(wav)

    def _hear_deepseek(self, wav: bytes) -> str:
        key = self.config.deepseek_api_key.strip()
        if not key:
            return ""
        base = self.config.deepseek_base_url.rstrip("/")
        try:
            response = httpx.post(
                f"{base}/v1/tools/asr",
                headers={"Authorization": f"Bearer {key}"},
                files={"file": ("answer.wav", wav, "audio/wav")},
                timeout=20,
            )
            response.raise_for_status()
        except Exception as exc:
            logger.warning("DeepSeek transcription failed: %s", type(exc).__name__)
            return ""
        text = str(response.json().get("text") or "").strip()
        return "" if text.upper() == "NONE" else text

    def _hear_openai(self, wav: bytes) -> str:
        key = self.config.openai_api_key.strip()
        if not key:
            return ""
        for model in ("gpt-4o-mini-transcribe", "whisper-1"):
            try:
                response = httpx.post(
                    "https://api.openai.com/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {key}"},
                    files={"file": ("answer.wav", wav, "audio/wav")},
                    data={"model": model, "language": "en", "response_format": "json"},
                    timeout=20,
                )
                response.raise_for_status()
            except Exception as exc:
                logger.warning("OpenAI transcription failed: %s", type(exc).__name__)
                continue
            text = str(response.json().get("text") or "").strip()
            if text and text.upper() != "NONE":
                return text
        return ""

    def _hear_gemini(self, wav: bytes) -> str:
        key = self.config.gemini_api_key.strip()
        model = self.config.gemini_model.strip()
        if not key or not model:
            return ""
        encoded = base64.b64encode(wav).decode("ascii")
        try:
            response = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": key},
                json={
                    "contents": [
                        {
                            "role": "user",
                            "parts": [
                                {
                                    "text": (
                                        "This is a noisy microphone. The person was asked to say one of: "
                                        "white, black, beginner, easy, medium, hard, yes, no. "
                                        "Reply with only that word. If you cannot tell, reply NONE."
                                    )
                                },
                                {"inlineData": {"mimeType": "audio/wav", "data": encoded}},
                            ],
                        }
                    ]
                },
                timeout=20,
            )
            response.raise_for_status()
        except Exception as exc:
            logger.warning("Gemini transcription failed: %s", type(exc).__name__)
            return ""
        candidates = response.json().get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        text = "".join(str(part.get("text", "")) for part in parts).strip()
        return "" if text.upper() == "NONE" else text

    def _see_with_grok(self, jpeg: bytes, previous_fen: str) -> str:
        """Read the board with Grok through the Cursor plan. The local SDK bridge fails on this Windows Python."""
        key = self.config.cursor_api_key.strip()
        if not key or not jpeg:
            return ""
        prompt = (
            "Look at the attached photo of a physical chessboard. The board may be rotated. "
            "Light-colored pieces are White. Dark-colored pieces are Black. "
            "The position already recorded is:\n"
            f"{_piece_list(previous_fen)}\n"
            "Reply with only the pieces in the photo that are on a different square. "
            "Write the origin square, the word to, and the destination square. "
            "If the photo matches the recorded position, reply NONE. "
            "Do not use tools. Do not edit any files."
        )
        try:
            created = httpx.post(
                "https://api.cursor.com/v1/agents",
                auth=(key, ""),
                json={
                    "prompt": {
                        "text": prompt,
                        "images": [
                            {
                                "data": base64.b64encode(jpeg).decode("ascii"),
                                "mimeType": "image/jpeg",
                            }
                        ],
                    },
                    "model": {
                        "id": "grok-4.7",
                        "params": [
                            {"id": "fast", "value": "false"},
                            {"id": "reasoning_effort", "value": "low"},
                        ],
                    },
                },
                timeout=30,
            )
            created.raise_for_status()
            payload = created.json()
            agent_id = payload["agent"]["id"]
            run_id = payload["run"]["id"]
            deadline = time.monotonic() + 90
            text = ""
            status = ""
            while time.monotonic() < deadline:
                time.sleep(2)
                run = httpx.get(
                    f"https://api.cursor.com/v1/agents/{agent_id}/runs/{run_id}",
                    auth=(key, ""),
                    timeout=20,
                )
                run.raise_for_status()
                body = run.json()
                status = str(body.get("status") or "")
                if status in {"FINISHED", "ERROR", "CANCELLED", "EXPIRED"}:
                    text = str(body.get("result") or "").strip()
                    break
        except Exception as exc:
            logger.warning("Grok board read failed: %s", type(exc).__name__)
            return ""
        logger.info("board_read model=grok-4.7 status=%s chars=%s", status, len(text))
        return text

    def _see_with_openai(self, jpeg: bytes, previous_fen: str, expected: str = "") -> str:
        key = self.config.openai_api_key.strip()
        if not key or not jpeg:
            return ""
        prompt = _photo_prompt(previous_fen, expected)
        try:
            response = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": self.config.openai_vision_model,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(jpeg).decode('ascii')}"},
                                },
                            ],
                        }
                    ],
                    "max_completion_tokens": 80,
                },
                timeout=20,
            )
            response.raise_for_status()
        except Exception as exc:
            logger.warning("OpenAI board read failed: %s", type(exc).__name__)
            return ""
        text = str(response.json()["choices"][0]["message"].get("content") or "").strip()
        logger.info("board_read model=%s chars=%s", self.config.openai_vision_model, len(text))
        return text

    def _see_with_deepseek(self, jpeg: bytes, previous_fen: str, expected: str = "") -> str:
        key = self.config.deepseek_api_key.strip()
        if not key or not jpeg:
            return ""
        base = self.config.deepseek_base_url.rstrip("/")
        model = self.config.deepseek_model.strip() or "deepseek-flash"
        prompt = _photo_prompt(previous_fen, expected)
        try:
            response = httpx.post(
                f"{base}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model,
                    "thinking": {"type": "disabled"},
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(jpeg).decode('ascii')}"},
                                },
                            ],
                        }
                    ],
                    "max_tokens": 120,
                },
                timeout=20,
            )
            response.raise_for_status()
        except Exception as exc:
            logger.warning("DeepSeek board read failed: %s", type(exc).__name__)
            return ""
        text = str(response.json()["choices"][0]["message"].get("content") or "").strip()
        logger.info("board_read model=%s chars=%s", model, len(text))
        return text

    def see_board(self, jpeg: bytes, previous_fen: str = "", expected: str = "") -> str:
        """Read the piece placement from one camera photo."""
        deepseek_text = self._see_with_deepseek(jpeg, previous_fen, expected)
        if deepseek_text:
            return deepseek_text
        openai_text = self._see_with_openai(jpeg, previous_fen, expected)
        if openai_text:
            return openai_text
        key = self.config.gemini_api_key.strip()
        if not key or not jpeg or self.config.llm_provider != "gemini":
            return ""
        prompt = _photo_prompt(previous_fen, expected)
        encoded = base64.b64encode(jpeg).decode("ascii")
        models = ("gemini-3.5-flash-lite",)
        fallback = ""
        for model in models:
            try:
                response = httpx.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    params={"key": key},
                    json={
                        "contents": [
                            {
                                "role": "user",
                                "parts": [
                                    {"text": prompt},
                                    {"inlineData": {"mimeType": "image/jpeg", "data": encoded}},
                                ],
                            }
                        ]
                    },
                    timeout=20,
                )
                response.raise_for_status()
            except Exception as exc:
                logger.warning("Gemini board read failed on %s: %s", model, type(exc).__name__)
                continue
            candidates = response.json().get("candidates") or []
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            text = "".join(str(part.get("text", "")) for part in parts).strip()
            if not text:
                continue
            logger.info("board_read model=%s chars=%s", model, len(text))
            if "NONE" not in text.upper():
                return text
            fallback = text
        return fallback
