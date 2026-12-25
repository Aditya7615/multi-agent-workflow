import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    approval_threshold: float = field(default_factory=lambda: float(os.getenv("APPROVAL_THRESHOLD", "0.75")))
    max_steps: int = field(default_factory=lambda: int(os.getenv("MAX_STEPS", "12")))
    max_retries: int = field(default_factory=lambda: int(os.getenv("MAX_RETRIES", "2")))
    no_progress_limit: int = field(default_factory=lambda: int(os.getenv("NO_PROGRESS_LIMIT", "2")))
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "deterministic"))
    openai_api_key: str | None = field(default_factory=lambda: os.getenv("OPENAI_API_KEY"))
    openai_base_url: str = field(default_factory=lambda: os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    anthropic_api_key: str | None = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY"))
    anthropic_base_url: str = field(default_factory=lambda: os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com/v1"))
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest"))
    llm_timeout_seconds: float = field(default_factory=lambda: float(os.getenv("LLM_TIMEOUT_SECONDS", "20")))
    database_url: str | None = field(default_factory=lambda: os.getenv("DATABASE_URL"))
    redis_url: str | None = field(default_factory=lambda: os.getenv("REDIS_URL"))
    celery_broker_url: str | None = field(default_factory=lambda: os.getenv("CELERY_BROKER_URL"))
    chroma_host: str | None = field(default_factory=lambda: os.getenv("CHROMA_HOST"))
    chroma_port: int = field(default_factory=lambda: int(os.getenv("CHROMA_PORT", "8000")))
    trace_dir: str = field(default_factory=lambda: os.getenv("TRACE_DIR", "data/traces"))


settings = Settings()
