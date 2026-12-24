"""URL validator, canonical normalizer, and noise/utility filters."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

MAX_URL_LEN = 300
_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_DIM_PATH_RE = re.compile(r"^/\d{2,4}x\d{2,4}$")

NON_TARGET_HOSTS = (
    "pinterest.com", "id.pinterest.com", "instagram.com", "facebook.com", "fb.com",
    "twitter.com", "x.com", "youtube.com", "youtu.be", "tiktok.com", "wa.me",
    "whatsapp.com", "t.me", "telegram.me", "google.com", "googleapis.com",
    "gstatic.com", "cloudflare.com", "w3.org", "apple.com", "schema.org",
    "gravatar.com", "wp.com", "creativecommons.org", "wikipedia.org",
    "github.com", "githubusercontent.com", "linkedin.com", "reddit.com",
    "medium.com", "quora.com",
    "forms.gle", "docs.google.com", "drive.google.com", "blogger.com",
    "redbubble.com", "lc.chat", "telemetr.io", "textise.net", "demoslot.com",
    "kompas.com", "detik.com", "tribunnews.com", "cnnindonesia.com",
    "cnbcindonesia.com", "liputan6.com", "kumparan.com", "tempo.co",
    "antaranews.com", "tirto.id", "katadata.co.id", "suara.com",
    "merdeka.com", "okezone.com", "sindonews.com", "viva.co.id",
    "republika.co.id", "kominfo.go.id", "komdigi.go.id", "ojk.go.id",
    "doi.org", "dx.doi.org",
)

MULTI_PATH_AGGREGATORS = (
    "heylink.me", "linktr.ee", "s.id", "linklist.bio", "bio.site",
    "ayuk.link", "awclink.me", "taplink.cc", "bio.link",
)

SKIP_HOSTS_ON_HARVEST = NON_TARGET_HOSTS + (
    "linktr.ee", "heylink.me", "awclink.me", "bio.link", "taplink.cc",
    "linktr-static", "ugc.production.linktr.ee", "assets.production.linktr.ee",
    "cdn.", "fonts.",
)

SKIP_EXTS = (
    ".js", ".css", ".png", ".jpg", ".jpeg", ".webp", ".svg",
    ".ico", ".woff", ".woff2", ".gif", ".ttf", ".eot", ".mp4", ".mp3", ".pdf", ".xml",
    ".apk", ".zip", ".rar", ".7z", ".exe", ".dmg", ".webmanifest", ".json", ".rss", ".atom",
)

NOISY_INTERNAL_PATHS = (
    "/web/banner",
    "/web/load_content",
    "/web/complain",
    "/cdn-cgi/",
    "/wp-content/",
    "/wp-includes/",
    "/assets/",
    "/static/",
    "/persyaratan",
    "/tentang",
    "/privacy",
    "/terms",
    "/about",
    "/contact",
    "/faq",
    "/hubungi",
    "/syarat",
    "/kebijakan",
    "/desktop/slots/",
    "/promo",
    "/feeds/",
    "/feed",
    "/rss",
    "/wp-json/",
    "/xmlrpc",
    "/comments/",
    "/oembed",
    "/author/",
    "/tag/",
    "/forgot_password",
    "/search",
)


def normalize_url(raw: str) -> tuple[str | None, str | None]:
    """Validate and canonicalize URL into a stable deduplication key."""
    if not raw or not isinstance(raw, str):
        return None, "empty"
    url = raw.strip()
    if not url:
        return None, "empty"
    if len(url) > MAX_URL_LEN:
        return None, "exceeds_300_chars"

    candidate = url if "://" in url else f"https://{url}"
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None, "invalid_url"

    if parsed.scheme.lower() not in ("http", "https"):
        return None, "invalid_scheme"
    if parsed.username is not None or parsed.password is not None:
        return None, "has_credentials"
    try:
        if parsed.port is not None:
            return None, "has_port"
    except ValueError:
        return None, "invalid_port"

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(".localhost"):
        return None, "localhost"

    try:
        ipaddress.ip_address(host)
        return None, "ip_address"
    except ValueError:
        pass

    if host.startswith("www."):
        host = host[4:]

    if not _DOMAIN_RE.match(host):
        return None, "invalid_domain"

    path = (parsed.path or "").rstrip("/")
    canonical = f"{host}{path}" if path else host
    return canonical, None


def is_useful_candidate(canonical: str, *, for_harvest: bool = False) -> bool:
    """Filter out static assets, noisy internal sub-endpoints, and major non-target platforms."""
    host, _, path = canonical.partition("/")
    blocked_hosts = SKIP_HOSTS_ON_HARVEST if for_harvest else NON_TARGET_HOSTS
    if any(h == host or host.endswith("." + h) or (h.endswith(".") and h in host) for h in blocked_hosts):
        return False

    if "//" in canonical:
        return False

    low_path = ("/" + path).lower() if path else ""
    if low_path and _DIM_PATH_RE.match(low_path):
        return False
    if any(low_path.endswith(ext) for ext in SKIP_EXTS):
        return False
    if any(seg in low_path for seg in NOISY_INTERNAL_PATHS):
        return False
    return True
