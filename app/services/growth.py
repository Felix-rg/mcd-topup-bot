"""Budgeted loyalty campaigns and approved resellers. No separate wallet or payment path."""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import text

from app.database import db_transaction
from app.services import rewards

DDL = (
    """CREATE TABLE IF NOT EXISTS partner_accounts (
        customer_id INTEGER PRIMARY KEY REFERENCES customer_accounts(id), shop TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','active','disabled')),
        actor TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        activated_at TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS partner_sales (
        order_id TEXT PRIMARY KEY REFERENCES topup(id), customer_id INTEGER NOT NULL REFERENCES partner_accounts(customer_id),
        selling_price BIGINT NOT NULL CHECK(selling_price>0), updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS loyalty_campaigns (
        id TEXT PRIMARY KEY, batch_id TEXT UNIQUE NOT NULL REFERENCES gift_batches(id), audience TEXT NOT NULL,
        goal INTEGER NOT NULL, qualifying BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS loyalty_claims (
        campaign_id TEXT REFERENCES loyalty_campaigns(id), customer_id INTEGER REFERENCES customer_accounts(id),
        claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(campaign_id,customer_id))""",
    "CREATE INDEX IF NOT EXISTS ix_partner_orders ON partner_sales(customer_id,updated_at)",
)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Program(Model):
    batch: str = Field(pattern=r"^[a-f0-9-]{36}$")
    title: str = Field(min_length=3, max_length=65)
    audience: Literal["all", "partner", "referral"]
    goal: int = Field(ge=1, le=500)
    qualifying: int = Field(ge=1, le=100_000_000)
    amount: int = Field(ge=1, le=1_000_000)
    minimum: int = Field(ge=1, le=100_000_000)
    quantity: int = Field(ge=1, le=500)
    budget: int = Field(ge=1, le=100_000_000)
    days: int = Field(ge=1, le=180)
    password: SecretStr


class Application(Model):
    shop: str = Field(min_length=3, max_length=60, pattern=r"^[^<>\x00-\x1f]+$")


class Decision(Model):
    status: Literal["active", "disabled"]
    previous: Literal["pending", "active", "disabled"]


class Sale(Model):
    price: int = Field(ge=1, le=1_000_000_000)


async def launch(spec, actor):
    if spec.amount * spec.quantity > spec.budget or spec.amount >= spec.minimum:
        raise HTTPException(422, "Cek anggaran dan pastikan minimal belanja melebihi potongan.")
    params = dict(
        id=spec.batch,
        title=spec.title,
        amount=spec.amount,
        minimum=spec.minimum,
        quantity=spec.quantity,
        actor=actor,
        goal=spec.goal,
        qualifying=spec.qualifying,
        audience=spec.audience,
        end=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=spec.days),
    )
    async with db_transaction() as db:
        created = await db.scalar(
            text("""
            INSERT INTO gift_batches(id,title,kind,amount,quantity,minimum,actor,expires_at)
            VALUES(:id,:title,'discount',:amount,:quantity,:minimum,:actor,:end)
            ON CONFLICT(id) DO NOTHING RETURNING id
        """),
            params,
        )
        if not created:
            raise HTTPException(409, "Program sudah dibuat. Muat ulang daftar.")
        await db.execute(
            text("""INSERT INTO loyalty_campaigns(id,batch_id,audience,goal,qualifying)
            VALUES(:id,:id,:audience,:goal,:qualifying)"""),
            params,
        )
        # Unprinted inventory. No usable code is generated until a qualified claim.
        await db.execute(
            text("INSERT INTO gift_codes(digest,batch_id) VALUES(:digest,:id)"),
            [dict(id=spec.batch, digest=secrets.token_hex(32)) for _ in range(spec.quantity)],
        )
    return {"ok": True}


async def apply(customer, shop):
    async with db_transaction() as db:
        new = await db.scalar(
            text("""INSERT INTO partner_accounts(customer_id,shop,status)
            VALUES(:c,:name,'pending') ON CONFLICT(customer_id) DO NOTHING RETURNING customer_id"""),
            dict(c=customer, name=shop),
        )
        if not new:
            raise HTTPException(409, "Pengajuan untuk akun ini sudah tercatat.")
    return {"ok": True}


