"""市场资讯 - 内网 OA 新闻采集器（唯一实现）。

设计铁律：
1. 事实层与整理层分离：列表元数据/原文全文原样入库，AI 摘要另存 ai_summary 且不得改原文。
2. 增量锚点：列表按发布日期倒序，拉首页 500 条，遇已存在 dedup_key 连续命中即停。
3. 二次加工只对相关性命中的条目抓详情全文，且不覆盖原文。
4. 只读内网接口，无任何凭据落盘；正文/附件落 D:\\项目\\ 下，禁写 C 盘。
5. 不模拟登录、不绕权限、不定时扫全站；由页面显式触发。
"""

from __future__ import annotations

import hashlib
import html as html_mod
import json
import random
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import quote

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from constants.market_intel import (
    BENCHMARK_SIGNAL_WORDS,
    DETAIL_BATCH_LIMIT,
    LIST_PAGE_SIZE,
    MARKET_TOPIC_KEYWORDS,
    OA_COLUMNS,
    OA_FIRST_MENU_ID,
    OA_NEWS_TYPE_WHITELIST,
    ORIGINS,
    OTHER_PROVINCES,
    PROCESS_STATUS,
)
from core.config import settings
from db.models import PmwbMarketIntel, now_cn


def _new_client() -> httpx.Client:
    """统一 HTTP 客户端：带可溯源真实 UA（不伪装浏览器），便于网关日志审计说明用途。"""
    return httpx.Client(follow_redirects=True, headers={"User-Agent": settings.MARKET_INTEL_UA})


def _polite_delay() -> None:
    """页间随机抖动：降低服务端瞬时负载，弱化固定频率的脚本特征。"""
    lo, hi = settings.MARKET_INTEL_DELAY_MIN, settings.MARKET_INTEL_DELAY_MAX
    if hi > 0:
        time.sleep(random.uniform(max(0.0, lo), max(lo, hi)))


def _is_offpeak(now: Optional[datetime] = None) -> bool:
    """当前是否处于配置的低峰时段窗口（24h，跨午夜按 OR 处理）。"""
    cur = (now or now_cn()).strftime("%H:%M")
    for seg in (settings.MARKET_INTEL_OFFPEAK_WINDOWS or "").split(","):
        seg = seg.strip()
        if "-" not in seg:
            continue
        start, end = (s.strip() for s in seg.split("-", 1))
        try:
            if start <= end:
                if start <= cur <= end:
                    return True
            elif cur >= start or cur <= end:  # 跨午夜，如 22:00-08:00
                return True
        except ValueError:
            continue
    return False


def _audit_log(mode: str, result: dict, cols: List[dict]) -> None:
    """采集留痕：时间/模式/栏目/请求数/结果，写 D:\\项目\\ 下 JSONL，便于审计追溯。

    留痕失败不得阻断采集，异常静默吞掉（仅日志审计用途，不影响事实层）。
    """
    try:
        root = _snapshot_root().resolve().parent
        fp = root / "collect_audit.jsonl"
        fp.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "at": now_cn().isoformat(timespec="seconds"),
            "mode": mode,
            "columns": [c["name"] for c in cols],
            "list_scanned": result.get("list_scanned", result.get("scanned", 0)),
            "created": result.get("created", 0),
            "updated": result.get("updated", 0),
            "reclassified": result.get("reclassified", 0),
            "detail_fetched": result.get("detail_fetched", 0),
            "errors": len(result.get("errors") or []),
            "offpeak": _is_offpeak(),
            "ua": settings.MARKET_INTEL_UA,
        }
        with fp.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _snapshot_root() -> Path:
    raw = settings.MARKET_INTEL_SNAPSHOT_DIR
    if raw:
        p = Path(raw)
        # 铁律：文件一律 D:\项目\ 下，禁写 C 盘；配置错误必须显式失败
        if not str(p).lower().startswith("d:\\项目\\"):
            raise ValueError("MARKET_INTEL_SNAPSHOT_DIR 必须位于 D:\\项目\\ 下")
    else:
        p = Path(__file__).resolve().parent.parent.parent / "data" / "market_intel" / "snapshots"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _dedup_key(source_id: str) -> str:
    return hashlib.sha256(("oa|" + source_id).encode("utf-8")).hexdigest()


