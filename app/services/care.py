"""LIXAFA Care. Use ./deploy/lixafa migrate-care before the first deployment."""

import asyncio
import base64
import io
import json
import time
from datetime import UTC, datetime, timedelta, timezone

from fastapi import HTTPException
from PIL import Image, ImageOps
from sqlalchemy import text

from app.core.database import get_engine

DEFAULTS = {
    "name": "LIXAFA Care",
    "welcome": "Halo! Ada yang bisa kami bantu?",
    "start": 8,
    "end": 21,
    "away": "Admin akan membalas pada jam layanan berikutnya.",
    "quick": [
        "Halo! Aku bantu periksa pesananmu ya.",
        "Boleh ceritakan kendalanya lebih detail?",
        "Terima kasih sudah menunggu.",
    ],
    "rules": [
        {
            "title": "Cara top up",
            "keys": "cara top up, cara beli",
            "reply": "Pilih produk, isi tujuan, pilih nominal dan metode pembayaran. Periksa tujuan dan total sebelum membayar.",
            "action": "reply",
        },
        {
            "title": "Kendala pembayaran",
            "keys": "pembayaran, bayar, qris",
            "reply": "Jika saldo sudah terpotong, jangan membayar lagi. Pilih pesanan untuk mengecek status.",
            "action": "order",
        },
        {
            "title": "Produk belum masuk",
            "keys": "belum masuk, belum diterima",
            "reply": "Cek status pengiriman dari pesananmu. Jika status sukses tapi produk belum masuk, hubungi admin.",
            "action": "order",
        },
        {
            "title": "Promo dan voucher",
            "keys": "promo, voucher",
            "reply": "Lihat promo aktif dan periksa periode, produk serta syarat penggunaan kode sebelum checkout.",
            "action": "promo",
        },
        {
            "title": "Pengembalian dana",
            "keys": "refund, pengembalian",
            "reply": "Admin akan memeriksa keluhanmu. Jangan kirim PIN, OTP atau kata sandi.",
            "action": "queue",
        },
    ],
}


async def install():
    engine = get_engine()
    binary = "BYTEA" if engine.dialect.name == "postgresql" else "BLOB"
    async with engine.begin() as db:
        for sql in [
            """CREATE TABLE IF NOT EXISTS care_threads (
              id TEXT PRIMARY KEY, scope TEXT NOT NULL, principal TEXT NOT NULL, label TEXT NOT NULL,
              topic TEXT NOT NULL, oid TEXT NOT NULL DEFAULT '', stage TEXT NOT NULL, agent TEXT NOT NULL DEFAULT '',
              priority INTEGER NOT NULL DEFAULT 0, rating INTEGER, created BIGINT NOT NULL, updated BIGINT NOT NULL,
              first_reply BIGINT, rev INTEGER NOT NULL DEFAULT 0, staff_seen INTEGER NOT NULL DEFAULT 0,
              user_seen INTEGER NOT NULL DEFAULT 0, last_user INTEGER NOT NULL DEFAULT 0, last_staff INTEGER NOT NULL DEFAULT 0)""",
            """CREATE INDEX IF NOT EXISTS care_queue ON care_threads(scope,updated)""",
            """CREATE INDEX IF NOT EXISTS care_history ON care_threads(scope,principal)""",
            """CREATE UNIQUE INDEX IF NOT EXISTS care_active ON care_threads(scope,principal,oid,topic)
            WHERE stage NOT IN ('done','archive')""",
            f"""CREATE TABLE IF NOT EXISTS care_messages(
              thread TEXT REFERENCES care_threads(id), seq INTEGER, author TEXT NOT NULL, kind TEXT NOT NULL,
              body TEXT NOT NULL, sent BIGINT NOT NULL, image {binary}, PRIMARY KEY(thread,seq))""",
            "CREATE INDEX IF NOT EXISTS care_uploads ON care_messages(sent) WHERE image IS NOT NULL",
            "CREATE TABLE IF NOT EXISTS care_config(scope TEXT PRIMARY KEY, config TEXT NOT NULL)",
        ]:
            await db.execute(text(sql))
        # Import once, never trust a legacy ticket order ID as proof of ownership.
        rows = (
            await db.execute(
                text("""SELECT id,customer_id,name,subject,message,status,priority,admin_note,created_at,order_id
            FROM support_tickets WHERE NOT EXISTS (SELECT 1 FROM care_threads WHERE id='old-' || CAST(support_tickets.id AS TEXT))""")
            )
        ).all()
        for (
            tid,
            cid,
            name,
            subject,
            message,
            status,
            priority,
            note,
            stamp,
            oid,
        ) in rows:
            key = f"old-{tid}"
            ts = (
                int(datetime.fromisoformat(str(stamp)).replace(tzinfo=UTC).timestamp())
                if stamp
                else int(time.time())
            )
            args = {
                "id": key,
                "principal": f"member:{cid}" if cid else f"legacy:{tid}",
                "label": name or "Tamu lama",
                "topic": f"#{tid} · {subject}",
                "stage": "done" if status in ("RESOLVED", "CLOSED") else "queue",
                "ts": ts,
                "priority": int(priority in ("HIGH", "URGENT")),
            }
            await db.execute(
                text("""INSERT INTO care_threads (id,scope,principal,label,topic,stage,created,updated,priority,rev,last_user)
              VALUES (:id,'live',:principal,:label,:topic,:stage,:ts,:ts,:priority,2,1)"""),
                args,
            )
            await db.execute(
                text("""INSERT INTO care_messages(thread,seq,author,kind,body,sent) VALUES
            (:id,1,'Pelanggan','user',:msg,:ts),(:id,2,'Arsip','note',:note,:ts)"""),
                {
                    "id": key,
                    "ts": ts,
                    "msg": message,
                    "note": (note or "Tiket lama")
                    + (f" · ID belum diverifikasi: {oid}" if oid else ""),
                },
            )


