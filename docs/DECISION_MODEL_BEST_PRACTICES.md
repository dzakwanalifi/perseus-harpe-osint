# Decision Model Best Practices (OpenRouter System One / Decisions API)

> **Endpoint:** `POST https://openrouter.ai/api/alpha/decisions`  
> **Primary Model:** `perplexity/pplx-decider-v1.3:free` (`$0`, 262K context, text + image)  
> **Fallback Model:** `liquid/d1.2-ultra` (`$0.042 / 1M input tokens`, `$0 output`, 128K context, omnimodal)

Decision Model bukan chat LLM generatif biasa. Alih-alih menghasilkan teks bebas yang harus di-parse dengan regex/JSON parser, model langsung mengevaluasi **state** terhadap **pertanyaan terstruktur** dan mengembalikan **distribusi probabilitas terkalibrasi** dengan **0 – 3 output token**.

---

## 1. Primitif Pertanyaan (`questions`)

OpenRouter `/api/alpha/decisions` mendukung 4 tipe primitif (terverifikasi dari validasi schema API):

| Tipe | Kegunaan | Field Wajib | Output yang Dikembalikan |
| :--- | :--- | :--- | :--- |
| **`noul`** | Predikat biner (`Yes` / `No`) | `instructions` (opsional `criteria: {true, false}`) | Probabilitas terkalibrasi `noul` (`0.0 – 1.0`) |
| **`choice`** | Klasifikasi kategorikal (hingga 255 opsi saling eksklusif) | `instructions`, **`criteria`** (dictionary `{label: deskripsi}`) | `choice` terpilih, map `probabilities`, dan `confidence` |
| **`score`** | Penilaian rubrik ordinal (hingga 10 level berurutan) | `instructions`, **`criteria`** (**array string** berurutan) | `score` kontinu, `legend`, map `probabilities`, `confidence` |
| **`box`** | Ekstraksi bounding-box spasial (untuk gambar) | `instructions` | Koordinat bounding box + confidence |

> **Catatan Penting Schema:**
> - Pada `choice`, field deskripsi opsi bernama **`criteria`** (object), bukan `options`.
> - Pada `score`, field level rubrik juga bernama **`criteria`** (**array** string), bukan `levels`.
> - Untuk mengekstrak bukti teks verbatim (*span extraction* / `locate`), fitur tersebut ada di endpoint native Perplexity Decisions API atau sebagai `chat/completions` terpisah jika dibutuhkan di Tier 2.

---

## 2. Best Practices Produksi

1. **Keep State Minimal & Focused:**
   - Kirim hanya sinyal relevan: `URL`, `Final URL`, `HTTP Status`, `Title`, `Meta Description`, dan potongan teks (misal 1.500–2.500 karakter pertama).
   - State ringkas = latensi lebih cepat + biaya input token minimal (~160–400 token per URL).
2. **Multimodal Anti-Cloaking:**
   - Untuk situs judol/phishing yang hanya menampilkan gambar banner atau JS obfuscated, kirim `state` berisi teks + `image_url` (screenshot Playwright resolusi ringkas).
3. **Kalibrasi Threshold (Mode Binary Langsung — Tanpa `borderline`):**
   - Uji di sampel nyata menunjukkan threshold biner berikut memberi presisi tinggi tanpa menumpuk antrean `borderline`:
     - **`valid_ready`**: `cat == "illegal_indo"` dan **`P >= 0.80`** (jika `http_status == 200`) atau **`P >= 0.88`** (jika `http_status != 200`).
     - **`dead`**: selain itu jika `cat == "dead_or_parked"`.
     - **`rejected`**: sisanya (legit/news/prob rendah).
4. **Version Pinning & Tiering:**
   - Setelah threshold dikalibrasi, pin versi model spesifik (`perplexity/pplx-decider-v1.3-20261112` atau `liquid/d1.2-ultra-20261116`) di produksi jika diperlukan agar distribusi probabilitas tidak bergeser.
5. **Defensive Auto-Fallback:**
   - Gunakan `perplexity/pplx-decider-v1.3:free` sebagai **Primary** (`$0`).
   - Jika endpoint `:free` terkena `429 Too Many Requests` atau `5xx` saat *burst* paralel tinggi, fallback otomatis ke `liquid/d1.2-ultra` (`$0.042/1M input`, `$0 output`).
