<p align="center">
  <img src="./assets/logo.png" alt="Perseus Harpe logo" width="180" />
</p>

# Perseus Harpe

Alat OSINT untuk menemukan situs judi online yang menargetkan Indonesia, mengelompokkan domain yang tampaknya satu operator, mengumpulkan bukti publik, dan menyusun draf laporan abuse.

Namanya dari **Harpe**, pedang yang dipakai Perseus, putra Zeus. Targetnya "Kakek Zeus" versi judol.

## Alur kerja

```mermaid
flowchart LR
    A["Discovery<br/>urlscan, SearXNG, Telegram,<br/>TinyFish, DeepSeek"] --> Q[("Antrean SQLite")]
    Q --> P["Prober<br/>cek HTTP dan ambil link"]
    P --> D["Decider<br/>klasifikasi AI"]
    D --> V["valid_ready"]
    V --> X["Pivoter<br/>cari mirror"]
    X --> Q
    V --> C["Klaster domain"]
    C --> E["Bukti publik"]
    E --> R["Draf laporan abuse"]
    R --> T["Cek status takedown"]
```

Antrean bisa dilanjutkan setelah proses berhenti. URL duplikat digabung, dan pekerjaan yang macet dikembalikan ke antrean oleh reaper.

## Instalasi

Butuh Python 3.10 atau lebih baru.

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Isi `OPENROUTER_API_KEY` untuk klasifikasi. Sumber lain bersifat opsional:

- **SearXNG:** jalankan instance sendiri dengan format `json` aktif, lalu isi `SEARXNG_URL`.
- **TinyFish dan DeepSeek Search:** isi API key masing-masing. Keduanya bisa berbayar.
- **Screenshot:** butuh Chromium/Chrome di `PATH`, atau Playwright.

## Pemakaian

```bash
# Kumpulkan dan klasifikasikan
python -m app.cli init
python -m app.svc_urlscan --once
python -m app.svc_prober --once
python -m app.svc_decider --once
python -m app.cli stats

# Tambahkan URL sendiri
python -m app.cli add https://contoh.example

# Kelompokkan domain, kumpulkan bukti, buat draf laporan
python -m app.cli find-clusters --out clusters.json
python -m app.cli collect-evidence contoh.example --cluster-file clusters.json
python -m app.cli draft-abuse evidence/contoh.example/evidence_raw.json

# Periksa status setelah melapor
python -m app.cli verify-takedown contoh.example
```

`draft-abuse` membutuhkan `REPORTER_NAME` dan `REPORTER_CONTACT`. Alat ini tidak pernah mengirim laporan secara otomatis.

Jalankan `python -m app.cli --help` untuk semua perintah.

## Batasan dan etika

- **Hasil klasifikasi bisa salah.** Periksa setiap situs secara manual sebelum melapor atau menyebut namanya di publik.
- **Situs resmi yang disusupi adalah korban.** Hubungi pengelolanya, jangan perlakukan sebagai operator judi.
- **Domain satu klaster belum tentu satu pemilik.** Favicon, tracker, atau sertifikat yang sama hanyalah petunjuk.
- **Bukti hanya diambil dari halaman publik.** Alat ini tidak login, tidak mencari file rahasia, dan tidak mengeksploitasi celah. Jangan tambahkan fungsi tersebut.
- **Bukti dapat memuat data pribadi**, seperti nomor rekening dan nama pemiliknya. Folder `evidence/` diabaikan git; jangan mempublikasikannya.
- **Atur beban permintaan.** Turunkan `HTTP_CONCURRENCY` bila perlu dan patuhi ketentuan layanan yang dipakai.

## Dokumentasi

- [Panduan dork](docs/GOOGLE_DORK_PLAYBOOK.md)
- [Model klasifikasi](docs/DECISION_MODEL_BEST_PRACTICES.md)
- [DeepSeek Search API](docs/DEEPSEEK_SEARCH_API.md)

## Lisensi

[MIT](LICENSE)
