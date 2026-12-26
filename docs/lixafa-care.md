# LIXAFA Care

## Memasang pada VPS yang sudah berjalan

Jalankan dari direktori proyek setelah memperbarui branch rilis. Pastikan database aktif dan ruang disk cukup untuk backup serta uji pemulihan.

```sh
./deploy/lixafa build &&
./deploy/lixafa migrate-care &&
docker compose --env-file .env.vps up -d --no-deps --wait app &&
./deploy/lixafa check
```

Perintah migrasi membuat backup dan menguji pemulihannya sebelum menambah tabel Care. Jika gagal, hentikan pembaruan dan periksa pesan operasi. Migrasi bisa diulang. Tiket lama diimpor berdasarkan ID, sedangkan ID pesanan dari tiket lama hanya menjadi catatan internal karena belum ada bukti kepemilikan. Hanya akun yang terhubung ke tiket lama yang bisa membuka riwayatnya. Tamu lama perlu memulai chat baru. Formulir lama diganti di etalase. API tiket lama tetap tersedia untuk kompatibilitas dan tidak ikut sinkronisasi chat dua arah.

## Mengelola layanan

- Owner membuka **LIXAFA Care** dari dashboard. Di **Akun Admin**, beri izin **Menangani percakapan LIXAFA Care** ke staf pilihan. Izin melihat detail transaksi penuh diatur terpisah.
- Pilih **Toko asli** atau **Mode uji**. Pilihan ini hanya memindahkan kotak masuk dan pengaturan yang dilihat. Mode transaksi toko tidak ikut berubah.
- Di **Atur bot**, owner dapat mengubah nama, sambutan, jam layanan WIB, pesan di luar jam kerja, balasan cepat dan aturan kata kunci. Jam awal 08.00–21.00 WIB. Jam buka dan tutup yang sama berarti 24 jam. Urutan aturan menentukan jawaban jika ada beberapa kecocokan.
- Bot membaca status pesanan setelah pelanggan membuktikan akses. Bot tidak mengubah transaksi, mengirim produk atau mengembalikan dana. Pertanyaan yang tidak cocok dan permintaan bantuan admin masuk antrean.
- Pilih **Menunggu admin**, buka chat dan klik **Ambil alih**. Bot berhenti menjawab. Centang **Internal** untuk menulis catatan yang hanya terbaca staf. Buka **Detail** untuk mengatur prioritas atau mengalihkan ke staf lain. Gunakan **Selesai** setelah masalah teratasi. Pelanggan bisa memberi nilai atau membuka kembali chat.
- Statistik menghitung rata-rata waktu dari awal percakapan hingga balasan pertama staf. Daftar memuat maksimal 500 chat dengan antrean dan percakapan yang ditangani di bagian atas. Pencarian bekerja pada daftar yang dimuat.

## Uji sebelum rilis

1. Saat mode uji toko aktif, buka /uji dari browser pelanggan. Pilih **Bantuan**, coba topik dan cek pesanan uji dari sesi yang sama.
2. Klik **Hubungi admin**. Buka kotak masuk **Mode uji** di browser admin. Pastikan chat itu tidak muncul di **Toko asli**.
3. Ambil alih dan kirim satu catatan internal serta satu balasan. Periksa bahwa pelanggan hanya menerima balasan. Selesaikan chat dan beri rating dari sisi pelanggan.

Data percakapan dan gambar berada di database termasuk antrean uji. Riwayat tamu bergantung pada penyimpanan browser, khusus mode uji pada sesi tab. Gunakan data fiktif untuk pengujian. Hindari PIN, OTP dan data kartu. Gambar JPG, PNG atau WebP dibatasi 1 MB per unggahan, 8 gambar per chat dan 150 gambar per mode dalam 24 jam. Pantau ukuran database serta backup. Belum ada penghapusan riwayat otomatis.

WebSocket hanya mengirim sinyal pembaruan. Isi pesan diambil melalui API dengan pemeriksaan akses. Jika koneksi WebSocket terputus, panel aktif tetap memeriksa pembaruan berkala. Notifikasi suara opsional berjalan saat dashboard terbuka.
