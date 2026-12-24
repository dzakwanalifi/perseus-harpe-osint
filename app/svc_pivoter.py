"""Service 5: Proven-Winner Tree Pivoter (brand_searxng + subdomain_mirror + defaced site path harvest).

Note: Raw reverse_ip is intentionally disabled based on our benchmark (0.0% yield).
"""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import re
import socket
import string
from urllib.parse import quote_plus

import aiohttp

from app.config import get_settings
from app.queue_db import claim_unpivoted_valid, enqueue_many, init_db

AGGREGATORS = ("linktr.ee", "heylink.me", "awclink.me", "bio.link", "taplink.cc")
SUB_PREFIXES = ("m", "rtp", "login", "daftar", "vip", "link", "mobile", "slot", "home", "app")
STOP_WORDS = {
    "slot", "gacor", "link", "daftar", "situs", "resmi", "online", "togel",
    "bandar", "agen", "login", "mobile", "home", "portal", "judi", "hari",
}


def extract_brand(canonical: str, title: str) -> str | None:
    host = canonical.split("/")[0]
    if not any(agg in host for agg in AGGREGATORS):
        label = host.split(".")[0]
        if len(label) >= 4 and label not in STOP_WORDS:
            return label
    for tok in re.findall(r"[a-zA-Z0-9]{5,18}", canonical + " " + title):
        tl = tok.lower()
        if tl not in STOP_WORDS and any(k in tl for k in ("toto", "bet", "gacoan", "joker", "yowes", "dewa", "88", "99", "77", "4d")):
            return tl
    return None


def generate_mirrors(host: str) -> list[str]:
    if any(agg in host for agg in AGGREGATORS):
        return []
    parts = host.split(".")
    if len(parts) < 2:
        return []
    root = ".".join(parts[-2:])
    out = [f"{sub}.{root}" for sub in SUB_PREFIXES]
    name, tld = root.rsplit(".", 1)
    if len(name) >= 5 and (name[-1].isalpha() or name[-1].isdigit()):
        stem = name[:-1]
        if any(c.isdigit() for c in stem) or name[-1].isdigit():
            for ch in string.ascii_lowercase[:12] + "123456789":
                out.append(f"{stem}{ch}.{tld}")
    return out


async def searxng_query(sem: asyncio.Semaphore, session: aiohttp.ClientSession, base_url: str, q: str, page: int = 1) -> list[dict]:
    u = f"{base_url}/search?q={quote_plus(q)}&pageno={page}&format=json"
    async with sem:
        try:
            await asyncio.sleep(0.2)
            async with session.get(u, timeout=aiohttp.ClientTimeout(total=12)) as r:
                if r.status != 200:
                    return []
                data = json.loads(await r.text(errors="ignore"))
                return [
                    {
                        "url": res["url"],
                        "source": "brand_searxng",
                        "priority": 85,
                        "search_title": res.get("title", ""),
                        "search_snippet": res.get("content", ""),
                    }
                    for res in data.get("results", [])
                    if res.get("url")
                ]
        except Exception:
            return []


async def _dns_filter_alive(hosts: list[str]) -> set[str]:
    """Drop definite NXDOMAIN/NODATA hosts before enqueue_many; fail-open on timeouts."""
    if not hosts:
        return set()
    loop = asyncio.get_running_loop()
    sem = asyncio.Semaphore(64)

    async def check_one(h: str) -> str | None:
        async with sem:
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(_DNS_POOL, socket.getaddrinfo, h, None, socket.AF_INET),
                    timeout=1.5,
                )
                return h
            except socket.gaierror as exc:
                if exc.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", -5)):
                    return None
                return h
            except Exception:
                return h

    res = await asyncio.gather(*(check_one(h) for h in hosts))
    return {h for h in res if h is not None}


_DNS_POOL = ThreadPoolExecutor(max_workers=64)


async def run_once(limit: int = 100, session: aiohttp.ClientSession | None = None) -> int:
    s = get_settings()
    init_db(s.db_path)
    if session is None:
        async with aiohttp.ClientSession() as own_session:
            return await run_once(limit=limit, session=own_session)

    rows = claim_unpivoted_valid(s.db_path, limit=limit)
    if not rows:
        return 0

    candidates: list[dict] = []
    mirror_map: dict[str, dict] = {}
    queries: list[str] = []
    seen_q: set[str] = set()

    for r in rows:
        host = r["canonical_key"].split("/")[0]
        # 1. Subdomain & rotated mirror generation (deduped in-memory)
        for m in generate_mirrors(host):
            mirror_map.setdefault(
                m, {"url": m, "source": "subdomain_mirror", "parent_id": r["id"], "priority": 80}
            )

        # 2. Defaced gov/edu path harvest
        if any(host.endswith(tld) for tld in (".go.id", ".ac.id", ".sch.id", ".desa.id")):
            q = f"site:{host} slot OR gacor OR togel OR maxwin"
            if q not in seen_q:
                seen_q.add(q)
                queries.append(q)

        # 3. Brand SearXNG query
        brand = extract_brand(r["canonical_key"], r.get("title") or r.get("search_title") or "")
        if brand:
            q = f"{brand} link alternatif OR daftar"
            if q not in seen_q:
                seen_q.add(q)
                queries.append(q)

    if mirror_map:
        alive_mirrors = await _dns_filter_alive(list(mirror_map.keys()))
        for m in alive_mirrors:
            candidates.append(mirror_map[m])

    if queries:
        sem = asyncio.Semaphore(6)
        batches = await asyncio.gather(
            *(searxng_query(sem, session, s.searxng_url, q, p) for q in queries[:25] for p in (1, 2))
        )
        for b in batches:
            candidates.extend(b)

    summary = enqueue_many(s.db_path, candidates, default_source="pivoter", max_depth=s.max_depth)
    print(f"[svc_pivoter] seeds={len(rows)} queries={len(queries[:25])} -> {summary}")
    return len(rows)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=15)
    args = parser.parse_args()

    async with aiohttp.ClientSession() as session:
        while True:
            n = await run_once(session=session)
            if args.once:
                break
            await asyncio.sleep(args.interval if n == 0 else 1)


if __name__ == "__main__":
    asyncio.run(main())
