# Menjalankan LIXAFA di VPS

Untuk update panel operasi, program member dan reseller, ikuti [migrasi dan jadwal backup](operasi-mitra.md).

Jalur ini memakai satu VPS Linux, Docker Compose, Caddy, FastAPI dengan satu worker, dan PostgreSQL 17. Mesin pengiriman berjalan di dalam proses aplikasi. Katalog, transaksi dan media tersimpan di volume Docker. Instalasi awal memakai database baru dan menutup pembayaran.

## P5.1 · Pembaruan VPS dan verifikasi P3–P4

Jeda checkout termasuk akses terbatas. Pastikan ada ruang untuk satu backup lengkap, database sementara dan, bila masih perlu migrasi, satu backup tambahan. Gunakan waktu sepi tanpa pengiriman aktif atau backup terjadwal. Instalasi lama perlu sudah memiliki panel, katalog otomatis, Finance, hadiah dan LIXAFA Care. Jalankan di cabang `release/lixafa-readiness` dengan perubahan lokal sudah disimpan.

```sh
cd /opt/lixafa &&
test "$(git branch --show-current)" = release/lixafa-readiness &&
git pull --ff-only origin release/lixafa-readiness &&
./deploy/lixafa p5 --update
```

Perintah ini membandingkan kode Python, dependensi yang tercantum, HTML, CSS dan JavaScript pada disk dengan kontainer aktif. Data unggahan dikecualikan. Tanpa opsi `--update`, perintah berhenti jika versi aplikasi berbeda. Jika versi cocok, kedua cara tetap menjalankan pemeriksaan database, migrasi bila diperlukan, dan backup.

- Jika kode sudah cocok, hanya image pemeliharaan `ops` yang dibangun. Dengan `--update` dan versi berbeda, proses juga membangun image app. Pengecekan internal `/health` harus menunjukkan checkout tertutup sebelum dan sesudah operasi.
- Akun owner aktif dan saldo dompet diperiksa lebih dahulu. Bila tabel P3–P4 belum lengkap, proses menguji pemulihan backup sebelum memasang tabel. Bila sudah lengkap, migrasi dilewati.
- Setelah pemeriksaan skema dan media, proses membuat backup baru dan memulihkannya ke database sementara, termasuk pengecekan tabel P3–P4. Backup sebelum migrasi operasi tidak memperbarui bukti backup terakhir di panel. Data produksi tidak ditimpa.
- Proses mengganti kontainer app hanya bila versinya berbeda dan seluruh pemeriksaan database berhasil. Situs bisa terputus sebentar. Jika versi baru gagal saat dijalankan atau diperiksa, proses mencoba mengaktifkan kembali image lama. Perubahan skema tetap dipertahankan. Periksa hasilnya sebelum melanjutkan.
- Catat nama backup, ringkasan pesanan, jumlah dompet, selisih, tinjauan pembayaran dan baris akhir `P5.1 lulus`. Jika ada selisih, jalankan `./deploy/lixafa report` dan cocokkan ledger sebelum mengubah saldo. Tinjau kasus pembayaran secara terpisah di panel. Jangan kirim berkas konfigurasi, token, kunci atau arsip backup ke chat.

