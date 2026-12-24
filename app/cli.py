"""Command-line interface for the Perseus Harpe queue, evidence and reporting tools."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.queue_db import claim_batch, cleanup_valid_ready, enqueue_many, export_batches, get_conn, get_stats, init_db, mark_decided, reap_stale_leases
from app.svc_pivoter import extract_brand


def main() -> None:
    parser = argparse.ArgumentParser(description="Perseus Harpe: find, cluster and report illegal gambling sites")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="Initialize SQLite WAL queue database")
    p_stats = sub.add_parser("stats", help="Show live queue counts by status")
    p_stats.add_argument("-v", "--verbose", action="store_true", help="Include claimed, recent 10m activity, source breakdown, and latest valid_ready")
    sub.add_parser("reap", help="Reclaim expired worker leases immediately")

    p_add = sub.add_parser("add", help="Add URLs (from args or stdin) into shared queue")
    p_add.add_argument("urls", nargs="*")
    p_add.add_argument("--source", default="manual")
    p_add.add_argument("--priority", type=int, default=90)

    p_cb = sub.add_parser("claim-borderline", help="Claim borderline URLs for manual review")
    p_cb.add_argument("--worker", default="reviewer")
    p_cb.add_argument("--limit", type=int, default=10)

    p_mk = sub.add_parser("mark", help="Mark a reviewed URL as valid_ready or rejected")
    p_mk.add_argument("--id", type=int, required=True)
    p_mk.add_argument("--status", choices=["valid_ready", "rejected", "dead"], required=True)
    p_mk.add_argument("--category", default="illegal_indo")
    p_mk.add_argument("--prob", type=float, default=0.95)
    p_mk.add_argument("--model", default="manual")

    p_exp = sub.add_parser("export-batches", help="Export valid_ready URLs in 20-link batches")
    p_exp.add_argument("--batch-size", type=int, default=20)
    p_exp.add_argument("--max-per-host", type=int, default=1, help="Max URLs per host (0=unlimited; aggregators exempt)")
    p_exp.add_argument("--http200-only", action="store_true")
    p_exp.add_argument("--out-dir", default="")
    p_exp.add_argument("--mark-submitted", action="store_true")

    p_ev = sub.add_parser("evolve-dorks", help="Extract fresh brands from valid_ready & hot-reload dorks_dynamic.txt")
    p_ev.add_argument("--limit", type=int, default=100)

    p_clean = sub.add_parser("cleanup-valid", help="Audit valid_ready against updated normalizer & dead-page rules")
    p_clean.add_argument("--requeue-suspicious", action="store_true", help="Move low-prob / non-200 / empty-title rows back to probed")

    p_fc = sub.add_parser("find-clusters", help="Scan valid_ready root domains and group multi-signal operator clusters")
    p_fc.add_argument("--limit", type=int, default=150)
    p_fc.add_argument("--concurrency", type=int, default=30)
    p_fc.add_argument("--out", default="clusters.json")

    p_ce = sub.add_parser("collect-evidence", help="Collect public, read-only evidence for one domain")
    p_ce.add_argument("domain")
    p_ce.add_argument("--out-dir", default="evidence")
    p_ce.add_argument("--cluster-file", default="", help="Output of find-clusters, to include linked domains")
    p_ce.add_argument("--no-screenshots", action="store_true")

    p_da = sub.add_parser("draft-abuse", help="Generate registrar/hosting/Komdigi abuse report drafts from evidence_raw.json")
    p_da.add_argument("evidence_raw")
    p_da.add_argument("--out", default="")

    p_vt = sub.add_parser("verify-takedown", help="Check DoH NXDOMAIN/SERVFAIL & HTTP suspension after reporting")
    p_vt.add_argument("domains", nargs="+")

    args = parser.parse_args()
    s = get_settings()

    if args.cmd == "init":
        init_db(s.db_path)
        print(f"Initialized DB at {s.db_path}")
    elif args.cmd == "stats":
        init_db(s.db_path)
        print(json.dumps(get_stats(s.db_path, verbose=args.verbose), indent=2))
    elif args.cmd == "reap":
        print(json.dumps(reap_stale_leases(s.db_path, timeout_minutes=s.lease_timeout_min)))
    elif args.cmd == "add":
        init_db(s.db_path)
        raw_urls = list(args.urls)
        if not raw_urls and not sys.stdin.isatty():
            raw_urls = [line.strip() for line in sys.stdin if line.strip()]
        items = [{"url": u, "source": args.source, "priority": args.priority} for u in raw_urls]
        print(json.dumps(enqueue_many(s.db_path, items, default_source=args.source, default_priority=args.priority)))
    elif args.cmd == "claim-borderline":
        rows = claim_batch(s.db_path, worker_id=args.worker, from_status="borderline", to_status="deciding", limit=args.limit)
        print(json.dumps(rows, indent=2))
    elif args.cmd == "mark":
        mark_decided(s.db_path, args.id, status=args.status, model=args.model, illegal_prob=args.prob, category=args.category)
        print(f"Updated id={args.id} -> {args.status}")
    elif args.cmd == "export-batches":
        batches = export_batches(
            s.db_path,
            batch_size=args.batch_size,
            max_per_host=args.max_per_host,
            http200_only=args.http200_only,
            mark_submitted=args.mark_submitted,
        )
        print(f"Total batches ({args.batch_size}/batch): {len(batches)}")
        if args.out_dir:
            out_p = Path(args.out_dir)
            out_p.mkdir(parents=True, exist_ok=True)
            for idx, b in enumerate(batches, 1):
                (out_p / f"batch_{idx:04d}.txt").write_text("\n".join(b) + "\n", encoding="utf-8")
            print(f"Written batch files to {out_p}")
        else:
            for idx, b in enumerate(batches, 1):
                print(f"--- Batch {idx} ({len(b)}) ---")
                print("\n".join(b))
    elif args.cmd == "evolve-dorks":
        init_db(s.db_path)
        with get_conn(s.db_path) as conn:
            rows = conn.execute(
                """
                SELECT canonical_key, COALESCE(title, search_title, '') AS t
                FROM queue_urls
                WHERE status = 'valid_ready'
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (args.limit,),
            ).fetchall()
        existing = set()
        if s.dynamic_dorks_path.exists():
            existing = {
                ln.strip()
                for ln in s.dynamic_dorks_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            }
        added: list[str] = []
        for r in rows:
            brand = extract_brand(r["canonical_key"], r["t"])
            if not brand:
                continue
            for entry in (f'urlscan:page.title:"{brand}"', f"{brand} link alternatif OR daftar"):
                if entry not in existing and entry not in added:
                    added.append(entry)
        if added:
            with s.dynamic_dorks_path.open("a", encoding="utf-8") as f:
                if s.dynamic_dorks_path.stat().st_size == 0:
                    f.write("# Dynamic dorks auto-generated by evolve-dorks (hot-reloaded by svc_urlscan & svc_searxng)\n")
                for entry in added:
                    f.write(entry + "\n")
        print(json.dumps({"scanned_valid": len(rows), "added_dorks": len(added), "file": str(s.dynamic_dorks_path)}))
    elif args.cmd == "cleanup-valid":
        init_db(s.db_path)
        print(json.dumps(cleanup_valid_ready(s.db_path, requeue_suspicious=args.requeue_suspicious), indent=2))
    elif args.cmd == "find-clusters":
        import asyncio
        from app.dossier_cluster import discover_clusters

        init_db(s.db_path)
        clusters = asyncio.run(discover_clusters(s.db_path, scan_limit=args.limit, concurrency=args.concurrency))
        out_p = Path(args.out)
        out_p.write_text(json.dumps(clusters, indent=2, ensure_ascii=False), encoding="utf-8")
        summary = [
            {
                "seed_domain": c["seed_domain"],
                "size": c["size"],
                "signal_classes": c["signal_classes"],
                "top_favicons": c["top_favicons"],
                "top_trackers": c["top_trackers"],
                "sample_members": c["members"][:6],
            }
            for c in clusters[:15]
        ]
        print(json.dumps({"total_clusters": len(clusters), "out_file": str(out_p), "top_15": summary}, indent=2, ensure_ascii=False))
    elif args.cmd == "collect-evidence":
        import asyncio
        from app.dossier_cluster import normalize_root_domain
        from app.dossier_enricher import enrich_seed_domain

        target = normalize_root_domain(args.domain)
        if not target:
            parser.error(f"invalid domain: {args.domain}")
        members: list[str] = []
        if args.cluster_file:
            for c in json.loads(Path(args.cluster_file).read_text(encoding="utf-8")):
                if c.get("seed_domain") == target or target in (c.get("members") or []):
                    members = c.get("members") or []
                    break
        out_dir = Path(args.out_dir) / target
        ev = asyncio.run(
            enrich_seed_domain(target, out_dir=out_dir, cluster_members=members, take_screenshots=not args.no_screenshots)
        )
        print(json.dumps({
            "domain": target,
            "http_status": ev["http_status"],
            "title": ev["title"],
            "cluster_size": len(ev["cluster_domains"]) + 1,
            "evidence_file": str(out_dir / "evidence_raw.json"),
        }, indent=2, ensure_ascii=False))
    elif args.cmd == "draft-abuse":
        from app.abuse_drafter import draft_abuse_reports

        if not s.reporter_name or not s.reporter_contact:
            parser.error("set REPORTER_NAME and REPORTER_CONTACT in .env first")
        drafts = [d.model_dump() for d in draft_abuse_reports(Path(args.evidence_raw), reporter_name=s.reporter_name, contact=s.reporter_contact)]
        txt = json.dumps(drafts, indent=2, ensure_ascii=False)
        if args.out:
            Path(args.out).write_text(txt, encoding="utf-8")
        print(txt)
    elif args.cmd == "verify-takedown":
        import asyncio
        import aiohttp
        from app.takedown_verifier import verify_post_report_status

        async def _run_vt() -> list[dict[str, Any]]:
            async with aiohttp.ClientSession() as sess:
                res = await asyncio.gather(*(verify_post_report_status(sess, d) for d in args.domains))
                return [r.model_dump() for r in res]

        print(json.dumps(asyncio.run(_run_vt()), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
