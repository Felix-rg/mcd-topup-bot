"""Keep the storefront SKU stable and pin the provider SKU before any possible send."""
from datetime import datetime, timezone
import re

from fastapi import HTTPException
from sqlalchemy import text

from app.database import db_query, db_transaction
from app.services import catalog_automation
from app.services.catalog_rules import PREFIX, SWORD_BRANDS, aov_currency, clean, cutoff, default_game_target


def managed(sku):
    return clean(sku).startswith(PREFIX)


def delivery_kind(sku):
    for kind in ("pln", "voucher", "wallet"):
        if clean(sku).startswith(PREFIX + kind + "-"):
            return kind
    return ""


def legacy_aov_voucher(sku, provider, name):
    # Until the first replan, old phone-based listings have no verified delivery type.
    return (delivery_kind(sku) == "voucher" and not clean(sku).startswith(PREFIX + "voucher-code-")
            and aov_currency(provider, name))


def game_target(sku, provider, category):
    if category != "Games" or not managed(sku) or delivery_kind(sku):
        return ""
    if clean(provider) in SWORD_BRANDS and not clean(sku).startswith(PREFIX + "uidserver-"):
        return "unverified"
    for mode in ("zone", "openid", "uidserver", "serverjoin", "numeric", "riot"):
        if clean(sku).startswith(PREFIX + mode + "-"):
            return mode
    return default_game_target(provider)


def validate_game_target(mode, target, user_id, zone_id):
    if not mode:
        return
    if mode not in {"zone","serverjoin","uidserver","numeric","riot","openid","player"}:
        raise HTTPException(409, "Format tujuan sedang diperbarui. Muat ulang katalog.")
    if not target or len(target)>255 or re.search(r"[\x00-\x1f\x7f]", target):
        raise HTTPException(400, "Salin ID tujuan tanpa karakter kontrol.")
    if mode == "uidserver":
        if not (re.fullmatch(r"[A-Za-z0-9_-]+", user_id or "")
                and re.fullmatch(r"[A-Za-z0-9_-]+(?: [A-Za-z0-9_-]+)*", zone_id or "")
                and f"{user_id}|{zone_id}" == target):
            raise HTTPException(400, "Periksa UID dan Server. Isi keduanya di kolom terpisah tanpa tanda |.")
        return
    if mode in {"zone", "serverjoin"}:
        if not (re.fullmatch(r"[0-9]+", user_id or "") and re.fullmatch(r"[0-9]+", zone_id or "")
                and user_id + zone_id == target):
            if mode == "serverjoin":
                raise HTTPException(400, "Isi UID dan ID server dengan angka di dua kolom terpisah.")
            raise HTTPException(400, "Periksa User ID dan Zone ID. Isi keduanya dengan angka.")
        return
    if zone_id or (user_id and user_id != target):
        raise HTTPException(400, "Produk ini hanya memerlukan satu ID akun.")
    if mode == "numeric" and not re.fullmatch(r"[0-9]+", target):
        raise HTTPException(400, "Masukkan ID pemain berupa angka.")
    if mode == "riot" and not re.fullmatch(r"[^#\r\n]+#[^#\s]+", target):
        raise HTTPException(400, "Masukkan Riot ID lengkap dengan tag, misalnya Pemain#ID1.")
    if mode in {"player", "openid"} and not re.fullmatch(r"[a-zA-Z0-9_-]+", target):
        raise HTTPException(400, "Salin ID akun tanpa spasi atau tanda kurung.")


def require_manual(sku):
    if managed(sku):
        raise HTTPException(409, "Kelola SKU otomatis melalui menu Katalog Digiflazz.")


def open_for_sale(start, end):
    return catalog_automation.available() and cutoff(start, end, datetime.now(timezone.utc))[0]


