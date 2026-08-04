"""Environment-backed application settings."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration shared by local execution and Docker services."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: str = Field(default="development", validation_alias="CHEMEXTRACT_ENV")
    log_level: str = Field(default="INFO", validation_alias="CHEMEXTRACT_LOG_LEVEL")
    data_dir: Path = Field(default=Path("data"), validation_alias="CHEMEXTRACT_DATA_DIR")
    api_host: str = Field(default="0.0.0.0", validation_alias="API_HOST")
    api_port: int = Field(default=8000, validation_alias="API_PORT", ge=1, le=65535)
    api_max_upload_bytes: int = Field(
        default=50 * 1024 * 1024,
        validation_alias="API_MAX_UPLOAD_BYTES",
        ge=1024,
    )
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"],
        validation_alias="CORS_ORIGINS",
    )

    deepseek_api_key: SecretStr | None = Field(default=None, validation_alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(
        default="https://api.deepseek.com",
        validation_alias="DEEPSEEK_BASE_URL",
    )
    deepseek_model: str = Field(
        default="deepseek-v4-flash",
        validation_alias="DEEPSEEK_MODEL",
    )
    agent_max_parallel_fields: int = Field(
        default=3,
        validation_alias="AGENT_MAX_PARALLEL_FIELDS",
        ge=1,
        le=8,
    )
    agent_max_mcp_tool_calls_per_field: int = Field(
        default=8,
        validation_alias="AGENT_MAX_MCP_TOOL_CALLS_PER_FIELD",
        ge=1,
        le=20,
    )
    agent_max_model_turns_per_field: int = Field(
        default=12,
        validation_alias="AGENT_MAX_MODEL_TURNS_PER_FIELD",
        ge=1,
        le=30,
    )

    mcp_server_url: str = Field(
        default="http://mcp-server:8001/mcp",
        validation_alias="MCP_SERVER_URL",
    )
    mcp_host: str = Field(default="127.0.0.1", validation_alias="MCP_HOST")
    mcp_port: int = Field(default=8001, validation_alias="MCP_PORT", ge=1, le=65535)
    chroma_mode: Literal["embedded", "http"] = Field(
        default="embedded",
        validation_alias="CHROMA_MODE",
    )
    chroma_host: str = Field(default="chroma", validation_alias="CHROMA_HOST")
    chroma_port: int = Field(default=8000, validation_alias="CHROMA_PORT", ge=1, le=65535)
    chroma_ssl: bool = Field(default=False, validation_alias="CHROMA_SSL")
    redis_url: str = Field(default="redis://redis:6379/0", validation_alias="REDIS_URL")
    redis_task_ttl_seconds: int = Field(
        default=604800,
        validation_alias="REDIS_TASK_TTL_SECONDS",
        ge=60,
    )
    redis_cache_ttl_seconds: int = Field(
        default=900,
        validation_alias="REDIS_CACHE_TTL_SECONDS",
        ge=1,
    )
    redis_lock_ttl_seconds: int = Field(
        default=1800,
        validation_alias="REDIS_LOCK_TTL_SECONDS",
        ge=5,
    )
    redis_stream_maxlen: int = Field(
        default=10000,
        validation_alias="REDIS_STREAM_MAXLEN",
        ge=100,
    )
    redis_max_connections: int = Field(
        default=20,
        validation_alias="REDIS_MAX_CONNECTIONS",
        ge=1,
    )
    redis_socket_timeout_seconds: float = Field(
        default=15.0,
        validation_alias="REDIS_SOCKET_TIMEOUT_SECONDS",
        gt=1.0,
    )

    mysql_host: str = Field(default="mysql", validation_alias="MYSQL_HOST")
    mysql_port: int = Field(default=3306, validation_alias="MYSQL_PORT", ge=1, le=65535)
    mysql_database: str = Field(default="chemextract", validation_alias="MYSQL_DATABASE")
    mysql_user: str = Field(default="chemextract", validation_alias="MYSQL_USER")
    mysql_password: SecretStr | None = Field(default=None, validation_alias="MYSQL_PASSWORD")
    mysql_root_password: SecretStr | None = Field(
        default=None,
        validation_alias="MYSQL_ROOT_PASSWORD",
    )
