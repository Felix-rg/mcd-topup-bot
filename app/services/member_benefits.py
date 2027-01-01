"""Member perks use the same reservations, protected checkout and IDR ledger as promos."""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import Field, SecretStr
from sqlalchemy import text

from app.database import db_transaction
from app.services.growth import Model
from app.services import finance

DDL = (
    """CREATE TABLE IF NOT EXISTS member_offers (
        batch TEXT PRIMARY KEY, promo_id INTEGER NOT NULL UNIQUE REFERENCES promos(id),
        kind TEXT NOT NULL CHECK(kind IN ('tier','volume','flash')),
        threshold INTEGER NOT NULL CHECK(threshold>=0), sku TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS invite_codes (
        customer_id INTEGER PRIMARY KEY REFERENCES customer_accounts(id), code TEXT NOT NULL UNIQUE)""",
    """CREATE TABLE IF NOT EXISTS referrals (
        newcomer INTEGER PRIMARY KEY REFERENCES customer_accounts(id),
        inviter INTEGER NOT NULL REFERENCES customer_accounts(id), joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CHECK(inviter<>newcomer))""",
    "CREATE INDEX IF NOT EXISTS ix_referrals_inviter ON referrals(inviter,joined_at)",
    """CREATE TABLE IF NOT EXISTS member_destinations (
        order_id TEXT PRIMARY KEY REFERENCES topup(id), mode TEXT NOT NULL, split_at INTEGER NOT NULL,
        pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)))""",
    "CREATE INDEX IF NOT EXISTS ix_member_success ON topup(customer_id,created_at) WHERE payment_status='PAID' AND topup_status='SUCCESS'",
)

TIERS = {0: "Bronze", 5: "Silver", 15: "Gold", 30: "Platinum"}
SUCCESS = """t.payment_status='PAID' AND t.topup_status='SUCCESS' AND t.price>0
             AND COALESCE(t.refund_status,'')=''"""
ACTIVE_REFERRAL = """SELECT 1 FROM loyalty_campaigns l JOIN gift_batches b ON b.id=l.batch_id
    WHERE l.audience='referral' AND b.expires_at>CURRENT_TIMESTAMP AND b.stopped_at IS NULL
    AND b.quantity>(SELECT COUNT(*) FROM loyalty_claims c WHERE c.campaign_id=l.id)"""


class Offer(Model):
    batch: str = Field(pattern=r"^[0-9a-f-]{36}$")
    kind: Literal["tier", "volume", "flash"]
    sku: str = Field(min_length=1, max_length=100)
    threshold: int = Field(ge=0, le=10000)
    amount: int = Field(ge=1, le=1_000_000)
    quantity: int = Field(ge=1, le=10000)
    budget: int = Field(ge=1, le=100_000_000)
    minutes: int = Field(ge=1, le=129600)
    password: SecretStr


class Invitation(Model):
    code: str = Field(pattern=r"^[a-fA-F0-9]{12}$")


class Favorite(Model):
    pinned: bool


async def launch(db, spec, actor):
    try:
        batch = str(UUID(spec.batch))
    except ValueError:
        raise HTTPException(422, "ID program tidak valid.") from None
    if spec.amount * spec.quantity > spec.budget:
        raise HTTPException(422, "Total potongan melebihi anggaran.")
    if spec.kind == "flash":
        if spec.threshold or spec.minutes > 1440:
            raise HTTPException(422, "Flash sale maksimal 24 jam tanpa syarat volume.")
        label = "Flash sale"
    elif spec.kind == "volume":
        if spec.threshold < 1:
            raise HTTPException(422, "Isi minimal satu transaksi mitra.")
        label = f"Harga mitra · {spec.threshold}+"
    else:
        if spec.threshold not in TIERS:
            raise HTTPException(422, "Pilih tingkat member.")
        label = "Member " + TIERS[spec.threshold]
    item = (
        await db.execute(
            text("""
        SELECT sku,price,cost_price,category FROM products WHERE active=1 AND LOWER(sku)=LOWER(:sku)
        AND COALESCE(product_type,'prepaid')='prepaid'
    """),
            {"sku": spec.sku},
        )
    ).one_or_none()
    if not item or (item.cost_price or 0) <= 0 or (item.price or 0) <= spec.amount:
        raise HTTPException(409, "Cek SKU aktif, modal dan besaran potongan.")
    # Reject even a zero-fee sale if it would always fail margin protection.
    _, policy, overhead, _ = await finance.current(db)
    rule = policy.resolve(item.sku, item.category)
    available = item.price - item.cost_price - rule.reserve - overhead - rule.minimum
    if available < 0 or (available < spec.amount and not policy.subsidy):
        raise HTTPException(409, "Margin terlalu kecil. Kurangi potongan atau cek kebijakan subsidi.")
    if policy.budget and spec.amount > policy.budget:
        raise HTTPException(409, "Satu potongan melebihi anggaran bulanan.")
    params = dict(
        batch=batch,
        kind=spec.kind,
        threshold=spec.threshold,
        sku=item.sku,
        label=label,
        code="benefit:" + batch,
        amount=spec.amount,
        qty=spec.quantity,
        budget=spec.budget,
        minimum=spec.amount + 1,
        actor=actor,
        audience="all" if spec.kind == "flash" else "specific",
        end=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=spec.minutes),
    )
    # A missing member filter must fail closed. 'specific' starts with no customer targets.
    promo = await db.scalar(
        text("""
        INSERT INTO promos(title,internal_code,rule_type,promo_type,discount_type,calculation_type,
            discount_value,minimum_transaction,usage_limit,budget_limit,stackable,exclusive,
            customer_segment,show_on_website,active,ends_at,timezone,created_by,target_scope,target_value)
        VALUES(:label,:code,'discount','automatic','fixed','fixed',:amount,:minimum,:qty,:budget,
            0,1,:audience,0,1,:end,'UTC',:actor,'sku',:sku)
        ON CONFLICT DO NOTHING RETURNING id
    """),
        params,
    )
    if not promo or not await db.scalar(
        text("""
        INSERT INTO member_offers(batch,promo_id,kind,threshold,sku)
        VALUES(:batch,:promo,:kind,:threshold,:sku) ON CONFLICT DO NOTHING RETURNING promo_id
    """),
        dict(**params, promo=promo),
    ):
        raise HTTPException(409, "Program sudah tercatat. Muat ulang daftar.")
    return promo


