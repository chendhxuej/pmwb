"""客诉「最近一次导入」摘要 —— 唯一实现。

给「投诉现状」页头提示条用：让老大一眼看到本次导入到底进来了多少单、
覆盖哪段业务日期、落在哪些周、全量数据与截止时间是否已变化，以及
是否还有 AI 分析未完成的单。

数据源唯一：``pmwb_complaint_ticket.import_batch``。ingest_file 每次导入
生成一个批次号，且按 ticket_no 幂等——只有真正新增的行才带本次批次号，
所以「该批次行数」就是净新增数。不新增表、不解析日志、不读归档文件，
避免第二份口径。

口径说明：
  · pending 用 ``category_l1`` 为空判定（LLM 归类是每张新单的必经步骤）；
    不用 rootcause_no——咨询类 / 信息不足单本来就不落根因号，会误报。
  · 通道不可用时这些单保持「待自动补跑」，本模块只做如实展示，
    不转人工、不降级关键词、不造数（见客诉 AI 分析铁律）。
"""
from __future__ import annotations

from typing import Dict

from sqlalchemy import text
from sqlalchemy.orm import Session


def _date(v) -> str:
    if not v:
        return ""
    return v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else str(v)[:10]


def _dt(v) -> str:
    if not v:
        return ""
    return v.strftime("%Y-%m-%d %H:%M") if hasattr(v, "strftime") else str(v)[:16]


def collect(db: Session) -> Dict:
    row = db.execute(text("""
        SELECT import_batch,
               COUNT(*) AS cnt,
               MIN(created_time) AS date_from,
               MAX(created_time) AS date_to,
               MAX(created_at) AS imported_at,
               MIN(source_file) AS source_file,
               SUM(CASE WHEN category_l1 IS NULL OR category_l1 = '' THEN 1 ELSE 0 END) AS pending
        FROM pmwb_complaint_ticket
        WHERE import_batch IS NOT NULL AND import_batch <> ''
        GROUP BY import_batch
        ORDER BY MAX(created_at) DESC, import_batch DESC
        LIMIT 1
    """)).mappings().first()

    if not row:
        return {"has_import": False}

    batch = row["import_batch"]
    weeks = [r[0] for r in db.execute(text("""
        SELECT DISTINCT week FROM pmwb_complaint_ticket
        WHERE import_batch = :b AND week IS NOT NULL AND week <> ''
        ORDER BY week
    """), {"b": batch})]

    scope = db.execute(text("""
        SELECT COUNT(*), MAX(created_time) FROM pmwb_complaint_ticket
    """)).first()
    pending_all = db.execute(text("""
        SELECT COUNT(*) FROM pmwb_complaint_ticket
        WHERE category_l1 IS NULL OR category_l1 = ''
    """)).scalar()

    return {
        "has_import": True,
        "batch": batch,
        "new_count": int(row["cnt"] or 0),
        "date_from": _date(row["date_from"]),
        "date_to": _date(row["date_to"]),
        "imported_at": _dt(row["imported_at"]),
        "source_file": row["source_file"] or "",
        "weeks": weeks,
        "pending": int(row["pending"] or 0),
        "pending_all": int(pending_all or 0),
        "total": int((scope[0] if scope else 0) or 0),
        "data_until": _dt(scope[1] if scope else None),
    }
