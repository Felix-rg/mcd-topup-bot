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

        from app.services.provider_profiles import public_profiles
        await call(action="create_profile", revision=2, name="Duitku", kind="payment",
                   adapter="custom", fields={"key":"sensitive-value"}, url="https://example.invalid")
        saved = public_profiles(vault.state)[0]
        assert "sensitive-value" not in str(saved)
        with pytest.raises(HTTPException, match="konektor"):
            await call(action="use_profile", id=saved["id"], revision=3)
        await call(action="edit_profile", revision=3, id=saved["id"], name="Duitku 2",
                   kind="payment", adapter="custom", fields={"key":""})
        assert vault.load(secret)["profiles"][saved["id"]]["fields"]["key"] == "sensitive-value"
        await call(action="delete_profile", revision=4, id=saved["id"])
        assert not public_profiles(vault.state)
        await call(action="create_profile", revision=5, name="Tripay A", kind="payment", adapter="tripay")
        key = public_profiles(vault.state)[0]["id"]
        await call(action="use_profile", revision=6, id=key)
        assert cfg.tripay_api_key == "example-only-credential"
        assert public_profiles(vault.state)[0]["active"]
        with pytest.raises(HTTPException, match="Lepas"):
            await call(action="delete_profile", revision=7, id=key)
        await call(action="detach_profile", revision=7, id=key)
        assert not cfg.tripay_api_key
        await call(action="delete_profile", revision=8, id=key)
        assert not public_profiles(vault.state)
        with pytest.raises(HTTPException, match="HTTPS"):
            await call(action="create_profile", revision=9, name="Supplier", kind="supplier",
                       adapter="custom", url="https://host.invalid/?secret=test")

    asyncio.run(scenario())
