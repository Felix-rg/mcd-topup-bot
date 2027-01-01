"""Exercise buyer refresh -> pricing -> wallet -> fulfillment on isolated databases."""
import asyncio
import hashlib
import hmac
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy.engine import make_url


def run_isolated(database_url):
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update(
        APP_ENV="test", DATABASE_URL=database_url, DEFAULT_ADMIN_USERNAME="owner",
        DEFAULT_ADMIN_PASSWORD="local-test-owner", DIGIFLAZZ_USERNAME="fixture", DIGIFLAZZ_API_KEY="fixture",
        DIGIFLAZZ_WEBHOOK_SECRET="test-only", DIGIFLAZZ_CATALOG_PRICE_LIST_ENABLED="true",
        DIGIFLAZZ_TRANSACTION_SEND_ENABLED="true", DIGIFLAZZ_TRANSACTION_STATUS_ENABLED="true",
        TRIPAY_BASE_URL="http://127.0.0.1:9", DIGIFLAZZ_BASE_URL="http://127.0.0.1:9",
        PYTHONPATH=str(root),
    )
    subprocess.run([sys.executable, str(root / "tests" / "auto_catalog_scenario.py")],
                   cwd=root, env=env, check=True, timeout=60)


def row(sku, cost, **updates):
    return {
        "buyer_sku_code": sku, "seller_name": "Seller " + sku, "product_name": "Mobile Legends 86 Diamonds",
        "brand": "Mobile Legends", "category": "Games", "type": "Umum", "buyer_product_status": True,
        "seller_product_status": True, "stock": 10, "unlimited_stock": False, "price": cost, **updates,
    }


