import math
import re
from pathlib import Path

from app.config import Settings


def tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


class MemoryIndex:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.records: list[dict] = []
        self.chroma = None
        if settings.chroma_host:
            try:
                import chromadb

                client = chromadb.HttpClient(host=settings.chroma_host, port=settings.chroma_port)
                self.chroma = client.get_or_create_collection("support_tickets")
            except Exception:
                self.chroma = None

    @property
    def backend(self) -> str:
        return "chroma" if self.chroma else "memory"

    def add(self, ticket_id: str, text: str) -> None:
        record = {"ticket_id": ticket_id, "text": text, "tokens": tokenize(text)}
        self.records.append(record)
        if self.chroma:
            try:
                self.chroma.upsert(ids=[ticket_id], documents=[text], metadatas=[{"ticket_id": ticket_id}])
            except Exception:
                self.chroma = None

    def similar(self, text: str, k: int = 3) -> list[dict]:
        if self.chroma:
            try:
                result = self.chroma.query(query_texts=[text], n_results=k, include=["documents", "distances"])
                ids = result.get("ids", [[]])[0]
                docs = result.get("documents", [[]])[0]
                distances = result.get("distances", [[]])[0]
                return [
                    {"ticket_id": tid, "text": doc, "score": round(1 - float(distance), 4)}
                    for tid, doc, distance in zip(ids, docs, distances)
                ]
            except Exception:
                self.chroma = None

        query = tokenize(text)
        scored = []
        for record in self.records:
            overlap = query & record["tokens"]
            if not overlap:
                continue
            score = len(overlap) / math.sqrt(len(query) * len(record["tokens"]))
            scored.append({"ticket_id": record["ticket_id"], "text": record["text"], "score": round(score, 4)})
        return sorted(scored, key=lambda item: item["score"], reverse=True)[:k]

    def load_seed(self, path: str = "data/seed_tickets.json") -> None:
        file = Path(path)
        if not file.exists():
            return
        import json

        for item in json.loads(file.read_text()):
            self.add(item["ticket_id"], f"{item['subject']} {item['body']}")
