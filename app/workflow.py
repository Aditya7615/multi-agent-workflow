import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app import metrics
from app.agents import ClassifierAgent, ResponderAgent, SupervisorAgent
from app.config import Settings
from app.llm import LLMClient
from app.memory import MemoryIndex
from app.models import DecisionRequest, TicketRequest, TicketResponse
from app.storage import TraceStore


class WorkflowState(TypedDict, total=False):
    thread_id: str
    subject: str
    body: str
    customer_tier: str
    customer_email: str | None
    classification: dict
    draft: dict
    confidence: float
    route: str
    step_count: int
    retry_count: int
    fingerprints: list[str]
    handoffs: list[dict]
    events: list[dict]
    status: str
    loop_reason: str | None
    approval_reason: str | None
    human_decision: str | None
    reviewer: str | None
    human_note: str
    error: str | None
    started_at: str
    finished_at: str


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def payload_hash(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]


def log_handoff(state: WorkflowState, from_agent: str, to_agent: str, reason: str, payload: Any) -> WorkflowState:
    entry = {
        "step": state.get("step_count", 0),
        "from": from_agent,
        "to": to_agent,
        "reason": reason,
        "confidence": state.get("confidence"),
        "payload_hash": payload_hash(payload),
        "timestamp": now_iso(),
    }
    state["handoffs"] = state.get("handoffs", []) + [entry]
    metrics.HANDOFFS.labels(from_agent=from_agent, to_agent=to_agent, reason=reason).inc()
    return state


def advance(state: WorkflowState, node: str, settings: Settings) -> WorkflowState:
    step = state.get("step_count", 0) + 1
    state["step_count"] = step
    state["events"] = state.get("events", []) + [{"step": step, "node": node, "timestamp": now_iso()}]
    if step > settings.max_steps and not state.get("loop_reason"):
        state["loop_reason"] = "max_steps"
        state["status"] = "escalated_loop_guard"
        metrics.LOOP_GUARDS.labels(reason="max_steps").inc()
    return state


def record_fingerprint(state: WorkflowState, settings: Settings) -> WorkflowState:
    classification = state.get("classification") or {}
    draft = state.get("draft") or {}
    signature = payload_hash(
        {
            "intent": classification.get("intent"),
            "priority": classification.get("priority"),
            "confidence": round(float(state.get("confidence", 0.0)), 2),
            "draft": draft.get("subject"),
        }
    )
    fingerprints = state.get("fingerprints", []) + [signature]
    state["fingerprints"] = fingerprints
    if fingerprints.count(signature) >= settings.no_progress_limit and not state.get("loop_reason"):
        state["loop_reason"] = "no_progress"
        state["status"] = "escalated_loop_guard"
        metrics.LOOP_GUARDS.labels(reason="no_progress").inc()
    return state


def elapsed_seconds(state: WorkflowState) -> float:
    try:
        start = datetime.fromisoformat(state["started_at"])
        return max(0.0, (datetime.now(timezone.utc) - start).total_seconds())
    except (KeyError, ValueError):
        return 0.0


