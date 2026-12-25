from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

HANDOFFS = Counter(
    "agent_handoffs_total",
    "Agent-to-agent handoffs",
    ["from_agent", "to_agent", "reason"],
)
WORKFLOWS = Counter(
    "agent_workflows_total",
    "Completed workflow outcomes",
    ["outcome"],
)
LOOP_GUARDS = Counter(
    "agent_loop_guards_total",
    "Loop guard triggers",
    ["reason"],
)
APPROVALS = Counter(
    "agent_approval_requests_total",
    "Human approval requests",
    ["reason"],
)
STEPS = Histogram(
    "agent_workflow_steps",
    "Steps taken per workflow",
    buckets=(1, 2, 3, 4, 5, 6, 8, 10, 15),
)
DURATION = Histogram(
    "agent_workflow_duration_seconds",
    "Workflow duration",
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5),
)
ACTIVE = Gauge("agent_workflows_active", "Workflows currently awaiting action")


def metrics_payload() -> bytes:
    return generate_latest()


CONTENT_TYPE = CONTENT_TYPE_LATEST
