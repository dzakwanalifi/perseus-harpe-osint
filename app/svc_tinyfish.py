"""Service: TinyFish Search API (api.search.tinyfish.ai) discovery worker."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import aiohttp

from app.config import get_settings
from app.dork_matrix import tinyfish_queries
from app.queue_db import enqueue_many, get_conn, init_db

TINYFISH_SEARCH_URL = "https://api.search.tinyfish.ai/"
EXCLUDE_DOMAINS = (
    "youtube.com,facebook.com,instagram.com,tiktok.com,twitter.com,x.com,"
    "wikipedia.org,reddit.com,linkedin.com,pinterest.com"
)
SEARCH_PURPOSE = "Find active Indonesian online gambling, slot, togel, betting, and phishing websites"

# (query, include_domains_or_empty, recency_minutes_or_0)
TINYFISH_QUERIES: list[tuple[str, str, int]] = [
    ("slot gacor hari ini link alternatif", "", 0),
    ("situs slot gacor depo 10k bet 200", "", 10080),
    ("rtp live hari ini pragmatic pg soft", "", 10080),
    ("garansi kekalahan 100 slot gacor daftar", "", 0),
    ("link alternatif slot88 maxwin terpercaya", "", 0),
    ("mahjong ways scatter hitam rtp gacor", "", 10080),
    ("slot server thailand gacor link resmi", "", 0),
    ("depo qris min depo 5000 slot gacor", "", 0),
    ("apk slot maxwin download login daftar", "", 0),
    ("togel online terpercaya hadiah 4d 10 juta", "", 0),
    ("syair togel hk sdy sgp prediksi hari ini", "", 10080),
    ("keluaran togel macau hongkong sidney live", "", 10080),
    ("bandar bola mix parlay sbobet link alternatif", "", 0),
    ("sabung ayam online sv388 s128 daftar", "", 0),
    ("live casino baccarat roulette online daftar", "", 0),
    ("pkv games idn poker bandarqq link alternatif", "", 0),
    ("slot gacor link alternatif", "pages.dev,vercel.app,netlify.app,github.io", 0),
    ("rtp slot daftar login", "blogspot.com,wordpress.com,webflow.io", 0),
    ("slot gacor togel maxwin", "ac.id,sch.id,go.id", 0),
    ("klaim dana kaget verifikasi akun", "", 43200),
    ("brimo livin mandiri blokir tarif", "", 43200),
    ("pinjol cair cepat tanpa bi checking", "", 0),
    ("zeus88 hoki88 rajawali88 login alternatif", "", 0),
    ("slot demo pragmatic play anti rungkad", "", 0),
    ("bo togel resmi bet 100 perak", "", 0),
    ("situs judi bola resmi piala dunia parlay", "", 0),
    ("slot88 gacor maxwin x500 hari ini", "", 10080),
    ("daftar slot gacor bonus new member 100", "", 0),
    ("link vip slot gacor anti blokir nawala", "", 0),
    ("toto 4d macau daftar login alternatif", "", 0),
]

_CURATED_IDX = 0
_DYNAMIC_IDX = 0


async def _fetch_page(
    sem: aiohttp.Semaphore,
    session: aiohttp.ClientSession,
    api_key: str,
    query: str,
    *,
    include_domains: str = "",
    recency_minutes: int = 0,
    page: int = 0,
) -> tuple[int, list[dict[str, Any]]]:
    params: dict[str, Any] = {
        "query": query,
        "purpose": SEARCH_PURPOSE,
        "location": "ID",
        "language": "id",
        "exclude_domains": EXCLUDE_DOMAINS,
        "domain_type": "web",
        "page": page,
    }
    if include_domains:
        params["include_domains"] = include_domains
    if recency_minutes > 0:
        params["recency_minutes"] = recency_minutes

    headers = {"X-API-Key": api_key}
    async with sem:
        try:
            async with session.get(
                TINYFISH_SEARCH_URL,
                params=params,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status == 429:
                    return 429, []
                if resp.status != 200:
                    return resp.status, []
                data = await resp.json()
                return 200, data.get("results") or []
        except Exception:
            return 0, []


def _searxng_healthy(db_path: Any) -> tuple[int, int]:
    """Return (queued_count, searxng_recent_10m) to decide if TinyFish fallback is needed."""
    with get_conn(db_path) as conn:
        q_row = conn.execute("SELECT COUNT(*) FROM queue_urls WHERE status='queued'").fetchone()
        s_row = conn.execute(
            """
            SELECT COUNT(*) FROM queue_urls
            WHERE source IN ('searxng_dork', 'brand_searxng')
              AND created_at >= datetime('now', '-10 minutes')
            """
        ).fetchone()
        return (int(q_row[0]) if q_row else 0, int(s_row[0]) if s_row else 0)


async def run_once(
    queries_per_cycle: int = 8,
    pages: tuple[int, ...] = (0, 1),
    min_searxng_10m: int = 30,
    min_queued: int = 1500,
    force: bool = False,
) -> dict[str, Any]:
    global _CURATED_IDX, _DYNAMIC_IDX
    s = get_settings()
    if not s.tinyfish_api_key:
        print("[svc_tinyfish] TINYFISH_API_KEY not set — skipping")
        return {"skipped_reason": "no_api_key"}

    init_db(s.db_path)
    if not force:
        q_cnt, searx_10m = _searxng_healthy(s.db_path)
        if q_cnt >= min_queued or searx_10m >= min_searxng_10m:
            print(
                f"[svc_tinyfish] SearXNG/queue healthy (queued={q_cnt}, searxng_10m={searx_10m}) — fallback idle"
            )
            return {"skipped_reason": "searxng_healthy", "queued": q_cnt, "searxng_10m": searx_10m}
    curated = tinyfish_queries() or TINYFISH_QUERIES
    curated_q_set = {q for q, _, _ in curated}
    dynamic: list[tuple[str, str, int]] = []
    if s.dynamic_dorks_path.exists():
        seen_dyn: set[str] = set()
        for line in s.dynamic_dorks_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and not line.startswith("urlscan:") and line not in curated_q_set and line not in seen_dyn:
                seen_dyn.add(line)
                dynamic.append((line, "", 0))

    total_q = len(curated) + len(dynamic)
    curated_n = max(1, queries_per_cycle // 2) if dynamic else queries_per_cycle
    dynamic_n = queries_per_cycle - curated_n
    batch: list[tuple[str, str, int]] = []
    if curated:
        c_take = min(curated_n, len(curated))
        start_c = _CURATED_IDX % len(curated)
        batch.extend(curated[(start_c + i) % len(curated)] for i in range(c_take))
        _CURATED_IDX = (start_c + c_take) % len(curated)
    if dynamic and dynamic_n > 0:
        d_take = min(dynamic_n, len(dynamic))
        start_d = _DYNAMIC_IDX % len(dynamic)
        batch.extend(dynamic[(start_d + i) % len(dynamic)] for i in range(d_take))
        _DYNAMIC_IDX = (start_d + d_take) % len(dynamic)
    take = len(batch)

    items: list[dict[str, Any]] = []
    sem = asyncio.Semaphore(3)
    rate_limited = False

    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=10)) as session:
        for i, (q, inc_dom, recency) in enumerate(batch):
            for pg in pages:
                st, results = await _fetch_page(
                    sem,
                    session,
                    s.tinyfish_api_key,
                    q,
                    include_domains=inc_dom,
                    recency_minutes=recency,
                    page=pg,
                )
                if st == 429:
                    rate_limited = True
                    print(f"[svc_tinyfish] HTTP 429 at query {i+1}/{take} page={pg} — cooling down")
                    break
                for r in results:
                    u = str(r.get("url") or "").strip()
                    if u:
                        items.append(
                            {
                                "url": u,
                                "source": "tinyfish_search",
                                "priority": 94,
                                "search_title": str(r.get("title") or "")[:250],
                                "search_snippet": str(r.get("snippet") or "")[:600],
                            }
                        )
            if rate_limited:
                break
            if i + 1 < len(batch):
                await asyncio.sleep(0.3)

    summary = enqueue_many(s.db_path, items, default_source="tinyfish_search", max_depth=s.max_depth)
    print(f"[svc_tinyfish] queries={take}/{total_q} 429={rate_limited} raw={len(items)} -> {summary}")
    return summary


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=90)
    parser.add_argument("--queries", type=int, default=8)
    args = parser.parse_args()

    while True:
        await run_once(queries_per_cycle=args.queries)
        if args.once:
            break
        await asyncio.sleep(args.interval)


if __name__ == "__main__":
    asyncio.run(main())
