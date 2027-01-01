"""HTTP API for the phone page, the laptop test path, and the H2E Core."""

from __future__ import annotations

import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from chess_coach.config import AppConfig, load_config
from chess_coach.device.bridge import DeviceBridge
from chess_coach.game.engine import Engine
from chess_coach.game.session import CoachSession
from chess_coach.llm.conversation import Conversation
from chess_coach.speech.local_speech import board_wav, speech_status, tone_wav, transcribe

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB cap to prevent OOM DoS


class NewGameBody(BaseModel):
    user_color: str = "white"
    difficulty: str = "medium"
    mode: str = "opponent"
    comment_frequency: str = "mistakes"


class MoveBody(BaseModel):
    move: str


class ChoiceBody(BaseModel):
    uci: str


class PieceBody(BaseModel):
    piece: str


class DifficultyBody(BaseModel):
    difficulty: str


class ModeBody(BaseModel):
    mode: str


class FrequencyBody(BaseModel):
    frequency: str


class FlagBody(BaseModel):
    enabled: bool


class TextBody(BaseModel):
    text: str = ""


class TakebackBody(BaseModel):
    plies: int = 1


class GameIdBody(BaseModel):
    id: str


class CornerBody(BaseModel):
    corners: list[list[float]] = Field(min_length=4, max_length=4)


class ButtonBody(BaseModel):
    hold: bool = False


class VolumeBody(BaseModel):
    volume: int = Field(ge=0, le=100)


class PlaybackBody(BaseModel):
    active: bool


class HelloBody(BaseModel):
    firmware: str = ""
    target: str = "esp32s3"
    board_config_complete: int = 0
    detected_flash_bytes: int = 0
    detected_psram_bytes: int = 0
    configured_flash_mb: int = 0
    configured_psram_mb: int = 0
    psram_mode: str = ""
    camera: str = ""
    audio: str = ""
    mismatch: str = ""
    missing: str = ""


class UnableBody(BaseModel):
    action: str
    reason: str = ""


