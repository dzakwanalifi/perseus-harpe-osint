"""Abuse report drafter for registrar, hosting/ASN, Cloudflare, and Komdigi TrustPositif."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class TakedownDraft(BaseModel):
    channel: Literal["registrar", "hosting", "cloudflare", "komdigi"]
    recipient: str
    subject: str
    body: str
    seed_domain: str
    evidence_sha256: str
    reproducible_urls: list[str] = Field(default_factory=list)


def draft_abuse_reports(evidence_raw_path: Path, *, reporter_name: str, contact: str) -> list[TakedownDraft]:
    """Generate structured, audit-ready abuse notices from evidence_raw.json (never auto-sends)."""
    ev = json.loads(evidence_raw_path.read_text(encoding="utf-8"))
    dom = ev["seed_domain"]
    final_url = ev.get("final_url") or f"https://{dom}/"
    ips = ", ".join(ev.get("dns_a") or []) or "N/A"
    ns = ", ".join(ev.get("dns_ns") or []) or "N/A"
    found_at = ev.get("found_at") or ""
    rdap = ev.get("rdap") or {}
    cluster = ev.get("cluster_domains") or []
    promos = ", ".join(ev.get("matched_promos") or []) or "illegal online gambling"
    sha = hashlib.sha256(json.dumps(ev, sort_keys=True).encode("utf-8")).hexdigest()

    urls = [final_url]
    if ev.get("deposit_url"):
        urls.append(ev["deposit_url"])

    drafts: list[TakedownDraft] = []
    reg_email = rdap.get("abuse_email") or "(registrar abuse contact not found - check WHOIS)"
    drafts.append(
        TakedownDraft(
            channel="registrar",
            recipient=reg_email,
            subject=f"[Abuse Report] Illegal Online Gambling Network — {dom} ({len(cluster) + 1} domains)",
            body=(
                f"Dear {rdap.get('registrar') or 'Registrar'} Abuse Team,\n\n"
                f"We are reporting {dom} (and {len(cluster)} linked domains) for operating illegal Indonesian "
                f"online gambling (violating Indonesian Law UU ITE & anti-gambling regulations).\n\n"
                f"Observed Evidence ({found_at}):\n"
                f"- Active URL: {final_url} (HTTP {ev.get('http_status')})\n"
                f"- Title: {ev.get('title')}\n"
                f"- DNS A: {ips} | NS: {ns}\n"
                f"- Observed Indicators: {promos}\n"
                f"- Linked Cluster Domains: {', '.join(cluster[:10])}\n"
                f"- Evidence Bundle SHA-256: {sha}\n\n"
                f"Please investigate and suspend the domain/account per your Acceptable Use Policy.\n\n"
                f"Regards,\n{reporter_name} ({contact})"
            ),
            seed_domain=dom,
            evidence_sha256=sha,
            reproducible_urls=urls,
        )
    )

    host_email = ev.get("ip_abuse_email") or ""
    if host_email:
        drafts.append(
            TakedownDraft(
                channel="hosting",
                recipient=host_email,
                subject=f"[Abuse Report] Illegal Gambling Hosting on IP {ips} — {dom}",
                body=(
                    f"Dear Hosting/ASN Abuse Desk,\n\n"
                    f"IP(s) {ips} are serving illegal Indonesian online gambling content on {dom}.\n"
                    f"URL: {final_url} | Observed: {found_at} | SHA-256: {sha}\n\n"
                    f"Regards,\n{reporter_name} ({contact})"
                ),
                seed_domain=dom,
                evidence_sha256=sha,
                reproducible_urls=urls,
            )
        )

    drafts.append(
        TakedownDraft(
            channel="komdigi",
            recipient="aduankonten@kominfo.go.id / https://aduankonten.id / WA 0811-922-4545",
            subject=f"Laporan Situs Judi Online Aktif — {dom} (Klaster {len(cluster) + 1} Domain)",
            body=(
                f"Yth. Tim Aduan Konten Komdigi / TrustPositif,\n\n"
                f"Mohon pemblokiran terhadap situs judi online aktif berikut:\n"
                f"- Domain utama: {dom} ({final_url})\n"
                f"- Judul situs: {ev.get('title')}\n"
                f"- Waktu verifikasi: {found_at}\n"
                f"- IP / NS: {ips} / {ns}\n"
                f"- Domain terkait dalam klaster ({len(cluster)}): {', '.join(cluster[:10])}\n"
                f"- SHA-256 Paket Bukti: {sha}\n\n"
                f"Pelapor: {reporter_name} ({contact})"
            ),
            seed_domain=dom,
            evidence_sha256=sha,
            reproducible_urls=urls,
        )
    )
    return drafts
