"""One physical game: confirmed position, pending reply, and recovery."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import re
import struct
import threading
import time
import uuid
from pathlib import Path

import chess
import cv2
import numpy as np

from chess_coach.config import AppConfig
from chess_coach.device.bridge import DeviceBridge
from chess_coach.game.commands import parse_command
from chess_coach.game.engine import Engine
from chess_coach.game.speech_lines import (
    announce_move,
    coach_comment,
    hint_text,
    line_summary,
    restore_instructions,
    result_sentence,
)
from chess_coach.llm.conversation import Conversation
from chess_coach.speech.local_speech import board_wav, speak, wav_from_pcm
from chess_coach.vision.detect import (
    Observation,
    SettleBuffer,
    decide_after_reply,
    decide_move,
    observe_frame,
    occupancy_matches,
)
from chess_coach.vision.geometry import BoardCalibration, calibrate_starting_view, draw_overlay
from chess_coach.vision.read_board import explain_position

logger = logging.getLogger("chess_coach.session")

COLORS = {"white": chess.WHITE, "black": chess.BLACK}
PROMOTION_NAMES = {
    chess.QUEEN: "queen",
    chess.ROOK: "rook",
    chess.BISHOP: "bishop",
    chess.KNIGHT: "knight",
}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z']+", text.lower()))


def heard_color(text: str) -> str | None:
    words = _words(text)
    has_white = bool(words & {"white", "wight", "whyte", "wite"}) or any(
        tok in text for tok in ("执白", "直白", "只白", "值白", "白棋", "白方", "白子", "选白", "要白", "白")
    )
    has_black = bool(words & {"black", "dark"}) or any(
        tok in text for tok in ("执黑", "直黑", "只黑", "值黑", "黑棋", "黑方", "黑子", "选黑", "要黑", "黑")
    )
    if has_white and has_black:
        return None
    if has_black:
        return "black"
    if has_white:
        return "white"
    return None


def heard_level(text: str) -> str | None:
    words = _words(text)
    found = [
        name
        for name, group, zh_group in (
            ("beginner", {"beginner", "begin", "beginer"}, ("新手", "入门", "初级", "心手")),
            ("easy", {"easy", "easiest"}, ("简单", "容易", "简短")),
            ("medium", {"medium", "middle"}, ("中等", "普通", "中级", "中档", "重等")),
            ("hard", {"hard", "heart", "harder"}, ("困难", "高手", "大师", "很难")),
        )
        if (words & group) or any(tok in text for tok in zh_group)
    ]
    if len(found) != 1:
        return None
    return found[0]


def heard_setup_list(text: str) -> bool:
    """The listener sometimes repeats every choice when it did not hear a person."""
    words = _words(text)
    choices = {"white", "black", "beginner", "easy", "medium", "hard", "yes", "no"}
    return len(words & choices) >= 4


def heard_yes(text: str) -> bool:
    words = _words(text)
    if (words & {"no", "nope"}) or any(tok in text for tok in ("不要", "不用", "不悔", "算了", "继续")):
        return False
    return bool(words & {"yes", "yeah", "yep", "yup", "sure", "start", "correct", "ok", "okay", "go"}) or any(
        tok in text for tok in ("是的", "好的", "可以", "悔棋", "要的", "好呀", "行")
    )


@dataclass
class CoachSession:
    config: AppConfig
    engine: Engine
    conversation: Conversation
    device: DeviceBridge = field(default_factory=DeviceBridge)
    board: chess.Board = field(default_factory=chess.Board)
    user_color: chess.Color = chess.WHITE
    mode: str = "opponent"
    difficulty: str = "medium"
    comment_frequency: str = "mistakes"
    history: list[str] = field(default_factory=list)
    pending_ai: chess.Move | None = None
    staged_user: chess.Move | None = None
    candidates: list[chess.Move] = field(default_factory=list)
    awaiting: str = "user"
    button_phase: str = "idle"
    setup_color: str = ""
    setup_level: str = ""
    _listen_after_speech: bool = False
    _opening_photo: bool = False
    _restart_after_playback: str = ""
    _takeback_offer: bool = False
    speech: str = "Set up the starting position, then play your move."
    comment: str = ""
    restore_text: str = ""
    hint_stage: int = 0
    last_user_before: str | None = None
    last_user_move: chess.Move | None = None
    last_ai_speech: str = ""
    calibration: BoardCalibration | None = None
    reference_image: np.ndarray | None = None
    last_confirmed_image: np.ndarray | None = None
    last_frame: np.ndarray | None = None
    image_aligned: bool = False
    settle: SettleBuffer | None = None
    auto_commit: bool = False
    utterance_id: int = 0
    volume: int = 40
    tts_wav: bytes | None = None
    listening_paused: bool = False
    _voice_lock: threading.Lock = field(default_factory=threading.Lock)
    _voice_pcm: bytearray = field(default_factory=bytearray)
    _voice_rate: int = 24000
    _voice_done: bool = True
    _voice_cancel: threading.Event | None = None
    last_vision_ms: float | None = None
    last_voice_ms: float | None = None
    game_id: str = ""
    _recent_reactions: list[str] = field(default_factory=list)
    _lock: threading.RLock = field(default_factory=threading.RLock)

    def _is_zh(self) -> bool:
        return self.config.language.lower().startswith("zh")

    def _t(self, zh: str, en: str) -> str:
        return zh if self._is_zh() else en

    def _level_zh(self, difficulty: str) -> str:
        return {"beginner": "新手", "easy": "简单", "medium": "中等", "hard": "困难"}.get(difficulty, difficulty)

    def _mode_zh(self, mode: str) -> str:
        return {"opponent": "对弈", "coach": "教练"}.get(mode, mode)

    def _freq_zh(self, frequency: str) -> str:
        return {"off": "关闭", "mistakes": "仅失误", "often": "经常"}.get(frequency, frequency)

    def __post_init__(self) -> None:
        self.auto_commit = self.config.auto_commit
        self.settle = SettleBuffer(self.config.settle_frames)
        self.mode = self.config.default_mode
        self.difficulty = self.config.default_difficulty
        self.comment_frequency = self.config.default_comment_frequency
        self.user_color = COLORS.get(self.config.default_user_color, chess.WHITE)
        if self._is_zh():
            self.speech = "请摆好初始棋局，然后走你的第一步。"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._load_calibration()

    @property
    def data_dir(self) -> Path:
        return Path(self.config.data_dir)

    def new_game(
        self,
        user_color: str = "white",
        difficulty: str = "medium",
        mode: str = "opponent",
        comment_frequency: str = "mistakes",
    ) -> dict:
        with self._lock:
            if user_color not in COLORS or difficulty not in self.config.levels:
                raise ValueError("Choose white or black, and a known difficulty.")
            if mode not in {"opponent", "coach"}:
                raise ValueError("Mode must be opponent or coach.")
            if comment_frequency not in {"off", "mistakes", "often"}:
                raise ValueError("Comment frequency must be off, mistakes, or often.")
            previous = self.board.copy(stack=False)
            self.board = chess.Board()
            self.user_color = COLORS[user_color]
            self.difficulty = difficulty
            self.mode = mode
            self.comment_frequency = comment_frequency
            self.history = []
            self.pending_ai = None
            self.staged_user = None
            self.candidates = []
            self.comment = ""
            self.restore_text = ""
            self.hint_stage = 0
            self.last_user_before = None
            self.last_user_move = None
            self._recent_reactions.clear()
            self.game_id = uuid.uuid4().hex[:8]
            self.button_phase = "play"
            self._listen_after_speech = False
            self.image_aligned = self.reference_image is not None
            self.last_confirmed_image = None if self.reference_image is None else self.reference_image.copy()
            if self.settle:
                self.settle.clear()
            needs_restore = (
                self.reference_image is not None
                and previous.board_fen() != chess.STARTING_BOARD_FEN
            )
            if needs_restore:
                self.restore_text = restore_instructions(previous, self.board, lang=self.config.language)
                self.awaiting = "restore"
                self.image_aligned = False
                self._say(self._t("新开一局。", "New game. ") + self.restore_text)
            elif self.user_color == chess.BLACK:
                self._start_ai_turn()
            else:
                self.awaiting = "user"
                self._say(
                    self._t(
                        f"新开一局，你执白，{self._level_zh(difficulty)}难度，请走棋。",
                        f"New game. You play white on {difficulty}. Your move.",
                    )
                )
            return self.public_state()

    def stage_move(self, text: str) -> dict:
        with self._lock:
            self._require_user_turn()
            parsed = self._parse_move_text(text)
            if isinstance(parsed, list):
                self.candidates = parsed
                self.awaiting = "promotion"
                self._say(self._t("你想升变成什么棋子？", "Which piece did you promote to?"))
                return self.public_state()
            self.staged_user = parsed
            self.candidates = [parsed]
            san = self.board.san(parsed)
            self._say(
                self._t(
                    f"我识别到你走了 {san}，请确认。",
                    f"I have {san} ready. Confirm my reading of your move.",
                )
            )
            return self.public_state()

    def play_move(self, text: str) -> dict:
        """Play a move on the digital board in one step."""
        with self._lock:
            self._require_user_turn()
            parsed = self._parse_move_text(text)
            if isinstance(parsed, list):
                self.candidates = parsed
                self.awaiting = "promotion"
                self._say(self._t("你想升变成什么棋子？", "Which piece did you promote to?"))
                return self.public_state()
            self._commit_user_move(parsed)
            return self.public_state()

    def confirm(self) -> dict:
        with self._lock:
            if self.awaiting == "restore":
                self._finish_restore(by_camera=False)
            elif self.awaiting == "ai_physical" and self.pending_ai is not None:
                self._commit_ai_move()
            elif self.awaiting == "promotion":
                raise ValueError("Tell me which piece you promoted to.")
            elif self.staged_user is not None:
                self._commit_user_move(self.staged_user)
            elif len(self.candidates) == 1 and self.awaiting == "ambiguous":
                self._commit_user_move(self.candidates[0])
            elif self.candidates and self.awaiting == "ambiguous":
                raise ValueError("Choose one of the candidate moves.")
            else:
                raise ValueError("There is nothing waiting to confirm.")
            return self.public_state()

    def choose_candidate(self, uci: str) -> dict:
        with self._lock:
            move = self._uci_on_board(uci)
            if self.awaiting not in {"ambiguous", "user", "promotion"}:
                raise ValueError("No candidate list is open.")
            allowed = self.candidates or list(self.board.legal_moves)
            if move not in allowed and move not in self.board.legal_moves:
                raise ValueError("That move is not legal in the confirmed position.")
            if self.awaiting == "promotion" and move not in self.candidates:
                raise ValueError("Choose one of the promotion pieces.")
            self._commit_user_move(move)
            return self.public_state()

    def correct_move(self, text: str) -> dict:
        with self._lock:
            if self.pending_ai is not None or self.awaiting in {"ai_physical", "restore", "game_over"}:
                raise ValueError("Finish the pending instruction before correcting a move.")
            parsed = self._parse_move_text(text)
            if isinstance(parsed, list):
                self.candidates = parsed
                self.awaiting = "promotion"
                self._say(self._t("你想升变成什么棋子？", "Which piece did you promote to?"))
                return self.public_state()
            self._commit_user_move(parsed)
            return self.public_state()

    def promote(self, piece: str) -> dict:
        with self._lock:
            if self.awaiting != "promotion" or not self.candidates:
                raise ValueError("No promotion is waiting.")
            letter = piece.lower()[:1]
            chosen = [move for move in self.candidates if move.promotion and chess.piece_symbol(move.promotion) == letter]
            if not chosen:
                raise ValueError("Choose queen, rook, bishop, or knight.")
            self._commit_user_move(chosen[0])
            return self.public_state()

    def set_difficulty(self, difficulty: str) -> dict:
        with self._lock:
            if difficulty not in self.config.levels:
                raise ValueError("Difficulty must be beginner, easy, medium, or hard.")
            self.difficulty = difficulty
            self._say(self._t(f"难度已调整为{self._level_zh(difficulty)}。", f"Difficulty is now {difficulty}."))
            return self.public_state()

    def set_mode(self, mode: str) -> dict:
        with self._lock:
            if mode not in {"opponent", "coach"}:
                raise ValueError("Mode must be opponent or coach.")
            self.mode = mode
            if mode == "opponent":
                self.comment = ""
            self._say(self._t(f"已切换到{self._mode_zh(mode)}模式，当前棋局不变。", f"Switched to {mode} mode. The position is unchanged."))
            return self.public_state()

    def set_comment_frequency(self, frequency: str) -> dict:
        with self._lock:
            if frequency not in {"off", "mistakes", "often"}:
                raise ValueError("Comment frequency must be off, mistakes, or often.")
            self.comment_frequency = frequency
            self._say(self._t(f"点评频率已设为{self._freq_zh(frequency)}。", f"Comments are set to {frequency}."))
            return self.public_state()

    def set_auto_commit(self, enabled: bool) -> dict:
        with self._lock:
            self.auto_commit = bool(enabled)
            if enabled:
                self._say(self._t("已开启自动确认：清晰的拍照走子会直接落子。", "Confident camera moves will commit."))
            else:
                self._say(self._t("已关闭自动确认：拍照走子会先等待你确认。", "Camera moves wait for confirmation."))
            return self.public_state()

    def hint(self) -> dict:
        with self._lock:
            self._say(self._hint_sentence())
            return self.public_state()

    def repeat(self) -> dict:
        with self._lock:
            if self.pending_ai is not None:
                self._say(self.last_ai_speech or announce_move(self.board, self.pending_ai, lang=self.config.language))
            elif self.last_ai_speech:
                self._say(self.last_ai_speech)
            else:
                self._say(self._t("我还没有走过棋。", "I have not played a move yet."))
            return self.public_state()

    def takeback(self, plies: int) -> dict:
        with self._lock:
            if self.awaiting == "game_over":
                self.awaiting = "user"
            self._takeback_unlocked(int(plies))
            return self.public_state()

    def handle_text(self, text: str) -> dict:
        with self._lock:
            command = parse_command(text)
            if command:
                self._dispatch_locked(command, text)
            else:
                self._say(self._converse(text))
            return self.public_state()

    def check_move(self) -> dict:
        with self._lock:
            if self.last_frame is None:
                raise ValueError("Capture a frame first.")
            if self.config.deepseek_api_key.strip() or self.config.openai_api_key.strip() or self.config.llm_provider in {"gemini", "deepseek"}:
                self._button_look(self.last_frame)
            else:
                self._observe_locked(self.last_frame, force=True)
            return self.public_state()

    def set_corners(self, corners: list[list[float]]) -> dict:
        with self._lock:
            if len(corners) != 4:
                raise ValueError("Mark a1, then h1, then h8, then a8.")
            points = [(float(point[0]), float(point[1])) for point in corners]
            self.calibration = BoardCalibration(corners=points, warp_size=self.config.warp_size)
            self._save_calibration()
            self._say(
                self._t(
                    "角点已保存，方格已标好。确认对齐后保存初始开局参考图即可。",
                    "Corners saved. The squares are labeled. Save the starting position when it looks right.",
                )
            )
            return self.public_state()

    def save_reference(self, image: np.ndarray) -> dict:
        with self._lock:
            if self.calibration is None:
                raise ValueError("Mark the four corners and a1 first.")
            if self.board.board_fen() != chess.STARTING_BOARD_FEN or self.pending_ai is not None:
                raise ValueError("Start a new game from the opening position before saving the reference.")
            self.calibration.fit_reference(image)
            warped = self.calibration.warp(image)
            self.reference_image = warped
            self.last_confirmed_image = warped.copy()
            self.last_frame = image
            self.image_aligned = True
            if self.settle:
                self.settle.clear()
            self._save_calibration()
            image_path = self.data_dir / "reference.png"
            cv2.imwrite(str(image_path), warped)
            self._say(
                self._t(
                    "初始开局参考图已保存，可以开始下棋了。",
                    "Reference saved from the starting position. You can play.",
                )
            )
            return self.public_state()

    def preview_frame(self, image: np.ndarray) -> dict:
        with self._lock:
            self.last_frame = image
            return self.public_state()

    def observe_image(self, image: np.ndarray, force: bool = False) -> dict:
        with self._lock:
            self._observe_locked(image, force=force)
            return self.public_state()

    def overlay_jpeg(self) -> bytes | None:
        with self._lock:
            if self.last_frame is None or self.calibration is None:
                return None
            drawn = draw_overlay(self.last_frame, self.calibration)
            ok, encoded = cv2.imencode(".jpg", drawn)
            if not ok:
                return None
            return encoded.tobytes()

    def save_game(self) -> dict:
        with self._lock:
            payload = self._snapshot()
            path = self.data_dir / "games" / f"{payload['id']}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            self._say(f"Game {payload['id']} saved.")
            state = self.public_state()
            state["saved_id"] = payload["id"]
            return state

    def list_games(self) -> list[dict]:
        folder = self.data_dir / "games"
        if not folder.exists():
            return []
        found = []
        for path in sorted(folder.glob("*.json"), reverse=True):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            found.append({"id": raw.get("id", path.stem), "fen": raw.get("fen", ""), "mode": raw.get("mode", "")})
        return found

    def load_game(self, game_id: str) -> dict:
        with self._lock:
            cleaned_id = game_id.strip()
            if not cleaned_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cleaned_id):
                raise ValueError("Invalid saved game id.")
            games_dir = (self.data_dir / "games").resolve()
            path = (games_dir / f"{cleaned_id}.json").resolve()
            if not path.is_relative_to(games_dir) or not path.exists():
                raise ValueError("That saved game was not found.")
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or "fen" not in raw:
                    raise ValueError("Saved game file is corrupted.")
            except (json.JSONDecodeError, OSError) as exc:
                raise ValueError("Saved game file could not be read.") from exc
            current = self.board.copy(stack=False)
            if self.pending_ai is not None:
                current.push(self.pending_ai)
            self._apply_snapshot(raw)
            target = self._board_after_pending() if self.pending_ai is not None else self.board
            self.restore_text = restore_instructions(current, target)
            if current.board_fen() == target.board_fen():
                self.restore_text = ""
                self._say(self._t(f"已恢复棋局 {cleaned_id}。", f"Resumed game {cleaned_id}."))
            else:
                self.awaiting = "restore"
                self.image_aligned = False
                self._say("Resumed. " + self.restore_text)
            return self.public_state()

    def accept_voice(self, transcript: str, audio: bytes | None = None) -> dict:
        started = time.perf_counter()
        with self._lock:
            if self.listening_paused:
                raise ValueError("Listening is paused while a reply plays.")
            if self._takeback_offer:
                self._answer_takeback(transcript)
            elif self.button_phase in {"ask_color", "ask_level"}:
                self._take_setup_answer(transcript)
            else:
                self._dispatch_or_converse(transcript)
            elapsed = (time.perf_counter() - started) * 1000
            self.last_voice_ms = elapsed
            logger.info("voice_reply_latency_ms=%.1f heard=%r", elapsed, transcript[:80])
            return self.public_state()

    def set_volume(self, volume: int) -> dict:
        with self._lock:
            self.volume = max(0, min(100, int(volume)))
            return self.public_state()

    def playback_finished(self) -> dict:
        with self._lock:
            self.listening_paused = False
            self.device.play_done()
            if self._restart_after_playback:
                text = self._restart_after_playback
                self._restart_after_playback = ""
                self._ask_and_listen(text)
                return self.public_state()
            if self._listen_after_speech:
                self._listen_after_speech = False
                self.device.request_record()
            return self.public_state()

    def expects_setup_answer(self) -> bool:
        return self.button_phase in {"ask_color", "ask_level"} or self._takeback_offer

    def on_button(self, hold: bool = False) -> dict:
        """A press with no picture. Setup speaks immediately. A game asks for a photo."""
        with self._lock:
            if self._takeback_offer:
                self._ask_and_listen(
                    self._t("请说“悔棋”或“继续”。", "Say yes to take it back, or no to keep going.")
                )
                return {"action": "idle"}
            if hold:
                return self._restart_from_button_locked()
            if self.button_phase == "play" or self.pending_ai is not None or self.history:
                self.button_phase = "play"
                return {"action": "capture"}
            if self.button_phase == "idle":
                self.button_phase = "ask_color"
                self._ask_and_listen(
                    self._t("你好！你想执白还是执黑？", "Hello. Do you want to play white or black?")
                )
            return {"action": "idle"}

    def _restart_from_button_locked(self) -> dict:
        self.board = chess.Board()
        self.history = []
        self.pending_ai = None
        self.staged_user = None
        self.candidates = []
        self.comment = ""
        self.restore_text = ""
        self.hint_stage = 0
        self.last_user_before = None
        self.last_user_move = None
        self.awaiting = "user"
        self.game_id = uuid.uuid4().hex[:8]
        self.button_phase = "ask_color"
        self._opening_photo = False
        self._listen_after_speech = False
        msg = self._t("新开一局，你想执白还是执黑？", "New game. Do you want to play white or black?")
        if self.device.playback_active or self.device.action == "play":
            self._restart_after_playback = msg
            return {"action": "idle"}
        self._ask_and_listen(msg)
        return {"action": "idle"}

    def on_button_frame(self, image: np.ndarray) -> dict:
        with self._lock:
            if self.button_phase == "need_reference":
                self._accept_opening_photo(image)
            elif self.button_phase != "play":
                if self.button_phase == "idle":
                    self._ask_and_listen(
                        self._t("你想执白还是执黑？", "Do you want to play white or black?")
                    )
                    self.button_phase = "ask_color"
            else:
                self._button_look(image)
            return self.public_state()

    def _ask_and_listen(self, text: str) -> None:
        self._listen_after_speech = True
        self._say(text)

    def _take_setup_answer(self, transcript: str) -> None:
        ask_color = self._t("请说“执白”或“执黑”。", "Say white or black.")
        ask_level = self._t(
            "请选择难度：新手、简单、中等，还是困难？",
            "Say beginner, easy, medium, or hard.",
        )
        if heard_setup_list(transcript):
            if self.button_phase == "ask_level":
                self._ask_and_listen(ask_level)
            else:
                self._ask_and_listen(ask_color)
            return
        if self.button_phase == "ask_color":
            color = heard_color(transcript)
            if color is None:
                self._ask_and_listen(ask_color)
                return
            self.setup_color = color
            self.button_phase = "ask_level"
            self._ask_and_listen(
                self._t(
                    "请选择难度：新手、简单、中等，还是困难？",
                    "Choose beginner, easy, medium, or hard.",
                )
            )
            return
        if self.button_phase == "ask_level":
            level = heard_level(transcript)
            if level is None:
                self._ask_and_listen(ask_level)
                return
            self.setup_level = level
            self._begin_button_game()

    def _begin_button_game(self) -> None:
        self.board = chess.Board()
        self.user_color = COLORS[self.setup_color or "white"]
        self.difficulty = self.setup_level or "medium"
        self.mode = "coach"
        self.comment_frequency = "often"
        self.history = []
        self.pending_ai = None
        self.staged_user = None
        self.candidates = []
        self.comment = ""
        self.restore_text = ""
        self.hint_stage = 0
        self.awaiting = "user"
        self.image_aligned = False
        self.game_id = uuid.uuid4().hex[:8]
        self.button_phase = "play"
        self._listen_after_speech = False
        self._opening_photo = False
        color = "white" if self.user_color == chess.WHITE else "black"
        color_zh = "白" if self.user_color == chess.WHITE else "黑"
        if self.user_color == chess.BLACK:
            self._start_ai_turn(
                prefix=self._t(
                    f"你执{color_zh}，{self._level_zh(self.difficulty)}难度。",
                    f"You play {color} on {self.difficulty}. ",
                )
            )
            return
        self._say(
            self._t(
                f"你执{color_zh}，{self._level_zh(self.difficulty)}难度，请走棋。",
                f"You play {color} on {self.difficulty}. Your move.",
            )
        )

    def _accept_opening_photo(self, image: np.ndarray, speak: bool = True) -> None:
        if self.config.llm_provider in {"gemini", "deepseek"}:
            self.last_frame = image
            text = self.conversation.see_board(self._jpeg(image), self.board.fen(), self._expected_move())
            seen = explain_position(self.board, self.pending_ai, text)
            if seen.status == "unchanged" and self.board.board_fen() == chess.STARTING_BOARD_FEN:
                if speak:
                    color = "white" if self.user_color == chess.WHITE else "black"
                    color_zh = "白" if self.user_color == chess.WHITE else "黑"
                    self._say(
                        self._t(
                            f"看到初始棋局了，你执{color_zh}，请走棋。",
                            f"I see the starting position. You play {color}. Your move.",
                        )
                    )
                return
            if seen.status in {"unique", "reply_only", "promotion", "ambiguous"}:
                self._apply_seen_position(text)
                return
            if speak:
                self._say(
                    self._t(
                        "照片里没看清棋子，请让整个棋盘完整入镜后再按一次。",
                        "I looked at the picture and could not read the pieces. Show the whole board and press again.",
                    )
                )
            return
        if self.calibration is None:
            found = calibrate_starting_view(image, self.config.warp_size)
            if found is None:
                if speak:
                    self._say(
                        self._t(
                            "还没看清初始棋局，请让整个棋盘入镜后再按一次。",
                            "I can't see the starting position. Show the whole board, then press again.",
                        )
                    )
                return
            self.calibration = found
        else:
            try:
                self.calibration.fit_reference(image)
            except ValueError:
                if speak:
                    self._say(
                        self._t(
                            "看到棋盘了，请把棋子摆成开局初始位置后再按一次。",
                            "I see the board. Set the pieces to the starting position and press again.",
                        )
                    )
                return
        warped = self.calibration.warp(image)
        self.reference_image = warped
        self.last_confirmed_image = warped.copy()
        self.last_frame = image
        self.image_aligned = True
        if self.settle:
            self.settle.clear()
        self._save_calibration()
        image_path = self.data_dir / "reference.png"
        cv2.imwrite(str(image_path), warped)
        self.button_phase = "play"
        if not speak:
            return
        color = "white" if self.user_color == chess.WHITE else "black"
        color_zh = "白" if self.user_color == chess.WHITE else "黑"
        if self.user_color == chess.BLACK:
            self._start_ai_turn(
                prefix=self._t(
                    f"你执{color_zh}，{self._level_zh(self.difficulty)}难度。",
                    f"You play {color} on {self.difficulty}. ",
                )
            )
            return
        self.awaiting = "user"
        self._say(
            self._t(
                f"你执{color_zh}，{self._level_zh(self.difficulty)}难度，请走棋。",
                f"You play {color} on {self.difficulty}. Your move.",
            )
        )

    def _calibrate_from_picture(self, image: np.ndarray) -> bool:
        found = calibrate_starting_view(image, self.config.warp_size)
        if found is None:
            self._say(
                self._t(
                    "第一步前需要先把棋子摆回初始位置，放好后再按一次。",
                    "I need the pieces at the start before the first move. Put the piece back and press again.",
                )
            )
            return False
        self.calibration = found
        warped = self.calibration.warp(image)
        self.reference_image = warped
        self.last_confirmed_image = warped.copy()
        self.last_frame = image
        self.image_aligned = True
        if self.settle:
            self.settle.clear()
        self._save_calibration()
        cv2.imwrite(str(self.data_dir / "reference.png"), warped)
        return True

    def _expected_move(self) -> str:
        if self.pending_ai is None:
            return ""
        return f"{chess.square_name(self.pending_ai.from_square)}-{chess.square_name(self.pending_ai.to_square)}"

    def _jpeg(self, image: np.ndarray) -> bytes:
        ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ok:
            return b""
        return encoded.tobytes()

    def _apply_seen_position(self, text: str) -> None:
        seen = explain_position(self.board, self.pending_ai, text)
        if seen.status == "unreadable":
            self._say(
                self._t(
                    "照片里没看清棋子，请让整个棋盘完整入镜后再按一次。",
                    "I looked at the picture and could not read the pieces. Show the whole board and press again.",
                )
            )
            return
        if seen.status == "unchanged":
            if self.pending_ai is not None:
                self._say(
                    self._t(
                        "还没看到我要求移走的那个棋子，请先帮我走好再按一次。",
                        "I do not see the piece I asked for yet. Place it, then press again.",
                    )
                )
                return
            if self.board.board_fen() == chess.STARTING_BOARD_FEN and not self.board.move_stack:
                self._say(self._t("看到初始棋局了，请走棋。", "I see the starting position. Your move."))
                return
            self._say(self._t("还没看到新的走子变化。", "I do not see a new move yet."))
            return
        if seen.status == "reply_only":
            self._commit_ai_move(from_camera=True, announce=False)
            if self.awaiting != "game_over":
                self._say(
                    self._t(
                        "看到我的棋子了，轮到你走，走完按一下按键。",
                        "I see my piece. Make your move, then press the button.",
                    )
                )
            return
        if seen.status == "unique" and seen.move is not None:
            if self.pending_ai is not None:
                self._commit_ai_move(from_camera=True, announce=False)
            if self.awaiting != "game_over":
                self._commit_user_move(seen.move, from_camera=True)
            return
        if seen.status == "promotion":
            self.candidates = seen.moves
            self.awaiting = "promotion"
            self._say(self._t("你想升变成什么棋子？", "Which piece did you promote to?"))
            return
        if seen.status == "ambiguous":
            scratch = self.board.copy(stack=False)
            if self.pending_ai is not None and self.pending_ai in scratch.legal_moves:
                scratch.push(self.pending_ai)
            names = ", ".join(scratch.san(move) for move in seen.moves)
            self._say(
                self._t(
                    f"看到不止一种可能的走法：{names}。",
                    f"I see more than one possible move: {names}.",
                )
            )
            return
        self._say(
            self._t(
                "看到棋盘了，但这步局面和规则对不上，请放稳棋子后再按一次。",
                "I can see the board, but that position is not one legal move from here. Press again after the pieces are settled.",
            )
        )

    def _button_look(self, image: np.ndarray) -> None:
        started = time.perf_counter()
        self.last_frame = image
        if self.config.llm_provider in {"gemini", "deepseek"}:
            text = self.conversation.see_board(self._jpeg(image), self.board.fen(), self._expected_move())
            self._apply_seen_position(text)
            self.last_vision_ms = (time.perf_counter() - started) * 1000
            logger.info("vision_latency_ms=%.1f status=gemini", self.last_vision_ms)
            return
        if self.calibration is None or not self.calibration.reference_saved:
            if not self._calibrate_from_picture(image):
                self.last_vision_ms = (time.perf_counter() - started) * 1000
                return
        observation = observe_frame(
            image,
            self.calibration,
            self.last_confirmed_image,
            self.config,
            settled=True,
            large_change_ok=True,
        )
        if observation.status != "ok":
            if observation.message:
                self._say(observation.message)
            self.last_vision_ms = (time.perf_counter() - started) * 1000
            return
        if self.pending_ai is not None:
            decision = decide_after_reply(self.board, self.pending_ai, observation, self.config)
            if decision.status == "reply_only":
                self._adopt_frame(observation)
                self._commit_ai_move(from_camera=True, announce=False)
                if self.awaiting != "game_over":
                    self._say(
                        self._t(
                            "看到我的棋子了，轮到你走，走完按一下按键。",
                            "I see my piece. Make your move, then press the button.",
                        )
                    )
            elif decision.status == "unique" and decision.moves:
                self._adopt_frame(observation)
                self._commit_ai_move(from_camera=True, announce=False)
                if self.awaiting != "game_over":
                    self._commit_user_move(decision.moves[0], from_camera=True)
            elif decision.status == "promotion":
                self._adopt_frame(observation)
                self._commit_ai_move(from_camera=True, announce=False)
                if self.awaiting == "game_over":
                    self.last_vision_ms = (time.perf_counter() - started) * 1000
                    return
                self.candidates = decision.moves
                self.awaiting = "promotion"
                self._say(decision.message)
            elif decision.status == "ambiguous":
                scratch = self.board.copy(stack=False)
                scratch.push(self.pending_ai)
                names = ", ".join(scratch.san(move) for move in decision.moves)
                self._say(
                    self._t(
                        f"看到不止一种可能的走法：{names}。",
                        f"I see more than one possible move: {names}.",
                    )
                )
            else:
                self._say(
                    decision.message
                    or self.last_ai_speech
                    or self._t("请先把我要求的棋子摆好，再按一下按键。", "Place the piece I asked for, then press the button.")
                )
        else:
            decision = decide_move(self.board, observation, self.config)
            if decision.status == "unique" and decision.moves:
                self._adopt_frame(observation)
                self._commit_user_move(decision.moves[0], from_camera=True)
            elif decision.status == "promotion":
                self.candidates = decision.moves
                self.awaiting = "promotion"
                self._say(decision.message)
            elif decision.status == "unchanged":
                self._say(self._t("还没看到新的走子变化。", "I do not see a new move yet."))
            elif decision.message:
                self._say(decision.message)
        self.last_vision_ms = (time.perf_counter() - started) * 1000
        logger.info("vision_latency_ms=%.1f status=button", self.last_vision_ms)

    def public_state(self) -> dict:
        with self._lock:
            return self._public_state_unlocked()

    def _public_state_unlocked(self) -> dict:
        arrow_move = self.pending_ai
        if arrow_move is None and self.board.move_stack:
            arrow_move = self.board.peek()
        labels = self.calibration.label_points() if self.calibration else []
        return {
            "fen": self.board.fen(),
            "moves": self._san_history(),
            "turn": "white" if self.board.turn == chess.WHITE else "black",
            "user_color": "white" if self.user_color == chess.WHITE else "black",
            "mode": self.mode,
            "difficulty": self.difficulty,
            "comment_frequency": self.comment_frequency,
            "awaiting": self.awaiting,
            "speech": self.speech,
            "comment": self.comment if self.mode == "coach" else "",
            "pending_ai": self._move_payload(self.pending_ai),
            "staged_user": self._move_payload(self.staged_user),
            "candidates": [self._move_payload(move) for move in self.candidates],
            "restore_instructions": self.restore_text,
            "arrow": None
            if arrow_move is None
            else {"from": chess.square_name(arrow_move.from_square), "to": chess.square_name(arrow_move.to_square)},
            "game_over": self.board.is_game_over(),
            "auto_commit": self.auto_commit,
            "calibrated": self.calibration is not None,
            "reference_saved": bool(self.calibration and self.calibration.reference_saved),
            "labels": labels,
            "legal": [move.uci() for move in self.board.legal_moves] if self._user_can_move() else [],
            "engine": {"backend": self.engine.backend, "notice": self.engine.notice},
            "llm": self.conversation.status(),
            "device": self.device.status(),
            "listening_paused": self.listening_paused,
            "play_on_laptop": self._screen_play(),
            "utterance_id": self.utterance_id,
            "volume": self.volume,
            "has_audio": self.tts_wav is not None,
            "latency": {"vision_ms": self.last_vision_ms, "voice_ms": self.last_voice_ms},
            "can_move": self._user_can_move(),
            "game_id": self.game_id,
        }

    def _dispatch_or_converse(self, text: str) -> None:
        command = parse_command(text)
        if command:
            self._dispatch_locked(command, text)
        else:
            self._say(self._converse(text))

    def _dispatch_locked(self, command: dict, original: str) -> None:
        action = command["action"]
        if action == "difficulty":
            self.difficulty = command["difficulty"]
            self._say(self._t(f"难度已调整为{self._level_zh(self.difficulty)}。", f"Difficulty is now {self.difficulty}."))
        elif action == "mode":
            self.mode = command["mode"]
            if self.mode == "opponent":
                self.comment = ""
            self._say(self._t(f"已切换到{self._mode_zh(self.mode)}模式，当前棋局不变。", f"Switched to {self.mode} mode. The position is unchanged."))
        elif action == "hint":
            self._say(self._hint_sentence())
        elif action == "repeat":
            if self.pending_ai is not None:
                self._say(self.last_ai_speech or announce_move(self.board, self.pending_ai, lang=self.config.language))
            else:
                self._say(self.last_ai_speech or self._t("我还没有走过棋。", "I have not played a move yet."))
        elif action == "takeback":
            # takeback acquires the lock; call the inner path instead.
            self._takeback_unlocked(int(command["plies"]))
        elif action == "check":
            if self.last_frame is None:
                self._say(self._t("请先拍一张棋盘照片，再让我帮你核对走法。", "Capture a frame, then ask me to check the move."))
            else:
                self._observe_locked(self.last_frame, force=True)
        elif action == "confirm":
            try:
                if self.awaiting == "restore":
                    self._finish_restore(by_camera=False)
                elif self.pending_ai is not None:
                    self._commit_ai_move()
                elif self.staged_user is not None:
                    self._commit_user_move(self.staged_user)
                elif len(self.candidates) == 1:
                    self._commit_user_move(self.candidates[0])
                else:
                    self._say(self._t("目前没有等待确认的走法。", "There is nothing waiting to confirm."))
            except ValueError as exc:
                self._say(str(exc))
        elif action == "promotion":
            if self.awaiting != "promotion":
                self._say(self._t("当前没有需要升变的兵。", "No promotion is waiting."))
            else:
                try:
                    letter = command["piece"]
                    chosen = [
                        move
                        for move in self.candidates
                        if move.promotion and chess.piece_symbol(move.promotion) == letter
                    ]
                    if not chosen:
                        self._say(self._t("请选择升变为后、车、象或马。", "Choose queen, rook, bishop, or knight."))
                    else:
                        self._commit_user_move(chosen[0])
                except ValueError as exc:
                    self._say(str(exc))
        elif action == "why":
            self._say(self._why_sentence())
        elif action == "threat":
            self._say(self._threat_sentence(command["side"]))
        elif action == "what_if_pawn":
            self._say(self._what_if_pawn())
        elif action == "what_if":
            self._say(self._what_if(command["move"]))
        else:
            self._say(self._converse(original))

    def _takeback_unlocked(self, plies: int) -> None:
        plies = 2 if plies >= 2 else 1
        physical = self.board.copy(stack=False)
        consumed = 0
        if self.pending_ai is not None:
            physical.push(self.pending_ai)
            self.pending_ai = None
            consumed = 1
        remaining = plies - consumed
        if remaining > 0 and self.board.move_stack:
            steps = min(remaining, len(self.board.move_stack))
            for _ in range(steps):
                self.board.pop()
                if self.history:
                    self.history.pop()
            consumed += steps
        self.staged_user = None
        self.candidates = []
        self.hint_stage = 0
        self.comment = ""
        if consumed == 0:
            self._say(self._t("目前没有可以悔的棋。", "There is no move to take back."))
            return
        self.restore_text = restore_instructions(physical, self.board, lang=self.config.language)
        self.awaiting = "restore"
        self.image_aligned = False
        prefix = self._t("我撤回刚才这步。", "I am taking back my move. ") if plies == 1 else ""
        self._say(prefix + self.restore_text)

    def _observe_locked(self, image: np.ndarray, force: bool) -> None:
        started = time.perf_counter()
        self.last_frame = image
        if self.button_phase == "need_reference" or self._opening_photo:
            quiet = self._opening_photo
            self._opening_photo = False
            self._accept_opening_photo(image, speak=not quiet)
            self.last_vision_ms = (time.perf_counter() - started) * 1000
            return "opening"
        if self.calibration is None or not self.calibration.reference_saved:
            self.last_vision_ms = (time.perf_counter() - started) * 1000
            logger.info("vision_latency_ms=%.1f status=no_reference", self.last_vision_ms)
            if force:
                self._say(
                    self._t(
                        "还看不到棋盘，请让整个棋盘入镜后再按一次。",
                        "I can't see the board yet. Show the whole board, then press again.",
                    )
                )
            return
        assert self.settle is not None
        warped = self.calibration.warp(image)
        settled = True if force else self.settle.push(warped)
        observation = observe_frame(
            image,
            self.calibration,
            self.last_confirmed_image,
            self.config,
            settled=settled or force,
            large_change_ok=not self.image_aligned or self.awaiting == "restore",
        )
        status = observation.status
        if observation.status in {"blur", "blocked"}:
            self._say(observation.message)
        elif self.awaiting == "restore":
            status = self._observe_restore(observation)
        elif not self.image_aligned:
            status = self._recover_unaligned(observation, force)
        elif self.pending_ai is not None:
            status = self._observe_pending(observation)
        elif self.awaiting in {"user", "ambiguous", "promotion"}:
            status = self._observe_user_move(observation, force)
        elapsed = (time.perf_counter() - started) * 1000
        self.last_vision_ms = elapsed
        logger.info("vision_latency_ms=%.1f status=%s", elapsed, status)

    def _adopt_frame(self, observation: Observation) -> None:
        if observation.warped is not None:
            self.last_confirmed_image = observation.warped.copy()
        self.image_aligned = True

    def _moves_matching_occupancy(self, observation: Observation) -> list[chess.Move]:
        found: list[chess.Move] = []
        for move in self.board.legal_moves:
            after = self.board.copy(stack=False)
            after.push(move)
            if occupancy_matches(after, observation.occupancy):
                found.append(move)
        return found

    def _recover_unaligned(self, observation: Observation, force: bool) -> str:
        if observation.status == "settling" and not force:
            return "settling"
        if observation.status not in {"ok", "no_baseline"} or not observation.occupancy:
            if force and observation.message:
                self._say(observation.message)
            return observation.status
        if occupancy_matches(self.board, observation.occupancy):
            self._adopt_frame(observation)
            return "aligned"
        if self.pending_ai is not None:
            after = self.board.copy(stack=False)
            after.push(self.pending_ai)
            if occupancy_matches(after, observation.occupancy):
                self._adopt_frame(observation)
                self._commit_ai_move(from_camera=True)
                return "ai_verified"
        if self.board.turn == self.user_color and self.awaiting in {"user", "ambiguous", "promotion"}:
            matches = self._moves_matching_occupancy(observation)
            promotions = [move for move in matches if move.promotion]
            if len(promotions) > 1 and len({(move.from_square, move.to_square) for move in promotions}) == 1:
                self.candidates = promotions
                self.awaiting = "promotion"
                self._say(self._t("你想升变成什么棋子？", "Which piece did you promote to?"))
                return "promotion"
            if len(matches) == 1 and self.auto_commit:
                self._adopt_frame(observation)
                self._commit_user_move(matches[0], from_camera=True)
                return "committed"
            if matches:
                self.candidates = matches[:4]
                self.staged_user = matches[0] if len(matches) == 1 else None
                self.awaiting = "ambiguous"
                names = ", ".join(self.board.san(move) for move in self.candidates)
                self._say(
                    self._t(
                        f"看到可能是：{names}，请确认你走的哪一步。",
                        f"I see {names}. Confirm the move you played.",
                    )
                )
                return "ambiguous"
        if force:
            self._say(
                self._t(
                    "这张照片和当前确认的局面还对不上。",
                    "That frame does not match the confirmed position yet.",
                )
            )
        return "waiting_alignment"

    def _observe_restore(self, observation: Observation) -> str:
        if observation.status != "ok":
            if observation.message:
                self._say(observation.message)
            return observation.status
        if occupancy_matches(self.board, observation.occupancy):
            if observation.warped is not None:
                self.last_confirmed_image = observation.warped.copy()
            self._finish_restore(by_camera=True)
            return "restored"
        self._say(self._t("棋子还没放回原位。", "The pieces are not back yet. ") + self.restore_text)
        return "restore_waiting"

    def _observe_pending(self, observation: Observation) -> str:
        if observation.status != "ok" or self.pending_ai is None:
            if observation.message and observation.status in {"blur", "blocked", "inconsistent"}:
                self._say(observation.message)
            return observation.status
        decision = decide_move(self.board, observation, self.config)
        if decision.status == "unique" and decision.moves and decision.moves[0] == self.pending_ai:
            if observation.warped is not None:
                self.last_confirmed_image = observation.warped.copy()
            self._commit_ai_move(from_camera=True)
            return "ai_verified"
        if decision.status == "unique" and decision.moves:
            self._say(self._mismatch_sentence(decision.moves[0]))
            return "mismatch"
        if decision.status in {"ambiguous", "promotion"} and self.pending_ai not in decision.moves:
            if decision.moves:
                self._say(self._mismatch_sentence(decision.moves[0]))
                return "mismatch"
        return decision.status

    def _observe_user_move(self, observation: Observation, force: bool) -> str:
        if observation.status != "ok":
            if force and observation.message:
                self._say(observation.message)
            return observation.status
        decision = decide_move(self.board, observation, self.config)
        if decision.status == "unchanged":
            if force:
                self._say(self._t("还没看到新的走子变化。", "I do not see a new move yet."))
            return "unchanged"
        if decision.status == "inconsistent":
            self._say(decision.message)
            return "inconsistent"
        if decision.status == "promotion":
            self.candidates = decision.moves
            self.awaiting = "promotion"
            self._say(decision.message)
            return "promotion"
        if decision.status == "ambiguous" or (decision.status == "unique" and not self.auto_commit):
            self.candidates = decision.moves
            self.staged_user = decision.moves[0] if len(decision.moves) == 1 else None
            self.awaiting = "ambiguous"
            if len(decision.moves) == 1:
                san = self.board.san(decision.moves[0])
                self._say(self._t(f"看到你走了 {san}，请确认是不是这步。", f"I see {san}. Confirm if that is the move."))
            else:
                names = ", ".join(self.board.san(move) for move in decision.moves)
                self._say(
                    self._t(
                        f"看到不止一种可能的走法：{names}。",
                        f"I see more than one possible move: {names}.",
                    )
                )
            return decision.status
        if decision.status == "unique" and decision.moves:
            if observation.warped is not None:
                self.last_confirmed_image = observation.warped.copy()
            self._commit_user_move(decision.moves[0], from_camera=True)
            return "committed"
        return decision.status

    def _commit_user_move(self, move: chess.Move, from_camera: bool = False) -> None:
        if move not in self.board.legal_moves:
            raise ValueError("That move is not legal in the confirmed position.")
        before = self.board.copy(stack=False)
        cp_before = None
        best_san = before.san(move)
        if self.mode == "coach" and self.comment_frequency != "off":
            lines = self.engine.analyze(before)
            cp_before = lines[0].cp if lines else self.engine.evaluate_cp(before)
            if lines:
                best_san = lines[0].san
        san = self.board.san(move)
        self.board.push(move)
        self.history.append(san)
        self.last_user_before = before.fen()
        self.last_user_move = move
        self.staged_user = None
        self.candidates = []
        self.hint_stage = 0
        self.image_aligned = from_camera
        cp_after = self.engine.evaluate_cp(self.board) if cp_before is not None else None
        self._comment_after(before, move, cp_before, best_san, cp_after=cp_after)
        drop = self._player_drop(before, cp_before, cp_after=cp_after)
        very_bad = self.mode == "coach" and drop >= max(300, self.config.mistake_cp * 2)
        if very_bad and not self.board.is_game_over() and self.board.turn != self.user_color:
            self._takeback_offer = True
            self.comment = self._friendly_reaction(before, san, best_san, cp_before, ask_takeback=True, cp_after=cp_after)
            self._ask_and_listen(self.comment)
            return
        if self.board.is_game_over():
            self.awaiting = "game_over"
            self.pending_ai = None
            spoken = f"{self.comment} " if self.mode == "coach" and self.comment else ""
            self._say(spoken + result_sentence(self.board, self.user_color, lang=self.config.language))
            return
        if self.board.turn == self.user_color:
            self.awaiting = "user"
            self._say(self._friendly_reaction(before, san, best_san, cp_before, ask_takeback=False, cp_after=cp_after))
            return
        reaction = self._friendly_reaction(before, san, best_san, cp_before, ask_takeback=False, cp_after=cp_after)
        self.comment = reaction
        self._start_ai_turn(prefix=reaction)

    def _commit_ai_move(self, from_camera: bool = False, announce: bool = True) -> None:
        if self.pending_ai is None:
            raise ValueError("No engine move is waiting.")
        move = self.pending_ai
        san = self.board.san(move)
        self.board.push(move)
        self.history.append(san)
        self.pending_ai = None
        self.image_aligned = from_camera
        if self.board.is_game_over():
            self.awaiting = "game_over"
            self._say(result_sentence(self.board, self.user_color, lang=self.config.language))
            return
        self.awaiting = "user"
        if announce:
            self._say(self._t(f"看到了 {san}，轮到你了。", f"I see {san}. Your move."))

    def _start_ai_turn(self, prefix: str = "") -> None:
        lang = self.config.language
        move = self.engine.choose_move(self.board, self.difficulty)
        sentence = announce_move(self.board, move, lang=lang)
        self.last_ai_speech = sentence
        spoken = prefix
        if self._screen_play():
            san = self.board.san(move)
            self.board.push(move)
            self.history.append(san)
            self.pending_ai = None
            self.awaiting = "game_over" if self.board.is_game_over() else "user"
            if lang.lower().startswith("zh"):
                screen_line = sentence.replace("请把我的", "我走", 1)
                tail = result_sentence(self.board, self.user_color, lang=lang) if self.board.is_game_over() else "轮到你了。"
            else:
                screen_line = sentence.replace("Move my", "I play", 1)
                tail = result_sentence(self.board, self.user_color, lang=lang) if self.board.is_game_over() else "Your move."
            self._say(f"{spoken}{screen_line} {tail}")
            return
        self.pending_ai = move
        self.awaiting = "ai_physical"
        self._say((spoken + " " + sentence).strip())

    def _player_drop(self, before: chess.Board, cp_before: int | None, cp_after: int | None = None) -> int:
        if cp_before is None:
            return 0
        if cp_after is None:
            cp_after = self.engine.evaluate_cp(self.board)
        sign = 1 if self.user_color == chess.WHITE else -1
        return sign * (cp_before - cp_after)

    def _describe_move_zh(self, before: chess.Board, move: chess.Move, san: str) -> str:
        piece = before.piece_at(move.from_square)
        names = {
            chess.PAWN: "兵",
            chess.KNIGHT: "马",
            chess.BISHOP: "象",
            chess.ROOK: "车",
            chess.QUEEN: "后",
            chess.KING: "王",
        }
        tags: list[str] = []
        if before.is_castling(move):
            tags.append("王车易位保护王的安全")
        if before.gives_check(move):
            tags.append("将军")
        if before.is_capture(move):
            victim = before.piece_at(move.to_square)
            if victim is not None:
                tags.append(f"吃掉了对方的{names.get(victim.piece_type, '棋子')}")
            else:
                tags.append("吃子")
        if piece is not None:
            sq = chess.square_name(move.to_square)
            if piece.piece_type == chess.PAWN and sq in {"d4", "e4", "d5", "e5"}:
                tags.append("抢占中心")
            elif piece.piece_type in {chess.KNIGHT, chess.BISHOP}:
                start_rank = 0 if piece.color == chess.WHITE else 7
                if chess.square_rank(move.from_square) == start_rank:
                    tags.append(f"出动{names[piece.piece_type]}参与作战")
            elif piece.piece_type == chess.PAWN:
                tags.append("推进兵线打开线路")
        move_no = before.fullmove_number
        detail = "，".join(tags) if tags else "调整棋子位置"
        return f"第 {move_no} 回合，玩家走了 {san}（{detail}）"

    def _friendly_reaction(
        self,
        before: chess.Board,
        san: str,
        best_san: str,
        cp_before: int | None,
        ask_takeback: bool,
        cp_after: int | None = None,
    ) -> str:
        drop = self._player_drop(before, cp_before, cp_after=cp_after)
        pawns = abs(drop) / 100
        is_zh = self._is_zh()
        recent_note = ""
        if is_zh and self._recent_reactions:
            joined = "；".join(self._recent_reactions[-4:])
            recent_note = f"\n最近说过的点评（请换一种全新的说法和角度，不要重复）：{joined}"
        if ask_takeback:
            facts = (
                f"{self._describe_move_zh(before, before.parse_san(san), san)}。"
                f"这是一步比较大的失误，大约亏了 {pawns:.1f} 个兵，更好的选择是 {best_san}。"
                f"请用中文询问玩家是否要悔棋，等待对方回答是或否。"
                if is_zh
                else (
                    f"The player just played {san}. It is a serious mistake, about {pawns:.1f} pawns worse. "
                    f"A stronger move was {best_san}. Ask if they want to take it back, and wait for yes or no."
                )
            )
            fallback = (
                f"这步 {san} 风险很大，走 {best_san} 会更好。要悔棋吗？"
                if is_zh
                else f"{san} is a serious mistake. {best_san} was much safer. Want to take it back? Yes or no."
            )
        elif drop >= self.config.mistake_cp:
            facts = (
                f"{self._describe_move_zh(before, before.parse_san(san), san)}。"
                f"这步有些吃亏，大约亏了 {pawns:.1f} 个兵，更好的走法是 {best_san}。"
                f"请用通俗中文点出问题所在。{recent_note}"
                if is_zh
                else (
                    f"The player just played {san}. It is a poor choice, about {pawns:.1f} pawns worse. "
                    f"A stronger move was {best_san}. Say why in plain words."
                )
            )
            fallback = (
                f"这步 {san} 有点吃亏，走 {best_san} 会更好。"
                if is_zh
                else f"{san} leaves you worse off. {best_san} was the sturdier try."
            )
        else:
            facts = (
                f"{self._describe_move_zh(before, before.parse_san(san), san)}。"
                f"这是一步合理的走法（最佳参考：{best_san or san}）。"
                f"请顺着棋局意图自然地回应一句。{recent_note}"
                if is_zh
                else (
                    f"The player just played {san}. It is a reasonable move. "
                    f"Mention it casually in fresh wording."
                )
            )
            zh_fallbacks = [
                f"好，你走了 {san}。",
                f"明白，{san} 挺有想法。",
                f"嗯，我看到 {san} 了。",
                f"收到，{san}。",
            ]
            fallback = zh_fallbacks[len(self.history) % len(zh_fallbacks)] if is_zh else f"All right, {san}."
        spoken = (self.conversation.friendly_line(facts) or fallback).strip()
        if spoken:
            self._recent_reactions.append(spoken)
            if len(self._recent_reactions) > 6:
                self._recent_reactions = self._recent_reactions[-6:]
        return spoken

    def _answer_takeback(self, transcript: str) -> None:
        words = set(re.findall(r"[a-z']+", transcript.lower()))
        is_zh = self.config.language.lower().startswith("zh")
        if (words & {"no", "nope", "keep"}) or any(tok in transcript for tok in ("不要", "不用", "不悔", "继续", "保留", "算了")):
            self._takeback_offer = False
            self._start_ai_turn()
            return
        if (
            (words & {"yes", "yeah", "yep", "undo"})
            or "take it back" in transcript.lower()
            or any(tok in transcript for tok in ("是的", "好的", "悔棋", "撤回", "退回", "要悔", "好"))
        ):
            self._takeback_offer = False
            if self.board.move_stack:
                self.board.pop()
            if self.history:
                self.history.pop()
            self.awaiting = "user"
            self.pending_ai = None
            self._say("好的，请把棋子放回原位，重新走一步。" if is_zh else "Okay. Put the piece back. Your move.")
            return
        self._ask_and_listen(
            "请说“悔棋”或“继续”。" if is_zh else "Say yes to take it back, or no to keep going."
        )

    def _finish_restore(self, by_camera: bool) -> None:
        self.restore_text = ""
        self.image_aligned = by_camera
        if self.board.is_game_over():
            self.awaiting = "game_over"
            self._say(result_sentence(self.board, self.user_color, lang=self.config.language))
            return
        if self.board.turn != self.user_color:
            self._start_ai_turn(prefix=self._t("棋盘已恢复。", "The position is restored. "))
            return
        self.awaiting = "user"
        self._say(self._t("棋盘已恢复，请走棋。", "The position is restored. Your move."))

    def _comment_after(
        self,
        before: chess.Board,
        move: chess.Move,
        cp_before: int | None,
        best_san: str,
        cp_after: int | None = None,
    ) -> None:
        self.comment = ""
        if self.mode != "coach" or self.comment_frequency == "off":
            return
        if cp_before is None:
            return
        if cp_after is None:
            cp_after = self.engine.evaluate_cp(self.board)
        text = coach_comment(
            before,
            move,
            cp_before,
            cp_after,
            best_san,
            self.comment_frequency,
            self.config.mistake_cp,
            self.user_color,
            lang=self.config.language,
        )
        self.comment = text or ""

    def _hint_sentence(self) -> str:
        if self.board.turn != self.user_color or self.awaiting not in {"user", "ambiguous"}:
            return self._t("轮到你且棋子放稳后，再要提示吧。", "Hints wait until it is your turn and the board is settled.")
        lines = self.engine.analyze(self.board)
        if not lines:
            return self._t("当前局面暂时没有建议走法。", "I do not have a suggestion in this position.")
        self.hint_stage = min(3, self.hint_stage + 1)
        return hint_text(self.board, lines[0].move, self.hint_stage, lang=self.config.language)

    def _why_sentence(self) -> str:
        if self.last_user_before is None or self.last_user_move is None:
            return self._t("你先走一步棋，我再帮你和引擎走法对比。", "Play a move first, and I will compare it with the engine.")
        before = chess.Board(self.last_user_before)
        move = self.last_user_move
        lines = self.engine.analyze(before)
        if not lines:
            return self._t("没法分析这步之前的局面。", "I could not analyze the position before that move.")
        best = lines[0]
        played = before.san(move)
        if played == best.san:
            return self._t(
                f"这步 {played} 正好和引擎主线一致：{line_summary(before, best.pv)}。",
                f"{played} matches the engine line {line_summary(before, best.pv)}.",
            )
        after = before.copy(stack=False)
        after.push(move)
        reply = self.engine.analyze(after)
        if self._is_zh():
            reply_text = f"对手的最佳应对通常是 {reply[0].san}。" if reply else ""
            return f"你走了 {played}，更好的选择是 {best.san}，主线是 {line_summary(before, best.pv)}。{reply_text}"
        reply_text = f" The reply {reply[0].san} is the engine's idea." if reply else ""
        return (
            f"{played} was played instead of {best.san}. "
            f"The engine line was {line_summary(before, best.pv)}.{reply_text}"
        )

    def _threat_sentence(self, side: str) -> str:
        color = COLORS[side]
        side_zh = "白方" if side == "white" else "黑方"
        if self.board.turn == color:
            lines = self.engine.analyze(self.board)
            if not lines:
                return self._t(f"暂时没看到{side_zh}有强制手段。", f"I do not see a forcing move for {side}.")
            return self._t(
                f"{side_zh}可以走 {lines[0].san}，后续变化：{line_summary(self.board, lines[0].pv)}。",
                f"{side.title()} can play {lines[0].san}. The line runs {line_summary(self.board, lines[0].pv)}.",
            )
        lines = self.engine.analyze(self.board)
        if lines and len(lines[0].pv) >= 2:
            scratch = self.board.copy(stack=False)
            first = scratch.san(lines[0].pv[0])
            scratch.push(lines[0].pv[0])
            second = scratch.san(lines[0].pv[1])
            return self._t(
                f"在主线里，走出 {first} 后，{side_zh}可能会走 {second}。",
                f"In the main line, after {first}, {side.title()} can play {second}.",
            )
        return self._t(f"引擎主线里暂时没看到{side_zh}的直接威胁。", f"I do not see an immediate threat from {side} in the engine line.")

    def _what_if_pawn(self) -> str:
        captures = []
        for move in self.board.legal_moves:
            if not self.board.is_capture(move):
                continue
            if self.board.is_en_passant(move) or (
                self.board.piece_at(move.to_square) is not None
                and self.board.piece_at(move.to_square).piece_type == chess.PAWN
            ):
                captures.append(move)
        if self.board.move_stack:
            last = self.board.peek()
            preferred = [move for move in captures if move.to_square == last.to_square or self.board.is_en_passant(move)]
            if preferred:
                captures = preferred
        if not captures:
            return self._t("当前局面没有合法的兵吃子，棋局不变。", "I do not see a legal pawn capture in this position. The game is unchanged.")
        return self._hypothetical(captures[0])

    def _what_if(self, text: str) -> str:
        if "pawn" in text and "take" in text:
            return self._what_if_pawn()
        try:
            move = self.board.parse_san(text)
        except ValueError:
            try:
                move = chess.Move.from_uci(text.replace(" ", ""))
            except ValueError:
                return self._t("当前局面里找不到这步棋，棋局不变。", "I could not find that move in this position. The game is unchanged.")
            if move not in self.board.legal_moves:
                return self._t("这步棋在当前局面不合法，棋局不变。", "That move is not legal here. The game is unchanged.")
        return self._hypothetical(move)

    def _hypothetical(self, move: chess.Move) -> str:
        if move not in self.board.legal_moves:
            return self._t("这步棋在当前局面不合法，棋局不变。", "That move is not legal here. The game is unchanged.")
        scratch = self.board.copy(stack=False)
        san = scratch.san(move)
        scratch.push(move)
        lines = self.engine.analyze(scratch)
        if not lines:
            return self._t(f"如果走 {san}，棋局就结束了，当前实际局面不变。", f"If you play {san}, the game ends. The real position is unchanged.")
        return self._t(
            f"如果走 {san}，引擎后续会走 {line_summary(scratch, lines[0].pv)}，评估为白方 {lines[0].cp / 100:.1f} 个兵，实际局面不变。",
            (
                f"If you play {san}, the engine continues {line_summary(scratch, lines[0].pv)}. "
                f"The evaluation is {lines[0].cp / 100:.1f} pawns for White. The real game is unchanged."
            ),
        )

    def _converse(self, question: str) -> str:
        lines = [] if self.board.is_game_over() else self.engine.analyze(self.board)
        cloud = self.conversation.ask(self.board, self._san_history(), question, lines)
        if cloud:
            return cloud
        if lines:
            return self._t(
                f"根据引擎计算，当前主线是 {line_summary(self.board, lines[0].pv)}。",
                f"I am answering from the engine. The main line is {line_summary(self.board, lines[0].pv)}.",
            )
        return self._t("没有大模型我也可以继续陪你下棋和给提示。", "I can keep playing and hinting without a language model.")

    def _mismatch_sentence(self, observed: chess.Move) -> str:
        assert self.pending_ai is not None
        wrong = self.board.copy(stack=False)
        wrong_name = wrong.san(observed)
        wrong.push(observed)
        restore = restore_instructions(wrong, self.board, lang=self.config.language)
        expected = announce_move(self.board, self.pending_ai, lang=self.config.language)
        return self._t(
            f"这看起来像是 {wrong_name}，不是我要走的棋。{restore}然后{expected}",
            f"That looks like {wrong_name}, which is not my move. {restore} Then {expected}",
        )

    def _parse_move_text(self, text: str) -> chess.Move | list[chess.Move]:
        cleaned = text.strip()
        try:
            move = self.board.parse_san(cleaned)
            return move
        except ValueError:
            pass
        compact = cleaned.replace("-", "").lower()
        try:
            move = chess.Move.from_uci(compact)
        except ValueError:
            move = None
        if move is not None and move in self.board.legal_moves:
            return move
        if move is not None:
            promos = [
                legal
                for legal in self.board.legal_moves
                if legal.from_square == move.from_square
                and legal.to_square == move.to_square
                and legal.promotion
            ]
            if promos:
                return promos
        raise ValueError("That move is not legal in the confirmed position.")

    def _uci_on_board(self, uci: str) -> chess.Move:
        try:
            move = chess.Move.from_uci(uci)
        except ValueError as exc:
            raise ValueError("That move could not be read.") from exc
        if move not in self.board.legal_moves:
            raise ValueError("That move is not legal in the confirmed position.")
        return move

    def _require_user_turn(self) -> None:
        if self.awaiting == "game_over" or self.board.is_game_over():
            raise ValueError("The game is over.")
        if self.awaiting == "ai_physical":
            raise ValueError("Place my move or confirm it before playing another.")
        if self.awaiting == "restore":
            raise ValueError("Restore the pieces or confirm the position first.")
        if self.board.turn != self.user_color:
            raise ValueError("It is not your turn.")

    def _user_can_move(self) -> bool:
        return (
            not self.board.is_game_over()
            and self.board.turn == self.user_color
            and self.awaiting in {"user", "ambiguous"}
            and self.pending_ai is None
        )

    def _move_payload(self, move: chess.Move | None) -> dict | None:
        if move is None:
            return None
        try:
            san = self.board.san(move) if move in self.board.legal_moves else move.uci()
        except ValueError:
            san = move.uci()
        return {
            "uci": move.uci(),
            "san": san,
            "from": chess.square_name(move.from_square),
            "to": chess.square_name(move.to_square),
            "promotion": PROMOTION_NAMES.get(move.promotion) if move.promotion else None,
        }

    def _san_history(self) -> list[str]:
        scratch = chess.Board()
        names = []
        for uci_or_san in self.history:
            try:
                move = scratch.parse_san(uci_or_san)
            except ValueError:
                try:
                    move = chess.Move.from_uci(uci_or_san)
                    if move not in scratch.legal_moves:
                        return list(self.history)
                except ValueError:
                    return list(self.history)
            names.append(scratch.san(move))
            scratch.push(move)
        return names

    def _screen_play(self) -> bool:
        return not self.device.status()["connected"]

    def voice_pcm(self, utterance: int, offset: int) -> bytes:
        """PCM for one spoken line. Flag 0 means more is coming, 1 is done, 2 is an old line."""
        with self._voice_lock:
            if utterance != self.utterance_id:
                return struct.pack("<IBB", 24000, 2, 0)
            start = max(0, offset)
            chunk = bytes(self._voice_pcm[start:])
            flag = 1 if self._voice_done else 0
            rate = self._voice_rate or 24000
        return struct.pack("<IBB", rate, flag, 0) + chunk

    def _say(self, text: str) -> None:
        self.speech = text
        if self._voice_cancel is not None:
            self._voice_cancel.set()
        self.utterance_id += 1
        utterance = self.utterance_id
        cancel = threading.Event()
        self._voice_cancel = cancel
        with self._voice_lock:
            self._voice_pcm = bytearray()
            self._voice_rate = 24000
            self._voice_done = False
            self.tts_wav = None
        self.listening_paused = not self._screen_play()
        started = time.perf_counter()

        def on_chunk(chunk: bytes, rate: int) -> None:
            if cancel.is_set():
                return
            with self._voice_lock:
                if self.utterance_id != utterance:
                    return
                self._voice_rate = rate
                self._voice_pcm.extend(chunk)

        def work() -> None:
            try:
                speak(self.config, text, cancel, on_chunk)
            except Exception:
                logger.exception("Voice synthesis failed")
            wav = None
            with self._voice_lock:
                if self.utterance_id != utterance:
                    return
                self._voice_done = True
                if self._voice_pcm:
                    wav = wav_from_pcm(bytes(self._voice_pcm), self._voice_rate)
                    self.tts_wav = wav
            self.last_voice_ms = (time.perf_counter() - started) * 1000
            if wav is not None and not self._screen_play():
                self.listening_paused = True
                self.device.queue_play(board_wav(wav, self.volume / 100))
            elif not self._screen_play():
                # Avoid permanent listening_paused deadlock if TTS returned nothing
                self.listening_paused = False

        threading.Thread(target=work, name="coach-voice", daemon=True).start()

    def _board_after_pending(self) -> chess.Board:
        board = self.board.copy(stack=False)
        if self.pending_ai is not None:
            board.push(self.pending_ai)
        return board

    def _snapshot(self) -> dict:
        return {
            "id": self.game_id or uuid.uuid4().hex[:8],
            "fen": self.board.fen(),
            "history": self.history,
            "user_color": "white" if self.user_color == chess.WHITE else "black",
            "mode": self.mode,
            "difficulty": self.difficulty,
            "comment_frequency": self.comment_frequency,
            "pending_ai": None if self.pending_ai is None else self.pending_ai.uci(),
            "awaiting": self.awaiting,
        }

    def _apply_snapshot(self, raw: dict) -> None:
        target_board = chess.Board(raw["fen"])
        history = list(raw.get("history") or [])
        replayed = chess.Board()
        replay_ok = True
        for token in history:
            try:
                move = replayed.parse_san(token)
            except ValueError:
                try:
                    move = chess.Move.from_uci(token)
                    if move not in replayed.legal_moves:
                        replay_ok = False
                        break
                except ValueError:
                    replay_ok = False
                    break
            replayed.push(move)
        if replay_ok and replayed.board_fen() == target_board.board_fen() and replayed.turn == target_board.turn:
            self.board = replayed
        else:
            self.board = target_board
        self.history = history
        self.user_color = COLORS.get(raw.get("user_color", "white"), chess.WHITE)
        self.mode = raw.get("mode", "opponent")
        self.difficulty = raw.get("difficulty", "medium")
        self.comment_frequency = raw.get("comment_frequency", "mistakes")
        pending = raw.get("pending_ai")
        self.pending_ai = chess.Move.from_uci(pending) if pending else None
        self.awaiting = "ai_physical" if self.pending_ai is not None else "user"
        self.staged_user = None
        self.candidates = []
        self.game_id = raw.get("id") or self.game_id
        self.image_aligned = False

    def _save_calibration(self) -> None:
        if self.calibration is None:
            return
        path = self.data_dir / "calibration.json"
        path.write_text(json.dumps(self.calibration.to_dict()), encoding="utf-8")

    def _load_calibration(self) -> None:
        path = self.data_dir / "calibration.json"
        if not path.exists():
            return
        try:
            self.calibration = BoardCalibration.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, KeyError, ValueError):
            logger.warning("Saved calibration could not be read")
            return
        image_path = self.data_dir / "reference.png"
        if image_path.exists():
            image = cv2.imread(str(image_path))
            if image is not None:
                self.reference_image = image
                self.last_confirmed_image = image.copy()
                self.image_aligned = True
