"""Real checkout + callbacks with disposable databases and a fake gateway only."""

import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest


def run_isolated(url):
    env = dict(
        os.environ,
        APP_ENV="test",
        DATABASE_URL=url,
        DEFAULT_ADMIN_USERNAME="owner",
        DEFAULT_ADMIN_PASSWORD="local-test-owner",
        TRIPAY_PRIVATE_KEY="only-for-tests",
        TRIPAY_BASE_URL="http://127.0.0.1:9",
        DIGIFLAZZ_BASE_URL="http://127.0.0.1:9",
        PYTHONPATH=str(Path(__file__).resolve().parents[1]),
    )
    subprocess.run([sys.executable, __file__], env=env, check=True, timeout=75)


def test_member_benefits_checkout_and_late_payments(tmp_path):
    run_isolated("sqlite+aiosqlite:///" + str(tmp_path / "benefits.sqlite"))


@pytest.mark.parametrize(
    "mode,uid,zone,target",
    [
        ("numeric", "12A", "", "12A"),
        ("zone", "001", "23", "00132"),
        ("uidserver", "a", "b|c", "a|b|c"),
        ("serverjoin", "1", "0", "1"),
        ("openid", "x", "123", "x"),
        ("riot", "a\tb#ID", "", "a\tb#ID"),
        ("other", "123", "", "123"),
        ("player", "bad id", "", "bad id"),
    ],
)
def test_reject_invalid_destination(mode, uid, zone, target):
    from app.services.catalog_routing import validate_game_target
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        validate_game_target(mode, target, uid, zone)


