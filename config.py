"""Configuração do motor de vídeo integrado ao Fashion Ads Manager."""
from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "data" / "videos"
PRODUCTS_DIR = BASE_DIR / "data" / "images"
BACKGROUNDS_DIR = BASE_DIR / "data" / "video_backgrounds"
MUSIC_DIR = BASE_DIR / "data" / "Music"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:4b")
SD_CLI = ""
FLUX_MODELS_DIR = ""
FLUX_THREADS = 0
FLUX_EXTRA_ARGS = ""
for _path in (OUTPUT_DIR, PRODUCTS_DIR, BACKGROUNDS_DIR):
    _path.mkdir(parents=True, exist_ok=True)
