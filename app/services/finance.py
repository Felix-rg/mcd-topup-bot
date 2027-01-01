"""IDR ledger and versioned pricing. Never initiate payments or transfers here."""

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

WIB = timezone(timedelta(hours=7))
Money = Annotated[int, Field(ge=0, le=10**12)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Month = Annotated[str, Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[012])$")]
DDL = (
    """CREATE TABLE IF NOT EXISTS finance_policy (
       revision INTEGER PRIMARY KEY, period TEXT NOT NULL, payload TEXT NOT NULL,
       actor TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """INSERT INTO finance_policy(revision,period,payload,actor) VALUES(0,'2000-01','{}','system')
       ON CONFLICT(revision) DO NOTHING""",
    """CREATE TABLE IF NOT EXISTS finance_catalog_snapshot (
       id INTEGER PRIMARY KEY, revision INTEGER NOT NULL REFERENCES finance_policy(revision),
       overhead BIGINT NOT NULL, captured_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS finance_quotes (
       order_id TEXT PRIMARY KEY REFERENCES topup(id), revision INTEGER REFERENCES finance_policy(revision),
       merchant_fee BIGINT NOT NULL, overhead BIGINT NOT NULL, reserve BIGINT NOT NULL,
       floor_profit BIGINT NOT NULL, category TEXT NOT NULL, gateway TEXT NOT NULL,
       cost BIGINT NOT NULL, price BIGINT NOT NULL, discount BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS finance_settlements (
       order_id TEXT PRIMARY KEY REFERENCES topup(id), bank_ref TEXT UNIQUE NOT NULL,
       received BIGINT NOT NULL, fee BIGINT NOT NULL, actor TEXT NOT NULL,
       created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS finance_prices (
       sku TEXT NOT NULL, old_price BIGINT, price BIGINT NOT NULL, cost BIGINT NOT NULL,
       revision INTEGER NOT NULL, actor TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Expense(Model):
    name: Name
    amount: Money
    period: Literal["month", "year", "once"] = "month"


class Rate(Model):
    name: Name
    flat: Money = 0
    bps: int = Field(default=0, ge=0, le=9000)
    available: bool = True
    confirmed_zero: bool = False

    def configured(self):
        return bool(self.flat or self.bps or self.confirmed_zero)

    def fee(self, price):
        return self.flat + ceildiv(price * self.bps, 10000)


class Rule(Model):
    mode: Literal["balanced", "competitive", "profit", "manual"] = "balanced"
    minimum: Money = 300
    target: Money = 750
    target_bps: int = Field(default=0, ge=0, le=5000)
    step: int = Field(default=100, ge=1, le=100000)
    reserve: Money = 50
    manual: Money = 0

    @model_validator(mode="after")
    def valid(self):
        if self.mode == "manual" and not self.manual:
            raise ValueError("Isi harga manual")
        return self


class Policy(Model):
    pricing_rate: Name = "Tripay"
    auto_categories: list[Literal["Games", "Pulsa", "Data"]] = Field(default_factory=list, max_length=3)
    guard: bool = False
    publish: bool = False
    volume: int = Field(default=1000, ge=1, le=10**8)
    history: bool = False
    expenses: list[Expense] = Field(default_factory=list, max_length=100)
    rule: Rule = Field(default_factory=Rule)
    categories: dict[Name, Rule] = Field(default_factory=dict, max_length=100)
    products: dict[Name, Rule] = Field(default_factory=dict, max_length=500)
    rates: list[Rate] = Field(
        default_factory=lambda: [Rate(name="Tripay")], min_length=1, max_length=100
    )
    allocation: list[Money] = Field(
        default_factory=lambda: [40, 20, 15, 15, 10], min_length=5, max_length=5
    )
    budget: Money = 0
    subsidy: bool = False
    max_change: int = Field(default=3, ge=0, le=100)

    @model_validator(mode="after")
    def valid(self):
        if self.subsidy and not self.budget:
            raise ValueError("Subsidi memerlukan batas bulanan")
        if sum(self.allocation) != 100 or (self.publish and not self.guard):
            raise ValueError(
                "Total alokasi harus 100% dan publikasi memerlukan proteksi"
            )
        if len({r.name.casefold() for r in self.rates}) != len(self.rates):
            raise ValueError("Nama tarif harus unik")
        rate = self.planning_rate()
        if self.publish and not rate.configured():
            raise ValueError("Isi biaya toko atau konfirmasi biaya Rp0 pada tarif acuan")
        if self.rates[0].name != "Tripay" or not self.rates[0].available:
            raise ValueError("Tarif pertama harus Tripay aktif")
        if any(
            r.target_bps + rate.bps >= 10000
            for r in [self.rule, *self.categories.values(), *self.products.values()]
        ):
            raise ValueError("Total tarif dan target harus di bawah 100%")
        return self

    def planning_rate(self):
        for rate in self.rates:
            if self.pricing_rate == rate.name and rate.available:
                return rate
        raise ValueError("Pilih tarif perencanaan yang tersedia")

    def channel_rate(self, gateway, method):
        key = f"{gateway}:{method}".casefold()
        return next((r for r in self.rates if r.available and r.name.casefold() == key),
                    self.rates[0] if gateway == "Tripay" else None)

    def fixed(self):
        return sum(
            ceildiv(e.amount, 12) if e.period == "year" else e.amount
            for e in self.expenses
        )

    def resolve(self, sku, category):
        return self.products.get(sku, self.categories.get(category, self.rule))


class Change(Model):
    revision: Money
    policy: Policy

    @model_validator(mode="after")
    def validate_published_rate(self):
        import re
        if self.policy.publish and not re.fullmatch(r"Tripay(?::[A-Z0-9_-]{1,50})?", self.policy.pricing_rate):
            raise ValueError("Tarif pembanding hanya untuk simulasi. Pilih tarif Tripay untuk publikasi.")
        return self


class Settlement(Model):
    order_id: Name
    bank_ref: Name
    received: Money
    fee: Money


def ceildiv(n, d):
    return (n + d - 1) // d


def recommend(policy, overhead, sku, category, cost, market=0):
    r = policy.resolve(sku, category)
    rate = policy.planning_rate()
    base = cost + overhead + r.reserve + rate.flat
    target = r.minimum if r.mode == "competitive" else max(r.minimum, r.target)
    if r.mode == "profit":
        target += ceildiv(target, 5)
    ratio = 0 if r.mode == "competitive" else r.target_bps
    price = max(
        ceildiv((base + target) * 10000, 10000 - rate.bps),
        ceildiv(base * 10000, 10000 - rate.bps - ratio),
    )
    price = r.manual if r.mode == "manual" else ceildiv(price, r.step) * r.step
    profit = price - cost - rate.fee(price) - overhead - r.reserve
    return {
        "price": price,
        "profit": profit,
        "fee": rate.fee(price),
        "rate": rate.name,
        "reserve": r.reserve,
        "minimum": r.minimum,
        "safe": cost > 0 and profit >= r.minimum,
        "above_market": bool(market and price > market),
        "mode": r.mode,
    }


def bounds(period):
    start = datetime.strptime(period, "%Y-%m")
    end = (start + timedelta(days=32)).replace(day=1)
    return {"start": start - timedelta(hours=7), "end": end - timedelta(hours=7)}


def month():
    return datetime.now(WIB).strftime("%Y-%m")


async def current(conn, period=None, lock=False):
    suffix = " FOR UPDATE" if lock and conn.dialect.name == "postgresql" else ""
    if suffix:
        await conn.execute(
            text("SELECT revision FROM finance_policy WHERE revision=0" + suffix)
        )
    rev, effective, raw = (
        await conn.execute(
            text("""
        SELECT revision,period,payload FROM finance_policy WHERE period<=:p
        ORDER BY revision DESC LIMIT 1"""),
            {"p": period or month()},
        )
    ).one()
    policy = Policy.model_validate_json(raw)
    if effective != (period or month()):
        policy.expenses = [e for e in policy.expenses if e.period != "once"]
    overhead, volume = await allocation(conn, policy, period or month())
    return rev, policy, overhead, volume


async def allocation(conn, policy, period):
    volume = policy.volume
    if policy.history:
        end = bounds(period or month())["start"]
        start = (end + timedelta(hours=7) - timedelta(days=1)).replace(
            day=1
        ) - timedelta(hours=7)
        volume = (
            await conn.scalar(
                text("""SELECT COUNT(*) FROM topup WHERE created_at>=:start AND created_at<:end
            AND payment_status='PAID' AND topup_status='SUCCESS' AND COALESCE(refund_status,'')!='REFUNDED'"""),
                {"start": start, "end": end},
            )
            or volume
        )
    return ceildiv(policy.fixed(), volume), volume


async def catalog_pricing(conn, refresh):
    # Apply a policy and its volume allocation only with a fresh provider feed.
    if refresh:
        rev, policy, overhead, _ = await current(conn)
        await conn.execute(text("""
            INSERT INTO finance_catalog_snapshot(id,revision,overhead) VALUES(1,:rev,:overhead)
            ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,
            overhead=excluded.overhead,captured_at=CURRENT_TIMESTAMP
        """), {"rev": rev, "overhead": overhead})
    else:
        row = (await conn.execute(text("""
            SELECT p.revision,p.payload,s.overhead FROM finance_catalog_snapshot s
            JOIN finance_policy p ON p.revision=s.revision WHERE s.id=1
        """))).first()
        if not row:
            return 0, None
        rev, payload, overhead = row
        policy = Policy.model_validate_json(payload)
    return rev, (policy, overhead) if policy.publish else None


async def preview(change):
    from app.database import db_transaction
    from app.services.catalog_routing import managed
    from app.services.catalog_rules import Policy as CatalogPolicy

    async with db_transaction() as conn:
        rev, _, _, _ = await current(conn)
        if rev != change.revision:
            raise HTTPException(409, "Konfigurasi sudah berubah. Muat ulang.")
        rules = await conn.scalar(text("SELECT policy FROM catalog_auto_state WHERE id=1"))
        catalog = CatalogPolicy.model_validate_json(rules) if rules else CatalogPolicy()
        p = change.policy
        overhead, volume = await allocation(conn, p, month())
        rows = (await conn.execute(text("""
            SELECT sku, name, category, cost_price, price FROM products
            WHERE active=1 ORDER BY sku
        """))).all()
    totals = {"same": 0, "review": 0, "change": 0}
    samples = []
    for sku, name, cat, cost, price in rows:
        if not managed(sku) or (p.auto_categories and cat not in p.auto_categories):
            continue
        cost, price = int(cost or 0), int(price or 0)
        rec = recommend(p, overhead, sku, cat, cost)
        review = not rec["safe"] or abs(price - rec["price"]) * 100 > price * p.max_change
        review = review or rec["price"] * 100 > price * (100 + catalog.max_increase)
        key = "review" if review else "change" if price != rec["price"] else "same"
        totals[key] += 1
        if len(samples) < 50:
            samples.append(dict(sku=sku, name=name, current=price, cost=cost, review=review, **rec))
    return dict(totals=totals, samples=samples, volume=volume, overhead=overhead)


async def configure(change, actor):
    from app.database import db_transaction

    async with db_transaction() as conn:
        rev, _, _, _ = await current(conn, lock=True)
        if change.revision != rev:
            raise HTTPException(409, "Konfigurasi sudah berubah. Muat ulang.")
        result = await conn.execute(
            text("""INSERT INTO finance_policy(revision,period,payload,actor)
            VALUES(:rev,:period,:payload,:actor) ON CONFLICT(revision) DO NOTHING"""),
            {
                "rev": rev + 1,
                "period": month(),
                "payload": change.policy.model_dump_json(),
                "actor": actor,
            },
        )
        if result.rowcount != 1:
            raise HTTPException(409, "Revisi kedaluwarsa")
    return {"revision": rev + 1}


async def capture(
    conn,
    oid,
    sku,
    category,
    cost,
    price,
    discount,
    method,
    quoted,
    prepaid,
    gateway="Tripay",
    *, protected_offer=False,
):
    rev, p, overhead, _ = await current(conn, lock=bool(discount))
    rule = p.resolve(sku, category)
    internal = method in ("WALLET", "FREE_PROMO")
    rate = p.channel_rate(gateway, method)
    fee = 0 if internal else (quoted if quoted is not None else rate.fee(price) if rate else 0)
    gain = price - cost - fee - overhead - rule.reserve
    if p.guard or protected_offer:
        # A zero planning assumption must not turn a missing checkout quote into a free payment.
        if not internal and quoted is None and not (rate and (rate.flat or rate.bps)):
            raise HTTPException(409, "Biaya merchant belum tersedia")
        if prepaid:
            lock = " FOR SHARE" if conn.dialect.name == "postgresql" else ""
            row = (
                await conn.execute(
                    text(
                        "SELECT cost_price,price FROM products WHERE sku=:sku AND active=1"
                        + lock
                    ),
                    {"sku": sku},
                )
            ).first()
            if not row or tuple(row) != (cost, price + discount):
                raise HTTPException(409, "Harga berubah. Muat ulang produk.")
        subsidized = p.subsidy and discount > 0 and gain + discount >= rule.minimum
        if cost <= 0 or (gain < rule.minimum and not subsidized):
            raise HTTPException(
                409,
                "Margin tidak mencukupi. Coba tanpa promo atau pilih metode pembayaran lain.",
            )
        if discount and p.budget:
            used = await conn.scalar(
                text("""SELECT COALESCE(SUM(q.discount),0) FROM finance_quotes q
                JOIN topup t ON t.id=q.order_id WHERE t.created_at>=:start AND t.created_at<:end
                AND t.payment_status IN ('PAID','UNPAID') AND COALESCE(t.refund_status,'')!='REFUNDED'"""),
                bounds(month()),
            )
            if used + discount > p.budget:
                raise HTTPException(409, "Anggaran promo bulan ini habis")
    await conn.execute(
        text("""INSERT INTO finance_quotes
        (order_id,revision,merchant_fee,overhead,reserve,floor_profit,category,gateway,cost,price,discount)
        VALUES(:oid,:rev,:fee,:overhead,:reserve,:floor,:category,:gateway,:cost,:price,:discount)"""),
        {
            "oid": oid,
            "rev": rev,
            "fee": fee,
            "overhead": overhead,
            "reserve": rule.reserve,
            "floor": rule.minimum,
            "category": category,
            "gateway": method if internal else gateway,
            "cost": cost,
            "price": price,
            "discount": discount,
        },
    )


def invoice_fee(raw, fallback=0):
    try:
        data = json.loads(raw or "{}")
        if isinstance(data, list):
            data = data[0] if len(data) == 1 else {}
        if isinstance(data.get("data"), dict):
            data = data["data"]
        for key in ("fee_merchant", "merchant_fee"):
            value = data.get(key)
            if str(value).isascii() and str(value).isdigit() and len(str(value)) <= 14:
                return int(value)
    except (ValueError, TypeError, AttributeError):
        pass
    return fallback


async def reconcile(item, actor):
    from app.database import db_transaction

    async with db_transaction() as conn:
        lock = " FOR UPDATE" if conn.dialect.name == "postgresql" else ""
        row = (
            await conn.execute(
                text(
                    """SELECT price,payment_status,payment_method,refund_status,tripay_payload
              FROM topup WHERE id=:id"""
                    + lock
                ),
                {"id": item.order_id},
            )
        ).first()
        if not row or row[1] != "PAID" or row[2] in ("WALLET", "FREE_PROMO") or row[3]:
            raise HTTPException(409, "Pesanan tidak dapat dicocokkan")
        if (
            item.received + item.fee != row[0]
            or invoice_fee(row[4], item.fee) != item.fee
        ):
            raise HTTPException(
                409, "Penerimaan atau potongan tidak cocok dengan tagihan"
            )
        res = await conn.execute(
            text("""INSERT INTO finance_settlements(order_id,bank_ref,received,fee,actor)
            VALUES(:order_id,:bank_ref,:received,:fee,:actor) ON CONFLICT DO NOTHING"""),
            dict(**item.model_dump(), actor=actor),
        )
        if res.rowcount != 1:
            raise HTTPException(409, "Referensi atau pesanan sudah tercatat")
    return {"matched": True}


def split_cash(p, cash):
    shares = [cash * n // 100 for n in p.allocation]
    shares[p.allocation.index(max(p.allocation))] += cash - sum(shares)
    return shares


async def report(period, cash=0, search="", market=0, sample=10000):
    from app.database import db_transaction

    async with db_transaction() as conn:
        rev, p, overhead, volume = await current(conn, period)
        orders = (
            (
                await conn.execute(
                    text("""
            SELECT t.id,t.created_at,t.nominal,t.payment_status,t.topup_status,t.refund_status,
                COALESCE(t.price,t.amount-COALESCE(t.payment_fee,0)) AS price,
                t.product_cost,t.provider_price,t.payment_method,t.tripay_payload,
                t.promo_discount_amount,q.gateway,q.merchant_fee,q.overhead,q.reserve,q.revision,
                s.bank_ref,s.received,s.fee
            FROM topup t LEFT JOIN finance_quotes q ON q.order_id=t.id
            LEFT JOIN finance_settlements s ON s.order_id=t.id
            WHERE t.created_at>=:start AND t.created_at<:end ORDER BY t.created_at DESC,t.id
        """),
                    bounds(period),
                )
            )
            .mappings()
            .all()
        )
        products = (
            await conn.execute(
                text("""SELECT sku,name,category,cost_price,price FROM products
            WHERE active=1 AND COALESCE(product_type,'prepaid')='prepaid' AND (LOWER(sku) LIKE :q OR LOWER(name) LIKE :q)
            ORDER BY sku LIMIT 50"""),
                {"q": "%" + search.lower() + "%"},
            )
        ).all()
        prices = (
            (
                await conn.execute(
                    text("""SELECT sku,old_price,price,cost,revision,actor,created_at
            FROM finance_prices ORDER BY created_at DESC,sku LIMIT 30""")
                )
            )
            .mappings()
            .all()
        )
        changes = (
            (
                await conn.execute(
                    text("""SELECT revision,actor,created_at,period FROM finance_policy
            ORDER BY revision DESC LIMIT 10""")
                )
            )
            .mappings()
            .all()
        )
        last_balance = (
            await conn.execute(
                text("""SELECT provider_last_balance, status_updated_at FROM topup
            WHERE provider_last_balance>0 ORDER BY status_updated_at DESC LIMIT 1""")
            )
        ).first()
    # JSON decoding, analytics and aggregations must not monopolize the ASGI loop.
    import asyncio

    return await asyncio.to_thread(
        _aggregate,
        period,
        cash,
        market,
        sample,
        rev,
        p,
        overhead,
        volume,
        orders,
        products,
        prices,
        changes,
        last_balance,
    )


def _aggregate(
    period,
    cash,
    market,
    sample,
    rev,
    p,
    overhead,
    volume,
    orders,
    products,
    prices,
    changes,
    last_balance,
):
    totals = dict.fromkeys(
        (
            "success",
            "sales",
            "cost",
            "fees",
            "discount",
            "pending",
            "received",
            "refunds",
            "open",
            "estimated",
            "risk",
            "missing",
            "internal",
            "attempts",
        ),
        0,
    )
    daily = defaultdict(int)
    sales = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    ledger = []
    for row in orders:
        price = int(row.price or 0)
        refunded = row.payment_status in ("REFUND", "REFUNDED") or row.refund_status == "REFUNDED"
        paid = row.payment_status == "PAID" and not refunded
        delivered = row.topup_status == "SUCCESS"
        success = paid and delivered
        internal = row.payment_method in ("WALLET", "FREE_PROMO")
        actual = (
            0
            if internal
            else (
                row.fee
                if row.fee is not None
                else invoice_fee(row.tripay_payload, None)
            )
        )
        fee = int(actual if actual is not None else row.merchant_fee or 0)
        cost = int(row.provider_price or row.product_cost or 0) if delivered else 0
        stamp = datetime.fromisoformat(str(row.created_at)) + timedelta(hours=7)
        day = stamp.strftime("%Y-%m-%d")
        totals["attempts"] += 1
        band = sales[row.nominal][price]
        band[0] += 1
        if not paid and not refunded:
            continue
        totals["fees"] += fee
        totals["cost"] += cost
        totals["estimated"] += int(
            actual is None or (delivered and not row.provider_price)
        )
        totals["missing"] += int(
            (actual is None and not row.merchant_fee) or (delivered and cost <= 0)
        )
        totals["refunds"] += price if refunded else 0
        totals["open"] += int(paid and not delivered)
        if paid and not internal and not row.bank_ref:
            totals["pending"] += price - fee
        totals["received"] += int(row.received or 0)
        if success:
            totals["sales"] += price
            totals["success"] += 1
            totals["discount"] += int(row.promo_discount_amount or 0)
            totals["internal"] += price if internal else 0
            band[1] += 1
        contribution = (price if success else 0) - cost - fee
        band[2] += contribution
        daily[day] += contribution
        totals["risk"] += int(
            success and contribution - (row.overhead or 0) - (row.reserve or 0) < 0
        )
        ledger.append(
            {
                "id": row.id,
                "day": day,
                "sku": row.nominal,
                "method": row.payment_method,
                "gateway": row.gateway or row.payment_method,
                "price": price,
                "cost": cost,
                "fee": fee,
                "net": price - fee,
                "contribution": contribution,
                "revision": row.revision,
                "status": "Refund" if refunded else row.topup_status,
                "settlement": row.bank_ref
                or (
                    "Periksa refund"
                    if refunded
                    else "Internal"
                    if internal
                    else "Belum cair"
                ),
                "estimate": actual is None or (delivered and not row.provider_price),
            }
        )
    contribution = sum(daily.values())
    totals["fixed"] = p.fixed()
    totals["weekly"] = {}
    for day, value in daily.items():
        week = datetime.fromisoformat(day).strftime("%G-W%V")
        totals["weekly"][week] = totals["weekly"].get(week, 0) + value
    totals["profit"] = contribution - p.fixed()

    totals["margin"] = (
        round(100 * totals["profit"] / totals["sales"], 2) if totals["sales"] else None
    )
    totals["breakeven"] = (
        ceildiv(p.fixed() * totals["success"], contribution)
        if contribution > 0
        else None
    )
    totals["projection"] = None
    if period == month():
        span = bounds(period)
        days = (span["end"] - span["start"]).days
        totals["projection"] = (
            round(contribution * days / datetime.now(WIB).day) - p.fixed()
        )
    insights = []
    for sku, bands in sales.items():
        # Only compare observed prices with enough attempts. No automatic demand changes.
        eligible = [
            (counts[2] / counts[0], price)
            for price, counts in bands.items()
            if counts[0] >= 20
        ]
        insights.append(
            {
                "sku": sku,
                "attempts": sum(x[0] for x in bands.values()),
                "success": sum(x[1] for x in bands.values()),
                "contribution": sum(x[2] for x in bands.values()),
                "candidate": max(eligible)[1] if len(eligible) > 1 else None,
            }
        )
    recommendations = [
        dict(
            sku=s,
            name=name,
            category=cat,
            cost=int(cost or 0),
            current=int(price or 0),
            **recommend(p, overhead, s, cat, int(cost or 0), market),
        )
        for s, name, cat, cost, price in products
    ]
    from app.services import dana_qris

    simulation = [
        {"name": r.name, "fee": r.fee(sample), "live": i == 0}
        for i, r in enumerate(p.rates)
        if r.available
    ]
    if dana_qris.enabled():
        simulation.append(
            {"name": "DANA QRIS", "fee": dana_qris.fee(sample), "live": True}
        )
    return {
        "period": period,
        "revision": rev,
        "policy": p.model_dump(),
        "overhead": overhead,
        "volume": volume,
        "totals": totals,
        "allocation": split_cash(p, cash),
        "daily": dict(sorted(daily.items())),
        "ledger": ledger,
        "changes": [dict(x) for x in changes],
        "prices": [dict(x) for x in prices],
        "insights": sorted(insights, key=lambda i: i["contribution"], reverse=True),
        "recommendations": recommendations,
        "balance": list(last_balance) if last_balance else None,
        "simulation": sorted(simulation, key=lambda r: r["fee"]),
    }


def workbook(report):
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    book = Workbook(write_only=True)

    def sheet(name, headers, rows):
        page = book.create_sheet(name)
        page.freeze_panes = "B2"
        page.append(headers)
        for row in rows:
            cells = []
            for v in row:
                if isinstance(v, str):
                    v = WriteOnlyCell(page, value=ILLEGAL_CHARACTERS_RE.sub("", v))
                    v.data_type = "s"
                cells.append(v)
            page.append(cells)

    sheet(
        "Ringkasan",
        ["Metrik " + report["period"], "Nilai"],
        ((k, v) for k, v in report["totals"].items() if not isinstance(v, dict)),
    )
    fields = [
        "day",
        "id",
        "sku",
        "gateway",
        "method",
        "status",
        "price",
        "cost",
        "fee",
        "contribution",
        "settlement",
        "revision",
        "estimate",
    ]
    sheet(
        "Pesanan",
        [
            "Tanggal WIB",
            "ID",
            "SKU",
            "Penyedia",
            "Metode",
            "Status",
            "Harga",
            "Modal",
            "Biaya",
            "Kontribusi",
            "Pencairan",
            "Revisi",
            "Estimasi",
        ],
        ([r[k] for k in fields] for r in report["ledger"]),
    )
    sheet(
        "Biaya",
        ["Nama", "Jumlah", "Periode"],
        ((r["name"], r["amount"], r["period"]) for r in report["policy"]["expenses"]),
    )
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
