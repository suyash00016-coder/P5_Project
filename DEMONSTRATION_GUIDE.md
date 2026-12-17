# Enterprise FinAI Integration Platform — Demonstration Guide

> **Disclaimer:** Educational synthetic-data integration prototype. Never enter real customer records, bank statements, or personal financial information. Outputs from Project 2 are educational risk scores, never actual loan underwriting or approval decisions.

---

## Prerequisites

- PostgreSQL 16 service (`postgresql-x64-16`) running on `127.0.0.1:5432` with databases `finai_platform` and `finai_platform_test`.
- Local `.env` configured from `.env.example` (never expose `.env` contents).
- Initial database setup verified via `python -m app.db.init_db`.

---

## Step-by-Step 20-Point Evaluation Sequence

1. **Confirm PostgreSQL Running:** Verify `postgresql-x64-16` Windows service is active on `127.0.0.1:5432`.
   - *Observe:* PostgreSQL accepts connections cleanly.
2. **Start Project 5 FastAPI Backend (Terminal 1):**
   ```powershell
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
   ```
   - *(Optional for Step 6 mock demonstration)* Start the standalone mock services (`8001`–`8004`) in separate terminals if services are currently in `mock` mode.
3. **Start Streamlit UI (Terminal 2):**
   ```powershell
   python -m streamlit run ui/app.py --server.address 127.0.0.1 --server.port 8501
   ```
   - *Observe:* Browser opens or connects to `http://127.0.0.1:8501` displaying the **Sign In** screen.
4. **Log in as Admin:** Enter the locally configured administrator credentials (`INITIAL_ADMIN_USERNAME`).
   - *Observe:* Redirects to Dashboard with full sidebar navigation (`Dashboard`, `AI Assistant`, `Document Intelligence`, `Credit Risk Evaluation`, `Voice Assistance`, `Workflow Management`, `Human Review`, `Service Monitoring`, `Logout`).
5. **Inspect Dashboard & Service Registry:** View `Service Availability`, `Recent Workflow Executions`, and role capabilities.
   - *Observe:* All 4 services appear with mode (`mock`/`real`) and enabled status from PostgreSQL.
6. **Demonstrate Mock Service Mode:** With standalone mock services running (`8001`–`8004`) and services in `mock` mode, execute an extraction on **Document Intelligence** or evaluation on **Credit Risk Evaluation**.
   - *Observe:* Response badge shows `MOCK (Synthetic Stub)` (`service_mode: "mock"`). *(Stop standalone mock processes afterward if testing auto-started real mode on ports `8011`–`8014`.)*
7. **Switch Services to Real Mode:** Open **Service Monitoring** (`Admin` only), select each of the four services, choose `real`, and click **Apply Mode Change**.
   - *Observe:* PostgreSQL updates `mode` to `real` and `base_url` to `127.0.0.1:8011`–`8014`. Modes persist even if you restart Project 5.
8. **Demonstrate P1 Document Extraction (Real):** Open **Document Intelligence**, select `synthetic_payslip`, upload a synthetic `.png`, `.pdf`, or `.txt` payslip (up to 5 MiB), and click **Extract Document Fields**.
   - *Observe:* `ServiceLifecycleManager` starts P1 (`8011`) on demand; Tesseract/PyMuPDF/parser extracts classification (`payslip`), `gross_pay`/`net_pay`, validation status, warnings, `Service Mode: REAL (Wrapped AI)`, and a unique `request_id`.
9. **Demonstrate P2 Credit Risk Evaluation (Real):** Open **Credit Risk Evaluation**, submit synthetic `SYN` features (e.g., income `6000`, obligations `1200`, utilization `0.25`, history `36`, amount `12000`).
   - *Observe:* P2 (`8012`) starts on demand; displays Educational Risk Score (`0–100`), Risk Category, Random Forest + SHAP explanation, contributing factors, and educational disclaimer.
