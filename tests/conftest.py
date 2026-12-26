"""Isolate tests from live application settings before any app import."""
import os
import tempfile
from pathlib import Path

_scratch = tempfile.TemporaryDirectory(prefix="lixafa-tests-")
for key in list(os.environ):
    if key.startswith(("TRIPAY_", "DIGIFLAZZ_", "DEFAULT_ADMIN_")):
        os.environ.pop(key)
os.environ.update(
    APP_ENV="test",
    DATABASE_URL=f"sqlite+aiosqlite:///{Path(_scratch.name).as_posix()}/local.db",
    SECRET_KEY="local-tests-only-order-access-secret",
    JWT_SECRET_KEY="local-tests-only-authentication-secret",
    ALLOWED_ORIGINS="https://store.example.invalid",
    APP_BASE_URL="https://store.example.invalid",
)
