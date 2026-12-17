"""Starlette HTTP wrapper for Project 3: Multilingual Voice AI Assistant (MVAA)."""

from __future__ import annotations

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

P3_DIR = Path(
    os.environ.get(
        "P3_PROJECT_DIR",
        r"F:\fun\bajaj\P3\P3_Project\multilingual-voice-assistant",
    )
)
if str(P3_DIR) not in sys.path:
    sys.path.insert(0, str(P3_DIR))

from config import (  # noqa: E402
    EMBEDDING_DEVICE,
    EMBEDDING_MODEL_NAME,
    RETRIEVAL_SIMILARITY_THRESHOLD,
    SUPPORTED_LANGUAGES,
)
from src.embeddings.embedding_engine import EmbeddingEngine  # noqa: E402
from src.response.response_pipeline import ResponsePipeline  # noqa: E402
from src.retrieval.semantic_retriever import SemanticRetriever  # noqa: E402
from src.retrieval.vector_store import FAISSVectorStore  # noqa: E402

from service_wrappers.common import (  # noqa: E402
    REQUEST_ID_HEADER,
    envelope_response,
    error_envelope,
    read_json_body,
    resolve_request_id,
)

SERVICE_NAME = "voice-ai-real"
_STATE: dict[str, Any] = {"pipeline": None, "load_error": None}


def _initialize_pipeline() -> None:
    try:
        engine = EmbeddingEngine(model_name=EMBEDDING_MODEL_NAME, device=EMBEDDING_DEVICE)
        store = FAISSVectorStore(model_name=EMBEDDING_MODEL_NAME)
        store.load_or_build(embedding_engine=engine)
        retriever = SemanticRetriever(
            embedding_engine=engine,
            vector_store=store,
            similarity_threshold=RETRIEVAL_SIMILARITY_THRESHOLD,
        )
        _STATE["pipeline"] = ResponsePipeline(semantic_retriever=retriever)
        _STATE["load_error"] = None
    except Exception as exc:  # noqa: BLE001
        _STATE["pipeline"] = None
        _STATE["load_error"] = type(exc).__name__


@asynccontextmanager
async def lifespan(_app: Starlette):
    _initialize_pipeline()
    yield


async def health(request: Request) -> JSONResponse:
    """Report healthy only after E5 embedding engine and FAISS index finish loading."""
    req_id = resolve_request_id(request)
    is_ready = _STATE["pipeline"] is not None
    return JSONResponse(
        status_code=200,
        content={
            "status": "healthy" if is_ready else "degraded",
            "service": SERVICE_NAME,
            "mode": "real",
            "version": "v1",
        },
        headers={REQUEST_ID_HEADER: req_id},
    )


async def assist(request: Request) -> JSONResponse:
    """Invoke Project 3 ResponsePipeline.run for en, hi, and mr; reject unsupported languages."""
    req_id = resolve_request_id(request)
    pipeline: ResponsePipeline | None = _STATE["pipeline"]
    if pipeline is None:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="SERVICE_UNAVAILABLE",
            message="Project 3 retrieval pipeline is not loaded.",
            status_code=503,
            retryable=True,
        )

    try:
        body = await read_json_body(request)
    except ValueError as exc:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="INVALID_REQUEST",
            message=str(exc),
            status_code=422,
        )

    session_id = str(body.get("session_id") or "").strip()
    query_text = body.get("query_text")
    language = str(body.get("language") or "en").strip().lower()
    channel = str(body.get("channel") or "text").strip()

    if not session_id or not isinstance(query_text, str) or not query_text.strip():
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="INVALID_REQUEST",
            message="session_id and non-blank query_text are required.",
            status_code=422,
        )

    if language not in SUPPORTED_LANGUAGES:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="UNSUPPORTED_LANGUAGE",
            message=(
                f"Language '{language}' is not supported by Project 3 (supported: "
                f"{sorted(SUPPORTED_LANGUAGES.keys())})."
            ),
            status_code=422,
        )

    result = pipeline.run(transcript=query_text, selected_language=language)
    warnings = [
        f"retrieval_status={result.retrieval_status}",
        f"response_status={result.response_status}",
    ]
    if result.faq_id:
        warnings.append(f"faq_id={result.faq_id}")

    return envelope_response(
        request_id=req_id,
        service=SERVICE_NAME,
        status="success",
        data={
            "session_id": session_id,
            "language": result.response_language,
            "channel": channel,
            "response_text": result.final_answer,
            "intent_detected": result.faq_id or result.response_status,
            "warnings": warnings,
            "synthetic_data": True,
            "service_mode": "real",
        },
        errors=[],
        metadata={
            "mode": "real",
            "synthetic": True,
            "language": result.response_language,
            "is_grounded_answer": result.is_grounded_answer,
        },
        status_code=200,
    )


app = Starlette(
    lifespan=lifespan,
    routes=[
        Route("/health", health, methods=["GET"]),
        Route("/api/v1/assist", assist, methods=["POST"]),
    ],
)
