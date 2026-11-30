"""业务知识关联服务（kc-2 规范实现）。

职责：
- 以数据库 `pmwb_knowledge_link` 为关联权威源，维护「知识索引 ↔ 过程性对象」多对多关系；
- 关联变更时同步主笔记 Obsidian frontmatter 的 `related_*` 数组（related_reqs /
  related_tickets / related_meetings / related_issues / related_deliverables），
  并重建正文「## 7. 关联过程性内容索引」章节的 [[...]] 链接列表；
- 提供「新建业务知识主笔记」：按方案 §4.1/4.2 生成标准模板文件并建立索引。

与 services/knowledge_link.py（早期版本，按「## 关联对象」章节同步）并存，
本模块是 spec 要求的标准实现，routers 新增端点调用本模块。
"""
import base64
import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import unquote

from sqlalchemy import func
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from core.exceptions import NotFoundException
from db.models import (
    PmwbBusinessDomain,
    PmwbDevTicket,
    PmwbKeyWork,
    PmwbKnowledgeItem,
    PmwbKnowledgeLink,
    PmwbMeeting,
    PmwbOperationIssue,
    PmwbReqManual,
    PmwbRequirementExt,
    PmwbUserStory,
)
from utils.obsidian import (
    append_or_replace_section,
    extract_section,
    get_vault_path,
    parse_title,
    read_frontmatter,
    read_markdown,
    replace_section,
    sanitize_filename,
    write_frontmatter,
    write_markdown,
)
from services.obsidian_paths import main_note_filename


def _write_auto_refresh(relative_path: str, snapshot: str, new_content: str) -> bool:
    """写回自动区：绕过 5 分钟写保护，但拒绝覆盖读取后发生的人工编辑。

    write_markdown 默认 5 分钟保护会静默挡住「刚重建笔记 → 立即回填 §7/自动区」，
    但无条件 force write 又会在 read→write 窗口覆盖用户在 Obsidian 的编辑。
    这里在写前重读磁盘：内容仍等于本次读取快照才写；已被外部修改则跳过并告警，
    下次同步可重试。保证人工区零覆盖，同时不被 mtime 保护误挡。
    """
    current = read_markdown(relative_path)
    if current != snapshot:
        logger.warning("自动区写入跳过：笔记在读取后被修改 %s", relative_path)
        return False
    write_markdown(relative_path, new_content, protect_if_modified=False)
    return True

# source_type -> frontmatter related_* 字段名
SOURCE_FM_KEY = {
    "requirement": "related_reqs",
    "ticket": "related_tickets",
    "meeting": "related_meetings",
    "operation": "related_issues",
    "deliverable": "related_deliverables",
    "key_work": "related_key_works",
}

# source_type -> 章节链接类型中文名
SOURCE_LABELS = {
    "requirement": "关联需求",
    "ticket": "关联开发工单",
    "meeting": "关联会议",
    "operation": "关联运营工单",
    "deliverable": "关联交付物",
    "key_work": "关联重点工作",
}


def _gen_item_id() -> str:
    date = datetime.now().strftime("%Y%m%d")
    rand = str(datetime.now().microsecond % 1000).zfill(3)
    return f"KNOW-{date}-{rand}"


def _serialize(link: PmwbKnowledgeLink, item: Optional[PmwbKnowledgeItem]) -> dict:
    return {
        "link_id": link.id,
        "knowledge_item_id": link.knowledge_item_id,
        "item_id": item.item_id if item else None,
        "title": item.title if item else None,
        "obsidian_path": item.obsidian_path if item else None,
        "domain_code": link.domain_code,
        "link_type": link.link_type,
        "note": link.note,
        "source_type": link.source_type,
        "source_id": link.source_id,
        "created_at": link.created_at.strftime("%Y-%m-%d %H:%M:%S") if link.created_at else None,
    }


def _get_item(db: Session, knowledge_item_id: int) -> PmwbKnowledgeItem:
    item = db.query(PmwbKnowledgeItem).filter(PmwbKnowledgeItem.id == knowledge_item_id).first()
    if not item:
        raise NotFoundException(f"知识条目不存在：id={knowledge_item_id}")
    return item


def link_note(
    db: Session,
    knowledge_item_id: int,
    source_type: str,
    source_id: str,
    link_type: str = "main",
    domain_code: Optional[str] = None,
    note: Optional[str] = None,
) -> dict:
    """建立一条关联（幂等：已存在则更新 note/domain_code），并同步主笔记 frontmatter 与正文索引。"""
    item = _get_item(db, knowledge_item_id)

    existing = (
        db.query(PmwbKnowledgeLink)
        .filter(
            PmwbKnowledgeLink.knowledge_item_id == knowledge_item_id,
            PmwbKnowledgeLink.source_type == source_type,
            PmwbKnowledgeLink.source_id == str(source_id),
        )
        .first()
    )
    if existing:
        if note is not None:
            existing.note = note
        if domain_code:
            existing.domain_code = domain_code
        db.commit()
        db.refresh(existing)
    else:
        link = PmwbKnowledgeLink(
            knowledge_item_id=knowledge_item_id,
            source_type=source_type,
            source_id=str(source_id),
            link_type=link_type,
            domain_code=domain_code or item.domain_code,
            note=note,
        )
        db.add(link)
        db.commit()
        db.refresh(link)
        existing = link

    # 回填源记录 domain_code，使源表与关联链接口径一致（避免领域浏览错位）
    _writeback_domain_code(db, source_type, str(source_id), existing.domain_code)

    _sync_frontmatter_and_section(db, knowledge_item_id)
    return _serialize(existing, item)


def unlink(db: Session, knowledge_item_id: int, source_type: str, source_id: str) -> bool:
    """删除一条关联，并同步清理主笔记 frontmatter 与正文索引。"""
    link = (
        db.query(PmwbKnowledgeLink)
        .filter(
            PmwbKnowledgeLink.knowledge_item_id == knowledge_item_id,
            PmwbKnowledgeLink.source_type == source_type,
            PmwbKnowledgeLink.source_id == str(source_id),
        )
        .first()
    )
    if not link:
        return False
    db.delete(link)
    db.commit()
    _sync_frontmatter_and_section(db, knowledge_item_id)
    return True


def _writeback_domain_code(db: Session, source_type: str, source_id: str, domain_code: Optional[str]):
    """关联建立后回填源记录的 domain_code（仅当源记录领域为空时）。

    用于修复「需求/运营/会议经 KnowledgeLinker 关联后，链接带 domain_code 但源记录
    仍为 NULL」导致领域浏览页"时间线有、需求/运营空"的错位。不覆盖源记录已有领域。
    """
    if not domain_code:
        return
    rec = None
    try:
        if source_type == "requirement":
            rec = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id == source_id).first()
        elif source_type == "operation":
            rec = db.query(PmwbOperationIssue).filter(PmwbOperationIssue.id == int(source_id)).first()
        elif source_type == "meeting":
            rec = db.query(PmwbMeeting).filter(PmwbMeeting.id == int(source_id)).first()
        elif source_type == "ticket":
            rec = db.query(PmwbDevTicket).filter(PmwbDevTicket.ticket_no == source_id).first()
        elif source_type == "key_work":
            rec = db.query(PmwbKeyWork).filter(PmwbKeyWork.id == int(source_id)).first()
        else:
            return
    except (ValueError, TypeError):
        return
    if rec is None or rec.domain_code:
        return
    rec.domain_code = domain_code
    db.commit()


def list_by_source(db: Session, source_type: str, source_id: str) -> List[dict]:
    """列出某过程性对象已关联的知识条目。"""
    rows = (
        db.query(PmwbKnowledgeLink)
        .filter(
            PmwbKnowledgeLink.source_type == source_type,
            PmwbKnowledgeLink.source_id == str(source_id),
        )
        .order_by(PmwbKnowledgeLink.created_at.desc())
        .all()
    )
    result = []
    for r in rows:
        item = db.query(PmwbKnowledgeItem).filter(PmwbKnowledgeItem.id == r.knowledge_item_id).first()
        if item:
            result.append(_serialize(r, item))
    return result


def list_by_item(db: Session, knowledge_item_id: int) -> List[dict]:
    """列出某知识条目已关联的全部过程性对象。"""
    rows = (
        db.query(PmwbKnowledgeLink)
        .filter(PmwbKnowledgeLink.knowledge_item_id == knowledge_item_id)
        .order_by(PmwbKnowledgeLink.created_at.desc())
        .all()
    )
    item = db.query(PmwbKnowledgeItem).filter(PmwbKnowledgeItem.id == knowledge_item_id).first()
    return [_serialize(r, item) for r in rows]


# ---------------------------------------------------------------------------
# frontmatter 与正文同步
# ---------------------------------------------------------------------------

def _sync_frontmatter_and_section(db: Session, knowledge_item_id: int):
    """根据 pmwb_knowledge_link 重建主笔记 frontmatter related_* 数组与正文索引章节。"""
    item = db.query(PmwbKnowledgeItem).filter(PmwbKnowledgeItem.id == knowledge_item_id).first()
    if not item or not item.obsidian_path:
        return
    links = (
        db.query(PmwbKnowledgeLink)
        .filter(PmwbKnowledgeLink.knowledge_item_id == knowledge_item_id)
        .all()
    )

    # 1. frontmatter related_* 数组
    grouped: Dict[str, List[str]] = {}
    for lk in links:
        key = SOURCE_FM_KEY.get(lk.source_type)
        if not key:
            continue
        grouped.setdefault(key, [])
        if lk.source_id not in grouped[key]:
            grouped[key].append(lk.source_id)

    fm = read_frontmatter(item.obsidian_path)
    changed = False
    for key in set(SOURCE_FM_KEY.values()):
        new_val = grouped.get(key, [])
        old_val = fm.get(key)
        old_list = old_val if isinstance(old_val, list) else ([] if old_val is None else [old_val])
        if old_list != new_val:
            fm[key] = new_val
            changed = True
    if changed:
        write_frontmatter(item.obsidian_path, fm)

    # 2. 正文「关联过程性内容索引」章节（## 7. 关联过程性内容索引）
    _rebuild_linked_section(db, item, links)


def _rebuild_linked_section(db: Session, item: PmwbKnowledgeItem, links: List[PmwbKnowledgeLink]):
    """重建主笔记正文第 7 章「关联过程性内容索引」的 [[...]] 链接列表。"""
    content = read_markdown(item.obsidian_path)
    if content is None:
        return
    by_type: Dict[str, List[str]] = {}
    for lk in links:
        by_type.setdefault(lk.source_type, [])
        if lk.source_id not in by_type[lk.source_type]:
            by_type[lk.source_type].append(lk.source_id)

    if not links:
        # 无关联：移除该章节（保留其余正文）
        body = _remove_section(content, "7. 关联过程性内容索引")
        body = _remove_section(body, "关联过程性内容索引")
        if body != content:
            write_markdown(item.obsidian_path, body)
        return

    lines = ["> 以下链接由系统自动维护，删除或新增关联时会同步更新。", ""]
    for st in ("requirement", "ticket", "meeting", "operation", "deliverable", "key_work"):
        ids = by_type.get(st)
        if not ids:
            continue
        label = SOURCE_LABELS.get(st, st)
        lines.append(f"### {label}")
        for sid in ids:
            lines.append(f"- [[{sid}]]")
        lines.append("")
    new_section = "\n".join(lines).rstrip()
    new_content = append_or_replace_section(content, "7. 关联过程性内容索引", new_section)
    if new_content != content:
        _write_auto_refresh(item.obsidian_path, content, new_content)


def _remove_section(content: str, heading: str) -> str:
    """删除正文中名为 `## heading` 的章节（含下级小节直到下一个同级/更高级标题）。"""
    import re

    lines = content.split("\n")
    out = []
    i = 0
    n = len(lines)
    pat = re.compile(r"^##\s+" + re.escape(heading) + r"\s*$")
    while i < n:
        if pat.match(lines[i]):
            j = i + 1
            while j < n and not re.match(r"^##\s+", lines[j]) and not re.match(r"^#\s+", lines[j]):
                j += 1
            i = j
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# 主笔记模板
# ---------------------------------------------------------------------------

# 自动区标记块（顺序即模板与同步引擎约定）
AUTO_BLOCK_KEYS = ["product", "process", "scenario_rules", "change_log", "deliverables", "timeline"]


def _auto_block(key: str, body: str = "") -> str:
    """生成一对自动区标记包裹的块（模板初始化用，body 为空即空块）。"""
    return f"<!-- PMWB:AUTO:BEGIN key={key} -->\n{body}<!-- PMWB:AUTO:END key={key} -->"


