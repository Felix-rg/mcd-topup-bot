"""First-party storefront counts. No IP, user agent, path, order or account is stored."""
import asyncio
import hashlib
import hmac
import logging
import re
import secrets
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text

from app.core.settings import settings
from app.database import db_execute, db_query

WIB = timezone(timedelta(hours=7))
COOKIE = "lx_visit"
PAGES = re.compile(r"/(?:web/index\.html|promo/latest|(?:informasi|p|game)/[^/]+)?")
BOT = re.compile(r"bot\b|crawler|spider|slurp|preview|headless|facebookexternalhit|monitor|^curl/|^wget/|^python-", re.I)
logger = logging.getLogger(__name__)


async def install(engine):
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS store_visits (
                visit_day TEXT NOT NULL, visitor_hash TEXT NOT NULL,
                PRIMARY KEY (visit_day, visitor_hash)
            )
        """))


def now_wib():
    return datetime.now(WIB)


def today():
    return now_wib().date()


def is_visit(request, response):
    headers = request.headers
    agent = headers.get("user-agent", "")
    return (
        request.method == "GET" and response.status_code == 200
        and PAGES.fullmatch(request.url.path)
        and response.headers.get("content-type", "").startswith("text/html")
        and headers.get("sec-fetch-dest", "document") == "document"
        and "text/html" in headers.get("accept", "").lower()
        and not any("prefetch" in headers.get(k, "").lower() for k in ("purpose", "sec-purpose", "x-moz"))
        and headers.get("dnt") != "1" and headers.get("sec-gpc") != "1"
        and agent and not BOT.search(agent)
    )


def _digest(value):
    return hmac.new(settings.secret_key.encode(), ("store-visit:" + value).encode(), hashlib.sha256).hexdigest()


async def record(request, response):
    now = now_wib()
    day = now.date().isoformat()
    previous = request.cookies.get(COOKIE, "")
    token = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.([a-f0-9]{32})\.([a-f0-9]{64})", previous)
    if token and previous.startswith(day[:4]) and hmac.compare_digest(token[3], _digest(f"{token[1]}.{token[2]}")):
        if token[1] == day:
            return
        visitor = token[2]
    else:
        visitor = secrets.token_hex(16)
    # Parallel tabs with the same cookie are counted only once, even across workers.
    await db_execute("""
        INSERT INTO store_visits (visit_day, visitor_hash) VALUES (:day, :visitor)
        ON CONFLICT (visit_day, visitor_hash) DO NOTHING
    """, {"day": day, "visitor": _digest(f"{now.year}:{visitor}")})
    value = f"{day}.{visitor}"
    response.set_cookie(COOKIE, f"{value}.{_digest(value)}", httponly=True, samesite="lax",
                        secure=settings.is_production or request.url.scheme == "https",
                        expires=datetime(now.year + 1, 1, 1, tzinfo=WIB).astimezone(timezone.utc))
    response.headers["Cache-Control"] = "private, no-store"


async def track(request, response):
    if is_visit(request, response):
        try:
            await asyncio.wait_for(record(request, response), timeout=0.6)
        except Exception as exc:
            # Analytics must never take down customer pages or log visitor identifiers.
            logger.warning("Statistik pengunjung tidak tersedia (%s)", type(exc).__name__)


async def report(day: date):
    year = f"{day.year:04d}"
    month = day.isoformat()[:7]
    start = day - timedelta(days=6)
    totals = await db_query("""
        SELECT COUNT(DISTINCT CASE WHEN visit_day BETWEEN :first AND :last THEN visitor_hash END),
               COUNT(DISTINCT visitor_hash), (SELECT MIN(visit_day) FROM store_visits)
        FROM store_visits WHERE visit_day BETWEEN :jan AND :dec
    """, {"first": month + "-01", "last": month + "-31", "jan": year + "-01-01", "dec": year + "-12-31"})
    counts = dict(await db_query("""
        SELECT visit_day, COUNT(*) FROM store_visits
        WHERE visit_day BETWEEN :start AND :day GROUP BY visit_day
    """, {"start": start.isoformat(), "day": day.isoformat()}))
    week = []
    for i in range(7):
        label = (start + timedelta(days=i)).isoformat()
        week.append({"date": label, "count": counts.get(label, 0)})
    monthly, yearly, first = totals[0]
    return {"date": day.isoformat(), "today": today().isoformat(), "first_visit": first,
            "day": week[-1]["count"], "month": monthly, "year": yearly, "week": week}