def decode_image(payload: bytes) -> np.ndarray:
    array = np.frombuffer(payload, dtype=np.uint8)
    image = cv2.imdecode(array, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("That image could not be read.")
    return image


async def _binary_upload(request: Request, field: str) -> bytes:
    """Accept a raw JPEG or WAV from the Core, or a multipart upload from the simulator."""
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Upload exceeds 5 MB limit.")
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get(field)
        if upload is None:
            raise ValueError(f"The upload is missing {field}.")
        payload = await upload.read(MAX_UPLOAD_BYTES + 1)
    else:
        payload = await request.body()
    if len(payload) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Upload exceeds 5 MB limit.")
    if not payload:
        raise ValueError("The upload was empty.")
    return payload


def create_app(config: AppConfig | None = None, session: CoachSession | None = None) -> FastAPI:
    settings = config or load_config()
    if session is None:
        engine = Engine(settings)
        session = CoachSession(settings, engine, Conversation(settings), DeviceBridge())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        session.engine.close()

    app = FastAPI(title="H2E Chess Coach", lifespan=lifespan)
    app.state.session = session
    app.state.engine = session.engine

    @app.middleware("http")
    async def optional_api_token_auth(request: Request, call_next):
        expected = os.environ.get("COACH_API_TOKEN", "").strip()
        if expected and request.url.path.startswith("/api/") and request.url.path != "/api/health":
            auth = request.headers.get("authorization", "")
            bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            provided = bearer or request.headers.get("x-api-key", "").strip()
            if not provided or not hmac.compare_digest(provided, expected):
                return JSONResponse(status_code=401, content={"error": "Unauthorized"})
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def value_error(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/api/state")
    def state() -> dict:
        return session.public_state()

    @app.get("/api/health")
    def health() -> dict:
        return {
            "ok": True,
            "engine": session.engine.backend,
            "speech": speech_status(settings),
            "llm": session.conversation.status(),
            "device": session.device.status(),
        }

    @app.post("/api/game/new")
    def new_game(body: NewGameBody) -> dict:
        return session.new_game(body.user_color, body.difficulty, body.mode, body.comment_frequency)

    @app.post("/api/game/stage")
    def stage(body: MoveBody) -> dict:
        return session.stage_move(body.move)

    @app.post("/api/game/play")
    def play(body: MoveBody) -> dict:
        return session.play_move(body.move)

    @app.post("/api/game/confirm")
    def confirm() -> dict:
        return session.confirm()

    @app.post("/api/game/candidate")
    def candidate(body: ChoiceBody) -> dict:
        return session.choose_candidate(body.uci)

    @app.post("/api/game/correct")
    def correct(body: MoveBody) -> dict:
        return session.correct_move(body.move)

    @app.post("/api/game/promotion")
    def promotion(body: PieceBody) -> dict:
        return session.promote(body.piece)

    @app.post("/api/game/difficulty")
    def difficulty(body: DifficultyBody) -> dict:
        return session.set_difficulty(body.difficulty)

    @app.post("/api/game/mode")
    def mode(body: ModeBody) -> dict:
        return session.set_mode(body.mode)

    @app.post("/api/game/comments")
    def comments(body: FrequencyBody) -> dict:
        return session.set_comment_frequency(body.frequency)

    @app.post("/api/game/auto-commit")
    def auto_commit(body: FlagBody) -> dict:
        return session.set_auto_commit(body.enabled)

    @app.post("/api/game/hint")
    def hint() -> dict:
        return session.hint()

    @app.post("/api/game/repeat")
    def repeat() -> dict:
        return session.repeat()

    @app.post("/api/game/takeback")
    def takeback(body: TakebackBody) -> dict:
        return session.takeback(body.plies)

    @app.post("/api/game/text")
    def text(body: TextBody) -> dict:
        return session.handle_text(body.text)

    @app.post("/api/game/save")
    def save() -> dict:
        return session.save_game()

    @app.get("/api/game/list")
    def games() -> dict:
        return {"games": session.list_games()}

    @app.post("/api/game/load")
    def load(body: GameIdBody) -> dict:
        return session.load_game(body.id)

    @app.post("/api/vision/calibrate")
    def calibrate(body: CornerBody) -> dict:
        return session.set_corners(body.corners)

    @app.post("/api/vision/preview")
    async def preview(frame: UploadFile = File(...)) -> dict:
        return session.preview_frame(decode_image(await frame.read()))

    @app.post("/api/vision/reference")
    async def reference(frame: UploadFile = File(...)) -> dict:
        return session.save_reference(decode_image(await frame.read()))

    @app.post("/api/vision/frame")
    async def frame(frame: UploadFile = File(...)) -> dict:
        return session.observe_image(decode_image(await frame.read()), force=False)

    @app.post("/api/vision/check")
    def check() -> dict:
        return session.check_move()

    @app.get("/api/vision/overlay.jpg")
    def overlay() -> Response:
        payload = session.overlay_jpeg()
        if payload is None:
            raise HTTPException(status_code=404, detail="No frame is waiting for an overlay.")
        return Response(content=payload, media_type="image/jpeg")

    @app.get("/api/vision/latest.jpg")
    def latest_frame() -> Response:
        image = session.last_frame
        if image is None:
            raise HTTPException(status_code=404, detail="The Core has not sent a frame yet.")
        ok, encoded = cv2.imencode(".jpg", image)
        if not ok:
            raise HTTPException(status_code=500, detail="The frame could not be encoded.")
        return Response(content=encoded.tobytes(), media_type="image/jpeg")

    @app.post("/api/voice/ptt/start")
    def ptt_start() -> dict:
        if session.listening_paused or session.device.playback_active:
            raise ValueError("Listening is paused while a reply plays.")
        accepted = session.device.request_record()
        return {"recording": accepted, "device": session.device.status()}

    @app.post("/api/voice/ptt/stop")
    def ptt_stop() -> dict:
        session.device.stop_record()
        return session.device.status()

    def _transcribe_audio(payload: bytes) -> str:
        text = ""
        if session.conversation.config.deepseek_api_key.strip() or session.conversation.config.openai_api_key.strip():
            text = (session.conversation.hear_words(payload) or "").strip()
        if not text:
            try:
                text = transcribe(settings, payload)
            except RuntimeError as exc:
                if session.conversation.config.deepseek_api_key.strip() or session.conversation.config.openai_api_key.strip():
                    return ""
                raise ValueError(str(exc)) from exc
        return text

    @app.post("/api/voice/audio")
    async def voice_audio(
        audio: UploadFile = File(...),
        transcript: str = Form(""),
    ) -> dict:
        payload = await audio.read()
        text = transcript.strip()
        if not text:
            text = _transcribe_audio(payload)
        return session.accept_voice(text, payload)

    @app.post("/api/voice/playback")
    def playback(body: PlaybackBody) -> dict:
        if body.active:
            session.listening_paused = True
            return session.public_state()
        return session.playback_finished()

    @app.get("/api/voice/latest.wav")
    def latest_wav() -> Response:
        if not session.tts_wav:
            raise HTTPException(status_code=404, detail="No speech audio is ready.")
        return Response(content=session.tts_wav, media_type="audio/wav")

    @app.get("/api/voice/pcm")
    def voice_pcm(utterance: int, offset: int = 0) -> Response:
        return Response(content=session.voice_pcm(utterance, offset), media_type="application/octet-stream")

    @app.post("/api/device/hello")
    def hello(body: HelloBody) -> dict:
        session.device.hello_from(body.model_dump())
        return {"ok": True, "pending": session.device.pending()}

    @app.get("/api/device/pending")
    def pending() -> dict:
        return session.device.pending()

    @app.post("/api/device/frame")
    async def device_frame(request: Request) -> dict:
        payload = await _binary_upload(request, "frame")

        def look() -> dict:
            session.device.submit_frame(payload)
            image = decode_image(payload)
            if session.button_phase == "need_reference":
                return session.observe_image(image, force=True)
            return session.observe_image(image, force=False)

        return await asyncio.to_thread(look)

    @app.post("/api/device/button")
    def button_pressed(body: ButtonBody | None = None) -> dict:
        return session.on_button(hold=bool(body and body.hold))

    @app.post("/api/device/button-frame")
    async def button_frame(request: Request) -> dict:
        payload = await _binary_upload(request, "frame")

        def look() -> dict:
            session.device.submit_frame(payload)
            return session.on_button_frame(decode_image(payload))

        return await asyncio.to_thread(look)

    @app.post("/api/device/audio")
    async def device_audio(request: Request) -> dict:
        payload = await _binary_upload(request, "audio")

        def hear() -> dict:
            session.device.submit_audio(payload)
            if session.listening_paused and not session.expects_setup_answer():
                raise ValueError("Listening is paused while a reply plays.")
            text = _transcribe_audio(payload)
            return session.accept_voice(text, payload)

        return await asyncio.to_thread(hear)

    @app.post("/api/device/unable")
    def unable(body: UnableBody) -> dict:
        if session.device.action == body.action:
            session.device.action = "idle"
        session.device.hello["last_error"] = body.reason
        return session.device.status()

    @app.get("/api/device/play")
    def play() -> Response:
        wav = session.device.take_playback()
        if not wav:
            raise HTTPException(status_code=404, detail="No playback is queued.")
        return Response(content=wav, media_type="audio/wav")

    @app.post("/api/device/play-done")
    def play_done() -> dict:
        return session.playback_finished()

    @app.post("/api/device/diag/capture")
    def diag_capture() -> dict:
        session.device.request_capture()
        return session.device.status()

    @app.post("/api/device/diag/record")
    def diag_record() -> dict:
        if not session.device.request_record():
            raise ValueError("Listening is paused while a reply plays.")
        return session.device.status()

    @app.post("/api/audio/volume")
    def audio_volume(body: VolumeBody) -> dict:
        return session.set_volume(body.volume)

    @app.post("/api/device/diag/tone")
    def diag_tone() -> dict:
        session.device.queue_play(board_wav(tone_wav(), session.volume / 100))
        session.listening_paused = True
        return session.device.status()

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app


app = create_app()