def _replace_auto_block(content: str, key: str, body: str) -> str:
    """替换主笔记中指定 key 的自动区内容（保留标记，不匹配则在对应章节回退插入）。

    仅改写 BEGIN/END 标记之间的文本，人工区（标记之外）永不被动。幂等：
    重复调用结果一致，不会产生重复标记。

    历史/骨架生成笔记若缺少 PMWB:AUTO 标记，则按 key 定位对应章节并插入标记块，
    避免「点了同步但规则没写进主笔记」的问题。
    """
    begin = f"<!-- PMWB:AUTO:BEGIN key={key} -->"
    end = f"<!-- PMWB:AUTO:END key={key} -->"
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.DOTALL)
    if pattern.search(content):
        replacement = f"{begin}\n{body.rstrip(chr(10))}\n{end}"
        return pattern.sub(replacement, content, count=1)

    # Fallback：无标记时按 key 找到对应章节，在章节末尾插入标记块
    return _insert_auto_block_in_section(content, key, body)


# key -> 匹配章节标题的正则（按关键词优先匹配，兼容 business/platform/capability 三套模板）
_AUTO_BLOCK_SECTION_PATTERNS = {
    "product": r"(2\.3|产商品变更|功能迭代轨迹)",
    "process": r"(3\.2|流程变更|流程优化记录|使用与调用轨迹)",
    "scenario_rules": r"(4(?:\.2)?|场景规则|关键规则与权限|关键规则)",
    "change_log": r"(5|优化与变更轨迹|平台变更与问题台账|使用与调用轨迹)",
    "deliverables": r"(6|关联交付物)",
    "timeline": r"(9|业务全过程时间线|平台演进时间线|能力演进时间线|演进)",
}


def _insert_auto_block_in_section(content: str, key: str, body: str) -> str:
    """在 key 对应章节的末尾插入 PMWB:AUTO 标记块（用于无标记的旧笔记回退）。"""
    section_pat = _AUTO_BLOCK_SECTION_PATTERNS.get(key)
    if not section_pat:
        return content

    lines = content.split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
        if not m:
            continue
        level = len(m.group(1))
        heading_text = m.group(2).strip()
        if not re.search(section_pat, heading_text):
            continue
        # 找到该章节结束位置（下一个同级或更高级标题）
        j = i + 1
        while j < len(lines):
            nm = re.match(r"^(#{1,6})\s+", lines[j].strip())
            if nm and len(nm.group(1)) <= level:
                break
            j += 1
        block = f"<!-- PMWB:AUTO:BEGIN key={key} -->\n{body.rstrip(chr(10))}\n<!-- PMWB:AUTO:END key={key} -->\n"
        return "\n".join(lines[:j] + [block] + lines[j:])
    return content


def build_main_note_markdown(
    domain: PmwbBusinessDomain,
    item_id: str,
    created_date: str,
) -> str:
    """按方案 §4.1/4.2 生成业务知识主笔记 Markdown。

    结构：

    - 人工基线章节（业务概述/产商品资费/服务场景/通用规则/关联索引/MOC）由人维护；
    - 自动区（AUTO 标记块）承载系统回流内容，人工区永不被同步覆盖。
    """
    title = f"{domain.domain_name} 业务知识主笔记"
    fm = {
        "item_id": item_id,
        "domain_code": domain.domain_code,
        "domain_name": domain.domain_name,
        "domain_group": domain.domain_group,
        "note_type": "business_main",
        "sub_type": "main",
        "title": title,
        "created_date": created_date,
        "updated_date": created_date,
        "source_type": "manual",
        "tags": ["业务知识", domain.domain_group, domain.domain_name, "主笔记"],
        "related_sub_notes": [],
        "related_reqs": [],
        "related_tickets": [],
        "related_meetings": [],
        "related_issues": [],
        "related_deliverables": [],
    }
    lines = ["---"]
    for k, v in fm.items():
        if isinstance(v, list):
            lines.append(f"{k}: [{', '.join(v)}]" if v else f"{k}: []")
        else:
            lines.append(f"{k}: {v}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {title}")
    lines.append("")
    lines.append("> 本笔记为该业务领域的唯一主入口，**不堆过程细节**；详细过程性内容请通过下方链接跳转到对应需求/工单/会议/运营笔记。")
    lines.append("")
    _group = domain.domain_group
    _alias = _op.group_alias(_group) if _group not in ("business", "platform", "capability", "general") else _group
    if _alias == "capability":
        # 公共能力=特定功能的介绍说明（参考 GIMS 反向地址同步排版）：
        # 按「功能概述→覆盖对象→实现流程与配置→数据说明」组织，
        # 不套具体业务领域的「产商品资费/客户服务 SOP」骨架。
        # §5-§9 保持系统契约（AUTO 区 + §7/§8 rebuild），编号不变。
        lines.extend([
            "## 1. 功能概述",
            "",
            "- **文档定位**：",
            "- **需求来源**：",
            "- **背景与目标**：",
            "- **核心价值**：",
            "- **适用与不适用范围**：",
            "",
            "## 2. 覆盖对象与差异化规则",
            "",
            "### 2.1 覆盖对象清单（人工维护）",
            "",
            "| 对象/产品 | 标识 | 关键属性 | 备注 |",
            "|-----------|------|----------|------|",
            "|           |      |          |      |",
            "",
            "### 2.2 差异化策略与规则（人工维护）",
            "",
            "- ",
            "",
            "### 2.3 功能变更（自动区）",
            "",
            _auto_block("product"),
            "",
            "## 3. 实现流程与配置",
            "",
            "### 3.1 整体流程（人工维护）",
            "",
            "- ",
            "",
            "### 3.2 关键配置（人工维护）",
            "",
            "| 配置项 | 取值 | 说明 |",
            "|--------|------|------|",
            "|        |      |      |",
            "",
            "### 3.3 接口与文件规范（人工维护）",
            "",
            "- ",
            "",
            "### 3.4 流程变更（自动区）",
            "",
            _auto_block("process"),
            "",
            "## 4. 数据说明与规则",
            "",
            "### 4.1 字段定义（人工维护）",
            "",
            "| 字段 | 类型 | 含义 | 取值/来源 |",
            "|------|------|------|-----------|",
            "|      |      |      |           |",
            "",
            "### 4.2 生成与匹配规则（人工维护）",
            "",
            "- ",
            "",
            "### 4.3 场景规则（自动区）",
            "",
            _auto_block("scenario_rules"),
            "",
        ])
    else:
        lines.extend([
            "## 1. 业务概述",
            "",
            "- **业务定义**：",
            "- **目标客户**：",
            "- **核心价值**：",
            "- **涉及系统**：",
            "- **业务Owner**：",
            "- **主笔记维护人**：",
            "",
            "## 2. 产商品与资费体系",
            "",
            "### 2.1 产品矩阵（人工维护）",
            "",
            "| 产品 | 定位 | 目标客户 | 备注 |",
            "|------|------|----------|------|",
            "|      |      |          |      |",
            "",
            "### 2.2 资费与计费规则（人工维护）",
            "",
            "- ",
            "",
            "### 2.3 产品变更（自动区）",
            "",
            _auto_block("product"),
            "",
            "## 3. 客户服务场景 SOP",
            "",
            "### 3.1 常见服务场景（人工维护）",
            "",
            "| 场景 | 责任角色 | 关键步骤 | SLA |",
            "|------|----------|----------|-----|",
            "|      |          |          |     |",
            "",
            "### 3.2 流程变更（自动区）",
            "",
            _auto_block("process"),
            "",
            "## 4. 业务规则",
            "",
            "### 4.1 通用规则（人工维护）",
            "",
            "- ",
            "",
            "### 4.2 场景规则（自动区）",
            "",
            _auto_block("scenario_rules"),
            "",
        ])
    lines.append("## 5. 优化与变更轨迹（自动区）")
    lines.append("")
    lines.append(_auto_block("change_log"))
    lines.append("")
    lines.append("## 6. 关联交付物（自动区）")
    lines.append("")
    lines.append(_auto_block("deliverables"))
    lines.append("")
    lines.append("## 7. 关联过程性内容索引")
    lines.append("")
    lines.append("> 以下链接由系统自动维护，删除或新增关联时会同步更新。")
    lines.append("")
    lines.append("## 8. 相关子笔记 MOC")
    lines.append("")
    lines.append("")
    lines.append("## 9. 业务全过程时间线（自动区）")
    lines.append("")
    lines.append(_auto_block("timeline"))
    lines.append("")

    # §10 关联系统（business/platform 有，capability/general 无）
    # domain_group 在 DB 存中文（"商客业务"/"系统平台"），测试/旧代码用英文别名，
    # 两种都要支持，否则新建领域用中文 group 时 §10 永久缺失（A 骨架本有此节）。
    if _alias in ("business", "platform"):
        sec10_title = (
            "关联系统与接口" if _alias == "business"
            else "关联系统集成（上下游系统对接）"
        )
        lines.append(f"## 10. {sec10_title}")
        lines.append("")
        lines.append("> 人工维护区：列出本业务/平台涉及的上下游系统、对接接口与依赖关系。")
        lines.append("")
        lines.append("| 系统/接口 | 对接方式 | 负责团队 | 备注 |")
        lines.append("|-----------|----------|----------|------|")
        lines.append("|           |          |          |      |")
        lines.append("")
    return "\n".join(lines) + "\n"


# 主笔记标准结构章节定义统一收敛到 obsidian_paths.MAIN_NOTE_SECTIONS（三套：
# business/platform/capability/general），消除此前 knowledge_link_service 旧单套
# 与 obsidian_paths 三套并存的双份/不一致（§3.8 结构标准化）。
from services import obsidian_paths as _op

# zone -> 前端徽标文案（与前端 HubPanel 消费 sec.kind_label 一致）
KIND_LABEL = {"baseline": "人工维护", "auto": "系统自动", "system": "系统维护"}


def _sections_for_group(group: str):
    """按 domain_group 取三类主笔记模板章节（元组：(编号, 标题, 区属性)）。"""
    alias = _op.group_alias(group)
    return _op.MAIN_NOTE_SECTIONS.get(alias, _op.MAIN_NOTE_SECTIONS["general"])


# 主笔记内嵌图片：只允许常见图片格式，杜绝把任意 vault 文件当静态资源外发。
_MAIN_NOTE_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}


def _resolve_main_note_image(note_path: Path, target: str) -> Optional[Path]:
    """把 Obsidian/Markdown 图片相对路径解析为 vault 内的合法图片文件。"""
    rel = unquote((target or "").split("|", 1)[0].strip().replace("\\", "/").lstrip("/"))
    if not rel or ".." in Path(rel).parts:
        return None
    suffix = Path(rel).suffix.lower()
    if suffix not in _MAIN_NOTE_IMAGE_MIME:
        return None
    vault = get_vault_path().resolve()
    candidates = [note_path.parent / rel, vault / rel]
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved != vault and vault not in resolved.parents:
            continue
        if resolved.is_file():
            return resolved
    return None


def _collect_main_note_assets(content: str, obsidian_path: str) -> Dict[str, str]:
    """收集主笔记引用的图片，转为 data URL，供前端 v-html 直接渲染。

    前端主笔记 tab 使用 marked.parse 渲染 Markdown，不认识 Obsidian 的
    `![[...]]` 语法；同时 /api/* 走 JWT 鉴权，<img src> 无法携带 Authorization。
    因此读取主笔记时把图片以 data URL 随响应返回，前端仅做语法替换。
    """
    if not content:
        return {}
    note_path = get_vault_path() / str(obsidian_path or "").replace("\\", "/")
    targets: List[str] = []
    for raw in re.findall(r"!\[\[([^\]]+)\]\]", content):
        targets.append(raw.split("|", 1)[0].strip())
    for raw in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", content):
        target = raw.strip().split()[0] if raw.strip() else ""
        if re.match(r"^(https?:|data:|#)", target, flags=re.I) or target.startswith("/"):
            continue
        targets.append(target)

    assets: Dict[str, str] = {}
    for target in targets:
        if not target or target in assets:
            continue
        image = _resolve_main_note_image(note_path, target)
        if not image:
            continue
        mime = _MAIN_NOTE_IMAGE_MIME[image.suffix.lower()]
        encoded = base64.b64encode(image.read_bytes()).decode("ascii")
        assets[target] = f"data:{mime};base64,{encoded}"
    return assets


