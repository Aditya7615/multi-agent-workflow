from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from app import metrics
from app.config import settings
from app.memory import MemoryIndex
from app.models import DecisionRequest, TicketRequest, TicketResponse
from app.queue import enqueue_ticket
from app.storage import TraceStore
from app.workflow import WorkflowEngine

store = TraceStore(settings.trace_dir, settings.database_url)
memory = MemoryIndex(settings)
memory.load_seed()
engine = WorkflowEngine(settings, store, memory)

app = FastAPI(title="Multi-Agent Workflow", version="0.1.0")


@app.get("/healthz")
def healthz() -> dict:
    return {
        "status": "ok",
        "trace_backend": store.backend,
        "memory_backend": memory.backend,
        "llm_provider": settings.llm_provider,
        "max_steps": settings.max_steps,
        "approval_threshold": settings.approval_threshold,
    }


@app.post("/tickets", response_model=TicketResponse)
def create_ticket(ticket: TicketRequest, async_mode: bool = Query(False)):
    if async_mode and settings.celery_broker_url:
        task_id = enqueue_ticket(ticket.model_dump())
        return JSONResponse(status_code=202, content={"thread_id": ticket.ticket_id or task_id, "status": "queued", "task_id": task_id})
    return engine.start(ticket)


@app.post("/tickets/{thread_id}/decision", response_model=TicketResponse)
def submit_decision(thread_id: str, decision: DecisionRequest):
    try:
        return engine.decide(thread_id, decision)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Ticket not found or not awaiting approval") from exc
    except Exception as exc:
        raise HTTPException(status_code=409, detail=f"Cannot resume workflow: {exc}") from exc


@app.get("/tickets/{thread_id}/trace")
def get_trace(thread_id: str) -> dict:
    state = store.get(thread_id)
    if not state:
        raise HTTPException(status_code=404, detail="Trace not found")
    return state


@app.get("/tickets")
def list_tickets() -> list[dict]:
    return store.list()


@app.get("/metrics")
def prometheus_metrics() -> Response:
    return Response(content=metrics.metrics_payload(), media_type=metrics.CONTENT_TYPE)
