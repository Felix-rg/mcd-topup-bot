"""Run only in a fresh disposable DB via the PostgreSQL integration fixture."""
import asyncio
import hashlib
import hmac
import json
import os
import time
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy.engine import make_url


async def run():
    assert os.environ["APP_ENV"] == "test"
    assert make_url(os.environ["DATABASE_URL"]).database.startswith("catalog_test_phase1_checkout_")
    from app import app, database as db, engine
    from app.core.database import get_engine
    from app.routes import topup_routes as orders
    from app.services import wallet_service as wallet

    await db.init_db()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        products = (await client.get("/api/products")).json()["products"]
        assert next(product for product in products if product["sku"] == "ml_10k")["stock"] is None
        assert not any("cost_price" in product or "product_cost" in product for product in products)
        data = dict(nominal="ml_10k", phone="081230000001", target_id="5000001", method="QRIS")
        invoice = AsyncMock(return_value={
            "checkout_url": "https://example.invalid/pay", "reference": "PG-REF", "amount": 10500,
            "expired_time": int(time.time()) + 1800, "payment_method": "QRIS",
        })
        with (
            patch.object(orders, "_fee_components", AsyncMock(return_value=(500, "test", 200))),
            patch.object(orders, "create_invoice", invoice),
        ):
            mismatch = await client.post("/topup", json={**data, "confirmed_total": 10000})
            assert mismatch.status_code == 409
            invoice.assert_not_awaited()
            result = await client.post("/topup", json={**data, "confirmed_total": 10500},
                                       headers={"Idempotency-Key": "pg-demo"})
            assert result.status_code == 200, result.text
            assert result.json()["total"] == 10500
            duplicate = await client.post("/topup", json=data, headers={"Idempotency-Key": "pg-demo"})
            assert duplicate.status_code == 409
            invoice.assert_awaited_once()
            assert invoice.await_args.kwargs["amount"] == 10000
        order = result.json()["id"]
        token = result.json()["order_access_token"]
        assert (await client.get(f"/topup/{order}")).status_code in (401, 403, 404)
        response = await client.get(f"/topup/{order}", headers={"X-Order-Access-Token": token})
        assert response.status_code == 200 and response.json()["payment_expired_at"], response.text

        async def callback(amount, ref="PG-REF", sign=True):
            body = json.dumps(dict(merchant_ref=order, reference=ref, status="PAID",
                                   total_amount=amount, amount_received=9800, fee_merchant=200, fee_customer=500)).encode()
            digest = hmac.new(os.environ["TRIPAY_PRIVATE_KEY"].encode(), body, hashlib.sha256).hexdigest()
            headers = {"X-Callback-Signature": digest if sign else "bad", "X-Callback-Event": "payment_status"}
            return (await client.post("/callback", content=body, headers=headers)).json()["success"]

        assert not await callback(10500, sign=False)
        assert not await callback(10500, "WRONG")
        assert not await callback(10501)
        assert not await callback(10500.7)
        assert await db.db_query("SELECT payment_status FROM topup") == [("UNPAID",)]
        assert await callback(10500)
        assert await callback(10500)
        provider = AsyncMock(return_value={"_provider_outcome": "SENT_UNKNOWN"})
        lookup = AsyncMock(return_value={"data": {"status": "Sukses", "rc": "00", "sn": "PG-SN"}})
        with patch.object(engine, "kirim_digiflazz", provider), patch.object(engine, "cek_status_digiflazz", lookup):
            await asyncio.gather(engine.polling_status_engine(), engine.polling_status_engine())
            provider.assert_awaited_once()
            assert await db.db_query("SELECT provider_outcome FROM topup") == [("SENT_UNKNOWN",)]
            await db.db_execute("UPDATE topup SET provider_last_check_at=NULL")
            await engine.polling_status_engine()
            lookup.assert_awaited_once()
            assert lookup.await_args.args[2] == provider.await_args.args[2] == order
            await engine.polling_status_engine()
            provider.assert_awaited_once()
            assert await db.db_query("SELECT topup_status, sn FROM topup") == [("SUCCESS", "PG-SN")]

        result = await client.post("/api/customer/register", json={
            "name":"Customer Demo", "phone":data["phone"], "password":"disposable-test-only",
        })
        assert result.status_code == 200, result.text
        wallet_headers = {"customer-token":result.json()["token"], "Idempotency-Key":"wallet-order"}
        customer_id = (await db.db_query("SELECT id FROM customer_accounts"))[0][0]
        await wallet.wallet_add_entry(customer_id=customer_id, entry_type="CREDIT", amount=10500,
                                      reference_type="test", reference_id="start", note="local only")
        data["method"] = "WALLET"
        from app.promotions import service
        with patch.object(service, "_insert_redemptions", AsyncMock(side_effect=RuntimeError("rollback test"))):
            failed = await client.post("/topup", json=data, headers=wallet_headers)
            assert failed.status_code == 500, failed.text
        assert await wallet.wallet_balance(customer_id) == 10500
        assert await db.db_query("SELECT COUNT(*) FROM topup") == [(1,)]
        assert await db.db_query("SELECT COUNT(*) FROM wallet_ledger WHERE entry_type='DEBIT'") == [(0,)]
        result = await client.post("/topup", json=data, headers=wallet_headers)
        assert result.status_code == 200 and result.json()["wallet_paid"], result.text
        assert await wallet.wallet_balance(customer_id) == 500
        assert await db.db_query("SELECT COUNT(*) FROM topup WHERE payment_status='PAID'") == [(2,)]
        await db.db_execute("UPDATE products SET product_type='postpaid' WHERE sku='ff_12k'")
        bill = {"phone": data["phone"], "customer_no": "87800001", "sku": "ff_12k", "method": "WALLET"}
        info = {"data": {"status": "Sukses", "rc": "00", "customer_name": "Test",
                         "price": 350, "selling_price": 400}}
        wallet_headers["Idempotency-Key"] = "pg-bill"
        with patch.object(orders, "inquiry_postpaid", AsyncMock(return_value=info)):
            async def inquiry(**fields):
                return await client.post("/api/postpaid/inquiry", json={**bill, **fields}, headers=wallet_headers)
            preview = await inquiry()
            assert preview.status_code == 200, preview.text
            assert preview.json()["preview_only"] and preview.json()["total"] == 400
            assert "id" not in preview.json()
            assert (await inquiry(preview_only=False, confirmed_total=399)).status_code == 409
            assert (await inquiry(preview_only=False)).status_code == 409
            assert await wallet.wallet_balance(customer_id) == 500
            assert await db.db_query("SELECT COUNT(*) FROM topup") == [(2,)]
            result = await inquiry(preview_only=False, confirmed_total=400)
            assert result.status_code == 200 and result.json()["wallet_paid"], result.text
            assert (await inquiry(preview_only=False, confirmed_total=400)).status_code == 409
            assert await wallet.wallet_balance(customer_id) == 100

        await db.db_execute(
            "INSERT INTO customer_open_payments (customer_id,merchant_ref,active) VALUES(:c,'REUSABLE',1)",
            {"c": customer_id},
        )
        async def deposit(ref):
            return await wallet.credit_wallet_deposit_if_new(customer_id, {
                "merchant_ref": "REUSABLE", "reference": ref, "status": "PAID",
                "amount_received": 1000, "amount": 1200,
            })
        results = await asyncio.gather(deposit("R1"), deposit("R1"), deposit("R2"))
        assert sum(results) == 2
        assert await wallet.wallet_balance(customer_id) == 2100
        assert await db.db_query("SELECT COUNT(*) FROM customer_wallet_deposits WHERE status='CREDITED'") == [(2,)]
    await get_engine().dispose()


if __name__ == "__main__":
    asyncio.run(run())
