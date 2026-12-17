"""Predefined bounded workflow definitions."""

from app.services.orchestrator.models import WorkflowDefinition, WorkflowStepSpec

SYNTHETIC_ONBOARDING_CASE = WorkflowDefinition(
    workflow_type="synthetic_onboarding_case",
    description=(
        "Bounded sequential workflow: Document Intelligence -> Explainable Credit Risk -> "
        "Agentic Workflow (plus optional Multilingual Voice AI when explicitly requested)."
    ),
    steps=(
        WorkflowStepSpec(
            step_name="document_extraction",
            service_name="document-intelligence",
            required=True,
            retryable_on_transient=True,
            max_retries=1,
        ),
        WorkflowStepSpec(
            step_name="risk_evaluation",
            service_name="risk-ai",
            required=True,
            retryable_on_transient=True,
            max_retries=1,
        ),
        WorkflowStepSpec(
            step_name="agentic_case_creation",
            service_name="agentic-workflow",
            required=True,
            retryable_on_transient=False,
            max_retries=0,
        ),
        WorkflowStepSpec(
            step_name="voice_assistance",
            service_name="voice-ai",
            required=False,
            retryable_on_transient=True,
            max_retries=1,
        ),
    ),
    max_steps=4,
)

WORKFLOW_DEFINITIONS: dict[str, WorkflowDefinition] = {
    SYNTHETIC_ONBOARDING_CASE.workflow_type: SYNTHETIC_ONBOARDING_CASE,
}
