# RoSchool Enrollment Update

Pembaruan ini mempertahankan struktur bot yang ada dan memperbaiki fondasi Enrollment.

## Perubahan

- Student ID sekarang hanya dibuat untuk akun yang sudah tercatat sebagai siswa diterima.
- Sinkronisasi Student ID tidak lagi membuat ID massal saat sistem sekolah belum aktif.
- Formulir pendaftaran sekarang mengumpulkan Roblox Username, Student Display Name, Main Interest, Experience Level, dan About Yourself (opsional).
- Profil siswa disimpan di tabel `student_profiles` setelah pendaftaran disetujui.
- Riwayat pengajuan disimpan di `school_enrollments`, termasuk status dan alasan keputusan.
- Pengajuan yang menunggu staff menyimpan jawaban di database sehingga tidak hilang saat bot restart.
- Cooldown penolakan disimpan di database, sehingga tetap berlaku setelah restart.
- Penolakan oleh staff juga menerapkan cooldown.
- Anggota lama tidak otomatis dianggap sudah menyelesaikan enrollment saat `/school activate`; mereka ditandai sebagai calon siswa dan perlu mendaftar.
- Migrasi kolom `school_pending` dilakukan otomatis dan aman untuk database lama.

## Catatan penting

1. Buat backup database SQLite sebelum deploy versi ini.
2. Jalankan bot seperti biasa. `school.init_db()` akan membuat tabel baru dan memigrasikan tabel pending lama.
3. Student ID anggota lama yang sebelumnya terbit sebelum enrollment tidak dihapus otomatis. Perbaikan ini menghentikan penerbitan ID baru untuk non-siswa, tetapi data ID lama perlu ditinjau manual bila sudah terlanjur dibuat.
4. Sistem progression yang ada masih berbasis tanggal kalender (Maret/Agustus/Desember). Itu belum diubah menjadi evaluasi berdasarkan tugas, proyek, dan pencapaian karena aturan akademik kelulusan belum ditetapkan.
5. Student ID card masih menggunakan satu sisi dari `rank_card.py`. QR profile dan kartu dua sisi belum ditambahkan.
6. AI masih digunakan untuk menilai kelayakan jawaban; pastikan staff tetap dapat memeriksa kasus yang tidak jelas.

## Pengujian

- `python -m py_compile school.py student_id.py` berhasil.
- Pengujian pytest seluruh proyek belum dapat dijalankan di lingkungan build ini karena dependensi `discord.py` tidak terpasang. Jalankan `pip install -r requirements.txt` di lingkungan bot, lalu `python -m pytest -q`.
