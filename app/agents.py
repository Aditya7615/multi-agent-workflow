import re

from app.config import Settings
from app.llm import LLMClient
from app.memory import MemoryIndex

INTENT_KEYWORDS = {
    "refund": ["refund", "chargeback", "money back", "duplicate charge", "overcharged"],
    "billing": ["invoice", "bill", "payment", "card", "subscription", "renewal"],
    "technical": ["error", "crash", "bug", "login", "api", "timeout", "failed", "export"],
    "urgent_incident": ["outage", "down", "production", "security", "breach", "urgent"],
}

URGENT_KEYWORDS = ["outage", "down", "production", "security", "breach", "urgent"]
HIGH_RISK_KEYWORDS = ["refund", "chargeback", "duplicate charge", "security", "breach", "down", "outage"]


def keyword_hits(text: str, keywords: list[str]) -> int:
    return sum(1 for keyword in keywords if re.search(rf"\b{re.escape(keyword)}\b", text))


class ClassifierAgent:
    def __init__(self, llm: LLMClient, settings: Settings):
        self.llm = llm
        self.settings = settings

    def classify(self, state: dict) -> dict:
        if self.llm.enabled:
            try:
                result = self.llm.complete_json(
                    "You classify support tickets. Return JSON only with keys: intent, priority, confidence, risk, reasoning.",
                    f"Subject: {state['subject']}\nBody: {state['body']}\nTier: {state['customer_tier']}",
                )
                if result.get("intent") and result.get("priority"):
                    return {
                        "intent": str(result["intent"]),
                        "priority": str(result["priority"]),
                        "confidence": self._clamp(result.get("confidence", 0.6)),
                        "risk": str(result.get("risk", "low")),
                        "reasoning": str(result.get("reasoning", "llm classification")),
                        "agent": "classifier:llm",
                    }
            except Exception:
                pass

        text = f"{state['subject']} {state['body']}".lower()
        scores = {intent: keyword_hits(text, keywords) for intent, keywords in INTENT_KEYWORDS.items()}
        best = max(scores, key=scores.get)
        top = scores[best]
        total = sum(scores.values())

        if "[ambiguous]" in text or "[low_confidence]" in text:
            confidence = 0.38
        elif top == 0:
            confidence = 0.34
        elif top >= 2:
            confidence = min(0.94, 0.72 + 0.09 * top)
        else:
            confidence = 0.66

        if state["customer_tier"] == "enterprise" and total >= 2:
            confidence = min(0.96, confidence + 0.05)

        urgent_hits = keyword_hits(text, URGENT_KEYWORDS)
        if urgent_hits or (state["customer_tier"] == "enterprise" and "down" in text):
            priority = "P1"
        elif best in {"refund", "billing"} or state["customer_tier"] == "pro":
            priority = "P2"
        else:
            priority = "P3"

        risk = "high" if priority == "P1" or best == "refund" or keyword_hits(text, HIGH_RISK_KEYWORDS) else "low"
        reasoning = f"keyword_scores={scores}; tier={state['customer_tier']}; retry={state.get('retry_count', 0)}"
        return {
            "intent": best,
            "priority": priority,
            "confidence": confidence,
            "risk": risk,
            "reasoning": reasoning,
            "agent": "classifier:deterministic",
        }

    @staticmethod
    def _clamp(value: object) -> float:
        try:
            return max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            return 0.5


class ResponderAgent:
    def __init__(self, llm: LLMClient, memory: MemoryIndex):
        self.llm = llm
        self.memory = memory

    def draft(self, state: dict) -> dict:
        similar = [item for item in self.memory.similar(f"{state['subject']} {state['body']}", k=3) if item["ticket_id"] != state["thread_id"]][:2]
        classification = state.get("classification") or {}
        if self.llm.enabled:
            try:
                result = self.llm.complete_json(
                    "You draft support replies. Return JSON only with keys: subject, body, tone, suggested_actions.",
                    f"Ticket: {state['subject']} {state['body']}\nClassification: {classification}\nSimilar tickets: {similar}",
                )
                if result.get("subject") and result.get("body"):
                    return {
                        "subject": str(result["subject"]),
                        "body": str(result["body"]),
                        "tone": str(result.get("tone", "professional")),
                        "suggested_actions": result.get("suggested_actions", []),
                        "agent": "responder:llm",
                    }
            except Exception:
                pass

        intent = classification.get("intent", "general")
        priority = classification.get("priority", "P3")
        tier = state["customer_tier"]
        tone = "empathetic" if priority == "P1" or classification.get("risk") == "high" else "professional"
        templates = {
            "refund": "We reviewed your billing concern and are checking the duplicate charge. We will confirm the refund timeline shortly.",
            "billing": "Thanks for reaching out about your billing question. We are reviewing your invoice and will share a clear breakdown.",
            "technical": "We are sorry you hit a technical issue. We are reproducing the reported behavior and will follow up with a fix or workaround.",
            "urgent_incident": "We have escalated this as a priority incident and are actively investigating impact and mitigation.",
            "general": "Thanks for writing in. We have received your request and will follow up with the next steps.",
        }
        body = templates.get(intent, templates["general"])
        if tier == "enterprise":
            body += " As an enterprise customer, your ticket is tagged for priority account support."
        if similar:
            body += f" We also found a related precedent ({similar[0]['ticket_id']}, similarity {similar[0]['score']})."
        return {
            "subject": f"Re: {state['subject']}",
            "body": body,
            "tone": tone,
            "suggested_actions": [f"route_to_{intent}_queue", f"priority_{priority}", "attach_ticket_context"],
            "agent": "responder:deterministic",
        }


class SupervisorAgent:
    def __init__(self, settings: Settings):
        self.settings = settings

    def route_after_classifier(self, state: dict) -> str:
        if state.get("loop_reason"):
            return "human_approval"
        confidence = float(state.get("confidence", 0.0))
        if confidence < 0.5 and state.get("retry_count", 0) < self.settings.max_retries:
            return "classifier_retry"
        return "responder"

    def approval_reason(self, state: dict) -> str | None:
        if state.get("loop_reason"):
            return f"loop_guard:{state['loop_reason']}"
        classification = state.get("classification") or {}
        if classification.get("risk") == "high":
            return "high_risk"
        if float(state.get("confidence", 0.0)) < self.settings.approval_threshold:
            return "low_confidence"
        return None
