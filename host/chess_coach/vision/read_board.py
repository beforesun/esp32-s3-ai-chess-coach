"""Turn a vision-model reading into the legal change on the board."""

from __future__ import annotations

from dataclasses import dataclass, field
import re

import chess

_PLACEMENT = re.compile(r"((?:[rnbqkpRNBQKP1-8]{1,8}/){7}[rnbqkpRNBQKP1-8]{1,8})")
_FROM_TO = re.compile(r"\b([a-h][1-8])\s*(?:to|-)?\s*([a-h][1-8])([qrbn])?\b", re.IGNORECASE)
_CASTLE_ROOK = {
    "e1g1": "h1f1",
    "e1c1": "a1d1",
    "e8g8": "h8f8",
    "e8c8": "a8d8",
}


@dataclass
class SeenPosition:
    status: str
    move: chess.Move | None = None
    moves: list[chess.Move] = field(default_factory=list)


def parse_placement(text: str) -> str:
    if not text:
        return ""
    match = _PLACEMENT.search(text.replace(" ", ""))
    if match is None:
        match = _PLACEMENT.search(text)
    if match is None:
        return ""
    placement = match.group(1)
    return placement if _valid(placement) else ""


def explain_position(board: chess.Board, pending: chess.Move | None, text: str) -> SeenPosition:
    """Pick the board orientation that is one legal step from the game."""
    if not text or not text.strip():
        return SeenPosition("unreadable")
    named = _explain_named_moves(board, pending, text)
    if named is not None and named.status != "mismatch":
        return named
    placement = parse_placement(text)
    if not placement:
        if re.search(r"\bNONE\b", text, re.IGNORECASE) and not _FROM_TO.search(text):
            return SeenPosition("unchanged")
        return named or SeenPosition("unreadable")
    best: tuple[tuple[int, int], SeenPosition] | None = None
    for candidate in _symmetries(placement):
        seen = chess.Board(f"{candidate} w - - 0 1")
        reading = _explain_one(board, pending, seen)
        reference = board.copy(stack=False)
        if pending is not None and pending in board.legal_moves:
            reference.push(pending)
        diff = _piece_diff(reference, seen)
        rank = {
            "unique": 0,
            "promotion": 1,
            "reply_only": 2,
            "unchanged": 3,
            "ambiguous": 4,
            "mismatch": 5,
        }[reading.status]
        key = (rank, diff)
        if best is None or key < best[0]:
            best = (key, reading)
    assert best is not None
    return best[1]


def _explain_named_moves(board: chess.Board, pending: chess.Move | None, text: str) -> SeenPosition | None:
    names = _castle_names(text)
    if not names:
        return None
    if pending is not None and pending in board.legal_moves:
        after = board.copy(stack=False)
        after.push(pending)
        rest = [uci for uci in names if uci != pending.uci()]
        if not rest:
            return SeenPosition("reply_only")
        found = _match_uci(after, rest)
        if found is not None and found.status != "mismatch":
            return found
    return _match_uci(board, names)


def _castle_names(text: str) -> list[str]:
    names: list[str] = []
    for origin, target, promo in _FROM_TO.findall(text):
        uci = (origin + target + promo).lower()
        if uci not in names:
            names.append(uci)
    lowered = text.lower()
    if re.search(r"o-o-o|0-0-0|queenside", lowered):
        for uci in ("e1c1", "e8c8"):
            if uci not in names:
                names.append(uci)
    elif re.search(r"\bo-o\b|\b0-0\b|kingside", lowered):
        for uci in ("e1g1", "e8g8"):
            if uci not in names:
                names.append(uci)
    rook_moves = {rook for king, rook in _CASTLE_ROOK.items() if king in names}
    return [uci for uci in names if uci not in rook_moves]


def _match_uci(board: chess.Board, names: list[str]) -> SeenPosition | None:
    matches = []
    for move in board.legal_moves:
        if move.uci() in names or move.uci()[:4] in names:
            matches.append(move)
    if len(matches) == 1:
        return SeenPosition("unique", move=matches[0], moves=matches)
    if len(matches) > 1:
        squares = {(move.from_square, move.to_square) for move in matches}
        if len(squares) == 1 and all(move.promotion for move in matches):
            return SeenPosition("promotion", moves=matches)
        return SeenPosition("ambiguous", moves=matches[:4])
    return SeenPosition("mismatch")


def _valid(placement: str) -> bool:
    try:
        chess.Board(f"{placement} w - - 0 1")
    except ValueError:
        return False
    return True


def _expand_placement(placement: str) -> list[list[str]]:
    grid: list[list[str]] = []
    for rank in placement.split("/"):
        row: list[str] = []
        for ch in rank:
            if ch.isdigit():
                row.extend([""] * int(ch))
            else:
                row.append(ch)
        grid.append(row)
    return grid


def _compress_grid(grid: list[list[str]]) -> str:
    ranks: list[str] = []
    for row in grid:
        out: list[str] = []
        empty = 0
        for cell in row:
            if not cell:
                empty += 1
            else:
                if empty:
                    out.append(str(empty))
                    empty = 0
                out.append(cell)
        if empty:
            out.append(str(empty))
        ranks.append("".join(out))
    return "/".join(ranks)


def _symmetries(placement: str) -> list[str]:
    grid = _expand_placement(placement)
    if len(grid) != 8 or any(len(row) != 8 for row in grid):
        return [placement] if _valid(placement) else []
    variants: list[list[list[str]]] = []
    cur = grid
    for _ in range(4):
        variants.append(cur)
        variants.append([list(reversed(row)) for row in cur])
        cur = [[cur[7 - c][r] for c in range(8)] for r in range(8)]
    found: list[str] = []
    for variant in variants:
        item = _compress_grid(variant)
        if item not in found and _valid(item):
            found.append(item)
    return found


def _piece_diff(left: chess.Board, right: chess.Board) -> int:
    return sum(left.piece_at(square) != right.piece_at(square) for square in chess.SQUARES)


def _explain_one(board: chess.Board, pending: chess.Move | None, seen: chess.Board) -> SeenPosition:
    if pending is not None and pending in board.legal_moves:
        after = board.copy(stack=False)
        after.push(pending)
        if after.board_fen() == seen.board_fen():
            return SeenPosition("reply_only")
        return _moves_from(after, seen)
    if board.board_fen() == seen.board_fen():
        return SeenPosition("unchanged")
    return _moves_from(board, seen)


def _moves_from(board: chess.Board, seen: chess.Board) -> SeenPosition:
    matches = []
    for move in board.legal_moves:
        trial = board.copy(stack=False)
        trial.push(move)
        if trial.board_fen() == seen.board_fen():
            matches.append(move)
    if len(matches) == 1:
        return SeenPosition("unique", move=matches[0], moves=matches)
    if len(matches) > 1:
        squares = {(move.from_square, move.to_square) for move in matches}
        if len(squares) == 1 and all(move.promotion for move in matches):
            return SeenPosition("promotion", moves=matches)
        return SeenPosition("ambiguous", moves=matches[:4])
    return SeenPosition("mismatch")
