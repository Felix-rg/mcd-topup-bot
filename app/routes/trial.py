"""Isolated customer rehearsal. Never create orders, reserve stock or call fulfillment."""

import asyncio
import httpx
import hmac
import secrets
import time
from collections import OrderedDict
from hashlib import sha256

from fastapi import APIRouter, HTTPException, Request, Query
from fastapi.responses import JSONResponse

from app.core import connections as vault
from app.core.settings import settings
from app.services import admin_security
from app.routes import topup_routes as shop
from app.services import payment_sandbox as gateway

router = APIRouter(prefix="/uji")
orders = OrderedDict()
lock = asyncio.Lock()
grant = {}
COOKIE = "lf_trial_owner"


def switch_response(enabled):
    response = JSONResponse(
        {"message": "Mode uji aktif." if enabled else "Mode uji dimatikan."}
    )
    grant.clear()
    if enabled:
        token = secrets.token_urlsafe()
        grant["trial_cookie"] = sha256(token.encode()).hexdigest()
        grant["trial_until"] = time.monotonic() + 3600
        response.set_cookie(
            COOKIE,
            token,
            max_age=3600,
            secure=True,
            httponly=True,
            samesite="strict",
            path="/uji",
        )
    else:
        response.delete_cookie(COOKIE, path="/uji")
    orders.clear()
    return response


def require_mode():
    if not vault.state.get("trial"):
        raise HTTPException(409, "Mode uji sudah berakhir. Kembali ke beranda.")
    return vault.state["trial"]


def owner(request):
    # The temporary browser grant has no production permissions.
    return time.monotonic() < grant.get("trial_until", 0) and hmac.compare_digest(
        sha256(request.cookies.get(COOKIE, "").encode()).hexdigest(),
        grant.get("trial_cookie", ""),
    )


def methods(request):
    result = {
        "DEMOQR": ("QRIS · simulasi lokal", None, "QRIS"),
        "DEMODANA": ("DANA · simulasi lokal", None, "QRIS"),
        "DEMOVA": ("Transfer bank", None, "VA"),
    }
    for key, p in vault.state.get("profiles", {}).items():
        if p.get("sandbox"):
            result["SIM" + key.upper()] = (p["name"], None, "QRIS")
            if owner(request) and {"invoice", "status"} <= p["plans"].keys():
                last = vault.state.get("sandbox", {}).get(key, {}).get("invoice", {})
                method = last.get("method", "QRIS")
                result["API" + key.upper() + "_" + method.upper()] = (
                    p["name"] + " · " + method,
                    key,
                    method,
                )
    if owner(request):
        for key, name in (("tripay", "Tripay"), ("dana", "DANA")):
            for code in vault.state.get("sandbox", {}).get(key, {}).get("channels", []):
                result[key.upper() + "_" + code.upper()] = (
                    name + " · " + code,
                    key,
                    code,
                )
    return result


async def icons_for(request):
    # Older accounts only saved channel codes. Backfill once per process from an owner session.
    box = vault.state.get("sandbox", {}).get("tripay", {})
    if owner(request) and box.get("fields") and box.get("_refresh_at", 0) < time.time():
        box["_refresh_at"] = time.time() + 15
        try:
            items = await asyncio.wait_for(
                gateway.tripay(box["fields"], "/merchant/payment-channel"), 4
            )
            normalized = shop._provider_channel_items({"success": True, "data": items})
            active = {c["code"]: c for c in normalized if c["active"]}
            box.update(
                channels=list(active),
                icons=gateway.channel_icons(items),
                limits={
                    code: [
                        max(c["minimum_amount"], 1000),
                        min(c["maximum_amount"] or 1000000, 1000000),
                    ]
                    for code, c in active.items()
                },
                _refresh_at=time.time() + 60,
            )
        except Exception:
            pass  # Missing logos must not block simulated checkout.
    return box.get("icons", {})


def bounds(key, method):
    if key == "tripay":
        return (
            vault.state["sandbox"]["tripay"]
            .get("limits", {})
            .get(method, (1000, 1000000))
        )
    if key == "dana":
        return max(settings.dana_minimum, 1000), min(settings.dana_maximum, 1000000)
    return (1000, 1000000) if key else (1, 0)


