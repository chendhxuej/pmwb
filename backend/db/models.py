from datetime import date, datetime, timedelta, timezone

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Float,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import relationship

from db.base import Base

_CN_TZ = timezone(timedelta(hours=8))


def now_cn() -> datetime:
    """返回当前 UTC+8 naive datetime，替代 datetime.utcnow()。

    全局统一用 UTC+8 存储，避免前端再做时区补偿。
    """
    return datetime.now(_CN_TZ).replace(tzinfo=None)


class PmwbRequirementExt(Base):
    """需求管理扩展表。"""

    __tablename__ = "pmwb_requirement_ext"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, unique=True, comment="需求编号，对应 sent_emails.req_id")
    status = Column(
        String(64),
        default="proposed",
        comment="个人跟踪状态：proposed/accepted/dev/closed/paused",
    )
    tags = Column(String(512), comment="个人标签，逗号分隔")
    domain_code = Column(String(64), comment="关联业务领域编码")
    personal_note = Column(Text, comment="个人备注")
    priority = Column(String(64), default="P2", comment="个人优先级：P0/P1/P2/P3/集团需求/紧急需求等")
    # 需求分类：直接落 pmwb_requirement_category.name 中文名（唯一真相源见该表注释），空=未分类
    category = Column(String(64), nullable=True, comment="需求分类（中文名，来自 pmwb_requirement_category）")
    owner_note = Column(Text, comment="负责人备忘")
    version_required_date = Column(Date, comment="版本要求(需求管理要求的上线时间)")
    delivered_date = Column(Date, comment="实际交付/上线日期，由用户在需求编辑界面手工选择填入，非系统状态变更自动采集")
    req_name = Column(String(500), comment="需求名称（可编辑覆盖）")
    background = Column(Text, comment="需求背景（可编辑覆盖）")
    description = Column(Text, comment="需求描述（可编辑覆盖）")
    clarification = Column(Text, comment="澄清内容（可编辑覆盖）")
    system_name = Column(String(255), comment="涉及系统（可编辑覆盖）")
    sa_name = Column(String(255), comment="SA（可编辑覆盖）")
    manual_archived = Column(Integer, default=0, comment="操作手册是否已归档到业务知识")
    manual_obsidian_path = Column(String(512), comment="已归档操作手册的 Obsidian 路径")
    eval_seeded = Column(Integer, default=0, comment="团队评估是否已从 sent_emails 播种(避免删除后复活)")
    # kc4-2：业务知识回流的「变更标记」——仅已关闭且勾选的需求才回写主笔记业务事实区，
    # 防止草稿/未上线需求污染业务权威源（产商品体系/业务流程）。
    product_changed = Column(
        Integer, default=0, comment="本需求是否涉及产商品体系变更(1是)，用于主笔记产商品区保守回写"
    )
    process_changed = Column(
        Integer, default=0, comment="本需求是否涉及业务流程变更(1是)，用于主笔记业务流程区保守回写"
    )
    # 超期风险标记：需求列表人工打标（检索开发中滞留需求后批量/单个标记），
    # sensitive_req.sync 将 overdue_risk=1 的需求纳入敏感跟踪池（judge_reason=R5:dev_overdue）。
    overdue_risk = Column(
        Integer, default=0, comment="手工超期风险标记(1是)，敏感跟踪池按此纳入(R5:dev_overdue)"
    )
    overdue_risk_at = Column(DateTime, comment="超期风险打标时间")
    overdue_risk_note = Column(String(256), comment="超期风险打标备注（取消标记时保留便于追溯）")
    # kc4-4：需求直挂交付物（去开发工单中间层）
    # JSON 数组: [{"file_name":"xxx.pdf","local_path":"/uploads/...","note":"操作手册","archived_at":null}, ...]
    deliverables = Column(
        Text,
        default="[]",
        comment="需求直挂交付物(JSON数组),每项含file_name/local_path/note/archived_at",
    )
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_req_status", "status"),
        Index("idx_req_category", "category"),
        {"comment": "需求管理扩展表"},
    )


class PmwbRequirementLink(Base):
    """需求工单 1:1 单向关联表。

    主工单 req_id → 从工单 linked_req_id。状态镜像只沿此方向传播一层，
    不做链式/反向传播。两端各自唯一：一个主工单只能挂一个从工单，
    一个从工单也只能被一个主工单挂（避免出现一对多或交叉环）。
    需求宇宙仍以 sent_emails 去重 req_id 为准，本表只存关联关系。
    """

    __tablename__ = "pmwb_requirement_link"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="主需求工单文号")
    linked_req_id = Column(String(64), nullable=False, comment="关联需求工单文号（从）")
    created_by = Column(String(64), comment="关联设置人")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        UniqueConstraint("req_id", name="uk_req_link_owner"),
        UniqueConstraint("linked_req_id", name="uk_req_link_target"),
        Index("idx_req_link_target", "linked_req_id"),
        {"comment": "需求工单 1:1 单向关联"},
    )


class PmwbUserStory(Base):
    """需求用户故事表。

    与需求编号（req_id）唯一关联：同一需求可有多条用户故事，按 seq 排序。
    """

    __tablename__ = "pmwb_user_story"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="需求编号")
    seq = Column(Integer, default=1, comment="故事序号")
    title = Column(String(500), comment="故事标题")
    desc = Column(Text, comment="故事描述")
    scene = Column(Text, comment="故事场景")
    acceptance = Column(Text, comment="验收标准(JSON数组)")
    rules = Column(Text, comment="业务规则(JSON数组，每条一个规则描述)")
    finalized = Column(Integer, default=0, comment="是否已定稿(0:草稿 1:定稿)")
    # 生成元信息：记录这批故事由什么策略/哪个大模型生成，用于追溯与降级可见化
    gen_strategy = Column(
        String(32),
        comment="生成策略: rules_v2/rules_v1/llm/rules_v2_fallback",
    )
    gen_provider = Column(String(128), comment="生成命中的大模型名称")
    gen_model = Column(String(128), comment="生成命中的模型标识")
    gen_at = Column(DateTime, comment="生成时间")
    gen_fallback_reason = Column(Text, comment="AI降级原因(仅降级时有值)")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        UniqueConstraint("req_id", "seq", name="uk_user_story_req_seq"),
        Index("idx_user_story_req_id", "req_id"),
        {"comment": "需求用户故事表"},
    )


class PmwbRequirementStageLog(Base):
    """需求环节状态时间日志（需求与交付 6 环节：collect/evaluate/story/doc/dev/deploy）。

    进入时间自动采集（状态变更/首条评估/故事落库/生成文档/打开工作流），
    完成时间 = 下一环节进入时间；支持手工修正（source=manual）与存量回填（backfill）。
    """

    __tablename__ = "pmwb_requirement_stage_log"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="需求编号，对应 sent_emails.req_id")
    stage = Column(String(32), nullable=False, comment="环节: collect/evaluate/story/doc/dev/deploy")
    entered_at = Column(DateTime, comment="进入时间")
    left_at = Column(DateTime, comment="完成/离开时间（下一环节进入时间）")
    source = Column(String(16), default="auto", comment="时间来源: auto/manual/backfill")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        UniqueConstraint("req_id", "stage", name="uk_req_stage"),
        Index("idx_req_stage_req_id", "req_id"),
        {"comment": "需求环节状态时间日志"},
    )


class PmwbReqDevEvent(Base):
    """需求开发事件记录（启动开发环节）。"""

    __tablename__ = "pmwb_req_dev_event"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="需求编号")
    event_time = Column(DateTime, comment="事件发生时间")
    event_type = Column(String(32), default="other", comment="事件类型: dev_start/joint_test/test/bugfix/release_ready/other")
    title = Column(String(255), comment="事件标题")
    content = Column(Text, comment="事件详情")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_dev_event_req_id", "req_id"),
        {"comment": "需求开发事件记录"},
    )


class PmwbReqManual(Base):
    """需求操作手册（生产部署环节，按系统/团队区分，一系统一份）。"""

    __tablename__ = "pmwb_req_manual"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="需求编号")
    system_name = Column(String(255), nullable=False, comment="所属系统（来自团队评估，一系统一份手册）")
    file_name = Column(String(500), comment="原始文件名")
    local_path = Column(String(1024), comment="相对 vault 的文件路径")
    obsidian_path = Column(String(512), comment="归档到业务知识后的 Obsidian 路径")
    note = Column(String(500), comment="备注")
    uploaded_by = Column(String(64), comment="上传人")
    archived_at = Column(DateTime, comment="归档到业务知识时间")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        UniqueConstraint("req_id", "system_name", name="uk_req_manual_system"),
        Index("idx_req_manual_req_id", "req_id"),
        {"comment": "需求操作手册（按系统）"},
    )


# 注：PmwbVendorTeam（本地「厂家别名映射」字典）已于 2026-10-16 下线。
#     映射改由**人员中台 pmwb_org** 的 org_type / target_system_name / aliases
#     三列承载，维护入口：人员中台 → 组织管理。本地不再保留第二份字典。


class PmwbReqVendorDev(Base):
    """需求×厂家 的开发状态（2026-10-16 新增，生产部署环节）。

    一需求一个厂家（按 system_name 区分）一行。
    system_name 即厂家标识，直接对齐团队评估的系统名，也与厂家开发单标题
    中的 ``[xxx]`` 片段一致（如 ``[CRM]``、``[订单中心]``）。

    铁律：本表**不存 workload**。工作量与「是否活跃」一律实时读团队评估，
    避免两处口径打架（详见 services/vendor_dev.py）。
    """

    __tablename__ = "pmwb_req_vendor_dev"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="需求编号，对应 sent_emails.req_id")
    system_name = Column(String(128), nullable=False, comment="厂家标识=团队评估系统名")
    team_name = Column(String(128), comment="厂家团队名（展示用，冗余自字典）")
    sa_name = Column(String(64), comment="该厂家负责人（展示用，冗余自团队评估）")
    dev_ticket_no = Column(String(255), comment="该厂家对应的开发单号")
    dev_status = Column(
        String(32),
        default="developing",
        comment="开发状态：pending/developing/live/completed（合法值见 status_registry，禁 ENUM）",
    )
    manual_file_name = Column(String(500), comment="厂家操作手册原始文件名")
    manual_local_path = Column(String(1024), comment="厂家操作手册相对 vault 路径")
    manual_archived_path = Column(String(512), comment="厂家操作手册归档后的 Obsidian 路径")
    manual_uploaded_at = Column(DateTime, comment="厂家操作手册上传时间")
    source = Column(String(16), default="manual", comment="来源：plugin/manual")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        UniqueConstraint("req_id", "system_name", name="uk_req_vendor_dev_system"),
        Index("idx_req_vendor_dev_req_id", "req_id"),
        {"comment": "需求×厂家开发状态（生产部署）"},
    )


class PmwbReqInterfaceDoc(Base):
    """需求接口规范文档（启动开发环节，按系统/团队区分，一系统一份）。"""

    __tablename__ = "pmwb_req_interface_doc"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="需求编号")
    system_name = Column(String(255), nullable=False, comment="所属系统（来自团队评估）")
    file_name = Column(String(500), comment="原始文件名")
    local_path = Column(String(1024), comment="相对 vault 的文件路径")
    obsidian_path = Column(String(512), comment="归档到业务知识后的 Obsidian 路径")
    note = Column(String(500), comment="备注")
    uploaded_by = Column(String(64), comment="上传人")
    archived_at = Column(DateTime, comment="归档到业务知识时间")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        UniqueConstraint("req_id", "system_name", name="uk_req_interface_doc_system"),
        Index("idx_req_interface_doc_req_id", "req_id"),
        {"comment": "需求接口规范文档（按系统）"},
    )


class PmwbDevTicket(Base):
    """开发工单主表。"""

    __tablename__ = "pmwb_dev_ticket"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    ticket_no = Column(String(64), nullable=False, comment="开发工单编号")
    title = Column(String(256), comment="工单标题")
    req_id = Column(String(64), nullable=False, comment="关联需求编号")
    domain_code = Column(String(64), comment="关联业务领域编码")
    system_name = Column(String(128), nullable=False, comment="涉及系统")
    dev_team = Column(String(64), comment="开发团队/厂商")
    developer = Column(String(64), comment="开发负责人")
    dev_contact = Column(String(128), comment="开发联系方式")
    created_at = Column(DateTime, default=now_cn, comment="工单创建时间")
    design_reviewed_date = Column(Date, comment="设计方案评审日期")
    dev_completed_date = Column(Date, comment="实际完成开发日期")
    test_completed_date = Column(Date, comment="测试完成日期")
    go_live_date = Column(Date, comment="实际上线日期")
    archived_date = Column(Date, comment="归档日期")
    planned_finish_date = Column(Date, comment="计划完成时间")
    # 状态值定义唯一源：constants/status_registry.py（domain=ticket）。
    # 2026-10 由 MySQL ENUM 改为 String(32)：新增状态零迁移，校验下沉注册表。
    status = Column(String(32), default="created", comment="当前状态（见 status_registry: ticket）")
    progress = Column(Integer, default=0, comment="进度百分比 0-100")
    description = Column(Text, comment="工单描述/开发内容")
    risk_note = Column(Text, comment="风险/延期原因")
    deliverable_path = Column(String(512), comment="Obsidian交付物归档路径")
    is_overdue = Column(Integer, default=0, comment="是否超期")
    priority = Column(Enum("P0", "P1", "P2", "P3"), default="P2", comment="优先级")
    created_by = Column(String(64), comment="创建人")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        UniqueConstraint("ticket_no", "system_name", name="uk_ticket_system"),
        Index("idx_dev_req_id", "req_id"),
        Index("idx_dev_status", "status"),
        {"comment": "开发工单表"},
    )


class PmwbDevDeliverable(Base):
    """开发交付物表。"""

    __tablename__ = "pmwb_dev_deliverable"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    ticket_id = Column(Integer, ForeignKey("pmwb_dev_ticket.id"), nullable=False, comment="关联工单ID")
    deliverable_type = Column(
        Enum("operation_manual", "interface_doc", "test_case", "release_note", "other"),
        default="other",
        comment="交付物类型",
    )
    file_name = Column(String(255), nullable=False, comment="文件名")
    original_name = Column(String(255), comment="原始文件名")
    file_size = Column(Integer, comment="文件大小(字节)")
    file_type = Column(String(64), comment="文件MIME类型")
    obsidian_path = Column(String(512), comment="Obsidian归档完整路径")
    local_path = Column(String(512), comment="本地备份路径")
    source = Column(String(32), default="upload", comment="来源 (plugin/upload)")
    source_url = Column(String(1024), comment="来源URL")
    note = Column(Text, comment="备注")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = (
        Index("idx_deliverable_ticket_id", "ticket_id"),
        {"comment": "开发交付物表"},
    )


class PmwbDevTicketLog(Base):
    """开发工单状态变更日志。"""

    __tablename__ = "pmwb_dev_ticket_log"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    ticket_id = Column(Integer, ForeignKey("pmwb_dev_ticket.id"), nullable=False, comment="关联工单ID")
    from_status = Column(String(32), comment="变更前状态")
    to_status = Column(String(32), comment="变更后状态")
    operator = Column(String(64), comment="操作人")
    note = Column(Text, comment="变更原因/备注")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = (
        Index("idx_log_ticket_id", "ticket_id"),
        {"comment": "开发工单状态变更日志"},
    )


