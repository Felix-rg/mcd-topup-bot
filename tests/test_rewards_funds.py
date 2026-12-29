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
    assert url.database.startswith("catalog_test_gifts") or (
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
    await get_engine().dispose()


if __name__=="__main__":
    asyncio.run(scenario())
