# Login pelanggan dengan Google

Fitur ini opsional. Tanpa konfigurasi, pelanggan tetap bisa mendaftar dan masuk memakai nomor HP. Skrip Google hanya dimuat ketika pelanggan membuka panel akun di alamat HTTPS yang sesuai.

## Aktivasi di VPS

1. Di Google Cloud, siapkan Google Auth Platform dan buat OAuth Client ID untuk **Web application**. Tambahkan alamat situs yang benar-benar dipakai ke **Authorized JavaScript origins**, misalnya `https://toko.example.com`. Jangan tambahkan path atau garis miring di akhir. Gunakan akun penguji bila aplikasi Google masih dalam mode pengujian.
2. Di direktori proyek, jalankan `./deploy/lixafa build` lalu `./deploy/lixafa migrate-google`. Perintah migrasi membuat cadangan dahulu lalu menambahkan tabel relasi. Database baru yang dibuat lewat initialize sudah mendapat tabel ini.
3. Isi `.env.store` dengan dua nilai di bawah. Ganti contoh dengan nilai asli. Tidak perlu client secret.

```dotenv
GOOGLE_CLIENT_ID=contoh.apps.googleusercontent.com
GOOGLE_LOGIN_ORIGIN=https://toko.example.com
```

4. Jalankan `docker compose --env-file .env.vps up -d --no-deps --wait app`. Buka Akun, pilih Google, lalu masukkan nomor HP untuk akun baru. Keluar dan masuk lagi untuk memastikan riwayat tetap milik akun yang sama.

Akun Google terikat ke ID Google yang stabil. Nomor HP diisi pelanggan dan belum diverifikasi dengan OTP. Bila email atau nomor sudah dipakai akun lain, gunakan metode masuk sebelumnya. Sistem tidak menggabungkan akun, saldo maupun riwayat secara otomatis.

Jika sesi Google kedaluwarsa, tutup dan buka kembali panel akun. Bila alamat tunnel berubah, perbarui kedua pengaturan origin di Google dan VPS. Sebelum menonaktifkan login Google, pastikan pelanggan yang mendaftar dengan Google punya cara masuk lain.

[Panduan Google Identity Services](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid)
