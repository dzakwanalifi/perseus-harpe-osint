"""Service 2: SearXNG Indo Dork Matrix Discovery (paginated, saves search_title & snippet)."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from urllib.parse import quote_plus

import aiohttp

from app.config import get_settings
from app.dork_matrix import searxng_queries
from app.queue_db import enqueue_many, init_db

DORK_MATRIX = [
    "heylink slot gacor",
    "site:heylink.me link alternatif",
    "site:linktr.ee slot gacor",
    "site:linktr.ee togel online",
    "site:bio.link slot gacor",
    "site:s.id slot gacor",
    "site:s.id togel",
    "site:s.id pinjol",
    "site:s.id dana kaget",
    "site:s.id brimo",
    "site:sfile.mobi pinjol",
    "site:pages.dev slot gacor",
    "site:vercel.app slot gacor",
    "site:workers.dev slot gacor",
    "site:.xyz slot gacor daftar",
    "site:.top slot gacor maxwin",
    "site:.site togel online daftar",
    "site:.vip slot gacor deposit",
    "slot gacor deposit qris dana",
    "bandar togel terpercaya daftar",
    "pinjol cepat cair tanpa bi checking",
    "dana kaget klaim saldo gratis",
    "ubah tarif transaksi bank bri formulir",
    "site:.go.id slot gacor",
    "site:.ac.id slot gacor",
    "site:.sch.id slot gacor",
    "site:.desa.id slot gacor",
    "site:mez.ink slot OR togel OR gacor",
    '"joker123" ("link alternatif" OR daftar)',
    '"bola88" ("link alternatif" OR daftar)',
    '"toto macau" ("situs" OR "daftar")',
    '"mahjong ways" ("gacor" OR "daftar")',
    '"pragmatic play" ("slot gacor" OR "daftar")',
    '"live draw" ("togel" OR "4d")',
    '"platform digital" "slot" daftar',
    '("scatter hitam" OR "starlight princess" OR "spaceman") ("daftar" OR "link alternatif")',
    '("deposit pulsa tanpa potongan" OR "depo 5k" OR "depo qris") ("slot" OR "togel")',
    'site:blogspot.com ("slot gacor" OR "link alternatif" OR "togel online")',
    'site:carrd.co ("slot" OR "gacor" OR "togel" OR "rtp")',
    'site:notion.site ("slot gacor" OR "togel online" OR "link alternatif")',
    'intitle:("coretax" OR "djp online") ("login" OR "aktivasi" OR "verifikasi") -pajak.go.id -kompas -detik -cnbc',
    'intitle:("bansos" OR "mypertamina" OR "subsidi") ("klaim" OR "daftar" OR "cair") -kemensos.go.id -pertamina.com -kompas -detik',
    '("bet 200" OR "anti rungkad" OR "pola gacor" OR "server thailand") ("slot" OR "daftar")',
    '("pg soft" OR "habanero") ("slot gacor" OR "link alternatif")',
    '("pkv games" OR "idn poker" OR "sbobet" OR "sv388") ("daftar" OR "link alternatif")',
    '("toto 4d" OR "tembak ikan") ("daftar" OR "login")',
    '("gates of olympus" OR "sweet bonanza" OR "kakek zeus" OR "wild bandito" OR "lucky neko") ("daftar" OR "link alternatif")',
    'site:telegra.ph ("slot" OR "gacor" OR "togel" OR "judi")',
    'site:webflow.io ("slot" OR "gacor" OR "togel" OR "judi")',
    '("nolimit city" OR "hacksaw gaming") ("slot" OR "daftar")',
    '("garansi kekalahan" OR "depo 10k" OR "bonus new member 100") ("slot" OR "daftar")',
    '("rtp live hari ini" OR "rtp hari ini") ("gacor" OR "slot")',
    'intitle:("bandar togel" OR "bo togel") ("4d" OR "toto macau" OR "wla") ("daftar" OR "login") -berita -polisi',
    'intitle:("live draw" OR "paito warna") ("hk" OR "sdy" OR "sgp" OR "macau") ("daftar" OR "bandar togel") -berita',
    'intitle:("ion casino" OR "sexy baccarat" OR "ae sexy") ("daftar" OR "login" OR "agen") -berita',
    'intitle:("dominoqq" OR "bandarq" OR "balakplay") ("daftar" OR "login" OR "link alternatif") -berita',
    '("slot gacor" OR "maxwin" OR "togel") (site:firebaseapp.com OR site:web.app OR site:r2.dev OR site:wixsite.com)',
    '("slot gacor" OR "maxwin" OR "togel") (site:desty.page OR site:lynk.id OR site:lnk.bio OR site:bento.me)',
    'intitle:("BRImo" OR "Gebyar BRI" OR "myBCA" OR "Livin" OR "SeaBank") ("perubahan tarif" OR "klaim" OR "buka blokir") -site:bri.co.id -site:bca.co.id -site:bankmandiri.co.id -site:seabank.co.id -kompas -detik',
    '("tanpa BI checking" OR "pasti ACC" OR "titip dana") ("pinjol" OR "daftar sekarang") -ojk.go.id -kompas -detik',
    '("server kamboja" OR "server myanmar" OR "wd kilat" OR "anti lag") ("slot" OR "gacor" OR "daftar")',
    'intitle:("slot88" OR "slot777") ("gacor" OR "daftar" OR "link alternatif" OR "login")',
    'intitle:("mix parlay" OR "judi bola" OR "agen sbobet" OR "sbobet88") ("daftar" OR "link alternatif" OR "resmi") -berita',
    'intitle:("erek erek" OR "buku mimpi" OR "kode alam") ("2d" OR "3d" OR "4d" OR "togel") ("daftar" OR "link alternatif") -kompas -detik',
    'intitle:("syair hk" OR "syair sdy" OR "syair sgp" OR "prediksi sgp" OR "prediksi hk") ("togel" OR "jitu" OR "bandar") -berita',
]

_SEARX_ROTATION_IDX = 0

ENGINE_POOL = [
    "bing",
    "yahoo",
    "brave",
    "startpage",
    "mojeek",
    "google",
    "yandex",
    "ecosia",
    "duckduckgo",
    "qwant",
    "naver",
]
_ENGINE_COOLDOWN_UNTIL: dict[str, float] = {}


def _healthy_engines() -> list[str]:
    now = time.monotonic()
    return [e for e in ENGINE_POOL if _ENGINE_COOLDOWN_UNTIL.get(e, 0.0) <= now]


def _update_engine_health(unresponsive: list) -> None:
    now = time.monotonic()
    for entry in unresponsive or []:
        if not isinstance(entry, (list, tuple)) or not entry:
            continue
        eng = str(entry[0]).strip().lower()
        reason = str(entry[1] if len(entry) > 1 else "").lower()
        if eng not in ENGINE_POOL:
            continue
        if "captcha" in reason:
            ttl = 300.0
        elif "too many" in reason or "429" in reason:
            ttl = 120.0
        elif "denied" in reason or "403" in reason or "suspended" in reason:
            ttl = 180.0
        else:
            ttl = 90.0
        _ENGINE_COOLDOWN_UNTIL[eng] = max(_ENGINE_COOLDOWN_UNTIL.get(eng, 0.0), now + ttl)


async def _fetch_searx(
    session: aiohttp.ClientSession,
    base_url: str,
    q: str,
    page: int,
    engines: list[str] | None = None,
) -> list[dict]:
    eng_param = f"&engines={','.join(engines)}" if engines else ""
    u = f"{base_url}/search?q={quote_plus(q)}&pageno={page}&format=json{eng_param}"
    async with session.get(u, timeout=aiohttp.ClientTimeout(total=15)) as r:
        if r.status != 200:
            return []
        data = json.loads(await r.text(errors="ignore"))
        _update_engine_health(data.get("unresponsive_engines", []))
        out = []
        for res in data.get("results", []):
            if res.get("url"):
                out.append(
                    {
                        "url": res["url"],
                        "source": "searxng_dork",
                        "priority": 75,
                        "search_title": res.get("title", ""),
                        "search_snippet": res.get("content", ""),
                    }
                )
        return out


async def query_page(
    sem: asyncio.Semaphore, session: aiohttp.ClientSession, base_url: str, q: str, page: int
) -> list[dict]:
    async with sem:
        try:
            await asyncio.sleep(0.15)
            healthy = _healthy_engines()
            # Primary: query all currently healthy engines in parallel inside SearXNG
            out = await _fetch_searx(session, base_url, q, page, engines=healthy or None)
            if out:
                return out
            # Auto-fallback: if healthy subset returned empty, retry once with core fallback or default pool
            fallback = [e for e in ("bing", "yahoo", "startpage", "google") if e not in healthy]
            if fallback or healthy:
                return await _fetch_searx(session, base_url, q, page, engines=fallback or None)
            return []
        except Exception:
            return []


_CURATED_IDX = 0
_DYNAMIC_IDX = 0


async def run_once(pages: tuple[int, ...] = (1, 2), max_dorks_per_cycle: int = 20) -> dict[str, int]:
    global _CURATED_IDX, _DYNAMIC_IDX
    s = get_settings()
    init_db(s.db_path)
    sem = asyncio.Semaphore(8)

    curated = list(dict.fromkeys([*searxng_queries(), *DORK_MATRIX]))
    dynamic: list[str] = []
    if s.dynamic_dorks_path.exists():
        curated_set = set(curated)
        for line in s.dynamic_dorks_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and not line.startswith("urlscan:") and line not in curated_set:
                if line not in dynamic:
                    dynamic.append(line)

    total_d = len(curated) + len(dynamic)
    curated_n = max(1, max_dorks_per_cycle // 2) if dynamic else max_dorks_per_cycle
    dynamic_n = max_dorks_per_cycle - curated_n
    batch_dorks: list[str] = []
    if curated:
        c_take = min(curated_n, len(curated))
        start_c = _CURATED_IDX % len(curated)
        batch_dorks.extend(curated[(start_c + i) % len(curated)] for i in range(c_take))
        _CURATED_IDX = (start_c + c_take) % len(curated)
    if dynamic and dynamic_n > 0:
        d_take = min(dynamic_n, len(dynamic))
        start_d = _DYNAMIC_IDX % len(dynamic)
        batch_dorks.extend(dynamic[(start_d + i) % len(dynamic)] for i in range(d_take))
        _DYNAMIC_IDX = (start_d + d_take) % len(dynamic)

    async with aiohttp.ClientSession() as session:
        batches = await asyncio.gather(
            *(query_page(sem, session, s.searxng_url, q, p) for q in batch_dorks for p in pages)
        )

    items = [it for b in batches for it in b]
    summary = enqueue_many(s.db_path, items, default_source="searxng_dork", max_depth=s.max_depth)
    healthy = _healthy_engines()
    cooled = [e for e in ENGINE_POOL if e not in healthy]
    print(
        f"[svc_searxng] dorks={len(batch_dorks)}/{total_d} raw={len(items)} "
        f"engines={len(healthy)}/{len(ENGINE_POOL)} cooldown={cooled} -> {summary}"
    )
    return summary


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=45)
    args = parser.parse_args()

    while True:
        await run_once()
        if args.once:
            break
        await asyncio.sleep(args.interval)


if __name__ == "__main__":
    asyncio.run(main())
