"""LIXAFA Care. Use ./deploy/lixafa migrate-care before the first deployment."""

import asyncio
import base64
import io
import json
import re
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
            "reply": "Pengembalian dana perlu diperiksa admin. Jangan kirim PIN, OTP atau kata sandi.",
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
            # Tall receipts need extra height. Keep the same total pixel budget.
            ratio = max(img.size) / min(img.size)
            edge = min(4096, int(1440 * ratio**0.5)) if ratio >= 2 else 1440
            img.thumbnail((edge, edge))
            # Re-encoding a noisy photo can increase its size even after client compression.
            for quality in (80, 68, 55):
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=quality)
                if buf.tell() <= 700000:
                    return buf.getvalue()
                img.thumbnail((edge * 7 // 9, edge * 7 // 9))
            raise ValueError()
    except (ValueError, OSError, Image.DecompressionBombError, SyntaxError):
        raise HTTPException(400, "Gunakan gambar JPG, PNG atau WebP yang lebih kecil.")


async def config(db, scope):
    raw = await db.scalar(
        text("SELECT config FROM care_config WHERE scope=:s"), {"s": scope}
    )
    return json.loads(raw) if raw else DEFAULTS


def normalize(message):
    # Compare whole words. Keep the original text intact for staff.
    words = re.findall(r"[a-z0-9]+", message.casefold())
    aliases = {
        "gak": "tidak",
        "ga": "tidak",
        "g": "tidak",
        "ngga": "tidak",
        "enggak": "tidak",
        "nggak": "tidak",
        "gk": "tidak",
        "blm": "belum",
        "belom": "belum",
        "blom": "belum",
        "udh": "sudah",
        "sdh": "sudah",
        "udah": "sudah",
        "dah": "sudah",
        "uda": "sudah",
        "byr": "bayar",
        "msk": "masuk",
        "masuk2": "masuk",
        "masuknya": "masuk",
        "sampe": "sampai",
        "nyampe": "sampai",
        "kepotong": "terpotong",
        "kepotongnya": "terpotong",
        "kepotong2": "terpotong",
        "dm": "diamond",
        "tpi": "tapi",
        "tp": "tapi",
        "trus": "terus",
        "brp": "berapa",
        "gmn": "gimana",
        "gmna": "gimana",
        "topup": "top up",
        "topap": "top up",
        "promonya": "promo",
        "vocer": "voucher",
        "voucer": "voucher",
        "adminnya": "admin",
        "pembayarannya": "pembayaran",
        "pesanannya": "pesanan",
        "qrisnya": "qris",
        "orderan": "order",
        "min": "admin",
        "haloo": "halo",
        "hallo": "halo",
        "saldonya": "saldo",
        "masi": "masih",
        "samsek": "sama sekali",
        "slh": "salah",
        "masok": "masuk",
        "dahh": "sudah",
        "trf": "transfer",
        "tf": "transfer",
        "tdk": "tidak",
        "gaada": "tidak ada",
        "nggk": "tidak",
        "kaga": "tidak",
        "kagak": "tidak",
        "bayarnya": "bayar",
        "bayarr": "bayar",
        "transaksinya": "transaksi",
        "diskonnya": "diskon",
        "vouchernya": "voucher",
    }
    cleaned = [re.sub(r"(.)\1{2,}", r"\1", w) for w in words]
    return " ".join(aliases.get(w, w) for w in cleaned)


def matches(msg, terms):
    return any(f" {term} " in f" {msg} " for term in terms if term)


def offer_admin(reason):
    return f"{reason} Kalau mau dibantu langsung, pilih Hubungi admin.", "offer"


def rule_answer(rule):
    # Keep existing settings compatible. A topic match is not consent to transfer.
    if rule["action"] == "queue":
        return offer_admin(rule["reply"])
    return rule["reply"], rule["action"]


def requests_admin(msg):
    # Only direct requests. "min", "jangan hubungi admin" and questions about staff
    # are common in casual Indonesian and should leave the conversation with the bot.
    return bool(
        re.fullmatch(
            r"(?:(?:aku|saya|gue|gua|tolong|mau|ingin|bisa|boleh|minta) )*"
            r"(?:hubungi|hubungin|(?:hubungkan|sambungkan|sambungin|teruskan|alihkan|oper|operin)"
            r"(?: (?:aku|saya|gue|gua))? ke|(?:bicara|ngobrol|chat) (?:dengan|sama)|"
            r"minta|butuh|mau) (?:admin|cs|customer service|petugas|orang asli)"
            r"(?: dong| ya| sekarang| aja| kak| min| tolong)*",
            msg,
        )
    )


def order_answer(order, missing, debited):
    pay, status = order["payment_status"], order["topup_status"]
    if pay == "REFUNDED":
        return (
            "Pengembalian dana sudah tercatat. Kalau dananya belum masuk, pilih Hubungi admin.",
            "reply",
        )
    if pay in ("CANCELED", "CANCELLED", "EXPIRED"):
        if debited:
            return offer_admin(
                "Tagihannya sudah ditutup, tapi kamu bilang saldo terpotong. Jangan bayar lagi. Admin perlu mencocokkan pembayaran ini."
            )
        return (
            "Tagihan ini sudah ditutup. Jangan bayar tagihan lama. Saldo kamu sempat terpotong?",
            "debit",
        )
    if pay == "FAILED" or status == "FAILED":
        return offer_admin(
            "Transaksi ini tercatat gagal. Jangan ulangi pembayaran dulu. Admin bisa memeriksa penyebabnya."
        )
    if pay == "UNPAID":
        if debited:
            return offer_admin(
                "Kamu bilang sudah bayar, tapi konfirmasinya belum masuk ke LIXAFA. Jangan bayar lagi. Cek riwayat di aplikasi pembayaranmu."
            )
        return (
            "Pembayaran belum terkonfirmasi. Kalau saldo sudah terpotong, jangan bayar lagi. Saldo kamu sudah terpotong?",
            "debit",
        )
    if pay == "PAID" and status == "SUCCESS":
        if missing:
            return offer_admin(
                "Pesanan tercatat berhasil, tapi kamu belum menerimanya. Coba buka ulang game atau cek saldo di nomor tujuan. Tidak perlu top up ulang."
            )
        return (
            "Pesanan tercatat berhasil. Coba cek saldo di akun tujuan. Kalau belum masuk, bilang saja di sini.",
            "reply",
        )
    if pay == "PAID":
        return (
            "Pembayaran sudah diterima. Pengiriman masih diproses, jadi kamu nggak perlu bayar lagi. Pilih Cek ulang untuk melihat perkembangan.",
            "reply",
        )
    return offer_admin("Status pesanan belum jelas. Jangan bayar ulang dulu.")


def bot(message, cfg, order, recent=()):
    msg = normalize(message)
    previous = normalize(recent[0]["body"]) if recent else ""
    if requests_admin(msg):
        return (
            "Aku teruskan ke admin. Kamu bisa lanjut cerita di sini, riwayat chat ini ikut terbaca.",
            "queue",
        )
    if order and order.get("refund_status") == "PAYMENT_RECEIVED_AFTER_CANCEL":
        return offer_admin(
            "Ada pembayaran setelah pembatalan. Jangan bayar lagi. Admin perlu memeriksa transaksi ini."
        )
    if msg in ("admin", "cs", "customer service", "petugas", "orang asli"):
        return offer_admin("Aku asisten otomatis. Kamu bisa langsung tanya di sini.")
    if re.fullmatch(
        r"(?:(?:aku|gue|gua|saya|kak|admin) )?(?:boleh|mau) (?:nanya|tanya)"
        r"(?: dikit| sedikit| dong| nih| kak| admin| dulu)*",
        msg,
    ):
        return "Boleh, tanya aja. Lagi ada kendala apa?", "reply"
    if msg in (
        "lanjut dengan bot",
        "bot aja",
        "lanjut sama bot",
        "jangan hubungi admin",
        "tidak usah ke admin",
    ):
        return "Oke, kita lanjut di sini. Bagian mana yang mau kamu cek?", "clarify"

    # Carry the complaint through the order picker, including short replies.
    last = [normalize(r["body"]) for r in recent if r["kind"] == "user"]
    checking = msg in (
        "cek status pesanan",
        "cek ulang",
        "masih sama",
        "terus gimana",
        "sekarang gimana",
        "gimana lagi",
        "gimana sekarang",
    )
    context = (
        " ".join(reversed(last[:2])) + " " + msg
        if checking or msg in ("iya", "ya", "sudah", "belum")
        else msg
    )
    missing = matches(
        context,
        (
            "belum masuk",
            "tidak masuk",
            "belum sampai",
            "belum diterima",
            "belum dapat",
            "belum terkredit",
            "belum terkirim",
            "tidak sampai",
            "belum nambah",
        ),
    )
    debited = matches(
        context,
        (
            "sudah bayar",
            "sudah dibayar",
            "sudah transfer",
            "terpotong",
            "sudah aku bayar",
            "sudah saya bayar",
            "sudah gue bayar",
            "sudah gua bayar",
            "sudah kebayar",
            "saldo berkurang",
        ),
    )
    if matches(context, ("belum terpotong", "tidak terpotong", "belum pernah bayar")):
        debited = False
    if (
        order
        and order["payment_status"] == "UNPAID"
        and matches(msg, ("belum terpotong", "tidak terpotong"))
        and not matches(msg, ("sudah bayar", "sudah transfer", "refund"))
    ):
        return (
            "Pembayaran belum terkonfirmasi. Cek riwayat di aplikasi pembayaran dan masa berlaku tagihan dulu. Kalau statusnya masih diproses, jangan bayar lagi.",
            "reply",
        )
    if (
        recent
        and recent[0]["kind"] == "debit"
        and msg in ("belum", "tidak", "belum terpotong", "tidak terpotong")
    ):
        return (
            "Oke, cek masa berlaku tagihan dan statusnya sebelum melanjutkan pembayaran. Kalau ada yang meragukan, pilih Hubungi admin.",
            "reply",
        )
    if (
        recent
        and recent[0]["kind"] == "debit"
        and msg
        in (
            "iya",
            "sudah",
            "ya",
            "iya sudah",
            "sudah terpotong",
        )
    ):
        debited = True
    if (
        msg in ("belum", "masih belum", "masih sama")
        and "tercatat berhasil" in previous
    ):
        missing = True
    if matches(
        msg,
        (
            "refund",
            "pengembalian dana",
            "uang kembali",
            "uang balik",
            "bayar dua kali",
            "salah id",
            "salah tujuan",
            "salah nomor",
            "salah server",
            "bayar dobel",
            "bayar 2 kali",
            "terpotong dua kali",
            "terpotong 2 kali",
            "salah input",
            "salah kirim",
            "dibayar dua kali",
            "dua kali bayar",
        ),
    ):
        return offer_admin(
            "Masalah ini perlu diperiksa admin. Siapkan nomor pesanan dan jangan kirim PIN, OTP, atau kata sandi."
        )
    if msg in (
        "halo",
        "hai",
        "hi",
        "pagi",
        "siang",
        "sore",
        "malam",
        "permisi",
        "halo admin",
        "halo kak",
        "halo bang",
        "hai kak",
        "halo lixafa",
        "hai admin",
        "p",
        "assalamualaikum",
        "tes",
        "test",
    ):
        return (
            "Halo! Mau cek pesanan, cari promo, atau ada kendala saat bayar? Ceritain aja di sini.",
            "reply",
        )
    if matches(
        msg,
        (
            "jam layanan",
            "jam buka",
            "admin online",
            "admin ada",
            "admin buka",
            "admin tutup",
            "jam kerja",
            "admin jam",
        ),
    ):
        start, end = cfg["start"], cfg["end"]
        return (
            "Jadwal admin 24 jam."
            if start == end
            else f"Jam layanan admin {start:02}.00–{end:02}.00 WIB."
        ) + " Kamu tetap bisa kirim pesan kapan saja.", "reply"
    if msg in (
        "makasih",
        "makasih ya",
        "terima kasih",
        "thanks",
        "oke",
        "sip",
        "sudah masuk",
        "sudah beres",
        "sudah berhasil",
    ):
        return (
            "Sama-sama! Kalau sudah beres, kamu bisa pilih Selesai. Kalau masih ada kendala, lanjut di sini aja.",
            "reply",
        )

    for rule in cfg["rules"]:
        if msg == normalize(rule["title"]) and not (
            order and rule["action"] == "order"
        ):
            return rule_answer(rule)
    if order and (missing or debited or checking) and not matches(msg, ("masih sama",)):
        return order_answer(order, missing, debited)
    if matches(msg, ("promo", "voucher", "diskon")) and not (missing or debited):
        promo = next((r for r in cfg["rules"] if r["action"] == "promo"), None)
        if promo:
            if matches(
                msg, ("gagal", "tidak bisa", "invalid", "ditolak", "tidak berlaku")
            ):
                return (
                    "Cek masa berlaku, produk, minimal belanja dan syarat akun di detail promo. Kalau masih ditolak, kirim teks kesalahannya ke admin.",
                    "promo",
                )
            return promo["reply"], "promo"
    if (
        (matches(msg, ("qris", "qr")) or (recent and recent[0]["kind"] == "qr"))
        and matches(
            msg,
            (
                "tidak muncul",
                "tidak ada",
                "hilang",
                "kosong",
                "tidak keluar",
                "tidak tampil",
            ),
        )
        and not debited
    ):
        return (
            "Buka lagi tagihan dari Cek pesanan dan periksa apakah masih berlaku. Kalau kode QR tetap kosong, pilih Hubungi admin. Jangan buat tagihan kedua dulu.",
            "reply",
        )
    if (
        matches(
            msg,
            (
                "cara bayar",
                "gimana bayar",
                "bayar gimana",
                "bayarnya gimana",
                "cara pembayaran",
            ),
        )
        and not debited
    ):
        return (
            "Pilih metode di checkout, lalu periksa total dan ikuti petunjuk di tagihan. Kamu pakai QRIS atau transfer bank?",
            "method",
        )
    if matches(msg, ("qris", "qr", "kode qr")) and not debited and not missing:
        return (
            "Buka tagihan QRIS dan cek nominalnya sebelum memindai kode. Kalau saldo sudah terpotong, jangan bayar ulang.",
            "qr",
        )
    if (
        matches(msg, ("transfer bank", "virtual account", "va", "transfer"))
        and recent
        and recent[0]["kind"] == "method"
    ):
        return (
            "Gunakan nomor tujuan dan nominal yang tertera di tagihan. Periksa juga batas waktu bayarnya.",
            "reply",
        )
    status = (
        checking
        or missing
        or debited
        or matches(
            msg,
            (
                "status",
                "cek pesanan",
                "cek order",
                "pesanan saya",
                "pesanan gue",
                "order saya",
                "pending",
                "diproses",
                "berapa lama",
                "belum berhasil",
                "kapan masuk",
                "transaksi gagal",
                "pembayaran gagal",
                "belum diproses",
                "masih belum",
                "kok lama",
            ),
        )
    )
    if (
        order
        and matches(
            msg, ("masih sama", "kok lama", "lama banget", "dari tadi", "masih pending")
        )
        and "masih diproses" in previous
    ):
        return offer_admin(
            "Pengirimanmu masih diproses. Jangan top up ulang dulu. Kamu bisa cek lagi dari pesanan ini."
        )
    if order and (
        status
        or msg in ("belum", "gimana", "terus", "sudah", "iya", "ya")
        or matches(msg, ("kendala pembayaran", "bayar", "pembayaran"))
    ):
        return order_answer(order, missing, debited)
    if status:
        if debited and missing:
            return (
                "Sudah bayar tapi produknya belum masuk, ya? Jangan bayar lagi. Pilih pesanan di bawah supaya aku bisa cek pembayaran dan pengirimannya.",
                "order",
            )
        if debited:
            return (
                "Jangan bayar ulang dulu. Pilih pesanan yang kamu bayar supaya aku bisa cek apakah pembayarannya sudah tercatat.",
                "order",
            )
        return (
            "Pilih pesanan yang mau dicek. Aku bisa lihat status pembayaran dan pengirimannya dari sini.",
            "order",
        )
    if matches(
        msg,
        (
            "berapa biaya",
            "biaya admin",
            "biaya pembayaran",
            "biaya layanan",
            "kena biaya",
            "admin fee",
        ),
    ):
        return (
            "Biaya bisa berbeda tiap metode. Pilih nominal dulu, lalu bandingkan biaya di pilihan pembayaran dan cek total di ringkasan sebelum konfirmasi.",
            "reply",
        )
    for rule in cfg["rules"]:
        if matches(msg, (normalize(k) for k in rule["keys"].split(","))):
            return rule_answer(rule)
    if matches(
        msg,
        (
            "gimana top up",
            "gimana cara top up",
            "top up gimana",
            "cara isi pulsa",
            "beli diamond",
            "cara pesan",
        ),
    ):
        return (
            "Pilih game atau operator di beranda, isi tujuan, lalu pilih nominal. Periksa tujuan dan total di checkout sebelum bayar.",
            "reply",
        )
    if recent and recent[0]["kind"] == "guide":
        return (
            "Coba ketik bagian yang bikin bingung, misalnya “cara bayar”, “cek pesanan”, atau “voucher ditolak”.",
            "clarify",
        )
    if (recent and recent[0]["kind"] == "clarify") or matches(
        msg, ("masih bingung", "tidak membantu", "tidak paham", "tidak bisa juga")
    ):
        return (
            "Kamu lagi di langkah mana? Bisa pilih topik di bawah atau tulis pesan error yang muncul.",
            "guide",
        )
    return (
        "Biar aku nggak salah nangkep, kendalanya di pembayaran, produk yang belum masuk, atau promo?",
        "clarify",
    )


def outside(cfg):
    h = datetime.now(timezone(timedelta(hours=7))).hour
    a, b = cfg["start"], cfg["end"]
    return not (a <= h < b if a < b else h >= a or h < b)


if __name__ == "__main__":
    asyncio.run(install())
    print("Tabel LIXAFA Care dan arsip tiket siap.")
