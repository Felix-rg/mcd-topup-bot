import hashlib
import hmac
import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient


class CustomerWalletTests(unittest.TestCase):
    def setUp(self):
        self.temp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.temp_db.close()
        self.previous_env = {
            "DATABASE_URL": os.environ.get("DATABASE_URL"),
            "DEFAULT_ADMIN_USERNAME": os.environ.get("DEFAULT_ADMIN_USERNAME"),
            "DEFAULT_ADMIN_PASSWORD": os.environ.get("DEFAULT_ADMIN_PASSWORD"),
            "TRIPAY_API_KEY": os.environ.get("TRIPAY_API_KEY"),
            "TRIPAY_PRIVATE_KEY": os.environ.get("TRIPAY_PRIVATE_KEY"),
            "TRIPAY_MERCHANT_CODE": os.environ.get("TRIPAY_MERCHANT_CODE"),
        }
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{self.temp_db.name}"
        os.environ["DEFAULT_ADMIN_USERNAME"] = "admin"
        os.environ["DEFAULT_ADMIN_PASSWORD"] = "lixafa123"
        os.environ["TRIPAY_API_KEY"] = "DEV-test"
        os.environ["TRIPAY_PRIVATE_KEY"] = "tripay-private-test"
        os.environ["TRIPAY_MERCHANT_CODE"] = "T1234"

        import importlib

        from app.core import settings as core_settings
        from app.core import database as core_database
        from app import database as legacy_database
        from app.services import provider_settings
        from app.routes import admin_routes, topup_routes

        importlib.reload(core_settings)
        self.core_database = importlib.reload(core_database)
        importlib.reload(legacy_database)
        importlib.reload(provider_settings)
        importlib.reload(admin_routes)
        importlib.reload(topup_routes)

        self.topup_routes = topup_routes
        self.app = FastAPI()
        self.app.include_router(topup_routes.router)
        self.app.include_router(admin_routes.router)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        if self.core_database.engine is not None:
            asyncio.run(self.core_database.engine.dispose())
        for key, value in self.previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if os.path.exists(self.temp_db.name):
            os.remove(self.temp_db.name)

    def _care(self):
        from app.routes import care
        from app.services.care import install
        from app import database

        asyncio.run(database.init_db())
        asyncio.run(install())
        self.app.include_router(care.router)
        self.guest = {"X-Care-Guest": "a" * 64}
        self.staff = {
            "token": self.client.post(
                "/admin/login", json={"username": "admin", "password": "lixafa123"}
            ).json()["token"]
        }
        self.shop = "/api/care?scope=live"
        self.desk = "/admin/api/care?scope=live"

    def test_care_handoff_private_notes_read_and_rating(self):
        self._care()

        def send(body, headers=None, url=None):
            r = self.client.post(
                url or self.shop, headers=headers or self.guest, json=body
            )
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()["id"]

        tid = send({"body": "Hubungi admin"})
        self.assertEqual(self.client.get(self.desk).status_code, 401)
        self.assertEqual(
            self.client.get(
                self.shop + "&id=" + tid, headers={"x-care-guest": "b" * 64}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                self.shop, headers=self.guest, json={"id": tid, "action": "claim"}
            ).status_code,
            403,
        )
        send({"id": tid, "action": "claim", "rev": 2}, self.staff, self.desk)
        send(
            {"id": tid, "action": "note", "body": "private123", "rev": 3},
            self.staff,
            self.desk,
        )
        send({"id": tid, "body": "cara beli"})
        send({"id": tid, "body": "sudah dicek", "rev": 5}, self.staff, self.desk)
        view = self.client.get(self.shop + "&id=" + tid + "&seen=6", headers=self.guest)
        self.assertNotIn("private123", view.text)
        self.assertEqual(len(view.json()["messages"]), 5)
        self.assertFalse(view.json()["threads"][0]["unread"])
        send({"id": tid, "action": "close", "rev": 6}, self.staff, self.desk)
        send({"id": tid, "action": "rate", "rating": 5})
        self.assertEqual(
            self.client.get(self.desk, headers=self.staff).json()["stats"]["stars"], 5
        )
        send({"id": tid, "action": "reopen"})
        self.assertEqual(
            self.client.get(self.desk, headers=self.staff).json()["threads"][0][
                "stage"
            ],
            "bot",
        )

    def test_care_waits_for_consent_and_can_leave_unclaimed_queue(self):
        self._care()
        tid = ""

        def post(**data):
            return self.client.post(
                self.shop, headers=self.guest, json={"id": tid, **data}
            )

        def view():
            return self.client.get(self.shop + "&id=" + tid, headers=self.guest).json()

        for message in (
            "halo",
            "boleh nanya dikit",
            "ini kok aneh ya",
            "zzz",
            "zzz",
            "min",
            "masih bingung",
            "gak mau ke admin",
            "refund",
            "iya",
            "cara bayar",
        ):
            tid = post(body=message).json()["id"]
            chat = view()
            self.assertEqual(chat["current"]["stage"], "bot", message)
            self.assertTrue(chat["messages"][-1]["body"])
        self.assertEqual(chat["messages"][-1]["kind"], "method")
        self.assertEqual(post(body="Hubungi admin").status_code, 200)
        self.assertEqual(view()["current"]["stage"], "queue")
        self.assertEqual(post(action="resume_bot").status_code, 200)
        self.assertEqual(view()["current"]["stage"], "bot")
        self.assertEqual(view()["messages"][0]["body"], "halo")
        self.assertEqual(post(body="tolong sambungin ke cs dong").status_code, 200)
        chat = view()["current"]
        self.assertEqual(chat["stage"], "queue")
        self.assertEqual(
            self.client.post(
                self.desk,
                headers=self.staff,
                json={"id": tid, "rev": chat["rev"], "action": "claim"},
            ).status_code,
            200,
        )
        self.assertEqual(post(action="resume_bot").status_code, 409)
        self.assertEqual(view()["current"]["stage"], "active")

    def test_care_order_proof_and_trial_isolation(self):
        self._care()
        from app import database
        from app.core import connections
        from unittest.mock import patch

        asyncio.run(
            database.db_execute(
                "INSERT INTO topup (id,phone,nominal,amount,payment_status,topup_status) VALUES ('lx1','08123456789','ff',12500,'PAID','SUCCESS')"
            )
        )
        body = dict(oid="lx1", body="Cek status pesanan")
        self.assertEqual(
            self.client.post(self.shop, json=body, headers=self.guest).status_code, 403
        )
        r = self.client.post(
            self.shop,
            json=body,
            headers={
                **self.guest,
                "x-order-access-token": self.topup_routes._order_access_token("lx1"),
            },
        )
        tid = r.json()["id"]
        self.assertIn(
            "tercatat berhasil",
            self.client.get(self.shop + "&id=" + tid, headers=self.guest).text,
        )
        with patch.dict(connections.state, trial="test"):
            self.assertEqual(
                self.client.get(self.shop, headers=self.guest).status_code, 409
            )
            url = "/api/care?scope=trial"
            self.assertEqual(
                self.client.get(url + "&id=" + tid, headers=self.guest).status_code, 404
            )
            self.assertEqual(
                self.client.post(url, json=body, headers=self.guest).status_code, 403
            )
            self.assertEqual(
                self.client.post(
                    url, json={"body": "Admin"}, headers=self.guest
                ).status_code,
                200,
            )
        self.assertEqual(
            len(self.client.get(self.desk, headers=self.staff).json()["threads"]), 1
        )

    def test_care_order_picker_keeps_context_and_checks_owner(self):
        from app import database

        self._care()
        asyncio.run(
            database.db_execute("""INSERT INTO topup (id,phone,nominal,amount,payment_status,topup_status)
            VALUES ('checked','08123456789','ff',12500,'PAID','SUCCESS')""")
        )
        question = "min udh bayar tp dm blm msk"
        tid = self.client.post(
            self.shop, headers=self.guest, json={"body": question}
        ).json()["id"]
        url = self.shop + "&id=" + tid
        chat = self.client.get(url, headers=self.guest).json()
        self.assertEqual(chat["messages"][-1]["kind"], "order")
        body = {"oid": "checked", "id": tid, "body": "Cek status pesanan"}
        self.assertEqual(
            self.client.post(self.shop, headers=self.guest, json=body).status_code, 403
        )
        self.assertEqual(
            self.client.get(url, headers=self.guest).json()["current"]["oid"], ""
        )
        headers = {
            **self.guest,
            "x-order-access-token": self.topup_routes._order_access_token("checked"),
        }
        self.assertEqual(
            self.client.post(self.shop, json=body, headers=headers).json()["id"], tid
        )
        chat = self.client.get(url, headers=self.guest).json()
        self.assertEqual(chat["current"]["oid"], "checked")
        self.assertEqual(chat["current"]["stage"], "bot")
        self.assertEqual(chat["messages"][0]["body"], question)
        self.assertIn("tercatat berhasil", chat["messages"][-1]["body"])
        self.assertEqual(
            self.client.post(self.shop, json=body, headers=headers).status_code, 409
        )

    def test_care_bot_follows_up_and_preserves_custom_rules(self):
        from app.services import care

        def ask(msg, prev=None, order=None):
            recent = [{"kind": prev[1], "body": prev[0]}] if prev else []
            return care.bot(msg, care.DEFAULTS, order, recent)

        self.assertEqual(ask("halooo min!")[1], "reply")
        self.assertEqual(ask("mau bicara dengan admin dong")[1], "queue")
        self.assertEqual(ask("gmn cara topup?")[1], "reply")
        self.assertEqual(ask("voucher gak bisa dipakai")[1], "promo")
        self.assertEqual(ask("saldo kepotong 2 kali")[1], "offer")
        self.assertEqual(ask("salah id nih")[1], "offer")
        self.assertEqual(ask("belum bayar")[1], "order")
        method = ask("gmn cara bayar?")
        self.assertEqual(method[1], "method")
        self.assertIn("nomor tujuan", ask("transfer", method)[0])
        qr = ask("QRIS", method)
        self.assertIn("QR", ask("kok ga muncul?", qr)[0])
        unknown = ask("zzz")
        self.assertEqual(unknown[1], "clarify")
        self.assertEqual(ask("zzz", unknown)[1], "guide")
        cfg = {
            **care.DEFAULTS,
            "rules": [
                {
                    "title": "Bantuan lain",
                    "keys": "tukar poin",
                    "reply": "aturan owner",
                    "action": "reply",
                }
            ],
        }
        self.assertEqual(
            care.bot("mau tukar poin", cfg, None), ("aturan owner", "reply")
        )
        cfg["rules"][0]["action"] = "queue"
        for message in ("Bantuan lain", "mau tukar poin"):
            self.assertEqual(care.bot(message, cfg, None)[1], "offer")
        for message in (
            "jangan hubungi admin",
            "gak butuh admin",
            "min",
            "biaya admin berapa",
            "kok dialihkan ke admin",
            "admin online?",
        ):
            self.assertNotEqual(ask(message)[1], "queue")
        unpaid = {"payment_status": "UNPAID", "topup_status": "PENDING"}
        status = ask("cek pesanan", order=unpaid)
        self.assertEqual(status[1], "debit")
        self.assertEqual(ask("udah", status, unpaid)[1], "offer")
        self.assertEqual(ask("belum", status, unpaid)[1], "reply")
        negative = ask("saldo belum terpotong", order=unpaid)
        self.assertEqual(negative[1], "reply")
        self.assertIn("belum terkonfirmasi", negative[0])
        self.assertNotIn("?", negative[0])
        self.assertEqual(
            ask("sudah bayar tapi status masih belum bayar", order=unpaid)[1], "offer"
        )
        self.assertEqual(
            ask(
                "halo",
                order={**unpaid, "refund_status": "PAYMENT_RECEIVED_AFTER_CANCEL"},
            )[1],
            "offer",
        )
        self.assertEqual(
            ask(
                "masih blm masuk",
                order={"payment_status": "PAID", "topup_status": "SUCCESS"},
            )[1],
            "offer",
        )

    def test_care_legacy_import_and_member_identity(self):
        from app import database
        from app.services.care import install

        self._care()
        registration = self.client.post(
            "/api/customer/register",
            json={
                "name": "Member",
                "phone": "08125550001",
                "email": "care@test.local",
                "password": "customer123",
            },
        ).json()
        member = {"customer-token": registration["token"]}
        asyncio.run(
            database.db_execute("""INSERT INTO support_tickets(customer_id,subject,message,order_id,admin_note)
          SELECT id,'Order','Tolong cek','unverified','secretNote' FROM customer_accounts WHERE phone='08125550001'""")
        )
        for _ in range(2):
            asyncio.run(install())
        (item,) = self.client.get(self.shop, headers=member).json()["threads"]
        url = self.shop + "&id=" + item["id"]
        r = self.client.get(url, headers=member)
        self.assertNotIn("secretNote", r.text)
        self.assertNotIn("unverified", r.text)
        self.assertIsNone(r.json()["order"])
        self.assertEqual(self.client.get(url, headers=self.guest).status_code, 404)
        self.assertEqual(
            self.client.get(
                self.desk, headers={"token": registration["token"]}
            ).status_code,
            401,
        )
        self.assertIn(
            "secretNote",
            self.client.get(self.desk + "&id=" + item["id"], headers=self.staff).text,
        )

    def test_care_recompresses_noisy_photo_after_server_reencoding(self):
        import base64
        import io

        from PIL import Image

        from app.services.care import clean_image

        photo = Image.effect_noise((1440, 1440), 90).convert("RGB")
        buf = io.BytesIO()
        photo.save(buf, "JPEG", quality=42)
        raw = base64.b64encode(buf.getvalue()).decode()
        self.assertLess(len(raw), 1400000)
        cleaned = clean_image(raw)
        self.assertLessEqual(len(cleaned), 700000)
        with Image.open(io.BytesIO(cleaned)) as result:
            self.assertEqual(result.format, "JPEG")
            self.assertLess(result.width, 1440)
            result.verify()

        receipt = io.BytesIO()
        Image.new("RGB", (1080, 5400), "white").save(receipt, "PNG")
        cleaned = clean_image(base64.b64encode(receipt.getvalue()).decode())
        with Image.open(io.BytesIO(cleaned)) as result:
            self.assertGreater(result.width, 600)
            self.assertLessEqual(result.height, 4096)

    def test_care_attachments_and_conflicting_claim(self):
        import base64
        import io
        from PIL import Image

        self._care()
        self.assertEqual(
            self.client.post(
                self.shop, headers=self.guest, json={"image": "bogus"}
            ).status_code,
            400,
        )
        buf = io.BytesIO()
        Image.new("RGB", (10, 10)).save(buf, "PNG")
        response = self.client.post(
            self.shop,
            headers=self.guest,
            json={"image": base64.b64encode(buf.getvalue()).decode()},
        )
        tid = response.json()["id"]
        chat = self.client.get(self.shop + "&id=" + tid, headers=self.guest).json()
        self.assertEqual(chat["current"]["stage"], "bot")
        self.assertEqual(chat["messages"][-1]["kind"], "offer")
        path = f"/api/care/image/{tid}/1?scope=live"
        self.assertEqual(
            self.client.get(path, headers=self.guest).headers["content-type"],
            "image/jpeg",
        )
        self.assertEqual(
            self.client.get(path, headers={"X-Care-Guest": "b" * 64}).status_code, 404
        )
        self.assertEqual(
            self.client.get("/admin" + path, headers=self.staff).status_code, 200
        )
        claim = {"action": "claim", "rev": 2, "id": tid}
        self.assertEqual(
            self.client.post(self.desk, headers=self.staff, json=claim).status_code, 200
        )
        self.assertEqual(
            self.client.post(self.desk, headers=self.staff, json=claim).status_code, 409
        )

    def test_google_signup_login_and_conflicts(self):
        from unittest.mock import patch
        from app.services import google_identity

        cfg = "/api/customer/google/config"
        endpoint = "/api/customer/google"
        origin = "https://shop.example"
        credential = {"credential": "test-token"}
        headers = {"Origin": origin}
        identity = {"sub": "stable", "email": "buyer@example.com", "name": "Pelanggan"}
        with TestClient(self.app, base_url=origin) as client, patch.object(
            self.topup_routes.settings, "google_client_id", ""
        ), patch.object(self.topup_routes.settings, "google_login_origin", origin):
            self.assertFalse(client.get(cfg).json()["enabled"])
            self.assertEqual(client.post(endpoint, json=credential).status_code, 503)
            self.topup_routes.settings.google_client_id = "client-id"
            self.assertEqual(client.post(endpoint, json=credential, headers=headers).status_code, 403)
            self.assertTrue(client.get(cfg).json()["nonce"])
            self.assertEqual(client.post(endpoint, json=credential).status_code, 403)
            self.assertEqual(client.post(endpoint, json=credential, headers=headers).status_code, 401)
            with patch.object(google_identity, "verify", AsyncMock(return_value=identity)):
                self.assertTrue(client.post(endpoint, json=credential, headers=headers).json()["needs_phone"])
                signup = client.post(endpoint, json={**credential, "phone": "081234567890"}, headers=headers)
                self.assertEqual(signup.status_code, 200, signup.text)
                self.assertEqual(client.post(endpoint, json=credential, headers=headers).status_code, 403)
                client.get(cfg)
                identity["sub"] = "other"
                self.assertEqual(client.post(endpoint, json=credential, headers=headers).status_code, 409)
                identity["email"] = "another@example.com"
                self.assertEqual(client.post(endpoint, json={**credential, "phone": "081234567890"},
                                             headers=headers).status_code, 409)
                identity["sub"] = "stable"
                login = client.post(endpoint, json=credential, headers=headers).json()
                self.assertEqual(login["customer"]["id"], signup.json()["customer"]["id"])
                self.assertNotIn("password", login["customer"])
                self.assertEqual(client.get("/api/customer/me", headers={"customer-token": login["token"]}).status_code, 200)
                asyncio.run(self.topup_routes.db_execute("UPDATE customer_accounts SET active=0"))
                client.get(cfg)
                self.assertEqual(client.post(endpoint, json=credential, headers=headers).status_code, 403)

    def test_google_identity_checks_signature_nonce_audience_and_verified_email(self):
        from time import time
        from unittest.mock import patch
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives import serialization
        from fastapi import HTTPException
        from jose import jwt, jwk
        from app.services import google_identity

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        signing_key = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        claims = dict(sub="123", aud="app", iss="https://accounts.google.com", exp=int(time()) + 300,
                      iat=int(time()), email_verified=True, email="test@example.com", nonce=google_identity.nonce("secret"))
        with patch.object(google_identity, "_signing_keys", AsyncMock(return_value={
            "test": jwk.construct(public, algorithm="RS256").to_dict()
        })):
            def check(**changes):
                token = jwt.encode({**claims, **changes}, signing_key, algorithm="RS256", headers={"kid": "test"})
                return asyncio.run(google_identity.verify(token, "app", "secret"))

            self.assertEqual(check()["sub"], "123")
            for invalid in (dict(aud="other"), dict(iss="wrong"), dict(nonce="wrong"),
                            dict(email_verified=False), dict(exp=123), dict(azp="other")):
                with self.assertRaises(HTTPException) as caught:
                    check(**invalid)
                self.assertEqual(caught.exception.status_code, 401)

    def admin_token(self):
        response = self.client.post(
            "/admin/login",
            json={"username": "admin", "password": "lixafa123"},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()["token"]

    def test_customer_wallet_open_payment_creates_and_reuses_tripay_reference(self):
        register = self.client.post(
            "/api/customer/register",
            json={
                "name": "Open Payment Customer",
                "phone": "081234567891",
                "email": "open-payment@test.local",
                "password": "customer123",
            },
        )
        self.assertEqual(register.status_code, 200)
        customer_token = register.json()["token"]

        mocked_create_open_payment = AsyncMock(
            return_value={
                "success": True,
                "data": {
                    "uuid": "open-payment-uuid",
                    "payment_name": "QRIS",
                    "pay_code": "",
                    "qr_url": "https://tripay.test/qris.png",
                },
            }
        )
        original_create_open_payment = self.topup_routes.create_open_payment
        self.topup_routes.create_open_payment = mocked_create_open_payment
        try:
            response = self.client.post(
                "/api/customer/wallet/open-payment",
                headers={"customer-token": customer_token},
                json={"method": "QRIS"},
            )
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertFalse(payload["reused"])
            self.assertEqual(payload["uuid"], "open-payment-uuid")
            self.assertTrue(payload["merchant_ref"].startswith("WALLET-"))
            mocked_create_open_payment.assert_awaited_once()
            self.assertEqual(mocked_create_open_payment.await_args.args[0], "QRIS")
            self.assertEqual(mocked_create_open_payment.await_args.args[1], payload["merchant_ref"])

            reused = self.client.post(
                "/api/customer/wallet/open-payment",
                headers={"customer-token": customer_token},
                json={"method": "QRIS"},
            )
            self.assertEqual(reused.status_code, 200)
            self.assertTrue(reused.json()["reused"])
            self.assertEqual(reused.json()["merchant_ref"], payload["merchant_ref"])
            mocked_create_open_payment.assert_awaited_once()
        finally:
            self.topup_routes.create_open_payment = original_create_open_payment

    def test_public_cancel_only_allows_unpaid_pending_orders(self):
        from app import database as legacy_database

        asyncio.run(
            legacy_database.db_execute(
                """
                INSERT INTO topup (
                    id, phone, target_id, nominal, amount, payment_method,
                    payment_status, topup_status, status_updated_at
                )
                VALUES
                    ('cancel-unpaid', '081200000001', 'target-1', 'ml_10k', 10000, 'QRIS', 'UNPAID', 'PENDING_PAYMENT', CURRENT_TIMESTAMP),
                    ('cancel-paid', '081200000002', 'target-2', 'ml_10k', 10000, 'QRIS', 'PAID', 'PROCESSING', CURRENT_TIMESTAMP)
                """
            )
        )

        paid_cancel = self.client.post(
            "/topup/cancel-paid/cancel",
            headers={"X-Order-Access-Token": self.topup_routes._order_access_token("cancel-paid")},
        )
        self.assertEqual(paid_cancel.status_code, 409)

        paid_rows = asyncio.run(
            legacy_database.db_query(
                "SELECT payment_status, topup_status FROM topup WHERE id='cancel-paid'"
            )
        )
        self.assertEqual(paid_rows[0][0], "PAID")
        self.assertEqual(paid_rows[0][1], "PROCESSING")

        unpaid_cancel = self.client.post(
            "/topup/cancel-unpaid/cancel",
            headers={"X-Order-Access-Token": self.topup_routes._order_access_token("cancel-unpaid")},
        )
        self.assertEqual(unpaid_cancel.status_code, 200)

        unpaid_rows = asyncio.run(
            legacy_database.db_query(
                "SELECT payment_status, topup_status FROM topup WHERE id='cancel-unpaid'"
            )
        )
        self.assertEqual(unpaid_rows[0][0], "CANCELED")
        self.assertEqual(unpaid_rows[0][1], "FAILED")

    def test_customer_history_and_tickets_do_not_fall_back_to_matching_phone(self):
        from app import database as legacy_database

        register = self.client.post(
            "/api/customer/register",
            json={
                "name": "Scoped Customer",
                "phone": "08125550001",
                "email": "scoped@test.local",
                "password": "customer123",
            },
        )
        self.assertEqual(register.status_code, 200)
        token = register.json()["token"]
        asyncio.run(
            legacy_database.db_execute(
                """
                INSERT INTO topup (
                    id, phone, target_id, nominal, amount, payment_status, topup_status, customer_id
                )
                VALUES ('guest-same-phone-order', '08125550001', 'guest-target', 'ml_10k', 10000, 'UNPAID', 'PENDING_PAYMENT', NULL)
                """
            )
        )
        asyncio.run(
            legacy_database.db_execute(
                """
                INSERT INTO support_tickets (customer_id, phone, subject, message, status, priority)
                VALUES (NULL, '08125550001', 'Guest ticket', 'Must not leak to a new account', 'OPEN', 'NORMAL')
                """
            )
        )

        orders = self.client.get("/api/customer/orders", headers={"customer-token": token})
        tickets = self.client.get("/api/customer/tickets", headers={"customer-token": token})
        self.assertEqual(orders.status_code, 200)
        self.assertEqual(tickets.status_code, 200)
        self.assertEqual(orders.json()["orders"], [])
        self.assertEqual(tickets.json()["tickets"], [])

    def test_storefront_counts_only_paid_fulfilled_recent_sales(self):
        from app import database
        from datetime import datetime, timedelta, timezone

        async def seed():
            for sku in ("ff1", "ff2"):
                await database.db_execute("""INSERT INTO products (sku, provider, name, price, active, category)
                    VALUES (:sku, 'Free Fire', :sku, 3000, 1, 'Games')""", {"sku": sku})
            cases = [(1, "PAID", "SUCCESS", None, 3000)] * 5 + [
                (31, "PAID", "SUCCESS", None, 3000), (3, "UNPAID", "SUCCESS", None, 3000),
                (2, "PAID", "FAILED", None, 3000), (1, "PAID", "SUCCESS", "REFUNDED", 3000),
                (1, "PAID", "SUCCESS", None, 0)]
            for i, (days, paid, status, refund, amount) in enumerate(cases):
                await database.db_execute("""INSERT INTO topup
                    (id, nominal, payment_status, topup_status, refund_status, amount, created_at)
                    VALUES (:id, :sku, :paid, :status, :refund, :amount, :created)""",
                    dict(id=str(i), sku="ff1" if i % 2 else "ff2", paid=paid, status=status,
                         refund=refund, amount=amount,
                         created=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)))

        asyncio.run(seed())
        data = self.client.get("/api/products").json()
        ff = next(p for c in data["categories"] for p in c["providers"] if p["name"] == "Free Fire")
        self.assertEqual(ff["order_count"], 5)
        self.assertEqual(ff["popularity_badge"], "Terlaris")
        self.assertNotIn("_week", ff["items"][0])

    def test_empty_catalog_art_uses_local_cover_without_overwriting_uploads(self):
        from app import database
        for brand, art in [("Free Fire", "free-fire"), ("Mobile Legends", "mobile-legends")]:
            asyncio.run(database.db_execute(
                """INSERT INTO products (sku, provider, name, price, active, category)
                   VALUES (:sku, :brand, :name, 3420, 1, 'Games')""",
                {"sku": art, "brand": brand, "name": brand + " 12 Diamond"},
            ))
            def image():
                return next(p["image_url"] for p in self.client.get("/api/products").json()["products"]
                            if p["sku"] == art)
            self.assertEqual(image(), f"/web/art/{art}.svg")
            from pathlib import Path
            self.assertTrue((Path(__file__).resolve().parents[1] / image().lstrip("/")).is_file())
            asyncio.run(database.db_execute("UPDATE products SET image_url='/custom.webp' WHERE sku=:sku", {"sku": art}))
            self.assertEqual(image(), "/custom.webp")

    def test_public_product_catalog_never_exposes_cost_price(self):
        from app import database as legacy_database

        asyncio.run(
            legacy_database.db_execute(
                """
                INSERT INTO products (sku, provider, name, cost_price, price, active, category)
                VALUES ('public-cost-private', 'Test Provider', 'Public Product', 7500, 10000, 1, 'Games')
                """
            )
        )
        response = self.client.get("/api/products")
        self.assertEqual(response.status_code, 200)
        product = next(
            item
            for item in response.json()["products"]
            if item["sku"] == "public-cost-private"
        )
        self.assertNotIn("cost", product)
        self.assertNotIn("cost_price", product)
        self.assertEqual(product["price"], 10000.0)

    def test_guest_order_status_and_cancel_require_order_access_capability(self):
        from app import database as legacy_database

        asyncio.run(
            legacy_database.db_execute(
                """
                INSERT INTO topup (
                    id, phone, target_id, nominal, amount, payment_method,
                    payment_status, topup_status, status_updated_at
                )
                VALUES ('guest-private-1', '081200000099', 'target-private', 'ml_10k', 10000,
                        'QRIS', 'UNPAID', 'PENDING_PAYMENT', CURRENT_TIMESTAMP)
                """
            )
        )

        self.assertEqual(self.client.get("/topup/081200000099").status_code, 404)
        self.assertEqual(self.client.get("/topup/guest-private-1").status_code, 403)
        self.assertEqual(self.client.post("/topup/guest-private-1/cancel").status_code, 403)

        access_header = {"X-Order-Access-Token": self.topup_routes._order_access_token("guest-private-1")}
        status_response = self.client.get("/topup/guest-private-1", headers=access_header)
        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(status_response.json()["target_id"], "target-private")

        cancel_response = self.client.post("/topup/guest-private-1/cancel", headers=access_header)
        self.assertEqual(cancel_response.status_code, 200)

    def test_free_promo_topup_skips_tripay_and_enters_engine_queue(self):
        from app import database as legacy_database

        asyncio.run(
            legacy_database.db_execute(
                """
                INSERT INTO promos (
                    title, code, badge, rule_type, target_scope, target_value,
                    discount_type, discount_value, max_discount, active
                )
                VALUES (
                    'Gratis 100%', 'FREE100', 'Gratis', 'price', 'sku', 'ml_10k',
                    'percent', 100, 0, 1
                )
                """
            )
        )

        mocked_create_invoice = AsyncMock()
        original_create_invoice = self.topup_routes.create_invoice
        self.topup_routes.create_invoice = mocked_create_invoice
        try:
            response = self.client.post(
                "/topup",
                json={
                    "phone": "081234567899",
                    "target_id": "123456789",
                    "nominal": "ml_10k",
                    "method": "QRIS",
                    "promo_code": "FREE100",
                    "nickname": "Free User",
                },
            )
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertTrue(payload["free_checkout"])
            self.assertEqual(payload["total"], 0)
            self.assertEqual(payload["payment_method"], "FREE_PROMO")
            mocked_create_invoice.assert_not_awaited()

            rows = asyncio.run(
                legacy_database.db_query(
                    """
                    SELECT payment_status, topup_status, amount, payment_method,
                           payment_fee, promo_code, note
                    FROM topup
                    WHERE id=:id
                    """,
                    {"id": payload["id"]},
                )
            )
            self.assertEqual(rows[0][0], "PAID")
            self.assertEqual(rows[0][1], "PROCESSING")
            self.assertEqual(float(rows[0][2] or 0), 0)
            self.assertEqual(rows[0][3], "FREE_PROMO")
            self.assertEqual(float(rows[0][4] or 0), 0)
            self.assertEqual(rows[0][5], "FREE100")
            self.assertIn("tanpa pembayaran Tripay", rows[0][6])
        finally:
            self.topup_routes.create_invoice = original_create_invoice

    def test_customer_wallet_deposit_invoice_is_credited_by_tripay_callback(self):
        register = self.client.post(
            "/api/customer/register",
            json={
                "name": "Deposit Invoice Customer",
                "phone": "081234567892",
                "email": "deposit-invoice@test.local",
                "password": "customer123",
            },
        )
        self.assertEqual(register.status_code, 200)
        customer_token = register.json()["token"]

        mocked_quote_fee = AsyncMock(return_value=(500, "test", 0))
        mocked_create_invoice = AsyncMock(
            return_value={
                "reference": "TRIPAY-WALLET-REF",
                "amount": 20500,
                "payment_name": "QRIS",
                "checkout_url": "https://tripay.test/checkout",
                "qr_url": "https://tripay.test/qris.png",
                "pay_code": "",
                "instructions": [{"title": "Bayar via QRIS", "steps": ["Scan QR", "Konfirmasi pembayaran"]}],
                "total_fee": 500,
            }
        )
        original_quote_fee = self.topup_routes._tripay_fees
        original_create_invoice = self.topup_routes.create_invoice
        self.topup_routes._tripay_fees = mocked_quote_fee
        self.topup_routes.create_invoice = mocked_create_invoice
        try:
            response = self.client.post(
                "/api/customer/wallet/open-payment",
                headers={"customer-token": customer_token},
                json={"method": "QRIS", "amount": 20000},
            )
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["type"], "invoice")
            self.assertEqual(payload["amount"], 20000)
            self.assertEqual(payload["payment_fee"], 500)
            self.assertEqual(payload["total"], 20500)
            self.assertEqual(payload["invoice_url"], "https://tripay.test/checkout")
            self.assertEqual(payload["payment_instructions"][0]["title"], "Bayar via QRIS")
            mocked_create_invoice.assert_awaited_once()
            self.assertEqual(mocked_create_invoice.await_args.kwargs["amount"], 20000)

            callback_payload = {
                "merchant_ref": payload["merchant_ref"],
                "reference": "TRIPAY-WALLET-REF",
                "status": "PAID",
                "amount": 20500,
                "total_fee": 500,
            }
            raw_body = json.dumps(callback_payload, separators=(",", ":")).encode()
            signature = hmac.new(os.environ["TRIPAY_PRIVATE_KEY"].encode(), raw_body, hashlib.sha256).hexdigest()
            callback = self.client.post(
                "/callback",
                content=raw_body,
                headers={"X-Callback-Signature": signature, "Content-Type": "application/json"},
            )
            self.assertEqual(callback.status_code, 200)

            wallet = self.client.get("/api/customer/wallet", headers={"customer-token": customer_token})
            self.assertEqual(wallet.status_code, 200)
            self.assertEqual(wallet.json()["balance"], 20000)

            duplicate_callback = self.client.post(
                "/callback",
                content=raw_body,
                headers={"X-Callback-Signature": signature, "Content-Type": "application/json"},
            )
            self.assertEqual(duplicate_callback.status_code, 200)
            wallet_after_duplicate = self.client.get("/api/customer/wallet", headers={"customer-token": customer_token})
            self.assertEqual(wallet_after_duplicate.json()["balance"], 20000)
        finally:
            self.topup_routes._tripay_fees = original_quote_fee
            self.topup_routes.create_invoice = original_create_invoice

    def test_ambiguous_wallet_invoice_keeps_callback_matchable(self):
        from app import database as legacy_database

        register = self.client.post(
            "/api/customer/register",
            json={
                "name": "Ambiguous Deposit Customer",
                "phone": "081234567893",
                "email": "ambiguous-deposit@test.local",
                "password": "customer123",
            },
        )
        self.assertEqual(register.status_code, 200)
        customer_token = register.json()["token"]

        original_quote_fee = self.topup_routes._tripay_fees
        original_create_invoice = self.topup_routes.create_invoice
        self.topup_routes._tripay_fees = AsyncMock(return_value=(500, "test", 0))
        self.topup_routes.create_invoice = AsyncMock(
            return_value={"_invoice_outcome": "SENT_UNKNOWN"}
        )
        try:
            response = self.client.post(
                "/api/customer/wallet/open-payment",
                headers={"customer-token": customer_token},
                json={"method": "QRIS", "amount": 20000},
            )
            self.assertEqual(response.status_code, 202)
            payload = response.json()
            self.assertTrue(payload["payment_creation_pending"])
            merchant_ref = payload["merchant_ref"]
            before_callback = asyncio.run(
                legacy_database.db_query(
                    "SELECT status, reference FROM customer_wallet_deposits WHERE merchant_ref=:merchant_ref",
                    {"merchant_ref": merchant_ref},
                )
            )
            self.assertEqual(before_callback[0], ("PENDING", None))

            callback_payload = {
                "merchant_ref": merchant_ref,
                "reference": "TRIPAY-WALLET-AMBIGUOUS",
                "status": "PAID",
                "amount": 20500,
                "total_fee": 500,
            }
            raw_body = json.dumps(callback_payload, separators=(",", ":")).encode()
            signature = hmac.new(
                os.environ["TRIPAY_PRIVATE_KEY"].encode(), raw_body, hashlib.sha256
            ).hexdigest()
            callback = self.client.post(
                "/callback",
                content=raw_body,
                headers={"X-Callback-Signature": signature, "Content-Type": "application/json"},
            )
            self.assertEqual(callback.status_code, 200)
            after_callback = asyncio.run(
                legacy_database.db_query(
                    "SELECT status, reference FROM customer_wallet_deposits WHERE merchant_ref=:merchant_ref",
                    {"merchant_ref": merchant_ref},
                )
            )
            self.assertEqual(after_callback[0], ("CREDITED", "TRIPAY-WALLET-AMBIGUOUS"))
        finally:
            self.topup_routes._tripay_fees = original_quote_fee
            self.topup_routes.create_invoice = original_create_invoice

    def test_status_endpoint_returns_embedded_payment_metadata(self):
        from app import database as legacy_database

        asyncio.run(
            legacy_database.db_execute(
                """
                INSERT INTO topup (
                    id, phone, target_id, nominal, amount, payment_method, payment_status,
                    topup_status, invoice_url, payment_name, pay_code, pay_url, qr_url, qr_string,
                    tripay_payload, payment_expired_at, status_updated_at
                )
                VALUES (
                    'status-pay-1', '081200000003', 'target-3', 'ml_10k', 12000, 'QRIS', 'UNPAID',
                    'PENDING_PAYMENT', 'https://tripay.test/checkout', 'QRIS', 'PAY-123', '', 'https://tripay.test/qris.png', '000201010212',
                    :payload, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                """,
                {
                    "payload": json.dumps(
                        {
                            "instructions": [
                                {"title": "Bayar via QRIS", "steps": ["Buka e-wallet", "Scan QR", "Selesaikan pembayaran"]}
                            ]
                        }
                    )
                },
            )
        )

        response = self.client.get(
            "/topup/status-pay-1",
            headers={"X-Order-Access-Token": self.topup_routes._order_access_token("status-pay-1")},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["payment_name"], "QRIS")
        self.assertEqual(payload["pay_code"], "PAY-123")
        self.assertEqual(payload["qr_string"], "000201010212")
        self.assertTrue(payload["can_pay"])
        self.assertEqual(payload["payment_instructions"][0]["title"], "Bayar via QRIS")

    def test_public_active_promos_and_storefront_stats_ignore_expired_promos(self):
        admin_login = self.client.post(
            "/admin/login",
            json={"username": "admin", "password": "lixafa123"},
        )
        self.assertEqual(admin_login.status_code, 200)
        admin_token = admin_login.json()["token"]

        create_response = self.client.post(
            "/admin/api/promos",
            headers={"token": admin_token},
            json={
                "title": "Promo Expired Website",
                "code": "OLDWEB",
                "description": "Promo website lama",
                "badge": "Old",
                "rule_type": "price",
                "target_scope": "sku",
                "target_value": "old-sku",
                "discount_type": "percent",
                "discount_value": 10,
                "starts_at": "2020-01-01T00:00:00",
                "ends_at": "2020-01-02T00:00:00",
                "show_on_website": 1,
                "active": 1,
            },
        )
        self.assertEqual(create_response.status_code, 200)

        active_promos = self.client.get("/api/promos/active")
        self.assertEqual(active_promos.status_code, 200)
        self.assertEqual(active_promos.json()["promos"], [])

        storefront = self.client.get("/api/storefront/stats")
        self.assertEqual(storefront.status_code, 200)
        self.assertEqual(storefront.json()["active_promos"], 0)

    def test_promo_latest_page_lists_all_active_promos(self):
        admin_login = self.client.post(
            "/admin/login",
            json={"username": "admin", "password": "lixafa123"},
        )
        self.assertEqual(admin_login.status_code, 200)
        admin_token = admin_login.json()["token"]

        first = self.client.post(
            "/admin/api/promos",
            headers={"token": admin_token},
            json={
                "title": "PROMO MOBILE LEGENDS",
                "code": "ML100",
                "description": "diskon 100%",
                "badge": "Diskon",
                "cta_text": "Buka Detail",
                "cta_url": "https://old-domain.ngrok-free.app/p/promo-mobile-legends",
                "rule_type": "price",
                "target_scope": "sku",
                "target_value": "mlweek",
                "discount_type": "percent",
                "discount_value": 100,
                "max_discount": 50000,
                "starts_at": "2020-01-01T00:00:00",
                "ends_at": "2099-01-01T00:00:00",
                "show_on_website": 1,
                "active": 1,
            },
        )
        self.assertEqual(first.status_code, 200)

        second = self.client.post(
            "/admin/api/promos",
            headers={"token": admin_token},
            json={
                "title": "PROMO LAUNCHING",
                "code": "LXFA100",
                "description": "Promo pengguna baru",
                "badge": "Launch",
                "cta_text": "Topup Sekarang",
                "cta_url": "game:Free Fire",
                "rule_type": "price",
                "target_scope": "sku",
                "target_value": "ff50",
                "discount_type": "percent",
                "discount_value": 50,
                "max_discount": 25000,
                "starts_at": "2020-01-01T00:00:00",
                "ends_at": "2099-01-01T00:00:00",
                "show_on_website": 1,
                "active": 1,
            },
        )
        self.assertEqual(second.status_code, 200)

        active_promos = self.client.get("/api/promos/active")
        self.assertEqual(active_promos.status_code, 200)
        payload = active_promos.json()["promos"]
        self.assertEqual(len(payload), 2)
        self.assertTrue(any(promo["resolved_cta_url"] == "/p/promo-mobile-legends" for promo in payload))

        promo_page = self.client.get("/promo/latest", follow_redirects=False)
        self.assertEqual(promo_page.status_code, 200)
        self.assertIn("2 Promo Aktif", promo_page.text)
        self.assertEqual(promo_page.text.count('<footer id="footer">'), 1)
        self.assertIn("/web/css/lixafa.css", promo_page.text)
        self.assertIn('id="findOffer"', promo_page.text)
        self.assertIn("/web/js/offers.js", promo_page.text)
        self.assertNotIn("Website Promo", promo_page.text)
        self.assertIn("PROMO MOBILE LEGENDS", promo_page.text)
        self.assertIn("PROMO LAUNCHING", promo_page.text)
        self.assertIn('href="/#produk-section?provider=Free+Fire"', promo_page.text)
        self.assertIn('href="/p/promo-mobile-legends"', promo_page.text)

    def test_customer_wallet_order_support_and_notifications(self):
        register = self.client.post(
            "/api/customer/register",
            json={
                "name": "Customer Test",
                "phone": "081234567890",
                "email": "customer@test.local",
                "password": "customer123",
            },
        )
        self.assertEqual(register.status_code, 200)
        customer_token = register.json()["token"]

        wallet_before = self.client.get("/api/customer/wallet", headers={"customer-token": customer_token})
        self.assertEqual(wallet_before.status_code, 200)
        self.assertEqual(wallet_before.json()["balance"], 0)

        admin_token = self.admin_token()
        adjust = self.client.post(
            "/admin/api/customers/wallet-adjust",
            headers={"token": admin_token},
            json={
                "phone": "081234567890",
                "amount": 25000,
                "entry_type": "CREDIT",
                "note": "test topup saldo",
            },
        )
        self.assertEqual(adjust.status_code, 200)
        self.assertEqual(adjust.json()["balance"], 25000)

        wallet_order = self.client.post(
            "/topup",
            headers={"customer-token": customer_token},
            json={
                "phone": "081234567890",
                "target_id": "12345678",
                "nominal": "ml_10k",
                "method": "WALLET",
                "nickname": "Tester",
            },
        )
        self.assertEqual(wallet_order.status_code, 200)
        self.assertTrue(wallet_order.json()["wallet_paid"])

        wallet_after = self.client.get("/api/customer/wallet", headers={"customer-token": customer_token})
        self.assertEqual(wallet_after.status_code, 200)
        self.assertEqual(wallet_after.json()["balance"], 15000)

        history = self.client.get("/api/customer/orders", headers={"customer-token": customer_token})
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.json()["orders"][0]["payment_method"], "WALLET")
        self.assertEqual(history.json()["orders"][0]["payment_status"], "PAID")
        self.assertIn("product_name", history.json()["orders"][0])

        status = self.client.get(
            f"/topup/{wallet_order.json()['id']}",
            headers={"X-Order-Access-Token": wallet_order.json()["order_access_token"]},
        )
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["payment_method"], "WALLET")
        self.assertEqual(status.json()["amount"], 10000)
        self.assertTrue(status.json()["timeline"][1]["done"])

        ticket = self.client.post(
            "/api/support/tickets",
            headers={"customer-token": customer_token},
            json={
                "order_id": wallet_order.json()["id"],
                "subject": "Order test",
                "message": "Mohon cek order test",
            },
        )
        self.assertEqual(ticket.status_code, 200)

        tickets = self.client.get("/api/customer/tickets", headers={"customer-token": customer_token})
        self.assertEqual(tickets.status_code, 200)
        self.assertEqual(tickets.json()["tickets"][0]["subject"], "Order test")

        outbox = self.client.get("/admin/api/notification-outbox", headers={"token": admin_token})
        self.assertEqual(outbox.status_code, 200)
        self.assertGreaterEqual(len(outbox.json()), 2)

        refund = self.client.post(
            f"/admin/api/orders/{wallet_order.json()['id']}/refund",
            headers={"token": admin_token},
            json={"note": "refund test wallet"},
        )
        self.assertEqual(refund.status_code, 200)

        wallet_after_refund = self.client.get("/api/customer/wallet", headers={"customer-token": customer_token})
        self.assertEqual(wallet_after_refund.status_code, 200)
        self.assertEqual(wallet_after_refund.json()["balance"], 25000)


if __name__ == "__main__":
    unittest.main()
