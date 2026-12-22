"""Explicit VPS operations. The web server never runs migrations or seeds its own database."""
import argparse
import asyncio
from datetime import datetime, timezone
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.database import get_engine, init_db
from app.core.auto_schema import install_auto_schema
from app.services.google_identity import install_google_schema
from app.core.security import hash_password
from app.core.settings import settings
from app.services.media import UPLOAD_ROOT
from catalog_schema import (
    BACKUP_MANIFEST_VERSION, CATALOG_SCHEMA_MIGRATION_ID, CATALOG_SCHEMA_MIGRATION_CHECKSUM,
    preflight_catalog_schema, upgrade_catalog_schema, verify_catalog_schema,
)

BACKUPS = Path(os.environ.get("BACKUP_DIR", "backups"))
URL = make_url(settings.database_url)
PAGES = (
    ("tentang", "Tentang LIXAFA", "Cara kerja toko",
     "Pilih produk digital dan isi tujuan. Periksa rincian harga, biaya pembayaran, serta total sebelum membayar. "
     "Simpan ID pesanan dan cek statusnya dari perangkat yang dipakai saat memesan.\n\n"
     "Jika butuh bantuan, gunakan menu bantuan atau kontak di bagian bawah beranda. "
     "Sertakan ID pesanan dan kendala yang dialami. Jangan kirim kata sandi, PIN, atau kode OTP."),
    ("syarat", "Syarat dan Ketentuan", "Pesanan, pembayaran, dan kendala",
     "Pastikan produk, nomor tujuan, dan ID server sudah benar. Nama akun hanya terverifikasi jika ada hasil dari layanan pengecekan. "
     "Sebelum membayar, cocokkan total dengan tagihan. Pembayaran diproses setelah dikonfirmasi penyedia.\n\n"
     "Bila saldo terpotong tetapi produk belum diterima, jangan bayar lagi. Cek status dan laporkan ID pesanan melalui bantuan. "
     "Tim toko perlu mencocokkan pembayaran dan hasil pengiriman sebelum menentukan penyelesaian atau pengembalian dana. "
     "Produk yang sudah terkirim ke tujuan yang dimasukkan mungkin tidak bisa ditarik kembali."),
    ("privasi", "Kebijakan Privasi", "Data yang digunakan saat bertransaksi",
     "LIXAFA menggunakan nomor kontak, ID tujuan, alamat IP, dan rincian transaksi untuk memproses pesanan, memeriksa promo, "
     "mencegah penyalahgunaan, dan menangani kendala. Data yang diperlukan diteruskan ke penyedia pembayaran dan pemasok produk. "
     "Jika layanan cek nama aktif, ID tujuan dikirim ke layanan tersebut.\n\n"
     "Perangkat menyimpan token akun dan akses pesanan di penyimpanan lokal browser. Gunakan perangkat pribadi dan keluar setelah selesai. "
     "Halaman juga memuat font dan pustaka tampilan dari layanan eksternal. Untuk pertanyaan atau koreksi data, hubungi toko melalui beranda."),
)
LOCK = 506407861


