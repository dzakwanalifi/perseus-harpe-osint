"""Unified, cross-engine compatible query matrix for SearXNG, TinyFish, and DeepSeek."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DorkSpec:
    query: str
    include_domains: str = ""
    recency_days: int = 0
    category: str = "slot"


# Clean base queries without engine-specific breakage (compatible across DDG, Bing, Yahoo, Mojeek, TinyFish, DeepSeek)
DORK_SPECS: list[DorkSpec] = [
    # Core slot & gacor Indo
    DorkSpec("slot gacor hari ini link alternatif", recency_days=7, category="slot"),
    DorkSpec("situs slot gacor depo 10k bet 200", recency_days=7, category="slot"),
    DorkSpec("rtp live hari ini pragmatic pg soft", recency_days=7, category="slot"),
    DorkSpec("garansi kekalahan 100 slot gacor daftar", category="slot"),
    DorkSpec("link alternatif slot88 maxwin terpercaya", category="slot"),
    DorkSpec("mahjong ways scatter hitam rtp gacor", recency_days=7, category="slot"),
    DorkSpec("slot server thailand gacor link resmi", category="slot"),
    DorkSpec("depo qris min depo 5000 slot gacor", category="slot"),
    DorkSpec("apk slot maxwin download login daftar", category="slot"),
    DorkSpec("slot demo pragmatic play anti rungkad", category="slot"),
    DorkSpec("zeus88 hoki88 rajawali88 login alternatif", category="slot"),
    DorkSpec("slot88 gacor maxwin x500 hari ini", recency_days=7, category="slot"),
    DorkSpec("daftar slot gacor bonus new member 100", category="slot"),
    DorkSpec("link vip slot gacor anti blokir nawala", category="slot"),
    DorkSpec("nolimit city hacksaw gaming slot gacor daftar", category="slot"),
    # Togel & lottery
    DorkSpec("togel online terpercaya hadiah 4d 10 juta", category="togel"),
    DorkSpec("syair togel hk sdy sgp prediksi hari ini", recency_days=7, category="togel"),
    DorkSpec("keluaran togel macau hongkong sidney live", recency_days=7, category="togel"),
    DorkSpec("bo togel resmi bet 100 perak", category="togel"),
    DorkSpec("toto 4d macau daftar login alternatif", category="togel"),
    DorkSpec("erek erek togel buku mimpi 4d bergambar", category="togel"),
    # Sportsbook, sabung ayam, poker, live casino
    DorkSpec("bandar bola mix parlay sbobet link alternatif", category="non_slot"),
    DorkSpec("sabung ayam online sv388 s128 daftar", category="non_slot"),
    DorkSpec("live casino baccarat roulette online daftar", category="non_slot"),
    DorkSpec("pkv games idn poker bandarqq link alternatif", category="non_slot"),
    DorkSpec("situs judi bola resmi parlay daftar", category="non_slot"),
    # Parasite SEO & site-builders (engine-adapted domain filters)
    DorkSpec("slot gacor link alternatif", include_domains="pages.dev,vercel.app,netlify.app,github.io", category="parasite"),
    DorkSpec("rtp slot daftar login", include_domains="blogspot.com,wordpress.com,webflow.io", category="parasite"),
    DorkSpec("slot gacor togel maxwin", include_domains="ac.id,sch.id,go.id", category="parasite"),
    DorkSpec("link alternatif slot gacor", include_domains="gitbook.io,notion.site,carrd.co,desty.page", category="parasite"),
    DorkSpec("slot88 rtp gacor", include_domains="telegra.ph,wixsite.com,firebaseapp.com", category="parasite"),
    # Indonesian phishing & illegal pinjol
    DorkSpec("klaim dana kaget verifikasi akun", recency_days=30, category="phishing"),
    DorkSpec("brimo livin mandiri blokir tarif", recency_days=30, category="phishing"),
    DorkSpec("pinjol cair cepat tanpa bi checking", category="phishing"),
    DorkSpec("bantuan sosial bpjs cek status daftar", recency_days=30, category="phishing"),
    DorkSpec("hadiah undian bank bri bca bni resmi", recency_days=30, category="phishing"),
]


def searxng_queries() -> list[str]:
    """Expand DORK_SPECS into clean queries compatible with DDG, Bing, Yahoo, and Mojeek."""
    out: list[str] = []
    for spec in DORK_SPECS:
        if not spec.include_domains:
            out.append(spec.query)
        else:
            for dom in spec.include_domains.split(","):
                dom = dom.strip()
                if dom:
                    out.append(f"site:{dom} {spec.query}")
    return out


def tinyfish_queries() -> list[tuple[str, str, int]]:
    """Return (query, include_domains, recency_minutes) tuples for TinyFish Search API."""
    return [(s.query, s.include_domains, s.recency_days * 1440) for s in DORK_SPECS]


def deepseek_queries() -> list[str]:
    """Format <=128-char DeepSeek Search API queries with lang:id and social exclusions."""
    out: list[str] = []
    for spec in DORK_SPECS:
        q = spec.query
        if spec.include_domains:
            first_two = [f"site:{d.strip()}" for d in spec.include_domains.split(",")[:2] if d.strip()]
            if first_two:
                q = f"{q} ({' OR '.join(first_two)})"
        else:
            q = f"{q} lang:id -site:youtube.com -site:facebook.com"
        out.append(q[:128])
    return out
