"""Local faster-whisper for Mandarin speech-to-text.

Lazy-loaded singleton, but `preload()` is called at app startup so the first
real request doesn't pay the ~5–10s GPU init cost.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from pathlib import Path

from app.config import settings


log = logging.getLogger(__name__)


class WhisperError(RuntimeError):
    pass


_model = None
_lock = threading.Lock()


def _build_model():
    # Honor HF_OFFLINE before importing huggingface_hub (faster-whisper pulls it
    # in transitively to fetch model metadata). Setting the env vars after the
    # import is a no-op.
    if settings.hf_offline:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise WhisperError("faster-whisper is not installed") from e

    device = settings.whisper_device
    compute = settings.whisper_compute_type

    # If the user asks for CUDA but ctranslate2 didn't find a CUDA device,
    # fail fast with a clear error rather than silently running on CPU at
    # 1/30th the speed.
    if device == "cuda":
        try:
            import ctranslate2
            if ctranslate2.get_cuda_device_count() == 0:
                raise WhisperError(
                    "WHISPER_DEVICE=cuda but no CUDA device visible to ctranslate2. "
                    "Install a GPU driver / CUDA toolkit, or set WHISPER_DEVICE=cpu."
                )
        except ImportError:
            pass  # faster-whisper would have failed above

    log.info("Loading faster-whisper model=%s device=%s compute=%s offline=%s",
             settings.whisper_model, device, compute, settings.hf_offline)
    t0 = time.time()
    model = WhisperModel(
        settings.whisper_model,
        device=device,
        compute_type=compute,
        local_files_only=settings.hf_offline,
    )
    log.info("faster-whisper ready in %.1fs", time.time() - t0)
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
        log.warning("Whisper preload failed: %s", e)


def _transcribe_sync(audio_path: Path, language: str) -> str:
    model = _load()
    size = audio_path.stat().st_size if audio_path.is_file() else 0
    log.info("whisper transcribe path=%s bytes=%d lang=%s", audio_path, size, language)

    # First pass: VAD on, but with a generous min_silence threshold so the
    # filter doesn't shred a soft-spoken speaker into "all silence". Default
    # min_silence_duration_ms in faster-whisper is 2000; we drop to 500 because
    # the user reported whisper "isn't hearing anything" — the most common
    # cause is the VAD chunker discarding the entire clip.
    def run(*, vad: bool) -> tuple[str, int]:
        segments, _info = model.transcribe(
            str(audio_path),
            language=language,
            beam_size=5,
            vad_filter=vad,
            vad_parameters={"min_silence_duration_ms": 500} if vad else None,
        )
        # Materialize so we can count segments for diagnostics.
        seg_list = list(segments)
        return "".join(s.text for s in seg_list).strip(), len(seg_list)

    text, n = run(vad=True)
    log.info("whisper pass1(vad=on) segments=%d chars=%d", n, len(text))
    if text:
        return text

    # Empty result — most likely the VAD ate everything. Retry with VAD off so
    # the user at least gets the raw decode rather than silently nothing.
    text, n = run(vad=False)
    log.info("whisper pass2(vad=off) segments=%d chars=%d", n, len(text))
    return text


async def transcribe(audio_path: Path, language: str = "zh") -> str:
    """Run blocking transcription in a thread pool so the event loop stays free."""
    try:
        return await asyncio.to_thread(_transcribe_sync, audio_path, language)
    except Exception as e:
        raise WhisperError(str(e)) from e
