"""公共能力主笔记「最小结构整理」——只修硬伤，不套统一模板，不补内容。

背景（老大 2026-11-29 定调）：
- GIMS 反向地址同步：内容完全不动，保持原始。
- 其余 10 份：只修结构硬伤（两段叠加 / H1 流窜 / frontmatter / 重复 AUTO / 重复 MOC），
  按各自实际内容整理，不套统一模板、不编造内容。不追求「结构规范」表面指标。

观察到的事实：
- 每份是「两段模板叠加」：H1 前骨架段（§1-9 占位空壳）+ H1 后正文段（§2.1-4.2），
  两段各有独有实质内容（工单链接 / 会议链接 / 表格数据 / 规则），不能简单二选一删除。
- H1 流窜到文件中部/末尾；部分无 frontmatter；尾部重复空 MOC / 重复空 AUTO。

整理规则（保守，保段落原貌）：
1. 去 frontmatter，切出 H1 前（骨架段）+ H1 后（正文段）；H1 统一提到最前。
2. 两段正文按「章节块」合并：
   - 按标题（## / ###）切块，块 = 标题 + 其后正文（原样保留，含表格/列表/链接）。
   - 以「标题规范化文本」为键去重；同键保留内容更丰富的块（空壳块让位给实质块）。
   - 无标题的引言行（如文档定位）保留到最前。
3. AUTO 块：全文同 key 只保留内容最丰富的一个（纯暂无丢弃）。
4. 重复「相关子笔记 MOC」：保留含子笔记链接的，其余空 MOC 删除。
5. 空占位（`- **业务定义**：` 空值 / `> 人工维护区...` / `_暂无_` / 空表头+空数据表格）删除。
6. 防丢：原文「实质文本行」（去 frontmatter/AUTO 标记/占位/空表头）必须全部仍在新文本中。
7. 幂等：整理后复跑结果一致。

用法：
    python scripts/tidy_capability_notes.py            # dry_run
    python scripts/tidy_capability_notes.py --apply     # 写盘
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(os.path.dirname(__file__), "..", "backend", ".env"))
from db.base import SessionLocal  # noqa: E402
from db.models import PmwbKnowledgeItem  # noqa: E402
from utils.obsidian import read_markdown, write_markdown  # noqa: E402

CODES = ["bcrh", "cj-xs", "group-recharge", "htfz", "jtxz",
         "qxgl", "sk-wqgd", "yjdg", "DEHB", "skcsp"]

AUTO_RE = re.compile(
    r"<!--\s*PMWB:AUTO:BEGIN\s+key=(\w+)\s*-->(.*?)<!--\s*PMWB:AUTO:END\s+key=\1\s*-->",
    re.DOTALL,
)
FILLER_RE = re.compile(
    "|".join(re.escape(p) for p in [
        "人工维护区，自动沉淀不覆盖", "自动区：由业务事件自动回流",
        "系统维护区，由 vault_sync", "请补充内容",
        "本笔记由 PMWB 知识中心自动生成骨架", "本笔记为该业务领域的唯一主入口",
        "以下链接由系统自动维护", "以下子笔记摘要由系统自动维护",
        "由系统自动维护", "系统自动汇总", "人工请勿直接编辑", "系统自动维护",
        "人工无需手改", "点击链接可直接在 Obsidian 中打开",
        "_暂无子笔记_", "_暂无关联内容_", "_暂无数据_", "_暂无变更轨迹_",
        "_暂无交付物_", "_暂无产商品变更_", "_暂无流程变更_", "_暂无场景规则_",
        "_暂无关联事件_", "不堆过程细节",
    ])
)
EMPTY_FIELD_RE = re.compile(r"^-\s+\*\*[^*]+\*\*：\s*$")
HEAD_RE = re.compile(r"^(#{2,6})\s+(.+)$")
TABLE_HEADERS = {
    "产品", "定位", "目标客户", "备注", "场景", "责任角色", "关键步骤", "SLA",
    "日期", "变更内容", "原因/背景", "影响范围", "关联需求", "交付物", "类型",
    "存储路径", "来源工单", "更新日期", "配置项", "取值", "说明", "功能特性",
    "系统", "角色", "标签维度", "标签类型",
}


def frontmatter(lines):
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return lines[: i + 1], lines[i + 1 :]
    return [], lines


def find_h1(lines):
    for i, line in enumerate(lines):
        s = line.strip()
        if re.match(r"^#\s+", s) and not re.match(r"^##\s", s):
            return i
    return None


def norm_title(title):
    """章节标题规范化：去 # 前缀 / 编号 / 后缀，用于同键去重。"""
    t = title.strip()
    level = len(re.match(r"^(#+)", t).group(1)) if re.match(r"^(#+)", t) else 0
    t = re.sub(r"^#+\s*", "", t)  # 先去 # 前缀
    t = re.sub(r"^\d+(\.\d+)*[\.、]?\s*", "", t)  # 去前导编号（含 3.1 多级）
    t = re.sub(r"^[（(].*?[）)]\s*", "", t)
    t = re.sub(r"[（(](自动区|人工维护|系统维护|系统自动)[）)]", "", t)
    t = re.sub(r"\s+", "", t)
    return f"L{level}:{t}"  # 保留层级，避免 ## 与 ### 同名误合并


