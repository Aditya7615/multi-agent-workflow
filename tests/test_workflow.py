from fastapi.testclient import TestClient

from app.config import Settings
from app.main import app, engine, store

client = TestClient(app)


def test_routine_ticket_auto_completes() -> None:
    response = client.post(
        "/tickets",
        json={
            "ticket_id": "test-routine",
            "subject": "API timeout during export",
            "body": "The export endpoint returns a timeout error when downloading rows.",
            "customer_tier": "free",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "auto_completed"
    assert data["awaiting_human"] is False
    assert data["classification"]["intent"] == "technical"
    assert data["draft"]["body"]
    pairs = [(h["from"], h["to"]) for h in data["handoffs"]]
    assert ("supervisor", "classifier") in pairs
    assert ("classifier", "supervisor") in pairs
    assert ("supervisor", "responder") in pairs
    assert ("responder", "supervisor") in pairs
    assert ("supervisor", "finalize") in pairs


def test_high_risk_ticket_requires_human_approval_and_approves() -> None:
    created = client.post(
        "/tickets",
        json={
            "ticket_id": "test-refund-approve",
            "subject": "Duplicate charge refund request",
            "body": "I was charged twice and need a refund for the duplicate payment.",
            "customer_tier": "pro",
        },
    )
    assert created.status_code == 200, created.text
    pending = created.json()
    assert pending["status"] == "awaiting_approval"
    assert pending["awaiting_human"] is True
    assert pending["interrupt"]["reason"] == "high_risk"
    assert pending["draft"]["body"]

    approved = client.post(
        "/tickets/test-refund-approve/decision",
        json={"decision": "approve", "reviewer": "alice", "note": "verified duplicate charge"},
    )
    assert approved.status_code == 200, approved.text
    result = approved.json()
    assert result["status"] == "human_approved"
    assert any(h["from"] == "human" and h["to"] == "supervisor" for h in result["handoffs"])

    trace = client.get("/tickets/test-refund-approve/trace").json()
    assert trace["human_decision"] == "approve"
    assert trace["reviewer"] == "alice"
    assert trace["finished_at"]


def test_human_rejection_records_rejected_outcome() -> None:
    client.post(
        "/tickets",
        json={
            "ticket_id": "test-refund-reject",
            "subject": "Chargeback and refund",
            "body": "Please refund my duplicate charge immediately.",
            "customer_tier": "enterprise",
        },
    )
    response = client.post(
        "/tickets/test-refund-reject/decision",
        json={"decision": "reject", "reviewer": "bob", "note": "billing policy exception"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "human_rejected"


def test_loop_guard_prevents_endless_retries() -> None:
    response = client.post(
        "/tickets",
        json={
            "ticket_id": "test-ambiguous-loop",
            "subject": "[AMBIGUOUS_LOOP] please help",
            "body": "Something might be unclear [LOW_CONFIDENCE].",
            "customer_tier": "free",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["loop_reason"] in {"no_progress", "max_steps"}
    assert data["step_count"] <= engine.settings.max_steps + 1
    assert data["status"] in {"awaiting_approval", "escalated_loop_guard"}


def test_max_steps_hard_cap() -> None:
    from app.memory import MemoryIndex
    from app.models import TicketRequest
    from app.storage import TraceStore
    from app.workflow import WorkflowEngine

    settings = Settings(max_steps=4, max_retries=10, no_progress_limit=99, trace_dir="data/test-traces")
    local_engine = WorkflowEngine(settings, TraceStore(settings.trace_dir), MemoryIndex(settings))
    response = local_engine.start(
        TicketRequest(
            ticket_id="test-max-steps",
            subject="[AMBIGUOUS_LOOP] unclear",
            body="Cannot determine intent [LOW_CONFIDENCE]",
            customer_tier="free",
        )
    )
    assert response.loop_reason == "max_steps"
    assert response.step_count == 5


def test_metrics_and_list_endpoints() -> None:
    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "agent_handoffs_total" in metrics.text
    assert "agent_loop_guards_total" in metrics.text
    tickets = client.get("/tickets")
    assert tickets.status_code == 200
    assert any(item["thread_id"] == "test-routine" for item in tickets.json())
