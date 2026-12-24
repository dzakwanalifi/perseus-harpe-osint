"""Service 1: urlscan.io Search (#1: 97% yield) + OpenPhish/URLhaus Indo Discovery."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from urllib.parse import quote_plus

import aiohttp

from app.config import get_settings
from app.queue_db import enqueue_many, init_db

URLSCAN_QUERIES = [
    'page.title:"slot gacor"',
    'page.title:"togel"',
    'page.title:"maxwin"',
    'page.title:"rtp live"',
    'page.title:"dana kaget"',
    'page.title:"pinjol"',
    'page.title:"brimo"',
    'page.title:"link alternatif"',
    'page.domain:pages.dev AND (page.title:slot OR page.title:togel OR page.title:gacor)',
    'page.domain:workers.dev AND (page.title:slot OR page.title:togel OR page.title:gacor)',
    'page.domain:vercel.app AND (page.title:slot OR page.title:togel OR page.title:dana)',
    'page.domain:netlify.app AND (page.title:slot OR page.title:togel OR page.title:gacor)',
    'page.domain:github.io AND (page.title:slot OR page.title:togel OR page.title:gacor)',
    'page.domain:go.id AND (page.title:slot OR page.title:togel OR page.title:gacor OR page.title:maxwin)',
    'page.domain:ac.id AND (page.title:slot OR page.title:togel OR page.title:gacor OR page.title:maxwin)',
    'page.domain:mez.ink',
    'page.title:"joker123"',
    'page.title:"bola88"',
    'page.title:"toto macau"',
    'page.title:"mahjong ways"',
    'page.title:"pragmatic play"',
    'page.title:"live draw"',
    'page.title:"scatter hitam"',
    'page.title:"starlight princess"',
    'page.title:"spaceman"',
    'page.title:"depo qris"',
    'page.title:"deposit pulsa"',
    'page.domain:blogspot.com AND (page.title:slot OR page.title:togel OR page.title:gacor)',
    'page.domain:carrd.co AND (page.title:slot OR page.title:togel OR page.title:gacor)',
    'page.domain:notion.site AND (page.title:slot OR page.title:togel OR page.title:gacor)',
    'page.title:coretax',
    'page.title:bansos',
    'page.title:mypertamina',
    'page.title:"bet 200"',
    'page.title:"anti rungkad"',
    'page.title:"pola gacor"',
    'page.title:"server thailand"',
    'page.title:"pg soft"',
    'page.title:"habanero" AND page.title:slot',
    'page.title:"pkv games"',
    'page.title:"idn poker"',
    'page.title:"sbobet"',
    'page.title:"sv388"',
    'page.title:"toto 4d"',
    'page.title:"tembak ikan"',
    'page.title:"gates of olympus"',
    'page.title:"sweet bonanza"',
    'page.title:"kakek zeus"',
    'page.title:"wild bandito"',
    'page.title:"lucky neko"',
    '(page.title:"bandar togel" OR page.title:"bo togel") AND (page.title:"4d" OR page.title:"toto macau" OR page.title:"wla")',
    '(page.title:"live draw" OR page.title:"paito warna") AND (page.title:"hk" OR page.title:"sdy" OR page.title:"sgp" OR page.title:"macau")',
    '(page.title:"ion casino" OR page.title:"sexy baccarat" OR page.title:"ae sexy")',
    '(page.title:"dominoqq" OR page.title:"bandarq" OR page.title:"balakplay")',
    '(page.domain:firebaseapp.com OR page.domain:web.app OR page.domain:r2.dev OR page.domain:wixsite.com) AND (page.title:slot OR page.title:togel OR page.title:maxwin)',
    '(page.domain:desty.page OR page.domain:lynk.id OR page.domain:lnk.bio OR page.domain:bento.me) AND (page.title:slot OR page.title:gacor OR page.title:togel)',
    '(page.title:"BRImo" OR page.title:"Gebyar" OR page.title:"Perubahan Tarif" OR page.title:"DANA Kaget") AND -domain:bri.co.id AND -domain:dana.id',
    '(page.title:"myBCA" OR page.title:"Livin" OR page.title:"SeaBank") AND -domain:bca.co.id AND -domain:bankmandiri.co.id AND -domain:seabank.co.id',
    '(page.title:"tanpa BI checking" OR page.title:"pasti ACC" OR page.title:"titip dana")',
    '(page.title:"server kamboja" OR page.title:"server myanmar") AND (page.title:slot OR page.title:gacor OR page.title:maxwin)',
    '(page.title:"wd kilat" OR page.title:"anti lag" OR page.title:"wd cepat") AND (page.title:slot OR page.title:gacor OR page.title:togel)',
    '(page.title:"slot88" OR page.title:"slot777") AND (page.title:gacor OR page.title:daftar OR page.title:login OR page.title:resmi)',
    '(page.title:"mix parlay" OR page.title:"judi bola") AND (page.title:daftar OR page.title:link OR page.title:resmi OR page.title:agen)',
    '(page.title:"agen sbobet" OR page.title:"sbobet88" OR page.title:"taruhan bola") AND (page.title:daftar OR page.title:login OR page.title:resmi)',
    '(page.title:"erek erek" OR page.title:"buku mimpi" OR page.title:"kode alam") AND (page.title:2d OR page.title:3d OR page.title:4d OR page.title:togel)',
    '(page.title:"syair hk" OR page.title:"syair sdy" OR page.title:"syair sgp") OR (page.title:"kode syair" AND page.title:togel)',
    '(page.title:"prediksi sgp" OR page.title:"prediksi hk" OR page.title:"prediksi sdy") AND (page.title:jitu OR page.title:togel OR page.title:bocoran)',
    'page.status:200 AND (page.url:slot-gacor OR page.url:rtp-live OR page.url:link-alternatif OR page.url:togel-online)',
    'page.status:200 AND (filename:rtp-slot OR filename:pragmaticplay OR filename:idnslot OR filename:nexusengine)',
    'page.country:ID AND page.status:200 AND (page.url:slot OR page.url:gacor OR page.url:togel OR page.url:maxwin)',
    'page.server:LiteSpeed AND page.status:200 AND (page.url:slot OR page.url:gacor OR page.url:togel) AND (page.domain:id OR page.title:gacor)',
]

_CURATED_IDX = 0
_DYNAMIC_IDX = 0

PHISH_INDO_RE = re.compile(
    r"(?:\.id(?:/|$)|bri|bca|mandiri|bni|dana|ovo|gopay|shopee|tokopedia|pajak|"
    r"beacukai|etle|bpjs|pln|slot|togel|gacor|pinjol|brimo|livin)",
    re.I,
)
USER_AGENT = "Mozilla/5.0 (compatible; AntiJudolQueue/1.0)"


async def _get_text(session: aiohttp.ClientSession, url: str) -> str:
    try:
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=20), headers={"User-Agent": USER_AGENT}, ssl=False
        ) as r:
            if r.status == 200:
                return await r.text(errors="ignore")
    except Exception:
        pass
    return ""


async def _get_text_status(session: aiohttp.ClientSession, url: str) -> tuple[int, str]:
    try:
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=20), headers={"User-Agent": USER_AGENT}, ssl=False
        ) as r:
            txt = await r.text(errors="ignore") if r.status == 200 else ""
            return r.status, txt
    except Exception:
        return 0, ""


async def run_once(limit_per_query: int = 100, max_queries_per_cycle: int = 12) -> dict[str, int]:
    global _CURATED_IDX, _DYNAMIC_IDX
    s = get_settings()
    init_db(s.db_path)
    items: list[dict] = []

    curated = list(URLSCAN_QUERIES)
    dynamic: list[str] = []
    if s.dynamic_dorks_path.exists():
        for line in s.dynamic_dorks_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("urlscan:"):
                q = line[len("urlscan:") :].strip()
                if q and q not in curated and q not in dynamic:
                    dynamic.append(q)

    # Mix curated high-yield queries (half) + dynamic queries (half) to avoid starving curated dorks
    total_q = len(curated) + len(dynamic)
    curated_n = max_queries_per_cycle // 2 if dynamic else max_queries_per_cycle
    dynamic_n = max_queries_per_cycle - curated_n
    batch_queries: list[str] = []
    if curated:
        c_take = min(curated_n, len(curated))
        start_c = _CURATED_IDX % len(curated)
        batch_queries.extend(curated[(start_c + i) % len(curated)] for i in range(c_take))
        _CURATED_IDX = (start_c + c_take) % len(curated)
    if dynamic and dynamic_n > 0:
        d_take = min(dynamic_n, len(dynamic))
        start_d = _DYNAMIC_IDX % len(dynamic)
        batch_queries.extend(dynamic[(start_d + i) % len(dynamic)] for i in range(d_take))
        _DYNAMIC_IDX = (start_d + d_take) % len(dynamic)

    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=10)) as session:
        rate_limited = False
        for i, q in enumerate(batch_queries):
            st, raw = await _get_text_status(
                session, f"https://urlscan.io/api/v1/search/?q={quote_plus(q)}&size={limit_per_query}"
            )
            if st == 429:
                rate_limited = True
                print(f"[svc_urlscan] HTTP 429 at query {i+1}/{len(batch_queries)} — cooling down")
                break
            if raw:
                try:
                    for res in json.loads(raw).get("results", []):
                        page = res.get("page") or {}
                        task = res.get("task") or {}
                        u = page.get("url") or task.get("url") or ""
                        if u:
                            items.append(
                                {
                                    "url": u,
                                    "source": "urlscan_search",
                                    "priority": 95,
                                    "search_title": str(page.get("title") or ""),
                                }
                            )
                except Exception:
                    pass
            if i + 1 < len(batch_queries):
                # Keep cleanly under urlscan.io anonymous 30 req/min limit
                await asyncio.sleep(2.3)

        t1, t2 = await asyncio.gather(
            _get_text(session, "https://openphish.com/feed.txt"),
            _get_text(session, "https://urlhaus.abuse.ch/downloads/text_online/"),
        )
        for line in (t1 + "\n" + t2).splitlines():
            u = line.strip()
            if u and not u.startswith("#") and PHISH_INDO_RE.search(u):
                items.append({"url": u, "source": "phish_feeds_indo", "priority": 90})

    summary = enqueue_many(s.db_path, items, default_source="urlscan_search", max_depth=s.max_depth)
    print(f"[svc_urlscan] queries={len(batch_queries)}/{total_q} 429={rate_limited} raw={len(items)} -> {summary}")
    return summary


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=180)
    parser.add_argument("--size", type=int, default=100)
    args = parser.parse_args()

    while True:
        await run_once(limit_per_query=args.size)
        if args.once:
            break
        await asyncio.sleep(args.interval)


if __name__ == "__main__":
    asyncio.run(main())
