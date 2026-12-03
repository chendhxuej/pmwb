import { createRouter, createWebHistory } from 'vue-router'
import MainLayout from '@/components/Layout/MainLayout.vue'
import HomeView from '@/views/HomeView.vue'
import { fetchMe } from '@/api/auth'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/LoginView.vue'),
    meta: { title: '登录' },
  },
  {
    path: '/',
    component: MainLayout,
    redirect: '/dashboard',
    children: [
      {
        path: 'dashboard',
        name: 'Dashboard',
        component: HomeView,
        meta: { title: '首页看板', icon: 'House' },
      },
      {
        // 任务中心：2026-09-18 由单页改左导航二级结构；2026-09-20 精简为「任务总览 + 全部任务」两个子页，
        // 8 个来源不再单独建子路由，统一在「全部任务」页通过 ?source= 检索条件展示（下钻即自动设置筛选）。
        // /task-center 保留重定向到总览，旧深链 ?tab=xxx 不再使用（催办中心深链仍可重定向）。
        path: 'task-center',
        component: () => import('@/views/TaskCenterLayout.vue'),
        redirect: '/task-center/overview',
        meta: { title: '任务中心', icon: 'List' },
        children: [
          {
            path: 'overview',
            name: 'TaskOverview',
            component: () => import('@/views/TaskOverviewView.vue'),
            meta: { title: '任务总览', icon: 'DataLine' },
          },
          {
            path: 'all',
            name: 'TaskAll',
            component: () => import('@/views/TaskCenterView.vue'),
            meta: { title: '全部任务', icon: 'Tickets' },
          },
          {
            // 2026-10-15：高级别工单（自动汇总 P0/P1、超期升格、母项继承、人工提级 →
            // 汇聚跟踪 + 批量邮件督办）。数据来自 /api/v1/high-level/*。
            path: 'highlevel',
            name: 'TaskHighLevel',
            component: () => import('@/views/TaskHighLevelView.vue'),
            meta: { title: '高级别工单', icon: 'Warning' },
          },
        ],
      },
      {
        // 排版管理（2026-11-19 pb-1 启动）：导航置于「任务中心」与「需求与交付」之间。
        // 5 个二级页，默认落地「排版跟踪」；MainLayout 依据 children 自动渲染二级导航。
        // pb-1 只交付「版本计划」页，其余页为带交付编号的占位（pb-2~pb-7 逐页替换）。
        path: 'paiban',
        component: () => import('@/views/paiban/PaibanLayout.vue'),
        redirect: '/paiban/track',
        meta: { title: '排版管理', icon: 'Calendar' },
        children: [
          {
            path: 'track',
            name: 'PaibanTrack',
            component: () => import('@/views/paiban/TrackView.vue'),
            meta: { title: '排版跟踪', icon: 'DataLine', pb: 'pb-2 / pb-3 / pb-8' },
          },
          {
            path: 'versions',
            name: 'PaibanVersions',
            component: () => import('@/views/paiban/VersionPlanView.vue'),
            meta: { title: '版本计划', icon: 'Calendar' },
          },
          {
            path: 'teams',
            name: 'PaibanTeams',
            component: () => import('@/views/paiban/TeamView.vue'),
            meta: { title: '团队跟踪', icon: 'User', pb: 'pb-4' },
          },
          {
            path: 'risks',
            name: 'PaibanRisks',
            component: () => import('@/views/paiban/RiskSuperviseView.vue'),
            meta: { title: '风险与督办', icon: 'Warning', pb: 'pb-5 / pb-6' },
          },
          {
            path: 'feedback',
            name: 'PaibanFeedback',
            component: () => import('@/views/paiban/FeedbackView.vue'),
            meta: { title: '反馈同步', icon: 'Message', pb: 'pb-7' },
          },
        ],
      },
      {
        path: 'requirement-delivery',
        name: 'RequirementDelivery',
        component: () => import('@/views/RequirementDeliveryView.vue'),
        meta: { title: '需求与交付', icon: 'Connection' },
      },
      {
        path: 'operation',
        component: () => import('@/views/OperationLayout.vue'),
        redirect: '/operation/overview',
        meta: { title: '运营监控', icon: 'Warning' },
        children: [
          {
            path: 'overview',
            name: 'OperationOverview',
            component: () => import('@/views/OperationView.vue'),
            meta: { title: '总览', icon: 'DataLine' },
          },
          {
            path: 'bug',
            name: 'WOBug',
            component: () => import('@/views/WorkOrderView.vue'),
            meta: { title: 'BUG管理', category: 'bug' },
          },
          {
            path: 'data',
            name: 'WOData',
            component: () => import('@/views/WorkOrderView.vue'),
            meta: { title: '数据异常管理', category: 'data' },
          },
          {
            path: 'prod',
            name: 'WOProd',
            component: () => import('@/views/WorkOrderView.vue'),
            meta: { title: '生产问题分析', category: 'prod' },
          },
          {
            path: 'task',
            name: 'WOTask',
            component: () => import('@/views/WorkOrderView.vue'),
            meta: { title: '临时交办任务', category: 'task' },
          },
          {
            // 旧热点投诉入口：2026-10-30 整合进客诉专题；2026-11-10 热点页退出菜单，
            // 旧入口统一跳到「主要投诉点」（闭集口径，含环比，已承接热点能力）
            path: 'complaint',
            name: 'WOComplaint',
            redirect: '/complaint-center/module-problem',
            meta: { title: '主要投诉点', category: 'complaint', hidden: true },
          },
          // ── 客诉专题分析：2026-10-30 升级为独立一级模块（见顶级 complaint-center），
          //    此处仅保留旧深链 /operation/complaint-center/** 重定向兼容 ──
          {
            path: 'complaint-center/:pathMatch(.*)*',
            name: 'ComplaintCenterLegacy',
            redirect: (to) => ({
              path: '/complaint-center/' + (to.params.pathMatch || 'dashboard'),
            }),
            meta: { hidden: true },
          },
          // ── 一线调研已升级为一级模块，此处仅保留旧深链重定向 ──
          {
            path: 'research',
            name: 'WOResearch',
            redirect: '/research',
            meta: { title: '一线调研', category: 'research', hidden: true },
          },
          {
            path: 'monitor',
            name: 'ProductionMonitor',
            component: () => import('@/views/ProductionMonitorPlaceholder.vue'),
            meta: { title: '生产监控', icon: 'Monitor', badge: '建设中' },
          },
        ],
      },
      // ── 客诉专题：原「运营监控」子模块，2026-10-30 升级为独立一级模块（v3.0）──
      // 五模块信息架构：投诉现状 → 热点投诉 → 问题台账 → 措施跟踪 → 工单明细；
      // 提级后侧边栏直接展示五子页；旧路径 /operation/complaint-center/** 由上方重定向兼容。
      {
        path: 'complaint-center',
        component: () => import('@/views/MeetingLayout.vue'),
        redirect: '/complaint-center/dashboard',
        meta: { title: '客诉专题', icon: 'DataAnalysis' },
        // 2026-11-10 导航瘦身（老大拍板）：客诉专题 8 页 → 5 核心页。
        // 删除的是「菜单可见性」，路由全部保留（历史链接/钻取仍可达）：
        //   · 热点投诉 = 与「主要投诉点」重复的 TOP 榜（旧 l2 口径），环比能力已并入主要投诉点
        //   · 根因库   = 逐单根因中间层（1122 簇，31% 单簇），从工单明细 rootcause_no 钻取到达
        //   · v4.2     = L1 简述中间层（1582 行/1216 种文本），纯管线输入，非人看页面
        children: [
          {
            path: 'dashboard',
            name: 'ComplaintDashboard',
            component: () => import('@/views/complaint/ComplaintDashboard.vue'),
            meta: { title: '投诉现状' },
          },
          {
            path: 'module-problem',
            name: 'ComplaintModuleProblem',
            component: () => import('@/views/complaint/ModuleProblemView.vue'),
            meta: { title: '主要投诉点' },
          },
          {
            path: 'problems',
            name: 'ComplaintProblemLedger',
            component: () => import('@/views/complaint/ProblemLedger.vue'),
            meta: { title: '问题台账' },
          },
          {
            path: 'actions',
            name: 'ComplaintActionLedger',
            component: () => import('@/views/complaint/ComplaintActionLedger.vue'),
            meta: { title: '措施跟踪' },
          },
          {
            path: 'tickets',
            name: 'ComplaintTicketLedger',
            component: () => import('@/views/complaint/ComplaintTicketLedger.vue'),
            meta: { title: '工单明细' },
          },
          // ── 以下为保留路由、不显示在侧栏 ──
          {
            path: 'hotspots',
            name: 'ComplaintHotspots',
            component: () => import('@/views/complaint/ComplaintHotspots.vue'),
            meta: { title: '热点投诉(旧口径)', hidden: true },
          },
          {
            path: 'rootcause',
            name: 'ComplaintRootcauseLib',
            component: () => import('@/views/complaint/RootcauseLib.vue'),
            meta: { title: '根因库(钻取明细)', hidden: true },
          },
          {
            path: 'problem-v42',
            name: 'ComplaintProblemV42',
            component: () => import('@/views/complaint/ProblemV42.vue'),
            meta: { title: '问题点类(v4.2)(中间层)', hidden: true },
          },
        ],
      },
      {
        path: 'market-intel',
        name: 'MarketIntel',
        component: () => import('@/views/marketIntel/MarketIntelView.vue'),
        meta: { title: '市场资讯', icon: 'TrendCharts' },
      },
      // ── 一线调研：原「运营监控」子模块，2026-09-10 升级为独立一级模块 ──
      // 数据层（pmwb_research_issue）与接口层（/api/v1/research）本就独立，
      // 本次仅调整导航层级；旧路径 /operation/research 由上方 redirect 兼容。
      {
        path: 'research',
        name: 'Research',
        component: () => import('@/views/ResearchIssueView.vue'),
        meta: { title: '一线调研', icon: 'Search' },
      },
      {
        path: 'meeting',
        name: 'Meeting',
        component: () => import('@/views/MeetingLayout.vue'),
        redirect: '/meeting/list',
        meta: { title: '会议日程', icon: 'Calendar' },
        children: [
          {
            path: 'list',
            name: 'MeetingList',
            component: () => import('@/views/MeetingView.vue'),
            meta: { title: '会议列表', icon: 'Calendar' },
          },
          {
            path: 'actions',
            name: 'MeetingActions',
            component: () => import('@/views/MeetingActionsView.vue'),
            meta: { title: '行动项', icon: 'List' },
          },
        ],
      },
      {
        path: 'todo',
        name: 'Todo',
        component: () => import('@/views/TodoView.vue'),
        meta: { title: '个人待办', icon: 'Check' },
      },
      {
        path: 'key-works',
        name: 'KeyWork',
        component: () => import('@/views/KeyWorkView.vue'),
        meta: { title: '重点工作', icon: 'Files' },
      },
      // ── AI 中心：整合 AI问答 / AI总结 / 大模型管理 三大子模块 ──
      {
        path: 'ai-center',
        name: 'AiCenter',
        component: () => import('@/views/AiCenterLayout.vue'),
        redirect: '/ai-center/qa',
        meta: { title: 'AI中心', icon: 'MagicStick' },
        children: [
          {
            path: 'qa',
            name: 'AiQa',
            component: () => import('@/views/AiQaView.vue'),
            meta: { title: 'AI问答', icon: 'ChatDotRound' },
          },
          {
            path: 'summary',
            name: 'AiSummary',
            component: () => import('@/views/WorkReportView.vue'),
            meta: { title: 'AI总结', icon: 'EditPen' },
          },
          {
            path: 'llm',
            name: 'AiLlm',
            component: () => import('@/views/LlmProviderManage.vue'),
            meta: { title: '大模型管理', icon: 'Cpu' },
          },
        ],
      },
      {
        path: 'basic-data',
        name: 'BasicData',
        component: () => import('@/views/PersonnelCenterView.vue'),
        meta: { title: '人员中台', icon: 'OfficeBuilding' },
      },
      // ── 业务领域管理（隐藏菜单，从知识中心跳转） ──
      {
        path: 'business-domains',
        name: 'BusinessDomainManage',
        component: () => import('@/views/BusinessDomainManage.vue'),
        meta: { title: '业务领域管理', hidden: true },
      },
      // ── 知识中心：B+C 融合驾驶舱（DEMO 方案） ──
      {
        path: 'knowledge-center',
        name: 'KnowledgeCenter',
        component: () => import('@/views/KnowledgeCenterView.vue'),
        redirect: '/knowledge-center/hub',
        meta: { title: '知识中心', icon: 'Reading' },
        children: [
          {
            path: 'hub',
            name: 'KcHub',
            component: () => import('@/views/KnowledgeCenter/HubPanel.vue'),
            meta: { title: '总览驾驶舱', icon: 'DataBoard' },
          },
          {
            path: 'domain/:code',
            name: 'KcDomainDetail',
            component: () => import('@/views/KnowledgeCenter/DomainDetailView.vue'),
            meta: { title: '领域详情', icon: 'Grid', hidden: true },
            // hidden: true — 该路由依赖动态领域编码，侧边栏菜单无法正确构造路径。
            // 用户通过 HubPanel 「领域详情 Dashboard」按钮进入，路径含真实 code 参数。
            // beforeEnter 守卫保留作为安全兜底，防止直接输入无效 URL 时 404。
            beforeEnter: (to) => {
              const code = String(to.params.code || '')
              if (!code || code === 'undefined' || code === 'null' || code.includes(':')) {
                return { name: 'KcHub' }
              }
              return true
            },
          },
          // 无编码兜底入口：从菜单进入时回落到总览驾驶舱，避免 404
          {
            path: 'domain',
            redirect: { name: 'KcHub' },
            meta: { hidden: true },
          },
          {
            path: 'timeline',
            name: 'KcTimeline',
            component: () => import('@/views/KnowledgeCenter/TimelineView.vue'),
            meta: { title: '全局时间线', icon: 'Clock' },
          },
          {
            path: 'relations',
            name: 'KcRelations',
            component: () => import('@/views/KnowledgeCenter/RelationsView.vue'),
            meta: { title: '智能关联', icon: 'Connection' },
          },
          {
            path: 'manage',
            name: 'KcManage',
            component: () => import('@/views/KnowledgeCenter/ManageView.vue'),
            meta: { title: '领域管理', icon: 'SetUp' },
          },
          // ── 历史子模块（hidden：保留深链，不在左侧菜单展示） ───
          {
            path: 'knowledge',
            name: 'KcKnowledge',
            component: () => import('@/views/KnowledgeView.vue'),
            meta: { title: '知识库', icon: 'Collection', hidden: true },
          },
          {
            path: 'product-bible',
            name: 'KcProductBible',
            component: () => import('@/views/ProductBibleView.vue'),
            meta: { title: '产品圣经', icon: 'Notebook', hidden: true },
          },
          {
            path: 'domain',
            name: 'KcDomain',
            component: () => import('@/views/DomainKnowledgeView.vue'),
            meta: { title: '按领域浏览', icon: 'Grid', hidden: true },
          },
          {
            path: 'sql-scripts',
            name: 'KcSqlScripts',
            component: () => import('@/views/SqlScriptView.vue'),
            meta: { title: 'SQL脚本库', icon: 'Document', hidden: true },
          },
          {
            path: 'business-domains',
            name: 'KcBusinessDomains',
            component: () => import('@/views/BusinessDomainManage.vue'),
            meta: { title: '业务知识维度', icon: 'SetUp' },
          },
          {
            path: 'notes',
            name: 'KcNotes',
            component: () => import('@/views/KnowledgeCenter/HubPanel.vue'),
            meta: { title: '知识沉淀', icon: 'Files', hidden: true },
          },
        ],
      },
      // ── 业务资料库 ──
      {
        path: 'material-library',
        name: 'MaterialLibrary',
        component: () => import('@/views/MaterialLibraryView.vue'),
        meta: { title: '业务资料库', icon: 'Files' },
      },
      // 旧催办中心深链兼容（隐藏于菜单，重定向到任务中心）
      {
        path: 'reminder-center',
        name: 'ReminderCenter',
        redirect: '/task-center',
        meta: { hidden: true },
      },
      // ── 邮件中心 ──
      {
        path: 'mail-records',
        redirect: '/mail-center/logs',
        meta: { hidden: true },
      },
      {
        path: 'mail-center',
        name: 'MailCenter',
        component: () => import('@/views/mail/MailCenterLayout.vue'),
        redirect: '/mail-center/logs',
        meta: { title: '邮件中心', icon: 'Message' },
        children: [
          {
            path: 'logs',
            name: 'MailLogs',
            component: () => import('@/views/mail/MailLogsView.vue'),
            meta: { title: '发送日志', icon: 'Tickets' },
          },
          {
            path: 'accounts',
            name: 'MailAccounts',
            component: () => import('@/views/mail/MailAccountsView.vue'),
            meta: { title: '邮件账号', icon: 'User' },
          },
          {
            path: 'contacts',
            name: 'MailContacts',
            component: () => import('@/views/mail/MailContactsView.vue'),
            meta: { title: '通讯录', icon: 'Avatar' },
          },
          {
            path: 'groups',
            name: 'MailGroups',
            component: () => import('@/views/mail/MailGroupsView.vue'),
            meta: { title: '联系人分组', icon: 'Grid' },
          },
          {
            path: 'templates',
            name: 'MailTemplates',
            component: () => import('@/views/mail/MailTemplatesView.vue'),
            meta: { title: '邮件模板', icon: 'Memo' },
          },
        ],
      },
      // 已并入「需求与交付」的旧路由，保留深链兼容（隐藏于菜单）
      {
        path: 'requirement',
        name: 'RequirementLegacy',
        component: () => import('@/views/RequirementDeliveryView.vue'),
        meta: { hidden: true },
      },
      {
        path: 'ticket',
        name: 'TicketLegacy',
        component: () => import('@/views/WorkOrderView.vue'),
        meta: { hidden: true },
      },
      {
        path: 'requirement-group',
        name: 'RequirementGroup',
        component: () => import('@/views/RequirementGroupView.vue'),
        meta: { hidden: true },
      },
      // ── AI 总结（已整合进 AI中心，保留深链兼容） ──
      {
        path: 'work-report',
        name: 'WorkReport',
        component: () => import('@/views/WorkReportView.vue'),
        meta: { title: 'AI总结', icon: 'EditPen', hidden: true },
      },
      // ── 大模型管理（已整合进 AI中心，保留深链兼容） ──
      {
        path: 'llm-provider',
        name: 'LlmProvider',
        component: () => import('@/views/LlmProviderManage.vue'),
        meta: { title: '大模型管理', icon: 'Cpu', hidden: true },
      },
    ],
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'NotFound',
    component: () => import('@/views/NotFoundView.vue'),
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

// ── 登录守卫（mb-3）──
// 后端 AUTH_REQUIRED=false（本地默认）：/auth/me 返回 code 0，直通不干扰；
// 开启鉴权后：无 token/过期 → 静默重定向 /login。结果缓存，仅首次进入校验。
let authChecked = false

router.beforeEach(async (to) => {
  if (to.path === '/login') return true
  if (authChecked) return true
  try {
    const res = await fetchMe()
    if (res && res.code === 0) {
      authChecked = true
      return true
    }
    return { path: '/login', query: { redirect: to.fullPath } }
  } catch (e) {
    if (e?.response?.status === 401) {
      return { path: '/login', query: { redirect: to.fullPath } }
    }
    // 网络异常不拦截登录，进页面后各接口自然报错（避免后端未起时白屏）
    return true
  }
})

export default router
