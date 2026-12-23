import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import InvalidToken
from fastapi import HTTPException

from app.core import connections as vault
from app.services import connections as service


def test_vault_cycle(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "FILE", tmp_path / "accounts.bin")
    monkeypatch.setattr(vault, "state", {"revision": 0, "accounts": {}, "paused": False})
    monkeypatch.setenv("LIXAFA_CONNECTIONS", "1")
    secret = "test-only-vault-secret-" * 3
    cfg = SimpleNamespace(is_production=True, checkout_enabled=False, accepts_orders=False,
                          secret_key=secret, jwt_secret_key="different", app_base_url="https://example.invalid",
                          resolved_tripay_base_url="https://tripay.co.id/api")
    monkeypatch.setattr(service, "settings", cfg)
    monkeypatch.setattr(service, "db_query", AsyncMock(return_value=[("hash",)]))
    monkeypatch.setattr(service, "verify_password", lambda value, _: value == "owner-demo")
    provider = AsyncMock()
    provider.get.return_value = SimpleNamespace(is_success=True, json=lambda: {"success":True})
    client = AsyncMock()
    client.__aenter__.return_value = provider
    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **kw: client)
    conn = AsyncMock()
    conn.scalar.return_value = None

    @asynccontextmanager
    async def transaction():
        yield conn

    monkeypatch.setattr(service, "db_transaction", transaction)
    data = dict(password="owner-demo", action="save", provider="tripay", revision=0,
                fields={k:"example-only-credential" for k in vault.FIELDS["tripay"]})
    req = SimpleNamespace(headers={"origin":cfg.app_base_url}, body=AsyncMock())
    admin = dict(role="owner", id=1)

    async def call(**changes):
        req.body.return_value = json.dumps(dict(data, **changes)).encode()
        return await service.manage(req, admin)

    async def scenario():
        admin["role"] = "staff"
        with pytest.raises(HTTPException, match="owner"):
            await call()
        admin["role"] = "owner"
        with pytest.raises(HTTPException, match="Password"):
            await call(password="wrong")
        await call(action="test")
        assert not vault.FILE.exists()
        conn.scalar.return_value = 1
        with pytest.raises(HTTPException, match="pesanan"):
            await call()
        conn.scalar.return_value = None
        result = await call()
        assert "example-only" not in str(result) + str(vault.status(cfg))
        assert b"example-only" not in vault.FILE.read_bytes()
        with pytest.raises(InvalidToken):
            vault.load("wrong-key" * 6)
        cfg.tripay_api_key = "old"
        vault.initialize(cfg)
        assert cfg.tripay_api_key == "example-only-credential"
        with pytest.raises(HTTPException, match="berubah"):
            await call()
        await call(action="remove", revision=1)
        cfg.tripay_api_key = "server-default"
        vault.initialize(cfg)
        assert not cfg.tripay_api_key
        assert vault.status(cfg)["sources"]["tripay"] == "off"

    asyncio.run(scenario())
