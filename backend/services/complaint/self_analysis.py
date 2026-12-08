"""AI 主体本地语义识别 —— 投诉工单「真实问题」写回的唯一实现。

铁律：
- 纯本地规则执行，禁止调用任何外部 LLM（llm_provider 仅作备用，不参与本链路）。
- 不覆盖 content / solution_history / L1 / L2 原文与既有归类，只写新增的真实问题字段。
- 未命中落 RP99 + 低置信，不造数、不塞大桶。
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Dict, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from constants.complaint_real_problem import (
    FALLBACK,
    REAL_PROBLEMS,
    SELF_ANALYSIS_SOURCE,
    SELF_ANALYSIS_VERSION,
)

_COMPILED = tuple(
    (r, tuple(re.compile(p) for p in r["patterns"]))
    for r in REAL_PROBLEMS
)


def _evidence(text_value: str, rx: re.Pattern) -> str:
    """取命中片段前后各 18 字作可追溯证据，不改写原文。"""
    s = " ".join((text_value or "").split())
    m = rx.search(s)
    if not m:
        return ""
    a, b = max(0, m.start() - 18), min(len(s), m.end() + 18)
    return ("…" if a else "") + s[a:b] + ("…" if b < len(s) else "")


def _match(source: str, generic: bool):
    """在指定文本内找规则；generic=False 只找具体故障规则。"""
    for rule, patterns in _COMPILED:
        if bool(rule.get("generic")) != generic:
            continue
        for rx in patterns:
            if rx.search(source):
                return rule, rx
    return None, None


def analyze(content: str, solution: str = "") -> Dict:
    """单单语义识别。返回可写库的结构化结果。

    判定顺序（防泛化抢捕）：
      1) 原文具体故障规则
      2) 原文泛化兜底规则（真实咨询/核实诉求）
      3) 处置链路具体规则（仅当原文无任何命中，且不取客套话）
      4) 仍未命中 → RP99 低置信，不造数
    """
    body = " ".join((content or "").split())
    extra = " ".join((solution or "").split())

    for generic in (False, True):
        rule, rx = _match(body, generic)
        if rule:
            return _result(rule, _evidence(body, rx))

    rule, rx = _match(extra, False)
    if rule:
        return _result(rule, _evidence(extra, rx))

    return {
        "real_problem_code": FALLBACK["code"],
        "real_problem": FALLBACK["name"],
        "real_problem_intent": FALLBACK["intent"],
        "real_problem_object": FALLBACK["object"],
        "real_problem_mechanism": FALLBACK["mechanism"],
        "real_problem_evidence": "",
        "real_problem_confidence": FALLBACK["confidence"],
        "real_problem_status": "low",
        "real_problem_source": SELF_ANALYSIS_SOURCE,
        "real_problem_version": SELF_ANALYSIS_VERSION,
    }


def _result(rule: Dict, evidence: str) -> Dict:
    return {
        "real_problem_code": rule["code"],
        "real_problem": rule["name"],
        "real_problem_intent": rule["intent"],
        "real_problem_object": rule["object"],
        "real_problem_mechanism": rule["mechanism"],
        "real_problem_evidence": evidence,
        "real_problem_confidence": rule["confidence"],
        "real_problem_status": "ok" if rule["confidence"] >= 0.6 else "low",
        "real_problem_source": SELF_ANALYSIS_SOURCE,
        "real_problem_version": SELF_ANALYSIS_VERSION,
    }


def _where(since: Optional[str], ticket_no: Optional[str], force: bool) -> tuple:
    cond, params = [], {}
    if not force:
        cond.append("(real_problem_source IS NULL OR real_problem_source = '')")
    if since:
        cond.append("created_time >= :since")
        params["since"] = since
    if ticket_no:
        cond.append("ticket_no = :ticket_no")
        params["ticket_no"] = ticket_no
    return (" WHERE " + " AND ".join(cond)) if cond else "", params


def run_self_analysis(
    db: Session,
    since: Optional[str] = None,
    ticket_no: Optional[str] = None,
    force: bool = False,
    apply: bool = False,
    limit: Optional[int] = None,
) -> Dict:
    """全量/增量本地重分析。默认 dry_run；apply=True 才写库。"""
    where, params = _where(since, ticket_no, force)
    sql = (
        "SELECT ticket_no, content, solution_history FROM pmwb_complaint_ticket"
        + where + " ORDER BY created_time DESC"
    )
    if limit:
        sql += " LIMIT :lim"
        params["lim"] = limit
    rows = db.execute(text(sql), params).mappings().all()

    results = []
    for r in rows:
        v = analyze(r.get("content") or "", r.get("solution_history") or "")
        v["ticket_no"] = r["ticket_no"]
        results.append(v)

    if apply and results:
        now = datetime.now()
        upd = text("""
            UPDATE pmwb_complaint_ticket
               SET real_problem_code = :real_problem_code,
                   real_problem = :real_problem,
                   real_problem_intent = :real_problem_intent,
                   real_problem_object = :real_problem_object,
                   real_problem_mechanism = :real_problem_mechanism,
                   real_problem_evidence = :real_problem_evidence,
                   real_problem_confidence = :real_problem_confidence,
                   real_problem_status = :real_problem_status,
                   real_problem_source = :real_problem_source,
                   real_problem_version = :real_problem_version,
                   updated_at = :updated_at
             WHERE ticket_no = :ticket_no
        """)
        db.execute(upd, [{**r, "updated_at": now} for r in results])
        db.commit()

    dist: Dict[str, int] = {}
    intents: Dict[str, int] = {}
    for r in results:
        dist[r["real_problem_code"]] = dist.get(r["real_problem_code"], 0) + 1
        intents[r["real_problem_intent"]] = intents.get(r["real_problem_intent"], 0) + 1
    return {
        "scanned": len(results),
        "applied": len(results) if apply else 0,
        "low": sum(1 for r in results if r["real_problem_status"] == "low"),
        "distribution": dict(sorted(dist.items(), key=lambda x: -x[1])),
        "intents": dict(sorted(intents.items(), key=lambda x: -x[1])),
        "version": SELF_ANALYSIS_VERSION,
        "source": SELF_ANALYSIS_SOURCE,
        "external_llm_called": False,
    }


def stats(db: Session) -> Dict:
    """落库覆盖率与分布，供验收断言。"""
    row = db.execute(text("""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN real_problem_source = :src THEN 1 ELSE 0 END) AS analyzed,
               SUM(CASE WHEN real_problem_status = 'low' THEN 1 ELSE 0 END) AS low
          FROM pmwb_complaint_ticket
    """), {"src": SELF_ANALYSIS_SOURCE}).mappings().first()
    dist = db.execute(text("""
        SELECT real_problem_code, real_problem, COUNT(*) AS cnt
          FROM pmwb_complaint_ticket
         WHERE real_problem_source = :src
         GROUP BY real_problem_code, real_problem ORDER BY cnt DESC
    """), {"src": SELF_ANALYSIS_SOURCE}).mappings().all()
    return {
        "total": int(row["total"] or 0),
        "analyzed": int(row["analyzed"] or 0),
        "low": int(row["low"] or 0),
        "distribution": [dict(d) for d in dist],
    }


def recent_since(days: int = 30) -> str:
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
