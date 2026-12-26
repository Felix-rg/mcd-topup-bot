"""Run with python tests/finance_scenario.py. Always uses disposable SQLite."""

import asyncio
import json
import os
import sys
import tempfile
from datetime import UTC
from pathlib import Path

import httpx
from fastapi import HTTPException
from sqlalchemy import text


async def scenario():
    from app import app
    from app import database as db
    from app.core.auto_schema import install_auto_schema
    from app.core.database import get_engine
    from app.services import finance as f
    from app.services.tripay_service import parse_tripay_fee

    await db.init_db()
    await install_auto_schema(get_engine())
    base = "/admin/api/finance/"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as c:
        assert (await c.get(base + "overview")).status_code == 401
        login = await c.post(
            "/admin/login", json={"username": "owner", "password": "local-test-owner"}
        )
        h = {"token": login.json()["token"]}

        async def get():
            r = await c.get(base + "overview", headers=h)
            assert r.status_code == 200, r.text
            return r.json()

        d = await get()
        assert d["revision"] == 0 and not d["policy"]["guard"]
        p = d["policy"]
        p.update(
            guard=True,
            budget=1000,
            expenses=[
                {"name": "VPS", "period": "month", "amount": 130000},
                {"name": "Domain", "period": "year", "amount": 240000},
            ],
        )
        p["rates"][0]["bps"] = 70
        save = {"revision": 0, "policy": p}
        await db.db_execute("UPDATE admin SET role='catalog' WHERE username='owner'")
        assert (await c.post(base + "policy", headers=h, json=save)).status_code == 403
        await db.db_execute("UPDATE admin SET role='owner' WHERE username='owner'")
        assert (await c.post(base + "policy", headers=h, json=save)).status_code == 200
        assert (await c.post(base + "policy", headers=h, json=save)).status_code == 409
        assert (
            await c.post(
                base + "policy",
                headers=h,
                json={"revision": 1, "policy": {"allocation": [20]}},
            )
        ).status_code == 422
        assert (
            await c.get(base + "overview?period=2026-13", headers=h)
        ).status_code == 422
        assert (await get())["overhead"] == 150
        config = f.Policy(**p)
        assert sum(f.split_cash(config, 1234)) == 1234
        assert f.recommend(config, 150, "abc", "Pulsa", 9850)["price"] == 10900
        config.categories["Pulsa"] = f.Rule(target=2000)
        config.products["abc"] = f.Rule(mode="manual", manual=9900)
        assert not f.recommend(config, 150, "abc", "Pulsa", 9850)["safe"]
        assert f.recommend(config, 150, "def", "Pulsa", 9850)["profit"] >= 2000
        quote = parse_tripay_fee(
            {"fee_customer": 100, "fee_merchant": 76}, amount=10900
        )
        assert quote.merchant_known and quote.merchant_fee == 76

        async def order(oid, price=10900, disc=0):
            async with db.db_transaction() as conn:
                await conn.execute(
                    text("""INSERT INTO topup(id,nominal,price,product_cost,amount,payment_method,
                    payment_status,topup_status,payment_fee,tripay_payload,provider_price,promo_discount_amount)
                    VALUES(:id,'abc',:price,9850,:total,'QRIS','PAID','SUCCESS',100,:raw,9850,:disc)"""),
                    {
                        "id": oid,
                        "price": price,
                        "total": price + 100,
                        "raw": json.dumps({"fee_merchant": 76}),
                        "disc": disc,
                    },
                )
                await f.capture(
                    conn, oid, "abc", "Pulsa", 9850, price, disc, "QRIS", 76, False
                )

        for oid, price, disc in [("loss", 9900, 1000), ("free", 0, 10900)]:
            try:
                await order(oid, price, disc)
                raise AssertionError("guard bypassed")
            except HTTPException as e:
                assert e.status_code == 409
        await order("good")
        assert await db.db_query("SELECT id FROM topup") == [("good",)]
        d = await get()
        assert d["totals"]["profit"] == 974 - 150000 and d["totals"]["pending"] == 10824
        assert d["ledger"][0]["contribution"] == 974
        old = await c.get("/admin/api/reports/finance", headers=h)
        assert old.json()["summary"]["realized_profit"] == 974, old.text
        s = {"order_id": "good", "bank_ref": "BANK-001", "received": 10824, "fee": 76}
        assert (
            await c.post(base + "settle", headers=h, json=dict(s, fee=75))
        ).status_code == 409
        assert (await c.post(base + "settle", headers=h, json=s)).status_code == 200
        assert (await c.post(base + "settle", headers=h, json=s)).status_code == 409
        d = await get()
        assert d["totals"]["pending"] == 0 and d["totals"]["received"] == 10824
        await order("promo", 10900, 1000)
        try:
            await order("over", 10900, 1)
            raise AssertionError("budget bypassed")
        except HTTPException as e:
            assert e.status_code == 409
        await db.db_execute(
            "UPDATE topup SET payment_status='REFUNDED',refund_status='REFUNDED' WHERE id='good'"
        )
        d = await get()
        assert d["totals"]["sales"] == 10900 and d["totals"]["refunds"] == 10900
        assert d["totals"]["profit"] == 10900 - 9850 * 2 - 152 - 150000
        old = (await c.get("/admin/api/reports/finance", headers=h)).json()["summary"]
        assert old["revenue"] == d["totals"]["sales"]
        assert old["realized_profit"] == d["totals"]["profit"] + d["totals"]["fixed"]
        from datetime import datetime
        from io import BytesIO
        from unittest.mock import patch

        from auto_catalog_scenario import row
        from openpyxl import load_workbook

        from app import engine
        from app.routes import topup_routes as routes
        from app.services import catalog_rules
        from app.services import dana_qris as dana

        result = await c.get(base + "export?period=" + d["period"], headers=h)
        assert load_workbook(BytesIO(result.content))["Pesanan"].max_row == 3
        feed = [row("DEMO", 9850)]
        _, choices, _ = catalog_rules.plan(
            feed,
            catalog_rules.Policy(),
            datetime.now(UTC),
            pricing=(f.Policy(**p), 150),
        )
        assert next(iter(choices.values()))["price"] == 10900
        assert not dana.enabled()
        await db.db_execute("""INSERT INTO products(sku,name,provider,category,cost_price,price,active,unlimited_stock)
                                VALUES('f_test','Pulsa 10.000','Telkomsel','Pulsa',9850,10900,1,1)""")
        payload = {
            "nominal": "f_test",
            "phone": "081230000010",
            "target_id": "081230000011",
            "method": "QRIS",
            "confirmed_total": 10900,
        }
        assert not dana.enabled()
        qr = "0002010102125303360540510900"
        with (
            patch.object(dana, "enabled", return_value=True),
            patch.object(dana, "fee", return_value=77),
            patch.object(routes, "_tripay_fees", return_value=(0, "tripay", 827)),
            patch.object(routes, "create_invoice") as tripay,
            patch.object(dana, "request") as mock,
        ):
            mock.return_value = {
                "responseCode": "2004700",
                "qrContent": qr,
                "referenceNo": "dana-1",
            }
            r = await c.post(
                "/topup", json=payload, headers={"Idempotency-Key": "dana-001"}
            )
            assert r.status_code == 200, r.text
            assert r.json()["qr_url"].startswith("data:image/png;base64,")
            oid = r.json()["id"]
            assert (
                await c.post(
                    "/topup", json=payload, headers={"Idempotency-Key": "dana-001"}
                )
            ).status_code == 409
            tripay.assert_not_called()
            mock.assert_awaited_once()
            status = {
                "responseCode": "2005500",
                "serviceCode": "47",
                "originalPartnerReferenceNo": oid,
                "originalReferenceNo": "dana-1",
                "latestTransactionStatus": "00",
                "transAmount": {"currency": "IDR", "value": "10900.00"},
            }
            mock.return_value = dict(status, originalPartnerReferenceNo="wrong")
            assert await dana.query(oid, "dana-1", 10900) == {}
            mock.return_value = status
            assert await dana.query(oid, "dana-1", 123) == {}
            await engine.reconcile_payment_engine()
            assert await db.db_query(
                "SELECT payment_status FROM topup WHERE id=:id", {"id": oid}
            ) == [("PAID",)]
            mock.side_effect = TimeoutError()
            r = await c.post(
                "/topup", json=payload, headers={"Idempotency-Key": "dana-002"}
            )
            assert r.status_code in (202, 503), r.text
            tripay.assert_not_called()
            assert await db.db_query(
                "SELECT count(*) FROM topup WHERE payment_creation_outcome='SENT_UNKNOWN'"
            ) == [(1,)]
        # Price and costs stay locked even if the current product changes.
        await db.db_execute(
            "UPDATE topup SET topup_status='SUCCESS' WHERE id=:id", {"id": oid}
        )
        await db.db_execute("UPDATE products SET cost_price=20000 WHERE sku='f_test'")
        d = await get()
        original = next(item for item in d["ledger"] if item["id"] == oid)
        assert (original["cost"], original["fee"], original["gateway"]) == (
            9850,
            77,
            "DANA",
        )
        assert (
            await c.post(
                base + "policy",
                headers=h,
                json={"revision": 1, "policy": {"guard": True, "publish": True}},
            )
        ).status_code == 422
        p.update(publish=True, subsidy=True, budget=5000)
        assert (
            await c.post(base + "policy", headers=h, json={"revision": 1, "policy": p})
        ).status_code == 200
        await order("approved", 9900, 1000)
        assert (await get())["revision"] == 2
        print("Finance scenario passed")
    await get_engine().dispose()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            APP_ENV="test",
            DATABASE_URL="sqlite+aiosqlite:///" + tmp + "/finance.sqlite",
            DEFAULT_ADMIN_USERNAME="owner",
            DEFAULT_ADMIN_PASSWORD="local-test-owner",
            DIGIFLAZZ_TRANSACTION_SEND_ENABLED="false",
            DANA_QRIS_ENABLED="false",
            TRIPAY_BASE_URL="http://127.0.0.1:9",
        )
        asyncio.run(scenario())
