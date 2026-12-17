"""Starlette HTTP wrapper for Project 2: Explainable Credit Risk System (ECRS)."""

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

P2_DIR = Path(os.environ.get("P2_PROJECT_DIR", r"F:\fun\bajaj\P2\P2_Project"))
if str(P2_DIR) not in sys.path:
    sys.path.insert(0, str(P2_DIR))

from src.inference.predict import (  # noqa: E402
    InputValidationError,
    explain_single_prediction,
    load_saved_model,
    predict_single_record,
    validate_and_prepare_input,
)

from service_wrappers.common import (  # noqa: E402
    REQUEST_ID_HEADER,
    envelope_response,
    error_envelope,
    read_json_body,
    resolve_request_id,
)

SERVICE_NAME = "risk-ai-real"
_STATE: dict[str, Any] = {"pipeline": None, "metadata": None, "load_error": None}


def _load_model_assets() -> None:
    try:
        pipeline, metadata = load_saved_model(
            model_key="random_forest",
            models_dir=P2_DIR / "models",
        )
        _STATE["pipeline"] = pipeline
        _STATE["metadata"] = metadata
        _STATE["load_error"] = None
    except Exception as exc:  # noqa: BLE001
        _STATE["pipeline"] = None
        _STATE["metadata"] = None
        _STATE["load_error"] = type(exc).__name__


@asynccontextmanager
async def lifespan(_app: Starlette):
    _load_model_assets()
    yield


def _map_p5_to_p2_features(body: dict[str, Any]) -> dict[str, Any]:
    """Explicitly documented synthetic educational mapping from P5 features to P2's 19 UCI predictors.

    This mapping is strictly an educational adapter bridge for synthetic inputs and is NOT
    statistically validated or suitable for real lending/credit decisions.
    """
    income = float(body["monthly_synthetic_income"])
    obligations = float(body["monthly_synthetic_obligations"])
    utilization = float(body["synthetic_credit_utilization"])
    requested_amount = float(body["requested_synthetic_amount"])

    if income < 0 or obligations < 0 or not (0.0 <= utilization <= 1.0) or requested_amount <= 0:
        raise ValueError("Synthetic risk input values are outside permitted bounds.")

    limit_bal = max(1.0, min(10_000_000.0, requested_amount))
    bill_amt = round(min(10_000_000.0, requested_amount * utilization), 2)
    pay_amt = round(min(10_000_000.0, obligations), 2)
    repay_code = 0 if (income > 0 and obligations <= income * 0.5) else 1

    record: dict[str, Any] = {"LIMIT_BAL": limit_bal}
    for i in range(1, 7):
        record[f"BILL_AMT{i}"] = bill_amt
        record[f"PAY_AMT{i}"] = pay_amt
    for code_col in ("PAY_0", "PAY_2", "PAY_3", "PAY_4", "PAY_5", "PAY_6"):
        record[code_col] = repay_code
    return record


async def health(request: Request) -> JSONResponse:
    """Return healthy only when the saved ECRS pipeline is loaded."""
    req_id = resolve_request_id(request)
    is_ready = _STATE["pipeline"] is not None and _STATE["metadata"] is not None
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


async def evaluate(request: Request) -> JSONResponse:
    """Invoke Project 2's saved Random Forest model and SHAP TreeExplainer."""
    req_id = resolve_request_id(request)
    if _STATE["pipeline"] is None or _STATE["metadata"] is None:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="SERVICE_UNAVAILABLE",
            message="Project 2 saved model pipeline is not loaded.",
            status_code=503,
            retryable=True,
        )

    try:
        body = await read_json_body(request)
        for required_key in (
            "case_id",
            "applicant_alias",
            "monthly_synthetic_income",
            "monthly_synthetic_obligations",
            "synthetic_credit_utilization",
            "synthetic_history_months",
            "requested_synthetic_amount",
        ):
            if required_key not in body:
                raise ValueError(f"Missing required field '{required_key}'.")
        if body.get("currency", "SYN") != "SYN":
            raise ValueError("Only synthetic currency 'SYN' is accepted.")
        uci_record = _map_p5_to_p2_features(body)
    except (KeyError, TypeError, ValueError) as exc:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="INVALID_REQUEST",
            message=str(exc),
            status_code=422,
        )

    try:
        prediction = predict_single_record(
            uci_record,
            model_key="random_forest",
            pipeline=_STATE["pipeline"],
            metadata=_STATE["metadata"],
        )
        validated_df, _ = validate_and_prepare_input(uci_record, fitted_pipeline=_STATE["pipeline"])
        shap_info = explain_single_prediction(
            validated_df,
            model_key="random_forest",
            pipeline=_STATE["pipeline"],
            top_k=4,
        )
    except InputValidationError as exc:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="INVALID_REQUEST",
            message=str(exc),
            status_code=422,
        )

    prob = float(prediction["positive_class_probability"])
    score = round(max(0.0, min(100.0, prob * 100.0)), 2)
    if score < 30.0:
        category = "low"
    elif score < 55.0:
        category = "moderate"
    elif score < 75.0:
        category = "elevated"
    else:
        category = "high"

    factors: list[str] = []
    for item in shap_info.get("top_positive_contributions", [])[:2]:
        factors.append(f"+{item['source_feature']} (shap={item['shap_value']})")
    for item in shap_info.get("top_negative_contributions", [])[:2]:
        factors.append(f"-{item['source_feature']} (shap={item['shap_value']})")
    if not factors:
        factors.append(f"model={prediction['model_name']}")

    explanation = (
        f"Real ECRS {prediction['model_name']} ({prediction['experiment_id']}) predicted "
        f"probability={prob} (educational score {score}/100, category={category}) using "
        f"documented synthetic feature mapping."
    )

    return envelope_response(
        request_id=req_id,
        service=SERVICE_NAME,
        status="success",
        data={
            "case_id": str(body["case_id"]),
            "educational_risk_score": score,
            "risk_category": category,
            "explanation": explanation,
            "contributing_factors": factors,
            "educational_disclaimer": (
                f"{prediction['disclaimer']} Synthetic P5-to-UCI educational mapping is not statistically validated."
            ),
            "synthetic_data": True,
            "service_mode": "real",
        },
        errors=[],
        metadata={
            "mode": "real",
            "synthetic": True,
            "educational_only": True,
            "model_key": prediction["model_key"],
            "model_name": prediction["model_name"],
            "experiment_id": prediction["experiment_id"],
            "mapping": "synthetic_educational_v1",
        },
        status_code=200,
    )


app = Starlette(
    lifespan=lifespan,
    routes=[
        Route("/health", health, methods=["GET"]),
        Route("/api/v1/evaluate", evaluate, methods=["POST"]),
    ],
)
