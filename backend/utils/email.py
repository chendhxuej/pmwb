import logging

import httpx

from core.config import settings

logger = logging.getLogger("pmwb.email")


class EmailCenterClient:
    """统一邮件中心 HTTP 客户端。"""

    def __init__(self, base_url: str = None):
        self.base_url = base_url or settings.EMAIL_CENTER_URL
        self.client = httpx.Client(base_url=self.base_url, timeout=10.0)

    def send_email(
        self,
        to: str | list[str],
        subject: str,
        body: str,
        template_id: str = None,
        template_data: dict = None,
        body_format: str = "text",
        cc: str | list[str] = None,
        email_type: str = None,
        attachments: list[dict] = None,
        raise_on_error: bool = True,
    ) -> dict:
        # 默认按纯文本(text/plain)发送：邮件客户端会忠实保留换行符，
        # 预览(textarea / white-space: pre-wrap)与收到邮件的段落排版完全一致。
        # 若改为 html，正文里的 \n 会被折叠成空格，导致"发出去变成一整段"。
        # raise_on_error=False 时：邮件中心不可用改为返回 {"ok": False, "error"} 而非抛异常，
        # 调用方据此降级（记录失败但不 500）。默认 True 保持与 plugin/历史调用方契约一致。
        payload = {
            "to": to if isinstance(to, list) else [to],
            "subject": subject,
            "body": body,
            "bodyFormat": body_format,
        }
        if cc:
            payload["cc"] = cc if isinstance(cc, list) else [cc]
        if email_type:
            payload["type"] = email_type
        if attachments:
            payload["attachments"] = attachments
        if template_id:
            payload["template_id"] = template_id
        if template_data:
            payload["template_data"] = template_data

        try:
            response = self.client.post("/api/send", json=payload)
            if response.status_code >= 400:
                # 直接抛裸 HTTP 错误时调用方只看到「Server error '500 ...'」，
                # 真实原因（如收件人非法）全被埋掉；这里把邮件中心返回的 error 透出。
                detail = ""
                try:
                    parsed = response.json()
                    if isinstance(parsed, dict):
                        detail = str(parsed.get("error") or "")
                except Exception:  # noqa: BLE001
                    detail = (response.text or "")[:200]
                raise RuntimeError(
                    f"邮件中心返回 {response.status_code}：{detail or '未知错误'}"
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("发送邮件失败: %s", exc)
            if raise_on_error:
                raise
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "data": response.json()}

    def render_template(self, template_id: str, data: dict) -> dict:
        response = self.client.post(f"/api/templates/{template_id}/render", json=data)
        response.raise_for_status()
        return response.json()

    def list_templates(self, template_type: str | None = None) -> list:
        """按 type 列出统一邮件中心模版（返回 items 列表，可能为 []）。"""
        try:
            params = {"type": template_type} if template_type else None
            response = self.client.get("/api/templates", params=params, timeout=10.0)
            response.raise_for_status()
            data = response.json()
            return data.get("items", []) if isinstance(data, dict) else (data or [])
        except Exception as exc:  # noqa: BLE001
            logger.warning("查询邮件中心模版列表失败: %s", exc)
            return []


    def search_contacts(self, keyword: str) -> list:
        """在统一邮件中心通讯录中搜索联系人（按姓名/邮箱/部门模糊匹配）。"""
        try:
            response = self.client.get(
                "/api/contacts",
                params={"search": keyword},
                timeout=10.0,
            )
            response.raise_for_status()
            data = response.json()
            return data.get("items", []) if isinstance(data, dict) else []
        except Exception as exc:  # noqa: BLE001
            logger.warning("查询邮件中心通讯录失败: %s", exc)
            return []

    def resolve_contact_emails(self, names: list) -> dict:
        """按 SA 姓名列表解析真实邮箱，返回 {姓名: 邮箱|None}。

        优先通过邮件中心通讯录按姓名精确匹配；查不到或通讯录不可用时返回 None，
        并回退到人员主数据（master_service，选人组件 StaffSelect 同一数据源）按
        姓名精确匹配补查——通讯录是人工维护的稀疏库，人员主数据才是全站统一口径
        （2026-09-30 修复：自动带出的收件人姓名解析失败致发送报错，重选（直出
        邮箱）才能发）。
        """
        result: dict = {}
        for name in names or []:
            if not name:
                continue
            target = str(name).strip()
            result[target] = None
            items = self.search_contacts(target)
            for item in items:
                item_name = (item.get("name") or "").strip()
                email = (item.get("email") or "").strip()
                if item_name and item_name == target and email:
                    result[target] = email
                    break
        # 通讯录未命中的姓名 → 人员主数据回退（keyword 搜索后精确比对姓名）
        unresolved = [k for k, v in result.items() if not v]
        for name in unresolved:
            try:
                from utils.master_service import master_service_client

                staffs = master_service_client.list_staffs(keyword=name)
            except Exception as exc:  # noqa: BLE001
                logger.warning("人员主数据回退查询失败（%s）: %s", name, exc)
                continue
            for s in staffs or []:
                s_name = (s.get("name") or "").strip()
                s_email = (s.get("email") or "").strip()
                if s_name == name and s_email:
                    result[name] = s_email
                    break
        return result

    def health_check(self) -> dict:
        """检查统一邮件中心健康状态（对齐 email-manager 的 mailCenter.healthCheck）。"""
        try:
            response = self.client.get("/api/health", timeout=10.0)
            data = response.json() if response.content else None
            return {"ok": response.status_code == 200, "status": response.status_code, "detail": data}
        except Exception as exc:  # noqa: BLE001
            logger.warning("邮件中心健康检查失败: %s", exc)
            return {"ok": False, "error": str(exc)}


class MailCenterProxyClient:
    """邮件中心通用代理客户端，用于 PMWB 后端转发请求到统一邮件中心(3210)。

    与 EmailCenterClient 的区别：
    - EmailCenterClient 面向业务逻辑（send_email / resolve_contacts），有降级处理。
    - MailCenterProxyClient 面向管理页面 CRUD 透传，统一注入 API Key，返回原始 JSON。
    """

    def __init__(self, base_url: str = None, api_key: str = None):
        self.base_url = base_url or settings.EMAIL_CENTER_URL
        self.api_key = api_key if api_key is not None else settings.EMAIL_CENTER_API_KEY
        self.client = httpx.Client(base_url=self.base_url, timeout=15.0)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict = None,
        json: dict = None,
    ) -> dict | list | None:
        """发送请求到邮件中心，返回 JSON 响应。"""
        headers = {}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        response = self.client.request(
            method, path, params=params, json=json, headers=headers
        )
        response.raise_for_status()
        return response.json() if response.content else None


email_client = EmailCenterClient()
proxy_client = MailCenterProxyClient()