async def decide(db, customer, choice, actor):
    changed = await db.scalar(
        text("""UPDATE partner_accounts SET status=:s,actor=:actor,updated_at=CURRENT_TIMESTAMP,
        activated_at=CASE WHEN :s='active' THEN CURRENT_TIMESTAMP ELSE activated_at END
        WHERE customer_id=:c AND status=:old AND status<>:s AND EXISTS(
            SELECT 1 FROM customer_accounts WHERE id=:c AND (active=1 OR :s='disabled'))
        RETURNING customer_id"""),
        dict(s=choice.status, old=choice.previous, c=customer, actor=actor),
    )
    if not changed:
        raise HTTPException(409, "Status mitra berubah. Muat ulang daftar.")


async def admin(page):
    async with db_transaction() as db:
        rows = await db.execute(
            text("""
            SELECT p.customer_id,p.shop,p.status,c.name,p.updated_at,
                (SELECT COUNT(*) FROM partner_sales s JOIN topup t ON s.order_id=t.id
                WHERE s.customer_id=p.customer_id AND t.payment_status='PAID' AND t.topup_status='SUCCESS') AS sales
            FROM partner_accounts p JOIN customer_accounts c ON c.id=p.customer_id
            ORDER BY CASE WHEN p.status='pending' THEN 0 ELSE 1 END,p.updated_at DESC,p.customer_id LIMIT 31 OFFSET :n
        """),
            dict(n=(page - 1) * 30),
        )
        partners = [dict(r) for r in rows.mappings()]
        programs = await db.execute(text("""
            SELECT c.*,b.title,b.quantity,b.amount,b.minimum,b.expires_at,b.stopped_at,
            (SELECT COUNT(*) FROM loyalty_claims l WHERE l.campaign_id=c.id) AS claimed
            FROM loyalty_campaigns c JOIN gift_batches b ON b.id=c.batch_id
            ORDER BY CASE WHEN b.expires_at>CURRENT_TIMESTAMP AND b.stopped_at IS NULL THEN 0 ELSE 1 END,
                b.created_at DESC LIMIT 100
        """))
        return dict(
            partners=partners[:30], more=len(partners) > 30, programs=[dict(x) for x in programs.mappings()]
        )


QUALIFIED = """t.payment_status='PAID' AND t.topup_status='SUCCESS' AND COALESCE(t.refund_status,'')=''
    AND t.customer_id=:c AND t.price>0 AND COALESCE(t.promo_discount_amount,0)=0"""
# Only orders since enrolment or program start, whichever is later. One order can
# advance multiple concurrent campaigns, but each issues once per member.
PROGRESS = f"""
    SELECT c.id,c.goal,c.audience,c.qualifying,b.quantity,b.amount,b.minimum,b.title,b.expires_at,
        CASE WHEN c.audience='referral' THEN
            (SELECT COUNT(*) FROM referrals r WHERE r.inviter=:c AND r.joined_at>=b.created_at
             AND EXISTS(SELECT 1 FROM topup t WHERE t.customer_id=r.newcomer
                 AND t.payment_status='PAID' AND t.topup_status='SUCCESS'
                 AND COALESCE(t.refund_status,'')='' AND t.created_at>=r.joined_at
                 AND t.price>=c.qualifying AND COALESCE(t.promo_discount_amount,0)=0))
        ELSE (SELECT COUNT(*) FROM topup t WHERE {QUALIFIED} AND t.price>=c.qualifying
            AND t.created_at>=b.created_at AND (c.audience='all' OR t.created_at>=p.activated_at)) END AS progress,
        (SELECT COUNT(*) FROM loyalty_claims l WHERE l.campaign_id=c.id) AS taken,
        (SELECT COUNT(*) FROM loyalty_claims l WHERE l.campaign_id=c.id AND l.customer_id=:c) AS claimed
    FROM loyalty_campaigns c JOIN gift_batches b ON b.id=c.batch_id
    LEFT JOIN partner_accounts p ON p.customer_id=:c
    WHERE b.stopped_at IS NULL AND b.expires_at>CURRENT_TIMESTAMP AND (c.audience IN ('all','referral') OR p.status='active')
"""


