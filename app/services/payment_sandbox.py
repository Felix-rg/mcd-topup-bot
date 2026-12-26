"""Owner sandbox. No production order, wallet, notification or fulfillment writes."""

import asyncio
import hmac
import json
import os
import re
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import SecretStr

from app.core import connections as vault
from app.services import api_builder, dana_qris, tripay_service

TRIPAY = "https://tripay.co.id/api-sandbox"
DANA = "https://api.sandbox.dana.id"
CALLBACK = "/sandbox/tripay/callback"
LOCK = asyncio.Lock()
TERMINAL = {"PAID", "FAILED", "EXPIRED", "SUCCESS"}
PUBLIC = (
    "id",
    "reference",
    "status",
    "amount",
    "total",
    "method",
    "callback",
    "link",
    "pay_code",
)


def check(valid, message="Data sandbox tidak cocok. Periksa akun dan parameter uji."):
    if not valid:
        raise HTTPException(409, message)


def public_state(state):
    result = {}
    for key, entry in state.get("sandbox", {}).items():
        if not entry:
            continue
        row = entry.get("invoice", {})
        result[key] = {
            "channels": entry.get("channels", []),
            "invoice": {k: row[k] for k in PUBLIC if k in row},
        }
    return result


def store(settings, key, entry, actor):
    current = vault.state
    boxes = dict(current.get("sandbox", {}))
    if entry:
        boxes[key] = entry
    else:
        boxes.pop(key, None)
    updated = {**current, "sandbox": boxes, "sandbox_actor": actor}
    try:
        vault.save(settings.secret_key, updated)
    except OSError:
        raise HTTPException(
            503, "Gagal menyimpan hasil uji. Periksa panel sandbox sebelum mengulang."
        ) from None
    current.update(updated)


async def send(method, url, **kwargs):
    async with httpx.AsyncClient(
        timeout=10, trust_env=False, follow_redirects=False
    ) as client:
        async with client.stream(method, url, **kwargs) as response:
            check(
                response.is_success,
                f"Sandbox menolak permintaan (HTTP {response.status_code}). Periksa kredensial dan metode uji.",
            )
            raw = bytearray()
            async for part in response.aiter_bytes():
                check(len(raw) + len(part) <= 1048576, "Respons sandbox terlalu besar.")
                raw.extend(part)
    data = json.loads(raw)
    check(isinstance(data, dict), "Format respons sandbox tidak sesuai.")
    return data


async def tripay(fields, path, payload=None):
    headers = {"Authorization": "Bearer " + fields["tripay_api_key"]}
    if payload is None:
        reply = await send("GET", TRIPAY + path, headers=headers)
    else:
        reply = await send("POST", TRIPAY + path, headers=headers, json=payload)
    check(
        reply.get("success") is True,
        "Tripay Sandbox menolak data. Periksa merchant, kunci dan metode.",
    )
    return reply["data"]


async def customer_fee(fields, method, amount):
    try:
        reply = await send(
            "GET",
            TRIPAY + "/merchant/fee-calculator",
            params={"code": method, "amount": amount},
            headers={"Authorization": "Bearer " + fields["tripay_api_key"]},
        )
        if reply.get("success") is True:
            fee = tripay_service.channel_fee_result(reply, method, amount)
            if fee is not None:
                return fee.customer_fee
    except (HTTPException, httpx.HTTPError, ValueError):
        pass
    raise HTTPException(
        409,
        "Biaya pelanggan belum dikonfirmasi Tripay. Cek metode dan nominal, lalu coba lagi.",
    )


def payment_details(reply):
    code = str(reply.get("pay_code") or "").strip()
    instructions = reply.get("instructions")
    return dict(
        pay_code=code if code.isprintable() and len(code) <= 160 else "",
        payment_instructions=instructions if isinstance(instructions, list) else [],
        expired_time=reply.get("expired_time") or reply.get("expired_at"),
    )


