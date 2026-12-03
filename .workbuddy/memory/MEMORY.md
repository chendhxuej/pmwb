# PMWB 项目长期记忆

> 只记「不可推导的约束」。历史全文见 `archive/MEMORY-2026-11-11-prev.md`；每日细节见 `YYYY-MM-DD.md`。

## 铁律
- 邮件 AI 自测一律 dry_run；真发仅老大页面显式点击（confirm_send=true）。
- **市场资讯（12-03）事实层不可污染**：OA 原文/摘要/快照是事实，`ai_summary` 只是整理；采集器已有 `raw_text` 禁覆盖、编辑页禁把 `summary` 回填 `raw_text`。OA 匿名只读接口 `POST /news-view/news/pageList`（栏目与关键词唯一源 `constants/market_intel.py`），首次全量只拉元数据、增量首页 500 连 20 已存在即停；不模拟登录、不定时扫全站。长正文列必须 LONGTEXT；MySQL 禁 `NULLS LAST` 用 `case`；异常必须 `db.rollback()`。
- **内网采集管控铁律（12-03 老大定，后续所有内网信息采集方案必做）**：任何内网采集必须先评估①服务端负载影响 ②被检测/异常判定风险 ③合规授权边界 ④数据外发风险，四项写进方案才可动手。OA 架构=F5→APISIX网关→Java，无显式限流但网关有访问日志；现行采集串行无并发、QPS≈0.24、单次全量约 116 请求/8 分钟，负载可忽略、无攻击特征（不登录不越权不爆破），但有脚本特征（默认 UA+顺序翻页），管控上优先真实 UA 标识+限速抖动+错峰+留痕。采集内容为企业内部信息本地存储，**AI 汇总一律走本地模型禁走外网 LLM**。
- **市场资讯筛选口径（12-03 二轮）三层漏斗唯一源 `constants/market_intel.py`**：L1 `newsTypeName` 三级栏目白名单（市场经营/市场纵览/客户服务/集团数据；综合管理/公司动态排除，比关键词准）；L2 `_infer_subject` 主体判定顺序=外省>江苏本省>集团实体>默认，裸"集团"是部门名泛称禁用；L3 精确主题词，**只匹配标题+摘要禁拼 source_name**（"集团客户部"曾致 11687 条假阳性）。外省归 `other_province`（各省市场动作供对标，AI 汇总放二期）。**存库值只用 code**（PROCESS_STATUS/ORIGINS 的 value 是中文展示名，仅 /meta 映射用），旧中文值已归一+兼容映射防御。存量重筛 `/market-intel/sync/rescreen`（insert=False 只打标不新增、逐行精确计数），默认列表 status=active 排除 irrelevant；stats 用不含 category 的 stats_base 防止点分类后其他卡片归零。
- git 提交走 `~/.workbuddy/bin/git-safe-commit.sh` + 精确文件清单（禁 --all / 切分支 / worktree）；`verify_*.cjs` 需 `git add -f`；远端真态用 `git ls-remote`。
- 取材边界：PMWB 建设本身不是老大工作内容，模块里记录的**业务内容**才是。
- 单一真相源：口径/枚举/映射只留一处，禁第二份实现、禁另造排除清单。
- 墓碑与在册分离：merge/作废留行追溯但列表默认排除；簇数后端一次返 live/merged，前端只显示不推导。
- 数据落位：结构化数据本地 MySQL；文件一律 `D:\项目\` 下；禁写 C 盘。
- 数据分析不得依赖人（客诉 v4.2 最高约束）：禁人工确认/复核/判定卡/盲评；人只在过程外定口径、事后调。通道不可用→自动未归类并标「待自动补跑」，禁转人工/降级关键词/兜底类压未归类率。
- **公共能力主笔记禁套统一模板**（11-29 老大否决上轮全量迁移）：各领域保留自己的「功能介绍说明」结构；GIMS 反向地址同步=参考样本，**只读不迁移、内容零改动**。`_repair_damaged_main_note` 对 capability 直接 return（保活不重排），§7/§8 仍 rebuild；新建领域由 `_sync_create_vault` 落模板。存量整理用 `scripts/tidy_capability_notes.py`（同标题块去重、空壳删、H1归位、自动节移末尾且用标准编号——`replace_section` 按 `##` 边界切节，自动节后禁跟 `###` 否则吞正文），防丢校验靠实质文本行集合。判成功看内容语义，不看「结构规范度」。

