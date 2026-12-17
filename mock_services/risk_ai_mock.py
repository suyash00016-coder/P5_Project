"""Standalone mock Explainable Credit Risk (Project 2) service using synthetic inputs."""

from uuid import uuid4

from fastapi import FastAPI, Header, Response

from app.schemas.common import APIResponse
from app.schemas.risk import RiskCategory, RiskEvaluateData, RiskEvaluateRequest

app = FastAPI(
    title="Mock Explainable Credit Risk Service",
    description="Standalone synthetic educational Risk AI mock service for Project 5.",
    version="v1",
)


def _resolve_mock_request_id(header_value: str | None) -> str:
    if header_value and header_value.strip():
        return header_value.strip()
    return f"mock_risk_{uuid4().hex[:12]}"


def _compute_educational_risk(payload: RiskEvaluateRequest) -> tuple[float, RiskCategory, list[str], str]:
    """Deterministic educational scoring heuristic on synthetic inputs (not an ML model)."""
    income = max(payload.monthly_synthetic_income, 1.0)
    obligation_ratio = min(payload.monthly_synthetic_obligations / income, 1.5)
    utilization_penalty = payload.synthetic_credit_utilization * 35.0
    obligation_penalty = min(obligation_ratio * 40.0, 45.0)
    history_bonus = min(payload.synthetic_history_months * 0.25, 15.0)

    raw_score = 20.0 + utilization_penalty + obligation_penalty - history_bonus
    score = round(max(5.0, min(95.0, raw_score)), 2)

    if score < 30.0:
        category: RiskCategory = "low"
    elif score < 55.0:
        category = "moderate"
    elif score < 75.0:
        category = "elevated"
    else:
        category = "high"

    factors = [
        f"synthetic_obligation_to_income_ratio={round(obligation_ratio, 2)}",
        f"synthetic_credit_utilization={payload.synthetic_credit_utilization}",
        f"synthetic_history_months={payload.synthetic_history_months}",
    ]
    explanation = (
        f"Educational mock score {score}/100 ({category}) derived from synthetic "
        f"obligation ratio ({round(obligation_ratio, 2)}), utilization "
        f"({payload.synthetic_credit_utilization}), and history length "
        f"({payload.synthetic_history_months} months)."
    )
    return score, category, factors, explanation


@app.get("/health")
async def health(
    response: Response,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> dict[str, str]:
    """Return mock Risk AI health status and echo X-Request-ID."""
    req_id = _resolve_mock_request_id(x_request_id)
    response.headers["X-Request-ID"] = req_id
    return {
        "status": "healthy",
        "service": "risk-ai-mock",
        "mode": "mock",
        "version": "v1",
    }


@app.post("/api/v1/evaluate", response_model=APIResponse[RiskEvaluateData])
async def evaluate_risk(
    payload: RiskEvaluateRequest,
    response: Response,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> APIResponse[RiskEvaluateData]:
    """Return an educational synthetic risk evaluation clearly labeled as mock output."""
    req_id = _resolve_mock_request_id(x_request_id)
    response.headers["X-Request-ID"] = req_id

    score, category, factors, explanation = _compute_educational_risk(payload)
    data = RiskEvaluateData(
        case_id=payload.case_id,
        educational_risk_score=score,
        risk_category=category,
        explanation=explanation,
        contributing_factors=factors,
        educational_disclaimer=(
            "EDUCATIONAL MOCK OUTPUT ONLY: Synthetic risk demonstration; "
            "not a real credit or lending decision."
        ),
        synthetic_data=True,
        service_mode="mock",
    )

    return APIResponse[RiskEvaluateData](
        request_id=req_id,
        service="risk-ai-mock",
        api_version="v1",
        status="success",
        data=data,
        errors=[],
        metadata={
            "mode": "mock",
            "synthetic": True,
            "educational_only": True,
        },
    )