def channel_icons(items):
    return {
        i["code"].upper(): url
        for i in items
        if isinstance(i, dict)
        and isinstance(i.get("code"), str)
        and i.get("active")
        and (url := tripay_service.provider_image(i.get("icon_url") or i.get("icon")))
    }


def credentials(key, fields, settings):
    check(isinstance(fields, dict) and set(fields) == set(vault.FIELDS[key]))
    check(
        all(
            isinstance(v, str) and v.strip() and len(v) <= 12000
            for v in fields.values()
        )
    )
    fields = {k: v.strip() for k, v in fields.items()}
    check(
        all(
            v.isascii() and v.isprintable()
            for k, v in fields.items()
            if k != "dana_private_key"
        )
    )
    for k, v in fields.items():
        if k.endswith(("_api_key", "_private_key")):
            live = getattr(settings, k, None)
            live = live.get_secret_value() if isinstance(live, SecretStr) else live
            check(
                not live or v != live.strip(),
                "Gunakan kunci sandbox yang berbeda dari akun produksi.",
            )
    if key == "tripay":
        check(
            fields["tripay_api_key"].startswith("DEV-"),
            "Gunakan API key sandbox Tripay berawalan DEV-.",
        )
    return fields


def dana(fields):
    account = SimpleNamespace(
        **{**fields, "dana_private_key": SecretStr(fields["dana_private_key"])}
    )

    async def transport(path, body):
        check(path in (dana_qris.GENERATE, dana_qris.QUERY))
        raw = json.dumps(body, separators=(",", ":")).encode()
        headers = await asyncio.to_thread(
            dana_qris.signed_headers, path, raw, account=account
        )
        return await send("POST", DANA + path, content=raw, headers=headers)

    return account, transport


def valid_link(value):
    return isinstance(value, str) and re.fullmatch(
        r"https://(?:(?:payment|sandbox)\.)?tripay\.co\.id/(?:sandbox/)?checkout/[A-Za-z0-9_-]+",
        value,
    )


def verify_tripay(row, data):
    check(
        data.get("merchant_ref") == row["id"]
        and data.get("reference") == row["reference"]
        and tripay_service.paid_total(data) == row["total"],
        "Identitas atau nominal tagihan sandbox berbeda.",
    )
    return data["status"]


async def custom(profile, op, row):
    plan = profile["plans"].get(op)
    check(
        plan is not None, "Lengkapi pemetaan tagihan dan status di Visual API Builder."
    )
    url = profile["url"].rstrip("/") + plan["path"]
    host = urlsplit(url).hostname or ""
    check(
        url in os.getenv("LIXAFA_SANDBOX_URLS", "").split()
        and urlsplit(url).port in (443, None)
        and re.search(r"(^|[.-])(sandbox|test|staging|dev|uat)([.-]|$)", host)
        and not host.endswith(("tripay.co.id", "dana.id")),
        "URL sandbox belum diizinkan. Gunakan host uji dan daftarkan alamat lengkap di LIXAFA_SANDBOX_URLS.",
    )
    check(op != "invoice" or plan["method"] == "POST", "Gunakan POST untuk tagihan.")
    check(
        "reference" in plan["params"].values()
        and (op != "invoice" or "amount" in plan["params"].values()),
        "Petakan nomor pesanan untuk status dan tagihan, serta nominal untuk tagihan.",
    )
    values = dict(
        reference=row["id"],
        amount=row["amount"],
        method=row["method"],
        customer="LIXAFA TEST",
        sku="TEST",
    )
    check(
        all(k in values for k in plan["params"].values()),
        "Callback khusus belum didukung. Gunakan cek status.",
    )
    params = {k: values[v] for k, v in plan["params"].items()}
    fields = profile["fields"]
    headers = {name: fields[k] for name, k in plan.get("headers", {}).items()}
    if plan["auth"] == "bearer":
        headers["Authorization"] = "Bearer " + fields[plan["key"]]
    elif plan["auth"] == "api-key":
        headers["X-API-Key"] = fields[plan["key"]]
    check(
        all(
            v.isascii() and v.isprintable() and len(v) <= 2048 for v in headers.values()
        )
    )
    data = await send(
        plan["method"],
        url,
        headers=headers,
        **{"params" if plan["method"] == "GET" else "json": params},
    )
    result = api_builder.extract(data, plan["mapping"])
    value = str(result["reference" if op == "invoice" else "status"])
    check(
        not any(
            secret == value or (len(secret) >= 8 and secret in value)
            for secret in fields.values()
        )
    )
    return value


