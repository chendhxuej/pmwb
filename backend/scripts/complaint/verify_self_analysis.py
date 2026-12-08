# -*- coding: utf-8 -*-
"""AI 主体真实问题识别回归：覆盖、同源查询、导出字段、零外部 LLM。

  python scripts/complaint/verify_self_analysis.py
"""
from __future__ import annotations

import logging

logging.disable(logging.CRITICAL)

from sqlalchemy import text

from constants.complaint_real_problem import (
    FALLBACK,
    INTENTS,
    MECHANISMS,
    REAL_PROBLEMS,
    SELF_ANALYSIS_SOURCE,
    SELF_ANALYSIS_VERSION,
)
from db.base import SessionLocal
from routers.complaint import (
    _TICKET_EXPORT_COLS,
    _TICKET_FILTER_KEYS,
    _ticket_where,
)
from services.complaint.self_analysis import analyze, stats


def check(name, cond, extra=""):
    print(f"[{'OK' if cond else 'FAIL'}] {name} {extra}")
    return bool(cond)


def main() -> int:
    results = []
    s = analyze("客户办理移机，系统提示只有管线地址，没有标准地址，无法选择")
    results.append(check("本地识别命中标准地址", s["real_problem_code"] == "RP19", s["real_problem"]))
    results.append(check("识别来源 ai_direct", s["real_problem_source"] == SELF_ANALYSIS_SOURCE))
    results.append(check("无外部 LLM 标记", s["real_problem_version"] == SELF_ANALYSIS_VERSION))

    # 反抢捕：客套话不得把具体故障抢成泛化咨询类
    s2 = analyze("9家电子协议签名转单时提示无法电子签名，请核实处理", "已转交，请核实")
    results.append(check("客套话不抢具体协议故障", s2["real_problem_code"] not in ("RP27", "RP28"), s2["real_problem"]))
    s3 = analyze("宽带无法使用", "请核实，谢谢")
    results.append(check("处置意见客套不兜底", s3["real_problem_code"] not in ("RP27", "RP28"), s3["real_problem"]))

    # 受控字典一致性
    rules = list(REAL_PROBLEMS) + [FALLBACK]
    bad_enum = [r["code"] for r in rules
                if r["intent"] not in INTENTS or r["mechanism"] not in MECHANISMS]
    results.append(check("真实问题受控枚举一致", not bad_enum, str(bad_enum)))
    results.append(check("真实问题编码唯一", len({r["code"] for r in rules}) == len(rules)))
    generic = {r["code"] for r in rules if r.get("generic")}
    results.append(check("泛化类已显式标记", {"RP25", "RP27", "RP28"} <= generic, str(sorted(generic))))

    with SessionLocal() as db:
        st = stats(db)
        results.append(check("近月 517 单已识别", st["analyzed"] >= 517, f"analyzed={st['analyzed']}"))
        results.append(check("低置信单独标记不造数", 0 < st["low"] < st["analyzed"] * 0.12,
                             f"low={st['low']}/{st['analyzed']}"))

        dist = {d["real_problem_code"]: d["cnt"] for d in st["distribution"]}
        generic_cnt = sum(dist.get(c, 0) for c in ("RP25", "RP27", "RP28"))
        results.append(check("泛化类占比受控", generic_cnt < st["analyzed"] * 0.30,
                             f"generic={generic_cnt}/{st['analyzed']}"))

        rows = db.execute(text(
            "SELECT real_problem_evidence, solution_history FROM pmwb_complaint_ticket "
            "WHERE real_problem_source = :src AND real_problem_evidence IS NOT NULL"
        ), {"src": SELF_ANALYSIS_SOURCE}).mappings().all()
        sol_ev = sum(1 for r in rows
                     if (r["real_problem_evidence"] or "").strip("…")
                     and (r["real_problem_evidence"] or "").strip("…")
                     in " ".join((r["solution_history"] or "").split()))
        results.append(check("证据以工单原文为主", sol_ev < len(rows) * 0.15,
                             f"solution_evidence={sol_ev}/{len(rows)}"))
        for key in ("real_problem", "rp_intent", "rp_source"):
            results.append(check(f"筛选白名单含 {key}", key in _TICKET_FILTER_KEYS))
        for col in ("real_problem_code", "real_problem", "real_problem_evidence", "real_problem_source"):
            results.append(check(f"导出列含 {col}", any(c[0] == col for c in _TICKET_EXPORT_COLS)))

        cond, params = _ticket_where({"real_problem": "RP01"})
        db_cnt = db.execute(text("SELECT COUNT(*) FROM pmwb_complaint_ticket WHERE " + cond), params).scalar()
        api_cnt = db.execute(text(
            "SELECT COUNT(*) FROM pmwb_complaint_ticket WHERE real_problem_code = 'RP01'")).scalar()
        results.append(check("编码查询与库内同源", int(db_cnt) == int(api_cnt), f"{db_cnt}/{api_cnt}"))
        results.append(check("名称与编码查询同源", "real_problem_code = :rp" in cond))

    ok = all(results)
    print(f"RESULT {'PASS' if ok else 'FAIL'} {sum(results)}/{len(results)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
