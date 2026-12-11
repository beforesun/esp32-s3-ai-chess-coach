from pathlib import Path

import chess
import cv2

from chess_coach.config import load_config
from chess_coach.vision.detect import Observation, decide_move, observe_frame
from chess_coach.vision.geometry import BoardCalibration, blur_variance
from chess_coach.vision.synthetic import image_corners, paste_on_canvas, render_board

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _config():
    config = load_config()
    config.warp_size = 400
    config.settle_frames = 1
    return config


def _fitted(size: int = 400) -> tuple[BoardCalibration, object]:
    start = render_board(chess.Board(), size)
    calibration = BoardCalibration(image_corners(size), size)
    calibration.fit_reference(start)
    return calibration, start


def _decision(board: chess.Board, image, calibration, before_image):
    observed = observe_frame(
        image,
        calibration,
        calibration.warp(before_image),
        _config(),
        settled=True,
    )
    assert observed.status == "ok", observed.message
    return decide_move(board, observed, _config())


def test_reference_labels_include_every_square():
    calibration, _start = _fitted()
    names = {item["square"] for item in calibration.label_points()}
    assert names == {chess.square_name(square) for square in chess.SQUARES}
    FIXTURES.mkdir(exist_ok=True)
    cv2.imwrite(str(FIXTURES / "start.png"), render_board(chess.Board()))


def test_quiet_move_capture_castle_and_en_passant():
    calibration, start = _fitted()
    board = chess.Board()
    moved = board.copy(stack=False)
    moved.push_san("e4")
    decision = _decision(board, render_board(moved), calibration, start)
    assert decision.status == "unique"
    assert decision.moves[0].uci() == "e2e4"
    cv2.imwrite(str(FIXTURES / "e4.png"), render_board(moved))

    capture_before = chess.Board()
    capture_before.push_san("e4")
    capture_before.push_san("d5")
    capture_after = capture_before.copy(stack=False)
    capture_after.push_san("exd5")
    decision = _decision(
        capture_before,
        render_board(capture_after),
        calibration,
        render_board(capture_before),
    )
    assert decision.status == "unique"
    assert decision.moves[0].uci() == "e4d5"

    castle = chess.Board("4k3/8/8/8/8/8/8/R3K2R w KQ - 0 1")
    castled = castle.copy(stack=False)
    castled.push_san("O-O")
    decision = _decision(castle, render_board(castled), calibration, render_board(castle))
    assert decision.status == "unique"
    assert decision.moves[0].uci() == "e1g1"

    passant = chess.Board("k7/8/8/3pP3/8/8/8/7K w - d6 0 1")
    after = passant.copy(stack=False)
    after.push_san("exd6")
    decision = _decision(passant, render_board(after), calibration, render_board(passant))
    assert decision.status == "unique"
    assert decision.moves[0].uci() == "e5d6"


def test_promotion_image_asks_for_the_piece():
    calibration, _start = _fitted()
    board = chess.Board("k7/4P3/8/8/8/8/8/4K3 w - - 0 1")
    after = board.copy(stack=False)
    after.push(chess.Move.from_uci("e7e8q"))
    decision = _decision(board, render_board(after), calibration, render_board(board))
    assert decision.status == "promotion"
    assert {move.promotion for move in decision.moves} == {
        chess.QUEEN,
        chess.ROOK,
        chess.BISHOP,
        chess.KNIGHT,
    }


def test_ambiguous_pawn_pushes_are_listed():
    board = chess.Board()
    occupancy = {square: board.piece_at(square) is not None for square in chess.SQUARES}
    occupancy[chess.E2] = False
    occupancy[chess.E3] = None
    occupancy[chess.E4] = None
    delta = {square: 0.0 for square in chess.SQUARES}
    delta[chess.E2] = 0.4
    delta[chess.E3] = 0.4
    delta[chess.E4] = 0.4
    observed = Observation(status="ok", occupancy=occupancy, delta=delta)
    decision = decide_move(board, observed, _config())
    found = {move.uci() for move in decision.moves}
    assert decision.status == "ambiguous", (decision.status, decision.best_score, decision.null_score, found)
    assert {"e2e3", "e2e4"} <= found


