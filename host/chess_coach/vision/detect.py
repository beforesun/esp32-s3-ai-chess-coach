"""Compare a settled frame with the legal moves from the confirmed position."""

from __future__ import annotations

from dataclasses import dataclass, field

import chess
import numpy as np

from chess_coach.config import AppConfig
from chess_coach.vision.geometry import (
    BoardCalibration,
    blur_variance,
    skin_fraction,
    square_feature,
)


@dataclass
class Observation:
    status: str
    occupancy: dict[int, bool | None] = field(default_factory=dict)
    delta: dict[int, float] = field(default_factory=dict)
    blur: float = 0.0
    changed_count: int = 0
    message: str = ""
    warped: np.ndarray | None = None


@dataclass
class Decision:
    status: str
    moves: list[chess.Move] = field(default_factory=list)
    best_score: float = 0.0
    null_score: float = 0.0
    message: str = ""


class SettleBuffer:
    def __init__(self, frames_needed: int):
        self.frames_needed = max(1, frames_needed)
        self._frames: list[np.ndarray] = []

    def clear(self) -> None:
        self._frames.clear()

    def push(self, warped: np.ndarray) -> bool:
        self._frames.append(warped)
        if len(self._frames) > self.frames_needed:
            self._frames = self._frames[-self.frames_needed :]
        if len(self._frames) < self.frames_needed:
            return False
        for earlier, later in zip(self._frames, self._frames[1:]):
            if float(np.mean(np.abs(earlier.astype(np.float32) - later.astype(np.float32)))) > 6:
                return False
        return True


def observe_frame(
    image: np.ndarray,
    calibration: BoardCalibration,
    last_confirmed: np.ndarray | None,
    config: AppConfig,
    settled: bool,
    large_change_ok: bool = False,
) -> Observation:
    if not calibration.reference_saved:
        return Observation(status="no_reference", message="Save a starting-position reference first.")
    warped = calibration.warp(image)
    blur = blur_variance(warped)
    if blur < config.blur_variance_min:
        return Observation(
            status="blur",
            blur=blur,
            warped=warped,
            message="The frame is too blurred. I kept the last confirmed position.",
        )
    if skin_fraction(warped) > 0.08:
        return Observation(
            status="blocked",
            blur=blur,
            warped=warped,
            message="A hand is covering the board. I kept the last confirmed position.",
        )
    if not settled:
        return Observation(
            status="settling",
            blur=blur,
            warped=warped,
            message="Waiting for the board to settle.",
        )
    if last_confirmed is None or last_confirmed.shape != warped.shape:
        return Observation(
            status="no_baseline",
            blur=blur,
            warped=warped,
            message="I need one clear frame of the current position before I can call a move.",
        )

    occupancy: dict[int, bool | None] = {}
    delta: dict[int, float] = {}
    changed = 0
    for square in chess.SQUARES:
        current = square_feature(warped, square, calibration.warp_size)
        previous = square_feature(last_confirmed, square, calibration.warp_size)
        occupancy[square] = calibration.occupancy_of(current, square)
        amount = float(np.mean(np.abs(current - previous)) / 255.0)
        delta[square] = amount
        if amount >= config.change_threshold:
            changed += 1
    if changed > config.max_changed_squares and not large_change_ok:
        return Observation(
            status="blocked",
            occupancy=occupancy,
            delta=delta,
            blur=blur,
            changed_count=changed,
            warped=warped,
            message="Too much of the board changed at once. I kept the last confirmed position.",
        )
    return Observation(
        status="ok",
        occupancy=occupancy,
        delta=delta,
        blur=blur,
        changed_count=changed,
        warped=warped,
    )


def _square_term(expected_occupied: bool, observed: bool | None, appearance: float, should_change: bool, threshold: float) -> float:
    score = 0.0
    if observed is not None:
        score += 1.0 if observed == expected_occupied else -3.0
    if should_change:
        score += 2.0 if appearance >= threshold else -2.0
    else:
        score += 0.4 if appearance < threshold else -2.5
    return score


def score_position(
    board: chess.Board,
    occupancy: dict[int, bool | None],
    delta: dict[int, float],
    change_threshold: float,
) -> float:
    score = 0.0
    for square in chess.SQUARES:
        score += _square_term(
            board.piece_at(square) is not None,
            occupancy.get(square),
            delta.get(square, 0.0),
            False,
            change_threshold,
        )
    return score


def score_move(
    board: chess.Board,
    move: chess.Move,
    occupancy: dict[int, bool | None],
    delta: dict[int, float],
    change_threshold: float,
) -> float:
    after = board.copy(stack=False)
    after.push(move)
    changed = {
        square
        for square in chess.SQUARES
        if board.piece_at(square) != after.piece_at(square)
    }
    score = 0.0
    for square in chess.SQUARES:
        score += _square_term(
            after.piece_at(square) is not None,
            occupancy.get(square),
            delta.get(square, 0.0),
            square in changed,
            change_threshold,
        )
    return score


