"""任务中心 Service：实时聚合全系统六类待办任务 + 邮件通知/催办。

聚合方式为实时查询（各来源 collector 内存映射为统一 TaskItem），不落快照表。
旧 /reminders 接口与 ReminderService 保持不动，本服务独立并存。
"""

import logging
import re
from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from core.config import settings
from core.exceptions import ValidationException
from db.models import (
    EmailRecord,
    PmwbActiveOptimization,
    PmwbDevTicket,
    PmwbKeyWork,
    PmwbKeyWorkMemberTask,
    PmwbKeyWorkMilestone,
    PmwbMeeting,
    PmwbMeetingAction,
    PmwbOperationIssue,
    PmwbResearchIssue,
    PmwbSensitiveReqMilestone,
    PmwbSensitiveReqTrack,
    PmwbTodo,
    SentEmail,
    now_cn,
)
from constants import status_registry
from schemas.task_center import (
    SOURCE_LABELS,
    STATUS_LABELS,
    TASK_SOURCES,
    UNIFIED_STATUSES,
    TaskItem,
    TaskRef,
    TaskSendRequest,
    TaskStats,
    TaskStatusBatchRequest,
    TaskStatusUpdateRequest,
)
from services.mail_dispatch import _render_mail, dispatch_email
from utils.dateflags import flag_due_date, parse_loose_date
from utils.email import EmailCenterClient
from utils.owners import owner_set, split_owners
from utils.master_service import master_service_client
from utils.validators import split_and_validate_emails

logger = logging.getLogger("pmwb.task_center")

DUE_SOON_DAYS = 3

# 各任务来源 detail 中承载「任务描述」的字段名（按优先级取其一）
DESC_KEYS = ["需求描述", "情况说明", "行动项", "内容", "说明", "备注", "风险说明"]

# 运营问题细分类型中文（issue_type 子类 / category 大类）
_ISSUE_TYPE_LABEL = {
    "bug": "BUG管理",
    "data_abnormal": "数据异常",
    "topic_analysis": "专题分析",
    "spot_event": "热点投诉",
    "temp_task": "临时交办",
    "other": "其他",
}
_CATEGORY_LABEL = {
    "bug": "BUG管理",
    "data": "数据异常",
    "prod": "主动运营",
    "task": "临时交办",
    "complaint": "热点投诉",
}

# 原始状态 → 统一状态 的映射已收敛到 constants/status_registry.py::to_unified
# （唯一真相源）。历史实现此处曾有 3 份 dict 副本 + 1 个自由串容错函数，
# 新增状态时会静默兜底成 pending，故整体删除，改由注册表派生。


def _flag_dates(due: Optional[date], status: str) -> Dict[str, bool]:
    """计算超期/临期标记（终态不算），复用共享日期工具。"""
    return flag_due_date(due, status, due_soon_days=DUE_SOON_DAYS)


