"""Local purchase commitments. Only an actual order can reserve funds."""
import asyncio
import re
from decimal import Decimal
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import text

from app.core.settings import settings
from app.database import db_transaction
from app.services.digiflazz_service import get_digiflazz_balance

UNAVAILABLE = "Nominal sementara tidak tersedia. Pilih nominal lain atau coba lagi nanti."
_preview = (0.0, None)
_refresh = asyncio.Lock()


def required():
    return settings.app_env in ("production", "staging") or settings.digiflazz_balance_watch_enabled


async def _balance():
    if not settings.digiflazz_balance_watch_enabled:
        return None
    try:
        reply = await asyncio.wait_for(get_digiflazz_balance(), timeout=5)
        data = reply["data"]
        amount = str(data["deposit"])
        if (reply.get("_provider_outcome") == "RESPONDED" and str(data.get("rc", "00")) == "00"
                and re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]+)?", amount)):
            return int(Decimal(amount))
    except (TimeoutError, KeyError, TypeError, ValueError, AttributeError, OSError):
        pass
    return None


async def _committed(conn):
    # Count before fetching the live balance. A concurrent fulfillment can then
    # only make this estimate conservative, never free the same money twice.
    amount, unknown = (await conn.execute(text("""
        SELECT COALESCE(SUM(product_cost),0),
               COUNT(CASE WHEN COALESCE(product_cost,0)<=0 THEN 1 END)
        FROM topup
        WHERE payment_status='UNPAID' OR
            (payment_status='PAID' AND COALESCE(topup_status,'') NOT IN ('SUCCESS','FAILED'))
    """))).one()
    return None if unknown else int(amount)


async def check_order(conn, cost):
    """Called inside persist_order_with_promotions before the order INSERT.

    SQLite already holds BEGIN IMMEDIATE. PostgreSQL locks remain until the
    order and debit commit, so the next checkout sees the new reservation.
    """
    if not required():
        return
    if cost <= 0:
        raise HTTPException(409, UNAVAILABLE)
    if conn.dialect.name == "postgresql":
        if not await conn.scalar(text("SELECT pg_try_advisory_xact_lock(584219703)")):
            raise HTTPException(409, "Sedang memeriksa ketersediaan. Coba lagi sebentar.")
    held = await _committed(conn)
    balance = await _balance()
    if balance is None or held is None:
        raise HTTPException(503, "Ketersediaan produk belum bisa dipastikan. Coba lagi nanti.")
    if held + cost + settings.digiflazz_reserve_floor > balance:
        raise HTTPException(409, UNAVAILABLE)


async def overview():
    global _preview
    if not required():
        return None
    async with _refresh:
        if monotonic() >= _preview[0]:
            _preview = (monotonic() + 30, await _balance())
    balance = _preview[1]
    async with db_transaction() as conn:
        held = await _committed(conn)
    floor = settings.digiflazz_reserve_floor
    free = max(0, balance - held - floor) if balance is not None and held is not None else 0
    return dict(balance=balance, committed=held, floor=floor, available=free)
