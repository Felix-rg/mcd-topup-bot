"""One durable storefront cover per category and provider, independent of seller SKUs."""
import asyncio
import hashlib
import io
import json
import logging
import os
import re
import time

import httpx
from fastapi import HTTPException
from PIL import Image, ImageFilter, ImageOps

from app.database import db_execute_rowcount, db_query
from app.services import media
from app.services.catalog_routing import delivery_kind
from app.services.product_utils import normalized_category_name, normalized_provider_name

GAME_TITLES = {"mobile legends": "Mobile Legends: Bang Bang", "free fire": "Garena Free Fire"}

PREFIX = "cover:"
_lock = asyncio.Lock()
_encode = asyncio.Lock()
_token = ("", "", 0)
_next = 0.0


def enabled():
    return (os.getenv("IGDB_MEDIA_ENABLED", "").lower() == "true" and
            all(os.getenv(k, "").strip() for k in ("IGDB_CLIENT_ID", "IGDB_CLIENT_SECRET")))


def identity(category, provider):
    return hashlib.sha256(json.dumps([category.casefold(), provider.casefold()]).encode()).hexdigest()


def available(url):
    name = url.removeprefix("/web/uploads/admin/products/")
    return name != url and bool(media.PROMO_FILE.fullmatch(name)) and (media.UPLOAD_ROOT / "products" / name).is_file()


async def stored():
    result = {}
    for key, value in await db_query("SELECT key,value FROM site_settings WHERE key LIKE 'cover:%'"):
        try:
            record = json.loads(value)
            if isinstance(record, dict) and isinstance(record.get("url"), str):
                result[key[len(PREFIX):]] = record
        except (TypeError, ValueError):
            continue
    return result


async def inventory():
    groups = {}
    records = await stored()
    rows = await db_query("""SELECT sku, category, provider, name, logo_url, image_url, active
        FROM products ORDER BY active DESC, display_order, price, sku""")
    for sku, category, provider, name, logo, image, active in rows:
        brand = normalized_provider_name(provider, name, category)
        cat = category if delivery_kind(sku) else normalized_category_name(category, brand)
        key = identity(cat, brand)
        group = groups.setdefault(key, dict(id=key, category=cat, name=brand, count=0, active=0, original=""))
        group["count"] += 1
        group["active"] += int(bool(active))
        if active and not group["original"]:
            group["original"] = logo or image or ""
    for key, group in groups.items():
        record = records.get(key, {})
        url = record.get("url", "")
        group.update(url=url or group["original"], locked=record.get("locked", False),
                     title=GAME_TITLES.get(group["name"].casefold(), group["name"]),
                     source=record.get("source") or ("Produk" if group["original"] else ""),
                     broken=bool(url and not available(url)))
    return sorted(groups.values(), key=lambda g: (g["category"], g["name"]))