## 运行
- FastAPI+Vue3+EP+MySQL；8000/8001/5173/3306/邮件3210；解释器 `backend/venv/Scripts/python.exe`；改 py 须重启（taskkill 按 PID→keeper ~10s 拉起，禁按映像名全杀）。keeper `C:\pmwb-scripts\pmwb-keeper.py`（日志 `C:\pmwb-logs\keeper.log`）；五服务 Automatic。
- 包络 `{code,message,data}`；`request.js` code===0 已解 `data.data`，`api.*` 禁二次解包；`now_cn()` 禁 utcnow()；多负责人唯一 `utils/owners.py`+`utils/owner.js::ownerList`。
- MySQL 排障：精简 PATH 预检（`set PATH=C:\Windows\System32&& mysqld --version`）查 DLL（0xC0000135=缺 `vcruntime140_1.dll`）→启动前 3306 释放→就绪须「服务 Running + 3306 属主 SessionId=0」。用户会话能跑≠服务能跑。
- ⚠ 同名表 pmwb_org：pmwb_master 权威、运行时全走 HTTP；坏壳 20260908105939 致 multiple heads，**须显式 revision id**。
- 沙箱 taskkill/Stop-Process 常拒绝访问→另起 8010 实例验证，不打断 8000。**11-11 起主服务重启一律老大本人操作：AI 只给指令，不自行执行、不再询问；交付末尾固定附「重启指令」。**
- 「重启后页面没变化」先查浏览器侧：8000 index.html 不带 Cache-Control，F5 可能取旧 JS；解法=关标签重开/Ctrl+Shift+R/`?v=`；判定用 `verify_complaint_overall_dom.mjs` 分别以 8000/5173 跑。
- **服务重启 ≠ 前端构建**：8000 托管 `frontend/dist`，重启只重载 Python；前端改必须 `npx vite build --outDir dist`。判据：8000 入口 JS 名 == dist/index.html 且 assets 含新 chunk。评审原型放 `frontend/public/`（随 build 进 dist）；`docs/` 被 gitignore。

