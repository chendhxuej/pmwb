"""市场资讯模块唯一枚举与采集口径源。

铁律：分类/层级/条线/采集关键词只在此处定义，前后端均从 /market-intel/meta 获取，
禁止在 router / service / 前端组件里另写第二份清单。
"""

# 一级分类（页面「市场资讯」下的四个子模块）
CATEGORIES = [
    {"code": "policy", "name": "市场政策", "desc": "集团/省公司市场政策、管理要求"},
    {"code": "plan", "name": "业务规划", "desc": "市场口/技术口发展目标、年度计划"},
    {"code": "metric", "name": "市场指标", "desc": "业务发展指标、完成率与口径"},
    {"code": "promo", "name": "市场宣传", "desc": "分公司成果宣传、经验报道"},
]
CATEGORY_CODES = [c["code"] for c in CATEGORIES]

# 发布层级
ORG_LEVELS = [
    {"code": "group", "name": "集团公司"},
    {"code": "province", "name": "省公司"},
    {"code": "branch", "name": "分公司"},
    {"code": "other_province", "name": "外省对标"},
    {"code": "other", "name": "其他"},
]
ORG_LEVEL_CODES = [o["code"] for o in ORG_LEVELS]

# 业务条线（业务规划按市场口/技术口拆分）
BIZ_LINES = [
    {"code": "market", "name": "市场口"},
    {"code": "tech", "name": "技术口"},
    {"code": "general", "name": "综合"},
]
BIZ_LINE_CODES = [b["code"] for b in BIZ_LINES]

# 来源方式
ORIGINS = {
    "oa": "OA新闻采集",
    "manual": "手工录入",
    "upload": "材料上传",
}

# 加工状态
PROCESS_STATUS = {
    "raw": "待筛选",
    "relevant": "已入选",
    "irrelevant": "已排除",
    "enriched": "已加工",
}

# OA 栏目（唯一配置源）：一级「信息」，二级「省内要闻」/「集团信息」
OA_FIRST_MENU_ID = "NT-EFED7112-FACE-11E4-89A7-E9C17254B8C7"
OA_COLUMNS = [
    {
        "code": "province_news",
        "name": "省内要闻",
        "second_menu_id": "NT-4D6EFDFA-E3FF-11E0-943B-9D0D1DDCB942",
        "default_org_level": "province",
    },
    {
        "code": "group_news",
        "name": "集团信息",
        "second_menu_id": "NT-0C9E0E9C-E401-11E0-943B-9D0D1DDCB942",
        "default_org_level": "group",
    },
]

# ── 三层漏斗口径（2026-12-03 老大定，唯一真相源）──────────────────────

# L1 三级栏目白名单：只收市场经营/市场纵览/客户服务/集团数据。
# 综合管理/公司动态/工程网络/网维快报等为无效噪音，直接排除。
OA_NEWS_TYPE_WHITELIST = ["市场经营", "市场纵览", "客户服务", "集团数据"]

# L2 外省名单（标题主体判定用；江苏本省单列，不算外省）。
# 注意：仅用于识别"发文主体是否为外省公司"，不做任何事实生成。
OTHER_PROVINCES = [
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南", "广东",
    "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海", "宁夏", "新疆",
    "西藏", "内蒙古", "广西",
]

# L3 商客/政企市场主题词（命中才入正式分类；只匹配标题+摘要，禁拼 source_name）。
# 已剔除"集团客户/宽带/新增"等被部门名或泛用污染的宽词。
MARKET_TOPIC_KEYWORDS = [
    "商客", "政企", "一网通", "FTTO", "FTTR", "安防", "SaaS",
    "融合开通", "团单交付", "订单中心", "电子协议", "政企工作台", "商客专区",
    "智能报价", "商机推荐", "市场经营", "市场拓展", "市场政策", "发展目标",
    "经营指标", "完成率", "交付成功率", "客户规模", "专线", "集客市场",
    "中小企业", "要客", "流量经营", "Token运营", "视联网", "云盘", "家校",
    "康养", "校园市场", "工业互联网", "智慧医保", "移动高清", "家庭WiFi",
]

# L3 外省"优秀经验/成果"信号词（老大 12-03 选「市场经营类全收」）：
# 外省在白名单栏目 + 命中主题词即收；信号词仅用于 relevance_hit 打标
# （便于后续 AI 汇总排序），不作准入门槛。
BENCHMARK_SIGNAL_WORDS = [
    "深化", "加快", "强化", "拓展", "攻坚", "创新", "领先", "首个", "标杆",
    "成效", "经验", "做法", "典型", "案例", "提升", "赋能", "规模",
]

# 单批次详情全文抓取上限（防对 OA 造成压力）
DETAIL_BATCH_LIMIT = 200
# 采集页大小
LIST_PAGE_SIZE = 500