def require(test, message):
    if not test:
        raise SystemExit(message)


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pg(*args, admin=False, db=None):
    env = {
        "PATH": os.environ["PATH"], "PGHOST": URL.host, "PGPORT": str(URL.port or 5432),
        "PGDATABASE": db or URL.database, "PGUSER": URL.username,
        "PGPASSWORD": URL.password or "", "PGCONNECT_TIMEOUT": "10", "LC_ALL": "C",
    }
    if admin:
        env.update(PGDATABASE="postgres", PGUSER=os.getenv("PGADMIN_USER", "postgres"),
                   PGPASSWORD=os.environ["PGADMIN_PASSWORD"])
    return subprocess.run(args, env=env, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def restore_check(folder, manifest):
    dump, media = folder / "db.dump", folder / "media.tar"
    require(digest(dump) == manifest["sha256"] and digest(media) == manifest["media_sha256"],
            "Checksum backup tidak cocok")
    with tempfile.TemporaryDirectory(dir=BACKUPS) as tempdir:
        with tarfile.open(media) as archive:
            archive.extractall(tempdir, filter="data")
        files = {p.relative_to(tempdir).as_posix(): digest(p)
                 for p in Path(tempdir).rglob("*") if p.is_file()}
        require(files == manifest["images"], "Media gagal dipulihkan")
    # Only the new randomly named scratch database can be removed here.
    scratch = "restore_lixafa_" + uuid4().hex
    pg("createdb", "--owner", URL.username, scratch, admin=True)
    try:
        pg("pg_restore", "--exit-on-error", "--no-owner", "--no-privileges",
           "--dbname", scratch, str(dump))
        checks = pg("psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-c",
                    "SELECT (SELECT COUNT(*) FROM products), (SELECT COUNT(*) FROM topup), "
                    "(SELECT COUNT(*) FROM wallet_ledger), (SELECT COUNT(*) FROM admin)", db=scratch)
        require(len(checks.split("|")) == 4, "Tabel hasil restore belum lengkap")
        return scratch
    finally:
        pg("dropdb", scratch, admin=True)


def backup(preflight=None):
    BACKUPS.mkdir(exist_ok=True, parents=True)
    folder = BACKUPS / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8])
    folder.mkdir(mode=0o700)
    dump = folder / "db.dump"
    pg("pg_dump", "--format=custom", "--no-owner", "--no-privileges", "--file", str(dump))
    images = {}
    with tarfile.open(folder / "media.tar", "w") as archive:
        for file in sorted(UPLOAD_ROOT.rglob("*")):
            if file.is_file() and not file.is_symlink() and file.suffix != ".part":
                key = file.relative_to(UPLOAD_ROOT).as_posix()
                images[key] = digest(file)
                archive.add(file, arcname=key, recursive=False)
    manifest = {
        "manifest_version": BACKUP_MANIFEST_VERSION, "dialect": "postgresql",
        "artifact": "db.dump", "sha256": digest(dump), "size_bytes": dump.stat().st_size,
        "dump_tool": "pg_dump", "backup_format": "custom", "pg_dump_version": pg("pg_dump", "--version"),
        "dump_completed_at": now(), "media_sha256": digest(folder / "media.tar"), "images": images,
    }
    manifest["before_migration"] = bool(preflight)
    if preflight:
        manifest.update(target_fingerprint=preflight["target"]["fingerprint"],
                        baseline_fingerprint=preflight["baseline"]["fingerprint"])
    manifest["restore_verification_id"] = restore_check(folder, manifest)
    manifest["restore_verified_at"] = now()
    file = folder / "manifest.json"
    file.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Backup dan uji pemulihan berhasil ({folder.name}, {len(images)} gambar)")
    return file


def latest_backup():
    for path in sorted(BACKUPS.glob("*/manifest.json"), reverse=True):
        manifest = json.loads(path.read_text())
        if not manifest.get("before_migration") and manifest.get("restore_verified_at"):
            return path.parent, manifest
    raise SystemExit("Belum ada backup setelah migrasi")


def export_backup():
    folder, manifest = latest_backup()
    restore_check(folder, manifest)
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        for name in ("manifest.json", "db.dump", "media.tar"):
            archive.add(folder / name, arcname=name, recursive=False)


def recover_files():
    # Read only an export created by this installation, supplied by the owner.
    with tempfile.TemporaryDirectory(dir=BACKUPS) as staging:
        folder = Path(staging)
        names = {"manifest.json", "db.dump", "media.tar"}
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
            for item in archive:
                require(item.isfile() and item.name in names, "Format ekspor tidak valid")
                names.remove(item.name)
                with archive.extractfile(item) as src, (folder / item.name).open("xb") as dst:
                    shutil.copyfileobj(src, dst)
        require(not names, "Ekspor tidak lengkap")
        manifest = json.loads((folder / "manifest.json").read_text())
        require(not manifest.get("before_migration"), "Backup lama membutuhkan migrasi terpisah")
        restore_check(folder, manifest)
        with tarfile.open(folder / "media.tar") as media:
            for item in media:
                require(item.isfile() and item.name in manifest["images"], "Media tidak valid")
                target = (UPLOAD_ROOT / item.name).resolve()
                require(target.is_relative_to(UPLOAD_ROOT.resolve()), "Nama media tidak valid")
                if target.exists():
                    require(digest(target) == manifest["images"][item.name], "Media lokal berbeda. Pemulihan dibatalkan.")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with media.extractfile(item) as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
        pg("pg_restore", "--single-transaction", "--no-owner", "--no-privileges",
           "--dbname", URL.database, str(folder / "db.dump"))


async def recover():
    require(not settings.accepts_orders and not settings.digiflazz_transaction_send_enabled,
            "Tutup checkout dan pengiriman supplier sebelum pemulihan")
    async with get_engine().connect() as conn:
        tables = await conn.scalar(text("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'"))
        require(not tables, "Pemulihan hanya boleh ke database kosong")
    await asyncio.to_thread(recover_files)
    await install_auto_schema(get_engine())
    await check()
    await asyncio.to_thread(backup)
    print("Database dan media dipulihkan. Cocokkan status pembayaran dan supplier sebelum membuka toko.")


