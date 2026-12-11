"""Shared fixtures for host tests."""

from __future__ import annotations

from pathlib import Path

import chess

from chess_coach.config import AppConfig, load_config
from chess_coach.game.engine import AnalysisLine
from chess_coach.game.session import CoachSession
from chess_coach.llm.conversation import Conversation
from chess_coach.vision.synthetic import image_corners, render_board


class ScriptedEngine:
    def __init__(self, moves: list[str], analysis_move: str = "d2d4", cp_before: int = 300, cp_after: int = -200):
        self.moves = list(moves)
        self.analysis_move = analysis_move
        self.cp_before = cp_before
        self.cp_after = cp_after
        self.backend = "scripted"
        self.notice = "Scripted engine for tests."

    def choose_move(self, board: chess.Board, difficulty: str) -> chess.Move:
        move = chess.Move.from_uci(self.moves.pop(0))
        if move not in board.legal_moves:
            raise AssertionError(f"{move.uci()} is not legal in {board.fen()}")
        return move

    def analyze(self, board: chess.Board, multipv: int | None = None) -> list[AnalysisLine]:
        preferred = chess.Move.from_uci(self.analysis_move)
        move = preferred if preferred in board.legal_moves else next(iter(board.legal_moves))
        cp = self.cp_before if board.turn == chess.WHITE else self.cp_after
        return [AnalysisLine(move, board.san(move), cp, [move], None)]

    def evaluate_cp(self, board: chess.Board) -> int:
        return self.analyze(board)[0].cp

    def close(self) -> None:
        return None


def host_config(tmp_path: Path, **overrides) -> AppConfig:
    config = load_config()
    config.data_dir = tmp_path
    config.auto_commit = False
    config.settle_frames = 1
    config.llm_provider = "none"
    config.whisper_bin = ""
    config.piper_bin = ""
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


def make_session(tmp_path: Path, moves: list[str] | None = None, **overrides) -> CoachSession:
    config = host_config(tmp_path, **overrides)
    engine = ScriptedEngine(moves or ["g8f6"])
    return CoachSession(config, engine, Conversation(config))


def start_and_calibrate(session: CoachSession, color: str = "white", mode: str = "opponent") -> None:
    session.new_game(color, "medium", mode, "mistakes" if mode == "coach" else "off")
    image = render_board(chess.Board(), session.config.warp_size)
    session.set_corners(image_corners(session.config.warp_size))
    session.save_reference(image)
