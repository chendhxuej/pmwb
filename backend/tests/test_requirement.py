from datetime import date
import json

import pytest
from fastapi.testclient import TestClient

from db.models import PmwbDevTicket, SentEmail
from tests.factories import RequirementExtFactory


def _create_sent_email(db, **kwargs):
    defaults = {
        "req_id": "REQ-TEST-001",
        "req_name": "测试需求",
        "proposer": "张三",
        "propose_time": "2026-07-01",
        "background": "背景",
        "description": "描述",
        "clarification": "澄清",
        "system_name": "测试系统",
        "sa_name": "李四",
        "send_datetime": "2026-07-01",
        "workload": 5.0,
        "is_involved": 1,
        "dev_ticket_no": "TICKET-001",
        "involve_dev": "是",
    }
    defaults.update(kwargs)
    obj = SentEmail(**defaults)
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def test_list_requirements(client: TestClient, db):
    _create_sent_email(db, req_id="REQ-001", req_name="需求1")
    _create_sent_email(db, req_id="REQ-002", req_name="需求2")
    RequirementExtFactory.create(db, req_id="REQ-001", status="accepted")
    response = client.get("/api/v1/requirements")
    assert response.status_code == 200
    data = response.json()
    assert data["data"]["total"] >= 2


def test_get_requirement_detail(client: TestClient, db):
    _create_sent_email(db, req_id="REQ-DETAIL-001", req_name="详情需求")
    RequirementExtFactory.create(db, req_id="REQ-DETAIL-001", priority="P0", status="dev")
    response = client.get("/api/v1/requirements/REQ-DETAIL-001")
    assert response.status_code == 200
    data = response.json()
    assert data["data"]["req_id"] == "REQ-DETAIL-001"
    assert data["data"]["ext"]["priority"] == "P0"


