"""Passive multi-signal cluster extractor.

Extracts independent public OSINT signals from valid_ready root domains in queue.db:
- Content/Tracker class: favicon mmh3 hash, GA (G-/UA-), GTM, AdSense (ca-pub-), Meta Pixel
- Certificate class: TLS SAN domains from public certificate handshake / crt.sh
- Infrastructure class (supporting): DNS A/NS records, RDAP registrar & abuse contact
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import socket
import ssl
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import aiohttp

try:
    import tldextract

    _TLD_EXTRACTOR = tldextract.TLDExtract(suffix_list_urls=())
except Exception:
    _TLD_EXTRACTOR = None

from app.queue_db import get_conn

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"

# Aggregator / shared hosting platforms that should not be treated as standalone seed_domain clusters
SHARED_PLATFORMS = {
    "blogspot.com", "wordpress.com", "pages.dev", "vercel.app", "netlify.app",
    "github.io", "gitlab.io", "wixsite.com", "webflow.io", "firebaseapp.com",
    "web.app", "heylink.me", "linktr.ee", "bit.ly", "s.id", "t.me", "c8ke.com",
    "desty.page", "lynk.id", "lnk.bio", "bento.me", "carrd.co", "gitbook.io",
    "notion.site", "telegra.ph", "r2.dev", "workers.dev", "sites.google.com",
}

MULTI_PART_TLDS = {
    "co.id", "or.id", "ac.id", "go.id", "sch.id", "web.id", "my.id", "biz.id",
    "com.au", "co.uk", "org.uk", "com.sg", "com.my", "com.br", "co.jp",
}

GA_RE = re.compile(r"\b(G-[A-Z0-9]{6,14}|UA-\d{4,10}-\d{1,4})\b")
GTM_RE = re.compile(r"\b(GTM-[A-Z0-9]{5,10})\b")
ADSENSE_RE = re.compile(r"\b(ca-pub-\d{10,20})\b")
META_PIXEL_RE = re.compile(r"fbq\s*\(\s*['\"]init['\"]\s*,\s*['\"](\d{10,20})['\"]")
META_NOSCRIPT_RE = re.compile(r"facebook\.com/tr\?[^\"'\s>]*?\bid=(\d{10,20})", re.I)
TIKTOK_PIXEL_RE = re.compile(r"ttq\.load\s*\(\s*['\"]([A-Z0-9]{15,25})['\"]")
GOOGLE_ADS_RE = re.compile(r"\b(AW-\d{8,12})\b")


def normalize_root_domain(host_or_key: str) -> str:
    """Normalize a canonical_key or URL to lowercase eTLD+1 using PSL (tldextract) without www/path/port."""
    s = (host_or_key or "").strip().lower()
    if "://" in s:
        s = urlparse(s).netloc.lower()
    s = s.split("/", 1)[0].split(":", 1)[0].strip(".")
    if s.startswith("www."):
        s = s[4:]
    if not s or "." not in s:
        return ""
    if _TLD_EXTRACTOR is not None:
        ext = _TLD_EXTRACTOR(s)
        if ext.domain and ext.suffix:
            return f"{ext.domain}.{ext.suffix}".lower()
    parts = [p for p in s.split(".") if p]
    if len(parts) < 2:
        return ""
    if len(parts) >= 3 and ".".join(parts[-2:]) in MULTI_PART_TLDS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def mmh3_x86_32(data: bytes, seed: int = 0) -> int:
    """Pure-Python MurmurHash3 x86 32-bit (compatible with Shodan favicon mmh3)."""
    c1 = 0xCC9E2D51
    c2 = 0x1B873593
    length = len(data)
    h1 = seed & 0xFFFFFFFF
    rounded_end = length & 0xFFFFFFFC

    for i in range(0, rounded_end, 4):
        k1 = (
            data[i]
            | (data[i + 1] << 8)
            | (data[i + 2] << 16)
            | (data[i + 3] << 24)
        )
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1
        h1 = ((h1 << 13) | (h1 >> 19)) & 0xFFFFFFFF
        h1 = (h1 * 5 + 0xE6546B64) & 0xFFFFFFFF

    k1 = 0
    val = length & 0x03
    if val == 3:
        k1 = data[rounded_end + 2] << 16
    if val >= 2:
        k1 |= data[rounded_end + 1] << 8
    if val >= 1:
        k1 |= data[rounded_end]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1

    h1 ^= length
    h1 ^= h1 >> 16
    h1 = (h1 * 0x85EBCA6B) & 0xFFFFFFFF
    h1 ^= h1 >> 13
    h1 = (h1 * 0xC2B2AE35) & 0xFFFFFFFF
    h1 ^= h1 >> 16
    if h1 >= 0x80000000:
        h1 -= 0x100000000
    return h1


def favicon_mmh3(raw_bytes: bytes) -> int:
    """Compute Shodan-compatible mmh3 hash from raw favicon bytes."""
    b64 = base64.encodebytes(raw_bytes)
    return mmh3_x86_32(b64)


def get_tls_san(domain: str, timeout: float = 4.0) -> list[str]:
    """Read Subject Alternative Names from the public TLS certificate."""
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((domain, 443), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
                cert = ssock.getpeercert() or {}
                sans = [
                    v.lower().lstrip("*.")
                    for k, v in cert.get("subjectAltName", ())
                    if k == "DNS" and v
                ]
                return sorted(set(sans))
    except Exception:
        return []


def extract_trackers(html: str) -> dict[str, list[str]]:
    meta_merged = sorted(set(META_PIXEL_RE.findall(html)) | set(META_NOSCRIPT_RE.findall(html)))[:5]
    return {
        "ga": sorted(set(GA_RE.findall(html)))[:5],
        "gtm": sorted(set(GTM_RE.findall(html)))[:5],
        "adsense": sorted(set(ADSENSE_RE.findall(html)))[:5],
        "meta_pixel": meta_merged,
        "tiktok_pixel": sorted(set(TIKTOK_PIXEL_RE.findall(html)))[:5],
        "google_ads": sorted(set(GOOGLE_ADS_RE.findall(html)))[:5],
    }


def dom_skeleton_simhash(html: str) -> int | None:
    """Compute a 64-bit SimHash over DOM tag+class 3-grams (ignores Cloudflare/thin pages)."""
    low = html[:2000].lower()
    if any(m in low for m in ("just a moment...", "cf-browser-verification", "attention required! | cloudflare")):
        return None
    tags = re.findall(r"<([a-z][a-z0-9]*)([^>]*)>", html, re.I)
    tokens: list[str] = []
    for tag, attrs in tags:
        t = tag.lower()
        if t in ("script", "style", "meta", "link", "noscript", "svg", "path"):
            continue
        cls_m = re.search(r'\bclass=["\']([^"\']+)["\']', attrs, re.I)
        if cls_m:
            cls = ".".join(sorted(cls_m.group(1).split())[:3])
            tokens.append(f"{t}.{cls}")
        else:
            tokens.append(t)
    if len(tokens) < 25:
        return None
    shingles = ["|".join(tokens[i : i + 3]) for i in range(len(tokens) - 2)]
    v = [0] * 64
    for sh in shingles:
        h = int.from_bytes(
            (__import__("hashlib").md5(sh.encode("utf-8")).digest()[:8]), "little"
        )
        for bit in range(64):
            v[bit] += 1 if (h >> bit) & 1 else -1
    out = 0
    for bit in range(64):
        if v[bit] > 0:
            out |= 1 << bit
    return out


def list_candidate_roots(db_path: Path, *, limit: int = 300) -> list[dict[str, Any]]:
    """Select top active HTTP 200 standalone root domains from valid_ready in queue.db."""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT canonical_key, raw_url, title, illegal_prob, source
            FROM queue_urls
            WHERE status = 'valid_ready'
              AND http_status = 200
              AND illegal_prob >= 0.90
            ORDER BY illegal_prob DESC, updated_at DESC
            LIMIT ?
            """,
            (limit * 8,),
        ).fetchall()

    grouped: dict[str, dict[str, Any]] = {}
    for r in rows:
        root = normalize_root_domain(r["canonical_key"])
        if not root or root in SHARED_PLATFORMS:
            continue
        if any(root.endswith("." + sp) for sp in SHARED_PLATFORMS):
            continue
        if root.endswith((".ac.id", ".go.id", ".sch.id", ".edu")):
            continue
        entry = grouped.get(root)
        if not entry:
            grouped[root] = {
                "root_domain": root,
                "sample_url": f"https://{root}/",
                "title": (r["title"] or "")[:200],
                "prob": float(r["illegal_prob"] or 0.0),
                "source": r["source"],
                "db_hits": 1,
            }
        else:
            entry["db_hits"] += 1

    ranked = sorted(grouped.values(), key=lambda x: (x["db_hits"], x["prob"]), reverse=True)
    return ranked[:limit]