class PmwbActiveOptimization(Base):
    """主动优化建议工单表。

    用于录入团队通过主动运营分析识别的业务优化建议，支持邮件催办/同步。
    状态：pending(待评估) / adopted(已采纳) / rejected(不采纳)。
    """

    __tablename__ = "pmwb_active_optimization"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    title = Column(String(256), nullable=False, comment="工单标题")
    current_situation = Column(Text, comment="现状描述")
    suggestion = Column(Text, comment="优化建议")
    admin_name = Column(String(64), comment="业务管理员")
    # 见 status_registry: active_optimization（String(32)，新增状态零迁移）
    status = Column(String(32), default="pending", comment="评估状态（见 status_registry: active_optimization）")
    priority = Column(String(16), default="P2", comment="优先级：P0/P1/P2/P3")
    # 【已废弃·仅历史兼容】2026-10-16 起关联需求改为一对多，多值请读
    # pmwb_active_optimization_req。本列保留用于：① 存量迁移幂等源；② 邮件模板变量兼容；
    # ③ service.update 只处理 `value is not None`，DROP 后旧 payload 会抛错。
    # 写入时由 _replace_req_links 回填 req_ids[0]（**不清空**）。
    req_id = Column(String(64), comment="【已废弃·仅历史兼容】关联需求文号（多值请读 pmwb_active_optimization_req）")
    note = Column(Text, comment="备注说明")
    created_by = Column(String(64), comment="创建人")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_active_opt_status", "status"),
        Index("idx_active_opt_req_id", "req_id"),
        Index("idx_active_opt_admin_name", "admin_name"),
        {"comment": "主动优化建议工单表"},
    )


class PmwbActiveOptimizationReq(Base):
    """主动优化工单 × 需求文号 关联表（一对多）。

    背景（2026-10-16）：主动优化的「关联需求文号」由单值改为多值。存量
    pmwb_active_optimization.req_id 一次性迁入本表后，该列降级为**历史兼容镜像**
    （只回填展示、不再作为写入目标）。

    口径铁律：req_id 必须存在于需求宇宙（SELECT DISTINCT req_id FROM sent_emails），
    校验唯一实现在 services/active_optimization.py::_replace_req_links。
    """

    __tablename__ = "pmwb_active_optimization_req"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    opt_id = Column(
        Integer,
        ForeignKey("pmwb_active_optimization.id"),
        nullable=False,
        comment="主动优化工单ID",
    )
    req_id = Column(String(255), nullable=False, comment="关联需求文号（须存在于 sent_emails 需求宇宙）")
    req_name = Column(String(500), comment="需求名称冗余快照（仅展示，不参与校验）")
    created_by = Column(String(64), comment="创建人")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = (
        UniqueConstraint("opt_id", "req_id", name="uk_opt_req"),
        Index("idx_aor_req_id", "req_id"),
        {"comment": "主动优化工单与需求文号关联表（一对多）"},
    )


class PmwbTodo(Base):
    """待办任务表。"""

    __tablename__ = "pmwb_todo"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    title = Column(String(255), nullable=False, comment="待办标题")
    content = Column(Text, comment="待办内容")
    category = Column(
        String(64),
        default="other",
        comment="分类：requirement/ticket/operation/meeting/study/other",
    )
    priority = Column(Enum("P0", "P1", "P2", "P3"), default="P2", comment="优先级")
    # 见 status_registry: todo（String(32)，新增状态零迁移）
    status = Column(String(32), default="todo", comment="状态（见 status_registry: todo）")
    due_date = Column(Date, comment="截止日期")
    due_time = Column(String(8), comment="截止时间")
    remind_at = Column(DateTime, comment="提醒时间")
    repeat_type = Column(
        Enum("none", "daily", "weekly", "monthly"),
        default="none",
        comment="重复类型",
    )
    related_type = Column(
        String(64),
        comment="关联对象类型：requirement/ticket/operation/meeting",
    )
    related_id = Column(String(64), comment="关联对象ID")
    source = Column(String(64), default="manual", comment="来源：manual/meeting/plugin")
    completed_at = Column(DateTime, comment="完成时间")
    is_overdue = Column(Integer, default=0, comment="是否超期")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_todo_status", "status"),
        Index("idx_todo_due_date", "due_date"),
        Index("idx_todo_related", "related_type", "related_id"),
        {"comment": "待办任务表"},
    )


class PmwbOperationIssue(Base):
    """业务运营问题表。"""

    __tablename__ = "pmwb_operation_issue"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    issue_no = Column(String(64), nullable=False, unique=True, comment="工单编号")
    title = Column(String(255), nullable=False, comment="工单标题")
    category = Column(
        Enum("bug", "data", "prod", "task", "complaint"),
        default="prod",
        comment="工单大类：BUG管理/数据异常管理/主动运营分析/临时交办任务/热点投诉",
    )
    domain_code = Column(String(64), comment="关联业务领域编码")
    issue_type = Column(
        Enum("bug", "data_abnormal", "topic_analysis", "spot_event", "temp_task", "other"),
        default="other",
        comment="问题子类(细分类型): BUG/数据异常/专题分析/投点事件/临时任务/其他",
    )
    # 见 status_registry: operation（String(32)，新增状态零迁移）
    status = Column(String(32), default="pending", comment="状态（见 status_registry: operation）")
    source = Column(String(64), default="manual", comment="来源")
    discovery_date = Column(DateTime, comment="发现时间")
    resolve_date = Column(DateTime, comment="解决时间")
    handler = Column(String(512), comment="处理人(多选,逗号分隔)")
    situation_desc = Column(Text, comment="情况说明")
    impact_level = Column(Enum("P0", "P1", "P2", "P3"), default="P2", comment="影响等级")
    root_cause = Column(Text, comment="根因分析")
    solution = Column(Text, comment="解决方案")
    root_cause_type = Column(String(64), comment="根因分类：system_config/business_rule/data_issue/process_gap/external_dependency/other")
    impact_scope = Column(String(64), comment="影响范围：single_customer/partial_region/full_region/business_line/platform")
    solution_type = Column(String(64), comment="解决方案类型：config_fix/code_fix/data_repair/process_optimization/training/escalation/other")
    lesson_learned = Column(Text, comment="经验总结/防止复发措施")
    related_req_id = Column(String(64), comment="关联需求编号")
    related_ticket_no = Column(String(64), comment="关联开发工单编号")
    related_system = Column(String(128), comment="关联系统")
    obsidian_path = Column(String(512), comment="沉淀知识条目路径")
    is_overdue = Column(Integer, default=0, comment="是否超期")
    go_live_date = Column(Date, comment="计划完成时间")
    result_feedback = Column(Text, comment="处理结果反馈")
    context_tickets = Column(Text, comment="客诉关联投诉工单明细(JSON数组，由建单联动写入)")
    attachments = Column(Text, comment="附件元信息(JSON 数组)")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_issue_status", "status"),
        Index("idx_issue_type", "issue_type"),
        Index("idx_issue_category", "category"),
        Index("idx_issue_related_req", "related_req_id"),
        {"comment": "业务运营工单表"},
    )


class PmwbResearchIssue(Base):
    """一线调研工单表：记录领导调研/一线驻点收集的问题及闭环跟踪。"""

    __tablename__ = "pmwb_research_issue"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    issue_no = Column(String(64), nullable=False, unique=True, comment="调研工单编号")
    title = Column(String(255), nullable=False, comment="工单标题")
    # 见 schemas/research.py::ResearchSubType（String(32)，新增子类零迁移）
    sub_type = Column(
        String(32),
        default="leader_research",
        comment="子类：领导调研/一线驻点/淮安订单中心调研",
    )
    # 见 status_registry: research（String(32)，新增状态零迁移）
    status = Column(String(32), default="pending", comment="状态（见 status_registry: research）")
    city = Column(String(64), comment="地市")
    basic_info = Column(Text, comment="基本信息")
    situation_desc = Column(Text, comment="情况说明")
    city_suggestion = Column(Text, comment="地市建议")
    feedback_name = Column(String(128), comment="反馈人姓名")
    feedback_phone = Column(String(64), comment="联系电话")
    case_info = Column(Text, comment="案例信息")
    source = Column(String(128), comment="信息来源")
    feedback_deadline = Column(Date, comment="反馈截止日期")
    remark = Column(Text, comment="备注")
    vendor_handlers = Column(String(512), comment="厂家责任人（多选，逗号分隔）")
    assessment_result = Column(Text, comment="评估结果")
    issue_nature = Column(
        Enum("bug", "optimization", "invalid"),
        comment="问题性质：BUG/优化/非有效问题",
    )
    solution = Column(Text, comment="解决方案")
    business_admin = Column(String(512), comment="业务管理员（多选，逗号分隔）")
    related_req_id = Column(String(64), comment="关联需求编号")
    related_issue_id = Column(Integer, comment="关联运营/调研工单ID")
    related_meeting_id = Column(Integer, comment="关联会议ID")
    version_plan = Column(String(128), comment="版本计划")
    official_feedback = Column(Text, comment="正式反馈信息")
    domain_code = Column(String(64), comment="关联业务领域编码")
    impact_level = Column(Enum("P0", "P1", "P2", "P3"), default="P2", comment="影响等级")
    go_live_date = Column(Date, comment="计划完成时间")
    resolve_date = Column(DateTime, comment="解决时间")
    is_overdue = Column(Integer, default=0, comment="是否超期")
    obsidian_path = Column(String(512), comment="沉淀知识条目路径")
    attachments = Column(Text, comment="附件元信息(JSON 数组)")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_research_issue_no", "issue_no"),
        Index("idx_research_status", "status"),
        Index("idx_research_city", "city"),
        Index("idx_research_sub_type", "sub_type"),
        Index("idx_research_issue_nature", "issue_nature"),
        Index("idx_research_related_req", "related_req_id"),
        Index("idx_research_related_issue", "related_issue_id"),
        Index("idx_research_related_meeting", "related_meeting_id"),
        {"comment": "一线调研工单表"},
    )


class PmwbOperationAnalysis(Base):
    """主动运营分析工单明细表：承接分析长文本与5维度结果，1:1 关联运营工单。"""

    __tablename__ = "pmwb_operation_analysis"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    issue_id = Column(
        Integer,
        ForeignKey("pmwb_operation_issue.id"),
        nullable=False,
        unique=True,
        comment="关联运营工单ID（pmwb_operation_issue.id）",
    )
    topic_name = Column(String(255), comment="课题名称")
    analyst_team = Column(String(128), comment="运营团队")
    analyst_name = Column(String(128), comment="运营人员姓名")
    domain_code = Column(String(64), comment="关联业务领域编码")
    background = Column(Text, comment="课题背景说明")
    scenario = Column(Text, comment="操作场景介绍")
    biz_flow = Column(Text, comment="业务流程梳理")
    biz_rule = Column(Text, comment="业务规则梳理")
    monitoring = Column(Text, comment="业务监控梳理")
    analysis_goal = Column(Text, comment="本次分析目标")
    data_analysis = Column(Text, comment="数据分析过程")
    result_flow = Column(Text, comment="分析结果-流程优化方面")
    result_rule = Column(Text, comment="分析结果-规则优化方面")
    result_model = Column(Text, comment="分析结果-数据模型方面")
    result_abnormal_user = Column(Text, comment="分析结果-异常用户数据方面")
    result_monitor_blind = Column(Text, comment="分析结果-监控补盲方面")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_analysis_issue", "issue_id"),
        {"comment": "主动运营分析工单明细表"},
    )


class PmwbMeeting(Base):
    """会议表。"""

    __tablename__ = "pmwb_meeting"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    meeting_id = Column(String(64), nullable=False, unique=True, comment="会议编号")
    title = Column(String(255), nullable=False, comment="会议主题")
    meeting_type = Column(
        String(64),
        default="其他",
        comment="会议类型（pmwb_meeting_type.name，唯一真相源）",
    )
    domain_code = Column(String(64), comment="关联业务领域编码")
    start_time = Column(DateTime, comment="开始时间")
    end_time = Column(DateTime, comment="结束时间")
    location = Column(String(255), comment="会议地点/线上链接")
    host = Column(String(64), comment="主持人/组织者")
    convener = Column(String(64), comment="召集人")
    recorder = Column(String(64), comment="记录人")
    absentees = Column(Text, comment="缺席人/请假说明")
    attendee_notes = Column(Text, comment="参会注意点（会议通知补充事项）")
    summary = Column(Text, comment="会议纪要摘要")
    obsidian_path = Column(String(512), comment="Obsidian 纪要路径")
    related_req_id = Column(String(64), comment="关联需求编号")
    related_ticket_no = Column(String(64), comment="关联开发工单编号")
    # 见 status_registry: meeting（String(32)，新增状态零迁移）
    status = Column(String(32), default="planned", comment="状态（见 status_registry: meeting）")
    minutes_required = Column(Boolean, default=True, comment="是否需要纪要（开完会无需记录纪要时置为 False，从待归档列表移除）")
    # 会议附件元信息（JSON 数组 [{name, size, uploaded_at}]）；文件实体落
    # settings.MEETING_ATTACHMENT_DIR/{id}/，唯一实现 services/meeting_attachment.py
    attachments = Column(Text, comment="附件元信息(JSON 数组)")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    attendees = relationship("PmwbMeetingAttendee", backref="meeting", lazy="selectin", cascade="all, delete-orphan")
    agendas = relationship("PmwbMeetingAgenda", backref="meeting", lazy="selectin", cascade="all, delete-orphan", order_by="PmwbMeetingAgenda.seq")
    actions = relationship("PmwbMeetingAction", backref="meeting", lazy="selectin", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_meeting_start_time", "start_time"),
        Index("idx_meeting_related_req", "related_req_id"),
        {"comment": "会议表"},
    )


class PmwbMeetingType(Base):
    """会议类型字典（唯一真相源：会议的 meeting_type 以本表 name 为准）。

    沿需求分类字典表（pmwb_requirement_category）先例：
    - 类型值直接落中文名，无独立 code 列，分析与展示零转译；
    - 改名必须级联 UPDATE pmwb_meeting（保证按类型统计不分裂）；
    - 删除前校验无会议引用（建议改用停用）；禁在别处另存一份类型枚举。
    """

    __tablename__ = "pmwb_meeting_type"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    name = Column(String(64), nullable=False, unique=True, comment="类型名称，即会议落库值")
    sort_order = Column(Integer, default=0, comment="排序号，越小越靠前")
    enabled = Column(Boolean, default=True, comment="是否启用，停用后不出现在下拉但存量会议保留展示")
    color = Column(String(16), default="blue", comment="展示色（语义名：amber/red/blue/green/purple/gray）")
    remark = Column(String(255), comment="用途说明，便于后续维护")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        {"comment": "会议类型字典"},
    )


class PmwbMeetingAttendeeTemplate(Base):
    """参会人预制模板（按会议类型挂载，一键批量填入参会人）。

    成员口径：members 存姓名数组（JSON），与 pmwb_meeting_attendee.name 同口径，
    前端 StaffSelect 直接消费，零转译。
    """

    __tablename__ = "pmwb_meeting_attendee_template"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    meeting_type = Column(
        String(64), nullable=False, index=True, comment="关联会议类型名（pmwb_meeting_type.name）"
    )
    name = Column(String(64), nullable=False, comment="模板名称")
    members = Column(Text, comment="成员姓名 JSON 数组，如 [\"张三\",\"李四\"]")
    sort_order = Column(Integer, default=0, comment="排序号，越小越靠前")
    enabled = Column(Boolean, default=True, comment="是否启用，停用后不出现在会议弹窗模板下拉")
    remark = Column(String(255), comment="用途说明")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        {"comment": "会议参会人预制模板"},
    )


class PmwbMeetingAgenda(Base):
    """会议议题表（每个议题记录商讨结论与分工说明）。"""

    __tablename__ = "pmwb_meeting_agenda"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    meeting_id = Column(Integer, ForeignKey("pmwb_meeting.id"), nullable=False, comment="关联会议ID")
    seq = Column(Integer, default=1, comment="议题序号（用于排序）")
    topic = Column(String(255), nullable=False, comment="议题标题")
    conclusion = Column(Text, comment="商讨结论")
    division = Column(Text, comment="分工说明")
    background = Column(Text, comment="议题背景说明")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_agenda_meeting_id", "meeting_id"),
        {"comment": "会议议题表"},
    )


