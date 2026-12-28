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
        monkeypatch.setattr(trial.gateway, "customer_fee", AsyncMock(return_value=0))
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


@pytest.mark.asyncio
async def test_briva_dynamic_fee_and_code(session, monkeypatch):
    from app.services.payment_sandbox import perform

    monkeypatch.setattr(trial.gateway, "run", perform)
    monkeypatch.setattr(trial, "owner", lambda req: True)
    trial.vault.state["sandbox"] = {
        "tripay": dict(
            channels=["QRIS"],
            fields=dict(
                tripay_api_key="DEV-test",
                tripay_private_key="secret",
                tripay_merchant_code="T123",
            ),
        )
    }
    fee = [4250]
    invoices = []

    async def send(method, url, **kw):
        assert url.startswith(trial.gateway.TRIPAY + "/")
        if url.endswith("payment-channel"):
            data = [
                dict(
                    code="BRIVA",
                    active=True,
                    minimum_amount=10000,
                    maximum_amount=500000,
                ),
                dict(code="OFF", active=False),
            ]
        elif url.endswith("fee-calculator"):
            assert kw["params"] == dict(code="BRIVA", amount=10000)
            data = [
                dict(code="QRIS", total_fee=dict(customer=0, merchant=500)),
                dict(code="BRIVA", total_fee=dict(customer=fee[0], merchant=0)),
            ]
        else:
            assert url.endswith("/transaction/create")
            p = kw["json"]
            invoices.append(p)
            assert p["amount"] == p["order_items"][0]["price"] == 10000
            data = dict(
                reference="REF",
                merchant_ref=p["merchant_ref"],
                amount=14250,
                pay_code="000123",
                instructions=[{"title": "BRIVA", "steps": ["test"]}],
            )
        return dict(success=True, data=data)

    monkeypatch.setattr(trial.gateway, "send", send)
    async with session as c:
        c.headers["Origin"] = settings.app_base_url
        methods = (await c.get("/uji/api/payment/channels")).json()["channels"]
        assert [m["code"] for m in methods if m["provider_test"]] == ["TRIPAY_BRIVA"]
        assert methods[-1]["minimum_amount"] == 10000
        data = dict(BODY, method="TRIPAY_BRIVA", confirmed_total=14250)
        assert (
            await c.post("/uji/api/promos/quote", json=dict(data, promo_code="COBA"))
        ).status_code == 400
        q = (await c.post("/uji/api/promos/quote", json=data)).json()
        assert q["total"] == 14250 and q["payment_fee"] == 4250
        fee[0] = None
        assert (await c.post("/uji/api/promos/quote", json=data)).status_code == 409
        fee[0] = 4500
        assert (await c.post("/uji/topup", json=data, headers=HEAD)).status_code == 409
        assert not invoices
        fee[0] = 4250
        result = (await c.post("/uji/topup", json=data, headers=HEAD)).json()
        assert (
            result["pay_code"] == "000123"
            and result["payment_instructions"][0]["title"] == "BRIVA"
        )
        assert (await c.get("/uji/topup/" + result["id"])).json()[
            "pay_code"
        ] == "000123"
        assert len(invoices) == 1


@pytest.mark.asyncio
async def test_preview_all_sandbox_methods_in_one_call(session, monkeypatch):
    trial.vault.state["sandbox"] = {
        "tripay": dict(
            channels=["BRIVA", "QRIS2", "BNIVA", "MISSING"],
            fields={"tripay_api_key": "DEV-demo"},
        )
    }
    send = AsyncMock(
        return_value={
            "success": True,
            "data": [
                dict(code="BRIVA", total_fee=dict(customer=4250, merchant=0)),
                dict(code="QRIS2", total_fee=dict(customer=820, merchant=10)),
                dict(code="BNIVA", total_fee=dict(customer=0, merchant=4250)),
                dict(code="MISSING", total_fee=dict(merchant=2000)),
            ],
        }
    )
    monkeypatch.setattr(trial.gateway, "send", send)
    async with session as c:
        url = "/uji/api/payment/fees?amount=10000"
        public = (await c.get(url)).json()["fees"]
        assert public["DEMOVA"] == 500 and "TRIPAY_BRIVA" not in public
        send.assert_not_called()
        monkeypatch.setattr(trial, "owner", lambda r: True)
        fees = (await c.get(url)).json()["fees"]
        send.assert_awaited_once()
        assert send.call_args.kwargs["params"] == {"amount": 10000}
        assert fees["TRIPAY_BRIVA"] == 4250 and fees["TRIPAY_QRIS2"] == 820
        assert fees["TRIPAY_BNIVA"] == 0 and "TRIPAY_MISSING" not in fees
        assert (await c.get("/api/payment/fees?amount=10000")).status_code == 409
        trial.gateway.run.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["pln", "voucher"])
async def test_delivery_only_after_simulated_success(session, monkeypatch, kind):
    item = dict(name="Produk Uji", sku="demo-code", price=10000, delivery=kind)
    monkeypatch.setattr(trial.shop, "get_public_products", AsyncMock(return_value={"products":[item]}))
    async with session as client:
        created = (await client.post("/uji/topup", json=dict(BODY, nominal=item["sku"]), headers=HEAD)).json()
        assert not created.get("sn")
        path = "/uji/topup/" + created["id"]
        assert not (await client.post(path + "/paid")).json().get("sn")
        trial.orders[created["id"]]["paid_at"] -= 6
        assert (await client.get(path)).json()["sn"] == "SIMULASI-" + kind.upper() + "-1234"