## 客诉
- 服务化唯一 `services/complaint/`；「批量转派≠组织修复」「已回复≠结单」；上周有效天数<5 环比标不可比。
- 三层 L0/L1每单 `root_cause`/L2根因库；枚举唯一 `constants/complaint_rootcause.py`；写入唯二 `rootcause.py`(root_cause/fault_*/rc_*)、`rootcause_lib.py`(rootcause_no)。归并「规则分桶→桶内 LLM 分组→auto_merge_similar 跨桶消重」，禁逐条判定。G1-G5 主导，置信度只兜底(0.5)；批量=同簇当周≥3；rc_status 无人工队列(low→insufficient)；分布分母=已分析单量。
- 台账：锚=根因簇(rootcause_no/nos)，category_l2 只快照；识别仅 R1簇批量/R2环比激增/R3复发；known_flag 分母=已判定单量(`known.py` 唯一写入)。①dry_run 短路写分支；②累加字段先判 first_sight，after_import 末尾 rebuild_counters()；③SQLite 测试禁 MySQL 专有函数(FIND_IN_SET/FIELD/DATE/NOW()/SUBSTRING_INDEX/GROUP_CONCAT SEPARATOR)、时间戳用参数；④SURGE_MIN(5) 与 BATCH_WEEK_MIN(3) 重叠→source_type 恒 rootcause_batch；⑤dedupe_inflight 保留规则与 `_problem_cluster_index` 一致。
- 族/模块：主视角=业务链路族(8族，`STAGE_TO_THEME` 确定性映射，唯一 `themes.py::theme_stats`)；环比按日均(`_effective_days`)，两周合计<5 标 low_sample，未归因不摊派；咨询 is_defect=0 不进台账但留族内。L2 闭集唯一 `constants/complaint_module.py`(20条)，键=模块×失效对象×失效性质，`match_module_problem` 只由 `module_aggregate.py` 调；咨询隔离 MP-CONSULT。
- 周报/导出：静态快照，默认周=库内最新；进行中周禁补 0(`metrics.collect` 出 in_progress/elapsed_days/future_days/data_until，日均按已过天数、wow=None)。改展示 `REPORT_VERSION+1`；`report_status` 按 created_time 自然周+模板版本+行数判 stale；下载/预览 no-store。导出唯一 `GET /tickets/export`（**注册在 `/tickets/{ticket_id}` 前**），`_ticket_where(q)` 与列表共用，36 列全文 xlsx 不分页；AI 全文唯一 `AiAnalysisDialog.vue`；禁裸 URL 下载，统一 `utils/download.js`。**HTML 周报预览 `openWithAuth` 新标签页、保存 `downloadWithAuth` fetch+blob，共用唯一 `prepareReport(week)`**；后端 FileResponse 已 attachment+RFC5987，文件名禁前端另写。
- **看板口径：展示=排序=下钻=同一周**。`module-problem/classes` 前端必显式传 week；TOP 榜 `week_cnt`（`ticket_cnt` 全周期禁混用）+week 下钻；`known.summary.known_problems` 按 **`known_problem_no`** 分组，下钻同列+`known_flag=1`；族「本周」来自 theme_stats，`drillTheme` 必带 `th.week`；`rc.clusters[].cnt` 本周口径与 `_ticket_where(week+rootcause_no)` 同源（含 insufficient 单）；根因分布分母 `analyzed` 用途不同——误用会「卡片 8 / 下钻 9」；报告簇表头写「本周 ≥5 单」；族「累计」与一次性个案全周期须另标。
- 整体视图：`GET /overall` **不接 week**，唯一 `services/complaint/overall.py`（全表；14 个有效天数≥5 的完整周算周均与异常，W31/W46 不完整；异常 |x−μ|≥1.5σ 或环比≥50%）；前端 `components/OverallOverview.vue` 顶部常驻；下钻复用唯一 TicketDrillDrawer，新增 `status`/`unclassified` 键须在 `_ticket_where`、`_TICKET_FILTER_KEYS`、`activeFilters()`、路由白名单四处对齐。
- 历史导入：CLI 退出杀 daemon 线程，大批量须持久后台串全链；`merge()` 同步迁移簇锚否则已知判定全失配；LLM 唯一 DeepSeek。**`pipeline.run` 不覆盖三条落库链，每次导入后必补**：`problem_pipeline.run_full(force=False)` → `module_aggregate.run_aggregate(dry_run=False)` → `known.mark(db)`，最后重生成 W45/W46 报告。主链用 `run_weekly <file> --no-pdf` 同步跑，禁走页面 API。
- 周报全貌：报告开头常驻「全周期投诉全貌」章（唯一取数 `overall.collect`，标「与下方 6 章本周口径不同源、不可加总」）；写 `pmwb-report-overall-total/-until` meta 判 stale。报告 HTML 在 `docs/客诉周报/` 被 gitignore 不入库；模板升级后重生成 W45/W46，提醒老大重启后端。
- 回归：`rootcause.mjs`/`analysis.mjs`/`module_problem.mjs`/`export_report.py`/`ai_export.mjs`/`dashboard_consistency.py`/`dashboard_dom.mjs`/`overall.py`/`overall_dom.mjs`/`report_download_dom.mjs`。**断言禁写死快照值**：基线从 `/overall`、`/metrics` 动态取，模板版本 `>=3`；`pytest test_complaint*` 既有 2 红=SEPARATOR 在 SQLite 不支持，非新引入。

