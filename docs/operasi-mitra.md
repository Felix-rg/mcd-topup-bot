# LIXAFA • Panduan operasi dan mitra

Untuk perubahan P3 dan P4, lihat [rekap pengembangan dan panduan uji](lanjutan-p3-p4.md).

## Memperbarui VPS

Untuk instalasi yang sudah memakai panel admin, katalog otomatis, Finance, hadiah dan LIXAFA Care. Catat commit aktif dan jeda checkout dari panel jika masih terbuka. Cek ruang disk dan pastikan tidak ada operasi pencadangan yang sedang berjalan. Simpan salinan rahasia server di tempat aman. Bila memerlukan notifikasi, isi pengaturan Telegram di bawah sebelum membuat ulang aplikasi.

```sh
cd /opt/lixafa &&
git pull --ff-only origin release/lixafa-readiness &&
./deploy/lixafa build &&
./deploy/lixafa migrate-operations &&
docker compose --env-file .env.vps up -d --force-recreate --no-deps --wait app &&
./deploy/lixafa check
```

Migrasi membuat backup dan menguji pemulihannya dahulu, memasang tabel yang belum ada, lalu memeriksa skema. Rangkaian berhenti saat salah satu tahap gagal. Checkout mengikuti konfigurasi sebelumnya. Buka kembali hanya sesudah pemeriksaan lulus dan status transaksi lama sudah sesuai. Jangan paksa mengganti container jika migrasi gagal. Untuk instalasi baru gunakan [panduan VPS](VPS_RELEASE.md).

Sesudah berhasil, buka Transaksi → Kondisi toko dan Promo → Loyalitas & reseller sebagai owner. Cek halaman game dari katalog dan buka Akun saya → Dompet menggunakan akun pelanggan biasa. Mode uji memisahkan transaksi dari program member asli.

## Pemantauan dan pesanan bermasalah

- Panel merangkum koneksi database, mesin transaksi, kanal TriPay yang terbaca, saldo Digiflazz tersedia, katalog, disk aplikasi, bukti backup dan status Telegram. Pemeriksaan kanal hanya membaca ketersediaan. Uji pembayaran tetap perlu dilakukan secara terpisah.
- Panel menampilkan hingga 50 pesanan prioritas. Periksa pembayaran setelah pembatalan dan pesanan lunas yang gagal terlebih dahulu. Buka Detail atau Chat pesanan jika ada percakapan terhubung. Antrean Care membuka percakapan toko asli yang menunggu admin.
- Cek status mengikuti penguncian dan jeda pemeriksaan yang sama dengan mesin otomatis. Jeda permintaan manual dua menit per pesanan. Bila hasil pengiriman belum diketahui, tunggu konfirmasi pemasok. Jangan membuat order baru sebagai pengganti.
- Coba lagi hanya tersedia untuk pesanan lunas yang gagal sebelum dikirim. Pastikan penyebabnya sudah diatasi. Pengembalian Wallet mengubah status dan mengkredit akun dalam satu transaksi. Klik berulang tidak menggandakan kredit.
- Untuk pembayaran eksternal, cocokkan tagihan, pastikan pengiriman sudah jelas dan kembalikan dana melalui penyedia. Sesudah berhasil, catat referensi pengembalian di panel. Pengembalian yang dicatat di LIXAFA tidak mengirim uang lewat gateway. Produk sukses yang sudah terkirim bisa tetap menimbulkan biaya.

### Notifikasi owner opsional

Isi dua variabel di `.env.store` dengan token bot khusus dan ID numerik chat pribadi owner. Gunakan chat yang sudah memulai percakapan dengan bot. Biarkan kosong untuk menonaktifkan. Jangan simpan token di repositori atau bagikan tangkapan layar konfigurasi.

```dotenv
LIXAFA_ALERT_TOKEN=
LIXAFA_ALERT_CHAT=
```

Saat keduanya terisi dengan format valid, aplikasi memeriksa sekitar sekali semenit dan mengirim peringatan ke chat tersebut. Peringatan dapat memuat saldo tersedia, hingga lima ID pesanan, jumlah antrean dan alamat panel. Perubahan peringatan diberi jeda 10 menit, pengulangan yang sama satu jam. Jika proses aplikasi atau VPS mati total, diperlukan pemantau terpisah dari luar VPS.