def get_main_note_structured(db: Session, domain_code: str) -> Dict:
    """读取某业务领域主笔记，按标准结构返回分章节内容。

    按 domain_group 选三类模板（business/platform/capability），编号前缀与
    生成器（obsidian_paths.build_main_note_skeleton）严格一致（带点编号 2.1），
    修复此前「## 2. 产商品与资费体系」(无点) 匹配不到导致永远"暂无数据"的 bug。
    """
    item = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )
    if not item or not item.obsidian_path:
        return {"domain_code": domain_code, "title": "", "obsidian_path": "", "sections": [], "assets": {}}

    domain = db.query(PmwbBusinessDomain).filter(
        PmwbBusinessDomain.domain_code == domain_code
    ).first()
    group = domain.domain_group if domain else "通用"

    content = read_markdown(item.obsidian_path) or ""

    # 解析全部标题（层级 + 文本）
    headings = []
    for line in content.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
        if m:
            headings.append(m.group(2).strip())

    sections = []
    for no, title, zone in _sections_for_group(group):
        suffix = _op.ZONE_LABEL.get(zone, "")
        target = f"{no} {title}{suffix}".strip()
        matched = None
        for text in headings:
            pm = re.match(r"^(\d+(?:\.\d+)*)\b\s*(.*)$", text)
            if pm and pm.group(1) == no:
                matched = text
                break
        if not matched:
            sections.append({
                "key": no,
                "title": target,
                "kind": zone,
                "kind_label": KIND_LABEL.get(zone, "人工维护"),
                "markdown": "_暂无数据_",
            })
            continue
        md = extract_section(content, matched) or "_暂无数据_"
        sections.append({
            "key": no,
            "title": matched,
            "kind": zone,
            "kind_label": KIND_LABEL.get(zone, "人工维护"),
            "markdown": md,
        })
    return {
        "domain_code": domain_code,
        "item_id": item.id,  # 新增：供前端按 item_id 更新内容
        "title": item.title or "",
        "obsidian_path": item.obsidian_path,
        "sections": sections,
        "content": content,  # 完整 markdown 原文，编辑框使用
        "assets": _collect_main_note_assets(content, item.obsidian_path),  # 图片 data URL，渲染使用
    }


def sync_main_note_from_links(db: Session, domain_code: str) -> dict:
    """把需求/用户故事/关联事件回流到主笔记的自动区，人工区零覆盖，幂等。

    分级策略（kc4-2 保守回流）：

    - 产商品区：已关闭且 product_changed=1 的需求；
    - 业务流程区：已关闭且 process_changed=1 的需求；
    - 变更轨迹：已关闭且 (product_changed|process_changed) 的需求；
    - 场景规则：用户故事 rules 非空（不依赖需求状态，低风险结构化）；
    - 时间线：该 domain 全部 knowledge_link，按 event_date 倒序；
    - 交付物：已关闭需求的 deliverables JSON。

    返回 {domain_code, changed, blocks_written, main_note_path}。
    """
    item = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )
    if not item:
        return {
            "domain_code": domain_code,
            "changed": False,
            "blocks_written": [],
            "main_note_path": None,
            "error": "no_main_note",
        }

    content = read_markdown(item.obsidian_path) or ""
    blocks_written: List[str] = []

    reqs = (
        db.query(PmwbRequirementExt)
        .filter(PmwbRequirementExt.domain_code == domain_code)
        .all()
    )

    # 产商品区：已关闭 + 勾选产商品变更
    product_lines = []
    for r in reqs:
        if r.status == "closed" and (r.product_changed or 0) == 1:
            ver = r.version_required_date.strftime("%Y-%m-%d") if r.version_required_date else "未定"
            product_lines.append(f"- [{r.req_id}] {r.req_name or ''} — 版本要求日 {ver}")
    product_body = "\n".join(product_lines) if product_lines else "_暂无产商品变更_"

    # 业务流程区：已关闭 + 勾选流程变更
    process_lines = []
    for r in reqs:
        if r.status == "closed" and (r.process_changed or 0) == 1:
            process_lines.append(f"- [{r.req_id}] {r.req_name or ''}（流程变更）")
    process_body = "\n".join(process_lines) if process_lines else "_暂无流程变更_"

    # 变更轨迹：已关闭 + 任一变更标记
    change_lines = []
    for r in reqs:
        if r.status == "closed" and ((r.product_changed or 0) == 1 or (r.process_changed or 0) == 1):
            kind = "业务流程" if (r.process_changed or 0) == 1 else "产商品"
            ver = r.version_required_date.strftime("%Y-%m-%d") if r.version_required_date else "未定"
            change_lines.append(f"- {ver} · {kind} · [{r.req_id}] {r.req_name or ''}")
    change_body = "\n".join(change_lines) if change_lines else "_暂无变更轨迹_"

    # 交付物：已关闭需求的 deliverables JSON，优先渲染为 Obsidian 内链
    deliv_lines = []
    for r in reqs:
        if r.status == "closed":
            try:
                ds = json.loads(r.deliverables) if r.deliverables else []
            except Exception:
                ds = []
            if isinstance(ds, list):
                for d in ds:
                    if not isinstance(d, dict):
                        continue
                    note = d.get("note", "")
                    file_name = d.get("file_name", "")
                    # 优先取 deliverables 里的 obsidian_path，回退 manual_obsidian_path
                    obsidian_path = d.get("obsidian_path") or (r.manual_obsidian_path if r.manual_obsidian_path else None)
                    if obsidian_path:
                        link_text = os.path.basename(obsidian_path)
                        deliv_lines.append(
                            f"- [[{obsidian_path}|{link_text}]]（{note}） · [{r.req_id}]"
                        )
                    else:
                        deliv_lines.append(f"- [{r.req_id}] {file_name}（{note}）")
            # 操作手册：唯一真相源为 PmwbReqManual（按系统），已归档的渲染成 Obsidian 内链
            for m in (
                db.query(PmwbReqManual)
                .filter(PmwbReqManual.req_id == r.req_id)
                .all()
            ):
                note = f"操作手册-{m.system_name}" if m.system_name else "操作手册"
                if m.obsidian_path:
                    link_text = os.path.basename(m.obsidian_path)
                    deliv_lines.append(
                        f"- [[{m.obsidian_path}|{link_text}]]（{note}） · [{r.req_id}]"
                    )
                else:
                    deliv_lines.append(f"- [{r.req_id}] {m.file_name}（{note}）")
    deliv_body = "\n".join(deliv_lines) if deliv_lines else "_暂无交付物_"

    # 场景规则：统一走规则沉淀服务（自动识别 + 智能归类 + 幂等指纹）。
    # 与知识中心「规则沉淀」功能共用同一真相源，避免两条写入路径互相覆盖。
    from services.rule_sedimentation import render_scenario_rules_block

    rules_body = render_scenario_rules_block(db, domain_code)

    # 时间线：该 domain 全部关联事件，按 event_date 倒序
    tl = business_timeline(db, domain_code)
    tl_events = tl.get("events", [])
    tl_lines = []
    for e in tl_events:
        date_s = e.get("event_date") or "未定日期"
        title = e.get("source_title") or e.get("source_id")
        tl_lines.append(
            f"- {date_s} · [{e.get('event_label')}] {title}（{e.get('summary') or ''}）"
        )
    tl_body = "\n".join(tl_lines) if tl_lines else "_暂无关联事件_"

    # 应用替换（仅更改标记内文本）
    new_content = content
    block_map = {
        "product": product_body,
        "process": process_body,
        "change_log": change_body,
        "deliverables": deliv_body,
        "scenario_rules": rules_body,
        "timeline": tl_body,
    }
    for key, body in block_map.items():
        new_content = _replace_auto_block(new_content, key, body)
        if not body.startswith("_暂无"):
            blocks_written.append(key)

    changed = False
    if new_content != content:
        changed = _write_auto_refresh(item.obsidian_path, content, new_content)

    return {
        "domain_code": domain_code,
        "changed": changed,
        "blocks_written": blocks_written,
        "main_note_path": item.obsidian_path,
    }



# source_type -> 时间线事件中文标签
EVENT_LABELS = {
    "requirement": "需求",
    "ticket": "开发工单",
    "meeting": "会议",
    "operation": "运营",
    "deliverable": "交付物",
    "key_work": "重点工作",
}

# source_type -> 前端跳转路由
SOURCE_ROUTES = {
    "requirement": "/requirement-delivery",
    "ticket": "/dev-tickets",
    "meeting": "/meeting/list",
    "operation": "/operation/overview",
    "deliverable": "/requirements",
    "key_work": "/key-works",
}


def _resolve_source_title(db: Session, source_type: str, source_id: str):
    """反查关联源记录的标题，用于时间线展示。"""
    if source_type == "requirement":
        r = db.query(PmwbRequirementExt).filter(PmwbRequirementExt.req_id == source_id).first()
        return r.req_name if r else None
    if source_type == "meeting":
        m = db.query(PmwbMeeting).filter(PmwbMeeting.meeting_id == source_id).first()
        return m.title if m else None
    if source_type == "operation":
        o = db.query(PmwbOperationIssue).filter(PmwbOperationIssue.issue_no == source_id).first()
        return o.title if o else None
    if source_type == "ticket":
        t = db.query(PmwbDevTicket).filter(PmwbDevTicket.id == source_id).first()
        return t.title if t else None
    if source_type == "key_work":
        k = db.query(PmwbKeyWork).filter(PmwbKeyWork.id == source_id).first()
        return k.title if k else None
    return None


def _ticket_event(source_type: str, source_id, title, event_dt, summary) -> Dict:
    """把一条「按 domain_code 归属的工单」规范成与时间线事件同构的字典。"""
    et = source_type
    label = EVENT_LABELS.get(et) or et
    route = SOURCE_ROUTES.get(source_type, "")
    ev_date = event_dt.strftime("%Y-%m-%d") if event_dt else None
    return {
        "source_type": source_type,
        "source_id": str(source_id),
        "event_type": et,
        "event_label": label,
        "source_title": title,
        "source_route": route,
        "obsidian_path": None,
        "knowledge_title": None,
        "event_date": ev_date,
        "month": event_dt.strftime("%Y-%m") if event_dt else None,
        "summary": summary,
    }


def _collect_domain_tickets(db: Session, domain_code: str, covered: set) -> List[Dict]:
    """收集按 domain_code 归属但未显式建 knowledge_link 的工单（需求/会议/运营）。

    与 business_timeline API 同源，保证「知识标准化管理」主笔记 §9 时间线与
    时间线 API 一致：既含显式 knowledge_link，也含按 domain_code 归属但
    未显式建关联的工单（去重由 covered 集合控制）。
    """
    out = []
    for r in db.query(PmwbRequirementExt).filter(PmwbRequirementExt.domain_code == domain_code).all():
        sid = r.req_id
        if ("requirement", str(sid)) in covered:
            continue
        out.append(_ticket_event("requirement", sid, r.req_name, r.created_at, ""))
    for m in db.query(PmwbMeeting).filter(PmwbMeeting.domain_code == domain_code).all():
        sid = m.meeting_id
        if ("meeting", str(sid)) in covered:
            continue
        out.append(_ticket_event("meeting", sid, m.title, m.start_time, m.summary or ""))
    for o in db.query(PmwbOperationIssue).filter(PmwbOperationIssue.domain_code == domain_code).all():
        sid = o.issue_no
        if ("operation", str(sid)) in covered:
            continue
        out.append(_ticket_event("operation", sid, o.title, o.created_at or o.discovery_date, o.situation_desc or ""))
    return out


def business_timeline(
    db: Session,
    domain_code: str,
    event_type: Optional[str] = None,
    limit: Optional[int] = None,
) -> Dict:
    """聚合某业务领域全过程时间线。

    数据权威源为 pmwb_knowledge_link（按 domain_code 过滤），每条关联事件携带
    源记录标题、跳转路由、关联主笔记路径，便于双向跳转。按 event_date 倒序，
    缺失日期垫底；类型统计始终为全量口径（供筛选器展示）。
    """
    domain = (
        db.query(PmwbBusinessDomain)
        .filter(PmwbBusinessDomain.domain_code == domain_code)
        .first()
    )
    domain_name = domain.domain_name if domain else domain_code

    links = (
        db.query(PmwbKnowledgeLink)
        .filter(PmwbKnowledgeLink.domain_code == domain_code)
        .all()
    )

    # 全量类型统计（不受过滤影响）
    type_counts: Dict[str, int] = {}
    events = []
    for link in links:
        et = link.event_type or link.source_type
        type_counts[et] = type_counts.get(et, 0) + 1
        item = (
            db.query(PmwbKnowledgeItem)
            .filter(PmwbKnowledgeItem.id == link.knowledge_item_id)
            .first()
        )
        label = EVENT_LABELS.get(et) or EVENT_LABELS.get(link.source_type) or link.source_type
        route = SOURCE_ROUTES.get(link.source_type, "")
        ev_date = link.event_date.strftime("%Y-%m-%d") if link.event_date else None
        events.append(
            {
                "source_type": link.source_type,
                "source_id": link.source_id,
                "event_type": et,
                "event_label": label,
                "source_title": _resolve_source_title(db, link.source_type, link.source_id),
                "source_route": route,
                "obsidian_path": item.obsidian_path if item else None,
                "knowledge_title": item.title if item else None,
                "event_date": ev_date,
                "month": link.event_date.strftime("%Y-%m") if link.event_date else None,
                "summary": link.summary or link.note,
            }
        )

    # 双源：纳入按 domain_code 归属但未显式建关联的工单（需求/会议/运营），
    # 与「知识标准化管理」主笔记 §9 时间线同源去重，保证两端一致。
    covered = {(link.source_type, str(link.source_id)) for link in links}
    for t in _collect_domain_tickets(db, domain_code, covered):
        type_counts[t["event_type"]] = type_counts.get(t["event_type"], 0) + 1
        events.append(t)

    # 倒序：event_date 大的在前，缺失日期垫底（空日期用 0 标志 + 小值保证垫底）
    def _sort_key(e):
        if e["event_date"] is None:
            return (0, "")
        return (1, e["event_date"])

    events.sort(key=_sort_key, reverse=True)

    # 按类型过滤（不影响类型统计）
    if event_type:
        events = [e for e in events if e["event_type"] == event_type]
    total = len(events)

    # 截断
    if limit is not None:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = None
    returned = total
    if limit is not None:
        returned = min(limit, total)
        events = events[:limit]

    event_types = [
        {"value": k, "count": v, "label": EVENT_LABELS.get(k, k)}
        for k, v in sorted(type_counts.items())
    ]

    return {
        "domain_code": domain_code,
        "domain_name": domain_name,
        "total": total,
        "returned": returned,
        "events": events,
        "event_types": event_types,
    }