def _parse_date(v) -> Optional[date]:
    if not v:
        return None
    try:
        return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _hit_keywords(text: str) -> List[str]:
    """主题词命中。只传标题+摘要，严禁拼 source_name（部门名会污染）。"""
    low = (text or "").lower()
    return [kw for kw in MARKET_TOPIC_KEYWORDS if kw and kw.lower() in low]


def _infer_category(title: str, source: str = "") -> str:
    """规则推断分类：只做确定性映射，不生成事实；页面可人工改。"""
    t = (title or "") + " " + (source or "")
    if any(k in t for k in ("指标", "完成率", "成功率", "新增完成", "发展目标数")):
        return "metric"
    if any(k in t for k in ("规划", "目标", "计划", "方案", "专项行动")):
        return "plan"
    if any(k in t for k in ("政策", "办法", "规定", "通知", "指导意见", "管理要求")):
        return "policy"
    return "promo"


def _infer_subject(title: str, col: dict, source: str = "") -> str:
    """L2 主体判定：标题里的"XX公司/XX分公司"决定发文主体层级。

    铁律：只做确定性字符串判定，不生成事实；判不出的回落到栏目默认层级。
    - 标题含外省名（非江苏）→ other_province（外省对标）
    - 标题含"集团/咪咕/云公司/国际公司/集成公司/金科/杭州研发中心"等 → group
    - 江苏本省分公司城市 → branch；否则栏目默认（省公司/集团）
    """
    t = (title or "")[:300]
    # 江苏本省 13 市（含"南京/苏州/…"）优先识别为 branch，避免被误判外省
    jiangsu_cities = ("南京", "苏州", "无锡", "常州", "南通", "徐州", "盐城", "宿迁", "泰州", "扬州", "连云港", "淮安", "镇江")
    # 注意：裸"集团"是部门名/泛称（如"集团客户部""深化集团客户拓展"），不能据此判集团主体，
    # 否则"江苏公司深化集团客户拓展"会被误判为 group。用精确实体名。
    group_entities = ("集团公司", "中国移动集团", "咪咕公司", "云公司", "国际公司", "集成公司", "金科公司", "杭州研发中心", "中移", "设计院")
    # 判定顺序：外省 > 江苏本省 > 集团实体 > 栏目默认
    for prov in OTHER_PROVINCES:
        if prov in t:
            return "other_province"
    if "江苏公司" in t or "省公司" in t:
        return "province"
    if any(city in t for city in jiangsu_cities):
        return "branch"
    if any(e in t for e in group_entities):
        return "group"
    return col.get("default_org_level", "other")


def _infer_biz(text: str) -> str:
    t = text or ""
    if any(k in t for k in ("网络", "网维", "技术", "平台", "割接")):
        return "tech"
    if any(k in t for k in ("市场", "营销", "销售", "政企", "商客", "客户", "运营", "拓展", "经营")):
        return "market"
    return "general"


def _classify(row: dict, col: dict) -> dict:
    """三层漏斗，返回判定结果（不写库、不生成事实）。

    L1 三级栏目白名单 → 不在白名单直接排除；
    L2 主体判定 → 外省/集团/本省；
    L3 主题词命中 → 外省：白名单栏目+主题词即收（市场经营类全收）；
                    本省/集团：必须命中商客/政企主题词才收。
    """
    title = (row.get("newsMainTitle") or "").strip()
    summary = (row.get("readingNewsContentsBackup") or "").strip()
    news_type = (row.get("newsTypeName") or "").strip()
    source = (row.get("newsSourceName") or "").strip()

    allowed = news_type in OA_NEWS_TYPE_WHITELIST
    text = title + " " + summary[:300]  # 不拼 source
    hits = _hit_keywords(text)
    signals = [w for w in BENCHMARK_SIGNAL_WORDS if w in title]
    org = _infer_subject(title, col, source)

    if not allowed:
        return {"accepted": False, "reason": "news_type_excluded", "org": org,
                "category": "", "biz": "", "hits": [], "signals": []}
    if not hits:
        return {"accepted": False, "reason": "no_topic_keyword", "org": org,
                "category": "", "biz": "", "hits": [], "signals": signals}
    return {
        "accepted": True, "reason": "", "org": org,
        "category": _infer_category(title, ""),
        "biz": _infer_biz(text),
        "hits": hits, "signals": signals,
    }