def logo(icons, code, key, method):
    if code == "DEMODANA" or key == "dana":
        return icons.get("DANA", "")
    if code == "DEMOQR":
        return icons.get("QRIS") or next(
            (v for k, v in icons.items() if k.startswith("QRIS")), ""
        )
    return icons.get(method.upper(), "") if key == "tripay" else ""


@router.get("/api/payment/channels")
async def channels(request: Request):
    require_mode()
    icons = await icons_for(request)
    require_mode()
    return dict(
        success=True,
        source="sandbox",
        channels=[
            dict(
                code=code,
                name=name,
                group=(
                    "Sandbox penyedia · owner"
                    if key
                    else "Simulasi langsung · tanpa QR penyedia"
                ),
                provider_test=bool(key),
                icon_url=logo(icons, code, key, method),
                active=True,
                maintenance=False,
                minimum_amount=bounds(key, method)[0],
                maximum_amount=bounds(key, method)[1],
            )
            for code, (name, key, method) in methods(request).items()
        ],
    )


@router.get("/api/payment/fees")
async def trial_fees(request: Request, amount: int = Query(gt=0, le=1_000_000_000)):
    epoch = require_mode()
    available = methods(request)
    table = {}
    box = vault.state.get("sandbox", {}).get("tripay", {})
    if box.get("fields") and any(key == "tripay" for _, key, _ in available.values()):
        try:
            response = await gateway.send(
                "GET",
                gateway.TRIPAY + "/merchant/fee-calculator",
                params={"amount": amount},
                headers={"Authorization": "Bearer " + box["fields"]["tripay_api_key"]},
            )
            table = shop.fee_table(response, amount)
        except (HTTPException, httpx.HTTPError, ValueError):
            pass  # Keep local demo fees available without claiming a missing rate is zero.
    if require_mode() != epoch:
        raise HTTPException(409, "Sesi berubah. Muat ulang.")
    fees = {}
    for code, (_, key, method) in available.items():
        if key == "tripay":
            if method.upper() in table:
                fees[code] = table[method.upper()].customer_fee
        else:
            fees[code] = trial_fee(key)
    return {"amount": amount, "fees": fees}


def trial_fee(key):
    return 0 if key else 500


@router.get("/api/site-settings")
async def branding():
    require_mode()
    return {
        **await shop.get_public_site_settings(),
        "checkout_enabled": True,
        "sandbox": True,
    }


@router.get("/api/products")
async def catalog():
    require_mode()
    current = await shop.get_public_products()
    items = [
        dict(
            p,
            buyer_product_status=True,
            seller_product_status=True,
            unlimited_stock=True,
            price=25000 if p.get("product_type") == "postpaid" else p["price"],
        )
        for p in current["products"]
        if p.get("product_type") == "postpaid" or p["price"] > 0
    ]
    if not items:
        for sku, brand, name, price, category in [
            ("demo-ff", "Free Fire", "50 Diamond", 10000, "Games"),
            ("demo-ml", "Mobile Legends", "12 Diamond", 5000, "Games"),
            ("demo-tel", "Telkomsel", "Pulsa 10.000", 11500, "Pulsa"),
        ]:
            items.append(
                dict(
                    sku=sku,
                    provider=brand,
                    name=name,
                    price=price,
                    original_price=price,
                    category=category,
                    product_type="prepaid",
                    unlimited_stock=True,
                    buyer_product_status=True,
                    seller_product_status=True,
                    promo_badge="Contoh",
                )
            )
        items.append(
            dict(
                sku="demo-tagihan",
                provider="PLN",
                name="Tagihan contoh",
                price=25000,
                original_price=25000,
                category="Tagihan",
                product_type="postpaid",
                unlimited_stock=True,
            )
        )
    # Keep storefront ordering while retaining sandbox stock and simulated prices.
    by_sku = {item["sku"]: item for item in items}
    categories = []
    for category in current.get("categories", []):
        providers = []
        for provider in category["providers"]:
            choices = [by_sku[p["sku"]] for p in provider["items"] if p["sku"] in by_sku]
            if choices:
                providers.append(dict(provider, items=choices, product_count=len(choices),
                                      min_price=min(p["price"] for p in choices)))
        if providers:
            categories.append(dict(name=category["name"], providers=providers))
    return {"products": items, "categories": categories}