async def offers():
    async with db_transaction() as db:
        rows = await db.execute(text("""
            SELECT p.id,p.title,m.sku,p.active,p.ends_at,p.discount_value AS amount,p.usage_limit AS quantity,
            (SELECT COUNT(*) FROM promotion_redemptions r WHERE r.promo_id=p.id
              AND r.status IN ('REDEEMED','RESERVED')) AS used,
            CASE WHEN p.active=1 AND p.ends_at>CURRENT_TIMESTAMP THEN 1 ELSE 0 END AS running
            FROM member_offers m JOIN promos p ON p.id=m.promo_id
            ORDER BY running DESC,p.id DESC LIMIT 100
        """))
        return [dict(row) for row in rows.mappings()]


async def volume(db, customer, now, lock=False):
    suffix = " FOR SHARE" if lock and db.dialect.name == "postgresql" else ""
    partner = (
        await db.execute(
            text("""
        SELECT activated_at FROM partner_accounts WHERE customer_id=:c AND status='active'
    """ + suffix),
            dict(c=customer),
        )
    ).first()
    start = now.astimezone(timezone.utc).replace(tzinfo=None) - timedelta(days=30)
    count = await db.scalar(
        text(f"""
        SELECT COUNT(*) FROM topup t WHERE t.customer_id=:c AND {SUCCESS} AND t.created_at>=:start
    """),
        dict(c=customer, start=start),
    )
    reseller = 0
    if partner and partner.activated_at:
        reseller = await db.scalar(
            text(f"""
            SELECT COUNT(*) FROM topup t WHERE t.customer_id=:c AND {SUCCESS}
            AND t.created_at>=:start AND t.created_at>=:activation
        """),
            dict(c=customer, start=start, activation=partner.activated_at),
        )
    level = max(n for n in TIERS if n <= count)
    following = next((n for n in TIERS if n > level), None)
    return dict(
        level=TIERS[level],
        count=count,
        volume=reseller,
        next=TIERS.get(following),
        remaining=following - count if following else 0,
    )


async def eligible(db, promotions, context, lock):
    special = [p for p in promotions if str(p.get("internal_code") or "").startswith("benefit:")]
    if not special:
        return promotions
    rules = (await db.execute(text("""
        SELECT m.promo_id,m.kind,m.threshold,m.sku FROM member_offers m JOIN promos p ON p.id=m.promo_id
        WHERE p.active=1 AND p.ends_at>CURRENT_TIMESTAMP
    """))).mappings()
    rules = {r["promo_id"]: r for r in rules}
    identity = context.identity
    stats = None
    if (
        identity
        and identity.is_authenticated
        and identity.account_active
        and identity.customer_id
        and any(r["kind"] != "flash" for r in rules.values())
    ):
        stats = await volume(db, identity.customer_id, context.now, lock)
    allowed = []
    for promo in promotions:
        if not str(promo.get("internal_code") or "").startswith("benefit:"):
            allowed.append(promo)
            continue
        rule = rules.get(promo["id"])
        if not rule or rule["sku"] != promo["target_value"]:
            continue
        if rule["kind"] != "flash":
            metric = "count" if rule["kind"] == "tier" else "volume"
            if not stats or stats[metric] < rule["threshold"]:
                continue
            promo["customer_targets"] = [identity.customer_id]
        allowed.append(promo)
    return allowed


