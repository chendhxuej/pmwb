# -*- coding: utf-8 -*-
"""AI 主体真实问题识别回归：覆盖、同源查询、导出字段、零外部 LLM。

  python scripts/complaint/verify_self_analysis.py
"""
from __future__ import annotations

import logging

logging.disable(logging.CRITICAL)

from sqlalchemy import text

from constants.complaint_real_problem import SELF_ANALYSIS_SOURCE, SELF_ANALYSIS_VERSION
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

    with SessionLocal() as db:
        st = stats(db)
        results.append(check("近月 517 单已识别", st["analyzed"] >= 517, f"analyzed={st['analyzed']}"))
        results.append(check("低置信单独标记不造数", st["low"] > 0, f"low={st['low']}"))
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