@router.post("/check-nickname")
async def nickname():
    require_mode()
    return dict(verified=True, nickname="Pemain Uji")


async def prices(body, request):
    sku = body.get("sku") or body.get("nominal")
    if not isinstance(sku, str) or not isinstance(body.get("method"), str):
        raise HTTPException(400, "Pilih produk dan pembayaran.")
    item = next(
        (i for i in (await catalog())["products"] if i["sku"].lower() == sku.lower()),
        None,
    )
    channel = methods(request).get(body["method"])
    if not item or not channel:
        raise HTTPException(409, "Produk atau metode uji berubah. Muat ulang.")
    price = int(item["price"])
    if body.get("promo_code") and body["promo_code"] != "COBA":
        raise HTTPException(400, "Gunakan kode COBA untuk simulasi promo.")
    discount = price // 10 if body.get("promo_code") else 0
    _, key, method = channel
    net = price - discount
    low, high = bounds(key, method)
    if net < low or (high and net > high):
        limit = low if net < low else high
        kind = "Minimum" if net < low else "Maksimum"
        raise HTTPException(
            400, f"{kind} {method} Rp{limit:,} setelah diskon.".replace(",", ".")
        )
    fee = trial_fee(key)
    if key == "tripay":
        box = vault.state["sandbox"]["tripay"]
        fee = await gateway.customer_fee(box["fields"], method, net)
        if box.get("fields") != vault.state.get("sandbox", {}).get("tripay", {}).get(
            "fields"
        ):
            raise HTTPException(409, "Akun uji berubah. Muat ulang.")
    return (
        dict(
            success=True,
            product_name=item["name"],
            delivery=item.get("delivery", ""),
            original_amount=price,
            base_amount=price - discount,
            discount_amount=discount,
            payment_fee=fee,
            fee_source=key or "simulation",
            total=price - discount + fee,
        ),
        channel,
    )


@router.post("/api/promos/quote")
async def quote(body: dict, request: Request):
    return (await prices(body, request))[0]


def view(row):
    now = time.monotonic()
    if row["stage"] == "processing" and now - row["paid_at"] >= 4:
        row.update(stage="success", topup_status="SUCCESS")
        if row.get("delivery") in ("pln", "voucher"):
            row["sn"] = "SIMULASI-" + row["delivery"].upper() + "-1234"
    if row["stage"] == "pending_payment" and now > row["expires"]:
        row.update(stage="failed", payment_status="EXPIRED")
    row["amount"] = row["total"]
    row["status"] = (
        row["topup_status"]
        if row["payment_status"] == "PAID"
        else row["payment_status"]
    )
    row["note"] = "Mode uji · Tidak ada pembayaran atau pengiriman asli."
    row["timeline"] = [
        dict(label="Pesanan uji dibuat", done=True),
        dict(
            label="Pembayaran uji",
            done=row["payment_status"] == "PAID",
            active=row["stage"] == "pending_payment",
        ),
        dict(
            label="Simulasi pengiriman",
            done=row["stage"] == "success",
            active=row["stage"] == "processing",
        ),
    ]
    return {
        k: v
        for k, v in row.items()
        if not k.startswith("_") and k not in ("paid_at", "expires")
    }


def settle(row, status):
    if status in ("SUCCESS", "PAID"):
        row.update(
            stage="processing",
            payment_status="PAID",
            paid_at=time.monotonic(),
            topup_status="PROCESSING",
        )
    elif status in ("FAILED", "EXPIRED", "CANCELED"):
        row.update(stage="failed", payment_status=status, topup_status="FAILED")


def get_row(oid, request):
    epoch = require_mode()
    row = orders.get(oid)
    if (
        not row
        or row["_epoch"] != epoch
        or time.monotonic() > row["expires"] + 1800
        or (row["_key"] and not owner(request))
    ):
        raise HTTPException(404, "Tagihan uji sudah tidak tersedia.")
    return row


