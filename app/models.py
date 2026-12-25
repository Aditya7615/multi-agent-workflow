from typing import Any, Literal
from pydantic import BaseModel, Field


class TicketRequest(BaseModel):
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)
    customer_tier: Literal["free", "pro", "enterprise"] = "free"
    customer_email: str | None = None
    ticket_id: str | None = None


class DecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reviewer: str = Field(min_length=1)
    note: str = ""


class TicketResponse(BaseModel):
    thread_id: str
    status: str
    route: str | None = None
    awaiting_human: bool = False
    interrupt: Any = None
    handoffs: list[dict] = Field(default_factory=list)
    classification: dict | None = None
    draft: dict | None = None
    loop_reason: str | None = None
    approval_reason: str | None = None
    step_count: int = 0
    handoff_count: int = 0
    retry_count: int = 0
