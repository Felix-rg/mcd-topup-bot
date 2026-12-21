"""Published store information, independent of campaigns and landing pages."""
from app.database import db_query

PAGES = {
    "tentang": ("Tentang LIXAFA", """LIXAFA membantu kamu membeli pulsa dan melakukan top up game secara online di Indonesia. Pilihan produk, nominal, harga dalam rupiah dan metode pembayaran mengikuti ketersediaan saat kamu memesan.

## Cara kerja pesanan
Pilih produk, isi nomor atau ID tujuan, lalu periksa rincian dan total biaya. Setelah pembayaran terkonfirmasi, pesanan diteruskan ke pemasok. Simpan nomor pesanan agar kamu bisa memeriksa statusnya.

## Siapa yang memproses pesanan?
LIXAFA mengelola pesanan dan bantuan pelanggan. Mitra pembayaran memverifikasi pembayaran dan pemasok menyalurkan produk ke tujuan. Nama dan merek game adalah milik pemiliknya masing-masing.

## Keamanan akun
Jangan bagikan kata sandi, PIN, kode OTP atau tautan akses pesanan. LIXAFA tidak memerlukan kata sandi game untuk mengirim top up."""),
    "syarat-ketentuan": ("Syarat & Ketentuan", """Ketentuan ini berlaku untuk pembelian produk digital melalui LIXAFA. Baca juga Kebijakan Privasi serta Pengaduan & Pengembalian Dana sebelum bertransaksi.

## Sebelum memesan
Gunakan data yang benar dan metode pembayaran yang berhak kamu gunakan. Patuhi batas usia serta ketentuan penerbit game dan penyedia pembayaran. Jika belum cakap membuat perjanjian, minta orang tua atau wali melakukan transaksi. Jangan kirim data pribadi anak tanpa persetujuan orang tua atau wali.

## Harga dan pembayaran
Periksa produk, nominal, wilayah, server, ID tujuan, potongan, biaya dan jumlah akhir sebelum membayar. Jika tidak sesuai, kembali untuk memperbaiki atau batalkan sebelum pembayaran. Gunakan instruksi pada tagihan dan perhatikan masa berlakunya. Simpan bukti pembayaran dan salinan ketentuan saat membeli.

## Pemenuhan dan promo
Proses pengiriman dimulai setelah pembayaran terkonfirmasi. Waktu penyelesaian bergantung pada jenis produk dan kondisi mitra. Status tertunda belum berarti gagal. Promo mengikuti periode, kuota, produk, kelompok pelanggan dan cara bayar yang tertera. Pastikan potongan sudah muncul pada total akhir.

## Penggunaan yang dilarang
Dilarang memakai akun atau dana tanpa izin, memalsukan pembayaran, memanipulasi promo atau mengganggu layanan. Transaksi yang diduga bermasalah dapat diperiksa sebelum diproses. Kamu dapat meminta penjelasan melalui layanan pengaduan.

## Hak konsumen dan sengketa
Perubahan ketentuan berlaku untuk pesanan berikutnya dan tidak mengurangi hak atas transaksi sebelumnya. Hukum Indonesia berlaku tanpa menghapus perlindungan wajib lain yang berlaku. Jika pengaduan tidak selesai melalui musyawarah, konsumen dapat menempuh BPSK atau pengadilan yang berwenang sesuai hukum."""),
    "kebijakan-privasi": ("Kebijakan Privasi", """Kebijakan ini menjelaskan penggunaan data oleh pengelola LIXAFA. Lihat identitas pengelola dan saluran permintaan privasi pada bagian kontak.

## Data yang diproses
Untuk akun, kami memproses nama, nomor telepon, email bila diberikan dan hash kata sandi. Jika kamu memilih masuk dengan Google saat tersedia, kami menggunakan identitas akun Google dan email terverifikasi untuk autentikasi. Jangan memberikan kata sandi Google kepada kami.

Untuk pembelian, kami memproses nomor kontak, ID atau nomor tujuan, server, nama pemain bila ada, produk, kode promo, nilai transaksi, referensi dan status pembayaran serta hasil pengiriman. Pesan bantuan, riwayat transaksi, alamat IP dan catatan akses dapat diproses untuk penanganan masalah dan keamanan.

## Tujuan dan dasar pemrosesan
Kami menggunakan data yang diperlukan untuk menyiapkan dan menjalankan pesanan, menyediakan akun serta menanggapi pengaduan. Pencatatan tertentu diperlukan untuk memenuhi kewajiban hukum. Pencegahan penipuan dan pengamanan layanan dapat didasarkan pada kepentingan sah dengan memperhatikan hak kamu. Jika persetujuan diperlukan, kamu berhak menolak atau menariknya. Tanpa data wajib, layanan terkait mungkin tidak dapat diberikan.

## Penyimpanan di perangkat
Browser menyimpan token masuk dan akses pesanan di penyimpanan lokal. Ini membantu membuka kembali akun dan pesanan. Keluar setelah memakai perangkat bersama. Menghapus data situs dapat memutus akses lokal ke pesanan tamu. Simpan nomor pesanan terlebih dahulu.

## Penerima dan pemrosesan lintas negara
Data terkait dapat diteruskan ke penyedia hosting dan jaringan, mitra pembayaran seperti TriPay, pemasok seperti Digiflazz, layanan notifikasi, serta Google bila dipilih. Otoritas dapat menerima data sesuai kewajiban hukum. Pemrosesan di luar Indonesia tunduk pada persyaratan transfer yang berlaku, termasuk penilaian tingkat perlindungan, jaminan yang mengikat atau persetujuan apabila disyaratkan.

## Masa penyimpanan dan keamanan
Data akun diperlukan selama akun digunakan. Data pengaduan dan keamanan diperlukan selama penanganan masalah, pemeriksaan atau sengketa. Jika kewajiban Pasal 25 PP 80/2019 berlaku bagi pengelola sebagai PPMSE, masa minimum penyimpanan data PMSE terkait transaksi keuangan adalah 10 tahun dan data PMSE lainnya 5 tahun sejak diperoleh. Permintaan penghapusan mempertimbangkan kewajiban tersebut.

## Hak dan pilihan
Kamu dapat meminta informasi, akses, salinan, koreksi, penghentian atau pembatasan pemrosesan, penghapusan, pemindahan data, serta mengajukan keberatan atas keputusan otomatis yang berdampak signifikan sesuai syarat hukum. Kamu juga dapat menarik persetujuan, mengadu ke otoritas yang berwenang dan menuntut ganti rugi sesuai hukum. Kirim jenis permintaan dan identitas akun melalui kontak bantuan. Verifikasi secukupnya diperlukan agar data tidak diberikan kepada orang lain.

## Anak dan insiden
Pemrosesan data pribadi anak memerlukan persetujuan orang tua atau wali sesuai hukum. Orang tua atau wali dapat meminta peninjauan data anak. Jika terjadi kegagalan pelindungan data pribadi, kewajiban pemberitahuan kepada subjek data dan lembaga mengikuti UU PDP, termasuk batas 3 × 24 jam sesuai Pasal 46."""),
    "pengembalian-dana": ("Pengaduan & Pengembalian Dana", """Jika saldo terpotong tetapi produk belum masuk, periksa status dan jangan langsung membayar ulang.

## Cara melapor
Kirim nomor pesanan, waktu, nominal, metode pembayaran dan kronologi melalui saluran bantuan. Lampirkan bukti pembayaran bila diperlukan dengan menutup data yang tidak terkait. Simpan bukti laporan. Jangan kirim PIN, OTP atau kata sandi.

## Pesanan tertunda, gagal atau tidak sesuai
LIXAFA memeriksa kecocokan pembayaran dan bukti pengiriman bersama mitra. Jika pembayaran terkonfirmasi tetapi produk gagal dikirim, salah dikirim oleh penyedia, tidak sesuai kesepakatan atau terjadi pembayaran ganda, kamu dapat meminta koreksi, pemenuhan ulang atau pengembalian dana sesuai keadaan dan hak konsumen. Untuk kondisi yang dicakup Pasal 69 PP 80/2019, seperti ketidaksesuaian produk atau waktu pengiriman, cacat tersembunyi, kerusakan atau kedaluwarsa, tersedia waktu paling sedikit dua hari kerja sejak penerimaan untuk penukaran atau pembatalan. Ketentuan ini tidak menghapus hak lain menurut hukum.

## Kesalahan tujuan
Segera laporkan kesalahan nomor, ID atau server. Produk digital yang telah masuk ke tujuan yang kamu masukkan mungkin tidak dapat ditarik kembali. Setiap kasus perlu diperiksa berdasarkan bukti transaksi.

## Penyelesaian
Hasil pemeriksaan, opsi penyelesaian, metode pengembalian dan perkiraan waktu dipastikan melalui saluran pengaduan. Waktu masuk dana dapat berbeda menurut penyedia pembayaran. Jika belum selesai, minta pembaruan dengan nomor pesanan yang sama. Kamu tetap dapat menggunakan jalur penyelesaian sengketa konsumen yang tersedia."""),
    "kontak": ("Hubungi Kami", """Untuk masalah pesanan, akun atau permintaan terkait data pribadi, gunakan saluran bantuan LIXAFA.

## Pelanggan dengan akun
Buka menu akun di beranda, masuk, pilih Support dan kirim tiket bantuan. Cantumkan nomor pesanan jika ada, subjek dan penjelasan singkat.

## Pembelian tanpa akun dan permintaan privasi
Gunakan email bantuan yang tercantum di halaman ini jika tersedia. Sertakan nomor pesanan atau identitas akun yang relevan saja. Jangan mengirim OTP, PIN, kata sandi atau data kartu lengkap."""),
}


async def read_information():
    rows = await db_query("SELECT key, value, updated_at FROM site_settings WHERE key LIKE 'info:%'")
    stored = {key[5:]: (value, str(updated)[:10]) for key, value, updated in rows}
    return {
        slug: {"title": title, "body": stored.get(slug, (default,))[0],
               "updated": stored.get(slug, (None, ""))[1]}
        for slug, (title, default) in PAGES.items()
    }
