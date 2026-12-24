"""Service 4: High-Concurrency OpenRouter Decision Engine Worker.

Primary:  perplexity/pplx-decider-v1.3:free ($0, tightened 3-class + criteria)
Fallback: liquid/d1.2-ultra ($0.042/1M input, $0 output) on HTTP 429/5xx
"""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import aiohttp

from app.config import get_settings
from app.normalizer import is_useful_candidate
from app.queue_db import claim_batch, init_db, mark_decided, schedule_retry

DECISIONS_URL = "https://openrouter.ai/api/alpha/decisions"
PRIMARY_MODEL = "perplexity/pplx-decider-v1.3:free"
FALLBACK_MODEL = "liquid/d1.2-ultra"

DEAD_PAGE_STATUSES = (400, 402, 404, 406, 410, 451)
DEAD_PAGE_MARKERS = (
    "blocked account - linktree",
    "this website has been disabled",
    "account suspended",
    "domain for sale",
    "buy this domain",
)
CLOUDFLARE_TITLE_MARKERS = (
    "just a moment",
    "attention required",
    "checking your browser",
    "cloudflare",
)

QUESTIONS: dict[str, Any] = {
    "is_illegal_indo": {
        "type": "noul",
        "instructions": (
            "Is this URL an active Indonesian illegal website (online gambling/slot/togel/judol, "
            "gambling link-in-bio portal, illegal loan/pinjol, phishing/scam, or defaced gambling spam)? "
            "Answer TRUE ONLY when the page actively promotes or hosts the illegal activity (consider URL slug, "
            "search snippet, and live HTML together). Articles ABOUT the topic, news reports, tutorials/guides, "
            "riddles, farming/business/history/educational content, or foreign-targeted sites are NOT."
        ),
        "criteria": {
            "true": (
                "URL slug, title, search snippet, or page text actively PROMOTES or HOSTS Indonesian online gambling "
                "(slot, gacor, togel, maxwin, rtp, link alternatif, deposit QRIS/DANA, poker/toto mirrors), "
                "illegal loans (pinjol tanpa BI checking), Indonesian phishing/scam, or defaced gambling spam."
            ),
            "false": (
                "Legitimate business, news article, education, parked/disabled/blocked domain, blog/article "
                "(incl. farming, riddles, history, tech tutorials, or informational articles ABOUT gambling), "
                "global free-slot/casino review blogs, or foreign-targeted sites (e.g. Malaysia/MYR, Thailand/THB, "
                "Vietnam/VND, Polish .edu.pl, Japanese/Chinese/English-only)."
            ),
        },
    },
    "category": {
        "type": "choice",
        "instructions": "Pick the single best class.",
        "criteria": {
            "illegal_indo": (
                "Indonesian online gambling (judol/slot/togel), illegal pinjol, phishing/scam, or defaced spam — "
                "actively promoting/hosting illegal activity, NOT articles ABOUT it"
            ),
            "legitimate_or_news": (
                "Legitimate website, news, education, blog/article (incl. farming/riddles/history/business topics), "
                "or non-Indonesian site — including content mentioning illegal topics in an informational context"
            ),
            "dead_or_parked": "Dead page, error, disabled/suspended/blocked account, or parked domain with no illegal content",
        },
    },
}


def _extract_prob(q_resp: Any) -> float:
    if isinstance(q_resp, (int, float)):
        return float(q_resp)
    if isinstance(q_resp, dict):
        for k in ("noul", "probability", "yes", "true", "score", "value", "confidence"):
            if k in q_resp and isinstance(q_resp[k], (int, float)):
                return float(q_resp[k])
    return 0.0


def _extract_choice(q_resp: Any) -> str:
    if isinstance(q_resp, str):
        return q_resp
    if isinstance(q_resp, dict):
        for k in ("choice", "selected", "answer", "label", "value"):
            if k in q_resp and isinstance(q_resp[k], str):
                return q_resp[k]
    return "unknown"