async def _probe_signals_one(
    sem: asyncio.Semaphore,
    session: aiohttp.ClientSession,
    cand: dict[str, Any],
) -> dict[str, Any] | None:
    dom = cand["root_domain"]
    async with sem:
        try:
            async with session.get(
                f"https://{dom}/",
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=8.0, sock_connect=3.0, sock_read=4.0),
                headers={"User-Agent": USER_AGENT},
                ssl=False,
            ) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.content.read(180_000)
                html = raw.decode("utf-8", errors="ignore")
                final_url = str(resp.url)
                trackers = extract_trackers(html)

                # Fetch favicon for mmh3 hash
                fav_hash = None
                fav_match = re.search(
                    r'<link[^>]+rel=["\'][^"\']*icon[^"\']*["\'][^>]+href=["\']([^"\']+)["\']',
                    html,
                    re.I,
                )
                fav_url = urljoin(final_url, fav_match.group(1)) if fav_match else f"https://{dom}/favicon.ico"
                try:
                    async with session.get(
                        fav_url,
                        timeout=aiohttp.ClientTimeout(total=4.0),
                        headers={"User-Agent": USER_AGENT},
                        ssl=False,
                    ) as fresp:
                        if fresp.status == 200:
                            fbytes = await fresp.content.read(120_000)
                            if len(fbytes) >= 32:
                                fav_hash = favicon_mmh3(fbytes)
                except Exception:
                    pass

                # Public TLS SAN + DNS A
                sans = await asyncio.to_thread(get_tls_san, dom)
                try:
                    ips = sorted({info[4][0] for info in socket.getaddrinfo(dom, None, socket.AF_INET)})[:4]
                except Exception:
                    ips = []

                return {
                    "root_domain": dom,
                    "final_url": final_url,
                    "title": cand["title"],
                    "db_hits": cand["db_hits"],
                    "favicon_mmh3": fav_hash,
                    "dom_simhash": dom_skeleton_simhash(html),
                    "trackers": trackers,
                    "tls_sans": [normalize_root_domain(x) for x in sans if normalize_root_domain(x)],
                    "ips": ips,
                }
        except Exception:
            return None


