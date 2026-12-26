# Harga dan keuangan LIXAFA

Menu **Admin → Laporan** menampilkan ringkasan per bulan pesanan WIB. Pengguna memerlukan izin finance:view. Hanya owner dengan izin catalog:apply yang bisa mengubah aturan atau mencatat penerimaan. Sistem tidak mentransfer dana.

## Migrasi dari f3c92df

1. Pakai database uji hasil pemulihan backup terlebih dahulu. Bangun ulang image aplikasi dan ops lewat `./deploy/lixafa build`. Jangan menaruh kredensial di Git.
2. Tutup checkout dengan CHECKOUT_ENABLED=false dan pastikan container lama juga berhenti menerima pesanan. Selesaikan tagihan yang belum pasti. Jalankan `./deploy/lixafa migrate-catalog` untuk backup dan migrasi tambahan. Perintah ini juga memasang finance_policy, finance_quotes, finance_settlements, finance_prices dan finance_catalog_snapshot. Jangan jalankan initialize pada database lama.
3. Jalankan `./deploy/lixafa check`. Pastikan aplikasi dan ops memakai versi yang sama. Uji login, laporan kosong, ekspor, dan checkout dengan provider tiruan sebelum membuka transaksi. Untuk deployment dengan tunnel, pertahankan konfigurasi tunnel yang sudah ada.
4. Proteksi margin, harga otomatis, subsidi dan DANA awalnya mati. Isi biaya dan target yang benar, lalu cek usulan SKU. Aktifkan proteksi terlebih dulu. Harga otomatis berlaku hanya pada katalog Digiflazz terkelola saat sinkronisasi berikutnya. Produk dengan perubahan melebihi batas masuk tinjauan dan dapat menghilang dari etalase. Periksa perubahan harga sebelum membuka checkout.
5. Untuk mundur, matikan penerbitan otomatis dan periksa harga setelah sinkronisasi. Hentikan pembuatan QR baru dengan DANA_QRIS_ENABLED=false. Pertahankan akses kueri DANA sampai seluruh tagihan selesai. Jangan kembali ke versi tanpa DANA saat masih ada pesanan DANA terbuka. Tabel tambahan dapat dipertahankan saat kembali ke image lama.

## Uji setelah migrasi

1. Masuk sebagai owner ke Laporan → Aturan harga dan biaya. Biarkan Smart Pricing, subsidi, dan proteksi checkout mati selama uji tampilan. Pilih tarif dan kategori. Klik Pratinjau sebelum simpan. Setiap perubahan isian memerlukan pratinjau baru. Tutup halaman tanpa menyimpan untuk membatalkan.
2. Pratinjau menghitung produk otomatis aktif dengan modal sekarang. Tabel menampilkan maksimal 50 contoh. Aturan pemasok, stok, dan harga aktual saat sinkronisasi bisa mengubah hasil. Produk di luar kategori Smart Pricing mengikuti aturan normal katalog.
3. Contoh uji memakai modal Rp9.850, alokasi operasional Rp150, cadangan Rp50, target Rp750 dan biaya 70 basis poin. Usulan Rp10.900 menyisakan Rp773 karena perkiraan biaya dibulatkan ke atas menjadi Rp77. Jika potongan aktual Rp76, sisanya Rp774. Cadangan tidak dikurangkan dua kali.
4. Setelah owner menyimpan, proteksi checkout mengikuti revisi terbaru. Harga Digiflazz baru menggunakan revisi dan biaya per pesanan saat pengambilan harga berhasil. Mengubah jadwal tidak mengubah harga. Mematikan publikasi produk baru tetap mengizinkan perubahan harga produk lama pada pengambilan berikutnya. Jeda penjualan menyembunyikan produk. Batas masa berlaku tetap berlaku.
5. Jangan mengaktifkan DANA sampai pengujian merchant selesai. Duitku hanya tersedia untuk simulasi. Pencairan rekening dan alokasi kas masih manual.

## Cara membaca laporan