@router.post("/api/postpaid/inquiry")
async def postpaid(body: dict, request: Request):
    if body.get("preview_only") is True:
        return dict(
            **(await prices(body, request))[0],
            preview_only=True,
            customer_name="Pelanggan Uji",
        )
    return await checkout(body, request)


@router.post("/topup")
async def checkout(body: dict, request: Request):
    epoch = require_mode()
    nonce = request.headers.get("idempotency-key", "")
    if not 8 <= len(nonce) <= 128:
        raise HTTPException(400, "Ulangi dari konfirmasi pesanan.")
    oid = (
        "UJI-"
        + hmac.digest(
            settings.secret_key.encode(), (epoch + nonce).encode(), "sha256"
        ).hex()[:32]
    )
    amounts, (name, key, method) = await prices(body, request)
    if body.get("confirmed_total") != amounts["total"]:
        raise HTTPException(409, "Total uji berubah. Periksa lagi.")
    async with lock:
        if require_mode() != epoch:
            raise HTTPException(409, "Mode berubah. Muat ulang.")
        if oid in orders:
            return view(get_row(oid, request))
        row = dict(
            **amounts,
            id=oid,
            stage="pending_payment",
            payment_status="UNPAID",
            topup_status="PENDING",
            payment_name=name,
            payment_method=method,
            sandbox=True,
            simulated=not key,
            expires=time.monotonic() + 900,
            _key=key,
            _epoch=epoch,
            _care="guest:"+sha256(request.headers.get("x-care-guest","").encode()).hexdigest(),
        )
        if key:
            if not owner(request) or request.headers.get(
                "origin"
            ) != admin_security.origin(settings):
                raise HTTPException(403, "Buka kembali sesi uji dari dashboard owner.")
            last = vault.state.get("sandbox", {}).get(key, {}).get("invoice", {})
            result = await gateway.run(
                dict(
                    operation="invoice",
                    provider=key,
                    revision=vault.state["revision"],
                    amount=row["base_amount"],
                    expected_total=row["total"],
                    method=method,
                    id=last.get("id"),
                ),
                settings,
                "trial",
            )
            inv = result["sandbox"]["invoice"]
            row.update(
                _invoice=inv["id"],
                _checked=time.monotonic(),
                reference=inv["reference"],
                total=inv["total"],
                pay_code=result.get("pay_code") or inv.get("pay_code"),
                payment_instructions=result.get("payment_instructions", []),
                expired_time=result.get("expired_time"),
                qr_url=result.get("qr"),
                pay_url=inv.get("link"),
            )
        if require_mode() != epoch:
            raise HTTPException(409, "Mode berubah.")
        orders[oid] = row
        if len(orders) > 500:
            orders.popitem(last=False)
        return view(row)


@router.get("/topup/{oid}")
async def status(oid: str, request: Request):
    row = get_row(oid, request)
    view(row)
    key = row["_key"]
    if key and row["stage"] == "pending_payment":
        inv = vault.state.get("sandbox", {}).get(key, {}).get("invoice", {})
        if inv.get("id") != row["_invoice"]:
            raise HTTPException(404, "Tagihan uji telah diganti.")
        if (
            inv["status"] not in gateway.TERMINAL
            and time.monotonic() - row["_checked"] >= 15
        ):
            row["_checked"] = time.monotonic()
            result = await gateway.run(
                dict(
                    operation="status",
                    provider=key,
                    revision=vault.state["revision"],
                    id=row["_invoice"],
                ),
                settings,
                "trial",
            )
            inv = result["sandbox"]["invoice"]
            for field in ("pay_code", "payment_instructions", "expired_time"):
                if result.get(field):
                    row[field] = result[field]
            if result.get("qr"):
                row["qr_url"] = result["qr"]
        if row["stage"] == "pending_payment":
            settle(row, inv["status"])
    return view(row)


@router.post("/topup/{oid}/{decision}")
async def decide(oid: str, decision: str, request: Request):
    row = get_row(oid, request)
    if view(row)["stage"] != "pending_payment" or not (
        decision == "cancel"
        or row["simulated"]
        and decision in ("paid", "failed", "expired")
    ):
        raise HTTPException(409, "Status uji tidak dapat diubah.")
    settle(row, "CANCELED" if decision == "cancel" else decision.upper())
    return view(row)
