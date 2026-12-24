"""Service 7: Telegram Public Channel Web Preview Harvester (https://t.me/s/<channel>)."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from urllib.parse import quote_plus

import aiohttp

from app.config import get_settings
from app.queue_db import enqueue_many, init_db

TG_DORKS = [
    "site:t.me slot gacor",
    "site:t.me link alternatif",
    "site:t.me togel",
    "site:t.me pinjol",
    "site:t.me dana kaget",
]
SKIP_TG = ("joinchat", "addstickers", "share", "iv", "s")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


async def _get_text(session: aiohttp.ClientSession, url: str) -> str:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=12), headers={"User-Agent": USER_AGENT}, ssl=False) as r:
            if r.status == 200:
                return await r.text(errors="ignore")
    except Exception:
        pass
    return ""


async def run_once(max_channels: int = 40) -> dict[str, int]:
    s = get_settings()
    init_db(s.db_path)

    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=25)) as session:
        search_raws = await asyncio.gather(
            *(
                _get_text(session, f"{s.searxng_url}/search?q={quote_plus(q)}&pageno={p}&format=json")
                for q in TG_DORKS
                for p in (1, 2)
            )
        )

        channels: set[str] = set()
        for raw in search_raws:
            if not raw:
                continue
            try:
                for res in json.loads(raw).get("results", []):
                    m = re.search(r"t\.me/(?:s/)?([a-zA-Z0-9_]{4,40})", res.get("url", ""))
                    if m and m.group(1).lower() not in SKIP_TG:
                        channels.add(m.group(1).lower())
            except Exception:
                continue

        htmls = await asyncio.gather(
            *(_get_text(session, f"https://t.me/s/{ch}") for ch in sorted(channels)[:max_channels])
        )

    items: list[dict] = []
    for html in htmls:
        if not html:
            continue
        for u in re.findall(r"https?://[^\s\"'<>\\)]+", html):
            low = u.lower()
            if "t.me/" in low or "telegram.org" in low:
                continue
            items.append({"url": u, "source": "telegram_web", "priority": 85})

    summary = enqueue_many(s.db_path, items, default_source="telegram_web", max_depth=s.max_depth, for_harvest=True)
    print(f"[svc_telegram] channels={len(channels)} raw={len(items)} -> {summary}")
    return summary


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=300)
    args = parser.parse_args()

    while True:
        await run_once()
        if args.once:
            break
        await asyncio.sleep(args.interval)


if __name__ == "__main__":
    asyncio.run(main())
