import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.main import app, engine, memory, store
from app.memory import MemoryIndex
from app.models import DecisionRequest, TicketRequest
from app.storage import TraceStore
from app.workflow import WorkflowEngine
from fastapi.testclient import TestClient

DOCS = Path("docs")
DOCS.mkdir(exist_ok=True)
client = TestClient(app)


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((p / 100) * (len(ordered) - 1)))))
    return round(ordered[index], 2)


def measure(fn, *args, **kwargs):
    started = time.perf_counter()
    result = fn(*args, **kwargs)
    elapsed = (time.perf_counter() - started) * 1000
    return result, round(elapsed, 2)


def render_trace_diagram(trace: dict, output: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    handoffs = trace["handoffs"]
    fig, ax = plt.subplots(figsize=(11, max(4.2, 0.55 * len(handoffs) + 1.5)))
    ax.axis("off")
    ax.set_xlim(0, 10)
    ax.set_ylim(0, len(handoffs) + 2)
    ax.set_title(
        f"Approved Multi-Agent Handoff Trace | {trace['thread_id']}",
        fontsize=13,
        fontweight="bold",
        loc="left",
        pad=12,
    )
    ax.text(
        0.05,
        len(handoffs) + 1.3,
        f"Outcome: {trace['status']}  |  Reviewer: {trace.get('reviewer')}  |  Steps: {trace['step_count']}  |  Backend: {store.backend}",
        fontsize=9.5,
        color="#334155",
    )
    for idx, item in enumerate(handoffs):
        y = len(handoffs) - idx + 0.1
        label = f"{item['step']:02d}  {item['from']}  ->  {item['to']}   [{item['reason']}]"
        color = "#dcfce7" if item["from"] == "human" else "#eef2ff"
        edge = "#16a34a" if item["from"] == "human" else "#6366f1"
        ax.text(0.05, y, label, fontsize=9.5, va="center", bbox=dict(boxstyle="round,pad=0.35", facecolor=color, edgecolor=edge))
        ax.text(8.9, y, f"conf={item['confidence']:.2f}", fontsize=8.5, color="#64748b", va="center")
    fig.tight_layout()
    fig.savefig(output, dpi=160, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    latencies: list[float] = []
    scenarios: list[dict] = []

    routine, ms = measure(
        client.post,
        "/tickets",
        json={
            "ticket_id": "demo-routine",
            "subject": "API timeout during export",
            "body": "The export endpoint returns a timeout error when downloading rows.",
            "customer_tier": "free",
        },
    )
    assert routine.status_code == 200, routine.text
    routine_data = routine.json()
    assert routine_data["status"] == "auto_completed"
    latencies.append(ms)
    scenarios.append(
        {
            "name": "routine_auto_approve",
            "ticket_id": "demo-routine",
            "status": routine_data["status"],
            "human_required": routine_data["awaiting_human"],
            "handoffs": routine_data["handoff_count"],
            "steps": routine_data["step_count"],
            "latency_ms": ms,
        }
    )

    refund, ms = measure(
        client.post,
        "/tickets",
        json={
            "ticket_id": "demo-refund-approve",
            "subject": "Duplicate charge refund request",
            "body": "I was charged twice and need a refund for the duplicate payment.",
            "customer_tier": "pro",
        },
    )
    assert refund.status_code == 200, refund.text
    refund_data = refund.json()
    assert refund_data["awaiting_human"] is True
    assert refund_data["interrupt"]["reason"] == "high_risk"
    approved, approve_ms = measure(
        client.post,
        "/tickets/demo-refund-approve/decision",
        json={"decision": "approve", "reviewer": "alex@example.com", "note": "Verified duplicate invoice"},
    )
    assert approved.status_code == 200, approved.text
    approved_data = approved.json()
    assert approved_data["status"] == "human_approved"
    latencies.extend([ms, approve_ms])
    scenarios.append(
        {
            "name": "high_risk_human_approve",
            "ticket_id": "demo-refund-approve",
            "status": approved_data["status"],
            "approval_reason": "high_risk",
            "human_required": True,
            "handoffs": approved_data["handoff_count"],
            "steps": approved_data["step_count"],
            "latency_ms": round(ms + approve_ms, 2),
        }
    )

    rejected_req, ms = measure(
        client.post,
        "/tickets",
        json={
            "ticket_id": "demo-refund-reject",
            "subject": "Chargeback and refund",
            "body": "Please refund my duplicate charge immediately.",
            "customer_tier": "enterprise",
        },
    )
    assert rejected_req.status_code == 200, rejected_req.text
    rejected, reject_ms = measure(
        client.post,
        "/tickets/demo-refund-reject/decision",
        json={"decision": "reject", "reviewer": "sam@example.com", "note": "Outside refund window"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "human_rejected"
    latencies.extend([ms, reject_ms])
    scenarios.append(
        {
            "name": "high_risk_human_reject",
            "ticket_id": "demo-refund-reject",
            "status": rejected.json()["status"],
            "human_required": True,
            "handoffs": rejected.json()["handoff_count"],
            "steps": rejected.json()["step_count"],
            "latency_ms": round(ms + reject_ms, 2),
        }
    )

    ambiguous, ms = measure(
        client.post,
        "/tickets",
        json={
            "ticket_id": "demo-ambiguous-loop",
            "subject": "[AMBIGUOUS_LOOP] please help",
            "body": "Something might be unclear [LOW_CONFIDENCE].",
            "customer_tier": "free",
        },
    )
    assert ambiguous.status_code == 200, ambiguous.text
    ambiguous_data = ambiguous.json()
    assert ambiguous_data["loop_reason"] == "no_progress"
    assert ambiguous_data["awaiting_human"] is True
    resolved, resolve_ms = measure(
        client.post,
        "/tickets/demo-ambiguous-loop/decision",
        json={"decision": "approve", "reviewer": "supervisor@example.com", "note": "Manually routed after no-progress guard"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "human_approved"
    latencies.extend([ms, resolve_ms])
    scenarios.append(
        {
            "name": "no_progress_loop_guard",
            "ticket_id": "demo-ambiguous-loop",
            "status": resolved.json()["status"],
            "loop_reason": ambiguous_data["loop_reason"],
            "human_required": True,
            "handoffs": resolved.json()["handoff_count"],
            "steps": resolved.json()["step_count"],
            "latency_ms": round(ms + resolve_ms, 2),
        }
    )

    cap_settings = Settings(max_steps=4, max_retries=10, no_progress_limit=99, trace_dir="data/traces")
    cap_engine = WorkflowEngine(cap_settings, TraceStore(cap_settings.trace_dir), MemoryIndex(cap_settings))
    capped, ms = measure(
        cap_engine.start,
        TicketRequest(
            ticket_id="demo-max-steps",
            subject="[AMBIGUOUS_LOOP] unclear",
            body="Cannot determine intent [LOW_CONFIDENCE]",
            customer_tier="free",
        ),
    )
    assert capped.loop_reason == "max_steps"
    assert capped.step_count == 5
    latencies.append(ms)
    scenarios.append(
        {
            "name": "max_steps_hard_cap",
            "ticket_id": "demo-max-steps",
            "status": capped.status,
            "loop_reason": capped.loop_reason,
            "human_required": True,
            "handoffs": capped.handoff_count,
            "steps": capped.step_count,
            "latency_ms": ms,
        }
    )

    approved_trace = store.get("demo-refund-approve")
    assert approved_trace is not None
    (DOCS / "approved-trace.json").write_text(json.dumps(approved_trace, indent=2) + "\n")
    render_trace_diagram(approved_trace, DOCS / "approval-trace.png")

    metrics_text = client.get("/metrics").text
    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "backends": {
            "trace": store.backend,
            "memory": memory.backend,
            "llm_provider": engine.settings.llm_provider,
            "checkpointer": "langgraph.MemorySaver",
            "human_approval": "langgraph.types.interrupt + Command(resume=...)",
        },
        "scenarios": scenarios,
        "summary": {
            "scenario_count": len(scenarios),
            "auto_completed": sum(1 for item in scenarios if item["status"] == "auto_completed"),
            "human_approved": sum(1 for item in scenarios if item["status"] == "human_approved"),
            "human_rejected": sum(1 for item in scenarios if item["status"] == "human_rejected"),
            "loop_guard_triggers": sum(1 for item in scenarios if item.get("loop_reason")),
            "handoffs_total": sum(item["handoffs"] for item in scenarios),
            "latency_p50_ms": percentile(latencies, 50),
            "latency_p95_ms": percentile(latencies, 95),
            "metrics": {
                "agent_handoffs_total": "present" if "agent_handoffs_total" in metrics_text else "missing",
                "agent_loop_guards_total": "present" if "agent_loop_guards_total" in metrics_text else "missing",
                "agent_approval_requests_total": "present" if "agent_approval_requests_total" in metrics_text else "missing",
                "agent_workflows_total": "present" if "agent_workflows_total" in metrics_text else "missing",
            },
        },
    }
    (DOCS / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results["summary"], indent=2))


if __name__ == "__main__":
    main()
