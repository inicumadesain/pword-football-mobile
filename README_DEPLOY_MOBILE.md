# 📱 PWORD Football Analyzer — Mobile & Free Cloud Edition

Paket aplikasi versi mobile ini terpisah dari aplikasi desktop (`E:\AI Generator\Analis Football`), sudah dilengkapi:
- **PWA (Progressive Web App)**: Bisa di-install ke layar utama **Android** & **iPhone** seperti aplikasi biasa (`manifest.webmanifest`, `sw.js`, `icon-192.png`, `icon-512.png`).
- **Anti-Timeout Mobile**: Analisis banyak pertandingan otomatis dikirim **satu per satu (`/api/analyze-single`)** dengan progress bar real-time agar tidak terputus di jaringan seluler atau batas timeout server gratis.
- **Optimasi Upload Foto HP**: Foto kamera resolusi besar otomatis dikecilkan di browser sebelum dipindai OCR agar hemat kuota & ramah RAM 512 MB.
- **Docker + Render Free Tier Ready**: `Dockerfile` + `render.yaml` siap deploy **Rp0 tanpa kartu kredit**.

---

## 🚀 Bagian 1: Deploy Gratis (Rp0 Tanpa Kartu Kredit) ke Render

### Langkah 1 — Upload Folder Ini ke GitHub
1. Buat akun gratis di [GitHub](https://github.com) jika belum punya, lalu buat repository baru (misal: `pword-football-mobile`, bisa Public atau Private).
2. Buka PowerShell / Terminal di folder `E:\AI Generator\Analisa Football Mobile`, lalu jalankan:
   ```powershell
   git init
   git add .
   git commit -m "Initial mobile PWA release"
   git branch -M main
   git remote add origin https://github.com/<USERNAME_ANDA>/pword-football-mobile.git
   git push -u origin main
   ```

### Langkah 2 — Deploy di Render.com (Free Tier)
1. Daftar / login gratis di [Render](https://render.com) menggunakan akun **GitHub** (tidak perlu kartu kredit).
2. Klik **New +** → **Blueprint** (atau **Web Service**):
   - Jika pilih **Blueprint**: pilih repository `pword-football-mobile`, Render otomatis membaca file `render.yaml` (`plan: free`, `runtime: docker`, `region: singapore`).
   - Jika pilih **Web Service**: pilih repo `pword-football-mobile` → Environment: **Docker** → Instance Type: **Free** → Health Check Path: `/healthz`.
3. Klik **Deploy / Apply**. Tunggu proses build Docker selesai (~3–6 menit pertama kali karena menginstall Python, Node.js, `tesseract.js`, dan `sports-skills`).
4. Setelah status berubah menjadi **Live**, Anda akan mendapatkan URL HTTPS permanen, contoh:
   `https://pword-football-mobile.onrender.com`

> **Catatan Free Tier Render:**
> - Jika tidak dibuka selama ~15 menit, server tidur otomatis. Saat pertama kali dibuka dari HP, tunggu **30–60 detik** sampai indikator di kanan atas berubah menjadi **"Server Live & Siap"**.
> - Karena free tier tidak memiliki harddisk permanen, database `predictions_ledger.db` disimpan di `/tmp` (riwayat post-match akan ter-reset tiap server bangun dari tidur, namun analisis live, OCR, ekspor HTML, dan salin WA tetap normal 100%).

---

## 📲 Bagian 2: Cara Install di HP Android & iPhone

Setelah mendapatkan URL HTTPS dari Render (misal `https://pword-football-mobile.onrender.com`):

### Di Android (Chrome / Edge)
1. Buka URL aplikasi di browser **Google Chrome**.
2. Ketuk tombol **"Install di HP"** di bagian atas aplikasi, **atau** ketuk menu **⋮** (pojok kanan atas) → pilih **Tambahkan ke layar utama / Install app**.
3. Ketuk **Install**. Ikon **PWORD Analis** akan muncul di menu/layar utama Android Anda.

### Di iPhone / iPad (Safari)
1. Buka URL aplikasi menggunakan **Safari** (wajib Safari untuk install ke Home Screen di iOS).
2. Ketuk tombol **Share** (ikon kotak dengan panah ke atas di bagian bawah layar).
3. Gulir ke bawah lalu pilih **Add to Home Screen** (*Tambahkan ke Layar Utama*).
4. Ketuk **Add**. Ikon **PWORD Analis** siap dibuka layar penuh (*standalone*) dari Home Screen iPhone.

---

## 🧪 Bagian 3: Tes Lokal di PC & HP (Lewat Wi-Fi yang Sama)

Sebelum upload ke GitHub, Anda juga bisa menguji paket ini secara lokal:
1. Pastikan dependensi terpasang di folder ini (atau gunakan `.venv` / Python yang sudah memiliki `Pillow`, `feedparser`, `requests`, `sports-skills`, serta `npm install` untuk `tesseract.js`):
   ```powershell
   npm install --omit=dev
   python server.py 8000
   ```
2. Buka di PC: `http://localhost:8000`
3. Untuk tes di HP (Wi-Fi yang sama), cek IP PC Anda (`ipconfig`) lalu buka `http://<IP-PC>:8000` di browser HP.
