import asyncio
import logging
import re
from html import escape
from urllib.parse import quote
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Deque, Optional, Tuple

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from sqlalchemy import text

from app.core.database import get_engine, initialize_database_runtime
from app.core.settings import settings
from app.core import connections
from app.engine import auto_engine_loop
from app.services.store_footer import storefront_html
from app.services import game_pages, operations, visitors, admin_security, catalog_automation, catalog_popularity, media, provider_media
from app.services.care import install as install_care
from app.routes import topup_routes, trial, care
from app.routes.admin_routes import router as admin_router

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
ORDER_PATHS = {"/topup", "/api/postpaid/inquiry", "/api/pln/inquiry", "/api/customer/wallet/open-payment"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    await initialize_database_runtime()
    if settings.allows_automatic_schema_bootstrap:
        await install_care()
    engine_task = asyncio.create_task(auto_engine_loop())
    app.state.engine_task = engine_task
    catalog_task = asyncio.create_task(catalog_automation.scheduler())
    app.state.catalog_task = catalog_task
    popularity = asyncio.create_task(catalog_popularity.scheduler())
    monitor = asyncio.create_task(operations.scheduler())
    covers = asyncio.create_task(provider_media.scheduler())
    try:
        yield
    finally:
        monitor.cancel()
        covers.cancel()
        popularity.cancel()
        await asyncio.gather(monitor, covers, popularity, return_exceptions=True)
        catalog_task.cancel()
        engine_task.cancel()
        await asyncio.gather(catalog_task, return_exceptions=True)
        try:
            await engine_task
        except asyncio.CancelledError:
            pass
        finally:
            await get_engine().dispose()


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Platform top-up digital modern untuk pulsa dan game",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
)

RateRule = Tuple[str, str, int, int]
RATE_LIMIT_RULES: tuple[RateRule, ...] = (
    ("POST", "/api/care", 60, 60),
    ("POST", "/admin/api/care", 120, 60),
    ("GET", "/uji/api/payment/fees", 60, 60),
    ("GET", "/api/payment/fees", 60, 60),
    ("POST", "/uji/topup", 15, 60),
    ("POST", "/uji/api/postpaid/inquiry", 30, 60),
    ("POST", "/uji/api/promos/quote", 90, 60),
    ("POST", "/topup", 30, 60),
    ("POST", "/api/postpaid/inquiry", 20, 60),
    ("POST", "/api/pln/inquiry", 30, 60),
    ("POST", "/check-nickname", 60, 60),
    ("POST", "/api/customer/register", 5, 300),
    ("POST", "/api/customer/google", 10, 300),
    ("POST", "/api/customer/login", 12, 60),
    ("POST", "/api/customer/redeem", 10, 60),
    ("POST", "/admin/api/rewards", 5, 60),
    ("POST", "/api/customer/wallet/open-payment", 10, 60),
    ("POST", "/api/customer/wallet/sync-open-payment", 20, 60),
    ("POST", "/api/support/tickets", 10, 60),
    ("POST", "/admin/api/connections", 10, 300),
    ("POST", "/admin/login", 10, 60),
)
ORDER_STATUS_RATE_RULE: RateRule = ("GET", "/topup/", 30, 60)
_rate_limit_buckets: OrderedDict[str, Deque[float]] = OrderedDict()


def _client_ip(request: Request) -> str:
    # A proxy must only be trusted after it has been explicitly configured.
    # Reading this client-controlled header here would let callers bypass the
    # process-local rate limit by rotating X-Forwarded-For values.
    return request.client.host if request.client else "unknown"


