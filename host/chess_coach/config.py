"""Load host settings. Missing files fall back to the defaults in code."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import os

import yaml

HOST_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = HOST_ROOT.parent


@dataclass
class LevelConfig:
    elo: int
    movetime_ms: int


@dataclass
class AppConfig:
    server_host: str = "0.0.0.0"
    server_port: int = 8000
    stockfish_path: str = ""
    levels: dict[str, LevelConfig] = field(default_factory=dict)
    analysis_depth: int = 12
    analysis_multipv: int = 3
    analysis_movetime_ms: int = 500
    mistake_cp: int = 150
    auto_commit: bool = False
    settle_frames: int = 3
    blur_variance_min: float = 35.0
    change_threshold: float = 0.08
    score_margin: float = 3.0
    min_score: float = 10.0
    max_changed_squares: int = 8
    warp_size: int = 400
    whisper_bin: str = ""
    whisper_model: str = ""
    piper_bin: str = ""
    piper_model: str = ""
    llm_provider: str = "gemini"
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    deepseek_voice: str = "tide"
    deepseek_api_key: str = ""
    openai_vision_model: str = "gpt-6.2-sol"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    gemini_model: str = ""
    gemini_voice: str = "Fenrir"
    gemini_api_key: str = ""
    cursor_api_key: str = ""
    openai_api_key: str = ""
    default_mode: str = "opponent"
    default_difficulty: str = "medium"
    default_user_color: str = "white"
    default_comment_frequency: str = "mistakes"
    language: str = "en"
    data_dir: Path = field(default_factory=lambda: HOST_ROOT / "data")

    def level(self, name: str) -> LevelConfig:
        key = name.lower()
        if key not in self.levels:
            raise KeyError(key)
        return self.levels[key]


def default_levels() -> dict[str, LevelConfig]:
    return {
        "beginner": LevelConfig(800, 200),
        "easy": LevelConfig(1200, 400),
        "medium": LevelConfig(1600, 800),
        "hard": LevelConfig(2000, 1500),
    }


def _levels_from(raw: dict | None) -> dict[str, LevelConfig]:
    levels = default_levels()
    for name, item in (raw or {}).items():
        key = str(name).lower()
        if key not in levels or not isinstance(item, dict):
            continue
        current = levels[key]
        levels[key] = LevelConfig(
            elo=int(item.get("elo", current.elo)),
            movetime_ms=int(item.get("movetime_ms", current.movetime_ms)),
        )
    return levels


def load_config(path: Path | None = None) -> AppConfig:
    """Load YAML if it exists. Environment GEMINI_API_KEY overrides the file."""
    config = AppConfig(levels=default_levels())
    chosen = path
    if chosen is None:
        env = os.environ.get("CHESS_COACH_CONFIG")
        if env:
            chosen = Path(env)
        else:
            local = HOST_ROOT / "config.yaml"
            chosen = local if local.exists() else None
    raw: dict = {}
    if chosen is not None and Path(chosen).exists():
        loaded = yaml.safe_load(Path(chosen).read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            raw = loaded

    server = raw.get("server") or {}
    stockfish = raw.get("stockfish") or {}
    analysis = stockfish.get("analysis") or {}
    vision = raw.get("vision") or {}
    speech = raw.get("speech") or {}
    llm = raw.get("llm") or {}
    game = raw.get("game") or {}

    config.server_host = str(server.get("host", config.server_host))
    config.server_port = int(server.get("port", config.server_port))
    config.stockfish_path = str(stockfish.get("path", config.stockfish_path))
    config.levels = _levels_from(stockfish.get("levels"))
    config.analysis_depth = int(analysis.get("depth", config.analysis_depth))
    config.analysis_multipv = int(analysis.get("multipv", config.analysis_multipv))
    config.analysis_movetime_ms = int(analysis.get("movetime_ms", config.analysis_movetime_ms))
    config.mistake_cp = int(stockfish.get("mistake_cp", config.mistake_cp))
    config.auto_commit = bool(vision.get("auto_commit", config.auto_commit))
    config.settle_frames = int(vision.get("settle_frames", config.settle_frames))
    config.blur_variance_min = float(vision.get("blur_variance_min", config.blur_variance_min))
    config.change_threshold = float(vision.get("change_threshold", config.change_threshold))
    config.score_margin = float(vision.get("score_margin", config.score_margin))
    config.min_score = float(vision.get("min_score", config.min_score))
    config.max_changed_squares = int(vision.get("max_changed_squares", config.max_changed_squares))
    config.warp_size = int(vision.get("warp_size", config.warp_size))
    config.whisper_bin = str(speech.get("whisper_bin", ""))
    config.whisper_model = str(speech.get("whisper_model", ""))
    config.piper_bin = str(speech.get("piper_bin", ""))
    config.piper_model = str(speech.get("piper_model", ""))
    config.llm_provider = str(llm.get("provider", config.llm_provider)).lower()
    config.openai_vision_model = str(llm.get("openai_vision_model", config.openai_vision_model) or config.openai_vision_model)
    config.ollama_url = str(llm.get("ollama_url", config.ollama_url))
    config.ollama_model = str(llm.get("ollama_model", ""))
    config.gemini_model = str(llm.get("gemini_model", ""))
    config.gemini_voice = str(llm.get("gemini_voice", "Fenrir") or "Fenrir")
    file_key = str(llm.get("gemini_api_key", "") or "")
    config.gemini_api_key = os.environ.get("GEMINI_API_KEY", file_key)
    file_cursor = str(llm.get("cursor_api_key", "") or "")
    config.cursor_api_key = os.environ.get("CURSOR_API_KEY", file_cursor)
    config.deepseek_base_url = str(llm.get("deepseek_base_url", config.deepseek_base_url) or config.deepseek_base_url)
    config.deepseek_model = str(llm.get("deepseek_model", config.deepseek_model) or config.deepseek_model)
    config.deepseek_voice = str(llm.get("deepseek_voice", config.deepseek_voice) or config.deepseek_voice)
    file_deepseek = str(llm.get("deepseek_api_key", "") or "")
    config.deepseek_api_key = os.environ.get("DEEPSEEK_API_KEY", file_deepseek)
    file_openai = str(llm.get("openai_api_key", "") or "")
    config.openai_api_key = os.environ.get("OPENAI_API_KEY", file_openai)
    config.default_mode = str(game.get("default_mode", config.default_mode))
    config.default_difficulty = str(game.get("default_difficulty", config.default_difficulty))
    config.default_user_color = str(game.get("default_user_color", config.default_user_color))
    config.default_comment_frequency = str(
        game.get("default_comment_frequency", config.default_comment_frequency)
    )
    file_lang = str(game.get("language", config.language) or config.language)
    config.language = os.environ.get("COACH_LANGUAGE", file_lang).strip().lower() or "en"
    config.data_dir = HOST_ROOT / "data"
    return config
