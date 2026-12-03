"""市场资讯 - 路由。前缀 /market-intel，统一 /api/v1 包络。"""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from core.exceptions import NotFoundException, ValidationException
from core.response import success
from db.base import get_db
from schemas.market_intel import (
    MarketIntelCreate,
    MarketIntelUpdate,
    RescreenRequest,
    SyncRequest,
)
from services import market_intel as svc
from services.market_intel_collector import fetch_and_store, rescreen_stock, sync_status

router = APIRouter(prefix="/market-intel", tags=["市场资讯"])


@router.get("/meta")
def get_meta():
    return success(data=svc.meta())


@router.get("/sync/status")
def get_sync_status(db: Session = Depends(get_db)):
    return success(data=sync_status(db))


@router.post("/sync")
def run_sync(payload: SyncRequest, db: Session = Depends(get_db)):
    result = fetch_and_store(
        db,
        mode=payload.mode,
        column_codes=payload.columns,
        max_rows=payload.max_rows,
        with_detail=payload.with_detail,
        detail_limit=payload.detail_limit,
    )
    return success(data=result)


@router.post("/sync/rescreen")
def run_rescreen(payload: RescreenRequest = RescreenRequest(), db: Session = Depends(get_db)):
    """存量原地重筛：按新三层漏斗重新打标，保留行与原文。"""
    result = rescreen_stock(
        db, max_rows=payload.max_rows,
        detail=payload.detail, detail_limit=payload.detail_limit,
    )
    return success(data=result)


@router.get("/items")
def list_items(
    category: Optional[str] = None,
    org_level: Optional[str] = None,
    biz_line: Optional[str] = None,
    origin: Optional[str] = None,
    status: Optional[str] = "active",
    keyword: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    starred: bool = False,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    return success(data=svc.list_items(
        db, category=category, org_level=org_level, biz_line=biz_line,
        origin=origin, status=status, keyword=keyword, date_from=date_from,
        date_to=date_to, starred=starred, page=page, page_size=page_size,
    ))


@router.post("/items")
def create_item(payload: MarketIntelCreate, db: Session = Depends(get_db)):
    try:
        obj = svc.create(db, payload.model_dump())
    except ValueError as e:
        raise ValidationException(str(e))
    return success(data={"id": obj.id}, message="已录入")


@router.get("/items/{pk}")
def get_item(pk: int, db: Session = Depends(get_db)):
    obj = svc.get_detail(db, pk)
    if not obj:
        raise NotFoundException("资讯不存在")
    return success(data=obj)


@router.patch("/items/{pk}")
def update_item(pk: int, payload: MarketIntelUpdate, db: Session = Depends(get_db)):
    obj = svc.update(db, pk, payload.model_dump(exclude_unset=True))
    if not obj:
        raise NotFoundException("资讯不存在")
    return success(data={"id": obj.id}, message="已保存")


@router.delete("/items/{pk}")
def delete_item(pk: int, db: Session = Depends(get_db)):
    if not svc.remove(db, pk):
        raise NotFoundException("资讯不存在")
    return success(message="已删除")
