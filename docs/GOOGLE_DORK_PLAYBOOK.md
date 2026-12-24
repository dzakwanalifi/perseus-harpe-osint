# Playbook Google Dorking & Teknik Pencarian OSINT

Dokumen ini berisi panduan praktis **Google Dorking** (*Advanced Search Operators*) dan teknik variasi pencarian lintas mesin pencari untuk menemukan situs ilegal aktif (**judol, pinjol ilegal, phishing/penipuan digital, dan halaman tersusupi SEO spam**) secara legal dan efisien.

File ini juga bisa langsung dijadikan **seed/referensi query** untuk pipeline otomatis (`Serper`, `DeepSeek Search API`, `Brave`, `SearXNG`).

---

## 1. Apa itu Google Dorking?

**Google Dorking** adalah teknik menggunakan **operator pencarian lanjutan** (*search operators*) di mesin pencari untuk menyaring hasil secara sangat spesifik—bukan sekadar mengetik kata biasa.

Dalam proyek ini, Google Dorking digunakan **murni untuk OSINT pasif** (menemukan URL situs ilegal yang terindeks publik), **bukan** untuk mencari celah keamanan atau data sensitif.

### Operator Utama yang Paling Berguna

| Operator | Fungsi | Contoh |
| :--- | :--- | :--- |
| `site:` | Membatasi pencarian ke domain atau TLD tertentu | `site:.xyz`, `site:.go.id`, `site:heylink.me`, `site:pages.dev` |
| `intitle:` | Mencari kata yang muncul di `<title>` halaman | `intitle:"slot gacor"`, `intitle:"dana kaget"` |
| `inurl:` | Mencari kata di dalam path/URL | `inurl:slot`, `inurl:togel`, `inurl:rtp`, `inurl:daftar` |
| `"..."` | Frasa persis (*exact match*) | `"link alternatif"`, `"deposit qris"`, `"tanpa bi checking"` |
| `OR` | Mencari salah satu dari beberapa kata | `("slot gacor" OR "maxwin" OR "rtp live")` |
| `-` | Mengecualikan kata/domain (*anti false-positive*) | `-kompas.com -detik.com -filetype:pdf` |
| `after:` | Halaman yang baru terindeks setelah tanggal tertentu | `after:2026-11-28` *(kunci anti-duplikat!)* |
| `filetype:` | Memfilter ekstensi file (biasanya untuk di-exclude) | `-filetype:pdf -filetype:doc` |

> **Tips Parameter Waktu di API (Serper / Google SERP):**  
> Selain `after:YYYY-MM-DD`, di Google SERP/Serper kamu bisa pakai parameter waktu:
> - `tbs=qdr:h` → 1 jam terakhir (*paling segar!*)
> - `tbs=qdr:d` → 24 jam terakhir
> - `tbs=qdr:w` → 7 hari terakhir

---

## 2. Daftar Exclude Wajib (*Noise Filter*)

Agar hasil dorking tidak dipenuhi artikel berita, edukasi, atau skripsi tentang bahaya judol/pinjol, selalu tambahkan daftar exclude sesuai kategori:

- **Exclude Media Berita:**  
  `-kompas.com -detik.com -cnnindonesia.com -cnbcindonesia.com -tempo.co -tribunnews.com -liputan6.com -kumparan.com -antaranews.com -merdeka.com -viva.co.id -kontan.co.id -bisnis.com -wikipedia.org`
- **Exclude Akademik / Dokumen (khusus saat dork `.ac.id` / `.go.id`):**  
  `-filetype:pdf -skripsi -jurnal -repository -digilib -eprints -siaran -pers -kominfo -komdigi -ojk`

---

## 3. Lima Kategori Dork Siap Pakai

### Kategori A: Situs Judol Langsung (TLD Murah & Domain Baru)
Sindikat judol sering memakai TLD murah yang mudah diganti-ganti saat diblokir:  
`.xyz`, `.top`, `.site`, `.online`, `.vip`, `.icu`, `.club`, `.buzz`, `.fun`, `.cfd`, `.sbs`, `.shop`, `.pro`, `.click`, `.live`, `.bet`, `.win`, `.lol`, `.store`

```text
site:.xyz ("slot gacor" OR "maxwin" OR "rtp live") ("daftar" OR "deposit" OR "qris") after:2026-11-25
site:.top ("situs slot" OR "togel online" OR "bandar togel") ("link alternatif" OR "wd") after:2026-11-25
site:.site ("slot gacor" OR "pragmatic" OR "pg soft") ("deposit pulsa" OR "dana" OR "ovo") after:2026-11-25
intitle:("slot gacor" OR "rtp slot" OR "togel online") ("minimal deposit" OR "bonus new member") -kompas -detik -tribunnews
inurl:(slot OR togel OR gacor OR maxwin) ("daftar sekarang" OR "login" OR "link alternatif") -kompas -detik -wikipedia
```

### Kategori B: Halaman Tersusupi SEO Spam / Defacement Judol (`.go.id`, `.ac.id`, `.sch.id`, `.desa.id`)
> **Kenapa bernilai tinggi?** Satu situs resmi bisa memiliki banyak path yang disusupi, dan pemiliknya adalah korban. Pastikan verifikasi lewat Decision Engine agar hanya halaman yang benar-benar disusupi iklan/redirect judol yang dilaporkan (bukan berita/jurnal!).

