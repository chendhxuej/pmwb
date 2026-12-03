"""市场资讯 - 业务服务（CRUD / 手工录入去重 / 查询统计）。"""

from __future__ import annotations

import hashlib
from typing import Optional

from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from constants.market_intel import CATEGORIES, ORG_LEVELS, BIZ_LINES, ORIGINS, PROCESS_STATUS
from db.models import PmwbMarketIntel, now_cn


def meta() -> dict:
    return {
        "categories": CATEGORIES,
        "org_levels": ORG_LEVELS,
        "biz_lines": BIZ_LINES,
        "origins": [{"code": k, "name": v} for k, v in ORIGINS.items()],
        "process_status": [{"code": k, "name": v} for k, v in PROCESS_STATUS.items()],
    }


def _manual_key(title: str, source_url: str) -> str:
    raw = "manual|" + (source_url or "") + "|" + (title or "").strip()
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create(db: Session, data: dict) -> PmwbMarketIntel:
    key = _manual_key(data.get("title", ""), data.get("source_url", ""))
    exists = db.query(PmwbMarketIntel).filter(PmwbMarketIntel.dedup_key == key).first()
    if exists:
        raise ValueError("已存在同名同链接的资讯，请勿重复录入")
    title = (data.get("title") or "").strip()
    if not title:
        raise ValueError("标题不能为空")
    obj = PmwbMarketIntel(
        title=title,
        category=data.get("category") or "promo",
        org_level=data.get("org_level") or "other",
        biz_line=data.get("biz_line") or "general",
        origin=ORIGINS["manual"],
        source_url=data.get("source_url") or None,
        source_name=data.get("source_name") or None,
        publish_date=data.get("publish_date"),
        captured_at=now_cn(),
        summary=data.get("summary") or None,
        raw_text=data.get("raw_text") or None,
        quote=data.get("quote") or None,
        metric_name=data.get("metric_name") or None,
        baseline_value=data.get("baseline_value") or None,
        target_value=data.get("target_value") or None,
        target_period=data.get("target_period") or None,
        domain_code=data.get("domain_code") or None,
        tags=data.get("tags") or None,
        note=data.get("note") or None,
        process_status=PROCESS_STATUS["enriched"] if data.get("raw_text") else PROCESS_STATUS["relevant"],
        dedup_key=key,
    )
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def update(db: Session, pk: int, data: dict) -> Optional[PmwbMarketIntel]:
    obj = db.query(PmwbMarketIntel).filter(PmwbMarketIntel.id == pk).first()
    if not obj:
        return None
    for k, v in data.items():
        if v is not None and hasattr(obj, k):
            setattr(obj, k, v)
    obj.updated_at = now_cn()
    db.commit()
    db.refresh(obj)
    return obj


def remove(db: Session, pk: int) -> bool:
    obj = db.query(PmwbMarketIntel).filter(PmwbMarketIntel.id == pk).first()
    if not obj:
        return False
    db.delete(obj)
    db.commit()
    return True


def list_items(
    db: Session,
    *,
    category: Optional[str] = None,
    org_level: Optional[str] = None,
    biz_line: Optional[str] = None,
    origin: Optional[str] = None,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    date_from: Optional[object] = None,
    date_to: Optional[object] = None,
    starred: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    q = db.query(PmwbMarketIntel)
    if category and category != "all":
        q = q.filter(PmwbMarketIntel.category == category)
    if org_level and org_level != "all":
        q = q.filter(PmwbMarketIntel.org_level == org_level)
    if biz_line and biz_line != "all":
        q = q.filter(PmwbMarketIntel.biz_line == biz_line)
    if origin and origin != "all":
        q = q.filter(PmwbMarketIntel.origin == origin)
    if status and status != "all":
        q = q.filter(PmwbMarketIntel.process_status == status)
    if starred:
        q = q.filter(PmwbMarketIntel.is_starred.is_(True))
    if keyword:
        kw = f"%{keyword}%"
        q = q.filter(
            or_(
                PmwbMarketIntel.title.like(kw),
                PmwbMarketIntel.summary.like(kw),
                PmwbMarketIntel.source_name.like(kw),
                PmwbMarketIntel.tags.like(kw),
                PmwbMarketIntel.raw_text.like(kw),
            )
        )
    if date_from:
        q = q.filter(PmwbMarketIntel.publish_date >= date_from)
    if date_to:
        q = q.filter(PmwbMarketIntel.publish_date <= date_to)

    total = q.count()
    rows = q.order_by(
        PmwbMarketIntel.is_starred.desc(),
        # MySQL 不支持 NULLS LAST：无日期的置后靠 case 显式实现
        case((PmwbMarketIntel.publish_date.is_(None), 1), else_=0).asc(),
        PmwbMarketIntel.publish_date.desc(),
        PmwbMarketIntel.id.desc(),
    ).offset((page - 1) * page_size).limit(page_size).all()

    stats_rows = db.query(PmwbMarketIntel.category, func.count(PmwbMarketIntel.id)).group_by(
        PmwbMarketIntel.category
    ).all()
    stats = {c: n for c, n in stats_rows}
    stats["total"] = total
    stats["starred"] = db.query(func.count(PmwbMarketIntel.id)).filter(
        PmwbMarketIntel.is_starred.is_(True)
    ).scalar() or 0

    return {
        "items": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
        "stats": stats,
    }


def get_detail(db: Session, pk: int) -> Optional[PmwbMarketIntel]:
    return db.query(PmwbMarketIntel).filter(PmwbMarketIntel.id == pk).first()