def business_timeline_global(
    db: Session,
    event_type: Optional[str] = None,
    group: Optional[str] = None,
    limit: Optional[int] = 50,
    days: Optional[int] = None,
) -> Dict:
    """聚合所有业务领域的全过程时间线（全局 Feed）。

    对每个启用领域调用 business_timeline 拿到事件，合并后按 event_date 倒序，
    缺失日期垫底。返回全局统计 + 事件列表 + 分组计数。

    days：只保留最近 N 天（按 event_date 过滤，供首页「本周新增·领域动态」使用）。
    """
    domains = (
        db.query(PmwbBusinessDomain)
        .filter(PmwbBusinessDomain.enabled == True)
        .order_by(PmwbBusinessDomain.sort_order, PmwbBusinessDomain.domain_name)
        .all()
    )
    if group:
        domains = [d for d in domains if d.domain_group == group]

    all_events = []
    type_counts: Dict[str, int] = {}
    group_counts: Dict[str, int] = {}
    for d in domains:
        res = business_timeline(db, d.domain_code, event_type=None, limit=None)
        for ev in res.get("events", []):
            ev["domain_code"] = d.domain_code
            ev["domain_name"] = d.domain_name
            ev["domain_group"] = d.domain_group
            et = ev.get("event_type") or ev.get("source_type")
            type_counts[et] = type_counts.get(et, 0) + 1
            group_counts[d.domain_group] = group_counts.get(d.domain_group, 0) + 1
            all_events.append(ev)

    # 倒序：event_date 大的在前，缺失日期垫底（与原函数一致）
    def _sort_key(e):
        ev_date = e.get("event_date")
        if ev_date is None:
            return (0, "")
        return (1, ev_date)

    all_events.sort(key=_sort_key, reverse=True)

    if event_type:
        all_events = [e for e in all_events if e.get("event_type") == event_type]
    if days:
        # event_date 为 ISO 日期字符串，字典序可比；缺失日期的条目不纳入「最近N天」
        cutoff = (date.today() - timedelta(days=days)).isoformat()
        all_events = [
            e for e in all_events
            if e.get("event_date") and str(e["event_date"]) >= cutoff
        ]
    if limit:
        all_events = all_events[:limit]

    event_types = [
        {"value": k, "count": v, "label": EVENT_LABELS.get(k, k)}
        for k, v in sorted(type_counts.items())
    ]

    return {
        "total": len(domains),
        "event_count": len(all_events),
        "group_counts": group_counts,
        "events": all_events,
        "event_types": event_types,
    }


def _has_meaningful_structure(content: str) -> bool:
    """判断内容是否有合理的章节结构（非测试/占位内容）。"""
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    if len(lines) < 5:
        return False
    # 检测是否为测试内容
    test_patterns = ["新版本测试", "这是更新后的内容", "# 测试", "placeholder"]
    if any(p in content for p in test_patterns):
        return False
    # 检测是否有实际章节标题（## 开头）
    has_heading = any(l.startswith("## ") for l in lines)
    return has_heading


def preserve_user_content_with_standard_sections(existing: str, template: str) -> str:
    """智能合并：保留用户已有内容，确保标准§7（关联索引）章节存在。

    策略：
    1. 如果用户内容已经有意义，保留并补充缺失的标准章节
    2. 解析现有内容中的所有章节
    3. 检查是否已有§7关联索引章节
    4. 如果没有，添加标准§7骨架
    5. 将模板中其他标准章节作为补充
    """
    # 解析现有内容的章节
    existing_blocks = _split_by_headings(existing)

    # 收集用户已有章节标题
    existing_titles = {b[1] for b in existing_blocks if b[1]}

    # 检查是否已有§7关联索引
    has_section_7 = any("7" in t or "关联" in t for t in existing_titles)

    # 解析模板的章节
    template_blocks = _split_by_headings(template)
    template_by_title = {b[1]: b for b in template_blocks if b[1]}

    # 构建结果：优先使用用户内容，缺失的从模板补充
    result_blocks = []
    used_template_titles = set()

    # 先添加用户内容
    for block in existing_blocks:
        level, title, content = block
        if title and title in template_by_title and title not in used_template_titles:
            # 用户有该章节且模板也有，优先用用户的
            pass  # 直接使用用户内容
        result_blocks.append(block)
        if title:
            used_template_titles.add(title)

    # 再补充模板中缺失的标准章节
    for title, block in template_by_title.items():
        if title not in used_template_titles:
            # 模板有但用户没有，补充进来
            result_blocks.append(block)
            used_template_titles.add(title)

    # 如果没有§7，显式添加
    if not has_section_7:
        if "7. 关联过程性内容索引" in template_by_title:
            result_blocks.append(template_by_title["7. 关联过程性内容索引"])
        else:
            result_blocks.append((2, "7. 关联过程性内容索引", "\n- 暂无关联内容\n"))

    # 重新构建Markdown
    lines = []
    for i, block in enumerate(result_blocks):
        if i > 0:
            lines.append("")
        level, title, content = block
        if level > 0:
            lines.append(f"{'#' * level} {title}")
        lines.append(content.strip())

    return "\n".join(lines)


def _split_by_headings(content: str) -> list:
    """按章节标题分割内容，返回 [(level, title, content), ...]。"""
    blocks = []
    current_level = None
    current_title = None
    current_lines = []

    for line in content.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            # 保存上一段
            if current_level is not None:
                blocks.append((current_level, current_title, "\n".join(current_lines).rstrip()))
            current_level = len(m.group(1))
            current_title = m.group(2).strip()
            current_lines = []
        else:
            current_lines.append(line)

    # 保存最后一段
    if current_level is not None:
        blocks.append((current_level, current_title, "\n".join(current_lines).rstrip()))

    return blocks


def merge_with_existing_content(existing: str, template: str) -> str:
    """非破坏性合并：保留用户已有内容，只补全标准章节的骨架。

    策略：
    1. 从 template 提取所有标准章节（## 1 ~ ## 14 等）
    2. 从 existing 提取已有内容（按相同章节标题匹配）
    3. 优先使用 existing 的内容，缺失的章节用 template 的骨架填充
    4. existing 中未匹配到任何标准章节的内容，保留为"附加内容"
    5. 返回合并后的完整内容：标准章节在前，附加内容在后
    """
    # 解析模板所有章节
    template_sections = {}
    current_section = None
    current_lines = []
    for line in template.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            if current_section is not None:
                template_sections[current_section] = "\n".join(current_lines).rstrip()
            level = len(m.group(1))
            title = m.group(2).strip()
            current_section = (level, title)
            current_lines = [line]
        else:
            if current_section is not None:
                current_lines.append(line)
    if current_section is not None:
        template_sections[current_section] = "\n".join(current_lines).rstrip()

    # 解析现有内容所有章节
    existing_sections = {}
    current_section = None
    current_lines = []
    for line in existing.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            if current_section is not None:
                existing_sections[current_section] = "\n".join(current_lines).rstrip()
            level = len(m.group(1))
            title = m.group(2).strip()
            current_section = (level, title)
            current_lines = [line]
        else:
            if current_section is not None:
                current_lines.append(line)
    if current_section is not None:
        existing_sections[current_section] = "\n".join(current_lines).rstrip()

    # 合并：优先使用现有内容
    merged = []
    unmatched_existing = []
    for section_key, content in template_sections.items():
        if section_key in existing_sections and existing_sections[section_key].strip():
            # 使用现有内容（非空）
            merged.append(existing_sections[section_key])
        else:
            # 使用模板骨架
            merged.append(content)

    # 收集未匹配到标准章节的现有内容（附加内容）
    for section_key, content in existing_sections.items():
        if section_key not in template_sections and content.strip():
            unmatched_existing.append(content)

    # 将附加内容追加到末尾
    if unmatched_existing:
        merged.append("\n\n".join(unmatched_existing))

    return "\n\n".join(merged)


def create_main_note(db: Session, domain_code: str) -> dict:
    """新建业务知识主笔记：生成标准模板文件 + 建知识索引（幂等：已存在则返回现有）。

    非破坏性修复：如果文件已存在且有内容，保留用户内容并补全标准章节骨架。
    """
    from core.config import settings
    domain = (
        db.query(PmwbBusinessDomain)
        .filter(PmwbBusinessDomain.domain_code == domain_code)
        .first()
    )
    if not domain:
        raise NotFoundException(f"业务领域 '{domain_code}' 不存在")

    title = f"{domain.domain_name} 业务知识主笔记"
    # 已有主笔记则直接返回
    existing = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.title == title)
        .first()
    )
    if existing:
        return {"created": False, "item": _item_dict(existing)}

    # 目录：01-业务知识/{domain_group}/{domain_name}/
    base_dir = f"01-业务知识/{domain.domain_group}/{domain.domain_name}"
    rel_path = f"{base_dir}/{sanitize_filename(title)}.md"

    item_id = _gen_item_id()
    created_date = datetime.now().strftime("%Y-%m-%d")

    # 非破坏性修复：检查文件是否已存在
    vault_path = Path(settings.OBSIDIAN_VAULT_PATH).resolve()
    note_file = vault_path / rel_path.replace("\\", "/")

    if note_file.exists():
        # 文件已存在：幂等处理，绝不把第二份模板叠加到已有内容上。
        # 重复章节/AUTO 块的根因就是此前此处调用 merge_with_existing_content，
        # 把「A 骨架(obsidian_paths)」与「B 标准模板(本模块)」按标题精确匹配合并；
        # 两套章节体系不同（## 2.1 产商品体系 vs ### 2.1 产品矩阵），全部未匹配
        # → 整份追加，frontmatter 亦丢失。改为三分支幂等：
        existing_content = read_markdown(rel_path) or ""
        skeleton = _op.build_main_note_skeleton(domain.domain_name, domain.domain_group)
        is_blank = not existing_content.strip() or not _has_meaningful_structure(existing_content)
        is_pure_skeleton = existing_content.strip() == skeleton.strip()
        if is_blank or is_pure_skeleton:
            # 空文件，或建领域时 ensure_domain_dir 生成的纯骨架（无人工内容）：
            # 用标准模板覆盖，保证单一模板 + 完整 frontmatter。
            md = build_main_note_markdown(domain, item_id, created_date)
        else:
            # 已有实质内容：按标准模板重排（幂等、人工正文零改写）。
            # 旧 normalize 只删重复标题行，会把 A 骨架+B 模板混排原样固化。
            md = restructure_main_note_content(
                existing_content, domain, item_id, created_date
            )
        write_markdown(rel_path, md, protect_if_modified=False)
    else:
        # 文件不存在，创建新文件（唯一标准模板）
        md = build_main_note_markdown(domain, item_id, created_date)
        write_markdown(rel_path, md, protect_if_modified=False)

    item = PmwbKnowledgeItem(
        item_id=item_id,
        title=title,
        category="product",
        sub_category="主笔记",
        tags="业务知识,主笔记",
        obsidian_path=rel_path,
        source_type="manual",
        source_id=domain_code,
        domain_code=domain_code,
        note_type="main",
        summary=f"{domain.domain_name} 业务知识主笔记（业务概述/产商品资费/SOP/规则/变更轨迹/交付物）",
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"created": True, "item": _item_dict(item)}


def _repair_damaged_main_note(db: Session, domain: PmwbBusinessDomain, obsidian_rel_path: str) -> None:
    """修复受损主笔记：按标准模板重排结构，人工正文零改写（幂等）。

    旧实现把模板块与用户块按标题拼接，会丢 frontmatter、把 H1 挤到中部、
    复制 AUTO 块——全库保活每次都把已修好的文件再次搞乱。
    统一走 restructure_main_note_content（已规范则幂等短路）；§7/§8 由调用方 rebuild。

    公共能力例外（2026-11-29）：公共能力笔记保留各自的「功能介绍说明」原始结构，
    不套统一模板重排。老大明确本轮统一模板调整失败、GIMS 被改废需恢复原始；
    保活若继续 restructure 会把恢复的原始结构再次打散。新建公共能力领域由
    _sync_create_vault 直接落标准模板，不依赖保活。§7/§8 自动区仍由调用方回填。
    """
    # 公共能力：跳过结构重排，只让调用方 rebuild §7/§8 自动区。
    if _op.group_alias(domain.domain_group) == "capability":
        return
    existing_content = read_markdown(obsidian_rel_path)
    if not existing_content:
        return
    item = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain.domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )
    if not item:
        return
    item_id = item.item_id or _gen_item_id()
    created_date = datetime.now().strftime("%Y-%m-%d")
    new_content = restructure_main_note_content(
        existing_content, domain, item_id, created_date
    )
    if new_content == existing_content:
        return
    write_markdown(obsidian_rel_path, new_content, protect_if_modified=False)
    logger.info("重排主笔记结构: %s (%s)", domain.domain_name, obsidian_rel_path)