def _rate_rule_for(request: Request) -> Optional[RateRule]:
    path = request.url.path.rstrip("/") or "/"
    method = request.method.upper()
    if method == ORDER_STATUS_RATE_RULE[0] and path.startswith(ORDER_STATUS_RATE_RULE[1]):
        return ORDER_STATUS_RATE_RULE
    for rule in RATE_LIMIT_RULES:
        rule_method, rule_path, _, _ = rule
        if method == rule_method and path == rule_path:
            return rule
    return None


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    rule = _rate_rule_for(request)
    if not rule:
        return await call_next(request)

    method, path, max_requests, window_seconds = rule
    now = time.monotonic()
    bucket_key = f"{method}:{path}:{_client_ip(request)}"
    bucket = _rate_limit_buckets.setdefault(bucket_key, deque())
    _rate_limit_buckets.move_to_end(bucket_key)
    if len(_rate_limit_buckets) > 20000:
        _rate_limit_buckets.popitem(last=False)
    while bucket and now - bucket[0] > window_seconds:
        bucket.popleft()

    if len(bucket) >= max_requests:
        retry_after = max(1, int(window_seconds - (now - bucket[0]))) if bucket else window_seconds
        return JSONResponse(
            status_code=429,
            content={"success": False, "message": "Terlalu banyak request, coba lagi sebentar."},
            headers={"Retry-After": str(retry_after)},
        )

    bucket.append(now)
    return await call_next(request)


@app.middleware("http")
async def storefront_guard(request: Request, call_next):
    path = request.scope["path"].rstrip("/")
    if path.startswith("/web/") and Path(path).name in ("admin.html", "admin-dashboard.html"):
        return Response(status_code=404)
    if settings.admin_panel and not path and str(request.base_url).rstrip("/") == admin_security.origin(settings):
        return RedirectResponse("/admin", status_code=303)
    if path.startswith("/admin"):
        actual = str(request.base_url).rstrip("/")
        if admin_security.mfa_required(settings) and actual != admin_security.origin(settings):
            return Response(status_code=404)
        source = request.headers.get("origin")
        changing = request.method not in ("GET", "HEAD", "OPTIONS")
        if (source or (changing and admin_security.mfa_required(settings))) and source != actual:
            return JSONResponse({"detail": "Buka panel di alamat resmi."}, status_code=403)
    if request.method in ("POST", "PUT") and path in ("/api/care", "/admin/api/care", "/admin/api/care/live/config", "/admin/api/care/trial/config"):
        size = request.headers.get("content-length", "")
        if not re.fullmatch(r"[0-9]{1,7}", size) or int(size) > 1450000:
            return JSONResponse({"detail": "Pesan terlalu besar. Maksimal gambar 1 MB."}, status_code=413)
    if connections.state.get("trial") and path in ("/api/payment/channels","/api/payment/fees","/api/payment/quote","/api/customer/wallet/sync-open-payment","/check-nickname","/api/promos/quote"):
        return JSONResponse({"detail":"Mode uji aktif. Muat ulang beranda."}, status_code=409)
    if request.method == "POST" and path in ORDER_PATHS and not settings.checkout_for(_client_ip(request)):
        return JSONResponse({"detail": "Transaksi belum dibuka. Tidak ada saldo yang dipotong."}, status_code=503)
    entering = request.method == "POST" and path in ORDER_PATHS
    if entering:
        connections.orders += 1
    try:
        response = await call_next(request)
    finally:
        if entering:
            connections.orders -= 1
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if response.status_code in (200, 304) and re.fullmatch(
        r"/web/(?:promo-card/|provider-card/|uploads/admin/(?:promos|products|logos|content)/)[0-9a-f]{32}\.(?:png|jpe?g|webp|gif)", path
    ):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif response.status_code in (200, 304) and path in ("/web/lixafa.webp", "/api/provider-cover.svg"):
        response.headers["Cache-Control"] = "public, max-age=604800"
    elif response.status_code in (200, 304) and path.startswith(("/web/js/", "/web/css/")):
        response.headers["Cache-Control"] = "public, max-age=86400" if request.query_params.get("v") else "no-cache"
    elif not path.startswith("/web/"):
        response.headers["Cache-Control"] = "no-store"
    if path.startswith(("/admin", "/api/", "/topup/", "/web/", "/health")) or not settings.accepts_orders or settings.checkout_allowed_ips:
        response.headers["X-Robots-Tag"] = "noindex"
    if not connections.state.get("trial") and (
        not settings.admin_panel or str(request.base_url).rstrip("/") != admin_security.origin(settings)
    ):
        await visitors.track(request, response)
    return response


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    if not settings.is_production or not settings.accepts_orders or settings.checkout_allowed_ips:
        return "User-agent: *\nDisallow: /\n"
    return ("User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /topup/\n"
            f"Sitemap: {settings.app_base_url.rstrip('/')}/sitemap.xml\n")


