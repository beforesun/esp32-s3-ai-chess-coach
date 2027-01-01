"""Reject move tokens a language model was not allowed to invent."""

from __future__ import annotations

import re

import chess

MOVE_RE = re.compile(
    r"\b(?:O-O-O|O-O|[KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?)\b"
)


def _looks_like_move(token: str) -> bool:
    if token in {"O-O", "O-O-O"}:
        return True
    return any(char.isdigit() for char in token) and any(char in "abcdefgh" for char in token.lower())


def validate_speech(board: chess.Board, text: str, lang: str = "en") -> str:
    """Keep a move in the spoken text only when python-chess accepts it.

    In Chinese coaching prose, models frequently mention plain target squares
    (e.g. '护住 d5') and multi-move plans (e.g. '准备 g3、Bg2、O-O') that are
    not legal on the current half-move yet. Never mangle those into English
    'an illegal move' tokens.
    """
    if lang.lower().startswith("zh"):
        return text

    scratch = board.copy(stack=False)

    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if not _looks_like_move(token):
            return token
        for trial in (scratch, board):
            try:
                move = trial.parse_san(token)
            except ValueError:
                continue
            if trial is scratch and move in scratch.legal_moves:
                scratch.push(move)
            return token
        return "an illegal move"

    return MOVE_RE.sub(replace, text)
