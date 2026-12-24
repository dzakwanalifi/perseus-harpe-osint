"""Service 3: High-Concurrency Async HTTP Prober + Outbound Link Harvester."""

from __future__ import annotations

import argparse
import asyncio
import re
import time
from typing import Any

import aiohttp
from bs4 import BeautifulSoup

from app.config import get_settings
from app.queue_db import claim_batch, enqueue_many, init_db, mark_probed, mark_probed_many, schedule_retry

_URL_RE = re.compile(r"https?://[^\s\"'<>\\)]+")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _extract_links_from_soup(soup: BeautifulSoup, raw_html: str) -> list[str]:
    found: list[str] = [str(a["href"]) for a in soup.find_all("a", href=True)]
    found.extend(_URL_RE.findall(raw_html))
    return found


def _parse_html_single(html: str, *, harvest_links: bool) -> tuple[str, str, str, list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    links = _extract_links_from_soup(soup, html) if harvest_links else []
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    title = (soup.title.string or "").strip() if soup.title else ""
    meta = soup.find("meta", attrs={"name": "description"})
    meta_desc = (meta.get("content") or "").strip() if meta else ""
    text = " ".join(soup.get_text(" ", strip=True).split())
    return title, meta_desc, text, links


class ProberResultBuffer:
    """Buffered batch writer for probed rows and harvested outbound URLs."""

    def __init__(self, db_path: Any, *, max_depth: int, batch_size: int = 50, flush_interval: float = 0.5) -> None:
        self.db_path = db_path
        self.max_depth = max_depth
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self.queue: asyncio.Queue[tuple[tuple[str, int, str, str, str, int], list[dict[str, Any]]]] = asyncio.Queue(
            maxsize=2000
        )
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._flush_loop())

    async def push(self, probed_row: tuple[str, int, str, str, str, int], harvested: list[dict[str, Any]]) -> None:
        await self.queue.put((probed_row, harvested))

    async def _flush(
        self, probed_buf: list[tuple[str, int, str, str, str, int]], harvest_buf: list[dict[str, Any]]
    ) -> None:
        if not probed_buf and not harvest_buf:
            return
        p_copy = list(probed_buf)
        h_copy = list(harvest_buf)

        def _write() -> None:
            if p_copy:
                mark_probed_many(self.db_path, p_copy)
            if h_copy:
                enqueue_many(
                    self.db_path,
                    h_copy,
                    default_source="outbound_harvest",
                    max_depth=self.max_depth,
                    for_harvest=True,
                )

        await asyncio.to_thread(_write)

    async def _flush_loop(self) -> None:
        probed_buf: list[tuple[str, int, str, str, str, int]] = []
        harvest_buf: list[dict[str, Any]] = []
        last_flush = time.monotonic()

        while True:
            try:
                if not probed_buf and not harvest_buf:
                    probed_row, harvested = await self.queue.get()
                    probed_buf.append(probed_row)
                    if harvested:
                        harvest_buf.extend(harvested)
                    self.queue.task_done()
                    last_flush = time.monotonic()
                    if len(probed_buf) < self.batch_size:
                        continue
                else:
                    timeout = max(0.01, self.flush_interval - (time.monotonic() - last_flush))
                    probed_row, harvested = await asyncio.wait_for(self.queue.get(), timeout=timeout)
                    probed_buf.append(probed_row)
                    if harvested:
                        harvest_buf.extend(harvested)
                    self.queue.task_done()
            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                await self._flush(probed_buf, harvest_buf)
                raise

            if len(probed_buf) >= self.batch_size or (
                (probed_buf or harvest_buf) and (time.monotonic() - last_flush) >= self.flush_interval
            ):
                await self._flush(probed_buf, harvest_buf)
                probed_buf.clear()
                harvest_buf.clear()
                last_flush = time.monotonic()

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        p_rest: list[tuple[str, int, str, str, str, int]] = []
        h_rest: list[dict[str, Any]] = []
        while not self.queue.empty():
            probed_row, harvested = self.queue.get_nowait()
            p_rest.append(probed_row)
            if harvested:
                h_rest.extend(harvested)
            self.queue.task_done()
        await self._flush(p_rest, h_rest)