def _item_dict(item: PmwbKnowledgeItem) -> dict:
    return {
        "id": item.id,
        "item_id": item.item_id,
        "title": item.title,
        "category": item.category,
        "sub_category": item.sub_category,
        "tags": item.tags,
        "obsidian_path": item.obsidian_path,
        "domain_code": item.domain_code,
        "note_type": getattr(item, "note_type", "sub"),
        "summary": item.summary,
    }


def ensure_domain_main_note(db: Session, domain_code: str) -> dict:
    """确保某业务领域存在唯一主笔记（系统自动保活）；不存在则按标准模板创建。

    返回 {created: bool, item: {...}}。
    """
    domain = (
        db.query(PmwbBusinessDomain)
        .filter(PmwbBusinessDomain.domain_code == domain_code)
        .first()
    )
    if not domain:
        raise NotFoundException(f"业务领域 '{domain_code}' 不存在")
    existing = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )
    if existing:
        return {"created": False, "item": _item_dict(existing)}
    return create_main_note(db, domain_code)


def _check_structure_integrity(db: Session, domain_code: str) -> bool:
    """检查主笔记结构完整性（松绑模式：只检查§7关联索引是否存在，不要求所有章节填充）。

    理由：用户的主笔记内容格式不固定（有些是业务规则、销户场景等自定义章节），
    强制检查14节标准结构会导致大量误判。改为检查关键机制——§7自动关联是否维护即可。
    """
    item = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )
    if not item or not item.obsidian_path:
        return False

    content = read_markdown(item.obsidian_path) or ""
    if not content:
        return False

    lines = content.splitlines()

    # 松绑检查 ①：只要求「关联索引」章节存在且非空
    # 标题编号允许缺省（历史笔记有写成「##  关联过程性内容索引」无编号的情况），
    # 也兼容 platform/capability 模板的「关联内容索引」。
    idx_pat = re.compile(r"^(#{1,3})\s*(?:\d+(?:\.\d+)*\s*[.、]?\s*)?关联(?:过程性)?内容索引")
    for i, line in enumerate(lines):
        m = idx_pat.match(line.strip())
        if not m:
            continue
        level = len(m.group(1))
        section_lines = []
        for j in range(i + 1, len(lines)):
            nxt = lines[j]
            hm = re.match(r"^(#{1,6})\s+", nxt.strip())
            if hm and len(hm.group(1)) <= level:
                break
            section_lines.append(nxt)
        if "\n".join(section_lines).strip():
            return True

    # 松绑检查 ②：自定义格式笔记（如用 `# 1. 业务概述` 一级标题）没有标准编号章节时，
    # 只要有 5 个以上标题即视为内容完整，避免把排版不同的正常笔记误判为「结构不全」。
    headings = [l for l in lines if re.match(r"^#{1,3}\s+\S", l.strip())]
    return len(headings) >= 5


def _scannable_leaf_domains(db: Session) -> List[PmwbBusinessDomain]:
    """返回所有应参与主笔记健康扫描/保活的启用业务领域（叶子领域）。

    口径与 business_domain.list_tree 一致：
    - 「伞节点」= 被其他领域引用为 parent_id 的分组容器（商客业务/系统平台/公共能力/通用
      等大类），必须排除，否则覆盖率等业务指标会被算错（曾出现 107%）。
    - 「孤儿叶子」= parent_id 为空且未被引用为 parent 的真实业务领域（如 zqzs 商客智企助手、
      jtxz 集团选址），它们已被 list_tree 按 domain_group 挂到分组下、会出现在前端驾驶舱，
      若漏扫会被前端误判「缺主笔记」。
    """
    umbrella_ids = {
        row[0]
        for row in db.query(PmwbBusinessDomain.parent_id)
        .filter(PmwbBusinessDomain.parent_id.isnot(None))
        .distinct()
        .all()
    }
    return (
        db.query(PmwbBusinessDomain)
        .filter(PmwbBusinessDomain.enabled == True)
        .filter(
            (PmwbBusinessDomain.parent_id.isnot(None))
            | (~PmwbBusinessDomain.id.in_(umbrella_ids))
        )
        .order_by(PmwbBusinessDomain.domain_group, PmwbBusinessDomain.sort_order)
        .all()
    )


def domain_main_note_health(db: Session) -> list:
    """批量扫描启用领域的主笔记健康状态，供前端驾驶舱统计与一键修复入口。"""
    from db.models import PmwbKnowledgeItem, PmwbBusinessDomain, PmwbRequirementExt, PmwbOperationIssue, PmwbMeeting
    from datetime import datetime, timedelta
    from pathlib import Path
    from core.config import settings
    # 只统计真实业务领域（叶子）：排除伞节点，但纳入孤儿叶子（见 _scannable_leaf_domains），
    # 避免孤儿领域被前端误判「缺主笔记」。
    domains = _scannable_leaf_domains(db)
    main_count = (
        db.query(PmwbKnowledgeItem.domain_code, func.count().label("c"))
        .filter(PmwbKnowledgeItem.note_type == "main")
        .group_by(PmwbKnowledgeItem.domain_code)
        .all()
    )
    main_map = {row.domain_code: row.c for row in main_count}
    sub_count = (
        db.query(PmwbKnowledgeItem.domain_code, func.count().label("c"))
        .filter(PmwbKnowledgeItem.note_type != "main")
        .group_by(PmwbKnowledgeItem.domain_code)
        .all()
    )
    sub_map = {row.domain_code: row.c for row in sub_count}
    req_count = (
        db.query(PmwbRequirementExt.domain_code, func.count().label("c"))
        .filter(PmwbRequirementExt.domain_code.isnot(None))
        .group_by(PmwbRequirementExt.domain_code)
        .all()
    )
    req_map = {row.domain_code: row.c for row in req_count}
    issue_count = (
        db.query(PmwbOperationIssue.domain_code, func.count().label("c"))
        .filter(PmwbOperationIssue.domain_code.isnot(None))
        .group_by(PmwbOperationIssue.domain_code)
        .all()
    )
    issue_map = {row.domain_code: row.c for row in issue_count}
    meeting_count = (
        db.query(PmwbMeeting.domain_code, func.count().label("c"))
        .filter(PmwbMeeting.domain_code.isnot(None))
        .group_by(PmwbMeeting.domain_code)
        .all()
    )
    meeting_map = {row.domain_code: row.c for row in meeting_count}

    # 本周新增知识统计
    week_ago = datetime.now() - timedelta(days=7)
    weekly_new_count = (
        db.query(func.count(PmwbKnowledgeItem.id))
        .filter(PmwbKnowledgeItem.created_at >= week_ago)
        .scalar() or 0
    )

    # 僵尸知识统计（90天未更新）
    zombie_deadline = datetime.now() - timedelta(days=90)
    zombie_count = (
        db.query(func.count(PmwbKnowledgeItem.id))
        .filter(PmwbKnowledgeItem.updated_at <= zombie_deadline)
        .scalar() or 0
    )

    # 检查 Obsidian 文件是否存在（用于补全 DB 缺失的记录）
    vault_path = Path(settings.OBSIDIAN_VAULT_PATH).resolve()
    obsidian_files = {}  # domain_code -> rel_path
    for d in domains:
        # vault_path 为空的领域跳过文件探测，避免 None.replace 抛错拖垮整批
        if not d.vault_path:
            continue
        # 规范化vault_path：统一使用正斜杠，确保跨平台兼容
        vpath_norm = (vault_path / d.vault_path.replace("\\", "/")).resolve()
        # 文件名统一用权威 main_note_filename（"{领域名} 业务知识主笔记.md"，带空格）
        filename = main_note_filename(d.domain_name)
        note_file = vpath_norm / filename
        if note_file.exists():
            obsidian_files[d.domain_code] = str(note_file.relative_to(vault_path))

    results = []
    for d in domains:
        mc = main_map.get(d.domain_code, 0)
        sc = sub_map.get(d.domain_code, 0)
        rc = req_map.get(d.domain_code, 0)
        ic = issue_map.get(d.domain_code, 0)
        mt = meeting_map.get(d.domain_code, 0)

        # 检查 Obsidian 文件是否存在
        obsidian_exists = d.domain_code in obsidian_files

        # has_main_note: DB 有记录 OR Obsidian 文件存在
        has_main = mc > 0 or obsidian_exists

        # 结构完整性：检查主笔记内容填充率（至少80%标准章节有数据）
        structure_ok = _check_structure_integrity(db, d.domain_code)

        results.append({
            "domain_code": d.domain_code,
            "domain_name": d.domain_name,
            "domain_group": d.domain_group,
            "has_main_note": has_main,
            "structure_ok": structure_ok,
            "knowledge_count": sc,
            "requirement_count": rc,
            "issue_count": ic,
            "meeting_count": mt,
            "vault_path": d.vault_path,
            "weekly_new_count": weekly_new_count,
            "zombie_count": zombie_count,
            "obsidian_file_exists": obsidian_exists,
            "needs_db_index": obsidian_exists and not mc,
        })
    return results


def ensure_domain_main_notes(db: Session) -> dict:
    """为所有「有子笔记但缺主笔记」的启用业务领域自动保活主笔记，并重建子笔记摘要索引。

    增强：同时检查 Obsidian 文件是否存在，若存在但 DB 未索引则补全记录。
    """
    from pathlib import Path
    from core.config import settings
    # 排除伞节点但纳入孤儿叶子（见 _scannable_leaf_domains），避免孤儿领域主笔记不被保活/补索引。
    domains = _scannable_leaf_domains(db)
    created = 0
    ensured = 0
    indexed = 0  # 新增：从 Obsidian 补全 DB 索引

    # 构建 Obsidian 文件路径映射（快速查找）
    # 铁律：DB 的 obsidian_path 才是权威落位——历史笔记文件名无空格
    # （集团充值/一键订购），用 main_note_filename 推算永远探测不到，
    # 导致这些领域跳过 _repair_damaged_main_note、错乱永久残留。
    vault_path = Path(settings.OBSIDIAN_VAULT_PATH).resolve()
    obsidian_files = {}
    for d in domains:
        try:
            main_row = (
                db.query(PmwbKnowledgeItem.obsidian_path)
                .filter(PmwbKnowledgeItem.domain_code == d.domain_code)
                .filter(PmwbKnowledgeItem.note_type == "main")
                .first()
            )
            if main_row and main_row.obsidian_path:
                db_note = (vault_path / main_row.obsidian_path.replace("\\", "/")).resolve()
                if db_note.exists():
                    obsidian_files[d.domain_code] = str(db_note.relative_to(vault_path))
                    continue
            # 兜底：DB 无记录时按模板推算（新建领域首次保活）
            if not d.vault_path:
                continue
            vpath_norm = (vault_path / d.vault_path.replace("\\", "/")).resolve()
            filename = main_note_filename(d.domain_name)
            note_file = vpath_norm / filename
            if note_file.exists():
                obsidian_files[d.domain_code] = str(note_file.relative_to(vault_path))
        except Exception as exc:  # 单个领域路径异常不影响全局
            logger.warning("ensure_main_notes: 探测 Obsidian 主笔记失败 %s: %s", d.domain_code, exc)

    errors = []  # 单领域失败明细，避免一个领域异常导致整批 500

    for d in domains:
        try:
            kind = _ensure_one_domain_main_note(db, d, obsidian_files)
        except Exception as exc:
            # 回滚该领域未提交的改动，保证后续领域不受污染
            try:
                db.rollback()
            except Exception:
                pass
            logger.warning("ensure_main_notes: 领域 %s 处理失败: %s", d.domain_code, exc)
            errors.append({"domain_code": d.domain_code, "reason": str(exc)})
            continue

        if kind == "created":
            created += 1
        elif kind == "indexed":
            indexed += 1
        if kind:
            ensured += 1

    return {
        "domains_scanned": len(domains),
        "main_notes_created": created,
        "main_notes_ensured": ensured,
        "db_indexed_from_obsidian": indexed,
        "errors": errors,
    }


