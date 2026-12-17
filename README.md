# Enterprise FinAI Integration Platform (Project 5)

> **Educational Synthetic-Data Prototype:** This project is an educational AI platform integration prototype using synthetic data and simulated workflows. It is not a banking platform, does not connect to any real financial institution, and must never be used with real customer or financial data.

## Current Milestone: Phase 6C — Operational Readiness & Verified Real/Mock Service Switching

Phase 6C completes operational readiness for the Enterprise FinAI Integration Platform by adding authenticated, PostgreSQL-persisted `mock`/`real` service mode selection (`PATCH /api/v1/services/{service_name}/mode`), a documented single-worker Windows startup workflow, selective on-demand real wrapper startup (`service_wrappers/`, ports `8011`–`8014`), preserved `mock` execution (`mock_services/`, ports `8001`–`8004`), and documented graceful shutdown procedures.

*(Containerization/Docker and any bot interface belong to later phases.)*

## Workflow Architecture & Execution Lifecycle

- **Modular Components (`app/services/orchestrator/`):**
  - `WorkflowDefinition` (`definitions.py`) — predefined bounded workflow specs (`max_steps=4`).
  - `WorkflowValidator` (`validator.py`) — validates workflow definitions and maps validated outputs between services.
  - `WorkflowStateManager` (`state.py`) — enforces allowed transitions and persists state + audit records.
  - `WorkflowStepExecutor` (`executor.py`) — checks Service Registry enablement, records `WorkflowStep`s, and applies bounded retries.
  - `WorkflowEngine` (`engine.py`) — manages idempotency, context, sequential execution, safe consolidation, and cancellation.
  - `WorkflowErrorHandler` (`error_handler.py`) — normalizes adapter, registry, validation, and database failures.

### Primary Workflow: `synthetic_onboarding_case`

1. **`document_extraction` (`document-intelligence`)**: Extracts synthetic fields from the submitted synthetic document.
2. **`risk_evaluation` (`risk-ai`)**: Validates extracted `applicant_alias` and monthly income, combines with synthetic risk features, and requests an educational risk score.
3. **`agentic_case_creation` (`agentic-workflow`)**: Creates a bounded case record (`REVIEW_PENDING` or `COMPLETED`).
4. **`voice_assistance` (`voice-ai`, optional)**: Invoked only when `voice_query` is explicitly included.

### State Machine

Allowed transitions enforced by `WorkflowStateManager`:

- `CREATED` → `VALIDATING`, `FAILED`, `CANCELLED`
- `VALIDATING` → `RUNNING`, `FAILED`, `CANCELLED`
- `RUNNING` → `WAITING` (when Agentic Workflow returns `REVIEW_PENDING`), `COMPLETED`, `FAILED`, `CANCELLED`
- `WAITING` → `COMPLETED` (via `APPROVE`), `REJECTED` (via `REJECT`), `FAILED`, `CANCELLED`
- `COMPLETED`, `REJECTED`, `FAILED`, `CANCELLED` → terminal states (no further transitions)

### Failure Handling

- **Bounded Retries:** Only transient `SERVICE_TIMEOUT` / `SERVICE_UNAVAILABLE` failures on read/scoring steps retry up to `WORKFLOW_MAX_STEP_RETRIES` (default `1`, max `2`). Non-idempotent `agentic-workflow` (`max_retries=0`) and contract failures (`INVALID_DOWNSTREAM_RESPONSE`, `STEP_INPUT_VALIDATION_FAILED`, `SERVICE_DISABLED`) never retry.
- **Partial-Failure Preservation:** Completed `WorkflowStep` rows are preserved if a later step fails; dependent steps are never invoked if mapped inputs fail validation.
- **Duplicate Protection:** Supplying an existing `idempotency_key` is rejected with `409 DUPLICATE_IDEMPOTENCY_KEY` and `metadata.existing_run_id`.

## Orchestrator API Endpoints

| Endpoint | Roles Allowed | Purpose |
| --- | --- | --- |
| `POST /api/v1/orchestrator/workflows` | `operator`, `admin` (`403` for `viewer`) | Launch bounded cross-service workflow (`201`) |
| `GET /api/v1/orchestrator/workflows` | `admin`, `operator`, `viewer` | List orchestrated workflow runs (paginated) |
| `GET /api/v1/orchestrator/workflows/{run_id}` | `admin`, `operator`, `viewer` | Inspect state, steps, error code, and consolidated summary |
| `POST /api/v1/orchestrator/workflows/{run_id}/review` | `operator`, `admin` (`403` for `viewer` or self-approval) | Submit `APPROVE` (`COMPLETED`) or `REJECT` (`REJECTED`) on `WAITING` runs |
| `POST /api/v1/orchestrator/workflows/{run_id}/cancel` | `operator`, `admin` (`403` for `viewer`) | Safely cancel non-terminal workflows (`CREATED`/`VALIDATING`/`RUNNING`/`WAITING`) |

*(All Phase 1–4 endpoints—`/health`, `/auth/*`, `/users*`, `/audit-events`, `/services*`, `/runs*`, `/documents/extract`, `/risk/evaluate`, `/voice/assist`, `/workflows/cases`—remain active.)*

## Phase 6B: Real Service Wrappers & Lifecycle Management

### Wrapped Projects (Isolated Environments)