def clean_image(raw):
    try:
        if len(raw) > 1400000:
            raise ValueError()
        with Image.open(
            io.BytesIO(base64.b64decode(raw, validate=True)),
            formats=["PNG", "JPEG", "WEBP"],
        ) as img:
            if img.width * img.height > 12500000 or getattr(img, "is_animated", False):
                raise ValueError()
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1440, 1440))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=80)
            if buf.tell() > 700000:
                raise ValueError()
            return buf.getvalue()
    except (ValueError, OSError, Image.DecompressionBombError, SyntaxError):
        raise HTTPException(400, "Gunakan gambar JPG, PNG atau WebP yang lebih kecil.")


async def config(db, scope):
    raw = await db.scalar(
        text("SELECT config FROM care_config WHERE scope=:s"), {"s": scope}
    )
    return json.loads(raw) if raw else DEFAULTS


def bot(message, cfg, order):
    msg = message.casefold().strip()
    if order and order.get("refund_status") == "PAYMENT_RECEIVED_AFTER_CANCEL":
        return (
            "Pembayaran setelah pembatalan terdeteksi. Admin perlu memeriksa dana masuk. Jangan bayar lagi.",
            "queue",
        )
    if msg in ("admin", "hubungi admin", "cs") or "bicara dengan admin" in msg:
        return (
            "Pesanmu masuk antrean admin. Kamu bisa menambahkan detail di sini.",
            "queue",
        )
    if order and msg == "cek status pesanan":
        pay = order["payment_status"]
        status = order["topup_status"]
        if pay in ("CANCELED", "CANCELLED", "EXPIRED"):
            return (
                "Tagihan dibatalkan atau kedaluwarsa. Jangan bayar tagihan lama.",
                "reply",
            )
        if pay == "REFUNDED":
            return (
                "Pengembalian dana tercatat di toko. Hubungi admin bila ada kendala.",
                "reply",
            )
        if pay == "UNPAID":
            return (
                "Pembayaran belum terkonfirmasi. Jika sudah membayar, jangan bayar lagi.",
                "reply",
            )
        if pay == "FAILED" or status == "FAILED":
            return "Transaksi gagal. Admin akan membantu memeriksa.", "queue"
        if pay == "PAID" and status == "SUCCESS":
            return (
                "Pesanan tercatat berhasil. Jika produk belum diterima, pilih Hubungi admin.",
                "reply",
            )
        if pay == "PAID":
            return "Pembayaran diterima. Pengiriman belum selesai.", "reply"
        return "Status belum dapat dipastikan. Admin akan memeriksa.", "queue"
    for rule in cfg["rules"]:
        if msg == rule["title"].casefold() or any(
            k.strip().casefold() in msg for k in rule["keys"].split(",") if k.strip()
        ):
            return rule["reply"], rule["action"]
    return (
        "Aku belum menemukan jawaban yang sesuai. Pesanmu diteruskan ke admin.",
        "queue",
    )


def outside(cfg):
    h = datetime.now(timezone(timedelta(hours=7))).hour
    a, b = cfg["start"], cfg["end"]
    return not (a <= h < b if a < b else h >= a or h < b)


if __name__ == "__main__":
    asyncio.run(install())
    print("Tabel LIXAFA Care dan arsip tiket siap.")
