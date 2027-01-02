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

from app.core import connections as vault
from app.core.database import get_engine, init_db
from app.core.auto_schema import install_auto_schema
from app.services.visitors import install as install_visitors
from app.services.operations import install as install_operations
from app.services.google_identity import install_google_schema
from app.services.care import install as install_care
from app.services.admin_security import install as install_admin
from app.core.security import hash_password
from app.core.settings import settings
from app.services.media import UPLOAD_ROOT
from catalog_schema import (
    BACKUP_MANIFEST_VERSION,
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


def verify_accounts(folder, manifest):
    path = folder / "accounts.bin"
    if "accounts_sha256" not in manifest:
        require(not path.exists(), "Arsip akun tidak tercatat")
        return
    require(path.is_file() and digest(path) == manifest["accounts_sha256"], "Backup akun rusak")
    try:
        data = json.loads(vault.cipher(settings.secret_key).decrypt(path.read_bytes()))
        require(isinstance(data["accounts"], dict), "Arsip akun tidak valid")
    except Exception:
        raise SystemExit("Backup akun tidak terbaca. Periksa SECRET_KEY asli.") from None


def restore_check(folder, manifest):
    verify_accounts(folder, manifest)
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
        if manifest.get("operations_schema"):
            pg("psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-c",
               "SELECT r.reason, m.threshold, c.code, f.joined_at, d.split_at "
               "FROM ops_payment_reviews r, member_offers m, invite_codes c, "
               "referrals f, member_destinations d LIMIT 0", db=scratch)
        return scratch
    finally:
        pg("dropdb", scratch, admin=True)


def backup(preflight=None, *, before_migration=False, operations_schema=False):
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
    if vault.FILE.is_file():
        shutil.copyfile(vault.FILE, folder / "accounts.bin")
        manifest["accounts_sha256"] = digest(folder / "accounts.bin")
    manifest["before_migration"] = bool(preflight) or before_migration
    if operations_schema:
        manifest["operations_schema"] = True
    if preflight:
        manifest.update(target_fingerprint=preflight["target"]["fingerprint"],
                        baseline_fingerprint=preflight["baseline"]["fingerprint"])
    manifest["restore_verification_id"] = restore_check(folder, manifest)
    manifest["restore_verified_at"] = now()
    file = folder / "manifest.json"
    file.write_text(json.dumps(manifest, indent=2) + "\n")
    if not manifest["before_migration"] and os.getenv("LIXAFA_CONNECTIONS") == "1":
        tmp = vault.receipt().with_name(uuid4().hex)
        tmp.write_text(manifest["restore_verified_at"])
        tmp.replace(vault.receipt())
        vault.receipt().with_name("backup-failed").unlink(missing_ok=True)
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
        names = ["manifest.json", "db.dump", "media.tar"]
        if "accounts_sha256" in manifest:
            names.append("accounts.bin")
        for name in names:
            archive.add(folder / name, arcname=name, recursive=False)


def recover_files():
    # Read only an export created by this installation, supplied by the owner.
    with tempfile.TemporaryDirectory(dir=BACKUPS) as staging:
        folder = Path(staging)
        names = {"manifest.json", "db.dump", "media.tar", "accounts.bin"}
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
            for item in archive:
                require(item.isfile() and item.name in names, "Format ekspor tidak valid")
                names.remove(item.name)
                with archive.extractfile(item) as src, (folder / item.name).open("xb") as dst:
                    shutil.copyfileobj(src, dst)
        require(not names - {"accounts.bin"}, "Ekspor tidak lengkap")
        manifest = json.loads((folder / "manifest.json").read_text())
        require(not manifest.get("before_migration"), "Backup lama membutuhkan migrasi terpisah")
        restore_check(folder, manifest)
        accounts = folder / "accounts.bin"
        if accounts.is_file():
            if vault.FILE.exists():
                require(digest(vault.FILE) == digest(accounts), "Akun lokal berbeda. Pemulihan dibatalkan.")
            else:
                with vault.FILE.open("xb") as out:
                    out.write(accounts.read_bytes())
                vault.FILE.chmod(0o600)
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
    require(not settings.checkout_enabled and not settings.digiflazz_transaction_send_enabled,
            "Tutup checkout dan pengiriman supplier sebelum pemulihan")
    async with get_engine().connect() as conn:
        tables = await conn.scalar(text("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'"))
        require(not tables, "Pemulihan hanya boleh ke database kosong")
    await asyncio.to_thread(recover_files)
    await install_auto_schema(get_engine())
    await install_admin(get_engine())
    await install_visitors(get_engine())
    await install_operations(get_engine())
    async with get_engine().begin() as conn:
        await conn.execute(text("DELETE FROM admin_sessions"))
    await install_care()
    await check()
    await asyncio.to_thread(backup)
    print("Database dan media dipulihkan. Cocokkan status pembayaran dan supplier sebelum membuka toko.")


async def initialize():
    require(not settings.accepts_orders, "Tutup checkout sebelum inisialisasi")
    async with get_engine().connect() as conn:
        tables = await conn.scalar(text("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'"))
        require(not tables, "Database sudah berisi tabel. Inisialisasi baru dibatalkan tanpa mengubah data.")
    await init_db()
    await install_care()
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


async def recover_admin():
    require(sys.stdin.isatty(), "Gunakan terminal interaktif di VPS.")
    name = input("Nama pengguna yang kehilangan akses > ").strip()
    require(input(f"Ketik RESET {name} untuk mengganti sandi dan 2FA > ") == f"RESET {name}", "Dibatalkan")
    password = getpass.getpass("Kata sandi baru (16–128 karakter) > ")
    require(16 <= len(password) <= 128 and password == getpass.getpass("Ulangi sandi > "), "Periksa kata sandi")
    async with get_engine().begin() as conn:
        uid = await conn.scalar(text("UPDATE admin SET password=:pwd WHERE username=:name AND active=1 RETURNING id"),
                                {"name": name, "pwd": hash_password(password)})
        require(uid, "Akun aktif tidak ditemukan")
        await conn.execute(text("DELETE FROM admin_factors WHERE admin_id=:id"), {"id":uid})
        await conn.execute(text("UPDATE admin_sessions SET ended=:now WHERE admin_id=:id AND ended IS NULL"),
                           {"id":uid, "now":int(datetime.now(timezone.utc).timestamp())})
    print("Semua sesi akun ditutup. Masuk sekarang dan pasangkan ulang autentikator.")


async def check():
    from app.services.readiness import schema, shop
    async with get_engine().connect() as conn:
        try:
            await schema(conn)
            await conn.execute(text("SELECT credential,mfa FROM admin_sessions LIMIT 0"))
            await conn.execute(text("SELECT last_step FROM admin_factors LIMIT 0"))
            if settings.accepts_orders:
                await shop(conn, settings, allow_recovery=True)
                latest_backup()
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
    with tempfile.NamedTemporaryFile(dir=UPLOAD_ROOT, suffix=".part"):
        pass
    print("Skema dan media siap. Checkout " + ("aktif" if settings.accepts_orders else "tertutup"))


async def wallet_mismatches(conn):
    return await conn.scalar(text("""
        WITH totals AS (
            SELECT customer_id,
                   SUM(CASE WHEN entry_type='CREDIT' THEN amount ELSE -amount END) AS balance,
                   COUNT(CASE WHEN entry_type NOT IN ('CREDIT','DEBIT') OR amount<=0 THEN 1 END) AS invalid
            FROM wallet_ledger GROUP BY customer_id
        )
        SELECT COUNT(*) FROM wallet_accounts w FULL OUTER JOIN totals t USING (customer_id)
        WHERE w.customer_id IS NULL OR w.balance IS NULL OR w.balance <> COALESCE(t.balance,0)
           OR t.invalid > 0
    """))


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
        count = await wallet_mismatches(conn)
        print("Jumlah wallet dengan selisih saldo", count)
        require(not count, "Perlu rekonsiliasi wallet")


async def verified_backup(*, operations_schema=False):
    try:
        await asyncio.to_thread(backup, operations_schema=operations_schema)
    except (Exception, SystemExit):
        if os.getenv("LIXAFA_CONNECTIONS") == "1":
            vault.receipt().with_name("backup-failed").write_text(now())
        raise


async def migrate_operations():
    require(not settings.accepts_orders, "Tutup checkout saat migrasi")
    await asyncio.to_thread(backup, before_migration=True)
    await install_visitors(get_engine())
    await install_care()
    await install_operations(get_engine())
    await check()
    await verified_backup(operations_schema=True)


async def p5():
    require(not settings.accepts_orders, "Jeda checkout termasuk akses terbatas sebelum P5.1")
    async with get_engine().connect() as conn:
        migrated = await conn.scalar(text("""
            SELECT to_regclass('public.ops_payment_reviews') IS NOT NULL
               AND to_regclass('public.member_offers') IS NOT NULL
               AND to_regclass('public.invite_codes') IS NOT NULL
               AND to_regclass('public.referrals') IS NOT NULL
               AND to_regclass('public.member_destinations') IS NOT NULL
        """))
        owners = await conn.scalar(text("SELECT COUNT(*) FROM admin WHERE active=1 AND role='owner'"))
        require(owners, "Tidak ada owner aktif. Periksa akses panel.")
        require(not await wallet_mismatches(conn), "Perlu rekonsiliasi wallet. Jalankan report.")
    if migrated:
        print("Tabel P3–P4 terpasang. Migrasi dilewati.")
        await check()
        await verified_backup(operations_schema=True)
    else:
        print("Tabel P3–P4 belum lengkap. Mencadangkan sebelum migrasi.")
        await migrate_operations()
    async with get_engine().connect() as conn:
        orders, wallets, reviews = (await conn.execute(text("""
            SELECT (SELECT COUNT(*) FROM topup), (SELECT COUNT(*) FROM wallet_accounts),
                   (SELECT COUNT(*) FROM ops_payment_reviews)
        """))).one()
        count = await wallet_mismatches(conn)
        print(f"Pesanan {orders} | Dompet {wallets} | Selisih {count} | Tinjauan pembayaran {reviews}")
        require(not count, "Perlu rekonsiliasi wallet")


async def main(command):
    require(URL.drivername == "postgresql+asyncpg" and URL.host and URL.username, "PostgreSQL diperlukan")
    os.umask(0o077)
    async with get_engine().connect() as lock:
        require(await lock.scalar(text("SELECT pg_try_advisory_lock(:n)"), {"n": LOCK}),
                "Operasi lain masih berjalan")
        try:
            if command == "migrate-admin":
                await asyncio.to_thread(backup)
                await install_admin(get_engine())
                print("Tabel keamanan admin siap.")
            elif command == "recover-admin":
                await recover_admin()
            elif command == "migrate-catalog":
                require(not settings.accepts_orders, "Tutup checkout saat migrasi")
                await asyncio.to_thread(backup)
                await install_auto_schema(get_engine())
                await check()
            elif command == "migrate-operations":
                await migrate_operations()
            elif command == "p5":
                await p5()
            elif command == "migrate-visitors":
                await asyncio.to_thread(backup)
                await install_visitors(get_engine())
                print("Tabel statistik pengunjung siap.")
            elif command == "migrate-care":
                await asyncio.to_thread(backup)
                await install_care()
                print("LIXAFA Care siap.")
            elif command == "migrate-google":
                await asyncio.to_thread(backup)
                await install_google_schema(get_engine())
                print("Tabel identitas Google siap.")
            elif command == "backup":
                await verified_backup()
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
    args.add_argument("action", choices=("p5", "migrate-operations", "recover-admin", "migrate-admin", "migrate-care", "migrate-visitors", "migrate-google", "migrate-catalog", "initialize", "backup", "verify", "check", "owner", "report", "export", "recover"))
    asyncio.run(main(args.parse_args().action))