- Satu revisi menyimpan seluruh pengaturan dan berlaku pada bulan penyimpanan. Revisi terakhir bulan itu menentukan biaya bulanan. Biaya tahunan dibagi 12 dengan pembulatan ke atas. Biaya sekali pakai berhenti bulan berikutnya. Riwayat volume memakai bulan WIB terakhir yang lengkap, lalu memakai estimasi admin bila kosong.
- Isi tarif dasar merchant di baris pertama Tripay. Untuk tarif khusus metode, tambahkan nama seperti Tripay:QRIS atau Tripay:BRIVA. Pilih satu tarif aktif untuk perencanaan harga. Tarif tambahan tidak mengaktifkan koneksi pembayaran. 70 basis poin berarti 0,7 persen. Sistem membulatkan biaya estimasi ke atas. Biaya pelanggan tidak termasuk penjualan. Periksa kanal yang biaya merchant-nya belum jelas. Potongan tagihan dan pencairan yang sudah cocok menggantikan estimasi.
- Harga rekomendasi memakai biaya tetap, modal, cadangan, target nominal atau persentase harga jual dan kelipatan pembulatan. Mode kompetitif memakai minimum, seimbang memakai target, fokus laba menambah 20 persen pada target nominal, manual memerlukan harga eksplisit. Aturan SKU mengalahkan kategori, lalu umum. Setiap aturan adalah konfigurasi tersendiri. Contoh kategori `{"Pulsa":{"minimum":300,"target":750,"step":100,"reserve":50}}`. Harga pasar adalah masukan manual. Kandidat harga memakai kontribusi per pesanan pada bulan terpilih dengan minimal 20 percobaan per harga. Tidak ada publikasi otomatis berdasarkan permintaan.
- Promo mengurangi penjualan sekali. Anggaran menghitung diskon pada pesanan baru berstatus UNPAID atau PAID di bulan berjalan dengan snapshot. Nilai 0 berarti tanpa batas. Opsi subsidi membutuhkan anggaran positif dan margin sebelum diskon yang layak. Cadangan adalah bantalan harga. Hanya biaya tetap aktual yang dikurangkan sekali dari kontribusi.
- Angka laporan adalah estimasi sebelum pajak berdasarkan bulan pembuatan order. Refund memperbarui bulan asal. Pengiriman sukses yang dikembalikan tetap memakai modal. Biaya yang dikembalikan penyedia dan pencairan gabungan perlu ditinjau manual. Data biaya historis yang hilang dapat menyebabkan laba terlalu tinggi. Omzet kedua laporan memakai harga bersih pesanan sukses yang dibayar. Biaya merchant dan modal pengiriman yang sudah sukses tetap mengurangi kontribusi saat refund. Laporan transaksi lama belum mengurangi biaya tetap dan rentang datanya bisa berbeda.
- Rekonsiliasi manual mencocokkan satu referensi bank unik per order. Kas bebas untuk alokasi diisi pemilik setelah memeriksa kewajiban, pajak, dana belum cair, dan modal kerja. Saldo pemasok hanya observasi terakhir bernilai positif. Buku ini tidak menyinkronkan mutasi bank atau menghitung saldo rekening aktual.

## DANA QRIS MPM

Tripay tetap wajib untuk kanal lama dan deposit wallet. Duitku hanya bisa dimasukkan sebagai simulasi tarif. Adapter DANA membandingkan biaya merchant pada metode QRIS untuk pesanan, bukan deposit. Jika tarif Tripay tidak tersedia atau sama, DANA mendapat prioritas saat aktif dalam batas nominal. Setelah permintaan tagihan dikirim, timeout menunggu pemeriksaan status pesanan yang sama. Jangan membuat invoice pengganti.

Gunakan variabel rahasia di environment container. DANA_ENVIRONMENT=sandbox hanya untuk development/test dengan DIGIFLAZZ_TRANSACTION_SEND_ENABLED=false. DANA_ENVIRONMENT=production hanya untuk APP_ENV=production. Isi DANA_PARTNER_ID, DANA_MERCHANT_ID, DANA_STORE_ID, DANA_CHANNEL_ID, DANA_PRIVATE_KEY (PEM), DANA_FEE_BPS, DANA_FEE_FLAT, DANA_MINIMUM dan DANA_MAXIMUM sesuai akun. DANA_QRIS_ENABLED=true mengaktifkan pembuatan setelah persyaratan tersebut terpenuhi. Gunakan basis poin merchant khusus akun, jangan menganggap MDR sama dengan seluruh biaya.

Uji Generate QRIS, nominal QR, pembayaran sukses, salah nominal, pembatalan, kedaluwarsa dan timeout melalui sandbox resmi sebelum aktivasi produksi. Implementasi memakai Query Payment dengan serviceCode 47. Hanya status final 00 dengan ID dan nominal IDR sesuai yang dapat memicu pengiriman. Status ambigu termasuk 02 dan 07 menunggu konfirmasi. Belum ada Finish Notify. Periksa persyaratan sertifikasi dan endpoint merchant sebelum aktivasi. Rotasi kunci atau perubahan lingkungan harus menunggu rekonsiliasi.

- [DANA QRIS Acquirer dan tautan Generate QRIS serta Query Payment](https://dashboard.dana.id/api-docs-v2/api/qris-acquirer/overview)
- [SDK Python resmi DANA](https://github.com/dana-id/dana-python)

## Uji lokal

Instal requirements.txt dalam lingkungan Python 3.12. Jalankan `python tests/finance_scenario.py` untuk skenario API dan QR tiruan dengan SQLite sementara. Skenario regresi katalog lama bisa dijalankan melalui `PYTHONPATH=tests python -c "from auto_catalog_scenario import run_isolated; import tempfile; d=tempfile.TemporaryDirectory(); run_isolated('sqlite+aiosqlite:///'+d.name+'/auto_test.sqlite')"`. Ulangi dengan PostgreSQL pada staging sebelum rilis.
