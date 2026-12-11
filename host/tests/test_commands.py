import chess

from chess_coach.game.commands import parse_command
from chess_coach.game.speech_lines import announce_move, restore_instructions


def test_commands_cover_the_spoken_controls():
    assert parse_command("Set difficulty to medium") == {"action": "difficulty", "difficulty": "medium"}
    assert parse_command("Give me a hint.")["action"] == "hint"
    assert parse_command("Repeat your move")["action"] == "repeat"
    assert parse_command("Take that back") == {"action": "takeback", "plies": 1}
    assert parse_command("Take back the full turn") == {"action": "takeback", "plies": 2}
    assert parse_command("Switch to coach mode") == {"action": "mode", "mode": "coach"}
    assert parse_command("What is Black threatening?") == {"action": "threat", "side": "black"}
    assert parse_command("Why was that a mistake?")["action"] == "why"
    assert parse_command("What happens if I take that pawn?")["action"] == "what_if_pawn"
    assert parse_command("queen") == {"action": "promotion", "piece": "q"}
    assert parse_command("What should I know about this structure?") is None


def test_announce_and_restore_cover_a_capture():
    board = chess.Board()
    board.push_san("e4")
    board.push_san("d5")
    capture = chess.Move.from_uci("e4d5")
    spoken = announce_move(board, capture)
    assert "pawn" in spoken and "e4" in spoken and "d5" in spoken
    current = board.copy(stack=False)
    current.push(capture)
    text = restore_instructions(current, board)
    assert "d5" in text and "e4" in text
    assert "back" in text


def test_castling_announcement_names_both_pieces():
    board = chess.Board("4k3/8/8/8/8/8/8/R3K2R w KQ - 0 1")
    spoken = announce_move(board, chess.Move.from_uci("e1g1"))
    assert "king" in spoken and "rook" in spoken and "g1" in spoken and "f1" in spoken
