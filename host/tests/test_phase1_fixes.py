"""Regression tests for Phase 1 P0 security, concurrency, and logic fixes."""

from __future__ import annotations

import json
import time

import chess
import httpx
import pytest
from fastapi.testclient import TestClient

from chess_coach.app import MAX_UPLOAD_BYTES, create_app
from chess_coach.device.bridge import DeviceBridge
from chess_coach.game.session import CoachSession
from chess_coach.llm.conversation import Conversation
from chess_coach.vision.read_board import explain_position
from tests.support import ScriptedEngine, host_config, make_session


def test_load_game_blocks_path_traversal(tmp_path):
    session = make_session(tmp_path)
    (tmp_path / "secret.json").write_text(json.dumps({"fen": chess.STARTING_FEN}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid saved game id"):
        session.load_game("../secret")
    with pytest.raises(ValueError, match="Invalid saved game id"):
        session.load_game("..\\secret")


def test_load_game_handles_corrupt_json_as_value_error(tmp_path):
    session = make_session(tmp_path)
    games_dir = tmp_path / "games"
    games_dir.mkdir(parents=True, exist_ok=True)
    (games_dir / "bad123").with_suffix(".json").write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="could not be read"):
        session.load_game("bad123")


def test_takeback_works_after_load_game(tmp_path):
    session = make_session(tmp_path, moves=["g8f6"])
    session.device.hello_from({"firmware": "test"})
    session.new_game("white", "medium", "opponent", "off")
    session.stage_move("e2-e4")
    session.confirm()
    session.confirm()
    saved = session.save_game()
    game_id = saved["game_id"]

    fresh = make_session(tmp_path, moves=["g8f6"])
    fresh.device.hello_from({"firmware": "test"})
    fresh.load_game(game_id)
    assert len(fresh.board.move_stack) == 2
    after_tb = fresh.takeback(1)
    assert after_tb["moves"] == ["e4"]


def test_san_history_survives_nonstandard_fen(tmp_path):
    session = make_session(tmp_path)
    session.board = chess.Board("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
    session.history = ["e4"]
    state = session.public_state()
    assert state["moves"] == ["e4"]


def test_hyphenated_uci_move_accepted(tmp_path):
    session = make_session(tmp_path)
    session.new_game("white", "medium", "opponent", "off")
    state = session.stage_move("e2-e4")
    assert state["staged_user"]["uci"] == "e2e4"


def test_listening_paused_recovers_when_tts_fails(tmp_path):
    session = make_session(tmp_path)
    session.device.hello_from({"firmware": "test"})
    # No TTS keys configured -> speak() yields no audio; listening_paused must recover to False
    session._say("Hello chess player.")
    deadline = time.time() + 2.0
    while session.listening_paused and time.time() < deadline:
        time.sleep(0.02)
    assert session.listening_paused is False


def test_optional_api_token_auth_and_upload_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("COACH_API_TOKEN", "super-secret-token")
    config = host_config(tmp_path)
    session = CoachSession(config, ScriptedEngine(["g8f6"]), Conversation(config), DeviceBridge())
    client = TestClient(create_app(config, session))

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/state").status_code == 401
    assert client.get("/api/state", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/state", headers={"Authorization": "Bearer super-secret-token"}).status_code == 200
    assert client.get("/api/state", headers={"X-API-Key": "super-secret-token"}).status_code == 200

    oversized = b"x" * (MAX_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/device/frame",
        content=oversized,
        headers={"Authorization": "Bearer super-secret-token", "Content-Type": "image/jpeg"},
    )
    assert resp.status_code == 413


def test_read_board_none_prose_compact_uci_and_90deg_rotation():
    board = chess.Board()
    after_e4 = chess.Board()
    after_e4.push_san("e4")

    # Prose containing "None" alongside a valid FEN must NOT be misclassified as unchanged
    prose = f"None of the other pieces moved. {after_e4.board_fen()}"
    seen = explain_position(board, None, prose)
    assert seen.status == "unique"
    assert seen.move == chess.Move.from_uci("e2e4")

    # Compact UCI without hyphen
    compact = explain_position(board, None, "The move is e2e4.")
    assert compact.status == "unique"
    assert compact.move == chess.Move.from_uci("e2e4")

    # 90-degree rotated FEN placement
    ranks = after_e4.board_fen().split("/")
    grid = []
    for r in ranks:
        row = []
        for ch in r:
            if ch.isdigit():
                row.extend([""] * int(ch))
            else:
                row.append(ch)
        grid.append(row)
    rot90 = [[grid[7 - c][r] for c in range(8)] for r in range(8)]
    rot_ranks = []
    for row in rot90:
        out, empty = [], 0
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
        rot_ranks.append("".join(out))
    rot_fen = "/".join(rot_ranks)
    seen_rot = explain_position(board, None, rot_fen)
    assert seen_rot.status == "unique"
    assert seen_rot.move == chess.Move.from_uci("e2e4")


def test_gemini_ready_redacts_api_key(tmp_path, monkeypatch):
    config = host_config(tmp_path)
    config.llm_provider = "gemini"
    config.gemini_api_key = "AIzaSySecretKey12345"
    config.gemini_model = "gemini-2.5-flash"

    def fake_get(*args, **kwargs):
        raise httpx.ConnectError("failed for https://generativelanguage.googleapis.com/v1beta/models?key=AIzaSySecretKey12345")

    monkeypatch.setattr(httpx, "get", fake_get)
    conv = Conversation(config)
    assert conv._gemini_ready() is False
    assert "AIzaSySecretKey12345" not in conv.detail
    assert "key=***" in conv.detail
