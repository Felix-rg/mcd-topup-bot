"""Owner-only changes. Never accept an endpoint or arbitrary setting from the browser."""
import asyncio
import json
import logging
from datetime import datetime, timezone

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from sqlalchemy import text

from app.core import connections as vault
from app.core.settings import settings
from app.services import admin_security
from app.database import db_query, db_transaction
from app.security import verify_password
from app.services import catalog_automation, provider_profiles, api_builder
from app.services.digiflazz_service import _sign


async def validate(provider, fields):
    if not isinstance(fields, dict) or set(fields) != set(vault.FIELDS[provider]):
        raise HTTPException(400, "Isi seluruh kolom akun baru.")
    if any(not isinstance(v, str) or not v.strip() or len(v) > 12000 for v in fields.values()):
        raise HTTPException(400, "Kredensial kosong atau terlalu panjang.")
    values = {k: v.strip() for k, v in fields.items()}
    if any(not v.isprintable() for k, v in values.items() if k != "dana_private_key"):
        raise HTTPException(400, "Periksa karakter pada kredensial.")
    if provider == "dana":
        try:
            pem = values["dana_private_key"].replace("\\n", "\n")
            key = await asyncio.to_thread(serialization.load_pem_private_key, pem.encode(), None)
            if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
                raise ValueError
        except Exception:
            raise HTTPException(400, "Periksa format kunci privat DANA.") from None
        if settings.dana_environment not in ("", "production"):
            raise HTTPException(409, "Lingkungan DANA di server belum production.")
        if not settings.dana_environment or not settings.dana_qris_enabled or settings.dana_fee_bps is None:
            return values, "Format kunci valid. DANA belum aktif. Periksa lingkungan, izin dan tarif server."
        return values, "Format kunci DANA valid. Koneksi merchant belum diuji."
    if provider == "tripay":
        if settings.resolved_tripay_base_url != "https://tripay.co.id/api" or values["tripay_api_key"].upper().startswith("DEV-"):
            raise HTTPException(409, "Gunakan endpoint dan akun produksi Tripay.")
    elif settings.digiflazz_base_url.rstrip("/") != "https://api.digiflazz.com/v1":
        raise HTTPException(409, "Endpoint produksi Digiflazz diperlukan.")
    elif not settings.digiflazz_balance_watch_enabled:
        return values, "Format lengkap. Cek saldo dimatikan di server, kredensial belum terverifikasi."
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            if provider == "tripay":
                response = await client.get(settings.resolved_tripay_base_url + "/merchant/payment-channel",
                                            headers={"Authorization": "Bearer " + values["tripay_api_key"]})
                ok = response.is_success and response.json().get("success") is True
            else:
                user = values["digiflazz_username"]
                response = await client.post(settings.digiflazz_base_url.rstrip("/") + "/cek-saldo",
                    json={"cmd": "deposit", "username": user, "sign": _sign(user, values["digiflazz_api_key"], "depo")})
                ok = response.is_success and response.json()["data"].get("deposit") is not None
    except Exception:
        ok = False
    if not ok:
        raise HTTPException(409, "Tes API gagal. Periksa kredensial, koneksi dan IP VPS. Akun lama tetap.")
    return values, "API baca merespons. Kunci callback dan transaksi belum diuji."


async def ensure_idle(conn, provider):
    if vault.orders or await conn.scalar(text("""SELECT 1 FROM topup
        WHERE payment_status IN ('UNPAID','PENDING','PROCESSING')
        OR (payment_status='PAID' AND COALESCE(topup_status,'') NOT IN ('SUCCESS','REFUNDED'))
        OR (payment_status IN ('CANCELED','CANCELLED') AND NULLIF(payment_reference,'') IS NOT NULL
            AND COALESCE(refund_status,'') NOT IN ('CANCEL_CONFIRMED','REFUNDED'))
        OR provider_outcome='SENT_UNKNOWN' OR payment_creation_outcome='SENT_UNKNOWN'
        LIMIT 1""")):
        raise HTTPException(409, "Masih ada pesanan terbuka atau belum tuntas. Periksa transaksi dulu.")
    if provider == "tripay" and await conn.scalar(text("SELECT 1 FROM customer_open_payments WHERE active=1 LIMIT 1")):
        raise HTTPException(409, "Masih ada kode pembayaran isi saldo aktif di Tripay.")


