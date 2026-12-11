import chess

from chess_coach.llm.validate import validate_speech


def test_illegal_move_is_not_spoken_as_legal():
    board = chess.Board()
    spoken = validate_speech(board, "Play Kxe5 here and then Nf3.")
    assert "Kxe5" not in spoken
    assert "illegal" in spoken
    assert "Nf3" in spoken


def test_a_legal_line_is_kept():
    board = chess.Board()
    spoken = validate_speech(board, "The move e4 is legal, and Nf3 can follow.")
    assert "e4" in spoken and "Nf3" in spoken