## 其他模块
- 任务中心 7 collector，唯一 `TASK_SOURCES`，`_collect` 静默吞异常→拉空先查「采集失败」；创建龄≥30 橙/≥60 红。高级别工单 `constants/levels.py`+R1-R4，池=open/tracking/escalated。
- 周反馈邮件导入唯一 `services/keywork_mail_import.py`（页面/CLI 薄封装）；源=邮件中心收件箱 SQLite(`MAIL_CENTER_DB` 只读)；ISO 周按发送日期、正文【月/周计划】标签归类、状态只认显式位且只进不退(`STATUS_FLOW`)、新建前归一化标题查重；备注 `[W44] 说明`；原文进 `weekly_feedback.raw_text`；路由 `/key-works/mail-import/*` 在 `/{kw_id}` 前。
- 会议类型唯一 `pmwb_meeting_type`（中文名直落、改名级联、被引用改停用）；跨天统一 `meetingCoversDay`；`normalizeHm` 1430→14:30。
- 需求：三层 sent_emails+ext+evaluation；dev 滞留唯一 `dev_entered_map/dev_days_map`；「已上线」必填 `delivered_date`（⚠ 11-20 核查前端 `saveDetail/saveReq` 与后端已无强制，勿依赖）；分类字典 CRUD 路由在 `/{req_id}` 前。敏感需求唯一 `sensitive_req.py`，judge_reason 单值 R4>R1>R5，dismiss 短路。状态注册表唯一 `constants/status_registry.py`，新增状态前后端 + `/meta/status-domains` 两处都加，列 String(32) 禁 ENUM。需求工单「已作废」=`cancelled`（11-29 老大定）：任意状态（含 closed 已上线）可进入、终态不可逆；催办排除、敏感跟踪 dropped、1:1 关联沿用全状态镜像；前端三处下拉+标签统一走注册表，禁再硬编码。
- 需求工单关联（11-26）：唯一表 `pmwb_requirement_link`，**1:1 单向**（主 `req_id`→从 `linked_req_id`，两端各自唯一），迁移 `20261126000001` 显式 revision。唯一写入口 `RequirementService.set_link`（禁自关联/反向成环/目标被占用），状态变更唯一同步点 `update_ext→_mirror_status_to_linked`：全状态镜像、同步侧绕过 allowed_next、只传一层不递归；主工单自身仍遵守状态机。提出人唯一真相源仍是 `sent_emails.proposer`，`update_ext` 已支持写回（页面基本信息可改）；插件 `popup.js::isValidValue` 拦「手机号码」等并列标签，禁在后端造第二份词表。
- **PRD 需求分析集成（11-20，11-22 再修正）**：router 独立前缀 `/api/v1/prd/*`（避开 `/requirements/{req_id}` 通配）；service `services/prd_analysis.py` + 常量 `constants/prd_prompt.py` + 表 `pmwb_prd_*`；知识源=内网 Git 3 仓库本机 CLI 同步 + Windows GCM（服务端零凭据），无 clone 走规则降级并标注；入口在 RequirementDeliveryView 步骤3、与用户故事平级独立；不加 PRD 状态；复用 `call_best_available`，外网 LLM 会外发需求文本，交付须标注。**落位铁律**：PRD.md 必须写入 `requirement_delivery._resolve_paths(req_id,req_name)` 的真实文件夹（与说明书/附件同处），禁自行拼 req_id 清洗规则；主文件名固定 `PRD.md`，v2+ 额外留痕 `PRD-v{N}.md`，回传 `file_path` 前端展示。**涉及系统唯一真相源**=`prd_analysis.all_systems(db)`（知识系统 CRM/BOSS/订单中心 + 需求工单 `sent_emails.system_name` 实际值，共 10 个），`SYSTEM_DIR_ALIAS` 把中文显示名映射到 clone 目录（订单中心→ORDER_CENTER），`KnowledgeSource` 无白名单、无 clone 自动降级无知识；「知识同步」仅 3 个有内网仓库系统，其余系统可分析但无知识（前端带「无库」角标）。待澄清点从 PRD 6.1 反解、`/prd/refine/{trace}` 二次评估 v2 零迁移。
- 邮件：收口 dispatch_email；自动抄送唯一 `AUTO_CC_RULES`；收件人 `utils/email.py::resolve_contact_emails`；附件 `[{filename,contentBase64,mimeType?}]` 或引用型 `[{refType,refId,name}]`，解析唯一 `mail_attachment_refs.py::merge_attachments`；body 25mb/PMWB 20MB；12 处 MailComposeDialog 全 `with-attachments`；统一邮件中心独立仓库 `chendhxuej/tongyi_email`，改动须 `npx tsc` 重编译+重启 Mail。
- 鉴权：JWT `routers/auth.py`+`core/security.py`+AuthMiddleware（白名单 /auth/login、/health，**仅拦 /api/***，静态资源匿名否则白屏）；公网 AUTH_REQUIRED=true；花生壳→8000，SPAStaticFiles 托管 dist。插件 popup 直连 `/api/v1/plugins/*`（扁平 success/error 包络），改鉴权/回包须同步 Grep 插件。
- 工作量 review_workload??workload，归月=dev entered_at 全额，split_owners 后各计全额；资料库导航「全部」计数前端派生；厂家团队 `active_team_systems()` 唯一源，别名=中台 pmwb_org 三列禁 LIKE 硬凑。

## UI / 验证
- 令牌唯一源 design.css，禁硬编码十六进制、**禁 :deep()**；栅格 `.pm-col-N` 禁 inline gridColumn；指标卡用 .kpi-card/.cat-tile/.stat-tile/.pm-stat 禁自建；行内 el-dropdown `trigger="click"`；断点 1400/1100/960/768；新功能拆独立组件放 `components/<模块>/`。
- **主笔记图片展示链路唯一方案**：后端 `get_main_note_structured` 收集 `![[...]]`/相对图片（只许 png/jpg/gif/bmp/svg/webp 且须在 vault 内）转 `assets` data URL；前端 `DomainDetailPanel::normalizeBibleImages` 仅替换语法后交 marked。禁用「新增 /api 静态图片路由」方案——`/api/*` 走 JWT，`<img src>` 不带 Authorization，公网必挂。
- 运行态≠代码态：前端必真实 DOM 断言；computed('字符串') 白屏且 build 无感；schema 白名单陷阱；MySQL 假阴性须新连接+READ COMMITTED。
- **回归断言函数必须收 `(name, cond, extra)`**：写成 `(n,e='')` 恒 PASS（清一色 true 是信号）；新 e2e 先确认失败条件能真失败；SPA 首导航偶发旧上下文→导航重试，不放宽断言。
- **SQLite 内存库写测试**：`sa_inspect(db.connection())` 不用 `.bind`（close 触发 rollback 冲掉未提交 INSERT）；commit 前取返回快照，不依赖 `db.refresh()`。
- **autoflush=False 坑**：`db.add()` 后同锚第二次查询看不到未 flush 行 → 唯一约束冲突；新建关联行后必须 `db.flush()`。
- **CDP DOM 异步等待**：`waitFor(容器)` 不证明数据已回，须再 `waitFor(数据行选择器)`；teleport 抽屉多个 `.el-drawer` 按内容取可见实例；mock 缺字段会触发 render error 中断 Vue 更新（如 evaluations 期望数组却返回 `{}`）。
- e2e 血泪：pageFunction 禁引用 Node 侧函数；el-dropdown 菜单 teleport 多隐藏实例先锁可见菜单；el-table 挂载补 scheduleHydrate；CDP 视口用 matchMedia；断言前注入 `transition:none`；`element.click()` 更稳。
- Edit 回执≠落盘须 grep 复核；vite build 用 `--outDir dist-xxx` 验证、正式产物仍 dist；行尾**按该文件既有行尾**（`read_bytes` 数 \r\n），`api/complaint.js`=CRLF、`RootcauseLib.vue`=LF。
- 多 AI 共树：`git commit -- <文件清单>`；fake_master 隔离；后端全量 pytest 既有 ~29 红勿误判；`tests/conftest.py` 在 import main 前强制 AUTH_REQUIRED=false。
- **排版管理 PB（11-19 全量交付 pb-1~pb-9）**：契约 `.workbuddy/tasks/pb-0-contracts.md`，方案 `docs/排版管理模块设计方案_评审稿.md` v1.2；路由 `/api/v1/paiban/*`、表 `pmwb_pb_*`、枚举唯一 `backend/constants/paiban.py`；后端 8 个 `services/paiban_*.py`+`routers/paiban.py`(32端点)，前端 `views/paiban/{Track,Team,RiskSupervise,Feedback,VersionPlan}View.vue`。铁律：主行/团队子行不可加总、默认计划回落不落副本、CRM 提前 7 自然日准入+未准入自动顺延+单据级手工例外、例外单不计上线率分子、结构化反馈四字段才自动采纳、督办 dry_run 自测+页面 confirm_send 真发；本期不做部分上线/不接任务中心/不回写运营 BUG 工单。迁移 `20261119000002` 显式 revision（多 head）。
