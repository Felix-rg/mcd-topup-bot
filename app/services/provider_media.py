"""One durable storefront cover per category and provider, independent of seller SKUs."""
import asyncio
import hashlib
import io
import json
import logging
import os
import re
import time
import threading
from uuid import uuid4

import httpx
from fastapi import HTTPException
from PIL import Image, ImageChops, ImageOps

from app.database import db_execute_rowcount, db_query
from app.services import cover_art, media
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
        group.update(needs_reframe=record.get("source") == "IGDB" and record.get("framing") != 2,
                     url=display_url(record) if url and available(url) else group["original"],
                     free_missing=group["category"] == "Games" and bool(_game_index)
                     and not _indexed_game(group["name"]),
                     fallback=cover_art.fallback(group["category"], group["name"]), locked=record.get("locked", False),
                     title=GAME_TITLES.get(group["name"].casefold(), group["name"]),
                     source=record.get("source") or ("Produk" if group["original"] else ""),
                     broken=bool(url and not available(url)))
    return sorted(groups.values(), key=lambda g: (g["category"], g["name"]))


def display_url(record):
    url = record["url"]
    if record.get("layout") == "fill" or not url.endswith(".webp"):
        return url
    return url.replace("/web/uploads/admin/products/", "/web/provider-card/", 1)


