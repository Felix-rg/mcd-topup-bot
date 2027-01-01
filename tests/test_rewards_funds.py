"""Disposable database only. No gateway or supplier traffic."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx


def test_wallet_gifts_and_supplier_reservations(tmp_path):
    env = dict(os.environ, APP_ENV="test", DATABASE_URL="sqlite+aiosqlite:///"+str(tmp_path/"gift.sqlite"),
               DEFAULT_ADMIN_USERNAME="owner", DEFAULT_ADMIN_PASSWORD="local-test-owner",
               DIGIFLAZZ_BALANCE_WATCH_ENABLED="true", PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    subprocess.run([sys.executable, __file__], env=env, check=True, timeout=70)


async def scenario():
    assert os.environ["APP_ENV"] == "test"
    from sqlalchemy.engine import make_url
    url = make_url(os.environ["DATABASE_URL"])
    assert url.database.startswith("catalog_test_phase1_gifts_") or (
        url.drivername == "sqlite+aiosqlite" and url.database.endswith("gift.sqlite"))
    from app import app, database as db
    from app.core.database import get_engine
    from app.services import supplier_funds
    from app.routes import topup_routes
    from app.promotions.service import quote_product
    from app.core.auto_schema import install_auto_schema
    await db.init_db()
    await install_auto_schema(get_engine())
    balance = AsyncMock(return_value={"_provider_outcome":"RESPONDED","data":{"deposit":100000}})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        password = os.environ["DEFAULT_ADMIN_PASSWORD"]
        auth = await client.post("/admin/login", json={"username":"owner","password":password})
        owner = {"token":auth.json()["token"]}
        phone = "081234567891"
        reg = await client.post("/api/customer/register", json={"name":"Member","phone":phone,"password":"local-only-pass"})
        member = {"customer-token":reg.json()["token"]}
        cid = (await db.db_query("SELECT id FROM customer_accounts"))[0][0]
        admin = "/admin/api/rewards"
        claim = "/api/customer/redeem"
        batch = dict(title="Sate dan kopi", kind="wallet", amount=250000, quantity=2, days=7,
                     batch=str(uuid4()), budget=500000, password=password, phone=phone)
        assert (await client.post(admin, json=batch, headers=member)).status_code in (401,403)
        assert (await client.post(admin,json={**batch,"budget":200000},headers=owner)).status_code == 400
        res = await client.post(admin,json=batch,headers=owner)
        assert res.status_code == 200, res.text
        assert (await client.post(admin,json=batch,headers=owner)).status_code == 409
        code, spare = res.json()["codes"]
        other = await client.post("/api/customer/register", json={
            "name":"Other","phone":"081234567892","password":"other-test-pass"})
        outsider = {"customer-token":other.json()["token"]}
        assert (await client.post(claim,json={"code":code},headers=outsider)).status_code == 409
        async def use():
            return await client.post(claim,json={"code":code},headers=member)
        result = await asyncio.gather(use(),use())
        assert sorted(r.status_code for r in result)==[200,409]
        assert (await client.get("/api/customer/wallet",headers=member)).json()["balance"]==250000
        assert (await client.post(admin+"/"+batch["batch"]+"/stop",headers=owner)).status_code==200
        assert (await client.post(claim,json={"code":spare},headers=member)).status_code==409
        assert code not in (await client.get(admin,headers=owner)).text
        batch.update(batch=str(uuid4()),kind="discount",minimum=20000,amount=2000,quantity=1)
        res = await client.post(admin,json=batch,headers=owner)
        code = res.json()["codes"][0]
        res = await client.post(claim,headers=member,json={"code":code})
        voucher = res.json()["voucher"]
        assert voucher in (await client.get("/api/customer/wallet",headers=member)).text
        assert voucher not in (await client.get("/api/customer/wallet",headers=outsider)).text
        assert voucher not in (await client.get("/admin/api/promos",headers=owner)).text
        await db.db_execute("UPDATE products SET active=1,price=70000,cost_price=60000 WHERE sku='ml_10k'")
        product = dict(sku="ml_10k",price=70000,category="Games",provider="Mobile Legends")
        assert not (await quote_product(product,promo_code=voucher)).code_valid
        assert not (await quote_product(product,promo_code=voucher,customer_id=cid,base_price=19000)).code_valid
        assert (await quote_product(product,promo_code=voucher,customer_id=cid)).final_price == 68000
        async def checkout(target,discount=False):
            data = dict(nominal="ml_10k",phone=phone,target_id=target,method="WALLET",confirmed_total=70000)
            if discount:
                data.update(promo_code=voucher,confirmed_total=68000)
            return await client.post("/topup",json=data,headers={**member,"Idempotency-Key":str(uuid4())})
        with patch.object(supplier_funds,"get_digiflazz_balance",balance):
            balance.return_value = {"data":{"deposit":200000},"_provider_outcome":"SENT_UNKNOWN"}
            assert (await checkout("123456789")).status_code == 503
            balance.return_value = {"data":{"deposit":100000},"_provider_outcome":"RESPONDED"}
            with patch.object(supplier_funds.settings, "digiflazz_reserve_floor", 40001):
                assert (await checkout("123456789")).status_code == 409
            balance.return_value["data"]["deposit"] = 59999.95
            with patch.object(topup_routes, "_fee_components", AsyncMock(return_value=(0,"tripay",0))), \
                    patch.object(topup_routes, "create_invoice", AsyncMock()) as invoice:
                blocked = await client.post("/topup", headers={"Idempotency-Key":str(uuid4())},
                    json=dict(nominal="ml_10k",phone=phone,target_id="123456789",method="QRIS",confirmed_total=70000))
                assert blocked.status_code == 409 and "saldo" not in blocked.text.lower()
                invoice.assert_not_awaited()
                assert not await db.db_query("SELECT id FROM topup")
                public = (await client.get("/api/products")).json()["products"]
                product_row = next(v for v in public if v["sku"] == "ml_10k")
                assert product_row["temporarily_unavailable"] and "cost_price" not in product_row
                compact = (await client.get("/api/products?compact=true")).json()
                assert "products" not in compact
                group = next(g for c in compact["categories"] for g in c["providers"] if product_row in g["items"])
                landing = await client.get(group["landing_path"])
                assert landing.status_code == 200 and '<link rel="canonical"' in landing.text
                assert 'name="lx-game" content="Mobile Legends"' in landing.text
                assert (await client.get("/game/unknown-1234567890")).status_code == 404
            balance.return_value["data"]["deposit"] = 100000.0
            supplier_funds._preview = (0,None)
            order = await checkout("123456789",True)
            assert order.status_code == 200, order.text
            assert not (await quote_product(product,promo_code=voucher,customer_id=cid)).code_valid
            assert (await checkout("123456788")).status_code == 409
            assert (await client.get("/api/customer/wallet",headers=member)).json()["balance"]==182000
            assert (await supplier_funds.overview())["available"]==40000
            await db.db_execute("UPDATE topup SET topup_status='SUCCESS'")
            assert (await supplier_funds.overview())["available"]==100000
            await db.db_execute("UPDATE topup SET payment_status='UNPAID',topup_status='PENDING_PAYMENT'")
            assert (await supplier_funds.overview())["available"]==40000
            await db.db_execute("UPDATE topup SET payment_status='EXPIRED'")
            results = await asyncio.gather(checkout("123456786"),checkout("123456787"))
            assert sorted(r.status_code for r in results)==[200,409], [r.status_code for r in results]
        await operations_and_partners(client, owner, member, outsider, cid, password, db)
    await get_engine().dispose()


async def operations_and_partners(client, owner, member, outsider, cid, password, db):
    from fastapi import HTTPException
    from app.services import operations, care
    from app import engine
    await care.install()
    growth = "/admin/api/growth"
    programs = "/api/customer/programs"
    partner = "/api/customer/partner"
    decision = growth + f"/partner/{cid}"
    spec = dict(batch=str(uuid4()), title="Voucher mitra", audience="partner", goal=1, qualifying=5000,
                minimum=10000, amount=1000, quantity=1, budget=1000, days=7, password=password)
    assert (await client.post(partner, headers=member, json={"shop":"Toko Uji"})).status_code == 200
    assert (await client.post(partner, headers=member, json={"shop":"Toko Uji"})).status_code == 409
    choice = dict(status="active",previous="pending")
    assert (await client.post(decision, headers=member, json=choice)).status_code in (401,403)
    assert (await client.post(decision, headers=owner, json=choice)).status_code == 200
    assert (await client.post(decision, headers=owner, json=choice)).status_code == 409
    assert (await client.post(growth+"/program", headers=owner, json={**spec,"budget":999})).status_code == 422
    res = await client.post(growth+"/program", headers=owner, json=spec)
    assert res.status_code == 200, res.text
    url = programs+"/"+spec["batch"]+"/claim"
    assert (await client.get(programs,headers=outsider)).json()["programs"] == []
    assert (await client.post(url,headers=member)).status_code == 409
    await db.db_execute("""INSERT INTO topup(id,customer_id,phone,nominal,price,amount,product_cost,payment_method,
        payment_status,topup_status,provider_outcome,created_at) VALUES
        ('resold',:c,'081234567891','ml_10k',70000,70000,60000,'WALLET','PAID','SUCCESS','SUCCESS',CURRENT_TIMESTAMP),
        ('pending',:c,'081234567891','ml_10k',70000,70000,60000,'WALLET','PAID','PENDING_PROVIDER','SENT_UNKNOWN',CURRENT_TIMESTAMP),
        ('failed',:c,'081234567891','ml_10k',70000,70000,60000,'WALLET','PAID','FAILED','FAILED',CURRENT_TIMESTAMP)""", {"c":cid})
    assert (await client.get(programs,headers=member)).json()["programs"][0]["progress"] == 1
    result = await asyncio.gather(*(client.post(url,headers=member) for _ in range(2)))
    assert sorted(r.status_code for r in result)==[200,409]
    code = next(r.json()["voucher"] for r in result if r.status_code==200)
    assert code in (await client.get("/api/customer/wallet", headers=member)).text
    assert code not in (await client.get("/api/customer/wallet", headers=outsider)).text
    assert (await client.get(growth,headers=owner)).json()["programs"][0]["claimed"]==1
    sale = partner+"/resold/sale"
    assert (await client.post(sale,headers=outsider,json={"price":80000})).status_code == 409
    assert (await client.post(sale,headers=member,json={"price":80000})).status_code == 200
    assert (await client.post(sale,headers=member,json={"price":75000})).status_code == 200
    assert (await client.get(programs,headers=member)).json()["totals"]==dict(count=1,sales=75000,margin=5000)
    assert (await client.post(decision,headers=owner,json=dict(status="disabled",previous="active"))).status_code == 200
    assert (await client.post(sale,headers=member,json={"price":80000})).status_code == 409
    assert (await client.get("/admin/api/orders/pending",headers=owner)).json()["can_refund"] is False
    assert (await client.get("/admin/api/orders/failed",headers=owner)).json()["can_refund"] is True
    from datetime import date
    await db.db_execute("""INSERT INTO topup(id,price,amount,product_cost,payment_method,payment_status,topup_status,created_at,tripay_payload)
        VALUES ('latewib',10000,10500,8000,'QRIS','PAID','SUCCESS','2020-02-29 16:59:59','{"fee_merchant": 0}'),
               ('nextwib',10000,10000,7000,'QRIS','PAID','SUCCESS','2020-02-29 17:00:00','{"fee_merchant": 250}')""")
    async with db.db_transaction() as con:
        feb = await operations.sales(con,date(2020,2,29))
        march = await operations.sales(con,date(2020,3,1))
        assert (feb["success"],feb["margin"],march["success"],march["margin"]) == (1,2000,1,2750)
    ops = "/admin/api/operations"
    with patch.object(operations.supplier_funds,"overview",AsyncMock(return_value=None)), \
            patch.object(operations,"gateway",AsyncMock(return_value=2)):
        view = await client.get(ops,headers=owner)
        assert view.status_code == 200, view.text
        assert view.json()["count"]>=2
        assert view.json()["daily"]["success"]>=1
    await db.db_execute("""INSERT INTO topup(id,phone,nominal,payment_status,topup_status,provider_outcome,created_at)
        VALUES('unrelated','080000000000','ff_12k','PAID','PENDING_PROVIDER','SENT_UNKNOWN',CURRENT_TIMESTAMP)""")
    with patch.object(engine,"digiflazz_operation_allowed",AsyncMock(return_value=True)), \
            patch.object(engine,"kirim_digiflazz",AsyncMock()) as dispatch, \
            patch.object(engine,"cek_status_digiflazz",AsyncMock(return_value={"data":{"status":"Pending","rc":"03"}})) as check:
        for status in (200,409):
            assert (await client.post(ops+"/pending/check",headers=owner)).status_code == status
        check.assert_awaited_once_with("ml_10k","081234567891","pending")
        dispatch.assert_not_awaited()
        assert (await db.db_query("SELECT provider_outcome FROM topup WHERE id='pending'"))[0][0]=="PENDING_PROVIDER"
        assert (await db.db_query("SELECT provider_outcome FROM topup WHERE id='unrelated'"))[0][0]=="SENT_UNKNOWN"
    with patch.object(operations,"telegram",return_value=True), patch.object(operations,"send",return_value=True) as send:
        await asyncio.gather(*(operations.deliver("test","sig","hello",3600) for _ in range(2)))
        send.assert_called_once_with("hello")
        send.reset_mock()
        from datetime import datetime
        class Clock(datetime):
            combine = staticmethod(datetime.combine)
            @classmethod
            def now(cls,tz=None):
                return cls(2020,3,2,0,10,tzinfo=operations.WIB)
        with patch.object(operations,"datetime",Clock), patch.object(operations,"snapshot",AsyncMock(return_value={
                "health":[],"care":0,"queue":[],"count":0})):
            await operations.tick()
            await operations.tick()
            send.assert_called_once()
            assert "2020-03-01 WIB" in send.call_args.args[0] and "Rp2.750" in send.call_args.args[0]
    def refund(order):
        return client.post(f"/admin/api/orders/{order}/refund",headers=owner,json={"note":"Pengembalian uji"})
    assert (await refund("pending")).status_code == 409
    with patch("app.routes.admin_routes.wallet_add_entry",side_effect=HTTPException(409,"test")):
        assert (await refund("failed")).status_code == 409
    assert (await db.db_query("SELECT payment_status FROM topup WHERE id='failed'"))[0][0]=="PAID"
    before = (await client.get("/api/customer/wallet",headers=member)).json()["balance"]
    for _ in range(2):
        assert (await refund("failed")).status_code == 200
    assert (await client.get("/api/customer/wallet",headers=member)).json()["balance"]==before+70000


if __name__=="__main__":
    asyncio.run(scenario())
