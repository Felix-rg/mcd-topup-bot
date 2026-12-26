"""Validation and durable, atomic writes for public CMS images."""
import io
import os
import re
import threading
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image, ImageOps

UPLOAD_ROOT = Path(__file__).resolve().parents[2] / "web" / "uploads" / "admin"
MAX_BYTES = 5 * 1024 * 1024
FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP", ".gif": "GIF"}


def save_image(folder: str, suffix: str, content: bytes) -> str:
    if folder not in {"logos", "content", "promos", "products"} or suffix not in FORMATS:
        raise HTTPException(400, "Format file atau folder tidak didukung")
    if not 0 < len(content) <= MAX_BYTES:
        raise HTTPException(400, "Ukuran gambar harus lebih dari 0 dan maksimal 5 MB")
    try:
        with Image.open(io.BytesIO(content), formats=[FORMATS[suffix]]) as image:
            pixels = image.width * image.height
            if pixels > 16_000_000 or getattr(image, "n_frames", 1) * pixels > 40_000_000:
                raise ValueError("image too large")
            image.verify()
        with Image.open(io.BytesIO(content), formats=[FORMATS[suffix]]) as image:
            image.load()
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError, OverflowError):
        raise HTTPException(400, "Gambar rusak, terlalu besar, atau tidak sesuai dengan format file") from None

    target = UPLOAD_ROOT / folder / (uuid4().hex + suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".part")
    try:
        with temporary.open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return f"/web/uploads/admin/{folder}/{target.name}"


# Generated only for UUID-named uploads. Keep originals for editing and full-size pages.
PROMO_FILE = re.compile(r"[0-9a-f]{32}\.(?:png|jpe?g|webp|gif)")
_preview_lock = threading.Lock()


def promo_card_url(url: str) -> str:
    filename = url.removeprefix("/web/uploads/admin/promos/")
    if filename != url and PROMO_FILE.fullmatch(filename):
        return "/web/promo-card/" + filename
    return url


def promo_preview(filename: str) -> Path:
    if not PROMO_FILE.fullmatch(filename):
        raise HTTPException(404, "Gambar tidak ditemukan")
    source = UPLOAD_ROOT / "promos" / filename
    if not source.is_file():
        raise HTTPException(404, "Gambar tidak ditemukan")
    target = source.with_name(filename + ".card-v1.webp")
    if target.is_file():
        return target
    # Bound peak memory on the 2 GB VPS, including concurrent cold requests.
    with _preview_lock:
        if target.is_file():
            return target
        temporary = target.with_suffix("." + uuid4().hex + ".part")
        try:
            with Image.open(source, formats=[FORMATS[source.suffix]]) as image:
                if image.width * image.height > 16_000_000 or getattr(image, "is_animated", False):
                    return source
                image.draft("RGB", (800, 420))
                image = ImageOps.exif_transpose(image)
                image.thumbnail((800, 1000), Image.Resampling.LANCZOS)
                image.save(temporary, format="WEBP", quality=82, method=4)
            if temporary.stat().st_size >= source.stat().st_size:
                return source
            temporary.replace(target)
            return target
        except (OSError, ValueError, Image.DecompressionBombError):
            return source
        finally:
            temporary.unlink(missing_ok=True)