```text
site:.go.id ("slot gacor" OR "maxwin" OR "rtp live" OR "bandar togel") -filetype:pdf -berita -siaran -kominfo -komdigi -polri
site:.ac.id ("slot gacor" OR "situs slot" OR "daftar slot" OR "togel online") -filetype:pdf -skripsi -jurnal -repository -digilib -eprints
site:.sch.id ("slot gacor" OR "maxwin" OR "togel online" OR "rtp slot") -filetype:pdf
site:.desa.id ("slot gacor" OR "maxwin" OR "togel" OR "link alternatif") -filetype:pdf
site:.or.id ("slot gacor" OR "situs slot" OR "togel online") -filetype:pdf
```

### Kategori C: Link-in-Bio, Static Hosting & Redirector (Tambang Multi-Link!)
Pelaku judol dan phishing sangat sering memakai layanan gratis berikut sebagai *landing page* / jembatan ke domain utama:
- Link-in-bio: `heylink.me`, `linktr.ee`, `bio.link`, `beacons.ai`, `s.id`, `taplink.cc`
- Free static hosting: `pages.dev`, `vercel.app`, `netlify.app`, `workers.dev`, `github.io`, `sites.google.com`, `blogspot.com`, `web.app`, `firebaseapp.com`

```text
site:heylink.me ("slot gacor" OR "link alternatif" OR "rtp live" OR "togel")
site:linktr.ee ("slot gacor" OR "link alternatif" OR "daftar slot")
site:pages.dev ("slot gacor" OR "maxwin" OR "togel" OR "daftar")
site:vercel.app ("slot gacor" OR "dana kaget" OR "tarif transaksi" OR "pinjol")
site:sites.google.com ("slot gacor" OR "link alternatif" OR "pinjol cair")
site:workers.dev ("slot" OR "gacor" OR "togel" OR "rtp")
```

> **Trik Wajib:** Saat menemukan halaman di Kategori C, **ekstrak semua outbound link dan ikuti redirect-nya sampai ujung**, lalu masukkan domain finalnya ke Shared DB juga!

### Kategori D: Phishing & Penipuan Digital Indonesia
Target populer penipuan di Indonesia: **BRI/BRImo, BCA, Mandiri/Livin, BNI, DANA (DANA Kaget), OVO, GoPay, Bea Cukai, DJP/Pajak, ETLE/Tilang, BPJS, PLN, Undian Berhadiah**.

```text
intitle:("brimo" OR "bank bri" OR "tarif transaksi") ("konfirmasi" OR "formulir" OR "ubah tarif") -bri.co.id -kompas -detik -cnbc
("dana kaget" OR "klaim saldo dana") (site:.xyz OR site:.site OR site:.top OR site:.pages.dev OR site:.vercel.app) -dana.id
intitle:("etle" OR "tilang elektronik" OR "bea cukai") ("konfirmasi" OR "bayar" OR "cek resi") -polri.go.id -beacukai.go.id -kemenkeu.go.id -kompas -detik
intitle:("undian berhadiah" OR "gebyar" OR "festival") ("bri" OR "bca" OR "mandiri" OR "bni") (site:.xyz OR site:.site OR site:.online OR site:.top)
```

### Kategori E: Pinjol Ilegal & Investasi Bodong
```text
("pinjaman online langsung cair" OR "pinjol tanpa bi checking" OR "tanpa verifikasi wajah") -ojk.go.id -kompas -detik -cnbc -kontan -idxchannel
intitle:("pinjol" OR "pinjaman cepat" OR "dana tunai") ("langsung cair" OR "limit besar") (site:.xyz OR site:.top OR site:.site OR site:.online)
("investasi profit harian" OR "titip dana profit" OR "trading pasti untung") (site:.xyz OR site:.site OR site:.top OR site:.vip) -ojk.go.id -kompas -detik
```

---

## 4. Teknik *Beyond Google* (Memperluas Cakupan)

1. **Jangan Cuma Pakai Google!**
   - Google relatif cepat men-*deindex* domain judol baru.
   - **Bing**, **Yandex**, **Brave Search**, dan **DuckDuckGo** sering masih menampilkan ratusan domain/mirror judol yang sudah hilang dari Google.
   - Operator `site:`, `intitle:`, `inurl:` juga didukung di Bing dan Brave.

2. **Matriks Permutasi Query Otomatis (Untuk Script)**
   Buat generator query dari kombinasi 4 dimensi:
   - `[Target/TLD]`: `.xyz`, `.top`, `.site`, `.vip`, `.cfd`, `.sbs`, `.pages.dev`, `.go.id`, `.ac.id`, `heylink.me`
   - `[Keyword/Slang]`: `slot gacor`, `maxwin`, `rtp live`, `togel 4d`, `scatter hitam`, `mahjong ways`, `gates of olympus`, `spaceman`, `pinjol cepat`, `dana kaget`, `ubah tarif bri`
   - `[CTA / Sinyal Situs Aktif]`: `"daftar"`, `"login"`, `"link alternatif"`, `"deposit qris"`, `"livechat"`, `"minimal deposit"`
   - `[Filter Waktu]`: 24 jam terakhir (`after:` / `qdr:d`)

3. **Chained Discovery (Dork → Extract → Pivot)**
   - **Langkah 1:** Dork menemukan 1 halaman `heylink.me` atau blog dummy.
   - **Langkah 2:** Crawler menyedot semua link keluar → ketemu 5 domain judol baru (`domainA.xyz`, `domainB.top`, dst).
   - **Langkah 3:** Jalankan `subfinder` + Reverse IP/NS pada `domainA.xyz` → ketemu 15 subdomain/domain lain di server yang sama.
   - **Langkah 4:** Semua hasil langsung masuk ke **Shared DB (`INSERT OR IGNORE`)** → yang sudah ada otomatis di-skip, yang baru langsung diproses oleh `pplx-decider-v1.3:free` / `liquid/d1.2-ultra`.