class WorkflowEngine:
    def __init__(self, settings: Settings, store: TraceStore, memory: MemoryIndex):
        self.settings = settings
        self.store = store
        self.memory = memory
        self.llm = LLMClient(settings)
        self.classifier = ClassifierAgent(self.llm, settings)
        self.responder = ResponderAgent(self.llm, memory)
        self.supervisor = SupervisorAgent(settings)
        self.checkpointer = MemorySaver()
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(WorkflowState)
        builder.add_node("supervisor_intake", self._supervisor_intake)
        builder.add_node("classifier", self._classifier)
        builder.add_node("supervisor_route", self._supervisor_route)
        builder.add_node("responder", self._responder)
        builder.add_node("supervisor_approval_check", self._supervisor_approval_check)
        builder.add_node("human_approval", self._human_approval)
        builder.add_node("finalize", self._finalize)

        builder.add_edge(START, "supervisor_intake")
        builder.add_edge("supervisor_intake", "classifier")
        builder.add_edge("classifier", "supervisor_route")
        builder.add_conditional_edges(
            "supervisor_route",
            self._route_from_supervisor,
            {"classifier": "classifier", "responder": "responder", "human_approval": "human_approval"},
        )
        builder.add_edge("responder", "supervisor_approval_check")
        builder.add_conditional_edges(
            "supervisor_approval_check",
            self._route_from_approval_check,
            {"human_approval": "human_approval", "finalize": "finalize"},
        )
        builder.add_edge("human_approval", "finalize")
        builder.add_edge("finalize", END)
        return builder.compile(checkpointer=self.checkpointer)

    def _supervisor_intake(self, state: WorkflowState) -> WorkflowState:
        state = advance(state, "supervisor_intake", self.settings)
        state["status"] = "running"
        state = log_handoff(state, "user", "supervisor", "ticket_received", {"subject": state["subject"]})
        return log_handoff(state, "supervisor", "classifier", "classify_intent", {"tier": state["customer_tier"]})

    def _classifier(self, state: WorkflowState) -> WorkflowState:
        state = advance(state, "classifier", self.settings)
        if state.get("loop_reason"):
            return state
        result = self.classifier.classify(state)
        state["classification"] = result
        state["confidence"] = result["confidence"]
        state = record_fingerprint(state, self.settings)
        return log_handoff(state, "classifier", "supervisor", "classification_ready", result)

    def _supervisor_route(self, state: WorkflowState) -> WorkflowState:
        state = advance(state, "supervisor_route", self.settings)
        if state.get("loop_reason"):
            return log_handoff(state, "supervisor", "human", "loop_guard_escalation", {"reason": state["loop_reason"]})
        decision = self.supervisor.route_after_classifier(state)
        state["route"] = decision
        if decision == "classifier_retry":
            state["retry_count"] = state.get("retry_count", 0) + 1
            return log_handoff(state, "supervisor", "classifier", "retry_low_confidence", {"retry": state["retry_count"]})
        return log_handoff(state, "supervisor", "responder", "draft_reply", {"confidence": state.get("confidence")})

    def _route_from_supervisor(self, state: WorkflowState) -> str:
        if state.get("loop_reason"):
            return "human_approval"
        if state.get("route") == "classifier_retry":
            return "classifier"
        return "responder"

    def _responder(self, state: WorkflowState) -> WorkflowState:
        state = advance(state, "responder", self.settings)
        if state.get("loop_reason"):
            return state
        draft = self.responder.draft(state)
        state["draft"] = draft
        state = record_fingerprint(state, self.settings)
        return log_handoff(state, "responder", "supervisor", "draft_ready", {"subject": draft["subject"]})

    def _supervisor_approval_check(self, state: WorkflowState) -> WorkflowState:
        state = advance(state, "supervisor_approval_check", self.settings)
        if state.get("loop_reason"):
            state["approval_reason"] = f"loop_guard:{state['loop_reason']}"
        else:
            state["approval_reason"] = self.supervisor.approval_reason(state)
        if state["approval_reason"]:
            state["status"] = "awaiting_approval"
            state["route"] = "human_approval"
            metrics.APPROVALS.labels(reason=state["approval_reason"].split(":")[0]).inc()
            return log_handoff(state, "supervisor", "human", "approval_requested", {"reason": state["approval_reason"]})
        state["status"] = "auto_completed"
        state["route"] = "finalize"
        return log_handoff(state, "supervisor", "finalize", "auto_approved", {"confidence": state.get("confidence")})

    def _route_from_approval_check(self, state: WorkflowState) -> str:
        return "human_approval" if state.get("route") == "human_approval" else "finalize"

    def _human_approval(self, state: WorkflowState) -> WorkflowState:
        state = advance(state, "human_approval", self.settings)
        state["status"] = "awaiting_approval"
        decision = interrupt(
            {
                "type": "human_approval",
                "thread_id": state["thread_id"],
                "reason": state.get("approval_reason"),
                "classification": state.get("classification"),
                "draft": state.get("draft"),
                "handoff_count": len(state.get("handoffs", [])),
            }
        )
        choice = str(decision.get("decision", "reject"))
        state["human_decision"] = choice
        state["reviewer"] = str(decision.get("reviewer", "human"))
        state["human_note"] = str(decision.get("note", ""))
        state["status"] = "human_approved" if choice == "approve" else "human_rejected"
        return log_handoff(state, "human", "supervisor", f"approval_{choice}", {"reviewer": state["reviewer"], "note": state["human_note"]})

    def _finalize(self, state: WorkflowState) -> WorkflowState:
        state = advance(state, "finalize", self.settings)
        if state.get("status") not in {"human_approved", "human_rejected"}:
            state["status"] = "loop_escalated" if state.get("loop_reason") else "auto_completed"
        state["finished_at"] = now_iso()
        metrics.STEPS.observe(state.get("step_count", 0))
        metrics.DURATION.observe(elapsed_seconds(state))
        metrics.WORKFLOWS.labels(outcome=state["status"]).inc()
        metrics.ACTIVE.dec()
        return state

    def _response(self, state: WorkflowState, interrupt_value: Any = None) -> TicketResponse:
        awaiting = bool(state.get("status") == "awaiting_approval" or interrupt_value)
        payload = {
            "thread_id": state["thread_id"],
            "status": state.get("status", "unknown"),
            "route": state.get("route"),
            "awaiting_human": awaiting,
            "interrupt": interrupt_value,
            "handoffs": state.get("handoffs", []),
            "classification": state.get("classification"),
            "draft": state.get("draft"),
            "loop_reason": state.get("loop_reason"),
            "approval_reason": state.get("approval_reason"),
            "step_count": state.get("step_count", 0),
            "handoff_count": len(state.get("handoffs", [])),
            "retry_count": state.get("retry_count", 0),
        }
        return TicketResponse(**payload)

    def start(self, ticket: TicketRequest) -> TicketResponse:
        thread_id = ticket.ticket_id or f"ticket-{uuid.uuid4().hex[:10]}"
        self.memory.add(thread_id, f"{ticket.subject} {ticket.body}")
        state: WorkflowState = {
            "thread_id": thread_id,
            "subject": ticket.subject,
            "body": ticket.body,
            "customer_tier": ticket.customer_tier,
            "customer_email": ticket.customer_email,
            "classification": {},
            "draft": {},
            "confidence": 0.0,
            "route": "supervisor_intake",
            "step_count": 0,
            "retry_count": 0,
            "fingerprints": [],
            "handoffs": [],
            "events": [],
            "status": "running",
            "loop_reason": None,
            "approval_reason": None,
            "human_decision": None,
            "reviewer": None,
            "human_note": "",
            "started_at": now_iso(),
            "finished_at": "",
        }
        metrics.ACTIVE.inc()
        config = {"configurable": {"thread_id": thread_id}}
        result = self.graph.invoke(state, config=config)
        interrupt_value = None
        if "__interrupt__" in result:
            item = result["__interrupt__"][0]
            interrupt_value = item.value if hasattr(item, "value") else str(item)
            result["status"] = "awaiting_approval"
        clean = {key: value for key, value in result.items() if not key.startswith("__")}
        self.store.save(clean)
        return self._response(clean, interrupt_value)

    def decide(self, thread_id: str, decision: DecisionRequest) -> TicketResponse:
        if not self.store.get(thread_id):
            raise KeyError(thread_id)
        config = {"configurable": {"thread_id": thread_id}}
        result = self.graph.invoke(
            Command(resume={"decision": decision.decision, "reviewer": decision.reviewer, "note": decision.note}),
            config=config,
        )
        clean = {key: value for key, value in result.items() if not key.startswith("__")}
        self.store.save(clean)
        return self._response(clean)
