"""Centralized application settings loaded from environment variables."""

from functools import lru_cache
from urllib.parse import quote_plus

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings validated with Pydantic v2."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "NetPulse-Provisioner API"
    app_version: str = "1.0.0"
    log_level: str = "INFO"

    # PostgreSQL (app-db)
    database_url: str | None = None
    postgres_host: str = "app-db"
    postgres_port: int = 5432
    postgres_db: str = "netpulse"
    postgres_user: str = "netpulse"
    postgres_password: str = ""

    # NetBox v4.1
    netbox_url: str = "http://netbox:8080"
    netbox_api_token: str = Field(
        default="",
        validation_alias=AliasChoices("NETBOX_API_TOKEN", "NETBOX_TOKEN"),
    )
    netbox_vlan_group_slug: str = "netpulse-vlans"
    netbox_parent_prefix: str = "10.50.0.0/16"
    netbox_timeout_seconds: float = 15.0

    # Security (PyJWT + RBAC + initial seed accounts)
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    seed_developer_username: str = "dev_alice"
    seed_developer_password: str = ""
    seed_admin_username: str = "sre_bob"
    seed_admin_password: str = ""
    default_max_active_vlans: int = 5
    approval_required_environments: str = ""

    # Ansible / target-edge-node (used in Hito 3)
    target_node_host: str = "target-edge-node"
    target_node_user: str = "netops"
    ansible_ssh_key_path: str = "/app/ansible/ssh/id_ed25519"
    ansible_timeout_seconds: int = 120

    @property
    def effective_database_url(self) -> str:
        """Return explicit DATABASE_URL or build an asyncpg PostgreSQL DSN."""
        if self.database_url:
            return self.database_url
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password)
        return (
            f"postgresql+asyncpg://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def approval_required_environments_set(self) -> set[str]:
        """Return normalized environment names that require sre_admin approval."""
        return {
            item.strip().lower()
            for item in self.approval_required_environments.split(",")
            if item.strip()
        }


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
