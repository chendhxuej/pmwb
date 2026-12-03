"""市场资讯模块回归测试（SQLite 内存库）。"""

from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db.base import Base
from db.models import PmwbMarketIntel
from services import market_intel as svc
from services.market_intel_collector import _classify
from constants.market_intel import OA_COLUMNS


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


# ── 三层漏斗口径回归（2026-12-03 老大定）──────────────────────────────

GROUP_COL = OA_COLUMNS[1]


def _classify_row(title, news_type="市场经营", summary="", source=""):
    return _classify({
        "newsMainTitle": title, "newsTypeName": news_type,
        "readingNewsContentsBackup": summary, "newsSourceName": source,
    }, GROUP_COL)


def test_news_type_whitelist_excludes_noise():
    """L1：综合管理/公司动态等栏目直接排除，即使标题撞主题词。"""
    v = _classify_row("我公司召开市场经营分析会", news_type="公司动态")
    assert v["accepted"] is False and v["reason"] == "news_type_excluded", v


def test_source_name_not_counted_as_keyword():
    """假阳性根因：source_name 参与匹配会误命中。用仍在词表里的『商客专区』做部门名验证。"""
    # 标题/摘要无主题词，仅 source_name 含『商客专区』（在词表中）→ 必须不入选
    v = _classify_row("关于召开季度工作会议的通知", news_type="市场经营", source="商客专区运营中心")
    assert v["accepted"] is False and v["hits"] == [], v
    # 对照组：同样内容把主题词放进标题 → 应入选（证明词表本身有效，断言能真失败）
    v2 = _classify_row("商客专区季度经营分析", news_type="市场经营")
    assert v2["accepted"] is True and "商客专区" in v2["hits"], v2


def test_other_province_classified_as_benchmark():
    """L2/L3：外省公司市场经营动作归为 other_province 对标。"""
    v = _classify_row("宁夏公司加快FTTR规模拓展")
    assert v["accepted"] is True and v["org"] == "other_province", v


def test_jiangsu_province_not_misclassified():
    """江苏公司归 province，不误判为集团或外省。"""
    v = _classify_row("江苏公司深化工业互联网拓展", summary="商客专线")
    assert v["accepted"] is True and v["org"] == "province", v
    # 裸"集团"是部门名泛称，不得把本省主体误判为集团（S2 回归）
    v2 = _classify_row("江苏公司深化集团客户拓展", summary="商客专线")
    assert v2["accepted"] is True and v2["org"] == "province", v2


def test_active_filter_excludes_irrelevant(db):
    """默认视图 active 排除已排除噪音，但可显式查全部。"""
    _row(db, "A 商客")
    b = _row(db, "B 噪音")
    b.process_status = "irrelevant"
    db.commit()
    assert svc.list_items(db, status="active")["total"] == 1
    assert svc.list_items(db, status="irrelevant")["total"] == 1
    assert svc.list_items(db, status="all")["total"] == 2


def test_stats_not_scoped_by_category(db):
    """点某分类后，其余分类卡片仍显示真实数量（M5 回归）。"""
    a = _row(db, "A 商客政策"); a.category = "policy"
    b = _row(db, "B 市场宣传"); b.category = "promo"
    db.commit()
    r = svc.list_items(db, category="policy", status="all")
    assert r["total"] == 1, r  # 列表只 1 条 policy
    assert r["stats"].get("promo") == 1, r["stats"]  # 但 promo 卡片仍计数
    assert r["stats"]["total"] == 1, r["stats"]  # total 跟随列表口径