def _ensure_one_domain_main_note(db: Session, d, obsidian_files: dict) -> str:
    """处理单个领域的主笔记保活，异常由调用方兜底。

    返回处理类型：created（新建主笔记）/ indexed（从 Obsidian 补 DB 索引）/
    ensured（已有主笔记，重建子笔记摘要）/ 空字符串（无需处理）。
    """
    # 检查 DB 中是否已有主笔记记录
    main = (
        db.query(PmwbKnowledgeItem.id)
        .filter(PmwbKnowledgeItem.domain_code == d.domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )

    # 情况1: DB 有记录 → 先重排结构，再从 DB 回填 §7/§8 自动区
    if main:
        # 顺序不能反：restructure 会清空 §7/§8 交给 rebuild，
        # 先 rebuild 再重排会把刚回填的索引抹掉。
        if d.domain_code in obsidian_files:
            try:
                _repair_damaged_main_note(db, d, obsidian_files[d.domain_code])
            except Exception as e:
                logger.warning("修复主笔记失败 %s: %s", d.domain_code, e)
        rebuild_main_note_subnotes(db, d.domain_code)
        rebuild_main_note_section7(db, d.domain_code)
        return "ensured"

    # 情况2: DB 无记录，但 Obsidian 文件存在 → 补全 DB 索引
    if d.domain_code in obsidian_files:
        obsidian_rel_path = obsidian_files[d.domain_code]
        # 创建 DB 记录但不覆盖 Obsidian 文件
        item = PmwbKnowledgeItem(
            item_id=_gen_item_id(),
            title=f"{d.domain_name} 业务知识主笔记",
            category="product",
            sub_category="主笔记",
            tags="业务知识，主笔记",
            obsidian_path=obsidian_rel_path,
            source_type="manual",
            source_id=d.domain_code,
            domain_code=d.domain_code,
            note_type="main",
            summary=f"{d.domain_name} 业务知识主笔记（业务概述/产商品资费/SOP/规则/变更轨迹/交付物）",
        )
        db.add(item)
        db.commit()
        db.refresh(item)
        rebuild_main_note_section7(db, d.domain_code)
        return "indexed"

    # 情况3: DB 无记录，Obsidian 文件也不存在 → 若有子笔记则创建新主笔记
    has_sub = (
        db.query(PmwbKnowledgeItem.id)
        .filter(PmwbKnowledgeItem.domain_code == d.domain_code)
        .filter(PmwbKnowledgeItem.note_type != "main")
        .first()
    )
    if has_sub:
        ensure_domain_main_note(db, d.domain_code)
        rebuild_main_note_subnotes(db, d.domain_code)
        rebuild_main_note_section7(db, d.domain_code)
        return "created"

    return ""


def rebuild_main_note_section7(db: Session, domain_code: str) -> bool:
    """重建主笔记 §7「关联过程性内容索引」，让「结构不全(§7为空)」的领域同步后转完整。

    - 主笔记已有 pmwb_knowledge_link 关联记录 → 委托 _rebuild_linked_section（权威口径）。
    - 否则按 domain_code 直属对象（需求/运营工单/会议/子知识）聚合生成 §7；即使全部为空
      也写占位，保证 §7 非空（_check_structure_integrity 要求），且绝不删除 §7。
    - 只替换 §7 区块，人工区零覆盖；内容未变不写（幂等）。
    """
    item = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )
    if not item or not item.obsidian_path:
        return False

    links = (
        db.query(PmwbKnowledgeLink)
        .filter(PmwbKnowledgeLink.knowledge_item_id == item.id)
        .all()
    )
    if links:
        _rebuild_linked_section(db, item, links)
        return True

    # 无 link 记录：从 domain_code 直属对象聚合（不依赖 link 表）
    reqs = (
        db.query(PmwbRequirementExt)
        .filter(PmwbRequirementExt.domain_code == domain_code)
        .all()
    )
    issues = (
        db.query(PmwbOperationIssue)
        .filter(PmwbOperationIssue.domain_code == domain_code)
        .all()
    )
    meetings = (
        db.query(PmwbMeeting)
        .filter(PmwbMeeting.domain_code == domain_code)
        .all()
    )
    sub_notes = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type != "main")
        .all()
    )

    lines = ["> 以下链接由系统自动维护，删除或新增关联时会同步更新。", ""]
    has_any = False
    if reqs:
        has_any = True
        lines.append("### 关联需求")
        for r in reqs:
            lines.append(f"- [[{r.req_id}]] {r.req_name or ''}".rstrip())
        lines.append("")
    if issues:
        has_any = True
        lines.append("### 关联运营工单")
        for it in issues:
            lines.append(f"- [[{it.issue_no}]] {it.title or ''}".rstrip())
        lines.append("")
    if meetings:
        has_any = True
        lines.append("### 关联会议")
        for mt in meetings:
            lines.append(f"- [[{mt.meeting_id}]] {mt.title or ''}".rstrip())
        lines.append("")
    if sub_notes:
        has_any = True
        lines.append("### 关联知识")
        for kn in sub_notes:
            if kn.obsidian_path:
                link_text = os.path.basename(kn.obsidian_path)
                lines.append(f"- [[{kn.obsidian_path}|{link_text}]]")
            else:
                lines.append(f"- {kn.title or ''}".rstrip())
        lines.append("")
    if not has_any:
        lines.append("_暂无关联内容_")

    new_section = "\n".join(lines).rstrip()
    content = read_markdown(item.obsidian_path) or ""
    new_content = append_or_replace_section(content, "7. 关联过程性内容索引", new_section)
    if new_content != content:
        _write_auto_refresh(item.obsidian_path, content, new_content)
    return True


def rebuild_main_note_subnotes(db: Session, domain_code: str) -> bool:
    """重建主笔记正文「## 相关子笔记 MOC」章节：聚合该领域全部子笔记的标题+摘要（自动汇总）。"""
    main = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )
    if not main or not main.obsidian_path:
        return False
    sub_notes = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type != "main")
        .order_by(PmwbKnowledgeItem.updated_at.desc())
        .all()
    )
    lines = [
        "> 以下子笔记摘要由系统自动维护（按更新时间倒序），新增/删除子笔记或改动摘要时同步更新。",
        "",
    ]
    if not sub_notes:
        lines.append("_暂无子笔记_")
        lines.append("")
    else:
        for n in sub_notes:
            summary = (n.summary or "").strip().replace("\n", " ")
            lines.append(f"- **[{n.title}]({n.obsidian_path})** — {summary or '（无摘要）'}")
        lines.append("")
    section = "\n".join(lines).rstrip()
    content = read_markdown(main.obsidian_path)
    if content is None:
        return False
    # heading 必须与模板 §8 完全一致，否则会匹配不到而在文末追加无编号 MOC，
    # 造成「§8 空 + 文末有内容」双章节。
    new_content = append_or_replace_section(content, "8. 相关子笔记 MOC", section)
    if new_content != content:
        _write_auto_refresh(main.obsidian_path, content, new_content)
    return True


# ---------------------------------------------------------------------------
# kc-4 T7：向后兼容别名（原 services/knowledge_link.py 收敛到本模块单一实现）
# 关联逻辑只此一处：维护 DB 关联 + frontmatter related_* + 正文「## 7. 关联过程性内容索引」。
# services/knowledge_link.py 仅做 re-export 薄壳，外部统一从本模块导入。
# ---------------------------------------------------------------------------

# 早期「## 关联对象」章节同步版的向后兼容标签（现统一用正文第 7 章索引）
SOURCE_LABELS_LEGACY = {
    "requirement": "需求",
    "ticket": "开发工单",
    "operation": "运营工单",
    "meeting": "会议",
    "deliverable": "交付物",
    "key_work": "重点工作",
}


def _get_or_create_item_by_path(
    db: Session, obsidian_path: str, domain_code: Optional[str] = None
) -> PmwbKnowledgeItem:
    """按 Obsidian 路径获取或新建知识条目（来自早期 knowledge_link 的兼容实现）。"""
    existing = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.obsidian_path == obsidian_path)
        .first()
    )
    if existing:
        return existing
    from services.knowledge import knowledge_item_service  # 局部导入避免循环依赖

    content = read_markdown(obsidian_path) or ""
    title = parse_title(content) or obsidian_path.split("/")[-1].replace(".md", "")
    return knowledge_item_service.create(
        db,
        {
            "item_id": f"KNOW-AUTO-{abs(hash(obsidian_path)) % 100000:05d}",
            "title": title,
            "category": "关联",
            "sub_category": "业务知识",
            "tags": "关联",
            "obsidian_path": obsidian_path,
            "source_type": "manual",
            "source_id": obsidian_path,
            "domain_code": domain_code,
            "summary": title,
        },
    )


def link_to_item(
    db: Session,
    source_type: str,
    source_id: str,
    knowledge_item_id: int,
    link_type: str = "main",
    note: Optional[str] = None,
    domain_code: Optional[str] = None,
) -> dict:
    """兼容别名：原 services.knowledge_link.link_to_item（按来源关联指定知识条目）。"""
    return link_note(
        db,
        knowledge_item_id=knowledge_item_id,
        source_type=source_type,
        source_id=source_id,
        link_type=link_type,
        domain_code=domain_code,
        note=note,
    )


def link_to_path(
    db: Session,
    source_type: str,
    source_id: str,
    obsidian_path: str,
    link_type: str = "main",
    note: Optional[str] = None,
    domain_code: Optional[str] = None,
) -> dict:
    """兼容别名：原 services.knowledge_link.link_to_path（按 Obsidian 路径关联）。"""
    item = _get_or_create_item_by_path(db, obsidian_path, domain_code)
    return link_to_item(db, source_type, source_id, item.id, link_type, note, domain_code)


def unlink_by_link_id(db: Session, link_id: int) -> bool:
    """兼容别名：按 link_id 取消关联（原 services.knowledge_link.unlink）。"""
    link = db.query(PmwbKnowledgeLink).filter(PmwbKnowledgeLink.id == link_id).first()
    if not link:
        return False
    return unlink(db, link.knowledge_item_id, link.source_type, link.source_id)


# 别名：list_links == list_by_source（同签名）
list_links = list_by_source

# 别名：早期「## 关联对象」章节同步 == 现 frontmatter+正文索引同步（superset）
_sync_backlinks = _sync_frontmatter_and_section


# ---------------------------------------------------------------------------
# kc-4 T8：主笔记落盘完整性 + 结构清理（幂等、不破坏 vault 文件）
# ---------------------------------------------------------------------------

def strip_bases_metadata(content: str) -> str:
    """剥离 Obsidian Bases 污染正文的内容（如 `## page: 平台概述 | category: 首页` 等 page 定义）。

    仅移除 Bases 专属标记行（page 定义行、独立 properties: 块及其缩进子行），不触碰业务章节。幂等。
    """
    lines = content.split("\n")
    out: List[str] = []
    skip_bases_props = False
    for ln in lines:
        if re.match(r"^#{1,6}\s*page\s*:", ln):
            continue
        if re.match(r"^\s*properties\s*:\s*$", ln):
            skip_bases_props = True
            continue
        if skip_bases_props:
            if re.match(r"^\s+\S", ln):
                continue
            skip_bases_props = False
        out.append(ln)
    return "\n".join(out)


def dedup_duplicate_sections(content: str) -> str:
    """移除正文中重复出现的同级 H2 章节（保留首次出现）。

    针对「末尾重复 ## 7. 关联过程性内容索引」等增量写入未去重乱象：当某个 H2 标题文本
    此前已出现过，则删除该标题及其后文（直到下一个 H2/H1 或文件尾）。幂等。
    """
    lines = content.split("\n")
    h2_pat = re.compile(r"^##\s+(.*)$")
    seen: set = set()
    out: List[str] = []
    i = 0
    n = len(lines)
    while i < n:
        m = h2_pat.match(lines[i])
        if m:
            title = m.group(1).strip()
            if title in seen:
                i += 1
                while i < n and not re.match(r"^#{1,2}\s+", lines[i]):
                    i += 1
                continue
            seen.add(title)
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def dedup_auto_blocks(content: str) -> str:
    """去重同一 AUTO key 的标记块：保留首个「有内容」的块，删除其余空块/重复块。

    重复根因之一：A 骨架(_暂无数据_)与 B 标准模板(空块)都写了同 key 的 AUTO 块，
    叠加后同 key 出现 2 次甚至 3 次，同步引擎只会回填到其中一处，另一处永久空。
    本函数保证每个 key 恰好一个块；若存在非空块则保留内容最丰富的那个，幂等。
    """
    pat = re.compile(
        r"<!--\s*PMWB:AUTO:BEGIN\s+key=(\w+)\s*-->(.*?)<!--\s*PMWB:AUTO:END\s+key=\1\s*-->",
        re.DOTALL,
    )
    matches = list(pat.finditer(content))
    if len(matches) <= 1:
        return content
    # 统计每个 key 的块，选内容最丰富（非空、非"_暂无数据_"）的一块保留
    keep_span: dict = {}
    by_key: Dict[str, list] = {}
    for m in matches:
        by_key.setdefault(m.group(1), []).append(m)

    def _richness(m) -> int:
        body = m.group(2).strip()
        if not body or body == "_暂无数据_":
            return 0
        return len(body)

    for key, ms in by_key.items():
        best = max(ms, key=_richness)
        keep_span[(best.start(), best.end())] = True
    out_parts = []
    last = 0
    for m in matches:
        out_parts.append(content[last:m.start()])
        if (m.start(), m.end()) in keep_span:
            out_parts.append(m.group(0))
        last = m.end()
    out_parts.append(content[last:])
    result = "".join(out_parts)
    # 清理因删块留下的连续 3+ 空行
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result