def is_filler_line(s):
    if not s:
        return True
    if s == "---":
        return True
    if FILLER_RE.search(s):
        return True
    if EMPTY_FIELD_RE.match(s):
        return True
    if s == "-":  # 空列表占位
        return True
    if s.startswith("<!--"):
        return True
    # 表格分隔行（|------|）不是 filler：表格渲染必需，跟随表头保留
    return False


def substance(text_or_lines):
    """实质文本行集合（防丢用）：非空/非占位/非 AUTO 标记/非表格分隔。"""
    text = text_or_lines if isinstance(text_or_lines, str) else "\n".join(text_or_lines)
    text = AUTO_RE.sub("", text)
    out = set()
    in_auto = False
    for line in text.splitlines():
        s = line.strip()
        if "PMWB:AUTO:BEGIN" in s:
            in_auto = True
            continue
        if "PMWB:AUTO:END" in s:
            in_auto = False
            continue
        if in_auto or is_filler_line(s):
            continue
        if s.startswith("#"):
            continue  # 标题允许重组
        # 表格行：只有「数据行」（首格非 known-header 且有实际内容）才算实质文本。
        # 表头/分隔行/空数据行是模板骨架，删除不算丢内容。
        if s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if not any(cells):
                continue
            if all(c in TABLE_HEADERS for c in cells):
                continue
            if re.match(r"^[-: ]+$", cells[0]):
                continue
        out.add(s)
    return out


def block_score(block_lines):
    """块的实质分：实质正文行数（表格数据行/列表/链接算，标题不算）。"""
    n = 0
    for l in block_lines:
        s = l.strip()
        if not s or s.startswith("#") or is_filler_line(s):
            continue
        n += 1
    return n


def parse_blocks(lines):
    """按标题切块 -> [(title_or_None, [lines])]，保留完整段落结构。"""
    blocks = []
    cur_title, cur = None, []
    for line in lines:
        m = HEAD_RE.match(line.strip())
        if m:
            if cur_title is not None or cur:
                blocks.append((cur_title, cur))
            cur_title, cur = line.strip(), [line]
        else:
            cur.append(line)
    if cur_title is not None or cur:
        blocks.append((cur_title, cur))
    return blocks


