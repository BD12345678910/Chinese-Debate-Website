from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


# Anchor .env to the backend root (parent of app/) so settings resolve the same
# way regardless of the cwd uvicorn is started from.
_BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_BACKEND_ROOT / ".env", extra="ignore")

    data_dir: Path = Path("data")
    db_path: Path = Path("data/app.db")
    audio_dir: Path = Path("data/audio")
    corpus_dir: Path = Path("data/Chinese_Debate_Documents")

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"

    # faster-whisper local model.
    # Models: tiny / base / small / medium / large-v3 (size & accuracy ↑).
    # large-v3 + float16 on GPU gives best Mandarin accuracy at near real-time.
    whisper_model: str = "large-v3"
    whisper_device: str = "cuda"
    whisper_compute_type: str = "float16"

    embedding_model: str = "BAAI/bge-m3"
    embedding_dim: int = 1024
    # Run the embedding model on the same GPU as whisper by default. Set to
    # "cpu" to fall back when CUDA is unavailable.
    embedding_device: str = "cuda"
    # fp16 inference roughly halves memory + ~2× throughput on modern GPUs.
    # Set to "float32" if you hit numerical issues.
    embedding_compute_type: str = "float16"

    # Eagerly load whisper + embedding models on app startup. Adds ~5–10s
    # to boot but avoids the first-request stall users see otherwise.
    preload_local_models: bool = True

    # When True, skip every HuggingFace network round-trip and load the whisper
    # + BGE-M3 weights from the local cache only (default ~/.cache/huggingface).
    # Required when huggingface.co is unreachable from this machine; also a
    # nice latency win even when reachable, since otherwise both libraries poll
    # the hub for revision metadata on every cold start. Models must already
    # have been downloaded once (run a fetch on a machine that can reach HF, or
    # mount the cache from elsewhere).
    hf_offline: bool = False

    jwt_secret: str = "dev-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_hours: int = 24 * 7

    cors_origins: list[str] = ["http://localhost:5173"]

    # Proxy used only for outbound web search (the DuckDuckGo HTML endpoint).
    # html.duckduckgo.com is blocked from mainland China without a proxy, so
    # set this to e.g. socks5://127.0.0.1:33211 or http://127.0.0.1:7890 if
    # the host can't reach DDG directly. DeepSeek + HuggingFace traffic is not
    # routed through this; configure those via their own env vars if needed.
    search_proxy: str = ""


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
settings.audio_dir.mkdir(parents=True, exist_ok=True)