def ensure_frontmatter(content: str, domain, item_id: str, created_date: str) -> str:
    """补全 YAML frontmatter：缺失则新建，残缺（如缺 item_id）则在原块内补键。幂等。"""
    body = content.lstrip("\n")
    if not body.startswith("---"):
        title = f"{domain.domain_name} 业务知识主笔记"
        fm = {
            "item_id": item_id,
            "domain_code": domain.domain_code,
            "domain_name": domain.domain_name,
            "domain_group": domain.domain_group,
            "note_type": "business_main",
            "sub_type": "main",
            "title": title,
            "created_date": created_date,
            "updated_date": created_date,
            "source_type": "manual",
            "tags": ["业务知识", domain.domain_group, domain.domain_name, "主笔记"],
        }
        lines = ["---"]
        for k, v in fm.items():
            lines.append(f"{k}: [{', '.join(v)}]" if isinstance(v, list) and v else (f"{k}: []" if isinstance(v, list) else f"{k}: {v}"))
        lines.append("---")
        lines.append("")
        return "\n".join(lines) + body

    # 已有 frontmatter：找第一个 --- 结束位，检查必需键，缺则补
    lines = body.split("\n")
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return content
    present = set()
    for ln in lines[1:end]:
        mm = re.match(r"^([\w-]+)\s*:", ln)
        if mm:
            present.add(mm.group(1))
    required = {
        "item_id": item_id,
        "domain_code": domain.domain_code,
        "domain_name": domain.domain_name,
        "domain_group": domain.domain_group,
        "note_type": "business_main",
        "sub_type": "main",
        "title": f"{domain.domain_name} 业务知识主笔记",
        "created_date": created_date,
    }
    missing = [(k, v) for k, v in required.items() if k not in present]
    if not missing:
        return content
    add_lines = [f"{k}: {v}" for k, v in missing]
    new_lines = lines[:end] + add_lines + lines[end:]
    return "\n".join(new_lines)


