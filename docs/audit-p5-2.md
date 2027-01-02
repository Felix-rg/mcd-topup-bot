# LIXAFA · Audit fungsi pelanggan dan admin P5.2

Pengujian 2 Januari 2027 WIB, cabang `release/lixafa-readiness`, versi dasar `54cc65a`. Pemilik melaporkan sudah menjalankan langkah pembaruan VPS. Log migrasi, bukti backup, jumlah pesanan dan selisih saldo produksi belum diperiksa dari sesi ini.

## Pemeriksaan publik sebelum pemasangan perbaikan P5.2

- Toko dan `/health` merespons HTTP 200. Checkout umum dan akses terbatas sama-sama tertutup. Halaman promo dan kelima halaman informasi bisa dibuka.
- Pada domain toko, `/admin` merespons 404. Pada subdomain panel, pemeriksaan kesiapan merespons 204, halaman login 200 dan dashboard tanpa sesi 303.
- Konfigurasi Google aktif untuk alamat toko. Alur masuk memakai akun Google asli belum diuji.
- Katalog berubah dari 156 ke 186 SKU selama audit. Pembacaan terakhir memuat 179 produk game, 3 paket data, 3 pulsa dan 1 dompet digital. Seluruh SKU unik dan berharga positif. Point Blank kembali tampil dengan 13 nominal. Catat waktu sinkronisasi dan status sumber jika produk menghilang lagi.

## Temuan dan uji ulang

Uji browser menggunakan Chromium, aplikasi FastAPI lokal dan PostgreSQL 17 sementara. Login admin memakai akun owner uji dan kode autentikator lokal. Uji katalog menggunakan salinan respons produk publik. Pengiriman, pembayaran dan koneksi ke penyedia eksternal tidak dijalankan.

| Alur | Hasil |
| --- | --- |
| Akun pelanggan | Pendaftaran, login, empat tab akun, perubahan profil dan tampilan tingkat Bronze berjalan. Logout menghapus nomor WhatsApp, tujuan, profil dan akses struk yang dikenali sebagai pesanan member pada browser tersebut. Struk tamu tetap bisa dilacak. |
| Gangguan layanan dompet | Respons 503 sebelumnya menghapus sesi. Setelah perbaikan, tombol Coba lagi memuat akun tanpa login ulang. Respons 401 dan 403 mengakhiri sesi. Balasan lama yang datang setelah logout diabaikan. |
| Panel terpisah | Tautan Buka website sebelumnya kembali ke panel. Tautan toko, informasi dan konten sekarang memakai alamat publik dari konfigurasi aplikasi. Promo dengan URL toko dikenali sebagai tautan internal. |
| Admin | Ke-13 menu dibuka di lebar 390 dan 1366 piksel. Pembuatan draf promo, perubahan halaman informasi, pengecekan isi di toko uji dan logout berhasil. Koneksi chat waktu nyata dan pengiriman notifikasi eksternal belum diuji. |
| Katalog | Masing-masing dari 186 pilihan diuji di lebar 360, 390 dan 1366 piksel. Form sesuai mode tujuan dari katalog, tombol bayar tetap terkunci, tanpa galat JavaScript atau halaman melebar. Uji ini tidak memastikan ID pemain diterima pemasok. |

## Pemasangan dan pemeriksaan berikutnya

Gunakan [perintah pembaruan VPS](VPS_RELEASE.md) dengan checkout tetap dijeda. Rilis ini tidak menambah tabel baru. Periksa baris akhir `P5.1 lulus` beserta commit yang aktif dan ringkasan selisih dompet. Bila versi app berbeda, skrip mengganti kontainer setelah backup terverifikasi. Situs bisa terputus sebentar.

Setelah pembaruan, muat ulang halaman pelanggan dan panel. Pastikan Buka website menuju toko publik, perubahan profil tersimpan dan nomor tujuan bersih setelah keluar. Periksa daftar kasus pembayaran di panel serta bukti pemulihan terbaru. Jangan mengirim token, OTP, rahasia konfigurasi atau detail pelanggan ke chat.

P5.3 mencakup uji pembayaran terbatas. Sebelum transaksi nyata, tentukan persetujuan pemilik, SKU, tujuan dan batas biaya. Cocokkan satu tagihan, biaya kedua pihak, callback, satu pengiriman, penerimaan produk dan pencairan. Jangan membuka checkout publik selama pemeriksaan.