async def probe_one(
    sem: asyncio.Semaphore,
    session: aiohttp.ClientSession,
    row: dict[str, Any],
    *,
    db_path,
    max_depth: int,
    timeout_sec: int,
    result_buf: ProberResultBuffer | None = None,
) -> tuple[str, int]:
    harvested: list[dict[str, Any]] = []
    async with sem:
        try:
            async with session.get(
                row["raw_url"],
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=float(timeout_sec), sock_connect=2.5, sock_read=3.5),
                headers={"User-Agent": USER_AGENT},
                ssl=False,
            ) as resp:
                if resp.status in (400, 402, 404, 406, 410, 451):
                    schedule_retry(
                        db_path, row["id"], fallback_status="queued", error=f"HTTP_{resp.status}", permanent=True
                    )
                    return "dead", 0
                if resp.status >= 500 or resp.status == 429:
                    res = schedule_retry(
                        db_path, row["id"], fallback_status="queued", error=f"HTTP_{resp.status}", permanent=False
                    )
                    return res, 0

                raw_html = await resp.content.read(200_000)
                html = raw_html.decode("utf-8", errors="ignore")

                # Harvest outbound links & parse HTML in a single BeautifulSoup pass
                next_depth = int(row.get("depth", 0)) + 1
                do_harvest = next_depth <= max_depth and resp.status == 200
                title, meta_desc, text, raw_links = _parse_html_single(html, harvest_links=do_harvest)
                if do_harvest:
                    for link in raw_links:
                        harvested.append(
                            {
                                "url": link,
                                "source": "outbound_harvest",
                                "parent_id": row["id"],
                                "depth": next_depth,
                                "priority": 70,
                            }
                        )

                # Also enqueue final redirect URL if different
                final_url = str(resp.url)
                if final_url and final_url != row["raw_url"]:
                    harvested.append(
                        {
                            "url": final_url,
                            "source": "redirect",
                            "parent_id": row["id"],
                            "depth": int(row.get("depth", 0)),
                            "priority": 80,
                        }
                    )

                if result_buf is not None:
                    await result_buf.push(
                        (final_url[:300], resp.status, title[:200], meta_desc[:300], text[:2000], row["id"]),
                        harvested,
                    )
                else:
                    mark_probed(
                        db_path,
                        row["id"],
                        final_url=final_url,
                        http_status=resp.status,
                        title=title,
                        meta_desc=meta_desc,
                        text_snippet=text,
                    )
                    if harvested:
                        enqueue_many(
                            db_path,
                            harvested,
                            default_source="outbound_harvest",
                            max_depth=max_depth,
                            for_harvest=True,
                        )
                return "probed", len(harvested)
        except aiohttp.ClientConnectorDNSError as exc:
            schedule_retry(db_path, row["id"], fallback_status="queued", error=f"DNS:{exc}", permanent=True)
            return "dead", 0
        except Exception as exc:
            res = schedule_retry(
                db_path, row["id"], fallback_status="queued", error=type(exc).__name__, permanent=False
            )
            return res, 0


async def run_once(
    batch_limit: int = 500,
    session: aiohttp.ClientSession | None = None,
) -> int:
    s = get_settings()
    init_db(s.db_path)
    if session is None:
        connector = aiohttp.TCPConnector(
            limit=s.http_concurrency, limit_per_host=15, keepalive_timeout=45, ttl_dns_cache=300
        )
        async with aiohttp.ClientSession(connector=connector) as own_session:
            return await run_once(batch_limit=batch_limit, session=own_session)

    rows = claim_batch(s.db_path, worker_id="svc-prober", from_status="queued", to_status="probing", limit=batch_limit)
    if not rows:
        return 0

    sem = asyncio.Semaphore(s.http_concurrency)
    outcomes = await asyncio.gather(
        *(
            probe_one(sem, session, r, db_path=s.db_path, max_depth=s.max_depth, timeout_sec=s.http_timeout_sec)
            for r in rows
        )
    )
    probed_n = sum(1 for o, _ in outcomes if o == "probed")
    harv_n = sum(h for _, h in outcomes)
    print(f"[svc_prober] claimed={len(rows)} probed={probed_n} raw_harvested={harv_n}")
    return len(rows)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--batch", type=int, default=500)
    args = parser.parse_args()

    s = get_settings()
    connector = aiohttp.TCPConnector(
        limit=s.http_concurrency, limit_per_host=15, keepalive_timeout=45, ttl_dns_cache=300
    )
    async with aiohttp.ClientSession(connector=connector) as session:
        if args.once:
            await run_once(batch_limit=args.batch, session=session)
            return

        init_db(s.db_path)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=s.http_concurrency * 3)
        sem = asyncio.Semaphore(s.http_concurrency)
        result_buf = ProberResultBuffer(s.db_path, max_depth=s.max_depth)
        result_buf.start()

        async def feeder() -> None:
            while True:
                if queue.qsize() < s.http_concurrency:
                    rows = claim_batch(
                        s.db_path, worker_id="svc-prober", from_status="queued", to_status="probing", limit=args.batch
                    )
                    if not rows:
                        await asyncio.sleep(2)
                        continue
                    for r in rows:
                        await queue.put(r)
                else:
                    await asyncio.sleep(0.2)

        async def worker() -> None:
            while True:
                row = await queue.get()
                try:
                    await probe_one(
                        sem,
                        session,
                        row,
                        db_path=s.db_path,
                        max_depth=s.max_depth,
                        timeout_sec=s.http_timeout_sec,
                        result_buf=result_buf,
                    )
                except Exception:
                    pass
                finally:
                    queue.task_done()

        try:
            await asyncio.gather(feeder(), *(worker() for _ in range(s.http_concurrency)))
        finally:
            await result_buf.stop()


if __name__ == "__main__":
    asyncio.run(main())
