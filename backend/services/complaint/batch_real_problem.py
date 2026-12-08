"""AI 真实问题「批量投诉」识别 —— 唯一实现。

口径（2026-12-08 老大确认）：同一 ISO 周 × 同一 real_problem_code 工单数 >= N
即判为批量投诉问题；N 复用 config.RC_BATCH_WEEK_MIN，避免两套阈值漂移。

设计要点：
- 不用 L1/L2/根因簇：近月 517 单中仅 105 单有根因，覆盖不足；AI 真实问题覆盖全量。
- 与 20 类「主要投诉点」是双轴交叉、不是替代：同一 RP 可跨多个 MP，全部保留在
  modules 分布里，供页面同时看到「客户诉求」和「哪个模块坏了」。
- RP99（信息不足）不参与批量，防止低置信单凑数造热点。
- 只读模块：不改工单、不写台账；入账走 problems.seed_from_real_problem。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from constants.complaint_real_problem import MECHANISM_FIX, REAL_PROBLEMS, RULE_BY_CODE
from services.complaint import config as C
from services.complaint.metrics import latest_week

# 泛化兜底类（RP25 报错 / RP27 查询核实 / RP28 操作咨询）跨多模块、无统一整改点，
# 默认不进批量榜，防止「数字好看但塞垃圾桶」。口径直接取字典标记，不另写一份。
GENERIC_CODES = frozenset(r["code"] for r in REAL_PROBLEMS if r.get("generic"))


def batch_real_problems(db: Session, week: str = "", min_cnt: Optional[int] = None,
                        limit: int = 50, include_generic: bool = False) -> List[Dict[str, Any]]:
    """当周 AI 真实问题批量列表（单量降序），含双轴交叉与入账状态。"""
    week = (week or "").strip() or (latest_week(db) or "")
    if not week:
        return []
    min_cnt = int(min_cnt or C.RC_BATCH_WEEK_MIN)

    rows = db.execute(text("""
        SELECT real_problem_code, real_problem, COUNT(*) AS cnt,
               COUNT(DISTINCT city) AS city_cnt,
               COUNT(DISTINCT DATE(created_time)) AS day_cnt,
               MIN(DATE(created_time)) AS first_day,
               MAX(DATE(created_time)) AS last_day
          FROM pmwb_complaint_ticket
         WHERE week = :wk
           AND real_problem_source = 'ai_direct'
           AND real_problem_code IS NOT NULL AND real_problem_code <> ''
           AND real_problem_code <> 'RP99'
         GROUP BY real_problem_code, real_problem
        HAVING cnt >= :mc
         ORDER BY cnt DESC, real_problem_code
    """), {"wk": week, "mc": min_cnt}).mappings().all()

    if not include_generic:
        rows = [r for r in rows if r["real_problem_code"] not in GENERIC_CODES]

    out: List[Dict[str, Any]] = []
    for r in rows:
        code = r["real_problem_code"]
        mods = [dict(m) for m in db.execute(text("""
            SELECT tm.module_problem_id AS module_problem_id,
                   mp.name AS module_name, COUNT(*) AS cnt
              FROM pmwb_complaint_ticket t
              JOIN pmwb_complaint_ticket_module tm ON tm.ticket_no = t.ticket_no
              JOIN pmwb_complaint_module_problem mp
                ON mp.module_problem_id = tm.module_problem_id
             WHERE t.week = :wk AND t.real_problem_code = :code
             GROUP BY tm.module_problem_id, mp.name
             ORDER BY cnt DESC
        """), {"wk": week, "code": code}).mappings().all()]

        samples = [x[0] for x in db.execute(text("""
            SELECT ticket_no FROM pmwb_complaint_ticket
             WHERE week = :wk AND real_problem_code = :code
             ORDER BY created_time DESC LIMIT 8
        """), {"wk": week, "code": code}).fetchall()]

        evidence = db.execute(text("""
            SELECT real_problem_evidence FROM pmwb_complaint_ticket
             WHERE week = :wk AND real_problem_code = :code
               AND real_problem_evidence IS NOT NULL AND real_problem_evidence <> ''
             ORDER BY created_time DESC LIMIT 1
        """), {"wk": week, "code": code}).scalar() or ""

        # 不用 MySQL 专有 FIELD()：SQLite 测试库也要能跑。稳定排序两段完成。
        ledger_rows = [dict(x) for x in db.execute(text("""
            SELECT problem_no, status, first_week
              FROM pmwb_complaint_problem
             WHERE real_problem_code = :code
        """), {"code": code}).mappings().all()]
        _order = {"candidate": 0, "open": 1, "resolving": 2, "closed": 3, "ignored": 4}
        ledger_rows.sort(key=lambda x: x.get("first_week") or "", reverse=True)
        ledger_rows.sort(key=lambda x: _order.get(x.get("status"), 9))

        rule = RULE_BY_CODE.get(code) or {}
        mechanism = rule.get("mechanism") or "待明确"
        out.append({
            "week": week,
            "real_problem_code": code,
            "real_problem": r["real_problem"],
            "intent": rule.get("intent") or "其他待明确",
            "mechanism": mechanism,
            "fix_action": MECHANISM_FIX.get(mechanism, MECHANISM_FIX["待明确"]),
            "cnt": int(r["cnt"] or 0),
            "city_cnt": int(r["city_cnt"] or 0),
            "day_cnt": int(r["day_cnt"] or 0),
            "first_day": str(r["first_day"] or ""),
            "last_day": str(r["last_day"] or ""),
            "modules": mods,
            "module_cnt": len(mods),
            "top_module": (mods[0]["module_name"] if mods else ""),
            "sample_tickets": samples,
            "evidence": evidence,
            "ledger": ledger_rows,
            "in_ledger": bool(ledger_rows),
        })
        if len(out) >= int(limit or 50):
            break
    return out


def batch_summary(db: Session, week: str = "", min_cnt: Optional[int] = None) -> Dict[str, Any]:
    """看板用摘要：批量问题数、覆盖单量、占比、被排除的泛化类数。"""
    week = (week or "").strip() or (latest_week(db) or "")
    if not week:
        return {"week": "", "min_cnt": int(min_cnt or C.RC_BATCH_WEEK_MIN),
                "batch_cnt": 0, "ticket_cnt": 0, "week_total": 0,
                "generic_cnt": 0, "generic_ticket_cnt": 0, "share": 0.0}
    items = batch_real_problems(db, week=week, min_cnt=min_cnt, limit=1000)
    all_items = batch_real_problems(db, week=week, min_cnt=min_cnt,
                                    limit=1000, include_generic=True)
    total = int(db.execute(text("""
        SELECT COUNT(*) FROM pmwb_complaint_ticket
         WHERE week = :wk AND real_problem_source = 'ai_direct'
    """), {"wk": week}).scalar() or 0)
    cnt = sum(i["cnt"] for i in items)
    generic_items = [i for i in all_items if i["real_problem_code"] in GENERIC_CODES]
    return {
        "week": week,
        "min_cnt": int(min_cnt or C.RC_BATCH_WEEK_MIN),
        "batch_cnt": len(items),
        "ticket_cnt": cnt,
        "week_total": total,
        "generic_cnt": len(generic_items),
        "generic_ticket_cnt": sum(i["cnt"] for i in generic_items),
        "share": round(cnt / total * 100, 1) if total else 0.0,
    }
