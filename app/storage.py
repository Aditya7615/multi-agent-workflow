import json
import threading
from pathlib import Path
from typing import Any


class TraceStore:
    def __init__(self, trace_dir: str, database_url: str | None = None):
        self.trace_dir = Path(trace_dir)
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        self.database_url = database_url
        self.lock = threading.RLock()
        self.memory: dict[str, dict] = {}
        if database_url:
            self._init_postgres()

    @property
    def backend(self) -> str:
        return "postgres" if self.database_url else "json-file"

    def _init_postgres(self) -> None:
        import psycopg

        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_runs (
                        thread_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL,
                        state JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                    """
                )
            conn.commit()

    def save(self, state: dict[str, Any]) -> None:
        thread_id = state["thread_id"]
        with self.lock:
            self.memory[thread_id] = state
            (self.trace_dir / f"{thread_id}.json").write_text(json.dumps(state, indent=2) + "\n")
        if self.database_url:
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO workflow_runs (thread_id, status, state)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (thread_id) DO UPDATE
                        SET status = EXCLUDED.status, state = EXCLUDED.state, updated_at = now()
                        """,
                        (thread_id, state.get("status", "unknown"), json.dumps(state)),
                    )
                conn.commit()

    def get(self, thread_id: str) -> dict | None:
        if thread_id in self.memory:
            return self.memory[thread_id]
        file = self.trace_dir / f"{thread_id}.json"
        if file.exists():
            state = json.loads(file.read_text())
            self.memory[thread_id] = state
            return state
        if self.database_url:
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT state FROM workflow_runs WHERE thread_id = %s", (thread_id,))
                    row = cur.fetchone()
            if row:
                state = row[0] if isinstance(row[0], dict) else json.loads(row[0])
                self.memory[thread_id] = state
                return state
        return None

    def list(self) -> list[dict]:
        records = list(self.memory.values())
        if not records:
            for file in self.trace_dir.glob("*.json"):
                records.append(json.loads(file.read_text()))
        return [
            {
                "thread_id": item.get("thread_id"),
                "status": item.get("status"),
                "step_count": item.get("step_count", 0),
                "handoffs": len(item.get("handoffs", [])),
                "intent": (item.get("classification") or {}).get("intent"),
                "confidence": item.get("confidence"),
            }
            for item in sorted(records, key=lambda r: r.get("started_at", ""))
        ]
