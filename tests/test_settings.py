import pytest
from pydantic import ValidationError

from app.core.settings import Settings


SQLITE_URL = "sqlite+aiosqlite:///./lixafa-test.db"
POSTGRES_URL = "postgresql+asyncpg://lixafa:password@db.internal/lixafa"


def test_production_requires_real_security_values() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            secret_key="change-me-in-production",
            jwt_secret_key="change-me-in-production",
            default_admin_password="",
            database_url=POSTGRES_URL,
        )


def test_production_rejects_wildcard_allowed_origins() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            secret_key="prod-secret-key",
            jwt_secret_key="prod-jwt-secret",
            allowed_origins="*",
            database_url=POSTGRES_URL,
        )


def test_staging_requires_real_security_values() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="staging",
            secret_key="change-me-in-production",
            jwt_secret_key="change-me-in-production",
            allowed_origins="https://staging.lixafa.example",
            database_url=POSTGRES_URL,
        )


def test_staging_rejects_wildcard_allowed_origins() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="staging",
            secret_key="staging-secret-key",
            jwt_secret_key="staging-jwt-secret",
            allowed_origins="*",
            database_url=POSTGRES_URL,
        )


def test_production_accepts_explicit_allowed_origins() -> None:
    settings = Settings(
        app_env="production",
        secret_key="prod-secret-key",
        jwt_secret_key="prod-jwt-secret",
        allowed_origins="https://lixafa.example, https://admin.lixafa.example",
        database_url=POSTGRES_URL,
    )

    assert settings.parsed_allowed_origins == ["https://lixafa.example", "https://admin.lixafa.example"]


def test_development_accepts_explicit_sqlite() -> None:
    settings = Settings(_env_file=None, app_env="development", database_url=SQLITE_URL)

    assert settings.database_url == SQLITE_URL


def test_development_accepts_explicit_postgresql() -> None:
    settings = Settings(_env_file=None, app_env="development", database_url=POSTGRES_URL)

    assert settings.database_url == POSTGRES_URL


def test_staging_digiflazz_capabilities_default_to_fail_closed() -> None:
    settings = Settings(
        _env_file=None,
        app_env="staging",
        database_url=POSTGRES_URL,
        secret_key="staging-secret-key",
        jwt_secret_key="staging-jwt-secret",
        allowed_origins="https://staging.lixafa.example",
    )

    assert settings.digiflazz_catalog_price_list_enabled is False
    assert settings.digiflazz_transaction_send_enabled is False
    assert settings.digiflazz_transaction_status_enabled is False
    assert settings.digiflazz_balance_watch_enabled is False
    assert settings.digiflazz_deposit_enabled is False


def test_production_can_explicitly_enable_reviewed_digiflazz_capabilities() -> None:
    settings = Settings(
        _env_file=None,
        app_env="production",
        database_url=POSTGRES_URL,
        secret_key="prod-secret-key",
        jwt_secret_key="prod-jwt-secret",
        allowed_origins="https://lixafa.example",
        digiflazz_transaction_send_enabled=True,
        digiflazz_transaction_status_enabled=True,
    )

    assert settings.digiflazz_transaction_send_enabled is True
    assert settings.digiflazz_transaction_status_enabled is True
    assert settings.digiflazz_catalog_price_list_enabled is False


@pytest.mark.parametrize(
    ("app_env", "expected"),
    [
        ("development", True),
        ("test", True),
        ("staging", False),
        ("production", False),
    ],
)
def test_automatic_schema_bootstrap_is_limited_to_disposable_environments(
    app_env: str,
    expected: bool,
) -> None:
    settings = Settings(
        _env_file=None,
        app_env=app_env,
        database_url=POSTGRES_URL if app_env in {"staging", "production"} else SQLITE_URL,
        secret_key="non-default-secret",
        jwt_secret_key="non-default-jwt-secret",
        allowed_origins="https://staging.lixafa.example",
    )

    assert settings.allows_automatic_schema_bootstrap is expected


def test_production_without_database_url_is_rejected() -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="prod-secret-key",
            jwt_secret_key="prod-jwt-secret",
            allowed_origins="https://lixafa.example",
            database_url="",
        )


def test_production_cannot_fallback_to_sqlite() -> None:
    with pytest.raises(ValidationError, match="cannot use SQLite"):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="prod-secret-key",
            jwt_secret_key="prod-jwt-secret",
            allowed_origins="https://lixafa.example",
            database_url=SQLITE_URL,
        )


def test_explicit_env_file_is_loaded(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "APP_ENV=development\nDATABASE_URL=sqlite+aiosqlite:///./from-env.db\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)

    assert settings.app_env == "development"
    assert settings.database_url == "sqlite+aiosqlite:///./from-env.db"


def test_vps_checkout_fails_closed_until_provider_setup():
    production = dict(
        _env_file=None, app_env="production", app_base_url="https://shop.example",
        allowed_origins="https://shop.example", database_url=POSTGRES_URL,
        secret_key="unit-test-first-only".ljust(40, "a"),
        jwt_secret_key="unit-test-second-only".ljust(40, "b"),
    )
    assert not Settings(**production).accepts_orders
    with pytest.raises(ValidationError):
        Settings(**production, checkout_enabled=True)
    production.update(
        checkout_enabled=True, digiflazz_username="unit-test", digiflazz_api_key="fixture",
        digiflazz_webhook_secret="fixture", tripay_merchant_code="mock",
        tripay_private_key="fixture", tripay_api_key="mock",
        digiflazz_transaction_send_enabled=True, digiflazz_transaction_status_enabled=True,
        tripay_base_url="https://tripay.co.id/api", digiflazz_base_url="https://api.digiflazz.com/v1",
        support_email="test@shop.example",
    )
    assert Settings(**production).accepts_orders
    pilot = Settings(**production, checkout_allowed_ips="10.10.0.1,8.8.8.8")
    assert not pilot.checkout_for("10.10.0.1")
    assert pilot.checkout_for("8.8.8.8")
    assert not pilot.checkout_for("8.8.4.4")
    for changes in (
        {"tripay_api_key": "DEV-fixture"}, {"digiflazz_transaction_status_enabled": False},
        {"app_base_url": "http://shop.example"}, {"tripay_base_url": "https://tripay.co.id/api-sandbox"},
        {"secret_key": production["jwt_secret_key"]}, {"digiflazz_webhook_secret": ""},
    ):
        with pytest.raises(ValidationError):
            Settings(**{**production, **changes})


def test_limited_checkout_compares_exact_client_ip_and_defaults_closed():
    test = dict(_env_file=None, app_env="staging", database_url=POSTGRES_URL,
                allowed_origins="https://shop.example", secret_key="one", jwt_secret_key="two",
                checkout_allowed_ips="192.0.2.1, 2001:db8::1")
    assert not Settings(**test).checkout_for("192.0.2.1")
    restricted = Settings(**test, checkout_enabled=True)
    assert restricted.checkout_for("192.0.2.1")
    assert restricted.checkout_for("2001:db8:0::1")
    assert not restricted.checkout_for("192.0.2.10")
    assert not restricted.checkout_for("unknown")
    with pytest.raises(ValidationError):
        Settings(**{**test, "checkout_allowed_ips": "invalid"})
