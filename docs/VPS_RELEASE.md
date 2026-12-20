# Menjalankan LIXAFA di VPS

Jalur ini memakai satu VPS Linux, Docker Compose, Caddy, FastAPI dengan satu worker, dan PostgreSQL 17. Mesin pengiriman berjalan di dalam proses aplikasi. Katalog, transaksi dan media tersimpan di volume Docker. Instalasi awal memakai database baru dan menutup pembayaran.

## 1. Persiapan

- Siapkan Git, Python 3, Docker Engine dan plugin Compose v2 yang mendukung `--wait`. Gunakan akun yang berhak menjalankan Docker. Pastikan tanggal dan jam VPS tersinkron.
- Arahkan A atau AAAA domain yang dikuasai ke IP VPS. Hapus catatan yang mengarah ke server lain. Izinkan TCP 80 dan 443 untuk Caddy. Batasi SSH ke akses pengelola. Port 5432 dan 8000 tetap internal.
- Contoh memakai `toko.example.com`. Ganti dengan domain sebenarnya. Caddy harus menerima koneksi langsung agar daftar IP uji membaca alamat pembeli dengan benar. Jika subnet Docker `172.29.86.0/28` bentrok, sesuaikan alamat proxy di Compose dan `--forwarded-allow-ips` di Dockerfile bersama-sama.

```sh
git clone --branch release/lixafa-readiness --single-branch https://github.com/Felix-rg/mcd-topup-bot.git lixafa
cd lixafa
./deploy/lixafa config toko.example.com
./deploy/lixafa build
./deploy/lixafa initialize
./deploy/lixafa owner
./deploy/lixafa start
./deploy/lixafa status
curl -fsS https://toko.example.com/health
```

Bila memakai ZIP, jalankan `chmod +x deploy/lixafa deploy/init-db.sh` dari folder proyek terlebih dahulu. Tunggu Caddy menyelesaikan sertifikat. Periksa bahwa `status` bernilai `ok` dan `checkout_enabled` bernilai `false`. Buka `/admin`, masuk dengan akun pemilik yang baru dibuat, dan periksa laporan, katalog, serta halaman bantuan.

`config` menulis rahasia acak lokal di `.env.vps` serta konfigurasi penyedia di `.env.store`. Simpan keduanya secara terenkripsi di luar server. Jangan unggah ke repositori, chat, atau tiket dukungan. Perintah ini menolak penimpaan. Perintah `owner` meminta password melalui terminal dan hanya dapat membuat akun pertama.

**Sudah punya transaksi lama?** Jangan jalankan `initialize` pada database lama. Perintah ini hanya untuk database kosong. Untuk salinan produksi lama, pertahankan data sumber, buat dump dan salin folder media, lalu uji pemulihan terpisah serta bandingkan skema, status transaksi, saldo, dan riwayat promo. Migrasi sumber lama memerlukan pemeriksaan versi datanya. Hindari dua mesin pengiriman aktif pada riwayat pesanan yang sama.

## 2. Sebelum ada uang masuk

1. Isi `SUPPORT_EMAIL` di `.env.store`. Tinjau tiga halaman bawaan melalui CMS. Sesuaikan identitas pengelola, jam respons, kebijakan data, bantuan dan penyelesaian pengembalian dana dengan operasional toko.
2. Atur SKU yang benar lewat admin. Pilih produk yang terkonfirmasi tersedia, isi modal aktual dan harga jual setelah memperhitungkan biaya merchant. Periksa batas stok, diskon, kuota, target pelanggan dan metode bayar. Tiga SKU contoh sengaja nonaktif. SKU toko yang dipakai checkout harus sama dengan SKU Digiflazz. Pemetaan pemasok dari menu pratinjau katalog tidak otomatis mengalihkan pengiriman.
3. Siapkan `TRIPAY_API_KEY`, `TRIPAY_PRIVATE_KEY`, `TRIPAY_MERCHANT_CODE`, `DIGIFLAZZ_USERNAME`, `DIGIFLAZZ_API_KEY`, dan `DIGIFLAZZ_WEBHOOK_SECRET` langsung di server. Gunakan mode produksi dan pastikan alamat IP keluar VPS diizinkan oleh pemasok jika dibatasi. Cocokkan secret webhook. Konfigurasikan dua alamat berikut pada akun merchant.

| Layanan | Tujuan HTTPS |
| --- | --- |
| TriPay | `https://toko.example.com/callback` |
| Digiflazz | `https://toko.example.com/api/webhook/digiflazz` |

4. Perintah `./deploy/lixafa backup` membuat dump dan arsip media, lalu mengujinya pada database sementara. Jalankan juga `./deploy/lixafa report` untuk melihat transaksi 24 jam terakhir dan selisih saldo wallet. Pastikan tersedia ruang untuk dump, arsip, dan database sementara.
5. Jika memakai pemeriksaan nama, `NICKNAME_LOOKUP_URL` menerima POST HTTPS berisi `game_code`, `user_id`, `zone_id` dan harus mengembalikan `{"verified":true,"nickname":"nama"}`. Kosongkan jika belum punya layanan tepercaya. Nama otomatis tidak bisa dipastikan dalam kondisi ini. Notifikasi WhatsApp disimpan dalam antrean. Pengiriman ke WhatsApp memerlukan layanan pengirim tersendiri.

## 3. Uji transaksi terbatas

Setelah pemilik menyetujui pengujian berbayar, isi `CHECKOUT_ALLOWED_IPS` dengan IP publik peserta uji, dipisahkan koma. Pastikan IP yang dipakai stabil. Nilai kosong membuka checkout untuk semua pengunjung jika checkout diaktifkan. Atur tiga nilai berikut di `.env.store`.

