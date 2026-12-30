# Akses admin LIXAFA

## Pindah dari alamat toko

1. Di DNS domain toko, buat satu catatan A bernama `panel` dengan IPv4 VPS yang sama dengan domain utama. Biarkan catatan domain utama, www dan email tetap seperti semula. Pastikan akses langsung lewat HTTPS ke VPS tersedia.
2. Siapkan aplikasi autentikator yang mendukung kode enam digit berbasis waktu. Simpan akses terminal VPS untuk pemulihan. Pilih waktu sepi karena layanan aplikasi dan proxy akan dimuat ulang.
3. Dari direktori proyek terbaru di VPS, jalankan `./deploy/lixafa secure-admin`. Perintah ini membangun kedua image, mencadangkan data dan menguji pemulihannya, menambahkan tabel, memeriksa skema, lalu memperbarui aplikasi. Sesi lama akan berakhir. Di produksi dan staging verifikasi dua langkah langsung wajib untuk semua admin.
4. Jalankan `./deploy/lixafa panel`. Skrip memeriksa DNS, memvalidasi Caddy, menunggu sertifikat, lalu mengganti alamat akses. Konfigurasi lama dikembalikan jika pemeriksaan panel atau toko gagal. Jika DNS belum siap, cukup ulangi perintah ini setelah DNS aktif. Selama belum pindah, login di `/admin` pada alamat toko tetap tersedia dengan 2FA.
5. Segera buka alamat panel yang dicetak terminal. Setiap admin memasangkan autentikator sendiri saat login pertama. Kata sandi yang benar diperlukan untuk memulai pemasangan. Pindai QR atau masukkan kunci manual di perangkat yang sama lalu ketik kode dari aplikasi. QR pemasangan berlaku lima menit. Jangan bagikan QR, kunci atau kode. Jika kode sudah dipakai, tunggu kode berikutnya.
6. Periksa di jendela privat. Domain toko harus mengembalikan 404 untuk `/admin` dan `/admin-dashboard`. Panel harus meminta login. Jangan mengganti domain pelanggan, URL callback pembayaran, atau origin Google pelanggan dengan alamat panel.

## Perangkat dan pemulihan

- Buka **Keamanan**. Owner dapat memeriksa login semua admin dan memutus sesi. Staf hanya dapat melihat dan memutus sesinya sendiri. Logout menutup sesi saat ini. Sesi berlaku paling lama delapan jam. Perubahan sandi, peran, izin, atau status akun menutup sesi akun tersebut.
- Pemberitahuan perangkat baru muncul di dashboard owner. Browser dikenali lewat cookie khusus. Menghapus cookie atau berganti browser bisa memunculkan pemberitahuan baru. Waktu, IP, dan nama perangkat adalah petunjuk. Jika tidak mengenali login, putuskan sesi, ganti kata sandi, lalu periksa riwayat aktivitas.
- Jika autentikator hilang, pengelola VPS dapat menjalankan `./deploy/lixafa recover-admin` lewat terminal interaktif. Pastikan identitas pemilik akun, konfirmasi nama pengguna dan tentukan sandi baru. Perintah ini mencabut seluruh sesi akun dan menghapus pemasangan sebelumnya. Masuk kembali segera untuk memasangkan autentikator baru.
- Jaga kerahasiaan cadangan dan `SECRET_KEY` VPS. Kunci ini diperlukan untuk membaca data autentikator terenkripsi. Pemulihan cadangan tidak mengaktifkan kembali sesi lama.
