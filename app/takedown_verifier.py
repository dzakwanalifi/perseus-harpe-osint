"""Automated post-report takedown verifier (DOWN / BLOCKED / ACTIVE_OR_UNKNOWN) using DoH + HTTP checks."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Literal

import aiohttp
from pydantic import BaseModel, Field

WIB = timezone(timedelta(hours=7))
DOH_ENDPOINTS = (
    "https://cloudflare-dns.com/dns-query",
    "https://dns.google/resolve",
)
SUSPENSION_MARKERS = (
    "account suspended",
    "domain suspended",
    "this site has been suspended",
    "blocked for abuse",
    "error 1016",
    "origin dns error",
)
ID_BLOCK_MARKERS = ("internetpositif", "internet-positif", "trustpositif", "komdigi", "nawala")


class TakedownVerificationResult(BaseModel):
    domain: str
    checked_at_wib: str
    dns_rcode: int | None = None  # 0=NOERROR, 2=SERVFAIL, 3=NXDOMAIN, 5=REFUSED
    resolved_ips: list[str] = Field(default_factory=list)
    http_status: int | None = None
    http_error: str | None = None
    suspension_match: str | None = None
    id_block_match: str | None = None
    takedown_status: Literal["DOWN", "BLOCKED", "ACTIVE_OR_UNKNOWN"] = "ACTIVE_OR_UNKNOWN"
    evidence_sha256: str = ""


async def query_doh_a(session: aiohttp.ClientSession, domain: str) -> tuple[int | None, list[str]]:
    for endpoint in DOH_ENDPOINTS:
        try:
            async with session.get(
                endpoint,
                params={"name": domain, "type": "A"},
                headers={"Accept": "application/dns-json"},
                timeout=aiohttp.ClientTimeout(total=6),
            ) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json(content_type=None)
                rcode = data.get("Status")
                ips = [
                    ans["data"]
                    for ans in data.get("Answer", [])
                    if ans.get("type") == 1 and ans.get("data")
                ]
                return rcode, ips
        except Exception:
            continue
    return None, []


async def verify_post_report_status(
    session: aiohttp.ClientSession,
    domain: str,
    trustpositif_set: set[str] | None = None,
) -> TakedownVerificationResult:
    checked_at = datetime.now(WIB).replace(microsecond=0).isoformat()
    rcode, ips = await query_doh_a(session, domain)

    http_status: int | None = None
    http_error: str | None = None
    suspension_match: str | None = None
    id_block_match: str | None = None

    if trustpositif_set and domain.lower() in trustpositif_set:
        id_block_match = "trustpositif_list"

    if rcode == 0 and ips:
        for scheme in ("https", "http"):
            try:
                async with session.get(
                    f"{scheme}://{domain}",
                    timeout=aiohttp.ClientTimeout(total=8),
                    allow_redirects=True,
                    ssl=False,
                ) as resp:
                    http_status = resp.status
                    final_url = str(resp.url).lower()
                    body = (await resp.text(errors="ignore"))[:8000].lower()
                    for m in ID_BLOCK_MARKERS:
                        if m in final_url or m in body:
                            id_block_match = f"http_redirect_or_body:{m}"
                            break
                    for m in SUSPENSION_MARKERS:
                        if m in body:
                            suspension_match = m
                            break
                    break
            except Exception as exc:
                http_error = f"{type(exc).__name__}: {exc}"

    recommended: Literal["DOWN", "BLOCKED", "ACTIVE_OR_UNKNOWN"] = "ACTIVE_OR_UNKNOWN"
    if rcode in (2, 3, 5) or (http_status is not None and http_status >= 500) or suspension_match:
        recommended = "DOWN"
    elif id_block_match:
        recommended = "BLOCKED"

    payload = {
        "domain": domain,
        "checked_at_wib": checked_at,
        "dns_rcode": rcode,
        "resolved_ips": ips,
        "http_status": http_status,
        "http_error": http_error,
        "suspension_match": suspension_match,
        "id_block_match": id_block_match,
        "takedown_status": recommended,
    }
    sha = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return TakedownVerificationResult(**payload, evidence_sha256=sha)