class PmwbMeetingAttendee(Base):
    """会议参会人表。"""

    __tablename__ = "pmwb_meeting_attendee"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    meeting_id = Column(Integer, ForeignKey("pmwb_meeting.id"), nullable=False, comment="关联会议ID")
    name = Column(String(64), nullable=False, comment="参会人姓名")
    email = Column(String(128), comment="邮箱")
    dept = Column(String(128), comment="部门")
    is_required = Column(Integer, default=1, comment="是否必须参加")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = ({"comment": "会议参会人表"},)


class PmwbMeetingAction(Base):
    """会议行动项表。"""

    __tablename__ = "pmwb_meeting_action"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    meeting_id = Column(Integer, ForeignKey("pmwb_meeting.id"), nullable=False, comment="关联会议ID")
    content = Column(Text, nullable=False, comment="行动项内容")
    title = Column(String(256), comment="行动项标题（独立标题；为空时前端回退显示 content）")
    owner = Column(String(512), comment="负责人(多选,逗号分隔)")
    due_date = Column(Date, comment="截止日期")
    status = Column(String(32), default="pending", comment="状态")
    category = Column(
        String(64),
        comment="待办分类（对应 pmwb_todo.category）：requirement/ticket/operation/meeting/study/other",
    )
    template = Column(String(128), comment="Obsidian 待办模板名（仅元数据标签，如 个人普通待办模板）")
    related_todo_id = Column(Integer, comment="关联 pmwb_todo.id")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_action_meeting_id", "meeting_id"),
        {"comment": "会议行动项表"},
    )


class PmwbBusinessDomain(Base):
    """业务领域字典表 — 需求/工单/会议/运营工单/知识库的统一业务关联维度。

    层级设计：
    - 一级（parent_id=NULL）：业务大类，如「商客业务」「政企业务」「系统平台」
    - 二级（parent_id=一级ID）：细分业务领域，如「一网通宽带」「FTTO」「安防」
    - 通过 self-referencing 关系支持前端树形选择器和管理页面。
    """

    __tablename__ = "pmwb_business_domain"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    domain_code = Column(String(64), nullable=False, unique=True, comment="业务线编码，如 ftto, group-sms")
    domain_name = Column(String(128), nullable=False, comment="业务线中文名")
    domain_group = Column(String(64), nullable=False, default="政企业务", comment="业务大类：商客业务/政企业务/系统平台/公共能力/通用")
    vault_path = Column(String(512), comment="对应 Obsidian vault 内相对目录路径")
    match_keywords = Column(String(512), comment="分类关键词（逗号分隔）；用于将扁平笔记按文件名/标题归入该细分业务，vault 反向同步时匹配")
    parent_id = Column(Integer, ForeignKey("pmwb_business_domain.id"), nullable=True, comment="父领域ID（NULL=一级大类）")
    description = Column(Text, comment="业务领域描述/说明")
    sort_order = Column(Integer, default=0, comment="排序号")
    enabled = Column(Boolean, default=True, comment="是否启用")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    # 自引用关系
    parent = relationship("PmwbBusinessDomain", remote_side=[id], backref="children")

    __table_args__ = (
        Index("idx_bd_group", "domain_group"),
        Index("idx_bd_parent", "parent_id"),
        {"comment": "业务领域字典表"},
    )


class PmwbKnowledgeItem(Base):
    """知识库条目索引表。"""

    __tablename__ = "pmwb_knowledge_item"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    item_id = Column(String(64), nullable=False, unique=True, comment="知识条目编号")
    title = Column(String(255), nullable=False, comment="标题")
    category = Column(
        String(64),
        nullable=False,
        comment="分类：product/operation/requirement/meeting/personal/study",
    )
    sub_category = Column(String(128), comment="子分类")
    tags = Column(String(512), comment="标签，逗号分隔")
    obsidian_path = Column(String(512), nullable=False, comment="Obsidian 文件路径")
    source_type = Column(
        String(64),
        comment="来源类型：requirement/ticket/operation/meeting/manual",
    )
    source_id = Column(String(64), comment="来源对象ID")
    domain_code = Column(String(64), comment="关联业务领域编码")
    note_type = Column(
        String(16),
        default="sub",
        server_default="sub",
        comment="笔记类型：main(业务知识主笔记)/sub(子笔记/过程性内容)。系统自动保活每领域的唯一 main 笔记",
    )
    summary = Column(Text, comment="摘要")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_knowledge_category", "category"),
        Index("idx_knowledge_source", "source_type", "source_id"),
        Index("idx_knowledge_domain", "domain_code"),
        Index("idx_knowledge_domain_type", "domain_code", "note_type"),
        {"comment": "知识库条目索引表"},
    )


class PmwbKnowledgeLink(Base):
    """知识笔记与过程性对象多对多关联表。"""

    __tablename__ = "pmwb_knowledge_link"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    knowledge_item_id = Column(
        Integer,
        ForeignKey("pmwb_knowledge_item.id", ondelete="CASCADE"),
        nullable=False,
        comment="关联知识条目索引ID（指向 pmwb_knowledge_item.id）",
    )
    source_type = Column(String(64), nullable=False, comment="关联对象类型：requirement/ticket/operation/meeting/deliverable/key_work")
    source_id = Column(String(255), nullable=False, comment="关联对象业务ID（req_id / 工单id / 会议id / 运营id 等）")
    link_type = Column(String(32), default="main", comment="链接类型：main(主笔记)/sub(子笔记)/deliverable(交付物)")
    domain_code = Column(String(64), comment="冗余领域编码，便于按领域查询")
    note = Column(Text, comment="关联说明（如：本次工单修复了该规则下的异常）")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )
    # kc4-1：业务事件语义扩展，支撑业务时间线(kc4-3)与主笔记 §8 变更轨迹自动生成
    event_type = Column(
        String(64),
        nullable=True,
        comment="业务事件类型：requirement/meeting/operation/deliverable/rule/key_work/manual 等",
    )
    event_date = Column(Date, nullable=True, comment="业务发生日期(naive date)，存量用 created_at 日期回填")
    summary = Column(Text, nullable=True, comment="事件一句话摘要，如「需求#123 上线：一网通宽带新增 FTTR 融合包」")

    __table_args__ = (
        Index("idx_kl_item_source", "knowledge_item_id", "source_type", "source_id", unique=True),
        Index("idx_kl_source", "source_type", "source_id"),
        Index("idx_kl_domain", "domain_code"),
        Index("idx_kl_event_date", "event_date"),
        {"comment": "知识笔记与过程性对象多对多关联表"},
    )


class PmwbRequirementEvaluation(Base):
    """需求团队评估记录表（可自由增删改的清单）。

    首次打开某需求时，会从只读来源 sent_emails 自动播种出可编辑的评估记录；
    之后产品经理可新增/修改/删除任意一条。sent_email_id 仅用于溯源，
    手动新增的记录 sent_email_id 为 NULL。
    """

    __tablename__ = "pmwb_requirement_evaluation"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID（评估记录自身标识）")
    sent_email_id = Column(
        Integer, nullable=True, unique=True, comment="溯源：关联 sent_emails.id；手动新增记录为 NULL"
    )
    req_id = Column(String(255), comment="需求编号，冗余便于查询")
    req_name = Column(String(255), comment="需求名称（冗余，便于展示/催办）")
    proposer = Column(String(64), comment="提出人（冗余，便于催办）")
    send_datetime = Column(String(255), comment="邮件发送时间（溯源展示用）")
    sa_name = Column(String(64), comment="评估SA/团队负责人")
    system_name = Column(String(255), comment="负责系统")
    workload = Column(Numeric(10, 2), comment="工作量评估(人天)")
    review_workload = Column(Numeric(10, 2), comment="复核工作量(人天)")
    opinion = Column(Text, comment="评估意见登记")
    dev_ticket_no = Column(String(255), comment="开发单号")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_eval_req_id", "req_id"),
        {"comment": "需求团队评估扩展表"},
    )


class SentEmail(Base):
    """需求来源表（插件抓取的邮件记录 + 工作台手工新建的记录）。

    历史语义：只由 Chrome 插件写邮件行，是需求宇宙的唯一数据源。
    2026-10-12 起新增手工新建能力：`origin='manual'` 的行为老大在工作台
    「需求与交付」页手工录入（插件未抓到的漏采需求 / 会议口头交办类需求），
    与插件行共用同一张表，从而沿用「需求宇宙 = sent_emails 去重 req_id」
    这一全局唯一口径（列表/统计/任务中心/看板/AI问答/知识沉淀自动生效）。
    """

    __tablename__ = "sent_emails"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(255), comment="需求编号")
    req_name = Column(String(500), comment="需求名称")
    proposer = Column(String(255), comment="提出人")
    propose_time = Column(String(255), comment="提出时间")
    background = Column(Text, comment="需求背景及目标")
    description = Column(Text, comment="需求描述")
    clarification = Column(Text, comment="需求澄清")
    system_name = Column(String(255), comment="系统")
    sa_name = Column(String(255), comment="SA")
    send_datetime = Column(String(64), comment="邮件发送日期")
    created_at = Column(DateTime, default=now_cn, comment="写入时间")
    workload = Column(Numeric(10, 2), comment="工作量")
    is_involved = Column(Integer, default=1, comment="是否涉及开发(0:否,1:是)")
    dev_ticket_no = Column(String(255), comment="开发单号")
    involve_dev = Column(String(10), default="是", comment="涉及开发")
    origin = Column(
        String(16),
        nullable=False,
        default="plugin",
        server_default="plugin",
        comment="来源：plugin(浏览器插件抓取的邮件) / manual(工作台手工新建)",
    )

    __table_args__ = (
        Index("ix_sent_emails_req_id", "req_id"),
        {"comment": "需求来源记录（插件邮件 + 手工新建）"},
    )


class EmailRecord(Base):
    """统一邮件发送记录表（已有表 email_records）。"""

    __tablename__ = "email_records"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(255), comment="需求编号")
    req_name = Column(String(500), comment="需求名称")
    # 邮件督办记录统一化（2026-09-17）：稳定关联具体工单/业务对象，替代仅 req_id 的松散关联
    ref_type = Column(String(64), comment="关联模块类型(operation/research/meeting_action/meeting/requirement/task_center/keywork/active_optimization/work_report/plugin)")
    ref_id = Column(String(255), comment="关联业务主键/编号(issue_no/req_no/action_id 等)")
    email_type = Column(String(255), comment="邮件类型")
    recipient = Column(Text, comment="收件人邮箱（逗号分隔，多个邮箱可能超长）")
    recipient_name = Column(Text, comment="收件人姓名（逗号分隔，可能超长）")
    subject = Column(Text, comment="邮件主题（完整，不截断）")
    content = Column(Text, comment="邮件正文")
    send_status = Column(String(255), comment="发送状态")
    error_msg = Column(Text, comment="错误信息")
    source = Column(String(255), comment="来源系统")
    sender = Column(String(255), comment="发送人")
    created_at = Column(DateTime, default=now_cn, comment="发送时间")

    __table_args__ = (
        Index("idx_email_record_req_id", "req_id"),
        Index("idx_email_record_ref", "ref_type", "ref_id"),
        {"comment": "邮件发送记录"},
    )


class SaInfo(Base):
    """SA 收件人信息表（原 2525 中继的 sa_info，现由 PMWB 统一托管）。"""

    __tablename__ = "sa_info"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    sa_name = Column(String(255), nullable=False, comment="SA姓名")
    system_name = Column(String(255), default=None, comment="系统名称")
    email = Column(String(255), nullable=False, comment="邮箱")
    wechat_nickname = Column(String(255), default=None, comment="微信昵称")
    role_hint = Column(String(64), default=None, comment="人员中台身份(如SA/产品经理)；空=手工联系人")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = (
        Index("uk_sa_info_system", "sa_name", "system_name"),
        {"comment": "SA收件人信息表"},
    )


# ===========================================================================
# 重点工作模块（KeyWork）：总部试点 / 年度任务 / 每人一件事（专题工作） 三类合一
# ===========================================================================
class PmwbKeyWork(Base):
    """重点工作主表（三类共用：总部试点/年度任务/每人一件事（专题工作），由 category 区分）。"""

    __tablename__ = "pmwb_key_work"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    work_no = Column(String(64), nullable=False, unique=True, comment="重点工作编号 KW-YYYYMMDD-XXX")
    category = Column(
        Enum("hq_pilot", "annual_task", "special_topic", name="kw_category"),
        nullable=False,
        default="annual_task",
        comment="分类：总部试点/年度任务/每人一件事（专题工作）",
    )
    domain_code = Column(String(64), comment="关联业务领域编码")
    title = Column(String(500), nullable=False, comment="工作标题")
    background = Column(Text, comment="工作背景")
    current_status = Column(Text, comment="现状说明")
    content = Column(Text, comment="工作内容")
    work_value = Column(Text, comment="工作价值/收益")
    owner = Column(String(128), comment="牵头人/负责人")
    priority = Column(
        Enum("P0", "P1", "P2", "P3", name="kw_priority"),
        default="P2",
        comment="优先级",
    )
    # 见 status_registry: keywork（String(32)，新增状态零迁移）
    status = Column(String(32), default="planning", comment="生命周期状态（见 status_registry: keywork）")
    planned_finish_date = Column(Date, comment="计划完成时间")
    progress = Column(Integer, default=0, comment="进度百分比 0-100")
    acceptance_criteria = Column(Text, comment="验收标准(JSON数组)")

    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    goals = relationship(
        "PmwbKeyWorkGoal",
        backref="key_work",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="PmwbKeyWorkGoal.seq",
    )
    milestones = relationship(
        "PmwbKeyWorkMilestone",
        backref="key_work",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="PmwbKeyWorkMilestone.seq",
    )
    members = relationship(
        "PmwbKeyWorkMember",
        backref="key_work",
        lazy="selectin",
        cascade="all, delete-orphan",
    )
    monthly_plans = relationship(
        "PmwbKeyWorkMonthlyPlan",
        backref="key_work",
        lazy="selectin",
        cascade="all, delete-orphan",
    )
    weekly_plans = relationship(
        "PmwbKeyWorkWeeklyPlan",
        backref="key_work",
        lazy="selectin",
        cascade="all, delete-orphan",
    )
    progresses = relationship(
        "PmwbKeyWorkProgress",
        backref="key_work",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="PmwbKeyWorkProgress.record_date.desc()",
    )
    member_tasks = relationship(
        "PmwbKeyWorkMemberTask",
        backref="key_work",
        lazy="selectin",
        cascade="all, delete-orphan",
    )
    deliverables = relationship(
        "PmwbKeyWorkDeliverable",
        backref="key_work",
        lazy="selectin",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("idx_kw_category", "category"),
        Index("idx_kw_status", "status"),
        Index("idx_kw_owner", "owner"),
        {"comment": "重点工作主表"},
    )


class PmwbKeyWorkGoal(Base):
    """重点工作目标指标表。"""

    __tablename__ = "pmwb_key_work_goal"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    seq = Column(Integer, default=1, comment="指标序号")
    indicator = Column(String(255), comment="指标名称")
    target_value = Column(String(255), comment="目标值")
    current_value = Column(String(255), comment="当前值")
    unit = Column(String(32), comment="单位")
    description = Column(Text, comment="说明")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_kwg_kw_id", "key_work_id"),
        {"comment": "重点工作目标指标表"},
    )


