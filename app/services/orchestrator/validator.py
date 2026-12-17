"""Input/output contract validation and cross-service payload mapping."""

from pydantic import ValidationError

from app.schemas.document import DocumentExtractData, DocumentExtractRequest
from app.schemas.orchestrator import WorkflowLaunchRequest
from app.schemas.risk import RiskEvaluateData, RiskEvaluateRequest
from app.schemas.voice import VoiceAssistRequest
from app.schemas.workflow import WorkflowCaseRequest
from app.services.orchestrator.definitions import WORKFLOW_DEFINITIONS
from app.services.orchestrator.error_handler import WorkflowValidationError
from app.services.orchestrator.models import WorkflowDefinition


class WorkflowValidator:
    """Validates workflow definitions and maps validated outputs between AI services."""

    @staticmethod
    def validate_definition(workflow_type: str) -> WorkflowDefinition:
        definition = WORKFLOW_DEFINITIONS.get(workflow_type)
        if definition is None:
            raise WorkflowValidationError(
                f"Unsupported workflow_type '{workflow_type}'.",
                code="UNSUPPORTED_WORKFLOW_TYPE",
            )
        return definition

    @staticmethod
    def build_document_request(payload: WorkflowLaunchRequest) -> DocumentExtractRequest:
        return payload.document

    @staticmethod
    def validate_and_map_risk_input(
        payload: WorkflowLaunchRequest,
        doc_data: DocumentExtractData,
    ) -> RiskEvaluateRequest:
        """Map validated Document AI fields + risk features into RiskEvaluateRequest."""
        if not doc_data.synthetic_data:
            raise WorkflowValidationError(
                "Document AI output must be explicitly marked synthetic_data=True.",
                run_id=None,
            )

        fields = doc_data.extracted_fields
        applicant_alias = fields.get("applicant_alias") or fields.get("employee_alias")
        extracted_income = fields.get("reported_monthly_inflow")
        if extracted_income is None:
            extracted_income = fields.get("net_synthetic_pay")

        if not isinstance(applicant_alias, str) or not applicant_alias.strip():
            raise WorkflowValidationError(
                "Document extraction output did not yield a valid applicant_alias for risk evaluation.",
            )
        if not isinstance(extracted_income, (int, float)) or isinstance(extracted_income, bool):
            raise WorkflowValidationError(
                "Document extraction output did not yield a numeric monthly income figure for risk evaluation.",
            )

        try:
            return RiskEvaluateRequest(
                case_id=payload.case_reference,
                applicant_alias=applicant_alias.strip(),
                monthly_synthetic_income=float(extracted_income),
                monthly_synthetic_obligations=payload.risk_features.monthly_synthetic_obligations,
                synthetic_credit_utilization=payload.risk_features.synthetic_credit_utilization,
                synthetic_history_months=payload.risk_features.synthetic_history_months,
                requested_synthetic_amount=payload.risk_features.requested_synthetic_amount,
                currency=payload.risk_features.currency,
                metadata={"workflow_type": payload.workflow_type, "document_id": doc_data.document_id},
            )
        except ValidationError as exc:
            raise WorkflowValidationError(
                f"Mapped risk evaluation input failed contract validation: {exc.errors()[0].get('msg', 'invalid input')}"
            ) from exc

    @staticmethod
    def validate_and_map_agentic_input(
        payload: WorkflowLaunchRequest,
        doc_data: DocumentExtractData,
        risk_data: RiskEvaluateData,
    ) -> WorkflowCaseRequest:
        """Map validated Document AI + Risk AI outputs into WorkflowCaseRequest."""
        fields = doc_data.extracted_fields
        applicant_alias = (
            fields.get("applicant_alias")
            or fields.get("employee_alias")
            or "Synthetic Applicant"
        )
        try:
            return WorkflowCaseRequest(
                case_reference=payload.case_reference,
                applicant_alias=str(applicant_alias).strip(),
                document_id=doc_data.document_id,
                educational_risk_score=risk_data.educational_risk_score,
                risk_category=risk_data.risk_category,
                summary_notes=payload.summary_notes,
                require_human_review=payload.require_human_review,
                metadata={
                    "workflow_type": payload.workflow_type,
                    "risk_category": risk_data.risk_category,
                },
            )
        except ValidationError as exc:
            raise WorkflowValidationError(
                f"Mapped agentic workflow input failed contract validation: {exc.errors()[0].get('msg', 'invalid input')}"
            ) from exc

    @staticmethod
    def validate_and_map_voice_input(
        payload: WorkflowLaunchRequest,
    ) -> VoiceAssistRequest | None:
        """Build VoiceAssistRequest only when an optional voice_query was supplied."""
        if payload.voice_query is None:
            return None
        try:
            return VoiceAssistRequest(
                session_id=payload.voice_query.session_id,
                query_text=payload.voice_query.query_text,
                language=payload.voice_query.language,
                channel=payload.voice_query.channel,
                case_id=payload.case_reference,
                metadata={"workflow_type": payload.workflow_type},
            )
        except ValidationError as exc:
            raise WorkflowValidationError(
                f"Mapped voice assistance input failed contract validation: {exc.errors()[0].get('msg', 'invalid input')}"
            ) from exc
