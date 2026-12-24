"""Passive OSINT evidence enricher for a single seed domain.

Collects strictly public, read-only (GET/HEAD) evidence that anyone can reproduce:
- HTTP response headers, redirect chain, status, live timestamp (ISO 8601 +07:00)
- Public DNS (A, NS) & RDAP (rdap.org) registrar/creation/abuse contact
- Public TLS SAN & crt.sh related domains
- Public homepage elements (keywords, RTP, deposit/WD links, link-alternatif mirrors)
- Publicly visible analytics/ad trackers (GA, GTM, AdSense, Meta Pixel) & legal claims
- Publicly visible deposit/payment text on public pages (read-only, no login)
- Timestamped 1440x900 Chromium headless screenshots
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import socket
import subprocess
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlparse

import aiohttp
from bs4 import BeautifulSoup

from app.dossier_cluster import (
    SHARED_PLATFORMS,
    USER_AGENT,
    extract_trackers,
    favicon_mmh3,
    get_tls_san,
    normalize_root_domain,
)

WIB = timezone(timedelta(hours=7))

PROMO_PATTERNS = [
    "slot gacor", "rtp live", "maxwin", "scatter", "bonus new member",
    "deposit", "withdraw", "wd cepat", "togel", "pragmatic", "pg soft",
    "link alternatif", "garansi kekalahan", "qris", "dana", "ovo", "gopay",
]
LEGAL_PATTERNS = ["pagcor", "curacao", "18+", "certified rng", "bmm testlabs", "gaming labs", "lisensi"]
BANK_RE = re.compile(
    r"\b(BCA|BRI|BNI|MANDIRI|CIMB|BSI|PERMATA|DANAMON|BTN|MEGA|OCBC|MAYBANK|PANIN|BJB|JAGO|SEABANK|BLU)\b"
    r"[^\n]{0,40}?\b(\d{8,16})\b",
    re.I,
)
EWALLET_RE = re.compile(
    r"\b(DANA|OVO|GOPAY|SHOPEEPAY|LINKAJA|SAKUKU|ISAKU)\b"
    r"[^\n]{0,30}?\b((?:08|\+?628)\d{7,12})\b",
    re.I,
)
NMID_RE = re.compile(r"\b(ID\d{12,18})\b")
VA_PREFIX_MAP: dict[str, str] = {
    "3901": "BCA VA -> DANA",
    "39358": "BCA VA -> OVO",
    "70001": "BCA VA -> GoPay",
    "09110": "BCA VA -> LinkAja",
    "122": "BCA VA -> ShopeePay",
    "88899": "Mandiri Bill -> DOKU",
    "70012": "Mandiri Bill -> Midtrans",
}
VA_RE = re.compile(
    r"\b(?:VA|Virtual Account)[^\n]{0,25}?\b(\d{3,6})[\s\-]?(\d{6,14})\b"
    r"|\b(3901|39358|70001|09110|88899|70012)(0?8\d{8,12}|\d{7,12})\b",
    re.I,
)
ATTRIBUTION_PARAMS = {
    "clickid", "click_id", "fbclid", "gclid", "ttclid",
    "ref", "aff", "aff_id", "subid", "sub_id", "sub1", "sub2",
    "utm_source", "utm_medium", "utm_campaign", "referral", "invite",
}
META_REFRESH_RE = re.compile(
    r'<meta[^>]+http-equiv=["\']refresh["\'][^>]+content=["\'][^"\']*url=([^"\'>\s]+)',
    re.I,
)
JS_REDIRECT_RE = re.compile(
    r"(?:window\.)?location(?:\.href)?\s*=\s*['\"](https?://[^'\"]+)['\"]"
    r"|(?:window\.)?location\.replace\s*\(\s*['\"](https?://[^'\"]+)['\"]",
    re.I,
)


def now_wib_iso() -> str:
    return datetime.now(WIB).replace(microsecond=0).isoformat()


def _run_dig(domain: str, rtype: str) -> list[str]:
    if shutil.which("dig"):
        try:
            out = subprocess.check_output(
                ["dig", "+short", rtype, domain],
                stderr=subprocess.DEVNULL,
                timeout=6,
                text=True,
            )
            return [line.strip().rstrip(".") for line in out.splitlines() if line.strip()]
        except Exception:
            pass
    if rtype == "A":
        try:
            return sorted({info[4][0] for info in socket.getaddrinfo(domain, None, socket.AF_INET)})
        except Exception:
            return []
    return []


def _rdap_endpoints(domain: str) -> list[str]:
    tld = domain.rsplit(".", 1)[-1].lower() if "." in domain else ""
    urls: list[str] = []
    if tld in ("com", "net"):
        urls.append(f"https://rdap.verisign.com/{tld}/v1/domain/{domain}")
    elif tld == "org":
        urls.append(f"https://rdap.publicinterestregistry.org/rdap/domain/{domain}")
    elif tld in ("xyz", "site", "store", "online", "link", "live", "sbs", "cfd", "icu", "top"):
        urls.append(f"https://rdap.centralnic.com/domain/{domain}")
    elif tld == "info":
        urls.append(f"https://rdap.identitydigital.services/rdap/domain/{domain}")
    elif tld == "id":
        urls.append(f"https://rdap.pandi.id/rdap/domain/{domain}")
    urls.append(f"https://rdap.org/domain/{domain}")
    return urls


async def _fetch_rdap(session: aiohttp.ClientSession, domain: str) -> dict[str, str]:
    out = {"registrar": "", "created": "", "updated": "", "abuse_email": ""}
    for rdap_url in _rdap_endpoints(domain):
        try:
            async with session.get(
                rdap_url,
                timeout=aiohttp.ClientTimeout(total=10),
                headers={"Accept": "application/rdap+json, application/json", "User-Agent": USER_AGENT},
            ) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json(content_type=None)
                for ev in data.get("events", []):
                    act = (ev.get("eventAction") or "").lower()
                    if act == "registration":
                        out["created"] = str(ev.get("eventDate") or "")
                    elif act in ("last changed", "last update of rdap database"):
                        if not out["updated"]:
                            out["updated"] = str(ev.get("eventDate") or "")
                for ent in data.get("entities", []):
                    roles = [r.lower() for r in ent.get("roles", [])]
                    vcard = (ent.get("vcardArray") or [None, []])[1] if isinstance(ent.get("vcardArray"), list) else []
                    for item in vcard:
                        if not isinstance(item, list) or len(item) < 4:
                            continue
                        if item[0] == "fn" and "registrar" in roles and not out["registrar"]:
                            out["registrar"] = str(item[3])
                        if item[0] == "email" and "abuse" in str(item[3]).lower() and not out["abuse_email"]:
                            out["abuse_email"] = str(item[3])
                    for sub in ent.get("entities", []):
                        svcard = (sub.get("vcardArray") or [None, []])[1] if isinstance(sub.get("vcardArray"), list) else []
                        for item in svcard:
                            if isinstance(item, list) and len(item) >= 4 and item[0] == "email":
                                if "abuse" in str(item[3]).lower() and not out["abuse_email"]:
                                    out["abuse_email"] = str(item[3])
                if out["registrar"] or out["created"]:
                    return out
        except Exception:
            continue
    return out


async def _fetch_crtsh_domains(session: aiohttp.ClientSession, domain: str) -> list[str]:
    try:
        async with session.get(
            f"https://crt.sh/?q=%25.{domain}&output=json",
            timeout=aiohttp.ClientTimeout(total=10),
            headers={"User-Agent": USER_AGENT},
        ) as resp:
            if resp.status != 200:
                return []
            data = await resp.json(content_type=None)
            found: set[str] = set()
            for row in data[:120]:
                for name in str(row.get("name_value") or "").splitlines():
                    root = normalize_root_domain(name.lstrip("*."))
                    if root and root != domain:
                        found.add(root)
            return sorted(found)[:25]
    except Exception:
        return []


async def _fetch_ip_rdap(session: aiohttp.ClientSession, ips: list[str]) -> tuple[str, str]:
    """Query IP RDAP & Team Cymru DNS (via DoH) for hosting/ASN abuse email and ASN label."""
    if not ips:
        return "", ""
    ip = ips[0]
    asn_label = ""
    ip_abuse = ""
    try:
        rev = ".".join(reversed(ip.split(".")))
        async with session.get(
            "https://cloudflare-dns.com/dns-query",
            params={"name": f"{rev}.origin.asn.cymru.com", "type": "TXT"},
            headers={"Accept": "application/dns-json"},
            timeout=aiohttp.ClientTimeout(total=5),
        ) as resp:
            if resp.status == 200:
                data = await resp.json(content_type=None)
                ans = data.get("Answer") or []
                if ans:
                    txt = str(ans[0].get("data") or "").strip('"')
                    asn = txt.split("|")[0].strip().split()[0] if txt else ""
                    if asn:
                        asn_label = f"AS{asn}"
    except Exception:
        pass
    for url in (f"https://rdap.arin.net/registry/ip/{ip}", f"https://rdap.apnic.net/ip/{ip}", f"https://rdap.org/ip/{ip}"):
        try:
            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=6),
                headers={"Accept": "application/rdap+json, application/json", "User-Agent": USER_AGENT},
            ) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json(content_type=None)
                for ent in data.get("entities", []):
                    vcard = (ent.get("vcardArray") or [None, []])[1] if isinstance(ent.get("vcardArray"), list) else []
                    for item in vcard:
                        if isinstance(item, list) and len(item) >= 4 and item[0] == "email" and "abuse" in str(item[3]).lower():
                            ip_abuse = str(item[3])
                            return asn_label, ip_abuse
                    for sub in ent.get("entities", []):
                        svcard = (sub.get("vcardArray") or [None, []])[1] if isinstance(sub.get("vcardArray"), list) else []
                        for item in svcard:
                            if isinstance(item, list) and len(item) >= 4 and item[0] == "email" and "abuse" in str(item[3]).lower():
                                ip_abuse = str(item[3])
                                return asn_label, ip_abuse
                break
        except Exception:
            continue
    return asn_label, ip_abuse


async def _fetch_wayback_latest(session: aiohttp.ClientSession, domain: str) -> str:
    """Return latest Wayback Machine archive permalink if available."""
    try:
        async with session.get(
            f"https://web.archive.org/cdx/search/cdx?url={domain}/*&output=json&limit=1&fl=timestamp,original&filter=statuscode:200",
            timeout=aiohttp.ClientTimeout(total=6),
            headers={"User-Agent": USER_AGENT},
        ) as resp:
            if resp.status != 200:
                return ""
            rows = await resp.json(content_type=None)
            if isinstance(rows, list) and len(rows) >= 2:
                ts, orig = rows[1][0], rows[1][1]
                return f"https://web.archive.org/web/{ts}/{orig}"
    except Exception:
        pass
    return ""


async def _fetch_urlscan_permalink(session: aiohttp.ClientSession, domain: str) -> str:
    """Query urlscan.io public search API for latest archive permalink of domain."""
    try:
        async with session.get(
            f"https://urlscan.io/api/v1/search/?q=page.domain:{domain}&size=1",
            timeout=aiohttp.ClientTimeout(total=8),
            headers={"User-Agent": USER_AGENT},
        ) as resp:
            if resp.status != 200:
                return ""
            data = await resp.json()
            results = data.get("results") or []
            if results:
                res_url = str(results[0].get("result") or "")
                if res_url:
                    return res_url.replace("/api/v1/result/", "/result/")
    except Exception:
        pass
    return ""


def _compress_to_jpeg(src_png: Path, dst_path: Path, *, url: str = "", stamp_time: str = "", quality: int = 80) -> Path:
    """Add a clean URL + timestamp bar above the unmodified viewport and compress to JPEG (q=80)."""
    try:
        from PIL import Image, ImageDraw, ImageFont

        jpg_path = dst_path.with_suffix(".jpg")
        with Image.open(src_png) as im:
            rgb = im.convert("RGB")
            if url:
                bar_h = 34
                canvas = Image.new("RGB", (rgb.width, rgb.height + bar_h), (241, 245, 249))
                draw = ImageDraw.Draw(canvas)
                draw.line([(0, bar_h - 1), (rgb.width, bar_h - 1)], fill=(203, 213, 225), width=1)
                font = ImageFont.load_default()
                draw.text((12, 10), f"URL: {url[:110]}", fill=(15, 23, 42), font=font)
                if stamp_time:
                    ts_txt = f"Captured: {stamp_time}"
                    draw.text((max(12, rgb.width - len(ts_txt) * 6 - 16), 10), ts_txt, fill=(71, 85, 105), font=font)
                canvas.paste(rgb, (0, bar_h))
                rgb = canvas
            rgb.save(jpg_path, format="JPEG", quality=quality, optimize=True)
        src_png.unlink(missing_ok=True)
        return jpg_path
    except Exception:
        shutil.move(str(src_png), str(dst_path))
        return dst_path


def capture_screenshot(url: str, out_img: Path, *, stamp_time: str = "") -> Path | None:
    """Capture a 1440x900 headless Chromium screenshot (unmodified DOM), compressed to JPEG."""
    out_img.parent.mkdir(parents=True, exist_ok=True)
    chrome = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
    if chrome:
        stage_dir = Path.home() / "chromium_stage"
        stage_dir.mkdir(parents=True, exist_ok=True)
        stage_png = stage_dir / f"shot_{out_img.stem}_{abs(hash(url)) & 0xFFFFFF}.png"
        try:
            subprocess.run(
                [
                    chrome,
                    "--headless=new",
                    "--no-sandbox",
                    "--disable-gpu",
                    "--disable-dev-shm-usage",
                    "--virtual-time-budget=8000",
                    "--window-size=1440,900",
                    f"--screenshot={stage_png}",
                    url,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=35,
                check=False,
            )
            if stage_png.exists() and stage_png.stat().st_size > 2000:
                return _compress_to_jpeg(stage_png, out_img, url=url, stamp_time=stamp_time)
        except Exception:
            pass
        finally:
            stage_png.unlink(missing_ok=True)
    # Fallback to Playwright if installed (e.g., on Windows dev machine)
    try:
        from playwright.sync_api import sync_playwright

        tmp_png = out_img.with_suffix(".tmp.png")
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(1500)
            page.screenshot(path=str(tmp_png), full_page=False)
            browser.close()
        if tmp_png.exists() and tmp_png.stat().st_size > 2000:
            return _compress_to_jpeg(tmp_png, out_img, url=url, stamp_time=stamp_time)
    except Exception:
        pass
    return None


def _parse_emv_tlv(data: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    i, n = 0, len(data)
    while i + 4 <= n:
        tag = data[i : i + 2]
        try:
            length = int(data[i + 2 : i + 4])
        except ValueError:
            break
        i += 4
        if i + length > n:
            break
        value = data[i : i + length]
        i += length
        if tag.isdigit() and 26 <= int(tag) <= 51:
            result[tag] = {"raw": value, "subfields": _parse_emv_tlv(value)}
        else:
            result[tag] = value
    return result


def parse_qris_payload(payload: str) -> dict[str, str] | None:
    if not payload.startswith("000201"):
        return None
    parsed = _parse_emv_tlv(payload.strip())
    if parsed.get("58") != "ID":
        return None
    nmid, mpan, guid = "", "", ""
    for tag_num in range(26, 52):
        block = parsed.get(f"{tag_num:02d}")
        if not isinstance(block, dict):
            continue
        subs = block.get("subfields", {})
        g = subs.get("00", "")
        if g and not guid and tag_num != 51:
            guid = g
        if (tag_num == 51 or "QRIS" in g.upper()) and str(subs.get("02", "")).startswith("ID"):
            nmid = subs["02"]
        if str(subs.get("01", "")).startswith("93600") and not mpan:
            mpan = subs["01"]
        if not nmid and str(subs.get("02", "")).startswith("ID"):
            nmid = subs["02"]
    return {
        "nmid": nmid,
        "mpan": mpan,
        "acquirer_guid": guid,
        "merchant_name": str(parsed.get("59", "")),
        "merchant_city": str(parsed.get("60", "")),
    }


def decode_qris_image_bytes(img_bytes: bytes) -> list[dict[str, str]]:
    try:
        from PIL import Image
        import zxingcpp
    except ImportError:
        return []
    try:
        im = Image.open(BytesIO(img_bytes))
        out: list[dict[str, str]] = []
        for res in zxingcpp.read_barcodes(im):
            if res.text:
                q = parse_qris_payload(res.text)
                if q:
                    out.append(q)
        return out
    except Exception:
        return []


def _extract_public_payments(text: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for bank, num in BANK_RE.findall(text):
        key = f"bank:{bank.upper()}:{num}"
        if key not in seen:
            seen.add(key)
            found.append({"method": "Bank", "detail": f"{bank.upper()} {num}", "account_name": "", "notes": "Terpampang publik"})
    for ew, num in EWALLET_RE.findall(text):
        key = f"ew:{ew.upper()}:{num}"
        if key not in seen:
            seen.add(key)
            found.append({"method": "E-wallet", "detail": f"{ew.upper()} {num}", "account_name": "", "notes": "Terpampang publik"})
    for nmid in NMID_RE.findall(text):
        key = f"qris:{nmid}"
        if key not in seen:
            seen.add(key)
            found.append({"method": "QRIS", "detail": f"NMID {nmid}", "account_name": "", "notes": "Terpampang publik"})
    for p1, r1, p2, r2 in VA_RE.findall(text):
        prefix, rest = (p1, r1) if p1 else (p2, r2)
        key = f"va:{prefix}:{rest}"
        if key not in seen:
            seen.add(key)
            note = VA_PREFIX_MAP.get(prefix, f"Prefix {prefix}")
            found.append({"method": "VA", "detail": f"{prefix} {rest}", "account_name": "", "notes": note})
    return found


def _extract_redirect_attribution(redirect_chain: list[dict[str, Any]], html: str) -> dict[str, Any]:
    hop_params: list[dict[str, Any]] = []
    for hop in redirect_chain:
        u = str(hop.get("url") or "")
        q = dict(parse_qsl(urlparse(u).query, keep_blank_values=False))
        matched = {k: v for k, v in q.items() if k.lower() in ATTRIBUTION_PARAMS}
        if matched:
            hop_params.append({"url": u, "params": matched})
    client_redirects = sorted(set(META_REFRESH_RE.findall(html) + JS_REDIRECT_RE.findall(html)))[:5]
    return {"hop_attribution_params": hop_params, "client_redirects": client_redirects}


async def enrich_seed_domain(
    seed_domain: str,
    *,
    out_dir: Path,
    cluster_members: list[str] | None = None,
    take_screenshots: bool = True,
) -> dict[str, Any]:
    """Perform fresh, read-only OSINT enrichment for a seed_domain and save raw artifacts."""
    dom = normalize_root_domain(seed_domain)
    found_at = now_wib_iso()
    out_dir.mkdir(parents=True, exist_ok=True)
    screenshots_dir = out_dir / "screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)

    connector = aiohttp.TCPConnector(limit=12, ssl=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        # 1. Fetch homepage + capture redirect chain
        redirect_chain: list[dict[str, Any]] = []
        home_status = 0
        home_headers: dict[str, str] = {}
        final_url = f"https://{dom}/"
        home_html = ""
        try:
            async with session.get(
                f"https://{dom}/",
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=15),
                headers={"User-Agent": USER_AGENT},
            ) as resp:
                for h in resp.history:
                    redirect_chain.append({"status": h.status, "url": str(h.url)})
                redirect_chain.append({"status": resp.status, "url": str(resp.url)})
                home_status = resp.status
                final_url = str(resp.url)
                home_headers = {k.lower(): v for k, v in resp.headers.items()}
                home_html = (await resp.content.read(250_000)).decode("utf-8", errors="ignore")
        except Exception as exc:
            home_headers = {"error": f"{type(exc).__name__}: {exc}"}

        soup = BeautifulSoup(home_html, "html.parser")
        title = soup.title.get_text(" ", strip=True)[:250] if soup.title else ""
        home_text = soup.get_text(" ", strip=True)
        lower_text = home_text.lower()

        matched_promos = [p for p in PROMO_PATTERNS if p in lower_text]
        matched_legal = [p for p in LEGAL_PATTERNS if p in lower_text]
        trackers = extract_trackers(home_html)

        # Find mirror / link-alternatif / deposit / rtp / apk links on homepage
        alt_links: list[str] = []
        deposit_urls: list[str] = []
        apk_links: list[str] = []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            full = urljoin(final_url, href)
            low_h = (href + " " + a.get_text(" ", strip=True)).lower()
            if any(k in low_h for k in ("alternatif", "mirror", "login", "daftar", "link")):
                root_h = normalize_root_domain(full)
                if root_h and root_h != dom and root_h not in SHARED_PLATFORMS and root_h not in alt_links:
                    alt_links.append(root_h)
            if any(k in low_h for k in ("deposit", "bank", "qris", "pembayaran", "transaksi")):
                if full not in deposit_urls and len(deposit_urls) < 3:
                    deposit_urls.append(full)
            if ".apk" in low_h or "play.google.com/store/apps" in full.lower():
                if full not in apk_links:
                    apk_links.append(full)

        # Read-only fetch of public deposit page if linked on homepage
        deposit_html = ""
        deposit_text = ""
        deposit_url_used = ""
        for durl in deposit_urls[:2]:
            try:
                async with session.get(
                    durl,
                    allow_redirects=True,
                    timeout=aiohttp.ClientTimeout(total=10),
                    headers={"User-Agent": USER_AGENT},
                ) as dresp:
                    if dresp.status == 200:
                        deposit_html = (await dresp.content.read(150_000)).decode("utf-8", errors="ignore")
                        deposit_text = BeautifulSoup(deposit_html, "html.parser").get_text(" ", strip=True)
                        deposit_url_used = str(dresp.url)
                        break
            except Exception:
                pass

        payments = _extract_public_payments(home_text + "\n" + deposit_text)
        # Scan candidate QRIS <img> tags via zxing-cpp + EMVCo TLV parser
        qr_imgs: list[str] = []
        for scan_html, base_u in ((deposit_html, deposit_url_used or final_url), (home_html, final_url)):
            if not scan_html:
                continue
            for img in BeautifulSoup(scan_html, "html.parser").find_all("img", src=True):
                src = str(img.get("src") or "").strip()
                alt = str(img.get("alt") or "").lower()
                if any(k in (src.lower() + " " + alt) for k in ("qris", "qr", "deposit", "bayar", "scan")):
                    if src.startswith("data:image/") and "base64," in src:
                        try:
                            raw_b = base64.b64decode(src.split("base64,", 1)[1])
                            for q in decode_qris_image_bytes(raw_b):
                                payments.append({"method": "QRIS", "detail": f"NMID {q['nmid'] or q['mpan']}", "account_name": q["merchant_name"], "notes": f"QR Decoded ({q['acquirer_guid'] or q['merchant_city']})"})
                        except Exception:
                            pass
                    elif not src.startswith("data:"):
                        qr_imgs.append(urljoin(base_u, src))
        for qurl in qr_imgs[:3]:
            try:
                async with session.get(qurl, timeout=aiohttp.ClientTimeout(total=6), headers={"User-Agent": USER_AGENT}) as qresp:
                    if qresp.status == 200:
                        for q in decode_qris_image_bytes(await qresp.content.read(300_000)):
                            payments.append({"method": "QRIS", "detail": f"NMID {q['nmid'] or q['mpan']}", "account_name": q["merchant_name"], "notes": f"QR Decoded ({q['acquirer_guid'] or q['merchant_city']})"})
            except Exception:
                pass

        redirect_attr = _extract_redirect_attribution(redirect_chain, home_html)

        # Favicon hash
        fav_hash = None
        fav_match = re.search(
            r'<link[^>]+rel=["\'][^"\']*icon[^"\']*["\'][^>]+href=["\']([^"\']+)["\']',
            home_html,
            re.I,
        )
        fav_url = urljoin(final_url, fav_match.group(1)) if fav_match else f"https://{dom}/favicon.ico"
        try:
            async with session.get(fav_url, timeout=aiohttp.ClientTimeout(total=6), headers={"User-Agent": USER_AGENT}) as fresp:
                if fresp.status == 200:
                    fbytes = await fresp.content.read(120_000)
                    if len(fbytes) >= 32:
                        fav_hash = favicon_mmh3(fbytes)
        except Exception:
            pass

        # Public DNS, TLS SAN, RDAP, crt.sh, urlscan/wayback permalink
        a_recs, ns_recs, tls_sans, rdap, crt_domains, urlscan_link, wayback_link = await asyncio.gather(
            asyncio.to_thread(_run_dig, dom, "A"),
            asyncio.to_thread(_run_dig, dom, "NS"),
            asyncio.to_thread(get_tls_san, dom),
            _fetch_rdap(session, dom),
            _fetch_crtsh_domains(session, dom),
            _fetch_urlscan_permalink(session, dom),
            _fetch_wayback_latest(session, dom),
        )
        asn_label, ip_abuse_email = await _fetch_ip_rdap(session, a_recs)

    # Combine cluster domains
    merged_cluster = sorted(
        {
            normalize_root_domain(x)
            for x in [*(cluster_members or []), *alt_links, *crt_domains]
            if normalize_root_domain(x)
            and normalize_root_domain(x) != dom
            and normalize_root_domain(x) not in SHARED_PLATFORMS
        }
    )

    # Capture timestamped screenshots (with URL + timestamp bar, compressed JPEG)
    screenshots: dict[str, str] = {}
    if take_screenshots and home_status == 200:
        home_saved = await asyncio.to_thread(
            capture_screenshot, final_url, screenshots_dir / "01_homepage.png", stamp_time=found_at
        )
        if home_saved:
            screenshots["homepage"] = str(home_saved)
        if deposit_url_used:
            dep_saved = await asyncio.to_thread(
                capture_screenshot, deposit_url_used, screenshots_dir / "02_deposit.png", stamp_time=found_at
            )
            if dep_saved:
                screenshots["deposit"] = str(dep_saved)

    evidence = {
        "seed_domain": dom,
        "found_at": found_at,
        "final_url": final_url,
        "urlscan_permalink": urlscan_link or wayback_link,
        "wayback_permalink": wayback_link,
        "asn": asn_label,
        "ip_abuse_email": ip_abuse_email,
        "redirect_attribution": redirect_attr,
        "http_status": home_status,
        "http_headers": {
            k: home_headers[k]
            for k in ("date", "content-type", "server", "cf-ray", "x-powered-by", "cache-control")
            if k in home_headers
        },
        "redirect_chain": redirect_chain,
        "title": title,
        "home_text_excerpt": home_text[:4000],
        "deposit_url": deposit_url_used,
        "deposit_text_excerpt": deposit_text[:3000],
        "matched_promos": matched_promos,
        "matched_legal": matched_legal,
        "favicon_mmh3": fav_hash,
        "trackers": trackers,
        "dns_a": a_recs,
        "dns_ns": ns_recs,
        "tls_sans": tls_sans[:15],
        "crtsh_domains": crt_domains,
        "rdap": rdap,
        "alt_mirrors": alt_links[:15],
        "apk_links": apk_links[:5],
        "payments_regex": payments,
        "cluster_domains": merged_cluster[:25],
        "screenshots": screenshots,
    }
    (out_dir / "evidence_raw.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")
    return evidence
