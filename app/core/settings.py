from functools import lru_cache
from ipaddress import ip_address
from typing import List
from urllib.parse import urlsplit

from pydantic import SecretStr, Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    dana_environment: str = ""
    dana_qris_enabled: bool = False
    dana_private_key: SecretStr = SecretStr("")
    dana_merchant_id: str = ""
    dana_store_id: str = ""
    dana_channel_id: str = ""
    dana_partner_id: str = ""
    dana_fee_flat: int = Field(0, ge=0, le=1000000)
    dana_fee_bps: int | None = Field(None, ge=0, le=9999)
    dana_minimum: int = Field(1000, ge=1)
    dana_maximum: int = Field(5000000, ge=1)
    app_name: str = "LIXAFA"
    app_env: str = "development"
    app_base_url: str = "http://127.0.0.1:8000"
    secret_key: str = Field(default="change-me-in-production")
    allowed_origins: str = "*"

    database_url: str = ""

    jwt_secret_key: str = Field(default="change-me-in-production")
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 480

    google_client_id: str = ""
    google_login_origin: str = ""
    digiflazz_username: str = ""
    digiflazz_api_key: str = ""
    digiflazz_webhook_secret: str = ""
    digiflazz_base_url: str = "https://api.digiflazz.com/v1"
    # Every outbound Digiflazz operation is opt-in.  These settings are read
    # only from the trusted process environment; provider runtime overrides
    # stored in the database cannot enable them.
    digiflazz_catalog_price_list_enabled: bool = False
    digiflazz_transaction_send_enabled: bool = False
    digiflazz_transaction_status_enabled: bool = False
    digiflazz_reserve_floor: int = Field(default=0, ge=0, le=1_000_000_000)
    digiflazz_balance_watch_enabled: bool = False
    digiflazz_deposit_enabled: bool = False

    admin_panel: bool = False
    admin_totp_required: bool = False
    default_admin_username: str = "admin"
    default_admin_password: str = ""

    tripay_api_key: str = ""
    tripay_private_key: str = ""
    tripay_merchant_code: str = ""
    tripay_base_url: str = ""

    engine_poll_interval_seconds: int = Field(default=15, ge=2, le=3600)
    # Staging and production never accept payments just because credentials exist.
    checkout_enabled: bool = False
    checkout_allowed_ips: str = ""
    support_email: str = ""
    support_telegram: str = "CSFFATOPUP"
    nickname_lookup_url: str = ""

    @field_validator("checkout_allowed_ips")
    @classmethod
    def validate_checkout_ips(cls, value: str) -> str:
        if not value.strip():
            return ""
        return ",".join(str(ip_address(item.strip())) for item in value.split(","))

    def checkout_for(self, address: str) -> bool:
        if not self.accepts_orders:
            return False
        if not self.checkout_allowed_ips:
            return True
        try:
            client = ip_address(address)
            # A shared ingress address cannot identify an individual tester.
            if self.is_production and (not client.is_global or client.is_multicast):
                return False
            return str(client) in self.checkout_allowed_ips.split(",")
        except ValueError:
            return False

    @field_validator("nickname_lookup_url")
    @classmethod
    def validate_lookup(cls, value: str) -> str:
        target = urlsplit(value)
        if value and (target.scheme != "https" or not target.hostname or target.username or target.password):
            raise ValueError("Nickname lookup requires HTTPS without embedded credentials")
        return value

    @field_validator("app_env")
    @classmethod
    def normalize_app_env(cls, value: str) -> str:
        normalized = str(value or "").strip().lower()
        if normalized not in {"development", "test", "staging", "production"}:
            raise ValueError("APP_ENV must be development, test, staging, or production")
        return normalized

    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        return str(value or "").strip()

    @field_validator("secret_key", "jwt_secret_key")
    @classmethod
    def validate_security_values(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("app_env", "development").lower() in {"staging", "production"} and (
            not value or value == "change-me-in-production" or value.startswith("local-development-only")
        ):
            raise ValueError("Staging and production require a non-default secret value")
        return value

    @field_validator("allowed_origins")
    @classmethod
    def validate_allowed_origins(cls, value: str, info: ValidationInfo) -> str:
        origins = [origin.strip() for origin in str(value or "").split(",") if origin.strip()]
        if info.data.get("app_env", "development").lower() in {"staging", "production"} and (not origins or "*" in origins):
            raise ValueError("Staging and production require explicit allowed_origins")
        return value

    @model_validator(mode="after")
    def validate_database_configuration(self) -> "Settings":
        if not self.database_url:
            raise ValueError(
                "DATABASE_URL must be configured explicitly; use an explicit sqlite+aiosqlite URL for local development"
            )
        from app.core import connections
        connections.initialize(self)
        if self.is_production and self.database_url.lower().startswith("sqlite"):
            raise ValueError("Production requires PostgreSQL and cannot use SQLite")
        if self.is_production:
            if not self.database_url.startswith("postgresql+asyncpg://"):
                raise ValueError("Production requires postgresql+asyncpg")
            if self.checkout_enabled:
                origin = urlsplit(self.app_base_url)
                if (
                    origin.scheme != "https" or not origin.hostname or origin.username or origin.password
                    or origin.path not in ("", "/") or origin.query or origin.fragment
                    or self.app_base_url.rstrip("/") not in self.parsed_allowed_origins
                ):
                    raise ValueError("Live checkout requires a trusted HTTPS APP_BASE_URL in ALLOWED_ORIGINS")
                if (min(len(self.jwt_secret_key.strip()), len(self.secret_key.strip())) < 32
                        or self.secret_key == self.jwt_secret_key or self.jwt_algorithm != "HS256"):
                    raise ValueError("Use distinct random secrets of at least 32 characters and JWT_ALGORITHM=HS256")
                if not connections.state["paused"] and not all(str(value).strip() for value in (
                    self.tripay_api_key, self.tripay_private_key, self.tripay_merchant_code,
                    self.digiflazz_username, self.digiflazz_api_key, self.digiflazz_webhook_secret,
                )):
                    raise ValueError("Payment and provider credentials are incomplete")
                if not (self.digiflazz_transaction_send_enabled and self.digiflazz_transaction_status_enabled):
                    raise ValueError("Live checkout requires both Digiflazz send and status")
                if self.resolved_tripay_base_url != "https://tripay.co.id/api" or self.digiflazz_base_url.rstrip("/") != "https://api.digiflazz.com/v1":
                    raise ValueError("Live checkout requires the official production provider endpoints")
                if self.tripay_api_key.upper().startswith("DEV-"):
                    raise ValueError("Sandbox keys cannot enable live checkout")
        return self

    @property
    def accepts_orders(self) -> bool:
        from app.core import connections
        if connections.state.get("trial"):
            return False
        return (self.checkout_enabled and not connections.state["paused"]) or self.app_env in {"development", "test"}

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def allows_automatic_schema_bootstrap(self) -> bool:
        """Only disposable local environments may bootstrap schema/data implicitly."""

        return self.app_env.lower() in {"development", "test"}

    @property
    def parsed_allowed_origins(self) -> List[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]

    @property
    def resolved_tripay_base_url(self) -> str:
        if self.tripay_base_url.strip():
            return self.tripay_base_url.rstrip("/")

        if self.is_production:
            return "https://tripay.co.id/api"

        return "https://tripay.co.id/api-sandbox"


@lru_cache()
def get_settings() -> Settings:
    # Test fixtures supply isolated values. Never fall back to a developer's real provider keys.
    import os
    if os.environ.get("APP_ENV") == "test":
        return Settings(_env_file=None)
    return Settings()


settings = get_settings()