def _padding(image):
    # Old cards had a centered insert with a blurred border. Detect the first
    # sharp seam from either side, allowing a one-pixel offset for odd widths.
    w, h = image.size
    center = image.crop((0, h//3, w, h-h//3))
    edges = ImageChops.difference(center, ImageChops.offset(center, 1, 0))
    profile = edges.resize((w, 1), Image.Resampling.BOX).tobytes()
    for i in range(1, w//2 - 16):
        if max(profile[i], profile[w-i]) >= 10:
            return i + 3
    return 0


def _fill(image):
    size = (960, 480)
    # Keep transparent logos intact. Opaque artwork fills the whole card.
    if image.getchannel("A").getextrema()[0] < 255:
        logo = ImageOps.contain(image, size, Image.Resampling.LANCZOS)
        result = Image.new("RGB", size, "#151413")
        result.paste(logo, ((960-logo.width)//2, (480-logo.height)//2), logo)
        return result
    return ImageOps.fit(image.convert("RGB"), size, Image.Resampling.LANCZOS)


_legacy_lock = threading.Lock()


def legacy_preview(filename):
    if not media.PROMO_FILE.fullmatch(filename) or not filename.endswith(".webp"):
        raise HTTPException(404, "Sampul tidak ditemukan.")
    source = media.UPLOAD_ROOT / "products" / filename
    if not source.is_file():
        raise HTTPException(404, "Sampul tidak ditemukan.")
    target = source.with_name(filename + ".fill-v1.webp")
    if target.is_file():
        return target
    with _legacy_lock:
        if target.is_file():
            return target
        temp = target.with_suffix("." + uuid4().hex + ".part")
        try:
            with Image.open(source, formats=["WEBP"]) as image:
                if image.size != (960, 480) or image.is_animated:
                    return source
                gray = image.convert("L")
                x = _padding(gray)
                y = _padding(gray.transpose(Image.Transpose.TRANSPOSE))
                if x <= 2 and y <= 2:
                    return source
                art = image.crop((x, y, 960-x, 480-y))
                _fill(art.convert("RGBA")).save(temp, "WEBP", quality=90)
                temp.replace(target)
                return target
        except (OSError, ValueError, Image.DecompressionBombError):
            return source
        finally:
            temp.unlink(missing_ok=True)


def convert(content, *, poster=False):
    if not 0 < len(content) <= media.MAX_BYTES:
        raise HTTPException(400, "Ukuran gambar maksimal 5 MB.")
    try:
        with Image.open(io.BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as src:
            if src.width * src.height > 16_000_000 or getattr(src, "is_animated", False):
                raise ValueError
            src.draft("RGB", (960, 960) if poster else (960, 480))
            bg = ImageOps.exif_transpose(src).convert("RGBA")
            if poster:
                bg.thumbnail((960, 960), Image.Resampling.LANCZOS)
            else:
                bg = _fill(bg)
            out = io.BytesIO()
            bg.save(out, "WEBP", quality=86)
            return media.save_image("products", ".webp", out.getvalue())
    except (ValueError, OSError, Image.DecompressionBombError, SyntaxError):
        raise HTTPException(400, "Gunakan JPG, PNG atau WebP statis maksimal 16 megapiksel.") from None


def preview_enabled():
    return (os.getenv("IGDB_MEDIA_ENABLED", "").strip().lower() == "preview" and
            all(os.getenv(k, "").strip() for k in ("IGDB_CLIENT_ID", "IGDB_CLIENT_SECRET")))


def game_images(game):
    """One automatic choice per game. Keep other compositions for manual review."""
    def valid(value):
        return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value)

    choices = []
    for art in game.get("artworks") or []:
        if not isinstance(art, dict):
            continue
        w, h = art.get("width"), art.get("height")
        code = art.get("image_id")
        if (type(w) is int and type(h) is int and w >= 640 and h > 0 and
                0.5 <= w / h <= 2.4 and valid(code)):
            choices.append((abs(w / h - .75), -w, code))
    codes = list(dict.fromkeys(row[-1] for row in sorted(choices)))[:5]
    cover = (game.get("cover") or {}).get("image_id")
    if valid(cover):
        codes = [cover] + [code for code in codes if code != cover]
    if not codes:
        return None
    option = dict(name=game["name"], code=codes[0])
    if len(codes) > 1:
        option["alternatives"] = codes[1:]
    return option


async def igdb_query(endpoint, body):
    global _token, _next
    if endpoint not in ("games", "popularity_primitives"):
        raise ValueError("Unsupported IGDB resource")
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
            response = await client.post(f"https://api.igdb.com/v4/{endpoint}", headers={
                "Client-ID": client_id, "Authorization": "Bearer "+_token[1]},
                content=body)
            if response.status_code == 401:
                _token = ("", "", 0)
            return response.raise_for_status().json()
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(502, "Tidak bisa membaca IGDB. Cek akses atau coba lagi nanti.") from None


async def search(query, *, preview=False):
    if not enabled() and not (preview and preview_enabled()):
        raise HTTPException(409, "IGDB belum aktif. Unggah gambar dari perangkat.")
    query = " ".join(query.split())[:100]
    if not query:
        raise HTTPException(400, "Masukkan judul game.")
    games = await igdb_query("games", f'search {json.dumps(query, ensure_ascii=False)}; fields name,cover.image_id,artworks.image_id,artworks.width,artworks.height; limit 10;')
    return [option for game in games if (option := game_images(game))]


# Only the public games index is requested. No store data or credentials are sent.
_game_index = {}
_index_until = 0.0
_index_lock = asyncio.Lock()


def game_key(value):
    return " ".join(re.findall(r"\w+", value.casefold().replace("_", " ")))


def _indexed_game(title):
    name = game_key(title)
    if name in _game_index:
        return _game_index[name]
    alias = GAME_TITLES.get(title.casefold())
    return _game_index.get(game_key(alias)) if alias else None


async def free_game_id(title):
    global _game_index, _index_until
    async with _index_lock:
        if time.monotonic() >= _index_until:
            _index_until = time.monotonic() + 900
            try:
                async with httpx.AsyncClient(timeout=12) as client:
                    response = await client.get("https://www.freetogame.com/api/games")
                    response.raise_for_status()
                    rows = response.json()
                if not isinstance(rows, list) or not rows:
                    raise ValueError
                index = {}
                for row in rows:
                    if not isinstance(row, dict) or not isinstance(row.get("title"), str):
                        continue
                    key = game_key(row["title"])
                    number = row.get("id")
                    if key and type(number) is int and 0 < number < 10**9:
                        index[key] = number if key not in index else None
                if not index:
                    raise ValueError
                _game_index = index
                _index_until = time.monotonic() + 86400
            except (ValueError, httpx.HTTPError):
                logging.warning("FreeToGame index unavailable, retry in 15 minutes")
        if not _game_index:
            raise HTTPException(503, "FreeToGame belum dapat dihubungi. Sistem akan mencoba lagi.")
        return _indexed_game(title)


async def exact_igdb(group, *, preview=False):
    name = group["name"]
    alias = GAME_TITLES.get(name.casefold(), name)
    # Search the Game's full title first, but never pick a season or alternate edition.
    queries = [alias, name] if name.casefold() == "mobile legends" else [name, alias]
    for query in dict.fromkeys(queries):
        options = await search(query, preview=True) if preview else await search(query)
        for title in dict.fromkeys(queries):
            matches = [v["code"] for v in options if game_key(v["name"]) == game_key(title)]
            if len(matches) > 1:
                return None
            if matches:
                return matches.pop()
    return None


async def preview_game(group):
    if not preview_enabled():
        raise HTTPException(409, "Mode pratinjau IGDB belum aktif.")
    if group["category"] != "Games" or not group["active"]:
        return {"result": "skipped"}
    code = await exact_igdb(group, preview=True)
    if not code:
        return {"result": "review"}
    return {"result": "preview", "code": code}


async def automatic_cover(group):
    try:
        number = await free_game_id(group["name"])
        if number:
            return await download(str(number), free=True), "FreeToGame"
    except HTTPException:
        if not enabled():
            raise
    if enabled():
        code = await exact_igdb(group)
        if code:
            return await download(code), "IGDB"
    return None, ""


async def download(code, *, free=False):
    if free and not re.fullmatch(r"[0-9]{1,9}", code):
        raise HTTPException(400, "ID game tidak valid.")
    if not re.fullmatch("[A-Za-z0-9_-]{1,80}", code):
        raise HTTPException(400, "Pilihan gambar tidak valid.")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            url = f"https://images.igdb.com/igdb/image/upload/t_720p/{code}.jpg"
            if free:
                url = f"https://www.freetogame.com/g/{code}/thumbnail.jpg"
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes(65536):
                    content.extend(chunk)
                    if len(content) > media.MAX_BYTES:
                        raise HTTPException(400, "Gambar melebihi 5 MB.")
                return bytes(content)
    except httpx.HTTPError:
        raise HTTPException(502, "Sampul game gagal diunduh.") from None


async def save(group, actor, action, *, content=None, code="", query=""):
    key = PREFIX + group["id"]
    rows = await db_query("SELECT value FROM site_settings WHERE key=:key", {"key": key})
    old = rows[0][0] if rows else None
    current = json.loads(old) if old else {}
    if action == "generate":
        if not enabled():
            raise HTTPException(409, "Penerbitan IGDB belum aktif.")
        if (group["category"] != "Games" or not group["active"] or current.get("locked")
                or current.get("source") == "Manual" or group["original"]
                or (current.get("source") == "IGDB" and current.get("framing") == 2
                    and available(current.get("url", "")))):
            return "skipped"
    if action in ("lock", "unlock"):
        if not current.get("url"):
            raise HTTPException(409, "Simpan gambar provider dahulu.")
        current["locked"] = action == "lock"
    elif current.get("locked"):
        raise HTTPException(409, "Buka kunci gambar sebelum mengganti.")
    elif action == "reset":
        current = dict(url="")
    else:
        source = "Manual"
        if action in ("pick", "auto") and group["category"] != "Games":
            raise HTTPException(400, "Pencarian sampul khusus kategori Games.")
        if action == "auto":
            if group["original"] or available(current.get("url", "")):
                return "skipped"
            content, source = await automatic_cover(group)
            if not content:
                return "review"
        elif action == "generate":
            code = await exact_igdb(group)
            if not code:
                return "review"
            content, source = await download(code), "IGDB"
        elif action == "pick":
            if not any(code in [v["code"], *v.get("alternatives", [])] for v in await search(query)):
                raise HTTPException(409, "Pilihan berubah. Cari ulang judul game.")
            content, source = await download(code), "IGDB"
        elif action != "upload" or not content:
            raise HTTPException(400, "Pilih gambar dahulu.")
        async with _encode:
            url = await asyncio.to_thread(convert, content, poster=group["category"] == "Games")
        current = dict(url=url, layout="fill", framing=2, locked=action not in ("auto", "generate"), source=source)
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
                try:
                    await save(group, "scheduler", "auto")
                except HTTPException as exc:
                    logging.warning("Cover lookup deferred: HTTP %s", exc.status_code)
                    if exc.status_code == 503:
                        break
                    continue
                attempted[key] = time.monotonic()+86400
        except Exception as exc:
            logging.warning("Cover sync deferred: %s", type(exc).__name__)
