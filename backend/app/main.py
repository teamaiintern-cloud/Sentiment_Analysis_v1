"""FastAPI entrypoint for Modules 13 & 14 Customer Feedback & Sentiment Intelligence."""

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.health import router as health_router
from app.core.logging import configure_logging
from app.features.ingestion.router import router as ingestion_router
from app.features.insights.router import (
    curation_router,
    highlights_router,
    sentiment_obs_router,
    themes_router,
)
from app.features.pii_redaction.router import router as privacy_router
from app.features.catalog.router import catalog_router
from app.features.competitors.router import router as competitors_router
from app.features.returns.router import router as returns_router
from app.features.sentiment.router import router as sentiment_router
from app.features.translation.router import router as translation_router
from app.features.voice.router import router as voice_router

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Pre-warm NLP, PII, intent ML, and Gemini singletons once at startup."""
    try:
        from app.features.pii_redaction.engine import get_analyzer, get_spacy_nlp
        from app.features.sentiment.clause_split import get_nlp
        from app.features.sentiment.intent_model import _pipeline as warm_intent_pipeline
        from app.providers.gemini.client import warm_gemini_singleton

        get_spacy_nlp()
        get_analyzer()
        get_nlp()
        warm_intent_pipeline()
        warm_gemini_singleton()
        logger.info("Startup warmup complete: spaCy, Presidio, VADER, sklearn intent model, and Gemini singletons ready.")
    except Exception as exc:
        logger.warning("Startup singleton warmup partially skipped: %s", exc)
    yield


app = FastAPI(
    title="Customer Feedback & Sentiment Intelligence (Modules 13 & 14)",
    version="2.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:5051",
        "http://localhost:5051",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(ingestion_router)
app.include_router(catalog_router)
app.include_router(competitors_router)
app.include_router(returns_router)
app.include_router(privacy_router)
app.include_router(translation_router)
app.include_router(voice_router)
app.include_router(sentiment_router)
app.include_router(themes_router)
app.include_router(sentiment_obs_router)
app.include_router(highlights_router)
app.include_router(curation_router)