class PmwbKeyWorkMilestone(Base):
    """重点工作里程碑表。"""

    __tablename__ = "pmwb_key_work_milestone"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    seq = Column(Integer, default=1, comment="序号")
    name = Column(String(255), nullable=False, comment="里程碑名称")
    due_date = Column(Date, comment="计划完成日期")
    # 见 status_registry: keywork_ms（String(32)，新增状态零迁移）
    status = Column(String(32), default="not_started", comment="状态（见 status_registry: keywork_ms）")
    note = Column(Text, comment="说明")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_kwm_kw_id", "key_work_id"),
        {"comment": "重点工作里程碑表"},
    )


class PmwbKeyWorkMember(Base):
    """重点工作团队成员及分工表。"""

    __tablename__ = "pmwb_key_work_member"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    name = Column(String(64), nullable=False, comment="成员姓名")
    role = Column(String(128), comment="角色")
    division_desc = Column(Text, comment="分工说明")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_kwmbr_kw_id", "key_work_id"),
        {"comment": "重点工作团队成员及分工表"},
    )


class PmwbKeyWorkMonthlyPlan(Base):
    """重点工作月度计划表。"""

    __tablename__ = "pmwb_key_work_monthly_plan"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    month = Column(String(7), nullable=False, comment="月份 YYYY-MM")
    task_date = Column(Date, comment="创建日期")
    title = Column(String(500), comment="任务标题")
    content = Column(Text, comment="任务描述")
    assignee = Column(String(64), comment="责任人")
    due_date = Column(Date, comment="计划完成日期")
    # 见 status_registry: keywork_plan（String(32)，新增状态零迁移）
    status = Column(String(32), default="not_started", comment="状态（见 status_registry: keywork_plan）")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_kwmp_kw_id", "key_work_id"),
        Index("idx_kwmp_month", "month"),
        {"comment": "重点工作月度计划表"},
    )


class PmwbKeyWorkWeeklyPlan(Base):
    """重点工作周计划表。"""

    __tablename__ = "pmwb_key_work_weekly_plan"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    week = Column(String(10), comment="周次 YYYY-Www（界面不再录入，由系统按创建日期自动推算）")
    task_date = Column(Date, comment="创建日期")
    title = Column(String(500), comment="任务标题")
    content = Column(Text, comment="任务描述")
    assignee = Column(String(64), comment="责任人")
    due_date = Column(Date, comment="计划完成日期")
    # 见 status_registry: keywork_plan（String(32)，新增状态零迁移）
    status = Column(String(32), default="not_started", comment="状态（见 status_registry: keywork_plan）")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_kwwp_kw_id", "key_work_id"),
        Index("idx_kwwp_week", "week"),
        {"comment": "重点工作周计划表"},
    )


class PmwbKeyWorkMailImportRun(Base):
    """周反馈邮件导入运行记录。

    既是「上次收口日」的唯一来源（页面默认区间 = 上一次 until），
    也是每次导入的可追溯凭据：谁在什么时候把哪个区间的邮件导成了什么。
    """

    __tablename__ = "pmwb_key_work_mail_import_run"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    since_date = Column(Date, nullable=False, comment="处理区间起（邮件发送日期）")
    until_date = Column(Date, nullable=False, comment="处理区间止")
    mail_count = Column(Integer, default=0, comment="解析邮件封数")
    status_count = Column(Integer, default=0, comment="状态更新项数")
    note_count = Column(Integer, default=0, comment="备注更新项数")
    add_count = Column(Integer, default=0, comment="新增计划/待办条数")
    doubt_count = Column(Integer, default=0, comment="存疑条数")
    skipped_count = Column(Integer, default=0, comment="跳过条数（取消勾选+幂等跳过）")
    detail = Column(Text, comment="执行明细 JSON")
    operator = Column(String(64), comment="操作人")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = (
        Index("idx_kwmir_until", "until_date"),
        {"comment": "重点工作周反馈邮件导入运行记录"},
    )


class PmwbKeyWorkProgress(Base):
    """重点工作进展日志表。"""

    __tablename__ = "pmwb_key_work_progress"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    record_date = Column(Date, comment="进展日期")
    reporter = Column(String(64), comment="汇报人")
    content = Column(Text, comment="进展内容")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_kwp_kw_id", "key_work_id"),
        {"comment": "重点工作进展日志表"},
    )


class PmwbKeyWorkMemberTask(Base):
    """重点工作成员待办表（模块内专属，不复用全局 pmwb_todo）。"""

    __tablename__ = "pmwb_key_work_member_task"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    title = Column(String(500), nullable=False, comment="待办标题")
    assignee = Column(String(512), comment="负责人(成员姓名,多选,逗号分隔)")
    due_date = Column(Date, comment="截止日期")
    # 见 status_registry: keywork_task（String(32)，新增状态零迁移）
    status = Column(String(32), default="not_started", comment="状态（见 status_registry: keywork_task）")
    link_type = Column(
        Enum("none", "milestone", "monthly_plan", "weekly_plan", name="kw_task_link"),
        default="none",
        comment="关联对象类型",
    )
    link_id = Column(Integer, comment="关联对象ID")
    note = Column(Text, comment="备注")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_kwt_kw_id", "key_work_id"),
        Index("idx_kwt_assignee", "assignee"),
        Index("idx_kwt_due", "due_date"),
        {"comment": "重点工作成员待办表"},
    )


class PmwbKeyWorkDeliverable(Base):
    """重点工作交付物表（DB 存元数据，文件落 Obsidian vault）。"""

    __tablename__ = "pmwb_key_work_deliverable"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    deliverable_type = Column(
        Enum("doc", "report", "data", "code", "other", name="kw_deliverable_type"),
        default="other",
        comment="交付物类型",
    )
    file_name = Column(String(255), nullable=False, comment="文件名")
    original_name = Column(String(255), comment="原始文件名")
    file_size = Column(Integer, comment="文件大小(字节)")
    file_type = Column(String(64), comment="文件类型")
    obsidian_path = Column(String(512), comment="Obsidian归档完整路径")
    local_path = Column(String(512), comment="本地路径")
    source = Column(String(32), default="upload", comment="来源")
    source_url = Column(String(1024), comment="来源URL")
    note = Column(Text, comment="备注")
    uploaded_by = Column(String(64), comment="上传人")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = (
        Index("idx_kwd_kw_id", "key_work_id"),
        {"comment": "重点工作交付物表"},
    )


class PmwbKeyWorkWeeklyFeedback(Base):
    """重点工作周反馈表（责任人每周增量反馈台账）。

    source 区分采集通道：manual（手动录入）/ email（邮件回复解析）/ link（内网提交页）。
    item_updates 记录本次反馈对月/周计划、成员待办的状态更新明细（JSON 字符串）：
    [{"type": "monthly|weekly|task", "id": 3, "status": "completed"}, ...]
    """

    __tablename__ = "pmwb_key_work_weekly_feedback"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    key_work_id = Column(Integer, ForeignKey("pmwb_key_work.id"), nullable=False, comment="关联重点工作ID")
    week = Column(String(10), nullable=False, comment="周次 YYYY-Www")
    assignee = Column(String(64), nullable=False, comment="责任人")
    source = Column(String(16), default="manual", comment="来源: manual/email/link")
    feedback_date = Column(Date, default=date.today, comment="反馈日期")
    done_summary = Column(Text, comment="本周完成")
    next_summary = Column(Text, comment="下周计划")
    risk_note = Column(Text, comment="风险/求助")
    progress = Column(Integer, default=None, comment="该责任人进度% 0-100")
    item_updates = Column(Text, comment="子项状态更新明细 JSON")
    status = Column(String(16), default="submitted", comment="状态: submitted/confirmed")
    raw_text = Column(Text, comment="原始反馈全文（邮件原文等）")
    monthly_summary = Column(Text, comment="本月月总结（月底周）")
    next_month_summary = Column(Text, comment="下月重点/下月月计划草案（月底周）")
    member_task_notes = Column(Text, comment="成员任务进展说明 JSON [{task_id, note, status}]")
    deliverable_ids = Column(Text, comment="本次反馈关联交付物ID列表 JSON")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_kwwf_kw_week", "key_work_id", "week"),
        Index("idx_kwwf_assignee", "assignee"),
        {"comment": "重点工作周反馈表"},
    )


class PmwbSqlScript(Base):
    """SQL脚本库：归档常用业务统计脚本。

    每条脚本记录说明、SQL 文本、创建时间，以及结构化的输出字段样例清单。
    output_fields 以 JSON 字符串存储：[{"name": 字段名, "type": 类型, "desc": 说明}, ...]
    """

    __tablename__ = "pmwb_sql_script"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    script_no = Column(String(64), nullable=False, unique=True, comment="脚本编号 SQL-YYYYMMDD-XXX")
    title = Column(String(500), nullable=False, comment="脚本说明/名称")
    category = Column(String(64), comment="业务线/分类（可空，允许自定义）")
    domain_code = Column(String(64), comment="关联业务领域编码，纳入领域体系与知识检索")
    description = Column(Text, comment="补充说明")
    sql_text = Column(Text, nullable=False, comment="SQL 文本")
    output_fields = Column(Text, comment="输出字段样例(JSON数组: name/type/desc)")

    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_sql_category", "category"),
        Index("idx_sql_domain", "domain_code"),
        {"comment": "SQL脚本库表"},
    )


# ===========================================================================
# 基础数据：组织 + 人员主数据（全站选人组件统一数据源）
# ===========================================================================
class PmwbOrg(Base):
    """组织/团队表（选人下拉的分组维度）。"""

    __tablename__ = "pmwb_org"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    name = Column(String(128), nullable=False, unique=True, comment="组织/团队名称")
    sort = Column(Integer, default=0, comment="排序号（小的在前）")
    enabled = Column(Boolean, default=True, nullable=False, comment="是否启用")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    staffs = relationship(
        "PmwbStaff",
        back_populates="org",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="PmwbStaff.sort",
    )

    __table_args__ = ({"comment": "基础数据-组织表"},)


class PmwbStaff(Base):
    """人员主数据表（全站责任人/负责人/参会人等选人字段统一数据源）。"""

    __tablename__ = "pmwb_staff"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    name = Column(String(64), nullable=False, comment="姓名")
    org_id = Column(
        Integer,
        ForeignKey("pmwb_org.id", ondelete="CASCADE"),
        nullable=False,
        comment="所属组织ID",
    )
    email = Column(String(255), comment="邮箱（可空）")
    phone = Column(String(64), comment="电话（可空）")
    role_hint = Column(String(128), comment="角色/职责备注（可空）")
    sort = Column(Integer, default=0, comment="排序号（小的在前）")
    enabled = Column(Boolean, default=True, nullable=False, comment="是否启用")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    org = relationship("PmwbOrg", back_populates="staffs")

    __table_args__ = (
        UniqueConstraint("name", "org_id", name="uk_staff_name_org"),
        Index("idx_staff_org", "org_id"),
        {"comment": "基础数据-人员表"},
    )


class PmwbWorkReport(Base):
    """AI 工作总结报告表（日报/周报/月报/自定义）。"""

    __tablename__ = "pmwb_work_report"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    report_type = Column(
        String(20),
        nullable=False,
        default="daily",
        comment="类型: daily(日报)/weekly(周报)/monthly(月报)/custom(自定义)",
    )
    title = Column(String(255), comment="报告标题")
    content = Column(Text, comment="报告正文(Markdown)")
    date_start = Column(Date, comment="统计起始日期")
    date_end = Column(Date, comment="统计结束日期")
    status = Column(
        String(20),
        default="draft",
        comment="状态: draft(草稿)/finalized(已定稿)/sent(已发送)",
    )
    recipient = Column(Text, comment="收件人邮箱(逗号分隔)")
    cc = Column(Text, comment="抄送邮箱(逗号分隔)")
    error_msg = Column(Text, comment="发送/归档错误信息")
    obsidian_path = Column(String(512), comment="定稿后归档到 Obsidian Vault 的相对路径")
    finalized_at = Column(DateTime, comment="定稿时间")
    sent_at = Column(DateTime, comment="发送时间")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )
    # 报告生成来源（与迁移 20260809000003 对齐；to_out/send_report 会读写）
    gen_used_llm = Column(
        Integer, nullable=True, server_default="0", comment="是否由大模型生成(0/1)"
    )
    gen_model = Column(String(255), nullable=True, comment="生成所用模型/提供方名")
    gen_notice = Column(Text, nullable=True, comment="生成说明（如不可用原因）")
    gen_stage = Column(
        String(40), nullable=True, comment="异步生成阶段: collecting/llm/assembling/done"
    )
    gen_error_msg = Column(Text, nullable=True, comment="异步生成失败原因")

    __table_args__ = (
        Index("ix_work_report_status", "status"),
        Index("ix_work_report_type", "report_type"),
        {"comment": "AI 工作总结报告表"},
    )


class PmwbLlmProvider(Base):
    """底层大模型提供方注册表（多模型管理：Kimi/混元/DeepSeek/OpenAI兼容等）。"""

    __tablename__ = "pmwb_llm_provider"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    name = Column(String(128), nullable=False, comment="显示名称，如 默认Kimi / 腾讯混元")
    provider_type = Column(
        String(32),
        nullable=False,
        default="openai",
        comment="类型: kimi/hunyuan/tokenhub/openai/deepseek/ollama/custom",
    )
    base_url = Column(String(512), nullable=False, comment="API Base URL（OpenAI 兼容 chat/completions 前缀）")
    model = Column(String(128), nullable=False, comment="模型名，如 kimi-k2.6 / hunyuan-turbos-latest / hy3")
    api_key = Column(Text, comment="API Key（混淆存储，接口脱敏）")
    temperature = Column(Float, default=0.3, comment="采样温度")
    max_tokens = Column(Integer, default=4096, comment="单次生成最大 token")
    timeout = Column(Integer, default=120, comment="请求超时(秒)")
    is_enabled = Column(Integer, default=1, comment="是否启用(0/1)")
    is_default = Column(Integer, default=0, comment="是否主用(0/1)，同一时刻至多一个")
    priority = Column(Integer, default=0, comment="fallback 优先级，越小越优先")
    last_error = Column(Text, comment="最近一次连通性探测错误（便于页面反馈）")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(
        DateTime,
        default=now_cn,
        onupdate=now_cn,
        comment="更新时间",
    )

    __table_args__ = (
        Index("ix_llm_provider_default", "is_default"),
        {"comment": "底层大模型提供方注册表"},
    )


class PmwbMaterialCategory(Base):
    """业务资料库 - 材料分类树（两级，支持增删改与启停）。"""

    __tablename__ = "pmwb_material_category"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    code = Column(String(64), nullable=False, unique=True, comment="分类编码，全局唯一")
    name = Column(String(128), nullable=False, comment="分类名称")
    parent_id = Column(
        Integer,
        ForeignKey("pmwb_material_category.id"),
        nullable=True,
        comment="父分类ID，空表示一级分类",
    )
    sort_order = Column(Integer, default=0, comment="排序号，越小越靠前")
    enabled = Column(Boolean, default=True, comment="是否启用，停用后不出现在下拉但保留历史归属")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        Index("ix_mat_cat_parent", "parent_id"),
        {"comment": "业务资料库材料分类树"},
    )


class PmwbRequirementCategory(Base):
    """需求分类字典（平铺一级，支持增删改与启停）。

    唯一真相源：需求工单（pmwb_requirement_ext.category）以本表 name 为准，
    随本表增删改而变化——禁在别处另存一份分类枚举（PmwbVendorTeam 教训）。
    分类值直接落中文名，无 code 列，分析与展示零转译。
    """

    __tablename__ = "pmwb_requirement_category"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    name = Column(String(64), nullable=False, unique=True, comment="分类名称，即工单落库值")
    sort_order = Column(Integer, default=0, comment="排序号，越小越靠前")
    enabled = Column(Boolean, default=True, comment="是否启用，停用后不出现在下拉但存量工单保留展示")
    remark = Column(String(255), comment="用途说明，便于后续维护")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        {"comment": "需求分类字典"},
    )


