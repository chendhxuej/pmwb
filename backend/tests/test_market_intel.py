"""市场资讯模块回归测试（SQLite 内存库）。"""

from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db.base import Base
from db.models import PmwbMarketIntel
from services import market_intel as svc


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    S = sessionmaker(bind=engine)
    s = S()
    yield s
    s.close()


def _row(db, title="测试资讯", raw=None):
    o = PmwbMarketIntel(
        title=title, category="promo", origin="oa", source_id=f"NOL-{abs(hash(title))}",
        dedup_key=f"test-key-{abs(hash(title))}", publish_date=date(2026, 12, 3), raw_text=raw,
    )
    db.add(o)
    db.commit()
    return o


def test_create_rejects_blank_title(db):
    with pytest.raises(ValueError, match="标题不能为空"):
        svc.create(db, {"title": "   ", "category": "policy"})


def test_manual_dedup(db):
    payload = {"title": "同一标题", "source_url": "http://oa/x"}
    first = svc.create(db, payload)
    assert first.id
    with pytest.raises(ValueError, match="请勿重复录入"):
        svc.create(db, payload)


def test_list_filter_and_order(db):
    _row(db, "A 商客政策", raw="x")
    _row(db, "B 普通新闻")
    db.query(PmwbMarketIntel).filter(PmwbMarketIntel.title.like("B%")).update(
        {PmwbMarketIntel.publish_date: None}, synchronize_session=False
    )
    db.commit()
    r = svc.list_items(db, keyword="商客", page=1, page_size=10)
    assert r["total"] == 1, r
    assert "商客" in r["items"][0].title


def test_star_and_status_update(db):
    o = _row(db)
    updated = svc.update(db, o.id, {"is_starred": True, "process_status": "enriched"})
    assert updated.is_starred is True
    assert updated.process_status == "enriched"
    assert svc.list_items(db, starred=True)["total"] == 1