def _oa_get_json(client: httpx.Client, path: str, params: dict) -> dict:
    r = client.post(settings.OA_NEWS_BASE_URL + path, data=params, timeout=settings.OA_NEWS_TIMEOUT)
    r.raise_for_status()
    return r.json()


def _fetch_list_page(client: httpx.Client, second_menu_id: str, start: int, length: int) -> dict:
    return _oa_get_json(
        client,
        settings.OA_NEWS_LIST_PATH,
        {
            "firstMenuId": OA_FIRST_MENU_ID,
            "secondMenuId": second_menu_id,
            "thirdMenuId": "",
            "draw": 1,
            "start": start,
            "length": length,
        },
    )


def fetch_and_store(
    db: Session,
    *,
    mode: str = "incremental",
    column_codes: Optional[List[str]] = None,
    max_rows: int = 0,
    with_detail: bool = True,
    detail_limit: int = DETAIL_BATCH_LIMIT,
) -> dict:
    """采集入口。mode=full 首次全量（分页拉列表元数据）；incremental 增量首页扫描。

    返回统计字典；不抛异常给路由层，错误写入 result['errors']。
    """
    cols = [c for c in OA_COLUMNS if not column_codes or c["code"] in column_codes]
    # 错峰门禁：仅对 full 大批量生效；incremental 是小流量日常采集，随时可跑。
    # ENFORCE=false 仅提示不阻断（老大手动触发优先）；true 则拒绝并返回提示。
    offpeak_notice = None
    if mode == "full" and not _is_offpeak():
        offpeak_notice = f"当前非低峰时段（建议 {settings.MARKET_INTEL_OFFPEAK_WINDOWS}），大批量全量采集建议错峰"
        if settings.MARKET_INTEL_OFFPEAK_ENFORCE:
            return {
                "mode": mode, "columns": [c["name"] for c in cols],
                "blocked": True, "errors": [offpeak_notice + "；已按配置强制拒绝"],
            }
    result = {
        "mode": mode,
        "offpeak_notice": offpeak_notice,
        "columns": [c["name"] for c in cols],
        "list_scanned": 0,
        "created": 0,
        "updated": 0,
        "hit": 0,
        "detail_fetched": 0,
        "detail_failed": 0,
        "errors": [],
    }
    detail_queue: List[int] = []

    with _new_client() as client:
        for col in cols:
            try:
                if mode == "full":
                    stats, queue = _full_column(db, client, col, max_rows, result)
                else:
                    stats, queue = _incremental_column(db, client, col, max_rows, result)
                result["list_scanned"] += stats.get("scanned", 0)
                detail_queue.extend(queue)
            except Exception as e:  # 单栏目失败不阻断其他栏目
                db.rollback()
                result["errors"].append(f"{col['name']}: {type(e).__name__}: {e}")

    if with_detail and detail_queue:
        # 复用同一个 client，避免每条详情新建连接
        with _new_client() as client:
            for idx, pk in enumerate(detail_queue[:detail_limit]):
                if idx:
                    _polite_delay()  # 详情逐条间隔抖动
                try:
                    if _fetch_detail(db, client, pk):
                        result["detail_fetched"] += 1
                except Exception as e:
                    db.rollback()
                    result["detail_failed"] += 1
                    if len(result["errors"]) < 10:
                        result["errors"].append(f"detail#{pk}: {type(e).__name__}: {e}")

    try:
        db.commit()
    except Exception as e:
        db.rollback()
        result["errors"].append(f"commit: {type(e).__name__}: {e}")
    _audit_log(mode, result, cols)
    return result


