<p align="center">
  <img src="./assets/logo.png" alt="Perseus Harpe Logo" width="180" />
</p>

# Perseus Harpe

> **High-Concurrency Discovery, Resumable Queue, Cluster Intelligence & Abuse Report Drafting** untuk memburu jaringan situs judi online (judol) yang menargetkan Indonesia.

---

## Kenapa "Perseus Harpe"? *(Lore Anak Melawan Bapaknya)*

- Di dunia judol Indonesia, **"Kakek Zeus"** (*Gates of Olympus*) sudah terlanjur jadi maskot utama perjudian daring.
- Secara mitologi Yunani, **Perseus** adalah pahlawan demigod, putra **Zeus dan Danaë**. Ia dibekali pedang sabit legendaris **Harpe (*ἅρπη*)** dan sandal bersayap untuk menebas monster **Medusa** lewat pantulan perisai cermin, tanpa menatap langsung.
- Di proyek ini, **anaknya Zeus malah "durhaka" menebas "Kakek Zeus" versi judol** menggunakan pedang **Harpe**! **Perseus Harpe** memburu situs **judol Indonesia**, mengelompokkan klaster domain dari beberapa sinyal publik, mengumpulkan bukti, lalu menyusun draf laporan abuse. Sama seperti Perseus, ia tidak menyentuh target langsung: **hanya membaca halaman publik, tanpa login dan tanpa eksploitasi**.

---

## Arsitektur & Alur Teknis Sistem

### 1. Flywheel Discovery, Queue & Decision Engine (9 Service)
```mermaid
flowchart LR
    subgraph Discovery["Multi-Source Discovery"]
        U["svc_urlscan\n(urlscan.io + OpenPhish/URLhaus)"]
        S["svc_searxng\n(SearXNG + site:s.id)"]
        T["svc_telegram\n(t.me/s/channel harvester)"]
        F["svc_tinyfish + svc_deepseek\n(Search API, opsional)"]
        P["svc_pivoter\n(brand_searxng + subdomain_mirror)"]
    end

    DORKS[("dorks_dynamic.txt\n(Hot-Reload)")]
    DB[("Shared SQLite WAL\nqueue.db\nUNIQUE canonical_key")]

    subgraph Workers["Async Workers (250 HTTP / 100 AI)"]
        PR["svc_prober\n(HTTP probe + Outbound depth<=2)"]
        DC["svc_decider\n(pplx-decider-v1.3:free -> liquid/d1.2-ultra)"]
        RP["svc_reaper\n(Lease Recovery >3m)"]
    end

    OUT["find-clusters -> collect-evidence\n-> draft-abuse -> verify-takedown"]

    DB -->|"evolve-dorks"| DORKS
    DORKS -.->|"hot-reload"| U & S & F
    U & S & T & F & P -->|"INSERT OR IGNORE"| DB
    DB <-->|"claim queued + harvest"| PR
    DB <-->|"claim probed"| DC
    DB -->|"valid_ready unpivoted"| P
    RP -.->|"reclaim crashed lease"| DB
    DB -->|"valid_ready eTLD+1"| OUT
```

### 2. State Machine Resumable & Smart Auto-Retry
```mermaid
stateDiagram-v2
    [*] --> queued: "INSERT OR IGNORE (Dedup)"
    queued --> probing: "Atomic Claim (svc_prober)"
    probing --> probed: "HTTP < 500 + Outbound Harvest"
    probing --> queued: "Transient Error (Backoff 10s/30s/120s)"
    probing --> queued: "Lease Expired >3m (svc_reaper)"
    probing --> dead: "NXDOMAIN / 404 / 410 / Max Retry"

    probed --> deciding: "Atomic Claim (svc_decider)"
    deciding --> valid_ready: "P >= 0.80 (200) / 0.88 (non-200) & illegal_indo"
    deciding --> dead: "dead_or_parked"
    deciding --> rejected: "Else (Legit / News / Low Prob)"
    deciding --> probed: "429/5xx after Fallback -> Retry"

    valid_ready --> submitted: "export-batches --mark-submitted"
```

### 3. Perbandingan Yield Terukur per Sumber Discovery (%)
```mermaid
xychart-beta
    title "Yield valid_ready (%) per Teknik Discovery"
    x-axis ["urlscan_search", "shortlink_sid", "brand_searxng", "phish_feeds", "telegram_web", "subdomain_mirror"]
    y-axis "Yield valid_ready (%)" 0 --> 100
    bar [97.0, 50.0, 31.1, 20.0, 10.5, 10.4]
```

