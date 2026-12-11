"""Spoken sentences that do not need a language model."""

from __future__ import annotations

import chess

PIECE_NAMES = {
    chess.PAWN: "pawn",
    chess.KNIGHT: "knight",
    chess.BISHOP: "bishop",
    chess.ROOK: "rook",
    chess.QUEEN: "queen",
    chess.KING: "king",
}

COLOR_NAMES = {chess.WHITE: "white", chess.BLACK: "black"}


def piece_phrase(piece: chess.Piece) -> str:
    return f"{COLOR_NAMES[piece.color]} {PIECE_NAMES[piece.piece_type]}"


def announce_move(board: chess.Board, move: chess.Move, possessive: str = "my") -> str:
    """Instruction for the piece the human should move for the coach."""
    if board.is_castling(move):
        kingside = chess.square_file(move.to_square) > chess.square_file(move.from_square)
        side = "kingside" if kingside else "queenside"
        rank = chess.square_rank(move.from_square)
        rook_from = chess.square(7 if kingside else 0, rank)
        rook_to = chess.square(5 if kingside else 3, rank)
        return (
            f"Castle {side}. Move {possessive} king from "
            f"{chess.square_name(move.from_square)} to {chess.square_name(move.to_square)} "
            f"and {possessive} rook from {chess.square_name(rook_from)} to {chess.square_name(rook_to)}."
        )
    piece = board.piece_at(move.from_square)
    if piece is None:
        return "I lost track of that piece."
    name = PIECE_NAMES[piece.piece_type]
    clause = ""
    if board.is_en_passant(move):
        captured = move.to_square + (-8 if board.turn == chess.WHITE else 8)
        clause = f", capturing the pawn on {chess.square_name(captured)} en passant"
    elif board.is_capture(move):
        victim = board.piece_at(move.to_square)
        if victim is not None:
            clause = f", capturing the {PIECE_NAMES[victim.piece_type]}"
    promotion = ""
    if move.promotion:
        promotion = f" and promote to a {PIECE_NAMES[move.promotion]}"
    return (
        f"Move {possessive} {name} from {chess.square_name(move.from_square)} "
        f"to {chess.square_name(move.to_square)}{clause}{promotion}."
    )


def restore_instructions(current: chess.Board, target: chess.Board) -> str:
    """Tell the player how to turn the physical position back into the target."""
    if current.board_fen() == target.board_fen():
        return "The pieces already match. No piece needs to move."
    correct: set[int] = set()
    available: set[int] = set()
    for square in chess.SQUARES:
        have = current.piece_at(square)
        want = target.piece_at(square)
        if have is not None and have == want:
            correct.add(square)
        elif have is not None:
            available.add(square)
    messages: list[str] = []
    used: set[int] = set()
    for square in chess.SQUARES:
        want = target.piece_at(square)
        if want is None or square in correct:
            continue
        donor = None
        for source in sorted(available):
            if source in used:
                continue
            if current.piece_at(source) == want:
                donor = source
                break
        if donor is None:
            messages.append(f"Put the {piece_phrase(want)} back on {chess.square_name(square)}.")
            continue
        used.add(donor)
        messages.append(
            f"Move the {piece_phrase(want)} from {chess.square_name(donor)} "
            f"back to {chess.square_name(square)}."
        )
    if not messages:
        return "Set the pieces back to the previous position."
    return " ".join(messages)


def result_sentence(board: chess.Board, user_color: chess.Color) -> str:
    if board.is_checkmate():
        winner = not board.turn
        if winner == user_color:
            return "Checkmate. You win."
        return "Checkmate. I win."
    if board.is_stalemate():
        return "Stalemate. The game is drawn."
    if board.is_insufficient_material():
        return "Drawn by insufficient material."
    if board.is_repetition(3):
        return "This position has repeated three times. The game is drawn."
    if board.is_fifty_moves():
        return "Fifty moves without a pawn move or a capture. The game is drawn."
    return "The game is over."


def hint_text(board: chess.Board, move: chess.Move, stage: int) -> str:
    piece = board.piece_at(move.from_square)
    name = PIECE_NAMES[piece.piece_type] if piece else "piece"
    origin = chess.square_name(move.from_square)
    dest = chess.square_name(move.to_square)
    if stage <= 1:
        if board.is_capture(move) and board.gives_check(move):
            return "There is a check that also wins material."
        if board.gives_check(move):
            return "Look for a check."
        if board.is_capture(move):
            victim = board.piece_at(move.to_square)
            if board.is_en_passant(move) or (victim and victim.piece_type == chess.PAWN):
                return "Look for a pawn capture."
            if victim:
                return f"Look for a capture against the {PIECE_NAMES[victim.piece_type]}."
            return "Look for a capture."
        if board.is_castling(move):
            return "King safety comes first."
        file = chess.square_file(move.to_square)
        if file <= 2:
            return "The idea is on the queenside."
        if file >= 5:
            return "The idea is on the kingside."
        return "Improve a piece and watch the center."
    if stage == 2:
        return f"Look at the {name} on {origin}."
    return f"Move the {name} from {origin} to {dest}."


def coach_comment(
    before: chess.Board,
    move: chess.Move,
    cp_before: int,
    cp_after: int,
    best_san: str,
    frequency: str,
    mistake_cp: int,
    user_color: chess.Color,
) -> str | None:
    if frequency == "off":
        return None
    played = before.san(move)
    sign = 1 if user_color == chess.WHITE else -1
    drop = sign * (cp_before - cp_after)
    same = played == best_san
    if frequency == "mistakes" and drop < mistake_cp:
        return None
    if same:
        if frequency == "often":
            return f"{played} matches the engine's first choice."
        return None
    if drop >= mistake_cp:
        pawns = abs(drop) / 100
        return f"{played} gives up about {pawns:.1f} pawns. {best_san} was stronger."
    if frequency == "often":
        return f"{played} is playable. The engine slightly prefers {best_san}."
    return None


def line_summary(board: chess.Board, pv: list[chess.Move], limit: int = 4) -> str:
    scratch = board.copy()
    words: list[str] = []
    for move in pv[:limit]:
        if move not in scratch.legal_moves:
            break
        words.append(scratch.san(move))
        scratch.push(move)
    return " ".join(words)
