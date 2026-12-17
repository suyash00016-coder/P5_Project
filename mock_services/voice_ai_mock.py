"""Standalone mock Multilingual Voice AI (Project 3) service using synthetic responses."""

from uuid import uuid4

from fastapi import FastAPI, Header, Response

from app.schemas.common import APIResponse
from app.schemas.voice import SupportedLanguage, VoiceAssistData, VoiceAssistRequest

app = FastAPI(
    title="Mock Multilingual Voice AI Service",
    description="Standalone synthetic Multilingual Voice/Text AI mock service for Project 5.",
    version="v1",
)

_TEMPLATES: dict[SupportedLanguage, dict[str, str]] = {
    "en": {
        "status": "Mock assistant (EN): Synthetic case review is active in educational prototype mode.",
        "general": "Mock assistant (EN): Thank you for your synthetic inquiry. No real financial action is taken.",
    },
    "hi": {
        "status": "Mock assistant (HI): आपका सिंथेटिक केस समीक्षा चरण में है (केवल शैक्षिक प्रोटोटाइप)।",
        "general": "Mock assistant (HI): आपके सिंथेटिक प्रश्न के लिए धन्यवाद। यह केवल डेमो प्रतिक्रिया है।",
    },
    "ta": {
        "status": "Mock assistant (TA): உங்கள் செயற்கை வழக்கு மதிப்பாய்வில் உள்ளது (கல்வி முன்மாதிரி மட்டும்).",
        "general": "Mock assistant (TA): உங்கள் செயற்கை கேள்விக்கு நன்றி. இது டெமோ பதில் மட்டுமே.",
    },
    "te": {
        "status": "Mock assistant (TE): మీ సింథటిక్ కేసు సమీక్షలో ఉంది (విద్యా నమూనా మాత్రమే).",
        "general": "Mock assistant (TE): మీ సింథటిక్ ప్రశ్నకు ధన్యవాదాలు. ఇది డెమో స్పందన మాత్రమే.",
    },
    "mr": {
        "status": "Mock assistant (MR): तुमची सिंथेटिक केस पुनरावलोकन टप्प्यात आहे (केवळ शैक्षणिक नमुना).",
        "general": "Mock assistant (MR): तुमच्या सिंथेटिक प्रश्नाबद्दल धन्यवाद. ही फक्त डेमो प्रतिक्रिया आहे.",
    },
}


def _resolve_mock_request_id(header_value: str | None) -> str:
    if header_value and header_value.strip():
        return header_value.strip()
    return f"mock_voice_{uuid4().hex[:12]}"


@app.get("/health")
async def health(
    response: Response,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> dict[str, str]:
    """Return mock Voice AI health status and echo X-Request-ID."""
    req_id = _resolve_mock_request_id(x_request_id)
    response.headers["X-Request-ID"] = req_id
    return {
        "status": "healthy",
        "service": "voice-ai-mock",
        "mode": "mock",
        "version": "v1",
    }


@app.post("/api/v1/assist", response_model=APIResponse[VoiceAssistData])
async def assist(
    payload: VoiceAssistRequest,
    response: Response,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> APIResponse[VoiceAssistData]:
    """Return a deterministic multilingual synthetic response clearly labeled as mock."""
    req_id = _resolve_mock_request_id(x_request_id)
    response.headers["X-Request-ID"] = req_id

    lowered = payload.query_text.lower()
    if "status" in lowered or "case" in lowered or payload.case_id:
        intent = "synthetic_case_status_faq"
        reply = _TEMPLATES[payload.language]["status"]
    else:
        intent = "synthetic_general_faq"
        reply = _TEMPLATES[payload.language]["general"]

    data = VoiceAssistData(
        session_id=payload.session_id,
        language=payload.language,
        channel=payload.channel,
        response_text=reply,
        intent_detected=intent,
        warnings=["MOCK_SERVICE_OUTPUT: synthetic text response for prototype only"],
        synthetic_data=True,
        service_mode="mock",
    )

    return APIResponse[VoiceAssistData](
        request_id=req_id,
        service="voice-ai-mock",
        api_version="v1",
        status="success",
        data=data,
        errors=[],
        metadata={
            "mode": "mock",
            "synthetic": True,
            "language": payload.language,
        },
    )