def _upsert_row(db: Session, row: dict, col: dict, result: dict, *, insert: bool = True) -> Optional[int]:
    source_id = str(row.get("id") or "").strip()
    if not source_id:
        return None
    key = _dedup_key(source_id)
    title = (row.get("newsMainTitle") or "").strip()
    summary = (row.get("readingNewsContentsBackup") or "").strip()
    source_name = (row.get("newsSourceName") or "").strip()
    news_type = (row.get("newsTypeName") or "").strip()
    verdict = _classify(row, col)

    obj = db.query(PmwbMarketIntel).filter(PmwbMarketIntel.dedup_key == key).first()
    if obj:
        # 事实字段不覆盖（原文不变），只补非空元信息
        changed = False
        # 兼容早期把中文展示名写进库的行，归一为代码值（单一真相源）
        origin_map = {v: k for k, v in ORIGINS.items()}
        status_map = {v: k for k, v in PROCESS_STATUS.items()}
        if obj.origin in origin_map:
            obj.origin = origin_map[obj.origin]
            changed = True
        if obj.process_status in status_map:
            obj.process_status = status_map[obj.process_status]
        for field, value in (
            ("source_name", source_name),
            ("summary", summary),
            ("publish_date", _parse_date(row.get("newsCreateDate"))),
        ):
            if value and not getattr(obj, field):
                setattr(obj, field, value)
                changed = True
        # 采集口径修正：已存在行按新漏斗原地归一（不删行、不覆盖原文/人工加工）。
        # enriched=人工已加工，保活不重判；其余行即使状态未变也要刷新判定字段，
        # 否则旧规则下错误的 org_level / 缺失的外省标会永远得不到纠正。
        target = "relevant" if verdict["accepted"] else "irrelevant"
        if obj.process_status != "enriched":
            new_hit = ",".join(verdict["hits"]) or (",".join(verdict["signals"]) or None)
            if (
                obj.process_status != target
                or obj.org_level != verdict["org"]
                or (obj.relevance_hit or None) != new_hit
            ):
                old_status = obj.process_status
                obj.process_status = target
                obj.org_level = verdict["org"]
                obj.relevance_hit = new_hit
                if "三级栏目=" not in (obj.note or ""):
                    obj.note = f"三级栏目={news_type or '未知'}；{verdict['reason'] or '入选'}；" + (obj.note or "")
                changed = True
                if old_status != target:
                    result["reclassified"] = result.get("reclassified", 0) + 1
                    if target == "irrelevant":
                        result["to_irrelevant"] = result.get("to_irrelevant", 0) + 1
                    else:
                        result["to_relevant"] = result.get("to_relevant", 0) + 1
        if changed:
            obj.updated_at = now_cn()
            result["updated"] += 1
        return obj.id if verdict["accepted"] and not obj.raw_text else None

    if not insert:
        return None  # 重筛模式：只打标已存在行，不新增（承诺"不新增行"）

    obj = PmwbMarketIntel(
        title=title[:500] or "(无标题)",
        category=verdict["category"] or "promo",
        org_level=verdict["org"],
        biz_line=verdict["biz"] or "general",
        origin="oa",
        source_id=source_id,
        source_url=f"{settings.OA_NEWS_BASE_URL}{settings.OA_NEWS_DETAIL_PATH}?newsId={quote(source_id, safe='')}",
        source_name=source_name[:512] or None,
        publish_date=_parse_date(row.get("newsCreateDate")),
        captured_at=now_cn(),
        summary=summary or None,
        process_status="relevant" if verdict["accepted"] else "irrelevant",
        relevance_hit=",".join(verdict["hits"]) or (",".join(verdict["signals"]) if verdict["signals"] else None),
        tags="OA采集,三层漏斗筛选",
        note=f"三级栏目={news_type or '未知'}；{verdict['reason'] or '入选'}；分类/层级由标题规则推断，以原文为准",
        dedup_key=key,
    )
    db.add(obj)
    db.flush()
    result["created"] += 1
    if verdict["accepted"]:
        result["hit"] += 1
        return obj.id
    return None


