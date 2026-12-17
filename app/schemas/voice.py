"""Pydantic contracts for Multilingual Voice AI (Project 3) integration."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SupportedLanguage = Literal["en", "hi", "ta", "te", "mr"]
VoiceChannel = Literal["text", "voice_transcript"]


class VoiceAssistRequest(BaseModel):
    """Validated explicit text/transcript query for Multilingual Voice AI."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Synthetic conversation session identifier.",
    )
    query_text: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Explicit synthetic user query or transcript text.",
    )
    language: SupportedLanguage = Field(
        default="en",
        description="ISO language code supported by the prototype (en, hi, ta, te, mr).",
    )
    channel: VoiceChannel = Field(
        default="text",
        description="Interaction channel mode.",
    )
    case_id: str | None = Field(
        default=None,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Optional synthetic case identifier.",
    )
    metadata: dict[str, str] = Field(
        default_factory=dict,
        description="Optional non-sensitive metadata tags.",
    )

    @field_validator("query_text")
    @classmethod
    def validate_non_blank_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query_text must not be blank")
        return cleaned


class VoiceAssistData(BaseModel):
    """Normalized multilingual assistance response payload."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., min_length=1)
    language: SupportedLanguage
    channel: VoiceChannel
    response_text: str = Field(..., min_length=1)
    intent_detected: str = Field(..., min_length=1)
    warnings: list[str] = Field(default_factory=list)
    synthetic_data: Literal[True] = True
    service_mode: Literal["mock", "real"]
