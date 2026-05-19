"""BGE-M3 embedding singleton.

Lazy-loaded, but `preload()` is called at startup so the first request
doesn't stall on the ~2GB model load.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Iterable

import numpy as np

from app.config import settings


log = logging.getLogger(__name__)

_model = None
_lock = threading.Lock()


def _build_model():
    # Honor HF_OFFLINE before importing sentence_transformers / huggingface_hub:
    # the env vars are read at module import time, so flipping them after the
    # import is too late.
    if settings.hf_offline:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

    from sentence_transformers import SentenceTransformer

    device = settings.embedding_device
    if device == "cuda":
        try:
            import torch
            if not torch.cuda.is_available():
                log.warning("EMBEDDING_DEVICE=cuda but torch reports no CUDA device. "
                            "Falling back to CPU.")
                device = "cpu"
        except ImportError:
            device = "cpu"

    log.info("Loading embedding model=%s device=%s compute=%s",
             settings.embedding_model, device, settings.embedding_compute_type)
    t0 = time.time()
    model = SentenceTransformer(settings.embedding_model, device=device)
    # fp16 inference: works on CUDA only. On CPU, half() is unsupported in many
    # ops so we keep float32.
    if device == "cuda" and settings.embedding_compute_type == "float16":
        try:
            model = model.half()
        except Exception as e:  # pragma: no cover — defensive
            log.warning("Could not switch embedding model to fp16: %s", e)
    log.info("embedding model ready in %.1fs", time.time() - t0)
    return model


def _load():
    global _model
    if _model is not None:
        return _model
    with _lock:
        if _model is None:
            _model = _build_model()
    return _model


def preload() -> None:
    """Trigger model load synchronously. Safe to call multiple times."""
    try:
        _load()
    except Exception as e:
        log.warning("Embedding preload failed: %s", e)


def embed_one(text: str) -> np.ndarray:
    """Return a 1-D float32 vector of length settings.embedding_dim."""
    model = _load()
    vec = model.encode([text], normalize_embeddings=True, convert_to_numpy=True)[0]
    return vec.astype(np.float32)


def embed_many(texts: Iterable[str], batch_size: int = 16) -> np.ndarray:
    model = _load()
    return model.encode(
        list(texts),
        normalize_embeddings=True,
        convert_to_numpy=True,
        batch_size=batch_size,
        show_progress_bar=False,
    ).astype(np.float32)


def to_blob(vec: np.ndarray) -> bytes:
    """sqlite-vec accepts raw float32 little-endian bytes."""
    return vec.astype(np.float32).tobytes()