async def run():
    url = make_url(os.environ["DATABASE_URL"])
    assert os.environ["APP_ENV"] == "test"
    assert url.database.startswith("catalog_test_phase1_auto_") or (
        url.drivername == "sqlite+aiosqlite" and url.database.endswith("auto_test.sqlite"))
    from app import app, database as db, engine
    from app.core.database import get_engine
    from app.services import catalog_automation as auto, wallet_service as wallet
    from app.services.digiflazz_catalog_client import DigiflazzCatalogResponse

    await db.init_db()
    from app.core.auto_schema import install_auto_schema
    # Simulate a pre-upgrade active installation, then an idempotent second migration.
    await db.db_execute("DELETE FROM catalog_auto_controls")
    await db.db_execute("UPDATE catalog_auto_state SET enabled=1")
    await install_auto_schema(get_engine())
    assert await db.db_query("SELECT sync_enabled,publish_new FROM catalog_auto_controls") == [(1,1)]
    await db.db_execute("UPDATE catalog_auto_controls SET sync_enabled=0,publish_new=0")
    await install_auto_schema(get_engine())
    assert await db.db_query("SELECT sync_enabled,publish_new FROM catalog_auto_controls") == [(0,0)]
    await db.db_execute("UPDATE catalog_auto_state SET enabled=0")
    buyer = AsyncMock()
    base = "/admin/api/catalog/auto"
    with patch.object(auto.DigiflazzCatalogClient, "fetch_prepaid_price_list", buyer):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            assert (await client.get(base)).status_code == 401
            login = await client.post("/admin/login", json={"username": "owner", "password": os.environ["DEFAULT_ADMIN_PASSWORD"]})
            assert login.status_code == 200, login.text
            owner = {"token": login.json()["token"]}
            from app.services import visitors
            from datetime import datetime
            await visitors.install(get_engine())
            endpoint = "/admin/api/visitors"
            assert (await client.get(endpoint)).status_code == 401
            browser = {"user-agent": "Mozilla/5.0", "accept": "text/html"}
            with patch.object(visitors, "now_wib") as clock:
                clock.return_value = datetime(2034, 12, 31, 23, 59, tzinfo=visitors.WIB)
                for path in ("/health", "/admin", "/web/lixafa.webp", "/informasi/tidak-ada"):
                    await client.get(path, headers=browser)
                for extra in ({"user-agent": "Googlebot"}, {"purpose": "prefetch"}, {"dnt": "1"}):
                    await client.get("/", headers={**browser, **extra})
                assert (await client.get(endpoint, headers=owner)).json()["day"] == 0
                with patch.object(visitors, "db_execute", side_effect=RuntimeError("offline")):
                    assert (await client.get("/", headers=browser)).status_code == 200
                    assert visitors.COOKIE not in client.cookies
                for path in ("/", "/", "/informasi/tentang", "/promo/latest"):
                    assert (await client.get(path, headers=browser, follow_redirects=True)).status_code == 200, path
                assert (await client.get(endpoint, headers=owner)).json()["day"] == 1
                for month, day in [(1, 1), (1, 2), (2, 1)]:
                    clock.return_value = datetime(2035, month, day, tzinfo=visitors.WIB)
                    await client.get("/", headers=browser)
                client.cookies.delete(visitors.COOKIE)
                await client.get("/informasi/tentang", headers=browser)
                feb = (await client.get(endpoint, headers=owner)).json()
                assert (feb["day"], feb["month"], feb["year"]) == (2, 2, 2), feb
                jan = (await client.get(endpoint+"?day=2035-01-02", headers=owner)).json()
                assert (jan["day"], jan["month"], jan["year"]) == (1, 1, 2), jan
                assert [x["count"] for x in jan["week"]] == [0, 0, 0, 0, 1, 1, 1]
                assert jan["first_visit"] == "2034-12-31"
                assert (await client.get(endpoint+"?day=2035-02-02", headers=owner)).status_code == 422
                assert (await client.get(endpoint+"?day=invalid", headers=owner)).status_code == 422
            await db.db_execute("UPDATE admin SET role='catalog' WHERE username='owner'")
            # Changing the role alone preserves the owner's explicit permissions.
            original = (await db.db_query("SELECT permissions FROM admin WHERE username='owner'"))[0][0]
            await db.db_execute("UPDATE admin SET permissions='[]' WHERE username='owner'")
            assert (await client.get(endpoint, headers=owner)).status_code == 403
            await db.db_execute("UPDATE admin SET permissions=:p WHERE username='owner'", {"p": original})
            assert (await client.post(base+"/refresh", headers=owner)).status_code == 403
            for action in ("sync_on", "publish_on", "sales_on", "approve_new"):
                res = await client.post(base+"/change", headers=owner, json={"action":action,"revision":0})
                assert res.status_code == 403
            await db.db_execute("UPDATE admin SET role='owner' WHERE username='owner'")
            buyer.assert_not_called()

            async def overview(**params):
                res = await client.get(base, params=params, headers=owner)
                assert res.status_code == 200, res.text
                return res.json()

            async def change(action, expected=200, **fields):
                fields.setdefault("revision", (await overview())["revision"])
                res = await client.post(base+"/change", headers=owner, json={"action": action, **fields})
                assert res.status_code == expected, res.text
                return res.json()

            async def schedule(*rows):
                buyer.return_value = DigiflazzCatalogResponse(rows=rows)
                await db.db_execute("UPDATE catalog_auto_state SET next_fetch=NULL")
                await auto.tick()

            async def public():
                response = await client.get("/api/products")
                assert response.status_code == 200, response.text
                return [r for r in response.json()["products"] if r["sku"].startswith("lx-auto-")]

            feeds = [row("A", 20100), row("B", 19500), row("C", 19200, stock=0),
                     row("D", 12345, product_name="Mobile Legends 86 Diamonds + bonus"),
                     row("E", 99, category="Data", account_secret="do-not-retain")]
            buyer.return_value = DigiflazzCatalogResponse(rows=feeds)
            calls = await asyncio.gather(*(client.post(base+"/refresh", headers=owner) for _ in range(2)))
            assert sorted(r.status_code for r in calls) in ([200, 409], [200, 429]), [r.text for r in calls]
            buyer.assert_awaited_once()
            assert (await client.post(base+"/refresh", headers=owner)).status_code == 429
            async def admin_products():
                response = await client.get("/admin/api/products", headers=owner)
                assert response.status_code == 200
                return [p for group in response.json().values() for items in group.values()
                        for p in items if p["catalog_managed"]]

            async def visible_admin_skus():
                return {p["sku"] for p in await admin_products() if p["storefront_visible"]}

            preview = await overview()
            assert preview["summary"]["total"] == 5 and preview["summary"]["pending"] == 1
            assert "do-not-retain" not in str(preview)
            assert (await overview(status="pending", q="seller b"))["items"][0]["sku"] == "B"
            assert (await overview(q="%"))["total"] == 0
            assert not await public()
            assert not await visible_admin_skus()
            await change("activate", 409, revision=0)
            await change("policy", 422, policy={"rules": []})
            await change("activate")
            products = await public()
            assert len(products) == 1 and products[0]["price"] == 21000, products
            assert not {"seller", "cost", "source_sku", "cost_price"} & products[0].keys()
            sku = products[0]["sku"]
            assert await visible_admin_skus() == {sku}
            assert (await client.put("/admin/api/products/"+sku+"/toggle", headers=owner)).status_code == 409
            review_key = (await overview(status="review"))["items"][0]["key"]
            await change("separate", key=review_key)
            assert len(await public()) == 2
            await change("reset", key=review_key)
            assert len(await public()) == 1
            await change("block", key=feeds_key(preview, "B"))
            assert (await public())[0]["price"] == 21600
            await change("reset", key=feeds_key(preview, "B"))
            assert (await public())[0]["price"] == 21000

            phone = "081230000001"
            registration = await client.post("/api/customer/register", json={
                "name": "Uji", "phone": phone, "password": "dummy-customer-only",
            })
            headers = {"customer-token": registration.json()["token"], "Idempotency-Key": "auto-order"}
            customer_id = (await db.db_query("SELECT id FROM customer_accounts"))[0][0]
            await wallet.wallet_add_entry(customer_id=customer_id, entry_type="CREDIT", amount=25000,
                                          reference_type="fixture", reference_id="init", note="local")
            data = dict(nominal=sku, phone=phone, target_id="123456789", method="WALLET", confirmed_total=21000)
            assert (await public())[0]["game_target"] == "zone"
            for bad in ({}, {"user_id": "123456", "zone_id": "000"}, {"user_id": "123456", "zone_id": "abc"}):
                rejected = await client.post("/topup", json={**data, **bad}, headers=headers)
                assert rejected.status_code == 400 and "Zone ID" in rejected.text
            assert not await db.db_query("SELECT id FROM topup")
            assert await wallet.wallet_balance(customer_id) == 25000
            data.update(user_id="123456", zone_id="789")
            await db.db_execute("UPDATE catalog_auto_listings SET active=0 WHERE sku=:sku", {"sku": sku})
            assert not await public()
            assert (await client.post("/topup", json=data, headers=headers)).status_code in (400,409)
            assert await wallet.wallet_balance(customer_id) == 25000
            await schedule(*feeds)
            # Simulate a different source cost between the storefront quote and the wallet write.
            await db.db_execute("UPDATE catalog_auto_listings SET cost=cost+1 WHERE sku=:sku", {"sku": sku})
            assert (await client.post("/topup", json=data, headers=headers)).status_code == 409
            assert await wallet.wallet_balance(customer_id) == 25000
            assert not await db.db_query("SELECT id FROM topup")
            await schedule(*feeds)
            result = await client.post("/topup", json=data, headers=headers)
            assert result.status_code == 200, result.text
            order = result.json()["id"]
            assert await wallet.wallet_balance(customer_id) == 4000
            assert await db.db_query("SELECT source_sku,locked_at FROM catalog_order_routes") == [("B", None)]
            send = AsyncMock(return_value={"_provider_outcome": "SENT_UNKNOWN"})
            lookup = AsyncMock(return_value={"data": {"status": "Sukses", "rc": "00", "sn": "AUTO-SN"}})
            with patch.object(engine, "kirim_digiflazz", send), patch.object(engine, "cek_status_digiflazz", lookup):
                await schedule(row("A", 20100))  # More expensive than the confirmed cost, hold the order.
                await engine.polling_status_engine()
                send.assert_not_called()
                assert await db.db_query("SELECT locked_at FROM catalog_order_routes") == [(None,)]
                await schedule(row("F", 19000), row("B", 19500, stock=0))
                assert (await public())[0]["sku"] == sku
                if url.drivername == "sqlite+aiosqlite":
                    await engine.polling_status_engine()
                else:
                    await asyncio.gather(engine.polling_status_engine(), engine.polling_status_engine())
                send.assert_awaited_once()
                assert send.await_args.args == ("F", data["target_id"], order)
                assert send.await_args.kwargs["max_price"] == 19000
                assert await db.db_query("SELECT nominal, product_cost, price, provider_outcome FROM topup") == [
                    (sku, 19000, 21000, "SENT_UNKNOWN")]
                await schedule(row("G", 18000))
                assert (await overview())["summary"]["switched"] == 1
                await db.db_execute("UPDATE topup SET provider_last_check_at=NULL")
                await engine.polling_status_engine()
                lookup.assert_awaited_once_with("F", data["target_id"], order, max_price=19000)
                send.assert_awaited_once()
                assert await db.db_query("SELECT sn, topup_status FROM topup") == [("AUTO-SN","SUCCESS")]

            async def webhook(source):
                body = json.dumps({"data":{"ref_id":order,"buyer_sku_code":source,"customer_no":data["target_id"],
                                           "status":"Sukses","rc":"00","sn":"AUTO-SN"}}).encode()
                secret = os.environ["DIGIFLAZZ_WEBHOOK_SECRET"].encode()
                signature = hmac.new(secret, body, hashlib.sha1).hexdigest()
                return await client.post("/api/webhook/digiflazz", content=body,
                                         headers={"X-Hub-Signature":"sha1="+signature})
            assert (await webhook("G")).status_code == 409
            assert (await webhook("F")).status_code == 200
            await schedule(row("G", 30000))
            assert not await public()
            hike = (await overview(status="review"))["items"][0]
            assert hike["previous"] == 19500
            held = next(p for p in await admin_products() if p["sku"] == sku)
            assert not held["catalog_source_missing"] and held["visibility_reason"] == hike["reason"]
            await change("approve_price", key=hike["key"])
            assert (await public())[0]["price"] == 31500
            await schedule(row("G", 18000))
            await schedule(row("G", 30000))
            assert not await public()  # Approvals are single-use.
            await schedule(row("G", 18000))
            await db.db_execute("UPDATE catalog_auto_state SET next_fetch=NULL")
            buyer.return_value = DigiflazzCatalogResponse(rows=[])
            assert (await client.post(base+"/refresh", headers=owner)).status_code == 502
            assert (await public())[0]["price"] == 19500
            # Freeze admission of new logical SKUs, not supplier updates.
            await change("publish_off")
            new = row("H", 24000, product_name="Mobile Legends 100 Diamonds")
            await schedule(row("I", 17500), new)
            pending = await overview(status="pending")
            assert pending["sync_enabled"] and pending["enabled"] and not pending["publish_new"]
            assert pending["total"] == 1 and pending["summary"]["selected"] == 1
            assert [(p["sku"], p["price"]) for p in await public()] == [(sku, 19000)]
            await change("approve_new", key=pending["items"][0]["key"])
            assert len(await public()) == 2
            await change("sales_off")
            assert not await public()
            await schedule(row("I", 17000), new)
            assert not await public() and (await overview())["summary"]["selected"] == 2
            await change("sales_on")
            assert sorted(p["price"] for p in await public()) == [18500, 25500]
            await change("sync_off")
            calls_before = buyer.await_count
            await schedule(row("I", 18000))
            assert buyer.await_count == calls_before and len(await public()) == 2
            await change("publish_on")
            assert not (await overview())["sync_enabled"]
            await db.db_execute("UPDATE catalog_auto_listings SET valid_until='2000-01-01 00:00:00'")
            assert not await public()
            assert not await visible_admin_skus()
            await db.db_execute("UPDATE catalog_auto_state SET source_at='2000-01-01 00:00:00', next_plan='2000-01-01 00:00:00'")
            await auto.tick()
            assert (await overview())["stale"] and not await public()
            assert buyer.await_count == calls_before
            await change("sales_off")
            await change("sales_on", 409)
            await change("sync_on")
            await schedule(row("I", 17500))
            assert not await public()
            await change("sales_on")
            assert len(await public()) == 1
            old = [p for p in await admin_products() if p["catalog_search"] == "H"]
            assert len(old) == 1 and not old[0]["storefront_visible"]
            assert old[0]["catalog_source_missing"] and "daftar harga terbaru" in old[0]["visibility_reason"]
            # Draft and even saved finance rules must not reprice the cached catalog.
            finance_base = "/admin/api/finance/"
            draft = dict(revision=0, policy={
                "publish": True, "guard": True, "auto_categories": ["Games"],
                "rates": [{"name":"Tripay","flat":750}, {"name":"Tripay:QRIS","bps":70}],
                "pricing_rate":"Tripay:QRIS", "rule":{"target":1600},
            })
            result = await client.post(finance_base+"preview", headers=owner, json=draft)
            assert result.status_code == 200, result.text
            assert result.json()["samples"][0]["price"] == 19300, result.text
            assert (await public())[0]["price"] == 19000
            saved = await client.post(finance_base+"policy", headers=owner, json=draft)
            assert saved.status_code == 200, saved.text
            assert (await overview())["smart_categories"] == []
            for operation in ("publish_off", "sync_off", "sync_on"):
                await change(operation)
                assert (await public())[0]["price"] == 19000
            await schedule(row("I", 17500))
            assert (await public())[0]["price"] == 19300
            assert (await overview())["smart_categories"] == ["Games"]
            draft["revision"] = 1
            draft["policy"]["rule"]["target"] = 3000
            assert (await client.post(finance_base+"policy", headers=owner, json=draft)).status_code == 200
            await change("sync_off")
            assert (await public())[0]["price"] == 19300
            await change("sync_on")
            await schedule(row("I", 17500))
            assert not await public()
            assert (await overview())["summary"]["review"] == 1
            # Explicit filters from older dashboards must not silently opt into new games.
            await change("policy", policy={"rules":[{"category":"Games","brands":["Mobile Legends"]}]})
            await schedule(row("mc10", 2500, brand="MAGIC CHESS GO GO", product_name="Magic Chess 10 Diamond"))
            assert not await public()
            assert "Magic Chess: Go Go" in (await overview())["brands"]["Games"]
            await change("policy", policy={"rules":[{"category":"Games","brands":["Magic Chess: Go Go"]}]})
            await change("approve_new", key=feeds_key(await overview(), "mc10"))
            game, = await public()
            assert game["category"] == "Games" and game["provider"] == "Magic Chess: Go Go"
            import io
            import tempfile
            from pathlib import Path
            from PIL import Image
            from app.services import media, provider_media
            with tempfile.TemporaryDirectory() as directory, patch.object(media, "UPLOAD_ROOT", Path(directory)):
                endpoint = "/admin/api/provider-media"
                assert (await client.get(endpoint)).status_code == 401
                async def game_media():
                    listing = (await client.get(endpoint, headers=owner)).json()["items"]
                    return next(v for v in listing if v["name"] == "Magic Chess: Go Go")
                key = (await game_media())["id"]
                async def edit(action, raw=None):
                    return await client.post(endpoint+"/"+key, headers=owner, data={"action":action},
                        files={"file":("cover.png",raw,"image/png")} if raw else None)
                buf = io.BytesIO()
                Image.new("RGB", (200,300), "green").save(buf, "PNG")
                assert (await edit("upload", b"invalid")).status_code == 400
                assert (await edit("upload", buf.getvalue())).status_code == 200
                saved = await game_media()
                assert saved["locked"] and saved["url"].endswith(".webp")
                with Image.open(Path(directory)/"products"/Path(saved["url"]).name) as cover:
                    assert cover.size == (200,300)
                assert (await public())[0]["image_url"] == saved["url"]
                await schedule(row("mc10", 2500, brand="MAGIC CHESS GO GO", product_name="Magic Chess 10 Diamond"),
                               row("mc20", 4800, brand="MCGG", product_name="MCGG 20 Diamond"))
                await change("approve_new", key=feeds_key(await overview(), "mc20"))
                assert [g["image_url"] for g in await public()] == [saved["url"]]*2
                assert (await edit("reset")).status_code == 409
                assert (await edit("unlock")).status_code == 200
                assert (await edit("reset")).status_code == 200
                option = dict(name="Magic Chess: Go Go", code="co123")
                with patch.object(provider_media, "free_game_id", AsyncMock(return_value=None)), \
                     patch.object(provider_media, "enabled", return_value=True), \
                     patch.object(provider_media, "search", AsyncMock(return_value=[option,option])) as lookup, \
                     patch.object(provider_media, "download", AsyncMock(return_value=buf.getvalue())):
                    assert (await edit("auto")).json()["result"] == "review"
                    lookup.return_value = [option]
                    assert (await edit("auto")).json()["result"] == "saved"
                    assert (await edit("auto")).json()["result"] == "skipped"
                    assert (await public())[0]["media_source"] == "IGDB"
                    (Path(directory)/"products"/Path((await game_media())["url"]).name).unlink()
                    assert (await game_media())["broken"]
                    assert (await public())[0]["image_url"].startswith("/api/provider-cover.svg?")
            # Missing API instructions: owner checks the buyer panel for this SKU.
            await change("policy", policy={"rules":[{"category":"Games","brands":["Sample Game","Arena Of Valor"]}]})
            sample = row("sample", 9000, brand="Sample Game", product_name="Credits")
            aov = row("aov", 24710, brand="ARENA OF VALOR", product_name="AOV 130 Vouchers")
            await schedule(sample, aov)
            review = await overview()
            assert not await public()
            await change("target_zone", expected=409, key=feeds_key(review, "aov"))
            await change("target_openid", key=feeds_key(review, "aov"))
            await change("target_zone", key=feeds_key(review, "sample"))
            for code in ("aov", "sample"):
                await change("approve_new", key=feeds_key(await overview(), code))
            assert {p["provider"]:p["game_target"] for p in await public()} == {
                "Sample Game":"zone", "Arena Of Valor":"openid"}
            await schedule(sample, {**aov, "desc": "Masukkan User ID"})
            assert [p["provider"] for p in await public()] == ["Sample Game"]
            await change("target_openid", expected=409, key=feeds_key(await overview(), "aov"))
            # A group spans pages, but never other contracts or future denominations.
            batch = [{**sample, "buyer_sku_code":f"pack{i}", "product_name":f"{i+1} Gems"} for i in range(41)]
            other = {**batch[0], "buyer_sku_code":"other", "seller_name":"Other"}
            mixed = {**batch[1], "buyer_sku_code":"mixed", "desc":"Format no tujuan [UID]|[Server]"}
            await schedule(*batch, other, mixed)
            queue = await overview()
            groups = queue["target_groups"]
            assert sorted(len(g["offers"]) for g in groups) == [1,1,41]
            assert len(queue["items"]) == 40
            group = next(g for g in groups if len(g["offers"]) == 41)
            assert group["basis"] == "manual" and group["options"]["target_join"] == "serverjoin"
            keys = [o["key"] for o in group["offers"]]
            for g in groups:
                if g is not group:
                    await change("target_join", expected=409, keys=keys+[g["offers"][0]["key"]])
            await change("target_join", expected=422, keys=[keys[0], keys[0]])
            await change("approve_new", expected=422, keys=keys)
            await change("target_join", keys=keys)
            await change("target_join", expected=409, keys=keys, revision=queue["revision"])
            refreshed = await overview()
            assert refreshed["summary"]["pending"] == 41 and not await public()
            await change("approve_new", key=keys[0])
            assert (await public())[0]["game_target"] == "serverjoin"
            await schedule(*batch, {**batch[0], "buyer_sku_code":"future"})
            assert (await overview())["target_groups"][0]["offers"][0]["sku"] == "future"
            await schedule({**batch[0], "desc":"UID|Server"})
            assert not await public()
            assert (await overview())["target_groups"][0]["options"] == {"separate":"uidserver"}
            # Pipe-separated destination from the buyer panel, including its leading zeroes.
            await change("policy", policy={"rules":[{"category":"Games","brands":["Sword of Justice"]}]})
            jade = row("jade", 9000, brand="Sword of Justice", product_name="Sword Of Justice 60 Jade",
                       desc="Format no tujuan [UID]|[Server]")
            await schedule(jade)
            key = feeds_key(await overview(), "jade")
            await change("target_zone", expected=409, key=key)
            await change("separate", key=key)
            await change("approve_new", key=key)
            product, = await public()
            assert product["game_target"] == "uidserver" and not product["delivery"]
            await wallet.wallet_add_entry(customer_id=customer_id, entry_type="CREDIT", amount=30000,
                                          reference_type="fixture", reference_id="jade", note="local")
            jade_headers = {**headers, "Idempotency-Key":"test-jade"}
            payload = dict(nominal=product["sku"], phone=phone, user_id="12345", zone_id="007",
                           method="WALLET", confirmed_total=int(product["price"]))
            balance = await wallet.wallet_balance(customer_id)
            for wrong in ("12345", "12345007", "007|12345", phone):
                bad = await client.post("/topup", json={**payload, "target_id": wrong}, headers=jade_headers)
                assert bad.status_code == 400 and "Server" in bad.text
            assert await wallet.wallet_balance(customer_id) == balance
            result = await client.post("/topup", json={**payload, "target_id":"12345|007"}, headers=jade_headers)
            assert result.status_code == 200, result.text
            with patch.object(engine, "kirim_digiflazz", AsyncMock(return_value={"_provider_outcome":"SENT_UNKNOWN"})) as send:
                await engine.polling_status_engine()
                assert send.await_args.args == ("jade", "12345|007", result.json()["id"])
            # Data and airtime share a carrier but never a storefront SKU.
            await change("policy", policy={"rules":[{"category":"Games"}, {"category":"Pulsa"},
                                                      {"category":"Data","brands":["Telkomsel"]}]})
            await schedule(row("net", 12000, category="Data", brand="Telkomsel", product_name="Internet 2GB"),
                           row("stream", 10000, category="Voucher", brand="Vidio", product_name="Vidio 1 Bulan"))
            discovery = await overview()
            assert discovery["summary"]["unmapped"] == [{"category":"Voucher","brand":"Vidio","count":1}]
            assert not await public()
            await change("separate", key=feeds_key(discovery, "net"))
            assert not await public()
            await change("approve_new", key=feeds_key(await overview(), "net"))
            assert [p["category"] for p in await public()] == ["Data"]
            mapping = dict(source="Voucher", brand="Vidio", category="Voucher Streaming", kind="voucher")
            await change("policy", policy={**discovery["policy"], "channels":[mapping]})
            await change("separate", key=feeds_key(await overview(), "stream"))
            await change("approve_new", key=feeds_key(await overview(), "stream"))
            assert any(p["category"] == "Voucher Streaming" and p["delivery"] == "voucher" for p in await public())
            await change("policy", policy=discovery["policy"])
            assert [p["category"] for p in await public()] == ["Data"]
            bill = dict(provider="PLN", sku="plnpasca", name="Tagihan listrik", product_type="postpaid", price=0)
            created = await client.post("/admin/api/products", headers=owner, json=bill)
            assert created.status_code == 200, created.text
            assert (await client.post("/admin/api/products", headers=owner, json=bill)).status_code == 409
            assert any(p["product_type"] == "postpaid" and p["category"] == "PPOB"
                       for p in (await client.get("/api/products")).json()["products"])
            check = dict(phone="081234567890",customer_no="123456789012",sku="plnpasca",preview_only=True)
            response = dict(data=dict(status="Sukses",rc="00",price=20000,selling_price=22500,
                                      customer_no=check["customer_no"],buyer_sku_code="plnpasca"))
            with patch("app.routes.topup_routes.inquiry_postpaid", AsyncMock(return_value=response)), \
                 patch("app.routes.topup_routes._fee_components", AsyncMock(return_value=(750,"test",0))):
                preview = await client.post("/api/postpaid/inquiry", json=check)
                assert preview.status_code == 200, preview.text
                assert preview.json()["total"] == 23250 and preview.json()["preview_only"]
                response["data"]["customer_no"] = "987654321"
                assert (await client.post("/api/postpaid/inquiry", json=check)).status_code == 400
            await client.put("/admin/api/products/plnpasca/toggle", headers=owner)
            await change("pause")
            assert not await visible_admin_skus()
            assert not await public()
            assert await db.db_query("SELECT price,active FROM products WHERE sku='ml_10k'") == [(10000,1)]
    await get_engine().dispose()


def feeds_key(snapshot, sku):
    return next(item["key"] for item in snapshot["items"] if item["sku"] == sku)


if __name__ == "__main__":
    asyncio.run(run())