```dotenv
DIGIFLAZZ_TRANSACTION_STATUS_ENABLED=true
DIGIFLAZZ_TRANSACTION_SEND_ENABLED=true
CHECKOUT_ENABLED=true
```

```sh
./deploy/lixafa check
./deploy/lixafa start
./deploy/lixafa status
```

Perubahan konfigurasi berlaku setelah `start` berhasil. Dalam mode terbatas, `/health` menampilkan `limited=true`. Cek dari IP peserta dan perangkat di luar daftar. Pastikan hanya peserta yang dapat bertransaksi. Callback penyedia tetap terbuka untuk verifikasi tanda tangan. Biarkan deposit ke pemasok dan opsi katalog otomatis mati kecuali dibutuhkan.

- Lakukan satu transaksi nominal kecil yang disetujui. Cocokkan harga, biaya, total di layar dan invoice. Verifikasi satu pembayaran TriPay, satu referensi pengiriman Digiflazz, satu pemotongan saldo pemasok, status akhir serta produk yang benar-benar diterima.
- Uji invoice kedaluwarsa, pembayaran wallet, pelanggan baru dan lama, promo yang kuotanya habis, serta status saat koneksi putus. Jangan simulasi gangguan dengan memutus sistem saat pembayaran riil sedang diproses. Gunakan pengujian otomatis untuk timeout dan callback ganda.
- Lanjutkan uji terbatas 20–50 transaksi sesuai rencana LIXAFA. Bandingkan laporan harian WIB dengan saldo penyedia dan mutasi wallet. Jika ada selisih, hentikan pesanan baru, telusuri ID transaksi, dan selesaikan kasus sebelum membuka akses.
- Setelah persetujuan rilis publik, kosongkan daftar IP, jalankan `check` dan `start` lagi. Cek beranda, checkout, `/robots.txt`, `/sitemap.xml` serta panel admin. Pantau `/health` dan periksa log bila mengembalikan 503.

## 4. Operasional dan gangguan

| Kondisi | Tindakan |
| --- | --- |
| Hasil invoice atau pengiriman belum pasti | Cari ID asli di TriPay dan Digiflazz. Tahan pengiriman ulang dan pengembalian dana sampai status terkonfirmasi. |
| Pembayaran diterima, produk gagal | Cocokkan mutasi penyedia dan status pengiriman. Catat ID kasus, nilai, waktu, hasil verifikasi dan bukti penyelesaian. Cek riwayat refund sebelum memberi penggantian. |
| Pembayaran setelah pembatalan | Periksa penanda `PAYMENT_RECEIVED_AFTER_CANCEL`. Tangani manual dan beri pelanggan kabar melalui saluran dukungan. |
| Selisih saldo atau pengiriman ganda | Set `CHECKOUT_ENABLED=false`, jalankan `./deploy/lixafa start` dan verifikasi hasil. Saat investigasi, pertahankan callback dan pengecekan status. Matikan pengiriman baru ke pemasok jika ada risiko duplikasi. |

Contoh jawaban untuk pelanggan yang sudah membayar, “Pembayaran untuk pesanan [ID] sedang kami cocokkan dengan pemasok. Mohon jangan membayar lagi. Kami akan memberi kabar paling lambat [waktu yang disepakati].” Jangan meminta OTP, kata sandi atau token akses.

Gunakan `docker compose --env-file .env.vps logs --tail=100 app proxy` untuk meninjau masalah. Hindari membagikan log mentah. Perintah `report` merangkum periode berjalan 24 jam. Gunakan laporan dashboard untuk batas tanggal kalender WIB.

## 5. Backup, pemulihan dan pembaruan

Jalankan `./deploy/lixafa backup` setiap hari serta sebelum pembaruan. Contoh jadwal cron pada server bila proyek berada di `/opt/lixafa` dan zona waktu server UTC berikut berjalan pukul 02.15 WIB.

```cron
15 19 * * * cd /opt/lixafa && ./deploy/lixafa backup && ./deploy/lixafa report
```

Pantau keberhasilan jadwal dan kapasitas disk. Backup lokal terus bertambah. Jalankan `./deploy/lixafa verify` untuk mengetes ulang pemulihan dan `./deploy/lixafa export` untuk menghasilkan `snapshots.tar` dari backup terverifikasi terakhir. Salin arsip secara terenkripsi ke lokasi terpisah. Kredensial disimpan terpisah dari arsip.

Untuk pemulihan, siapkan **VPS baru dengan database kosong**, jalankan langkah konfigurasi dan build, lalu gunakan arsip milik sendiri yang tepercaya. Lewati `initialize` dan `owner`. Biarkan checkout dan pengiriman ke supplier mati. Gunakan kembali rahasia akses pesanan yang lama bila harus mempertahankan akses tamu.

```sh
./deploy/lixafa recover /lokasi/aman/snapshots.tar
./deploy/lixafa check
./deploy/lixafa report
```

Bandingkan transaksi yang terjadi setelah waktu backup dengan data penyedia, pastikan media, akun dan saldo benar, lalu jalankan `start`. Untuk pembaruan rutin, catat commit yang sedang aktif, tutup checkout, buat backup, ambil versi baru, jalankan `build`, `check` dan `start`. Bila rilis gagal, kembali ke kode sebelumnya yang kompatibel dengan skema. Jangan hapus volume atau pulihkan database lama di atas transaksi baru.