10. **Demonstrate P3 Multilingual Voice Assistance (Real):** Open **Voice Assistance** and submit text queries in English (`en`), Hindi (`hi`), and Marathi (`mr`), then test Tamil (`ta`).
    - *Observe:* P3 (`8013`) starts cleanly (`en`/`hi`/`mr` return real `ResponsePipeline` responses; `ta` displays an explicit unsupported-language warning without fabricated answers).
11. **Demonstrate P4 Agentic Workflow Integration (Real):** Open **AI Assistant**, choose `Agentic Workflow Case (Project 4)`, set `CASE-001`, and submit synthetic notes.
    - *Observe:* P4 (`8014`) executes deterministic case retrieval and returns `REVIEW_PENDING`. (Entering an unseeded ID such as `CASE-999` or `syn_bad` returns a `422` validation error cleanly.)
12. **Execute Complete Synthetic Onboarding Workflow:** Open **Workflow Management**, expand **Launch New Synthetic Onboarding Workflow**, use `CASE-001`, leave **Include Optional Voice Query** unchecked first (P3 stays `STOPPED` if previously stopped), and launch; then launch a second workflow with **Include Optional Voice Query** checked (or create an Operator user first so Admin can perform non-self review in Steps 14–16).
    - *Observe:* Workflow progresses sequentially (`CREATED` → `VALIDATING` → `RUNNING` → `WAITING`).
13. **Inspect Workflow Step Persistence:** Select a `run_id` under **Workflow Execution History**.
    - *Observe:* Each service step (`document-intelligence`, `risk-ai`, `agentic-workflow`, optional `voice-ai`) appears with `SUCCEEDED`, retry count, and safe `output_summary` (never raw document text).
14. **Demonstrate Pending Human Review:** Open **Human Review**. *(Note: self-approval is blocked by RBAC; log in as a second Admin/Operator reviewer if you launched as the first user.)*
    - *Observe:* `WAITING` workflows appear with consolidated risk/case summary.
15. **Approve One Workflow:** Select Workflow #1, add optional review notes, and click **APPROVE**.
    - *Observe:* Workflow transitions to `COMPLETED` and appears in **Completed Review History** with reviewer username and timestamp.
16. **Reject Another Workflow:** Select Workflow #2, enter rejection notes, and click **REJECT**.
    - *Observe:* Workflow transitions to `REJECTED` (`WorkflowStep` history preserved).
17. **Show Audit Events (API Inspection):** As `Admin`, query `GET /api/v1/audit-events` (e.g., via Swagger UI at `http://127.0.0.1:8000/docs`).
    - *Observe:* Immutable audit records for `AUTH_LOGIN`, `SERVICE_MODE_UPDATE`, `SERVICE_START`, `WORKFLOW_CREATE`, `WORKFLOW_STEP`, `WORKFLOW_REVIEW_APPROVE`, and `WORKFLOW_REVIEW_REJECT`.
18. **Demonstrate Service Monitoring:** Open **Service Monitoring**.
    - *Observe:* Live PIDs, ports (`8011`–`8014`), `RUNNING` lifecycle states, and healthy statuses (`Viewer`/`Operator` see read-only view; `Admin` sees Start/Stop and Mode controls).
19. **Restore Services Back to Mock Mode:** In **Service Monitoring**, switch services back to `mock` and click **Apply Mode Change**.
    - *Observe:* Each P5-managed real child process stops automatically and registry mode reverts to `mock`.
20. **Graceful Shutdown:** Press **`Ctrl+C`** in Terminal 2 (Streamlit), then press **`Ctrl+C`** in Terminal 1 (FastAPI).
    - *Observe:* FastAPI `lifespan` runs `stop_all()`, terminating any remaining P5-managed wrapper PIDs (`8011`–`8014`) cleanly while leaving unrelated Windows processes untouched. Avoid Task Manager "End Task" / `TerminateProcess`.
