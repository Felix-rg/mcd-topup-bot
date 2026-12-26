# Uji pembayaran LIXAFA

Masuk sebagai owner dan buka **API & Pemasok → Uji pembayaran · Sandbox**. Checkout toko boleh tetap ditutup. Jangan masukkan kunci produksi. Gunakan data fiktif dan simulator resmi penyedia. Jangan membayar QR dengan aplikasi uang asli.

Alamat HTTPS dashboard harus sama dengan APP_BASE_URL. Di Docker Compose, isi LIXAFA_HOST di .env.vps dengan nama host yang dikuasai tanpa https atau garis miring. Jalankan ulang layanan app setelah mengganti host. Jika alamat tunnel berubah, perbarui host dan buat ulang tagihan uji. Jangan gunakan wildcard untuk origin.

## Alur uji

1. Pilih Tripay atau DANA QRIS. Masukkan kredensial sandbox. Isi password owner setiap kali melakukan tindakan.
2. Klik **Tes data** lalu **Simpan akun uji**. Tripay membaca daftar metode aktif. DANA memeriksa format kunci RSA. Koneksi DANA dan tanda tangan transaksi baru diuji saat membuat tagihan.
3. Pilih metode, masukkan nominal yang didukung penyedia antara Rp1.000 dan Rp1.000.000 lalu klik **Buat tagihan uji**. LIXAFA hanya memantau tagihan terakhir per penyedia. Mengganti atau melepas akun menghentikan pemantauan sebelumnya tanpa membatalkan tagihan di penyedia.
4. Simulasikan pembayaran di sandbox penyedia. Klik **Cek status**. Untuk Tripay, callback khusus memakai jalur /sandbox/tripay/callback pada host dashboard. Status dari pengecekan langsung dan tanda terima callback ditampilkan terpisah. DANA memakai pengecekan status. QR hanya tampil pada respons pembuatan tagihan.
5. Bila koneksi putus, cek panel penyedia sebelum mengulang. Hasil uji tidak membuat order toko, menambah saldo, masuk laporan penjualan atau mengirim produk.

## Gateway tambahan

Pilih **Tambah payment gateway**, konektor custom, lalu **Khusus sandbox**. Gunakan profil terpisah untuk setiap lingkungan. URL dasar dan mode dikunci setelah disimpan. Mengedit profil menghapus hasil uji terakhir.

Aktifkan **Buat tagihan** dan **Status pesanan**. Petakan nomor pesanan lokal pada keduanya serta nominal pada pembuatan. Petakan referensi dan URL respons tagihan serta status respons pengecekan. URL dari gateway custom tidak dibuka oleh dashboard. Simulasi contoh di builder berjalan lokal.

Untuk panggilan keluar, administrator VPS perlu memeriksa dokumentasi resmi penyedia dan mengizinkan setiap URL HTTPS lengkap di .env.store. Contoh fiktif berikut memakai spasi sebagai pemisah.

    LIXAFA_SANDBOX_URLS="https://sandbox.example.org/v1/invoices https://sandbox.example.org/v1/status"

Terapkan konfigurasi dengan docker compose --env-file .env.vps up -d --no-deps --wait app. Host harus mengandung label sandbox, test, dev, staging atau uat. Hindari URL produksi dan jangan taruh token dalam URL. Pilih profil tersimpan di panel uji.

Didukung POST JSON untuk tagihan, GET atau POST JSON untuk status, Bearer, X-API-Key dan header tambahan builder. Status dikenali dalam huruf kapital PAID, SUCCESS, FAILED, EXPIRED, UNPAID atau PENDING. Gateway dengan tanda tangan khusus, OAuth dinamis, callback wajib atau pengecekan memakai referensi eksternal memerlukan konektor tersendiri. Hasil uji tidak mengaktifkan gateway pada checkout.

## Mode uji etalase

Buka **API & Pemasok → Mode uji etalase** lewat domain HTTPS resmi. Masukkan password owner, aktifkan mode, lalu pilih **Lihat tampilan pelanggan**. Pengunjung beranda juga diarahkan ke /uji. Checkout asli dijeda. Pesanan yang sudah dibuat sebelumnya tetap diproses.

- Pengunjung bisa mencoba produk etalase, memilih metode simulasi, menggunakan promo COBA (10%) dan memilih hasil pembayaran. Biaya lokal contoh Rp500. Gunakan data fiktif. Jika katalog kosong, simulasi menyediakan contoh produk. Stok, verifikasi nama dan tagihan pascabayar disimulasikan.
- Browser yang menyalakan mode juga mendapat akses sandbox penyedia selama satu jam. Simpan akun sandbox lebih dulu. Pilih kelompok **Sandbox penyedia · owner** dan gunakan simulator penyedia. Untuk profil custom, metode mengikuti tagihan sandbox terakhir atau QRIS saat belum ada tagihan. Hanya satu tagihan sandbox terakhir per gateway yang dipantau. Tarif akhir mengikuti hasil sandbox.
- ID uji hanya bisa ditelusuri di etalase uji. Simulasi tidak membuat pesanan toko, tidak mengirim WhatsApp, tidak memotong saldo dan tidak memesan produk asli. Login, deposit dan akun pelanggan tidak digunakan. Data simulasi bersifat sementara, maksimal 500 pesanan. Restart aplikasi atau pembaruan sesi owner menghapus riwayat uji etalase.
- **Matikan mode uji** mengembalikan etalase biasa. Muat ulang beranda. Untuk berjualan, periksa kesiapan server lalu buka kembali checkout secara terpisah.