def _full_column(db: Session, client: httpx.Client, col: dict, max_rows: int, result: dict, *, insert: bool = True) -> Tuple[dict, List[int]]:
    first = _fetch_list_page(client, col["second_menu_id"], 0, 1)
    total = int(first.get("recordsFiltered") or 0)
    scanned = 0
    queue: List[int] = []
    start = 0
    while start < total:
        if max_rows and scanned >= max_rows:
            break
        size = min(LIST_PAGE_SIZE, max_rows - scanned) if max_rows else LIST_PAGE_SIZE
        payload = _fetch_list_page(client, col["second_menu_id"], start, size)
        rows = payload.get("data") or []
        if not rows:
            break
        for r in rows:
            pk = _upsert_row(db, r, col, result, insert=insert)
            if pk:
                queue.append(pk)
        scanned += len(rows)
        start += len(rows)
        db.flush()
        if start < total and not (max_rows and scanned >= max_rows):
            _polite_delay()  # 页间抖动：还有下一页时才等待
    return {"scanned": scanned}, queue


def _incremental_column(db: Session, client: httpx.Client, col: dict, max_rows: int, result: dict) -> Tuple[dict, List[int]]:
    size = min(LIST_PAGE_SIZE, max_rows) if max_rows else LIST_PAGE_SIZE
    payload = _fetch_list_page(client, col["second_menu_id"], 0, size)
    rows = payload.get("data") or []
    queue: List[int] = []
    seen_existing = 0
    for r in rows:
        source_id = str(r.get("id") or "").strip()
        exists = db.query(PmwbMarketIntel.id).filter(
            PmwbMarketIntel.dedup_key == _dedup_key(source_id)
        ).first()
        if exists:
            seen_existing += 1
            # 连续 20 条已存在即认为追平水位
            if seen_existing >= 20:
                break
            continue
        seen_existing = 0
        pk = _upsert_row(db, r, col, result)
        if pk:
            queue.append(pk)
    return {"scanned": len(rows)}, queue


def _extract_article(html: str) -> str:
    """从 opennews 页面抽取 div#newsContent 正文（标准库实现，不新增依赖）。"""
    m = re.search(r'<div[^>]*\bid=["\']newsContent["\'][^>]*>([\s\S]*?)</div>\s*(?:<!--|$)', html)
    if not m:
        m = re.search(r'<div[^>]*\bid=["\']newsContent["\'][^>]*>([\s\S]*?)</div>', html)
    if not m:
        return ""
    body = m.group(1)
    body = re.sub(r"<script[\s\S]*?</script>", "", body, flags=re.I)
    body = re.sub(r"<style[\s\S]*?</style>", "", body, flags=re.I)
    body = re.sub(r"<br\s*/?>", "\n", body, flags=re.I)
    body = re.sub(r"</p>|</div>|</li>", "\n", body, flags=re.I)
    body = re.sub(r"<[^>]+>", "", body)
    text = html_mod.unescape(body)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _fetch_detail(db: Session, client: httpx.Client, pk: int) -> bool:
    obj = db.query(PmwbMarketIntel).filter(PmwbMarketIntel.id == pk).first()
    if not obj or not obj.source_id or obj.raw_text:
        return False  # 已有原文不覆盖（保护人工补录与重跑幂等）
    source_id = obj.source_id
    # 白名单：OA 新闻ID 形如 NOL-<UUID>，严禁路径穿越与查询串注入
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,128}", source_id):
        return False
    url = f"{settings.OA_NEWS_BASE_URL}{settings.OA_NEWS_DETAIL_PATH}?newsId={quote(source_id, safe='')}"
    r = client.get(url, timeout=settings.OA_NEWS_TIMEOUT)
    r.raise_for_status()
    article = _extract_article(r.text)
    if not article:
        return False
    # LONGTEXT 列：仍限制单次正文长度，避免异常超大页面
    obj.raw_text = article[:500000]
    obj.quote = article[:500]
    day = (obj.publish_date or now_cn().date()).strftime("%Y-%m-%d")
    root = _snapshot_root().resolve()
    fp = (root / day / f"{Path(source_id).name}.txt").resolve()
    if root not in fp.parents:
        raise ValueError("快照路径越界，拒绝写盘")
    # 先让 DB 写入成功再落盘，避免孤儿快照
    obj.snapshot_path = str(fp.relative_to(root))
    obj.process_status = "relevant"
    obj.updated_at = now_cn()
    db.flush()
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(
        f"标题: {obj.title}\n来源: {obj.source_name or ''}\n日期: {day}\nURL: {url}\n\n{article}",
        encoding="utf-8",
    )
    return True