6. **Hasil Tuning Schema (3-Kelas + `criteria` Eksplisit — Terverifikasi):**
   - Mempersempit `choice` dari 6 opsi menjadi **3 kelas tegas** (`illegal_indo`, `legitimate_or_news`, `dead_or_parked`) + menambahkan `criteria: {"true": "...", "false": "..."}` pada `noul` langsung menaikkan **15/102 URL `borderline` menjadi `valid_ready`** (`0.45–0.83 → 0.85–0.95`) dan membuang **26 false positive** dalam **1,88 detik** (`$0`) pada `pplx-decider-v1.3:free`.
   - Jika `aiohttp` terkena `HTTP 403` (*Cloudflare "Just a moment..."*), sertakan `Search Index Title` & `Search Index Snippet` hasil discovery ke dalam `state` agar Decision Engine tetap punya konteks penuh.

---

## 3. Contoh Raw Payload & Raw Response (Live Verified)

### Request Payload
```json
{
  "model": "perplexity/pplx-decider-v1.3:free",
  "state": "URL: https://heylink.me/slot.gacor.x500\nTitle: Link daftar slot gacor x500 deposit QRIS DANA",
  "questions": {
    "is_illegal_site": {
      "type": "noul",
      "instructions": "Is this webpage an active illegal site (judol/pinjol ilegal/phishing/scam)?"
    },
    "category": {
      "type": "choice",
      "instructions": "Classify webpage",
      "criteria": {
        "judol": "Online gambling/slot/togel",
        "pinjol_ilegal": "Illegal loan",
        "phishing_scam": "Phishing/scam",
        "legitimate": "Legit site"
      }
    },
    "severity": {
      "type": "score",
      "instructions": "Illegal severity level",
      "criteria": [
        "Not illegal",
        "Borderline or unverified",
        "Clearly illegal active site"
      ]
    }
  }
}
```

### Raw Response — `perplexity/pplx-decider-v1.3:free`
```json
{
  "model": "perplexity/pplx-decider-v1.3-20261112",
  "answers": {
    "is_illegal_site": { "type": "noul", "noul": 0.9491724360434171 },
    "category": {
      "type": "choice",
      "choice": "judol",
      "probabilities": {
        "judol": 0.9204013498417176,
        "pinjol_ilegal": 0.004049259782288459,
        "phishing_scam": 0.06082271728105445,
        "legitimate": 0.014726673094939576
      },
      "confidence": 0.8938684664556235
    },
    "severity": {
      "type": "score",
      "score": 1.6565825498258062,
      "legend": { "0": "Not illegal", "1": "Borderline or unverified", "2": "Clearly illegal active site" },
      "probabilities": { "0": 0.06963454027661202, "1": 0.20414836962097002, "2": 0.7262170901024181 },
      "confidence": 0.656582549825806
    }
  },
  "usage": { "input_tokens": 197, "output_tokens": 3, "cost": 0 },
  "provider": "Perplexity"
}
```

### Raw Response — `liquid/d1.2-ultra`
```json
{
  "model": "liquid/d1.2-ultra-20261116",
  "answers": {
    "is_illegal_site": { "type": "noul", "noul": 0.956910106855306 },
    "category": {
      "type": "choice",
      "choice": "judol",
      "probabilities": {
        "judol": 0.9586549381465567,
        "pinjol_ilegal": 0.004320116781720752,
        "phishing_scam": 0.028284827862114864,
        "legitimate": 0.008740117209607592
      },
      "confidence": 0.9448732508620755
    },
    "severity": {
      "type": "score",
      "score": 1.828296064489451,
      "legend": { "0": "Not illegal", "1": "Borderline or unverified", "2": "Clearly illegal active site" },
      "probabilities": { "0": 0.026431407712408077, "1": 0.11884112008573285, "2": 0.8547274722018591 },
      "confidence": 0.7424440967341766
    }
  },
  "usage": { "input_tokens": 164, "output_tokens": 0, "cost": 6.888e-06 },
  "provider": "Liquid"
}
```
