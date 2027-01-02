"""Isolated browser-like login test. No production account or external calls."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx
import pyotp


def test_admin_security(tmp_path):
    env = dict(os.environ, APP_ENV="test", DATABASE_URL="sqlite+aiosqlite:///" + str(tmp_path / "auth.sqlite"),
               ADMIN_PANEL="true", APP_BASE_URL="https://shop.test", DEFAULT_ADMIN_USERNAME="owner",
               DEFAULT_ADMIN_PASSWORD="local-test-owner", PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    subprocess.run([sys.executable, __file__], env=env, check=True, timeout=60)


async def scenario():
    from sqlalchemy.engine import make_url
    url = make_url(os.environ["DATABASE_URL"])
    assert os.environ["APP_ENV"] == "test" and (url.database.endswith("/auth.sqlite") or
            (url.host == "127.0.0.1" and url.database == "admin_security_test"))
    from app import app, database as db
    from app.core.database import get_engine
    from app.services import admin_security

    await db.init_db()
    await admin_security.install(get_engine())
    base = "https://panel.shop.test"
    credentials = {"username": "owner", "password": "local-test-owner"}
    def browser(host=base):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=host, headers={"Origin":host})

    async with browser("https://shop.test") as shop, browser() as a, browser() as b:
        assert (await shop.get("/admin")).status_code == 404
        assert (await shop.get("/admin/api/me")).status_code == 404
        assert (await shop.get("/web/admin-dashboard.html")).status_code == 404
        assert (await a.get("/web/admin.html")).status_code == 404
        assert (await a.get("/admin-dashboard")).status_code == 303
        assert (await a.post("/admin/login", json=credentials, headers={"Origin":"https://shop.test"})).status_code == 403
        enrolled = await a.post("/admin/login", json=credentials)
        assert enrolled.json()["step"] == "enroll" and not a.cookies
        assert enrolled.json()["qr"].startswith("data:image/png;base64,")
        assert enrolled.headers["cache-control"] == "no-store"
        assert (await a.get("/admin/api/me")).status_code == 401
        totp = pyotp.TOTP(enrolled.json()["key"])
        bad = next(str(n) for n in range(100000, 100004) if not totp.verify(str(n), valid_window=1))
        assert (await a.post("/admin/login", json=dict(credentials, otp=bad))).status_code == 401
        code = totp.now()
        login = await a.post("/admin/login", json=dict(credentials, otp=code))
        assert login.status_code == 200 and "token" not in login.json() and "access_token" not in login.json()
        assert all(part in login.headers["set-cookie"] for part in ("HttpOnly","Secure","SameSite=strict","__Host-lx_admin"))
        assert (await a.get("/admin-dashboard")).status_code == 200
        assert (await b.post("/admin/login", json=credentials)).json() == {"step":"verify"}
        assert (await b.post("/admin/login", json=dict(credentials, otp=code))).status_code == 401
        assert (await a.post("/admin/logout", headers={"Origin":"https://shop.test"})).status_code == 403
        first = (await a.get("/admin/api/sessions")).json()["sessions"][0]
        assert first["unread"] and first["current"]
        assert (await a.post("/admin/api/sessions/seen", json=[first["id"]])).status_code == 200
        assert not (await a.get("/admin/api/sessions")).json()["sessions"][0]["unread"]
        staff = {"username":"staff","password":"local-test-staff"}
        assert (await a.post("/admin/api/admins", json=dict(staff, role="support"))).status_code == 200
        setup = (await b.post("/admin/login", json=staff)).json()
        assert (await b.post("/admin/login", json=dict(staff, otp=pyotp.TOTP(setup["key"]).now()))).status_code == 200
        rows = (await b.get("/admin/api/sessions")).json()["sessions"]
        assert len(rows) == 1 and rows[0]["username"] == "staff"
        assert (await b.delete("/admin/api/sessions/" + first["id"])).status_code == 404
        assert (await b.post("/admin/api/sessions/seen", json=[first["id"]])).status_code == 403
        assert (await a.delete("/admin/api/sessions/" + rows[0]["id"])).status_code == 200
        assert (await b.get("/admin/api/me")).status_code == 401
        old = a.cookies.get("__Host-lx_admin")
        assert (await a.post("/admin/logout")).status_code == 200
        assert (await a.get("/admin-dashboard", headers={"Cookie":"__Host-lx_admin=" + old})).status_code == 303
        assert (await a.get("/admin/api/me", headers={"token":old})).status_code == 401
        # A password change invalidates the session without removing the second factor.
        from app.main import _rate_limit_buckets
        _rate_limit_buckets.clear()
        future = totp.at(int(time.time()) + 30)
        assert (await a.post("/admin/login", json=dict(credentials, otp=future))).status_code == 200
        assert (await a.get("/admin/api/me")).status_code == 200
        me = (await a.get("/admin/api/me")).json()
        assert me["storefront_origin"] == "https://shop.test"
        assert (await a.put(f"/admin/api/admins/{me['id']}", json={"password":"new-local-test-pass"})).status_code == 200
        assert (await a.get("/admin/api/me")).status_code == 401
        assert (await a.post("/admin/login", json=credentials)).status_code == 401
        assert (await a.post("/admin/login", json=dict(credentials,password="new-local-test-pass"))).json() == {"step":"verify"}
    await get_engine().dispose()


if __name__ == "__main__":
    asyncio.run(scenario())
