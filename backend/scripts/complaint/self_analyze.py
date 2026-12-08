# -*- coding: utf-8 -*-
"""AI 主体本地语义识别批量入口（默认 dry_run，--apply 才写库）。

近一个月全量：
  python scripts/complaint/self_analyze.py --days 30 --apply
"""
from __future__ import annotations

import argparse
import json
from typing import Optional, Sequence

from db.base import SessionLocal
from services.complaint.self_analysis import run_self_analysis, stats


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="投诉工单真实问题 AI 主体本地全量识别")
    ap.add_argument("--days", type=int, default=30, help="近 N 天（默认 30）")
    ap.add_argument("--since", default=None, help="显式起始日期，优先于 --days")
    ap.add_argument("--ticket-no", default=None, help="只分析单号")
    ap.add_argument("--all", action="store_true", help="全表（忽略时间范围）")
    ap.add_argument("--force", action="store_true", help="覆盖已识别单")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--apply", action="store_true", help="写库；默认 dry_run")
    ap.add_argument("--stats", action="store_true", help="只看落库统计")
    args = ap.parse_args(argv)

    with SessionLocal() as db:
        if args.stats:
            print(json.dumps(stats(db), ensure_ascii=False, indent=2))
            return 0
        since = None if args.all else (args.since or f"--days={args.days}")
        if since and since.startswith("--days="):
            from services.complaint.self_analysis import recent_since
            since = recent_since(args.days)
        res = run_self_analysis(
            db, since=since, ticket_no=args.ticket_no, force=args.force,
            apply=args.apply, limit=args.limit,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
