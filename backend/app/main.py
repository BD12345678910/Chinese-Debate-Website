import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import embeddings, whisper
from app.auth import router as auth_router
from app.config import settings
from app.db import bootstrap
from app.routers import bug_reports, debates, documents, practice, schedule, scripts, writing


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    bootstrap()
    if settings.preload_local_models:
        # Run heavy model loads off the event-loop thread so /health stays
        # responsive while the GPU warms up.
        asyncio.create_task(asyncio.to_thread(whisper.preload))
        asyncio.create_task(asyncio.to_thread(embeddings.preload))
    yield


app = FastAPI(title="Debate Prep API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(debates.router)
app.include_router(scripts.router)
app.include_router(schedule.router)
app.include_router(practice.router)
app.include_router(documents.router)
app.include_router(writing.router)
app.include_router(bug_reports.router)


@app.get("/health")
def health():
    return {"ok": True}
