# LIXAFA

Toko produk digital berbasis FastAPI, PostgreSQL, TriPay dan Digiflazz. Aplikasi mencakup katalog, promo, akun pelanggan, wallet, pesanan, pelacakan status, serta dashboard admin.

**Untuk VPS, ikuti [panduan instalasi dan rilis](docs/VPS_RELEASE.md).** Konfigurasi awal menutup pembelian dan deposit. Database, gambar admin, dan backup memakai volume terpisah. Aktivasi pembayaran memerlukan pengujian penyedia di server tujuan.

## Katalog otomatis Digiflazz

Di **Admin → Catalog Provider**, pemilik dapat mengambil daftar prabayar, mengatur kategori dan merek, meninjau pilihan pemasok, lalu mengaktifkan pembaruan berkala. Harga jual, stok, dan SKU untuk pengiriman diperbarui bersama. Produk manual tetap dikelola terpisah. Harga awal memakai margin 5% atau laba minimum Rp1.500, mana yang lebih besar, dibulatkan ke atas per Rp100.

Aktivasi awal perlu izin baca di server dan persetujuan pemilik di panel. Lihat [cara menyiapkan katalog dan aturan pemilihan](docs/VPS_RELEASE.md#katalog-otomatis-digiflazz). Pengambilan harga tidak mengirim transaksi.

## Pengembangan lokal

Gunakan Python 3.12 dan Node.js untuk tes JavaScript. Contoh untuk Linux atau macOS berikut menjalankan aplikasi dengan database SQLite lokal. Di Windows gunakan `.venv\Scripts\Activate.ps1` untuk mengaktifkan lingkungan Python.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
test -f .env || cp .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Buka [toko lokal](http://127.0.0.1:8000/) atau [halaman admin lokal](http://127.0.0.1:8000/admin). Gunakan data uji. Di mode pengembangan dan tes, checkout bisa dijalankan dengan layanan tiruan. Semua akses keluar Digiflazz dinonaktifkan secara bawaan. Jangan gunakan kredensial produksi untuk menjalankan tes.

## Pengujian

```sh
python -m pip install pytest==9.2.0
python -m pytest -q
node --check web/js/topup.js
node --check web/js/dashboard.js
node --check web/js/catalog-auto.js
```

Tes integrasi PostgreSQL hanya berjalan bila variabel khusus tersedia. Gunakan satu klaster PostgreSQL lokal sekali pakai, dengan database kosong bernama `catalog_test`, peran uji yang dapat membuat database, serta `pg_dump` dan `pg_restore` di PATH. Contoh ini mengasumsikan autentikasi lokal sudah disiapkan. Jalankan hanya terhadap klaster uji terisolasi.

```sh
export CATALOG_TEST_POSTGRES_URL=postgresql+asyncpg://tester@127.0.0.1:5432/catalog_test
export CATALOG_TEST_POSTGRES_ADMIN_URL=postgresql+asyncpg://tester@127.0.0.1:5432/postgres
export CATALOG_TEST_POSTGRES_DISPOSABLE=1
export CATALOG_TEST_POSTGRES_ALLOW_RESET=1
python -m pytest -q
```

Tes membuat dan menghapus database uji berawalan `catalog_test_phase1_`. Skenario transaksi memeriksa callback, total tagihan, pembaruan saldo, reservasi promo, dua proses pengiriman bersamaan dan rekonsiliasi setelah timeout. Penyedia diganti dengan simulasi.

## Kontrak checkout

- Prabayar memakai `POST /api/promos/quote`, lalu `POST /topup` setelah konfirmasi. Kirim `confirmed_total` sebagai rupiah bulat dan header `Idempotency-Key` yang unik per pembelian. Pertahankan kunci yang sama saat memeriksa percobaan yang belum pasti.
- Pascabayar memakai `POST /api/postpaid/inquiry`. Permintaan awal dengan `preview_only=true` hanya mengecek tagihan. Setelah dikonfirmasi, kirim kembali data yang sama dengan `preview_only=false`, `confirmed_total` dan `Idempotency-Key`. Tagihan yang berubah harus dikonfirmasi ulang.
- Tamu membuka `GET /topup/{order_id}` dengan header `X-Order-Access-Token` dari respons checkout. Jangan bagikan token. Respons HTTP 202 berarti hasil pembuatan invoice sedang diperiksa. Jangan buat pesanan baru untuk permintaan itu.
