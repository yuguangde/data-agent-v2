"""Application settings loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration.

    Values are read from environment variables or a local ``.env`` file.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # LLM
    openai_api_key: str = ""
    openai_model: str = "deepseek-chat"
    # Any OpenAI-compatible endpoint. Empty → OpenAI's default. DeepSeek:
    # https://api.deepseek.com
    openai_base_url: str = ""
    openai_temperature: float = 0.0
    # Structured-output strategy for the planner. DeepSeek supports function
    # calling but not ``json_schema`` response_format, so default to it.
    llm_structured_method: str = "function_calling"

    # Data
    sqlite_path: str = "data/sample.db"
    uploads_dir: str = "data/uploads"

    # Skills
    skills_dir: str = "skills"
    skill_context_max_chars: int = 6000
    # Periodically pull enabled skills from the skill store (MinIO) into skills_dir.
    skill_sync_enabled: bool = True
    skill_sync_interval_seconds: int = 300

    # Tools — how many candidates ``search_tools`` returns per query.
    tool_search_k: int = 8

    # AntV chart MCP server (@antv/mcp-server-chart). Its ``generate_*_chart``
    # tools are discovered once at startup over stdio (spawns ``npx``) and
    # registered as on-demand *lazy* tools (family: visualization), so they are
    # only bound after ``load_tools`` names them. Discovery degrades to "no
    # chart tools" if npx/node or the network is unavailable.
    chart_mcp_enabled: bool = True
    chart_mcp_command: str = "npx"
    chart_mcp_args: str = "-y @antv/mcp-server-chart"
    chart_mcp_timeout_seconds: float = 30.0
    # Optional overrides forwarded to the chart server process.
    # VIS_REQUEST_SERVER: self-host a private rendering service (data stays local).
    chart_mcp_vis_request_server: str = ""
    chart_mcp_service_id: str = ""
    # Comma-separated tool names to hide from the model, e.g. generate_spreadsheet.
    chart_mcp_disabled_tools: str = ""

    # Skill store — metadata in PostgreSQL, original files in MinIO.
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_user: str = "postgres"
    postgres_password: str = "postgres"
    postgres_database: str = "data-agent"

    minio_endpoint: str = "127.0.0.1:9000"
    minio_access_key: str = "ragadmin"
    minio_secret_key: str = "ragadmin123"
    minio_secure: bool = False
    minio_bucket: str = "data-agent"

    # Auth — OAuth2 password flow + JWT (HS256).
    # IMPORTANT: override JWT_SECRET in production with a long random value.
    jwt_secret: str = "dev-insecure-secret-change-me-please-0123456789abcdef"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 1440

    # Observability — Langfuse tracing of agent runs (optional).
    # Leave LANGFUSE_ENABLED=false to skip tracing entirely.
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    # Langfuse Cloud: https://cloud.langfuse.com (EU) or https://us.cloud.langfuse.com.
    # Self-hosted: your own host, e.g. http://localhost:3000.
    langfuse_host: str = "https://cloud.langfuse.com"

    # Guardrails
    max_iterations: int = 6
    max_tool_calls_per_step: int = 8
    recursion_limit: int = 150
    run_sql_max_limit: int = 200

    # Persistence — conversation checkpoints live in PostgreSQL (the instance above).
    # Set CHECKPOINT_BACKEND=memory to keep threads in-process instead.
    checkpoint_backend: str = "postgres"

    # Run supervision — events stream through Redis so any worker can serve a
    # reconnecting client, and the durable status is recorded in PostgreSQL.
    # RUN_BACKEND: "auto" uses Redis when reachable, else falls back to an
    # in-process manager (single worker only).
    run_backend: str = "auto"  # auto | redis | memory
    redis_url: str = "redis://127.0.0.1:6379/0"
    # How long buffered events/terminal status are kept for late reconnects.
    redis_event_ttl_seconds: int = 3600
    # Liveness TTL for the "running" status key (refreshed by a heartbeat).
    redis_status_ttl_seconds: int = 120

    # Web frontend
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    frontend_dist: str = "frontend/dist"

    def resolve(self, path: str) -> Path:
        """Resolve a possibly-relative path against the current working dir."""
        p = Path(path)
        return p if p.is_absolute() else (Path.cwd() / p)


@lru_cache
def get_settings() -> Settings:
    return Settings()