async def claim(customer, campaign):
    params = dict(c=customer, id=campaign)
    async with db_transaction() as db:
        # Take the same batch lock as stop/redeem, even on SQLite.
        await db.execute(text("UPDATE gift_batches SET quantity=quantity WHERE id=:id"), params)
        if db.dialect.name == "postgresql":
            await db.execute(
                text("SELECT customer_id FROM partner_accounts WHERE customer_id=:c FOR UPDATE"), params
            )
        item = (await db.execute(text(PROGRESS + " AND c.id=:id"), params)).mappings().first()
        if (
            not item
            or item["claimed"]
            or item["progress"] < item["goal"]
            or item["taken"] >= item["quantity"]
        ):
            raise HTTPException(409, "Target belum tercapai, kuota habis, atau voucher sudah diklaim.")
        await db.execute(text("INSERT INTO loyalty_claims(campaign_id,customer_id) VALUES(:id,:c)"), params)
        digest = await db.scalar(
            text("""UPDATE gift_codes SET claimed_by=:c,claimed_at=CURRENT_TIMESTAMP
            WHERE digest=(SELECT digest FROM gift_codes WHERE batch_id=:id AND claimed_by IS NULL LIMIT 1)
            AND claimed_by IS NULL RETURNING digest"""),
            params,
        )
        if not digest:
            raise HTTPException(409, "Kuota voucher habis.")
        return await rewards.private_discount(db, item, customer, digest)


SALES = """FROM topup t JOIN partner_accounts p ON t.customer_id=p.customer_id
    LEFT JOIN partner_sales s ON s.order_id=t.id AND s.customer_id=p.customer_id
    WHERE t.customer_id=:c AND p.status='active' AND t.payment_status='PAID' AND t.topup_status='SUCCESS'
    AND COALESCE(t.refund_status,'')='' AND t.created_at>=p.activated_at AND t.amount>0"""


async def record(customer, order, price):
    async with db_transaction() as db:
        saved = await db.scalar(
            text(
                """
            INSERT INTO partner_sales(order_id,customer_id,selling_price)
            SELECT t.id,t.customer_id,:price """
                + SALES
                + """ AND t.id=:id
            ON CONFLICT(order_id) DO UPDATE SET selling_price=:price,updated_at=CURRENT_TIMESTAMP
            WHERE partner_sales.customer_id=:c RETURNING order_id"""
            ),
            dict(c=customer, id=order, price=price),
        )
        if not saved:
            raise HTTPException(409, "Gunakan pesanan sukses dari akun mitra aktif.")
    return {"ok": True}


async def member(customer, page=1):
    params = dict(c=customer, n=(page - 1) * 20)
    async with db_transaction() as db:
        partner = (
            (await db.execute(text("SELECT shop,status FROM partner_accounts WHERE customer_id=:c"), params))
            .mappings()
            .first()
        )
        programs = await db.execute(text(PROGRESS + " ORDER BY b.expires_at"), params)
        result = dict(
            partner=dict(partner) if partner else None, programs=[dict(r) for r in programs.mappings()]
        )
        from app.services.member_benefits import profile
        result["profile"] = await profile(db,customer)
        if partner and partner["status"] == "active":
            totals = (
                (
                    await db.execute(
                        text(
                            """SELECT COUNT(*) AS count,COALESCE(SUM(s.selling_price),0) AS sales,
                COALESCE(SUM(s.selling_price-t.amount),0) AS margin """
                            + SALES
                            + " AND s.selling_price IS NOT NULL"
                        ),
                        params,
                    )
                )
                .mappings()
                .one()
            )
            orders = await db.execute(
                text(
                    """SELECT t.id,t.amount,t.nominal,s.selling_price,t.created_at,
                (SELECT name FROM products WHERE sku=t.nominal LIMIT 1) AS product """
                    + SALES
                    + " ORDER BY t.created_at DESC,t.id DESC LIMIT 21 OFFSET :n"
                ),
                params,
            )
            items = [dict(r) for r in orders.mappings()]
            result.update(totals=dict(totals), orders=items[:20], more=len(items) > 20)
        return result