class TaskCenterService:
    """任务中心聚合服务。"""

    def __init__(self):
        self.email_client = EmailCenterClient()

    # ------------------------------------------------------------------
    # collectors：每个来源一个采集器，返回 List[TaskItem]
    # ------------------------------------------------------------------

    def collect_todo(self, db: Session) -> List[TaskItem]:
        rows = db.query(PmwbTodo).all()
        items: List[TaskItem] = []
        # 个人待办表无 owner 字段（天然属于本人），统一取 settings.SELF_NAME。
        # 历史遗留：此处曾硬编码 "我"，导致按人汇总时本人被拆成「我」「陈大海」两个桶。
        self_name = getattr(settings, "SELF_NAME", "") or ""
        for r in rows:
            status = status_registry.to_unified("todo", r.status)
            flags = _flag_dates(r.due_date, status)
            items.append(TaskItem(
                task_id=f"todo:{r.id}",
                source="todo",
                source_label=SOURCE_LABELS["todo"],
                source_id=str(r.id),
                title=r.title or "",
                status=status,
                status_label=STATUS_LABELS[status],
                raw_status=r.status or "",
                owner=self_name,
                priority=r.priority,
                due_date=r.due_date,
                created_at=r.created_at.date() if r.created_at else None,
                source_url=f"/todo?id={r.id}",
                detail={
                    "分类": r.category,
                    "内容": (r.content or ""),
                    "来源": r.source,
                    "截止时间": r.due_time,
                },
                **flags,
            ))
        return items

    def collect_operation_issue(self, db: Session) -> List[TaskItem]:
        rows = db.query(PmwbOperationIssue).all()
        items: List[TaskItem] = []
        for r in rows:
            status = status_registry.to_unified("operation", r.status)
            # 计划完成时间优先取 go_live_date；为空时回退发现时间
            due = r.go_live_date
            if not due and r.discovery_date:
                due = r.discovery_date.date()
            flags = flag_due_date(due, status, due_soon_days=DUE_SOON_DAYS)
            items.append(TaskItem(
                task_id=f"operation_issue:{r.id}",
                source="operation_issue",
                source_label=SOURCE_LABELS["operation_issue"],
                source_id=str(r.id),
                title=f"[{r.issue_no}] {r.title or ''}",
                status=status,
                status_label=STATUS_LABELS[status],
                raw_status=r.status or "",
                owner=r.handler or "",
                priority=r.impact_level,
                due_date=due,
                created_at=r.created_at.date() if r.created_at else None,
                source_url=f"/operation?issueId={r.id}",
                detail={
                    "工单编号": r.issue_no,
                    "问题大类": _CATEGORY_LABEL.get(r.category, r.category or "—"),
                    "问题类型": _ISSUE_TYPE_LABEL.get(r.issue_type, r.issue_type or "—"),
                    "关联系统": r.related_system,
                    "关联需求": r.related_req_id,
                    "情况说明": (r.situation_desc or ""),
                },
                **flags,
            ))
        return items

    def collect_research_issue(self, db: Session) -> List[TaskItem]:
        """一线调研工单采集器。"""
        rows = db.query(PmwbResearchIssue).all()
        items: List[TaskItem] = []
        SUB_TYPE_LABEL = {
            "leader_research": "领导调研",
            "frontline_station": "一线驻点",
            "huaian_order_center": "淮安订单中心调研",
        }
        CITY_LABEL = {
            "nanjing": "南京", "suzhou": "苏州", "wuxi": "无锡",
            "changzhou": "常州", "zhenjiang": "镇江", "yangzhou": "扬州",
            "taizhou": "泰州", "nantong": "南通", "yancheng": "盐城",
            "huaian": "淮安", "suqian": "宿迁", "xuzhou": "徐州",
            "lianyungang": "连云港",
        }
        for r in rows:
            status = status_registry.to_unified("research", r.status)
            due = r.go_live_date or r.feedback_deadline
            flags = _flag_dates(due, status)
            items.append(TaskItem(
                task_id=f"research_issue:{r.id}",
                source="research_issue",
                source_label=SOURCE_LABELS["research_issue"],
                source_id=str(r.id),
                title=f"[{r.issue_no}] {r.title or ''}",
                status=status,
                status_label=STATUS_LABELS[status],
                raw_status=r.status or "",
                owner=r.vendor_handlers or "",
                priority=r.impact_level,
                due_date=due,
                created_at=r.created_at.date() if r.created_at else None,
                # 一线调研已升级为一级模块（/research）；旧路径 /operation/research 由前端 redirect 兼容
                source_url=f"/research?issueId={r.id}",
                detail={
                    "工单编号": r.issue_no,
                    "子类": SUB_TYPE_LABEL.get(r.sub_type, r.sub_type or "—"),
                    "地市": CITY_LABEL.get(r.city, r.city or "—"),
                    "问题性质": r.issue_nature or "—",
                    "关联需求": r.related_req_id,
                    "情况说明": (r.situation_desc or ""),
                },
                **flags,
            ))
        return items

    def collect_dev_ticket(self, db: Session) -> List[TaskItem]:
        rows = db.query(PmwbDevTicket).all()
        items: List[TaskItem] = []
        for r in rows:
            status = status_registry.to_unified("ticket", r.status)
            flags = {
                "is_overdue": bool(r.is_overdue) and status != "done",
                "is_due_soon": False,
            }
            title = (r.description or "").strip().splitlines()[0] if r.description else ""
            items.append(TaskItem(
                task_id=f"dev_ticket:{r.id}",
                source="dev_ticket",
                source_label=SOURCE_LABELS["dev_ticket"],
                source_id=str(r.id),
                title=f"[{r.ticket_no}] {title}",
                status=status,
                status_label=STATUS_LABELS[status],
                raw_status=r.status or "",
                owner=r.developer or "",
                priority=r.priority,
                due_date=r.go_live_date,  # 开发工单计划完成=实际上线日期
                created_at=r.created_at.date() if r.created_at else None,
                source_url=f"/requirement-delivery?ticket={r.ticket_no}",
                detail={
                    "工单编号": r.ticket_no,
                    "关联需求": r.req_id,
                    "涉及系统": r.system_name,
                    "开发团队": r.dev_team,
                    "进度": f"{r.progress or 0}%",
                    "风险说明": (r.risk_note or ""),
                },
                **flags,
            ))
        return items

    def collect_meeting_action(self, db: Session) -> List[TaskItem]:
        rows = (
            db.query(PmwbMeetingAction, PmwbMeeting.title)
            .outerjoin(PmwbMeeting, PmwbMeetingAction.meeting_id == PmwbMeeting.id)
            .all()
        )
        items: List[TaskItem] = []
        for r, meeting_title in rows:
            status = status_registry.to_unified("meeting_action", r.status)
            flags = _flag_dates(r.due_date, status)
            items.append(TaskItem(
                task_id=f"meeting_action:{r.id}",
                source="meeting_action",
                source_label=SOURCE_LABELS["meeting_action"],
                source_id=str(r.id),
                title=(r.content or ""),
                status=status,
                status_label=STATUS_LABELS[status],
                raw_status=r.status or "",
                owner=r.owner or "",
                priority=None,
                due_date=r.due_date,
                created_at=r.created_at.date() if r.created_at else None,
                source_url=f"/meeting?actionId={r.id}",
                synced_to_todo=bool(r.related_todo_id),
                detail={
                    "所属会议": meeting_title or f"会议#{r.meeting_id}",
                    "行动项": (r.content or ""),
                    "分类": r.category,
                },
                **flags,
            ))
        return items

    def collect_key_work(self, db: Session) -> List[TaskItem]:
        items: List[TaskItem] = []
        # 成员待办
        tasks = (
            db.query(PmwbKeyWorkMemberTask, PmwbKeyWork.title)
            .outerjoin(PmwbKeyWork, PmwbKeyWorkMemberTask.key_work_id == PmwbKeyWork.id)
            .all()
        )
        for r, kw_title in tasks:
            status = status_registry.to_unified("keywork_task", r.status)
            flags = _flag_dates(r.due_date, status)
            items.append(TaskItem(
                task_id=f"key_work:task-{r.id}",
                source="key_work",
                source_label=SOURCE_LABELS.get("key_work", "重点工作"),
                source_id=f"task-{r.id}",
                title=r.title or "",
                status=status,
                status_label=STATUS_LABELS[status],
                raw_status=r.status or "",
                owner=r.assignee or "",
                priority=None,
                due_date=r.due_date,
                created_at=r.created_at.date() if r.created_at else None,
                source_url=f"/key-works?id=task-{r.id}",
                detail={
                    "类型": "成员待办",
                    "所属重点工作": kw_title,
                    "备注": (r.note or ""),
                },
                **flags,
            ))
        # 里程碑
        milestones = (
            db.query(PmwbKeyWorkMilestone, PmwbKeyWork.title, PmwbKeyWork.owner)
            .outerjoin(PmwbKeyWork, PmwbKeyWorkMilestone.key_work_id == PmwbKeyWork.id)
            .all()
        )
        for r, kw_title, kw_owner in milestones:
            status = status_registry.to_unified("keywork_ms", r.status)
            flags = _flag_dates(r.due_date, status)
            items.append(TaskItem(
                task_id=f"key_work:milestone-{r.id}",
                source="key_work",
                source_label=SOURCE_LABELS.get("key_work", "重点工作"),
                source_id=f"milestone-{r.id}",
                title=f"[里程碑] {r.name or ''}",
                status=status,
                status_label=STATUS_LABELS[status],
                raw_status=r.status or "",
                owner=kw_owner or "",
                priority=None,
                due_date=r.due_date,
                created_at=r.created_at.date() if r.created_at else None,
                source_url=f"/key-works?id=milestone-{r.id}",
                detail={
                    "类型": "里程碑",
                    "所属重点工作": kw_title,
                    "说明": (r.note or ""),
                },
                **flags,
            ))
        return items

    def collect_active_optimization(self, db: Session) -> List[TaskItem]:
        """主动优化建议：待评估视为待处理，已采纳视为完成，不采纳视为阻塞/挂起。"""
        rows = db.query(PmwbActiveOptimization).all()
        items: List[TaskItem] = []
        for r in rows:
            status = status_registry.to_unified("active_optimization", r.status)
            items.append(TaskItem(
                task_id=f"active_optimization:{r.id}",
                source="active_optimization",
                source_label=SOURCE_LABELS["active_optimization"],
                source_id=str(r.id),
                title=r.title or "未命名优化建议",
                status=status,
                status_label=STATUS_LABELS[status],
                raw_status=r.status or "pending",
                owner=r.admin_name or "",
                priority="P2",
                due_date=None,
                created_at=r.created_at.date() if r.created_at else None,
                source_url=f"/requirement-delivery?activeOpt={r.id}",
                detail={
                    "现状描述": r.current_situation or "",
                    "优化建议": r.suggestion or "",
                    "关联需求": r.req_id or "",
                    "备注": r.note or "",
                },
                is_overdue=False,
                is_due_soon=False,
            ))
        return items

    def collect_requirement_urge(self, db: Session) -> List[TaskItem]:
        """待催办需求（团队评估维度）：以 pmwb_requirement_evaluation 为准。

        判据（2026-08 修正）：团队评估行「工作量（人天）」为空 且「复核工作量（人天）」为空
        才算评估未完成、进入待催办；「已复核」（review_workload 非空，含复核为 0
        即"评估不需要开发"的情况）一律不催办，与前端「按系统/团队评估」状态列口径对齐。
        每条未完成行归属其自身的 SA 负责人（按 需求+SA 去重）。
        需求已关闭/暂停不催办。
        """
        from db.models import PmwbRequirementEvaluation, PmwbRequirementExt

        # 需求宇宙 = sent_emails 去重后的 req_id（与需求模块口径一致，排除孤儿 ext 脏数据）
        sent_req_ids = {
            row[0] for row in db.query(SentEmail.req_id).distinct().all() if row[0]
        }
        # 有效状态：ext.status 非空用之，否则兜底为 'proposed'（与需求模块/前端渲染完全对齐）
        ext_status = {
            r[0]: (r[1] if r[1] else "proposed")
            for r in db.query(PmwbRequirementExt.req_id, PmwbRequirementExt.status).all()
            if r[0] in sent_req_ids
        }
        # 需求级终态集合（已关闭/暂停/作废的不催办）
        closed_ids = {
            rid
            for rid in sent_req_ids
            if ext_status.get(rid, "proposed") in ("closed", "paused", "cancelled")
        }

        rows = (
            db.query(
                PmwbRequirementEvaluation.req_id,
                PmwbRequirementEvaluation.req_name,
                PmwbRequirementEvaluation.proposer,
                PmwbRequirementEvaluation.sa_name,
                PmwbRequirementEvaluation.system_name,
                PmwbRequirementEvaluation.send_datetime,
                PmwbRequirementEvaluation.created_at,
            )
            .filter(
                func.coalesce(PmwbRequirementEvaluation.workload, 0) == 0,
                PmwbRequirementEvaluation.review_workload.is_(None),
            )
            .order_by(
                PmwbRequirementEvaluation.req_id,
                PmwbRequirementEvaluation.sa_name,
            )
            .all()
        )
        # 批量回填需求级开发单号（统一来源 SentEmail）
        req_ids = [r.req_id for r in rows]
        dev_ticket_map: Dict[str, str] = {}
        if req_ids:
            for rid, tno in (
                db.query(SentEmail.req_id, SentEmail.dev_ticket_no)
                .filter(SentEmail.req_id.in_(req_ids))
                .all()
            ):
                if tno:
                    dev_ticket_map[rid] = tno

        # 需求描述映射（优先 ext，回退 sent_email），用于催办正文
        req_ids = [r.req_id for r in rows if r.req_id not in closed_ids]
        desc_map: Dict[str, Optional[str]] = {}
        if req_ids:
            ext_rows = (
                db.query(PmwbRequirementExt.req_id, PmwbRequirementExt.description)
                .filter(PmwbRequirementExt.req_id.in_(req_ids))
                .all()
            )
            for rid, d in ext_rows:
                if d:
                    desc_map[rid] = d
            still_missing = [rid for rid in req_ids if rid not in desc_map]
            if still_missing:
                sent_rows = (
                    db.query(SentEmail.req_id, SentEmail.description)
                    .filter(SentEmail.req_id.in_(still_missing))
                    .all()
                )
                for rid, d in sent_rows:
                    if d and rid not in desc_map:
                        desc_map[rid] = d

        items: List[TaskItem] = []
        seen = set()
        for r in rows:
            if r.req_id in closed_ids:
                continue
            owner = (r.sa_name or "").strip() or "未分配"
            key = (r.req_id, owner)
            if key in seen:
                continue
            seen.add(key)
            system = (r.system_name or "").strip() or "未指定"
            desc = desc_map.get(r.req_id) or ""
            items.append(TaskItem(
                task_id=f"requirement_urge:{r.req_id}:{owner}",
                source="requirement_urge",
                source_label=SOURCE_LABELS["requirement_urge"],
                source_id=f"{r.req_id}:{owner}",
                title=f"[{r.req_id}] {r.req_name or ''}",
                status="pending",
                status_label=STATUS_LABELS["pending"],
                raw_status="待团队评估",
                owner=owner,
                priority=None,
                due_date=None,
                # 需求催办派生自 PmwbRequirementEvaluation（无 propose_time）：
                # 优先「邮件发送时间」send_datetime（需求提出溯源），回退评估记录播种时间 created_at，
                # 供邮件展示创建时间/已历时。
                created_at=parse_loose_date(r.send_datetime) or parse_loose_date(r.created_at),
                source_url=f"/requirement-delivery?req={r.req_id}&sa={r.sa_name}",
                detail={
                    "需求编号": r.req_id,
                    "提出人": r.proposer,
                    "涉及系统": system,
                    "评估团队(SA)": owner,
                    "团队评估状态": "评估未完成",
                    "需求描述": desc,
                    "开发单号": dev_ticket_map.get(r.req_id) or "",
                },
                is_overdue=False,
                is_due_soon=False,
            ))
        return items

    def collect_sensitive_req(self, db: Session) -> List[TaskItem]:
        """敏感需求（P0/P1 倒排跟踪，2026-10-25）：以 pmwb_sensitive_req_track 在跟池为准。

        粒度 = 需求（req_id）一列；跟踪态经 status_registry（sensitive_req_track 域）
        统一化；due_date 取「最近关键里程碑 planned_end」，无里程碑回退上线要求日
        （ext.version_required_date，倒排终点权威源）。
        本体字段实时回读 ext/sent_emails，不读跟踪快照（与 sensitive_req 服务同铁律）。
        """
        from db.models import PmwbRequirementExt  # 与 collect_requirement_urge 同模式：方法内局部导入

        rows = (
            db.query(PmwbSensitiveReqTrack)
            .filter(
                PmwbSensitiveReqTrack.is_sensitive == 1,
                PmwbSensitiveReqTrack.track_status.in_(("active", "delayed", "escalated")),
            )
            .all()
        )
        if not rows:
            return []
        req_ids = [r.req_id for r in rows]

        ext_map = {
            r[0]: r
            for r in (
                db.query(
                    PmwbRequirementExt.req_id,
                    PmwbRequirementExt.priority,
                    PmwbRequirementExt.status,
                    PmwbRequirementExt.version_required_date,
                )
                .filter(PmwbRequirementExt.req_id.in_(req_ids))
                .all()
            )
        }
        name_map: Dict[str, str] = {}
        for rid, rname in (
            db.query(SentEmail.req_id, SentEmail.req_name)
            .filter(SentEmail.req_id.in_(req_ids))
            .all()
        ):
            if rid and rname and rid not in name_map:
                name_map[rid] = rname

        ms_rows = (
            db.query(PmwbSensitiveReqMilestone)
            .filter(PmwbSensitiveReqMilestone.req_id.in_(req_ids))
            .all()
        )
        ms_by_req: Dict[str, List[PmwbSensitiveReqMilestone]] = {}
        for ms in ms_rows:
            ms_by_req.setdefault(ms.req_id, []).append(ms)

        today = now_cn().date()
        items: List[TaskItem] = []
        for row in rows:
            ext = ext_map.get(row.req_id)
            if ext is None or ext[2] == "closed":
                # 源需求已删/已上线：不进任务列表（跟踪池闭环由 sensitive_req.sync 负责）
                continue
            _, priority, status, vrd = ext

            milestones = ms_by_req.get(row.req_id, [])
            pending = [
                m for m in milestones
                if m.status != "done" and m.planned_end
            ]
            overdue_ms = [m for m in pending if m.planned_end < today]
            due_soon_ms = [
                m for m in pending
                if m not in overdue_ms
                and (m.planned_end - today).days <= DUE_SOON_DAYS
            ]
            # 最近关键里程碑：超期最早 > 临期最早 > 未来最早
            focus = (
                sorted(overdue_ms, key=lambda m: m.planned_end)[0]
                if overdue_ms
                else (
                    sorted(due_soon_ms, key=lambda m: m.planned_end)[0]
                    if due_soon_ms
                    else (sorted(pending, key=lambda m: m.planned_end)[0] if pending else None)
                )
            )
            due = focus.planned_end if focus else vrd
            status_u = status_registry.to_unified(
                status_registry.resolve_domain("sensitive_req"), row.track_status
            )

            items.append(TaskItem(
                task_id=f"sensitive_req:{row.req_id}",
                source="sensitive_req",
                source_label=SOURCE_LABELS["sensitive_req"],
                source_id=row.req_id,
                title=f"[{row.req_id}] {name_map.get(row.req_id, '')}",
                status=status_u,
                status_label=STATUS_LABELS[status_u],
                raw_status=row.track_status,
                owner=(focus.owner if focus and focus.owner else ""),
                priority=priority or None,
                due_date=due,
                created_at=row.first_seen_at.date() if row.first_seen_at else None,
                source_url=f"/requirement-delivery?sensitive={row.req_id}",
                detail={
                    "需求编号": row.req_id,
                    "上线要求": vrd.isoformat() if vrd else "未填",
                    "里程碑进度": f"{sum(1 for m in milestones if m.status == 'done')}/{len(milestones)}",
                    "卡点": (
                        f"{focus.team_system_name}·{focus.stage}（{focus.planned_end.isoformat()}）"
                        if focus else "—"
                    ),
                    "督办次数": str(row.urge_count or 0),
                },
            is_overdue=bool(overdue_ms),
            is_due_soon=bool(due_soon_ms),
        ))
        return items

    def collect_complaint_action(self, db: Session) -> List[TaskItem]:
        """客诉改进措施（2026-10-27）：pmwb_complaint_action 全量入列（对齐
        collect_operation_issue 全量模式，终态由统一态映射呈现，保障就地
        改状态后 get_detail 回读不丢）。状态域 complaint_action，source_id
        = action_no（非数字主键，_source_row/_split_sid 已按前缀特判）。
        """
        from db.models import PmwbComplaintAction
        from db.models import PmwbComplaintProblem as _Problem

        rows = db.query(PmwbComplaintAction).all()
        # 所属共性问题（一措施可挂多问题，展示首问题号；问题不入任务中心，仅详情可见）
        links = db.execute(text(
            "SELECT l.action_no, p.problem_no, p.status "
            "FROM pmwb_complaint_problem_action l "
            "JOIN pmwb_complaint_problem p ON p.problem_no = l.problem_no "
            "ORDER BY l.id"
        )).fetchall()
        problem_of: dict = {}
        for _ano, _pno, _pst in links:
            problem_of.setdefault(_ano, []).append((_pno, _pst))
        _p_labels = status_registry.labels_for("complaint_problem")
        items: List[TaskItem] = []
        for r in rows:
            status_u = status_registry.to_unified("complaint_action", r.status)
            due = r.due_date
            flags = flag_due_date(due, status_u, due_soon_days=DUE_SOON_DAYS)
            p_links = problem_of.get(r.action_no) or []
            p_label = "、".join(pno for pno, _ in p_links) if p_links else "—"
            items.append(TaskItem(
                task_id=f"complaint_action:{r.action_no}",
                source="complaint_action",
                source_label=SOURCE_LABELS["complaint_action"],
                source_id=r.action_no,
                title=f"[{r.action_no}] {r.title or ''}",
                status=status_u,
                status_label=STATUS_LABELS[status_u],
                raw_status=r.status or "",
                owner=r.owner or "",
                priority="P1",
                due_date=due,
                created_at=r.created_at.date() if r.created_at else None,
                source_url=f"/operation/complaint-center/actions?action_no={r.action_no}",
                detail={
                    "措施编号": r.action_no,
                    "针对场景": r.category_l2 or "—",
                    "要求完成": due.isoformat() if due else "未填",
                    "基线/目标": f"{r.baseline_cnt if r.baseline_cnt is not None else '—'} / 降{r.target_drop_pct or 50}%",
                    "上周单量": str(r.last_week_cnt) if r.last_week_cnt is not None else "—",
                    "实际降幅": f"{r.actual_drop_pct}%" if r.actual_drop_pct is not None else "—",
                    "关联工单": r.issue_no or "—",
                    "所属共性问题": p_label,
                    "问题状态": "、".join(
                        _p_labels.get(pst, pst) for _, pst in p_links) if p_links else "—",
                },
                **flags,
            ))
        return items

    # ------------------------------------------------------------------
    # 聚合查询
    # ------------------------------------------------------------------

    _COLLECTORS = {
        "todo": "collect_todo",
        "operation_issue": "collect_operation_issue",
        "research_issue": "collect_research_issue",
        "dev_ticket": "collect_dev_ticket",
        "meeting_action": "collect_meeting_action",
        # 2026-10-15：key_work 已移出任务来源（见 schemas/task_center.TASK_SOURCES 注释）。
        # collect_key_work 方法体保留但**不注册**，故不会参与采集/统计/列表。
        "requirement_urge": "collect_requirement_urge",
        "active_optimization": "collect_active_optimization",
        # 2026-10-25：敏感需求跟踪（P0/P1 倒排督办），req 粒度，仅「在跟池」入列
        "sensitive_req": "collect_sensitive_req",
        # 2026-10-27：客诉改进措施（压降闭环），action_no 粒度，全量入列
        "complaint_action": "collect_complaint_action",
    }

    def collect_with_report(
        self, db: Session, sources: Optional[List[str]] = None
    ) -> tuple[List[TaskItem], List[str]]:
        """采集全部来源，返回 (items, 失败来源列表)。

        与 _collect 的唯一区别：**显式回报失败来源**。高级别工单同步依赖该信息，
        避免「某来源采集抖动 → 其余来源照常刷新 → 该来源工单被误判为源消失」。

        注意：本方法只读不写；是否把失败来源纳入后续判定由调用方决定。
        """
        targets = sources or TASK_SOURCES
        all_items: List[TaskItem] = []
        failed: List[str] = []
        for src in targets:
            method = self._COLLECTORS.get(src)
            if not method:
                continue
            try:
                all_items.extend(getattr(self, method)(db))
            except Exception as exc:  # noqa: BLE001
                logger.warning("任务中心来源 %s 采集失败: %s", src, exc)
                failed.append(src)
        return all_items, failed

    def _collect(self, db: Session, sources: Optional[List[str]] = None) -> List[TaskItem]:
        items, _ = self.collect_with_report(db, sources)
        return items

    def get_tasks(
        self,
        db: Session,
        source: Optional[str] = None,
        status: Optional[str] = None,
        only_overdue: bool = False,
        include_done: bool = False,
        keyword: Optional[str] = None,
        issue_type: Optional[str] = None,
        owners: Optional[List[str]] = None,
        priorities: Optional[List[str]] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """统一任务列表（筛选 + 分页）。

        priorities（2026-10-15 新增）：按源表级别原值过滤（大小写不敏感，
        "P0"/"p0" 等价），供「高级别工单」等按级别筛选场景复用。
        """
        sources = [source] if source else None
        items = self._collect(db, sources)
        if not include_done:
            items = [t for t in items if t.status not in ("done", "blocked")]
        if status:
            items = [t for t in items if t.status == status]
        if issue_type:
            items = [
                t for t in items
                if (t.detail or {}).get("问题类型") == issue_type
            ]
        if owners:
            wanted = {str(o).strip() for o in owners if str(o).strip()}
            if wanted:
                # 多负责人：一条任务挂多人时，按人筛选应对每个人都命中
                items = [t for t in items if owner_set(t.owner) & wanted]
        if priorities:
            wanted_p = {str(p).strip().upper() for p in priorities if str(p).strip()}
            if wanted_p:
                items = [
                    t for t in items
                    if str(t.priority or "").strip().upper() in wanted_p
                ]
        if only_overdue:
            items = [t for t in items if t.is_overdue]
        if keyword:
            kw = keyword.strip().lower()
            items = [
                t for t in items
                if kw in t.title.lower() or kw in (t.owner or "").lower()
                or kw in str(t.detail).lower()
            ]
        # 排序：默认按创建时间倒序（无创建时间排最后）；超期/临期仍由高亮与"只看超期"筛选突出
        items.sort(key=lambda t: t.created_at or date.min, reverse=True)
        total = len(items)
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        start = (page - 1) * page_size
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": items[start:start + page_size],
        }

    def get_stats(self, db: Session) -> TaskStats:
        """统计卡：总待办/超期/临期/各来源/各状态计数（不含终态）。"""
        items = [t for t in self._collect(db) if t.status not in ("done", "blocked")]
        by_source: Dict[str, int] = {s: 0 for s in TASK_SOURCES}
        by_status: Dict[str, int] = {}
        by_issue_type: Dict[str, int] = {}
        overdue = due_soon = 0
        for t in items:
            by_source[t.source] = by_source.get(t.source, 0) + 1
            by_status[t.status] = by_status.get(t.status, 0) + 1
            if t.source == "operation_issue":
                it = (t.detail or {}).get("问题类型") or "其他"
                by_issue_type[it] = by_issue_type.get(it, 0) + 1
            if t.is_overdue:
                overdue += 1
            elif t.is_due_soon:
                due_soon += 1
        return TaskStats(
            total=len(items),
            overdue=overdue,
            due_soon=due_soon,
            by_source=by_source,
            by_status=by_status,
            by_issue_type=by_issue_type,
        )

    # ------------------------------------------------------------------
    # 总览统计（来源维度 + 责任人维度）
    # ------------------------------------------------------------------

    UNASSIGNED_LABEL = "未指派"

    @staticmethod
    def _rate(part: int, total: int) -> float:
        """百分比（保留 1 位小数），分母为 0 时返回 0。"""
        return round(part * 100.0 / total, 1) if total else 0.0

    def get_stats_by_owner(self, db: Session, include_done: bool = False) -> Dict[str, Any]:
        """任务总览统计：来源维度 + 责任人维度（任务总览页责任人分布矩阵用）。

        与运营监控 /operation/stats/by-handler 同构，按任务中心实际语义定制：

        - 默认口径为「未完结」（仅 pending + in_progress，排除 done 与 blocked）：
          任务中心仅关注在途工单；blocked_total 单独计数作为旁注暴露被卡任务；
          include_done=true 时含已完成/阻塞（用于对比展示）；
        - 全局块（summary / source_matrix）按 source + status 聚合，一条任务只计一次；
        - 责任人块按 split_owners 拆分 owner 串（库中逗号/顿号混用），一条任务挂多人时
          人人计数，因此责任人块求和 ≥ 全局 total，属刻意设计（与运营监控同口径）；
        - 责任人字段为空的历史脏数据归入「未指派」桶并沉底；
        - 超期为实时计算（不同于运营工单依赖库字段 is_overdue），单独作为风险指标暴露。
        """
        all_items = self._collect(db)
        blocked_total = sum(1 for t in all_items if t.status == "blocked")
        # 未完结口径（默认）：仅 pending + in_progress，排除 done 与 blocked
        items = (
            all_items
            if include_done
            else [t for t in all_items if t.status in ("pending", "in_progress")]
        )
        statuses = list(UNIFIED_STATUSES)

        # 1) 全局：来源 × 状态（未完结口径，blocked_total 单独计）
        source_matrix: Dict[str, Dict[str, Any]] = {}
        status_totals: Dict[str, int] = {s: 0 for s in statuses}
        overdue_total = due_soon_total = 0
        for t in items:
            bucket = source_matrix.setdefault(
                t.source,
                {**{s: 0 for s in statuses}, "total": 0, "overdue": 0, "due_soon": 0},
            )
            bucket["total"] += 1
            if t.status in status_totals:
                bucket[t.status] += 1
                status_totals[t.status] += 1
            if t.is_overdue:
                bucket["overdue"] += 1
                overdue_total += 1
            if t.is_due_soon:
                bucket["due_soon"] += 1
                due_soon_total += 1
        for bucket in source_matrix.values():
            bucket["active"] = bucket["pending"] + bucket["in_progress"]
            bucket["overdue_rate"] = self._rate(bucket["overdue"], bucket["total"])

        grand_total = len(items)
        summary = {
            **status_totals,
            "total": grand_total,
            "active": status_totals["pending"] + status_totals["in_progress"],
            "overdue": overdue_total,
            "due_soon": due_soon_total,
            "blocked_total": blocked_total,
            "overdue_rate": self._rate(overdue_total, grand_total),
        }

        # 2) 责任人：owner × 来源 × 状态
        buckets: Dict[str, Dict[str, Any]] = {}
        for t in items:
            names = split_owners(t.owner)
            is_unassigned = not names
            for name in (names or [self.UNASSIGNED_LABEL]):
                b = buckets.get(name)
                if b is None:
                    b = {
                        "name": name,
                        "unassigned": is_unassigned,
                        "total": 0,
                        "overdue": 0,
                        "due_soon": 0,
                        "matrix": {},
                        "source_totals": {},
                        "status_totals": {s: 0 for s in statuses},
                    }
                    buckets[name] = b
                b["total"] += 1
                if t.is_overdue:
                    b["overdue"] += 1
                if t.is_due_soon:
                    b["due_soon"] += 1
                b["source_totals"][t.source] = b["source_totals"].get(t.source, 0) + 1
                row = b["matrix"].setdefault(t.source, {s: 0 for s in statuses})
                if t.status in row:
                    row[t.status] += 1
                    b["status_totals"][t.status] += 1

        owners: List[Dict[str, Any]] = []
        for b in buckets.values():
            st = b["status_totals"]
            # 行合计（矩阵右侧「合计」列）：每个来源在该责任人下的任务数
            b["cat_totals"] = {src: sum(row.values()) for src, row in b["matrix"].items()}
            b["done"] = st["done"]
            b["active"] = st["pending"] + st["in_progress"]
            b["overdue_rate"] = self._rate(b["overdue"], b["total"])
            owners.append(b)

        # 排序：超期多者前置（风险可见），任务量次之；「未指派」永远沉底
        owners.sort(
            key=lambda x: (bool(x["unassigned"]), -x["overdue"], -x["total"], x["name"])
        )

        # 只暴露有数据的来源行（如开发工单为 0 时不占位），前端据此渲染矩阵行
        sources = [s for s in TASK_SOURCES if source_matrix.get(s, {}).get("total")]

        return {
            "generated_at": now_cn().isoformat(),
            "statuses": statuses,
            "sources": sources,
            "summary": summary,
            "source_matrix": source_matrix,
            "owner_count": sum(1 for o in owners if not o["unassigned"]),
            "unassigned_total": sum(o["total"] for o in owners if o["unassigned"]),
            "owners": owners,
        }

    def get_detail(self, db: Session, task_id: str) -> Optional[TaskItem]:
        """任务详情：按复合键定位。"""
        if ":" not in task_id:
            raise ValidationException("task_id 格式应为 source:source_id")
        source = task_id.split(":", 1)[0]
        if source not in TASK_SOURCES:
            raise ValidationException(f"未知任务来源：{source}")
        for t in self._collect(db, [source]):
            if t.task_id == task_id:
                return t
        return None

    # ------------------------------------------------------------------
    # 就地切换状态（2026-10：任务中心统一入口，无需跳转源模块）
    # ------------------------------------------------------------------

    # 必填列的中文名（用于错误提示）
    _FIELD_LABELS = {
        "handler": "处理人",
        "vendor_handlers": "厂家责任人",
        "assignee": "负责人",
        "owner": "责任人",
        "go_live_date": "生效日",
    }

    @staticmethod
    def _split_sid(source_id: str) -> str:
        """key_work 的 source_id 形如 task-12 / milestone-3；其余为纯 id。

        仅当首段为 key_work 前缀时才切分；CACT-xxx 等带连字符的业务单号原样返回。
        """
        first = (source_id or "").split("-", 1)[0]
        if first in ("task", "milestone", "month", "week") and "-" in (source_id or ""):
            return source_id.split("-", 1)[1]
        return source_id or ""

    def _source_row(self, db: Session, source: str, source_id: str):
        """按 source(+source_id) 取回源表 ORM 行（用于读原值 / 字段校验）。"""
        from db.models import (
            PmwbActiveOptimization,
            PmwbDevTicket,
            PmwbKeyWorkMemberTask,
            PmwbKeyWorkMilestone,
            PmwbMeetingAction,
            PmwbOperationIssue,
            PmwbResearchIssue,
            PmwbTodo,
        )

        rid = self._split_sid(source_id)
        # 2026-10-27：客诉措施 source_id = action_no（非数字主键，先于 int 转换特判）
        if source == "complaint_action":
            from db.models import PmwbComplaintAction

            return db.query(PmwbComplaintAction).filter(
                PmwbComplaintAction.action_no == rid
            ).first()
        try:
            rid_i = int(rid)
        except (TypeError, ValueError):
            return None

        if source == "todo":
            return db.query(PmwbTodo).filter(PmwbTodo.id == rid_i).first()
        if source == "operation_issue":
            return db.query(PmwbOperationIssue).filter(PmwbOperationIssue.id == rid_i).first()
        if source == "research_issue":
            return db.query(PmwbResearchIssue).filter(PmwbResearchIssue.id == rid_i).first()
        if source == "dev_ticket":
            return db.query(PmwbDevTicket).filter(PmwbDevTicket.id == rid_i).first()
        if source == "meeting_action":
            return db.query(PmwbMeetingAction).filter(PmwbMeetingAction.id == rid_i).first()
        if source == "active_optimization":
            return db.query(PmwbActiveOptimization).filter(PmwbActiveOptimization.id == rid_i).first()
        if source == "key_work":
            prefix = (source_id or "").split("-", 1)[0]
            if prefix == "task":
                return db.query(PmwbKeyWorkMemberTask).filter(PmwbKeyWorkMemberTask.id == rid_i).first()
            if prefix == "milestone":
                return db.query(PmwbKeyWorkMilestone).filter(PmwbKeyWorkMilestone.id == rid_i).first()
        return None

    def _validate_required(self, db: Session, source: str, source_id: str, domain: str, target: str) -> None:
        """进入目标态前的字段级校验（如处理中/已完成需先有责任人）。"""
        fields = status_registry.required_fields(domain, target)
        if not fields:
            return
        row = self._source_row(db, source, source_id)
        if row is None:
            return
        missing = []
        for f in fields:
            v = getattr(row, f, None)
            if v is None or (isinstance(v, str) and not v.strip()):
                missing.append(f)
        if missing:
            tgt = status_registry.get_status(domain, target)
            tgt_label = tgt.label if tgt else target
            names = "、".join(self._FIELD_LABELS.get(f, f) for f in missing)
            raise ValidationException(f"置为「{tgt_label}」前需先在源工单填写：{names}")

    def _apply_status(
        self, db: Session, domain: str, raw_id: str, target: str, payload: TaskStatusUpdateRequest
    ) -> None:
        """分派到各源模块的 update（保留各自副作用：进度/日期/变更日志/完成时间等）。"""
        if domain == "todo":
            from services.todo import todo_service

            todo_service.update_status(db, int(raw_id), target)
            return
        if domain == "operation":
            from services.operation import operation_issue_service

            operation_issue_service.update_status(db, int(raw_id), target, payload.resolve_date)
            return
        if domain == "research":
            from services.research import research_issue_service

            research_issue_service.update_status(db, int(raw_id), target, payload.resolve_date)
            return
        if domain == "ticket":
            from services.dev_ticket import dev_ticket_service

            dev_ticket_service.update_status(
                db, int(raw_id), target, payload.operator or "", payload.note or ""
            )
            return
        if domain == "active_optimization":
            from services.active_optimization import active_optimization_service

            active_optimization_service.update(db, int(raw_id), {"status": target})
            return
        if domain == "complaint_action":
            from services import complaint as complaint_service

            try:
                complaint_service.update_status(
                    db, raw_id, target, {"note": payload.note or ""}
                )
            except ValueError as e:
                raise ValidationException(str(e))
            return
        if domain == "meeting_action":
            from services.meeting import meeting_service

            row = self._source_row(db, "meeting_action", raw_id)
            if row is None:
                raise ValidationException("会议行动项不存在")
            meeting_service.update_action_status(db, row.meeting_id, int(raw_id), target)
            return
        if domain == "keywork_task":
            self._simple_set(db, "pmwb_key_work_member_task", raw_id, target)
            return
        if domain == "keywork_ms":
            self._simple_set(db, "pmwb_key_work_milestone", raw_id, target)
            return
        if domain == "keywork_plan":
            # 月/周计划（当前任务中心未聚合，保留能力以防后续扩展）
            from db.models import PmwbKeyWorkMonthlyPlan, PmwbKeyWorkWeeklyPlan

            model = PmwbKeyWorkWeeklyPlan
            row = db.query(model).filter(model.id == int(raw_id)).first()
            if row is None:
                model = PmwbKeyWorkMonthlyPlan
                row = db.query(model).filter(model.id == int(raw_id)).first()
            if row is None:
                raise ValidationException("重点工作计划不存在")
            row.status = target
            db.commit()
            return
        if domain == "keywork":
            from db.models import PmwbKeyWork

            row = db.query(PmwbKeyWork).filter(PmwbKeyWork.id == int(raw_id)).first()
            if row is None:
                raise ValidationException("重点工作不存在")
            row.status = target
            db.commit()
            return
        raise ValidationException(f"该来源暂不支持就地改状态：{domain}")

    def _simple_set(self, db: Session, table: str, raw_id: str, target: str) -> None:
        """重点工作子表（成员待办/里程碑）就地改状态：按 id 单查后写回。

        与 routers/keywork.py 内的写入语义保持一致（仅动 status 字段）。
        """
        from db.models import PmwbKeyWorkMemberTask, PmwbKeyWorkMilestone

        model = PmwbKeyWorkMemberTask if table.endswith("member_task") else PmwbKeyWorkMilestone
        row = db.query(model).filter(model.id == int(raw_id)).first()
        if row is None:
            raise ValidationException("重点工作子项不存在")
        row.status = target
        db.commit()

    def update_task_status(
        self, db: Session, source: str, source_id: str, obj_in: TaskStatusUpdateRequest
    ) -> TaskItem:
        """任务中心就地改状态：校验 → 分派 → 回读统一 DTO。"""
        if source not in TASK_SOURCES:
            raise ValidationException(f"未知任务来源：{source}")
        domain = status_registry.resolve_domain(source, source_id)
        if not status_registry.is_writable(domain):
            raise ValidationException("该任务为派生/只读数据，不支持就地修改状态")

        target = (obj_in.status or "").strip()
        target_def = status_registry.get_status(domain, target)
        if target_def is None:
            raise ValidationException(f"非法状态值：{obj_in.status}（域 {domain}）")

        row = self._source_row(db, source, source_id)
        if row is None:
            raise ValidationException("任务不存在或已被删除")
        current = getattr(row, "status", "") or ""

        if current != target:
            cur_def = status_registry.get_status(domain, current)
            cur_label = cur_def.label if cur_def else (current or "—")
            allowed = status_registry.allowed_next(domain, current)
            if status_registry.is_terminal(domain, current) and not allowed:
                raise ValidationException(f"当前状态「{cur_label}」为终态，不可直接变更")
            if allowed and target not in allowed:
                labels = status_registry.labels_for(domain)
                names = "、".join(labels.get(a, a) for a in allowed)
                raise ValidationException(
                    f"不允许从「{cur_label}」直接流转到「{target_def.label}」；可选：{names}"
                )
            self._validate_required(db, source, source_id, domain, target)
            self._apply_status(db, domain, self._split_sid(source_id), target, obj_in)

        item = self.get_detail(db, f"{source}:{source_id}")
        if item is None:
            raise ValidationException("状态已更新，但该任务已不在任务中心当前采集口径内")
        return item

    def batch_update_status(self, db: Session, obj_in: TaskStatusBatchRequest) -> Dict[str, Any]:
        """批量改状态：逐条执行，单项失败不阻断其余（对齐批量操作范式）。"""
        items = obj_in.items or []
        updated = 0
        errors: List[Dict[str, Any]] = []
        for it in items:
            try:
                self.update_task_status(
                    db,
                    it.source,
                    it.source_id,
                    TaskStatusUpdateRequest(
                        status=it.status, note=it.note, operator=it.operator
                    ),
                )
                updated += 1
            except Exception as exc:  # noqa: BLE001
                reason = getattr(exc, "message", None) or str(exc)
                errors.append({"source": it.source, "source_id": it.source_id, "reason": reason})
        return {"requested": len(items), "updated": updated, "errors": errors}

    # ------------------------------------------------------------------
    # 邮件通知 / 催办
    # ------------------------------------------------------------------

    def resolve_contacts(self, names: List[str]) -> Dict[str, Optional[str]]:
        """按姓名解析收件人邮箱：优先人员中台(8001)，邮件中心通讯录兜底。

        之前只查邮件中心旧通讯录，导致邮箱与人员中台不一致（如旧域名邮箱）。
        现改为以人员中台为唯一权威来源，邮件中心仅作查不到时的兜底。
        """
        result = master_service_client.resolve_staff_emails(names)
        missing = [n for n, e in result.items() if not e]
        if missing:
            fallback = self.email_client.resolve_contact_emails(missing)
            for n in missing:
                if fallback.get(n):
                    result[n] = fallback[n]
        return result

    def _resolve_recipients_for_send(self, raw: Optional[str]) -> tuple[list[str], list[str]]:
        """把收件人串中的姓名解析为邮箱（已是邮箱的保持不变）。

        返回 (resolved_emails, unresolved_names)。与 mail-dispatch/send 的
        _resolve_recipients 对齐，保证任务中心催办也能接受姓名输入。
        """
        if not raw:
            return [], []
        parts = [p.strip() for p in re.split(r"[,;，；\s]+", raw) if p.strip()]
        emails: list[str] = []
        names: list[str] = []
        for p in parts:
            if "@" in p:
                emails.append(p)
            else:
                names.append(p)
        unresolved: list[str] = []
        if names:
            resolved = self.resolve_contacts(names)
            for n in names:
                e = resolved.get(n)
                if e and "@" in e:
                    emails.append(e)
                else:
                    emails.append(n)
                    unresolved.append(n)
        return emails, unresolved

    def build_email_body(self, db: Session, tasks: List[TaskRef], send_type: str) -> str:
        """按工单标题/内容/责任人/完成时间结构化拼装邮件正文（单一模板来源）。

        收件人看到的每一条工单均包含：标题、来源、责任人、完成时间、当前状态、
        工单内容（源模块关键字段摘要），确保「收到邮件即清楚是什么事」。
        """
        # 不同任务来源 detail 中承载「任务描述」的字段名不一，按优先级取其一
        intro = (
            "各位：\n\n以下任务已到跟进节点，麻烦尽快处理并反馈进展，辛苦了！\n"
            if send_type == "urge"
            else "各位：\n\n同步以下任务的当前情况，请知悉。\n"
        )
        blocks: List[str] = []
        for idx, ref in enumerate(tasks, 1):
            item = self.get_detail(db, f"{ref.source}:{ref.source_id}")
            if item is None:
                blocks.append(
                    f"{idx}. [{SOURCE_LABELS.get(ref.source, ref.source)}] （任务已不存在: {ref.source_id}）"
                )
                continue
            due = f"完成时间：{item.due_date}" if item.due_date else "完成时间：未设定"
            overdue = "【已超期】" if item.is_overdue else ("【即将到期】" if item.is_due_soon else "")
            desc = next((item.detail.get(k) for k in DESC_KEYS if item.detail.get(k)), None)
            content = str(desc).strip() if desc else "（无补充说明）"
            blocks.append(
                f"{idx}. {item.title}\n"
                f"   · 来源：{item.source_label}\n"
                f"   · 责任人：{item.owner or '未指定'}\n"
                f"   · {due}{(' ' + overdue) if overdue else ''}\n"
                f"   · 当前状态：{item.status_label}\n"
                f"   · 工单内容：{content}"
            )
        return intro + "—— 待办事项明细 ——\n" + "\n".join(blocks) + "\n\n—— 产品经理工作台（PMWB）"

    def _build_structured_tasks(
        self, db: Session, task_refs: List[TaskRef]
    ) -> List[Dict[str, Any]]:
        """按 TaskRef 列表聚合出结构化任务数组（每条含详情、状态、超期标记）。

        2026-09-07 改造：取代前端 buildTaskListHtml 的扁平 HTML 列表，
        邮件正文的每条任务都能拿到标题/背景/工单描述/截止日期/责任人/状态。
        """
        out: List[Dict[str, Any]] = []
        for idx, ref in enumerate(task_refs, 1):
            item = self.get_detail(db, f"{ref.source}:{ref.source_id}")
            if item is None:
                continue
            desc = next((item.detail.get(k) for k in DESC_KEYS if item.detail.get(k)), "")
            out.append(
                {
                    "index": idx,
                    "title": item.title or "",
                    "source_label": item.source_label,
                    "source": item.source,
                    "source_id": item.source_id,
                    "owner": (item.owner or "未分配").replace(",", "、"),
                    "due_date": item.due_date.isoformat() if item.due_date else "",
                    "created_at": item.created_at.isoformat() if item.created_at else "",
                    "status_label": item.status_label,
                    "priority": item.priority or "",
                    "description": str(desc).strip(),
                    "is_overdue": bool(item.is_overdue),
                    "is_due_soon": bool(item.is_due_soon),
                    "source_url": item.source_url,
                }
            )
        return out

    def _aggregate_owners(self, tasks: List[Dict[str, Any]]) -> str:
        """聚合去重后的负责人姓名（"X、Y"），用于称呼生成。

        多人称呼由 render_greeting 自动判定（1 人/2 人用名字，3+ 降级"各位同事，"）。
        本人（SELF_NAME）与历史遗留的"我"一并跳过——个人待办默认归属本人，
        不参与收件人预填与称呼聚合。
        """
        self_name = getattr(settings, "SELF_NAME", "") or ""
        skip = {"我", "未分配", self_name}
        names: List[str] = []
        seen: set[str] = set()
        for t in tasks or []:
            raw_owner = (t.get("owner") or "").strip()
            if not raw_owner or raw_owner in skip:
                continue
            for sub in re.split(r"[,;，；、\s]+", raw_owner):
                sub = sub.strip()
                if sub and sub not in seen:
                    seen.add(sub)
                    names.append(sub)
        return "、".join(names)

    def send_notification(self, db: Session, obj_in: TaskSendRequest) -> Dict[str, Any]:
        """发送任务通知/催办邮件，落 email_records（source=task-center）。

        dry_run=True 时仅返回模板渲染正文（用于前端预览，所见即所得）。
        scene 模式（task_center_notify/urge）：正文由 PMWB 装配器渲染
        （utils.mail_content.render_task_center_section），
        模板变量优先取前端 template_data.tasks（结构化数组），
        缺失时后端按 TaskRef 实时聚合（_build_structured_tasks）。
        """
        if not obj_in.tasks:
            raise ValidationException("请至少选择一个任务")

        scene = "task_center_urge" if obj_in.send_type == "urge" else "task_center_notify"
        tdata = obj_in.template_data or {}

        # 模板变量：结构化任务列表（task_center 装配器消费）+ sendType + recipient_name；
        # body 仅作 fallback（3210 模板不可用时使用）。
        tdata_tasks = tdata.get("tasks") if isinstance(tdata.get("tasks"), list) else None
        if not tdata_tasks:
            tdata_tasks = self._build_structured_tasks(db, obj_in.tasks)

        recipient_name = tdata.get("recipient_name") or self._aggregate_owners(tdata_tasks)

        variables: Dict[str, Any] = {
            "tasks": tdata_tasks,
            "sendType": tdata.get("sendType") or obj_in.send_type,
            "recipient_name": recipient_name,
            "body": obj_in.body or tdata.get("body") or "",
        }

        # 预览：仅渲染模板，不校验收件人、不发送、不落库
        if obj_in.dry_run:
            rendered = _render_mail(
                scene=scene,
                variables=variables,
                fields={"tasks": tdata_tasks} if tdata_tasks else None,
                subject=obj_in.subject,
                recipient_name=recipient_name,
            )
            return {"success": True, "preview": True, "body": rendered["rendered_body"], "subject": rendered["subject"]}

        # 收件人支持「姓名/邮箱」混合输入：先解析姓名→邮箱，再校验格式
        resolved_to, unresolved_to = self._resolve_recipients_for_send(obj_in.to or "")
        resolved_cc, unresolved_cc = self._resolve_recipients_for_send(obj_in.cc or "")

        bad: List[str] = []
        for addr in resolved_to:
            _, invalid = split_and_validate_emails(addr)
            bad.extend(invalid)
        for addr in resolved_cc:
            _, invalid = split_and_validate_emails(addr)
            bad.extend(invalid)
        if bad:
            raise ValidationException(
                "收件人邮箱格式不正确：" + "、".join(bad)
                + "。请填写真实邮箱（可在统一邮件中心通讯录按姓名查询）。"
            )

        # 取首条任务标题作为记录名
        first_title = ""
        for ref in obj_in.tasks:
            item = self.get_detail(db, f"{ref.source}:{ref.source_id}")
            if item and not first_title:
                first_title = item.title
                break

        email_type = "pmwb_task_urge" if obj_in.send_type == "urge" else "pmwb_task_notify"

        # 附件：引用型（业务附件带出）统一解析 + base64 条目透传（唯一实现 mail_attachment_refs）
        from services.mail_attachment_refs import merge_attachments

        mail_atts = merge_attachments(db, obj_in.attachments)
        result = dispatch_email(
            db=db,
            to=resolved_to,
            cc=resolved_cc or None,
            subject=obj_in.subject,
            scene=scene,
            variables=variables,
            fields={"tasks": tdata_tasks} if tdata_tasks else None,
            raw_content=obj_in.body,
            recipient_name=recipient_name,
            email_type=email_type,
            req_id=";".join(f"{t.source}:{t.source_id}" for t in obj_in.tasks)[:64],
            req_name=(first_title or "任务中心邮件")[:255],
            ref_type=obj_in.ref_type or "task_center",
            ref_id=obj_in.ref_id or ";".join(f"{t.source}:{t.source_id}" for t in obj_in.tasks)[:64],
            raise_on_error=False,
            confirm_send=obj_in.confirm_send,
            attachments=mail_atts,
        )
        main_record_id = result.get("record_id")
        record_ids = [main_record_id] if main_record_id else []

        # 逐任务落库：一封邮件涵盖多个任务时，为每个任务各记一条 email_records
        # （ref_id=单任务 source:id），使单任务详情页的督办历史（EmailSuperviseLog）可查到本次催办。
        # 仅在真实发信（confirm_send=True）时复制，避免污染 dry_run 验证记录。
        if obj_in.confirm_send and main_record_id and result.get("success"):
            main = db.query(EmailRecord).filter(EmailRecord.id == main_record_id).first()
            if main:
                recs = []
                for ref in obj_in.tasks:
                    rec = EmailRecord(
                        req_id=main.req_id,
                        req_name=main.req_name,
                        email_type=main.email_type,
                        recipient=main.recipient,
                        recipient_name=main.recipient_name,
                        subject=main.subject,
                        content=main.content,
                        send_status=main.send_status,
                        error_msg=main.error_msg,
                        source=main.source,
                        sender=main.sender,
                        ref_type="task_center",
                        ref_id=f"{ref.source}:{ref.source_id}",
                    )
                    db.add(rec)
                    recs.append(rec)
                db.commit()
                for rec in recs:
                    record_ids.append(rec.id)

        return {
            "success": result.get("success", False),
            "record_ids": [i for i in record_ids if i],
            "message": result.get("message", ""),
        }


task_center_service = TaskCenterService()