async def perform(data, settings, actor):
    key, op = data.get("provider"), data.get("operation")
    check(
        isinstance(key, str) and op in ("test", "save", "remove", "invoice", "status")
    )
    state = vault.state
    check(
        data.get("revision") == state["revision"],
        "Muat ulang dashboard sebelum melanjutkan.",
    )
    box = state.get("sandbox", {}).get(key, {})
    if op in ("invoice", "remove", "save"):
        check(
            data.get("id") == box.get("invoice", {}).get("id"),
            "Tagihan berubah. Muat ulang panel uji.",
        )
    profile = None
    if key not in ("tripay", "dana"):
        profile = state.get("profiles", {}).get(key)
        check(
            profile
            and profile.get("sandbox")
            and profile["kind"] == "payment"
            and profile["adapter"] == "custom"
        )
        check(op in ("invoice", "status"))
    result = {}
    if op == "remove":
        box = {}
    elif op in ("test", "save"):
        fields = credentials(key, data.get("fields"), settings)
        channels = []
        if key == "tripay":
            items = await tripay(fields, "/merchant/payment-channel")
            channels = [
                i["code"]
                for i in items
                if i.get("active") and re.fullmatch(r"[A-Za-z0-9_-]{1,50}", i["code"])
            ]
            check(channels, "Tidak ada metode aktif di Tripay Sandbox.")
            result["message"] = (
                "API key sandbox diterima. Kode merchant dan private key diuji saat membuat tagihan."
            )
        else:
            account, _ = dana(fields)
            await asyncio.to_thread(
                dana_qris.signed_headers, dana_qris.GENERATE, b"{}", account=account
            )
            channels = ["QRIS"]
            result["message"] = (
                "Format kunci DANA valid. Koneksi diuji saat membuat QR sandbox."
            )
        if op == "test":
            return result
        box = {"fields": fields, "channels": channels}
        if key == "tripay":
            box["icons"] = channel_icons(items)
    else:
        check(profile or box.get("fields"), "Simpan kredensial sandbox dahulu.")
        fields = box.get("fields")
        if op == "invoice":
            amount, method = data.get("amount"), data.get("method")
            check(
                type(amount) is int
                and 1000 <= amount <= 1000000
                and isinstance(method, str)
                and re.fullmatch(r"[A-Za-z0-9_-]{1,50}", method)
                and (profile or method in box["channels"])
            )
            oid = "SBX" + uuid4().hex[:24]
            row = dict(
                id=oid,
                amount=amount,
                total=amount,
                method=method,
                status="UNPAID",
                callback=False,
            )
            if key == "tripay":
                base = settings.app_base_url.rstrip("/")
                payload = tripay_service.build_invoice_payload(
                    oid,
                    amount,
                    method,
                    "LIXAFA Sandbox",
                    "sandbox@example.com",
                    "081234567890",
                    callback_url=base + CALLBACK,
                    return_url=base,
                    private_key=fields["tripay_private_key"],
                    merchant_code=fields["tripay_merchant_code"],
                    order_items=[
                        dict(name="Simulasi LIXAFA", price=amount, quantity=1)
                    ],
                )
                reply = await tripay(fields, "/transaction/create", payload)
                check(reply.get("merchant_ref") == oid)
                total = tripay_service.paid_total(reply)
                check(total and total >= amount)
                check(
                    total == data.get("expected_total", total),
                    "Total Tripay berbeda. Jangan bayar. Periksa tagihan sandbox sebelum mengulang.",
                )
                result.update(payment_details(reply))
                row["pay_code"] = result["pay_code"]
                row.update(reference=reply["reference"], total=total)
                result["qr"] = await asyncio.to_thread(tripay_service.qr_image, reply)
                if valid_link(reply.get("checkout_url")):
                    row["link"] = reply["checkout_url"]
            elif key == "dana":
                account, transport = dana(fields)
                reply = await dana_qris._invoice(
                    account,
                    transport,
                    dict(
                        order_id=oid, amount=amount, expired_time=int(time.time()) + 900
                    ),
                )
                row["reference"] = reply["reference"]
                result["qr"] = reply["qr_url"]
            else:
                row["reference"] = await custom(profile, op, row)
            check(
                isinstance(row["reference"], str)
                and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", row["reference"])
            )
        else:
            row = dict(box.get("invoice", {}))
            check(
                row and data.get("id") == row["id"], "Muat ulang tagihan uji terbaru."
            )
            if key == "tripay":
                reply = await send(
                    "GET",
                    TRIPAY + "/transaction/detail",
                    params={"reference": row["reference"]},
                    headers={"Authorization": "Bearer " + fields["tripay_api_key"]},
                )
                check(reply.get("success") is True)
                status = verify_tripay(row, reply["data"])
                if status == "UNPAID":
                    result.update(payment_details(reply["data"]))
                    result["qr"] = await asyncio.to_thread(
                        tripay_service.qr_image, reply["data"]
                    )
            elif key == "dana":
                account, transport = dana(fields)
                status = (
                    await dana_qris._query(
                        account, transport, row["id"], row["reference"], row["amount"]
                    )
                ).get("status")
            else:
                status = await custom(profile, op, row)
            check(
                status in (*TERMINAL, "UNPAID", "PENDING", "SUCCESS"),
                "Status sandbox belum dikenali.",
            )
            if row["status"] not in TERMINAL:
                row["status"] = status
        box = {**box, "invoice": row}
    async with vault.lock:
        check(
            data["revision"] == vault.state["revision"],
            "Konfigurasi berubah. Cek panel sandbox sebelum mengulang.",
        )
        store(settings, key, box, actor)
    return dict(**result, sandbox=public_state(vault.state).get(key, {}))