class PmwbMaterial(Base):
    """业务资料库 - 统一材料索引。

    只登记指针、不搬迁物理文件：汇聚时记录来源与相对路径，
    下载/预览时按 storage_root + rel_path 还原绝对路径。
    """

    __tablename__ = "pmwb_material"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")

    category_id = Column(
        Integer,
        ForeignKey("pmwb_material_category.id"),
        nullable=True,
        comment="所属分类ID",
    )
    domain_code = Column(String(64), comment="业务领域编码，复用 pmwb_business_domain")

    source_type = Column(
        String(64),
        nullable=False,
        comment="来源类型: operation_issue/research_issue/requirement/"
        "dev_deliverable/keywork_deliverable/req_manual/manual_upload",
    )
    source_id = Column(String(255), comment="来源业务对象ID（运营工单id / req_id / 重点工作id）")
    source_no = Column(String(128), comment="冗余来源单号（issue_no / req_id），供搜索与展示")
    source_title = Column(String(500), comment="冗余来源标题，避免列表页N次联表")

    file_name = Column(String(500), nullable=False, comment="原始文件名（展示与搜索用）")
    stored_name = Column(String(500), nullable=False, comment="落盘文件名（UUID前缀防覆盖）")
    storage_root = Column(String(16), default="uploads", comment="存储根: uploads / vault")
    rel_path = Column(String(1024), nullable=False, comment="相对 storage_root 的路径")
    rel_path_hash = Column(
        String(64),
        nullable=False,
        comment="rel_path 的 sha256 十六进制，用于唯一约束（MySQL utf8mb4 索引 3072 字节限制）",
    )
    file_size = Column(Integer, comment="文件大小(字节)")
    file_ext = Column(String(32), comment="扩展名小写，如 xlsx")
    file_type = Column(String(128), comment="MIME 类型")

    origin = Column(String(32), default="manual", comment="来源方式: manual 手工上传 / auto 汇聚登记")
    uploaded_by = Column(String(64), comment="上传人")
    note = Column(Text, comment="备注，参与模糊搜索")
    tags = Column(String(512), comment="标签，逗号分隔")
    download_count = Column(Integer, default=0, comment="下载次数")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        Index("idx_mat_source", "source_type", "source_id"),
        Index("idx_mat_category", "category_id"),
        Index("idx_mat_domain", "domain_code"),
        Index("idx_mat_ext", "file_ext"),
        UniqueConstraint("source_type", "source_id", "rel_path_hash", name="uk_mat_dedup"),
        {"comment": "业务资料库统一材料索引表"},
    )


class PmwbHighLevelTrack(Base):
    """高级别工单跟踪表（任务中心「高级别工单」子模块，2026-10-15）。

    设计铁律：**只存跟踪态，不复制工单本体**。
    标题/负责人/截止/状态等一律实时回读各来源表（services/task_center.py 的 collector），
    本表仅承载「本地跟踪语义」：是否高级别、判定来源、人工锁定/提级/移除、
    跟踪态流转、督办次数、首次/最近命中时间。

    唯一锚点 (source, source_id)，与任务中心 task_id（`source:source_id`）同构：
    key_work 子项 source_id 形如 `task-12` / `milestone-3`。

    track_status 取值见 constants/status_registry.py::_HIGH_LEVEL_TRACK（域 key=high_level_track）。
    """

    __tablename__ = "pmwb_high_level_track"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    source = Column(String(32), nullable=False, comment="任务来源（schemas/task_center.TASK_SOURCES）")
    source_id = Column(String(64), nullable=False, comment="源表主键/复合键（key_work 形如 task-12）")

    is_high = Column(Integer, nullable=False, default=0, comment="当前是否高级别（规则+人工合成）")
    judge_reason = Column(String(255), comment="判定来源：R1:P0 / R2:overdue:P2:12d / R3:inherit:.. / R4:lock")
    level_code = Column(String(8), comment="命中级别码 P0/P1/P2")

    manual_override = Column(String(16), comment="人工覆盖：lock 锁定 / escalate 提级 / dismiss 移出 / NULL 无")
    track_status = Column(
        String(32), nullable=False, default="open",
        comment="跟踪态（见 status_registry: high_level_track）",
    )

    urge_count = Column(Integer, nullable=False, default=0, comment="累计督办次数")
    last_urged_at = Column(DateTime, comment="最近一次督办时间")

    first_seen_at = Column(DateTime, nullable=False, default=now_cn, comment="首次纳入时间")
    last_seen_at = Column(DateTime, nullable=False, default=now_cn, comment="最近一次采集命中时间")
    first_overdue_at = Column(Date, comment="首次超期日期（用于超期天数展示）")
    resolved_at = Column(DateTime, comment="自动/人工闭环时间")
    removed_at = Column(DateTime, comment="源工单消失/人工移出时间")

    operator = Column(String(64), comment="最近操作人（留痕）")
    created_at = Column(DateTime, nullable=False, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        UniqueConstraint("source", "source_id", name="uk_hl_source"),
        Index("idx_hl_pool", "is_high", "track_status"),
        Index("idx_hl_status", "track_status"),
        Index("idx_hl_seen", "last_seen_at"),
        Index("idx_hl_override", "manual_override"),
        {"comment": "高级别工单跟踪表（仅存跟踪态，不复制工单本体）"},
    )


class PmwbSensitiveReqTrack(Base):
    """敏感需求跟踪表（需求与交付「敏感需求跟踪」子模块，2026-10-25）。

    设计铁律与 pmwb_high_level_track 同构：**只存跟踪态，不复制需求本体**。
    需求名称/优先级/上线要求时间/跟踪状态等一律实时回读
    sent_emails + pmwb_requirement_ext（services/sensitive_req.py）。

    唯一锚点 req_id（对应 pmwb_requirement_ext.req_id）。
    ⚠ 上线要求时间（倒排终点）权威源 = pmwb_requirement_ext.version_required_date
    （老大 2026-10-25 拍板），本表**不另存 deadline 字段**，杜绝第二真相源。

    track_status 取值见 constants/status_registry.py::_SENSITIVE_REQ_TRACK
    （域 key=sensitive_req_track）。
    """

    __tablename__ = "pmwb_sensitive_req_track"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="需求编号，对应 pmwb_requirement_ext.req_id")

    is_sensitive = Column(Integer, nullable=False, default=1, comment="当前是否敏感（规则+人工合成）")
    judge_reason = Column(String(255), comment="判定来源：R1:P0 / R1:集团需求 / R4:lock / R4:dismiss")
    level_code = Column(String(8), comment="命中级别码 P0/P1（自由文本时为空）")

    manual_override = Column(String(16), comment="人工覆盖：lock 锁定 / dismiss 移出 / NULL 无")
    track_status = Column(
        String(32), nullable=False, default="active",
        comment="跟踪态（见 status_registry: sensitive_req_track）",
    )

    urge_count = Column(Integer, nullable=False, default=0, comment="累计督办次数")
    last_urged_at = Column(DateTime, comment="最近一次督办时间")

    first_seen_at = Column(DateTime, nullable=False, default=now_cn, comment="首次纳入时间")
    last_seen_at = Column(DateTime, nullable=False, default=now_cn, comment="最近一次采集命中时间")
    first_overdue_at = Column(Date, comment="首次超期日期（首个里程碑超期日）")
    resolved_at = Column(DateTime, comment="自动/人工闭环时间")
    removed_at = Column(DateTime, comment="源需求消失/人工移出时间")

    operator = Column(String(64), comment="最近操作人（留痕）")
    created_at = Column(DateTime, nullable=False, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        UniqueConstraint("req_id", name="uk_sr_req"),
        Index("idx_sr_pool", "is_sensitive", "track_status"),
        Index("idx_sr_status", "track_status"),
        Index("idx_sr_seen", "last_seen_at"),
        {"comment": "敏感需求跟踪表（仅存跟踪态，不复制需求本体）"},
    )


class PmwbSensitiveReqMilestone(Base):
    """敏感需求倒排里程碑表（需求×团队×阶段 粒度，2026-10-25）。

    管控粒度（老大 2026-10-25 拍板）：**需求 × 团队 × 阶段**，
    每个团队对敏感需求的 5 个阶段（评估/方案/开发/测试/上线交付）
    各有独立的计划完成时间、责任人与督办计数。

    边界约定：
      - stage 为敏感域专用 5 阶段枚举，**独立于**通用 6 环节 stage_log
        （requirement_stage.py 的 collect/evaluate/story/doc/dev/deploy）；
      - 环节事实时间（如 dev 进入/离开、实际交付日）**只读引用**
        stage_log 与 ext.delivered_date，本表 actual_end 仅为人工确认值；
      - 倒排终点 = ext.version_required_date，本表不存 deadline；
      - 红黄预警态（临期/超期）由 planned_end vs today 实时计算，不落库。
    """

    __tablename__ = "pmwb_sensitive_req_milestone"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    req_id = Column(String(64), nullable=False, comment="需求编号")
    team_system_name = Column(
        String(128), nullable=False,
        comment="团队标识=团队评估系统名（唯一链路 vendor_dev.active_team_systems）",
    )
    stage = Column(
        String(32), nullable=False,
        comment="管控阶段: evaluate/plan/dev/test/deploy（敏感域专用枚举）",
    )

    owner = Column(String(255), comment="阶段责任人（可多人，逗号分隔）")
    planned_start = Column(Date, comment="计划开始日期（倒排产物）")
    planned_end = Column(Date, comment="计划完成日期（倒排产物）")
    actual_end = Column(Date, comment="实际完成日期（人工确认；dev/deploy 可参照 stage_log 提示）")
    status = Column(
        String(32), default="pending",
        comment="里程碑状态: pending/doing/done（见 status_registry: sensitive_milestone，禁 ENUM）",
    )
    risk_note = Column(String(500), comment="风险/备注")
    source = Column(String(16), default="manual", comment="来源: auto=倒排建议生成 / manual=人工")

    urge_count = Column(Integer, nullable=False, default=0, comment="累计督办次数")
    last_urged_at = Column(DateTime, comment="最近一次督办时间")

    created_at = Column(DateTime, nullable=False, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        UniqueConstraint("req_id", "team_system_name", "stage", name="uk_sr_milestone"),
        Index("idx_sr_ms_req_id", "req_id"),
        Index("idx_sr_ms_end", "planned_end"),
        {"comment": "敏感需求倒排里程碑（需求×团队×阶段）"},
    )


class PmwbComplaintCategory(Base):
    """客诉问题分类字典（两级；唯一真相源，禁在脚本/前端另存枚举）。

    设计要点：
      - level=1 一级问题性质（7 类，锁定不轻易改）；level=2 二级问题场景（可扩展）；
      - 二级用 parent_name 指向一级 name，落库值即中文名（零转译，同 requirement_category）；
      - keywords 为该场景识别正则，由 scripts/complaint/classify.py 读取执行——
        改字典即改口径，脚本内不出现第二份关键词；
      - sort_order 同时决定匹配优先级（先具体后笼统），小者优先。
    """

    __tablename__ = "pmwb_complaint_category"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    level = Column(Integer, nullable=False, default=1, comment="层级：1=一级性质 2=二级场景")
    parent_name = Column(String(64), comment="上级分类名称（level=2 必填，指向 level=1 的 name）")
    name = Column(String(64), nullable=False, comment="分类名称（落库值，无 code，零转译）")
    keywords = Column(Text, comment="场景识别关键词（正则，用 | 分隔；level=2 生效）")
    sort_order = Column(Integer, nullable=False, default=100, comment="排序=匹配优先级，小者优先")
    enabled = Column(Integer, nullable=False, default=1, comment="是否启用：1 启用 0 停用")
    note = Column(String(255), comment="口径说明（判定边界）")
    created_at = Column(DateTime, nullable=False, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        UniqueConstraint("level", "name", name="uk_cc_level_name"),
        Index("idx_cc_parent", "parent_name"),
        {"comment": "客诉问题分类字典（两级，唯一真相源）"},
    )


class PmwbComplaintTicket(Base):
    """客诉工单明细（小信工单导出，逐单入库；压降分析的唯一数据底座）。

    与运营工单的关系：本表记录客诉事实与问题定性，改进措施落 pmwb_operation_issue，
    通过 linked_issue_no 形成父子关联（一处督办、全链路可查）。
    """

    __tablename__ = "pmwb_complaint_ticket"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    ticket_no = Column(String(64), nullable=False, unique=True, comment="小信工单号（去重键）")
    week = Column(String(16), comment="归属自然周（ISO，如 2026-W44；按创建时间归属）")
    created_time = Column(DateTime, comment="工单创建时间")
    city = Column(String(64), comment="申告地市")
    channel = Column(String(64), comment="渠道")
    appeal_category = Column(String(64), comment="申告类别（原始）")
    biz_attr = Column(String(64), comment="工单属性（原始）")
    content = Column(Text, comment="工单内容")
    solution_history = Column(Text, comment="解决方案历史（处置链路）")
    handler = Column(String(255), comment="处理人")
    handle_unit = Column(String(255), comment="处理单位")
    dispatch_count = Column(Integer, default=1, comment="派单次数")
    status = Column(String(32), comment="工单状态")

    category_l1 = Column(String(64), comment="一级问题性质（落字典 name）")
    category_l2 = Column(String(64), comment="二级问题场景（落字典 name）")
    classify_by = Column(String(16), default="auto", comment="分类来源：auto=规则命中 / manual=人工校正")
    cluster_key = Column(String(64), comment="批量异常簇标识（场景@发现日），非批量簇为空")
    is_batch = Column(Integer, nullable=False, default=0, comment="是否属批量异常簇：1 是 0 否")
    is_recur = Column(Integer, nullable=False, default=0, comment="是否措施上线后同类复发：1 是 0 否")
    problem_no = Column(String(64), comment="归属共性问题编号（唯一归因键，唯一写入点 problems.assign_tickets）")
    ai_confidence = Column(Float, comment="AI 归类置信度（0~1，LLM 主导分析输出；人工校正/规则为空）")
    ai_evidence = Column(Text, comment="AI 判断依据摘录（LLM 分析输出，可追溯）")

    # ── AI 主体本地真实问题识别（2026-12-08；唯一写入点 self_analysis.py） ──
    # 与 L1/L2 并列但独立：回答「客户真实诉求 + 哪一步断了」，零外部 LLM 调用。
    real_problem_code = Column(String(16), comment="真实问题受控编码（constants/complaint_real_problem.py）")
    real_problem = Column(String(64), comment="真实问题归一化名称")
    real_problem_intent = Column(String(32), comment="诉求意图（INTENTS 闭集）")
    real_problem_object = Column(String(32), comment="业务对象")
    real_problem_mechanism = Column(String(32), comment="失败机制（MECHANISMS 闭集）")
    real_problem_evidence = Column(Text, comment="原文命中证据片段（可追溯，不改写原文）")
    real_problem_confidence = Column(Float, comment="识别置信度（0~1）")
    real_problem_status = Column(String(8), comment="ok=已识别 / low=信息不足待自动补跑")
    real_problem_source = Column(String(16), comment="识别来源：ai_direct=AI主体本地 / 空=未分析")
    real_problem_version = Column(String(32), comment="识别口径版本")

    # ── 根因层（L1，2026-11-03 客诉根因深化；唯一写入点 rootcause.py） ──
    root_cause = Column(String(500), comment="一句话真实根因（含系统+环节+具体错误现象，质量门禁校验）")
    fault_stage = Column(String(32), comment="故障环节：受理/签约/开通/计费/数据同步/产品配置/交付/使用/账务")
    fault_system = Column(String(64), comment="涉及系统：CRM/BOSS/订单中心/政企工作台/电子协议/CMIOT/电视平台/无")
    fault_type = Column(String(32), comment="缺陷性质：代码缺陷/接口映射错/数据不同步/配置缺失/规则不合理/权限缺失/无缺陷")
    own_party = Column(String(32), comment="责任归属：系统研发/流程规则/数据治理/一线操作/客户认知/第三方厂家")
    fix_mode = Column(String(32), comment="处置方式：批量修复/系统改造/规则调整/逐单处理/解释指引")
    repro = Column(String(8), comment="可复现：yes/no/unknown")
    rc_status = Column(String(16), default="", comment="根因状态：空=待分析 / ai=已归纳 / insufficient=信息不足（不进人工队列） / manual=人工校正")
    rc_confidence = Column(Float, comment="根因归纳置信度（0~1，信息不足时宁低勿高）")
    rc_evidence = Column(Text, comment="根因原文依据（引用工单中的具体报错/账号/单号，可追溯）")
    rc_gap = Column(String(255), comment="信息缺口说明（rc_status=insufficient 时记录缺什么）")
    # 模式层（2026-11-04 双字段解耦）：L1 记个案事实，pattern 记受控模式，簇键只取 pattern
    root_pattern = Column(String(200), comment="可复用根因模式（{对象}-{机制}，禁用户级信息，L2 簇键唯一来源）")
    rc_mechanism = Column(String(32), comment="失败机制（受控枚举 constants/complaint_pattern.py）")
    rc_object = Column(String(32), comment="业务对象（受控枚举）")
    rc_trigger = Column(String(64), comment="触发条件（短词，可空）")
    rootcause_no = Column(String(64), comment="归属根因库编号（唯一归因键，唯一写入点 rootcause.assign）")
    # 已知/新增判定（2026-11-04）：唯一写入点 known.mark，核心 KPI「已知问题率」数据源
    known_flag = Column(SmallInteger, comment="1=已知问题（命中在办问题） 0=新增问题")
    known_problem_no = Column(String(64), comment="命中的在办问题编号（known_flag=1 时有值）")
    # 已废弃：不写不读；工单关联唯一来源 = pmwb_complaint_action.issue_no
    linked_issue_no = Column(String(64), comment="（已废弃）关联运营工单号")

    source_file = Column(String(255), comment="源文件名（溯源）")
    import_batch = Column(String(64), comment="导入批次号")
    remark = Column(String(500), comment="备注/人工校正说明")
    created_at = Column(DateTime, nullable=False, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        Index("idx_ct_week", "week"),
        Index("idx_ct_created", "created_time"),
        Index("idx_ct_l1", "category_l1"),
        Index("idx_ct_l2", "category_l2"),
        Index("idx_ct_cluster", "cluster_key"),
        Index("idx_ct_problem", "problem_no"),
        Index("idx_ct_rootcause", "rootcause_no"),
        Index("idx_ct_rc_status", "rc_status"),
        Index("idx_ct_pattern", "root_pattern"),
        Index("idx_ct_mechanism", "rc_mechanism"),
        Index("idx_ct_real_problem", "real_problem_code"),
        Index("idx_ct_rp_source", "real_problem_source"),
        {"comment": "客诉工单明细（压降分析数据底座）"},
    )