def rescreen_stock(
    db: Session,
    *,
    max_rows: int = 0,
    detail: bool = False,
    detail_limit: int = DETAIL_BATCH_LIMIT,
) -> dict:
    """存量原地重筛：重新拉取 OA 列表，按新三层漏斗对已入库行重新打标。

    不新增行（full 模式已存在的行只会改标）、不物理删除、不覆盖原文。
    只处理 origin='oa' 的行；手工录入/上传的行不受影响。
    """
    # 错峰门禁：rescreen 会重扫全量列表，与 full 同等待遇
    offpeak_notice = None
    if not _is_offpeak():
        offpeak_notice = f"当前非低峰时段（建议 {settings.MARKET_INTEL_OFFPEAK_WINDOWS}），存量重筛建议错峰"
        if settings.MARKET_INTEL_OFFPEAK_ENFORCE:
            return {
                "mode": "rescreen", "blocked": True,
                "errors": [offpeak_notice + "；已按配置强制拒绝"],
            }
    result = {
        "mode": "rescreen", "offpeak_notice": offpeak_notice,
        "scanned": 0, "reclassified": 0,
        "to_irrelevant": 0, "to_relevant": 0, "detail_fetched": 0,
        # _upsert_row 会累加这些 key，需预置
        "created": 0, "updated": 0, "hit": 0,
        "errors": [],
    }
    before = dict(
        db.query(PmwbMarketIntel.process_status, func.count(PmwbMarketIntel.id))
        .filter(PmwbMarketIntel.origin == "oa")
        .group_by(PmwbMarketIntel.process_status).all()
    )
    detail_queue: List[int] = []
    with _new_client() as client:
        for col in OA_COLUMNS:
            try:
                # 重筛只打标已存在行，不新增（insert=False）
                stats, queue = _full_column(db, client, col, max_rows, result, insert=False)
                result["scanned"] += stats.get("scanned", 0)
                detail_queue.extend(queue)
            except Exception as e:
                db.rollback()
                result["errors"].append(f"{col['name']}: {type(e).__name__}: {e}")
    if detail and detail_queue:
        with _new_client() as client:
            for idx, pk in enumerate(detail_queue[:detail_limit]):
                if idx:
                    _polite_delay()
                try:
                    if _fetch_detail(db, client, pk):
                        result["detail_fetched"] += 1
                except Exception as e:
                    db.rollback()
                    if len(result["errors"]) < 10:
                        result["errors"].append(f"detail#{pk}: {type(e).__name__}: {e}")
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        result["errors"].append(f"commit: {type(e).__name__}: {e}")
    after = dict(
        db.query(PmwbMarketIntel.process_status, func.count(PmwbMarketIntel.id))
        .filter(PmwbMarketIntel.origin == "oa")
        .group_by(PmwbMarketIntel.process_status).all()
    )
    result["before"] = before
    result["after"] = after
    # to_* 由 _upsert_row 按实际状态迁移精确累加，不用净差（净差会把新增行计入）
    _audit_log("rescreen", result, OA_COLUMNS)
    return result


def sync_status(db: Session) -> dict:
    q = db.query(
        func.count(PmwbMarketIntel.id),
        func.sum(func.if_(PmwbMarketIntel.origin == "oa", 1, 0)),
        func.sum(func.if_(PmwbMarketIntel.raw_text.isnot(None), 1, 0)),
        func.max(PmwbMarketIntel.publish_date),
        func.max(PmwbMarketIntel.captured_at),
    ).one()
    return {
        "total": int(q[0] or 0),
        "oa_count": int(q[1] or 0),
        "with_detail": int(q[2] or 0),
        "latest_publish_date": q[3].isoformat() if q[3] else None,
        "last_captured_at": q[4].isoformat() if q[4] else None,
        "snapshot_root": str(_snapshot_root()),
    }
