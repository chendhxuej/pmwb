"""客诉专题分析 API —— 台账/字典/措施/指标/周报/导入。

口径纪律：
  - 指标一律调 services/complaint/metrics.collect（唯一实现），禁止在路由层重算；
  - 分类一律走字典表；人工校正置 classify_by='manual'，reclassify 不覆盖；
  - 措施状态流转复用任务中心统一端点（PUT /task-center/tasks/complaint_action/{no}/status），
    本路由不另设流转口，避免第二套校验。
"""

from __future__ import annotations

import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.response import success
from db.base import get_db
from constants import complaint_rootcause as RC
from constants.complaint_real_problem import INTENTS, SELF_ANALYSIS_SOURCE, SELF_ANALYSIS_VERSION, rule_options
from services.mail_dispatch import dispatch_email
from schemas.complaint import (
    ActionCreateIn,
    ActionUpdateIn,
    CategoryCorrectIn,
    CategoryEnabledIn,
    GoLiveIn,
    ProblemActionLinkIn,
    ProblemConfirmIn,
    ProblemCreateIn,
    ProblemV42RunIn,
    ProblemStatusIn,
    ProblemUpdateIn,
    ModuleAggregateRunIn,
    ModuleOverrideIn,
    ProblemUrgeIn,
    ReportGenIn,
    RootcauseClusterIn,
    RootcauseClusterUpdateIn,
    RootcauseConfirmIn,
    RootcauseDisableIn,
    RootcauseMergeIn,
    RootcauseSplitIn,
    TicketRootcauseIn,
    TicketsMoveIn,
    UrgePreviewIn,
)
from services.complaint import (
    actions as complaint_actions,
    batch_real_problem as complaint_batch,
    classify as complaint_classify,
    import_status as complaint_import_status,
    metrics as complaint_metrics,
    overall as complaint_overall,
    pipeline as complaint_pipeline,
    problems as complaint_problems,
    self_analysis as complaint_self_analysis,
)
from services.complaint import problem_pipeline
from services.complaint.ingest import ingest_file
from utils.owners import split_owners

router = APIRouter(prefix="/complaint", tags=["客诉专题分析"])


# ── 台账 ─────────────────────────────────────────────────────
def _ticket_where(q: dict) -> tuple:
    """工单筛选条件的**唯一构造点**（分页列表 / 明细导出共用，禁第二份口径）。

    下钻页面（看板 / 热点 / 主要投诉点 / 问题台账）传什么条件，导出就按同一套
    SQL 取数——否则「页面看到 N 单、导出 M 单」会漂移（2026-11-04 已实测过）。
    返回 (cond, params)，调用方自行拼 SELECT / COUNT。
    """
    where = ["1 = 1"]
    params: dict = {}
    week, keyword, l1, l2 = q.get("week"), q.get("keyword"), q.get("l1"), q.get("l2")
    is_batch, classify_by = q.get("is_batch"), q.get("classify_by")
    handler, problem_no, is_recur = q.get("handler"), q.get("problem_no"), q.get("is_recur")
    known_problem_no = q.get("known_problem_no")
    unclosed, retention, city = q.get("unclosed"), q.get("retention"), q.get("city")
    rootcause_no, module_problem_id = q.get("rootcause_no"), q.get("module_problem_id")
    known_flag, rc_status, rc_max_tickets = q.get("known_flag"), q.get("rc_status"), q.get("rc_max_tickets")
    status, unclassified = q.get("status"), q.get("unclassified")
    real_problem, rp_intent, rp_source = (
        q.get("real_problem"), q.get("rp_intent"), q.get("rp_source")
    )
    if week:
        where.append("week = :week")
        params["week"] = week
    if keyword:
        where.append("(content LIKE :kw OR ticket_no LIKE :kw)")
        params["kw"] = f"%{keyword}%"
    if l1:
        # 「未分类」是 overall.py 对 category_l1 空值的展示名，不是库内真实取值。
        # 下钻 / 导出必须与展示同源，否则点分类占比里的「未分类」会拉到 0 单
        # （2026-12-07 因 6 单待自动补跑而暴露；此前无空值单，断言侥幸通过）。
        if l1 == "未分类":
            where.append("(category_l1 IS NULL OR category_l1 = '')")
        else:
            where.append("category_l1 = :l1")
            params["l1"] = l1
    if l2:
        where.append("category_l2 = :l2")
        params["l2"] = l2
    if real_problem:
        # AI 主体真实问题：code 与名称都是受控值，页面下拉传 code，
        # 下钻链接可能传名称；两者同源，避免页面看到 N 单下钻 0 单。
        if real_problem.startswith("RP"):
            where.append("real_problem_code = :rp")
        else:
            where.append("real_problem = :rp")
        params["rp"] = real_problem
    if rp_intent:
        where.append("real_problem_intent = :rpi")
        params["rpi"] = rp_intent
    if rp_source:
        where.append("real_problem_source = :rps")
        params["rps"] = rp_source
    if is_batch is not None:
        where.append("is_batch = :ib")
        params["ib"] = is_batch
    if classify_by:
        where.append("classify_by = :cb")
        params["cb"] = classify_by
    if handler:
        where.append("handler = :handler")
        params["handler"] = handler
    if problem_no:
        where.append("problem_no = :pno")
        params["pno"] = problem_no
    if known_problem_no:
        # known_problem_no = 已知判定命中的在办问题（known.summary 的分组列）；
        # problem_no = 旧「归属共性问题」列。两列口径不同，混用会让「本周命中 N 单」
        # 与下钻明细差一大截（W45 实测 80 单 vs 31 单），故另开独立筛选键。
        where.append("known_problem_no = :kpno")
        params["kpno"] = known_problem_no
    if is_recur is not None:
        where.append("is_recur = :ir")
        params["ir"] = is_recur
    if city:
        where.append("city = :city")
        params["city"] = city
    if status:
        # 处理状态下钻（整体视图闭环卡片）：精确到单个 status 值，
        # 与 unclosed 的「非完结状态」是不同口径，不互相替代。
        where.append("status = :st")
        params["st"] = status
    if unclassified == 1:
        # L2 闭集未归类：ticket_module 有行但 module_problem_id 为空
        # （整体视图结论「待自动补跑」的下钻入口，非人工队列）
        where.append(
            "ticket_no IN (SELECT ticket_no FROM pmwb_complaint_ticket_module "
            "WHERE module_problem_id IS NULL OR module_problem_id = '')")
    if known_flag is not None:
        where.append("known_flag = :kf")
        params["kf"] = known_flag
    if rootcause_no:
        # 支持逗号分隔多簇（问题台账一个可纳多簇，详情页要一次拉全）
        rc_list = [x.strip() for x in str(rootcause_no).split(",") if x.strip()]
        if len(rc_list) == 1:
            where.append("rootcause_no = :rcno")
            params["rcno"] = rc_list[0]
        elif rc_list:
            marks = ",".join(f":rc{i}" for i in range(len(rc_list)))
            where.append(f"rootcause_no IN ({marks})")
            params.update({f"rc{i}": v for i, v in enumerate(rc_list)})
    if module_problem_id:
        where.append(
            "t.ticket_no IN (SELECT ticket_no FROM pmwb_complaint_ticket_module "
            "WHERE module_problem_id = :mid)")
        params["mid"] = module_problem_id
    if rc_status:
        if rc_status == "pending":
            where.append("(rc_status IS NULL OR rc_status = '')")
        else:
            where.append("rc_status = :rcst")
            params["rcst"] = rc_status
    if rc_max_tickets is not None:
        where.append(
            "rootcause_no IN (SELECT rootcause_no FROM pmwb_complaint_rootcause "
            "WHERE ticket_cnt <= :rcmx)")
        params["rcmx"] = int(rc_max_tickets)
    # 完结口径与 metrics 一致：TERMINAL_STATUSES 之外视为未结单
    from services.complaint.config import TERMINAL_STATUSES, RETENTION_DAYS
    from datetime import datetime, timedelta
    term_params = {f"t{i}": s for i, s in enumerate(TERMINAL_STATUSES)}
    term_list = ",".join(f":t{i}" for i in range(len(TERMINAL_STATUSES)))
    if unclosed == 1:
        where.append(f"(status IS NULL OR status = '' OR status NOT IN ({term_list}))")
        params.update(term_params)
    elif unclosed == 0:
        where.append(f"status IN ({term_list})")
        params.update(term_params)
    if retention == 1:
        cutoff = datetime.now() - timedelta(days=RETENTION_DAYS)
        where.append(
            f"(status IS NULL OR status = '' OR status NOT IN ({term_list})) "
            "AND created_time IS NOT NULL AND created_time < :ret_cutoff"
        )
        params.update(term_params)
        params["ret_cutoff"] = cutoff
    elif retention == 0:
        cutoff = datetime.now() - timedelta(days=RETENTION_DAYS)
        where.append(
            f"(status IN ({term_list}) OR "
            "(created_time IS NOT NULL AND created_time >= :ret_cutoff2))"
        )
        params.update(term_params)
        params["ret_cutoff2"] = cutoff
    return " AND ".join(where), params