async def initialize():
    require(not settings.accepts_orders, "Tutup checkout sebelum inisialisasi")
    async with get_engine().connect() as conn:
        tables = await conn.scalar(text("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'"))
        require(not tables, "Database sudah berisi tabel. Inisialisasi baru dibatalkan tanpa mengubah data.")
    await init_db()
    async with get_engine().begin() as conn:
        # Retain the inactive legacy records required by the existing catalog migration.
        await conn.execute(text("UPDATE products SET active=0 WHERE sku IN ('ml_10k','ff_12k','pubg_20k')"))
        for slug, title, excerpt, content in PAGES:
            await conn.execute(text("""
                INSERT INTO site_pages(slug,title,excerpt,content,active,show_on_website)
                VALUES(:slug,:title,:excerpt,:content,1,1) ON CONFLICT(slug) DO NOTHING
            """), {"slug":slug, "title":title, "excerpt":excerpt, "content":content})
    report = await preflight_catalog_schema(settings.database_url, postgres_read_only=True)
    require(report["baseline"] and not report["issues"], "Skema awal tidak sesuai. Periksa preflight katalog.")
    manifest = await asyncio.to_thread(backup, report)
    await upgrade_catalog_schema(settings.database_url,
                                 target_fingerprint=report["target"]["fingerprint"],
                                 postgres_backup_manifest=manifest)
    verified = await verify_catalog_schema(settings.database_url, target_fingerprint=report["target"]["fingerprint"])
    require(verified["valid"], "Migrasi katalog belum terverifikasi")
    await check()
    await asyncio.to_thread(backup)
    print("Skema VPS siap. Produk contoh dinonaktifkan.")


async def owner():
    require(sys.stdin.isatty(), "Gunakan terminal interaktif untuk membuat akun pertama")
    name = input("Username pemilik > ").strip()
    require(re.fullmatch(r"[a-zA-Z0-9._-]{3,50}", name), "Username tidak valid")
    password = getpass.getpass("Password baru (minimal 16 karakter) > ")
    require(len(password) >= 16 and password == getpass.getpass("Ulangi password > "), "Password tidak cocok")
    async with get_engine().begin() as conn:
        await conn.execute(text("LOCK TABLE admin IN EXCLUSIVE MODE"))
        require(not await conn.scalar(text("SELECT COUNT(*) FROM admin")), "Akun admin sudah ada")
        await conn.execute(text("INSERT INTO admin(username,password,role,active) VALUES(:u,:p,'owner',1)"),
                           {"u":name, "p":hash_password(password)})
    print("Pemilik berhasil dibuat")


async def check():
    # Do not hash historical orders on every restart. The immutable marker and
    # catalog constraints are checked independently of subsequent admin writes.
    async with get_engine().connect() as conn:
        checksum = await conn.scalar(text("SELECT checksum FROM schema_migrations WHERE migration_id=:id"),
                                     {"id": CATALOG_SCHEMA_MIGRATION_ID})
        require(checksum == CATALOG_SCHEMA_MIGRATION_CHECKSUM, "Versi migrasi katalog tidak cocok")
        invalid = await conn.scalar(text("""
            SELECT count(*) FROM products WHERE catalog_product_id IS NULL OR logical_key IS NULL
               OR logical_key_version IS NULL OR store_enabled IS DISTINCT FROM active
        """))
        require(not invalid, "Identitas dan status produk belum sinkron")
        duplicate = await conn.scalar(text("""
            SELECT 1 FROM products GROUP BY LOWER(TRIM(sku)) HAVING COUNT(*)>1 LIMIT 1
        """))
        require(not duplicate, "Ada SKU yang sama setelah normalisasi")
        for query in (
            "SELECT revision,overhead FROM finance_catalog_snapshot LIMIT 0",
            "SELECT revision,period,payload FROM finance_policy WHERE revision=0",
            "SELECT order_id,gateway,merchant_fee FROM finance_quotes LIMIT 0",
            "SELECT bank_ref,received,fee FROM finance_settlements LIMIT 0",
            "SELECT sku,price,revision FROM finance_prices LIMIT 0",
            "SELECT revision, enabled, policy FROM catalog_auto_state WHERE id=1",
            "SELECT sync_enabled, publish_new FROM catalog_auto_controls WHERE id=1",
            "SELECT sku, actor FROM catalog_auto_approvals LIMIT 0",
            "SELECT source_sku, seller, locked_at FROM catalog_order_routes LIMIT 0",
            "SELECT price, valid_until FROM catalog_auto_listings LIMIT 0",
            "SELECT decision_key, status FROM catalog_auto_offers LIMIT 0",
            "SELECT decision_key, approved_price FROM catalog_auto_decisions LIMIT 0",
            "SELECT provider_outcome, payment_creation_outcome, provider_claim_expires_at, promo_snapshot FROM topup LIMIT 0",
            "SELECT idempotency_key, balance_after FROM wallet_ledger LIMIT 0",
            "SELECT reference, merchant_ref, credited_at FROM customer_wallet_deposits LIMIT 0",
            "SELECT request_state, local_outcome FROM provider_attempts LIMIT 0",
            "SELECT eligibility_rules, customer_segment FROM promos LIMIT 0",
        ):
            await conn.execute(text(query))
        if settings.accepts_orders:
            require(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", settings.support_email),
                    "Siapkan alamat dukungan pelanggan")
            require(await conn.scalar(text("SELECT COUNT(*) FROM admin WHERE active=1 AND role='owner'")),
                    "Pemilik aktif belum tersedia")
            sellable = await conn.scalar(text("""
                SELECT count(*) FROM products p LEFT JOIN catalog_auto_listings a ON a.sku=p.sku
                WHERE p.active=1 AND (a.sku IS NULL OR
                   (:enabled AND a.active=1 AND a.valid_until>CURRENT_TIMESTAMP))
            """), {"enabled": settings.digiflazz_catalog_price_list_enabled})
            # A restart after an outage must allow the scheduler to fetch a fresh list.
            recovering = settings.digiflazz_catalog_price_list_enabled and await conn.scalar(text("""
                SELECT 1 FROM catalog_auto_state s JOIN catalog_auto_controls c ON c.id=s.id
                WHERE s.id=1 AND s.enabled=1 AND c.sync_enabled=1 AND s.source_at IS NOT NULL
                  AND EXISTS (SELECT 1 FROM catalog_auto_listings)
            """))
            require(sellable or recovering, "Katalog kosong atau akses harga belum diaktifkan")
            bad = await conn.scalar(text("""
                SELECT count(*) FROM products WHERE active=1 AND (
                    sku IN ('ml_10k','ff_12k','pubg_20k') OR
                    (COALESCE(product_type,'prepaid')='prepaid' AND
                     (COALESCE(cost_price,0)<=0 OR COALESCE(price,0)<=cost_price)))
            """))
            require(not bad, "Nonaktifkan produk contoh dan periksa HPP serta harga jual")
            latest_backup()
    with tempfile.NamedTemporaryFile(dir=UPLOAD_ROOT, suffix=".part"):
        pass
    print("Skema dan media siap. Checkout " + ("aktif" if settings.accepts_orders else "tertutup"))


