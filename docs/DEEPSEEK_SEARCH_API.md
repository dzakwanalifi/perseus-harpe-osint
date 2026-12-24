# DeepSeek Search & Fetch API (Local Reference)

> **Sumber resmi:** [api-docs.deepseek.com/guides/search/](https://api-docs.deepseek.com/guides/search/)  
> **Base URL:** `https://api.deepseek.com`

---

## 1. Endpoints & Authentication

| API | Method & Endpoint | Billing | QPS Limit |
| :--- | :--- | :--- | :--- |
| **Search API** | `POST https://api.deepseek.com/v1/tools/search` | **\$0.75 / 1,000 successful requests** (hasil kosong/gagal/timeout gratis) | **100 QPS** |
| **Fetch API** | `POST https://api.deepseek.com/v1/tools/fetch` | **\$0.75 / 1,000 successful requests** | **25 QPS** (+ per-domain limit) |

**Headers Wajib:**
```http
Authorization: Bearer <DeepSeek API Key>
Content-Type: application/json
```

---

## 2. Search API — Request & Response

### Request Payload Fields
| Field | Type | Required | Default | Deskripsi |
| :--- | :--- | :--- | :--- | :--- |
| `query` | string | **Ya** | — | 1–128 karakter Unicode, mendukung operator pencarian |
| `count` | integer | Tidak | `10` | Jumlah hasil (`1` sampai `50`) |
| `ori_question` | string | Tidak | `null` | Pertanyaan asli user (1–128 karakter) untuk pemahaman query |
| `localization` | string | Tidak | `""` | IP address opsional untuk melokalisasi hasil pencarian |
| `need_content` | boolean | Tidak | `false` | Jika `true`, mengembalikan isi halaman di field `content` |

### Query Operators yang Didukung
- `site:` — Batasi ke domain/TLD (`DeepSeek site:github.com OR site:huggingface.co`)
- `-site:` — Kecualikan domain (`-site:example.com`)
- `-term` / `-"exact phrase"` — Kecualikan kata/frasa
- `"exact phrase"` — Frasa persis
- `lang:` — Kode bahasa (`lang:id,en`)
- `after:YYYY-MM-DD` & `before:YYYY-MM-DD` — Filter tanggal publikasi

### Response Schema
```json
{
  "results": [
    {
      "rerank_score": 2.4,
      "title": "...",
      "url": "https://...",
      "snippet": "...",
      "summary": "...",
      "content": "...",
      "site_name": "...",
      "site_icon": "https://.../favicon.ico",
      "date": "2026-06-01T00:00:00+00:00",
      "authority": 3
    }
  ]
}
```
- `rerank_score`: `0 – 3` (`>= 1.5` = relevansi tinggi).
- `authority`: `-1` (unknown) atau `0 – 4`.

---

## 3. Fetch API — Request & Response

### Request Payload
```json
{
  "url": "https://example.com/article"
}
```
- `url`: wajib `http`/`https`, maksimal 8.192 karakter, tanpa `username:password`.

### Response Schema
```json
{
  "title": "Example article",
  "content": "# Example article\n\nArticle content."
}
```

### Error Handling
- Retry untuk `408`, `429`, `500`, `504`.
- Jangan retry `400`, `401`, `402` (saldo habis), `403`, `404` tanpa mengubah request.