@app.get("/sitemap.xml")
async def sitemap():
    paths = []
    if settings.is_production and settings.accepts_orders and not settings.checkout_allowed_ips and not connections.state.get("trial"):
        pages = (await topup_routes.get_public_pages())["pages"]
        paths = ["/", "/promo/latest", *("/informasi/" + slug for slug in topup_routes.PAGES)] + ["/p/" + quote(page["slug"], safe="") for page in pages]
        paths.extend(game_pages.published(await topup_routes.storefront_catalog()))
    origin = settings.app_base_url.rstrip("/")
    urls = "".join(f"<url><loc>{escape(origin + path)}</loc></url>" for path in paths)
    xml = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    return Response(xml, media_type="application/xml")


@app.get("/health")
async def health(request: Request):
    task = getattr(request.app.state, "engine_task", None)
    try:
        async with asyncio.timeout(4):
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT provider_outcome, payment_reference FROM topup LIMIT 0"))
                await conn.execute(text("SELECT sku FROM products LIMIT 0"))
                await conn.execute(text("SELECT valid_until FROM catalog_auto_listings LIMIT 0"))
                await conn.execute(text("SELECT idempotency_key FROM wallet_ledger LIMIT 0"))
        catalog_task = getattr(request.app.state, "catalog_task", None)
        if task is None or task.done() or catalog_task is None or catalog_task.done():
            raise RuntimeError("engine unavailable")
    except Exception:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok", "checkout_enabled": settings.checkout_for(_client_ip(request)),
            "limited": bool(settings.accepts_orders and settings.checkout_allowed_ips)}


@app.get("/web/index.html", include_in_schema=False)
@app.get("/")
def home():
    if connections.state.get("trial"):
        return RedirectResponse("/uji",status_code=307)
    return HTMLResponse(storefront_html())


@app.get("/game/{slug}", response_class=HTMLResponse)
async def game_page(slug: str):
    if connections.state.get("trial"):
        return RedirectResponse("/uji", status_code=307)
    if not re.fullmatch(r"[a-z0-9-]{1,80}-[0-9a-f]{10}", slug):
        raise HTTPException(404, "Game tidak ditemukan.")
    games = game_pages.published(await topup_routes.storefront_catalog())
    game = games.get("/game/" + slug)
    if not game:
        return HTMLResponse('<html lang="id"><title>Game tidak tersedia</title>'
                            '<h1>Game sedang tidak tersedia</h1><a href="/">Buka katalog LIXAFA</a></html>',
                            status_code=404, headers={"X-Robots-Tag": "noindex"})
    return HTMLResponse(game_pages.render(game, settings.app_base_url))


@app.get("/uji")
def trial_home():
    if not connections.state.get("trial"):
        return PlainTextResponse("Mode uji tidak aktif. Buka beranda untuk melihat toko.",status_code=409)
    return HTMLResponse(storefront_html())


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_allowed_origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(care.router)
app.include_router(trial.router)
app.include_router(topup_routes.router)
app.include_router(admin_router)


@app.get("/admin")
def admin_login_page() -> FileResponse:
    return FileResponse(WEB / "admin.html")


@app.get("/admin-dashboard")
async def admin_dashboard_page(request: Request):
    try:
        await admin_security.authenticate(request, settings)
    except HTTPException as error:
        if error.status_code != 401:
            raise
        return RedirectResponse("/admin", status_code=303)
    return FileResponse(WEB / "admin-dashboard.html")


@app.get("/web/provider-card/{filename}", include_in_schema=False)
def provider_card(filename: str) -> FileResponse:
    return FileResponse(provider_media.legacy_preview(filename))


@app.get("/web/promo-card/{filename}", include_in_schema=False)
def promo_card(filename: str) -> FileResponse:
    return FileResponse(media.promo_preview(filename))


app.mount("/web", StaticFiles(directory=WEB), name="web")
