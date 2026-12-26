"""Opt-in DANA QRIS MPM. No fallback after a request may have reached DANA."""

import asyncio
import base64
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import httpx
import qrcode
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.core.settings import settings
from app.services.finance import WIB, ceildiv

GENERATE = "/v1.0/qr/qr-mpm-generate.htm"
QUERY = "/rest/v1.1/debit/status"


def configured():
    # Sandbox confirmations must never fund production orders.
    return bool(
        settings.dana_environment
        == ("production" if settings.is_production else "sandbox")
        and (
            settings.is_production
            or (
                settings.app_env in {"test", "development"}
                and not settings.digiflazz_transaction_send_enabled
            )
        )
        and settings.dana_merchant_id
        and settings.dana_store_id
        and settings.dana_partner_id
        and settings.dana_channel_id
        and settings.dana_private_key.get_secret_value()
    )


def enabled():
    return (
        configured()
        and settings.dana_qris_enabled
        and settings.dana_fee_bps is not None
    )


def fee(amount):
    return settings.dana_fee_flat + ceildiv(settings.dana_fee_bps * amount, 10000)


def signed_headers(path, raw, *, account=None):
    account = settings if account is None else account
    timestamp = datetime.now(WIB).isoformat(timespec="seconds")
    pem = account.dana_private_key.get_secret_value().replace("\\n", "\n")
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise ValueError("Kunci merchant DANA tidak valid")
    message = f"POST:{path}:{sha256(raw).hexdigest()}:{timestamp}".encode()
    signature = key.sign(message, padding.PKCS1v15(), hashes.SHA256())
    return {
        "Content-Type": "application/json",
        "X-PARTNER-ID": account.dana_partner_id,
        "X-EXTERNAL-ID": uuid4().hex,
        "CHANNEL-ID": account.dana_channel_id,
        "X-TIMESTAMP": timestamp,
        "X-SIGNATURE": base64.b64encode(signature).decode(),
    }


async def request(path, body):
    if not configured():
        raise RuntimeError("Konfigurasi DANA tidak tersedia")
    host = (
        "https://api.saas.dana.id"
        if settings.is_production
        else "https://api.sandbox.dana.id"
    )
    raw = json.dumps(body, separators=(",", ":")).encode()
    headers = await asyncio.to_thread(signed_headers, path, raw)
    async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        response = await client.post(host + path, content=raw, headers=headers)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Respons DANA tidak sesuai format")
        return data


def render(value, amount):
    # Reject static, foreign-currency and wrong-amount codes before presentation.
    buf = value.encode()
    fields = {}
    while buf:
        if len(buf) < 4 or not buf[:4].isdigit():
            raise ValueError("Format QR tidak valid")
        size = int(buf[2:4])
        if len(buf) < 4 + size or buf[:2] in fields:
            raise ValueError("Kolom QR tidak valid")
        fields[buf[:2]] = buf[4 : 4 + size]
        buf = buf[4 + size :]
    if (
        fields.get(b"01") != b"12"
        or fields.get(b"53") != b"360"
        or Decimal(fields[b"54"].decode()) != amount
    ):
        raise ValueError("Nominal QR tidak sesuai")
    png = BytesIO()
    qrcode.make(value).save(png, format="PNG")
    return "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()


async def invoice(**args):
    if not enabled():
        raise RuntimeError("DANA QRIS nonaktif")
    return await _invoice(settings, request, args)


async def _invoice(account, send, args):
    oid = args["order_id"]
    amount = args["amount"]
    data = await send(
        GENERATE,
        {
            "merchantId": account.dana_merchant_id,
            "storeId": account.dana_store_id,
            "partnerReferenceNo": oid,
            "amount": {"value": f"{amount}.00", "currency": "IDR"},
            "validityPeriod": datetime.fromtimestamp(
                args["expired_time"], WIB
            ).isoformat(timespec="seconds"),
            "additionalInfo": {
                "terminalSource": "MER",
                "envInfo": {
                    "sourcePlatform": "IPG",
                    "terminalType": "SYSTEM",
                    "orderTerminalType": "WEB",
                },
            },
        },
    )
    if (
        data.get("responseCode") != "2004700"
        or data.get("partnerReferenceNo", oid) != oid
    ):
        raise ValueError("Perlu konfirmasi DANA")
    qr = data["qrContent"]
    png = await asyncio.to_thread(render, qr, amount)
    ref = data.get("referenceNo") or oid
    return {
        "_gateway": "DANA",
        "reference": ref,
        "qr_string": qr,
        "qr_url": png,
        "payment_name": "QRIS DANA",
        "expired_time": args["expired_time"],
        "raw": {
            "reference": ref,
            "merchant_ref": oid,
            "amount": amount,
            "gateway": "DANA",
        },
        "_invoice_outcome": "SUCCESS",
    }


async def query(oid, ref, amount):
    return await _query(settings, request, oid, ref, amount)


async def _query(account, send, oid, ref, amount):
    body = {
        "originalPartnerReferenceNo": oid,
        "merchantId": account.dana_merchant_id,
        "serviceCode": "47",
        "amount": {"currency": "IDR", "value": f"{amount}.00"},
        "additionalInfo": {},
    }
    if ref and ref != oid:
        body["originalReferenceNo"] = ref
    data = await send(QUERY, body)
    value = data.get("transAmount") or {}
    if (
        data.get("responseCode") != "2005500"
        or data.get("originalPartnerReferenceNo") != oid
        or data.get("serviceCode") != "47"
        or data.get("merchantId", account.dana_merchant_id)
        != account.dana_merchant_id
        or (ref and ref != oid and data.get("originalReferenceNo") != ref)
    ):
        return {}
    status = {"00": "PAID", "01": "UNPAID", "02": "PAID", "05": "FAILED", "07": "FAILED"}.get(
        data.get("latestTransactionStatus"), ""
    )
    if status == "PAID":
        try:
            if (
                value.get("currency") != "IDR"
                or Decimal(str(value.get("value"))) != amount
            ):
                return {}
        except (InvalidOperation, AttributeError):
            return {}
    return {
        "reference": ref or data.get("originalReferenceNo") or oid,
        "merchant_ref": oid,
        "amount": amount,
        "status": status,
        "gateway": "DANA",
    }