Mulai 00.10 WIB, bot merangkum hari sebelumnya berdasarkan waktu pembuatan pesanan dan status saat dihitung. Perubahan setelah laporan terkirim tidak memperbarui pesan lama. Omzet dan margin hanya menghitung pesanan sukses yang masih lunas. Omzet sudah memperhitungkan diskon. Estimasi margin mengurangi modal dan biaya merchant berdasarkan settlement, data invoice, atau estimasi saat checkout. Gunakan Finance untuk mencocokkan penerimaan, biaya atas pesanan gagal, refund dan pengeluaran usaha.

### Backup harian

Pilih satu penjadwal. Jika belum memakai cron atau timer lain, jalankan perintah berikut sebagai root pada VPS Debian dengan systemd dan proyek di `/opt/lixafa`.

```sh
./deploy/lixafa schedule-backup
systemctl list-timers lixafa-backup.timer
journalctl -u lixafa-backup.service -n 30
```

Jadwal pukul 02.15 WIB dengan uji pemulihan ke database sementara. Timer mengejar jadwal yang terlewat setelah reboot. Panel menandai bukti yang gagal, hilang atau berumur 30 jam ke atas. Backup lokal terus bertambah. Pantau ruang disk, ekspor berkala ke tempat terpisah dan terenkripsi, lalu periksa hasilnya sebelum mengatur retensi. Lihat prosedur [backup dan pemulihan](VPS_RELEASE.md). Untuk menghentikan jadwal, jalankan `systemctl disable --now lixafa-backup.timer`.

## Program voucher

Di Promo → Loyalitas & reseller pilih **Buat program voucher**. Contoh program dengan lima transaksi sukses minimal Rp10.000 per transaksi memberi satu voucher Rp2.000 untuk pembelian berikutnya minimal Rp20.000. Dengan kuota 50 voucher, batas subsidi program itu Rp100.000. Owner memasukkan anggaran minimal sebesar total tersebut dan mengonfirmasi dengan kata sandi. Periksa margin produk dahulu.

- Pilih semua member atau reseller aktif. Pesanan harus dibuat setelah program dimulai, pada akun terkait, lunas, sukses, tanpa diskon dan tanpa refund saat klaim. Untuk reseller, penghitungan juga mengikuti waktu aktivasi terakhir.
- Satu transaksi bisa menambah progres beberapa program yang berjalan bersamaan. Anggaran berlaku per program. Klaim satu kali per akun per program selama kuota masih ada. Voucher pribadi dipakai sekali melalui kode di checkout.
- Menghentikan program menutup klaim baru. Voucher yang sudah diklaim tetap berlaku hingga batas waktu program. Refund setelah klaim tidak menarik kembali hadiah yang terbit.
- Untuk hadiah cetak atau saldo acara, gunakan menu kode hadiah terpisah. Program loyalitas menerbitkan potongan belanja saja.

## Reseller

Member mengajukan nama toko lewat **Akun saya → Dompet → Hadiah member & reseller**. Owner memeriksa akun dan menyetujui di panel Promo. Setelah aktif, mitra membeli melalui checkout biasa dan mencatat harga jual untuk setiap pesanan sukses miliknya. Menyimpan ulang mengganti harga di catatan yang sama. Margin kotor mitra dihitung dari harga jual dikurangi total yang dibayar ke LIXAFA.

Penonaktifan membatasi akses ke catatan dan program khusus mitra. Setelah aktivasi ulang, tampilan menghitung pesanan sejak aktivasi terakhir. Harga jual mitra tidak mengubah harga katalog, saldo atau laporan penerimaan toko. Manfaat khusus diberikan lewat kampanye voucher. Belum ada API jual ulang, komisi otomatis atau pencairan dana.

## Halaman game

Buka game di katalog dan salin alamat **Tautan halaman game**. Halaman memakai nama, harga mulai dan nominal dari katalog terbit. Game yang sudah ditarik akan mengembalikan 404. Sitemap mencantumkan halaman game saat toko produksi terbuka untuk umum. Tampilan katalog meminta `/api/products?compact=true` agar daftar produk tidak dikirim dua kali. Klien lama masih dapat menggunakan respons standar.
