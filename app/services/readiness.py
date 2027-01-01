"""Shared checks for VPS operations and owner checkout resumption."""
import re
from sqlalchemy import text
from app.core import connections
from catalog_schema import CATALOG_SCHEMA_MIGRATION_ID, CATALOG_SCHEMA_MIGRATION_CHECKSUM


def require(test, message):
    if not test:
        raise ValueError(message)


async def schema(conn):
    checksum = await conn.scalar(text("SELECT checksum FROM schema_migrations WHERE migration_id=:id"),
                                 {"id": CATALOG_SCHEMA_MIGRATION_ID})
    require(checksum == CATALOG_SCHEMA_MIGRATION_CHECKSUM, "Versi migrasi katalog tidak cocok")
    invalid = await conn.scalar(text("""
        SELECT count(*) FROM products WHERE catalog_product_id IS NULL OR logical_key IS NULL
           OR logical_key_version IS NULL OR store_enabled IS DISTINCT FROM active
    """))
    require(not invalid, "Identitas dan status produk belum sinkron")
    duplicate = await conn.scalar(text("""
        SELECT 1 FROM products GROUP BY LOWER(TRIM(sku)) HAVING COUNT(*)>1 LIMIT 1
    """))
    require(not duplicate, "Ada SKU yang sama setelah normalisasi")
    for query in (
        "SELECT visit_day,visitor_hash FROM store_visits LIMIT 0",
        "SELECT scope,stage,oid FROM care_threads LIMIT 0",
        "SELECT channel,fingerprint,retry_at FROM ops_delivery LIMIT 0",
        "SELECT order_id,requested_at FROM ops_watch LIMIT 0",
        "SELECT order_id,reason FROM ops_payment_reviews LIMIT 0",
        "SELECT batch,promo_id,sku,kind,threshold FROM member_offers LIMIT 0",
        "SELECT customer_id,code FROM invite_codes LIMIT 0",
        "SELECT newcomer,inviter,joined_at FROM referrals LIMIT 0",
        "SELECT order_id,mode,split_at,pinned FROM member_destinations LIMIT 0",
        "SELECT customer_id,status FROM partner_accounts LIMIT 0",
        "SELECT order_id,selling_price FROM partner_sales LIMIT 0",
        "SELECT id,goal,batch_id FROM loyalty_campaigns LIMIT 0",
        "SELECT campaign_id,customer_id FROM loyalty_claims LIMIT 0",
        "SELECT digest,batch_id,claimed_by,promo_id FROM gift_codes LIMIT 0",
        "SELECT id,amount,quantity,expires_at FROM gift_batches LIMIT 0",
        "SELECT revision,overhead FROM finance_catalog_snapshot LIMIT 0",
        "SELECT revision,period,payload FROM finance_policy WHERE revision=0",
        "SELECT order_id,gateway,merchant_fee FROM finance_quotes LIMIT 0",
        "SELECT bank_ref,received,fee FROM finance_settlements LIMIT 0",
        "SELECT sku,price,revision FROM finance_prices LIMIT 0",
        "SELECT revision, enabled, policy FROM catalog_auto_state WHERE id=1",
        "SELECT sync_enabled, publish_new FROM catalog_auto_controls WHERE id=1",
        "SELECT sku, actor FROM catalog_auto_approvals LIMIT 0",
        "SELECT source_sku, seller, locked_at FROM catalog_order_routes LIMIT 0",
        "SELECT price, valid_until FROM catalog_auto_listings LIMIT 0",
        "SELECT decision_key, status FROM catalog_auto_offers LIMIT 0",
        "SELECT decision_key, approved_price FROM catalog_auto_decisions LIMIT 0",
        "SELECT provider_outcome, payment_creation_outcome, provider_claim_expires_at, promo_snapshot FROM topup LIMIT 0",
        "SELECT idempotency_key, balance_after FROM wallet_ledger LIMIT 0",
        "SELECT reference, merchant_ref, credited_at FROM customer_wallet_deposits LIMIT 0",
        "SELECT request_state, local_outcome FROM provider_attempts LIMIT 0",
        "SELECT eligibility_rules, customer_segment FROM promos LIMIT 0",
    ):
        await conn.execute(text(query))


async def shop(conn,settings,allow_recovery=False):
    require(settings.digiflazz_balance_watch_enabled, "Aktifkan cek saldo Digiflazz sebelum membuka transaksi")
    require(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", settings.support_email),
            "Siapkan alamat dukungan pelanggan")
    require(await conn.scalar(text("SELECT COUNT(*) FROM admin WHERE active=1 AND role='owner'")),
            "Pemilik aktif belum tersedia")
    sellable = await conn.scalar(text("""
        SELECT count(*) FROM products p LEFT JOIN catalog_auto_listings a ON a.sku=p.sku
        WHERE p.active=1 AND (a.sku IS NULL OR
           (:enabled AND a.active=1 AND a.valid_until>CURRENT_TIMESTAMP))
    """), {"enabled": settings.digiflazz_catalog_price_list_enabled})
    # A restart after an outage must allow the scheduler to fetch a fresh list.
    recovering = settings.digiflazz_catalog_price_list_enabled and await conn.scalar(text("""
        SELECT 1 FROM catalog_auto_state s JOIN catalog_auto_controls c ON c.id=s.id
        WHERE s.id=1 AND s.enabled=1 AND c.sync_enabled=1 AND s.source_at IS NOT NULL
          AND EXISTS (SELECT 1 FROM catalog_auto_listings)
    """))
    require(sellable or (allow_recovery and recovering), "Katalog kosong atau akses harga belum diaktifkan")
    bad = await conn.scalar(text("""
        SELECT count(*) FROM products WHERE active=1 AND (
            sku IN ('ml_10k','ff_12k','pubg_20k') OR
            (COALESCE(product_type,'prepaid')='prepaid' AND
             (COALESCE(cost_price,0)<=0 OR COALESCE(price,0)<=cost_price)))
    """))
    require(not bad, "Nonaktifkan produk contoh dan periksa HPP serta harga jual")


async def check_release(conn, settings):
    try:
        await schema(conn)
        await shop(conn,settings)
    except ValueError as exc:
        return [str(exc)]
    if not connections.receipt().is_file():
        return ["Jalankan backup terverifikasi di VPS."]
    return []
