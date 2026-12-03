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
import re
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import quote

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from constants.market_intel import (
    DETAIL_BATCH_LIMIT,
    LIST_PAGE_SIZE,
    OA_COLUMNS,
    OA_FIRST_MENU_ID,
    ORIGINS,
    PROCESS_STATUS,
    RELEVANT_KEYWORDS,
)
from core.config import settings
from db.models import PmwbMarketIntel, now_cn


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
    return [kw for kw in RELEVANT_KEYWORDS if kw and kw in (text or "")]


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


def _infer_org(col: dict, source: str = "") -> str:
    default = col.get("default_org_level", "other")
    s = source or ""
    if "集团" in s and col.get("code") == "province_news":
        return "group"
    if default == "group":
        return "group"
    if any(x in s for x in ("南京", "苏州", "无锡", "常州", "南通", "徐州", "盐城", "宿迁", "泰州", "扬州", "连云港", "淮安", "镇江")):
        return "branch"
    return default


def _infer_biz(text: str) -> str:
    t = text or ""
    if any(k in t for k in ("网络", "网维", "技术", "平台", "系统", "建设", "割接")):
        return "tech"
    if any(k in t for k in ("市场", "营销", "销售", "政企", "商客", "客户", "运营")):
        return "market"
    return "general"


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
    result = {
        "mode": mode,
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

    with httpx.Client(follow_redirects=True) as client:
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
        with httpx.Client(follow_redirects=True) as client:
            for pk in detail_queue[:detail_limit]:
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
    return result


def _upsert_row(db: Session, row: dict, col: dict, result: dict) -> Optional[int]:
    source_id = str(row.get("id") or "").strip()
    if not source_id:
        return None
    key = _dedup_key(source_id)
    title = (row.get("newsMainTitle") or "").strip()
    summary = (row.get("readingNewsContentsBackup") or "").strip()
    source_name = (row.get("newsSourceName") or "").strip()
    hits = _hit_keywords(title + " " + summary + " " + source_name)
    category = _infer_category(title, source_name)
    org = _infer_org(col, source_name)
    biz = _infer_biz(title + " " + summary)

    obj = db.query(PmwbMarketIntel).filter(PmwbMarketIntel.dedup_key == key).first()
    if obj:
        # 事实字段不覆盖（原文不变），只补非空元信息
        changed = False
        for field, value in (
            ("source_name", source_name),
            ("summary", summary),
            ("publish_date", _parse_date(row.get("newsCreateDate"))),
        ):
            if value and not getattr(obj, field):
                setattr(obj, field, value)
                changed = True
        if changed:
            obj.updated_at = now_cn()
            result["updated"] += 1
        return obj.id if hits and not obj.raw_text else None

    obj = PmwbMarketIntel(
        title=title[:500] or "(无标题)",
        category=category,
        org_level=org,
        biz_line=biz,
        origin=ORIGINS["oa"],
        source_id=source_id,
        source_url=f"{settings.OA_NEWS_BASE_URL}{settings.OA_NEWS_DETAIL_PATH}?newsId={quote(source_id, safe='')}",
        source_name=source_name[:512] or None,
        publish_date=_parse_date(row.get("newsCreateDate")),
        captured_at=now_cn(),
        summary=summary or None,
        process_status=PROCESS_STATUS["relevant"] if hits else PROCESS_STATUS["raw"],
        relevance_hit=",".join(hits) or None,
        tags="OA采集,规则推断待核实",
        note="分类/层级由标题规则推断，请以原文为准人工核实",
        dedup_key=key,
    )
    db.add(obj)
    db.flush()
    result["created"] += 1
    if hits:
        result["hit"] += 1
        return obj.id
    return None


def _full_column(db: Session, client: httpx.Client, col: dict, max_rows: int, result: dict) -> Tuple[dict, List[int]]:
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
            pk = _upsert_row(db, r, col, result)
            if pk:
                queue.append(pk)
        scanned += len(rows)
        start += len(rows)
        db.flush()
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
    obj.process_status = PROCESS_STATUS["relevant"]
    obj.updated_at = now_cn()
    db.flush()
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(
        f"标题: {obj.title}\n来源: {obj.source_name or ''}\n日期: {day}\nURL: {url}\n\n{article}",
        encoding="utf-8",
    )
    return True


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