async def invite_code(customer):
    async with db_transaction() as db:
        if not await db.scalar(
            text(f"SELECT 1 FROM topup t WHERE t.customer_id=:c AND {SUCCESS} LIMIT 1"), dict(c=customer)
        ):
            raise HTTPException(409, "Selesaikan satu pembelian sebelum mengundang teman.")
        if not await db.scalar(text(ACTIVE_REFERRAL + " LIMIT 1")):
            raise HTTPException(409, "Belum ada program referral aktif.")
        await db.execute(
            text("""
            INSERT INTO invite_codes(customer_id,code) VALUES(:c,:code) ON CONFLICT(customer_id) DO NOTHING
        """),
            dict(c=customer, code=secrets.token_hex(6).upper()),
        )
        return {
            "code": await db.scalar(
                text("SELECT code FROM invite_codes WHERE customer_id=:c"), dict(c=customer)
            )
        }


async def join(customer, code):
    async with db_transaction() as db:
        # Checkout locks the same account before inserting an order.
        if db.dialect.name == "postgresql":
            await db.execute(
                text("SELECT id FROM customer_accounts WHERE id=:c FOR UPDATE"), dict(c=customer)
            )
        joined = await db.scalar(
            text(f"""
            INSERT INTO referrals(newcomer,inviter)
            SELECT :c,i.customer_id FROM invite_codes i JOIN customer_accounts a ON a.id=i.customer_id
            JOIN customer_accounts n ON n.id=:c
            WHERE i.code=:code AND i.customer_id<>:c AND a.active=1 AND n.active=1
            AND (CASE WHEN a.phone LIKE '+62%' THEN substr(a.phone,4) WHEN a.phone LIKE '62%' THEN substr(a.phone,3)
                 WHEN a.phone LIKE '0%' THEN substr(a.phone,2) ELSE a.phone END)
                <> (CASE WHEN n.phone LIKE '+62%' THEN substr(n.phone,4) WHEN n.phone LIKE '62%' THEN substr(n.phone,3)
                 WHEN n.phone LIKE '0%' THEN substr(n.phone,2) ELSE n.phone END)
            AND NOT EXISTS(SELECT 1 FROM topup WHERE customer_id=:c)
            AND EXISTS (SELECT 1 FROM topup t WHERE t.customer_id=i.customer_id AND {SUCCESS})
            AND EXISTS ({ACTIVE_REFERRAL})
            ON CONFLICT(newcomer) DO NOTHING RETURNING newcomer
        """),
            dict(c=customer, code=code.upper()),
        )
        if not joined:
            raise HTTPException(409, "Kode tidak berlaku atau akun sudah pernah memesan atau diundang.")
    return {"ok": True}


async def pin(customer, order, pinned):
    async with db_transaction() as db:
        updated = await db.scalar(
            text(f"""
            UPDATE member_destinations SET pinned=:flag WHERE order_id=:id AND EXISTS (
                SELECT 1 FROM topup t WHERE t.id=:id AND t.customer_id=:c AND {SUCCESS})
            RETURNING order_id
        """),
            dict(c=customer, id=order, flag=int(pinned)),
        )
        if not updated:
            raise HTTPException(404, "Tujuan tidak tersedia.")
    return {"ok": True}


async def profile(db, customer):
    params = dict(c=customer)
    stats = await volume(db, customer, datetime.now(timezone.utc))
    if await db.scalar(text(ACTIVE_REFERRAL + " LIMIT 1")):
        stats["invite"] = dict(
            code=await db.scalar(text("SELECT code FROM invite_codes WHERE customer_id=:c"), params),
            can_join=not await db.scalar(
                text("""SELECT 1 FROM referrals WHERE newcomer=:c UNION ALL
                                          SELECT 1 FROM topup WHERE customer_id=:c LIMIT 1"""),
                params,
            ),
        )
    # Store just the split position, never guess a server from historical concatenated IDs.
    rows = await db.execute(
        text(f"""
        WITH recent AS (
          SELECT t.id, t.nominal, t.target_id, d.mode,d.split_at,d.pinned,t.created_at,
            ROW_NUMBER() OVER(PARTITION BY t.nominal,t.target_id,d.mode,d.split_at
              ORDER BY d.pinned DESC,t.created_at DESC,t.id DESC) AS pos
          FROM topup t JOIN member_destinations d ON d.order_id=t.id WHERE t.customer_id=:c AND {SUCCESS}
        )
        SELECT r.*,p.name,p.provider FROM recent r JOIN products p ON p.sku=r.nominal
        WHERE pos=1 ORDER BY pinned DESC,r.created_at DESC,r.id DESC LIMIT 20
    """),
        params,
    )
    stats["destinations"] = [dict(r) for r in rows.mappings()]
    return stats