> `valid_ready` adalah keputusan model AI, **bukan** hasil verifikasi manual. Lihat [Batasan & Etika](#batasan--etika).

---

## Struktur Repositori

```text
perseus-harpe-osint/
├── app/                         # Core package (9 async services + CLI)
│   ├── config.py                # Loader .env & concurrency tuning (250 HTTP / 100 AI)
│   ├── normalizer.py            # Validator & canonicalizer URL + filter noise
│   ├── queue_db.py              # SQLite WAL durable queue, atomic lease & auto-retry
│   ├── dork_matrix.py           # Unified cross-engine query matrix (SearXNG, TinyFish, DeepSeek)
│   ├── svc_urlscan.py           # Discovery: urlscan.io Search + OpenPhish/URLhaus
│   ├── svc_searxng.py           # Discovery: SearXNG Indo dork matrix (curated + dynamic)
│   ├── svc_tinyfish.py          # Discovery: TinyFish Search API (opsional)
│   ├── svc_deepseek.py          # Discovery: DeepSeek Search API fallback (default cap $0.50)
│   ├── svc_telegram.py          # Discovery: Telegram public channel harvester (t.me/s/<ch>)
│   ├── svc_prober.py            # Async HTTP prober + outbound link harvest
│   ├── svc_decider.py           # Klasifikasi via OpenRouter Decisions API
│   ├── svc_pivoter.py           # Tree pivoter (brand_searxng + subdomain_mirror)
│   ├── svc_reaper.py            # Crash recovery lease reaper & live queue stats
│   ├── dossier_cluster.py       # Clustering eTLD+1 lintas sinyal (favicon, tracker, TLS, DNS)
│   ├── dossier_enricher.py      # Bukti publik: DNS, RDAP, TLS, crt.sh, screenshot
│   ├── abuse_drafter.py         # Draf laporan registrar, hosting & Komdigi
│   ├── takedown_verifier.py     # Cek status DNS/HTTP setelah melapor
│   └── cli.py                   # CLI operator
│
├── docs/                        # Playbook dork, decision model & search API
├── assets/                      # Logo
├── .env.example                 # Template konfigurasi environment (tanpa secret)
└── requirements.txt
```

---

## Ringkasan Benchmark Nyata

Diukur pada November–Desember 2026. Hasil bergantung pada jaringan, waktu, dan sampel.

| Komponen / Metode | Hasil Terukur | Biaya |
| :--- | :--- | :---: |
| **`HTTP_CONCURRENCY=250`** (`svc_prober`) | **`94,6 URL/detik`** (~5.676 URL/menit) | `$0` |
| **`AI_CONCURRENCY=100`** (`perplexity/pplx-decider-v1.3:free`) | **`78,8 req/detik`**, `0` error 429, P50 `987 ms` | **`$0`** |
| **`urlscan.io` Search (`page.title:...`)** | **`97,0%` `valid_ready`** (`97/100`), 100% alive | `$0` |
| **`s.id` Shortlink Funnel (SearXNG)** | **`50,0%` `valid_ready`** (`31/62`), 100% alive | `$0` |
| **`brand_searxng` Tree Pivot** | **`31,1%` `valid_ready`** (`33/106`) | `$0` |
| **`subdomain_mirror` Pivot** | **`72,2%` dari yang alive** (`26/36`) | `$0` |

---

## Quickstart

Butuh Python 3.10+.

### 1. Instalasi
```bash
git clone https://github.com/dzakwanalifi/perseus-harpe-osint.git
cd perseus-harpe-osint
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # lalu isi OPENROUTER_API_KEY
```

Opsional: instance **SearXNG** dengan format `json` aktif (`SEARXNG_URL`), API key **TinyFish** / **DeepSeek Search** (bisa berbayar), dan **Chromium** atau Playwright untuk screenshot.

### 2. Buru & Klasifikasikan
```bash
python -m app.cli init
python -m app.svc_urlscan --once
python -m app.svc_prober --once
python -m app.svc_decider --once
python -m app.cli stats
```

### 3. Klaster, Bukti & Laporan
```bash
python -m app.cli find-clusters --out clusters.json
python -m app.cli collect-evidence contoh.example --cluster-file clusters.json
python -m app.cli draft-abuse evidence/contoh.example/evidence_raw.json
python -m app.cli verify-takedown contoh.example
```

`draft-abuse` butuh `REPORTER_NAME` dan `REPORTER_CONTACT` di `.env`. Draf **tidak pernah dikirim otomatis**. Semua perintah: `python -m app.cli --help`.

---

## Batasan & Etika

- **Klasifikasi bisa salah.** Periksa manual sebelum melapor atau menyebut nama situs di publik.
- **Situs resmi yang disusupi adalah korban**, bukan operator. Hubungi pengelolanya.
- **Satu klaster belum tentu satu pemilik.** Favicon, tracker, atau sertifikat yang sama hanyalah petunjuk.
- **Bukti bisa memuat data pribadi**, seperti nomor rekening. Folder `evidence/` diabaikan git; jangan dipublikasikan.
- **Atur beban.** Turunkan `HTTP_CONCURRENCY` bila perlu dan patuhi ketentuan layanan yang dipakai.

---

## Dokumentasi

- [Playbook Google Dork](./docs/GOOGLE_DORK_PLAYBOOK.md)
- [Decision Model Best Practices](./docs/DECISION_MODEL_BEST_PRACTICES.md)
- [DeepSeek Search API](./docs/DEEPSEEK_SEARCH_API.md)

## Lisensi

[MIT](./LICENSE)