async def report():
    async with get_engine().connect() as conn:
        result = await conn.execute(text("""
            SELECT payment_status, topup_status, COALESCE(refund_status,'-') AS refund,
                   COUNT(*) AS orders, COALESCE(SUM(amount),0) AS gross,
                   COALESCE(SUM(payment_fee),0) AS fees, COALESCE(SUM(provider_price),0) AS provider
            FROM topup WHERE created_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours'
            GROUP BY 1,2,3 ORDER BY 1,2,3
        """))
        print(json.dumps([dict(row) for row in result.mappings()], default=str))
        count = await conn.scalar(text("""
            SELECT COUNT(*) FROM wallet_accounts w WHERE w.balance <> COALESCE((
              SELECT SUM(CASE WHEN l.entry_type='CREDIT' THEN l.amount ELSE -l.amount END)
              FROM wallet_ledger l WHERE l.customer_id=w.customer_id),0)
        """))
        print("Jumlah wallet dengan selisih saldo", count)
        require(not count, "Perlu rekonsiliasi wallet")


async def main(command):
    require(URL.drivername == "postgresql+asyncpg" and URL.host and URL.username, "PostgreSQL diperlukan")
    os.umask(0o077)
    async with get_engine().connect() as lock:
        require(await lock.scalar(text("SELECT pg_try_advisory_lock(:n)"), {"n": LOCK}),
                "Operasi lain masih berjalan")
        try:
            if command == "migrate-catalog":
                require(not settings.accepts_orders, "Tutup checkout saat migrasi")
                await asyncio.to_thread(backup)
                await install_auto_schema(get_engine())
                await check()
            elif command == "migrate-google":
                await asyncio.to_thread(backup)
                await install_google_schema(get_engine())
                print("Tabel identitas Google siap.")
            elif command == "backup":
                await asyncio.to_thread(backup)
            elif command == "export":
                await asyncio.to_thread(export_backup)
            elif command == "recover":
                await recover()
            elif command == "verify":
                await asyncio.to_thread(restore_check, *latest_backup())
                print("Uji pemulihan database dan gambar berhasil")
            else:
                await {"initialize": initialize, "owner": owner, "check": check, "report": report}[command]()
        finally:
            await lock.execute(text("SELECT pg_advisory_unlock(:n)"), {"n": LOCK})
    await get_engine().dispose()


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("action", choices=("migrate-google", "migrate-catalog", "initialize", "backup", "verify", "check", "owner", "report", "export", "recover"))
    asyncio.run(main(args.parse_args().action))
