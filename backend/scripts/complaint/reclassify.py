# -*- coding: utf-8 -*-
"""v4.3 存量重跑：只换归并键，不重新调 LLM、不覆盖原文证据。默认 dry_run。"""
from __future__ import annotations
import argparse, hashlib, json
from collections import Counter, defaultdict
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import text
from db.base import SessionLocal
from constants import complaint_problem as P
from services.complaint.problem_class import class_key, extract_elements


def _j(v):
    return json.dumps(v or [], ensure_ascii=False)


def plan(db):
    pts = db.execute(text(
        "SELECT ticket_no, point, anchors_json FROM pmwb_complaint_problem_point "
        "WHERE status='ok' AND point IS NOT NULL AND point<>''"
    )).fetchall()
    gates = {r[0]: r[1] for r in db.execute(text("SELECT ticket_no,class_no FROM pmwb_complaint_problem_gate"))}
    old_class_cnt = {r[0]: int(r[1] or 0) for r in db.execute(
        text("SELECT class_no,ticket_cnt FROM pmwb_complaint_problem_class"))}

    buckets = defaultdict(list)
    for no, point, anchors_json in pts:
        try:
            anchors = json.loads(anchors_json or "[]")
        except Exception:
            anchors = []
        el = extract_elements({"point": point or "", "anchors": anchors})
        if not el.get("object") or not el.get("failure"):
            continue
        buckets[class_key(el)].append((no, el))

    result = []
    for key, members in buckets.items():
        votes = Counter(gates.get(n, "") for n, _ in members if gates.get(n))
        keep = votes.most_common(1)[0][0] if votes else "PP-" + hashlib.md5(key.encode("utf-8")).hexdigest()[:8].upper()
        el = members[0][1]
        result.append({
            "key": key, "class_no": keep, "ticket_nos": [n for n, _ in members],
            "elements": el,
            "old_nos": sorted({gates.get(n, "") for n, _ in members} - {keep}),
        })
    return result, pts, old_class_cnt


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="v4.3 存量问题类按新归并键重跑")
    ap.add_argument("--apply", action="store_true", help="写库；默认只输出计划")
    args = ap.parse_args(argv)

    with SessionLocal() as db:
        plans, pts, old_class_cnt = plan(db)
        total = sum(len(p["ticket_nos"]) for p in plans)
        singles = sum(1 for p in plans if len(p["ticket_nos"]) == 1)
        tops = sorted((len(p["ticket_nos"]) for p in plans), reverse=True)[:20]
        touched_old = {n for p in plans for n in p["old_nos"]}
        wsingle = sum(1 for p in plans if len(p["ticket_nos"]) == 1)
        print(f"PLAN policy={P.POLICY_VERSION} points={len(pts)} new_classes={len(plans)} "
              f"tickets={total} class_single_rate={singles/len(plans)*100:.1f}% "
              f"ticket_single_rate={wsingle/total*100:.1f}% "
              f"top20={sum(tops)/total*100:.1f}% max={max(tops)} "
              f"void_old={len(touched_old)}")
        if not args.apply:
            return 0

        now = datetime.now()
        for p in plans:
            n = len(p["ticket_nos"])
            exists = db.execute(text(
                "SELECT 1 FROM pmwb_complaint_problem_class WHERE class_no=:c"
            ), {"c": p["class_no"]}).fetchone()
            if exists:
                db.execute(text(
                    "UPDATE pmwb_complaint_problem_class SET elements_json=:e, ticket_cnt=:n, "
                    "policy_version=:v, updated_at=:t, version=version+1 WHERE class_no=:c"
                ), {"e": _j(p["elements"]), "n": n, "v": P.POLICY_VERSION, "t": now, "c": p["class_no"]})
            else:
                db.execute(text(
                    "INSERT INTO pmwb_complaint_problem_class "
                    "(class_no,description,elements_json,card_json,fix_point,ticket_cnt,status,"
                    "reasons_json,version,policy_version,created_at,updated_at) "
                    "VALUES (:c,:d,:e,'{}','',:n,'published','[]',1,:v,:t,:t)"
                ), {"c": p["class_no"], "d": "待生成描述", "e": _j(p["elements"]),
                    "n": n, "v": P.POLICY_VERSION, "t": now})
            for old in p["old_nos"]:
                db.execute(text(
                    "UPDATE pmwb_complaint_problem_class SET status='voided', policy_version=:v, "
                    "updated_at=:t WHERE class_no=:c"
                ), {"v": P.POLICY_VERSION, "t": now, "c": old})
            for no in p["ticket_nos"]:
                db.execute(text(
                    "UPDATE pmwb_complaint_problem_gate SET class_no=:c, policy_version=:v, updated_at=:t "
                    "WHERE ticket_no=:n"
                ), {"c": p["class_no"], "v": P.POLICY_VERSION, "t": now, "n": no})
        db.commit()
        print(f"APPLIED classes={len(plans)} tickets={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