def normalize_main_note_content(existing: str) -> str:
    """非破坏性幂等清理：去重复章节 + 去重 AUTO 块 + 剥离 Bases 污染。

    关键顺序（修复「去重章节连带删掉 AUTO 回填内容」）：
    1. 先按 key 抽取全文所有 AUTO 块的有效内容（跳过 _暂无数据_/空块）；
    2. 去重重复 H2 章节（此时块可能被连带删掉，无妨，内容已在内存）；
    3. 对剩余的每个 AUTO key，用已抽取的内容通过 _replace_auto_block 回填；
       若该 key 的块已被章节去重删光，则 _replace_auto_block 回退按章节插入。
    这样既保证每 key 唯一块，又不丢失同步引擎回填的真实内容。
    人工正文（非 AUTO 块、非重复 H2）零改写。
    """
    out = strip_bases_metadata(existing)
    pat = re.compile(
        r"<!--\s*PMWB:AUTO:BEGIN\s+key=(\w+)\s*-->(.*?)<!--\s*PMWB:AUTO:END\s+key=\1\s*-->",
        re.DOTALL,
    )
    # 1) 抽取每个 key 的最丰富内容
    best_body: Dict[str, str] = {}
    for m in pat.finditer(out):
        key = m.group(1)
        body = m.group(2).strip()
        if not body or body == "_暂无数据_":
            continue
        if key not in best_body or len(body) > len(best_body[key]):
            best_body[key] = body
    # 2) 去重重复章节（可能连带删掉块）
    out = dedup_duplicate_sections(out)
    # 3) 清理残留的空块（每个 key 只留「第一个」块位置），再回填最丰富内容
    #    先把同 key 的多个块折叠成一个空块占位
    seen = set()

    def _collapse(m):
        key = m.group(1)
        if key in seen:
            return ""
        seen.add(key)
        return _auto_block(key, "")

    out = pat.sub(_collapse, out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    # 4) 回填内容（_replace_auto_block 幂等；无块时按章节回退插入）
    for key, body in best_body.items():
        out = _replace_auto_block(out, key, body)
    return out


# ---------------------------------------------------------------------------
# 结构规范化：把「A 骨架 + B 标准模板混排」的错乱主笔记重排为标准结构。
# 与 normalize_main_note_content（只去重、保原顺序）不同，本函数会按标准模板
# 章节顺序重新组装，专治「H1 流窜到中部 / §1-§9 空壳在前而 ### 内容在后 /
# frontmatter 丢失 / 无编号 MOC 残留」。仅用于存量修复工具，不改 create_main_note。
# ---------------------------------------------------------------------------

# 章节编号 -> 是否在标准模板中保留其标题+正文（None 表示由 AUTO 块承载，不整段搬）
def _parse_note_blocks(content: str) -> List[Dict]:
    """把正文切成标题块：[{level, no, title, body}]。no 为编号前缀（如 '2.1'），无编号用 ''。

    与 get_main_note_structured 的编号识别一致（^\\d+(?:\\.\\d+)*）。标题层级 1-6。
    """
    lines = content.splitlines()
    marks = []
    for idx, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
        if not m:
            continue
        level = len(m.group(1))
        text = m.group(2).strip()
        pm = re.match(r"^(\d+(?:\.\d+)*)\b\s*(.*)$", text)
        marks.append({
            "idx": idx,
            "level": level,
            "no": pm.group(1) if pm else "",
            "title": text,
        })
    blocks = []
    for k, mk in enumerate(marks):
        end = marks[k + 1]["idx"] if k + 1 < len(marks) else len(lines)
        body = "\n".join(lines[mk["idx"] + 1:end]).strip("\n")
        blocks.append({**mk, "body": body})
    return blocks


def _meaningful(body: str) -> bool:
    """判断章节正文是否为实质内容（排除空/占位/纯引用说明）。"""
    if not body or not body.strip():
        return False
    txt = body.strip()
    placeholders = {
        "_暂无数据_", "- ", "|      |      |          |      |",
        "|      |          |          |     |", "|           |          |          |      |",
    }
    if txt in placeholders or txt.startswith("_暂无"):
        return False
    # 只含「> 以下…由系统自动维护」说明行也视为空
    only_note = all(
        (not l.strip()) or l.strip().startswith("> 以下") or l.strip().startswith("> 本笔记")
        for l in txt.splitlines()
    )
    return not only_note


def _strip_orphan_moc(body: str) -> str:
    """剥离错乱文件中混入其它章节正文的孤儿 MOC 说明行（§8 由 rebuild 重建，不搬运）。

    只删整行严格等于说明/占位的行，避免误伤「_暂无子笔记_（人工备注：…）」等人工正文。
    """
    drop_exact = {
        "> 以下子笔记摘要由系统自动维护（按更新时间倒序），新增/删除子笔记或改动摘要时同步更新。",
        "_暂无子笔记_",
    }
    kept = [l for l in body.split("\n") if l.strip() not in drop_exact]
    return "\n".join(kept).rstrip("\n")


def _is_standard_structure(content: str) -> bool:
    """判断是否已是规范结构（frontmatter + 单个 H1 在前 + 章节编号升序 + 无孤儿 MOC）。

    用于 restructure 幂等短路：已规范文件直接返回原文，绝不重建（否则会清空
    rebuild 回填的 §7/§8 索引，或覆盖人工在 frontmatter 里补的元数据）。
    """
    if not content or not content.strip():
        return False
    lines = content.split("\n")
    if not content.startswith("---"):
        return False
    fm_end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if fm_end is None:
        return False
    h1 = [i for i, l in enumerate(lines) if re.match(r"^# ", l)]
    if len(h1) != 1 or not (fm_end < h1[0] <= fm_end + 5):
        return False
    if any(l.strip() == "## 相关子笔记 MOC" for l in lines):
        return False
    heads = [int(m.group(1)) for l in lines for m in [re.match(r"^## (\d+)\.", l)] if m]
    return heads == sorted(heads) and len(heads) == len(set(heads))


def _merge_frontmatter(original: str, structured_body: str, domain) -> str:
    """保留原 frontmatter 的既有键（含人工补的 related_*、created_date），只补齐缺失键。

    structured_body 是已归位的标准正文（不含 frontmatter）——只从 original 取 frontmatter
    键值，绝不把原始错乱正文带回来（审查#5 + 避免覆盖归位结果）。
    """
    if not original.lstrip().startswith("---"):
        return structured_body
    lines = original.split("\n")
    fm_end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if fm_end is None:
        return structured_body
    std = build_main_note_markdown(domain, "PLACEHOLDER", "1970-01-01")
    std_lines = std.split("\n")
    std_end = next((i for i in range(1, len(std_lines)) if std_lines[i].strip() == "---"), None)
    std_fm = {}
    for l in std_lines[1:std_end]:
        if ":" in l:
            k, v = l.split(":", 1)
            std_fm[k.strip()] = v.strip()
    orig_keys = set()
    for l in lines[1:fm_end]:
        if ":" in l:
            orig_keys.add(l.split(":", 1)[0].strip())
    merged_fm = lines[1:fm_end]
    for k, v in std_fm.items():
        if k not in orig_keys:
            merged_fm.append(f"{k}: {v}")
    # structured_body 是 build_main_note_markdown 的输出，自带 frontmatter，需剥离
    body_lines = structured_body.split("\n")
    body_start = next(
        (i for i in range(1, len(body_lines)) if body_lines[i].strip() == "---"),
        0,
    )
    body = "\n".join(body_lines[body_start + 1:]).lstrip("\n")
    return "---\n" + "\n".join(merged_fm) + "\n---\n\n" + body


def _manual_section_loss(original: str, restructured: str) -> int:
    """统计重排后 §1-§4 人工正文行的丢失数（N./N\\./N、 三种编号均识别）。

    只比对「实质人工正文行」：排除 AUTO 块、标题、占位、表格分隔、自动区说明。
    """
    def collect(text: str) -> List[str]:
        out: List[str] = []
        in_auto = False
        sec = ""
        for line in text.splitlines():
            s = line.strip()
            m = re.match(r"^#{1,2}\s+(\d+)\s*[.\\、]", s)
            if m:
                sec = m.group(1)
            if "PMWB:AUTO:BEGIN" in s:
                in_auto = True
                continue
            if "PMWB:AUTO:END" in s:
                in_auto = False
                continue
            if in_auto or not s or sec not in ("1", "2", "3", "4"):
                continue
            if re.match(r"^#{1,6}\s", s) or s.startswith("<!--") or s == "---":
                continue
            if s.startswith("> ") or s.startswith("_暂无"):
                continue
            if re.match(r"^\|[-:|]+\|$", s) or set(s) <= set("|- "):
                continue
            out.append(s)
        return out

    return len([x for x in collect(original) if x not in set(collect(restructured))])


def restructure_main_note_content(
    content: str,
    domain,
    item_id: str,
    created_date: str,
    force: bool = False,
) -> str:
    """把错乱主笔记重排为标准结构（frontmatter + H1 + §1..§N 顺序）。

    force=True 仅用于模板升级迁移：对已规范文件也按新模板重排（人工正文仍零改写）；
    生产保活链路必须保持默认 False，否则每次保活都会抹掉 §7/§8 回填。

    归位规则：
    - 以 build_main_note_markdown 生成的标准模板为骨架（唯一真相源）；
    - 按编号把错乱文件各章节的实质正文搬入对应标准章节（跳过空壳/占位）；
    - AUTO 块按 key 抽取全文最丰富内容回填（沿用 normalize 的抽取逻辑）；
    - 自动区（§5/§6/§7/§8/§9）不从旧文件整段搬运：5/6/9 由 AUTO 块回填，
      §7/§8 关联索引留空交给 rebuild_main_note_section7/subnotes 从 DB 全量重建，
      避免新旧索引反复叠加且保证幂等。

    幂等：对已规范的文件再跑一次结果一致。人工区正文零改写（只换位置，不改字）。
    """
    # 幂等短路：已是规范结构直接返回原文（绝不重建，保住 §7/§8 回填与人工元数据）
    if not force and _is_standard_structure(content):
        return content.rstrip("\n") + "\n"

    std = build_main_note_markdown(domain, item_id, created_date)
    blocks = _parse_note_blocks(content)

    # 标准模板：编号 -> 标题；以及「父编号集合」（有子章节的编号，如 2/3/4）
    std_blocks = _parse_note_blocks(std)
    no_to_title = {b["no"]: b["title"] for b in std_blocks if b["no"]}
    parent_nos = {no.split(".")[0] for no in no_to_title if "." in no}

    AUTO_SECTION_NOS = {"5", "6", "7", "8", "9"}
    # 编号 -> 该编号下所有块的实质正文（去重、保序）；非标准编号单独收进 misc
    by_no: Dict[str, List[str]] = {}
    misc: List[str] = []
    AUTO_SPLIT = re.compile(
        r"<!--\s*PMWB:AUTO:BEGIN\s+key=\w+\s*-->.*?<!--\s*PMWB:AUTO:END\s+key=\w+\s*-->",
        re.DOTALL,
    )

    def add_body(no: str, body: str):
        body = _strip_orphan_moc(AUTO_SPLIT.sub("", body).strip("\n"))  # 只取 AUTO 标记外的人工正文
        if not _meaningful(body):
            return
        bucket = by_no.setdefault(no, [])
        if body not in bucket:
            bucket.append(body)

    for b in blocks:
        title = b["title"]
        if b["level"] == 3 and title in ("关联需求", "关联运营工单", "关联会议", "关联交付物"):
            continue  # §7 由 rebuild 从 DB 重建
        if b["level"] == 2 and title == "相关子笔记 MOC":
            continue  # §8 由 rebuild 从 DB 重建
        if b["no"]:
            add_body(b["no"], b["body"])
        else:
            # 无编号人工章节（如 H1 下的引言说明、人工补充说明）保留到 §1 引言
            if b["level"] >= 2 and _meaningful(b["body"]):
                misc.append(b["body"])

    # 归位：叶子编号整节替换；父编号（有子节）只把正文作为引言追加到子节树之前，
    # 绝不整节替换（审查#1：否则父节正文会连带删掉 ### 子节与其中 AUTO 块）。
    for no, bodies in by_no.items():
        if no in AUTO_SECTION_NOS:
            continue  # 5/6/9 由 AUTO 回填、7/8 由 rebuild 重建，不整段搬运
        title = no_to_title.get(no)
        if not title:
            # 非标准编号（如 2.9 人工自定义章节）保留到 misc 区，不静默丢弃
            misc.append(f"### {title}\n" + "\n\n".join(bodies))
            continue
        merged = "\n\n".join(bodies)
        if no in parent_nos:
            std = _prepend_to_section(std, title, merged)
        else:
            std = _replace_section_by_title(std, title, merged)

    # 无编号/非标准编号的人工正文：追加到 §1 之后（不丢人工内容）
    if misc:
        std = _append_to_section(std, no_to_title.get("1", "1. 业务概述"), "\n\n".join(misc))

    # 保留原 frontmatter 的既有键（created_date / item_id / related_* 等），只补缺键
    std = _merge_frontmatter(content, std, domain)

    # AUTO 块：按 key 抽取全文最丰富内容（跳过空/占位），按行去重合并多个非空块
    pat = re.compile(
        r"<!--\s*PMWB:AUTO:BEGIN\s+key=(\w+)\s*-->(.*?)<!--\s*PMWB:AUTO:END\s+key=\1\s*-->",
        re.DOTALL,
    )
    best_lines: Dict[str, List[str]] = {}
    for m in pat.finditer(content):
        key, body = m.group(1), m.group(2).strip()
        if not body or body.startswith("_暂无"):
            continue
        bucket = best_lines.setdefault(key, [])
        for line in body.split("\n"):
            if line.strip() and line not in bucket:
                bucket.append(line)
    for key, lines in best_lines.items():
        std = _replace_auto_block(std, key, "\n".join(lines))

    # 防丢护栏：转义编号（如 GIMS 的 ## 1\.1 / # 4、）会被通用解析器错配，
    # 重排会静默丢弃大量 §1-§4 人工正文。宁可原样返回（结构暂乱）也不丢内容。
    if _manual_section_loss(content, std) > 0:
        logger.warning("重排跳过：§1-§4 人工正文会丢失 %s (%s)", domain.domain_code, item_id)
        return content.rstrip("\n") + "\n"

    return std.rstrip("\n") + "\n"


def _section_body_span(lines: List[str], title: str):
    """返回 (标题行i, 正文起, 正文止) 或 None。正文止为下一同级/更高级标题行号。"""
    exact = re.compile(r"^#{1,6}\s+" + re.escape(title) + r"\s*$")
    for i, line in enumerate(lines):
        if exact.match(line.strip()):
            lvl = len(line.strip()) - len(line.strip().lstrip("#"))
            j = i + 1
            while j < len(lines):
                lm = re.match(r"^(#{1,6})\s+", lines[j].strip())
                if lm and len(lm.group(1)) <= lvl:
                    break
                j += 1
            return i, i + 1, j
    return None


def _prepend_to_section(content: str, title: str, prefix: str) -> str:
    """在章节正文最前面插入内容（父章节引言用），保留其下的子节树。幂等。"""
    lines = content.split("\n")
    span = _section_body_span(lines, title)
    if not span:
        return content
    _, start, _ = span
    if prefix.strip() in "\n".join(lines[start:start + 30]):
        return content
    merged = prefix.strip() + "\n\n" + "\n".join(lines[start:]).lstrip("\n")
    return "\n".join(lines[:start] + merged.split("\n"))


def _append_to_section(content: str, title: str, extra: str) -> str:
    """向章节正文末尾追加内容，幂等。"""
    lines = content.split("\n")
    span = _section_body_span(lines, title)
    if not span:
        return content
    _, start, end = span
    seg = "\n".join(lines[start:end])
    if extra.strip() in seg:
        return content
    new_seg = seg.rstrip("\n") + "\n\n" + extra.strip() + "\n"
    return "\n".join(lines[:start] + new_seg.split("\n") + lines[end:])


def _replace_section_by_title(content: str, title: str, new_body: str) -> str:
    """按完整标题文本（如 '2.1 产品矩阵（人工维护）'）精确替换章节正文，保留其余。"""
    lines = content.split("\n")
    exact = re.compile(r"^#{1,6}\s+" + re.escape(title) + r"\s*$")
    out: List[str] = []
    i = 0
    n = len(lines)
    replaced = False
    while i < n:
        if exact.match(lines[i].strip()):
            replaced = True
            lvl = len(lines[i].strip()) - len(lines[i].strip().lstrip("#"))
            out.append(lines[i])
            out.append("")
            j = i + 1
            while j < n:
                lm = re.match(r"^(#{1,6})\s+", lines[j].strip())
                if lm and len(lm.group(1)) <= lvl:
                    break
                j += 1
            out.extend(new_body.split("\n"))
            out.append("")
            i = j
            continue
        out.append(lines[i])
        i += 1
    if not replaced:
        return content
    return "\n".join(out)


def cleanup_duplicate_main_notes(db: Session) -> dict:
    """按 domain_code 去重主笔记索引（DB 级，非破坏 vault 文件）。

    同域存在多份 note_type='main' 时，保留 obsidian_path 匹配规范路径的那份（或首份），
    其余软标记为 'main_dup'（从主笔记视图排除，vault 文件保留）。幂等。
    """
    mains = db.query(PmwbKnowledgeItem).filter(PmwbKnowledgeItem.note_type == "main").all()
    by_domain: Dict[str, List[PmwbKnowledgeItem]] = {}
    for it in mains:
        by_domain.setdefault(it.domain_code or "", []).append(it)

    relabeled = 0
    domains_with_dups = 0
    for dc, items in by_domain.items():
        if len(items) <= 1:
            continue
        domains_with_dups += 1
        keep = None
        domain = db.query(PmwbBusinessDomain).filter(PmwbBusinessDomain.domain_code == dc).first()
        if domain:
            canonical = _op.main_note_rel_path(domain.domain_name, domain.domain_group)
            for it in items:
                if it.obsidian_path == canonical:
                    keep = it
                    break
        if keep is None:
            keep = items[0]
        for it in items:
            if it.id != keep.id:
                it.note_type = "main_dup"
                relabeled += 1
    if relabeled:
        db.commit()
    return {"domains_with_dups": domains_with_dups, "notes_relabeled": relabeled}


def scan_damaged_notes(db: Session) -> dict:
    """扫描受损主笔记，返回详细报告。

    检测两类问题：
    1. structure_incomplete: 文件存在但章节填充率低（疑似被覆盖）
    2. missing_file: DB有记录但Obsidian文件不存在
    """
    from pathlib import Path
    from core.config import settings

    domains = _scannable_leaf_domains(db)

    vault_path = Path(settings.OBSIDIAN_VAULT_PATH).resolve()
    damaged = []

    for d in domains:
        # 检查文件是否存在
        vpath_norm = (vault_path / d.vault_path.replace("\\", "/")).resolve()
        # 主文件名用权威 main_note_filename（带空格）；alt 保留兼容早期无空格历史文件
        filename = main_note_filename(d.domain_name)
        alt_filename = f"{d.domain_name}业务知识主笔记.md"
        note_file = vpath_norm / filename
        alt_note_file = vpath_norm / alt_filename
        obsidian_exists = note_file.exists() or alt_note_file.exists()

        # 获取DB记录
        item = (
            db.query(PmwbKnowledgeItem)
            .filter(PmwbKnowledgeItem.domain_code == d.domain_code)
            .filter(PmwbKnowledgeItem.note_type == "main")
            .first()
        )

        if not obsidian_exists:
            damaged.append({
                "domain_code": d.domain_code,
                "domain_name": d.domain_name,
                "damage_type": "missing_file",
                "symptom": "Obsidian文件不存在",
                "expected_path": str(vpath_norm / filename),
                "db_record": item is not None,
            })
            continue

        # 检查结构完整性
        if item and item.obsidian_path:
            struct_ok = _check_structure_integrity(db, d.domain_code)
            if not struct_ok:
                damaged.append({
                    "domain_code": d.domain_code,
                    "domain_name": d.domain_name,
                    "damage_type": "structure_incomplete",
                    "symptom": "章节填充率低，疑似内容被覆盖或清空",
                    "obsidian_path": item.obsidian_path,
                })

    return {
        "total_scanned": len(domains),
        "damaged_count": len(damaged),
        "damaged_notes": damaged,
    }


def repair_section_7(db: Session, domain_code: str) -> dict:
    """为指定领域的主笔记补充§7关联过程性内容索引章节（如果缺失）。

    策略：
    1. 读取现有主笔记内容
    2. 检查是否已存在§7章节
    3. 如果不存在，追加标准§7章节骨架
    4. 如果存在但为空，填充关联数据

    返回 {domain_code, success, action, content_length}。
    """
    item = (
        db.query(PmwbKnowledgeItem)
        .filter(PmwbKnowledgeItem.domain_code == domain_code)
        .filter(PmwbKnowledgeItem.note_type == "main")
        .first()
    )
    if not item or not item.obsidian_path:
        return {"domain_code": domain_code, "success": False, "action": "no_item", "error": "未找到主笔记记录"}

    content = read_markdown(item.obsidian_path) or ""
    if not content:
        return {"domain_code": domain_code, "success": False, "action": "empty_content", "error": "内容为空"}

    # 检查是否已存在§7章节
    section_7_pattern = r"^##\s*7\s*[\.、]?\s*关联过程性内容索引"
    has_section_7 = any(re.match(section_7_pattern, line.strip(), re.IGNORECASE) for line in content.splitlines())

    if has_section_7:
        # §7已存在，检查是否有内容
        lines = content.splitlines()
        section_7_start = None
        for i, line in enumerate(lines):
            if re.match(section_7_pattern, line.strip(), re.IGNORECASE):
                section_7_start = i
                break

        if section_7_start is not None:
            # 收集§7章节内容
            section_7_lines = []
            for j in range(section_7_start + 1, len(lines)):
                next_line = lines[j].strip()
                if next_line.startswith("##"):
                    break
                section_7_lines.append(lines[j])
            section_7_content = "\n".join(section_7_lines).strip()

            if section_7_content and section_7_content != "_暂无关联内容_":
                return {"domain_code": domain_code, "success": True, "action": "already_has_content", "content_length": len(content)}

    # 需要添加或修复§7章节
    new_section = "## 7. 关联过程性内容索引\n\n> 以下链接由系统自动维护，删除或新增关联时会同步更新。\n\n- 暂无关联内容\n"

    if has_section_7:
        # 替换现有§7章节
        lines = content.splitlines()
        new_lines = []
        skip_mode = False
        for i, line in enumerate(lines):
            if re.match(section_7_pattern, line.strip(), re.IGNORECASE):
                new_lines.append(new_section.rstrip())
                skip_mode = True
                continue
            if skip_mode:
                if line.strip().startswith("##"):
                    skip_mode = False
                    new_lines.append(line)
                # 否则跳过原§7章节内容
                continue
            new_lines.append(line)
        content = "\n".join(new_lines)
    else:
        # 追加§7章节
        if not content.endswith("\n"):
            content += "\n"
        content += new_section

    # 写回文件
    write_markdown(item.obsidian_path, content, protect_if_modified=False)

    return {"domain_code": domain_code, "success": True, "action": "added_section_7", "content_length": len(content)}
