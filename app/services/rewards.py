"""One-time campaign codes. Only hashes of the printed secrets are retained."""
import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import text

from app.database import db_transaction
from app.services.wallet_service import wallet_add_entry

DDL = (
    """CREATE TABLE IF NOT EXISTS gift_batches (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
        amount INTEGER NOT NULL, quantity INTEGER NOT NULL, minimum INTEGER NOT NULL,
        target_id INTEGER REFERENCES customer_accounts(id), actor TEXT NOT NULL,
        expires_at TIMESTAMP NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        stopped_at TIMESTAMP, stopped_by TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS gift_codes (
        digest TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES gift_batches(id),
        claimed_by INTEGER REFERENCES customer_accounts(id), claimed_at TIMESTAMP,
        promo_id INTEGER UNIQUE REFERENCES promos(id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_gift_batch ON gift_codes(batch_id)",
    "CREATE INDEX IF NOT EXISTS ix_gift_member ON gift_codes(claimed_by)",
    "CREATE INDEX IF NOT EXISTS ix_open_supplier_orders ON topup(payment_status,topup_status)",
)


class Campaign(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    batch: str = Field(pattern=r"^[a-f0-9-]{36}$")
    title: str = Field(min_length=2, max_length=70)
    kind: Literal["wallet", "discount"]
    amount: int = Field(ge=1, le=1_000_000)
    quantity: int = Field(ge=1, le=500)
    minimum: int = Field(default=0, ge=0, le=100_000_000)
    days: int = Field(ge=1, le=365)
    phone: str = Field(default="", max_length=17)
    budget: int = Field(ge=1, le=100_000_000)
    password: SecretStr


class Redemption(BaseModel):
    code: str = Field(min_length=1, max_length=40)


def _digest(code):
    return hashlib.sha256(code.replace("-", "").replace(" ", "").upper().encode()).hexdigest()


def _secret():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4))


async def issue(spec, actor):
    if spec.amount * spec.quantity > spec.budget:
        raise HTTPException(400, "Biaya maksimum melebihi anggaran. Kurangi jumlah atau nilai kode.")
    if spec.kind == "wallet" and spec.minimum:
        raise HTTPException(400, "Minimum belanja hanya untuk potongan.")
    end = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=spec.days)
    async with db_transaction() as conn:
        target = None
        if spec.phone:
            number = re.sub(r"^(?:\+?62|0)", "", spec.phone)
            if not re.fullmatch(r"8[0-9]{8,11}", number):
                raise HTTPException(400, "Nomor akun tujuan tidak valid.")
            targets = (await conn.execute(text("""
                SELECT id FROM customer_accounts WHERE active=1 AND phone IN (:a,:b,:c)
            """), dict(a="0"+number, b="62"+number, c="+62"+number))).scalars().all()
            if len(targets) != 1:
                raise HTTPException(400, "Nomor harus cocok dengan satu akun aktif.")
            target = targets[0]
        created = await conn.execute(text("""
            INSERT INTO gift_batches(id,title,kind,amount,quantity,minimum,target_id,actor,expires_at)
            VALUES(:batch,:title,:kind,:amount,:quantity,:minimum,:target,:actor,:end)
            ON CONFLICT(id) DO NOTHING
        """), dict(**spec.model_dump(exclude={"password","phone","days","budget"}), target=target, actor=actor, end=end))
        if created.rowcount != 1:
            raise HTTPException(409, "Kode sudah dibuat. Periksa riwayat sebelum membuat lagi.")
        codes = [_secret() for _ in range(spec.quantity)]
        await conn.execute(text("INSERT INTO gift_codes(digest,batch_id) VALUES(:digest,:batch)"),
                           [dict(digest=_digest(code), batch=spec.batch) for code in codes])
    return {"codes": codes, "expires": end.isoformat()+"Z"}


async def batches():
    async with db_transaction() as conn:
        rows = await conn.execute(text("""
            SELECT b.id,b.title,b.kind,b.quantity,b.amount,b.minimum,b.expires_at,b.stopped_at,
                   b.actor,b.target_id,COUNT(c.claimed_by) AS claimed,
                   CASE WHEN b.expires_at<=CURRENT_TIMESTAMP THEN 1 ELSE 0 END AS expired
            FROM gift_batches b JOIN gift_codes c ON b.id=c.batch_id
            WHERE NOT EXISTS (SELECT 1 FROM loyalty_campaigns l WHERE l.batch_id=b.id)
            GROUP BY b.id ORDER BY b.created_at DESC LIMIT 100
        """))
        return [dict(row) for row in rows.mappings()]


async def stop(batch, actor):
    async with db_transaction() as conn:
        await conn.execute(text("""
            UPDATE gift_batches SET stopped_at=CURRENT_TIMESTAMP, stopped_by=:actor
            WHERE id=:id AND stopped_at IS NULL
        """), dict(id=batch, actor=actor))
    return {"ok": True}


async def redeem(code, customer):
    params = dict(digest=_digest(code), customer=customer)
    denied = HTTPException(409, "Kode tidak tersedia, kedaluwarsa, atau khusus akun lain.")
    async with db_transaction() as conn:
        if conn.dialect.name == "postgresql":
            await conn.execute(text("""SELECT id FROM gift_batches WHERE id=(
                SELECT batch_id FROM gift_codes WHERE digest=:digest) FOR UPDATE"""), params)
        row = (await conn.execute(text("""
            UPDATE gift_codes SET claimed_by=:customer,claimed_at=CURRENT_TIMESTAMP
            WHERE digest=:digest AND claimed_by IS NULL AND batch_id IN (
                SELECT id FROM gift_batches WHERE expires_at>CURRENT_TIMESTAMP
                AND stopped_at IS NULL AND (target_id IS NULL OR target_id=:customer)
            ) RETURNING batch_id
        """), params)).first()
        if not row:
            raise denied
        batch = (await conn.execute(text("SELECT * FROM gift_batches WHERE id=:id"), {"id":row[0]})).mappings().one()
        amount = batch["amount"]
        if batch["kind"] == "wallet":
            await wallet_add_entry(customer_id=customer, entry_type="CREDIT", amount=amount,
                                   reference_type="gift", reference_id=params["digest"],
                                   note="Hadiah "+batch["title"], connection=conn)
            return {"kind":"wallet", "amount":amount}

        return await private_discount(conn, batch, customer, params["digest"])


async def private_discount(conn, batch, customer, digest):
    amount = batch["amount"]
    # Private customer voucher uses the normal pricing, quota and payment lifecycle.
    voucher = "LX" + secrets.token_hex(7).upper()
    promo_id = await conn.scalar(text("""
        INSERT INTO promos(title,code,internal_code,rule_type,promo_type,discount_type,
            calculation_type,discount_value,minimum_transaction,usage_limit,stackable,
            exclusive,customer_segment,show_on_website,active,ends_at,timezone,created_by)
        SELECT title,:code,:internal,'voucher','voucher','fixed','fixed',amount,minimum,
            1,0,1,'specific',0,1,expires_at,'UTC',actor FROM gift_batches WHERE id=:id
        RETURNING id
    """), dict(code=voucher, internal="gift:"+voucher, id=batch["id"]))
    await conn.execute(text("""
        INSERT INTO promotion_customer_targets(promo_id,customer_id) VALUES(:promo,:customer)
    """), dict(promo=promo_id, customer=customer))
    await conn.execute(text("UPDATE gift_codes SET promo_id=:promo WHERE digest=:digest"),
                       dict(promo=promo_id, digest=digest))
    return {"kind":"discount", "amount":amount, "voucher":voucher, "minimum":batch["minimum"]}


async def vouchers(customer):
    async with db_transaction() as conn:
        rows = await conn.execute(text("""
            SELECT p.code,b.amount,b.minimum,b.expires_at FROM gift_codes c
            JOIN gift_batches b ON b.id=c.batch_id JOIN promos p ON p.id=c.promo_id
            WHERE c.claimed_by=:customer AND b.expires_at>CURRENT_TIMESTAMP AND p.active=1
            AND NOT EXISTS (SELECT 1 FROM promotion_redemptions r WHERE r.promo_id=p.id
                AND r.status IN ('RESERVED','REDEEMED'))
            AND NOT EXISTS (SELECT 1 FROM topup t WHERE t.promo_id=p.id
                AND t.payment_status IN ('UNPAID','PAID','REFUNDED'))
            ORDER BY b.expires_at LIMIT 500
        """), dict(customer=customer))
        return [dict(r) for r in rows.mappings()]
