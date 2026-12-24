"""Test-only FastAPI app for Playwright; never included in the production image."""

import os

database_path = os.environ.get("CIRCUIT_DOC_E2E_DB")
if not database_path:
    raise RuntimeError("CIRCUIT_DOC_E2E_DB must point to an isolated test database.")

os.environ["SESSION_STORE"] = "sqlite"
os.environ["SQLITE_DB_PATH"] = database_path
os.environ["AI_PROVIDER"] = "gemini"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["IAP_AUTH_REQUIRED"] = "false"
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("GROQ_API_KEY", None)

from app.main import app  # noqa: E402
from app.models.circuit import CircuitModel, ClaimTag  # noqa: E402
from app.models.session import (  # noqa: E402
    DiagnosticLogEntry,
    DiagnosticSession,
    WorkflowStep,
)
from app.services.session_store import generate_session_id  # noqa: E402


@app.post("/__e2e__/pending-session", include_in_schema=False)
def create_pending_session() -> dict[str, str]:
    session = DiagnosticSession(
        session_id=generate_session_id(),
        problem_description="NE555 astable output does not blink",
        detected_circuit=CircuitModel(
            topology="Pending perception",
            variant="Unknown",
            confirmed_by_student=False,
        ),
        perception_state="failed",
        diagnostic_log=[
            DiagnosticLogEntry(
                step=WorkflowStep.OBSERVE,
                message="Playwright fixture: perception is pending.",
                tag=ClaimTag.ASSUMED,
            )
        ],
    )
    stored = app.state.session_store.create(session)
    return {"session_id": stored.session_id}
