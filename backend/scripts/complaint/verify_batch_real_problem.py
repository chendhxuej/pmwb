# -*- coding: utf-8 -*-
"""AI 真实问题批量投诉闭环回归：判定口径、双轴交叉、入账幂等、台账跟踪同源。

  python scripts/complaint/verify_batch_real_problem.py
"""
from __future__ import annotations

import logging

logging.disable(logging.CRITICAL)

from sqlalchemy import text

from constants.complaint_real_problem import (
    INTENTS, MECHANISM_FIX, MECHANISMS, REAL_PROBLEMS, RULE_BY_CODE,
)
from db.base import SessionLocal
from routers.complaint import _ticket_where
from services.complaint.batch_real_problem import (
    GENERIC_CODES,
    batch_real_problems,
    batch_summary,
)
from services.complaint.problems import list_problems, seed_from_real_problem, weekly_trajectory


def check(name, cond, extra=""):
    print(f"[{'OK' if cond else 'FAIL'}] {name} {extra}")
    return bool(cond)


def main() -> int:
    results = []
    with SessionLocal() as db:
        weeks = [r[0] for r in db.execute(text(
            "SELECT DISTINCT week FROM pmwb_complaint_ticket "
            "WHERE week IS NOT NULL AND week <> '' ORDER BY week DESC LIMIT 12"
        )).fetchall()]
        wk = next((w for w in weeks if batch_summary(db, w)["batch_cnt"] > 0), None)
        results.append(check("存在可判定批量周", bool(wk), str(wk)))
        if not wk:
            ok = all(results)
            print(f"RESULT {'PASS' if ok else 'FAIL'} {sum(results)}/{len(results)}")
            return 0 if ok else 1

        s = batch_summary(db, wk)
        items = batch_real_problems(db, wk)
        results.append(check("批量榜非空", bool(items), f"week={wk} cnt={len(items)}"))
        results.append(check("批量阈值一致", all(i["cnt"] >= s["min_cnt"] for i in items),
                             f"min={s['min_cnt']}"))
        results.append(check("RP99 不进批量",
                             all(i["real_problem_code"] != "RP99" for i in items)))
        results.append(check("泛化类不进批量",
                             all(i["real_problem_code"] not in GENERIC_CODES for i in items),
                             str(sorted(GENERIC_CODES))))
        results.append(check("泛化类另计有数", s["generic_cnt"] >= 0,
                             f"generic={s['generic_cnt']}/{s['generic_ticket_cnt']}单"))
        results.append(check("双轴交叉有模块分布", all(i["modules"] for i in items)))

        for i in items[:5]:
            code, cnt = i["real_problem_code"], i["cnt"]
            db_cnt = db.execute(text(
                "SELECT COUNT(*) FROM pmwb_complaint_ticket "
                "WHERE week = :wk AND real_problem_code = :code AND real_problem_source = 'ai_direct'"
            ), {"wk": wk, "code": code}).scalar()
            results.append(check(f"{code} 单量与库内同源", int(db_cnt) == int(cnt),
                                 f"{db_cnt}/{cnt}"))
            mod_cnt = db.execute(text(
                "SELECT COUNT(DISTINCT tm.module_problem_id) FROM pmwb_complaint_ticket t "
                "JOIN pmwb_complaint_ticket_module tm ON tm.ticket_no = t.ticket_no "
                "WHERE t.week = :wk AND t.real_problem_code = :code"
            ), {"wk": wk, "code": code}).scalar()
            results.append(check(f"{code} 模块数与交叉同源", int(mod_cnt) == int(i["module_cnt"]),
                                 f"{mod_cnt}/{i['module_cnt']}"))

        # 下钻必须与批量榜同源（看板点击 → GET /tickets?week=&real_problem=）
        first = items[0]
        cond, params = _ticket_where({"week": wk, "real_problem": first["real_problem_code"]})
        drill_cnt = db.execute(text(
            "SELECT COUNT(*) FROM pmwb_complaint_ticket WHERE " + cond),
            {**params, "week": wk}).scalar()
        results.append(check("下钻与批量同源", int(drill_cnt) == int(first["cnt"]),
                             f"{drill_cnt}/{first['cnt']}"))

        # 入账：dry_run 不写库；已入账周重复生成只刷新不新建
        before = int(db.execute(text(
            "SELECT COUNT(*) FROM pmwb_complaint_problem "
            "WHERE real_problem_code IS NOT NULL AND real_problem_code <> ''"
        )).scalar() or 0)
        d = seed_from_real_problem(db, wk, dry_run=True)
        after = int(db.execute(text(
            "SELECT COUNT(*) FROM pmwb_complaint_problem "
            "WHERE real_problem_code IS NOT NULL AND real_problem_code <> ''"
        )).scalar() or 0)
        results.append(check("候选入账 dry_run 不写库", before == after, f"{before}/{after}"))
        results.append(check("候选入账覆盖全部批量点", d["total_items"] == len(items),
                             f"{d['total_items']}/{len(items)}"))

        # 台账跟踪：AI 锚点问题的当周增量必须等于批量单量；周轨迹同周同值
        ais = [r for r in list_problems(db, status="candidate", stat_week=wk, limit=200)
               if r.get("real_problem_code")]
        results.append(check("台账已有 AI 锚点候选", bool(ais), f"n={len(ais)}"))
        if ais:
            by_code = {i["real_problem_code"]: i["cnt"] for i in items}
            hit = [r for r in ais if r["real_problem_code"] in by_code]
            results.append(check("台账增量与批量同源", bool(hit) and all(
                r["week_delta"] == by_code[r["real_problem_code"]] for r in hit),
                f"n={len(hit)}"))
            tr = weekly_trajectory(db, hit[0]["problem_no"], 12) if hit else []
            same = [x["cnt"] for x in tr if x["week"] == wk]
            results.append(check("周轨迹与批量同源",
                                 bool(same) and same[0] == by_code[hit[0]["real_problem_code"]],
                                 f"{same}"))

        # 受控字典与批量阈值唯一来源
        results.append(check("泛化标记来自字典",
                             GENERIC_CODES == {r["code"] for r in REAL_PROBLEMS if r.get("generic")}))

        # 压降指引「建议动作」：机制闭集唯一真相源，且与字典/工单落库同源（2026-12-08）
        results.append(check("MECHANISM_FIX 与机制闭集一一对应",
                             set(MECHANISM_FIX) == set(MECHANISMS)))
        results.append(check("批量项机制/意图均在闭集内",
                             all(i["mechanism"] in MECHANISMS and i["intent"] in INTENTS
                                 for i in items)))
        results.append(check("整改动作来自机制映射且非空",
                             all(i["fix_action"] and i["fix_action"] == MECHANISM_FIX.get(i["mechanism"])
                                 for i in items)))
        results.append(check("批量项机制与受控字典同源",
                             all(i["mechanism"] ==
                                 (RULE_BY_CODE.get(i["real_problem_code"]) or {}).get("mechanism")
                                 for i in items)))
        db_mech = dict(db.execute(text(
            "SELECT DISTINCT real_problem_code, real_problem_mechanism "
            "FROM pmwb_complaint_ticket WHERE week = :wk AND real_problem_source = 'ai_direct'"
        ), {"wk": wk}).fetchall())
        results.append(check("整改动作与工单落库机制同源",
                             all(db_mech.get(i["real_problem_code"]) == i["mechanism"] for i in items)))

    ok = all(results)
    print(f"RESULT {'PASS' if ok else 'FAIL'} {sum(results)}/{len(results)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
