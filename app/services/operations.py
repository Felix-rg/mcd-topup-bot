"""Owner-only operations. Alerts never submit or retry a purchase."""

import asyncio
import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text

from app.core import connections
from app.core.settings import settings
from app.database import db_transaction
from app.services import admin_security, catalog_automation, finance, supplier_funds, tripay_service
from app.services.provider_settings import get_provider_runtime_settings

log = logging.getLogger(__name__)
WIB = timezone(timedelta(hours=7))
DDL = (
    """CREATE TABLE IF NOT EXISTS ops_payment_reviews (
        order_id TEXT PRIMARY KEY REFERENCES topup(id), reason TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_ops_payment_status ON topup(payment_status,topup_status,created_at)",
    """CREATE TABLE IF NOT EXISTS ops_delivery (
        channel TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, token TEXT NOT NULL,
        retry_at BIGINT NOT NULL, sent_at BIGINT, error INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS ops_watch (
        order_id TEXT PRIMARY KEY REFERENCES topup(id), requested_at BIGINT NOT NULL, actor TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_ops_customer_period ON topup(customer_id,created_at)",
)
_gateway = (0, None)


async def install(engine):
    from app.services.growth import DDL as growth_tables
    from app.services.member_benefits import DDL as benefits_tables

    async with engine.begin() as db:
        for statement in (*DDL, *growth_tables, *benefits_tables):
            await db.execute(text(statement))


def telegram():
    token = os.getenv("LIXAFA_ALERT_TOKEN", "").strip()
    chat = os.getenv("LIXAFA_ALERT_CHAT", "").strip()
    if re.fullmatch(r"[0-9]+:[a-zA-Z0-9_-]{20,}", token) and re.fullmatch(r"-?[0-9]+", chat):
        return token, chat


def send(message):
    # Keep the token-bearing URL out of HTTP client logs and never follow redirects.
    token, chat = telegram()
    client = http.client.HTTPSConnection("api.telegram.org", timeout=8)
    try:
        body = json.dumps(dict(chat_id=chat, text=message[:3800], disable_web_page_preview=True))
        client.request("POST", f"/bot{token}/sendMessage", body, {"Content-Type": "application/json"})
        reply = client.getresponse()
        return reply.status == 200 and json.loads(reply.read(65536)).get("ok") is True
    finally:
        client.close()


async def deliver(channel, signature, message, interval):
    if not telegram():
        return
    now, token = int(time.time()), uuid4().hex
    fingerprint = hashlib.sha256(signature.encode()).hexdigest()
    async with db_transaction() as db:
        won = await db.scalar(
            text("""
            INSERT INTO ops_delivery(channel,fingerprint,token,retry_at)
            VALUES(:c,:f,:t,:lease)
            ON CONFLICT(channel) DO UPDATE SET fingerprint=:f,token=:t,retry_at=:lease
            WHERE ops_delivery.retry_at<=:now OR (ops_delivery.fingerprint<>:f
                AND ops_delivery.token='' AND ops_delivery.error=0
                AND COALESCE(ops_delivery.sent_at,0)<=:cool)
            RETURNING token
        """),
            dict(c=channel, f=fingerprint, t=token, lease=now + 120, now=now, cool=now - 600),
        )
    if not won:
        return
    try:
        ok = await asyncio.to_thread(send, message)
    except Exception:
        ok = False
    async with db_transaction() as db:
        await db.execute(
            text("""
            UPDATE ops_delivery SET token='',retry_at=:retry,error=:err,
                sent_at=CASE WHEN :err=0 THEN :now ELSE sent_at END WHERE channel=:c AND token=:t
        """),
            dict(c=channel, t=token, now=now, retry=now + (interval if ok else 300), err=int(not ok)),
        )


async def gateway(runtime):
    global _gateway
    if not runtime.get("tripay_api_key"):
        return None
    if _gateway[0] < time.monotonic():
        try:
            response = await asyncio.wait_for(tripay_service.get_payment_channels(), 7)
            rows = response.get("data")
            count = (
                sum(
                    1
                    for r in rows
                    if isinstance(r, dict)
                    and r.get("active") in (True, 1, "1")
                    and r.get("maintenance") not in (True, 1, "1")
                )
                if response.get("success") and isinstance(rows, list)
                else 0
            )
        except Exception:
            count = 0
        _gateway = (time.monotonic() + 300, count)
    return _gateway[1]


def backup_check():
    try:
        last = datetime.fromisoformat(connections.receipt().read_text().strip())
        age = (datetime.now(timezone.utc) - last).total_seconds()
        failed = connections.receipt().with_name("backup-failed").exists()
        return (
            not failed and 0 <= age < 30 * 3600,
            ("Gagal · terakhir lolos " if failed else "Lolos uji pulih ")
            + last.astimezone(WIB).strftime("%d/%m %H.%M WIB"),
        )
    except (OSError, ValueError, TypeError):
        return False, "Belum ada bukti uji pemulihan"


async def sales(db, day, days=1):
    start = datetime.combine(day, datetime.min.time()) - timedelta(hours=7)
    counts = (
        (
            await db.execute(
                text("""
        SELECT COUNT(*) AS orders,
            COUNT(CASE WHEN payment_status='PAID' AND topup_status='FAILED' THEN 1 END) AS failed,
            COUNT(CASE WHEN payment_status IN ('REFUND','REFUNDED') THEN 1 END) AS refunds
        FROM topup WHERE created_at>=:a AND created_at<:b
    """),
                dict(a=start, b=start + timedelta(days=days)),
            )
        )
        .mappings()
        .one()
    )
    totals = {**counts, "revenue": 0, "success": 0, "cost": 0, "fees": 0, "discounts": 0, "missing": 0}
    # Prefer settlement, then the actual merchant fee in the invoice, then the quote.
    # Stream rows so a busy day does not load all provider payloads into memory.
    async with db.stream(
        text("""
        SELECT COALESCE(t.price,t.amount-COALESCE(t.payment_fee,0)) AS revenue,
            COALESCE(NULLIF(t.provider_price,0),t.product_cost,0) AS cost,
            s.fee,t.tripay_payload,q.merchant_fee,t.payment_method,
            COALESCE(t.promo_discount_amount,0) AS discount
        FROM topup t LEFT JOIN finance_quotes q ON q.order_id=t.id
        LEFT JOIN finance_settlements s ON s.order_id=t.id
        WHERE t.created_at>=:a AND t.created_at<:b AND t.payment_status='PAID' AND t.topup_status='SUCCESS'
    """),
        dict(a=start, b=start + timedelta(days=days)),
    ) as result:
        async for r in result.mappings():
            fee = r["fee"]
            if fee is None:
                fee = (
                    0
                    if r["payment_method"] in ("WALLET", "FREE_PROMO")
                    else finance.invoice_fee(r["tripay_payload"], r["merchant_fee"])
                )
            totals["success"] += 1
            totals["revenue"] += int(r["revenue"] or 0)
            totals["cost"] += int(r["cost"])
            totals["fees"] += int(fee or 0)
            totals["discounts"] += int(r["discount"])
            totals["missing"] += int(r["cost"] <= 0 or fee is None or r["revenue"] is None)
    totals["visits"] = await db.scalar(
        text("SELECT COUNT(*) FROM store_visits WHERE visit_day>=:day AND visit_day<:end"),
        dict(day=day.isoformat(),end=(day+timedelta(days=days)).isoformat())
    )
    totals["margin"] = None if totals["missing"] else totals["revenue"] - totals["cost"] - totals["fees"]
    return dict(day=day.isoformat(), **totals)


ISSUES = """WITH flagged AS (
    SELECT id, created_at, payment_status, topup_status,
        CASE WHEN (payment_status='UNPAID' AND (NULLIF(payment_reference,'') IS NOT NULL OR payment_creation_outcome='SENT_UNKNOWN'))
          OR (payment_status='PAID' AND topup_status IN ('PROCESSING','PENDING_PROVIDER')
              AND provider_outcome IN ('SENT_UNKNOWN','PENDING_PROVIDER')) THEN 1 ELSE 0 END AS checkable,
        CASE WHEN refund_status='PAYMENT_RECEIVED_AFTER_CANCEL' THEN 'late'
            WHEN EXISTS (SELECT 1 FROM ops_payment_reviews r WHERE r.order_id=topup.id) THEN 'mismatch'
            WHEN payment_status='PAID' AND topup_status='FAILED' THEN 'failed'
            WHEN payment_status='PAID' AND provider_outcome='SENT_UNKNOWN' AND (provider_claim_expires_at IS NULL OR provider_claim_expires_at<=CURRENT_TIMESTAMP) THEN 'unknown'
            WHEN payment_status='PAID' AND created_at<=:cut AND topup_status IN ('PROCESSING','PENDING_PROVIDER') THEN 'delayed'
            WHEN payment_status='UNPAID' AND created_at<=:cut AND (payment_creation_outcome='SENT_UNKNOWN'
                OR (payment_reference IS NOT NULL AND payment_expired_at<=CURRENT_TIMESTAMP)) THEN 'payment'
        END AS issue FROM topup WHERE payment_status IN ('PAID','UNPAID','CANCELED','CANCELLED','EXPIRED','FAILED')
          AND COALESCE(refund_status,'')<>'REFUNDED' AND (topup_status<>'SUCCESS' OR refund_status='PAYMENT_RECEIVED_AFTER_CANCEL')
)"""
LABELS = dict(
    late="Pembayaran setelah tagihan ditutup",
    mismatch="Periksa selisih pembayaran TriPay",
    failed="Lunas, pengisian gagal",
    unknown="Hasil pengiriman belum pasti",
    delayed="Pesanan lunas belum selesai",
    payment="Periksa status tagihan",
)


async def analytics():
    """Two adjacent 30-day windows of calendar dates in WIB, including today."""
    today = datetime.now(WIB).date()
    first = today - timedelta(days=29)
    start = datetime.combine(first, datetime.min.time()) - timedelta(hours=7)
    async with db_transaction() as db:
        report = await sales(db,first,30)
        cohort = (await db.execute(text("""
            WITH buyers AS (
                SELECT customer_id,
                    SUM(CASE WHEN created_at<:start THEN 1 ELSE 0 END) AS prior,
                    SUM(CASE WHEN created_at>=:start THEN 1 ELSE 0 END) AS recent
                FROM topup WHERE customer_id IS NOT NULL AND payment_status='PAID'
                    AND topup_status='SUCCESS' AND price>0 AND COALESCE(refund_status,'')=''
                    AND created_at>=:prev AND created_at<:until
                GROUP BY customer_id
            )
            SELECT COUNT(CASE WHEN prior>0 THEN 1 END) AS previous_buyers,
                   COUNT(CASE WHEN recent>0 THEN 1 END) AS buyers,
                   COUNT(CASE WHEN recent>0 AND prior>0 THEN 1 END) AS retained,
                   COUNT(CASE WHEN recent>1 THEN 1 END) AS repeat_buyers
            FROM buyers
        """),dict(start=start,prev=start-timedelta(days=30),until=start+timedelta(days=30)))).mappings().one()
        retention = round(100*cohort["retained"]/cohort["previous_buyers"],1) if cohort["previous_buyers"] else None
        return dict(**report,**cohort,through=today.isoformat(),retention=retention)


async def snapshot():
    from app import engine

    now = datetime.now(timezone.utc)
    runtime = await get_provider_runtime_settings()
    funds, channels = await asyncio.gather(
        supplier_funds.overview(), gateway(runtime), return_exceptions=True
    )
    rows = []

    def add(title, healthy, note):
        rows.append(dict(title=title, ok=healthy, detail=note))

    add("Server & database", True, "Panel dan kueri aktif")
    age = (now - engine.last_cycle).total_seconds() if engine.last_cycle else None
    add(
        "Mesin transaksi",
        age is not None
        and age < max(300, settings.engine_poll_interval_seconds * 3)
        and not engine.task_failures,
        (
            "Ada tugas gagal"
            if engine.task_failures
            else f"Siklus terakhir {int(age)} detik lalu" if age is not None else "Belum berjalan"
        ),
    )
    if isinstance(funds, dict) and funds["balance"] is not None and funds["committed"] is not None:
        low = float(runtime.get("digiflazz_low_balance_threshold") or 0)
        add(
            "Digiflazz",
            funds["available"] > 0 and funds["balance"] >= low,
            f"Tersedia Rp{funds['available']:,}".replace(",", "."),
        )
    else:
        add(
            "Digiflazz",
            None if funds is None else False,
            "Pemantauan mati" if funds is None else "Saldo belum terkonfirmasi",
        )
    add(
        "TriPay",
        None if channels is None else bool(channels) and isinstance(channels, int),
        (
            f"{channels} metode aktif"
            if isinstance(channels, int) and channels
            else "Belum dikonfigurasi" if channels is None else "Metode belum terbaca"
        ),
    )
    add("Backup", *backup_check())
    if connections.FILE.parent.is_dir():
        disk = shutil.disk_usage(connections.FILE.parent)
        add(
            "Disk aplikasi", disk.free > max(disk.total // 10, 1024**3), f"Sisa {disk.free / 1024**3:.1f} GiB"
        )
    async with db_transaction() as db:
        state = await catalog_automation._state(db)
        source = catalog_automation.stamp(state["source_at"])
        fresh = (
            source
            and catalog_automation._expires(source, catalog_automation._policy(state))
            > catalog_automation.now_utc()
        )
        add(
            "Katalog",
            bool(fresh and not state["last_error"]) if state["enabled"] else None,
            (
                "Nonaktif"
                if not state["enabled"]
                else (
                    "Sinkronisasi bermasalah"
                    if state["last_error"]
                    else "Harga berlaku" if fresh else "Harga kedaluwarsa"
                )
            ),
        )
        queue = [
            dict(r)
            for r in (
                await db.execute(
                    text(ISSUES + """
            SELECT *,COUNT(*) OVER() AS total,
            EXISTS(SELECT 1 FROM care_threads h WHERE h.oid=flagged.id AND h.scope='live'
                AND h.stage IN ('queue','active','waiting')) AS has_chat
            FROM flagged WHERE issue IS NOT NULL
            ORDER BY CASE issue WHEN 'late' THEN 1 WHEN 'mismatch' THEN 1 WHEN 'failed' THEN 2 ELSE 3 END, created_at LIMIT 50
        """),
                    dict(cut=now.replace(tzinfo=None) - timedelta(minutes=5)),
                )
            ).mappings()
        ]
        for row in queue:
            row["label"] = LABELS[row["issue"]]
        count = queue[0]["total"] if queue else 0
        care = await db.scalar(text("SELECT COUNT(*) FROM care_threads WHERE scope='live' AND stage='queue'"))
        alert_error = await db.scalar(text("SELECT MAX(error) FROM ops_delivery"))
        daily = await sales(db, now.astimezone(WIB).date())
    add(
        "Telegram",
        False if alert_error else True if telegram() else None,
        "Gagal kirim, cek konfigurasi" if alert_error else "Dikonfigurasi" if telegram() else "Belum diatur",
    )
    return dict(health=rows, queue=queue, count=count, care=care, daily=daily, checked=now.isoformat())


async def nudge(order_id, actor):
    """Request an earlier reconciliation without changing outcome, claims, or IDs."""
    from app import engine

    now = int(time.time())
    async with db_transaction() as db:
        args = dict(id=order_id, now=now, actor=actor, cut=now - 120)
        row = await db.scalar(
            text("""
            INSERT INTO ops_watch(order_id,requested_at,actor)
            SELECT id,:now,:actor FROM topup WHERE id=:id
            ON CONFLICT(order_id) DO UPDATE SET requested_at=:now,actor=:actor
            WHERE ops_watch.requested_at<=:cut RETURNING order_id
        """),
            args,
        )
        if not row:
            raise HTTPException(409, "Tunggu dua menit atau periksa ID pesanan.")
        eligible = await db.scalar(
            text("""
            SELECT id FROM topup WHERE id=:id AND (
                (payment_status='UNPAID' AND (NULLIF(payment_reference,'') IS NOT NULL OR payment_creation_outcome='SENT_UNKNOWN'))
                OR (payment_status='PAID' AND topup_status IN ('PROCESSING','PENDING_PROVIDER')
                    AND provider_outcome IN ('SENT_UNKNOWN','PENDING_PROVIDER')))
        """),
            args,
        )
        if not eligible:
            raise HTTPException(409, "Status ini tidak memerlukan pengecekan otomatis.")
    await engine.reconcile_one(order_id)
    return {"ok": True}


async def tick():
    if not telegram():
        return
    status = await snapshot()
    issues = [
        r["title"] + " · " + r["detail"]
        for r in status["health"]
        if r["ok"] is False and r["title"] != "Telegram"
    ]
    queue = status["queue"]
    if issues or queue or status["care"]:
        details = [r["label"] + " · " + str(r["id"]) for r in queue[:5]]
        title = f"LIXAFA · {status['count']} pesanan perlu dicek · {status['care']} antrean Care"
        panel = admin_security.origin(settings)
        await deliver(
            "alerts",
            str([title, details, [r.split(" · ")[0] for r in issues]]),
            "\n".join([title, *issues, *details, panel]),
            3600,
        )
    today = datetime.now(WIB)
    if today.hour or today.minute >= 10:
        day = today.date() - timedelta(days=1)
        async with db_transaction() as db:
            if await db.scalar(
                text("SELECT 1 FROM ops_delivery WHERE channel=:id AND sent_at IS NOT NULL"),
                {"id": "daily:" + day.isoformat()},
            ):
                return
            d = await sales(db, day)
        values = [
            f"{title} Rp{d[k]:,}".replace(",", ".") if d[k] is not None else "Margin belum lengkap"
            for k, title in [
                ("revenue", "Omzet"),
                ("cost", "Modal"),
                ("fees", "Biaya merchant"),
                ("discounts", "Potongan"),
                ("margin", "Estimasi margin"),
            ]
        ]
        await deliver(
            "daily:" + d["day"],
            d["day"],
            "\n".join(
                [
                    f"LIXAFA · {day} WIB",
                    f"{d['visits']} pengunjung · {d['success']}/{d['orders']} sukses",
                    f"{d['failed']} lunas gagal · {d['refunds']} refund",
                    *values,
                ]
            ),
            86400,
        )


async def scheduler():
    failures, next_warning = 0, 0
    while True:
        await asyncio.sleep(60)
        try:
            async with asyncio.timeout(45):
                await tick()
            failures = 0
        except Exception as exc:
            failures += 1
            # Local throttle still works when the database is unreachable.
            if failures >= 2 and telegram() and time.monotonic() >= next_warning:
                try:
                    ok = await asyncio.to_thread(
                        send, "LIXAFA · Pemantauan gagal dua kali. Periksa aplikasi dan database."
                    )
                except Exception:
                    ok = False
                next_warning = time.monotonic() + (3600 if ok else 300)
            log.warning("Monitor owner: %s", type(exc).__name__)
