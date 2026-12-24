"""Service: Budget-capped DeepSeek Search API discovery worker."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

import aiohttp

from app.config import get_settings
from app.dork_matrix import deepseek_queries
from app.queue_db import enqueue_many, get_conn, init_db

DEEPSEEK_SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
COST_PER_REQUEST_USD = 0.00075  # $0.75 per 1,000 successful non-empty requests

# High-yield Indonesian judol/parasite/phishing queries (<=128 chars each)
DEEPSEEK_QUERIES: list[str] = [
    '"slot gacor hari ini" "link alternatif" lang:id -site:youtube.com -site:facebook.com',
    '"situs slot gacor" "depo 10k" OR "bet 200" lang:id -site:instagram.com',
    '"rtp live hari ini" "pragmatic" "pg soft" lang:id -site:tiktok.com',
    '"garansi kekalahan" "slot gacor" "daftar" lang:id',
    '"togel online terpercaya" "keluaran" OR "prediksi" lang:id',
    '"bandar bola" "mix parlay" "daftar" lang:id',
    '"sabung ayam online" "sv388" OR "s128" "daftar" lang:id',
    '"live casino" "baccarat" "roulette" "daftar" lang:id',
    '"slot gacor" site:.ac.id OR site:.sch.id',
    '"slot gacor" OR "togel" site:.go.id',
    '"slot gacor" OR "rtp live" site:pages.dev',
    '"slot gacor" OR "link alternatif" site:vercel.app',
    '"slot gacor" OR "daftar slot" site:netlify.app',
    '"slot gacor" OR "togel" site:blogspot.com',
    '"link alternatif" "slot88" OR "gacor88" OR "maxwin" lang:id',
    '"apk slot" "download" "maxwin" OR "scatter" lang:id',
    '"syair togel" "hk" "sdy" "sgp" hari ini lang:id',
    '"klaim dana kaget" OR "verifikasi akun dana" -site:dana.id lang:id',
    '"brimo" OR "livin mandiri" "blokir" OR "tarif" -site:bri.co.id -site:bankmandiri.co.id',
    '"pinjol" "cair cepat" "tanpa ktp" OR "tanpa bi checking" lang:id',
    '"slot server thailand" OR "slot thailand" "link alternatif" lang:id',
    '"mahjong ways" "scatter hitam" "rtp" lang:id',
    '"depo qris" "slot gacor" "min depo 5000" OR "5k" lang:id',
    '"judi bola" "sbobet" "link alternatif" lang:id',
    '"togel resmi" "bo togel" "hadiah 4d 10 juta" lang:id',
    '"slot88" OR "zeus88" OR "hoki88" "login" lang:id',
    '"idn poker" OR "pkv games" "bandarqq" "daftar" lang:id',
    '"slot gacor" "scatter" site:github.io',
    '"link alternatif" "slot" site:webflow.io OR site:carrd.co',
    '"rtp slot" "pola gacor" site:gitbook.io OR site:notion.site',
]

_ROTATION_IDX = 0


def _usage_path(db_path: Path) -> Path:
    return db_path.parent / "deepseek_usage.json"


def _load_usage(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {"billed_requests": int(data.get("billed_requests", 0)), "idx": int(data.get("idx", 0))}
        except Exception:
            pass
    return {"billed_requests": 0, "idx": 0}


def _save_usage(path: Path, billed_requests: int, idx: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(
            {
                "billed_requests": billed_requests,
                "estimated_usd": round(billed_requests * COST_PER_REQUEST_USD, 6),
                "idx": idx,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    tmp.replace(path)


def _free_discovery_health(db_path: Path) -> tuple[int, int]:
    """Return (queued_count, recent_free_10m) to decide if fallback is needed."""
    with get_conn(db_path) as conn:
        q_row = conn.execute("SELECT COUNT(*) FROM queue_urls WHERE status='queued'").fetchone()
        f_row = conn.execute(
            """
            SELECT COUNT(*) FROM queue_urls
            WHERE source IN ('searxng_dork', 'tinyfish_search', 'urlscan_search', 'brand_searxng', 'telegram_web')
              AND created_at >= datetime('now', '-10 minutes')
            """
        ).fetchone()
        return (int(q_row[0]) if q_row else 0, int(f_row[0]) if f_row else 0)


async def _search_one(
    session: aiohttp.ClientSession, api_key: str, query: str, count: int = 50
) -> tuple[bool, list[dict[str, Any]]]:
    payload = {"query": query[:128], "count": max(1, min(50, count)), "need_content": False}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    try:
        async with session.post(
            DEEPSEEK_SEARCH_URL,
            json=payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            if resp.status != 200:
                txt = await resp.text(errors="ignore")
                print(f"[svc_deepseek] HTTP {resp.status} for query={query[:40]!r}: {txt[:120]}")
                return False, []
            data = await resp.json()
            results = data.get("results") or []
            return bool(results), results
    except Exception as exc:
        print(f"[svc_deepseek] request error: {type(exc).__name__}: {exc}")
        return False, []


async def run_once(
    queries_per_cycle: int = 5,
    count_per_query: int = 50,
    min_free_10m: int = 10,
    min_queued: int = 150,
    force: bool = False,
) -> dict[str, Any]:
    global _ROTATION_IDX
    s = get_settings()
    if not s.deepseek_search_api_key:
        print("[svc_deepseek] DEEPSEEK_SEARCH_API_KEY not set — skipping")
        return {"skipped_reason": "no_api_key"}

    init_db(s.db_path)
    usage_file = _usage_path(s.db_path)
    usage = _load_usage(usage_file)
    billed = usage["billed_requests"]
    max_requests = int(s.deepseek_budget_usd / COST_PER_REQUEST_USD)

    if billed >= max_requests:
        spent = billed * COST_PER_REQUEST_USD
        print(f"[svc_deepseek] budget cap reached (${spent:.4f} / ${s.deepseek_budget_usd:.2f}, reqs={billed}/{max_requests}) — idle")
        return {"skipped_reason": "budget_cap", "billed_requests": billed, "estimated_usd": round(spent, 4)}

    if not force:
        q_cnt, free_10m = _free_discovery_health(s.db_path)
        if q_cnt >= min_queued or free_10m >= min_free_10m:
            print(
                f"[svc_deepseek] free discovery healthy (queued={q_cnt}, free_10m={free_10m}) — "
                f"fallback idle ($0 spent, total={billed}/{max_requests})"
            )
            return {"skipped_reason": "free_healthy", "queued": q_cnt, "free_10m": free_10m}

    queries = deepseek_queries() or DEEPSEEK_QUERIES
    idx = usage["idx"] or _ROTATION_IDX
    remaining = max_requests - billed
    take = min(queries_per_cycle, remaining, len(queries))
    batch_queries = [queries[(idx + i) % len(queries)] for i in range(take)]
    next_idx = (idx + take) % len(queries)

    items: list[dict[str, Any]] = []
    async with aiohttp.ClientSession() as session:
        for i, q in enumerate(batch_queries):
            was_billed, results = await _search_one(session, s.deepseek_search_api_key, q, count=count_per_query)
            if was_billed:
                billed += 1
            for r in results:
                u = str(r.get("url") or "").strip()
                if u:
                    items.append(
                        {
                            "url": u,
                            "source": "deepseek_search",
                            "priority": 92,
                            "search_title": str(r.get("title") or "")[:250],
                            "search_snippet": str(r.get("snippet") or r.get("summary") or "")[:600],
                        }
                    )
            if i + 1 < len(batch_queries):
                await asyncio.sleep(0.5)

    _ROTATION_IDX = next_idx
    _save_usage(usage_file, billed, next_idx)
    summary = enqueue_many(s.db_path, items, default_source="deepseek_search", max_depth=s.max_depth)
    spent = billed * COST_PER_REQUEST_USD
    print(
        f"[svc_deepseek] queries={take} raw={len(items)} -> {summary} | "
        f"budget=${spent:.4f}/${s.deepseek_budget_usd:.2f} ({billed}/{max_requests} reqs)"
    )
    return {**summary, "billed_requests": billed, "estimated_usd": round(spent, 4)}


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=600)
    parser.add_argument("--queries", type=int, default=5)
    parser.add_argument("--count", type=int, default=50)
    args = parser.parse_args()

    # Give free discovery workers (SearXNG, TinyFish) time to finish their first cycle after start-all
    if not args.once:
        await asyncio.sleep(90)

    while True:
        await run_once(queries_per_cycle=args.queries, count_per_query=args.count)
        if args.once:
            break
        await asyncio.sleep(args.interval)


if __name__ == "__main__":
    asyncio.run(main())
