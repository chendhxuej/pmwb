from pathlib import Path

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    APP_NAME: str = "产品经理个人工作台"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    SECRET_KEY: str  # 强制从环境变量/.env 读取，禁止硬编码默认值

    # Database
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 3306
    DB_USER: str = "root"
    DB_PASSWORD: str  # 强制从环境变量/.env 读取，禁止硬编码弱密码默认值
    DB_NAME: str = "yxtyg_db"
    DB_CHARSET: str = "utf8mb4"
    DATABASE_URL: str = ""

    EMAIL_CENTER_URL: str = "http://localhost:3210"
    EMAIL_CENTER_API_KEY: str = ""  # 可选，若邮件中心配置了 API_KEY 则填写
    # 统一邮件中心的收件箱库（SQLite）。重点工作「从邮件导入」只读该库取周反馈原文；
    # 留空则用默认部署路径。换库/换机器时只改这一处。
    MAIL_CENTER_DB: str = ""

    # 邮件发送安全护栏（铁律：防 AI/程序误将测试邮件发给真实同事）
    # 默认开启 dry_run：dispatch_email 在未收到 confirm_send=True 时只落库 email_records、
    # 绝不调用 3210 真发。前端真实点发送 / 系统自动发信必须显式传 confirm_send=True。
    MAIL_DRY_RUN: bool = True
    # 收件人白名单（可选）：填陈大海邮箱后生效；confirm_send 但含白名单外收件人时记高危告警。
    # .env 示例：MAIL_OWNER_EMAILS=["chend@cmcc.example.com"]
    MAIL_OWNER_EMAILS: list = []

    # 邮件统一治理：本人标识（用于会议遗留任务归属分流）+ 默认邮件签名
    SELF_NAME: str = "陈大海"
    EMAIL_SIGNATURE: str = "陈大海\n中国移动通信集团江苏有限公司 · 数智化部\n13901581364"
    # 邮件签名档（v1 仅 default；后续可按 scene 的 signature_key 引用多档，P3 再做管理页）
    EMAIL_SIGNATURE_MAP: dict = {"default": "陈大海\n中国移动通信集团江苏有限公司 · 数智化部\n13901581364"}
    MASTER_SERVICE_URL: str = "http://localhost:8001"
    OBSIDIAN_VAULT_PATH: str = "D:\\项目\\知识图谱"

    # ===== 市场资讯：内网 OA 新闻采集 =====
    # 只访问公司内网只读接口，凭据不落盘；地址集中此处，换环境只改一处。
    OA_NEWS_BASE_URL: str = "http://oaenter.js.cmcc"
    OA_NEWS_LIST_PATH: str = "/news-view/news/pageList"
    OA_NEWS_DETAIL_PATH: str = "/news-view/news/opennews"
    OA_NEWS_TIMEOUT: int = 20
    # 原文快照落盘目录（D:\项目\ 下，禁写 C 盘）
    MARKET_INTEL_SNAPSHOT_DIR: str = ""
    # ── 采集管控（12-03 老大定：内网采集必评负载/检测/合规/外发四项）──
    # 真实可溯源 UA（不伪装浏览器，便于网关日志审计时说明用途）
    # 注：HTTP header 值必须 ASCII，故用英文标注身份，不伪装浏览器 UA
    MARKET_INTEL_UA: str = "PMWB-MarketIntel/1.0 (local workstation; Jiangsu Mobile Digitalization Dept; owner: chendahai)"
    # 页间随机抖动秒数（降低负载+弱化脚本固定频率特征）
    MARKET_INTEL_DELAY_MIN: float = 0.5
    MARKET_INTEL_DELAY_MAX: float = 1.5
    # 低峰时段窗口（24h，逗号分隔；full/rescreen 大批量建议在这些时段跑）
    MARKET_INTEL_OFFPEAK_WINDOWS: str = "22:00-08:00,12:00-13:30"
    # 非低峰时段是否强制拒绝大批量采集（false=仅提示，老大手动触发优先）
    MARKET_INTEL_OFFPEAK_ENFORCE: bool = False

    # 需求交付：附件 / 分析说明书 归档目录（基于 Obsidian vault 派生）
    REQUIREMENT_ATTACHMENT_DIR: str = "业务建设\\需求附件"
    REQUIREMENT_DOC_DIR: str = "业务建设\\需求分析说明书"

    # PRD 需求分析：skill 原样接入的内网 Git 知识库本地 clone 根目录（只读，凭据不落盘）。
    # 老大本机执行 prd-workflow-init 的 init_knowledge.py 克隆到此目录；未克隆时自动降级为无知识分析。
    PRD_KNOWLEDGE_ROOT: str = "D:\\项目\\knowledge"
    PRD_KNOWLEDGE_MAX_SCAN: int = 600      # 单次分析最多扫描的 md 文件数
    PRD_KNOWLEDGE_MAX_SNIPPETS: int = 12   # 进入上下文的知识片段上限

    # 重点工作交付物归档目录（Obsidian vault 内相对目录，落在 08-工作任务 与 10-业务建设 之间）
    KEY_WORK_VAULT_DIR: str = "09-重点工作"
    REQUIREMENT_DOC_TEMPLATE: str = str(
        Path(__file__).resolve().parent.parent / "templates" / "需求分析说明书.docx"
    )

    # 产品圣经：业务大类 -> Obsidian vault 内相对路径（新增业务只需加一项）
    PRODUCT_BIBLE: list = [
        {
            "key": "group-sms",
            "name": "集团短信业务",
            "path": "01-业务知识/政企业务知识库/集团短信/集团短信产品业务知识.md",
        },
        {
            "key": "e-contract",
            "name": "电子协议",
            "format": "docx",
            "path": "06-附件/电子协议支撑服务能力白皮书V0.1.docx",
        },
    ]

    # 运营工单关联的知识笔记路径（Obsidian vault 内相对目录，已被重构整理）
    OPERATION_NOTE_FOLDERS: list = [
        "11-业务运营",
        "01-业务知识/政企业务知识库",
    ]

    # ===== 业务资料库：统一文件存储 =====
    # 上传根目录（项目内 uploads/）。留空则自动推导为项目根/uploads，与现有 uploads/operation 保持一致。
    UPLOAD_ROOT: str = ""
    # 单文件最大体积(MB)。现有上传点均无限制且全量读入内存，资料库先收口到此值。
    MAX_UPLOAD_SIZE_MB: int = 100
    # 批量上传单次允许的文件数量上限（业务资料库）。超限直接 400，避免一次请求拖垮服务。
    MAX_BATCH_UPLOAD_FILES: int = 50

    # ===== 会议附件：统一文件存储 =====
    # 文件实体落 {MEETING_ATTACHMENT_DIR}/{会议主键}/；留空自动推导为项目根/data/meeting_attachments。
    # 元数据 JSON 落 pmwb_meeting.attachments，唯一实现 services/meeting_attachment.py。
    MEETING_ATTACHMENT_DIR: str = ""

    BACKEND_HOST: str = "127.0.0.1"
    BACKEND_PORT: int = 8000

    # ===== 登录鉴权（mb-1：公网/穿透访问前置条件）=====
    # 本地开发默认关闭；公网/穿透开启时 AUTH_REQUIRED 必须置 true，且 AUTH_PASSWORD 必须配置。
    AUTH_REQUIRED: bool = False
    AUTH_USERNAME: str = "admin"
    AUTH_PASSWORD: str = ""  # 禁止硬编码，必须从 .env 读取
    AUTH_TOKEN_EXPIRE_MINUTES: int = 720  # token 有效期，默认 12h
    # CORS 白名单收口（mb-2）：本地开发默认 5173；公网/穿透时在 .env 追加穿透域名
    # .env 示例：CORS_ORIGINS=["http://localhost:5173","https://xxx.shelltunnel.com"]
    CORS_ORIGINS: list = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # 前端打包产物目录（mb-4）：留空自动推导为 <项目根>/frontend/dist。
    # 目录存在时由 8000 直接托管 SPA（穿透只映射 8000 即可访问页面）。
    FRONTEND_DIST: str = ""
    # 对外可访问基址：用于邮件正文内工单附件下载链接。公网部署时配置 PUBLIC_BASE_URL 覆盖默认值；
    # 留空则回退 http://{BACKEND_HOST}:{BACKEND_PORT}（仅本机/局域网可达，正式发送已真带附件，链接为辅助）。
    PUBLIC_BASE_URL: str = ""

    # ===== LLM 用户故事智能生成（继承 WorkBuddy models.json 的 Kimi Coding Plan） =====
    # 支持提供商：kimi / ollama / openai / deepseek / 任意 OpenAI 兼容接口
    US_STORY_LLM_ENABLED: bool = False                # 是否启用 LLM 生成
    US_STORY_LLM_PROVIDER: str = "kimi"               # kimi | ollama | openai | deepseek
    US_STORY_LLM_MODEL: str = "kimi-k2.6"             # Kimi Coding Plan 模型
    US_STORY_LLM_BASE_URL: str = "https://api.kimi.com/coding/v1"  # Kimi Coding Plan API
    US_STORY_LLM_API_KEY: str = ""                    # API Key（从 .env 读取）
    US_STORY_LLM_TEMPERATURE: float = 0.3             # 低温度保证合规输出一致性
    US_STORY_LLM_MAX_TOKENS: int = 16384               # 单次生成最大 token（大需求 20-50 条故事）
    US_STORY_LLM_TIMEOUT: int = 300                    # 请求超时（秒），大需求带 reasoning 建议≥300

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.DATABASE_URL:
            self.DATABASE_URL = (
                f"mysql+pymysql://{self.DB_USER}:{self.DB_PASSWORD}"
                f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
                f"?charset={self.DB_CHARSET}"
            )

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"


settings = Settings()