class PmwbComplaintRootcause(Base):
    """客诉根因库（L2，根因簇）—— 自下而上归纳出来的「真实问题」，投诉分析的唯一抓手。

    设计要点（2026-11-03 客诉根因深化，老大拍板「逐步废弃 l1/l2 现象分类」）：
      - 一簇 = 一个可一次修复的真实根因；ticket.rootcause_no 单指针指向本表；
      - 自下而上：AI 从工单真实根因聚类出候选（status=candidate）→ 人工命名确认（open）→ 入库；
      - 新单先匹配库内已确认根因（命中即复用，保证口径统一可聚合），未命中才提新候选；
      - merged_to 处理同义簇合并（被合并簇 status=merged，工单指针统一改指主簇）；
      - 库内代表单回流作 LLM few-shot，替代原先稀少的人工分类样例。
    """

    __tablename__ = "pmwb_complaint_rootcause"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    rootcause_no = Column(String(64), nullable=False, unique=True, comment="根因编号（RC-0001，递增不复用）")
    title = Column(String(200), nullable=False, comment="根因标题（系统+环节+错误，人工可改）")
    description = Column(Text, comment="簇定义与判定边界（防串簇，人工维护）")
    fault_stage = Column(String(32), comment="簇级故障环节（取簇内众数）")
    fault_system = Column(String(64), comment="簇级涉及系统（取簇内众数）")
    fault_type = Column(String(32), comment="簇级缺陷性质（取簇内众数）")
    own_party = Column(String(32), comment="簇级责任归属（取簇内众数）")
    fix_mode = Column(String(32), comment="簇级处置方式（取簇内众数）")
    # 三元组键（2026-11-04）：pattern_key = 环节|机制|上位对象，唯一真相源
    # constants/complaint_pattern.pattern_key()；入库/匹配/合并三处必须走同一函数
    mechanism = Column(String(32), comment="簇级失败机制（受控枚举，取簇内众数）")
    biz_object = Column(String(32), comment="簇级业务对象（受控枚举，取簇内众数）")
    pattern_key = Column(String(128), comment="簇唯一键：环节|机制|上位对象")
    status = Column(String(16), nullable=False, default="candidate",
                    comment="candidate=待确认 / open=已入账 / merged=已合并 / disabled=停用")
    source = Column(String(16), default="ai", comment="来源：ai=AI 归纳 / manual=人工新建")
    merged_to = Column(String(64), comment="被合并到的主簇 rootcause_no（status=merged 时有效）")
    is_defect = Column(SmallInteger, nullable=False, default=1,
                       comment="是否系统缺陷：1=是，0=咨询/非缺陷（不进问题台账）")
    ticket_cnt = Column(Integer, nullable=False, default=0, comment="当前归属单量（assign 后重算，派生值）")
    sample_tickets = Column(Text, comment="代表工单号 JSON 数组（few-shot 与人工确认用）")
    first_week = Column(String(16), comment="首见自然周")
    last_week = Column(String(16), comment="最近出现自然周")
    created_at = Column(DateTime, nullable=False, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        Index("idx_crc_status", "status"),
        Index("idx_crc_last_week", "last_week"),
        Index("idx_crc_pattern_key", "pattern_key"),
        {"comment": "客诉根因库（根因簇，投诉分析唯一抓手）"},
    )


class PmwbComplaintAction(Base):
    """客诉改进措施台账（与运营工单父子关联，负责有效性验证）。

    职责边界：措施内容与督办状态以运营工单为准，本表不重复维护，只记录
    「针对哪个客诉场景、措施上线前基线多少、目标降幅多少、观察几周、实际降多少」，
    解决"措施做了没有、有没有用"这一闭环盲区。
    """

    __tablename__ = "pmwb_complaint_action"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    action_no = Column(String(64), nullable=False, unique=True, comment="措施编号（CACT-2026W44-01）")
    title = Column(String(255), nullable=False, comment="措施标题")
    category_l1 = Column(String(64), comment="针对的一级问题性质")
    category_l2 = Column(String(64), comment="针对的二级问题场景（有效性按此场景统计）")

    issue_id = Column(Integer, comment="关联运营工单ID（父子关联）")
    issue_no = Column(String(64), comment="关联运营工单号")
    req_id = Column(String(64), comment="关联需求编号（需开发改造时）")

    owner = Column(String(255), comment="责任人")
    due_date = Column(Date, comment="要求完成日期")
    acceptance = Column(Text, comment="验收标准（必填，可验证）")

    baseline_cnt = Column(Float, comment="措施上线前 4 周该场景周均单量（基线）")
    target_drop_pct = Column(Float, default=50.0, comment="目标降幅（%，默认 50）")
    go_live_date = Column(Date, comment="措施生效日期（有效性观察起点）")
    verify_weeks = Column(Integer, default=4, comment="观察周数（默认 4 周）")

    last_week_cnt = Column(Float, comment="最近一周该场景单量")
    actual_drop_pct = Column(Float, comment="实际降幅（%）")
    status = Column(
        String(32), nullable=False, default="planned",
        comment="状态：planned/in_progress/verifying/effective/ineffective/cancelled（见 status_registry）",
    )
    note = Column(Text, comment="备注/未达标原因")
    rootcause_nos = Column(String(500), comment="绑定的根因簇号列表（逗号分隔，簇口径绑定）")
    created_at = Column(DateTime, nullable=False, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        Index("idx_ca_status", "status"),
        Index("idx_ca_l2", "category_l2"),
        Index("idx_ca_issue", "issue_id"),
        {"comment": "客诉改进措施台账（有效性验证）"},
    )


class PmwbComplaintProblem(Base):
    """客诉共性问题台账（闭环管理主体：问题=实体、场景=维度、簇=证据、工单=措施载体）。

    设计要点：
      - 唯一归因键 problem_no：工单归属（ticket.problem_no）、措施关联（多对多表）、
        报表汇总、台账下钻全用它；cluster_key 仅作检测证据，不再承担归因；
      - 一级识别=规则引擎 problems.scan_candidates（R1 根因簇批量/R2 环比激增/R3 复发），
        候选须人工确认（confirm）后方可关联措施；
      - 归并口径（2026-11-04 起）：同根因簇（rootcause_no / rootcause_nos）且
        status∈(candidate,open,resolving) 至多一条（应用层保证）；
        category_l2 降级为快照维度，不再作归并锚点；
      - 周轨迹字段由 recompute 每周导入后重算，闭环建议以 quiet_weeks/措施状态为准。
    """

    __tablename__ = "pmwb_complaint_problem"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    problem_no = Column(String(64), nullable=False, unique=True, comment="问题编号（CPB-2026W44-01）")
    title = Column(String(255), nullable=False, comment="问题标题（根因摘要，可人工改）")
    category_l1 = Column(String(64), comment="一级问题性质（快照，仅统计用）")
    category_l2 = Column(String(64), comment="主要二级场景（快照，仅统计用；不再作归并锚点）")
    rootcause_no = Column(String(64), comment="主根因簇编号（问题实体锚点，取代 category_l2 归并键）")
    rootcause_nos = Column(String(512), comment="覆盖的根因簇编号（逗号分隔，一问题可纳多簇）")
    # 2026-11-05 新增：闭集模块问题锚点（取代旧根因簇锚的新一代归因入口）。
    # problem 表既兼容旧 rootcause 锚，也支持新 module_problem_id 锚；两条路径共存，
    #  drilling/聚合按字段有无自动选路，禁第二份真相。
    module_problem_id = Column(String(32), index=True, comment="闭集模块问题ID锚点（MP- 前缀；为空=旧根因簇锚问题）")
    # 2026-12-08 新增：AI 主体真实问题锚点，批量投诉候选入账用；与上述两锚共存。
    real_problem_code = Column(String(16), comment="AI主体真实问题锚点（RPxx；空=非AI批量入账）")

    source_type = Column(
        String(32), nullable=False, default="candidate",
        comment="主触发规则：rootcause_batch/surge/recur/manual/module_seed",
    )
    rule_hits = Column(String(128), comment="全部命中规则（逗号分隔，证据不参与分支）")
    evidence = Column(Text, comment="证据快照 JSON（week/cnt/wow/簇/样本单号，只读）")
    status = Column(
        String(32), nullable=False, default="candidate",
        comment="状态：candidate/open/resolving/closed/ignored/merged（见 status_registry）",
    )

    first_week = Column(String(16), nullable=False, comment="首见周（ISO）")
    last_week = Column(String(16), comment="末见周（每周导入回写）")
    active_weeks = Column(Integer, nullable=False, default=0, server_default="0", comment="连续在办周数（有单+1，断周清零）")
    quiet_weeks = Column(Integer, nullable=False, default=0, server_default="0", comment="连续零复发周数（闭环建议用）")
    week_cnt = Column(Integer, nullable=False, default=0, server_default="0", comment="最近一周该场景单量")
    peak_cnt = Column(Integer, nullable=False, default=0, server_default="0", comment="生命周期单周峰值")
    total_cnt = Column(Integer, nullable=False, default=0, server_default="0", comment="生命周期累计单量（按周累加）")
    recur_cnt = Column(Integer, nullable=False, default=0, server_default="0", comment="累计复发单量（is_recur 口径）")
    recur_weeks = Column(Integer, nullable=False, default=0, server_default="0", comment="连续复发周数")
    reopen_flag = Column(Integer, nullable=False, default=0, server_default="0", comment="1=已闭环问题再次出现（建议重开）")

    owner = Column(String(255), comment="问题责任人（多负责人逗号分隔，与措施同口径）")
    confirm_by = Column(String(64), comment="候选确认人")
    confirm_at = Column(DateTime, comment="候选确认时间")
    conclusion = Column(String(500), comment="闭环结论（closed 必填）")
    closed_week = Column(String(16), comment="闭环周")
    closed_at = Column(DateTime, comment="闭环时间")
    merged_into = Column(String(64), comment="合并目标 problem_no（仅 merged 有值）")
    note = Column(Text, comment="备注")
    created_at = Column(DateTime, nullable=False, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        Index("idx_cp_status", "status"),
        Index("idx_cp_l2", "category_l2"),
        Index("idx_cp_week", "last_week"),
        Index("idx_cp_source", "source_type"),
        Index("idx_cp_real_problem", "real_problem_code"),
        {"comment": "客诉共性问题台账（闭环管理主体）"},
    )


class PmwbComplaintProblemAction(Base):
    """共性问题↔改进措施 多对多关联（软关联，无 DB 外键）。

    - 一问题多措施、一措施可服务多问题；is_primary 标记主措施
      （闭环建议按它算目标，同问题至多一条，应用层保证）；
    - 删除问题/措施时由服务层清理关联行。
    """

    __tablename__ = "pmwb_complaint_problem_action"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    problem_no = Column(String(64), nullable=False, comment="问题编号")
    action_no = Column(String(64), nullable=False, comment="措施编号")
    is_primary = Column(Integer, nullable=False, default=0, comment="主措施标记：1 是 0 否")
    linked_by = Column(String(64), comment="关联操作人")
    linked_at = Column(DateTime, nullable=False, default=now_cn, comment="关联时间")
    note = Column(String(255), comment="关联说明")

    __table_args__ = (
        UniqueConstraint("problem_no", "action_no", name="uk_cpp_linked"),
        Index("idx_cpp_action", "action_no"),
        {"comment": "共性问题↔改进措施多对多关联"},
    )


# ── 客诉 v4.2 自动化分析链（D5；2026-11-04；与旧「根因簇/问题台账」隔离）──────────
class PmwbComplaintProblemPoint(Base):
    """逐单投诉问题点：含待自动补跑标记与缺口原因（通道恢复后系统自动补跑）。"""
    __tablename__ = "pmwb_complaint_problem_point"
    ticket_no = Column(String(64), primary_key=True, comment="工单号")
    point = Column(String(500), comment="一句逐单投诉问题点")
    status = Column(String(32), nullable=False, comment="ok/pending_auto_rerun/unclassified")
    gaps_json = Column(Text, comment="缺口原因列表")
    evidence_json = Column(Text, comment="原文证据片段")
    anchors_json = Column(Text, comment="问题点与原文锚点映射")
    old_record_conclusion = Column(Integer, nullable=False, default=0, server_default="0")
    rewritten_from_conclusion = Column(Integer, nullable=False, default=0, server_default="0")
    generator_channel = Column(String(64), comment="生成通道")
    judge_channel = Column(String(64), comment="独立判定通道")
    policy_version = Column(String(32), comment="口径版本")
    updated_at = Column(DateTime, comment="判定时间")
    __table_args__ = (Index("idx_cpp_status", "status"),)


