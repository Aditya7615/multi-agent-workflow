from typing import Any

from app.config import settings


def enqueue_ticket(payload: dict[str, Any]) -> str:
    if not settings.celery_broker_url:
        return "inline"
    from worker import process_ticket

    task = process_ticket.delay(payload)
    return task.id