async def decide_one(
    sem: asyncio.Semaphore,
    session: aiohttp.ClientSession,
    row: dict[str, Any],
    *,
    api_key: str,
    db_path,
    timeout_sec: int,
) -> str:
    if not is_useful_candidate(row["canonical_key"]):
        mark_decided(db_path, row["id"], status="rejected", model="rule-normalizer", illegal_prob=0.0, category="legitimate_or_news")
        return "rejected"

    combined_text = " ".join(
        [(row.get("title") or ""), (row.get("search_title") or ""), (row.get("text_snippet") or "")[:400]]
    ).lower()
    if row.get("http_status") in DEAD_PAGE_STATUSES or any(m in combined_text for m in DEAD_PAGE_MARKERS):
        mark_decided(db_path, row["id"], status="dead", model="rule-dead-page", illegal_prob=0.0, category="dead_or_parked")
        return "dead"

    http_title = row.get("title") or ""
    low_title = http_title.lower()
    if any(m in low_title for m in CLOUDFLARE_TITLE_MARKERS):
        http_title = "(Cloudflare challenge page on HTTP probe)"

    state = (
        f"Canonical URL: {row['canonical_key']}\n"
        f"Final URL: {row.get('final_url') or row['raw_url']}\n"
        f"HTTP Status: {row.get('http_status')}\n"
        f"Search Index Title: {row.get('search_title') or ''}\n"
        f"Search Index Snippet: {row.get('search_snippet') or ''}\n"
        f"HTTP Title: {http_title}\n"
        f"Meta Description: {row.get('meta_desc') or ''}\n"
        f"Page Text Snippet:\n{(row.get('text_snippet') or '')[:1800]}"
    )
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    last_err = "unknown"
    async with sem:
        for model in (PRIMARY_MODEL, FALLBACK_MODEL):
            try:
                async with session.post(
                    DECISIONS_URL,
                    headers=headers,
                    json={"model": model, "state": state, "questions": QUESTIONS},
                    timeout=aiohttp.ClientTimeout(total=float(timeout_sec), sock_connect=3.0, sock_read=15.0),
                ) as resp:
                    if resp.status == 429 or resp.status >= 500:
                        last_err = f"{model}:HTTP_{resp.status}"
                        continue
                    data = await resp.json(content_type=None)
                    if resp.status == 200 and isinstance(data, dict) and "answers" in data:
                        ans = data["answers"]
                        prob = _extract_prob(ans.get("is_illegal_indo"))
                        cat = _extract_choice(ans.get("category"))
                        min_valid_prob = 0.80 if row.get("http_status") == 200 else 0.88
                        if prob >= min_valid_prob and cat == "illegal_indo":
                            status = "valid_ready"
                        elif cat == "dead_or_parked":
                            status = "dead"
                        else:
                            status = "rejected"
                        mark_decided(db_path, row["id"], status=status, model=model, illegal_prob=prob, category=cat)
                        return status
                    last_err = f"{model}:HTTP_{resp.status}"
            except Exception as exc:
                last_err = f"{model}:{type(exc).__name__}"

    schedule_retry(db_path, row["id"], fallback_status="probed", error=last_err, permanent=False)
    return "retry"


async def run_once(batch_limit: int = 100) -> int:
    s = get_settings()
    if not s.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not set in .env")
    init_db(s.db_path)

    rows = claim_batch(s.db_path, worker_id="svc-decider", from_status="probed", to_status="deciding", limit=batch_limit)
    if not rows:
        return 0

    sem = asyncio.Semaphore(s.ai_concurrency)
    connector = aiohttp.TCPConnector(limit=s.ai_concurrency)
    async with aiohttp.ClientSession(connector=connector) as session:
        outcomes = await asyncio.gather(
            *(decide_one(sem, session, r, api_key=s.openrouter_api_key, db_path=s.db_path, timeout_sec=s.ai_timeout_sec) for r in rows)
        )
    vr = sum(1 for o in outcomes if o == "valid_ready")
    bl = sum(1 for o in outcomes if o == "borderline")
    print(f"[svc_decider] claimed={len(rows)} valid_ready={vr} borderline={bl}")
    return len(rows)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--batch", type=int, default=200)
    args = parser.parse_args()

    s = get_settings()
    if not s.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not set in .env")
    init_db(s.db_path)

    if args.once:
        await run_once(batch_limit=args.batch)
        return

    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=s.ai_concurrency * 3)
    sem = asyncio.Semaphore(s.ai_concurrency)
    connector = aiohttp.TCPConnector(limit=s.ai_concurrency, keepalive_timeout=45, ttl_dns_cache=300)
    async with aiohttp.ClientSession(connector=connector) as session:
        async def feeder() -> None:
            while True:
                if queue.qsize() < s.ai_concurrency:
                    rows = claim_batch(
                        s.db_path, worker_id="svc-decider", from_status="probed", to_status="deciding", limit=args.batch
                    )
                    if not rows:
                        await asyncio.sleep(1.5)
                        continue
                    for r in rows:
                        await queue.put(r)
                else:
                    await asyncio.sleep(0.2)

        async def worker() -> None:
            while True:
                row = await queue.get()
                try:
                    await decide_one(
                        sem,
                        session,
                        row,
                        api_key=s.openrouter_api_key,
                        db_path=s.db_path,
                        timeout_sec=s.ai_timeout_sec,
                    )
                except Exception:
                    pass
                finally:
                    queue.task_done()

        await asyncio.gather(feeder(), *(worker() for _ in range(s.ai_concurrency)))


if __name__ == "__main__":
    asyncio.run(main())
