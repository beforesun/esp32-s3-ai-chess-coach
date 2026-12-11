import chess
import cv2
from fastapi.testclient import TestClient

from chess_coach.app import create_app
from chess_coach.device.bridge import DeviceBridge
from chess_coach.llm.conversation import Conversation
from tests.support import ScriptedEngine, host_config
from chess_coach.game.session import CoachSession
from chess_coach.vision.synthetic import image_corners, render_board


def _client(tmp_path):
    config = host_config(tmp_path)
    session = CoachSession(config, ScriptedEngine(["g8f6"]), Conversation(config), DeviceBridge())
    return TestClient(create_app(config, session)), session


def test_phone_api_plays_a_move_and_survives_reconnect(tmp_path):
    client, _session = _client(tmp_path)
    created = client.post(
        "/api/game/new",
        json={"user_color": "white", "difficulty": "medium", "mode": "opponent", "comment_frequency": "off"},
    )
    assert created.status_code == 200
    staged = client.post("/api/game/stage", json={"move": "e4"})
    assert staged.status_code == 200
    confirmed = client.post("/api/game/confirm")
    body = confirmed.json()
    assert body["pending_ai"]["uci"] == "g8f6"
    assert "knight" in body["speech"]
    placed = client.post("/api/game/confirm").json()
    fen = placed["fen"]
    hello = {"firmware": "h2e-chess-coach", "target": "esp32s3", "camera": "board_config.h is incomplete"}
    assert client.post("/api/device/hello", json=hello).status_code == 200
    assert client.post("/api/device/hello", json=hello).status_code == 200
    assert client.get("/api/state").json()["fen"] == fen
    text = client.post("/api/game/text", json={"text": "Set difficulty to medium"}).json()
    assert text["difficulty"] == "medium"
    assert text["fen"] == fen


def test_voice_upload_is_refused_while_playback_is_active(tmp_path):
    client, session = _client(tmp_path)
    session.listening_paused = True
    refused = client.post("/api/voice/audio", files={"audio": ("speech.wav", b"RIFFxxxx", "audio/wav")})
    assert refused.status_code == 400
    tone = client.post("/api/device/diag/tone")
    assert tone.status_code == 200
    assert tone.json()["playback"] is True


def test_raw_core_frame_is_accepted(tmp_path):
    client, session = _client(tmp_path)
    client.post(
        "/api/game/new",
        json={"user_color": "white", "difficulty": "medium", "mode": "opponent", "comment_frequency": "off"},
    )
    image = render_board(chess.Board(), session.config.warp_size)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    client.post("/api/vision/calibrate", json={"corners": image_corners(session.config.warp_size)})
    saved = client.post("/api/vision/reference", files={"frame": ("start.png", encoded.tobytes(), "image/png")})
    assert saved.status_code == 200, saved.text
    moved = chess.Board()
    moved.push_san("e4")
    ok, encoded = cv2.imencode(".png", render_board(moved, session.config.warp_size))
    seen = client.post(
        "/api/device/frame",
        content=encoded.tobytes(),
        headers={"Content-Type": "image/png"},
    )
    assert seen.status_code == 200, seen.text
    assert seen.json()["candidates"][0]["uci"] == "e2e4"
