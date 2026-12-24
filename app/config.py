"""Configuration loader reading .env and environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def load_dotenv(env_path: Path | None = None) -> None:
    path = env_path or (ROOT_DIR / ".env")
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


@dataclass(frozen=True)
class Settings:
    openrouter_api_key: str
    deepseek_search_api_key: str
    deepseek_budget_usd: float
    tinyfish_api_key: str
    reporter_name: str
    reporter_contact: str
    searxng_url: str
    db_path: Path
    dynamic_dorks_path: Path
    http_concurrency: int
    ai_concurrency: int
    max_depth: int
    lease_timeout_min: int
    http_timeout_sec: int
    ai_timeout_sec: int


def get_settings() -> Settings:
    load_dotenv()
    db_raw = os.environ.get("QUEUE_DB_PATH") or str(ROOT_DIR / "queue.db")
    dorks_raw = os.environ.get("DYNAMIC_DORKS_PATH") or str(ROOT_DIR / "dorks_dynamic.txt")
    return Settings(
        openrouter_api_key=os.environ.get("OPENROUTER_API_KEY", ""),
        deepseek_search_api_key=(
            os.environ.get("DEEPSEEK_SEARCH_API_KEY", "") or os.environ.get("DEEPSEEK_API_KEY", "")
        ),
        deepseek_budget_usd=float(os.environ.get("DEEPSEEK_BUDGET_USD", "0.50")),
        tinyfish_api_key=os.environ.get("TINYFISH_API_KEY", ""),
        reporter_name=os.environ.get("REPORTER_NAME", ""),
        reporter_contact=os.environ.get("REPORTER_CONTACT", ""),
        searxng_url=(os.environ.get("SEARXNG_URL") or "http://127.0.0.1:8888").rstrip("/"),
        db_path=Path(db_raw),
        dynamic_dorks_path=Path(dorks_raw),
        http_concurrency=int(os.environ.get("HTTP_CONCURRENCY", "250")),
        ai_concurrency=int(os.environ.get("AI_CONCURRENCY", "100")),
        max_depth=int(os.environ.get("MAX_DEPTH", "2")),
        lease_timeout_min=int(os.environ.get("LEASE_TIMEOUT_MIN", "3")),
        http_timeout_sec=int(os.environ.get("HTTP_TIMEOUT_SEC", "8")),
        ai_timeout_sec=int(os.environ.get("AI_TIMEOUT_SEC", "25")),
    )
