"""Shared Pydantic response and error envelope contracts."""

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

DataT = TypeVar("DataT")


class ErrorDetail(BaseModel):
    """Standardized error entry inside the common API response envelope."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=1, description="Stable machine-readable error code.")
    message: str = Field(..., min_length=1, description="Safe human-readable error message.")
    field: str | None = Field(default=None, description="Optional failing request field path.")


class APIResponse(BaseModel, Generic[DataT]):
    """Common API response envelope returned by all platform endpoints."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., min_length=1, description="Correlation/request identifier.")
    service: str = Field(..., min_length=1, description="Originating platform or adapter service.")
    api_version: str = Field(default="v1", description="API version identifier.")
    status: Literal["success", "error"] = Field(..., description="Overall response status.")
    data: DataT | None = Field(default=None, description="Success payload, or null on error.")
    errors: list[ErrorDetail] = Field(default_factory=list, description="List of error entries.")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Execution and mode metadata.")
