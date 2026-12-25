from celery import Celery

from app.config import settings

celery_app = Celery(
    "multi_agent_workflow",
    broker=settings.celery_broker_url or "memory://",
    backend=settings.redis_url or "cache+memory://",
)


@celery_app.task(name="workflow.process_ticket")
def process_ticket(payload: dict) -> dict:
    from app.main import engine
    from app.models import TicketRequest

    response = engine.start(TicketRequest(**payload))
    return response.model_dump()