@router.get("/tickets")
def list_tickets(
    db: Session = Depends(get_db),
    week: Optional[str] = Query(None, description="周次，如 2026-W43"),
    keyword: Optional[str] = Query(None, description="内容关键词"),
    l1: Optional[str] = Query(None, description="一级性质"),
    l2: Optional[str] = Query(None, description="二级场景"),
    is_batch: Optional[int] = Query(None, ge=0, le=1),
    classify_by: Optional[str] = Query(None, description="归类来源：ai（AI归类）/ ai_low（待人工确认）/ manual（人工校正）/ auto（待分析）"),
    handler: Optional[str] = Query(None, description="处理人（精确）"),
    problem_no: Optional[str] = Query(None, description="按归属共性问题下钻"),
    known_problem_no: Optional[str] = Query(None, description="按已知判定命中的在办问题下钻"),
    is_recur: Optional[int] = Query(None, ge=0, le=1, description="措施后复发下钻"),
    unclosed: Optional[int] = Query(None, ge=0, le=1, description="1=未结单（非完结状态）下钻"),
    retention: Optional[int] = Query(None, ge=0, le=1, description="1=超期滞留（创建超N天未完结）下钻"),
    city: Optional[str] = Query(None, description="地市（精确）"),
    rootcause_no: Optional[str] = Query(None, description="按根因簇下钻"),
    module_problem_id: Optional[str] = Query(None, description="按闭集模块问题下钻（L2主要投诉点）"),
    known_flag: Optional[int] = Query(None, ge=0, le=1, description="1=已知问题 0=新增问题"),
    rc_status: Optional[str] = Query(None, description="根因状态：ai/insufficient/manual，pending=待分析"),
    rc_max_tickets: Optional[int] = Query(None, ge=1, description="只看簇累计单量 ≤N 的工单（1=一次性个案）"),
    status: Optional[str] = Query(None, description="处理状态精确下钻（整体视图闭环卡片）"),
    unclassified: Optional[int] = Query(None, ge=0, le=1, description="1=L2 闭集未归类工单"),
    real_problem: Optional[str] = Query(None, description="AI 主体真实问题：受控编码 RPxx 或名称"),
    rp_intent: Optional[str] = Query(None, description="诉求意图（INTENTS 闭集）"),
    rp_source: Optional[str] = Query(None, description="识别来源：ai_direct"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    """客诉工单台账分页列表。筛选条件构造统一走 _ticket_where（导出共用）。"""
    cond, params = _ticket_where({
        "week": week, "keyword": keyword, "l1": l1, "l2": l2,
        "is_batch": is_batch, "classify_by": classify_by, "handler": handler,
        "problem_no": problem_no, "known_problem_no": known_problem_no,
        "is_recur": is_recur, "unclosed": unclosed,
        "retention": retention, "city": city, "rootcause_no": rootcause_no,
        "module_problem_id": module_problem_id, "known_flag": known_flag,
        "rc_status": rc_status, "rc_max_tickets": rc_max_tickets,
        "status": status, "unclassified": unclassified,
        "real_problem": real_problem, "rp_intent": rp_intent, "rp_source": rp_source,
    })
    total = db.execute(text(
        f"SELECT COUNT(*) FROM pmwb_complaint_ticket t WHERE {cond}"
    ), params).scalar() or 0
    rows = db.execute(text(f"""
        SELECT id, ticket_no, week, created_time, city, channel, appeal_category, biz_attr,
               handler, handle_unit, dispatch_count, status, category_l1, category_l2,
               classify_by, cluster_key, is_batch, is_recur, problem_no, remark,
               ai_confidence, ai_evidence, content, solution_history,
               real_problem_code, real_problem, real_problem_intent, real_problem_object,
               real_problem_mechanism, real_problem_evidence, real_problem_confidence,
               real_problem_status, real_problem_source, real_problem_version,
               root_cause, fault_stage, fault_system, fault_type, own_party, fix_mode,
               repro, rc_status, rc_confidence, rc_evidence, rc_gap, rootcause_no,
               known_flag, known_problem_no
        FROM pmwb_complaint_ticket t WHERE {cond}
        ORDER BY created_time DESC
        LIMIT :limit OFFSET :offset
    """), {**params, "limit": page_size, "offset": (page - 1) * page_size}).mappings().all()

    # L2 模块标签：一次批量查映射 + Python 组装，跨库兼容（禁 MySQL 专有
    # GROUP_CONCAT(... SEPARATOR)，SQLite 测试库会直接报错）。
    tags_by_no: Dict[str, list] = {}
    if rows:
        nos = [r["ticket_no"] for r in rows]
        marks = ",".join(f":n{i}" for i in range(len(nos)))
        tag_rows = db.execute(text(f"""
            SELECT tm.ticket_no, tm.module_problem_id, mp.name
              FROM pmwb_complaint_ticket_module tm
              JOIN pmwb_complaint_module_problem mp
                ON mp.module_problem_id = tm.module_problem_id
             WHERE tm.ticket_no IN ({marks})
        """), {f"n{i}": n for i, n in enumerate(nos)}).mappings().all()
        for tr in tag_rows:
            tags_by_no.setdefault(tr["ticket_no"], []).append(
                f"{tr['module_problem_id']}::{tr['name'] or ''}")

    return success({
        "total": int(total),
        "page": page,
        "page_size": page_size,
        "items": [
            {
                **dict(r),
                "module_problem_tags": "|".join(tags_by_no.get(r["ticket_no"], [])),
                "content_preview": (r.get("content") or "")[:300],
            }
            for r in rows
        ],
    })


# 导出端点必须注册在 /tickets/{ticket_id} 之前，否则 "export" 会被路径参数吞掉。
# 列定义同时是「工单明细导出」与「AI 分析完整信息」的字段契约（前端下钻页共用）。
_TICKET_EXPORT_COLS = [
    ("ticket_no", "工单号", 22), ("week", "归属周", 12), ("created_time", "创建时间", 20),
    ("city", "地市", 10), ("channel", "渠道", 14), ("appeal_category", "申告类别", 16),
    ("biz_attr", "工单属性", 16), ("handler", "处理人", 12), ("handle_unit", "处理单位", 18),
    ("dispatch_count", "派单次数", 10), ("status", "状态", 12),
    ("category_l1", "一级性质", 14), ("category_l2", "二级场景", 22),
    ("classify_by", "归类来源", 14), ("ai_confidence", "AI置信度", 12),
    ("ai_evidence", "AI归类依据", 40),
    ("real_problem_code", "真实问题编码", 14), ("real_problem", "真实问题", 30),
    ("real_problem_intent", "诉求意图", 14), ("real_problem_object", "业务对象", 14),
    ("real_problem_mechanism", "失败机制", 16),
    ("real_problem_evidence", "真实问题依据", 46),
    ("real_problem_confidence", "识别置信度", 12),
    ("real_problem_status", "识别状态", 12),
    ("real_problem_source", "识别来源", 14), ("real_problem_version", "识别口径版本", 18),
    ("root_cause", "AI分析总结(根因全文)", 60),
    ("rc_evidence", "根因依据", 40), ("rc_gap", "信息缺口", 30),
    ("fault_stage", "故障环节", 14), ("fault_system", "故障系统", 16),
    ("fault_type", "缺陷性质", 14), ("own_party", "责任归属", 14),
    ("fix_mode", "处置方式", 14), ("rc_status", "根因状态", 12), ("rootcause_no", "根因簇号", 16),
    ("known_flag", "已知/新增", 12), ("known_problem_no", "关联问题号", 20),
    ("problem_no", "共性问题号", 20), ("module_problem_tags", "L2模块问题", 34),
    ("cluster_key", "批量簇", 20), ("is_batch", "是否批量", 10), ("is_recur", "是否复发", 10),
    ("content", "投诉内容(全文)", 80), ("solution_history", "处理过程(全文)", 80),
    ("remark", "备注", 30),
]

_TICKET_FILTER_KEYS = (
    "week", "keyword", "l1", "l2", "is_batch", "classify_by", "handler", "problem_no",
    "is_recur", "unclosed", "retention", "city", "rootcause_no", "module_problem_id",
    "known_flag", "known_problem_no", "rc_status", "rc_max_tickets",
    "status", "unclassified", "real_problem", "rp_intent", "rp_source",
)
_TICKET_INT_KEYS = {"is_batch", "is_recur", "unclosed", "retention", "known_flag",
                    "rc_max_tickets", "unclassified"}


@router.get("/tickets/export")
def export_tickets(request: Request, db: Session = Depends(get_db)):
    """按当前筛选条件导出工单明细 xlsx（全文，不截断、不分页）。

    筛选条件与分页列表共用 _ticket_where —— 下钻页面看到多少单就导出多少单，
    AI 分析 / 投诉内容 / 处理过程均为全文（解决列表里字段展示不完整的痛点）。
    """
    from io import BytesIO
    from urllib.parse import quote
    from fastapi.responses import StreamingResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    from openpyxl.utils import get_column_letter

    q: dict = {}
    for k in _TICKET_FILTER_KEYS:
        v = request.query_params.get(k)
        if v is None or v == "":
            continue
        if k in _TICKET_INT_KEYS:
            try:
                q[k] = int(v)
            except ValueError:
                continue
        else:
            q[k] = v
    cond, params = _ticket_where(q)
    # 主查询只取物理列：module_problem_tags 是派生列，若用 MySQL 专有
    # GROUP_CONCAT(... SEPARATOR) 会让 SQLite 测试库报错且每行触发一次相关子查询。
    # 改为「一次批量查映射表 + Python 组装」，跨库兼容、无 N+1。
    phys_cols = [c for c in _TICKET_EXPORT_COLS if c[0] != "module_problem_tags"]
    cols_sql = ", ".join(f"t.{c[0]}" for c in phys_cols)
    rows = db.execute(text(f"""
        SELECT {cols_sql}
        FROM pmwb_complaint_ticket t WHERE {cond}
        ORDER BY t.created_time DESC
        LIMIT 20000
    """), params).mappings().all()
    mp_map: Dict[str, List[str]] = {}
    if rows:
        for ticket_no, mid, name in db.execute(text(
            "SELECT tm.ticket_no, tm.module_problem_id, mp.name "
            "FROM pmwb_complaint_ticket_module tm "
            "JOIN pmwb_complaint_module_problem mp ON mp.module_problem_id = tm.module_problem_id"
        )).fetchall():
            mp_map.setdefault(ticket_no, []).append(f"{mid}::{name}")

    wb = Workbook()
    ws = wb.active
    ws.title = "工单明细"
    head_fill = PatternFill("solid", fgColor="2F6FED")
    head_font = Font(color="FFFFFF", bold=True, size=11)
    ws.append([c[1] for c in _TICKET_EXPORT_COLS])
    for i, col in enumerate(_TICKET_EXPORT_COLS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = col[2]
        cell = ws.cell(row=1, column=i)
        cell.fill = head_fill
        cell.font = head_font
        cell.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "A2"
    for r in rows:
        r = dict(r)
        r["module_problem_tags"] = "|".join(mp_map.get(r.get("ticket_no"), []))
        vals = []
        for key, _, _ in _TICKET_EXPORT_COLS:
            v = r[key]
            if key == "known_flag":
                v = {1: "已知问题", 0: "新增问题"}.get(v, "未判定" if v is None else v)
            elif key in ("is_batch", "is_recur"):
                v = {1: "是", 0: "否"}.get(v, "" if v is None else v)
            elif key == "module_problem_tags" and v:
                v = " | ".join(
                    (tag.split("::", 1)[1] if "::" in tag else tag)
                    for tag in str(v).split("|") if tag)
            elif hasattr(v, "strftime"):
                v = v.strftime("%Y-%m-%d %H:%M:%S")
            if v is None:
                v = ""
            vals.append(str(v))
        ws.append(vals)
    # 长文本列自动换行，行高不设上限（Excel 打开可自行展开）
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.auto_filter.ref = ws.dimensions

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    scope = q.get("week") or "全部周次"
    fname = f"客诉工单明细_{scope}_{len(rows)}单_{stamp}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
            "Cache-Control": "no-store",
            "X-Export-Rows": str(len(rows)),
        },
    )


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int, db: Session = Depends(get_db)):
    """工单详情（含解决方案历史全文）。"""
    row = db.execute(text(
        "SELECT * FROM pmwb_complaint_ticket WHERE id = :id"
    ), {"id": ticket_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="工单不存在")
    return success(dict(row))


@router.put("/tickets/{ticket_id}/category")
def correct_category(ticket_id: int, body: CategoryCorrectIn, db: Session = Depends(get_db)):
    """人工校正分类：落库并置 classify_by='manual'（reclassify 不覆盖）。"""
    row = db.execute(text(
        "SELECT id FROM pmwb_complaint_ticket WHERE id = :id"
    ), {"id": ticket_id}).scalar()
    if not row:
        raise HTTPException(status_code=404, detail="工单不存在")
    db.execute(text("""
        UPDATE pmwb_complaint_ticket
        SET category_l1 = :l1, category_l2 = :l2, classify_by = 'manual',
            remark = COALESCE(:remark, remark), updated_at = :now_ts
        WHERE id = :id
    """), {"l1": body.category_l1, "l2": body.category_l2,
           "remark": body.remark, "id": ticket_id, "now_ts": datetime.now()})
    db.commit()
    # 校正可能影响批量簇构成（同场景单量变化）→ 重算该单所在周派生字段
    week = db.execute(text(
        "SELECT week FROM pmwb_complaint_ticket WHERE id = :id"
    ), {"id": ticket_id}).scalar()
    if week:
        from services.complaint.ingest import refresh_derived
        refresh_derived(db, weeks=[week])
        # 人工校正只回写归因与周轨迹，不重扫候选（避免校正产生候选噪音）
        if complaint_metrics.latest_week(db):
            complaint_problems.assign_tickets(db, week=week)
            complaint_problems.recompute(db, week=week)
    return success({"id": ticket_id, "classify_by": "manual"})


@router.get("/clusters")
def list_clusters(week: Optional[str] = Query(None), db: Session = Depends(get_db)):
    """批量异常簇清单（week 为空取库内最新周）。"""
    week = week or complaint_metrics.latest_week(db)
    if not week:
        return success({"week": "", "clusters": []})
    m = complaint_metrics.collect(db, week)
    return success({"week": week, "clusters": m["batch"]["clusters"]})


# ── 分类字典 ─────────────────────────────────────────────────
@router.get("/hotspots")
def get_hotspots(
    db: Session = Depends(get_db),
    week: Optional[str] = Query(None, description="周次，空=最新周"),
    top_n: int = Query(10, ge=1, le=30),
):
    """热点投诉 TOP 榜：近一周新增工单按二级场景统计，环比 new/up/flat/down + 闭环反弹检测。

    所有单量可经 /tickets?week=&l2= 下钻工单明细。
    """
    from services.complaint.hotspots import weekly_hotspots
    return success(weekly_hotspots(db, week=week, top_n=top_n))


@router.get("/classify-status")
def get_classify_status(db: Session = Depends(get_db)):
    """归类状态统计：AI 归类率 / 低置信待人工确认数 / 待分析数。"""
    from services.complaint.llm_classify import classify_status
    return success(classify_status(db))


@router.post("/llm-classify")
def run_llm_classify_api(
    db: Session = Depends(get_db),
    force: bool = Query(False, description="True=重分析全部非人工校正工单；False=只分析待分析"),
    limit: Optional[int] = Query(None, ge=1, le=500, description="单次最多分析条数"),
):
    """手动触发 LLM 主导归类（同步执行；导入路径自动后台触发，一般无需手动调）。

    无关键词规则硬匹配——每次分析都由大模型完成（字典+人工样例+工单全文）。
    LLM 不可用时工单保持待分析，绝不降级为规则匹配。
    """
    from services.complaint.llm_classify import run_llm_classify
    res = run_llm_classify(db, force=force, limit=limit)
    return success(res)


# ── 根因层 / 根因库（2026-11-03 客诉根因深化）────────────────────
@router.get("/rootcause/status")
def get_rootcause_status(db: Session = Depends(get_db)):
    """根因覆盖率 / 高质量率 / 待人工数 / 根因库簇数。"""
    from services.complaint.rootcause import rootcause_status
    return success(rootcause_status(db))


@router.get("/rootcause/meta")
def get_rootcause_meta():
    """根因枚举（唯一出口，前端下拉/标签由此 hydrate，禁止前端另存一份）。"""
    from constants.complaint_rootcause import enum_meta
    return success(enum_meta())


@router.post("/rootcause/analyze")
def run_rootcause_api(
    db: Session = Depends(get_db),
    force: bool = Query(False, description="True=重跑全部非人工确认工单"),
    limit: Optional[int] = Query(None, ge=1, le=500),
):
    """触发 AI 根因归纳（同步执行；导入路径会自动后台触发）。"""
    from services.complaint.rootcause import run_rootcause
    return success(run_rootcause(db, force=force, limit=limit))


@router.post("/rootcause/cluster")
def run_rootcause_cluster_api(
    db: Session = Depends(get_db),
    limit: Optional[int] = Query(None, ge=1, le=1000),
):
    """把已归纳的单条根因归并进根因库（新簇先落 candidate，人工确认后入账）。"""
    from services.complaint.rootcause_lib import build_clusters
    return success(build_clusters(db, limit=limit))


@router.get("/rootcause/health")
def get_rootcause_health(db: Session = Depends(get_db)):
    """簇健康度（RC-2.0 验收指标）：簇数 / 单簇率 / 覆盖率 / 兜底率。"""
    from services.complaint.rootcause_lib import cluster_health
    return success(cluster_health(db))


@router.get("/rootcause/closing")
def get_rootcause_closing(db: Session = Depends(get_db)):
    """簇闭合校验：Σ簇单量 必须等于已判定单量，差额单即「未归属」。"""
    from services.complaint.rootcause_lib import closing_check
    return success(closing_check(db))


@router.post("/rootcause/relabel")
def run_rootcause_relabel_api(
    db: Session = Depends(get_db),
    limit: Optional[int] = Query(None, ge=1, le=2000),
    only_missing: bool = Query(False, description="只标未标定的簇（可反复跑到收敛）"),
):
    """簇模式标定（环节/机制/对象三要素），历史 root_pattern 回填的唯一入口。"""
    from services.complaint.rootcause_lib import relabel_clusters
    return success(relabel_clusters(db, limit=limit, only_missing=only_missing))


@router.post("/rootcause/consolidate")
def run_rootcause_consolidate_api(
    db: Session = Depends(get_db),
    apply: bool = Query(False, description="False=只出合并报告（dry_run）"),
):
    """按三元组键合并同键簇（纯规则，走 merged_to 可回滚）。"""
    from services.complaint.rootcause_lib import consolidate_by_pattern
    return success(consolidate_by_pattern(db, dry_run=not apply))


@router.get("/rootcause/top")
def get_rootcause_top(
    db: Session = Depends(get_db),
    week: Optional[str] = Query(None, description="周次，空=全部累计"),
    limit: int = Query(20, ge=1, le=100),
):
    """根因簇排名（簇单量 = 该根因的理论压降空间）。"""
    from services.complaint.rootcause_lib import top_clusters
    return success({"week": week or "", "items": top_clusters(db, week=week or "", limit=limit)})


@router.get("/rootcause/batch")
def get_rootcause_batch(
    db: Session = Depends(get_db),
    week: Optional[str] = Query(None, description="周次，空=最新周"),
    min_cnt: int = Query(3, ge=2, le=50, description="同簇当周最少单量"),
):
    """批量投诉识别（根因口径）：同根因簇当周 >= min_cnt 单。"""
    from services.complaint.rootcause_lib import batch_clusters
    return success({"items": batch_clusters(db, week=week or "", min_cnt=min_cnt)})


@router.get("/rootcause/review")
def get_rootcause_review(
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    """信息不足清单（只读参考，**不是人工队列**）。

    口径（2026-11-04）：工单层分析 AI 全自动，不设人工待办。
    这里只用于「AI 尽力了但工单本身缺关键事实」的可解释性展示——
    聚合统计时这些单单独成桶、不计入根因分布分母。
    """
    st = RC.RC_STATUS_INSUFFICIENT
    total = db.execute(text(
        "SELECT COUNT(*) FROM pmwb_complaint_ticket WHERE rc_status = :st"
    ), {"st": st}).scalar() or 0
    rows = db.execute(text(
        "SELECT id, ticket_no, week, created_time, LEFT(content, 200), root_cause, "
        "fault_stage, fault_system, fault_type, own_party, fix_mode, rc_confidence, "
        "LEFT(rc_evidence, 300), rc_gap "
        "FROM pmwb_complaint_ticket WHERE rc_status = :st "
        "ORDER BY rc_confidence ASC, id DESC LIMIT :lim OFFSET :off"
    ), {"st": st, "lim": page_size, "off": (page - 1) * page_size}).fetchall()
    return success({
        "total": int(total), "page": page, "page_size": page_size,
        "items": [{
            "id": r[0], "ticket_no": r[1], "week": r[2] or "",
            "created_time": r[3].strftime("%Y-%m-%d %H:%M") if r[3] else "",
            "content": r[4] or "", "root_cause": r[5] or "",
            "fault_stage": r[6] or "", "fault_system": r[7] or "",
            "fault_type": r[8] or "", "own_party": r[9] or "", "fix_mode": r[10] or "",
            "rc_confidence": float(r[11] or 0), "evidence": r[12] or "",
            "gap": r[13] or "",
        } for r in rows],
    })


@router.get("/rootcause/clusters")
def list_rootcause_clusters(
    db: Session = Depends(get_db),
    status: Optional[str] = Query(None, description="candidate/open/merged/disabled，空=全部"),
    keyword: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    """根因库列表（候选在前，按单量降序）。"""
    from services.complaint.rootcause_lib import list_clusters as ls
    return success(ls(db, status=status or "", keyword=keyword or "",
                      page=page, page_size=page_size))


@router.get("/rootcause/clusters/{rc_no}")
def get_rootcause_cluster(rc_no: str, db: Session = Depends(get_db)):
    """根因簇详情 + 关联工单（分析下钻）。"""
    from services.complaint.rootcause_lib import rootcause_detail
    d = rootcause_detail(db, rc_no)
    if not d:
        raise HTTPException(status_code=404, detail="根因簇不存在")
    return success(d)


@router.post("/rootcause/clusters/{rc_no}/confirm")
def confirm_rootcause_cluster(rc_no: str, body: RootcauseConfirmIn,
                              db: Session = Depends(get_db)):
    """候选簇确认入账。"""
    from services.complaint.rootcause_lib import confirm
    res = confirm(db, rc_no, title=body.title, description=body.description,
                  fault_type=body.fault_type, own_party=body.own_party,
                  fix_mode=body.fix_mode)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message") or "确认失败")
    return success(res)


@router.post("/rootcause/clusters/{rc_no}/merge")
def merge_rootcause_cluster(rc_no: str, body: RootcauseMergeIn,
                            db: Session = Depends(get_db)):
    """同义簇合并到主簇。"""
    from services.complaint.rootcause_lib import merge
    res = merge(db, rc_no, body.dst_no)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message") or "合并失败")
    return success(res)


@router.post("/rootcause/clusters/{rc_no}/disable")
def disable_rootcause_cluster(rc_no: str, body: RootcauseDisableIn,
                              db: Session = Depends(get_db)):
    """簇停用/恢复。"""
    from services.complaint.rootcause_lib import disable
    return success(disable(db, rc_no, reopen=body.reopen))


@router.post("/rootcause/clusters")
def create_rootcause_cluster(body: RootcauseClusterIn, db: Session = Depends(get_db)):
    """人工新建根因簇（新业务/新场景先立簇，后续同键工单自动归入）。

    撞键不报错而是回 `ok=false, conflict=true`——前端提示「并入已有」，
    避免同键出现第二个簇把口径劈成两半。
    """
    from services.complaint.rootcause_lib import create_cluster
    res = create_cluster(
        db, body.fault_stage, body.mechanism, body.biz_object,
        trigger=body.trigger, title=body.title, description=body.description,
        fault_type=body.fault_type, own_party=body.own_party,
        fix_mode=body.fix_mode, is_defect=body.is_defect, ticket_nos=body.ticket_nos)
    return success(res)


@router.put("/rootcause/clusters/{rc_no}")
def update_rootcause_cluster(rc_no: str, body: RootcauseClusterUpdateIn,
                            db: Session = Depends(get_db)):
    """人工编辑根因簇。改环节/机制/对象会自动重算 pattern_key 并同步成员工单三要素。"""
    from services.complaint.rootcause_lib import update_cluster
    res = update_cluster(db, rc_no, body.model_dump(exclude_unset=True))
    return success(res)


@router.post("/rootcause/clusters/{rc_no}/split")
def split_rootcause_cluster(rc_no: str, body: RootcauseSplitIn,
                            db: Session = Depends(get_db)):
    """簇内拆单：把勾选的工单并入其他簇，或另立新簇。"""
    from services.complaint.rootcause_lib import split_cluster
    nc = body.new_cluster.model_dump() if body.new_cluster else None
    res = split_cluster(db, rc_no, body.ticket_nos, target_no=body.target_no,
                        new_cluster=nc)
    if not res.get("ok") and not res.get("conflict"):
        raise HTTPException(status_code=400, detail=res.get("message") or "拆单失败")
    return success(res)


@router.post("/rootcause/tickets/move")
def move_rootcause_tickets(body: TicketsMoveIn, db: Session = Depends(get_db)):
    """批量改指工单归属簇（人工纠偏，不新建簇）。"""
    from services.complaint.rootcause_lib import move_tickets
    res = move_tickets(db, body.ticket_nos, body.target_no)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message") or "移单失败")
    return success(res)


@router.put("/tickets/{ticket_id}/rootcause")
def correct_ticket_rootcause(ticket_id: int, body: TicketRootcauseIn,
                             db: Session = Depends(get_db)):
    """人工校正单条工单根因（落 rc_status='manual'，重跑不覆盖）。"""
    from services.complaint.rootcause import update_manual
    no = db.execute(text(
        "SELECT ticket_no FROM pmwb_complaint_ticket WHERE id = :id"), {"id": ticket_id}).scalar()
    if not no:
        raise HTTPException(status_code=404, detail="工单不存在")
    res = update_manual(db, no, body.model_dump())
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message") or "保存失败")
    return success(res)


@router.get("/self-analysis/options")
def self_analysis_options(db: Session = Depends(get_db)):
    """AI 主体真实问题下拉字典 + 落库覆盖统计（供台账页查询，单一真相源）。"""
    return success({
        "problems": [{"code": code, "name": name} for name, code in rule_options()],
        "intents": list(INTENTS),
        "version": SELF_ANALYSIS_VERSION,
        "source": SELF_ANALYSIS_SOURCE,
        "stats": complaint_self_analysis.stats(db),
    })


@router.get("/real-problem/batch")
def real_problem_batch(
    week: Optional[str] = Query(None, description="统计周；空=库内最新周"),
    min_cnt: int = Query(3, ge=2, description="当周同真实问题最少单量"),
    include_generic: bool = Query(False, description="是否把泛化报错/咨询类也算批量"),
    db: Session = Depends(get_db),
):
    """AI 真实问题批量投诉（双轴交叉：模块×真实问题，默认排除泛化类）。"""
    wk = (week or "").strip()
    return success({
        "summary": complaint_batch.batch_summary(db, wk, min_cnt=min_cnt),
        "items": complaint_batch.batch_real_problems(
            db, wk, min_cnt=min_cnt, include_generic=include_generic),
    })


@router.get("/categories")
def list_categories(db: Session = Depends(get_db)):
    """两级分类字典（含停用项，供维护与校正下拉）。"""
    rows = db.execute(text("""
        SELECT id, level, parent_name, name, keywords, sort_order, enabled, note, updated_at
        FROM pmwb_complaint_category
        ORDER BY sort_order ASC
    """)).mappings().all()
    return success([dict(r) for r in rows])


@router.put("/categories/{category_id}/enabled")
def toggle_category(category_id: int, body: CategoryEnabledIn, db: Session = Depends(get_db)):
    """字典启停：启停改变分类口径，必须清分类引擎进程缓存。"""
    row = db.execute(text(
        "SELECT id FROM pmwb_complaint_category WHERE id = :id"
    ), {"id": category_id}).scalar()
    if not row:
        raise HTTPException(status_code=404, detail="字典条目不存在")
    db.execute(text(
        "UPDATE pmwb_complaint_category SET enabled = :e, updated_at = :now_ts WHERE id = :id"
    ), {"e": body.enabled, "id": category_id, "now_ts": datetime.now()})
    db.commit()
    complaint_classify.clear_cache()
    return success({"id": category_id, "enabled": body.enabled})


# ── 措施台账 ─────────────────────────────────────────────────
@router.get("/actions")
def list_actions(db: Session = Depends(get_db)):
    """措施台账全量（按状态优先级 + 完成期限排序）。"""
    return success(complaint_actions.list_actions(db))


@router.post("/actions/verify")
def verify_actions(db: Session = Depends(get_db)):
    """结算验证中的措施（到观察期自动定论 effective/ineffective）。"""
    return success(complaint_actions.verify(db))


@router.post("/actions/{action_no}/go-live")
def go_live(action_no: str, body: GoLiveIn, db: Session = Depends(get_db)):
    """标记措施生效并绑定基线（生效日前 N 周该场景周均单量）。"""
    row = db.execute(text(
        "SELECT id FROM pmwb_complaint_action WHERE action_no = :no"
    ), {"no": action_no}).scalar()
    if not row:
        raise HTTPException(status_code=404, detail="措施不存在")
    complaint_actions.mark_go_live(db, action_no, body.go_live_date)
    return success(complaint_actions.list_actions(db))


@router.post("/actions")
def create_action(body: ActionCreateIn, db: Session = Depends(get_db)):
    """登记措施（可选同步创建运营工单父子关联 + 关联共性问题，进程内调用）。"""
    try:
        r = complaint_actions.add(
            db, body.l2, body.title, body.owner, body.due_date,
            body.acceptance, body.create_issue, body.desc,
            problem_nos=body.problem_nos or None,
            context_weeks=body.context_weeks,
            context_tickets=body.context_tickets,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return success(r)


@router.put("/actions/{action_no}")
def update_action(action_no: str, body: ActionUpdateIn, db: Session = Depends(get_db)):
    """编辑措施基础字段（不含状态流转——流转走任务中心统一端点）。"""
    row = db.execute(text(
        "SELECT id FROM pmwb_complaint_action WHERE action_no = :no"
    ), {"no": action_no}).scalar()
    if not row:
        raise HTTPException(status_code=404, detail="措施不存在")

    sets: List[str] = ["updated_at = :now_ts"]
    params: dict = {"no": action_no, "now_ts": datetime.now()}
    if body.title is not None:
        sets.append("title = :title")
        params["title"] = body.title
    if body.owner is not None:
        sets.append("owner = :owner")
        params["owner"] = body.owner
    if body.due_date is not None:
        sets.append("due_date = :due")
        params["due"] = body.due_date
    if body.acceptance is not None:
        sets.append("acceptance = :acc")
        params["acc"] = body.acceptance
    if body.note is not None:
        sets.append("note = :note")
        params["note"] = body.note
    if body.target_drop_pct is not None:
        sets.append("target_drop_pct = :tdp")
        params["tdp"] = body.target_drop_pct
    if body.verify_weeks is not None:
        sets.append("verify_weeks = :vw")
        params["vw"] = body.verify_weeks

    db.execute(text(
        f"UPDATE pmwb_complaint_action SET {', '.join(sets)} WHERE action_no = :no"
    ), params)
    db.commit()
    from services.complaint import get_action
    return success(get_action(db, action_no))


# ── 指标与周报 ───────────────────────────────────────────────
@router.get("/overall")
def get_overall(db: Session = Depends(get_db)):
    """整体投诉全貌（全量 / 跨周期，唯一实现 services/complaint/overall.py）。

    与 /metrics 互补：/metrics 是单周（默认库内最新周）；/overall 固定全表口径，
    **不接 week 参数**——避免同一屏出现两种汇总范围导致「数字对不上」。
    """
    return success(complaint_overall.collect(db))


@router.get("/import-status")
def get_import_status(db: Session = Depends(get_db)):
    """最近一次导入摘要（唯一实现 services/complaint/import_status.py）。

    只读 ``import_batch`` 推导净新增 / 日期范围 / 涉及周次 / 待自动补跑单数，
    不参与任何统计口径，也不接 week——与 /overall 一样固定全表视角。
    """
    return success(complaint_import_status.collect(db))


@router.get("/metrics")
def get_metrics(week: Optional[str] = Query(None), db: Session = Depends(get_db)):
    """周度指标（12 项，唯一实现 metrics.collect）。"""
    try:
        m = complaint_metrics.collect(db, week)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return success(m)


@router.post("/reports")
def gen_report(body: ReportGenIn, db: Session = Depends(get_db)):
    """生成周报（HTML 必出；PDF 失败降级仅 HTML，不抛 500）。"""
    try:
        r = complaint_pipeline.run(db, file=None, week=body.week, pdf=body.with_pdf)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    pdf_ok = Path(r["pdf"]).exists() if r["pdf"] else False
    return success({
        "week": r["week"], "total": r["total"],
        "html": r["html"],
        "pdf": r["pdf"] if pdf_ok else "",
        "pdf_generated": pdf_ok,
    })


@router.get("/reports/{week}/status")
def report_status(week: str, db: Session = Depends(get_db)):
    """周报文件新鲜度（2026-11-10 新增，11-10 二次加固）。

    为什么需要：周报是静态快照文件，数据更新后文件不会自动失效——老大反馈
    「查看最新周报」下载到的还是上周内容。

    二次加固（老大 11-10 反馈「内容还没更新」）：
      ① 取数口径与 metrics.collect 对齐，按 created_time 自然周区间统计，
         不再依赖 week 字段（week 打标缺失/错位会让新鲜度误判为 fresh）；
      ② 同时比对「数据行数」与「数据截止时间」，文件行数对不上也算过期；
      ③ PDF 单独给出 pdf_stale —— HTML 重建时 with_pdf=false 会让 PDF 永远停在旧版。
    三次加固（11-11 周报新增「全周期投诉全貌」章）：
      ④ 报告写入「全表总量 / 全表数据截至」两个 meta，与库内全表 COUNT、MAX(created_time)
         比对。补导历史工单时本周口径可能没变，但全貌已变，必须判 stale 自动重生成。
    """
    from services.complaint.metrics import week_bounds
    base = Path(r"D:\项目\个人工作台系统\docs\客诉周报")
    html = base / f"客诉周报_{week}.html"
    pdf = base / f"客诉周报_{week}.pdf"
    try:
        start, end = week_bounds(week)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail=f"周次格式不合法：{week}")
    row = db.execute(text(
        "SELECT COUNT(*), MAX(updated_at), MAX(created_time) "
        "FROM pmwb_complaint_ticket WHERE created_time >= :s AND created_time < :e"
    ), {"s": start, "e": end}).fetchone()
    data_updated = row[1] if row else None
    data_until = row[2] if row else None
    # 全周期全貌口径：与 overall.collect 同源（全表 created_time 最大值，精确到分钟）
    all_row = db.execute(text(
        "SELECT COUNT(*), MAX(created_time) FROM pmwb_complaint_ticket"
    )).fetchone()
    db_ov_total = int(all_row[0] or 0) if all_row else 0
    db_ov_until = (all_row[1].strftime("%Y-%m-%d %H:%M")
                   if all_row and all_row[1] else "")
    out = {
        "week": week,
        "exists": html.exists(),
        "html": html.exists(),
        "pdf": pdf.exists(),
        "week_total": int(row[0] or 0) if row else 0,
        "data_updated_at": data_updated.strftime("%Y-%m-%d %H:%M:%S") if data_updated else "",
        "data_until": data_until.strftime("%Y-%m-%d %H:%M") if data_until else "",
        "generated_at": "",
        "stale": True,
        "pdf_stale": False,
        "file_total": None,
        "overall_total": db_ov_total,
        "overall_until": db_ov_until,
        "file_overall_total": None,
        "file_overall_until": "",
    }
    if html.exists():
        mt = datetime.fromtimestamp(html.stat().st_mtime)
        out["generated_at"] = mt.strftime("%Y-%m-%d %H:%M:%S")
        # 文件比数据新 → 新鲜；数据有更新 → 过期需重生成
        out["stale"] = bool(data_updated and data_updated > mt)
        # 行数对不上（例如文件是旧版但 mtime 被 touch 过）也判过期
        try:
            txt = html.read_text(encoding="utf-8")
            import re
            from services.complaint.report import REPORT_VERSION
            ver = re.search(r'<meta name="pmwb-report-version" content="(\d+)"', txt)
            if not ver or int(ver.group(1)) < REPORT_VERSION:
                out["stale"] = True  # 旧模板快照（无逐日明细表/水印）必须重生成
            mm = re.search(r'<meta name="pmwb-report-week-total" content="(\d+)"', txt)
            if mm:
                out["file_total"] = int(mm.group(1))
                if out["file_total"] != out["week_total"]:
                    out["stale"] = True
            # 全貌快照：补导历史工单后全表总量/截止时间变化，必须重生成
            # （缺 meta 或 0 表示本次生成未取到全貌，不额外判 stale，避免反复重生成死循环；
            #  模板版本兜底已在上面处理过一次）
            mo = re.search(r'<meta name="pmwb-report-overall-total" content="(\d+)"', txt)
            if mo:
                out["file_overall_total"] = int(mo.group(1))
                if out["file_overall_total"] and out["file_overall_total"] != db_ov_total:
                    out["stale"] = True
            mu = re.search(r'<meta name="pmwb-report-overall-until" content="([^"]*)"', txt)
            if mu:
                out["file_overall_until"] = mu.group(1)
                if (out["file_overall_until"] and db_ov_until
                        and out["file_overall_until"] != db_ov_until):
                    out["stale"] = True
        except (OSError, ValueError):
            pass
        # PDF 只要比 HTML 旧就是陈旧快照（前端 with_pdf=false 不会重建它）
        if pdf.exists():
            out["pdf_stale"] = pdf.stat().st_mtime < html.stat().st_mtime - 1
        else:
            out["pdf_stale"] = False
    return success(out)


@router.get("/reports/{week}/download")
def download_report(week: str, ext: str = Query("html", pattern="^(html|pdf)$")):
    """下载周报文件（HTML / PDF）。禁缓存：报告是按数据重生成的动态快照，
    浏览器缓存/304 会让老大反复打开旧内容（blob 打开链路同样受益）。"""
    base = Path(r"D:\项目\个人工作台系统\docs\客诉周报")
    path = base / f"客诉周报_{week}.{ext}"
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"周报不存在：{path.name}（请先生成）")
    media = "text/html" if ext == "html" else "application/pdf"
    return FileResponse(
        path, media_type=media, filename=path.name,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


# ── 督办邮件 ─────────────────────────────────────────────────
@router.post("/actions/urge-preview")
def urge_preview(body: UrgePreviewIn, db: Session = Depends(get_db)):
    """客诉措施督办邮件：默认 dry_run（落库不真发）；真发须 confirm_send=True
    且由前端显式点击触发（邮件铁律：AI/脚本自测一律 dry_run）。

    收件对象 = 到期/超期（due_date < 今天）且状态属 planned/in_progress/ineffective
    的措施责任人，按人聚合清单走任务中心清单装配器渲染。
    """
    from datetime import date as _date
    from utils.owners import split_owners

    from services.complaint import urge_candidates
    from services.task_center import task_center_service

    candidates = urge_candidates(db)
    if body.owner:
        want = {o for o in split_owners(body.owner)}
        candidates = [c for c in candidates
                      if want & set(split_owners(c.get("owner") or ""))]
    if not candidates:
        return success({"sent": [], "skipped": "无到期/超期未完结的客诉措施"})

    today = _date.today()
    by_owner: dict = {}
    for c in candidates:
        owners = split_owners(c.get("owner") or "") or ["未指派"]
        for o in owners:
            flags: dict = {"is_overdue": False, "is_due_soon": False}
            due = c.get("due_date")
            if due:
                d = due if isinstance(due, _date) else _date.fromisoformat(str(due)[:10])
                if d < today:
                    flags["is_overdue"] = True
                elif (d - today).days <= 3:
                    flags["is_due_soon"] = True
            by_owner.setdefault(o, []).append({
                "title": f"[{c['action_no']}] {c.get('title') or ''}",
                "source_label": "客诉措施",
                "owner": o,
                "created_at": "",
                "due_date": str(due)[:10] if due else "",
                "status_label": c.get("status") or "",
                "priority": "P1",
                "description": (
                    f"针对场景：{c.get('category_l2') or '—'}；"
                    f"基线/目标：{c.get('baseline_cnt') if c.get('baseline_cnt') is not None else '—'}"
                    f" / 降{c.get('target_drop_pct') or 50}%；"
                    f"上周单量：{c.get('last_week_cnt') if c.get('last_week_cnt') is not None else '—'}；"
                    f"关联工单：{c.get('issue_no') or '—'}"
                ),
                **flags,
            })

    results = []
    for owner, tasks in by_owner.items():
        if owner == "未指派":
            results.append({"owner": owner, "skipped": "措施未指派责任人，无法督办"})
            continue
        resolved = task_center_service.resolve_contacts([owner])
        to_addr = resolved.get(owner)
        if not to_addr:
            results.append({"owner": owner, "skipped": f"收件人邮箱解析失败（{owner}）"})
            continue
        r = dispatch_email(
            db=db, to=[to_addr],
            subject=body.subject,
            scene="complaint_action_urge",
            variables={"tasks": tasks, "recipient_name": owner},
            fields={"tasks": tasks},
            recipient_name=owner,
            email_type="pmwb_complaint_urge",
            req_id=";".join(t["title"].split("]")[0][1:] for t in tasks[:5])[:64],
            req_name=f"客诉措施督办（{len(tasks)} 项）",
            ref_type="complaint_action",
            ref_id=tasks[0]["title"].split("]")[0][1:],
            raise_on_error=False,
            confirm_send=body.confirm_send,
        )
        results.append({
            "owner": owner, "to": to_addr, "task_cnt": len(tasks),
            "dry_run": bool(r.get("dry_run")), "success": r.get("success"),
            "record_id": r.get("record_id"),
            "subject": r.get("subject"),
        })
    return success({"sent": results, "total_candidates": len(candidates)})


# ── 共性问题台账（闭环管理） ─────────────────────────────────
# 注意：candidates/scan/closure-suggestions/urge-preview 须声明在 /{problem_no} 之前
@router.get("/problems")
def list_problems(
    db: Session = Depends(get_db),
    status: Optional[str] = Query(
        None, description="逗号分隔；**默认只返回在办(open,resolving)**——候选见 /problems/candidates"),
    week: Optional[str] = Query(None, description="按首见/末见周过滤"),
    stat_week: Optional[str] = Query(
        None, description="统计观察周（默认最新周）：决定「增量/累计」两列口径，不影响筛选"),
    sort: Optional[str] = Query(
        None, description="排序：delta_desc(默认前端用)/delta_asc/total_desc/total_asc"),
    l1: Optional[str] = Query(None),
    l2: Optional[str] = Query(None),
    source_type: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    owner: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    """共性问题台账分页（含关联措施数、指定周增量与截至该周累计）。"""
    items = complaint_problems.list_problems(
        db, status=status if status is not None else "open,resolving",
        week=week or "", l1=l1 or "", l2=l2 or "",
        source_type=source_type or "", keyword=keyword or "", owner=owner or "",
        limit=page_size, offset=(page - 1) * page_size,
        stat_week=stat_week or "", sort=sort or "",
    )
    return success({"items": items, "page": page, "page_size": page_size,
                    "stat_week": (stat_week or complaint_metrics.latest_week(db))})


@router.get("/weeks")
def list_weeks(n: int = Query(20, ge=1, le=60), db: Session = Depends(get_db)):
    """可选观察周列表（近 n 周，倒序，供台账「按周查看」下拉）。"""
    rows = db.execute(text(
        "SELECT DISTINCT week FROM pmwb_complaint_ticket "
        "WHERE week IS NOT NULL AND week <> '' ORDER BY week DESC"
    )).scalars().all()
    latest = complaint_metrics.latest_week(db)
    weeks = list(rows)[:n]
    if latest and latest not in weeks:
        weeks = [latest] + weeks[: n - 1]
    return success({"weeks": weeks, "latest": latest})


@router.get("/problems/candidates")
def list_candidates(db: Session = Depends(get_db)):
    """候选确认区（status=candidate，按更新时间倒序）。"""
    return success({"items": complaint_problems.list_problems(db, status="candidate")})


@router.post("/problems/scan")
def scan_problems(
    db: Session = Depends(get_db),
    week: Optional[str] = Query(None, description="周次（默认库内最新周）"),
    dry_run: bool = Query(True, description="默认仅预览不落库（阈值调优用）"),
):
    """手动重扫候选共性问题（R1-R4 规则；幂等，同场景在办只累加不新建）。"""
    try:
        return success(complaint_problems.scan_candidates(db, week=week, dry_run=dry_run))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/problems/seed-from-module")
def seed_from_module(
    db: Session = Depends(get_db),
    dry_run: bool = Query(True, description="默认仅预览不落库"),
    only_defect: bool = Query(True, description="只种子缺陷类（is_defect=1），咨询类不进台账"),
):
    """以闭集模块问题（主要投诉点）为种子生成候选问题台账（#69；幂等）。"""
    try:
        return success(complaint_problems.seed_from_module_problem(
            db, dry_run=dry_run, only_defect=only_defect))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/problems/seed-from-real-problem")
def seed_from_real_problem(
    db: Session = Depends(get_db),
    week: Optional[str] = Query(None, description="统计周（默认库内最新周）"),
    min_cnt: int = Query(3, ge=2, description="当周同真实问题最少单量"),
    dry_run: bool = Query(True, description="默认仅预览不落库"),
):
    """AI 真实问题批量投诉一键生成候选台账（幂等；沿用 candidate→confirm 状态流）。"""
    try:
        return success(complaint_problems.seed_from_real_problem(
            db, week=week, min_cnt=min_cnt, dry_run=dry_run))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/problems/closure-suggestions")
def closure_suggestions(db: Session = Depends(get_db)):
    """闭环建议清单（只读：措施全生效+连续零复发；人工确认后才 closed）。"""
    return success({"items": complaint_problems.closure_suggestions(db)})


@router.post("/problems/urge-preview")
def problems_urge(body: ProblemUrgeIn, db: Session = Depends(get_db)):
    """问题级督办（复用 complaint_action_urge 邮件场景；dry_run 默认，
    真发须前端显式 confirm_send=True）。"""
    from datetime import date as _date
    from services.complaint import urge_candidates
    from services.task_center import task_center_service

    problems = complaint_problems.list_problems(db, status="open,resolving")
    by_problem = {p["problem_no"]: p for p in problems}
    overdue_map = {c["action_no"]: c for c in urge_candidates(db)}
    candidates = []
    for p in problems.values():
        linked = complaint_problems.linked_actions(db, p["problem_no"])
        has_overdue = any(la["action_no"] in overdue_map for la in linked)
        if has_overdue or p["reopen_flag"] or p["active_weeks"] >= 12:
            for la in linked:
                if la["action_no"] not in overdue_map:
                    continue
                candidates.append({**overdue_map[la["action_no"]],
                                   "_problem": p})
    if not candidates:
        return success({"sent": [], "skipped": "无待督办的问题关联措施"})

    today = _date.today()
    by_owner: dict = {}
    for c in candidates:
        p = c["_problem"]
        owners = split_owners(c.get("owner") or "") or ["未指派"]
        for o in owners:
            flags: dict = {"is_overdue": False, "is_due_soon": False}
            due = c.get("due_date")
            if due:
                d = due if isinstance(due, _date) else _date.fromisoformat(str(due)[:10])
                if d < today:
                    flags["is_overdue"] = True
                elif (d - today).days <= 3:
                    flags["is_due_soon"] = True
            by_owner.setdefault(o, []).append({
                "title": f"[{p['problem_no']}] {p['title']}｜[{c['action_no']}] {c.get('title') or ''}"[:200],
                "source_label": "客诉共性问题",
                "owner": o,
                "created_at": "",
                "due_date": str(due)[:10] if due else "",
                "status_label": c.get("status") or "",
                "priority": "P1",
                "description": (
                    f"共性问题：{p['problem_no']}（{p['status']}）；"
                    f"在办 {p['active_weeks']} 周；当周单量 {p['week_cnt']}；"
                    f"累计复发 {p['recur_cnt']} 单"
                    + ("；⚠ 已闭环问题再次出现，建议重开" if p["reopen_flag"] else "")
                ),
                **flags,
            })

    results = []
    for owner, tasks in by_owner.items():
        if owner == "未指派":
            results.append({"owner": owner, "skipped": "措施未指派责任人，无法督办"})
            continue
        resolved = task_center_service.resolve_contacts([owner])
        to_addr = resolved.get(owner)
        if not to_addr:
            results.append({"owner": owner, "skipped": f"收件人邮箱解析失败（{owner}）"})
            continue
        r = dispatch_email(
            db=db, to=[to_addr],
            scene="complaint_action_urge",
            variables={"tasks": tasks, "recipient_name": owner},
            fields={"tasks": tasks},
            recipient_name=owner,
            email_type="pmwb_complaint_urge",
            req_id=";".join(t["title"].split("]")[0][1:] for t in tasks[:5])[:64],
            req_name=f"客诉共性问题督办（{len(tasks)} 项）",
            ref_type="complaint_action",
            ref_id=tasks[0]["title"].split("]")[0][1:],
            raise_on_error=False,
            confirm_send=body.confirm_send,
        )
        results.append({
            "owner": owner, "to": to_addr, "task_cnt": len(tasks),
            "dry_run": bool(r.get("dry_run")), "success": r.get("success"),
            "record_id": r.get("record_id"), "subject": r.get("subject"),
        })
    return success({"sent": results, "total_candidates": len(candidates)})


@router.post("/problems")
def create_problem(body: ProblemCreateIn, db: Session = Depends(get_db)):
    """手工立问题（source_type=manual；同场景在办问题已存在则拒绝）。"""
    row = db.execute(text(
        "SELECT parent_name FROM pmwb_complaint_category WHERE level = 2 AND name = :n"
    ), {"n": body.category_l2}).scalar()
    if not row:
        raise HTTPException(status_code=400, detail=f"二级场景不存在于字典：{body.category_l2}")
    inflight = complaint_problems.list_problems(db, status="candidate,open,resolving",
                                                l2=body.category_l2)
    if inflight:
        raise HTTPException(
            status_code=400,
            detail=f"该场景已有在办问题 {inflight[0]['problem_no']}（同一场景至多一条在办问题）")
    week = complaint_metrics.latest_week(db) or datetime.now().strftime("%Y-W%W")
    no = complaint_problems._next_problem_no(db, week)
    now_ts = datetime.now()
    db.execute(text("""
        INSERT INTO pmwb_complaint_problem
            (problem_no, title, category_l1, category_l2, source_type, rule_hits, status,
             first_week, last_week, owner, note, created_at, updated_at)
        VALUES (:no, :title, :l1, :l2, 'manual', 'manual', :st,
                :wk, :wk, :owner, :note, :now_ts, :now_ts)
    """), {"no": no, "title": body.title, "l1": row, "l2": body.category_l2,
           "st": "open" if body.owner else "candidate", "wk": week,
           "owner": body.owner or None, "note": body.note, "now_ts": now_ts})
    if body.owner:
        db.execute(text(
            "UPDATE pmwb_complaint_problem SET confirm_by = 'manual', confirm_at = :at "
            "WHERE problem_no = :no"
        ), {"at": now_ts, "no": no})
    db.commit()
    return success(complaint_problems.get_problem(db, no))


@router.get("/problems/{problem_no}")
def get_problem(problem_no: str, db: Session = Depends(get_db)):
    """问题详情：基础字段 + 关联措施。"""
    p = complaint_problems.get_problem(db, problem_no)
    if not p:
        raise HTTPException(status_code=404, detail=f"问题不存在：{problem_no}")
    p["trajectory"] = complaint_problems.weekly_trajectory(db, problem_no)
    return success(p)


@router.put("/problems/{problem_no}")
def update_problem(problem_no: str, body: ProblemUpdateIn, db: Session = Depends(get_db)):
    """编辑问题基础字段（不含 status）。"""
    p = complaint_problems.get_problem(db, problem_no)
    if not p:
        raise HTTPException(status_code=404, detail=f"问题不存在：{problem_no}")
    sets = ["updated_at = :now_ts"]
    params: dict = {"no": problem_no, "now_ts": datetime.now()}
    for col, val in (("title", body.title), ("category_l1", body.category_l1),
                     ("owner", body.owner), ("note", body.note)):
        if val is not None:
            sets.append(f"{col} = :{col}")
            params[col] = val
    db.execute(text(
        f"UPDATE pmwb_complaint_problem SET {', '.join(sets)} WHERE problem_no = :no"
    ), params)
    db.commit()
    return success(complaint_problems.get_problem(db, problem_no))


@router.patch("/problems/{problem_no}/status")
def change_problem_status(problem_no: str, body: ProblemStatusIn,
                          db: Session = Depends(get_db)):
    """问题状态流转（status_registry complaint_problem 域校验；闭环须结论必填）。

    问题不入任务中心（可执行单元是措施），故自设流转端点。
    """
    try:
        return success(complaint_problems.update_status(db, problem_no, body.status, {
            "owner": body.owner, "conclusion": body.conclusion,
            "closed_week": body.closed_week, "note": body.note,
        }))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/problems/{problem_no}/confirm")
def confirm_problem(problem_no: str, body: ProblemConfirmIn, db: Session = Depends(get_db)):
    """候选确认：open（入账）/ merge（合并，归因改写+计数吸收）/ ignore（忽略）。"""
    try:
        return success(complaint_problems.confirm(
            db, problem_no, body.decision, owner=body.owner,
            merged_into=body.merged_into, note=body.note or "",
            confirm_by=body.confirm_by,
        ))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/problems/{problem_no}/issue-context")
def problem_issue_context(problem_no: str, weeks: int = Query(1, ge=0, le=52),
                          db: Session = Depends(get_db)):
    """「问题 → 建运营工单」代入上下文（结构化）。

    返回 summary（情况说明总结，前端预填可编辑）+ tickets（关联投诉工单明细，
    前端表格预览，提交时作为 context_tickets JSON 存工单）。
    weeks: 1=当周（默认）、N=近 N 周、0=全周期。
    """
    try:
        ctx = complaint_actions.collect_issue_context(db, [problem_no], weeks_back=weeks)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ctx["summary"] and not ctx["tickets"]:
        raise HTTPException(status_code=404, detail=f"问题不存在：{problem_no}")
    return success(ctx)


@router.post("/problems/{problem_no}/actions")
def link_problem_action(problem_no: str, body: ProblemActionLinkIn,
                        db: Session = Depends(get_db)):
    """关联措施到问题（candidate 不可关联；跨场景给 warning 不硬拦）。"""
    try:
        return success(complaint_problems.link_action(
            db, problem_no, body.action_no, is_primary=body.is_primary,
            linked_by="manual", note=body.note or "",
        ))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/problems/{problem_no}/actions/{action_no}")
def unlink_problem_action(problem_no: str, action_no: str, db: Session = Depends(get_db)):
    """解除问题↔措施关联。"""
    complaint_problems.unlink_action(db, problem_no, action_no)
    return success({"problem_no": problem_no, "action_no": action_no, "unlinked": True})


# ── 每周导入 ─────────────────────────────────────────────────
@router.post("/import")
async def import_weekly(
    db: Session = Depends(get_db),
    file: UploadFile = File(..., description="小信工单导出 xlsx"),
    with_report: bool = Form(False, description="导入后是否直接生成周报"),
    with_pdf: bool = Form(True, description="周报是否导出 PDF"),
):
    """页面上传 xlsx 一键处理：归档 → 去重入库 → 分类 → 批量簇标记 →（可选）出周报。"""
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="仅支持 .xlsx 导出文件")

    # 落临时文件（服务层 ingest 按周归档时会再复制一份永久留底）
    suffix = Path(file.filename).suffix
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = Path(tmp.name)

    try:
        ingest_info = ingest_file(db, tmp_path, import_batch=datetime.now().strftime("%Y%m%d%H%M%S"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"文件解析失败：{e}")
    except FileNotFoundError:
        raise HTTPException(status_code=400, detail="临时文件丢失，请重试")
    finally:
        tmp_path.unlink(missing_ok=True)

    # LLM 主导归类：ingest_file 已起后台线程（归类→派生重算→共性问题识别），
    # 此处不同步等待——接口立即返回，前端提示"AI 归类后台进行中"。

    result = {
        "ingest": ingest_info,
        "llm_classify": {"started": bool(ingest_info.get("llm_classify_started")),
                          "mode": "background"},
        "report": None,
    }
    if with_report:
        try:
            r = complaint_pipeline.run(db, file=None, week=None, pdf=with_pdf)
            pdf_ok = Path(r["pdf"]).exists() if r["pdf"] else False
            result["report"] = {
                "week": r["week"], "total": r["total"], "html": r["html"],
                "pdf": r["pdf"] if pdf_ok else "", "pdf_generated": pdf_ok,
            }
        except (ValueError, RuntimeError) as e:
            # 周报失败不吞导入结果
            result["report"] = {"error": str(e)}
    return success(result)


# ── 客诉 v4.2 自动化分析链（方案 §1.3：全过程不依赖人；dry_run 默认）──────────
@router.get("/problem-v42/status")
def problem_v42_status(db: Session = Depends(get_db)):
    """最近一次验收结论、六项一票否决、待自动补跑规模。"""
    return success(problem_pipeline.status(db))


@router.get("/problem-v42/classes")
def problem_v42_classes(
    status: str = Query("", description="published/blocked/draft/voided/changed"),
    keyword: str = Query(""),
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """问题点类列表（一句具体投诉问题点 + 结构化判定卡）。"""
    return success(problem_pipeline.list_classes(
        db, status_filter=status, keyword=keyword, page=page, page_size=page_size))


@router.get("/problem-v42/unclassified")
def problem_v42_unclassified(
    reason: str = Query("", description="按缺口原因过滤"),
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """未归类清单：逐单写明缺哪项证据；「待自动补跑」单如实列出。"""
    return success(problem_pipeline.list_unclassified(
        db, reason=reason, page=page, page_size=page_size))


@router.post("/problem-v42/run")
def problem_v42_run(body: ProblemV42RunIn, db: Session = Depends(get_db)):
    """一键全链（D1→D4）。默认只读演练；显式 dry_run=false 才落库并自动补跑。"""
    return success(problem_pipeline.run_full(
        db, dry_run=body.dry_run, force=body.force,
        limit=(body.limit or None), allow_semantic=body.allow_semantic,
        max_semantic_batches=body.max_semantic_batches))


@router.post("/problem-v42/rerun-pending")
def problem_v42_rerun_pending(body: ProblemV42RunIn, db: Session = Depends(get_db)):
    """对「待自动补跑」单重跑全链；通道仍不可用时原样保留、不中断、不排队等人。"""
    return success(problem_pipeline.rerun_pending(db, dry_run=body.dry_run))


@router.get("/problem-v42/summary")
def problem_v42_summary(db: Session = Depends(get_db)):
    """报表/周报友好的紧凑摘要：已发布问题点类 + 指标 + 未归类口径（只读）。"""
    return success(problem_pipeline.summary_for_report(db))


# ───────────────────────── L2 功能模块问题（分析汇聚输出层） ─────────────────────────
from services.complaint import module_aggregate as mod_agg


@router.get("/module-problem/summary")
def module_problem_summary(db: Session = Depends(get_db)):
    """头部汇总：总工单/缺陷已归集/咨询类/未归类/低置信/缺陷类数/类单比/TOP10覆盖。"""
    return success(mod_agg.summary(db))


@router.get("/module-problem/classes")
def module_problem_classes(
    include_consult: bool = Query(False, description="是否包含咨询类"),
    keyword: str = Query(""),
    week: Optional[str] = Query(None, description="统计周（空=库内最新周）"),
    db: Session = Depends(get_db),
):
    """主要投诉点类表（模块问题级；跨表象汇聚，含本周单量与环比）。"""
    items = mod_agg.list_module_problems(db, include_consult=include_consult, week=week)
    if keyword:
        kw = keyword.strip()
        items = [i for i in items if kw in i["name"] or kw in (i["module"] or "")]
    return success({"items": items, "total": len(items)})


@router.get("/module-problem/unclassified")
def module_problem_unclassified(
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """未归类清单：逐单写明缺口（待处理队列，不污染缺陷主 KPI）。"""
    return success(mod_agg.list_unclassified(db, page=page, page_size=page_size))


@router.get("/module-problem/review-queue")
def module_problem_review_queue(
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """人工管理台队列：低置信 + 未归类 + 已改派（系统可独立运行，此为可选安全网）。"""
    return success(mod_agg.list_review_queue(db, page=page, page_size=page_size))


@router.post("/module-problem/run")
def module_problem_run(body: ModuleAggregateRunIn, db: Session = Depends(get_db)):
    """L2 闭集归并。dry_run 默认；显式 dry_run=false 才落库。"""
    return success(mod_agg.run_aggregate(db, dry_run=body.dry_run))


@router.post("/module-problem/{ticket_no}/accept")
def module_problem_accept(ticket_no: str, db: Session = Depends(get_db)):
    """人工台：一键采纳系统建议（非阻塞）。"""
    return success(mod_agg.accept_suggestion(db, ticket_no))


@router.post("/module-problem/{ticket_no}/override")
def module_problem_override(ticket_no: str, body: ModuleOverrideIn, db: Session = Depends(get_db)):
    """人工台：改派到指定模块问题（闭集内 ID 才允许）。"""
    return success(mod_agg.override_ticket(db, ticket_no, body.target_id))