async def manage(request, admin):
    if not vault.status(settings)["enabled"] or admin["role"] != "owner":
        raise HTTPException(403, "Hanya owner di VPS yang dapat mengatur akun.")
    if len(settings.secret_key.strip()) < 32 or settings.secret_key == settings.jwt_secret_key:
        raise HTTPException(409, "Konfigurasi kunci server belum siap.")
    if request.headers.get("origin") != admin_security.origin(settings) or not settings.app_base_url.startswith("https://"):
        raise HTTPException(403, "Buka dashboard melalui alamat HTTPS resmi APP_BASE_URL.")
    try:
        raw = await request.body()
        data = json.loads(raw) if len(raw) <= 24000 else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("password"), str):
        raise HTTPException(400, "Lengkapi formulir.")
    row = await db_query("SELECT password FROM admin WHERE id=:id AND active=1", {"id": admin["id"]})
    if not row or not await asyncio.to_thread(verify_password, data["password"], row[0][0]):
        raise HTTPException(403, "Password owner salah.")
    action, provider = data.get("action"), data.get("provider")
    if action == "sandbox":
        from app.services.payment_sandbox import run
        return await run(data, settings, admin["id"])
    if action not in ("trial_on","trial_off","read_profile", "pause", "resume", "save", "remove", "test", *provider_profiles.ACTIONS):
        raise HTTPException(400, "Tindakan tidak tersedia.")
    async with vault.lock:
        current = vault.state
        if data.get("revision") != current["revision"]:
            raise HTTPException(409, "Pengaturan berubah. Muat ulang dahulu.")
        if action == "read_profile":
            key = data.get("id")
            profile = current.get("profiles", {}).get(key) if isinstance(key, str) else None
            if not profile or profile.get("sandbox") or profile["adapter"] != "custom":
                raise HTTPException(404, "Profil tidak ditemukan.")
            try:
                result = await asyncio.wait_for(api_builder.read(profile, data.get("operation")), timeout=12)
            except asyncio.TimeoutError:
                raise HTTPException(504, "Waktu tunggu API habis.") from None
            return {"result": result}
        new = {**current, "accounts": dict(current["accounts"]), "revision": current["revision"] + 1}
        message = "Pengaturan tersimpan."
        profile = None
        original_action = action
        if action in provider_profiles.ACTIONS:
            key, profile = provider_profiles.modify(new, data)
            if profile.get("sandbox"):
                new["sandbox"] = {k:v for k,v in current.get("sandbox",{}).items() if k != key}
            provider = profile["adapter"]
            action = {"use_profile": "save", "test_profile": "test", "detach_profile": "remove"}.get(action, "profile")
            message = "Profil dihapus." if original_action == "delete_profile" else "Profil tersimpan. Belum dipakai untuk transaksi."
        if action in ("trial_on","trial_off"):
            from secrets import token_hex
            if vault.orders:
                raise HTTPException(409, "Ada checkout berjalan. Tunggu sampai selesai.")
            provider = "storefront"
            new["trial"] = token_hex(16) if action=="trial_on" else ""
            if action=="trial_on" and settings.checkout_enabled:
                new["paused"] = True
        elif action == "profile":
            pass
        elif action in ("pause", "resume"):
            provider = "checkout"
            if action == "resume":
                if current.get("trial"):
                    raise HTTPException(409,"Matikan mode uji sebelum membuka checkout.")
                if not settings.checkout_enabled or not all(getattr(settings, k) for p in ("tripay","digiflazz") for k in vault.FIELDS[p]):
                    raise HTTPException(409, "Checkout server belum aktif atau akun utama belum lengkap.")
            new["paused"] = action == "pause"
        else:
            if not isinstance(provider, str) or provider not in vault.FIELDS:
                raise HTTPException(400, "Integrasi belum didukung.")
            if action != "remove":
                values, message = await validate(provider, profile["fields"] if profile else data.get("fields"))
                if action == "test":
                    return {"message": message}
            else:
                values = None
            if settings.accepts_orders:
                raise HTTPException(409, "Jeda checkout dahulu.")
            selected = new["selected"] = dict(current.get("selected", {}))
            selected.pop(provider, None)
            if profile and values:
                selected[provider] = key
            new["accounts"][provider] = values
        async with db_transaction() as conn:
            if action in ("save", "remove"):
                await ensure_idle(conn, provider)
            if action in ("save", "remove") and provider == "digiflazz":
                catalog = await catalog_automation._state(conn, True)
                if catalog["enabled"] or catalog["sync_enabled"] or catalog["fetch_id"]:
                    raise HTTPException(409, "Matikan penjualan dan sinkronisasi katalog, lalu tunggu pengambilan selesai.")
                new["previous_catalog"] = str(catalog["source_at"])
                new["paused"] = True
            if action == "resume":
                from app.services.readiness import check_release
                issues = await check_release(conn, settings)
                if issues:
                    raise HTTPException(409, "Checkout tetap dijeda. " + " ".join(issues))
            if action == "resume" and "previous_catalog" in new:
                catalog = await catalog_automation._state(conn, True)
                if not catalog["source_at"] or new["previous_catalog"] == str(catalog["source_at"]):
                    raise HTTPException(409, "Ambil harga baru dari Digiflazz sebelum melanjutkan checkout.")
                del new["previous_catalog"]
            new["last"] = dict(actor=admin["id"], action=original_action, provider=provider,
                               at=datetime.now(timezone.utc).isoformat())
            # The tiny atomic replace and in-memory switch must not be separated by cancellation.
            try:
                vault.save(settings.secret_key, new)
            except OSError:
                raise HTTPException(503, "Volume akun tidak dapat ditulis.") from None
            vault.apply(settings, new)
            logging.getLogger(__name__).info("Provider account changed %s", new["last"])
    if action in ("trial_on","trial_off"):
        from app.routes.trial import switch_response
        return switch_response(action=="trial_on")
    return {"message": message}
