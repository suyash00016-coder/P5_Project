"""Bounded sequential WorkflowEngine coordinating Projects 1-4."""

import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.db.models import AuditEvent, User, WorkflowRun
from app.db.session import DatabaseOperationError
from app.schemas.orchestrator import WorkflowLaunchRequest, WorkflowReviewRequest
from app.services.orchestrator.definitions import WORKFLOW_DEFINITIONS
from app.services.orchestrator.error_handler import (
    DuplicateReviewError,
    DuplicateWorkflowError,
    SelfReviewForbiddenError,
    WorkflowErrorHandler,
    WorkflowNotFoundError,
    WorkflowNotWaitingError,
    WorkflowOrchestrationError,
    WorkflowValidationError,
)
from app.services.orchestrator.executor import WorkflowStepExecutor
from app.services.orchestrator.models import WorkflowContext, WorkflowResult, WorkflowState
from app.services.orchestrator.state import WorkflowStateManager
from app.services.orchestrator.validator import WorkflowValidator


class WorkflowEngine:
    """Deterministic, bounded orchestrator for cross-service prototype workflows."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._state_manager = WorkflowStateManager()
        self._validator = WorkflowValidator()
        self._executor = WorkflowStepExecutor(settings)

    async def execute(
        self,
        session: Session,
        *,
        payload: WorkflowLaunchRequest,
        request_id: str,
        actor_id: int | None,
        adapters: dict[str, Any],
    ) -> WorkflowResult:
        """Create, validate, and sequentially execute a bounded cross-service workflow."""
        self._check_duplicate_idempotency(
            session,
            idempotency_key=payload.idempotency_key,
            workflow_type=payload.workflow_type,
            request_id=request_id,
            actor_id=actor_id,
        )

        now = datetime.now(timezone.utc)
        run_id = f"run_{uuid4().hex[:16]}"
        run = WorkflowRun(
            run_id=run_id,
            request_id=request_id,
            workflow_type=payload.workflow_type,
            current_state="CREATED",
            overall_status="CREATED",
            current_step=None,
            idempotency_key=payload.idempotency_key,
            actor_id=actor_id,
            created_at=now,
            updated_at=now,
        )
        try:
            session.add(run)
            session.add(
                AuditEvent(
                    actor_id=actor_id,
                    action="WORKFLOW_CREATE",
                    target=payload.workflow_type,
                    outcome="SUCCESS",
                    timestamp=now,
                    request_id=request_id,
                    run_id=run_id,
                )
            )
            session.commit()
            session.refresh(run)
        except IntegrityError as exc:
            session.rollback()
            if payload.idempotency_key:
                existing = session.scalar(
                    select(WorkflowRun).where(
                        WorkflowRun.idempotency_key == payload.idempotency_key
                    )
                )
                if existing is not None:
                    raise DuplicateWorkflowError(
                        payload.idempotency_key, existing.run_id
                    ) from exc
            raise DatabaseOperationError() from exc
        except SQLAlchemyError as exc:
            session.rollback()
            raise DatabaseOperationError() from exc

        ctx = WorkflowContext(
            run_id=run_id,
            request_id=request_id,
            workflow_type=payload.workflow_type,
            actor_id=actor_id,
            idempotency_key=payload.idempotency_key,
        )

        try:
            self._state_manager.transition(
                session,
                run=run,
                target_state="VALIDATING",
                current_step="validate_inputs",
            )
            definition = self._validator.validate_definition(payload.workflow_type)
            doc_req = self._validator.build_document_request(payload)

            self._state_manager.transition(
                session,
                run=run,
                target_state="RUNNING",
                current_step=definition.steps[0].step_name,
            )

            # Step 1: Project 1 — Document Intelligence
            doc_step = definition.steps[0]
            doc_adapter = adapters["document-intelligence"]
            doc_data, _ = await self._executor.execute_step(
                session,
                run=run,
                step_spec=doc_step,
                invoke_fn=lambda: doc_adapter.extract(doc_req, request_id),
                summary_fn=lambda d: (
                    f"document_id={d.document_id} type={d.document_type} "
                    f"fields={len(d.extracted_fields)} mode={d.service_mode}"
                ),
                actor_id=actor_id,
            )
            ctx.step_outputs[doc_step.step_name] = doc_data
            ctx.completed_steps.append(doc_step.step_name)

            # Validate Document AI output and map to Project 2 input before calling Project 2
            risk_req = self._validator.validate_and_map_risk_input(payload, doc_data)

            # Step 2: Project 2 — Explainable Credit Risk
            risk_step = definition.steps[1]
            risk_adapter = adapters["risk-ai"]
            risk_data, _ = await self._executor.execute_step(
                session,
                run=run,
                step_spec=risk_step,
                invoke_fn=lambda: risk_adapter.evaluate(risk_req, request_id),
                summary_fn=lambda r: (
                    f"case_id={r.case_id} score={r.educational_risk_score} "
                    f"category={r.risk_category} mode={r.service_mode}"
                ),
                actor_id=actor_id,
            )
            ctx.step_outputs[risk_step.step_name] = risk_data
            ctx.completed_steps.append(risk_step.step_name)

            # Validate Risk AI output and map to Project 4 input
            agentic_req = self._validator.validate_and_map_agentic_input(
                payload, doc_data, risk_data
            )

            # Step 3: Project 4 — Bounded Agentic Workflow
            wf_step = definition.steps[2]
            wf_adapter = adapters["agentic-workflow"]
            wf_data, _ = await self._executor.execute_step(
                session,
                run=run,
                step_spec=wf_step,
                invoke_fn=lambda: wf_adapter.create_case(agentic_req, request_id),
                summary_fn=lambda w: (
                    f"workflow_case_id={w.workflow_case_id} status={w.execution_status} "
                    f"review_required={w.human_review_required} mode={w.service_mode}"
                ),
                actor_id=actor_id,
            )
            ctx.step_outputs[wf_step.step_name] = wf_data
            ctx.completed_steps.append(wf_step.step_name)

            # Optional Step 4: Project 3 — Multilingual Voice AI (only when explicitly requested)
            voice_data = None
            voice_req = self._validator.validate_and_map_voice_input(payload)
            if voice_req is not None:
                voice_step = definition.steps[3]
                voice_adapter = adapters["voice-ai"]
                voice_data, _ = await self._executor.execute_step(
                    session,
                    run=run,
                    step_spec=voice_step,
                    invoke_fn=lambda: voice_adapter.assist(voice_req, request_id),
                    summary_fn=lambda v: (
                        f"session_id={v.session_id} language={v.language} "
                        f"intent={v.intent_detected} mode={v.service_mode}"
                    ),
                    actor_id=actor_id,
                )
                ctx.step_outputs[voice_step.step_name] = voice_data
                ctx.completed_steps.append(voice_step.step_name)

            consolidated = self._build_consolidated_output(
                payload=payload,
                doc_data=doc_data,
                risk_data=risk_data,
                wf_data=wf_data,
                voice_data=voice_data,
                completed_steps=ctx.completed_steps,
            )

            target_state: WorkflowState = (
                "WAITING" if wf_data.execution_status == "REVIEW_PENDING" else "COMPLETED"
            )
            final_step = "human_review_checkpoint" if target_state == "WAITING" else None
            audit_action = "WORKFLOW_WAITING" if target_state == "WAITING" else "WORKFLOW_COMPLETE"
            audit_outcome = "WAITING" if target_state == "WAITING" else "SUCCESS"

            run = self._state_manager.transition(
                session,
                run=run,
                target_state=target_state,
                current_step=final_step,
                consolidated_output=consolidated,
                audit_action=audit_action,
                audit_outcome=audit_outcome,
                actor_id=actor_id,
            )

            return WorkflowResult(
                run_id=run.run_id,
                request_id=run.request_id,
                workflow_type=run.workflow_type,
                current_state=target_state,
                overall_status=run.overall_status,
                current_step=run.current_step,
                idempotency_key=run.idempotency_key,
                consolidated_output=consolidated,
                created_at=run.created_at,
                updated_at=run.updated_at,
            )
        except Exception as exc:
            normalized = WorkflowErrorHandler.normalize(exc, run_id=run_id)
            if run.current_state in {"CREATED", "VALIDATING", "RUNNING", "WAITING"}:
                try:
                    self._state_manager.transition(
                        session,
                        run=run,
                        target_state="FAILED",
                        current_step=run.current_step,
                        error_code=normalized.code,
                        error_message=normalized.message,
                        audit_action="WORKFLOW_FAIL",
                        audit_outcome="FAILED",
                        actor_id=actor_id,
                    )
                except DatabaseOperationError:
                    pass
            raise normalized from exc

    def cancel_workflow(
        self,
        session: Session,
        *,
        run_id: str,
        actor_id: int | None,
        request_id: str,
    ) -> WorkflowRun:
        """Safely cancel a non-terminal orchestrated workflow run."""
        run = self.get_workflow(session, run_id)
        updated = self._state_manager.transition(
            session,
            run=run,
            target_state="CANCELLED",
            current_step=run.current_step,
            audit_action="WORKFLOW_CANCEL",
            audit_outcome="CANCELLED",
            actor_id=actor_id,
            audit_request_id=request_id,
        )
        return updated

    def review_workflow(
        self,
        session: Session,
        *,
        run_id: str,
        payload: WorkflowReviewRequest,
        reviewer: User,
        request_id: str,
    ) -> WorkflowRun:
        """Apply a human-review decision (APPROVE or REJECT) to a WAITING workflow."""
        try:
            stmt = (
                select(WorkflowRun)
                .options(selectinload(WorkflowRun.steps))
                .where(
                    WorkflowRun.run_id == run_id,
                    WorkflowRun.workflow_type != "single_service",
                )
                .with_for_update()
            )
            run = session.scalar(stmt)
        except SQLAlchemyError as exc:
            session.rollback()
            raise DatabaseOperationError() from exc

        if run is None:
            raise WorkflowNotFoundError(run_id)

        if run.review_decision is not None:
            try:
                session.add(
                    AuditEvent(
                        actor_id=reviewer.id,
                        action="WORKFLOW_REVIEW_DUPLICATE",
                        target=run.workflow_type,
                        outcome="BLOCKED",
                        timestamp=datetime.now(timezone.utc),
                        request_id=request_id,
                        run_id=run.run_id,
                    )
                )
                session.commit()
            except SQLAlchemyError:
                session.rollback()
            raise DuplicateReviewError(run.review_decision, run.run_id)

        if run.current_state != "WAITING":
            raise WorkflowNotWaitingError(run.current_state, run.run_id)

        now = datetime.now(timezone.utc)
        consolidated = self.parse_consolidated_output(run) or {}

        if payload.decision == "APPROVE":
            if run.actor_id is not None and run.actor_id == reviewer.id:
                try:
                    session.add(
                        AuditEvent(
                            actor_id=reviewer.id,
                            action="WORKFLOW_REVIEW_APPROVE",
                            target=run.workflow_type,
                            outcome="BLOCKED",
                            timestamp=now,
                            request_id=request_id,
                            run_id=run.run_id,
                        )
                    )
                    session.commit()
                except SQLAlchemyError:
                    session.rollback()
                raise SelfReviewForbiddenError(run.run_id)

            self._verify_completion_conditions(run, consolidated)

            review_notes = payload.notes or "Approved at bounded human-review checkpoint."
            run.reviewed_by = reviewer.id
            run.reviewer_username = reviewer.username
            run.review_decision = "APPROVE"
            run.review_notes = review_notes
            run.reviewed_at = now
            consolidated["human_review"] = {
                "decision": "APPROVE",
                "reviewer_id": reviewer.id,
                "reviewer_username": reviewer.username,
                "reviewed_at": now.isoformat(),
                "notes": review_notes,
            }
            return self._state_manager.transition(
                session,
                run=run,
                target_state="COMPLETED",
                current_step=None,
                consolidated_output=consolidated,
                audit_action="WORKFLOW_REVIEW_APPROVE",
                audit_outcome="SUCCESS",
                actor_id=reviewer.id,
                audit_request_id=request_id,
            )

        rejection_reason = payload.notes or "Rejected at bounded human-review checkpoint."
        run.reviewed_by = reviewer.id
        run.reviewer_username = reviewer.username
        run.review_decision = "REJECT"
        run.review_notes = rejection_reason
        run.reviewed_at = now
        consolidated["human_review"] = {
            "decision": "REJECT",
            "reviewer_id": reviewer.id,
            "reviewer_username": reviewer.username,
            "reviewed_at": now.isoformat(),
            "notes": rejection_reason,
        }
        return self._state_manager.transition(
            session,
            run=run,
            target_state="REJECTED",
            current_step=None,
            error_code="HUMAN_REVIEW_REJECTED",
            error_message=rejection_reason[:255],
            consolidated_output=consolidated,
            audit_action="WORKFLOW_REVIEW_REJECT",
            audit_outcome="REJECTED",
            actor_id=reviewer.id,
            audit_request_id=request_id,
        )

    @staticmethod
    def _verify_completion_conditions(
        run: WorkflowRun,
        consolidated: dict[str, Any],
    ) -> None:
        definition = WORKFLOW_DEFINITIONS.get(run.workflow_type)
        if definition is None:
            raise WorkflowValidationError(
                f"Unknown workflow definition '{run.workflow_type}'.",
                code="COMPLETION_CONDITIONS_UNMET",
                run_id=run.run_id,
            )
        step_status_by_name = {step.step_name: step.status for step in run.steps}
        for spec in definition.steps:
            if spec.required and step_status_by_name.get(spec.step_name) != "SUCCEEDED":
                raise WorkflowValidationError(
                    f"Required step '{spec.step_name}' has not succeeded.",
                    code="COMPLETION_CONDITIONS_UNMET",
                    run_id=run.run_id,
                )
        for required_key in ("document_summary", "risk_summary", "agentic_workflow_summary"):
            if required_key not in consolidated:
                raise WorkflowValidationError(
                    f"Consolidated workflow output missing '{required_key}'.",
                    code="COMPLETION_CONDITIONS_UNMET",
                    run_id=run.run_id,
                )

    @staticmethod
    def list_workflows(
        session: Session,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[WorkflowRun], int]:
        """Return paginated orchestrated workflows (excluding single-service runs)."""
        try:
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(WorkflowRun)
                    .where(WorkflowRun.workflow_type != "single_service")
                )
                or 0
            )
            stmt = (
                select(WorkflowRun)
                .where(WorkflowRun.workflow_type != "single_service")
                .order_by(WorkflowRun.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            rows = list(session.scalars(stmt).all())
            return rows, int(total)
        except SQLAlchemyError as exc:
            raise DatabaseOperationError() from exc

    @staticmethod
    def get_workflow(session: Session, run_id: str) -> WorkflowRun:
        """Fetch an orchestrated WorkflowRun with eager-loaded steps or raise 404."""
        try:
            stmt = (
                select(WorkflowRun)
                .options(selectinload(WorkflowRun.steps))
                .where(
                    WorkflowRun.run_id == run_id,
                    WorkflowRun.workflow_type != "single_service",
                )
            )
            run = session.scalar(stmt)
        except SQLAlchemyError as exc:
            raise DatabaseOperationError() from exc
        if run is None:
            raise WorkflowNotFoundError(run_id)
        return run

    @staticmethod
    def parse_consolidated_output(run: WorkflowRun) -> dict[str, Any] | None:
        """Deserialize stored result_summary safely when present."""
        if not run.result_summary:
            return None
        try:
            parsed = json.loads(run.result_summary)
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None

    @staticmethod
    def _check_duplicate_idempotency(
        session: Session,
        *,
        idempotency_key: str | None,
        workflow_type: str,
        request_id: str,
        actor_id: int | None,
    ) -> None:
        if not idempotency_key:
            return
        try:
            existing = session.scalar(
                select(WorkflowRun).where(WorkflowRun.idempotency_key == idempotency_key)
            )
        except SQLAlchemyError as exc:
            raise DatabaseOperationError() from exc

        if existing is not None:
            try:
                session.add(
                    AuditEvent(
                        actor_id=actor_id,
                        action="WORKFLOW_DUPLICATE_BLOCKED",
                        target=workflow_type,
                        outcome="BLOCKED",
                        timestamp=datetime.now(timezone.utc),
                        request_id=request_id,
                        run_id=existing.run_id,
                    )
                )
                session.commit()
            except SQLAlchemyError:
                session.rollback()
            raise DuplicateWorkflowError(idempotency_key, existing.run_id)

    @staticmethod
    def _build_consolidated_output(
        *,
        payload: WorkflowLaunchRequest,
        doc_data: Any,
        risk_data: Any,
        wf_data: Any,
        voice_data: Any,
        completed_steps: list[str],
    ) -> dict[str, Any]:
        """Build safe consolidated workflow summary without storing raw document content."""
        modes_used = {
            "document-intelligence": doc_data.service_mode,
            "risk-ai": risk_data.service_mode,
            "agentic-workflow": wf_data.service_mode,
        }
        output: dict[str, Any] = {
            "case_reference": payload.case_reference,
            "synthetic_data": True,
            "completed_steps": list(completed_steps),
            "document_summary": {
                "document_id": doc_data.document_id,
                "document_type": doc_data.document_type,
                "extracted_fields": doc_data.extracted_fields,
                "service_mode": doc_data.service_mode,
            },
            "risk_summary": {
                "case_id": risk_data.case_id,
                "educational_risk_score": risk_data.educational_risk_score,
                "risk_category": risk_data.risk_category,
                "explanation": risk_data.explanation,
                "educational_disclaimer": risk_data.educational_disclaimer,
                "service_mode": risk_data.service_mode,
            },
            "agentic_workflow_summary": {
                "workflow_case_id": wf_data.workflow_case_id,
                "execution_status": wf_data.execution_status,
                "human_review_required": wf_data.human_review_required,
                "checkpoint_reason": wf_data.checkpoint_reason,
                "steps_executed": wf_data.steps_executed,
                "service_mode": wf_data.service_mode,
            },
            "modes_used": modes_used,
        }
        if voice_data is not None:
            modes_used["voice-ai"] = voice_data.service_mode
            output["voice_summary"] = {
                "session_id": voice_data.session_id,
                "language": voice_data.language,
                "intent_detected": voice_data.intent_detected,
                "response_text": voice_data.response_text,
                "service_mode": voice_data.service_mode,
            }
        return output