def test_hand_blur_and_lift_do_not_invent_a_move():
    calibration, start = _fitted()
    config = _config()
    hand = observe_frame(render_board(chess.Board(), hand=True), calibration, calibration.warp(start), config, True)
    assert hand.status == "blocked"
    cv2.imwrite(str(FIXTURES / "hand.png"), render_board(chess.Board(), hand=True))

    sharp = blur_variance(calibration.warp(start))
    blurred = render_board(chess.Board(), blur=51)
    soft = blur_variance(calibration.warp(blurred))
    assert soft < sharp
    config.blur_variance_min = (sharp + soft) / 2
    result = observe_frame(blurred, calibration, calibration.warp(start), config, True)
    assert result.status == "blur"

    same = observe_frame(start, calibration, calibration.warp(start), _config(), True)
    assert decide_move(chess.Board(), same, _config()).status == "unchanged"

    lifted_board = chess.Board()
    lifted_board.remove_piece_at(chess.E2)
    lifted = observe_frame(render_board(lifted_board), calibration, calibration.warp(start), _config(), True)
    assert decide_move(chess.Board(), lifted, _config()).status == "inconsistent"


def test_offset_camera_still_reads_e4():
    board_image = render_board(chess.Board(), 400)
    canvas, corners = paste_on_canvas(board_image)
    calibration = BoardCalibration(corners, 400)
    calibration.fit_reference(canvas)
    moved = chess.Board()
    moved.push_san("e4")
    moved_canvas, _same = paste_on_canvas(render_board(moved, 400))
    observed = observe_frame(moved_canvas, calibration, calibration.warp(canvas), _config(), True)
    decision = decide_move(chess.Board(), observed, _config())
    assert observed.status == "ok", observed.message
    assert decision.status == "unique"
    assert decision.moves[0].uci() == "e2e4"


def test_button_picture_accepts_the_reply_and_the_next_move():
    from chess_coach.vision.detect import decide_after_reply

    calibration, _start = _fitted()
    config = _config()
    board = chess.Board()
    board.push_san("e4")
    pending = chess.Move.from_uci("e7e5")
    only_reply = board.copy(stack=False)
    only_reply.push(pending)
    both = only_reply.copy(stack=False)
    both.push_san("Nf3")
    before = render_board(board)

    reply = observe_frame(
        render_board(only_reply),
        calibration,
        calibration.warp(before),
        config,
        settled=True,
        large_change_ok=True,
    )
    assert reply.status == "ok", reply.message
    decision = decide_after_reply(board, pending, reply, config)
    assert decision.status == "reply_only"

    played = observe_frame(
        render_board(both),
        calibration,
        calibration.warp(before),
        config,
        settled=True,
        large_change_ok=True,
    )
    decision = decide_after_reply(board, pending, played, config)
    assert decision.status == "unique"
    assert decision.moves[0].uci() == "g1f3"


def test_gemini_reading_accepts_the_start_a_move_and_an_upside_down_board():
    from chess_coach.vision.read_board import explain_position

    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"
    board = chess.Board()
    assert explain_position(board, None, start).status == "unchanged"
    upside_down = "/".join(rank[::-1] for rank in reversed(start.split("/")))
    assert explain_position(board, None, f"The board is {upside_down}.").status == "unchanged"
    moved = chess.Board()
    moved.push_san("e4")
    seen = explain_position(board, None, moved.board_fen())
    assert seen.status == "unique"
    assert seen.move is not None
    assert seen.move.uci() == "e2e4"
    assert explain_position(board, None, "UNCLEAR").status == "unreadable"
    named = explain_position(board, None, "White pawn d2 to d4\nrnbqkbnr/pppp1ppp/8/4p3/3P4/8/PPP1PPPP/RNBQKBNR")
    assert named.status == "unique"
    assert named.move is not None
    assert named.move.uci() == "d2d4"
    assert explain_position(board, None, "NONE").status == "unchanged"
    castle_board = chess.Board()
    for san in ("e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6", "d3"):
        castle_board.push_san(san)
    pending = castle_board.parse_san("d6")
    castled = explain_position(castle_board, pending, "e1-g1 h1-f1")
    assert castled.status == "unique"
    assert castled.move is not None
    assert castled.move.uci() == "e1g1"
    by_name = explain_position(castle_board, pending, "White castles kingside")
    assert by_name.status == "unique"
    assert by_name.move is not None
    assert by_name.move.uci() == "e1g1"

    pending = chess.Move.from_uci("e7e5")
    played = chess.Board()
    played.push_san("e4")
    reply_only = explain_position(played, pending, "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR")
    assert reply_only.status == "reply_only"
    both = chess.Board()
    both.push_san("e4")
    both.push_san("e5")
    both.push_san("Nf3")
    answered = explain_position(played, pending, both.board_fen())
    assert answered.status == "unique"
    assert answered.move is not None
    assert answered.move.uci() == "g1f3"
