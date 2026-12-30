"""Server-side admin sessions. Only the browser holds the session credential."""
import asyncio
import base64
import hashlib
import io
import re
import secrets
import time
from urllib.parse import urlsplit

import pyotp
import qrcode
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import HTTPException
from sqlalchemy import text

from app.database import db_query, db_transaction


def origin(cfg):
    if getattr(cfg, "admin_panel", False):
        return "https://panel." + urlsplit(cfg.app_base_url).hostname
    return cfg.app_base_url.rstrip("/")


def mfa_required(cfg):
    return cfg.app_env in ("staging", "production") or cfg.admin_panel or cfg.admin_totp_required


def cookie_name(cfg, name):
    return ("__Host-" if origin(cfg).startswith("https://") else "") + "lx_" + name


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


async def install(engine):
    async with engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS admin_factors (
            admin_id INTEGER PRIMARY KEY REFERENCES admin(id) ON DELETE CASCADE,
            secret TEXT NOT NULL, activated INTEGER NOT NULL DEFAULT 0,
            pending_until BIGINT NOT NULL, last_step BIGINT NOT NULL DEFAULT -1
        )"""))
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS admin_sessions (
            id TEXT PRIMARY KEY, admin_id INTEGER NOT NULL REFERENCES admin(id) ON DELETE CASCADE,
            credential TEXT NOT NULL UNIQUE, device TEXT NOT NULL, label TEXT NOT NULL,
            address TEXT NOT NULL, issued BIGINT NOT NULL, expires BIGINT NOT NULL,
            ended BIGINT, new_device INTEGER NOT NULL, seen INTEGER NOT NULL DEFAULT 0,
            mfa INTEGER NOT NULL
        )"""))
        await conn.execute(text("""CREATE INDEX IF NOT EXISTS admin_session_history
            ON admin_sessions(admin_id, issued DESC)"""))


def _device(request):
    ua = request.headers.get("user-agent", "")[:512]
    browser = next((label for term, label in (
        ("Edg/", "Edge"), ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"),
        ("Chrome/", "Chrome"), ("CriOS/", "Chrome"), ("Safari/", "Safari")
    ) if term in ua), "Browser")
    system = next((name for name in ("iPhone", "iPad", "Android", "Windows", "Mac", "Linux")
                   if name in ua), "lainnya")
    return f"{browser} · {system}"


def _qr(uri):
    out = io.BytesIO()
    qrcode.make(uri, box_size=5).save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


