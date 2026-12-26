from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest

from app.main import app
from app.routes import trial
from app.services import connections
from app.core.settings import settings


@pytest.fixture
def session(monkeypatch, tmp_path):
    from app.main import rate_limit_middleware

    monkeypatch.setitem(
        rate_limit_middleware.__globals__, "_rate_limit_buckets", trial.OrderedDict()
    )
    state = dict(accounts={}, revision=0, paused=False, trial="epoch")
    monkeypatch.setattr(trial.vault, "state", state)
    monkeypatch.setattr(trial.vault, "FILE", tmp_path / "vault")
    monkeypatch.setattr(
        trial.shop, "get_public_products", AsyncMock(return_value={"products": []})
    )
    monkeypatch.setattr(
        trial.shop, "get_public_site_settings", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        trial.gateway,
        "run",
        AsyncMock(side_effect=AssertionError("Unexpected gateway call")),
    )
    monkeypatch.setattr(trial, "grant", {})
    monkeypatch.setattr(trial, "orders", trial.OrderedDict())
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=settings.app_base_url
    )


HEAD = {"Idempotency-Key": "trial-unique-nonce"}
BODY = {"method": "DEMOQR", "nominal": "demo-ff", "confirmed_total": 10500}


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["paid", "failed", "expired", "cancel"])
async def test_isolated_store(session, result):
    async with session as c:
        assert (await c.get("/")).headers["location"] == "/uji"
        assert (await c.get("/uji/api/site-settings")).json()["checkout_enabled"]
        assert (await c.get("/uji/api/products")).json()["products"]
        assert (await c.post("/topup", json=BODY, headers=HEAD)).status_code == 503
        assert (
            await c.post("/api/customer/wallet/open-payment", json={})
        ).status_code == 503
        assert (
            await c.post("/uji/topup", json=dict(BODY, confirmed_total=1), headers=HEAD)
        ).status_code == 409
        promo = await c.post(
            "/uji/api/promos/quote", json=dict(BODY, promo_code="COBA")
        )
        assert promo.json()["total"] == 9500
        r = await c.post("/uji/topup", json=BODY, headers=HEAD)
        assert r.json()["simulated"]
        assert (await c.post("/uji/topup", json=BODY, headers=HEAD)).json() == r.json()
        path = "/uji/topup/" + r.json()["id"]
        v = (await c.post(path + "/" + result)).json()
        assert v["stage"] == ("processing" if result == "paid" else "failed")
        assert (await c.post(path + "/paid")).status_code == 409
        if result == "paid":
            trial.orders[v["id"]]["paid_at"] -= 6
            final = (await c.get(path)).json()
            assert final["stage"] == "success" and final["status"] == "SUCCESS"
            assert final["amount"] == 10500 and all(
                step["done"] for step in final["timeline"]
            )
        trial.vault.state["trial"] = ""
        assert (await c.post("/uji/topup", json=BODY, headers=HEAD)).status_code == 409
        assert (await c.get(path)).status_code == 409
        trial.gateway.run.assert_not_called()


@pytest.mark.asyncio
async def test_owner_activation_and_gateway(session, monkeypatch):
    monkeypatch.setattr(connections.vault, "status", lambda _: dict(enabled=True))
    monkeypatch.setattr(connections, "db_query", AsyncMock(return_value=[("hash",)]))
    monkeypatch.setattr(connections, "verify_password", lambda p, _: p == "test")

    @asynccontextmanager
    async def tx():
        yield AsyncMock()

    monkeypatch.setattr(connections, "db_transaction", tx)
    monkeypatch.setattr(settings, "checkout_enabled", True)
    trial.vault.state.update(trial="", sandbox={"tripay": {"channels": ["QRIS"]}})
    args = dict(action="trial_on", password="test", revision=0)
    req = httpx.Request(
        "POST", settings.app_base_url, headers={"origin": settings.app_base_url}
    )
    from types import SimpleNamespace
    import json

    request = SimpleNamespace(
        headers=req.headers, body=AsyncMock(return_value=json.dumps(args).encode())
    )
    with pytest.raises(trial.HTTPException):
        await connections.manage(request, dict(role="staff", id=1))
    response = await connections.manage(request, dict(role="owner", id=1))
    assert trial.vault.state["paused"] and trial.vault.state["trial"]
    async with session as c:
        data = dict(BODY, method="TRIPAY_QRIS", confirmed_total=10000)
        assert (await c.post("/uji/topup", json=data, headers=HEAD)).status_code == 409
        trial.gateway.run.assert_not_called()
        c.headers["Cookie"] = response.headers["set-cookie"].split(";")[0]
        c.headers["Origin"] = settings.app_base_url
        box = trial.vault.state["sandbox"]["tripay"]
        box["fields"] = {"tripay_api_key": "DEV-example"}
        icon = "https://tripay.co.id/qris.png"
        fetch = AsyncMock(return_value=[dict(active=True, code="QRIS", icon_url=icon)])
        monkeypatch.setattr(trial.gateway, "tripay", fetch)
        for _ in range(2):
            channels = (await c.get("/uji/api/payment/channels")).json()["channels"]
            assert (
                next(i for i in channels if i["code"] == "TRIPAY_QRIS")["icon_url"]
                == icon
            )
            assert "DEV-example" not in str(channels)
        fetch.assert_awaited_once()
        monkeypatch.setattr(
            trial.gateway,
            "run",
            AsyncMock(
                return_value={
                    "qr": "https://tripay.co.id/qr.png",
                    "sandbox": {
                        "invoice": dict(id="SBX1", reference="REF", total=10000)
                    },
                }
            ),
        )
        row = (await c.post("/uji/topup", json=data, headers=HEAD)).json()
        assert row["qr_url"] == "https://tripay.co.id/qr.png"
        assert not row["simulated"] and row["reference"] == "REF"
        path = "/uji/topup/" + row["id"]
        assert (await c.post(path + "/paid")).status_code == 409
        trial.vault.state["sandbox"]["tripay"]["invoice"] = dict(
            id="SBX1", status="PAID"
        )
        assert (await c.get(path)).json()["stage"] == "processing"
        request.body.return_value = json.dumps(
            dict(args, action="trial_off", revision=1)
        ).encode()
        await connections.manage(request, dict(role="owner", id=1))
        assert trial.vault.state["paused"] and not trial.vault.state["trial"]
