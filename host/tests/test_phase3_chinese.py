"""Tests for Phase 3.1 bilingual Chinese voice commands and coach speech."""

from __future__ import annotations

import chess

from chess_coach.game.commands import parse_command
from chess_coach.game.session import heard_color, heard_level, heard_yes
from chess_coach.game.speech_lines import announce_move, coach_comment, hint_text, result_sentence
from tests.support import make_session


def test_chinese_voice_commands_parse_correctly():
    assert parse_command("难度设为困难") == {"action": "difficulty", "difficulty": "hard"}
    assert parse_command("新手难度") == {"action": "difficulty", "difficulty": "beginner"}
    assert parse_command("切换到教练模式") == {"action": "mode", "mode": "coach"}
    assert parse_command("对弈模式") == {"action": "mode", "mode": "opponent"}
    assert parse_command("给个提示。") == {"action": "hint"}
    assert parse_command("再说一遍") == {"action": "repeat"}
    assert parse_command("悔棋") == {"action": "takeback", "plies": 1}
    assert parse_command("悔一回合") == {"action": "takeback", "plies": 2}
    assert parse_command("确认走子") == {"action": "confirm"}
    assert parse_command("升变后") == {"action": "promotion", "piece": "q"}
    assert parse_command("为什么这步不好？") == {"action": "why"}
    assert parse_command("如果我走 Nf3 会怎样") == {"action": "what_if", "move": "nf3"}


def test_chinese_setup_voice_recognition():
    assert heard_color("我想执白") == "white"
    assert heard_color("我选黑棋") == "black"
    assert heard_color("白棋还是黑棋") is None
    assert heard_level("来个中等难度") == "medium"
    assert heard_level("新手入门") == "beginner"
    assert heard_yes("好的，悔棋") is True
    assert heard_yes("不用了，继续") is False


def test_chinese_speech_lines_and_coach_session(tmp_path):
    board = chess.Board()
    e4 = chess.Move.from_uci("e2e4")
    assert "兵" in announce_move(board, e4, lang="zh")
    assert "e2" in announce_move(board, e4, lang="zh") and "e4" in announce_move(board, e4, lang="zh")
    assert "提示" not in hint_text(board, e4, 3, lang="zh") and "e2" in hint_text(board, e4, 3, lang="zh")
    comment = coach_comment(board, e4, 200, -100, "d4", "mistakes", 150, chess.WHITE, lang="zh")
    assert comment is not None and "亏了" in comment and "d4" in comment

    mate_board = chess.Board("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3")
    assert "将杀" in result_sentence(mate_board, chess.WHITE, lang="zh")

    session = make_session(tmp_path, moves=["g8f6"], language="zh")
    session.device.hello_from({"firmware": "test"})
    session.new_game("white", "medium", "coach", "mistakes")
    session.stage_move("e4")
    state = session.confirm()
    # ScriptedEngine drops 500cp -> triggers Chinese takeback prompt
    assert "要悔棋吗" in state["speech"]
    # Decline takeback in Chinese -> coach announces its move in Chinese
    session.listening_paused = False
    after_decline = session.accept_voice("不用了，继续")
    assert "马" in after_decline["speech"] and "g8" in after_decline["speech"] and "f6" in after_decline["speech"]