class PmwbComplaintProblemClass(Base):
    """问题点类 + 结构化判定卡（系统自动生成，机器可判；无人工编制）。"""
    __tablename__ = "pmwb_complaint_problem_class"
    class_no = Column(String(64), primary_key=True, comment="问题点类编号")
    description = Column(String(255), nullable=False, comment="一句具体投诉问题点")
    elements_json = Column(Text, comment="四要素")
    card_json = Column(Text, comment="结构化判定卡")
    fix_point = Column(String(255), comment="可指认修复落点")
    ticket_cnt = Column(Integer, nullable=False, default=0, server_default="0")
    first_sight = Column(Integer, nullable=False, default=0, server_default="0")
    status = Column(String(32), nullable=False, comment="published/draft/voided/blocked/changed")
    reasons_json = Column(Text, comment="未发布原因")
    version = Column(Integer, nullable=False, default=1, server_default="1", comment="描述版本")
    prev_description = Column(String(255), comment="上一版描述（口径变更留痕）")
    prev_card_json = Column(Text, comment="上一版判定卡（口径变更留痕）")
    policy_version = Column(String(32), comment="口径版本")
    created_at = Column(DateTime, comment="建立时间")
    updated_at = Column(DateTime, comment="更新时间")
    __table_args__ = (Index("idx_cpc_status", "status"),)


class PmwbComplaintProblemGate(Base):
    """每单 100% 自动门禁留痕 / 未归类清单（逐单写明缺哪项证据）。"""
    __tablename__ = "pmwb_complaint_problem_gate"
    ticket_no = Column(String(64), primary_key=True, comment="工单号")
    class_no = Column(String(64), comment="归入的问题点类")
    status = Column(String(32), nullable=False, comment="matched/matched_second/unclassified/pending_auto_rerun")
    gaps_json = Column(Text, comment="未过闸原因/缺口")
    mapped_json = Column(Text, comment="描述到工单的证据映射")
    missing_json = Column(Text, comment="未定位到的描述要素")
    generator_channel = Column(String(64), comment="生成通道")
    judge_channel = Column(String(64), comment="判定通道")
    second_channel = Column(String(64), comment="二次判定通道")
    policy_version = Column(String(32), comment="口径版本")
    updated_at = Column(DateTime, comment="判定时间")
    __table_args__ = (Index("idx_cpg_status", "status"),)


class PmwbComplaintProblemGoldset(Base):
    """金标集（系统自动构建并滚动扩充；无人工标注）。"""
    __tablename__ = "pmwb_complaint_problem_goldset"
    ticket_no = Column(String(64), primary_key=True, comment="工单号")
    source = Column(String(64), comment="纳入来源")
    policy_version = Column(String(32), comment="口径版本")
    added_at = Column(DateTime, comment="自动纳入时间")


class PmwbComplaintProblemRun(Base):
    """每次运行的验收结果与发布闸门结论（不达标自动拦截，不退回人工）。"""
    __tablename__ = "pmwb_complaint_problem_run"
    id = Column(Integer, primary_key=True, autoincrement=True)
    run_no = Column(String(64), nullable=False, unique=True, comment="运行批次号")
    dry_run = Column(Integer, nullable=False, default=1, server_default="1")
    publish = Column(Integer, nullable=False, default=0, server_default="0")
    failed_json = Column(Text, comment="未达标项")
    veto_json = Column(Text, comment="一票否决项")
    metrics_json = Column(Text, comment="§5 全指标")
    classes_cnt = Column(Integer, nullable=False, default=0, server_default="0")
    unclassified_cnt = Column(Integer, nullable=False, default=0, server_default="0")
    pending_cnt = Column(Integer, nullable=False, default=0, server_default="0")
    channel_available = Column(Integer, nullable=False, default=0, server_default="0")
    channel_notice = Column(String(500), comment="语义通道不可用原因")
    policy_version = Column(String(32), comment="口径版本")
    created_at = Column(DateTime, comment="运行时间")
    __table_args__ = (Index("idx_cpr_created", "created_at"),)


class PmwbComplaintModuleProblem(Base):
    """L2 功能模块问题（分析汇聚输出层；闭集，唯一真相源 constants/complaint_module.py）。

    归并键 = 业务功能模块 × 失效对象 × 失效性质；同一模块问题下「描述不同、本质同模块」的工单
    强制归并（跨表象汇聚）。is_defect=0 的咨询类隔离，不进缺陷主 KPI。
    """
    __tablename__ = "pmwb_complaint_module_problem"
    module_problem_id = Column(String(32), primary_key=True, comment="模块问题ID（MP- 前缀，稳定）")
    name = Column(String(255), nullable=False, comment="模块问题中文名（落地即展示，零转译）")
    module = Column(String(64), comment="业务功能模块")
    fail_object = Column(String(64), comment="失效对象")
    fail_nature = Column(String(64), comment="失效性质")
    is_defect = Column(Integer, nullable=False, default=1, server_default="1", comment="是否业务缺陷：1 是 0 咨询类(隔离)")
    ticket_cnt = Column(Integer, nullable=False, default=0, server_default="0", comment="归入工单量")
    first_week = Column(String(16), comment="首现周")
    active_weeks = Column(Integer, nullable=False, default=0, server_default="0", comment="活跃周数")
    surfaces_json = Column(Text, comment="表象集合（L1简述归一，去重保留）")
    status = Column(String(32), nullable=False, default="published", server_default="published", comment="published/draft")
    version = Column(Integer, nullable=False, default=1, server_default="1", comment="字典口径版本")
    policy_version = Column(String(32), comment="口径版本")
    created_at = Column(DateTime, comment="建立时间")
    updated_at = Column(DateTime, comment="更新时间")
    __table_args__ = (Index("idx_cmp_is_defect", "is_defect"),)


class PmwbComplaintTicketModule(Base):
    """逐单 → 模块问题映射 + 人工管理状态。

    review_status：auto=高置信自动 / low=中置信(性质回退,进待复核) / unclassified=无匹配(写缺口) /
                  accepted=人工采纳系统建议 / override=人工改派。
    系统不依赖人工修正即可完整运行：auto+low+accepted+override 计入汇聚；unclassified 隔离为待处理队列。
    """
    __tablename__ = "pmwb_complaint_ticket_module"
    ticket_no = Column(String(64), primary_key=True, comment="工单号")
    module_problem_id = Column(String(32), comment="归入的模块问题ID（unclassified 时为空）")
    confidence = Column(String(16), comment="high/medium（匹配置信度）")
    surface = Column(String(255), comment="表象（L1简述归一，用于跨表象汇聚展示）")
    evidence_json = Column(Text, comment="证据片段")
    review_status = Column(String(32), nullable=False, default="auto", server_default="auto", comment="auto/low/unclassified/accepted/override")
    gap = Column(String(255), comment="未归类缺口原因（unclassified 时记录缺什么）")
    suggested_id = Column(String(32), comment="系统建议归类（供人工管理台一键采纳）")
    policy_version = Column(String(32), comment="口径版本")
    updated_at = Column(DateTime, comment="更新时间")
    __table_args__ = (
        Index("idx_ctm_module", "module_problem_id"),
        Index("idx_ctm_review", "review_status"),
    )


# ────────────────────────────────────────────────────────────────
# 排版管理（PB 批次 pb-1 / L1）：版本计划与变更日志
# 四环节截止 / 准入判定时点由 constants/paiban.py 按发布日派生，不落库；
# 准入规则只配在版本计划上，工单级手工例外放行由 pb-3 实现。
# ────────────────────────────────────────────────────────────────
class PmwbPbVersionPlan(Base):
    """版本计划：统一默认 + 按系统覆盖。发布日 = 全部倒排与准入判定的唯一基准。"""

    __tablename__ = "pmwb_pb_version_plan"
    id = Column(Integer, primary_key=True, autoincrement=True)
    version_no = Column(String(64), nullable=False, comment="版本标识，同范围内唯一")
    scope_type = Column(String(16), nullable=False, default="system", server_default="system",
                        comment="default=统一默认 / system=指定系统")
    system_name = Column(String(128), comment="指定系统名（default 时为空）")
    system_verified = Column(Integer, nullable=False, default=1, server_default="1",
                             comment="0=中台字典不可达，待自动补校验")
    version_type = Column(String(16), nullable=False, default="regular", server_default="regular",
                          comment="regular/emergency/ad_hoc")
    release_date = Column(Date, nullable=False, comment="计划发布日")
    status = Column(String(16), nullable=False, default="draft", server_default="draft",
                    comment="draft/confirmed/published/closed/cancelled")
    admit_mode = Column(String(24), nullable=False, default="open", server_default="open",
                        comment="open / wait_release_n_days（CRM=提前 7 自然日）")
    admit_lead_days = Column(Integer, nullable=False, default=0, server_default="0",
                             comment="提前准入天数")
    allow_temp_merge = Column(Integer, nullable=False, default=1, server_default="1",
                              comment="0=未准入默认自动顺延；留本版须走单据级手工例外放行")
    next_version_id = Column(Integer, comment="人工指定顺延目标版本；空=按版本序列解析")
    remark = Column(Text, comment="窗口说明")
    created_at = Column(DateTime, default=now_cn, comment="建立时间")
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn, comment="更新时间")
    __table_args__ = (
        UniqueConstraint("scope_type", "system_name", "version_no", name="uq_pb_plan_scope_no"),
        Index("idx_pb_plan_release", "release_date"),
        Index("idx_pb_plan_scope", "scope_type", "system_name"),
    )


class PmwbPbVersionChangeLog(Base):
    """版本计划变更留痕：改期 / 状态 / 准入规则逐字段一条，含影响在跟工单数。"""

    __tablename__ = "pmwb_pb_version_change_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    plan_id = Column(Integer, nullable=False, comment="版本计划 ID")
    version_no = Column(String(64), comment="变更时版本标识快照")
    change_type = Column(String(16), nullable=False, default="update", server_default="update",
                         comment="create/update")
    field = Column(String(64), nullable=False, comment="变更字段")
    old_value = Column(String(255), comment="旧值")
    new_value = Column(String(255), comment="新值")
    affected_count = Column(Integer, nullable=False, default=0, server_default="0",
                            comment="受影响的在跟主行数")
    operator = Column(String(64), comment="操作人")
    changed_at = Column(DateTime, default=now_cn, comment="变更时间")
    remark = Column(Text, comment="说明")
    __table_args__ = (Index("idx_pb_log_plan", "plan_id"),)


# ────────────────────────────────────────────────────────────────
# 排版管理 PB 批次 pb-2 ~ pb-8：跟踪主行 / 团队子行 / 参与记录 / 留痕 /
# 风险 / 督办 / 反馈。全部只存「跟踪态」，不复制源需求与源工单本体。
# 派生字段（四环节截止、准入时点）一律由 constants/paiban.py 查询期计算，不落库。
# ────────────────────────────────────────────────────────────────
class PmwbPbTrack(Base):
    """跟踪主行：工单维度、全局唯一，版本统计的唯一分母。终态仅 live / cancelled。"""

    __tablename__ = "pmwb_pb_track"
    id = Column(Integer, primary_key=True, autoincrement=True)
    ticket_type = Column(String(8), nullable=False, comment="req / bug")
    ticket_no = Column(String(128), nullable=False, comment="需求编号或运营工单编号")
    title = Column(String(500), comment="工单标题（纳入时快照，展示实时取源）")
    system_name = Column(String(128), comment="归属系统")
    priority = Column(String(16), comment="源级别/优先级快照")
    owner = Column(String(512), comment="责任人（多负责人逗号分隔）")
    expected_date = Column(Date, comment="期望上线日 / 计划完成日")
    current_plan_id = Column(Integer, comment="当前归属版本计划 ID")
    plan_source = Column(String(16), default="default", server_default="default",
                         comment="exclusive / default / missing")
    stage = Column(String(16), nullable=False, default="plan_confirm", server_default="plan_confirm",
                   comment="四环节之一，= 团队子行最慢值，禁手工直接设")
    stage_entered_at = Column(DateTime, default=now_cn, comment="当前环节进入时间")
    wait_release_at = Column(DateTime, comment="进入等待发布时间（准入判定唯一事实）")
    admit_status = Column(String(16), nullable=False, default="pending", server_default="pending",
                          comment="pending / admitted / not_admitted / exception")
    admit_decided_at = Column(DateTime, comment="准入判定时间")
    exception_flag = Column(Integer, nullable=False, default=0, server_default="0",
                            comment="1=人工例外准入（不计按计划上线率分子）")
    exception_reason = Column(String(64), comment="例外原因（闭集）")
    exception_operator = Column(String(64), comment="例外操作人")
    exception_at = Column(DateTime, comment="例外操作时间")
    exception_fact = Column(Text, comment="原判定事实 JSON（时点/事实时间/差值/原结果）")
    before_value = Column(Text, comment="采纳前值 JSON（准入状态/归属版本），供一键回滚")
    result = Column(String(16), nullable=False, default="", server_default="",
                    comment="'' / live / not_scheduled / failed / cancelled")
    result_date = Column(Date, comment="结果日期")
    result_reason = Column(String(500), comment="未达成/取消必填原因")
    result_operator = Column(String(64), comment="结果登记人")
    result_at = Column(DateTime, comment="结果登记时间")
    defer_count = Column(Integer, nullable=False, default=0, server_default="0", comment="累计顺延次数")
    fail_count = Column(Integer, nullable=False, default=0, server_default="0", comment="累计上线失败次数")
    plan_chain = Column(Text, default="[]", server_default="[]", comment="原属版本链 JSON，追加不覆盖")
    last_defer_reason = Column(String(128), comment="最近顺延原因")
    last_defer_at = Column(DateTime, comment="最近顺延时间")
    focus_flag = Column(Integer, nullable=False, default=0, server_default="0", comment="顺延≥2或失败≥1")
    abnormal_flag = Column(Integer, nullable=False, default=0, server_default="0", comment="顺延≥3")
    freeze_late = Column(Integer, nullable=False, default=0, server_default="0", comment="冻结后纳入")
    source_conflict = Column(Integer, nullable=False, default=0, server_default="0", comment="结果待核对")
    source_snapshot = Column(Text, comment="源工单快照 JSON（只读，不改本体）")
    source_snapshot_sig = Column(String(255), comment="源快照签名，幂等同步比对用")
    include_source = Column(String(16), default="pool", server_default="pool", comment="pool/inline/sync")
    included_at = Column(DateTime, default=now_cn, comment="纳入时间")
    included_by = Column(String(64), comment="纳入人")
    active = Column(Integer, nullable=False, default=1, server_default="1", comment="0=已移出墓碑，留行不删")
    removed_at = Column(DateTime, comment="移出时间")
    removed_reason = Column(String(255), comment="移出原因")
    supervise_count = Column(Integer, nullable=False, default=0, server_default="0")
    last_supervise_at = Column(DateTime, comment="最近督办时间")
    pending_receipt_batch = Column(String(64), comment="待回执批次号")
    feedback_count = Column(Integer, nullable=False, default=0, server_default="0")
    last_feedback_at = Column(DateTime, comment="最近反馈时间")
    pending_feedback = Column(Integer, nullable=False, default=0, server_default="0", comment="待核对反馈数")
    created_at = Column(DateTime, default=now_cn)
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn)
    __table_args__ = (
        UniqueConstraint("ticket_type", "ticket_no", name="uq_pb_track_anchor"),
        Index("idx_pb_track_plan", "current_plan_id"),
        Index("idx_pb_track_active", "active"),
    )


