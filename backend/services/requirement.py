import logging
from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.models import (
    PmwbRequirementEvaluation,
    PmwbRequirementExt,
    PmwbRequirementLink,
    PmwbUserStory,
    PmwbDevTicket,
    SentEmail,
)
from db.models import now_cn
from schemas.common import PaginationParams, PaginationResponse
from services.requirement_dev_overdue import dev_days_map
from utils.dateflags import relative_status

logger = logging.getLogger(__name__)


class RequirementService:
    """需求管理 Service，聚合 sent_emails 和 pmwb_requirement_ext。"""

    # 需求默认状态：未建 ext 记录 / ext.status 为空时，展示与统计一律按此状态归口。
    # 前端 RequirementView 用 `row.ext?.status || 'proposed'` 渲染，后端过滤/统计
    # 必须与之保持同一口径，否则出现「列表显示 N 条、按状态检索只有 M 条」的漂移。
    DEFAULT_STATUS = "proposed"

    def _effective_status_map(self, db: Session) -> Dict[str, str]:
        """计算每个 sent_emails 需求的有效状态（与前端 `ext?.status || 'proposed'` 渲染口径完全一致）。

        需求宇宙 = sent_emails 去重后的 req_id（列表/统计/过滤的唯一定义域）。
        ext.status 非空 → 用之；为空/None/无 ext 记录 → 兜底为 DEFAULT_STATUS('proposed')。
        不在 sent_emails 中的孤儿 ext 记录（测试/脏数据）一律排除，不污染任何统计。
        """
        sent_req_ids = {
            row[0] for row in db.query(SentEmail.req_id).distinct().all() if row[0]
        }
        ext_rows = db.query(
            PmwbRequirementExt.req_id, PmwbRequirementExt.status
        ).all()
        eff: Dict[str, str] = {}
        for rid, st in ext_rows:
            if rid in sent_req_ids:
                eff[rid] = st if st else self.DEFAULT_STATUS
        return {rid: eff.get(rid, self.DEFAULT_STATUS) for rid in sent_req_ids}

    def _resolve_status_req_ids(self, db: Session, status: str) -> List[str]:
        """按状态解析命中的 req_id 列表（仅限 sent_emails 需求宇宙，与前端展示口径一致）。"""
        eff = self._effective_status_map(db)
        return [rid for rid, st in eff.items() if st == status]

    def _get_or_create_ext(self, db: Session, req_id: str) -> PmwbRequirementExt:
        ext = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id == req_id).first()
        if not ext:
            ext = PmwbRequirementExt(req_id=req_id)
            db.add(ext)
            db.commit()
            db.refresh(ext)
        return ext

    def _merge_ext(self, item: SentEmail, ext: Optional[PmwbRequirementExt] = None, eval_count: int = 0) -> Dict[str, Any]:
        data = {
            "req_id": item.req_id,
            "req_name": item.req_name,
            "proposer": item.proposer,
            "propose_time": item.propose_time,
            "background": item.background,
            "description": item.description,
            "clarification": item.clarification,
            "system_name": item.system_name,
            "sa_name": item.sa_name,
            "send_datetime": item.send_datetime,
            "workload": float(item.workload) if item.workload is not None else None,
            "is_involved": item.is_involved,
            "dev_ticket_no": item.dev_ticket_no,
            "involve_dev": item.involve_dev,
            "origin": item.origin or "plugin",  # plugin=插件抓取 / manual=工作台手工新建
            "created_at": item.created_at,
            "eval_count": eval_count,  # 团队评估记录数
            "ext": None,
        }
        if ext:
            # ext 中可编辑字段覆盖 sent_emails 只读字段
            for field in ("req_name", "background", "description", "clarification", "system_name", "sa_name"):
                val = getattr(ext, field)
                if val is not None:
                    data[field] = val
            data["ext"] = {
                "id": ext.id,
                "req_id": ext.req_id,
                "status": ext.status,
                "tags": ext.tags,
                "personal_note": ext.personal_note,
                "priority": ext.priority,
                "category": ext.category,
                "owner_note": ext.owner_note,
                "version_required_date": ext.version_required_date,
                "delivered_date": ext.delivered_date,
                "domain_code": ext.domain_code,
                "manual_archived": ext.manual_archived,
                "manual_obsidian_path": ext.manual_obsidian_path,
                "req_name": ext.req_name,
                "background": ext.background,
                "description": ext.description,
                "clarification": ext.clarification,
                "system_name": ext.system_name,
                "sa_name": ext.sa_name,
                "created_at": ext.created_at,
                "updated_at": ext.updated_at,
                "overdue_risk": bool(ext.overdue_risk),
                "overdue_risk_at": ext.overdue_risk_at,
                "overdue_risk_note": ext.overdue_risk_note,
            }
        return data

    # ---- 版本要求 / 开发工单进度跟踪 ----
    def _ticket_flag(self, ticket: "PmwbDevTicket", version_required_date, today) -> str:
        """单张工单相对「版本要求」的预警标记。"""
        done = ticket.status in ("live", "archived")
        if done:
            if version_required_date and ticket.go_live_date and ticket.go_live_date > version_required_date:
                return "late"   # 已上线但晚于要求
            return "on_time"
        # 未完成：相对版本要求截止日，复用共享日期工具（overdue/warning/on_track）
        return relative_status(version_required_date, today, warning_days=7)

    def _aggregate_tracking(self, tickets, version_required_date, today) -> str:
        """聚合需求级跟踪状态：none/none(无工单)/on_time/进行中/预警/超期。"""
        if not tickets:
            return "none"
        flags = [self._ticket_flag(t, version_required_date, today) for t in tickets]
        if "overdue" in flags or "late" in flags:
            return "overdue"
        if "warning" in flags:
            return "warning"
        if all(f == "on_time" for f in flags):
            return "on_time"
        return "on_track"

    def list_with_filters(
        self,
        db: Session,
        keyword: Optional[str] = None,
        req_id: Optional[str] = None,
        dev_ticket_no: Optional[str] = None,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        category: Optional[str] = None,
        system_name: Optional[str] = None,
        is_involved: Optional[int] = None,
        dev_days_gt: Optional[int] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginationResponse[Dict[str, Any]]:
        # 基础查询：从 sent_emails 中按需求数号去重（同一需求只取最新一条）
        base_query = db.query(
            SentEmail.req_id,
            func.max(SentEmail.id).label('max_id'),
            func.max(SentEmail.created_at).label('max_created_at'),
        ).group_by(SentEmail.req_id)

        # 关键字过滤：匹配 req_id / req_name / proposer
        if keyword:
            matched_req_ids = (
                db.query(SentEmail.req_id)
                .filter(
                    (SentEmail.req_id.ilike(f"%{keyword}%"))
                    | (SentEmail.req_name.ilike(f"%{keyword}%"))
                    | (SentEmail.proposer.ilike(f"%{keyword}%"))
                )
                .distinct()
                .all()
            )
            matched_req_ids = [row[0] for row in matched_req_ids]
            base_query = base_query.filter(SentEmail.req_id.in_(matched_req_ids))

        # 需求文号过滤：独立于 keyword，模糊匹配 SentEmail.req_id（按最新一条去重后 AND 过滤）
        if req_id:
            req_id_matched = (
                db.query(SentEmail.req_id)
                .filter(SentEmail.req_id.ilike(f"%{req_id}%"))
                .distinct()
                .all()
            )
            req_id_matched = [row[0] for row in req_id_matched]
            base_query = base_query.filter(SentEmail.req_id.in_(req_id_matched))

        # 开发单号过滤：从 SentEmail.dev_ticket_no 模糊匹配（与 2026-09-08 dev_ticket_no 统一从 SentEmail 回填口径一致）
        if dev_ticket_no:
            ticket_matched = (
                db.query(SentEmail.req_id)
                .filter(
                    SentEmail.dev_ticket_no.isnot(None),
                    SentEmail.dev_ticket_no != "",
                    SentEmail.dev_ticket_no.ilike(f"%{dev_ticket_no}%"),
                )
                .distinct()
                .all()
            )
            ticket_matched = [row[0] for row in ticket_matched]
            base_query = base_query.filter(SentEmail.req_id.in_(ticket_matched))

        # 状态/优先级过滤：口径与前端展示保持一致（无 ext 记录按默认状态归口）
        if status or priority:
            if status:
                status_ids = set(self._resolve_status_req_ids(db, status))
            else:
                status_ids = None
            if priority:
                priority_ids = {
                    row[0]
                    for row in db.query(PmwbRequirementExt.req_id)
                    .filter(PmwbRequirementExt.priority == priority)
                    .all()
                }
            else:
                priority_ids = None

            if status_ids is not None and priority_ids is not None:
                matched_req_ids = list(status_ids & priority_ids)
            else:
                matched_req_ids = list(status_ids if status_ids is not None else priority_ids)

            if not matched_req_ids:
                # 无匹配时直接返回空分页，避免无意义的子查询
                return {
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                    "pages": 0,
                    "items": [],
                }
            base_query = base_query.filter(SentEmail.req_id.in_(matched_req_ids))

        # 需求分类过滤：精确匹配 ext.category（唯一真相源 pmwb_requirement_category.name）
        if category:
            cat_ids = {
                row[0]
                for row in db.query(PmwbRequirementExt.req_id)
                .filter(PmwbRequirementExt.category == category)
                .all()
            }
            if not cat_ids:
                return {
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                    "pages": 0,
                    "items": [],
                }
            base_query = base_query.filter(SentEmail.req_id.in_(cat_ids))

        # 开发天数过滤：口径唯一源 requirement_dev_overdue.dev_days_map
        # （开发中 + 未上线 + 有启动开发日期，自然日差严格大于 N，与 dev 超期专题同源）。
        # 与「跟踪状态=开发中」组合为 AND 交集（多段 in_ 自动 AND）；day_map 同时用于
        # 当页「开发天数」列展示，保证筛选与展示不出现两份口径。
        day_map: Dict[str, int] = dev_days_map(db)
        if dev_days_gt is not None:
            day_ids = {rid for rid, days in day_map.items() if days > dev_days_gt}
            if not day_ids:
                # 无匹配时直接返回空分页，避免无意义的子查询
                return {
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                    "pages": 0,
                    "items": [],
                }
            base_query = base_query.filter(SentEmail.req_id.in_(day_ids))

        # 子查询获取每个需求的最新记录 ID
        subq = base_query.subquery()

        # 获取去重后的总需求条数
        total_query = db.query(func.count()).select_from(subq)
        total = total_query.scalar() or 0

        # 分页取最新记录 ID（按创建时间倒序）
        paginated = (
            db.query(subq.c.req_id, subq.c.max_id)
            .order_by(subq.c.max_created_at.desc(), subq.c.max_id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        max_ids = [row.max_id for row in paginated]

        # 用这些 ID 查出完整的 SentEmail 记录
        items_query = db.query(SentEmail).filter(SentEmail.id.in_(max_ids))
        if system_name:
            items_query = items_query.filter(SentEmail.system_name == system_name)
        if is_involved is not None:
            items_query = items_query.filter(SentEmail.is_involved == is_involved)
        # 按 max_id 降序保持顺序
        id_order = {mid: idx for idx, mid in enumerate(max_ids)}
        items = sorted(items_query.all(), key=lambda x: id_order.get(x.id, 0))

        # 加载当前页需求的扩展信息
        req_ids = {item.req_id for item in items}
        ext_rows = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id.in_(req_ids)).all()
        ext_map = {row.req_id: row for row in ext_rows}

        # 统计每个需求的团队评估数量（以可编辑评估表为准，无记录时回退到邮件数）
        req_ids = {item.req_id for item in items}
        sent_counts = (
            db.query(SentEmail.req_id, func.count(SentEmail.id))
            .filter(SentEmail.req_id.in_(req_ids))
            .group_by(SentEmail.req_id)
            .all()
        )
        sent_count_map = {row[0]: row[1] for row in sent_counts}
        eval_row_counts = (
            db.query(PmwbRequirementEvaluation.req_id, func.count(PmwbRequirementEvaluation.id))
            .filter(PmwbRequirementEvaluation.req_id.in_(req_ids))
            .group_by(PmwbRequirementEvaluation.req_id)
            .all()
        )
        eval_row_map = {row[0]: row[1] for row in eval_row_counts}
        eval_count_map = {}
        for rid in req_ids:
            eval_count_map[rid] = eval_row_map.get(rid, 0) or sent_count_map.get(rid, 0)

        # 按需求聚合团队评估：涉及系统集合、复核工作量汇总
        eval_agg = (
            db.query(
                PmwbRequirementEvaluation.req_id,
                func.group_concat(PmwbRequirementEvaluation.system_name.distinct()).label("systems"),
                func.sum(PmwbRequirementEvaluation.review_workload).label("review_total"),
            )
            .filter(PmwbRequirementEvaluation.req_id.in_(req_ids))
            .group_by(PmwbRequirementEvaluation.req_id)
            .all()
        )
        eval_agg_map = {}
        for row in eval_agg:
            systems = [s for s in (row.systems or "").split(",") if s.strip()]
            eval_agg_map[row.req_id] = {
                "systems": systems,
                "review_total": float(row.review_total) if row.review_total is not None else None,
            }

        # 批量查询关联开发工单，用于计算「跟踪状态」
        dev_tickets_all = (
            db.query(PmwbDevTicket).filter(PmwbDevTicket.req_id.in_(req_ids)).all()
            if req_ids else []
        )
        dev_by_req: Dict[str, List] = {}
        for t in dev_tickets_all:
            dev_by_req.setdefault(t.req_id, []).append(t)
        today = date.today()

        merged = []
        for item in items:
            ext = ext_map.get(item.req_id)
            vr = ext.version_required_date if ext else None
            tickets = dev_by_req.get(item.req_id, [])
            d = self._merge_ext(item, ext, eval_count_map.get(item.req_id, 0))
            agg = eval_agg_map.get(item.req_id, {})
            systems = agg.get("systems") or ([d.get("system_name")] if d.get("system_name") else [])
            d["eval_systems"] = ",".join(systems) if systems else "—"
            d["eval_workload"] = agg.get("review_total") if agg.get("review_total") is not None else d.get("workload")
            d["tracking_status"] = self._aggregate_tracking(tickets, vr, today)
            d["dev_days"] = day_map.get(item.req_id)
            merged.append(d)
        return PaginationResponse.create(
            total=total,
            page=page,
            page_size=page_size,
            items=merged,
        )

    def get(self, db: Session, req_id: str) -> Optional[Dict[str, Any]]:
        # 与 list_with_filters 保持一致：取该需求最新一条 sent_email 作为代表
        item = (
            db.query(SentEmail)
            .filter(SentEmail.req_id == req_id)
            .order_by(SentEmail.id.desc())
            .first()
        )
        if not item:
            return None
        ext = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id == req_id).first()
        eval_count = db.query(SentEmail).filter(SentEmail.req_id == req_id).count()
        data = self._merge_ext(item, ext, eval_count)
        # 关联开发工单进度（按版本要求日期判定预警）
        tickets = db.query(PmwbDevTicket).filter(PmwbDevTicket.req_id == req_id).all()
        vr = ext.version_required_date if ext else None
        today = date.today()
        linked = []
        for t in tickets:
            linked.append({
                "id": t.id,
                "ticket_no": t.ticket_no,
                "system_name": t.system_name,
                "status": t.status,
                "progress": t.progress,
                "dev_completed_date": t.dev_completed_date,
                "test_completed_date": t.test_completed_date,
                "go_live_date": t.go_live_date,
                "flag": self._ticket_flag(t, vr, today),
            })
        data["linked_tickets"] = linked
        data["tracking_status"] = self._aggregate_tracking(tickets, vr, today)
        data["linked_requirement"] = self.get_link(db, req_id)
        return data

    # ---------------- 需求工单 1:1 单向关联 ----------------
    def _req_universe(self, db: Session) -> set:
        """需求宇宙：sent_emails 去重 req_id（与列表/统计唯一口径一致）。"""
        return {row[0] for row in db.query(SentEmail.req_id).distinct().all() if row[0]}

    def get_link(self, db: Session, req_id: str) -> Optional[Dict[str, Any]]:
        """返回该工单作为主工单的关联信息；无关联/目标已不存在时返回 None。"""
        row = (
            db.query(PmwbRequirementLink)
            .filter(PmwbRequirementLink.req_id == req_id)
            .first()
        )
        if not row:
            return None
        target = (
            db.query(SentEmail)
            .filter(SentEmail.req_id == row.linked_req_id)
            .order_by(SentEmail.id.desc())
            .first()
        )
        if not target:
            return None
        ext = (
            db.query(PmwbRequirementExt)
            .filter(PmwbRequirementExt.req_id == row.linked_req_id)
            .first()
        )
        return {
            "req_id": row.req_id,
            "linked_req_id": row.linked_req_id,
            "linked_req_name": target.req_name,
            # 与列表口径一致：ext 缺失/状态为空一律按 proposed 展示
            "linked_status": (ext.status if ext and ext.status else self.DEFAULT_STATUS),
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    def set_link(
        self,
        db: Session,
        req_id: str,
        linked_req_id: Optional[str],
        created_by: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """设置/替换/解除 1:1 单向关联。linked_req_id 为空即解除。"""
        from fastapi import HTTPException

        target = (linked_req_id or "").strip()
        existing = (
            db.query(PmwbRequirementLink)
            .filter(PmwbRequirementLink.req_id == req_id)
            .first()
        )
        if not target:
            if existing:
                db.delete(existing)
                db.commit()
            return None

        if target == req_id:
            raise HTTPException(status_code=400, detail="不能关联工单自身")
        universe = self._req_universe(db)
        if req_id not in universe:
            raise HTTPException(status_code=404, detail=f"主工单不存在：{req_id}")
        if target not in universe:
            raise HTTPException(status_code=400, detail=f"关联工单不存在：{target}")
        reverse = (
            db.query(PmwbRequirementLink)
            .filter(
                PmwbRequirementLink.req_id == target,
                PmwbRequirementLink.linked_req_id == req_id,
            )
            .first()
        )
        if reverse:
            raise HTTPException(status_code=400, detail="目标工单已反向关联本工单，禁止成环")
        occupied = (
            db.query(PmwbRequirementLink)
            .filter(
                PmwbRequirementLink.linked_req_id == target,
                PmwbRequirementLink.req_id != req_id,
            )
            .first()
        )
        if occupied:
            raise HTTPException(status_code=400, detail="该工单已被其他工单关联（1:1）")

        if existing:
            if existing.linked_req_id == target:
                return self.get_link(db, req_id)
            existing.linked_req_id = target
            existing.created_by = created_by
            existing.updated_at = now_cn()
        else:
            db.add(
                PmwbRequirementLink(
                    req_id=req_id,
                    linked_req_id=target,
                    created_by=created_by,
                )
            )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail="关联冲突：同一工单只能关联一个对端")
        return self.get_link(db, req_id)

    def _mirror_status_to_linked(self, db: Session, req_id: str, new_status: str, old_status: str) -> None:
        """全状态镜像：主工单状态变更后，单向写到从工单。

        铁律：
        - 只走本方法直接写 ext.status，不经过 update_ext → 不触发 allowed_next 校验（老大确认的「全部状态镜像」），
          也不做链式/反向传播；
        - 与主工单共用同一事务，镜像失败不回滚主状态但会记日志；
        - 环节日志仍走唯一钩子 on_status_changed。
        """
        row = (
            db.query(PmwbRequirementLink)
            .filter(PmwbRequirementLink.req_id == req_id)
            .first()
        )
        if not row:
            return
        target_ext = (
            db.query(PmwbRequirementExt)
            .filter(PmwbRequirementExt.req_id == row.linked_req_id)
            .first()
        )
        if not target_ext:
            # 目标在需求宇宙但尚无 ext：随镜像一并创建，不提前 commit
            target_ext = PmwbRequirementExt(req_id=row.linked_req_id)
            db.add(target_ext)
        target_old = target_ext.status or self.DEFAULT_STATUS
        # 2026-11-29：作废是终态，镜像不得把已作废的从工单复活。
        # 从工单可被单独作废（无下游不反向传播）；主工单后续变更不能覆盖它。
        if target_old == "cancelled":
            return
        if target_old == new_status:
            return
        target_ext.status = new_status
        try:
            from services.requirement_stage import on_status_changed

            on_status_changed(db, row.linked_req_id, target_old, new_status)
        except Exception:  # noqa: BLE001 环节日志失败不影响状态镜像
            pass
        db.flush()

    def update_ext(self, db: Session, req_id: str, obj_in: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        # 与列表展示保持一致：更新最新一条 sent_email 记录
        item = (
            db.query(SentEmail)
            .filter(SentEmail.req_id == req_id)
            .order_by(SentEmail.id.desc())
            .first()
        )
        if not item:
            return None
        ext = self._get_or_create_ext(db, req_id)
        old_status = ext.status
        new_status = obj_in.get("status")
        if new_status is not None and new_status != old_status:
            from constants.status_registry import get_status
            cur_def = get_status("requirement", old_status)
            new_def = get_status("requirement", new_status)
            # 校验：来源态的 allowed_next 必须包含目标态
            if cur_def is not None and new_def is not None:
                if new_status not in (cur_def.allowed_next or ()):
                    from fastapi import HTTPException
                    raise HTTPException(
                        status_code=400,
                        detail=f"不允许从「{cur_def.label}」流转到「{new_def.label}」",
                    )
        for key, value in obj_in.items():
            if key == "dev_ticket_no":
                # 需求级开发单号保存在 sent_emails 源表
                item.dev_ticket_no = value or None
                continue
            if key == "proposer":
                # 提出人唯一真相源是 sent_emails.proposer（ext 无此列）。
                # 允许在需求编辑弹窗修正采集误判（如把「手机号码」标签当成人名）。
                item.proposer = (value or "").strip() or None
                continue
            if not hasattr(ext, key):
                continue
            if key in ("version_required_date", "delivered_date"):
                # 允许清空（NULL）；空串归一为 NULL
                setattr(ext, key, None if value in (None, "") else value)
            elif key == "category":
                # 需求分类：允许清空（NULL）；空串归一为 NULL，两端去空白
                setattr(ext, key, (value or "").strip() or None)
            elif value is not None:
                setattr(ext, key, value)
        # 环节时间日志：跟踪状态变更 → 记录「启动开发/生产部署」环节进入时间 + 自动开发事件
        try:
            from services.requirement_stage import on_status_changed

            on_status_changed(db, req_id, old_status, ext.status)
        except Exception:  # noqa: BLE001 日志记录失败不影响主流程
            pass
        # 全状态镜像：主工单状态真的变了才同步，单向一层，绕过 allowed_next。
        if new_status is not None and new_status != old_status and ext.status != old_status:
            try:
                self._mirror_status_to_linked(db, req_id, ext.status, old_status)
            except Exception:  # noqa: BLE001 镜像失败不阻断主工单状态保存
                logger.exception("需求状态镜像失败 req_id=%s status=%s", req_id, ext.status)
        db.commit()
        db.refresh(ext)
        result = self._merge_ext(item, ext)
        result["linked_requirement"] = self.get_link(db, req_id)
        return result

    def set_risk_flag(
        self, db: Session, req_ids: List[str], action: str, note: Optional[str] = None
    ) -> Dict[str, Any]:
        """超期风险标记批量打标/取消（独立端点，不动 RequirementExtUpdate 白名单）。

        - 单个打标 = 传一个 req_id，与批量共用同一实现（单一真相源）
        - ext 不存在时创建（status 走模型默认 'proposed'，勿传空串污染状态口径）
        - set：overdue_risk=1 + 打标时间；clear：overdue_risk=0、时间清空，**备注保留**便于追溯
        - 不校验跟踪状态：打标是人工意志，允许对任意需求打标（口径筛选是机器口径，二者解耦）
        - 仅对 sent_emails 需求宇宙内的 req_id 生效，宇宙外的进 skipped，避免制造孤儿 ext
        """
        if action not in ("set", "clear"):
            raise ValueError("action 仅支持 set/clear")
        seen: set = set()
        uniq: List[str] = []
        for rid in req_ids or []:
            rid = (rid or "").strip()
            if rid and rid not in seen:
                seen.add(rid)
                uniq.append(rid)
        updated, skipped = 0, []
        for rid in uniq:
            exists = db.query(SentEmail.id).filter(SentEmail.req_id == rid).first()
            if not exists:
                skipped.append(rid)
                continue
            ext = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id == rid).first()
            if not ext:
                ext = PmwbRequirementExt(req_id=rid)
                db.add(ext)
            if action == "set":
                ext.overdue_risk = 1
                ext.overdue_risk_at = now_cn()
                if note is not None and str(note).strip():
                    ext.overdue_risk_note = str(note).strip()[:256]
            else:
                ext.overdue_risk = 0
                ext.overdue_risk_at = None
            updated += 1
        db.commit()
        return {"updated": updated, "skipped": skipped}

    def delete_requirement(self, db: Session, req_id: str) -> Dict[str, Any]:
        """删除需求的工作台数据。

        - origin='plugin'（插件抓取的邮件源）：保持只读语义，仅删扩展/评估/用户故事，
          源行保留（既有行为不变）。
        - origin='manual'（工作台手工新建）：连同 sent_emails 源行一并真删，
          否则删除后该 req_id 会立刻从「需求宇宙」复活。
        """
        origins = {
            row[0] or "plugin"
            for row in db.query(SentEmail.origin).filter(SentEmail.req_id == req_id).all()
        }
        ext = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id == req_id).first()
        if ext:
            db.delete(ext)
        db.query(PmwbRequirementEvaluation).filter(PmwbRequirementEvaluation.req_id == req_id).delete()
        db.query(PmwbUserStory).filter(PmwbUserStory.req_id == req_id).delete()
        # 关联是旁挂关系，两端任一工单删除都清行，避免孤儿关联继续触发镜像
        db.query(PmwbRequirementLink).filter(
            (PmwbRequirementLink.req_id == req_id)
            | (PmwbRequirementLink.linked_req_id == req_id)
        ).delete(synchronize_session=False)
        # 纯手工记录 → 源行一并删除；只要含插件行就保留（只读源）
        removed_source = bool(origins) and origins <= {"manual"}
        if removed_source:
            db.query(SentEmail).filter(SentEmail.req_id == req_id).delete()
        db.commit()
        return {"deleted": True, "removed_source": removed_source}

    # ---- 手工新建需求（工作台录入，插件未抓到的需求）----

    MANUAL_ID_PREFIX = "手工需求"

    def _gen_manual_req_id(self, db: Session) -> str:
        """生成手工需求编号：`手工需求（2026）第（1012001）号`。

        规则与省公司「敏捷需求（2026）第（100800341）号」同风格，但前缀改为
        「手工需求」以便一眼辨认来源；后 6 位 = MMDD + 当日三位序号（001 起）。
        """
        today = date.today()
        base = f"{self.MANUAL_ID_PREFIX}（{today.year}）第（{today.strftime('%m%d')}"
        rows = db.query(SentEmail.req_id).filter(SentEmail.req_id.like(f"{base}%")).all()
        max_seq = 0
        for (rid,) in rows:
            inner = (rid or "").split("（")[-1].rstrip("）号")
            if inner.isdigit() and len(inner) >= 3:
                max_seq = max(max_seq, int(inner[-3:]))
        return f"{base}{max_seq + 1:03d}）号"

    def create_requirement(self, db: Session, obj_in: Dict[str, Any]) -> Dict[str, Any]:
        """手工新建需求（写入 sent_emails，origin='manual'）。

        - 需求文号留空 → 自动生成手工编号；填写 → 校验唯一（已存在则拒绝，
          避免误把历史需求当新需求"覆盖"）。
        - 同一事务内建 pmwb_requirement_ext（跟踪状态/优先级等个人字段）。
        """
        req_name = (obj_in.get("req_name") or "").strip()
        if not req_name:
            raise ValueError("需求名称不能为空")
        req_id = (obj_in.get("req_id") or "").strip()
        if req_id:
            dup = db.query(SentEmail.id).filter(SentEmail.req_id == req_id).first()
            if dup:
                raise ValueError(
                    f"需求文号「{req_id}」已存在，请直接编辑该需求；如需新录入请修改文号或留空自动生成"
                )
        else:
            req_id = self._gen_manual_req_id(db)

        row = SentEmail(
            req_id=req_id,
            req_name=req_name,
            proposer=(obj_in.get("proposer") or "").strip(),
            propose_time=(obj_in.get("propose_time") or "").strip(),
            background=obj_in.get("background") or "",
            description=obj_in.get("description") or "",
            clarification=obj_in.get("clarification") or "",
            system_name=(obj_in.get("system_name") or "").strip(),
            sa_name=(obj_in.get("sa_name") or "").strip(),
            # 手工需求没有邮件发送动作，send_datetime 留空，不伪装成已发邮件
            send_datetime=None,
            workload=obj_in.get("workload"),
            is_involved=1,
            involve_dev="是",
            origin="manual",
        )
        db.add(row)
        db.flush()

        ext = PmwbRequirementExt(
            req_id=req_id,
            status=obj_in.get("status") or self.DEFAULT_STATUS,
            priority=obj_in.get("priority") or "P2",
            category=(obj_in.get("category") or "").strip() or None,
            tags=obj_in.get("tags"),
            personal_note=obj_in.get("personal_note"),
            owner_note=obj_in.get("owner_note"),
            version_required_date=obj_in.get("version_required_date") or None,
            delivered_date=obj_in.get("delivered_date") or None,
        )
        db.add(ext)
        try:
            db.commit()
        except IntegrityError as e:  # 极低概率：同日并发创建撞号 / ext.req_id 唯一约束
            db.rollback()
            raise ValueError(f"需求编号「{req_id}」冲突，请重试") from e
        db.refresh(row)
        db.refresh(ext)
        return self._merge_ext(row, ext, 0)

    def get_stats(self, db: Session) -> Dict[str, int]:
        # 需求宇宙 = sent_emails 去重后的 req_id（统一口径，排除孤儿 ext 脏数据）
        sent_req_ids = {
            row[0] for row in db.query(SentEmail.req_id).distinct().all() if row[0]
        }
        total = len(sent_req_ids)
        involved = (
            db.query(SentEmail.req_id)
            .filter(SentEmail.is_involved == 1)
            .distinct()
            .count()
        )
        # 统计卡片必须与列表/过滤口径一致：无 ext / status 为空的需求兜底为默认状态
        eff = self._effective_status_map(db)
        status_map: Dict[str, int] = {}
        for st in eff.values():
            status_map[st] = status_map.get(st, 0) + 1
        # 开发单号未录入：涉及开发但 dev_ticket_no 为空的需求数（待跟进）
        dev_ticket_missing = (
            db.query(SentEmail.req_id)
            .filter(SentEmail.is_involved == 1)
            .filter(func.coalesce(SentEmail.dev_ticket_no, "") == "")
            .distinct()
            .count()
        )
        return {
            "total": total,
            "proposed": status_map.get("proposed", 0),
            "accepted": status_map.get("accepted", 0),
            "dev": status_map.get("dev", 0),
            "partial_live": status_map.get("partial_live", 0),
            "live_failed": status_map.get("live_failed", 0),
            "closed": status_map.get("closed", 0),
            "paused": status_map.get("paused", 0),
            "cancelled": status_map.get("cancelled", 0),
            "involved": involved,
            "dev_ticket_missing": dev_ticket_missing,
        }

    def get_evaluations(self, db: Session, req_id: str) -> List[Dict[str, Any]]:
        """获取需求下所有团队评估记录（可自由增删改的清单）。

        首次访问且尚未播种时，从只读来源 sent_emails 自动播种出可编辑记录，
        并打上 eval_seeded 标记；之后以 pmwb_requirement_evaluation 为唯一权威
        来源（支持增/删/改）。删除后的记录不会因重新读取而复活。

        读取时若评估记录本身的 sa_name/system_name 为空，则回退到其溯源来源
        sent_emails（通过 sent_email_id 关联）补全展示，避免子表出现空白列。
        """
        existing = (
            db.query(PmwbRequirementEvaluation)
            .filter(PmwbRequirementEvaluation.req_id == req_id)
            .order_by(PmwbRequirementEvaluation.id.asc())
            .all()
        )
        if not existing:
            ext = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id == req_id).first()
            if not (ext and ext.eval_seeded):
                # 尚未播种：从邮件导入为可编辑记录（仅此一次）
                source_items = (
                    db.query(SentEmail)
                    .filter(SentEmail.req_id == req_id)
                    .order_by(SentEmail.id.asc())
                    .all()
                )
                for item in source_items:
                    ev = PmwbRequirementEvaluation(
                        sent_email_id=item.id,
                        req_id=item.req_id,
                        req_name=item.req_name,
                        proposer=item.proposer,
                        send_datetime=item.send_datetime,
                        sa_name=item.sa_name,
                        system_name=item.system_name,
                        workload=float(item.workload) if item.workload is not None else None,
                        review_workload=None,
                        opinion="",
                        dev_ticket_no=item.dev_ticket_no,
                    )
                    db.add(ev)
                if ext is None:
                    ext = PmwbRequirementExt(req_id=req_id)
                    db.add(ext)
                ext.eval_seeded = 1
                db.commit()
                # 环节时间日志：首次播种团队评估 → 记录「团队评估」环节进入时间
                try:
                    from services.requirement_stage import record_stage_entered

                    record_stage_entered(db, req_id, "evaluate")
                except Exception:  # noqa: BLE001
                    pass
                existing = (
                    db.query(PmwbRequirementEvaluation)
                    .filter(PmwbRequirementEvaluation.req_id == req_id)
                    .order_by(PmwbRequirementEvaluation.id.asc())
                    .all()
                )
        # 溯源补全：评估记录本身 sa_name/system_name 为空时，回退 sent_emails 源值
        sent_ids = [ev.sent_email_id for ev in existing if ev.sent_email_id]
        src_map = {}
        if sent_ids:
            src_rows = db.query(SentEmail).filter(SentEmail.id.in_(sent_ids)).all()
            src_map = {s.id: s for s in src_rows}
        result = []
        for ev in existing:
            d = self._eval_to_dict(db, ev)
            src = src_map.get(ev.sent_email_id)
            if src:
                if not d.get("sa_name"):
                    d["sa_name"] = src.sa_name
                if not d.get("system_name"):
                    d["system_name"] = src.system_name
            result.append(d)
        return result

    def _eval_to_dict(self, db: Session, ev: "PmwbRequirementEvaluation") -> Dict[str, Any]:
        # 开发单号统一从需求级 SentEmail 回填，评估记录自身字段不再写入/读取
        item = (
            db.query(SentEmail)
            .filter(SentEmail.req_id == ev.req_id)
            .order_by(SentEmail.id.desc())
            .first()
        )
        return {
            "id": ev.id,
            "req_id": ev.req_id,
            "req_name": ev.req_name,
            "proposer": ev.proposer,
            "sa_name": ev.sa_name,
            "system_name": ev.system_name,
            "workload": float(ev.workload) if ev.workload is not None else None,
            "review_workload": float(ev.review_workload) if ev.review_workload is not None else None,
            "opinion": ev.opinion or "",
            "send_datetime": ev.send_datetime,
            "dev_ticket_no": (item.dev_ticket_no or "") if item else "",
        }

    def create_evaluation(self, db: Session, req_id: str, obj_in: Dict[str, Any]) -> Dict[str, Any]:
        """新增一条团队评估记录（手动录入，sent_email_id 为 NULL）。"""
        item = db.query(SentEmail).filter(SentEmail.req_id == req_id).first()
        ev = PmwbRequirementEvaluation(
            sent_email_id=None,
            req_id=req_id,
            sa_name=obj_in.get("sa_name"),
            system_name=obj_in.get("system_name"),
            workload=obj_in.get("workload"),
            review_workload=obj_in.get("review_workload"),
            opinion=obj_in.get("opinion") or "",
        )
        # 借用该需求下某条只读邮件的上下文补全展示字段
        if item:
            ev.req_name = item.req_name
            ev.proposer = item.proposer
            ev.send_datetime = item.send_datetime
        db.add(ev)
        # 打上已播种标记，确保之后即使记录被删空也不会从邮件复活
        ext = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id == req_id).first()
        if ext is None:
            ext = PmwbRequirementExt(req_id=req_id)
            db.add(ext)
        ext.eval_seeded = 1
        db.commit()
        # 环节时间日志：首条团队评估创建 → 记录「团队评估」环节进入时间
        try:
            from services.requirement_stage import record_stage_entered

            record_stage_entered(db, req_id, "evaluate")
        except Exception:  # noqa: BLE001
            pass
        db.refresh(ev)
        return self._eval_to_dict(db, ev)

    def update_evaluation(self, db: Session, eval_id: int, obj_in: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """更新单条团队评估记录（按评估记录自身 id）。"""
        ev = (
            db.query(PmwbRequirementEvaluation)
            .filter(PmwbRequirementEvaluation.id == eval_id)
            .first()
        )
        if not ev:
            return None
        allowed = {"sa_name", "system_name", "workload", "review_workload", "opinion"}
        for key, value in obj_in.items():
            if key in allowed and hasattr(ev, key):
                setattr(ev, key, value)
        db.commit()
        db.refresh(ev)
        return self._eval_to_dict(db, ev)

    def delete_evaluation(self, db: Session, eval_id: int) -> bool:
        """删除单条团队评估记录。"""
        ev = (
            db.query(PmwbRequirementEvaluation)
            .filter(PmwbRequirementEvaluation.id == eval_id)
            .first()
        )
        if not ev:
            return False
        db.delete(ev)
        db.commit()
        return True

    def get_systems(self, db: Session) -> List[str]:
        rows = db.query(SentEmail.system_name).distinct().filter(SentEmail.system_name.isnot(None)).all()
        return [row[0] for row in rows if row[0]]

    def pending_by_sa(self, db: Session) -> List[Dict[str, Any]]:
        """按 SA 分组的待催办列表（团队评估维度）。

        判据（2026-08 修正）：团队评估行「工作量（人天）」为空 且「复核工作量（人天）」为空
        才算评估未完成、进入待催办；「已复核」（review_workload 非空，含复核为 0
        即"评估不需要开发"的情况）一律不催办，与前端「按系统/团队评估」状态列口径对齐。
        每条未完成行按 (req_id, sa_name) 去重。
        需求已关闭/暂停/作废（pmwb_requirement_ext.status 为
        closed/paused/cancelled）不催办；作废=不再继续开发，同属终止催办。
        """
        closed_ids = set(
            r[0] for r in db.query(PmwbRequirementExt.req_id)
            .filter(PmwbRequirementExt.status.in_(["closed", "paused", "cancelled"]))
            .all()
        )
        rows = (
            db.query(
                PmwbRequirementEvaluation.req_id,
                PmwbRequirementEvaluation.req_name,
                PmwbRequirementEvaluation.proposer,
                PmwbRequirementEvaluation.sa_name,
                PmwbRequirementEvaluation.system_name,
                PmwbRequirementEvaluation.workload,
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
        # 批量取需求描述：优先 PmwbRequirementExt.description，回退 SentEmail.description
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

        # 开发单号统一从需求级 SentEmail 回填（与 _eval_to_dict 口径一致，评估记录自身字段不再读取）
        pending_ids = [r.req_id for r in rows]
        dev_ticket_map: Dict[str, str] = {}
        if pending_ids:
            ticket_rows = (
                db.query(SentEmail.req_id, SentEmail.dev_ticket_no)
                .filter(SentEmail.req_id.in_(pending_ids))
                .order_by(SentEmail.id.desc())
                .all()
            )
            for rid, tno in ticket_rows:
                if rid not in dev_ticket_map:  # id 倒序 → 每个 req_id 首个即最新
                    dev_ticket_map[rid] = tno or ""

        grouped: Dict[str, List[Dict[str, Any]]] = {}
        seen = set()
        for r in rows:
            if r.req_id in closed_ids:
                continue
            sa = (r.sa_name or "").strip() or "未分配"
            key = (r.req_id, sa)
            if key in seen:
                continue
            seen.add(key)
            grouped.setdefault(sa, []).append({
                "req_id": r.req_id,
                "req_name": r.req_name,
                "proposer": r.proposer,
                "system_name": r.system_name,
                "sa_name": sa,
                "workload": float(r.workload) if r.workload is not None else None,
                "dev_ticket_no": dev_ticket_map.get(r.req_id) or "",
                "propose_time": None,
                "description": (desc_map.get(r.req_id) or "")[:500],
            })
        result = []
        for sa, items in grouped.items():
            result.append({"sa_name": sa, "count": len(items), "items": items})
        # 未分配置后，其余按 SA 名排序
        result.sort(key=lambda g: (g["sa_name"] == "未分配", g["sa_name"]))
        return result


requirement_service = RequirementService()
