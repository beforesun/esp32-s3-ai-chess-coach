"""Regression tests for Phase 2 performance and cleanup optimizations."""

from __future__ import annotations

import wave
import io

from chess_coach.speech.local_speech import tone_wav
from chess_coach.vision.geometry import BoardCalibration
from tests.support import make_session


def test_coach_move_evaluates_post_move_board_only_once(tmp_path):
    session = make_session(tmp_path, moves=["g8f6"], cp_before=200, cp_after=150)
    session.device.hello_from({"firmware": "test"})
    eval_calls = 0
    orig_eval = session.engine.evaluate_cp

    def counting_eval(board):
        nonlocal eval_calls
        eval_calls += 1
        return orig_eval(board)

    session.engine.evaluate_cp = counting_eval
    session.new_game("white", "medium", "coach", "mistakes")
    session.stage_move("e4")
    session.confirm()
    # Previously evaluate_cp was called 3 times on the same post-move board; now must be 1.
    assert eval_calls == 1


def test_calibration_caches_homography_and_label_points():
    cal = BoardCalibration(corners=[(0.0, 400.0), (400.0, 400.0), (400.0, 0.0), (0.0, 0.0)], warp_size=400)
    h1 = cal.homography()
    h2 = cal.homography()
    assert h1 is h2
    l1 = cal.label_points()
    l2 = cal.label_points()
    assert l1 is l2
    assert len(l1) == 64


def test_vectorized_tone_wav_produces_valid_16khz_mono_wav():
    raw = tone_wav(440.0, 0.25, 16000)
    with wave.open(io.BytesIO(raw), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == 16000
        assert w.getnframes() == 4000