async def discover_clusters(
    db_path: Path,
    *,
    scan_limit: int = 120,
    concurrency: int = 30,
) -> list[dict[str, Any]]:
    """Scan top valid_ready roots and group them by multi-class public OSINT signals."""
    candidates = list_candidate_roots(db_path, limit=scan_limit)
    if not candidates:
        return []

    sem = asyncio.Semaphore(concurrency)
    connector = aiohttp.TCPConnector(limit=concurrency, limit_per_host=6, ttl_dns_cache=300)
    async with aiohttp.ClientSession(connector=connector) as session:
        results = await asyncio.gather(*(_probe_signals_one(sem, session, c) for c in candidates))

    live = [r for r in results if r is not None]
    if not live:
        return []

    # Build union-find over independent signal keys
    parent: dict[str, str] = {r["root_domain"]: r["root_domain"] for r in live}
    by_dom: dict[str, dict[str, Any]] = {r["root_domain"]: r for r in live}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Map strong signals -> domains
    sig_buckets: dict[str, list[str]] = defaultdict(list)
    for r in live:
        d = r["root_domain"]
        if r["favicon_mmh3"] is not None:
            sig_buckets[f"content:favicon:{r['favicon_mmh3']}"].append(d)
        if r.get("dom_simhash") is not None:
            sig_buckets[f"content:dom:{r['dom_simhash']}"].append(d)
        for ttype in ("ga", "gtm", "adsense", "meta_pixel", "tiktok_pixel", "google_ads"):
            for tid in r["trackers"].get(ttype, []):
                sig_buckets[f"content:{ttype}:{tid}"].append(d)
        for san in set(r["tls_sans"]):
            if san and san != d and san in by_dom:
                sig_buckets[f"cert:san:{min(d, san)}|{max(d, san)}"].extend([d, san])

    for sig, doms in sig_buckets.items():
        uniq = sorted(set(doms))
        if 2 <= len(uniq) <= 80:
            for other in uniq[1:]:
                union(uniq[0], other)

    groups: dict[str, list[str]] = defaultdict(list)
    for d in parent:
        groups[find(d)].append(d)

    clusters: list[dict[str, Any]] = []
    for root, members in groups.items():
        members = sorted(set(members))
        shared_favs = defaultdict(int)
        shared_trackers = defaultdict(int)
        shared_sans = set()
        shared_ips = defaultdict(int)
        for m in members:
            rec = by_dom[m]
            if rec["favicon_mmh3"] is not None:
                shared_favs[rec["favicon_mmh3"]] += 1
            for ttype in ("ga", "gtm", "adsense", "meta_pixel"):
                for tid in rec["trackers"].get(ttype, []):
                    shared_trackers[f"{ttype}:{tid}"] += 1
            for s in rec["tls_sans"]:
                if s != m:
                    shared_sans.add(s)
            for ip in rec["ips"]:
                shared_ips[ip] += 1

        signal_classes = []
        if any(v >= 2 for v in shared_favs.values()) or any(v >= 2 for v in shared_trackers.values()):
            signal_classes.append("konten")
        if shared_sans or any(len(by_dom[m]["tls_sans"]) >= 1 for m in members):
            if shared_sans:
                signal_classes.append("sertifikat")
        if any(v >= 2 for v in shared_ips.values()):
            signal_classes.append("infra")

        seed = max(members, key=lambda d: by_dom[d]["db_hits"])
        clusters.append(
            {
                "seed_domain": seed,
                "size": len(members),
                "members": members,
                "signal_classes": signal_classes,
                "top_favicons": [k for k, v in shared_favs.items() if v >= 2][:3],
                "top_trackers": [k for k, v in shared_trackers.items() if v >= 2][:5],
                "san_domains": sorted(shared_sans)[:10],
                "records": {m: by_dom[m] for m in members},
            }
        )

    clusters.sort(key=lambda c: (len(c["signal_classes"]), c["size"]), reverse=True)
    return clusters
