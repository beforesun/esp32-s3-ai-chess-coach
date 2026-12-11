import chess

from chess_coach.game.session import heard_color, heard_level, heard_setup_list, heard_yes
from chess_coach.vision.synthetic import render_board
from tests.support import make_session, start_and_calibrate


def test_manual_game_announces_the_engine_move(tmp_path):
    session = make_session(tmp_path)
    session.new_game("white", "medium", "opponent", "off")
    session.stage_move("e4")
    state = session.confirm()
    assert state["pending_ai"]["uci"] == "g8f6"
    assert "g8" in state["speech"] and "f6" in state["speech"]
    assert state["comment"] == ""
    placed = session.confirm()
    assert placed["fen"].startswith("rnbqkb1r/pppppppp/5n2/8/4P3/8/PPPP1PPP/RNBQKBNR")
    assert placed["arrow"]["to"] == "f6"


def test_coach_comments_and_hints_stay_off_the_real_board_for_hypotheticals(tmp_path):
    session = make_session(tmp_path, analysis_move="d2d4")
    session.new_game("white", "medium", "coach", "mistakes")
    session.stage_move("e4")
    state = session.confirm()
    assert "d4" in state["comment"] or "d4" in state["speech"]
    session.confirm()
    fen = session.board.fen()
    hinted = session.hint()["speech"]
    again = session.hint()["speech"]
    exact = session.hint()["speech"]
    assert "d2" not in hinted and "d4" not in hinted
    assert "d2" in again
    assert "d4" in exact
    answer = session.handle_text("What happens if I play Nc6?")
    assert answer["fen"] == fen
    assert "unchanged" in answer["speech"].lower() or "Nc6" in answer["speech"]
    why = session.handle_text("Why was that a mistake?")
    assert why["fen"] == fen
    assert "e4" in why["speech"]


def test_takeback_names_the_pieces_to_restore(tmp_path):
    session = make_session(tmp_path)
    session.new_game("white", "medium", "opponent", "off")
    session.stage_move("e4")
    session.confirm()
    session.confirm()
    one_ply = session.takeback(1)
    assert one_ply["awaiting"] == "restore"
    assert "f6" in one_ply["restore_instructions"] and "g8" in one_ply["restore_instructions"]
    session.engine.moves.append("g8f6")
    resumed = session.confirm()
    assert resumed["pending_ai"]["uci"] == "g8f6"
    session.confirm()
    full = session.takeback(2)
    assert "e2" in full["restore_instructions"] or "e4" in full["restore_instructions"]
    assert "g8" in full["restore_instructions"]
    assert full["awaiting"] == "restore"
    restored = session.confirm()
    assert restored["fen"].startswith("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR")
    assert restored["awaiting"] == "user"


def test_mode_switch_save_and_voice_commands_keep_the_position(tmp_path):
    session = make_session(tmp_path)
    session.new_game("white", "hard", "opponent", "off")
    session.stage_move("e4")
    session.confirm()
    fen = session.board.fen()
    switched = session.handle_text("Switch to coach mode")
    assert switched["mode"] == "coach"
    assert switched["fen"] == fen
    changed = session.handle_text("Set difficulty to easy")
    assert changed["difficulty"] == "easy"
    assert changed["fen"] == fen
    saved = session.save_game()
    session.new_game("white", "medium", "opponent", "off")
    loaded = session.load_game(saved["saved_id"])
    assert loaded["fen"] == fen
    assert loaded["mode"] == "coach"


def test_camera_cycle_rejects_the_wrong_piece_and_a_blocked_hand(tmp_path, caplog):
    caplog.set_level("INFO", logger="chess_coach.session")
    session = make_session(tmp_path)
    start_and_calibrate(session)
    session.stage_move("e4")
    session.confirm()
    after_user = chess.Board()
    after_user.push_san("e4")
    session.observe_image(render_board(after_user), force=True)
    assert session.pending_ai.uci() == "g8f6"
    wrong = after_user.copy(stack=False)
    wrong.push_san("d5")
    seen = session.observe_image(render_board(wrong), force=True)
    assert session.pending_ai.uci() == "g8f6"
    assert "d5" in seen["speech"]
    assert "f6" in seen["speech"]
    blocked = session.observe_image(render_board(after_user, hand=True), force=True)
    assert session.pending_ai.uci() == "g8f6"
    assert "hand" in blocked["speech"].lower() or "kept" in blocked["speech"].lower()
    verified = session.observe_image(render_board(wrong), force=False)
    # The wrong position is still on the camera; the confirmed game has not absorbed it.
    assert verified["fen"] == after_user.fen()
    placed = after_user.copy(stack=False)
    placed.push_san("Nf6")
    done = session.observe_image(render_board(placed), force=True)
    assert done["pending_ai"] is None
    assert "f6" in done["moves"][-1]
    assert session.last_vision_ms is not None
    assert "vision_latency_ms" in caplog.text


def test_auto_commit_waits_until_the_switch_is_on(tmp_path):
    session = make_session(tmp_path, auto_commit=False, settle_frames=3)
    start_and_calibrate(session)
    session.settle.frames_needed = 3
    session.settle.clear()
    moved = chess.Board()
    moved.push_san("e4")
    image = render_board(moved)
    first = session.observe_image(image)
    assert first["moves"] == []
    session.observe_image(image)
    ready = session.observe_image(image)
    assert ready["awaiting"] == "ambiguous"
    assert ready["candidates"][0]["uci"] == "e2e4"
    session.confirm()
    assert session.pending_ai is not None

    session.auto_commit = True
    session.engine.moves.append("g8f6")
    session.board = chess.Board()
    session.history = []
    session.pending_ai = None
    session.staged_user = None
    session.candidates = []
    session.awaiting = "user"
    session.image_aligned = True
    session.last_confirmed_image = session.reference_image.copy()
    session.settle.clear()
    committed = None
    for _ in range(3):
        committed = session.observe_image(image)
    assert committed["moves"][0] == "e4"
    assert committed["pending_ai"] is not None


def test_button_setup_hears_color_level_and_yes():
    assert heard_color("I want black") == "black"
    assert heard_color("white") == "white"
    assert heard_level("let's do medium") == "medium"
    assert heard_yes("yes start")
    assert not heard_yes("maybe later")
    assert heard_color("say white or black") is None
    assert heard_level("beginner easy medium or hard") is None
    assert heard_level("heart") == "hard"
    assert heard_setup_list("white, black, beginner, easy, medium, hard, yes, no")
