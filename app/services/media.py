"""Validation and durable, atomic writes for public CMS images."""
import io
import os
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image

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