| Service Name | Wrapper Module | Port | Language/Runtime Constraint |
| --- | --- | ---: | --- |
| `document-intelligence` | `service_wrappers.p1_document_wrapper:app` | 8011 | Runs in P1 `.venv` (`F:\fun\bajaj\P1\P1_Project`) |
| `risk-ai` | `service_wrappers.p2_risk_wrapper:app` | 8012 | Runs in P2 `.venv` with synthetic documented P5→P2 feature mapping |
| `voice-ai` | `service_wrappers.p3_voice_wrapper:app` | 8013 | Runs in P3 `venv` (`HF_HUB_OFFLINE=1`); supports `en`, `hi`, `mr`; rejects `ta`/`te` with `422` |
| `agentic-workflow` | `service_wrappers.p4_agentic_wrapper:app` | 8014 | Runs in P4 `.venv`; deterministic mode by default; accepts only seeded `CASE-XXX` IDs |

### Lifecycle Endpoints & Process Safety

- **Catalog (`config/services_lifecycle.json`):** Stores allowlisted executables, working directories, modules, ports, timeouts, and environment overrides (non-secret).
- **Single-Worker Enforcement:** `ServiceLifecycleManager` tracks child `subprocess.Popen` handles in memory and explicitly rejects `WEB_CONCURRENCY > 1` or `lifecycle_workers > 1`.
- **Safe Startup & Shutdown:** Checks TCP port occupancy before starting (`409 LIFECYCLE_PORT_CONFLICT` if occupied externally), polls `/health`, detects unexpected exits (`SERVICE_CRASH_DETECTED`), selectively omits `voice-ai` when `voice_query` is absent, and terminates only P5-owned child PIDs during shutdown.

| Lifecycle Endpoint | Roles Allowed | Purpose |
| --- | --- | --- |
| `GET /api/v1/lifecycle/services` | `admin`, `operator`, `viewer` | Inspect safe lifecycle state without leaking paths or secrets |
| `GET /api/v1/lifecycle/services/{service_name}` | `admin`, `operator`, `viewer` | Inspect one allowlisted service status |
| `POST /api/v1/lifecycle/services/{service_name}/start` | `admin` (`403` otherwise) | Start allowlisted real wrapper and wait for `/health` |
| `POST /api/v1/lifecycle/services/{service_name}/stop` | `admin` (`403` otherwise) | Stop P5-managed wrapper process only |

## Phase 6C: Mode Selection & Operational Readiness

### Selecting `mock` vs `real` Mode (Persisted in PostgreSQL)

Authenticated `admin` users can explicitly switch any registered service (`document-intelligence`, `risk-ai`, `voice-ai`, `agentic-workflow`) between `"mock"` and `"real"`:

- `PATCH /api/v1/services/{service_name}/mode` with JSON body `{"mode": "real"}` or `{"mode": "mock"}` (`401` unauthenticated, `403` for `operator` or `viewer`).
- Selecting `"real"` updates `mode="real"` and sets `base_url` in PostgreSQL `service_registry` to the corresponding allowlisted wrapper URL (`127.0.0.1:8011`–`8014`). Real services start on demand when invoked or via `/api/v1/lifecycle/services/{service_name}/start`.
- Selecting `"mock"` stops any active P5-managed real child process for that service and restores the configured mock `base_url` (`127.0.0.1:8001`–`8004`).
- Mode selections are stored in PostgreSQL (`finai_platform`) and survive Project 5 restarts (`init_database` never overwrites existing registry entries).
- Failed `real`-mode services return explicit normalized errors (`503 LIFECYCLE_STARTUP_FAILED`, `409 LIFECYCLE_PORT_CONFLICT`, `502 MODE_MISMATCH`, or downstream `422`) and **never** fall back silently to mock services.

## Local Setup & Windows Startup

1. Ensure PostgreSQL 16 is running with `finai_platform` and `finai_platform_test`, and configure `.env` locally from `.env.example` (do not commit `.env` or share secrets).
2. Initialize database tables, seed default services if absent, and bootstrap the initial admin:

```powershell
python -m app.db.init_db
```

3. **Single Windows Startup Command (Single Worker Required):**

From `F:\fun\bajaj\P5\P5_Project`:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

> **Single-Worker Restriction:** `ServiceLifecycleManager` tracks child `subprocess.Popen` handles in memory and explicitly rejects `WEB_CONCURRENCY > 1` or `lifecycle_workers > 1`. Do not run multiple Uvicorn workers.

4. *(Optional — Mock Mode Only)* If services remain configured in `"mock"` mode, start the standalone mock services separately on ports `8001`–`8004`:

```powershell
uvicorn mock_services.document_ai_mock:app --host 127.0.0.1 --port 8001
uvicorn mock_services.risk_ai_mock:app --host 127.0.0.1 --port 8002
uvicorn mock_services.voice_ai_mock:app --host 127.0.0.1 --port 8003
uvicorn mock_services.agentic_workflow_mock:app --host 127.0.0.1 --port 8004
```

### Graceful Shutdown (`Ctrl+C`)

- Press **`Ctrl+C`** (or send `CTRL_BREAK_EVENT` to a console process group) in the terminal running Uvicorn so FastAPI's `lifespan` shutdown executes `ServiceLifecycleManager.stop_all()`, cleanly stopping only P5-managed child wrappers (`8011`–`8014`) while leaving unrelated processes untouched.
- **Avoid forceful termination** (`TerminateProcess`, Task Manager "End Task", or `taskkill /F`): on Windows, forceful termination bypasses FastAPI's `lifespan` cleanup handler, which can leave P5-started wrapper processes running in the background after the gateway exits.

## Running Tests

Automated unit, contract, and PostgreSQL integration tests execute exclusively against `finai_platform_test` (using controlled subprocess mocks for lifecycle tests and real P1–P4 venv ASGI verification in `test_phase6_wrappers.py`):

```powershell
pytest -v
```