def convert(content):
    if not 0 < len(content) <= media.MAX_BYTES:
        raise HTTPException(400, "Ukuran gambar maksimal 5 MB.")
    try:
        with Image.open(io.BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as src:
            if src.width * src.height > 16_000_000 or getattr(src, "is_animated", False):
                raise ValueError
            src.draft("RGB", (960, 480))
            src.thumbnail((960, 960), Image.Resampling.LANCZOS)
            fg = ImageOps.exif_transpose(src).convert("RGBA")
            fg.thumbnail((960, 480), Image.Resampling.LANCZOS)
            # Keep portrait box art readable on the storefront's wide cards.
            bg = Image.new("RGB", (960, 480), "#151413")
            backdrop = ImageOps.fit(fg, bg.size).filter(ImageFilter.GaussianBlur(26))
            bg.paste(backdrop, mask=backdrop.getchannel("A").point(lambda x: x // 3))
            bg.paste(fg, ((960-fg.width)//2, (480-fg.height)//2), fg)
            out = io.BytesIO()
            bg.save(out, "WEBP", quality=86)
            return media.save_image("products", ".webp", out.getvalue())
    except (ValueError, OSError, Image.DecompressionBombError, SyntaxError):
        raise HTTPException(400, "Gunakan JPG, PNG atau WebP statis maksimal 16 megapiksel.") from None


async def search(query):
    global _token, _next
    if not enabled():
        raise HTTPException(409, "IGDB belum aktif. Unggah gambar dari perangkat.")
    query = " ".join(query.split())[:100]
    if not query:
        raise HTTPException(400, "Masukkan judul game.")
    client_id = os.environ["IGDB_CLIENT_ID"].strip()
    try:
        async with _lock, httpx.AsyncClient(timeout=8) as client:
            if _token[0] != client_id or _token[2] <= time.monotonic():
                response = await client.post("https://id.twitch.tv/oauth2/token", data={
                    "client_id": client_id, "client_secret": os.environ["IGDB_CLIENT_SECRET"].strip(),
                    "grant_type": "client_credentials"})
                data = response.raise_for_status().json()
                _token = client_id, data["access_token"], time.monotonic()+int(data["expires_in"])-90
            await asyncio.sleep(max(0, _next-time.monotonic()))
            _next = time.monotonic()+0.3
            response = await client.post("https://api.igdb.com/v4/games", headers={
                "Client-ID": client_id, "Authorization": "Bearer "+_token[1]},
                content=f'search {json.dumps(query, ensure_ascii=False)}; fields name,cover.image_id; limit 10;')
            if response.status_code == 401:
                _token = ("", "", 0)
            games = response.raise_for_status().json()
            options = []
            for game in games:
                code = (game.get("cover") or {}).get("image_id", "")
                if re.fullmatch("[A-Za-z0-9_-]{1,80}", code):
                    options.append(dict(name=game["name"], code=code))
            return options
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(502, "Tidak bisa membaca IGDB. Cek akses atau coba lagi nanti.") from None


async def download(code):
    if not re.fullmatch("[A-Za-z0-9_-]{1,80}", code):
        raise HTTPException(400, "Pilihan gambar tidak valid.")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            url = f"https://images.igdb.com/igdb/image/upload/t_cover_big_2x/{code}.jpg"
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes(65536):
                    content.extend(chunk)
                    if len(content) > media.MAX_BYTES:
                        raise HTTPException(400, "Gambar melebihi 5 MB.")
                return bytes(content)
    except httpx.HTTPError:
        raise HTTPException(502, "Sampul IGDB gagal diunduh.") from None


async def save(group, actor, action, *, content=None, code="", query=""):
    key = PREFIX + group["id"]
    rows = await db_query("SELECT value FROM site_settings WHERE key=:key", {"key": key})
    old = rows[0][0] if rows else None
    current = json.loads(old) if old else {}
    if action in ("lock", "unlock"):
        if not current.get("url"):
            raise HTTPException(409, "Simpan gambar provider dahulu.")
        current["locked"] = action == "lock"
    elif current.get("locked"):
        raise HTTPException(409, "Buka kunci gambar sebelum mengganti.")
    elif action == "reset":
        current = dict(url="")
    else:
        if action in ("pick", "auto"):
            if group["category"] != "Games":
                raise HTTPException(400, "IGDB khusus kategori Games.")
            if action == "auto" and (group["original"] or available(current.get("url",""))):
                return "skipped"
            name = GAME_TITLES.get(group["name"].casefold(), group["name"])
            options = await search(name if action == "auto" else query)
            if action == "auto":
                accepted = {name.casefold(), group["name"].casefold()}
                exact = [v for v in options if v["name"].casefold() in accepted]
                if len(exact) != 1:
                    return "review"
                code = exact[0]["code"]
            elif not any(v["code"] == code for v in options):
                raise HTTPException(409, "Pilihan berubah. Cari ulang judul game.")
            content = await download(code)
        elif action != "upload" or not content:
            raise HTTPException(400, "Pilih gambar dahulu.")
        async with _encode:
            url = await asyncio.to_thread(convert, content)
        current = dict(url=url, locked=action != "auto", source="Manual" if action=="upload" else "IGDB")
    params = dict(key=key, value=json.dumps(current), actor=actor)
    if old is None:
        changed = await db_execute_rowcount("""INSERT INTO site_settings(key,value,updated_by)
            VALUES(:key,:value,:actor) ON CONFLICT(key) DO NOTHING""", params)
    else:
        changed = await db_execute_rowcount("""UPDATE site_settings SET value=:value,updated_by=:actor,
            updated_at=CURRENT_TIMESTAMP WHERE key=:key AND value=:old""", {**params,"old":old})
    if not changed:
        raise HTTPException(409, "Gambar berubah. Muat ulang.")
    return "saved"


async def scheduler():
    # Separate from catalog and order processing. Retry unmatched titles once per day.
    attempted = {}
    while True:
        await asyncio.sleep(90)
        try:
            for group in await inventory():
                key = group["id"]
                if (group["category"] != "Games" or not group["active"] or group["locked"]
                        or (group["url"] and not group["broken"]) or attempted.get(key,0)>time.monotonic()):
                    continue
                attempted[key] = time.monotonic()+1800
                await save(group, "scheduler", "auto")
                attempted[key] = time.monotonic()+86400
        except Exception as exc:
            logging.warning("IGDB sync deferred: %s", type(exc).__name__)