async def run(data, settings, actor):
    async with LOCK:
        try:
            return await asyncio.wait_for(perform(data, settings, actor), timeout=18)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                502,
                "Hasil sandbox belum terkonfirmasi. Periksa panel uji sebelum mengulang.",
            ) from None


async def callback(request, settings):
    buf = bytearray()
    async for chunk in request.stream():
        check(len(buf) + len(chunk) <= 65536)
        buf.extend(chunk)
    raw = bytes(buf)
    check(
        len(raw) <= 65536
        and request.headers.get("X-Callback-Event") == "payment_status"
    )
    async with LOCK, vault.lock:
        box = vault.state.get("sandbox", {}).get("tripay", {})
        row = box.get("invoice")
        if not row:
            raise HTTPException(404, "Tagihan uji tidak tersedia.")
        expected = hmac.digest(
            box["fields"]["tripay_private_key"].encode(), raw, "sha256"
        ).hex()
        if not hmac.compare_digest(
            expected.encode(), request.headers.get("X-Callback-Signature", "").encode()
        ):
            raise HTTPException(403, "Tanda tangan sandbox tidak valid.")
        try:
            data = json.loads(raw)
            check(isinstance(data, dict))
            status = verify_tripay(row, data)
            check(status in (*TERMINAL, "UNPAID"))
        except (ValueError, KeyError, TypeError, RecursionError):
            raise HTTPException(400, "Callback sandbox tidak valid.") from None
        check(row["status"] not in TERMINAL or row["status"] == status)
        if not row["callback"] or row["status"] != status:
            store(
                settings,
                "tripay",
                {**box, "invoice": dict(row, status=status, callback=True)},
                "callback",
            )
    return {"success": True}