def tidy(text, domain_code, domain_name, item_id):
    lines = text.splitlines()
    fm, body = frontmatter(lines)

    # 幂等短路：已是整理态（单 H1 在首、无第二段模板叠加、无重复 AUTO/MOC）
    h1s = [i for i, l in enumerate(body) if re.match(r"^#\s", l.strip())]
    auto_keys = re.findall(r"PMWB:AUTO:BEGIN\s+key=(\w+)", text)
    moc_cnt = len(re.findall(r"^##\s+.*相关子笔记\s*MOC", text, re.M))
    if (len(h1s) == 1 and h1s[0] <= 2 and len(auto_keys) == len(set(auto_keys))
            and moc_cnt <= 1):
        return text.rstrip("\n") + "\n"

    # 全文最丰富 AUTO 块
    full = "\n".join(body)
    autos = {}
    for m in AUTO_RE.finditer(full):
        key, raw = m.group(1), m.group(2).strip()
        # 只排除纯空块（_暂无..._/空）——规则块正文含「人工请勿直接编辑」说明，
        # 不能用 FILLER_RE 判空，否则会误删整块实质规则。
        body_lines = [l.strip() for l in raw.splitlines() if l.strip()]
        meaningful = [l for l in body_lines
                      if not l.startswith(">") and not l.startswith("_暂无")
                      and not FILLER_RE.search(l)]
        if not meaningful:
            continue
        if key not in autos or len(raw) > len(autos[key][1]):
            autos[key] = (key, raw, m.group(0))

    # 去 AUTO 块后的正文（保留段落结构）
    clean = AUTO_RE.sub("", full).splitlines()
    h1_idx = find_h1(clean)
    h1_line = clean[h1_idx].strip() if h1_idx is not None else f"# {domain_name} 业务知识主笔记"
    if h1_idx is not None:
        clean = clean[:h1_idx] + clean[h1_idx + 1:]

    # 引言行（无标题、非空、非占位）提到最前
    intro = []
    rest = []
    for l in clean:
        s = l.strip()
        if not HEAD_RE.match(s) and s and not is_filler_line(s) and not rest:
            intro.append(s)
        else:
            rest.append(l)
    clean = rest

    # 切块 + 同标题去重（保留内容更丰富的块）
    blocks = parse_blocks(clean)
    merged = {}
    order = []
    for title, blines in blocks:
        if title is None:
            # 无标题散行：按内容并入 intro
            for l in blines:
                s = l.strip()
                if s and not is_filler_line(s):
                    intro.append(s)
            continue
        key = norm_title(title)
        # 同键已存在：比较实质分，保留更丰富者
        if key in merged:
            if block_score(blines) > block_score(merged[key][1]):
                merged[key] = (title, blines)
            continue
        merged[key] = (title, blines)
        order.append(key)

    # 组装输出
    if not fm:
        fm = [
            "---",
            f"item_id: {item_id}", f"domain_code: {domain_code}",
            f"domain_name: {domain_name}", "domain_group: 公共能力",
            "note_type: business_main", "sub_type: main",
            f"title: {domain_name} 业务知识主笔记", "source_type: manual",
            "tags: [业务知识, 公共能力]", "---",
        ]
    # 自动维护节（§7 关联索引 / §8 MOC）必须排在所有人工正文之后，
    # 且其后不能再跟 ### 子节——否则 rebuild 的 replace_section 会把
    # 紧跟其后的 ### 正文当作 MOC 内容整段删除（已复现丢 13 行）。
    # 标题必须用 rebuild 契约里的标准编号，否则 rebuild 每次追加新节、持续累积。
    def is_auto_index(key):
        return any(x in key for x in ("关联过程性内容索引", "相关子笔记MOC", "关联内容索引"))

    def canon_title(title, key):
        if "相关子笔记MOC" in key:
            return "## 8. 相关子笔记 MOC"
        if "关联过程性内容索引" in key or "关联内容索引" in key:
            return "## 7. 关联过程性内容索引"
        return title

    body_order = [k for k in order if not is_auto_index(k)]
    tail_order = [k for k in order if is_auto_index(k)]

    out = list(fm) + ["", h1_line, ""]
    for s in intro:
        out.append(s)
    if intro:
        out.append("")
    for key in body_order + tail_order:
        title, blines = merged[key]
        title = canon_title(title, key)
        # 块内去占位行（标题保留）；表格分隔行跟随表头保留
        kept = []
        for idx, l in enumerate(blines):
            s = l.strip()
            if HEAD_RE.match(s) and idx == 0:
                kept.append(title)  # 用规范化标题替换原标题行
                continue
            if is_filler_line(s):
                continue
            kept.append(l)
        # 块无实质内容（只有标题 + 空占位 '-' / 空表头）→ 删除整块
        body_lines = [l for l in kept if not HEAD_RE.match(l.strip())]
        real = [l for l in body_lines
                if l.strip() and l.strip() != "-" and not re.match(r"^\|[-:| ]+\|$", l.strip())]
        # 表格仅有表头+分隔行、无任何数据行 → 视为空壳（Obsidian 空表无意义）
        table_lines = [l.strip() for l in real if l.strip().startswith("|")]
        non_table_real = [l for l in real if not l.strip().startswith("|")]
        # 数据行 = 表格行中除表头/分隔外的行；表头通常是第一行
        table_data = [l for l in table_lines if not re.match(r"^\|[-:| ]+\|$", l)][1:] if table_lines else []
        if not non_table_real and not table_data:
            real = []
        if not real:
            continue  # 空节一律删除（子节是独立 block，不会连带删除）
        out.extend(kept)
        out.append("")
    # AUTO 块回填
    for key in ["product", "process", "scenario_rules", "change_log",
                "deliverables", "timeline"]:
        if key in autos:
            out.append(autos[key][2])
            out.append("")
    result = "\n".join(out).rstrip("\n") + "\n"

    # 防丢：原文实质文本行必须全部仍在新文本中
    orig = substance(full)
    new = substance(result)
    lost = sorted(orig - new)
    if lost:
        raise ValueError(f"实质文本丢失 {len(lost)} 行，样例: {lost[:3]}")
    for key, (_, raw, _) in autos.items():
        if raw not in result:
            raise ValueError(f"AUTO 块 {key} 未写入")
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    db = SessionLocal()
    changed = 0
    for code in CODES:
        item = db.query(PmwbKnowledgeItem).filter_by(
            domain_code=code, note_type="main"
        ).first()
        if not item:
            print(f"SKIP(no-db) {code}")
            continue
        rel = item.obsidian_path.replace("\\", "/")
        text = read_markdown(rel)
        if not text:
            print(f"SKIP(no-file) {code} {rel}")
            continue
        try:
            out = tidy(text, code,
                       item.title.replace(" 业务知识主笔记", "").strip() or code,
                       item.item_id or "")
        except ValueError as e:
            print(f"ABORT {code}: {e}")
            continue
        if out.strip() == text.strip():
            print(f"[NOOP] {code}")
            continue
        n_old, n_new = len(text.splitlines()), len(out.splitlines())
        if args.apply:
            write_markdown(rel, out, protect_if_modified=False)
            print(f"[WRITE] {code} {n_old}->{n_new} 行")
            changed += 1
        else:
            print(f"[DRY] {code} {n_old}->{n_new} 行")
    db.close()
    print(f"\n{'已写入' if args.apply else '待写入'}: {changed}/{len(CODES)}")


if __name__ == "__main__":
    main()