Hasil ini hanya mencakup pemeriksaan internal. Verifikasi akses HTTPS dari luar, login panel serta integrasi penyedia secara terpisah. Checkout tetap tertutup sampai pemilik memutuskan untuk memulai uji transaksi terbatas.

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
2. Siapkan [katalog otomatis](#katalog-otomatis-digiflazz) atau masukkan produk manual dengan SKU persis seperti di Digiflazz. Cek modal, biaya merchant, stok, diskon, kuota, target pelanggan dan metode bayar. Tiga SKU contoh sengaja nonaktif. Untuk produk otomatis, LIXAFA menyimpan SKU toko dan SKU pengiriman secara terpisah.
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

## Katalog otomatis Digiflazz

### Persiapan satu kali

1. Instalasi baru sudah mendapat tabel otomatis saat `initialize`. Untuk VPS dengan skema dari rilis sebelumnya, tutup checkout pada aplikasi yang berjalan, buat backup dan ambil kode baru. Jalankan `./deploy/lixafa build`, lalu `./deploy/lixafa migrate-catalog`. Perintah migrasi membuat backup teruji sebelum menambah tabel. Perintah ini mengasumsikan skema katalog awal sudah terpasang.
2. Di akun buyer, pastikan produk yang ingin dibandingkan memiliki kode buyer yang bisa dibedakan. [Daftar harga Digiflazz](https://developer.digiflazz.com/api/buyer/daftar-harga/) berisi produk yang telah diatur di akun itu. LIXAFA mengambil seluruh daftar prabayar yang dikembalikan, tanpa filter kategori di sisi penyedia. Aplikasi tidak mengubah pengaturan seller di akun Digiflazz.
3. Isi `DIGIFLAZZ_USERNAME` dan `DIGIFLAZZ_API_KEY` di `.env.store`. Setel `DIGIFLAZZ_CATALOG_PRICE_LIST_ENABLED=true`. Saat pemeriksaan awal, biarkan checkout, pengiriman dan cek transaksi tertutup. Jalankan `./deploy/lixafa start`.
4. Login sebagai owner. Di **Catalog Provider → Katalog otomatis**, pilih **Ambil harga**. Buka **Atur kategori, harga dan pemasok**. Pilih kategori dan merek yang tersedia di toko, lalu simpan. Panel menghitung ulang daftar yang telah disimpan. Periksa tab Terpilih, Cadangan, Perlu dicek dan Disisihkan.
5. Pilih **Aktifkan otomatis** untuk menerbitkan hasil dan memulai jadwal. Buka toko untuk memeriksa nominal dan harga. Izin menerima pembayaran tetap diatur tersendiri. Perubahan aturan saat aktif langsung menghitung ulang produk. Gunakan **Jeda penjualan** untuk menyembunyikan produk otomatis dan menghentikan pembaruan. Pesanan berbayar yang belum dikirim akan menunggu. Rekonsiliasi pesanan yang sudah dikirim tetap memakai rute yang terkunci.

### Pemilihan penawaran

- Daftar awal mencakup Mobile Legends, Free Fire, PUBG Mobile, Valorant, serta pulsa Telkomsel, Indosat, XL, AXIS, Tri, Smartfren dan by.U. Kategori lain disimpan untuk pemeriksaan dan disisihkan dari etalase.
- Sistem mencocokkan kategori, merek, jenis, satuan dan nominal. SKU buyer ganda harus dibereskan di Digiflazz karena [permintaan top-up](https://developer.digiflazz.com/api/buyer/topup/) memakai SKU buyer. Bonus, region, syarat dan varian yang meragukan masuk antrean. **Jual terpisah** hanya untuk produk yang sudah dipastikan cocok. Keputusan melekat pada identitas penawaran. Kode manual, pemetaan yang sudah disetujui dan produk lama dengan nominal yang sama dilindungi.
- Status buyer dan seller harus aktif. Stok harus tersedia atau tanpa batas. Jadwal cut-off memakai WIB. Pemasok yang diblokir, atau mengalami sedikitnya tiga kegagalan tanpa sukses dalam 30 menit, disisihkan. Tingkat sukses dihitung dari hasil akhir order otomatis berbayar selama 30 hari. Batas awal 90% berlaku mulai 10 sampel.
- Prioritas pemilik didahulukan. Jika kosong, pilih modal termurah yang lolos. Saat harga sama, tingkat sukses dan waktu penyelesaian menjadi pembeda. Statistik berasal dari transaksi LIXAFA. Hasil seleksi dihitung ulang saat sinkronisasi, perubahan aturan dan batas waktu cut-off.
- Harga jual memakai tambahan terbesar antara 5% dari modal dan Rp1.500, dibulatkan ke atas ke kelipatan Rp100. Contoh modal Rp19.500 menjadi Rp21.000 sebelum promo dan biaya pembayaran. Sesuaikan per kategori. Kenaikan harga jual melebihi 10% dari harga terakhir perlu persetujuan. Bila ada pilihan lain yang memenuhi batas, sistem masih bisa menjual melalui pilihan itu.

### Gangguan dan pemeriksaan pesanan

Interval awal 15 menit. Pengambilan yang gagal atau respons kosong mempertahankan daftar terakhir. Masa berlaku adalah dua interval ditambah lima menit, sehingga pada pengaturan awal harga otomatis disembunyikan setelah 35 menit tanpa data baru. Penawaran yang hilang dari daftar baru tidak lagi dipilih. Periksa pesan terakhir dan waktu pembaruan di panel. **Muat ulang** membaca database tanpa menghubungi Digiflazz.

Setiap pesanan menyimpan batas modal saat checkout. Sebelum pengiriman, sistem mengecek ulang produk dan hanya dapat berpindah ke penawaran setara dengan modal yang tidak lebih tinggi. Jika tidak tersedia, pesanan menunggu dan alasannya muncul di detail transaksi. Pantau pesanan tersebut dan tindak lanjuti bila stok tidak kembali. Setelah pengiriman dimulai, SKU, tujuan, batas modal dan ID pesanan dipertahankan saat cek status. Bila respons belum pasti, periksa status pesanan yang sama. Hindari membuat pesanan pengganti.

Menu **Riwayat dan pemetaan manual** terpisah dari jalur otomatis. Gunakan menu tersebut hanya untuk pekerjaan pemetaan lama. Endpoint otomatis berada di `GET /admin/api/catalog/auto`, `POST /admin/api/catalog/auto/refresh` dan `POST /admin/api/catalog/auto/change`. Perubahan memerlukan role owner dan revisi terakhir. Catatan perubahan tersimpan di log audit.

## Mengganti akun dari dashboard

Jalankan satu worker aplikasi sesuai Compose bawaan. Akses **API & Pemasok** sebagai owner di alamat HTTPS yang sama dengan `APP_BASE_URL`. Alamat tunnel sementara yang berbeda akan ditolak. Sebelum mengganti akun, simpan kredensial lama di pengelola sandi. Formulir hanya menerima penggantian lengkap.

1. Jeda checkout melalui dashboard bila terbuka. Tunggu sampai pesanan terbuka selesai. Tripay juga memerlukan penyelesaian kode pembayaran isi saldo yang aktif.
2. Untuk Digiflazz, matikan penjualan dan sinkronisasi katalog, lalu tunggu pengambilan harga selesai.
3. Pilih layanan dan isi kredensial. Konfirmasi dengan password owner. Tes Tripay membaca metode pembayaran. Tes Digiflazz membaca saldo jika server mengizinkan. Tes DANA memeriksa format kunci saja. Verifikasi webhook secara terpisah.
4. Simpan akun dan cek status. Setelah mengganti Digiflazz, ambil harga baru dan periksa SKU, harga, serta pemetaan manual sebelum mengaktifkan kembali penjualan. Sesuaikan tarif pembayaran di Laporan setelah mengganti merchant.
5. Lanjutkan checkout hanya setelah verifikasi. Izin checkout, pengiriman, akses saldo, lingkungan dan tarif DANA tetap mengikuti konfigurasi server. Lepas akun menghentikan penggunaan di aplikasi dan menutupi nilai bawaan server. Untuk memulihkan akun, masukkan lagi datanya. Cabut kredensial yang tidak digunakan di penyedia.

### Cadangan akun

Volume Docker `connections` menyimpan akun terenkripsi, status lepas dan jeda. Aplikasi membaca volume ini saat startup. Backup baru menyertakan accounts.bin jika tersedia. Verifikasi memeriksa checksum dan dekripsi dengan SECRET_KEY asli. Arsip lama tanpa akun tetap diterima. Simpan ekspor di luar server, terpisah dari kunci. Untuk membuat salinan akun tambahan, gunakan perintah berikut.

```bash
umask 077
docker compose --env-file .env.vps cp app:/srv/connections/accounts.bin "/root/accounts-$(date +%Y%m%d-%H%M%S).bin"
```

Berkas baru muncul setelah perubahan pertama. Simpan `SECRET_KEY` asli dengan aman. Penggantian kunci tanpa migrasi membuat berkas lama tidak dapat dibaca. Jangan hapus volume atau kembali ke versi lama saat checkout aktif karena kredensial bawaan dapat dipakai kembali. Saat pemulihan, tutup checkout dan pengiriman di server, hentikan aplikasi dan pulihkan berkas ke volume dengan pemilik UID 10001 dan izin 0600. Periksa akun, katalog dan pesanan sebelum membuka kembali.

### Daftar profil pemilik

Di **API & Pemasok**, pilih **Tambah payment gateway** atau **Tambah pemasok**. Beri nama berbeda untuk setiap akun. Menambah profil tidak mengubah akun transaksi. Untuk konektor bawaan, simpan dahulu lalu pilih **Tes** atau **Pakai akun**. Satu konektor memakai satu akun pada satu waktu. Saat berganti, profil yang sebelumnya dipakai tetap tersimpan. Akun lama yang hanya diatur langsung melalui server atau formulir bawaan tidak otomatis disalin menjadi profil.

URL layanan lainnya hanya dihubungi melalui tes GET yang diizinkan secara eksplisit. Nama kolom dapat dilihat owner, jadi letakkan rahasia hanya di kolom nilai. Saat mengedit, nilai kosong mempertahankan nilai lama. Hapus baris untuk menghilangkan kolom khusus. Lepas akun sebelum menghapus profil yang sedang dipakai. Menghapus profil tidak mencabut kunci di penyedia.

### Visual API Builder

Masuk sebagai owner, buka API & Pemasok dan pilih profil dengan konektor lainnya. Untuk mencoba tanpa akun sungguhan, gunakan URL dasar `https://supplier.invalid`, buka Daftar produk, dan tekan Simulasikan. Contoh JSON diproses di browser. Beri tanda centang pada fungsi yang ingin disimpan bersama profil. Saat memuat ulang, editor menampilkan contoh bawaan lagi. Jalur hasil, metode, parameter, path dan referensi kredensial tetap tersimpan. Jangan tempel kunci atau data pelanggan ke contoh respons.

Untuk contoh `{"items":[{"kode":"P10","nama":"Pulsa","harga":9900}]}`, pilih `items.0.kode`, `items.0.nama` dan `items.0.harga`. Hasil menampilkan satu produk untuk memeriksa pemetaan. Tidak ada penulisan ke katalog, harga, saldo atau pesanan. Buat tagihan, kirim pesanan dan status hanya tersedia dalam simulasi. Tanda tangan khusus penyedia dan verifikasi webhook memerlukan konektor tersendiri.

Tes GET menggunakan konfigurasi terakhir yang disimpan. Secara default, tidak ada tujuan yang diizinkan. Untuk mengizinkan akses sungguhan, periksa dokumentasi dan kepemilikan endpoint baca eksternal. Masukkan URL HTTPS lengkap ke `LIXAFA_READ_URLS` di `.env.store`. Pisahkan beberapa URL dengan spasi dalam tanda kutip. Hanya gunakan alamat API publik tepercaya yang langsung mengembalikan JSON, tanpa pengalihan atau parameter. Jangan izinkan endpoint tulis, jaringan privat, proxy, atau layanan yang memantulkan kredensial. Simpan perubahan lalu jalankan `docker compose --env-file .env.vps up -d --no-deps --force-recreate --wait app`. Izin berlaku untuk seluruh profil di VPS. Tes mengirimkan kunci yang dipilih ke endpoint tersebut. Gunakan kunci khusus baca. Respons dibatasi 1 MB dan hanya nilai yang dipetakan ditampilkan.