class PmwbPbTrackTeam(Base):
    """团队子行：工单 × 团队，团队视图唯一分母；与主行口径显式分离。"""

    __tablename__ = "pmwb_pb_track_team"
    id = Column(Integer, primary_key=True, autoincrement=True)
    track_id = Column(Integer, nullable=False, comment="主行 ID")
    team_name = Column(String(128), nullable=False, comment="团队/系统名；解析失败=未分配团队")
    owner = Column(String(512), comment="团队对接人（多负责人）")
    stage = Column(String(16), nullable=False, default="plan_confirm", server_default="plan_confirm")
    stage_entered_at = Column(DateTime, default=now_cn)
    done = Column(Integer, nullable=False, default=0, server_default="0", comment="1=已完成测试")
    parse_status = Column(String(16), default="ok", server_default="ok", comment="ok / unresolved")
    recipient_status = Column(String(16), default="unknown", server_default="unknown",
                              comment="ok / missing / unknown；缺失进无法督办清单")
    note = Column(String(500), comment="团队级备注")
    last_feedback_at = Column(DateTime)
    supervise_count = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime, default=now_cn)
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn)
    __table_args__ = (
        UniqueConstraint("track_id", "team_name", name="uq_pb_team_anchor"),
        Index("idx_pb_team_track", "track_id"),
        Index("idx_pb_team_name", "team_name"),
    )


class PmwbPbParticipation(Base):
    """主行 × 版本参与记录：按计划上线率的唯一分母来源，跨版本不复用同一行。"""

    __tablename__ = "pmwb_pb_participation"
    id = Column(Integer, primary_key=True, autoincrement=True)
    track_id = Column(Integer, nullable=False)
    plan_id = Column(Integer, nullable=False)
    version_no = Column(String(64), comment="版本标识快照")
    joined_at = Column(DateTime, default=now_cn)
    left_at = Column(DateTime, comment="顺延离开时间")
    admit_status = Column(String(16), default="pending", server_default="pending")
    result = Column(String(16), default="", server_default="")
    result_date = Column(Date)
    is_exception = Column(Integer, nullable=False, default=0, server_default="0")
    freeze_late = Column(Integer, nullable=False, default=0, server_default="0")
    outcome = Column(String(16), default="in_progress", server_default="in_progress",
                     comment="in_progress / achieved / not_achieved")
    __table_args__ = (
        UniqueConstraint("track_id", "plan_id", name="uq_pb_participation"),
        Index("idx_pb_part_plan", "plan_id"),
    )


class PmwbPbStageLog(Base):
    """环节流转留痕：回退必填原因、采纳前值可回滚、变更来源唯一。"""

    __tablename__ = "pmwb_pb_stage_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    track_id = Column(Integer, nullable=False)
    team_id = Column(Integer, comment="可空=主行级变更")
    from_stage = Column(String(16))
    to_stage = Column(String(16), nullable=False)
    is_rollback = Column(Integer, nullable=False, default=0, server_default="0")
    rollback_count = Column(Integer, nullable=False, default=0, server_default="0")
    reason = Column(String(500), comment="回退原因必填")
    source = Column(String(24), nullable=False, default="page", server_default="page")
    operator = Column(String(64))
    feedback_id = Column(Integer, comment="关联反馈记录")
    risk_id = Column(Integer, comment="关联自动风险事件")
    batch_no = Column(String(64), comment="关联督办批次")
    before_value = Column(Text, comment="采纳前值 JSON")
    after_value = Column(Text, comment="采纳后值 JSON")
    new_deadline = Column(String(16), comment="改期/顺延后的新截止日")
    changed_at = Column(DateTime, default=now_cn)
    __table_args__ = (Index("idx_pb_stagelog_track", "track_id"),)


class PmwbPbRisk(Base):
    """风险事件：按工单维度，同 (工单, 类型) 未消除时合并更新不新建。"""

    __tablename__ = "pmwb_pb_risk"
    id = Column(Integer, primary_key=True, autoincrement=True)
    track_id = Column(Integer, nullable=False)
    plan_id = Column(Integer, comment="发现时归属版本（顺延不重置风险）")
    risk_type = Column(String(32), nullable=False, comment="闭集 constants/paiban.py::RISK_TYPES")
    description = Column(Text)
    affect_release = Column(Integer, nullable=False, default=0, server_default="0",
                            comment="1=硬门禁 + 自动进督办")
    level = Column(String(8), default="P2", server_default="P2")
    source = Column(String(24), default="page", server_default="page",
                    comment="page / batch_update / inline / mail_feedback / auto")
    raw_ref = Column(Text, comment="反馈原文引用，追加不覆盖")
    reporter = Column(String(64))
    status = Column(String(16), nullable=False, default="open", server_default="open",
                    comment="open / resolved / transferred")
    merge_count = Column(Integer, nullable=False, default=0, server_default="0")
    resolution = Column(Text, comment="处置记录（追加）")
    created_at = Column(DateTime, default=now_cn)
    resolved_at = Column(DateTime)
    __table_args__ = (
        Index("idx_pb_risk_track", "track_id"),
        Index("idx_pb_risk_blocking", "track_id", "affect_release", "status"),
    )


class PmwbPbSuperviseBatch(Base):
    """督办批次：批次号 = 回执路由锚点；dry_run 不落库、不消耗冷却。"""

    __tablename__ = "pmwb_pb_supervise_batch"
    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_no = Column(String(64), nullable=False, unique=True)
    team_name = Column(String(128), nullable=False)
    ticket_type = Column(String(8), nullable=False, comment="req / bug / all")
    plan_id = Column(Integer, nullable=False)
    rules_snapshot = Column(Text, comment="触发规则快照 JSON")
    item_count = Column(Integer, nullable=False, default=0, server_default="0")
    sent_count = Column(Integer, nullable=False, default=0, server_default="0")
    skipped_count = Column(Integer, nullable=False, default=0, server_default="0")
    failed_count = Column(Integer, nullable=False, default=0, server_default="0")
    mail_result = Column(Text, comment="发信返回快照 JSON")
    dry_run = Column(Integer, nullable=False, default=1, server_default="1")
    confirm_send = Column(Integer, nullable=False, default=0, server_default="0")
    ignore_cooldown = Column(Integer, nullable=False, default=0, server_default="0")
    exception_reason = Column(String(128), comment="冷却例外原因")
    operator = Column(String(64))
    receipt_deadline = Column(String(16), comment="回执截止日（默认发布日前 1 天）")
    receipt_status = Column(String(16), default="none", server_default="none",
                            comment="none / partial / all / overdue")
    created_at = Column(DateTime, default=now_cn)
    __table_args__ = (Index("idx_pb_batch_plan", "plan_id"),)


class PmwbPbSuperviseItem(Base):
    """逐单督办结果：每单唯一回执码，跳过必带可见原因。"""

    __tablename__ = "pmwb_pb_supervise_item"
    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(Integer, nullable=False)
    batch_no = Column(String(64), comment="批次号快照（回执路由）")
    track_id = Column(Integer, nullable=False)
    team_id = Column(Integer)
    ticket_no = Column(String(128))
    receipt_code = Column(String(128), nullable=False, unique=True)
    send_status = Column(String(16), nullable=False, default="dry_run", server_default="dry_run",
                         comment="sent / dry_run / skipped / failed")
    skip_reason = Column(String(128), comment="排除规则键或可读原因")
    failure_reason = Column(String(255))
    supervise_seq = Column(Integer, nullable=False, default=1, server_default="1")
    cooldown_left_h = Column(Integer, nullable=False, default=0, server_default="0")
    triggered_rules = Column(Text, comment="命中纳入规则 JSON")
    receipt_status = Column(String(16), default="none", server_default="none")
    receipt_at = Column(DateTime)
    created_at = Column(DateTime, default=now_cn)
    __table_args__ = (
        UniqueConstraint("batch_id", "track_id", "team_id", name="uq_pb_supervise_item"),
        Index("idx_pb_supitem_batch", "batch_id"),
    )


class PmwbPbFeedback(Base):
    """反馈记录：四通道共用一套；原文不覆盖、采纳前值可回滚、Message-ID 幂等。"""

    __tablename__ = "pmwb_pb_feedback"
    id = Column(Integer, primary_key=True, autoincrement=True)
    track_id = Column(Integer, nullable=False)
    team_id = Column(Integer)
    channel = Column(String(16), nullable=False, comment="mail / batch / inline / proxy")
    batch_no = Column(String(64), comment="邮件回执必带")
    receipt_code = Column(String(128), comment="邮件回执必带")
    message_id = Column(String(255), comment="Message-ID，幂等锚点")
    source_ref = Column(String(255), comment="邮件 id / 录入来源")
    sender = Column(String(128), comment="发件人或反馈人")
    raw_text = Column(Text, comment="反馈原文，原样留存不覆盖")
    parsed_json = Column(Text, comment="解析结果 JSON")
    suggested_json = Column(Text, comment="建议变更 JSON（自由文本只出建议）")
    adopt_status = Column(String(16), nullable=False, default="pending", server_default="pending",
                          comment="auto / pending / conflict / parse_failed / rejected")
    before_value = Column(Text, comment="采纳前值 JSON")
    after_value = Column(Text, comment="采纳后值 JSON")
    stage_log_id = Column(Integer, comment="关联流转留痕")
    risk_id = Column(Integer, comment="关联风险事件")
    reviewer = Column(String(64))
    reviewed_at = Column(DateTime)
    review_note = Column(String(500))
    rolled_back = Column(Integer, nullable=False, default=0, server_default="0")
    rollback_at = Column(DateTime)
    pending_rerun = Column(Integer, nullable=False, default=0, server_default="0",
                           comment="通道不可用=待自动补跑，不转人工判定")
    reporter = Column(String(64), comment="代录反馈人（必填）")
    feedback_at = Column(DateTime, default=now_cn)
    created_at = Column(DateTime, default=now_cn)
    __table_args__ = (
        UniqueConstraint("message_id", "track_id", name="uq_pb_feedback_mail"),
        Index("idx_pb_feedback_track", "track_id"),
        Index("idx_pb_feedback_status", "adopt_status"),
    )


class PmwbPrdAnalysis(Base):
    """PRD 需求分析主表：一次分析一条，旁挂 req_id，不改写现有需求/用户故事模型。"""

    __tablename__ = "pmwb_prd_analysis"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    trace_id = Column(String(64), nullable=False, unique=True, comment="分析链路ID")
    req_id = Column(String(64), nullable=False, comment="需求编号")
    req_name = Column(String(500), comment="需求名称")
    mode = Column(String(16), default="qa", comment="qa / fast")
    profile = Column(String(16), default="concise", comment="concise / deep")
    systems = Column(Text, comment="涉及系统 JSON 数组")
    answers = Column(Text, comment="十维问卷答案 JSON")
    prd_markdown = Column(Text, comment="PRD 全文 Markdown")
    status = Column(String(32), default="generated", comment="generated / fallback")
    gen_strategy = Column(String(32), comment="llm / rules_fallback")
    gen_provider = Column(String(128), comment="命中大模型名称")
    gen_model = Column(String(128), comment="命中模型标识")
    gen_fallback_reason = Column(Text, comment="降级原因")
    knowledge_mode = Column(String(16), default="none", comment="git / none")
    knowledge_files = Column(Integer, default=0, comment="本次装载知识文件数")
    notice = Column(Text, comment="提示信息")
    prd_file_path = Column(String(500), comment="PRD.md 落盘相对路径")
    finalized = Column(Integer, default=0, comment="是否已确认落库 0/1")
    finalized_at = Column(DateTime, comment="确认落库时间")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        Index("idx_prd_analysis_req", "req_id"),
        Index("idx_prd_analysis_trace", "trace_id"),
        {"comment": "PRD需求分析主表"},
    )


class PmwbPrdSource(Base):
    """PRD 知识引用来源（系统ID+仓库ID+SHA+路径+条款）。"""

    __tablename__ = "pmwb_prd_source"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    trace_id = Column(String(64), nullable=False, comment="分析链路ID")
    sys_id = Column(String(64), comment="系统ID: CRM/BOSS/ORDER_CENTER")
    repo_id = Column(String(128), comment="仓库ID")
    sha = Column(String(64), comment="提交SHA")
    path = Column(String(500), comment="仓库内相对路径")
    clause = Column(String(255), comment="条款/章节")
    quote = Column(Text, comment="原文证据片段")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = (
        Index("idx_prd_source_trace", "trace_id"),
        {"comment": "PRD知识引用来源表"},
    )


class PmwbPrdConflict(Base):
    """PRD 冲突清单（CL 定级）。"""

    __tablename__ = "pmwb_prd_conflict"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    trace_id = Column(String(64), nullable=False, comment="分析链路ID")
    level = Column(String(16), comment="致命/高/中/低/INFO")
    type = Column(String(64), comment="显式矛盾/隐式依赖/存量影响/合理变更")
    desc = Column(Text, comment="业务影响描述")
    evidence = Column(Text, comment="证据出处")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")

    __table_args__ = (
        Index("idx_prd_conflict_trace", "trace_id"),
        {"comment": "PRD冲突清单表"},
    )


class PmwbMarketIntel(Base):
    """市场资讯：政策/规划/指标/宣传，原文快照 + 溯源，AI 只整理不生成事实。"""

    __tablename__ = "pmwb_market_intel"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    title = Column(String(500), nullable=False, comment="资讯标题")
    category = Column(String(32), nullable=False, default="promo", comment="market_intel.CATEGORIES")
    org_level = Column(String(32), default="other", comment="group/province/branch/other")
    biz_line = Column(String(32), default="general", comment="market/tech/general")

    origin = Column(String(16), nullable=False, default="oa", comment="oa/manual/upload")
    source_id = Column(String(128), comment="OA新闻ID（溯源锚点）")
    source_url = Column(String(1024), comment="原文链接")
    source_name = Column(String(512), comment="来源部门/媒体")
    publish_date = Column(Date, comment="发布日期")
    captured_at = Column(DateTime, comment="采集时间")

    summary = Column(Text, comment="原文摘要（列表页自带，可溯源）")
    raw_text = Column(Text().with_variant(LONGTEXT, "mysql"), comment="原文全文（详情抓取/手工录入）")
    quote = Column(Text, comment="关键原文片段，AI 加工必须锚定此片段")
    ai_summary = Column(Text, comment="AI 整理摘要（仅整理，不生成事实）")

    metric_name = Column(String(255), comment="指标名称（category=metric 时结构化）")
    baseline_value = Column(String(128), comment="指标基线值")
    target_value = Column(String(128), comment="指标目标值")
    target_period = Column(String(128), comment="目标期限")

    # 文件/快照指针：正文与附件落 D:\项目\ 下，DB 只存路径
    snapshot_path = Column(String(1024), comment="原文快照相对路径")
    attachments = Column(Text, default="[]", comment="附件元数据 JSON 数组")

    domain_code = Column(String(64), comment="关联业务领域编码")
    tags = Column(String(512), comment="标签，逗号分隔")
    process_status = Column(String(16), default="raw", comment="raw/relevant/irrelevant/enriched")
    relevance_hit = Column(String(512), comment="命中的关键词，逗号分隔")
    is_starred = Column(Boolean, default=False, comment="是否标记为重要")
    note = Column(Text, comment="个人备注")
    dedup_key = Column(String(64), nullable=False, comment="sha256(来源+ID/标题)，唯一去重")
    created_at = Column(DateTime, default=now_cn, comment="创建时间")
    updated_at = Column(DateTime, default=now_cn, onupdate=now_cn, comment="更新时间")

    __table_args__ = (
        Index("idx_mi_cat_date", "category", "publish_date"),
        Index("idx_mi_org", "org_level", "biz_line"),
        Index("idx_mi_status", "process_status"),
        Index("idx_mi_source", "source_id"),
        UniqueConstraint("dedup_key", name="uk_mi_dedup"),
        {"comment": "市场资讯收集表（政策/规划/指标/宣传）"},
    )

