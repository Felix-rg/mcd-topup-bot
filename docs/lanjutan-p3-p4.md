# LIXAFA · Rekap pengembangan dan panduan uji P3–P4

Catatan 2 Januari 2027 WIB untuk cabang `release/lixafa-readiness`. Versi dasar sebelum perubahan ini adalah `8992e57`. Catat commit yang benar-benar aktif di VPS secara terpisah. Commit di GitHub tidak membuktikan aplikasi di VPS sudah diperbarui.

## Keputusan yang tetap berlaku

LIXAFA memakai FastAPI, PostgreSQL, Docker Compose dan Caddy di VPS. Satu operator perlu bisa menemukan pesanan bermasalah, memeriksa pembayaran, mengatur katalog dan menjalankan promosi dari panel. Akun owner memakai panel tersendiri dan verifikasi dua langkah. Jangan membuka kembali jalur admin lama.

TriPay sudah diterima menurut pemilik dan impor biaya kanal sudah berfungsi. Tugas pembayaran berikutnya adalah mencocokkan invoice, callback, biaya merchant dan pencairan. DANA tetap jalur uji terpisah. Jangan mengganti konfigurasi gateway, membuka checkout publik atau mengirim pesanan nyata sebagai bagian dari migrasi ini.

| Tahap | Dasar yang diteruskan |
| --- | --- |
| P0 | Katalog Digiflazz, validasi tujuan dan tinjauan manual untuk format meragukan. Commit `241edad` mencakup pemetaan format berdasarkan penawaran. Voucher AOV yang masuk langsung ke akun memakai ID pemain. Kode redeem terpisah. |
| P0 operasional | Antrean prioritas, pemeriksaan status per pesanan, perlindungan pengembalian saldo, saldo pemasok, pengingat Telegram opsional dan uji pemulihan backup. |
| P1 | Halaman per game, katalog ringkas, SEO dan voucher loyalitas. |
| P2 | Pengajuan dan persetujuan reseller, program mitra, catatan harga jual, omzet dan margin. Tidak ada API jual ulang atau pencairan komisi. |
| P3 | Pemeriksaan pembayaran dan pengiriman, respons atas pembayaran terlambat, validasi tujuan, tes bersamaan, tampilan status, pengujian migrasi dan pemulihan lokal. |
| P4 | Tingkat member, harga menurut volume, referral, flash sale, tujuan favorit dan laporan retensi. |

Fitur lain yang tetap digunakan meliputi pengaturan situs, CMS informasi, LIXAFA Care, login pelanggan dan Google sesuai konfigurasi, Finance, katalog otomatis dan mode uji. Lihat [panduan operasi](operasi-mitra.md) dan [panduan VPS](VPS_RELEASE.md) untuk prasyarat server.

## P3 · Yang perlu diperiksa operator

