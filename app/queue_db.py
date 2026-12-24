"""Resumable SQLite WAL durable queue with smart auto-retry and atomic lease claims."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from app.normalizer import MULTI_PATH_AGGREGATORS, is_useful_candidate, normalize_url

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS queue_urls (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key   TEXT NOT NULL UNIQUE,
    raw_url         TEXT NOT NULL,
    final_url       TEXT,
    source          TEXT NOT NULL,
    parent_id       INTEGER,
    depth           INTEGER NOT NULL DEFAULT 0,
    priority        INTEGER NOT NULL DEFAULT 50,
    status          TEXT NOT NULL DEFAULT 'queued',
    claimed_by      TEXT,
    claimed_at      DATETIME,
    retry_count     INTEGER NOT NULL DEFAULT 0,
    max_retries     INTEGER NOT NULL DEFAULT 3,
    next_retry_at   DATETIME,
    last_error      TEXT,
    http_status     INTEGER,
    search_title    TEXT,
    search_snippet  TEXT,
    title           TEXT,
    meta_desc       TEXT,
    text_snippet    TEXT,
    decision_model  TEXT,
    illegal_prob    REAL,
    category        TEXT,
    pivoted         INTEGER NOT NULL DEFAULT 0,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
    submitted_at    DATETIME
);

CREATE INDEX IF NOT EXISTS idx_queue_work
    ON queue_urls(status, next_retry_at, priority DESC, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_queue_pivot
    ON queue_urls(status, pivoted, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_queue_updated
    ON queue_urls(updated_at DESC);
"""

BACKOFF_SECONDS = (10, 30, 120)


