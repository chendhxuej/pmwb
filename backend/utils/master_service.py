"""Master Service HTTP 客户端 — PMWB 后端调用人员中台。"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from core.config import settings
from utils.validators import validate_email_strict

logger = logging.getLogger(__name__)

# 组织映射类数据的进程内缓存时长（秒）。
# 理由：插件厂商同步是高频路径，每次都打 8001 会拖慢；而这类配置变更极少且不要求秒级生效。
ORG_MAP_CACHE_TTL = 60.0


class MasterServiceError(Exception):
    """人员中台返回业务错误（携带中台原文与 HTTP 状态，供上层分别转 400/404）。"""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class MasterServiceClient:
    """封装对 pmwb-master-service 的 HTTP 调用。

    所有方法返回 (ok: bool, data: Any, error_msg: str)。
    """

    def __init__(self, base_url: str = ""):
        self.base_url = base_url or settings.MASTER_SERVICE_URL.rstrip("/")
        self._client: Optional[httpx.Client] = None
        self._cache: Dict[str, Tuple[float, Any]] = {}

    def clear_cache(self) -> None:
        """清空进程内缓存（测试与「改完立刻生效」场景用）。"""
        self._cache.clear()

    def _cached(self, key: str, loader) -> Tuple[Any, bool]:
        """带 TTL 的进程内缓存。

        约定：loader 成功返回非 None 值，失败返回 None。
        返回 (值, degraded)：
          · (值, False)  —— 新鲜值
          · (值, True)   —— 陈旧值兜底（中台不可达）
          · (None, True) —— 彻底取不到，调用方按「中台不可达」降级
        **只有成功才写缓存**，避免把失败态固化住。
        """
        now = time.time()
        hit = self._cache.get(key)
        if hit and hit[0] > now:
            return hit[1], False
        value = loader()
        if value is not None:
            self._cache[key] = (now + ORG_MAP_CACHE_TTL, value)
            return value, False
        if hit:
            logger.warning("Master 取 %s 失败，回退陈旧缓存（degraded）", key)
            return hit[1], True
        return None, True

    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=10.0)
        return self._client

    def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"{self.base_url}{path}"
        try:
            resp = self.client.request(method, url, **kwargs)
            resp.raise_for_status()
            body = resp.json()
            if body.get("code") == 0:
                return {"ok": True, "data": body.get("data"), "error": None}
            return {
                "ok": False,
                "data": None,
                "error": body.get("message", "Unknown error"),
                "status": resp.status_code,
            }
        except httpx.HTTPStatusError as e:
            # 中台业务错误统一返回 {code,message,data}（400），FastAPI 原生错误才是 detail。
            # 只读 detail 会把「已存在同名组织…」这类可读原因吞成 "400 Bad Request"。
            body = {}
            try:
                body = e.response.json() or {}
            except Exception:
                body = {}
            detail = body.get("detail") or body.get("message") or str(e)
            if isinstance(detail, list):
                detail = "；".join(
                    str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail
                )
            logger.warning("Master service HTTP error: %s %s -> %s", method, path, detail)
            return {"ok": False, "data": None, "error": detail, "status": e.response.status_code}
        except httpx.RequestError as e:
            logger.warning("Master service unreachable: %s %s -> %s", method, path, e)
            return {"ok": False, "data": None, "error": f"人员中台服务不可用: {e}", "status": None}

    # ------------------------------------------------------------------
    # 健康检查
    # ------------------------------------------------------------------
    def health(self) -> dict:
        return self._request("GET", "/api/v1/health")

    # ------------------------------------------------------------------
    # 组织
    # ------------------------------------------------------------------
    def list_orgs(self) -> List[dict]:
        r = self._request("GET", "/api/v1/basic-data/orgs")
        return r["data"] if r["ok"] else []

    def get_org(self, org_id: int) -> Optional[dict]:
        orgs = self.list_orgs()
        for o in orgs:
            if o.get("id") == org_id:
                return o
        return None

    def create_org(self, data: dict, raise_error: bool = False) -> Optional[dict]:
        r = self._request("POST", "/api/v1/basic-data/orgs", json=data)
        if r["ok"]:
            return r["data"]
        if raise_error:
            raise MasterServiceError(r["error"] or "创建组织失败", r.get("status"))
        return None

    def update_org(self, org_id: int, data: dict, raise_error: bool = False) -> Optional[dict]:
        r = self._request("PUT", f"/api/v1/basic-data/orgs/{org_id}", json=data)
        if r["ok"]:
            return r["data"]
        if raise_error:
            raise MasterServiceError(r["error"] or "更新组织失败", r.get("status"))
        return None

    def delete_org(self, org_id: int, force: bool = False) -> bool:
        path = f"/api/v1/basic-data/orgs/{org_id}"
        if force:
            path += "?force=true"
        r = self._request("DELETE", path)
        return r["ok"]

    # ------------------------------------------------------------------
    # 系统别名映射（组织 → 外部工单系统名）
    #
    # 口径铁律（与人员中台一致，主后端**不做第二份判定**）：
    #   · 映射的唯一真相源在人员中台 pmwb_org（org_type / target_system_name / aliases）
    #   · target_system_name 为空 = 映射到自身组织名
    #   · 多个组织填同一个 target = 多对一；主组织 = 按 (sort, id) 升序第一条
    # ------------------------------------------------------------------
    def org_type_options(self) -> List[str]:
        """组织类型合法值。**取值域唯一真相源在中台**，禁止本地硬编码。"""
        r = self._request("GET", "/api/v1/basic-data/org-type-options")
        return r["data"] if r["ok"] else []

    def target_system_options(self) -> Tuple[List[str], bool]:
        """中台侧「目标系统名」候选集。返回 (候选集, degraded)。"""
        def load():
            r = self._request("GET", "/api/v1/basic-data/target-system-options")
            return r["data"] if r["ok"] else None

        data, degraded = self._cached("target_system_options", load)
        return data or [], degraded

    def org_mapping_index(self) -> Tuple[Optional[List[dict]], bool]:
        """全量映射索引，按 (sort, id) 升序。返回 (索引, degraded)。

        None 表示「中台不可达」，调用方必须按降级处理（跳过依赖索引的匹配层级），
        **绝不静默当成空映射**（那会把本该匹配的工单判成 unmatched）。
        """
        def load():
            r = self._request("GET", "/api/v1/basic-data/org-mapping-index")
            return r["data"] if r["ok"] else None

        data, degraded = self._cached("org_mapping_index", load)
        if data is None:
            return None, True
        return data, degraded

    # ------------------------------------------------------------------
    # 人员
    # ------------------------------------------------------------------
    def list_staffs(self, org_id: Optional[int] = None, keyword: Optional[str] = None) -> List[dict]:
        params = {}
        if org_id:
            params["org_id"] = org_id
        if keyword:
            params["keyword"] = keyword
        r = self._request("GET", "/api/v1/basic-data/staffs", params=params or None)
        return r["data"] if r["ok"] else []

    def get_staff(self, staff_id: int) -> Optional[dict]:
        staffs = self.list_staffs()
        for s in staffs:
            if s.get("id") == staff_id:
                return s
        return None

    def create_staff(self, data: dict, raise_error: bool = False) -> Optional[dict]:
        # 与 create_org 对齐：业务错误（如「人员已存在：孙开祥」，uk_staff_name_org
        # 唯一约束）必须把中台原文透出，否则上层只剩笼统的「创建人员失败」。
        r = self._request("POST", "/api/v1/basic-data/staffs", json=data)
        if r["ok"]:
            return r["data"]
        if raise_error:
            raise MasterServiceError(r["error"] or "创建人员失败", r.get("status"))
        return None

    def update_staff(self, staff_id: int, data: dict) -> Optional[dict]:
        r = self._request("PUT", f"/api/v1/basic-data/staffs/{staff_id}", json=data)
        return r["data"] if r["ok"] else None

    def delete_staff(self, staff_id: int) -> bool:
        r = self._request("DELETE", f"/api/v1/basic-data/staffs/{staff_id}")
        return r["ok"]

    # ------------------------------------------------------------------
    # 角色/身份定义
    # ------------------------------------------------------------------
    def list_roles(self) -> List[dict]:
        r = self._request("GET", "/api/v1/basic-data/roles")
        return r["data"] if r["ok"] else []

    def create_role(self, data: dict) -> Optional[dict]:
        r = self._request("POST", "/api/v1/basic-data/roles", json=data)
        return r["data"] if r["ok"] else None

    def update_role(self, role_id: int, data: dict) -> Optional[dict]:
        r = self._request("PUT", f"/api/v1/basic-data/roles/{role_id}", json=data)
        return r["data"] if r["ok"] else None

    def delete_role(self, role_id: int) -> bool:
        r = self._request("DELETE", f"/api/v1/basic-data/roles/{role_id}")
        return r["ok"]

    # ------------------------------------------------------------------
    # 轻量选项（选人组件下拉用）
    # ------------------------------------------------------------------
    def org_options(self) -> List[dict]:
        """返回启用的组织名称列表（轻量，不加载人员明细）。"""
        r = self._request("GET", "/api/v1/basic-data/org-options")
        return r["data"] if r["ok"] else []

    def role_options(self) -> List[dict]:
        """返回启用的身份名称列表（轻量，不加载人员明细）。"""
        r = self._request("GET", "/api/v1/basic-data/role-options")
        return r["data"] if r["ok"] else []

    # ------------------------------------------------------------------
    # 选人组件
    # ------------------------------------------------------------------
    def staff_options(self) -> List[dict]:
        r = self._request("GET", "/api/v1/basic-data/staff-options")
        return r["data"] if r["ok"] else []

    # ------------------------------------------------------------------
    # 批量导入
    # ------------------------------------------------------------------
    def import_orgs_staffs(self, rows: List[dict]) -> dict:
        """通过 Excel-like 行数据导入，暂不支持直接传 rows。
        走文件上传路径或由 PMWB 本地 BasicDataService 处理。
        这里提供占位，实际走 POST /api/v1/basic-data/import 文件上传。
        """
        return {"ok": False, "error": "请使用文件上传接口"}

    def upload_import_file(self, file_content: bytes, filename: str) -> dict:
        """上传 Excel 文件到 master 服务导入。"""
        try:
            files = {"file": (filename, file_content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
            resp = self.client.post(
                f"{self.base_url}/api/v1/basic-data/import",
                files=files,
                timeout=30.0,
            )
            resp.raise_for_status()
            body = resp.json()
            if body.get("code") == 0:
                return {"ok": True, "data": body.get("data"), "error": None}
            return {"ok": False, "data": None, "error": body.get("message", "Unknown error")}
        except Exception as e:
            logger.warning("Master service import failed: %s", e)
            return {"ok": False, "data": None, "error": str(e)}

    def download_template(self) -> Optional[bytes]:
        try:
            resp = self.client.get(f"{self.base_url}/api/v1/basic-data/template")
            resp.raise_for_status()
            return resp.content
        except Exception as e:
            logger.warning("Master service template download failed: %s", e)
            return None

    # ------------------------------------------------------------------
    # 人员解析
    # ------------------------------------------------------------------
    def resolve_staff_id(self, name: str) -> Optional[int]:
        """按姓名解析 staff_id。同名多人时返回第一个 enabled。"""
        staffs = self.list_staffs(keyword=name)
        for s in staffs:
            if s.get("name") == name and s.get("enabled", True):
                return s["id"]
        return None

    def active_email_staffs(self) -> List[dict]:
        """返回所有启用且邮箱合法的人员（收件人全量数据源，邮箱统一 strip）。

        口径唯一真相源在人员中台；按姓名解析与插件收件人同步均走此处，
        禁止各自再拼一份过滤条件。
        email 脏数据（把姓名填进邮箱，如「汪精深」）不得进入：否则会被当作
        「已解析成功」拼进收件人，最终被邮件中心 500 拒收（2026-12-09 事故）。
        """
        try:
            staffs = self.list_staffs() or []
        except Exception as exc:  # noqa: BLE001
            logger.warning("人员中台拉取人员失败: %s", exc)
            return []
        result: List[dict] = []
        for s in staffs:
            if not s.get("enabled", True):
                continue
            email = str(s.get("email") or "").strip()
            if not validate_email_strict(email):
                if email:
                    logger.warning(
                        "人员邮箱非法，已跳过（请修正基础数据）：name=%s email=%r",
                        s.get("name"), email,
                    )
                continue
            item = dict(s)
            item["email"] = email
            result.append(item)
        return result

    def staff_email_index(self) -> Dict[str, str]:
        """返回 {姓名: 邮箱} 索引（仅启用且邮箱合法的人员）。

        用于邮件收件人按姓名解析邮箱，避免逐个姓名发起 HTTP 请求。
        """
        return {s.get("name"): s["email"] for s in self.active_email_staffs()}

    def resolve_staff_emails(self, names: List[str]) -> Dict[str, Optional[str]]:
        """按姓名列表解析人员中台邮箱，返回 {姓名: 邮箱|None}。

        同名多人时取第一个启用的匹配。姓名大小写精确匹配。
        """
        idx = self.staff_email_index()
        result: Dict[str, Optional[str]] = {}
        for name in names or []:
            if not name or not str(name).strip():
                continue
            target = str(name).strip()
            result[target] = idx.get(target)
        return result

    def list_sa_staffs(self) -> List[dict]:
        """返回所有 role_hint 为 SA 且启用、邮箱合法的人员（团队 SA 数据源）。"""
        return [
            s for s in self.active_email_staffs()
            if (s.get("role_hint") or "").strip() == "SA"
        ]


master_service_client = MasterServiceClient()
