# Multi-Agent Workflow System

Planned next project. Starting after `llm-gateway`.

## Problem
Single-prompt agents fail silently on ambiguous tasks, loop on unclear input, and cannot safely act when confidence is low.

## Planned Scope
- Narrow task: sort and route support emails.
- One supervisor agent and two specialist agents: classifier and responder.
- Shared context store in PostgreSQL + Chroma, task queue in Redis/Celery.
- Every handoff logged with reason, confidence, and payload hash.
- Escalation to a human reviewer when confidence is below threshold or after retry limit.
- Loop guard: max steps, no-progress detector, and deterministic escalation.

## Status
Not implemented yet. See `llm-gateway` for the active build.