def test_update_requirement_ext(client: TestClient, db):
    _create_sent_email(db, req_id="REQ-UPDATE-001")
    RequirementExtFactory.create(db, req_id="REQ-UPDATE-001", status="proposed")
    response = client.put(
        "/api/v1/requirements/REQ-UPDATE-001",
        json={"status": "accepted", "priority": "P1", "tags": "标签1,标签2"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["data"]["ext"]["status"] == "accepted"
    assert data["data"]["ext"]["priority"] == "P1"
    assert data["data"]["ext"]["tags"] == "标签1,标签2"


def test_get_requirement_stats(client: TestClient, db):
    _create_sent_email(db, req_id="REQ-STAT-001")
    _create_sent_email(db, req_id="REQ-STAT-002")
    RequirementExtFactory.create(db, req_id="REQ-STAT-001", status="accepted")
    response = client.get("/api/v1/requirements/stats")
    assert response.status_code == 200
    data = response.json()
    assert data["data"]["total"] >= 2
    assert data["data"]["accepted"] >= 1


def test_stats_dedup_by_req_id(client: TestClient, db):
    """同一需求文号多条团队评估，需求总数只计1个。"""
    _create_sent_email(db, req_id="REQ-DEDUP-001", sa_name="陈山", system_name="订单中心")
    _create_sent_email(db, req_id="REQ-DEDUP-001", sa_name="戴晓飞", system_name="生产运营平台")
    _create_sent_email(db, req_id="REQ-DEDUP-001", sa_name="郑文东", system_name="CRM")
    response = client.get("/api/v1/requirements/stats")
    assert response.status_code == 200
    assert response.json()["data"]["total"] == 1


def test_list_eval_count(client: TestClient, db):
    """列表返回每个需求的团队评估数量。"""
    _create_sent_email(db, req_id="REQ-EC-001", sa_name="陈山", system_name="订单中心")
    _create_sent_email(db, req_id="REQ-EC-001", sa_name="戴晓飞", system_name="生产运营平台")
    response = client.get("/api/v1/requirements")
    assert response.status_code == 200
    items = response.json()["data"]["items"]
    target = next(i for i in items if i["req_id"] == "REQ-EC-001")
    assert target["eval_count"] == 2


def test_get_evaluations(client: TestClient, db):
    """获取需求下所有团队评估记录（一个团队一条）。"""
    _create_sent_email(db, req_id="REQ-EVAL-001", sa_name="陈山", system_name="订单中心")
    _create_sent_email(db, req_id="REQ-EVAL-001", sa_name="郑文东", system_name="CRM")
    response = client.get("/api/v1/requirements/REQ-EVAL-001/evaluations")
    assert response.status_code == 200
    data = response.json()["data"]
    assert len(data) == 2
    sas = {row["sa_name"] for row in data}
    assert sas == {"陈山", "郑文东"}
    assert "opinion" in data[0]
    assert "proposer" in data[0]  # 催办正文需要提出人上下文
    assert "system_name" in data[0]


def test_update_evaluation(client: TestClient, db):
    """更新团队评估工作量与评估意见，写入评估表且可回读。"""
    _create_sent_email(db, req_id="REQ-UE-001", sa_name="陈山", system_name="订单中心", workload=None)
    # 首次访问会从邮件自动播种，拿到评估记录自身 id
    resp0 = client.get("/api/v1/requirements/REQ-UE-001/evaluations")
    eval_id = resp0.json()["data"][0]["id"]
    response = client.put(
        f"/api/v1/requirements/REQ-UE-001/evaluations/{eval_id}",
        json={"workload": 8.5, "review_workload": 9.0, "opinion": "需评审后确认", "dev_ticket_no": "DEV-2026-001"},
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["workload"] == 8.5
    assert data["review_workload"] == 9.0
    assert data["opinion"] == "需评审后确认"
    # 开发单号统一从需求级 SentEmail 回填（本用例源行值为 TICKET-001），
    # 请求里传的 DEV-2026-001 不再写入评估记录自身
    assert data["dev_ticket_no"] == "TICKET-001"

    # 回读确认持久化
    resp2 = client.get("/api/v1/requirements/REQ-UE-001/evaluations")
    row = next(r for r in resp2.json()["data"] if r["id"] == eval_id)
    assert row["workload"] == 8.5
    assert row["review_workload"] == 9.0
    assert row["opinion"] == "需评审后确认"
    assert row["dev_ticket_no"] == "TICKET-001"


def test_update_evaluation_not_found(client: TestClient, db):
    """更新不存在的评估记录返回 data=None。"""
    response = client.put(
        "/api/v1/requirements/REQ-X/evaluations/999999",
        json={"workload": 1.0},
    )
    assert response.status_code == 200
    assert response.json()["data"] is None


def test_create_and_delete_evaluation(client: TestClient, db):
    """手动新增一条团队评估记录，可出现在列表；删除后不再出现（不会复活）。"""
    _create_sent_email(db, req_id="REQ-CAD-001", req_name="增删测试")
    create_resp = client.post(
        "/api/v1/requirements/REQ-CAD-001/evaluations",
        json={"sa_name": "王五", "system_name": "计费中心", "workload": 3.0, "review_workload": 3.5, "opinion": "ok", "dev_ticket_no": "T-1"},
    )
    assert create_resp.status_code == 200
    new_ev = create_resp.json()["data"]
    assert new_ev["sa_name"] == "王五"
    assert new_ev["review_workload"] == 3.5

    list_resp = client.get("/api/v1/requirements/REQ-CAD-001/evaluations")
    rows = list_resp.json()["data"]
    assert any(r["id"] == new_ev["id"] and r["review_workload"] == 3.5 for r in rows)

    del_resp = client.delete(f"/api/v1/requirements/REQ-CAD-001/evaluations/{new_ev['id']}")
    assert del_resp.status_code == 200
    assert del_resp.json()["data"]["deleted"] is True

    list_resp2 = client.get("/api/v1/requirements/REQ-CAD-001/evaluations")
    assert all(r["id"] != new_ev["id"] for r in list_resp2.json()["data"])


def test_delete_seeded_record_not_resurrect(client: TestClient, db):
    """删除由邮件播种出的评估记录后，重新读取不应再自动播种复活。"""
    _create_sent_email(db, req_id="REQ-DSR-001", sa_name="陈山", system_name="订单中心")
    resp0 = client.get("/api/v1/requirements/REQ-DSR-001/evaluations")
    eval_id = resp0.json()["data"][0]["id"]

    del_resp = client.delete(f"/api/v1/requirements/REQ-DSR-001/evaluations/{eval_id}")
    assert del_resp.status_code == 200

    resp1 = client.get("/api/v1/requirements/REQ-DSR-001/evaluations")
    assert resp1.json()["data"] == []


def _create_dev_ticket(db, req_id, ticket_no="DT-1", status="created", go_live_date=None):
    obj = PmwbDevTicket(
        ticket_no=ticket_no,
        req_id=req_id,
        system_name="测试系统",
        status=status,
        go_live_date=go_live_date,
    )
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def test_version_required_date_update_and_clear(client: TestClient, db):
    """需求可设置版本要求日期，且可清空为 NULL。"""
    _create_sent_email(db, req_id="REQ-VR-001")
    resp = client.put(
        "/api/v1/requirements/REQ-VR-001",
        json={"version_required_date": "2026-08-01"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["ext"]["version_required_date"] == "2026-08-01"

    # 清空
    resp2 = client.put(
        "/api/v1/requirements/REQ-VR-001",
        json={"version_required_date": None},
    )
    assert resp2.status_code == 200
    assert resp2.json()["data"]["ext"]["version_required_date"] is None


def test_tracking_status_overdue(client: TestClient, db):
    """版本要求已过期且工单未完成 -> 超期。"""
    _create_sent_email(db, req_id="REQ-TRK-OVD")
    client.put("/api/v1/requirements/REQ-TRK-OVD", json={"version_required_date": "2020-01-01"})
    _create_dev_ticket(db, req_id="REQ-TRK-OVD", status="created")

    list_resp = client.get("/api/v1/requirements")
    item = next(i for i in list_resp.json()["data"]["items"] if i["req_id"] == "REQ-TRK-OVD")
    assert item["tracking_status"] == "overdue"

    detail = client.get("/api/v1/requirements/REQ-TRK-OVD").json()["data"]
    assert detail["tracking_status"] == "overdue"
    assert detail["linked_tickets"][0]["flag"] == "overdue"


def test_tracking_status_on_time(client: TestClient, db):
    """工单已上线且早于版本要求 -> 按时。"""
    _create_sent_email(db, req_id="REQ-TRK-OK")
    client.put("/api/v1/requirements/REQ-TRK-OK", json={"version_required_date": "2099-01-01"})
    _create_dev_ticket(db, req_id="REQ-TRK-OK", status="live", go_live_date=date(2098, 1, 1))

    detail = client.get("/api/v1/requirements/REQ-TRK-OK").json()["data"]
    assert detail["tracking_status"] == "on_time"
    assert detail["linked_tickets"][0]["flag"] == "on_time"


def test_tracking_status_none_without_ticket(client: TestClient, db):
    """设置了版本要求但无关联工单 -> 无工单。"""
    _create_sent_email(db, req_id="REQ-TRK-NONE")
    client.put("/api/v1/requirements/REQ-TRK-NONE", json={"version_required_date": "2026-12-01"})
    detail = client.get("/api/v1/requirements/REQ-TRK-NONE").json()["data"]
    assert detail["tracking_status"] == "none"
    assert detail["linked_tickets"] == []


def test_stats_dev_ticket_missing(client: TestClient, db):
    """涉及开发但 dev_ticket_no 为空的需求应计入 dev_ticket_missing。"""
    _create_sent_email(db, req_id="REQ-DM-1", is_involved=1, dev_ticket_no="")
    _create_sent_email(db, req_id="REQ-DM-2", is_involved=1, dev_ticket_no="TICKET-9")
    _create_sent_email(db, req_id="REQ-DM-3", is_involved=0, dev_ticket_no="")
    response = client.get("/api/v1/requirements/stats")
    assert response.status_code == 200
    assert response.json()["data"]["dev_ticket_missing"] == 1


# ---------------------------------------------------------------------------
# 手工新建需求（2026-10-12）：工作台录入插件未抓到的需求
# ---------------------------------------------------------------------------


def test_create_manual_requirement_auto_id(client: TestClient, db):
    """不带文号创建：自动生成「手工需求（年）第（MMDDNNN）号」，落 origin='manual'。"""
    resp = client.post(
        "/api/v1/requirements",
        json={
            "req_name": "关于商客专区报价能力优化的需求",
            "proposer": "陈大海",
            "system_name": "商客专区",
            "sa_name": "吴胜捷",
            "priority": "P0",
            "description": "手工录入的需求描述",
            "version_required_date": "2026-11-30",
        },
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    rid = data["req_id"]
    assert rid.startswith("手工需求（")
    assert rid.endswith("）号")
    assert data["origin"] == "manual"
    assert data["req_name"] == "关于商客专区报价能力优化的需求"
    assert data["ext"]["priority"] == "P0"
    assert data["ext"]["status"] == "proposed"
    assert data["ext"]["version_required_date"] == "2026-11-30"
    # 源行落库且可被需求宇宙（唯一口径）看到
    row = db.query(SentEmail).filter(SentEmail.req_id == rid).first()
    assert row is not None and row.origin == "manual"
    assert row.send_datetime is None  # 手工需求不伪装已发邮件

    listed = client.get("/api/v1/requirements", params={"req_id": rid}).json()["data"]
    assert listed["total"] == 1
    assert listed["items"][0]["origin"] == "manual"


def test_create_manual_requirement_seq_increment(client: TestClient, db):
    """同日连续创建，文号序号递增（001 → 002）。"""
    r1 = client.post("/api/v1/requirements", json={"req_name": "手工需求A"}).json()["data"]["req_id"]
    r2 = client.post("/api/v1/requirements", json={"req_name": "手工需求B"}).json()["data"]["req_id"]
    assert r1 != r2
    assert r1[-5:-2] == "001"
    assert r2[-5:-2] == "002"


def test_create_manual_requirement_custom_id_and_duplicate(client: TestClient, db):
    """自带文号可创建；同文号重复创建被拒绝（避免误覆盖历史需求）。"""
    custom = "敏捷需求（2026）第（101299999）号"
    r1 = client.post("/api/v1/requirements", json={"req_name": "漏采补录需求", "req_id": custom})
    assert r1.status_code == 200
    assert r1.json()["data"]["req_id"] == custom

    r2 = client.post("/api/v1/requirements", json={"req_name": "重复文号", "req_id": custom})
    assert r2.status_code == 400
    assert "已存在" in r2.json()["detail"]


def test_create_manual_requirement_duplicate_plugin_id(client: TestClient, db):
    """插件已抓取过的文号，手工新建同样拒绝（防止双份记录）。"""
    _create_sent_email(db, req_id="REQ-PLUGIN-001", req_name="插件需求")
    resp = client.post("/api/v1/requirements", json={"req_name": "手工重复", "req_id": "REQ-PLUGIN-001"})
    assert resp.status_code == 400


def test_create_manual_requirement_requires_name(client: TestClient, db):
    """需求名称为空 → 422 参数校验失败。"""
    resp = client.post("/api/v1/requirements", json={"req_name": ""})
    assert resp.status_code == 422


def test_delete_manual_requirement_removes_source(client: TestClient, db):
    """手工需求删除 → 源行一并真删（不会从需求宇宙复活）；插件需求保持只读保留。"""
    rid = client.post("/api/v1/requirements", json={"req_name": "待删除手工需求"}).json()["data"]["req_id"]
    client.put(f"/api/v1/requirements/{rid}", json={"status": "accepted"})

    resp = client.delete(f"/api/v1/requirements/{rid}")
    assert resp.status_code == 200
    assert resp.json()["data"]["removed_source"] is True
    assert db.query(SentEmail).filter(SentEmail.req_id == rid).first() is None
    assert client.get("/api/v1/requirements", params={"req_id": rid}).json()["data"]["total"] == 0

    # 插件来源需求：源行保留
    _create_sent_email(db, req_id="REQ-KEEP-001")
    resp2 = client.delete("/api/v1/requirements/REQ-KEEP-001")
    assert resp2.json()["data"]["removed_source"] is False
    assert db.query(SentEmail).filter(SentEmail.req_id == "REQ-KEEP-001").first() is not None


# ---------------------------------------------------------------------------
# 状态机流转校验 (2026-10-19)
# ---------------------------------------------------------------------------

def test_update_partial_live_from_dev(client: TestClient, db):
    """dev → partial_live 合法流转"""
    _create_sent_email(db, req_id="REQ-SM-001")
    RequirementExtFactory.create(db, req_id="REQ-SM-001", status="dev")
    resp = client.put("/api/v1/requirements/REQ-SM-001", json={"status": "partial_live"})
    assert resp.status_code == 200
    assert resp.json()["data"]["ext"]["status"] == "partial_live"


def test_update_live_failed_from_dev(client: TestClient, db):
    """dev → live_failed 合法流转"""
    _create_sent_email(db, req_id="REQ-SM-002")
    RequirementExtFactory.create(db, req_id="REQ-SM-002", status="dev")
    resp = client.put("/api/v1/requirements/REQ-SM-002", json={"status": "live_failed"})
    assert resp.status_code == 200
    assert resp.json()["data"]["ext"]["status"] == "live_failed"


def test_update_partial_live_to_closed(client: TestClient, db):
    """partial_live → closed 合法流转（全部上线）"""
    _create_sent_email(db, req_id="REQ-SM-004")
    RequirementExtFactory.create(db, req_id="REQ-SM-004", status="partial_live")
    resp = client.put("/api/v1/requirements/REQ-SM-004", json={"status": "closed"})
    assert resp.status_code == 200
    assert resp.json()["data"]["ext"]["status"] == "closed"


def test_update_partial_live_to_live_failed(client: TestClient, db):
    """partial_live → live_failed 合法流转（再次失败）"""
    _create_sent_email(db, req_id="REQ-SM-006")
    RequirementExtFactory.create(db, req_id="REQ-SM-006", status="partial_live")
    resp = client.put("/api/v1/requirements/REQ-SM-006", json={"status": "live_failed"})
    assert resp.status_code == 200
    assert resp.json()["data"]["ext"]["status"] == "live_failed"


def test_update_live_failed_to_dev(client: TestClient, db):
    """live_failed → dev 合法流转（回退重新上线）"""
    _create_sent_email(db, req_id="REQ-SM-005")
    RequirementExtFactory.create(db, req_id="REQ-SM-005", status="live_failed")
    resp = client.put("/api/v1/requirements/REQ-SM-005", json={"status": "dev"})
    assert resp.status_code == 200
    assert resp.json()["data"]["ext"]["status"] == "dev"


def test_update_live_failed_to_closed_rejected(client: TestClient, db):
    """非法流转拒绝：live_failed → closed 应返回 400（必须回开发重走）"""
    _create_sent_email(db, req_id="REQ-SM-003")
    RequirementExtFactory.create(db, req_id="REQ-SM-003", status="live_failed")
    resp = client.put("/api/v1/requirements/REQ-SM-003", json={"status": "closed"})
    assert resp.status_code == 400
    assert "不允许" in resp.json()["detail"]


def test_update_closed_to_dev_rejected(client: TestClient, db):
    """非法流转拒绝：closed 终态 → dev 应返回 400"""
    _create_sent_email(db, req_id="REQ-SM-007")
    RequirementExtFactory.create(db, req_id="REQ-SM-007", status="closed")
    resp = client.put("/api/v1/requirements/REQ-SM-007", json={"status": "dev"})
    assert resp.status_code == 400
    assert "不允许" in resp.json()["detail"]


def test_stats_contains_new_keys(client: TestClient, db):
    """/requirements/stats 返回值包含 partial_live/live_failed 键"""
    _create_sent_email(db, req_id="REQ-ST-001")
    RequirementExtFactory.create(db, req_id="REQ-ST-001", status="partial_live")
    _create_sent_email(db, req_id="REQ-ST-002")
    RequirementExtFactory.create(db, req_id="REQ-ST-002", status="live_failed")

    resp = client.get("/api/v1/requirements/stats")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["partial_live"] == 1
    assert data["live_failed"] == 1
    # 存量键不受影响
    assert "proposed" in data
    assert "accepted" in data
    assert "dev" in data
    assert "closed" in data
    assert "paused" in data


# ---------------------------------------------------------------------------
# 已作废终态（2026-11-29）：任何状态可进入，进入后不可逆
# ---------------------------------------------------------------------------
_REQ_STATUSES = ("proposed", "accepted", "dev", "partial_live", "live_failed", "closed", "paused")


@pytest.mark.parametrize("src", _REQ_STATUSES)
def test_any_status_can_be_cancelled(client: TestClient, db, src):
    """任何状态（含终态 closed 已上线）都可以进入「已作废」。"""
    rid = f"REQ-CXL-{src}"
    _create_sent_email(db, req_id=rid, req_name=rid)
    RequirementExtFactory.create(db, req_id=rid, status=src)
    resp = client.put(f"/api/v1/requirements/{rid}", json={"status": "cancelled"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["ext"]["status"] == "cancelled"


def test_cancelled_is_terminal(client: TestClient, db):
    """「已作废」不可逆：不能改回任何状态。"""
    rid = "REQ-CXL-TERM"
    _create_sent_email(db, req_id=rid, req_name=rid)
    RequirementExtFactory.create(db, req_id=rid, status="cancelled")
    for target in _REQ_STATUSES:
        resp = client.put(f"/api/v1/requirements/{rid}", json={"status": target})
        assert resp.status_code == 400, f"cancelled → {target} 应被拒绝"


def test_stats_contains_cancelled(client: TestClient, db):
    rid = "REQ-CXL-STAT"
    _create_sent_email(db, req_id=rid, req_name=rid)
    RequirementExtFactory.create(db, req_id=rid, status="cancelled")
    resp = client.get("/api/v1/requirements/stats")
    assert resp.status_code == 200
    assert resp.json()["data"]["cancelled"] >= 1


def test_cancelled_excluded_from_urge(db):
    """作废需求不再继续开发 → 不进团队评估催办列表。"""
    from services.requirement import requirement_service

    rid = "REQ-CXL-URGE"
    _create_sent_email(db, req_id=rid, req_name=rid, workload=None)
    RequirementExtFactory.create(db, req_id=rid, status="cancelled")
    requirement_service.get_evaluations(db, rid)  # 从 sent_emails 播种未完成评估行
    groups = requirement_service.pending_by_sa(db)
    assert rid not in json.dumps(groups, ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# 需求分类（2026-10-25）：工单分类字段落 ext.category，随字典表维护
# ---------------------------------------------------------------------------

def test_create_manual_requirement_with_category(client: TestClient, db):
    """手工新建带需求分类 → 落 ext.category。"""
    resp = client.post(
        "/api/v1/requirements",
        json={"req_name": "带分类的手工需求", "category": "业务流程优化"},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["ext"]["category"] == "业务流程优化"
    rid = data["req_id"]
    # 清理
    client.delete(f"/api/v1/requirements/{rid}")


def test_update_category_and_clear(client: TestClient, db):
    """分类可随时更新，且允许清空（NULL）。"""
    _create_sent_email(db, req_id="REQ-CAT-001")
    RequirementExtFactory.create(db, req_id="REQ-CAT-001", status="proposed")

    resp = client.put("/api/v1/requirements/REQ-CAT-001", json={"category": "一线操作提效"})
    assert resp.status_code == 200
    assert resp.json()["data"]["ext"]["category"] == "一线操作提效"

    resp2 = client.put("/api/v1/requirements/REQ-CAT-001", json={"category": ""})
    assert resp2.status_code == 200
    assert resp2.json()["data"]["ext"]["category"] is None


def test_list_filter_by_category(client: TestClient, db):
    """列表按 category 精确过滤。"""
    _create_sent_email(db, req_id="REQ-CF-001")
    RequirementExtFactory.create(db, req_id="REQ-CF-001", status="proposed", category="BC协同")
    _create_sent_email(db, req_id="REQ-CF-002")
    RequirementExtFactory.create(db, req_id="REQ-CF-002", status="proposed", category="智能应用")

    resp = client.get("/api/v1/requirements", params={"category": "BC协同"})
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert [i["req_id"] for i in items] == ["REQ-CF-001"]

    resp2 = client.get("/api/v1/requirements", params={"category": "不存在的分类"})
    assert resp2.status_code == 200
    assert resp2.json()["data"]["total"] == 0

