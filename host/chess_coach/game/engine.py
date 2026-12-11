"""Stockfish when it is installed, otherwise a small on-device search."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import random
import shutil
import threading
from pathlib import Path

import chess
import chess.engine

from chess_coach.config import AppConfig

logger = logging.getLogger("chess_coach.engine")

PIECE_VALUE = {
    chess.PAWN: 100,
    chess.KNIGHT: 320,
    chess.BISHOP: 330,
    chess.ROOK: 500,
    chess.QUEEN: 900,
    chess.KING: 0,
}

SKILL_FOR_LEVEL = {
    "beginner": 0,
    "easy": 3,
    "medium": 10,
    "hard": 16,
}


@dataclass
class AnalysisLine:
    move: chess.Move
    san: str
    cp: int
    pv: list[chess.Move]
    mate: int | None


def resolve_stockfish(path: str) -> str | None:
    if path:
        candidate = Path(path)
        if candidate.exists():
            return str(candidate)
        found = shutil.which(path)
        return found
    return shutil.which("stockfish")


def _material(board: chess.Board) -> int:
    score = 0
    for square, piece in board.piece_map().items():
        value = PIECE_VALUE[piece.piece_type]
        rank = chess.square_rank(square)
        file = chess.square_file(square)
        if piece.piece_type == chess.PAWN:
            value += rank if piece.color == chess.WHITE else (7 - rank)
        elif piece.piece_type in (chess.KNIGHT, chess.BISHOP):
            value += int(3 - abs(file - 3.5)) + int(3 - abs(rank - 3.5))
        score += value if piece.color == chess.WHITE else -value
    return score


def evaluate_white(board: chess.Board) -> int:
    if board.is_checkmate():
        return -30000 if board.turn == chess.WHITE else 30000
    if board.is_stalemate() or board.is_insufficient_material():
        return 0
    return _material(board)


def _search(board: chess.Board, depth: int) -> tuple[int, chess.Move | None]:
    if depth == 0 or board.is_game_over():
        return evaluate_white(board), None
    maximizing = board.turn == chess.WHITE
    best = -10**9 if maximizing else 10**9
    best_move: chess.Move | None = None
    for move in board.legal_moves:
        board.push(move)
        score, _ = _search(board, depth - 1)
        board.pop()
        if maximizing and score > best:
            best, best_move = score, move
        elif not maximizing and score < best:
            best, best_move = score, move
    return best, best_move


class Engine:
    """One chess engine for replies and a stronger setting for comments."""

    def __init__(self, config: AppConfig):
        self.config = config
        self._lock = threading.Lock()
        self._engine: chess.engine.SimpleEngine | None = None
        self._elo_ok = True
        self.backend = "fallback"
        self.notice = "Stockfish was not found. A built-in search is choosing moves."
        path = resolve_stockfish(config.stockfish_path)
        if path:
            try:
                self._engine = chess.engine.SimpleEngine.popen_uci(path)
                self.backend = "stockfish"
                self.notice = f"Stockfish is running from {path}."
            except Exception as exc:
                logger.warning("Stockfish failed to start: %s", exc)
                self._engine = None

    def close(self) -> None:
        with self._lock:
            if self._engine is not None:
                try:
                    self._engine.quit()
                except Exception:
                    logger.exception("Stockfish did not quit cleanly")
                self._engine = None

    def _drop_broken_engine(self) -> None:
        if self._engine is not None:
            try:
                self._engine.close()
            except Exception:
                pass
            self._engine = None
            self.backend = "fallback"
            self.notice = "Stockfish exited unexpectedly; using the built-in search."

    def choose_move(self, board: chess.Board, difficulty: str) -> chess.Move:
        legal = list(board.legal_moves)
        if not legal:
            raise ValueError("No legal moves")
        with self._lock:
            if self._engine is not None:
                try:
                    return self._stockfish_move(board, difficulty)
                except Exception:
                    logger.exception("Stockfish move failed; using the built-in search")
                    self._drop_broken_engine()
            return self._fallback_move(board, difficulty)

    def analyze(self, board: chess.Board, multipv: int | None = None) -> list[AnalysisLine]:
        count = multipv or self.config.analysis_multipv
        if board.is_game_over():
            return []
        with self._lock:
            if self._engine is not None:
                try:
                    return self._stockfish_analysis(board, count)
                except Exception:
                    logger.exception("Stockfish analysis failed; using the built-in search")
                    self._drop_broken_engine()
            return self._fallback_analysis(board, count)

    def evaluate_cp(self, board: chess.Board) -> int:
        lines = self.analyze(board, multipv=1)
        if lines:
            return lines[0].cp
        return evaluate_white(board)

    def _configure_strength(self, difficulty: str) -> None:
        assert self._engine is not None
        if getattr(self, "_configured_mode", None) == ("play", difficulty):
            return
        level = self.config.level(difficulty)
        if self._elo_ok:
            try:
                self._engine.configure({"UCI_LimitStrength": True, "UCI_Elo": int(level.elo)})
                self._configured_mode = ("play", difficulty)
                return
            except Exception:
                self._elo_ok = False
                logger.warning(
                    "This Stockfish build rejected UCI_Elo %s. Skill Level is used instead.",
                    level.elo,
                )
        self._engine.configure(
            {"UCI_LimitStrength": False, "Skill Level": SKILL_FOR_LEVEL[difficulty]}
        )
        self._configured_mode = ("play", difficulty)

    def _stockfish_move(self, board: chess.Board, difficulty: str) -> chess.Move:
        assert self._engine is not None
        self._configure_strength(difficulty)
        level = self.config.level(difficulty)
        result = self._engine.play(
            board, chess.engine.Limit(time=max(level.movetime_ms, 50) / 1000)
        )
        if result.move is None or result.move not in board.legal_moves:
            raise RuntimeError("Stockfish returned no legal move")
        return result.move

    def _stockfish_analysis(self, board: chess.Board, multipv: int) -> list[AnalysisLine]:
        assert self._engine is not None
        if getattr(self, "_configured_mode", None) != ("analysis",):
            self._engine.configure({"UCI_LimitStrength": False, "Skill Level": 20})
            self._configured_mode = ("analysis",)
        limit = chess.engine.Limit(
            time=max(self.config.analysis_movetime_ms, 50) / 1000,
            depth=self.config.analysis_depth,
        )
        raw = self._engine.analyse(board, limit, multipv=max(1, multipv))
        infos = raw if isinstance(raw, list) else [raw]
        lines: list[AnalysisLine] = []
        for info in infos:
            pv = list(info.get("pv") or [])
            if not pv:
                continue
            score = info["score"].white()
            mate = score.mate()
            cp = score.score(mate_score=10000)
            lines.append(
                AnalysisLine(
                    move=pv[0],
                    san=board.san(pv[0]),
                    cp=int(cp if cp is not None else 0),
                    pv=pv,
                    mate=mate,
                )
            )
        return lines

    def _fallback_move(self, board: chess.Board, difficulty: str) -> chess.Move:
        depth = {"beginner": 1, "easy": 1, "medium": 2, "hard": 2}[difficulty]
        ranked = self._rank_moves(board, depth)
        rng = random.Random(board.fen())
        if difficulty == "beginner":
            pool = ranked[: max(1, len(ranked) // 2)]
            return rng.choice(pool)[1]
        if difficulty == "easy":
            pool = ranked[: max(1, min(4, len(ranked)))]
            return rng.choice(pool)[1]
        if difficulty == "medium" and len(ranked) > 2:
            return ranked[1][1]
        return ranked[0][1]

    def _fallback_analysis(self, board: chess.Board, multipv: int) -> list[AnalysisLine]:
        ranked = self._rank_moves(board, depth=2)
        lines: list[AnalysisLine] = []
        for score, move in ranked[:multipv]:
            lines.append(
                AnalysisLine(
                    move=move,
                    san=board.san(move),
                    cp=score,
                    pv=[move],
                    mate=None,
                )
            )
        return lines

    def _rank_moves(self, board: chess.Board, depth: int) -> list[tuple[int, chess.Move]]:
        ranked: list[tuple[int, chess.Move]] = []
        for move in board.legal_moves:
            board.push(move)
            if depth <= 1:
                score = evaluate_white(board)
            else:
                score, _ = _search(board, depth - 1)
            board.pop()
            ranked.append((score, move))
        ranked.sort(key=lambda item: item[0], reverse=board.turn == chess.WHITE)
        return ranked
