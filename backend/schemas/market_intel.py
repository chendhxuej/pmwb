"""市场资讯 - 请求/响应 Schema。"""

from __future__ import annotations

from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class MarketIntelItem(BaseModel):
    id: int
    title: str
    category: str
    org_level: str
    biz_line: str
    origin: str
    source_id: Optional[str]
    source_url: Optional[str]
    source_name: Optional[str]
    publish_date: Optional[date]
    captured_at: Optional[datetime]
    summary: Optional[str]
    quote: Optional[str]
    ai_summary: Optional[str]
    metric_name: Optional[str]
    baseline_value: Optional[str]
    target_value: Optional[str]
    target_period: Optional[str]
    has_raw_text: bool = False
    snapshot_path: Optional[str]
    attachments: Optional[str]
    domain_code: Optional[str]
    tags: Optional[str]
    process_status: str
    is_starred: bool = False
    note: Optional[str]
    created_at: Optional[datetime]

    model_config = {"from_attributes": True}


class MarketIntelDetail(MarketIntelItem):
    raw_text: Optional[str]


class MarketIntelList(BaseModel):
    items: List[MarketIntelItem]
    total: int
    page: int
    page_size: int
    pages: int
    stats: dict = {}


class MarketIntelCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=500)
    category: str = "promo"
    org_level: str = "other"
    biz_line: str = "general"
    source_url: Optional[str] = None
    source_name: Optional[str] = None
    publish_date: Optional[date] = None
    raw_text: Optional[str] = None
    summary: Optional[str] = None
    quote: Optional[str] = None
    metric_name: Optional[str] = None
    baseline_value: Optional[str] = None
    target_value: Optional[str] = None
    target_period: Optional[str] = None
    domain_code: Optional[str] = None
    tags: Optional[str] = None
    note: Optional[str] = None


class MarketIntelUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=500)
    category: Optional[str] = None
    org_level: Optional[str] = None
    biz_line: Optional[str] = None
    source_url: Optional[str] = None
    source_name: Optional[str] = None
    publish_date: Optional[date] = None
    raw_text: Optional[str] = None
    summary: Optional[str] = None
    quote: Optional[str] = None
    ai_summary: Optional[str] = None
    metric_name: Optional[str] = None
    baseline_value: Optional[str] = None
    target_value: Optional[str] = None
    target_period: Optional[str] = None
    domain_code: Optional[str] = None
    tags: Optional[str] = None
    process_status: Optional[str] = None
    is_starred: Optional[bool] = None
    note: Optional[str] = None


class SyncRequest(BaseModel):
    mode: str = Field("incremental", pattern="^(incremental|full)$")
    columns: Optional[List[str]] = None
    max_rows: int = 0
    with_detail: bool = True
    detail_limit: int = 200


class RescreenRequest(BaseModel):
    max_rows: int = Field(0, ge=0, le=200000)
    detail: bool = False
    detail_limit: int = Field(200, ge=0, le=500)


class SyncResult(BaseModel):
    mode: str
    columns: List[str]
    list_scanned: int
    created: int
    updated: int
    hit: int
    detail_fetched: int
    detail_failed: int
    errors: List[str]