def get_conn(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA cache_size=-64000;")
    conn.execute("PRAGMA mmap_size=2684354560;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    return conn


def init_db(db_path: Path) -> None:
    with get_conn(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.executescript(SCHEMA_SQL)


def enqueue_many(
    db_path: Path,
    items: list[dict[str, Any]],
    *,
    default_source: str,
    default_priority: int = 50,
    max_depth: int = 2,
    for_harvest: bool = False,
) -> dict[str, int]:
    """Normalize, filter, and INSERT OR IGNORE items into the queue."""
    inserted = 0
    duplicates = 0
    skipped = 0

    with get_conn(db_path) as conn:
        for it in items:
            raw = str(it.get("url") or "").strip()
            depth = int(it.get("depth", 0))
            if depth > max_depth:
                skipped += 1
                continue
            canon, err = normalize_url(raw)
            if err or not canon or not is_useful_candidate(canon, for_harvest=for_harvest):
                skipped += 1
                continue

            cur = conn.execute(
                """
                INSERT OR IGNORE INTO queue_urls
                    (canonical_key, raw_url, source, parent_id, depth, priority, search_title, search_snippet)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    canon,
                    f"https://{canon}",
                    str(it.get("source") or default_source),
                    it.get("parent_id"),
                    depth,
                    int(it.get("priority", default_priority)),
                    (it.get("search_title") or "")[:250],
                    (it.get("search_snippet") or "")[:600],
                ),
            )
            if cur.rowcount == 1:
                inserted += 1
            else:
                duplicates += 1

    return {"inserted": inserted, "duplicates": duplicates, "skipped": skipped}


def claim_batch(
    db_path: Path,
    *,
    worker_id: str,
    from_status: str,
    to_status: str,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Atomically claim eligible rows (respecting retry backoff) for a worker."""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        rows = conn.execute(
            """
            SELECT * FROM queue_urls
            WHERE status = ?
              AND (next_retry_at IS NULL OR next_retry_at <= CURRENT_TIMESTAMP)
            ORDER BY priority DESC, created_at DESC
            LIMIT ?
            """,
            (from_status, limit),
        ).fetchall()
        if not rows:
            conn.commit()
            return []
        ids = [r["id"] for r in rows]
        ph = ",".join("?" for _ in ids)
        conn.execute(
            f"""
            UPDATE queue_urls
            SET status = ?, claimed_by = ?, claimed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE id IN ({ph}) AND status = ?
            """,
            [to_status, worker_id, *ids, from_status],
        )
        conn.commit()
        return [dict(r) for r in rows]


def mark_probed(
    db_path: Path,
    row_id: int,
    *,
    final_url: str,
    http_status: int,
    title: str,
    meta_desc: str,
    text_snippet: str,
) -> None:
    mark_probed_many(db_path, [(final_url[:300], http_status, title[:200], meta_desc[:300], text_snippet[:2000], row_id)])


def mark_probed_many(db_path: Path, items: list[tuple[str, int, str, str, str, int]]) -> None:
    """Batch update probed rows: [(final_url, http_status, title, meta_desc, text_snippet, row_id), ...]."""
    if not items:
        return
    with get_conn(db_path) as conn:
        conn.executemany(
            """
            UPDATE queue_urls
            SET status = 'probed',
                final_url = ?,
                http_status = ?,
                title = ?,
                meta_desc = ?,
                text_snippet = ?,
                claimed_by = NULL,
                claimed_at = NULL,
                last_error = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            items,
        )


def mark_decided(
    db_path: Path,
    row_id: int,
    *,
    status: str,
    model: str,
    illegal_prob: float,
    category: str,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """
            UPDATE queue_urls
            SET status = ?,
                decision_model = ?,
                illegal_prob = ?,
                category = ?,
                claimed_by = NULL,
                claimed_at = NULL,
                last_error = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (status, model, illegal_prob, category, row_id),
        )


def schedule_retry(
    db_path: Path,
    row_id: int,
    *,
    fallback_status: str,
    error: str,
    permanent: bool = False,
) -> str:
    """Smart auto-retry with exponential backoff; permanent errors go straight to dead."""
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT retry_count, max_retries FROM queue_urls WHERE id = ?", (row_id,)
        ).fetchone()
        if not row:
            return "missing"
        rc = int(row["retry_count"])
        mr = int(row["max_retries"])

        if permanent or rc >= mr:
            conn.execute(
                """
                UPDATE queue_urls
                SET status = 'dead',
                    last_error = ?,
                    claimed_by = NULL,
                    claimed_at = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (error[:250], row_id),
            )
            return "dead"

        delay = BACKOFF_SECONDS[min(rc, len(BACKOFF_SECONDS) - 1)]
        conn.execute(
            """
            UPDATE queue_urls
            SET status = ?,
                retry_count = retry_count + 1,
                next_retry_at = datetime('now', ?),
                last_error = ?,
                claimed_by = NULL,
                claimed_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (fallback_status, f"+{delay} seconds", error[:250], row_id),
        )
        return "requeued"


def reap_stale_leases(db_path: Path, timeout_minutes: int = 3) -> dict[str, int]:
    """Recover crashed/interrupted workers by releasing expired leases."""
    modifier = f"-{timeout_minutes} minutes"
    with get_conn(db_path) as conn:
        c1 = conn.execute(
            """
            UPDATE queue_urls
            SET status = 'queued', claimed_by = NULL, claimed_at = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE status = 'probing' AND claimed_at < datetime('now', ?)
            """,
            (modifier,),
        ).rowcount
        c2 = conn.execute(
            """
            UPDATE queue_urls
            SET status = 'probed', claimed_by = NULL, claimed_at = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE status = 'deciding' AND claimed_at < datetime('now', ?)
            """,
            (modifier,),
        ).rowcount
    return {"probing_reclaimed": c1, "deciding_reclaimed": c2}


def claim_unpivoted_valid(db_path: Path, limit: int = 25) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        rows = conn.execute(
            """
            SELECT * FROM queue_urls
            WHERE status = 'valid_ready' AND pivoted = 0
            ORDER BY priority DESC, illegal_prob DESC, created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        if not rows:
            conn.commit()
            return []
        ids = [r["id"] for r in rows]
        ph = ",".join("?" for _ in ids)
        conn.execute(
            f"UPDATE queue_urls SET pivoted = 1, updated_at = CURRENT_TIMESTAMP WHERE id IN ({ph})",
            ids,
        )
        conn.commit()
        return [dict(r) for r in rows]


def get_stats(db_path: Path, *, verbose: bool = False) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        by_status = {
            r["status"]: r["cnt"]
            for r in conn.execute("SELECT status, COUNT(*) AS cnt FROM queue_urls GROUP BY status").fetchall()
        }
        total = sum(by_status.values())
        unpivoted = conn.execute(
            "SELECT COUNT(*) FROM queue_urls WHERE status = 'valid_ready' AND pivoted = 0"
        ).fetchone()[0]
        result: dict[str, Any] = {"total": total, "by_status": by_status, "unpivoted_valid": unpivoted}
        if verbose:
            result["claimed"] = [
                {"status": r["status"], "claimed_by": r["claimed_by"], "count": r["cnt"]}
                for r in conn.execute(
                    "SELECT status, claimed_by, COUNT(*) AS cnt FROM queue_urls WHERE claimed_by IS NOT NULL GROUP BY status, claimed_by"
                ).fetchall()
            ]
            result["recent_10m"] = [
                {"status": r["status"], "actor": r["actor"], "count": r["cnt"]}
                for r in conn.execute(
                    """
                    SELECT status, COALESCE(decision_model, source) AS actor, COUNT(*) AS cnt
                    FROM queue_urls
                    WHERE updated_at >= datetime('now', '-10 minutes')
                    GROUP BY status, actor
                    ORDER BY cnt DESC
                    """
                ).fetchall()
            ]
            result["valid_by_source"] = {
                r["source"]: r["cnt"]
                for r in conn.execute(
                    "SELECT source, COUNT(*) AS cnt FROM queue_urls WHERE status = 'valid_ready' GROUP BY source ORDER BY cnt DESC"
                ).fetchall()
            }
            result["latest_valid"] = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT id, canonical_key, decision_model, round(illegal_prob, 3) AS prob, updated_at
                    FROM queue_urls
                    WHERE status = 'valid_ready'
                    ORDER BY updated_at DESC
                    LIMIT 5
                    """
                ).fetchall()
            ]
    return result


def export_batches(
    db_path: Path,
    *,
    batch_size: int = 20,
    max_per_host: int = 1,
    http200_only: bool = False,
    mark_submitted: bool = False,
) -> list[list[str]]:
    """Export valid_ready URLs into 20-link batches: HTTP 200 first, diversified per host."""
    where_extra = "AND http_status = 200" if http200_only else ""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT id, canonical_key, http_status
            FROM queue_urls
            WHERE status = 'valid_ready' {where_extra}
            ORDER BY (CASE WHEN http_status = 200 THEN 1 ELSE 0 END) DESC,
                     illegal_prob DESC, priority DESC, created_at DESC
            """
        ).fetchall()

        selected_ids: list[int] = []
        urls: list[str] = []
        host_counts: dict[str, int] = {}
        for r in rows:
            ck = r["canonical_key"]
            if not is_useful_candidate(ck):
                continue
            host = ck.split("/")[0]
            is_agg = any(host == agg or host.endswith("." + agg) for agg in MULTI_PATH_AGGREGATORS)
            if max_per_host > 0 and not is_agg:
                cnt = host_counts.get(host, 0)
                if cnt >= max_per_host:
                    continue
                host_counts[host] = cnt + 1
            selected_ids.append(r["id"])
            urls.append(f"https://{ck}")

        if mark_submitted and selected_ids:
            ph = ",".join("?" for _ in selected_ids)
            conn.execute(
                f"UPDATE queue_urls SET status = 'submitted', submitted_at = CURRENT_TIMESTAMP WHERE id IN ({ph})",
                selected_ids,
            )
    return [urls[i : i + batch_size] for i in range(0, len(urls), batch_size)]


def _chunked_ids(ids: list[int], size: int = 500):
    for i in range(0, len(ids), size):
        yield ids[i : i + size]


def cleanup_valid_ready(db_path: Path, *, requeue_suspicious: bool = False) -> dict[str, int]:
    """Audit existing valid_ready rows: prune normalizer/dead-page noise and optionally re-queue suspicious ones."""
    dead_statuses = (400, 402, 404, 406, 410, 451)
    dead_markers = (
        "blocked account - linktree",
        "this website has been disabled",
        "account suspended",
        "domain for sale",
        "buy this domain",
    )

    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, canonical_key, http_status, illegal_prob, title, search_title, text_snippet
            FROM queue_urls
            WHERE status = 'valid_ready'
            """
        ).fetchall()

        reject_ids: list[int] = []
        dead_ids: list[int] = []
        requeue_ids: list[int] = []

        for r in rows:
            ck = r["canonical_key"]
            if not is_useful_candidate(ck):
                reject_ids.append(r["id"])
                continue

            http_status = r["http_status"]
            combined = " ".join(
                [(r["title"] or ""), (r["search_title"] or ""), (r["text_snippet"] or "")[:400]]
            ).lower()
            if http_status in dead_statuses or any(m in combined for m in dead_markers):
                dead_ids.append(r["id"])
                continue

            if requeue_suspicious:
                prob = float(r["illegal_prob"] or 0.0)
                title_len = len((r["title"] or "").strip())
                if prob < 0.80 or (http_status != 200 and prob < 0.88) or (title_len < 5 and prob < 0.88):
                    requeue_ids.append(r["id"])

        for chunk in _chunked_ids(reject_ids):
            ph = ",".join("?" for _ in chunk)
            conn.execute(
                f"""
                UPDATE queue_urls
                SET status = 'rejected',
                    decision_model = 'cleanup-normalizer',
                    illegal_prob = 0.0,
                    category = 'legitimate_or_news',
                    updated_at = CURRENT_TIMESTAMP
                WHERE id IN ({ph})
                """,
                chunk,
            )

        for chunk in _chunked_ids(dead_ids):
            ph = ",".join("?" for _ in chunk)
            conn.execute(
                f"""
                UPDATE queue_urls
                SET status = 'dead',
                    decision_model = 'cleanup-dead',
                    illegal_prob = 0.0,
                    category = 'dead_or_parked',
                    updated_at = CURRENT_TIMESTAMP
                WHERE id IN ({ph})
                """,
                chunk,
            )

        for chunk in _chunked_ids(requeue_ids):
            ph = ",".join("?" for _ in chunk)
            conn.execute(
                f"""
                UPDATE queue_urls
                SET status = 'probed',
                    claimed_by = NULL,
                    claimed_at = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id IN ({ph})
                """,
                chunk,
            )

    kept = len(rows) - len(reject_ids) - len(dead_ids) - len(requeue_ids)
    return {
        "scanned": len(rows),
        "rejected_by_normalizer": len(reject_ids),
        "marked_dead": len(dead_ids),
        "requeued_to_probed": len(requeue_ids),
        "kept_valid_ready": kept,
    }