async def scenario():
    from sqlalchemy.engine import make_url

    url = make_url(os.environ["DATABASE_URL"])
    assert os.environ["APP_ENV"] == "test" and (
        url.database.startswith("catalog_test_phase1_benefits_")
        or (url.drivername == "sqlite+aiosqlite" and url.database.endswith("benefits.sqlite"))
    )
    from app import app, database as db, engine
    from app.core.database import get_engine
    from app.core.auto_schema import install_auto_schema
    from app.services import operations, finance, wallet_service, care
    from app.routes import topup_routes

    await db.init_db()
    await install_auto_schema(get_engine())
    await operations.install(get_engine())
    await care.install()
    await db.db_execute(
        "UPDATE products SET active=1, price=10000,cost_price=8000,category='Pulsa',provider='XL',name='XL 10K' WHERE sku='ml_10k'"
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        password = os.environ["DEFAULT_ADMIN_PASSWORD"]
        auth = await client.post("/admin/login", json={"username": "owner", "password": password})
        owner = {"token": auth.json()["token"]}

        async def register(n):
            result = await client.post(
                "/api/customer/register",
                json=dict(name="Test " + str(n), phone="08123000000" + str(n), password="local-member-only"),
            )
            assert result.status_code == 200, result.text
            return {"customer-token": result.json()["token"]}

        member, friend = await register(1), await register(2)
        cid = (await db.db_query("SELECT id FROM customer_accounts WHERE phone='081230000001'"))[0][0]
        root = "/api/customer/"
        admin = "/admin/api/growth/"

        async def post(path, headers, expected=200, **body):
            r = await client.post(path, headers=headers, json=body)
            assert r.status_code == expected, (path, expected, r.status_code, r.text)
            return r.json()

        async def profile(headers=member):
            res = await client.get(root + "programs", headers=headers)
            assert res.status_code == 200, res.text
            return res.json()

        async def quote(headers):
            return await post("/api/promos/quote", headers, sku="ml_10k", method="WALLET")

        async def pay(total):
            return await client.post(
                "/topup",
                headers={**member, "Idempotency-Key": str(uuid4())},
                json=dict(
                    phone="081230000001",
                    target_id="081202020202",
                    nominal="ml_10k",
                    method="WALLET",
                    confirmed_total=total,
                ),
            )

        await wallet_service.wallet_add_entry(
            customer_id=cid,
            entry_type="CREDIT",
            amount=50000,
            reference_type="test",
            reference_id="seed",
            note="local",
        )
        assert (await profile())["profile"]["level"] == "Bronze"
        offer = dict(
            batch=str(uuid4()),
            kind="volume",
            threshold=1,
            sku="ml_10k",
            amount=500,
            quantity=1,
            budget=500,
            minutes=30,
            password=password,
        )
        await post(admin + "offers", owner, 422, **{**offer, "budget": 1})
        await post(admin + "offers", owner, 409, **{**offer, "password": "wrong"})
        await post(admin + "offers", owner, **offer)
        await post(admin + "offers", owner, 409, **offer)
        await post(root + "partner", member, shop="Mitra tes")
        await post(admin + "partner/" + str(cid), owner, status="active", previous="pending")
        assert (await quote(member))["final_price"] == 10000
        first = await pay(10000)
        assert first.status_code == 200, first.text
        await db.db_execute("UPDATE topup SET topup_status='SUCCESS',provider_outcome='SUCCESS'")
        assert (await profile())["profile"]["volume"] == 1
        assert (await quote(friend))["final_price"] == 10000
        price = await quote(member)
        assert price["final_price"] == 9500, price
        results = await asyncio.gather(pay(9500), pay(9500))
        assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
        assert await wallet_service.wallet_balance(cid) == 30500
        assert (await quote(member))["final_price"] == 10000
        # A missing callback must not make the single slot available a second time.
        from app.promotions.service import release_expired_reservations

        await db.db_execute("""UPDATE promotion_redemptions SET status='RESERVED',expires_at='2000-01-01'""")
        await db.db_execute("UPDATE topup SET payment_status='UNPAID' WHERE promo_id IS NOT NULL")
        assert await release_expired_reservations() == 0
        assert (await quote(member))["final_price"] == 10000
        await db.db_execute("UPDATE topup SET payment_status='PAID' WHERE promo_id IS NOT NULL")
        await db.db_execute("UPDATE promotion_redemptions SET status='REDEEMED',expires_at=NULL")
        dest = (await profile())["profile"]["destinations"][0]
        assert dest["target_id"] == "081202020202"
        await post(root + "destinations/" + dest["id"], friend, 404, pinned=True)
        await post(root + "destinations/" + dest["id"], member, pinned=True)
        assert (await profile())["profile"]["destinations"][0]["pinned"] == 1
        assert not (await profile(friend))["profile"]["destinations"]
        voucher = dict(
            batch=str(uuid4()),
            title="Undang teman",
            audience="referral",
            goal=1,
            qualifying=1000,
            minimum=9000,
            amount=200,
            quantity=1,
            budget=200,
            days=5,
            password=password,
        )
        await post(admin + "program", owner, **voucher)
        code = (await post(root + "invite", member))["code"]
        await post(root + "referral", member, 409, **{"code": code})
        await post(root + "referral", friend, **{"code": code})
        await post(root + "referral", friend, 409, **{"code": code})
        claim = root + "programs/" + voucher["batch"] + "/claim"
        await post(claim, member, 409)
        for i in range(6):
            await db.db_execute(
                """INSERT INTO topup(id,customer_id,phone,target_id,nominal,amount,price,
                product_cost,payment_status,topup_status,payment_method)
                SELECT :id,id,phone,'081202020202','ml_10k',10000,10000,8000,'PAID','SUCCESS','WALLET'
                FROM customer_accounts WHERE phone=:phone""",
                dict(id="seed" + str(i), phone="081230000002" if i < 2 else "081230000001"),
            )
        state = await profile()
        assert state["programs"][0]["progress"] == 1, state
        assert state["profile"]["level"] == "Silver"
        assert (await post(claim, member))["voucher"]
        await post(claim, member, 409)
        tier = await post(
            admin + "offers", owner, **{**offer, "batch": str(uuid4()), "kind": "tier", "threshold": 5}
        )
        assert (await quote(member))["final_price"] == 9500
        assert (await quote(friend))["final_price"] == 10000
        await post(admin + "offers/" + str(tier["id"]) + "/stop", owner)
        flash = {**offer, "kind": "flash", "threshold": 0, "batch": str(uuid4())}
        await post(admin + "offers", owner, 422, **{**flash, "minutes": 1441})
        sale = await post(admin + "offers", owner, **flash)
        assert (await quote({}))["final_price"] == 9500
        assert (
            next(r for r in (await client.get("/api/products")).json()["products"] if r["sku"] == "ml_10k")[
                "price"
            ]
            == 9500
        )
        await post(admin + "offers/" + str(sale["id"]) + "/stop", owner)
        assert (await pay(9500)).status_code == 409
        risky = {**flash, "batch": str(uuid4()), "amount": 2500, "budget": 2500}
        await post(admin + "offers", owner, 409, **risky)
        await db.db_execute(
            """INSERT INTO finance_policy(revision,period,payload,actor)
            VALUES(1,'2000-01',:policy,'local')""",
            dict(policy=finance.Policy(subsidy=True, budget=3000).model_dump_json()),
        )
        await post(admin + "offers", owner, **risky)
        await db.db_execute("UPDATE finance_policy SET payload='{}' WHERE revision=1")
        assert (await pay(7500)).status_code == 409
        assert await wallet_service.wallet_balance(cid) == 30500
        await db.db_execute(
            "UPDATE finance_policy SET payload=:policy WHERE revision=1",
            dict(policy=finance.Policy(subsidy=True, budget=3000).model_dump_json()),
        )
        assert (await pay(7500)).status_code == 200
        assert await wallet_service.wallet_balance(cid) == 23000
        summary = (await client.get("/admin/api/operations/analytics", headers=owner)).json()
        assert (
            summary["buyers"] == 2 and summary["repeat_buyers"] == 2 and summary["margin"] == 14000
        ), summary
        assert summary["retention"] is None
        assert (await client.get("/admin/api/operations/analytics", headers=friend)).status_code in (401, 403)
        await callback_checks(client, db, engine, owner, finance, topup_routes)
    await get_engine().dispose()


async def callback_checks(client, db, engine, owner, finance, orders):
    payload = dict(
        merchant_ref="closed",
        reference="REF-TEST",
        status="PAID",
        fee_customer=500,
        fee_merchant=200,
        total_fee=700,
        total_amount=10500,
        amount_received=9800,
        payment_method_code="QRIS",
    )
    assert (
        orders._checked_invoice_outcome(
            {**payload, "checkout_url": "https://example.invalid", "amount_received": 9500},
            "closed",
            10500,
            500,
        )
        == "SENT_UNKNOWN"
    )

    async def notify(**extra):
        raw = json.dumps({**payload, **extra}).encode()
        sig = hmac.new(os.environ["TRIPAY_PRIVATE_KEY"].encode(), raw, hashlib.sha256).hexdigest()
        return (await client.post("/callback", headers={"X-Callback-Signature": sig}, content=raw)).json()[
            "success"
        ]

    for oid in ("closed", "late", "poll", "failed"):
        await db.db_execute(
            """INSERT INTO topup(id,phone,nominal,price,amount,payment_fee,payment_method,
            payment_status,topup_status,payment_reference) VALUES(:id,'081230000001','ml_10k',10000,
            10500,500,'QRIS','UNPAID','PENDING_PAYMENT','REF-TEST')""",
            dict(id=oid),
        )
    for item in (
        dict(fee_customer=0),
        dict(total_fee=200),
        dict(amount_received=9700),
        dict(fee_merchant=True),
        dict(payment_method_code="BRIVA"),
        dict(is_closed_payment=0),
    ):
        assert not await notify(**item)
    assert await db.db_query("SELECT payment_status FROM topup WHERE id='closed'") == [("UNPAID",)]
    queue = (await client.get("/admin/api/operations", headers=owner)).json()["queue"]
    assert any(i["id"] == "closed" and i["issue"] == "mismatch" for i in queue)
    headers = {"X-Order-Access-Token": orders._order_access_token("closed")}
    await db.db_execute(
        "UPDATE topup SET invoice_url='https://example.invalid/pay',pay_code='42' WHERE id='closed'"
    )
    tracking = (await client.get("/topup/closed", headers=headers)).json()
    assert tracking["stage"] == "payment_review" and not tracking["can_pay"]
    assert not tracking["pay_code"] and not tracking["invoice_url"]
    assert (await client.post("/topup/closed/cancel", headers=headers)).status_code == 409
    assert all(await asyncio.gather(notify(), notify(), notify()))
    assert await db.db_query("SELECT count(*) FROM notification_outbox WHERE reference_id='closed'") == [(1,)]
    assert not await db.db_query("SELECT * FROM ops_payment_reviews")
    raw = (await db.db_query("SELECT tripay_payload FROM topup WHERE id='closed'"))[0][0]
    assert finance.invoice_fee(raw) == 200
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        await finance.reconcile(
            finance.Settlement(order_id="closed", bank_ref="test", received=9300, fee=700), "owner"
        )
    assert (
        await finance.reconcile(
            finance.Settlement(order_id="closed", bank_ref="test", received=9800, fee=200), "owner"
        )
    )["matched"]
    with pytest.raises(HTTPException):
        await finance.reconcile(
            finance.Settlement(order_id="closed", bank_ref="test", received=9800, fee=200), "owner"
        )
    assert await notify(merchant_ref="failed", status="FAILED")
    assert await notify(merchant_ref="failed")
    assert await db.db_query("SELECT payment_status,refund_status FROM topup WHERE id='failed'") == [
        ("FAILED", "PAYMENT_RECEIVED_AFTER_CANCEL")
    ]
    assert await notify(merchant_ref="late", status="EXPIRED")
    assert await notify(merchant_ref="late")
    assert await notify(merchant_ref="late")
    assert await db.db_query(
        "SELECT payment_status,topup_status,refund_status FROM topup WHERE id='late'"
    ) == [("EXPIRED", "FAILED", "PAYMENT_RECEIVED_AFTER_CANCEL")]
    assert await notify(merchant_ref="late", status="REFUND")
    assert await notify(merchant_ref="late")
    assert await db.db_query("SELECT payment_status,refund_status FROM topup WHERE id='late'") == [
        ("REFUND", "REFUNDED")
    ]
    late_headers = {"X-Order-Access-Token": orders._order_access_token("late")}
    assert (await client.get("/topup/late", headers=late_headers)).json()["stage"] == "refunded"
    lookup = AsyncMock(
        return_value={"success": True, "data": {**payload, "merchant_ref": "poll", "total_fee": 0}}
    )
    with patch.object(engine, "check_transaction_status", lookup):
        await engine.reconcile_payment_engine("poll")
        assert await db.db_query("SELECT payment_status FROM topup WHERE id='poll'") == [("UNPAID",)]
        await db.db_execute("UPDATE topup SET payment_last_check_at=NULL WHERE id='poll'")
        lookup.return_value["data"]["total_fee"] = 700
        await engine.reconcile_payment_engine("poll")
        assert await db.db_query("SELECT payment_status FROM topup WHERE id='poll'") == [("PAID",)]


if __name__ == "__main__":
    asyncio.run(scenario())