async def _listing(conn, sku):
    lock = " FOR SHARE" if conn.dialect.name == "postgresql" else ""
    row = (await conn.execute(text("""
        SELECT a.source_sku, a.seller, a.cost, a.price, p.start_cut_off, p.end_cut_off
        FROM catalog_auto_listings a JOIN products p ON p.sku=a.sku
        WHERE a.sku=:sku AND a.active=1 AND a.valid_until>CURRENT_TIMESTAMP AND p.active=1
          AND p.price=a.price AND p.cost_price=a.cost AND p.buyer_product_status=1
          AND p.seller_product_status=1 AND (p.unlimited_stock=1 OR p.stock>0)
    """ + lock), {"sku": sku})).mappings().first()
    if row and open_for_sale(row["start_cut_off"], row["end_cut_off"]):
        return row
    return None


async def lock_quote(conn, order_id, sku, cost, base_price):
    if not managed(sku):
        return
    row = await _listing(conn, sku)
    if not row or row["cost"] != cost or row["price"] != base_price:
        raise HTTPException(409, "Harga atau stok berubah. Muat ulang produk sebelum membayar.")
    await conn.execute(text("""
        INSERT INTO catalog_order_routes(order_id,sku,source_sku,seller,max_cost)
        VALUES(:id,:sku,:source,:seller,:cost)
    """), dict(id=order_id, sku=sku, source=row["source_sku"], seller=row["seller"], cost=cost))


async def begin_dispatch(order_id, sku, lease_id):
    """Revalidate stock and cap, then commit the route and send fence together."""
    async with db_transaction() as conn:
        params = dict(id=order_id, lease=lease_id, sku=sku)
        listing = await _listing(conn, sku)
        route = (await conn.execute(text("""
            SELECT source_sku, seller, max_cost, locked_at FROM catalog_order_routes
            WHERE order_id=:id AND sku=:sku
        """), params)).mappings().first()
        if (not route or not listing or listing["cost"] > route["max_cost"]
                or (route["locked_at"] and (listing["source_sku"], listing["seller"]) !=
                    (route["source_sku"], route["seller"]))):
            # No request has been sent. Keep the original cap and wait for a valid route.
            await conn.execute(text("""
                UPDATE topup SET provider_claim_id=NULL, provider_claimed_at=NULL, provider_claim_expires_at=NULL,
                    provider_last_check_at=CURRENT_TIMESTAMP, provider_last_error='Menunggu stok atau harga pemasok sesuai pesanan'
                WHERE id=:id AND provider_claim_id=:lease AND COALESCE(provider_outcome,'NOT_SENT')='NOT_SENT'
            """), params)
            return None
        params.update(cost=listing["cost"], source=listing["source_sku"], seller=listing["seller"])
        marked = await conn.execute(text("""
            UPDATE topup SET provider_outcome='SENT_UNKNOWN', product_cost=:cost,
                provider_last_error=NULL, status_updated_at=CURRENT_TIMESTAMP
            WHERE id=:id AND nominal=:sku AND provider_claim_id=:lease AND provider_claim_expires_at>CURRENT_TIMESTAMP
              AND payment_status='PAID' AND topup_status='PROCESSING' AND COALESCE(provider_outcome,'NOT_SENT')='NOT_SENT'
        """), params)
        if marked.rowcount != 1:
            return None
        await conn.execute(text("""
            UPDATE catalog_order_routes SET source_sku=:source, seller=:seller, max_cost=:cost,
                locked_at=COALESCE(locked_at,CURRENT_TIMESTAMP) WHERE order_id=:id AND sku=:sku
        """), params)
        return listing["source_sku"], listing["cost"]


async def locked_route(order_id, sku):
    rows = await db_query("""
        SELECT source_sku, max_cost FROM catalog_order_routes
        WHERE order_id=:id AND sku=:sku AND locked_at IS NOT NULL
    """, {"id": order_id, "sku": sku})
    if not rows:
        raise HTTPException(409, "Pesanan belum memiliki SKU pengiriman yang terkunci.")
    return rows[0]


async def check_status(lookup, order_id, sku, target):
    if not managed(sku):
        return await lookup(sku, target, order_id)
    source, limit = await locked_route(order_id, sku)
    # Digiflazz uses the same transaction endpoint to reconcile a prepaid order.
    return await lookup(source, target, order_id, max_price=limit)