async def _verify_factor(conn, cfg, uid, username, otp, now):
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
               info=f"lixafa/admin-totp/{uid}/v1".encode()).derive(cfg.secret_key.encode())
    cipher = Fernet(base64.urlsafe_b64encode(key))
    row = (await conn.execute(text(
        "SELECT secret, activated, pending_until FROM admin_factors WHERE admin_id=:id"
    ), {"id": uid})).first()
    if not row or (not row.activated and now >= row.pending_until):
        secret = pyotp.random_base32()
        await conn.execute(text("""INSERT INTO admin_factors(admin_id,secret,pending_until)
            VALUES (:id,:secret,:expires) ON CONFLICT(admin_id) DO UPDATE SET
            secret=excluded.secret, pending_until=excluded.pending_until WHERE admin_factors.activated=0"""),
            {"id": uid, "secret": cipher.encrypt(secret.encode()).decode(), "expires": now + 300})
        uri = pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="LIXAFA Admin")
        return {"step": "enroll", "qr": await asyncio.to_thread(_qr, uri), "key": secret}
    if not otp:
        return {"step": "verify"}
    try:
        totp = pyotp.TOTP(cipher.decrypt(row.secret.encode()).decode())
    except InvalidToken:
        raise HTTPException(503, "Kunci verifikasi tidak tersedia. Hubungi pengelola VPS.") from None
    for step in (now // 30, now // 30 - 1, now // 30 + 1):
        if secrets.compare_digest(totp.at(step * 30), otp):
            updated = await conn.execute(text("""UPDATE admin_factors SET activated=1,last_step=:step
                WHERE admin_id=:id AND last_step<:step AND secret=:secret"""),
                {"id": uid, "step": step, "secret": row.secret})
            if updated.rowcount == 1:
                return None
            break
    raise HTTPException(401, "Kode salah atau sudah dipakai. Coba kode berikutnya.")


async def issue(request, response, cfg, uid, password_hash, payload):
    token = secrets.token_urlsafe(32)
    lifetime = min(480, cfg.jwt_access_token_expire_minutes) * 60
    device = request.cookies.get(cookie_name(cfg, "device"), "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", device):
        device = secrets.token_urlsafe(32)
    async with db_transaction() as conn:
        # Serialize enrollments, password changes and parallel attempts for this account.
        lock = " FOR UPDATE" if conn.dialect.name == "postgresql" else ""
        account = (await conn.execute(text(
            "SELECT password,active FROM admin WHERE id=:id" + lock), {"id": uid})).first()
        if not account or not account.active or account.password != password_hash:
            raise HTTPException(401, "Silakan masuk ulang.")
        now = int(time.time())
        if mfa_required(cfg):
            challenge = await _verify_factor(conn, cfg, uid, payload.username, payload.otp, now)
            if challenge:
                return challenge
        known = await conn.scalar(text("""SELECT 1 FROM admin_sessions WHERE admin_id=:id
            AND device=:device AND issued>:since LIMIT 1"""),
            {"id": uid, "device": digest(device), "since": now - 90 * 86400})
        previous = request.cookies.get(cookie_name(cfg, "admin"))
        if previous:
            await conn.execute(text("UPDATE admin_sessions SET ended=:now WHERE credential=:key AND ended IS NULL"),
                               {"now": now, "key": digest(previous)})
        await conn.execute(text("""INSERT INTO admin_sessions
            (id,admin_id,credential,device,label,address,issued,expires,new_device,mfa)
            VALUES (:sid,:uid,:credential,:device,:label,:address,:now,:expires,:new,:mfa)"""),
            dict(sid=secrets.token_hex(16), uid=uid, credential=digest(token), device=digest(device),
                 label=_device(request), address=request.client.host if request.client else "-",
                 now=now, expires=now+lifetime, new=int(not known), mfa=int(mfa_required(cfg))))
        await conn.execute(text("DELETE FROM admin_sessions WHERE admin_id=:id AND expires<:cutoff"),
                           {"id": uid, "cutoff": now - 90 * 86400})
    # Non-browser clients in local tests use the legacy token header only.
    if not mfa_required(cfg) and not request.headers.get("origin"):
        return {"token": token, "access_token": token}
    for name, value, age in (("admin", token, lifetime), ("device", device, 90 * 86400)):
        response.set_cookie(cookie_name(cfg, name), value, max_age=age, path="/", httponly=True,
                            secure=origin(cfg).startswith("https://"), samesite="strict")
    return {}


async def authenticate(request, cfg):
    token = request.cookies.get(cookie_name(cfg, "admin"))
    if not token and not mfa_required(cfg):
        token = request.headers.get("token")
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise HTTPException(401, "Silakan masuk ke akun admin.")
    rows = await db_query("""SELECT a.id,a.username,a.role,a.permissions,a.active,a.created_at,a.updated_at,s.id
        FROM admin_sessions s JOIN admin a ON a.id=s.admin_id
        WHERE s.credential=:key AND s.expires>:now AND s.ended IS NULL AND s.mfa=:mfa""",
        {"key": digest(token), "now": int(time.time()), "mfa": int(mfa_required(cfg))})
    if not rows or not rows[0][4]:
        raise HTTPException(401, "Sesi admin berakhir. Silakan masuk kembali.")
    return rows[0]


async def history(admin):
    now = int(time.time())
    where = "" if admin["role"] == "owner" else " AND a.id=:uid"
    rows = await db_query("""SELECT s.id,a.username,s.label,s.address,s.issued,s.expires,s.ended,
        s.new_device,s.seen FROM admin_sessions s JOIN admin a ON a.id=s.admin_id
        WHERE s.issued>:since""" + where + """
        ORDER BY CASE WHEN s.ended IS NULL AND s.expires>:now THEN 0 ELSE 1 END,
        s.issued DESC LIMIT 200""", {"uid": admin["id"], "since": now-90*86400, "now": now})
    return [dict(id=sid, username=user, device=label, address=address, issued=issued,
                 current=sid == admin["session_id"], active=ended is None and expiry>now,
                 new_device=bool(new), unread=bool(new and not seen))
            for sid,user,label,address,issued,expiry,ended,new,seen in rows]
