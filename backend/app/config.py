from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_ignore_empty=True, extra="ignore", hide_input_in_errors=True
    )

    database_url: SecretStr | None = None
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 55432
    postgres_password: SecretStr | None = None
    jwt_secret: SecretStr | None = None
    eval_endpoint_enabled: bool = True
    # Set only behind a proxy that overwrites this header. Clients can forge it otherwise.
    client_ip_header: str = ""
    mcp_allowed_hosts: str = "127.0.0.1:*,localhost:*,[::1]:*,localhost,127.0.0.1"
    mcp_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    llm_provider: str = "openrouter"
    ollama_on_docker_host: bool = False
    mcp_base_url: str = "http://127.0.0.1:8000/mcp"
    llm_model: str = "nvidia/nemotron-3.5-lightning:free"
    llm_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None

    def db_url(self) -> URL:
        if self.database_url:
            url = make_url(self.database_url.get_secret_value())
            if url.get_backend_name() != "postgresql":
                raise ValueError("DATABASE_URL must use PostgreSQL")
            return url.set(drivername="postgresql+psycopg")
        if not self.postgres_password:
            raise ValueError("Set DATABASE_URL or local POSTGRES_PASSWORD")
        return URL.create(
            "postgresql+psycopg", username="twiggy",
            password=self.postgres_password.get_secret_value(), database="twiggy",
            host=self.postgres_host, port=self.postgres_port,
        )