def occupancy_matches(
    board: chess.Board,
    occupancy: dict[int, bool | None],
    minimum_ratio: float = 0.9,
) -> bool:
    known = 0
    agreed = 0
    for square in chess.SQUARES:
        observed = occupancy.get(square)
        if observed is None:
            continue
        known += 1
        expected = board.piece_at(square) is not None
        if observed == expected:
            agreed += 1
    if known < 48:
        return False
    return agreed / known >= minimum_ratio


def decide_move(
    board: chess.Board,
    observation: Observation,
    config: AppConfig,
) -> Decision:
    if observation.status != "ok":
        return Decision(status=observation.status, message=observation.message)
    if board.is_game_over() or not any(board.legal_moves):
        return Decision(status="game_over", message="The game is already over.")
    threshold = config.change_threshold
    ranked: list[tuple[float, chess.Move]] = []
    for move in board.legal_moves:
        ranked.append((score_move(board, move, observation.occupancy, observation.delta, threshold), move))
    ranked.sort(key=lambda item: item[0], reverse=True)
    null = score_position(board, observation.occupancy, observation.delta, threshold)
    best_score, best_move = ranked[0]
    if best_score < config.min_score or best_score < null + config.score_margin:
        if null >= best_score:
            return Decision(status="unchanged", best_score=best_score, null_score=null, message="")
        return Decision(
            status="inconsistent",
            best_score=best_score,
            null_score=null,
            message="The frame does not match a legal move. I kept the last confirmed position.",
        )
    close = [move for score, move in ranked if best_score - score <= config.score_margin]
    same_squares = {
        (move.from_square, move.to_square)
        for move in close
    }
    if len(close) > 1 and len(same_squares) == 1 and all(move.promotion for move in close):
        return Decision(
            status="promotion",
            moves=close,
            best_score=best_score,
            null_score=null,
            message="Which piece did you promote to?",
        )
    if len(close) > 1:
        return Decision(
            status="ambiguous",
            moves=close[:4],
            best_score=best_score,
            null_score=null,
            message="More than one move fits. Choose the one you played.",
        )
    return Decision(
        status="unique",
        moves=[best_move],
        best_score=best_score,
        null_score=null,
        message="",
    )


def score_span(
    start: chess.Board,
    end: chess.Board,
    occupancy: dict[int, bool | None],
    delta: dict[int, float],
    change_threshold: float,
) -> float:
    changed = {
        square
        for square in chess.SQUARES
        if start.piece_at(square) != end.piece_at(square)
    }
    score = 0.0
    for square in chess.SQUARES:
        score += _square_term(
            end.piece_at(square) is not None,
            occupancy.get(square),
            delta.get(square, 0.0),
            square in changed,
            change_threshold,
        )
    return score


def decide_after_reply(
    board: chess.Board,
    pending: chess.Move,
    observation: Observation,
    config: AppConfig,
) -> Decision:
    """The picture was taken after the announced reply and, sometimes, the player's next move."""
    if observation.status != "ok":
        return Decision(status=observation.status, message=observation.message)
    if pending not in board.legal_moves:
        return Decision(status="reply_missing", message="I lost the move I asked you to play.")
    threshold = config.change_threshold
    reply_score = score_move(board, pending, observation.occupancy, observation.delta, threshold)
    after = board.copy(stack=False)
    after.push(pending)
    ranked: list[tuple[float, chess.Move]] = []
    for move in after.legal_moves:
        final = after.copy(stack=False)
        final.push(move)
        ranked.append((score_span(board, final, observation.occupancy, observation.delta, threshold), move))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked:
        if reply_score >= config.min_score:
            return Decision(status="reply_only", moves=[pending], best_score=reply_score, message="")
        return Decision(status="reply_missing", message="I do not see the move I asked for.")
    best_score, best_move = ranked[0]
    if best_score >= config.min_score and best_score >= reply_score + config.score_margin:
        close = [move for score, move in ranked if best_score - score <= config.score_margin]
        same_squares = {(move.from_square, move.to_square) for move in close}
        if len(close) > 1 and len(same_squares) == 1 and all(move.promotion for move in close):
            return Decision(
                status="promotion",
                moves=close,
                best_score=best_score,
                message="Which piece did you promote to?",
            )
        if len(close) > 1:
            return Decision(
                status="ambiguous",
                moves=close[:4],
                best_score=best_score,
                message="More than one move fits. Choose the one you played.",
            )
        return Decision(status="unique", moves=[best_move], best_score=best_score, message="")
    if reply_score >= config.min_score and reply_score >= best_score:
        return Decision(status="reply_only", moves=[pending], best_score=reply_score, message="")
    return Decision(
        status="reply_missing",
        best_score=best_score,
        message="I do not see the move I asked for. Place that piece, then press the button.",
    )