- **Selisih tagihan.** Callback bertanda tangan dan pemeriksaan status berkala memakai satu jalur pembaruan. Total harus cocok dengan pesanan. Jika rincian tersedia, biaya pelanggan, biaya merchant, total biaya dan penerimaan bersih harus konsisten. Selisih nominal atau biaya menahan pengiriman dan muncul di Transaksi → Kondisi toko. Saat pembayaran diperiksa, pelanggan tidak diarahkan membayar lagi. Cocokkan referensi asli di TriPay dan gunakan Cek status bila tersedia.
- **Pembayaran terlambat.** Jika tagihan sudah batal, gagal atau kedaluwarsa lalu muncul pembayaran sah, status pengiriman tetap gagal. Periksa bukti pembayaran dan pengembalian sebelum mencatat refund. Pencatatan refund eksternal di panel tidak memindahkan uang.
- **Pencegahan duplikasi.** Perubahan status pembayaran, reservasi promo dan antrean pemberitahuan dilakukan dalam satu transaksi database. Notifikasi berulang tidak memulai pengiriman kedua. Kuota pesanan yang masih menunggu kepastian pembayaran ditahan meski batas lokal terlewati. Pantau pesanan lama agar kuota tidak tertahan tanpa tindak lanjut.
- **Validasi tujuan.** Gunakan format yang sudah dikonfirmasi per SKU. Kolom UID dan server harus cocok dengan tujuan gabungan termasuk pemisah bila diperlukan. Format tidak dikenal ditahan. Pemeriksaan format tidak membuktikan kepemilikan akun atau kebenaran nickname.
- **Contoh hitung.** Harga setelah diskon Rp10.000, biaya pelanggan Rp500 dan biaya merchant Rp200 menghasilkan tagihan Rp10.500 serta penerimaan Rp9.800. Masukkan Rp9.800 dan biaya Rp200 saat mencocokkan dana masuk. Biaya pelanggan tidak dipotong lagi dari pendapatan toko. Lihat [panduan API TriPay](https://tripay.co.id/developer).

## P4 · Pengaturan awal

Tidak ada program berbayar yang diaktifkan saat migrasi. Buka Promo → Program member, reseller & flash sale untuk membuat program. Owner perlu memeriksa SKU, anggaran dan masa berlaku serta mengonfirmasi dengan kata sandi.

| Fitur | Cara kerja |
| --- | --- |
| Tingkat member | Perhitungan awal memakai transaksi positif yang lunas, sukses dan tanpa refund selama 30 hari terakhir. Bronze mulai 0, Silver 5, Gold 15, Platinum 30. Ambang itu merupakan nilai awal dalam kode. Owner memilih tingkat minimal saat membuat harga khusus. |
| Volume reseller | Hanya mitra aktif. Hitung penjualan selama 30 hari terakhir sejak aktivasi terakhir. Owner menentukan jumlah transaksi minimum dan potongan tetap per SKU prabayar. |
| Referral | Buat program voucher dengan peserta Undang teman. Pengundang harus pernah menyelesaikan pembelian. Teman memasukkan kode sebelum pesanan pertama. Satu teman dihitung sekali per program setelah berhasil berbelanja tanpa diskon sesuai minimum. Pengundang mengklaim satu voucher pribadi per program selama kuota tersedia. Refund setelah klaim tidak menarik kembali voucher. |
| Flash sale | Potongan tetap mulai saat disimpan dengan durasi maksimal 1.440 menit. Kuota dikali potongan harus tercakup anggaran. Harga khusus tidak ditumpuk dengan kode voucher. Pembayaran tetap melalui validasi Finance. Penjualan di bawah batas laba memerlukan subsidi dan batas bulanan. |
| Favorit | Buka Akun saya → Dompet → Member, tujuan favorit & reseller. Tersedia hingga 20 tujuan tersemat dan terbaru dari pesanan sukses yang menyimpan format sejak migrasi. Isi lagi memilih SKU dan mengisi ID serta server. Pelanggan tetap memeriksa harga dan mengonfirmasi pesanan. Sistem tidak menebak batas ID dari riwayat lama. |
| Analitik | Transaksi → Margin & retensi membandingkan 30 tanggal kalender WIB termasuk hari ini dengan 30 hari sebelumnya. Retensi adalah persentase member pembeli periode sebelumnya yang kembali membeli. Tanpa pembanding, persentase dikosongkan. Margin pesanan sukses memakai harga sesudah diskon dikurangi modal dan biaya merchant, sebelum operasional. Gunakan Finance untuk pencairan, refund dan laba bersih. |

## Memperbarui instalasi lama

Jeda checkout, pastikan tidak ada pencadangan lain, catat commit aktif dan cek perubahan lokal. Langkah berikut berlaku untuk VPS yang sudah memasang katalog, Finance, hadiah, panel dan Care. Jangan menjalankan `initialize` pada data lama.

```sh
cd /opt/lixafa &&
git status --short --branch &&
git rev-parse --short HEAD
```

Jika ada perubahan lokal, periksa dan simpan lebih dulu. Sesudah siap, jalankan rangkaian ini.

```sh
git pull --ff-only origin release/lixafa-readiness &&
./deploy/lixafa build &&
./deploy/lixafa migrate-operations &&
docker compose --env-file .env.vps up -d --force-recreate --no-deps --wait app &&
./deploy/lixafa check &&
./deploy/lixafa status
```

Migrasi menjalankan backup dan uji pemulihan sebelum memasang tabel. Periksa hasilnya. Jangan memaksa melanjutkan bila salah satu perintah gagal. Tabel baru menyimpan kasus selisih pembayaran, aturan harga khusus, kode undangan, hubungan referral serta posisi pemisah ID dan server. Perubahan ini tidak memerlukan penghapusan transaksi lama.

## Batas verifikasi

Uji otomatis memakai database sementara dan respons penyedia simulasi. Sebelum membuka layanan, periksa kembali kesehatan aplikasi, status checkout, login panel, jumlah transaksi, saldo wallet, ketersediaan pemasok, katalog dan bukti pemulihan pada VPS sebenarnya. Perbarui harga Digiflazz dan tinjau Tujuan game yang belum pasti. Periksa pengiriman Telegram dan jadwal backup bila diaktifkan.

Jika pemilik menyetujui uji berbayar, lakukan satu pembelian terbatas terlebih dahulu. Cocokkan total, referensi invoice, callback, satu pengiriman, potongan saldo, produk masuk dan pencairan. Bila ada selisih, jaga checkout tetap dijeda, lanjutkan rekonsiliasi dan simpan bukti kasus. Setelah uji awal berhasil dan disetujui, lanjutkan rencana uji terbatas 20–50 transaksi sebelum keputusan rilis publik.
